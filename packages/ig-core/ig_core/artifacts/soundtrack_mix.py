"""Sample-domain soundtrack processing at 48 kHz stereo float."""

from array import array
from math import isfinite

from ig_core.media.soundtrack import SAMPLE_RATE

CHANNELS = 2
PEAK = 0.79  # About -2 dBFS before lossy AAC encoding.
LOOP_FADE = 20 * SAMPLE_RATE // 1000

REJECTION_MESSAGES = {
    "UnsupportedVideo": "Expected one timed H.264 or HEVC MP4 video within the supported duration, frame rate and resolution",
    "UnsupportedAudio": "Expected supported mono or stereo audio with valid sample timing",
    "UnsupportedTiming": "The plan falls outside the available video or music duration",
    "StreamCopyMismatch": "MP4 stream copying could not preserve the source picture and timing",
    "AudioSyncMismatch": "The composed audio failed its AAC synchronization or peak check",
}


class UnsupportedAudio(ValueError):
    pass


class UnsupportedTiming(ValueError):
    pass


def silence(length):
    return [array("f", [0]) * length for _ in range(CHANNELS)]


def samples(milliseconds):
    return milliseconds * (SAMPLE_RATE // 1000)


def gain(db):
    return 10 ** (db / 20)


def render_mix(original, music, plan):
    start = samples(plan.music_placement_ms)
    available = len(original[0]) - start
    music_length = len(music[0])
    if available <= 0 or music_length <= 0:
        raise UnsupportedTiming

    length = min(available, music_length) if plan.fit == "trim" else available
    fade_in, fade_out = samples(plan.fade_in_ms), samples(plan.fade_out_ms)
    if fade_in + fade_out > length or any(samples(i.end_ms) > start + length for i in plan.ducking):
        raise UnsupportedTiming

    envelope = array("f", [gain(plan.music_gain_db)]) * length
    for index in range(fade_in):
        envelope[index] *= index / max(1, fade_in - 1)
    for index in range(fade_out):
        envelope[length - 1 - index] *= index / max(1, fade_out - 1)
    for interval in plan.ducking:
        first = samples(interval.start_ms) - start
        count = samples(interval.end_ms - interval.start_ms)
        transition = samples(interval.transition_ms)
        reduction = 1 - gain(interval.gain_db)
        for index in range(count):
            ramp = min(1, index / transition, (count - 1 - index) / transition)
            envelope[first + index] *= 1 - reduction * ramp

    crossfade = min(LOOP_FADE, music_length // 4)
    if length > music_length and music_length < samples(40):
        raise UnsupportedTiming
    original_gain = gain(plan.original_gain_db)
    peak = 0
    for track, bed in zip(original, music):
        if original_gain != 1:
            for index, value in enumerate(track):
                track[index] = value * original_gain
        # The first pass starts at sample zero. Later passes overlap the tail
        # with the head, using a linear crossfade to bound correlated peaks.
        loop_start = music_length - crossfade
        position = 0
        for index, amplitude in enumerate(envelope):
            value = bed[position]
            if length > music_length and position >= loop_start:
                overlap = position - loop_start
                alpha = (overlap + 1) / crossfade
                value = value * (1 - alpha) + bed[overlap] * alpha
            track[start + index] += value * amplitude
            position += 1
            if position == music_length:
                position = crossfade
        high, low = max(track), min(track)
        peak = max(peak, high, -low)
    if not isfinite(peak):
        raise UnsupportedAudio
    attenuation = min(1, PEAK / peak) if peak else 1
    if attenuation < 1:
        for track in original:
            for index, value in enumerate(track):
                track[index] = value * attenuation
    return attenuation
