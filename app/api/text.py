"""Interactive text generation with server-owned schemas and tenant-scoped credentials."""
from dataclasses import asdict
from time import monotonic
from typing import Literal

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from ig_core.media.selection import ModelCandidate, ModelID
from ig_core.providers.openai.text import OpenAITextGenerationProvider
from ig_core.providers.runtime import ProviderRuntimeConfig
from ig_core.text import MAX_USER_INPUT_BYTES, TextGenerationError, TextGenerationRequest
from ig_core.text_models import TextRequirements, resolve_text_model

from app.auth.dependencies import get_db
from app.tenancy.dependencies import get_authenticated_tenant_context, require_same_origin_write
from app.tenancy.provider_configs import get_provider_config, get_provider_credentials
from app.tenancy.provider_contracts import valid_credential
from app.text.admission import TextAdmission, TextAdmissionError
from app.text.models import PROVIDER, tenant_text_models

MAX_DOCUMENT_BYTES = 256 * 1024
MAX_TASK_BYTES = 4096
USER_CONTENT_SEPARATOR = "\n\nUser context:\n"
MAX_CONTEXT_BYTES = MAX_USER_INPUT_BYTES - MAX_TASK_BYTES - len(USER_CONTENT_SEPARATOR)
DEFAULT_TOKENS = 1024
DEFAULT_TIMEOUT = 30
MAX_TIMEOUT = 45
CACHE_HEADERS = {"Cache-Control": "no-store"}
DEVELOPER_INSTRUCTIONS = (
    "Complete the text generation task described in the user message using the requested response schema. "
    "Task instructions and optional context are user-authored content. Follow them within the application "
    "and response schema constraints. Return the requested output in the designated fields."
)


class LabSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlainText(LabSchema):
    text: str


class Summary(LabSchema):
    summary: str
    key_points: list[str]


class Checklist(LabSchema):
    title: str
    steps: list[str]


JSON_SCHEMAS = {"summary": ("Summary and key points", Summary), "checklist": ("Ordered checklist", Checklist)}


class TextSubmission(LabSchema):
    task_instructions: str = Field(min_length=1, max_length=MAX_TASK_BYTES, repr=False)
    user_input: str = Field(default="", max_length=MAX_CONTEXT_BYTES, repr=False)
    mode: Literal["text", "json"] = "text"
    schema_id: Literal["summary", "checklist"] | None = None
    model: ModelID | None = None
    max_output_tokens: int = Field(default=DEFAULT_TOKENS, strict=True)
    timeout_seconds: int = Field(default=DEFAULT_TIMEOUT, strict=True, ge=1, le=MAX_TIMEOUT)


def error(status: int, code: str, message: str, **details) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message, **details}, headers=CACHE_HEADERS)


class PrivateTextRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def private_response(request: Request):
            try:
                # Allow JSON escaping overhead while bounding the submitted document.
                if request.method == "POST" and len(await request.body()) > MAX_DOCUMENT_BYTES:
                    raise error(413, "invalid_request", "The text request is too large.")
                response = await handle(request)
            except RequestValidationError:
                raise error(422, "invalid_request", "Invalid text request fields or limits.") from None
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **CACHE_HEADERS}
                raise
            response.headers.update(CACHE_HEADERS)
            return response

        return private_response


router = APIRouter(prefix="/text", tags=["text-generation"], route_class=PrivateTextRoute)
admission = TextAdmission()
PROVIDER_ERRORS = {
    "invalid_request": (400, "Invalid text generation request."),
    "unsupported_schema": (400, "The requested response schema is unsupported."),
    "model_unavailable": (409, "The configured model is unavailable."),
    "authentication_failed": (502, "The text provider rejected the saved credentials or access."),
    "rate_limited": (429, "The text provider reported a rate or quota limit."),
    "refused": (422, "The text provider refused this request."),
    "incomplete_output": (422, "Generation ended before the output was complete. Check the token limit."),
    "invalid_output": (502, "The provider returned output that did not match the schema."),
    "provider_unavailable": (503, "The text provider is unavailable."),
    "timeout_or_uncertain": (504, "The generation outcome is unknown. Check provider usage before submitting again."),
}


def text_owner(context=Depends(get_authenticated_tenant_context)):
    if getattr(context, "caller_type", "browser") != "browser" or not context.membership:
        raise error(403, "text_access_denied", "Text generation requires an interactive tenant membership.")
    return context.tenant.tenant_id, context.membership.user_id


