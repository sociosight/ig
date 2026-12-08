"""Bounded mechanical H.264 playback copies of native HEVC originals."""
from pathlib import Path

from ig_core.artifacts.preview_policy import MAX_DIMENSION, MAX_PIXELS

PLAYBACK_KIND = "playback"
MAX_PLAYBACK_BYTES = 24 * 1024 * 1024
MAX_PLAYBACK_SECONDS = 31
PLAYBACK_CPU_SECONDS = 30
PLAYBACK_TIMEOUT = 45
MAX_OUTPUT_FRAMES = MAX_PLAYBACK_SECONDS * 60


def playback_copy(source: Path, destination: Path, *, stage):
    stage("codec_import")
    import av

    av.logging.set_level(av.logging.ERROR)
    stage("open_media")
    with av.open(str(source), format="mov", options={"protocol_whitelist": "file,pipe", "enable_drefs": "0"}) as original:
        stage("inspect_stream")
        video = original.streams.video[0]
        audio = next(iter(original.streams.audio), None)
        width, height = video.codec_context.width, video.codec_context.height
        duration = (video.duration * video.time_base if video.duration is not None
                    else original.duration / av.time_base)
        rate = video.average_rate
        if (video.codec_context.name != "hevc" or not 0 < width <= MAX_DIMENSION
            or not 0 < height <= MAX_DIMENSION or width * height > MAX_PIXELS or not 0 < duration <= MAX_PLAYBACK_SECONDS
            or rate is None or not 0 < rate <= 60):
            raise ValueError("Unsupported playback source")
        video.codec_context.thread_count = 1
        # The compatibility copy is downscaled. Skip the expensive in-loop
        # HEVC filters and reuse one scaler without changing native delivery.
        video.codec_context.options = {"skip_loop_filter": "all"}
        long_edge, short_edge = (854, 480) if duration > 15 else (1280, 720)
        scale = min(1, long_edge / max(width, height), short_edge / min(width, height))
        reformatter = av.video.reformatter.VideoReformatter()
        width, height = max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)
        stage("encode_playback")
        with av.open(str(destination), "w", format="mp4", options={"movflags": "+faststart"}) as output:
            encoded_video = output.add_stream("libx264", rate=rate)
            encoded_video.width, encoded_video.height, encoded_video.pix_fmt = width, height, "yuv420p"
            encoded_video.options = {"preset": "ultrafast", "crf": "24", "threads": "1",
                                     "x264-params": "vbv-maxrate=3000:vbv-bufsize=1500"}
            encoded_audio, resampler = None, None
            if audio is not None:
                audio.codec_context.thread_count = 1
                encoded_audio = output.add_stream("aac", rate=48000)
                encoded_audio.layout = "stereo"
                encoded_audio.bit_rate = 128000
                resampler = av.AudioResampler(format="fltp", layout="stereo", rate=48000)
            count, samples = 0, 0
            rotation = int(video.metadata.get("rotate", "0")) % 360
            if rotation:
                encoded_video.metadata["rotate"] = str(rotation)
            streams = (video, audio) if audio is not None else (video,)
            for packet in original.demux(*streams):
                for frame in packet.decode():
                    if packet.stream.index == video.index:
                        count += 1
                        if count > MAX_OUTPUT_FRAMES or frame.width * frame.height > MAX_PIXELS:
                            raise ValueError("Playback video exceeds its decode budget")
                        converted = reformatter.reformat(frame, width=width, height=height, format="yuv420p",
                                                           interpolation="FAST_BILINEAR")
                        for encoded in encoded_video.encode(converted):
                            output.mux(encoded)
                    elif resampler is not None:
                        samples += frame.samples / frame.sample_rate
                        if samples > MAX_PLAYBACK_SECONDS + 1:
                            raise ValueError("Playback audio exceeds its decode budget")
                        for converted in resampler.resample(frame):
                            for encoded in encoded_audio.encode(converted):
                                output.mux(encoded)
            if not count:
                raise ValueError("No playback frames")
            for encoded in encoded_video.encode():
                output.mux(encoded)
            if resampler is not None:
                for converted in resampler.resample(None):
                    for encoded in encoded_audio.encode(converted):
                        output.mux(encoded)
                for encoded in encoded_audio.encode():
                    output.mux(encoded)
    return {"width": width, "height": height, "frame_count": count}
