# ig-core

`ig-core` is IG's internal Python package for reusable AI media and structured text generation. It
contains media request contracts, technical capabilities, model catalogs, validation,
OpenAI and Google image adapters, and the Alibaba video adapter. It also provides
provider operation outcomes, bounded media inspection, deterministic preview
processing, and a protocol for storing and streaming artifact bytes.

The embedding application supplies provider selection, credentials, endpoints and
authorized reference bytes. IG owns tenant policy, credential storage, authentication,
HTTP routes, database records, artifact authorization, state transitions and queue delivery.

## Basic usage

Install the wheel into a Python 3.11+ environment. IG's repo uses Python 3.13.
The example validates an image request locally and makes no provider calls.

```python
from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.validation import validate_media_request, validate_model_capabilities
from ig_core.providers.openai.models import DEFAULT_OPENAI_MODEL, OPENAI_IMAGE_MODELS

request = MediaGenerationRequest(
    media_type="image", intent={"description": "A lighthouse at dusk"}
)
metadata = OPENAI_IMAGE_MODELS[DEFAULT_OPENAI_MODEL].metadata
validate_media_request(request)
validate_model_capabilities(request, metadata)
print(metadata.id, metadata.technical.operations)
```

For execution, use a concrete adapter with trusted `ProviderRuntimeConfig` and
pass a `ResolvedImageRequest` or `ResolvedVideoRequest`. Reference IDs are opaque
to core. The caller resolves them to authorized bytes and controls where results
are persisted. Keep credentials and endpoints in trusted application configuration.

