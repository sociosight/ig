"""Isolated PyAV worker. Never open a secondary resource during demux."""

from array import array
from contextlib import contextmanager
from fractions import Fraction
from hashlib import sha256
from struct import unpack

import av

from ig_core.artifacts.mp4_transform import track_matrix
from ig_core.artifacts.soundtrack_mix import UnsupportedAudio, UnsupportedTiming, render_mix, samples, silence
from ig_core.media.soundtrack import (
    AAC_FRAME, MAX_DURATION_MS, MAX_VIDEO_EDGE, MAX_VIDEO_FPS, MAX_VIDEO_PIXELS, SAMPLE_RATE,
)

_AUDIO_TIME_BASE = Fraction(1, SAMPLE_RATE)


class UnsupportedVideo(ValueError):
    pass


class StreamCopyMismatch(ValueError):
    pass


class AudioSyncMismatch(ValueError):
    pass


def _deny_secondary(*args):
    raise OSError("Secondary media access denied")


@contextmanager
def _open(path, format_):
    with path.open("rb") as file, av.open(
        file, format=format_, io_open=_deny_secondary,
        options={"enable_drefs": "0", "protocol_whitelist": "pipe", "err_detect": "explode"},
    ) as container:
        yield container


def _video(container):
    if len(container.streams.video) != 1:
        raise UnsupportedVideo
    stream = container.streams.video[0]
    context = stream.codec_context
    width, height = context.width, context.height
    duration = stream.duration * stream.time_base if stream.duration else 0
    if (context.name not in {"h264", "hevc"} or not 0 < width <= MAX_VIDEO_EDGE
            or not 0 < height <= MAX_VIDEO_EDGE or width * height > MAX_VIDEO_PIXELS
            or stream.start_time is None or not 0 < duration <= Fraction(MAX_DURATION_MS, 1000)
            or not stream.average_rate or not 0 < stream.average_rate <= MAX_VIDEO_FPS):
        raise UnsupportedVideo
    return stream, duration


def _picture_properties(video):
    codec = video.codec_context
    return {
        "width": codec.width, "height": codec.height, "fps": float(video.average_rate),
        "codec": codec.name, "pixel_format": codec.pix_fmt,
        "sample_aspect_ratio": str(video.sample_aspect_ratio) if video.sample_aspect_ratio else None,
        "color_range": codec.color_range, "color_primaries": codec.color_primaries,
        "color_transfer": codec.color_trc, "color_space": codec.colorspace,
    }


def _float_plane(plane, length):
    values = array("f")
    values.frombytes(memoryview(plane).cast("B")[:length * values.itemsize])
    return values


def _decode_audio(container, stream, start, length, *, music=False):
    context = stream.codec_context
    if context.channels not in (1, 2) or not 8000 <= context.sample_rate <= 96000:
        raise UnsupportedAudio
    context.thread_count = 1
    converter = av.AudioResampler(format="fltp", layout="stereo", rate=SAMPLE_RATE)
    result = silence(length)
    end = 0
    decoded = 0
    decoded_limit = start + length + SAMPLE_RATE * 2 if music else length + SAMPLE_RATE * 2

    def copy(frame):
        nonlocal end
        if frame.pts is None or not frame.time_base:
            raise UnsupportedAudio
        position = round(frame.pts * frame.time_base * SAMPLE_RATE) - start
        offset = max(end - position, 0)
        target = position + offset
        count = min(length - target, frame.samples - offset)
        if count > 0:
            for buffer, plane in zip(result, frame.planes):
                buffer[target:target + count] = _float_plane(plane, frame.samples)[offset:offset + count]
            end = target + count
        return position >= length or end >= length

    for frame in container.decode(stream):
        if (frame.sample_rate != context.sample_rate or len(frame.layout.channels) != context.channels
                or frame.samples > context.sample_rate):
            raise UnsupportedAudio
        decoded += frame.samples * SAMPLE_RATE / frame.sample_rate
        if decoded > decoded_limit:
            raise UnsupportedAudio
        if any(copy(converted) for converted in converter.resample(frame)):
            break
    else:
        for converted in converter.resample(None):
            copy(converted)
    if music:
        return [track[:end] for track in result]
    return result


def _encoded_audio(stream, mix):
    for start in range(0, len(mix[0]), AAC_FRAME):
        stop = min(start + AAC_FRAME, len(mix[0]))
        frame = av.AudioFrame(format="fltp", layout="stereo", samples=stop - start)
        frame.sample_rate, frame.time_base, frame.pts = SAMPLE_RATE, _AUDIO_TIME_BASE, start
        for plane, track in zip(frame.planes, mix):
            plane.update(track[start:stop].tobytes())
        yield from stream.encode(frame)
    yield from stream.encode(None)


