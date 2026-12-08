"""Best-effort bounded ingest metadata; never decode media during listing."""
from hashlib import sha256
from io import BytesIO
import logging
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import warnings
import wave

from ig_core.artifacts.decoder import DecoderFailure, run_video_decoder
from ig_core.artifacts.preview_policy import MAX_PIXELS, MAX_DIMENSION, MAX_VIDEO_BYTES


logger = logging.getLogger(__name__)


def inspect_video_file(source: Path) -> dict:
    metadata = run_video_decoder("metadata", source, source.with_name("unused"), timeout=5)
    if (0 < metadata["width"] <= MAX_DIMENSION and 0 < metadata["height"] <= MAX_DIMENSION
        and metadata["width"] * metadata["height"] <= MAX_PIXELS
        and all(math.isfinite(metadata[key]) and metadata[key] > 0 for key in ("duration_seconds", "fps"))):
        properties = {key: metadata[key] for key in ("width", "height", "duration_seconds", "fps")}
        # Only bounded codec identifiers enter persisted media metadata.
        for key in ("codec", "pixel_format"):
            value = metadata.get(key)
            if isinstance(value, str) and value.isascii() and value.isidentifier() and len(value) <= 32:
                properties[key] = value
        return properties
    raise ValueError("Invalid media timing or dimensions")


def inspect_media(data: bytes, media_type: str) -> dict:
    values = {"sha256": sha256(data).hexdigest()}
    try:
        if media_type == "image":
            from PIL import Image
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as image:
                    width, height = image.size
                    if 0 < width <= MAX_DIMENSION and 0 < height <= MAX_DIMENSION and width * height <= MAX_PIXELS:
                        values.update(width=width, height=height)
        elif media_type == "audio" and data.startswith(b"RIFF") and data[8:12] == b"WAVE":
            with wave.open(BytesIO(data)) as audio:
                rate, frames = audio.getframerate(), audio.getnframes()
                if rate > 0 and frames > 0 and frames * audio.getsampwidth() * audio.getnchannels() <= len(data):
                    values.update(duration_seconds=frames / rate, sample_rate=rate, codec="pcm", container="wav")
        elif media_type == "video" and len(data) <= MAX_VIDEO_BYTES:
            with TemporaryDirectory(prefix="ig-probe-") as directory:
                source = Path(directory) / "source.bin"
                source.write_bytes(data)
                values.update(inspect_video_file(source))
    except DecoderFailure as exc:
        logger.warning("artifact_video_metadata stage=%s exception_class=%s decoder_returncode=%s",
                       exc.stage, exc.exception_class, exc.returncode)
    except Exception as exc:
        # Optional metadata must never discard a valid stored provider result.
        if media_type == "video":
            logger.warning("artifact_video_metadata stage=prepare_or_validate exception_class=%s", type(exc).__name__)
    return values
