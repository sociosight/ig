"""Bounded structural inspection of native MP3 and PCM WAV bytes."""
from struct import unpack_from

MAX_AUDIO_BYTES = 40 * 1024 * 1024
_MPEG1_LAYER3_RATES = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_MPEG2_LAYER3_RATES = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


def _wav(data):
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("Invalid WAV header")
    if unpack_from("<I", data, 4)[0] + 8 != len(data):
        raise ValueError("Invalid WAV length")
    offset, format_, audio_size = 12, None, None
    while offset + 8 <= len(data):
        chunk, size = unpack_from("<4sI", data, offset)
        start = offset + 8
        offset = start + size + (size % 2)
        if offset > len(data):
            raise ValueError("Truncated WAV chunk")
        if chunk == b"fmt ":
            if size < 16 or format_ is not None:
                raise ValueError("Invalid WAV format chunk")
            format_ = unpack_from("<HHIIHH", data, start)
        elif chunk == b"data":
            if format_ is None or audio_size is not None:
                raise ValueError("Invalid WAV audio chunk")
            audio_size = size
    if offset != len(data) or format_ is None or not audio_size:
        raise ValueError("Missing or truncated WAV audio")
    encoding, channels, rate, byte_rate, alignment, bits = format_
    if (encoding != 1 or not 1 <= channels <= 8 or not 8000 <= rate <= 192000
            or bits not in {8, 16, 24, 32} or alignment != channels * (bits // 8)
            or byte_rate != rate * alignment or audio_size % alignment):
        raise ValueError("Unsupported or invalid PCM audio")
    return {"duration_seconds": audio_size / byte_rate, "sample_rate": rate,
            "channels": channels, "container": "wav", "codec": "pcm"}


def _id3_size(data):
    if not data.startswith(b"ID3"):
        return 0
    if len(data) < 10 or data[3] not in {2, 3, 4} or any(value >= 128 for value in data[6:10]):
        raise ValueError("Invalid ID3 header")
    size = sum(value << shift for value, shift in zip(data[6:10], (21, 14, 7, 0)))
    return 10 + size + (10 if data[3] == 4 and data[5] & 0x10 else 0)


def _mp3_frame(data, offset):
    header = unpack_from(">I", data, offset)[0]
    version, layer = (header >> 19) & 3, (header >> 17) & 3
    bitrate, sample_rate = (header >> 12) & 15, (header >> 10) & 3
    if header >> 21 != 0x7FF or version == 1 or layer != 1 or bitrate in {0, 15} or sample_rate == 3:
        raise ValueError("Invalid MPEG Layer III frame")
    mpeg1 = version == 3
    rates = _MPEG1_LAYER3_RATES if mpeg1 else _MPEG2_LAYER3_RATES
    rate = (44100, 48000, 32000)[sample_rate] // (1 if mpeg1 else 2 if version == 2 else 4)
    samples = 1152 if mpeg1 else 576
    channels = 1 if (header >> 6) & 3 == 3 else 2
    length = samples * rates[bitrate] * 1000 // (8 * rate) + ((header >> 9) & 1)
    side_info = (17 if channels == 1 else 32) if mpeg1 else (9 if channels == 1 else 17)
    xing_offset = offset + 4 + (0 if header & 0x10000 else 2) + side_info
    return length, rate, channels, samples, xing_offset


def _mp3(data):
    offset = _id3_size(data)
    end = len(data)
    if end >= 128 and data[end - 128:end - 125] == b"TAG":
        end -= 128
    count, expected, metadata_frame = 0, None, False
    stream = None
    while offset + 4 <= end:
        length, rate, channels, samples, xing = _mp3_frame(data, offset)
        if offset + length > end or (stream and stream != (rate, channels, samples)):
            raise ValueError("Truncated or inconsistent MP3 frame")
        if count == 0:
            vbri = offset + 36
            if xing + 12 <= offset + length and data[xing:xing + 4] in {b"Xing", b"Info"}:
                metadata_frame = True
                flags, frames = unpack_from(">II", data, xing + 4)
                if flags & 1:
                    expected = frames + 1
            elif vbri + 18 <= offset + length and data[vbri:vbri + 4] == b"VBRI":
                expected = unpack_from(">I", data, vbri + 14)[0]
        stream = rate, channels, samples
        count += 1
        offset += length
    if count < 2 or offset != end or (expected is not None and expected != count):
        raise ValueError("Missing or truncated MP3 audio")
    rate, channels, samples = stream
    return {"duration_seconds": (count - metadata_frame) * samples / rate, "sample_rate": rate,
            "channels": channels, "container": "mp3", "codec": "mp3"}


def inspect_audio(data: bytes, format_: str) -> dict:
    if not data or len(data) > MAX_AUDIO_BYTES:
        raise ValueError("Audio exceeds inspection bounds")
    if format_ == "wav":
        return _wav(data)
    if format_ == "mp3":
        return _mp3(data)
    raise ValueError("Unsupported audio format")
