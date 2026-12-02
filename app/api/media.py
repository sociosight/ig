from fastapi import (
    APIRouter,
    Request,
    Depends,
    HTTPException,
)
from sqlalchemy.orm import Session

from app.auth.dependencies import get_db
from app.media.model_governance import ModelGovernanceError
from app.media.speech import SpeechRequestError
from app.media.selection import ModelSelectionError, resolve_selection
from ig_core.media.selection import ModelSelectionResult
from ig_core.providers.video import VideoProviderConfigurationError
from ig_core.providers.base import ImageProviderConfigurationError
from ig_core.media.validation import MediaRequestValidationError
from app.media.capabilities import media_capabilities
from app.media.capability_schemas import MediaCapabilities
from app.tenancy.provider_configs import ProviderNotConfiguredError

from ig_core.media.schemas import (
    MediaGenerationRequest,
)
from app.media.service import (
    MediaCapabilityNotAvailableError,
    submit_media_generation,
)
from app.tenancy.context import TenantContext
from app.tenancy.dependencies import (
    get_authenticated_tenant_context,
)


router = APIRouter(
    prefix="/media",
    tags=["media"],
)


@router.get("/capabilities", response_model=MediaCapabilities)
def get_media_capabilities(
    context: TenantContext = Depends(get_authenticated_tenant_context),
    db: Session = Depends(get_db),
):
    return media_capabilities(db, tenant_id=context.tenant.tenant_id)


@router.post("/selection", response_model=ModelSelectionResult)
def inspect_selection(
    request: MediaGenerationRequest,
    context: TenantContext = Depends(get_authenticated_tenant_context),
    db: Session = Depends(get_db),
):
    if getattr(context, "caller_type", None) == "editor":
        raise HTTPException(403, detail="Selection discovery is unavailable in the embedded editor")
    try:
        return resolve_selection(db, request, tenant_id=context.tenant.tenant_id,
                                 user_id=context.membership.user_id)
    except MediaRequestValidationError as exc:
        raise HTTPException(400, detail={"code": "INVALID_MEDIA_REQUEST", "message": str(exc)}) from None


@router.post(
    "/generations",
    status_code=202,
)
def generate_media(
    request: MediaGenerationRequest,
    http_request: Request,
    context: TenantContext = Depends(
        get_authenticated_tenant_context
    ),
    db: Session = Depends(get_db),
):
    try:
        from app.auth.principal import RequestPrincipal
        from app.auth.service_access import fail
        from app.media.submissions import submit_delegated_media
        if isinstance(context, RequestPrincipal) and context.caller_type == "editor":
            from app.editor import submit_editor_generation
            keys = http_request.headers.getlist("idempotency-key")
            if len(keys) != 1:
                fail(400, "INVALID_IDEMPOTENCY_KEY")
            submission = submit_editor_generation(db, context, http_request.state.editor_session, request, keys[0])
        elif isinstance(context, RequestPrincipal) and context.caller_type == "service":
            keys = http_request.headers.getlist("idempotency-key")
            if len(keys) != 1:
                fail(400, "INVALID_IDEMPOTENCY_KEY")
            submission = submit_delegated_media(db, request, principal=context, idempotency_key=keys[0])
        else:
            submission = submit_media_generation(
                request, db=db, tenant_id=context.tenant.tenant_id,
                user_id=context.membership.user_id, work_origin=context.work_origin,
            )

    except ModelSelectionError as exc:
        raise HTTPException(400, detail={"code": "NO_ELIGIBLE_MODEL", "message": str(exc),
                                        "selection": exc.result.snapshot().model_dump(mode="json")}) from None
    except MediaCapabilityNotAvailableError as exc:
        raise HTTPException(501, detail={"code": "CAPABILITY_NOT_AVAILABLE", "capability": exc.capability}) from exc
    except (ModelGovernanceError, MediaRequestValidationError, ImageProviderConfigurationError,
            VideoProviderConfigurationError, ProviderNotConfiguredError, SpeechRequestError) as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_MEDIA_REQUEST",
                "message": str(exc),
            },
        ) from exc

    response = {
        "media_type": submission.media_type,
        "request_id": submission.request_id,
        "status": submission.status,
    }
    if submission.job_id is not None:
        response["job_id"] = submission.job_id
    return response
