# IG#0020 — Deterministic soundtrack composition

IG combines a video and a music Artifact according to a typed plan and publishes a new private MP4. CastleFlow supplies the plan. Each source remains separately downloadable with its original checksum. The operation uses PyAV and local CPU. Generation providers and their credentials are outside the processing path.

## Submit and inspect

`GET /v2/media/compositions/capabilities` reports the supported contract version, formats, fit policies and worker bounds. Submit to `POST /v2/media/compositions/soundtrack` with an `Idempotency-Key` of 1–128 characters from `A–Z a–z 0–9 . _ : -` and the authenticated actor's two Artifact IDs.

```json
{
  "operation": "soundtrack.compose",
  "video_artifact_id": "video-artifact-id",
  "music_artifact_id": "music-artifact-id",
  "plan": {
    "version": 1,
    "music_source_offset_ms": 1000,
    "music_placement_ms": 250,
    "fit": "trim_or_loop",
    "music_gain_db": -16,
    "preserve_original_audio": true,
    "original_gain_db": 0,
    "fade_in_ms": 300,
    "fade_out_ms": 600,
    "ducking": [
      { "start_ms": 2200, "end_ms": 3800, "gain_db": -10, "transition_ms": 60 }
    ],
    "container": "mp4"
  }
}
```

The response is HTTP 202 with `job_id`, `operation` and current `status`. The browser uses its IG session. Delegated callers use the existing signed actor delegation with `media:compose` to submit, `media:discover` for capability discovery, and `jobs:read` and `artifacts:read` to retrieve results. The result Artifact ID is in the completed Execution metadata at `GET /v2/jobs/{job_id}/executions`. Use the existing Job and private Artifact endpoints to inspect, play, seek or download it. The embedded editor cannot submit composition.

The Composition Lab at `/composition` accepts recent Artifact selections or pasted IDs. It exposes gain, fades, duration fitting and optional explicit ducking, preserves original audio by default, and polls only an active Job. Use a result's original MP4 link for native playback or download. For HEVC, the existing compatibility-copy path is available subject to its separate 31-second limit. Longer HEVC results require native HEVC playback support.

## Contract v1

- Time values are integer milliseconds. At 48 kHz one millisecond is exactly 48 samples. Stream timestamps and video length use rational time bases, rounded to the nearest sample with ties to even. The renderer aligns original audio with the video track's start. It pads gaps with silence and clips audio at the end of the picture. A video without original audio starts from silence.
- The music source offset is relative to the start of the decoded audio, up to 180 seconds. Placement is relative to the first picture and must start before the end of the video. `trim` uses the available music once and leaves silence if music runs out. `loop` and `trim_or_loop` cut long music at the picture end and repeat short music. Loop seams use a linear overlap up to 20 ms, capped at one-quarter of the available music. Looping requires at least 40 ms of available audio.
- Original and music gains accept −60 to +12 dB. The original defaults to 0 dB, and music defaults to −16 dB. Preserve the original single combined track or omit it explicitly. Fade durations up to 10 seconds apply to the audible music segment and must fit together within that segment. A nonzero original gain with original preservation disabled is invalid.
- Supply up to 32 ordered, nonoverlapping half-open ducking intervals inside the active music segment. Applies to music only. Each interval accepts −60 to less than 0 dB of reduction and a 5–1000 ms transition at both ends, with a default of 40 ms. Both transitions must fit inside the interval.
- The mixer resamples mono or stereo input to stereo float at 48 kHz. It applies a single gain reduction if the combined peak would exceed 0.79 (about −2 dBFS), then verifies decoded AAC stays within full scale. It records the applied peak reduction. The encoded audio uses 192 kb/s AAC and the MP4 edit list handles encoder priming. Output stream duration must match the target within one sample, with at most 1,024 decoded padding samples (about 21.4 ms).
- The native MP4 copies video packets and validates packet bytes, frame timing, keyframe flags, resolution, aspect ratio, and color properties after muxing. The source track's MP4 display matrix is copied to retain rotation. Stream-copy mismatches fail with a reason. Multi-video inputs and preserved alternate audio tracks are outside v1. The native picture retains its encoding and dimensions.
- Output duration comes from the video track and its verified packet timing.

Hosts can import `SoundtrackRequest`, `SoundtrackPlan` and `compose_soundtrack` from `ig_core.media.soundtrack` without the IG application. Resolve and authorize both Artifact IDs in the host and pass bounded local files with a new destination path.

