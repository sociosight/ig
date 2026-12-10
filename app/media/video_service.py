"""Tenant-scoped video selection, generic validation and reference resolution."""
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.artifacts.storage.provider import artifact_store
from app.media.model_governance import ModelGovernanceError, automatic_model_priority, model_policy, registered_model, resolve_model
from ig_core.media.resolver import ExecutionRequirements, ModelAvailability, resolve_model_selection
from ig_core.media.validation import MediaRequestValidationError, video_operation
from app.media.providers.registry import VIDEO_PROVIDERS, create_video_provider, video_provider_registration
from ig_core.providers.video import ResolvedVideoReference, VideoProviderConfigurationError
from ig_core.media.schemas import MediaGenerationRequest
from app.tenancy.provider_configs import get_provider_config, get_provider_credentials, list_provider_configs


@dataclass(frozen=True)
class VideoSelection:
    provider: str
    model: str


def load_video_provider(db: Session, *, tenant_id: str, provider: str, model: str):
    config = get_provider_config(db, tenant_id=tenant_id, provider=provider)
    if not config or not config.enabled:
        raise VideoProviderConfigurationError("Video provider is not enabled for this tenant")
    try:
        registered_model(video_provider_registration(provider), model)
    except ModelGovernanceError as exc:
        raise VideoProviderConfigurationError(str(exc)) from None
    credentials = get_provider_credentials(db, tenant_id=tenant_id, provider=provider)
    return create_video_provider(provider, credentials=credentials, config=config.config_json or {}, model=model)


def resolve_video_selection(db: Session, request: MediaGenerationRequest, *, tenant_id: str, user_id: str | None = None) -> VideoSelection:
    advanced = request.advanced
    provider = advanced.provider.strip().lower() if advanced and advanced.provider else None
    explicit_model = advanced.model if advanced else None
    if provider:
        video_provider_registration(provider)
    configurations = {row.provider: row for row in list_provider_configs(db, tenant_id=tenant_id)}
    errors, candidates = [], []
    for name, adapter in VIDEO_PROVIDERS.items():
        if provider and provider != name:
            continue
        row = configurations.get(name)
        if not row or not row.enabled or not row.encrypted_credentials:
            continue
        config = row.config_json or {}
        if not adapter.configuration_is_valid(config):
            continue
        # Avoid reporting another provider's unknown-model error when model-only selection is used.
        if explicit_model and not provider and explicit_model not in adapter.MODELS:
            continue
        try:
            policy = model_policy(adapter, config, "video")
            model = resolve_model(adapter, config, "video", explicit_model)
            if not explicit_model and not registered_model(adapter, model).automatic_selection and policy.source != "tenant_default":
                continue
            priority = automatic_model_priority("video", name, model, tenant_default=policy.source == "tenant_default")
            candidates.append((priority, name, model))
        except ModelGovernanceError as exc:
            errors.append(exc)
    ordered = sorted(candidates, key=lambda candidate: candidate[0])
    if user_id is None:
        # Internal model nomination precedes a separate actor-scoped Artifact
        # check. Keep the legacy call path usable without an actor snapshot.
        for _, name, model in ordered:
            try:
                validate_video_capabilities(request, name, model)
            except (MediaRequestValidationError, ModelGovernanceError, VideoProviderConfigurationError) as exc:
                errors.append(exc)
                continue
            load_video_provider(db, tenant_id=tenant_id, provider=name, model=model)
            return VideoSelection(name, model)
    elif ordered:
        from app.artifacts.references import scoped_reference_metadata

        sources = scoped_reference_metadata(db, request.references, tenant_id=tenant_id, user_id=user_id)
        available = [
            ModelAvailability(provider=name, metadata=video_metadata(name, model),
                configured=True, enabled=True, lifecycle_available=True, automatic_selection=True,
                priority=(priority,), execution=ExecutionRequirements(modes=("asynchronous",), requires_polling=True))
            for priority, name, model in ordered
        ]
        result = resolve_model_selection(request, available, references=sources, allow_unverified_references=True)
        if result.selected:
            selected = result.selected
            load_video_provider(db, tenant_id=tenant_id, provider=selected.provider, model=selected.model)
            return VideoSelection(selected.provider, selected.model)
        errors.extend(MediaRequestValidationError(item.reasons[0].message, code=item.reasons[0].code,
                                                  constraint=item.reasons[0].constraint)
                      for item in result.evaluations if item.reasons)
    if errors:
        raise errors[0]
    raise VideoProviderConfigurationError("No enabled video provider/model is available for the request")


def resolved_video_request(request, selection):
    """Pin model defaults before serializing the Job request."""
    controls = video_metadata(selection.provider, selection.model).capabilities
    output = {}
    if "audio" not in request.output.model_fields_set and controls.native_audio_required:
        output["audio"] = True
    if controls.first_frame_aspect_from_source and video_operation(ref.role for ref in request.references) == "image_to_video":
        output["aspect_ratio"] = None
    return request.model_copy(update={"output": request.output.model_copy(update=output)}) if output else request


def resolve_video_references(
    db: Session, request: MediaGenerationRequest, *, tenant_id: str, user_id: str, read_bytes: bool,
    provider: str | None = None, model: str | None = None,
) -> list[ResolvedVideoReference]:
    from app.artifacts.references import resolve_references
    # Selection is persisted in the Job and resolved independently of actor input.
    if provider is None or model is None:
        selection = resolve_video_selection(db, request, tenant_id=tenant_id)
        provider, model = selection.provider, selection.model
    technical = video_metadata(provider, model).technical
    rows = resolve_references(db, request.references, slots=technical.reference_inputs,
        max_total_reference_bytes=technical.max_total_reference_bytes, verify_checksum=True,
        tenant_id=tenant_id, user_id=user_id, store=artifact_store, read_bytes=read_bytes)
    return [ResolvedVideoReference(row.artifact_id, row.mime_type, data, values["role"]) for row, values, data in rows] if read_bytes else []


def video_metadata(provider, model):
    metadata = next((item for item in video_provider_registration(provider).CAPABILITIES.models if item.id == model), None)
    if metadata is None:
        raise VideoProviderConfigurationError("Video model capabilities are unknown")
    return metadata


def validate_video_capabilities(request, provider, model):
    from ig_core.media.validation import validate_model_capabilities

    metadata = video_metadata(provider, model)
    validate_model_capabilities(request, metadata)
    if metadata.technical.execution.mode != "asynchronous" or not metadata.technical.execution.polling_required:
        raise VideoProviderConfigurationError("Video model requires unsupported execution behavior")


def validate_video_output(operation, properties):
    """Verify measured native format when the model requires a specific codec."""
    output = operation.metadata.get("output", {})
    resolution = output.get("resolution")
    if resolution is None:
        return True
    model = video_metadata(operation.provider, operation.model)
    native_format = model.technical.video_resolution_formats.get(resolution)
    if native_format is None or native_format.codec is None:
        return True
    if properties.get("codec") != native_format.codec:
        return False
    if native_format.bit_depth == 10 and not properties.get("pixel_format", "").endswith(("10le", "10be")):
        return False
    dimensions = properties.get("width", 0), properties.get("height", 0)
    if output.get("aspect_ratio") is not None:
        return dimensions == native_format.dimensions_by_aspect.get(output["aspect_ratio"])
    # First-frame generation inherits the aspect ratio. The long edge can
    # vary with that ratio, so compare pixel count against the documented tier.
    return dimensions[0] * dimensions[1] >= min(
        width * height for width, height in native_format.dimensions_by_aspect.values()
    ) * 0.98
