"""OpenAI Responses adapter for one strict, stateless text generation."""

import asyncio
import json
import logging
import re
from contextvars import ContextVar
from dataclasses import replace

import httpx2
from openai import (
    APIConnectionError,
    APIStatusError,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
    OpenAIError,
)
from openai.lib._parsing._responses import type_to_text_format_param
from openai.types.responses import EasyInputMessageParam, ResponseFormatTextConfigParam
from pydantic import BaseModel, ValidationError

from ig_core._text_validation import validation_details
from ig_core.providers.openai.text_models import OPENAI_TEXT_MODELS
from ig_core.providers.runtime import ProviderRuntimeConfig
from ig_core.text import (
    Output,
    TextGenerationDiagnostics,
    TextGenerationError,
    TextGenerationErrorCode as ErrorCode,
    TextGenerationFailureStage as Stage,
    TextGenerationRequest,
    TextGenerationResult,
    TextGenerationUsage,
    TextValidationIssue,
)

_OPENAI_URL = "https://api.openai.com/v1"
_MAX_SCHEMA_BYTES = 16 * 1024
_SCHEMA_KEYWORDS = {
    "$defs", "$ref", "type", "properties", "required", "additionalProperties", "title",
    "description", "anyOf", "enum", "const", "items", "pattern", "format", "minimum",
    "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "minItems", "maxItems",
    "minLength", "maxLength",
}
_SCHEMA_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
_SCHEMA_FORMATS = {"date-time", "time", "date", "duration", "email", "hostname", "ipv4", "ipv6", "uuid"}
_MODEL_ERRORS = {"model_not_found", "model_not_available", "model_not_supported", "unsupported_model"}
_RATE_ERRORS = {"rate_limit_exceeded", "insufficient_quota"}
_RESPONSE_STATUSES = {"completed", "incomplete", "cancelled", "queued", "in_progress", "failed"}
_INCOMPLETE_REASONS = {"max_output_tokens", "content_filter"}
_MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}")
_OPENAI_MODEL_ID = re.compile(r"(?:gpt-[0-9]|chatgpt-|o[1-9])[a-zA-Z0-9_.-]*")
_RESPONSE_ID = re.compile(r"resp_[a-zA-Z0-9_-]{1,123}")
_PRIVATE_TRANSPORT_LOGS = ContextVar("private_text_transport_logs", default=False)
_TRACE_EVENT = re.compile(r"[a-z0-9_]+\.(?:started|complete|failed)")


def _check_schema(node: dict) -> None:
    if node.keys() - _SCHEMA_KEYWORDS or ("format" in node and node["format"] not in _SCHEMA_FORMATS):
        raise ValueError
    kind = node.get("type")
    if kind not in _SCHEMA_TYPES and not (kind is None and node.keys() & {"$ref", "anyOf", "enum", "const"}):
        raise ValueError
    if kind == "object":
        properties = node.get("properties", {})
        if node.get("additionalProperties", False) is not False or set(node.get("required", ())) != properties.keys():
            raise ValueError
    if kind == "array" and "items" not in node:
        raise ValueError
    for keyword in ("$defs", "properties"):
        for child in node.get(keyword, {}).values():
            _check_schema(child)
    for child in node.get("anyOf", ()):
        _check_schema(child)
    if "items" in node:
        _check_schema(node["items"])


def _strict_format(
    schema: type[BaseModel], diagnostics: TextGenerationDiagnostics,
) -> ResponseFormatTextConfigParam:
    try:
        source = schema.model_json_schema()
        if source.get("type") != "object" or "anyOf" in source:
            raise ValueError
        # Check the source before the SDK can make optional fields required.
        _check_schema(source)
        format_ = type_to_text_format_param(schema)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", format_["name"]):
            raise ValueError
        if len(json.dumps(format_, ensure_ascii=False, allow_nan=False).encode("utf-8")) > _MAX_SCHEMA_BYTES:
            raise ValueError
    except Exception:
        # Pydantic schema hooks can include application data in exceptions.
        pass
    else:
        return format_
    raise TextGenerationError(ErrorCode.UNSUPPORTED_SCHEMA, replace(diagnostics, stage=Stage.SCHEMA_PREPARATION))


