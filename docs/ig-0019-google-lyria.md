# IG#0019 — Music generation and Google Lyria 3.5

IG exposes music through `POST /v2/media/generations` as the `text_to_music` operation under `media_type: "audio"`. The speech operation and existing speech jobs retain their controls. SandcastleV2 can use the API with its existing delegated identity and idempotency key, or import the request, capabilities, adapter and result from `ig-core` directly. The host application owns credentials, authorization, scheduling and private storage when it uses the package directly. CastleWorld retains creative decisions, timing and artifact selection. [Sandcastle integration boundary](https://github.com/ywptr/sandcastle/blob/master/docs/v2/ig-media-workflow-integration.md)

## Gemini Developer API contract

| Contract | IG implementation |
| --- | --- |
| Provider and model | Google `lyria-3.5`, the full-song model |
| Request | `POST https://generativelanguage.googleapis.com/v1beta/interactions`, JSON, `Api-Revision: 2026-05-20`, `x-goog-api-key` |
| Request body | `model`, string `input`, `store: false` and optional audio `response_format` |
| MP3 | Omit `response_format` for the documented default. Accept `audio/mpeg` or `audio/mp3` and serve as `audio/mpeg`. |
| WAV | Set `response_format` to `{"type":"audio","mime_type":"audio/wav"}`. Validate native PCM WAV and serve as `audio/wav`. |
| Response | One inline Base64 audio block in `steps[].content[]` from a `model_output` step. Text blocks can accompany audio. Interaction ID and usage counters are recorded when returned. |
| Execution | One synchronous, non-streaming interaction. The general API offers stored background interactions, and Google’s Lyria 3.5 guide documents synchronous generation. Background execution and retrieval of an interrupted Lyria call are unverified. |
| Price | Published US list price of $0.08 per full song, with no free API tier. IG records an estimate and any provider usage counters. Project billing records establish the actual charge. |

Sources checked 2026-12-09. [Music guide](https://ai.google.dev/gemini-api/docs/music-generation), [Interactions overview](https://ai.google.dev/gemini-api/docs/interactions-overview), [Interactions response types](https://ai.google.dev/api/interactions-api-v1), [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing/#lyria-3-5)

## Controls and provider setup

`MusicOptions` accepts `instrumental` (default `true`), optional `duration_seconds`, `mood`, `style`, `structure`, `lyrics` and `output_format`. Lyria receives natural-language instructions. Instrumental mode explicitly excludes singing, spoken words and vocal accompaniment. Listen to the result before accepting it as instrumental. Song mode supports creator lyrics and suggestions for the arrangement. The Lyria adapter accepts target guidance from 1–180 seconds as an IG validation bound. Actual duration depends on the returned audio. BPM, key, instrumentation and timestamps can be included in the description. Lyrics require song mode. References, speech controls, provider parameters and structured BPM or key fields are rejected.

Tenant Settings → AI Providers → Google → Audio models uses the existing encrypted `api_key`. Enable Lyria 3.5 for the tenant and optionally select it as the default audio model for Google. Saving an empty key input retains the current credential. Replacement updates the shared Google key, so verify image access for a replacement project as well. An existing Gemini image credential uses the same host and API-key header, while its project access, quotas and billing for music need verification. Model discovery reports local configuration and eligibility. [Gemini API key setup](https://ai.google.dev/gemini-api/docs/api-key)

Generation Lab exposes Speech and Music within Audio. Music uses the model catalog for composition options, target duration, format, provider and model choices. Job status and authorized playback use the existing generation feed. The result displays measured duration and a download link.

## Execution and artifact handling

- RQ and Vercel Queue deliver the same durable Job. The worker commits its atomic claim, checks authorization and tenant model policy, and commits a submission marker immediately before the provider call. The adapter issues one POST with redirects disabled.
- The adapter uses a 5-second connect timeout, 110-second read-idle limit and a 150-second elapsed check during response reads. The worker host provides the hard deadline, including time for database and artifact I/O. RQ uses 600 seconds. Verify the deployed Vercel subscriber has the 300-second Fluid Compute budget. [Vercel function limits](https://vercel.com/docs/functions/limitations), [Vercel Queues](https://vercel.com/docs/queues)
- Cancellation before the submission marker prevents the call. In-flight cancellation fences publication. Google may complete and bill the synchronous request after cancellation or timeout. Redelivery can finalize a stale claim after 11 minutes. The existing maintenance pass also reconciles stale music jobs when scheduled. Both paths preserve the original Job and Execution and never submit another generation. For unscheduled local or Preview recovery, run `recover_stale_music` from `app.jobs.music_lifecycle` with a session connected to the intended database. Use Execution phase, timestamp, any interaction ID and Google usage records to reconcile uncertain outcomes before approving another request.
- Output is limited to 40 MiB decoded audio and its Base64 equivalent plus 128 KiB of JSON overhead. IG requires exactly one inline audio block, validates Base64 and checks RIFF/PCM lengths or MPEG Layer III frame boundaries and declared frame counts. MP3 duration comes from frame timing and can include encoder padding. Truncation at an exact frame boundary in an MP3 without an original frame count is indistinguishable from a shorter valid track.
- IG stores the original bytes and SHA-256, measured duration, format, codec, sample rate, channels, requested preferences, model, and an optional bounded provider text result of up to 8,192 characters. Job input retains creator lyrics for authorized access. Artifact provenance links to the Job and Execution. The original is served through authenticated byte-range delivery. Reuse is by authorized Artifact ID in consumers and operations that accept an audio input.
- Google errors are mapped to sanitized access, quota, moderation, invalid audio and uncertain-submission results. Execution metadata records bounded billing evidence without raw provider bodies. A confirmed response is checkpointed before private Artifact publication. Storage or worker interruption after this checkpoint may leave the original unrecoverable. IG reports that publication was interrupted.

## Preview release and acceptance

Preview deployed at `de4dbad85b48bf892619b993694cd8c93df4ac02` and the owner confirmed live Lyria generation. The detailed instrumental listening and billing checks and separate vocal acceptance below remain unverified.

The reviewed baseline is `d89b74159f5f24e4da7a8d4bf12cc61ae1c61a15` on `vercel-preview`. IG#0018 retains its own hosted acceptance. IG#0019 changes `ig-core` to `0.4.0`; the API and queue subscriber use the same locked package path. The current Job, Execution, provider configuration and Artifact schemas cover this release. No migration is required.

1. For the owner-approved release, confirm the reviewed commit is a descendant of the current `vercel-preview` head and advance the branch by fast-forward. Confirm `NEXUS_TENANCY_MODE=legacy` and the branch-scoped `VERCEL_FORCE_NO_BUILD_CACHE` setting in the connected IG Preview project. Verify the READY deployment matches the pushed commit and that `ig-rust.vercel.app` resolves to it. Inspect the build logs for cache bypass, the `ig-core==0.4.0` lockfile install, both services and the `ig-jobs` subscriber. Confirm the Preview queue, database and Blob scope before live acceptance.
2. Before any billable call, verify the intended Preview tenant’s Gemini project in Google AI Studio and Cloud Billing. Confirm supported regional access, active billing, model availability and quota. Confirm the tenant’s Google key is on that project and keep it in encrypted provider settings. Verify Lyria appears enabled for Music and the Google image defaults are intact. [Regions](https://ai.google.dev/gemini-api/docs/available-regions), [Gemini setup and billing](https://aistudio.google.com/docs/get-started)
3. With explicit operator approval for one generation, use the instrumental request below. Record Job and Execution IDs, provider/model, actual duration, playback and a download SHA-256 comparison against the stored Artifact. Listen for singing, speech and vocal accompaniment. Inspect the billing record and retain only sanitized evidence. Close the instrumental acceptance only after checking these results. If the submission is uncertain, reconcile billing and the original Job before approving any new call.
4. Run the separate song request only with separate operator approval. Verify vocals, intelligibility, alignment with the creator lyrics and structure, actual duration, playback, integrity and usage.

### Instrumental acceptance request

```json
{
  "media_type": "audio",
  "operation": "text_to_music",
  "intent": {
    "description": "Compose an original cinematic background score with gentle piano and warm strings. Start quietly, build with restrained strings, and resolve with a soft piano ending."
  },
  "output": {"instrumental": true, "duration_seconds": 60, "output_format": "mp3"},
  "selection_policy": {"mode": "LOCKED", "candidates": [{"provider": "google", "model": "lyria-3.5"}]}
}
```

### Separate vocal acceptance request

```json
{
  "media_type": "audio",
  "operation": "text_to_music",
  "intent": {"description": "A gentle original chamber-pop song with a clear lead vocal, piano and quiet strings."},
  "output": {
    "instrumental": false,
    "duration_seconds": 60,
    "output_format": "mp3",
    "structure": "Piano intro, one verse, a short refrain, and an instrumental ending.",
    "lyrics": "[Verse]\nA lantern wakes beside the bay\nWe follow where the lights have swayed\n[Refrain]\nCarry the light across the blue\nI will bring the morning home to you"
  },
  "selection_policy": {"mode": "LOCKED", "candidates": [{"provider": "google", "model": "lyria-3.5"}]}
}
```

## Licensing and scope

Google documents SynthID on generated music. IG serves unchanged originals and labels playback as AI-generated. Google’s terms say it does not claim ownership of generated original content and may generate similar output for others. Review the API and Gemini terms for applicable rights, age and region requirements, inputs such as creator-provided lyrics, and CastleWorld’s intended commercial distribution and downstream API use. The terms include restrictions relevant to offering substantially equivalent APIs and to making copies or distributing returned content. The technical acceptance provides no rights clearance. [Google API terms](https://developers.google.com/terms), [Gemini additional terms](https://ai.google.dev/gemini-api/terms), [Lyria safety and watermarking](https://ai.google.dev/gemini-api/docs/music-generation#limitations)

Initial support covers single-turn text-to-music. Hosted latency, account eligibility, audio structure and vocal compliance remain acceptance checks. Synchronous `store: false` avoids retained interaction state for retrieval under the API contract. Google’s Paid Services terms separately describe limited safety logging. Image conditioning, music editing, additional providers and deterministic duration fitting or soundtrack assembly remain deferred. [Interactions retention](https://ai.google.dev/gemini-api/docs/interactions-overview#data-storage-retention), [Paid Services terms](https://ai.google.dev/gemini-api/terms#data-use-paid)