From the repository root, build with `uv build --wheel packages/ig-core`.
Install the resulting wheel into the consumer's environment. The IG backend
pins `ig-core==0.13.0` to the checkout's package directory in `uv.lock`.
For the private wheel checksum and exact source pin, see
[IG#0026C release and upgrade](../../docs/ig-0026c-structured-text-capacity.md).
Use the [local dependency sync procedure](../../docs/local-development.md#sync-extracted-python-packages)
after package source changes. The package wheel gate imports the speech interface
and adapter from site-packages outside the checkout. It also exercises the
structured text adapter against mocked OpenAI Responses and a loopback
endpoint using the actual OpenAI SDK and HTTP transport.

## Runtime dependencies

| Dependency | Purpose |
| --- | --- |
| Pydantic | Request and capability contracts |
| OpenAI SDK | OpenAI image generation, editing and structured text transport |
| Requests | Google image and Alibaba video HTTP transport |
| Pillow | Bounded image inspection and preview rendering |
| PyAV | Video inspection and sampled frames for previews |

The isolated video decoder worker requires POSIX process and resource limits.

## Consumers and stability

IG uses the same core primitives for centralized generation and service APIs.
Sandcastle V2 may embed core for capabilities, validation and provider execution
while keeping its own story, scene and domain reasoning, or call the IG service
for managed execution. See the [architecture and dependency audit](../../docs/ig-core-architecture.md).
This is an internal package with no public compatibility promise.

## Speech generation

`ig_core.media.speech.SpeechGenerationRequest` is a serializable speech request. Select a provider/model from its catalog, then supply an opaque voice ID and supported output format. `SpeechProvider` is the synchronous adapter protocol. The bundled `OpenAISpeechProvider` returns a bounded audio `ArtifactPayload` that a consumer can store under its own Artifact identity.

To add another speech provider, advertise a `text_to_speech` model with `SpeechCapabilities`, implement `from_config` and `synthesize`, and normalize upstream errors as `SpeechProviderError`. The caller owns selection, credentials, storage, and Job state. Workflow plans bind the resulting audio by Artifact ID. The provider does not need to know about creative voice profiles or workflow state.

OpenAI's `gpt-4o-mini-tts` Speech API model and formats were verified on November 20, 2026. The model is catalogued with a January 6, 2027 sunset. [Speech API reference](https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create) · [OpenAI deprecations](https://developers.openai.com/api/docs/deprecations)

### Compatibility note

The optional `selection_policy` field on media requests and workflow steps and the contracts in `ig_core.media.selection` are additive. Existing request bodies and workflow plans remain valid. A standalone consumer can serialize candidates, policies, results, and snapshots without importing IG. Version `0.2.0` includes the speech interface and adapters, Kling video and model selection contracts.

## Music generation

Use `MediaGenerationRequest` with `media_type="audio"`, `operation="text_to_music"`
and the `MusicOptions` output fields. Music defaults to instrumental and accepts
prompt-guided duration and structure. Vocal requests can supply original lyrics.

A direct consumer can validate its selection against `GoogleMusicProvider.CAPABILITIES`
and resolve a `MusicGenerationRequest` through `resolve_model_music`. The selected
adapter accepts `ProviderRuntimeConfig` with the Google Gemini API key and returns
a `Completed` result with an inspected `ArtifactPayload`. The caller owns durable
submission fencing, cancellation, billing reconciliation and storage. Lyria 3.5
uses a paid synchronous request.

## Deterministic soundtrack processing

`ig_core.media.soundtrack` exports the v1 `SoundtrackRequest` and `SoundtrackPlan` contracts and `compose_soundtrack`. Pass two authorized, resolved local files and a new MP4 destination path. The function uses the packaged PyAV codecs in an isolated subprocess. It returns measured media properties, preserves a supported H.264 or HEVC picture stream and writes a stereo AAC mix. The host owns Artifact access, staging, persistence and lineage. See [contract and supported bounds](../../docs/ig-0020-soundtrack-composition.md).

## Structured text generation

Import `TextGenerationRequest`, `TextGenerationResult`, `TextGenerationUsage`,
`TextGenerationProvider`, `TextGenerationError`, and `TextGenerationErrorCode`
from `ig_core.text`. Construct
`ig_core.providers.openai.text.OpenAITextGenerationProvider` with a trusted
`ig_core.providers.runtime.ProviderRuntimeConfig` containing provider
`"openai"`, an API key, and an explicit Responses model such as
`gpt-6-luna`. Supply a caller-defined Pydantic v2 model as
`output_schema`. The synchronous `generate(request)` call returns the
validated model instance as `result.data` and provider, model, response ID,
and token usage metadata.

Explicit output budgets range from 16 to 128,000 in 0.13.0. The adapter
enforces declared bounds for catalogued model IDs and submits the exact budget.
Other explicit model IDs use the package bounds and provider validation.
The defaults are 1,024 tokens and 30 seconds, with a 60-second provider I/O
ceiling. Output usage includes reasoning and other non-visible generated tokens.

From 0.12.0, `TextGenerationError.diagnostics` can carry a
`TextGenerationFailureStage`, available provider usage and identifiers, and
bounded `TextValidationIssue` entries. These types live in `ig_core.text`.
Existing handlers can continue branching on `error.code`, and
`str(error)` still returns the category. See [IG#0026B release and migration](../../docs/ig-0026b-structured-text-diagnostics.md).

See [IG#0026 structured text](../../docs/ig-0026-structured-text.md) for a
complete invocation, wheel installation, supported schema subset, execution
limits, and error handling.


## Capability resolution

Direct consumers can call `evaluate_models`, `resolve_model_selection`, and
`plan_media_capabilities` from `ig_core.media.resolver`. Supply model metadata,
host availability and authorized `ReferenceMetadata` from `ig_core.media.technical`.
The resolver uses the same validation and selection policy as IG and performs no
provider or storage requests. See the [standalone example and resolver
contract](../../docs/ig-0024e1-capability-resolver.md).

For text model discovery, enablement and default resolution, see
[IG#0026A](../../docs/ig-0026a-text-generation-lab.md). Trusted callers can
continue to supply an explicit runtime model and a caller-owned Pydantic schema.
