# IG#0026C Structured Text capacity and transport reliability

CastleWorld reported that its December 14 Creative Assistant attempt used all
1,024 output tokens for reasoning, with 3,247 input tokens, 4,271 total tokens
and a duration of 9.672071 seconds. The observed result was
`incomplete_output` on `gpt-6-luna`. The IG Preview baseline at
`22479e36f565adbf951b5e93aec22f2fc65eedcf` was already on
`ig-core==0.12.0` with the IG#0026B diagnostics, matching CastleWorld's
installed version.

## Capacity and deadlines

IG Core 0.13.0 raises the Structured Text ceiling from 4,096 to 128,000
output tokens. The minimum is 16. The request defaults are 1,024 tokens and
30 seconds. IG sends an explicit budget as the integer `max_output_tokens`
in one Responses call and leaves reasoning effort at the provider default.
The allowance includes visible output, reasoning, and any other non-visible
generated tokens. Usage reports the counts returned by the provider.
[OpenAI Responses](https://developers.openai.com/api/reference/resources/responses/methods/create)
[Reasoning guide](https://developers.openai.com/api/docs/guides/reasoning)

The adapter checks exact model IDs against the existing provider catalog.
Both GPT-6 Luna and GPT-6.1 Terra have a documented 128,000-token maximum.
A known model's narrower bounds produce `invalid_request` at
`request_validation` with the requested model when safe and a
`max_output_tokens` validation issue. No provider invocation occurs.
For uncatalogued IDs used directly by trusted Python consumers, IG validates
the package bounds and the provider validates its model-specific constraints.
Text Lab requires catalog registration and gets model bounds from its
capabilities endpoint. Its default budget is 1,024 and its timeout limit
is 45 seconds.
[GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)
[GPT-6.1 Terra](https://developers.openai.com/api/docs/models/gpt-6.1-terra)
[Token counting](https://developers.openai.com/api/docs/guides/token-counting)

Core's synchronous provider I/O deadline remains 60 seconds maximum. A
generation with a large budget can exceed that deadline. Consumers needing
substantially longer operations will need a future durable execution path.
After a deadline or interrupted connection, reconcile any uncertain paid
outcome before resubmitting. Usage can be partial or unknown. A reported zero
is preserved.

## Transport and diagnostics

The 0.12.0 trace callback cleared the same argument dictionary HTTPCore2
uses to open the socket. Version 0.13.0 redacts transport log records before
handlers receive them. The request context scopes this to Structured Text
operations. Started, completed and failed trace events retain their names
with trace values removed. HTTPX2's sanitized status line and the SDK's
provider-header redaction remain in place.

The existing failure stage, sanitized model and response metadata, usage, and
local validation issues remain available under the IG#0026B contract.
`incomplete_output` with `incomplete_reason="max_output_tokens"` identifies
budget exhaustion. `content_filter` identifies provider filtering. Other
incomplete responses retain the stage and safe response status, with unknown
reasons represented as `None`. Transport uncertainty and provider API
rejection have separate stages. JSON parsing and local schema validation
failures also have separate stages.
[IG#0026B diagnostics](ig-0026b-structured-text-diagnostics.md)

The adapter retains one invocation per call, zero retries, no redirects or
model fallback, strict local validation, `store=False` and
`background=False`. The input and schema limits and Text Lab admission
remain in force.

## CastleWorld upgrade

Replace CastleWorld's `ig-core==0.12.0` dependency or source pin with the
0.13.0 wheel or source pin below. Keep `openai==3.5.0` in the dependency
declaration and regenerate the consumer lockfile from the chosen source.
Remove the application-level transport-redaction monkey patch once 0.13.0
is the active dependency in the application processes. Keep the caller's
current output and timeout settings unless the CastleWorld configuration
explicitly authorizes a larger budget for the selected operation. CastleWorld
adoption and live acceptance remain separate follow-up work.