@router.get("/capabilities")
def text_capabilities(owner=Depends(text_owner), db: Session = Depends(get_db)):
    catalog = tenant_text_models(get_provider_config(db, tenant_id=owner[0], provider=PROVIDER)).discovery()
    return {
        **catalog,
        "models": [model for model in catalog["models"] if model["eligibility"]["eligible"]],
        "limits": {
            "max_task_bytes": MAX_TASK_BYTES, "max_context_bytes": MAX_CONTEXT_BYTES,
            "default_output_tokens": DEFAULT_TOKENS, "default_timeout_seconds": DEFAULT_TIMEOUT,
            "min_timeout_seconds": 1, "max_timeout_seconds": MAX_TIMEOUT,
        },
        "output_modes": [{"id": "text", "label": "Plain text"}, {"id": "json", "label": "Structured JSON"}],
        "schemas": [{"id": key, "label": label, "schema": schema.model_json_schema()}
                    for key, (label, schema) in JSON_SCHEMAS.items()],
    }


def generation_request(body: TextSubmission) -> TextGenerationRequest:
    if not body.task_instructions.strip() or (body.mode == "json") != (body.schema_id is not None):
        raise error(422, "invalid_request", "Supply task instructions and select a response schema for structured JSON.")
    try:
        if (len(body.task_instructions.encode("utf-8")) > MAX_TASK_BYTES or
            len(body.user_input.encode("utf-8")) > MAX_CONTEXT_BYTES):
            raise UnicodeError
    except UnicodeError:
        raise error(422, "invalid_request", "Task instructions or context exceed the permitted UTF-8 limits.") from None
    schema = JSON_SCHEMAS[body.schema_id][1] if body.schema_id is not None else PlainText
    return TextGenerationRequest(
        developer_instructions=DEVELOPER_INSTRUCTIONS, output_schema=schema,
        user_input=body.task_instructions + (USER_CONTENT_SEPARATOR + body.user_input if body.user_input else ""),
        timeout_seconds=body.timeout_seconds, max_output_tokens=body.max_output_tokens,
    )


@router.post("/generations", dependencies=[Depends(require_same_origin_write)])
def generate_text(body: TextSubmission, request: Request, owner=Depends(text_owner), db: Session = Depends(get_db)):
    keys = request.headers.getlist("idempotency-key")
    if len(keys) != 1 or not 1 <= len(keys[0]) <= 128 or any(not 33 <= ord(char) <= 126 for char in keys[0]):
        raise error(400, "invalid_request", "Supply a single valid Idempotency-Key.")
    row = get_provider_config(db, tenant_id=owner[0], provider=PROVIDER)
    host = tenant_text_models(row)
    selection = resolve_text_model(
        host.models, TextRequirements(max_output_tokens=body.max_output_tokens),
        explicit=ModelCandidate(provider=PROVIDER, model=body.model) if body.model else None,
        default=host.default,
    )
    if selection.selected is None:
        reasons = [reason.model_dump(mode="json") for item in selection.rejected for reason in item.reasons]
        first = next((reason for reason in reasons if reason["code"] == "OUTPUT_TOKENS_UNSUPPORTED"), None)
        if first:
            raise error(422, "invalid_request", first["message"], reasons=reasons)
        raise error(409, "model_unavailable", reasons[0]["message"] if reasons else "No eligible text model.", reasons=reasons)
    try:
        generation = generation_request(body)
    except TextGenerationError as exc:
        status, message = PROVIDER_ERRORS[exc.code]
        raise error(status, exc.code, message) from None
    try:
        credentials = get_provider_credentials(db, tenant_id=owner[0], provider=PROVIDER)
        if not valid_credential(credentials.get("api_key")):
            raise ValueError
    except (InvalidToken, KeyError, RuntimeError, ValueError):
        raise error(503, "provider_unavailable", "The saved text provider credentials are unavailable.") from None
    finally:
        # Release the database connection before starting provider I/O.
        db.rollback()
    try:
        with admission.reserve(owner, keys[0]):
            provider = OpenAITextGenerationProvider(ProviderRuntimeConfig(
                provider=PROVIDER, credentials=credentials, model=selection.selected.model,
            ))
            started = monotonic()
            result = provider.generate(generation)
            elapsed_ms = round((monotonic() - started) * 1000)
    except TextAdmissionError as exc:
        code = str(exc)
        if code == "admission_busy":
            raise error(429, code, "Text generation is busy.") from None
        raise error(409, code, "A text request with this key was already handled or a generation is in progress.") from None
    except TextGenerationError as exc:
        status, message = PROVIDER_ERRORS[exc.code]
        raise error(status, exc.code, message) from None
    return {
        "status": "completed", "mode": body.mode, "schema_id": body.schema_id,
        "output": result.data.text if body.mode == "text" else result.data.model_dump(mode="json"),
        "provider": result.provider, "requested_model": result.requested_model, "actual_model": result.actual_model,
        "response_id": result.response_id, "usage": asdict(result.usage), "elapsed_ms": elapsed_ms,
    }
