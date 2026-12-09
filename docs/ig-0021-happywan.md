# IG#0021 — Alibaba HappyWan

IG registers `happywan` and `happywan-prime` under the existing `alibaba` provider. Each request is one Model Studio task with an explicit integer duration of 2–45 seconds. The untouched IG duration remains five seconds. Both models are opt-in in Tenant Settings. The existing Wan 3.0 default, explicit tenant preferences, and Seedance Flash automatic routing retain their existing behavior. Prime offers the same generation controls with Alibaba's faster execution tier.

Enable the desired models under Tenant Settings → AI Providers → Alibaba → Video. Use the existing encrypted Model Studio API key and a matching regional workspace HTTPS origin. Select Alibaba and the model explicitly in Generation Lab Hard mode, or set a tenant video default after enablement. Confirm that the exact model ID is available in the account and region in Model Studio. [API reference](https://www.alibabacloud.com/help/en/model-studio/happywan-video-generation-api-reference)

## Supported requests

| Input | IG roles and wire behavior |
| --- | --- |
| Text | Prompt only. Sends `reference_task_type: auto`. |
| First frame, last frame, or both | `first_frame` and/or `last_frame`, one each. Sends `auto` with `ratio: adaptive`. Leave the aspect ratio out of the IG request. |
| Reference images | One to eight ordered image Artifacts. Use `reference`, `character`, `outfit`, `style`, `pose`, `composition`, `environment`, or `previous_output`. All translate to `reference_image` with `reference_task_type: reference`. In a prompt, `Image 1` means the first reference image in submitted order. Generation Lab compiles image mentions to the same numbering. |

Text and reference modes expose 21:9, 16:9, 4:3, 1:1, 3:4 and 9:16. All supported modes expose 480p, 720p and 1080p with optional native audio and MP4 output. Alibaba's documented output is H.264 at a default 24 fps. Frame roles form a separate input group from reference-image roles. The initial private Base64 path accepts PNG, JPEG and WebP up to 1 MiB each, with dimension and aspect limits of 240–8,000 pixels per side and at most 8:1. The eight-image cap keeps the inline payload to about 10.7 MiB of Base64 before JSON overhead. Images are resolved by tenant and user. Alibaba also documents reference video, reference audio, editing and extension. These modes remain deferred until IG has suitable typed inputs and private delivery. [Input and output contract](https://www.alibabacloud.com/help/en/model-studio/happywan-video-generation-api-reference)

Use `POST /v2/media/generations` with `media_type: "video"` and a locked `alibaba` model selection. The optional generic `duration_seconds` on video workflow steps and workflow preset submissions is forwarded through the same model validation. A 45-second request remains 45 in Job input, the saved task checkpoint and the Alibaba request. Switching to a model with a shorter range leaves the entered value visible and produces a validation error. The Python integration client forwards video output options without imposing a duration cap.

## Execution and media handling

The shared Alibaba adapter submits once with `X-DashScope-Async: enable` and polls the saved task ID on its workspace origin. PENDING and RUNNING continue through the existing durable queue. FAILED, CANCELED and UNKNOWN end that operation. Recovery and duplicate delivery reuse the saved task. An ambiguous POST remains fenced against resubmission. IG cancellation fences output publication. An accepted provider task can continue upstream. Alibaba documents 24-hour availability for the task query and result URL. IG retains its existing configurable overall deadline (two hours by default) and poll cadence (30 seconds by default). [Task API](https://www.alibabacloud.com/help/en/model-studio/happywan-video-generation-api-reference)

The existing ingestion limits are 100 MiB and a 60-second elapsed download budget, with a five-second connect and ten-second read-idle timeout. At 45 seconds, 100 MiB corresponds to roughly 18.6 Mb/s average combined bitrate. The capped download, the existing worker's in-memory byte handling and the isolated metadata and contact-sheet decoder apply without a schema migration. Output bytes, including native audio, stay intact in private storage. IG records the requested duration and resolution separately from provider usage and independently measured duration, dimensions, FPS and SHA-256. Execution and Artifact provenance link the producing Job and task. The existing authenticated byte-range route supports playback and seeking.

Local 45-second H.264/AAC fixtures cover 854×480, 1280×720 and 1920×1080. Separate bitrate-controlled fixtures measured 12.0, 23.3 and 46.0 MB at the three resolutions. Each produced a six-frame contact sheet, with local elapsed times of 1.43, 0.68 and 0.87 seconds. The 480p integration fixture passed the mock provider Job, same-task continuation, Artifact ingestion, authenticated range seeking, contact sheet and soundtrack composition. HappyWan outputs can use IG#0020 with its existing size, duration and dimension bounds. Some 1080p aspect presets can exceed its pixel or edge limits. Account-specific output size, queue runtime and the actual downloaded bitrates remain hosted acceptance measurements.

## Singapore list-price evidence

| Model | 480p | 720p | 1080p |
| --- | ---: | ---: | ---: |
| HappyWan | $0.05/s | $0.10/s | $0.20/s |
| HappyWan Prime | $0.068/s | $0.14/s | $0.28/s |

IG records an output-only list estimate when the Singapore response supplies output duration and resolution and reports no reference-video duration. The provider invoice is authoritative. Alibaba also bills reference-video input under its published rules. Check the account, region, quota and expected price separately for each acceptance request. [Standard pricing](https://www.alibabacloud.com/help/en/model-studio/happywan) and [Prime pricing](https://www.alibabacloud.com/help/en/model-studio/happywan-prime)

| Approval | Proposed Preview test | Singapore list estimate |
| --- | --- | ---: |
| A | Standard, text to video, 5 seconds, 480p | $0.25 |
| B | Standard, text to video, native 45 seconds, 480p | $2.25 |
| C | Standard, 5 seconds at 480p, first/last frames or ordered references | $0.25 |
| D | Prime, 5 seconds at 480p | $0.34 |

For each approved test, confirm one provider task, the requested and measured duration, requested and actual resolution, output integrity, metadata, contact sheet, playback and seeking. Inspect the task and billing records before any retry of an uncertain submission.
