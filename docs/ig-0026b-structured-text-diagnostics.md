# IG#0026B Structured Text failure diagnostics and usage

For the current wheel, native transport correction and wider output budget, see
[IG#0026C release and upgrade](ig-0026c-structured-text-capacity.md).

The CastleWorld consumer pins `f23daf18513b78337133896055cf57e1601bff1e`
(`ig-core==0.10.0`). The starting `vercel-preview` commit
`f0056a8dbffea094494cacc9d09a5587c8d581b9` added Text Lab and model
governance in 0.11.0. Both commits use the same Structured Text request
and OpenAI adapter. The adapter validated output before constructing the
result, so any validation failure discarded the envelope metadata.

The three reported `invalid_output` errors could have failed envelope checks,
content extraction, JSON parsing, or Pydantic validation. The original records
lack the stage and response identifiers needed to attribute those failures.

## Public Python contract

`TextGenerationError(code)` remains valid and gives `diagnostics=None`.
The exception string and `code` retain their stable category.
`ig_core.text` exports the immutable `TextGenerationDiagnostics` and
`TextValidationIssue` dataclasses and the `TextGenerationFailureStage`
string enum. Successful requests still return a strictly validated
`TextGenerationResult` with a `TextGenerationUsage` object.

| Stage | Legacy category and triggering path | Available metadata |
| --- | --- | --- |
| `request_validation` | `invalid_request` for invalid inputs, runtime or synchronous invocation in a running event loop. `unsupported_schema` for a request with a non-Pydantic schema class. | Provider and requested model when a validated adapter is available. Runtime validation can identify the provider. |
| `schema_preparation` | `unsupported_schema` when schema construction, closed-object and supported-keyword checks, format name, serialization or size checks fail. | Provider and requested model. |
| `provider_transport` | `timeout_or_uncertain` for a deadline or connection failure. Other SDK failures map to `provider_unavailable`. | Provider and requested model. HTTP status if observed. |
| `provider_api` | An HTTP rejection or an error in a response marked failed or carrying an error. Existing status and provider code mapping still selects the category. | HTTP status. If a Responses envelope was decoded, any safe envelope metadata. |
| `response_envelope` | `invalid_output` for an unreadable or non-object body, an unexpected or missing status, or missing or non-array output on a completed response. | HTTP status and any safe metadata from a decoded response object. |
| `incomplete_generation` | `incomplete_output` for an incomplete or cancelled response, incomplete details, or an unfinished assistant message. `timeout_or_uncertain` for a queued or in-progress response. | Available envelope metadata, including a recognized incomplete reason. |
| `provider_refusal` | `refused` when the assistant explicitly refuses. | Available envelope metadata. |
| `output_extraction` | `invalid_output` for unexpected output items or a missing, ambiguous or wrong-type structured text part. | Available envelope metadata. |
| `json_parsing` | `invalid_output` for malformed JSON or non-JSON literals such as `NaN`. | Available envelope metadata. |
| `output_validation` | `invalid_output` when the caller's Pydantic model rejects parsed JSON, including rejection by a custom field or model validator. | Available envelope metadata and bounded validation issues when Pydantic supplied structured errors. |

The existing HTTP/API mapping checks credential errors (401 or
`invalid_api_key`), rate or quota errors (429, `rate_limit_exceeded` or
`insufficient_quota`), 408, model availability, 403, schema rejection,
and generic 400 or 422 rejections, in that order. Remaining HTTP/API failures
map to `provider_unavailable`. The provider error body is used only to select
the existing category.

Envelope metadata includes provider and requested model, actual model, response
ID, HTTP status, response status, incomplete reason and available usage.
`TextGenerationUsage` carries input, output, reasoning, cached input and total
tokens. A missing or malformed field is `None`. An unknown usage object is
`None` on failures. Partial usage and reported zero counts are preserved.
The absence of usage does not establish that the provider consumed zero tokens.
The OpenAI adapter uses the documented response statuses and incomplete
reasons, conventional `resp_…` IDs and bounded model identifiers. Nonstandard
model IDs and response IDs may be suppressed in diagnostic logs. [OpenAI Responses reference](https://developers.openai.com/api/reference/resources/responses/methods/create)

`validation_issues` contains up to 16 entries. Each location contains at most
eight segments, with schema-declared field names up to 64 ASCII characters and
array indexes from 0 to 4095. A location stops at an unknown name, dynamic key,
unresolved union branch, or segment outside those limits. A model-level error
can have an empty location. The error type is a Pydantic built-in code or
`custom_error` for arbitrary custom codes. The adapter omits validation
messages, inputs, context, provider bodies and headers, and keeps upstream
exceptions out of the public traceback. Text transport logging omits wire
trace values and untrusted upstream status phrases and request IDs.

## Consumer migration

After installing the wheel, keep the existing error handling and optionally
save the diagnostic fields with the attempt's correlation ID in restricted
operational records. Text Lab's HTTP response contract stays category-based.

```python
from dataclasses import asdict

from ig_core.text import TextGenerationError

try:
    result = provider.generate(request)
except TextGenerationError as error:
    record_attempt({
        "attempt_id": attempt_id,
        "outcome": error.code.value,
        "diagnostics": asdict(error.diagnostics) if error.diagnostics is not None else None,
    })
    raise
```

For existing flat usage tracking, read `error.diagnostics.actual_model`,
`response_id` and `usage` when diagnostics is present. Handle absent values
as unknown. Use `stage` to distinguish malformed JSON from local validation
rejections, and use `incomplete_reason == "max_output_tokens"` to identify an
observed token-limit stop. Review uncertain outcomes before resubmitting.

The adapter still makes at most one provider invocation per call. It uses
strict local schema validation with extra fields forbidden, the existing input,
schema and token limits, an explicit deadline, zero SDK retries, no redirects
or model fallback, and `store=False` and `background=False`.

## Package delivery

| Item | Pinned value |
| --- | --- |
| Package | `ig-core==0.12.0`, Python 3.11+ |
| Dependency source commit | `0232ff0f471eaf0fcec68c7aada4e120dd4cb85a` |
| Wheel | `ig_core-0.12.0-py3-none-any.whl` |
| SHA-256 | `4d8582c23340d7caa434634e3313148be7542595410fdebbee7fd13cd2fe3857` |
| Build tools | Python 3.13.5, uv 0.13.6, setuptools 84.2.1 |

Use the delivered wheel from `dist/ig-core/0.12.0/` in the IG workspace.
Copy it to the consumer's local package directory. From that directory,
verify the checksum and install into the consumer's active environment.

```sh
printf '%s\n' '4d8582c23340d7caa434634e3313148be7542595410fdebbee7fd13cd2fe3857  ig_core-0.12.0-py3-none-any.whl' | sha256sum -c -
python -m pip install ./ig_core-0.12.0-py3-none-any.whl 'openai==3.5.0'
python -c 'from importlib.metadata import version; assert version("ig-core") == "0.12.0"'
```

For a source-pinned dependency, use the following PEP 508 requirement.

```text
ig-core @ git+https://github.com/sociosight/ig.git@0232ff0f471eaf0fcec68c7aada4e120dd4cb85a#subdirectory=packages/ig-core
```

To build the wheel from source, check out that exact commit in a clean IG
checkout and run the following from its root with Python 3.13.5 and uv 0.13.6.

```sh
constraints_file=$(mktemp)
printf '%s\n' 'setuptools==84.2.1' > "$constraints_file"
SOURCE_DATE_EPOCH=$(git show -s --format=%ct HEAD) uv build --python 3.13.5 --build-constraints "$constraints_file" --wheel --out-dir dist/ig-core/0.12.0 packages/ig-core
rm "$constraints_file"
```

## Acceptance evidence

- The delivered wheel passed `pip check` and all 72 core tests from an
  isolated Python 3.13 environment using OpenAI SDK 3.5.0, Pydantic 2.14.1
  and HTTPX2 2.16.0. The test process imported `ig_core` from site-packages
  and had neither IG checkout on its import path. A second build from the
  pinned source produced byte-identical wheel contents.
- The 25 Structured Text tests cover strict success, field and model
  validators, bounded validation issues, malformed JSON, missing output,
  refusal, incomplete and pending generation, HTTP and transport errors,
  malformed metadata, exception compatibility, and privacy across
  serialization, tracebacks and transport logs. OpenAI calls used mocked
  transports.
- The repository wheel gate passed for `ig-core`, `ig-queue`, `ig-storage`
  and the internal integration client. Backend discovery ran 720 tests with
  53 skips and zero failures. The dependency lock check passed.
- The frontend build and lint completed. Of 114 frontend tests, 109 passed.
  The five browser failures reproduced on the starting Preview commit
  `f0056a8dbffea094494cacc9d09a5587c8d581b9` in the member model-governance,
  retention and tenant-settings tests and the speech playback test.
- The three historical CastleWorld outcomes remain unattributed.
  CastleWorld adoption and live provider acceptance are separate follow-ups.
