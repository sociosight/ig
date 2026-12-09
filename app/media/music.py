"""Tenant admission and execution of the reusable music contract."""
from app.db.database import SessionLocal
from app.jobs.music_lifecycle import checkpoint_music
from app.media.model_governance import validate_selected_model
from app.media.providers.registry import MUSIC_PROVIDERS
from app.media.selection import accept_selection, resolve_selection
from app.tenancy.nexus_access import check_work_authorization
from app.tenancy.provider_configs import get_provider_config, get_provider_credentials
from ig_core.media.music import MusicGenerationRequest, MusicProviderError, resolve_model_music
from ig_core.media.selection import ModelSelectionPolicy
from ig_core.media.validation import MediaRequestValidationError
from ig_core.providers.runtime import ProviderRuntimeConfig


def prepare_music(db, request, *, tenant_id, user_id):
    selection_request = request
    options = request.advanced
    if request.selection_policy is None and options and (options.provider or options.model):
        provider = options.provider.strip().lower() if options.provider else None
        model = options.model
        selection_request = request.model_copy(update={"advanced": None})
        if not model:
            result = resolve_selection(db, selection_request, tenant_id=tenant_id, user_id=user_id)
            matching = [item for item in result.evaluations if item.eligible and item.candidate.provider == provider]
            if not matching:
                raise MediaRequestValidationError("No enabled music model matches the requested provider")
            model = (result.selected.model if result.selected and result.selected.provider == provider
                     else matching[0].candidate.model)
        policy = ModelSelectionPolicy(mode="LOCKED", candidates=({"provider": provider, "model": model},))
        selection_request = selection_request.model_copy(update={"selection_policy": policy})
    candidate, audit = accept_selection(db, selection_request, tenant_id=tenant_id, user_id=user_id)
    model = next(item for item in MUSIC_PROVIDERS[candidate.provider].CAPABILITIES.models if item.id == candidate.model)
    payload = resolve_model_music(model, MusicGenerationRequest(
        description=request.intent.description, **request.output.model_dump()), request.interface_level)
    return candidate.model_dump(), payload.model_dump(), audit


def execute_music_generation(input_data, *, tenant_id, user_id):
    if not tenant_id or not user_id:
        raise MusicProviderError("MUSIC_OWNERSHIP_REQUIRED", "Music generation requires trusted ownership")
    provider, model = (input_data["selection"][key] for key in ("provider", "model"))
    try:
        with SessionLocal() as db:
            adapter_type = MUSIC_PROVIDERS[provider]
            row = get_provider_config(db, tenant_id=tenant_id, provider=provider)
            if not row or not row.enabled or not adapter_type.configuration_is_valid(row.config_json):
                raise ValueError("Music provider is unavailable")
            metadata = validate_selected_model(adapter_type, row.config_json, "audio", model)
            request = resolve_model_music(metadata, MusicGenerationRequest.model_validate(input_data["music"]),
                                          input_data["request"]["interface_level"])
            credentials = get_provider_credentials(db, tenant_id=tenant_id, provider=provider)
            adapter = adapter_type.from_runtime(ProviderRuntimeConfig(provider, credentials, model))
    except (ValueError, KeyError, TypeError, RuntimeError):
        raise MusicProviderError("MUSIC_PROVIDER_UNAVAILABLE", "Verify the tenant provider credentials and model policy") from None

    check_work_authorization()
    checkpoint_music(SessionLocal, "submitting")
    result = adapter.generate(request)
    checkpoint_music(SessionLocal, "received", result.metadata.get("provider_evidence"))
    return result
