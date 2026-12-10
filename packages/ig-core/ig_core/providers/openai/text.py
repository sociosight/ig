"""OpenAI Responses adapter for one strict, stateless text generation."""

import asyncio
import json
import re

from openai import (
    APIConnectionError,
    APIStatusError,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
    OpenAIError,
)
from openai.lib._parsing._responses import type_to_text_format_param
from openai.types.responses import EasyInputMessageParam, ResponseFormatTextConfigParam
from pydantic import BaseModel

from ig_core.providers.runtime import ProviderRuntimeConfig
from ig_core.text import (
    Output,
    TextGenerationError,
    TextGenerationErrorCode as ErrorCode,
    TextGenerationRequest,
    TextGenerationResult,
    TextGenerationUsage,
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


def _strict_format(schema: type[BaseModel]) -> ResponseFormatTextConfigParam:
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
    raise TextGenerationError(ErrorCode.UNSUPPORTED_SCHEMA)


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
    return value if type(value) is int and value >= 0 else None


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


def _reject_json_constant(_: str) -> None:
    raise ValueError


def _validated_data(response: dict, request: TextGenerationRequest[Output]) -> Output:
    status = response.get("status")
    if status in ("incomplete", "cancelled") or response.get("incomplete_details") is not None:
        raise TextGenerationError(ErrorCode.INCOMPLETE_OUTPUT)
    if status in ("queued", "in_progress"):
        raise TextGenerationError(ErrorCode.TIMEOUT_OR_UNCERTAIN)
    if status == "failed" or response.get("error") is not None:
        raise TextGenerationError(_error_code(0, _object(response.get("error")).get("code")))
    if status != "completed" or not isinstance(response.get("output"), list):
        raise TextGenerationError(ErrorCode.INVALID_OUTPUT)

    parts = []
    for item in response["output"]:
        item = _object(item)
        if item.get("type") == "reasoning":
            continue
        if item.get("type") != "message" or item.get("role") != "assistant" or not isinstance(item.get("content"), list):
            raise TextGenerationError(ErrorCode.INVALID_OUTPUT)
        if item.get("status") in ("incomplete", "in_progress"):
            raise TextGenerationError(ErrorCode.INCOMPLETE_OUTPUT)
        parts.extend(_object(part) for part in item["content"])

    if any(part.get("type") == "refusal" for part in parts):
        raise TextGenerationError(ErrorCode.REFUSED)
    if len(parts) != 1 or parts[0].get("type") != "output_text" or not isinstance(parts[0].get("text"), str):
        raise TextGenerationError(ErrorCode.INVALID_OUTPUT)
    try:
        raw = parts[0]["text"]
        # Pydantic accepts non-JSON NaN and infinity literals even in strict mode.
        json.loads(raw, parse_constant=_reject_json_constant)
        return request.output_schema.model_validate_json(raw, strict=True, extra="forbid")
    except Exception:
        # Caller validators may include private values in exception text.
        pass
    raise TextGenerationError(ErrorCode.INVALID_OUTPUT)


class OpenAITextGenerationProvider:
    """A synchronous caller interface bound to one server-configured model."""

    def __init__(self, runtime: ProviderRuntimeConfig):
        if (
            not isinstance(runtime, ProviderRuntimeConfig)
            or runtime.provider != "openai"
            or runtime.endpoint is not None
            or not isinstance(runtime.credentials, dict)
            or not isinstance(api_key := runtime.credentials.get("api_key"), str)
            or not re.fullmatch(r"[!-~]+", api_key)
        ):
            raise TextGenerationError(ErrorCode.INVALID_REQUEST)
        if not (model := _label(runtime.model)):
            raise TextGenerationError(ErrorCode.INVALID_REQUEST)
        self._model = model
        self._api_key = api_key

    def generate(self, request: TextGenerationRequest[Output]) -> TextGenerationResult[Output]:
        if not isinstance(request, TextGenerationRequest):
            raise TextGenerationError(ErrorCode.INVALID_REQUEST)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise TextGenerationError(ErrorCode.INVALID_REQUEST)
        format_ = _strict_format(request.output_schema)
        messages: list[EasyInputMessageParam] = []
        if request.system_instructions is not None:
            messages.append({"role": "system", "content": request.system_instructions})
        if request.developer_instructions is not None:
            messages.append({"role": "developer", "content": request.developer_instructions})
        messages.append({"role": "user", "content": request.user_input})

        response = asyncio.run(self._request(request, messages, format_))
        return TextGenerationResult(
            data=_validated_data(response, request),
            provider="openai",
            requested_model=self._model,
            actual_model=_label(response.get("model")),
            response_id=_label(response.get("id")),
            usage=_usage(response.get("usage")),
        )

    async def _request(
        self,
        request: TextGenerationRequest[Output],
        messages: list[EasyInputMessageParam],
        format_: ResponseFormatTextConfigParam,
    ) -> dict:
        try:
            # A network phase timeout alone permits a slow response to run indefinitely.
            async with asyncio.timeout(request.timeout_seconds):
                async with AsyncOpenAI(
                    api_key=self._api_key,
                    base_url=_OPENAI_URL,
                    max_retries=0,
                    timeout=request.timeout_seconds,
                    http_client=DefaultAsyncHttpxClient(follow_redirects=False, trust_env=False),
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
                    envelope = response.http_response.json()
        except (TimeoutError, APIConnectionError):
            code = ErrorCode.TIMEOUT_OR_UNCERTAIN
        except APIStatusError as exc:
            code = _error_code(exc.status_code, exc.code, exc.param)
        except OpenAIError:
            code = ErrorCode.PROVIDER_UNAVAILABLE
        except ValueError:
            code = ErrorCode.INVALID_OUTPUT
        else:
            return _object(envelope)
        raise TextGenerationError(code)
