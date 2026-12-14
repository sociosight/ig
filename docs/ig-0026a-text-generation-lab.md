# IG#0026A — Text model governance and Generation Lab

`ig-core` owns the model catalog, recommended default, technical compatibility,
provider execution and validation. IG owns tenant membership, the model allowlist,
default overrides, credential storage and request admission. CastleWorld can
adopt the same Python resolver while owning its creator workflows, prompts,
schemas and economic policy.

## Models and resolution

| Provider | Model ID | Native Structured Outputs | IG output token bounds | Recommendation |
| --- | --- | --- | --- | --- |
| OpenAI | `gpt-6-luna` | Yes, Responses API | 16–128,000 | Default when enabled and no application default is set |
| OpenAI | `gpt-6.1-terra` | Yes, Responses API | 16–128,000 | Enable and select explicitly or set as the application default |

Both entries declare the `text_generation` operation. The provider documents a
128,000 output-token ceiling for each. IG Core 0.13.0 exposes the documented
maximums in `OPENAI_TEXT_MODELS` and uses the Responses minimum of 16.
The caller's budget includes reasoning tokens. Both entries are currently
listed without a sunset date in the model reference.
[GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)
[GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra)

The resolver selects the explicit model, application default or recommendation
in that order. A disabled, unavailable, unregistered or incompatible choice
ends selection even if another model is eligible. An explicit compatible model
can still be selected when the default is unavailable. Reported availability is
local configuration and lifecycle state. Provider account access, quota and
billing are evaluated separately by the host or provider.

## Python contract and installation

