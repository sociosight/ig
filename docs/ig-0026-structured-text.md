# IG#0026 reusable structured text

`IG-TEXT-001` adds direct Python generation of validated suggestions to
`ig-core==0.8.0`. The calling application owns authorization, trusted prompt
templates and schemas, model configuration, budgets, per-user attribution, and
persistence. A successful result leaves the decision to apply a suggestion
with the caller.

IG#0026A adds a governed model catalog and Generation Lab while preserving this
explicit Python interface. See [IG#0026A](ig-0026a-text-generation-lab.md) for
recommended defaults and host enablement. See [IG#0026B](ig-0026b-structured-text-diagnostics.md)
for failure diagnostics.

## Install the wheel

Install the current `ig-core==0.13.0` private wheel into the consumer's Python
3.11+ environment. The checksum, source pin and build instructions are in
[IG#0026C release and upgrade](ig-0026c-structured-text-capacity.md).

The transport contract was verified with OpenAI Python SDK `3.5.0`, the
version pinned by IG. The wheel declares `openai>=3.5,<4` and
`pydantic>=2.12,<3`.

## Public Python interface

| Import path | Exports |
| --- | --- |
| `ig_core.text` | `TextGenerationRequest[T]`, `TextGenerationResult[T]`, `TextGenerationUsage`, `TextGenerationProvider`, `TextGenerationError`, `TextGenerationErrorCode` |
| `ig_core.providers.runtime` | `ProviderRuntimeConfig` |
| `ig_core.providers.openai.text` | `OpenAITextGenerationProvider(runtime)` |

`TextGenerationProvider.generate(request)` is synchronous. An application
with a running asyncio loop can invoke it with `await asyncio.to_thread(provider.generate, request)`.
In `ProviderRuntimeConfig`, supply `provider="openai"`, a server-owned
`credentials={"api_key": ...}`, and an explicit model ID. The adapter uses
`https://api.openai.com/v1`. Choose a Responses API model that supports native
strict Structured Outputs and is available to the configured account. OpenAI
documents `gpt-6-luna` as a supported option. [Model documentation](https://developers.openai.com/api/docs/models/gpt-6-luna)

| Request field | Limit |
| --- | --- |
| `user_input` | Nonblank UTF-8 text, up to 32 KiB |
| `system_instructions`, `developer_instructions` | At least one supplied. Each supplied value is nonblank UTF-8 text up to 8 KiB. |
| `output_schema` | Caller-owned Pydantic v2 `BaseModel` class. The serialized format is capped at 16 KiB. |
| `max_output_tokens` | Integer 16–128,000, default 1024, subject to the selected model's catalog limits. Includes reasoning and other non-visible generated tokens where applicable. |
| `timeout_seconds` | Positive number up to 60 seconds, default 30. Applies to provider I/O. |

Keep creator input in `user_input`. Keep the key, model, privileged
instructions, schema and budget in trusted application code or configuration.
The OpenAI adapter submits the exact budget and leaves reasoning effort to the
provider. A known model's narrower bounds produce `invalid_request` at
`request_validation` before provider I/O. For an uncatalogued model ID supplied
directly by a trusted caller, IG checks the package bounds and OpenAI checks the
model's capabilities. The governed resolver and Text Lab require registration.
[Model capability contract](ig-0026a-text-generation-lab.md#models-and-resolution)

`TextGenerationResult` provides `data`, `provider`, `requested_model`,
`actual_model`, `response_id` and `usage`. The usage fields are
`input_tokens`, `output_tokens`, `total_tokens`, `cached_input_tokens` and
`reasoning_tokens`. Missing or malformed metadata is `None`. A reported
zero stays zero. Reported output usage includes generated tokens used for
reasoning and other non-visible output. [OpenAI Responses reference](https://developers.openai.com/api/reference/resources/responses/methods/create)

## Schema and execution behavior

Use a named object model with required fields and recursively closed objects.
Use `str | None` without a default for a required nullable field. The adapter
accepts nested models, homogeneous arrays, primitives, enums, and field-level
non-discriminated unions in the supported JSON Schema subset. Model class names
must use 1–64 ASCII letters, digits, underscores or hyphens. The SDK emits
`additionalProperties: false` for object models without an explicit setting.
Open maps, defaults, tuple schemas, unconstrained `Any`, discriminated unions,
and unsupported JSON Schema keywords such as `uniqueItems` are
rejected before submission. Use local Pydantic validators for business rules
that the provider schema cannot express. Caller-supplied schema extensions
remain subject to OpenAI's schema and model limits. [Supported schemas](https://developers.openai.com/api/docs/guides/structured-outputs#supported-schemas)

The adapter uses OpenAI's Pydantic schema conversion and submits one Responses
request with `text.format.strict=true`, `store=false` and `background=false`.
It checks the raw response status before validating the original output JSON
with the caller's Pydantic model in strict mode. This preserves the distinction
between truncation and malformed complete output. Extra fields are rejected.
There are zero SDK retries, automatic redirects or fallback models. A timeout or
interrupted connection may leave a billable provider execution, so handle it
as an uncertain outcome. A large budget can outlast the 60-second deadline.
Workloads requiring substantially longer operation need future durable execution.
OpenAI's abuse-monitoring retention and any applicable
organization data controls still apply with `store=false`. [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data)

## Error handling

Catch `TextGenerationError` and branch on `exc.code`. Log the stable category
with your own correlation ID. Version 0.12.0 adds optional `exc.diagnostics`
with a failure stage and any available safe provider metadata. [Diagnostic contract](ig-0026b-structured-text-diagnostics.md)

| Error code | Meaning |
| --- | --- |
| `invalid_request` | Invalid request bounds, configuration or provider request |
| `unsupported_schema` | Schema failed local preflight or provider schema validation |
| `model_unavailable` | Provider reported the model as unsupported, missing, or unavailable |
| `authentication_failed` | Provider rejected authentication or authorization |
| `rate_limited` | Provider rate limit or quota |
| `refused` | Provider explicitly refused |
| `incomplete_output` | Incomplete, cancelled, or truncated response |
| `invalid_output` | Malformed response or output failed local validation |
| `provider_unavailable` | Provider returned an upstream failure |
| `timeout_or_uncertain` | No conclusive response after a deadline, interrupted connection or nonterminal response |

## Consumer example and live acceptance

This generic example makes one paid request if run with valid credentials.
Use it as the live smoke test only after explicit authorization. Set
`OPENAI_API_KEY` through the approved secret mechanism and set
`IG_TEXT_MODEL=gpt-6-luna` in trusted server configuration. Run the example
from the installed-wheel environment. The fixture is synthetic and the script
prints only response metadata. Acceptance requires a schema-valid result and
reported input, output, and total token counts.

```python
import os

from pydantic import BaseModel

from ig_core.providers.openai.text import OpenAITextGenerationProvider
from ig_core.providers.runtime import ProviderRuntimeConfig
from ig_core.text import TextGenerationError, TextGenerationErrorCode, TextGenerationRequest


class AgendaItem(BaseModel):
    topic: str
    minutes: int


class MeetingAgenda(BaseModel):
    title: str
    items: list[AgendaItem]


try:
    provider = OpenAITextGenerationProvider(ProviderRuntimeConfig(
        provider="openai",
        credentials={"api_key": os.environ["OPENAI_API_KEY"]},
        model=os.environ["IG_TEXT_MODEL"],
    ))
    result = provider.generate(TextGenerationRequest(
        developer_instructions="Return the agenda described by the user. Preserve the supplied duration.",
        user_input="Planning meeting. Spend ten minutes reviewing the prototype.",
        output_schema=MeetingAgenda,
        max_output_tokens=1024,
        timeout_seconds=30,
    ))
except TextGenerationError as exc:
    if exc.code == TextGenerationErrorCode.TIMEOUT_OR_UNCERTAIN:
        raise SystemExit("Generation outcome unknown. Review before resubmission.") from None
    raise SystemExit(f"Generation failed ({exc.code.value}).") from None

assert isinstance(result.data, MeetingAgenda)
assert result.data.items and result.data.items[0].minutes == 10
assert all(count is not None for count in (
    result.usage.input_tokens, result.usage.output_tokens, result.usage.total_tokens,
))
print(result.provider, result.actual_model, result.response_id, result.usage)
```

Technical acceptance passed with 16 deterministic text tests, 118 focused
media and client regressions, and the documented invocation against a mock
transport from an isolated `ig-core==0.8.0` install. The standalone package
gates also passed. Re-run them with `python scripts/validate-package-wheels.py`.
Live OpenAI acceptance requires the separately authorized request above.
CastleWorld integration and acceptance belong to the CastleWorld project.
