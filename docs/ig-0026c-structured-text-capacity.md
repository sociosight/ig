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

## Package delivery

| Item | Value |
| --- | --- |
| Package | `ig-core==0.13.0`, Python 3.11+ |
| Dependency source commit | `9ca87464c411052f788d57e00de0398f1d98056c` |
| Wheel | `ig_core-0.13.0-py3-none-any.whl` |
| IG workspace location | `dist/ig-core/0.13.0/` |
| SHA-256 | `9b64892b6de2030c6e6683de03daa4b44b98703ffe08603fdfbdeb5b172769a7` |
| Build tools | Python 3.13.5, uv 0.13.6, setuptools 84.2.1 |

Copy the wheel into the consumer's local package directory. From that directory,
verify the checksum and install into the active application environment.

```sh
printf '%s\n' '9b64892b6de2030c6e6683de03daa4b44b98703ffe08603fdfbdeb5b172769a7  ig_core-0.13.0-py3-none-any.whl' | sha256sum -c -
python -m pip install ./ig_core-0.13.0-py3-none-any.whl 'openai==3.5.0'
python -c 'from importlib.metadata import version; assert (version("ig-core"), version("openai")) == ("0.13.0", "3.5.0")'
```

For a source-pinned dependency, use this PEP 508 requirement alongside
`openai==3.5.0`.

```text
ig-core @ git+https://github.com/sociosight/ig.git@9ca87464c411052f788d57e00de0398f1d98056c#subdirectory=packages/ig-core
```

To reproduce the wheel, check out that exact source commit in a clean IG
checkout and build from its root.

```sh
constraints_file=$(mktemp)
printf '%s\n' 'setuptools==84.2.1' > "$constraints_file"
SOURCE_DATE_EPOCH=$(git show -s --format=%ct HEAD) uv build --python 3.13.5 --build-constraints "$constraints_file" --wheel --out-dir dist/ig-core/0.13.0 packages/ig-core
rm "$constraints_file"
```

## Regression acceptance

- The 0.12.0 wheel reproduced `timeout_or_uncertain` at
  `provider_transport` before the loopback endpoint received a request.
  With 0.13.0, the success test observed exactly one authorized request and
  a validated response. The malformed-response test observed exactly one
  authorized request and the expected transport uncertainty. Both used the
  actual OpenAI SDK, HTTPX2 and HTTPCore2. DEBUG logs retained event names
  and excluded the fixture credentials, instructions, prompt, generated text,
  response headers and failed-event exception details.
- The focused Structured Text and model tests passed 36 cases. The Text Lab
  backend tests passed eight cases. They covered the retained defaults, exact
  transmission of each requested budget, rejection above the ceiling, a
  synthetic lower model ceiling, much smaller actual usage, reasoning-only
  exhaustion at 1,024 and 128,000 tokens, content filtering, partial usage,
  explicit zeros, local validation, legacy exception construction and
  timeout enforcement. Provider fixtures were synthetic.
- The delivered wheel passed `pip check` and all 79 tests in a fresh Python
  3.13.5 environment with OpenAI SDK 3.5.0, HTTPX2 and HTTPCore2 2.16.0, and
  Pydantic 2.14.1. The acceptance process imported the core and adapter from
  site-packages and used a copied test directory outside the checkout. Two
  independent builds from the pinned commit produced byte-identical wheels.
- The repository wheel gate passed for IG Core, IG Queue, IG Storage and the
  integration client. The backend ran 720 tests with 53 skips and zero
  failures. The dependency lock check passed.
- The frontend build and lint completed. The 114-case frontend run passed
  109 tests, including the Text Lab browser test. All five failures also
  reproduced on the unchanged Preview baseline, in member model governance,
  member retention, tenant settings authorization and speech playback.
