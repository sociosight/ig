"""Generated audiovisual fixtures with known frequencies and frame identities."""

from array import array
from fractions import Fraction
from math import cos, hypot, pi, sin
from struct import pack
import wave

import av

from ig_core.artifacts.mp4_transform import track_matrix


def tone_wav(path, duration, *, rate=32000, frequency=440, channels=1, amplitude=0.67):
    with wave.open(str(path), "wb") as output:
        output.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        output.writeframes(array("h", (int(sin(2 * pi * frequency * i / rate) * amplitude * 32767)
                                      for i in range(int(rate * duration)) for _ in range(channels))).tobytes())


def picture_mp4(path, duration, *, codec="libx264", width=320, height=180, with_audio=True,
                rotated=False, audio_offset=0):
    with av.open(str(path), "w", options={"movflags": "+faststart"}) as out:
        picture = out.add_stream(codec, rate=24)
        picture.width, picture.height, picture.pix_fmt = width, height, "yuv420p"
        picture.codec_context.sample_aspect_ratio = Fraction(4, 3)
        picture.codec_context.color_primaries = 1
        picture.codec_context.color_trc = 1
        picture.codec_context.colorspace = 1
        picture.options = {"preset": "ultrafast", "threads": "1"}
        if codec == "libx265":
            picture.options = {**picture.options, "x265-params": "pools=none:frame-threads=1:log-level=error"}
        else:
            picture.options = {**picture.options, "bf": "2"}
        if with_audio:
            audio = out.add_stream("aac", rate=44100)
            audio.layout = "mono"
        for index in range(duration * 24):
            frame = av.VideoFrame(width, height, "yuv420p")
            for i, plane in enumerate(frame.planes):
                plane.update(bytes([64 + index % 100 if i == 0 else 128]) * plane.buffer_size)
            frame.pts = index
            for packet in picture.encode(frame):
                out.mux(packet)
            if with_audio:
                first, last = (round(n * 44100 / 24) for n in (index, index + 1))
                frame = av.AudioFrame(format="fltp", layout="mono", samples=last-first)
                frame.sample_rate, frame.pts, frame.time_base = 44100, first + audio_offset, Fraction(1, 44100)
                # Separate test tones stand in for a single dialogue and ambience track.
                frame.planes[0].update(array("f", (
                    0.2 * sin(2*pi*220*i/44100) + 0.08 * sin(2*pi*110*i/44100)
                    for i in range(first, last))).tobytes())
                for packet in audio.encode(frame):
                    out.mux(packet)
        for stream in (picture, audio) if with_audio else (picture,):
            for packet in stream.encode():
                out.mux(packet)
    if rotated:
        with path.open("r+b") as file:
            offset, _ = track_matrix(file, path.stat().st_size)
            file.seek(offset)
            file.write(pack(">9i", 0, -65536, 0, 65536, 0, 0, 0, 0, 1073741824))


def pcm(path):
    signal = array("f")
    with av.open(str(path)) as container:
        for frame in container.decode(audio=0):
            signal.frombytes(memoryview(frame.planes[0]).cast("B")[:frame.samples * 4])
    return signal


def amplitude(signal, start, seconds, frequency):
    first, last = round(start * 48000), round((start + seconds) * 48000)
    section = signal[first:last]
    angle = 2 * pi * frequency / 48000
    sine = sum(value * sin(angle * index) for index, value in enumerate(section))
    cosine = sum(value * cos(angle * index) for index, value in enumerate(section))
    return 2 * hypot(sine, cosine) / len(section)


def tone_mp3(path, duration):
    with av.open(str(path), "w", format="mp3") as output:
        stream = output.add_stream("libmp3lame", rate=44100)
        stream.layout = "mono"
        for first in range(0, int(duration * 44100), 1152):
            count = min(1152, int(duration * 44100) - first)
            frame = av.AudioFrame(format="fltp", layout="mono", samples=count)
            frame.sample_rate = 44100
            frame.pts, frame.time_base = first, Fraction(1, 44100)
            # Change frequency midway to verify source-offset alignment.
            frame.planes[0].update(array("f", (
                0.5 * sin(2*pi*(330 if i < 22050 else 440)*i/44100)
                for i in range(first, first + count))).tobytes())
            for packet in stream.encode(frame):
                output.mux(packet)
        for packet in stream.encode(None):
            output.mux(packet)