def _error_code(status: int, code: object, param: object = None) -> ErrorCode:
    code = code if isinstance(code, str) else None
    if status == 401 or code == "invalid_api_key":
        return ErrorCode.AUTHENTICATION_FAILED
    if status == 429 or code in _RATE_ERRORS:
        return ErrorCode.RATE_LIMITED
    if status == 408:
        return ErrorCode.TIMEOUT_OR_UNCERTAIN
    if (
        code in _MODEL_ERRORS
        or (status in {400, 404, 422} and param == "model")
        or (status == 400 and param == "text.format" and code in {"unsupported_parameter", "unsupported_value"})
    ):
        return ErrorCode.MODEL_UNAVAILABLE
    if status == 403:
        return ErrorCode.AUTHENTICATION_FAILED
    if code == "invalid_json_schema" or (status in {400, 422} and param == "text.format.schema"):
        return ErrorCode.UNSUPPORTED_SCHEMA
    if status in {400, 422}:
        return ErrorCode.INVALID_REQUEST
    return ErrorCode.PROVIDER_UNAVAILABLE


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**63 else None


def _usage(value: object) -> TextGenerationUsage:
    usage = _object(value)
    return TextGenerationUsage(
        input_tokens=_count(usage.get("input_tokens")),
        output_tokens=_count(usage.get("output_tokens")),
        total_tokens=_count(usage.get("total_tokens")),
        cached_input_tokens=_count(_object(usage.get("input_tokens_details")).get("cached_tokens")),
        reasoning_tokens=_count(_object(usage.get("output_tokens_details")).get("reasoning_tokens")),
    )


def _label(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.:/-]{1,128}", value) else None


def _allowed(value: object, values: set[str]) -> str | None:
    return value if isinstance(value, str) and value in values else None


def _model_id(value: str | None, api_key: str) -> str | None:
    if value and _MODEL_ID.fullmatch(value) and api_key not in value and not value.startswith(("sk-", "sess-")):
        return value
    return None


def _response_model(value: str | None, requested: str | None, api_key: str) -> str | None:
    model = _model_id(value, api_key)
    if model and (
        _OPENAI_MODEL_ID.fullmatch(model)
        or (requested and (model == requested or model.startswith(requested + "-")))
    ):
        return model
    return None


def _redact_transport_log(record: logging.LogRecord) -> bool:
    if not _PRIVATE_TRANSPORT_LOGS.get():
        return True
    # Trace callbacks can share their argument dictionaries with the network
    # operation. Strip values at the logger before any handlers see the record.
    event = record.getMessage().partition(" ")[0]
    if not _TRACE_EVENT.fullmatch(event):
        return False
    record.msg, record.args = event, ()
    record.exc_info = record.exc_text = record.stack_info = None
    return True


# Logger filters run on the emitting logger, including when it has its own
# handlers. The context flag covers connect, body reads and client cleanup.
for _name in ("connection", "http11", "http2", "proxy", "socks"):
    logging.getLogger(f"httpcore2.{_name}").addFilter(_redact_transport_log)


class _PrivateTextTransport(httpx2.AsyncHTTPTransport):
    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        response = await super().handle_async_request(request)
        # HTTPX and the SDK log these upstream values outside the transport trace.
        response.extensions.pop("reason_phrase", None)
        response.headers.pop("x-request-id", None)
        return response


def _reject_json_constant(_: str) -> None:
    raise ValueError


