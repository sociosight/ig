"""Standalone structured text contracts for trusted application callers."""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

Output = TypeVar("Output", bound=BaseModel)

MAX_USER_INPUT_BYTES = 32 * 1024
MAX_INSTRUCTION_BYTES = 8 * 1024
MIN_OUTPUT_TOKENS = 16
MAX_OUTPUT_TOKENS = 128_000
MAX_TIMEOUT_SECONDS = 60


class TextGenerationErrorCode(StrEnum):
    INVALID_REQUEST = "invalid_request"
    UNSUPPORTED_SCHEMA = "unsupported_schema"
    MODEL_UNAVAILABLE = "model_unavailable"
    AUTHENTICATION_FAILED = "authentication_failed"
    RATE_LIMITED = "rate_limited"
    REFUSED = "refused"
    INCOMPLETE_OUTPUT = "incomplete_output"
    INVALID_OUTPUT = "invalid_output"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    TIMEOUT_OR_UNCERTAIN = "timeout_or_uncertain"


class TextGenerationFailureStage(StrEnum):
    REQUEST_VALIDATION = "request_validation"
    SCHEMA_PREPARATION = "schema_preparation"
    PROVIDER_TRANSPORT = "provider_transport"
    PROVIDER_API = "provider_api"
    RESPONSE_ENVELOPE = "response_envelope"
    PROVIDER_REFUSAL = "provider_refusal"
    INCOMPLETE_GENERATION = "incomplete_generation"
    OUTPUT_EXTRACTION = "output_extraction"
    JSON_PARSING = "json_parsing"
    OUTPUT_VALIDATION = "output_validation"


@dataclass(frozen=True)
class TextGenerationUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None


@dataclass(frozen=True)
class TextValidationIssue:
    """A bounded schema location and a machine-readable validation error type."""

    location: tuple[str | int, ...]
    type: str


@dataclass(frozen=True, kw_only=True)
class TextGenerationDiagnostics:
    """Operational metadata for one failed attempt."""

    stage: TextGenerationFailureStage
    provider: str | None = None
    requested_model: str | None = None
    actual_model: str | None = None
    response_id: str | None = None
    usage: TextGenerationUsage | None = None
    response_status: str | None = None
    incomplete_reason: str | None = None
    http_status: int | None = None
    validation_issues: tuple[TextValidationIssue, ...] = ()


class TextGenerationError(Exception):
    """A stable category with optional operational diagnostics."""

    def __init__(self, code: TextGenerationErrorCode, diagnostics: TextGenerationDiagnostics | None = None):
        self.code = code
        self.diagnostics = diagnostics
        super().__init__(code.value)


def _valid_text(value: str, limit: int) -> bool:
    if not isinstance(value, str) or len(value) > limit or not value.strip():
        return False
    try:
        return len(value.encode("utf-8")) <= limit
    except UnicodeError:
        return False


@dataclass(frozen=True, kw_only=True)
class TextGenerationRequest(Generic[Output]):
    """Caller-owned instructions and schema, with separately supplied user text."""

    user_input: str = field(repr=False)
    output_schema: type[Output] = field(repr=False)
    system_instructions: str | None = field(default=None, repr=False)
    developer_instructions: str | None = field(default=None, repr=False)
    max_output_tokens: int = 1024
    timeout_seconds: float = 30

    def __post_init__(self) -> None:
        instructions = (self.system_instructions, self.developer_instructions)
        if (
            not _valid_text(self.user_input, MAX_USER_INPUT_BYTES)
            or all(value is None for value in instructions)
            or any(value is not None and not _valid_text(value, MAX_INSTRUCTION_BYTES) for value in instructions)
            or type(self.max_output_tokens) is not int
            or not MIN_OUTPUT_TOKENS <= self.max_output_tokens <= MAX_OUTPUT_TOKENS
            or type(self.timeout_seconds) not in (int, float)
            or not 0 < self.timeout_seconds <= MAX_TIMEOUT_SECONDS
        ):
            raise TextGenerationError(
                TextGenerationErrorCode.INVALID_REQUEST,
                TextGenerationDiagnostics(stage=TextGenerationFailureStage.REQUEST_VALIDATION),
            )
        if not isinstance(self.output_schema, type) or not issubclass(self.output_schema, BaseModel):
            raise TextGenerationError(
                TextGenerationErrorCode.UNSUPPORTED_SCHEMA,
                TextGenerationDiagnostics(stage=TextGenerationFailureStage.REQUEST_VALIDATION),
            )


@dataclass(frozen=True)
class TextGenerationResult(Generic[Output]):
    data: Output = field(repr=False)
    provider: str
    requested_model: str
    actual_model: str | None
    response_id: str | None
    usage: TextGenerationUsage


class TextGenerationProvider(Protocol):
    def generate(self, request: TextGenerationRequest[Output]) -> TextGenerationResult[Output]: ...
