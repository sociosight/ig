"""Provider-neutral soundtrack contract and isolated local-file entry point."""

from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from ig_core.artifacts.decoder import DecoderFailure, run_video_decoder

OPERATION = "soundtrack.compose"
MAX_DURATION_MS = 60_000
MAX_VIDEO_BYTES = 64 * 1024 * 1024
MAX_MUSIC_BYTES = 40 * 1024 * 1024
MAX_OUTPUT_BYTES = 68 * 1024 * 1024
MAX_VIDEO_EDGE = 1920
MAX_VIDEO_PIXELS = 1920 * 1080
MAX_VIDEO_FPS = 60
CPU_SECONDS = 30
WALL_SECONDS = 45
SAMPLE_RATE = 48_000
AAC_FRAME = 1024

Timeline = Annotated[int, Field(ge=0, le=MAX_DURATION_MS, strict=True)]
Fade = Annotated[int, Field(ge=0, le=10_000, strict=True)]
Gain = Annotated[float, Field(ge=-60, le=12, strict=True, allow_inf_nan=False)]
ArtifactId = Annotated[str, StringConstraints(min_length=1, max_length=36, pattern=r"^[a-zA-Z0-9_-]+$")]


class DuckingInterval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    start_ms: Timeline
    end_ms: Timeline
    gain_db: Annotated[float, Field(ge=-60, lt=0, strict=True, allow_inf_nan=False)] = -12
    transition_ms: Annotated[int, Field(ge=5, le=1000, strict=True)] = 40

    @model_validator(mode="after")
    def transitions_fit(self):
        if self.end_ms - self.start_ms < 2 * self.transition_ms:
            raise ValueError("Ducking interval must contain both transitions")
        return self


class SoundtrackPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: Annotated[int, Field(ge=1, le=1, strict=True)] = 1
    music_source_offset_ms: Annotated[int, Field(ge=0, le=180_000, strict=True)] = 0
    music_placement_ms: Timeline = 0
    fit: Literal["trim", "loop", "trim_or_loop"] = "trim_or_loop"
    music_gain_db: Gain = -16
    preserve_original_audio: Annotated[bool, Field(strict=True)] = True
    original_gain_db: Gain = 0
    fade_in_ms: Fade = 0
    fade_out_ms: Fade = 0
    ducking: Annotated[tuple[DuckingInterval, ...], Field(max_length=32)] = ()
    container: Literal["mp4"] = "mp4"

    @model_validator(mode="after")
    def validate_timing(self):
        if not self.preserve_original_audio and self.original_gain_db != 0:
            raise ValueError("Original audio gain requires original audio preservation")
        previous = self.music_placement_ms
        for interval in self.ducking:
            if interval.start_ms < previous:
                raise ValueError("Ducking intervals must be ordered, nonoverlapping and follow music placement")
            previous = interval.end_ms
        return self


class SoundtrackRequest(BaseModel):
    """Artifact IDs are resolved and authorized by the caller."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    operation: Literal["soundtrack.compose"] = OPERATION
    video_artifact_id: ArtifactId
    music_artifact_id: ArtifactId
    plan: SoundtrackPlan

    @model_validator(mode="after")
    def distinct_sources(self):
        if self.video_artifact_id == self.music_artifact_id:
            raise ValueError("Video and music must be separate Artifacts")
        return self


class SoundtrackError(ValueError):
    """A bounded, safe-to-display composition failure."""


def compose_soundtrack(video: Path, music: Path, destination: Path, plan: SoundtrackPlan, *, check=None) -> dict:
    """Render trusted resolved files into a new path and return verified properties.

    The host owns the files and authorization. A failing or canceled render
    removes the incomplete destination. The optional callback may raise to cancel.
    """
    video, music, destination = (Path(path).resolve() for path in (video, music, destination))
    if destination.exists() or destination in (video, music):
        raise SoundtrackError("Composition requires a new destination")
    for source, limit in ((video, MAX_VIDEO_BYTES), (music, MAX_MUSIC_BYTES)):
        if not source.is_file() or not 0 < source.stat().st_size <= limit:
            raise SoundtrackError("Composition input exceeds supported file bounds")
    try:
        destination.touch(exist_ok=False)
    except FileExistsError:
        raise SoundtrackError("Composition requires a new destination") from None
    complete = False
    try:
        properties = run_video_decoder(
            OPERATION, video, destination, timeout=WALL_SECONDS,
            arguments=(str(music), plan.model_dump_json()), check=check,
        )
        if not destination.is_file() or not 0 < destination.stat().st_size <= MAX_OUTPUT_BYTES:
            raise SoundtrackError("Composition output exceeds supported file bounds")
        complete = True
        return properties
    except DecoderFailure as exc:
        from ig_core.artifacts.soundtrack_mix import REJECTION_MESSAGES

        if exc.exception_class in REJECTION_MESSAGES:
            raise SoundtrackError(REJECTION_MESSAGES[exc.exception_class]) from None
        raise SoundtrackError(f"Composition failed during {exc.stage} ({exc.exception_class})") from None
    finally:
        if not complete:
            destination.unlink(missing_ok=True)
