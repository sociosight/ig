"""Host policy and authorized metadata for the shared capability resolver."""

from functools import partial

from app.artifacts.references import scoped_reference_metadata
from app.media.model_governance import ModelGovernanceError, automatic_model_priority, enabled_model_ids, model_is_current, model_policy
from app.media.providers.registry import MEDIA_PROVIDERS
from app.tenancy.provider_configs import list_provider_configs
from ig_core.media.resolver import ExecutionRequirements, ModelAvailability, resolve_model_selection
from ig_core.media.selection import EligibilityReason, ModelCandidate, ModelSelectionPolicy
from ig_core.media.validation import MediaRequestValidationError, validate_media_request


class ModelSelectionError(ValueError):
    def __init__(self, result):
        super().__init__("No technically eligible model matches the selection policy")
        self.result = result


def validate_image_options(adapter, model, request):
    adapter.validate_model_options(
        model=model, count=request.output.count, strategy=request.strategy,
        reference_count=len(request.references),
        parameters=request.advanced.parameters if request.advanced else {},
    )


def model_availability(configurations, media_type):
    """Translate IG configuration and ranking without exposing it to ig-core."""
    models = []
    for order, (provider, adapter) in enumerate(MEDIA_PROVIDERS[media_type].items()):
        row = configurations.get(provider)
        config = row.config_json if row else None
        configured = bool(row and row.encrypted_credentials and isinstance(config, dict)
                          and adapter.configuration_is_valid(config))
        catalog = adapter.CAPABILITIES.models
        configured_models = {model.id for model in catalog if configured and (
            media_type != "video" or adapter.configuration_is_valid_for_model(config, model.id)
        )}
        provider_enabled = row.enabled if row else None
        enabled, failure = (), ()
        if configured_models:
            try:
                enabled = enabled_model_ids(adapter, config, media_type)
            except ModelGovernanceError:
                failure = (EligibilityReason(code="MODEL_POLICY_INVALID", message="Tenant model policy is invalid"),)
        default, explicit = None, False
        if provider_enabled and configured_models:
            try:
                policy = model_policy(adapter, config, media_type)
                default, explicit = policy.default, policy.source == "tenant_default"
            except ModelGovernanceError:
                pass
        for model in catalog:
            is_default = model.id == default
            tenant_default = explicit and is_default
            priority = automatic_model_priority(media_type, provider, model.id, tenant_default=tenant_default)
            model_configured = model.id in configured_models
            models.append(ModelAvailability(
                provider=provider, metadata=model, configured=model_configured, provider_enabled=provider_enabled,
                enabled=model.id in enabled, lifecycle_available=model_is_current(model),
                availability_reasons=failure if model_configured else (),
                default_preference="explicit" if tenant_default else "default" if is_default else "none",
                automatic_selection=bool(provider_enabled and configured_models and
                                         (model.automatic_selection or tenant_default)),
                priority=(priority, order, int(not is_default)),
                execution=ExecutionRequirements(modes=("asynchronous",), requires_polling=True)
                    if media_type == "video" else None,
                validate_options=partial(validate_image_options, adapter, model.id) if media_type == "image" else None,
            ))
    return models


def resolve_selection(db, request, *, tenant_id, user_id):
    validate_media_request(request)
    if request.advanced and (request.advanced.provider or request.advanced.model):
        raise MediaRequestValidationError("Use selection_policy or legacy advanced provider/model fields")
    # IG's image defaults must match what its execution path will use.
    if request.media_type == "image" and request.output.aspect_ratio is None:
        from app.media.service import resolve_aspect_ratio
        request = request.model_copy(update={
            "output": request.output.model_copy(update={"aspect_ratio": resolve_aspect_ratio(request)})})
    references = scoped_reference_metadata(db, request.references, tenant_id=tenant_id, user_id=user_id)
    configurations = {row.provider: row for row in list_provider_configs(db, tenant_id=tenant_id)}
    return resolve_model_selection(request, model_availability(configurations, request.media_type),
                                   references=references, allow_unverified_references=True)


def accept_selection(db, request, *, tenant_id, user_id, accepted_candidate=None):
    result = resolve_selection(db, request, tenant_id=tenant_id, user_id=user_id)
    if result.selected is None and accepted_candidate is not None:
        # Only the workflow worker supplies a pin from a prior accepted Job.
        if result.policy.mode == "LOCKED" and result.policy.candidates == (accepted_candidate,):
            prior = next((item for item in result.evaluations if item.candidate == accepted_candidate), None)
            if prior and prior.reasons and all(reason.code in {
                "MODEL_SUNSET", "MODEL_DISABLED", "MODEL_POLICY_INVALID",
            } for reason in prior.reasons):
                result = result.model_copy(update={
                    "selected": accepted_candidate, "reason": "ACCEPTED_WORKFLOW_MODEL", "rejected": (),
                })
    if result.selected is None:
        raise ModelSelectionError(result)
    return result.selected, result.snapshot().model_dump(mode="json")


def legacy_snapshot(request, provider, model, reason):
    advanced = request.advanced
    selected = ModelCandidate(provider=provider, model=model)
    policy = ModelSelectionPolicy(
        mode="LOCKED", candidates=(selected,),
    ) if advanced and (advanced.provider or advanced.model) else ModelSelectionPolicy()
    return {"policy": policy.model_dump(mode="json"), "selected": selected.model_dump(mode="json"),
            "reason": reason, "fallback_used": False}