def _validated_data(
    response: dict, request: TextGenerationRequest[Output], schema: dict, diagnostics: TextGenerationDiagnostics,
) -> Output:
    status = response.get("status")
    if status in ("incomplete", "cancelled") or response.get("incomplete_details") is not None:
        raise TextGenerationError(ErrorCode.INCOMPLETE_OUTPUT, replace(diagnostics, stage=Stage.INCOMPLETE_GENERATION))
    if status in ("queued", "in_progress"):
        raise TextGenerationError(ErrorCode.TIMEOUT_OR_UNCERTAIN, replace(diagnostics, stage=Stage.INCOMPLETE_GENERATION))
    if status == "failed" or response.get("error") is not None:
        raise TextGenerationError(
            _error_code(0, _object(response.get("error")).get("code")), replace(diagnostics, stage=Stage.PROVIDER_API),
        )
    if status != "completed" or not isinstance(response.get("output"), list):
        raise TextGenerationError(ErrorCode.INVALID_OUTPUT, diagnostics)

    extraction = replace(diagnostics, stage=Stage.OUTPUT_EXTRACTION)
    parts = []
    for item in response["output"]:
        item = _object(item)
        if item.get("type") == "reasoning":
            continue
        if item.get("type") != "message" or item.get("role") != "assistant" or not isinstance(item.get("content"), list):
            raise TextGenerationError(ErrorCode.INVALID_OUTPUT, extraction)
        if item.get("status") in ("incomplete", "in_progress"):
            raise TextGenerationError(ErrorCode.INCOMPLETE_OUTPUT, replace(diagnostics, stage=Stage.INCOMPLETE_GENERATION))
        parts.extend(_object(part) for part in item["content"])

    if any(part.get("type") == "refusal" for part in parts):
        raise TextGenerationError(ErrorCode.REFUSED, replace(diagnostics, stage=Stage.PROVIDER_REFUSAL))
    if len(parts) != 1 or parts[0].get("type") != "output_text" or not isinstance(parts[0].get("text"), str):
        raise TextGenerationError(ErrorCode.INVALID_OUTPUT, extraction)
    raw = parts[0]["text"]
    try:
        # Pydantic accepts non-JSON NaN and infinity literals even in strict mode.
        raw.encode("utf-8")
        json.loads(raw, parse_constant=_reject_json_constant)
    except (ValueError, RecursionError):
        failure = replace(diagnostics, stage=Stage.JSON_PARSING)
    else:
        failure = replace(diagnostics, stage=Stage.OUTPUT_VALIDATION)
        try:
            return request.output_schema.model_validate_json(raw, strict=True, extra="forbid")
        except ValidationError as exc:
            invalid_json, issues = validation_details(exc, schema)
            if invalid_json:
                failure = replace(diagnostics, stage=Stage.JSON_PARSING)
            else:
                failure = replace(failure, validation_issues=issues)
        except Exception:
            # Caller validators may include private values in arbitrary exceptions.
            pass
    raise TextGenerationError(ErrorCode.INVALID_OUTPUT, failure)