```python
properties = compose_soundtrack(video_path, music_path, new_mp4_path, request.plan)
```

The optional `check` callback may raise to cancel processing. The shared package returns measured media properties and removes an incomplete destination. The host owns source checksum verification, authorization, temp source cleanup and atomic publication.

## Worker limits and execution

| Limit | Initial supported bound |
| --- | --- |
| Video input | 64 MiB, H.264 or HEVC in MP4, up to 60 seconds and 60 fps |
| Resolution | Each edge up to 1,920 pixels and at most 2,073,600 pixels total |
| Audio input | 40 MiB, WAV or MP3, one mono or stereo track at 8–96 kHz |
| Output | 68 MiB MP4 with copied picture and stereo AAC |
| Temporary files | At most 172 MiB of media per Job during rendering |
| Isolated worker | 768 MiB virtual address cap, 30 CPU seconds and 45 wall seconds |
| Queue | Same RQ and Vercel subscriber as existing Jobs. RQ Job timeout is 600 seconds. |

The isolated worker opens only the two supplied local input files, rejects secondary media access, and applies process limits before loading PyAV. There is no executable FFmpeg dependency. The hosted Python artifact already packages PyAV for inspection and HEVC playback processing. Preview render runtime and effective subscriber memory, deadline and temp capacity remain hosted acceptance checks. See [Vercel function limits](https://vercel.com/docs/functions/limitations) and [Vercel Queues](https://vercel.com/docs/queues).

The host streams bounded private object ranges into temporary files and applies a 40-second elapsed check at each read boundary with the storage client's I/O timeout. Preview object storage, database and queue access stay in the existing deployment. The shared worker is killed on cancellation or timeout. Temporary files are scoped to the work on normal exit, failure and cooperative cancellation. A hard host termination can interrupt cleanup, and deletion of a staged object requires its existing storage receipt and database fence.

A repeated submission with the same idempotency key returns the same Job for the same inputs and plan, and returns 409 for a different plan. Following an uncertain enqueue, resend the same key to dispatch the existing queued Job. The atomic claim and publication fence permit at most one published output even with repeated queue delivery. The worker checks ownership, active membership, pinned source fingerprints and availability before access and again inside publication. It verifies sources with recorded checksums against the actual bytes. Older managed artifacts without a checksum use their immutable locator and available size, and the worker records their computed checksums. Drive inputs require a recorded source checksum. A stale running claim is finalized after 11 minutes on redelivery or by existing cleanup maintenance. To retry a terminal failure, submit a new key with the same Artifact IDs and plan.

Artifact metadata records both source IDs, hashes and sizes, the validated plan/version, engine and codec versions, media properties, output checksum, sizes, render/processing times, available temp space and isolated decoder peak RSS. Relational Artifact lineage identifies both inputs and the producing Job and Execution. Job timestamps measure end-to-end claimed worker time, including publication. Normal source retention applies after the Job is terminal. No migration is required.

## Validation and acceptance

The owner confirmed successful hosted soundtrack composition on Preview commit `c106b0ab778911038e3d8fec41eedd3d9427fde0`. IG#0020 is OWNER_ACCEPTED. Hosted worker timing, resource limits and largest supported inputs remain independently unverified.

Local synthetic fixtures established packet and decoded-frame picture preservation, native aspect/rotation/color handling, range delivery and sample-domain audio checks. The 30-second 1280×720 H.264 fixture used 2,700,019 video bytes and 192,044 music bytes, returned 3,161,843 output bytes, and rendered in 4.5 seconds. The 60-second 1920×1080 HEVC fixture used 817,055 video bytes and 192,044 music bytes, returned 1,738,901 output bytes, and rendered in 8.1 seconds. The launcher reported child peak RSS of approximately 91 MiB and 302 MiB respectively. These fixtures bound duration and resolution locally. Hosted callback performance and largest byte-sized inputs remain to be measured.

For hosted acceptance, sign into the Preview tenant that owns an existing Wan clip with original audio and a Lyria instrumental. Before and after composition, compare both source hashes and verify that the output preserves native picture, has correct producer and input lineage, and plays and seeks over authenticated ranges. Listen for both source audio and music, transitions and the explicitly specified duck. Record Job timestamps, composition metadata and storage byte counts. Check the Execution's absence of provider/model selection and verify provider usage remains unchanged. This test needs only existing Artifacts.