Use Python 3.11 or newer. Install the current private wheel in the consumer's
environment. [IG#0026C release and upgrade](ig-0026c-structured-text-capacity.md)

| Public import path | Exports |
| --- | --- |
| `ig_core.text_models` | `TextModelMetadata`, `TextModelAvailability`, `TextRequirements`, `evaluate_text_models`, `resolve_text_model` |
| `ig_core.providers.openai.text_models` | `OPENAI_TEXT_MODELS` |
| `ig_core.media.selection` | `ModelCandidate`, `ModelEligibility`, `EligibilityReason`, `CapabilityConstraint`, `ModelSelectionResult` |
| `ig_core.text` | `TextGenerationRequest`, `TextGenerationResult`, `TextGenerationUsage`, `TextGenerationProvider`, `TextGenerationError`, `TextGenerationErrorCode` |
| `ig_core.providers.runtime` | `ProviderRuntimeConfig` |
| `ig_core.providers.openai.text` | `OpenAITextGenerationProvider` |

The host supplies its authorized model set via `TextModelAvailability`. The
host also supplies configuration, provider and model enablement, and any
availability restriction. Technical requirements are operation, native
Structured Outputs, and the optional output-token budget. The evaluation keeps
technical compatibility separate from configured, enabled, available and
eligible states. An optional `as_of` date controls lifecycle evaluation.

Structured reason codes include `MODEL_UNREGISTERED`,
`OPERATION_UNSUPPORTED`, `STRUCTURED_OUTPUT_UNSUPPORTED`,
`OUTPUT_TOKENS_UNSUPPORTED`, `PROVIDER_NOT_CONFIGURED`, `PROVIDER_DISABLED`,
`MODEL_DISABLED`, `MODEL_UNAVAILABLE` and `MODEL_SUNSET`. Selection can also
report `AMBIGUOUS_MODEL`, `AMBIGUOUS_RECOMMENDATION` or `NO_RECOMMENDATION`.
Constraint fields on technical reasons can include the requested value,
supported values or bounds. `ModelSelectionResult.fallback_used` is always false
for this resolver.

The following example evaluates a trusted host allowlist without provider I/O.

```python
from ig_core.media.selection import ModelCandidate
from ig_core.providers.openai.text_models import OPENAI_TEXT_MODELS
from ig_core.text_models import TextModelAvailability, TextRequirements, evaluate_text_models, resolve_text_model

allowed = {"gpt-6-luna", "gpt-6.1-terra"}
models = tuple(
    TextModelAvailability(metadata=model, configured=True, enabled=model.id in allowed)
    for model in OPENAI_TEXT_MODELS
)
requirements = TextRequirements(max_output_tokens=1024)
eligible = [item.candidate.model for item in evaluate_text_models(models, requirements) if item.eligible]
assert eligible == ["gpt-6-luna", "gpt-6.1-terra"]
selection = resolve_text_model(
    models, requirements, default=ModelCandidate(provider="openai", model="gpt-6.1-terra")
)
assert selection.selected and selection.selected.model == "gpt-6.1-terra"
```

After checking `selection.selected`, use its provider and model in
`ProviderRuntimeConfig` with a server-owned key. Pass your caller-owned Pydantic
schema and trusted prompt template via
[the existing structured text contract](ig-0026-structured-text.md). The
explicit runtime interface remains available to trusted callers with their own
model governance.

## Tenant Settings and Text Lab

Tenant administrators use **Tenant Settings → AI Providers → OpenAI → Text
models** to opt in to each model and optionally save a default. Policy is stored
in the existing provider settings under `enabled_models.text` and
`default_models.text`. Existing tenants begin with an empty text allowlist.
When no override is saved, enabling only Terra permits explicit Terra requests
while the default remains Luna and is rejected. Disabling a configured default
preserves the override and blocks default requests. The existing encrypted OpenAI
key also serves text and there is no database migration.

Authenticated interactive tenant members open **Generate → Text**. The model
selector, schema choices, and token and timeout controls come from the tenant's
technical capabilities. Switching a model keeps the draft and advanced settings.
A value outside the new model's limits blocks submission with an explanation.
A successful result includes the output, model and available token metadata,
with copy and TXT or JSON download. Output is rendered as literal content.

## HTTP contract

| Endpoint | Response |
| --- | --- |
| `GET /v2/text/capabilities` | Tenant-eligible model metadata, effective default and any default rejection reasons, execution limits, output modes and example schemas |
| `POST /v2/text/generations` | Synchronous result or sanitized error with a stable `detail.code`. Requires a printable 1–128 character `Idempotency-Key`. |

Submission fields are `task_instructions`, optional `user_input`, optional
`model`, `mode` (`text` or `json`), `schema_id` for JSON only (`summary` or
`checklist`), `max_output_tokens` and `timeout_seconds`. Plain text unwraps the
validated `text` field of a server-owned schema. JSON returns the validated
object. Unknown fields are rejected. The JSON document is limited to 256 KiB.
Task instructions are limited to 4,096 UTF-8 bytes and context to 28,656 bytes.
The default budget is 1,024 output tokens. Explicit budgets follow the model
bounds supplied by capabilities. Text Lab rejects an unsupported budget as
`invalid_request` with `OUTPUT_TOKENS_UNSUPPORTED` in the decision reasons.
Provider I/O has a
1–45 second timeout, default 30 seconds. The 45-second cap leaves time for
admission and response on Preview's Vercel Functions. [Function duration](https://vercel.com/docs/functions/configuring-functions/duration)

A completed response includes `status`, `mode`, `schema_id`, `output`,
`provider`, `requested_model`, `actual_model`, `response_id`, `usage` and
`elapsed_ms`. Usage includes normalized input, output, total, cached input and
reasoning counts. Unknown values use JSON `null`. Policy rejections use
`model_unavailable` and may include structured `reasons` in `detail`. Core
provider error codes are preserved.

The task and context enter only the user message. IG supplies the developer
message and the selected schema. The provider uses strict Structured Outputs
and local validation, with `store=false`, zero automatic retries and no model
fallback. The authenticated API returns `Cache-Control: no-store`. IG creates
no text Job, Artifact or history. OpenAI's applicable retention controls still
apply. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

The browser blocks concurrent submits and generates one idempotency key per
submission. A warm backend process permits one active generation per tenant
member and eight overall. It remembers completed, failed and uncertain
submission keys for five minutes using up to 2,048 reserved or recent entries.
Only hashed keys and tenant/actor scope are retained. This protection is
process-local. A restart or an invocation on another instance can bypass it.
There is no cross-instance usage ledger or budget enforcement for synchronous
text in this release. A timeout or interrupted response can leave a billable
execution and is never retried automatically.

## Hosted acceptance

Run these on the released Preview with an authorized test tenant and synthetic
inputs. The paid cases A–C each require separate authorization. Record model,
response ID, usage and result status without recording private task content.

| Case | Setup and expected result |
| --- | --- |
| A | Enable Luna, clear the override and generate plain text for “Write one sentence about a lighthouse”. Verify recommended model, text, usage and copy/TXT download. |
| B | Keep Luna as default and choose Summary and key points for “Summarize the role of a lighthouse”. Verify schema-valid JSON, usage and JSON download. |
| C | Enable Terra and select it explicitly with Luna still the default. Verify Terra is the requested model and only one request is made. |
| D | Disable one model, then submit an explicit request for it through the authenticated API with a fresh key. Expect `409 model_unavailable` with `MODEL_DISABLED` and no provider request. Restore the test tenant's intended policy. |