class OpenAITextGenerationProvider:
    """A synchronous caller interface bound to one server-configured model."""

    def __init__(self, runtime: ProviderRuntimeConfig):
        diagnostics = TextGenerationDiagnostics(stage=Stage.REQUEST_VALIDATION, provider="openai")
        if (
            not isinstance(runtime, ProviderRuntimeConfig)
            or runtime.provider != "openai"
            or runtime.endpoint is not None
            or not isinstance(runtime.credentials, dict)
            or not isinstance(api_key := runtime.credentials.get("api_key"), str)
            or not re.fullmatch(r"[!-~]+", api_key)
        ):
            raise TextGenerationError(ErrorCode.INVALID_REQUEST, diagnostics)
        if not (model := _label(runtime.model)):
            raise TextGenerationError(ErrorCode.INVALID_REQUEST, diagnostics)
        self._model = model
        self._model_metadata = next((metadata for metadata in OPENAI_TEXT_MODELS if metadata.id == model), None)
        self._api_key = api_key
        self._diagnostics = replace(diagnostics, requested_model=_model_id(model, api_key))

    def generate(self, request: TextGenerationRequest[Output]) -> TextGenerationResult[Output]:
        if not isinstance(request, TextGenerationRequest):
            raise TextGenerationError(ErrorCode.INVALID_REQUEST, self._diagnostics)
        model = self._model_metadata
        if model is not None and not model.supports_output_tokens(request.max_output_tokens):
            issue_type = "greater_than_equal" if request.max_output_tokens < model.min_output_tokens else "less_than_equal"
            issue = TextValidationIssue(("max_output_tokens",), issue_type)
            raise TextGenerationError(ErrorCode.INVALID_REQUEST, replace(self._diagnostics, validation_issues=(issue,)))
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise TextGenerationError(ErrorCode.INVALID_REQUEST, self._diagnostics)
        try:
            return self._generate(request)
        except TextGenerationError as exc:
            code, diagnostics = exc.code, exc.diagnostics
        # Keep frames holding the raw response and request messages out of the public traceback.
        raise TextGenerationError(code, diagnostics)

    def _generate(self, request: TextGenerationRequest[Output]) -> TextGenerationResult[Output]:
        format_ = _strict_format(request.output_schema, self._diagnostics)
        messages: list[EasyInputMessageParam] = []
        if request.system_instructions is not None:
            messages.append({"role": "system", "content": request.system_instructions})
        if request.developer_instructions is not None:
            messages.append({"role": "developer", "content": request.developer_instructions})
        messages.append({"role": "user", "content": request.user_input})

        response, http_status = asyncio.run(self._request(request, messages, format_))
        actual_model = _label(response.get("model"))
        response_id = _label(response.get("id"))
        usage = _usage(response.get("usage"))
        diagnostics = replace(
            self._diagnostics,
            stage=Stage.RESPONSE_ENVELOPE,
            actual_model=_response_model(actual_model, self._diagnostics.requested_model, self._api_key),
            response_id=response_id if (
                response_id and _RESPONSE_ID.fullmatch(response_id) and self._api_key not in response_id
            ) else None,
            usage=usage if usage != TextGenerationUsage() else None,
            response_status=_allowed(response.get("status"), _RESPONSE_STATUSES),
            incomplete_reason=_allowed(_object(response.get("incomplete_details")).get("reason"), _INCOMPLETE_REASONS),
            http_status=http_status,
        )
        return TextGenerationResult(
            data=_validated_data(response, request, format_["schema"], diagnostics),
            provider="openai",
            requested_model=self._model,
            actual_model=actual_model,
            response_id=response_id,
            usage=usage,
        )

    async def _request(
        self,
        request: TextGenerationRequest[Output],
        messages: list[EasyInputMessageParam],
        format_: ResponseFormatTextConfigParam,
    ) -> tuple[dict, int]:
        http_status = None
        private_logs = _PRIVATE_TRANSPORT_LOGS.set(True)
        try:
            # A network phase timeout alone permits a slow response to run indefinitely.
            async with asyncio.timeout(request.timeout_seconds):
                async with AsyncOpenAI(
                    api_key=self._api_key,
                    base_url=_OPENAI_URL,
                    max_retries=0,
                    timeout=request.timeout_seconds,
                    http_client=DefaultAsyncHttpxClient(
                        follow_redirects=False,
                        trust_env=False,
                        transport=_PrivateTextTransport(trust_env=False),
                    ),
                ) as client:
                    # SDK responses.parse eagerly parses even incomplete output. Use its
                    # strict Pydantic format and inspect the raw envelope before parsing.
                    response = await client.responses.with_raw_response.create(
                        model=self._model,
                        input=messages,
                        text={"format": format_},
                        max_output_tokens=request.max_output_tokens,
                        store=False,
                        background=False,
                    )
                    http_status = response.http_response.status_code
                    envelope = response.http_response.json()
        except (TimeoutError, APIConnectionError):
            code, stage = ErrorCode.TIMEOUT_OR_UNCERTAIN, Stage.PROVIDER_TRANSPORT
        except APIStatusError as exc:
            http_status = exc.status_code
            code, stage = _error_code(http_status, exc.code, exc.param), Stage.PROVIDER_API
        except OpenAIError:
            code, stage = ErrorCode.PROVIDER_UNAVAILABLE, Stage.PROVIDER_TRANSPORT
        except (ValueError, RecursionError):
            code, stage = ErrorCode.INVALID_OUTPUT, Stage.RESPONSE_ENVELOPE
        else:
            if isinstance(envelope, dict):
                return envelope, http_status
            code, stage = ErrorCode.INVALID_OUTPUT, Stage.RESPONSE_ENVELOPE
        finally:
            _PRIVATE_TRANSPORT_LOGS.reset(private_logs)
        raise TextGenerationError(code, replace(self._diagnostics, stage=stage, http_status=http_status))
