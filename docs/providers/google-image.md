# Google Gemini image provider

Provider ID: `google`. Default image model: `gemini-3.1-flash-lite-image` (display name
Gemini 3.1 Flash-Lite Image). IG positions it as an economical option for thumbnail,
draft and preview imagery. The `thumbnail` use-case tag participates in generic
[purpose routing](../media-routing.md). Draft/preview remain descriptive tags;
ranking, cost estimation and post-failure fallback are not implemented.
`gemini-3.1-flash-image` is also registered for multi-reference generation.
Select it explicitly in Hard mode or through a locked model policy. Tenants
with a restricted list can enable it under the existing Google image settings.
[Reference contract and model limits](../ig-0024a-image-references.md)

## Tenant configuration

Configure Google through [Tenant Settings → AI Providers](../tenant-settings.md#configure-a-provider).
The operational CLI uses the same configuration service.

```bash
python scripts/configure-tenant-provider.py --tenant-slug <tenant-slug> --provider google
```

Supply tenant credentials through its existing credential prompt:

```json
{"api_key": "<google-gemini-api-key>"}
```

Non-secret configuration:

```json
{"default_models": {"image": "gemini-3.1-flash-lite-image"}}
```

Credentials use the existing encrypted tenant-provider store. There is no global
Google API-key variable or Google-specific configuration script. No base URL is
required; this adapter uses the direct Gemini Developer API, not Vertex AI.

Google model selection is explicit hard-mode model → tenant `default_models.image`
→ legacy `default_model` → adapter default. Unknown models fail locally without a
provider call. OpenAI retains its existing `default_model` policy unchanged.

General image generation retains OpenAI when available, including when both
providers are configured. Google-only tenants can use Google automatically in
easy/medium. `output.purpose: "thumbnail"` prefers a compatible available model
tagged for thumbnails, currently this model; otherwise it falls back to the normal
image route. Explicit hard-mode selection always wins. Purpose never changes
quality, style or aspect ratio. No automatic fallback occurs after provider failure.

## Generic API request

```json
{
  "media_type": "image",
  "interface_level": "hard",
  "intent": {"description": "A simple lighthouse illustration, clear silhouette"},
  "output": {"aspect_ratio": "1:1", "quality": "draft", "count": 1},
  "advanced": {"provider": "google", "model": "gemini-3.1-flash-lite-image"}
}
```

Send this to `POST /v2/media/generations`. Its normal image `request_id` follows
the existing ImageRequest compatibility projection and image Job/Execution path.
Poll `GET /v1/images/{request_id}` until completed/failed; retrieve completed content
at `GET /v1/images/{request_id}/content`. Existing Artifact APIs also remain usable.
Google is automatically listed by `GET /v2/media/capabilities`; discovery neither
decrypts credentials nor contacts Google and does not guarantee runtime model access.
The model supports easy/medium/hard; explicit provider/model selection remains
hard-only. IG persists the selected provider/model before enqueue.

Supported controls:

- Text-to-image, one output, `strategy: single`.
- Common IG image ratios: `2:3`, `4:5`, `1:1`, `16:9`. Other image ratios remain rejected.
- Existing semantic styles: auto, photoreal, anime, 3d, painterly, illustration,
  comic and cinematic. Auto adds no style instruction.
- Single canvas or one four-panel image using existing generic panel semantics.
- Flash-Lite accepts zero or one reference. Flash Image accepts zero to 14
  ordered references. PNG, JPEG and WebP are supported up to 10 MiB per image
  and 12 MiB combined. Every role and strength is expressed through prompt
  guidance. IG checks tenant and user access before reading private Artifact bytes
  and sends those bytes inline.
- Fixed 1K output tier (`1k` in discovery). Draft asks for a simpler composition,
  standard adds no quality instruction, and high asks for greater care/detail.
  They do not select different resolutions, pricing tiers or thinking settings.
  There is no new generic image resolution selector.

## Adapter boundary and failure behavior

`packages/ig-core/ig_core/providers/google/image.py` owns endpoint/authentication, JSON
translation, inline reference encoding, response candidate/part parsing, MIME
decoding and provider metadata sanitization. It uses the existing `requests`
dependency and the documented synchronous `generateContent` API. Google now also
documents Interactions; IG deliberately uses a stateless single-turn exchange.

One candidate and one image are requested. Text/thought content is not persisted.
A blocked, incomplete, missing, malformed or multiple-image response fails cleanly;
IG does not automatically submit a replacement generation. Only allowlisted numeric
usage and a bounded request identifier are retained alongside generic provenance.
Raw responses, API keys, request headers and generated prose are not retained.

HTTP uses connect/read timeouts of 5/90 seconds, no redirects and no automatic
retries, plus a 120-second response deadline checked between chunks (a blocking
read is still bounded by the read timeout). Response reads are incremental and
capped at 24 MiB; decoded PNG/JPEG/WebP
outputs are capped at 16 MiB and checked for matching file signatures. Bytes are
persisted through existing image Artifact storage with a MIME-matching extension.
These are bounded buffered reads, not streaming-to-storage. Image generation keeps
the existing synchronous worker/crash semantics; a timeout can remain ambiguous
after a billable provider submission. The existing synchronous image path can
also hold its read transaction across the provider call. A worker-side reference
failure marks both the Job and its legacy ImageRequest projection as failed.

## Manual smoke test — billable, not run automatically

1. Configure/enable Google for a test tenant using the generic tool above. Do not
   put credentials in source, logs, shell history or the generation request.
2. Authenticate as an ordinary member on that tenant's hostname. Check discovery
   shows Google configured/enabled/available and the expected default model.
3. Submit the generic request above once. Keep one output, 1:1 and draft/default
   quality, with no references. Every quality profile uses the same 1K tier.
4. Follow its request ID through the existing image endpoints. Verify one completed
   Artifact, correct tenant/user, provider/model provenance and usable image bytes.
5. If submission times out or fails ambiguously, inspect the Job before considering
   a manual retry; do not assume no billable generation occurred.

## Sources and future models

- [Google model documentation](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite-image)
- [Generate Content API reference](https://aistudio.google.com/api-reference/generate-content/generate-content)
- [Image configuration and response reference](https://aistudio.google.com/api-reference/generate-content)
- [Generate Content image guide](https://ai.google.dev/gemini-api/docs/generate-content/image-generation?hl=en)

Future Google models can extend the adapter's model metadata and model-specific
capability handling. Nano Banana 2.1 is not registered in this task. Broader
resolution support and different reference limits require explicit validation and
tests, even if the underlying HTTP API is shared. There is no Google Search
grounding, conversational editing, native safety/thinking UI or Gemini video here.
