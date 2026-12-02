"""Generic video orchestration; provider protocol details stay in adapters."""
from ig_core.artifacts.types import ArtifactPayload
from app.tenancy.nexus_access import check_work_authorization
from app.db.database import SessionLocal
from app.jobs.cancellation import check_cancellation
from ig_core.execution.result import Completed, Pending, ProviderOperation, TerminalOperationError
from ig_core.providers.video import (
    ResolvedVideoRequest, VideoProviderConfigurationError, VideoProviderCompleted, VideoProviderPending, VideoProviderRejected, VideoProviderTerminalError,
)
from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.validation import validate_media_request
from app.tenancy.provider_configs import ProviderNotConfiguredError
from app.media.video_service import load_video_provider, resolve_video_references, validate_video_capabilities


def execute_video_generation(input_data: dict, *, tenant_id: str, user_id: str | None) -> Pending:
    if not tenant_id or not user_id:
        raise RuntimeError("Video generation requires trusted tenant and user ownership")
    request = MediaGenerationRequest.model_validate(input_data["request"])
    validate_media_request(request)
    if request.media_type != "video":
        raise ValueError("Video handler requires a video request")
    selection = input_data["selection"]
    validate_video_capabilities(request, selection["provider"], selection["model"])
    with SessionLocal() as db:
        adapter = load_video_provider(
            db, tenant_id=tenant_id, provider=selection["provider"], model=selection["model"],
        )
        references = resolve_video_references(
            db, request, tenant_id=tenant_id, user_id=user_id, read_bytes=True,
            provider=selection["provider"], model=selection["model"],
        )
    # No database transaction spans provider submission.
    check_cancellation()
    from app.jobs.video_lifecycle import begin_submission, checkpoint_submission
    admission = check_work_authorization()
    begin_submission(SessionLocal)
    if admission is not None:
        admission.require_current()
    result = adapter.submit(ResolvedVideoRequest(
        description=request.intent.description, provider=selection["provider"], model=selection["model"],
        duration_seconds=request.output.duration_seconds, aspect_ratio=request.output.aspect_ratio,
        resolution=request.output.resolution, audio=request.output.audio, references=references,
    ))
    if not isinstance(result, VideoProviderPending):
        raise TypeError("Video submission must return a provider operation")
    pending = Pending(result.provider, result.model, result.operation_id, {
        "output": request.output.model_dump(), "provider_metadata": result.metadata,
    })
    checkpoint_submission(SessionLocal, pending)
    return pending


def resume_video_generation(operation: ProviderOperation, *, tenant_id: str, user_id: str):
    try:
        with SessionLocal() as db:
            adapter = load_video_provider(
                db, tenant_id=tenant_id, provider=operation.provider, model=operation.model,
            )
    except (VideoProviderConfigurationError, ProviderNotConfiguredError):
        raise TerminalOperationError("Accepted video provider/model is unavailable",
                                     code="VIDEO_PROVIDER_CONFIGURATION_UNAVAILABLE") from None
    try:
        check_cancellation()
        check_work_authorization()
        result = adapter.poll(operation.operation_id, operation.metadata.get("provider_metadata", {}))
    except VideoProviderRejected as exc:
        raise TerminalOperationError(str(exc), code=exc.code) from None
    except VideoProviderTerminalError as exc:
        raise TerminalOperationError(str(exc)) from None
    if isinstance(result, VideoProviderPending):
        return Pending(result.provider, result.model, result.operation_id, {
            **operation.metadata, "provider_metadata": result.metadata,
        })
    if not isinstance(result, VideoProviderCompleted):
        raise TypeError("Unexpected video provider outcome")
    return Completed(
        provider=result.provider, model=result.model,
        artifact=ArtifactPayload(
            result.media_type, result.mime_type, result.extension, result.data,
            {"output": operation.metadata.get("output", {}), "provider_metadata": result.metadata},
        ),
    )
