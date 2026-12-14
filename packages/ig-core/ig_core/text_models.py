"""Technical text model declarations and deterministic host policy resolution."""
from collections.abc import Iterable
from datetime import UTC, date, datetime

from pydantic import Field

from ig_core.media.catalog import ModelLifecycle
from ig_core.media.selection import (
    CapabilityConstraint, EligibilityReason, ModelCandidate, ModelEligibility, ModelID,
    ModelSelectionPolicy, ModelSelectionResult, ProviderID, SelectionContract,
)
from ig_core.text import MAX_OUTPUT_TOKENS, MIN_OUTPUT_TOKENS


class TextModelMetadata(SelectionContract):
    provider: ProviderID
    id: ModelID
    display_name: str
    operations: tuple[str, ...]
    structured_outputs: bool
    min_output_tokens: int = MIN_OUTPUT_TOKENS
    max_output_tokens: int = MAX_OUTPUT_TOKENS
    lifecycle: ModelLifecycle = Field(default_factory=ModelLifecycle)
    recommended: bool = False
    enabled_by_default: bool = False

    @property
    def candidate(self) -> ModelCandidate:
        return ModelCandidate(provider=self.provider, model=self.id)

    def supports_output_tokens(self, tokens: int) -> bool:
        return self.min_output_tokens <= tokens <= self.max_output_tokens


class TextModelAvailability(SelectionContract):
    metadata: TextModelMetadata
    configured: bool
    enabled: bool
    provider_enabled: bool = True
    available: bool = True


class TextRequirements(SelectionContract):
    operation: str = "text_generation"
    structured_outputs: bool = True
    max_output_tokens: int | None = Field(default=None, strict=True)


def evaluate_text_models(
    models: Iterable[TextModelAvailability],
    requirements: TextRequirements = TextRequirements(),
    *,
    as_of: date | None = None,
) -> tuple[ModelEligibility, ...]:
    today = as_of or datetime.now(UTC).date()
    evaluations = []
    seen = set()
    for host in models:
        model = host.metadata
        candidate = model.candidate
        if candidate in seen:
            raise ValueError("Duplicate registered text model")
        seen.add(candidate)
        technical = []
        availability = []
        if requirements.operation not in model.operations:
            technical.append(EligibilityReason(code="OPERATION_UNSUPPORTED", message="Text operation is unsupported.",
                constraint=CapabilityConstraint(field="operation", requested=requirements.operation, allowed=model.operations)))
        if requirements.structured_outputs and not model.structured_outputs:
            technical.append(EligibilityReason(code="STRUCTURED_OUTPUT_UNSUPPORTED", message="Native Structured Outputs are required.",
                constraint=CapabilityConstraint(field="structured_outputs", requested=True)))
        tokens = requirements.max_output_tokens
        if tokens is not None and not model.supports_output_tokens(tokens):
            technical.append(EligibilityReason(code="OUTPUT_TOKENS_UNSUPPORTED",
                message=f"Maximum output tokens must be between {model.min_output_tokens} and {model.max_output_tokens}.",
                constraint=CapabilityConstraint(field="max_output_tokens", requested=tokens,
                    minimum=model.min_output_tokens, maximum=model.max_output_tokens)))
        current = model.lifecycle.sunset_at is None or today < model.lifecycle.sunset_at
        if not current:
            availability.append(EligibilityReason(code="MODEL_SUNSET", message="The text model has reached its sunset date."))
        if not host.available:
            availability.append(EligibilityReason(code="MODEL_UNAVAILABLE", message="The text model is unavailable."))
        if not host.configured:
            availability.append(EligibilityReason(code="PROVIDER_NOT_CONFIGURED", message="The text provider needs configuration."))
        if not host.provider_enabled:
            availability.append(EligibilityReason(code="PROVIDER_DISABLED", message="The text provider is disabled."))
        if not host.enabled:
            availability.append(EligibilityReason(code="MODEL_DISABLED", message="The text model is disabled."))
        evaluations.append(ModelEligibility(candidate=candidate, registered=True, configured=host.configured,
            enabled=host.enabled and host.provider_enabled, available=current and host.available,
            compatible=not technical, eligible=not technical and not availability, reasons=tuple(availability + technical)))
    return tuple(evaluations)


def resolve_text_model(
    models: Iterable[TextModelAvailability],
    requirements: TextRequirements = TextRequirements(),
    *,
    explicit: ModelCandidate | None = None,
    default: ModelCandidate | None = None,
    as_of: date | None = None,
) -> ModelSelectionResult:
    """Select exactly one candidate by explicit, host-default, then recommendation precedence."""
    models = tuple(models)
    evaluations = evaluate_text_models(models, requirements, as_of=as_of)
    recommended = tuple(host.metadata.candidate for host in models if host.metadata.recommended)
    target = explicit or default
    if target is None and len(recommended) == 1:
        target = recommended[0]
    if target is None:
        return ModelSelectionResult(policy=ModelSelectionPolicy(), selected=None, evaluations=evaluations,
            reason="AMBIGUOUS_RECOMMENDATION" if recommended else "NO_RECOMMENDATION")

    matches = tuple(item for item in evaluations if item.candidate.model == target.model
                    and (target.provider is None or target.provider == item.candidate.provider))
    policy = ModelSelectionPolicy(mode="LOCKED" if target.provider else "PREFERRED", candidates=(target,))
    if len(matches) > 1:
        return ModelSelectionResult(policy=policy, selected=None, reason="AMBIGUOUS_MODEL", rejected=matches, evaluations=evaluations)
    if not matches:
        rejected = ModelEligibility(candidate=target, registered=False, configured=False, enabled=False,
            available=False, compatible=None, eligible=False, reasons=(EligibilityReason(
                code="MODEL_UNREGISTERED", message="The text model is not registered."),))
        return ModelSelectionResult(policy=policy, selected=None, reason="MODEL_UNREGISTERED", rejected=(rejected,), evaluations=evaluations)
    match = matches[0]
    return ModelSelectionResult(policy=policy, selected=match.candidate if match.eligible else None,
        reason=("explicit" if explicit else "application_default" if default else "recommended_default")
        if match.eligible else match.reasons[0].code, rejected=() if match.eligible else (match,), evaluations=evaluations)