class PicturePackets:
    def __init__(self, stream):
        self.duration = 0
        self.count = 0
        self.digest = sha256()
        self.start = stream.start_time
        self.base = stream.time_base

    def add(self, packet):
        if packet.pts is None or packet.dts is None or packet.duration <= 0:
            raise StreamCopyMismatch
        pts, dts = packet.pts - self.start, packet.dts - self.start
        if pts < 0 or self.count >= (MAX_DURATION_MS // 1000) * MAX_VIDEO_FPS:
            raise StreamCopyMismatch
        self.duration = max(self.duration, (pts + packet.duration) * self.base)
        if self.duration > Fraction(MAX_DURATION_MS, 1000):
            raise StreamCopyMismatch
        self.count += 1
        timing = tuple(str(value * self.base) for value in (pts, dts, packet.duration))
        self.digest.update(repr((packet.size, timing, packet.is_keyframe)).encode())
        self.digest.update(bytes(packet))


def _mux(source, video, destination, mix):
    picture = PicturePackets(video)
    with av.open(str(destination), "w", format="mp4",
                 options={"movflags": "+faststart", "movie_timescale": "240000", "use_editlist": "1"}) as output:
        copied = output.add_stream_from_template(video, opaque=True)
        copied.time_base = video.time_base
        # Whether the source uses hvc1 or hev1 is part of its sample entry.
        copied.codec_context.codec_tag = video.codec_context.codec_tag
        audio = output.add_stream("aac", rate=SAMPLE_RATE)
        audio.layout, audio.bit_rate = "stereo", 192_000
        audio.codec_context.thread_count = 1
        packets = _encoded_audio(audio, mix)
        encoded = next(packets, None)
        for packet in source.demux(video):
            if not packet.size:
                continue
            picture.add(packet)
            packet.pts -= picture.start
            packet.dts -= picture.start
            while encoded is not None and encoded.dts * encoded.time_base <= packet.dts * packet.time_base:
                output.mux(encoded)
                encoded = next(packets, None)
            packet.stream = copied
            output.mux(packet)
        if encoded is not None:
            output.mux(encoded)
        for encoded in packets:
            output.mux(encoded)
    return picture


def _verify(destination, input_picture, properties, length):
    with _open(destination, "mov") as output:
        video, duration = _video(output)
        picture = PicturePackets(video)
        for packet in output.demux(video):
            if packet.size:
                picture.add(packet)
        tolerance = Fraction(1, 240_000)
        if (video.start_time != 0 or picture.digest.digest() != input_picture.digest.digest()
                or _picture_properties(video) != properties
                or abs(duration - picture.duration) > tolerance):
            raise StreamCopyMismatch
    with _open(destination, "mov") as output:
        if len(output.streams.audio) != 1:
            raise AudioSyncMismatch
        audio = output.streams.audio[0]
        if (audio.codec_context.name != "aac" or audio.codec_context.sample_rate != SAMPLE_RATE
                or audio.codec_context.channels != 2 or audio.start_time != 0
                or abs(audio.duration * audio.time_base * SAMPLE_RATE - length) > 1):
            raise AudioSyncMismatch
        peak, end = 0, 0
        for frame in output.decode(audio):
            if frame.pts is None or frame.pts * frame.time_base * SAMPLE_RATE != end:
                raise AudioSyncMismatch
            end += frame.samples
            for plane in frame.planes:
                values = _float_plane(plane, frame.samples)
                peak = max(peak, max(values), -min(values))
        if not length <= end <= length + AAC_FRAME or peak > 1:
            raise AudioSyncMismatch
    return float(duration), peak


def render_soundtrack(video_path, music_path, destination, plan, *, stage):
    av.logging.set_level(av.logging.ERROR)
    stage("inspect_soundtrack")
    with video_path.open("rb") as video_file:
        _, matrix = track_matrix(video_file, video_path.stat().st_size)
    with _open(video_path, "mov") as source:
        video, duration = _video(source)
        properties = _picture_properties(video)
        length = round(duration * SAMPLE_RATE)
        start = round(video.start_time * video.time_base * SAMPLE_RATE)
        if not length or samples(plan.music_placement_ms) >= length:
            raise UnsupportedTiming
        if plan.preserve_original_audio and len(source.streams.audio) > 1:
            raise UnsupportedAudio
        original = next(iter(source.streams.audio), None) if plan.preserve_original_audio else None
        mix = _decode_audio(source, original, start, length) if original is not None else silence(length)
    stage("mix_soundtrack")
    with music_path.open("rb") as music_file:
        format_ = "wav" if music_file.read(4) == b"RIFF" else "mp3"
    with _open(music_path, format_) as source:
        if len(source.streams.audio) != 1:
            raise UnsupportedAudio
        audio = source.streams.audio[0]
        origin = round((audio.start_time or 0) * audio.time_base * SAMPLE_RATE)
        music = _decode_audio(source, audio, origin + samples(plan.music_source_offset_ms),
                              length - samples(plan.music_placement_ms), music=True)
    attenuation = render_mix(mix, music, plan)
    del music
    stage("mux_soundtrack")
    with _open(video_path, "mov") as source:
        picture = _mux(source, source.streams.video[0], destination, mix)
    del mix
    stage("verify_soundtrack")
    if abs(duration - picture.duration) > Fraction(1, 240_000):
        raise StreamCopyMismatch
    with destination.open("r+b") as output:
        position, _ = track_matrix(output, destination.stat().st_size)
        output.seek(position)
        output.write(matrix)
    measured, peak = _verify(destination, picture, properties, length)
    return {
        **properties, "container": "mp4", "duration_seconds": measured, "frame_count": picture.count,
        "display_matrix": list(unpack(">9i", matrix)), "audio_codec": "aac", "sample_rate": SAMPLE_RATE,
        "channels": 2, "audio_duration_seconds": length / SAMPLE_RATE, "decoded_audio_peak": peak,
        "original_audio_mixed": original is not None, "peak_attenuation": attenuation,
        "engine": {"name": "ig-core.pyav", "version": "1", "pyav": av.__version__,
                   "libavcodec": ".".join(map(str, av.library_versions["libavcodec"]))},
    }
