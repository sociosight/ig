"""Pure host-configured evaluation, policy selection and bounded media planning."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field, ValidationError

from ig_core.media.catalog import GenerationControls, ModelMetadata
from ig_core.media.music import MusicCapabilities
from ig_core.media.reference_images import validate_reference_metadata
from ig_core.media.schemas import InterfaceLevel, MediaGenerationRequest, MediaType
from ig_core.media.selection import (
    CapabilityConstraint, EligibilityReason, ModelCandidate, ModelEligibility, ModelSelectionPolicy,
    ModelSelectionResult, SelectionContract,
)
from ig_core.media.speech import SpeechCapabilities
from ig_core.media.technical import ExecutionBehavior, GenerationOperation, MediaKind, ReferenceInputSlot, ReferenceMetadata, VideoResolutionFormat
from ig_core.media.validation import (
    MediaRequestValidationError, replace_video_reference_mentions, request_operation, validate_media_request,
    validate_model_capabilities, validate_reference_shape, validate_reference_sizes,
)


class ExecutionRequirements(SelectionContract):
    """Optional host restrictions on execution capabilities."""

    modes: tuple[Literal["synchronous", "asynchronous"], ...] = ("synchronous", "asynchronous")
    supports_polling: bool = True
    requires_polling: bool = False


@dataclass(frozen=True, kw_only=True)
class ModelAvailability:
    provider: str
    metadata: ModelMetadata
    configured: bool
    enabled: bool
    lifecycle_available: bool
    provider_enabled: bool | None = True
    default_preference: Literal["none", "default", "explicit"] = "none"
    automatic_selection: bool | None = None
    priority: tuple[int, ...] | None = None
    execution: ExecutionRequirements | None = None
    availability_reasons: tuple[EligibilityReason, ...] = ()
    validate_options: Callable[[MediaGenerationRequest], None] | None = None

    @property
    def candidate(self) -> ModelCandidate:
        return ModelCandidate(provider=self.provider, model=self.metadata.id)


def _reason(error: MediaRequestValidationError) -> EligibilityReason:
    return EligibilityReason(code=error.code, message=str(error), constraint=error.constraint)


def _availability_reasons(model: ModelAvailability) -> tuple[EligibilityReason, ...]:
    reasons = []
    if not model.configured:
        reasons.append(EligibilityReason(code="PROVIDER_NOT_CONFIGURED", message="Provider credentials or settings are missing"))
    if model.provider_enabled is False:
        reasons.append(EligibilityReason(code="PROVIDER_DISABLED", message="Provider is disabled"))
    reasons.extend(model.availability_reasons)
    if model.configured and not model.enabled and not model.availability_reasons:
        reasons.append(EligibilityReason(code="MODEL_DISABLED", message="Model is disabled"))
    if not model.lifecycle_available:
        reasons.append(EligibilityReason(code="MODEL_SUNSET", message="Model is past its sunset date"))
    return tuple(reasons)


def _eligibility(model, compatible, reasons=(), *, eligible_if_conditional=False):
    availability_reasons = _availability_reasons(model)
    return ModelEligibility(
        candidate=model.candidate, registered=True, configured=model.configured,
        enabled=model.provider_enabled is True and model.enabled, available=not availability_reasons,
        compatible=compatible, eligible=not availability_reasons and
            (compatible is True or (compatible is None and eligible_if_conditional)),
        reasons=(*availability_reasons, *reasons),
    )


def _validate_execution(model):
    constraints = model.execution
    technical = model.metadata.technical
    if constraints and technical:
        execution = technical.execution
        if (execution.mode not in constraints.modes
                or (execution.polling_required and not constraints.supports_polling)
                or (constraints.requires_polling and not execution.polling_required)):
            raise MediaRequestValidationError("Model requires unsupported execution behavior", code="EXECUTION_UNSUPPORTED",
                constraint=CapabilityConstraint(field="execution.mode", requested=execution.mode, allowed=constraints.modes))


def _reference_index(references):
    if references is None:
        return None
    index = {item.artifact_id: item for item in references}
    if len(index) != len(references):
        raise ValueError("Supply at most one metadata entry per source identity")
    return index


def _validate_references(request, technical, index):
    if not request.references:
        return True
    if index is None:
        return False
    sizes = []
    known = True
    for values, slot in validate_reference_shape(request.references, technical.reference_inputs):
        source = index.get(values["artifact_id"])
        if source is None:
            raise MediaRequestValidationError("Reference artifact not found or not accessible", code="REFERENCE_INCOMPATIBLE")
        measured = validate_reference_metadata(source, slot)
        known = known and measured
        sizes.append((source.size_bytes, slot))
    validate_reference_sizes(sizes, technical.max_total_reference_bytes)
    return known


def _unique_models(models):
    models = tuple(models)
    if len({(model.provider, model.metadata.id) for model in models}) != len(models):
        raise ValueError("Duplicate provider/model declaration")
    return models


def _evaluate(request, model, index, allow_unverified_references):
    try:
        _validate_execution(model)
        validate_model_capabilities(request, model.metadata)
        if model.validate_options:
            try:
                model.validate_options(request.model_copy(deep=True))
            except MediaRequestValidationError:
                raise
            except (ValueError, TypeError, AttributeError):
                raise MediaRequestValidationError("Model does not support the requested options",
                                                  code="MODEL_OPTIONS_UNSUPPORTED") from None
        known = _validate_references(request, model.metadata.technical, index)
    except MediaRequestValidationError as error:
        return _eligibility(model, False, (_reason(error),))
    if not known:
        reason = EligibilityReason(code="REFERENCE_METADATA_REQUIRED",
                                  message="Reference metadata requires additional validation")
        # An authoritative index proves source admission even when facts such as
        # image dimensions are absent. The host must opt in to a final byte gate.
        return _eligibility(model, None, (reason,),
                            eligible_if_conditional=allow_unverified_references and index is not None and all(
                                index[ref.artifact_id].media_type and index[ref.artifact_id].mime_type
                                for ref in request.references))
    return _eligibility(model, True)


def evaluate_models(
    request: MediaGenerationRequest, models: Sequence[ModelAvailability], *,
    references: Sequence[ReferenceMetadata] | None = None, allow_unverified_references: bool = False,
) -> tuple[ModelEligibility, ...]:
    """Evaluate a complete request in catalog order. Metadata lookup never loads bytes."""
    validate_media_request(request)
    index = _reference_index(references)
    return tuple(_evaluate(request, model, index, allow_unverified_references)
                 for model in _unique_models(models))


def _unresolved(candidate, *, ambiguous):
    return ModelEligibility(candidate=candidate, registered=ambiguous, configured=False, enabled=False,
        available=False, compatible=None, eligible=False, reasons=(EligibilityReason(
            code="MODEL_AMBIGUOUS" if ambiguous else "MODEL_NOT_REGISTERED",
            message="Candidate must identify its provider" if ambiguous else "Model is not in the media catalog",
        ),))


def _automatic(model):
    if model.automatic_selection is not None:
        return model.automatic_selection
    return model.metadata.automatic_selection or model.default_preference == "explicit"


def _priority(model):
    if model.priority is not None:
        return model.priority
    return ({"explicit": 0, "default": 1, "none": 2}[model.default_preference],)


def resolve_model_selection(
    request: MediaGenerationRequest, models: Sequence[ModelAvailability], *,
    policy: ModelSelectionPolicy | None = None, references: Sequence[ReferenceMetadata] | None = None,
    allow_unverified_references: bool = False,
) -> ModelSelectionResult:
    """Apply ordered candidates and authorized fallback to a complete request."""
    policy = policy or request.selection_policy or ModelSelectionPolicy()
    models = tuple(models)
    evaluations = evaluate_models(request, models, references=references,
                                  allow_unverified_references=allow_unverified_references)
    automatic = sorted(((model, result) for model, result in zip(models, evaluations, strict=True)
                        if _automatic(model) and not (request.media_type == "audio" and any(
                            reason.code == "OPERATION_UNSUPPORTED" for reason in result.reasons))),
                       key=lambda pair: _priority(pair[0]))
    rejected = []
    for candidate in policy.candidates:
        matches = [item for item in evaluations if item.candidate.model == candidate.model and
                   (candidate.provider is None or item.candidate.provider == candidate.provider)]
        result = matches[0] if len(matches) == 1 else _unresolved(candidate, ambiguous=bool(matches))
        if result.eligible:
            reason = "LOCKED_MODEL" if policy.mode == "LOCKED" else "PREFERRED_CANDIDATE"
            return ModelSelectionResult(policy=policy, selected=result.candidate, reason=reason,
                                        evaluations=evaluations, rejected=rejected)
        rejected.append(result)
    if policy.mode == "AUTO" or policy.allow_fallback:
        for model, result in automatic:
            if not result.eligible:
                continue
            first = result == automatic[0][1]
            reason = "AUTO_DEFAULT" if first and model.default_preference != "none" else "AUTO_ELIGIBLE_FALLBACK"
            if policy.mode == "AUTO" and not first:
                rejected = [automatic[0][1]]
            return ModelSelectionResult(policy=policy, selected=result.candidate, reason=reason,
                fallback_used=policy.mode == "PREFERRED" or reason == "AUTO_ELIGIBLE_FALLBACK",
                evaluations=evaluations, rejected=rejected)
    if policy.mode == "AUTO":
        rejected = ([result for _, result in automatic] or list(evaluations))[:3]
    return ModelSelectionResult(policy=policy, selected=None, reason="NO_ELIGIBLE_MODEL",
                                evaluations=evaluations, rejected=rejected)


class MediaPlanningRequest(SelectionContract):
    """Only specified requirements constrain planning. A supplied reference list is exact."""
    media_type: MediaType
    operation: GenerationOperation | None = None
    interface_level: InterfaceLevel | None = None
    prompt: str | None = Field(default=None, max_length=32768)
    input_media: tuple[MediaKind, ...] = ()
    output: dict[str, Any] = Field(default_factory=dict)
    references: tuple[dict[str, Any], ...] | None = None


class OperationControls(SelectionContract):
    operation: GenerationOperation
    controls: GenerationControls
    reference_inputs: tuple[ReferenceInputSlot, ...]
    max_total_reference_bytes: int | None
    max_prompt_characters: int | None
    execution: ExecutionBehavior
    video_resolution_formats: dict[str, VideoResolutionFormat] = Field(default_factory=dict)
    speech: SpeechCapabilities | None = None
    music: MusicCapabilities | None = None
    requires: tuple[str, ...] = ()


class ModelCapabilityPlan(SelectionContract):
    eligibility: ModelEligibility
    options: tuple[OperationControls, ...] = ()


_OPERATIONS = {
    "image": ("text_to_image", "image_to_image"),
    "video": ("text_to_video", "image_to_video", "reference_to_video", "audio_to_video", "image_audio_to_video"),
    "audio": ("text_to_speech", "text_to_music"),
}
_TEXT_OPERATIONS = {"text_to_image", "text_to_video", "text_to_speech", "text_to_music"}
_FRAME_ROLES = {"first_frame", "last_frame"}


def _planning_request(requirements, operation, level):
    if requirements.prompt is not None and not requirements.prompt.strip():
        raise MediaRequestValidationError("Prompt must not be blank", code="PROMPT_INVALID")
    output = dict(requirements.output)
    if isinstance(layout := output.get("layout"), dict) and (layout.get("panel_count") is not None or layout.get("arrangement") is not None):
        output["layout"] = {"type": "panel_grid", **layout}
    data = {
        "media_type": requirements.media_type, "interface_level": level,
        "intent": {"description": requirements.prompt or "x"}, "output": output,
        "references": list(requirements.references or ()),
    }
    if requirements.media_type == "audio":
        data["operation"] = operation
    try:
        request = MediaGenerationRequest.model_validate(data)
    except (ValidationError, TypeError, ValueError):
        raise MediaRequestValidationError("Output fields or references are invalid for this operation",
                                          code="MODEL_OPTIONS_UNSUPPORTED") from None
    if (set(output) - set(type(request.output).model_fields)
            or (isinstance(layout, dict) and not set(layout) <= {"type", "panel_count", "arrangement"})):
        raise MediaRequestValidationError("Output fields are invalid for this operation", code="MODEL_OPTIONS_UNSUPPORTED")
    return request


def _operation_media(operation):
    if operation in _TEXT_OPERATIONS:
        return {"text"}
    if operation == "audio_to_video":
        return {"text", "audio"}
    if operation == "image_audio_to_video":
        return {"text", "image", "audio"}
    return {"text", "image"}


def _planning_slots(technical, operation, specified_roles):
    if operation in _TEXT_OPERATIONS:
        return ()
    slots = technical.reference_inputs
    active_groups = {slot.exclusive_group for slot in slots if slot.exclusive_group and
                     any(role in slot.roles for role in specified_roles)}
    if operation == "reference_to_video" and not active_groups:
        active_groups = {slot.exclusive_group for slot in slots if slot.exclusive_group and
                         any(role not in _FRAME_ROLES and role != "voice_track" for role in slot.roles)}
    selected = []
    for slot in slots:
        if active_groups and slot.exclusive_group and slot.exclusive_group not in active_groups:
            continue
        roles = tuple(role for role in slot.roles if (
            role in _FRAME_ROLES if operation == "image_to_video" else
            role == "voice_track" if operation == "audio_to_video" else
            role != "voice_track" if operation == "reference_to_video" else True
        ))
        if roles:
            selected.append(slot.model_copy(update={"roles": roles}))
    return tuple(selected)


def _plan_option(requirements, model, operation, index):
    technical = model.metadata.technical
    if technical is None or operation not in technical.operations:
        raise MediaRequestValidationError("Model does not support the requested operation", code="OPERATION_UNSUPPORTED")
    if (set(requirements.input_media) - set(technical.input_media)
            or set(requirements.input_media) - _operation_media(operation)):
        raise MediaRequestValidationError("Operation does not support requested input media", code="INPUT_MEDIA_UNSUPPORTED")
    if not model.metadata.supported_interface_levels:
        raise MediaRequestValidationError("Model does not declare a supported interface level", code="INTERFACE_LEVEL_UNSUPPORTED")
    level = requirements.interface_level or model.metadata.supported_interface_levels[0]
    request = _planning_request(requirements, operation, level)
    specified = requirements.references is not None
    if specified and request_operation(request) != operation:
        raise MediaRequestValidationError("Reference combination does not match the requested operation",
                                          code="OPERATION_UNSUPPORTED")
    if requirements.prompt and request.media_type == "video" and specified:
        replace_video_reference_mentions(requirements.prompt, ("",) * len(request.references))
    validate_model_capabilities(request, model.metadata, planning_operation=operation, references_specified=specified,
                                interface_specified=requirements.interface_level is not None)
    known = _validate_references(request, technical, index)
    slots = _planning_slots(technical, operation, tuple(ref.role for ref in request.references))
    if operation not in _TEXT_OPERATIONS and not slots:
        raise MediaRequestValidationError("Model does not declare the required reference inputs", code="REFERENCE_SLOT_UNSUPPORTED")

    controls = model.metadata.capabilities.model_copy(deep=True)
    source_aspect = controls.first_frame_aspect_from_source and operation == "image_to_video"
    controls.first_frame_aspect_from_source = source_aspect
    if source_aspect:
        controls.aspect_ratios = []
    elif request.media_type == "video":
        formats = technical.video_resolution_formats
        selected = formats.get(requirements.output.get("resolution"))
        if selected and selected.dimensions_by_aspect:
            controls.aspect_ratios = [ratio for ratio in controls.aspect_ratios if ratio in selected.dimensions_by_aspect]
        if ratio := requirements.output.get("aspect_ratio"):
            controls.resolutions = [res for res in controls.resolutions if
                res not in formats or not formats[res].dimensions_by_aspect or ratio in formats[res].dimensions_by_aspect]
    controls.reference_roles = [role for slot in slots for role in slot.roles]
    controls.max_references = min(controls.max_references, sum(slot.max_count for slot in slots))
    controls.reference_strengths = sorted({strength for slot in slots for strength in slot.strengths})
    requires = []
    if requirements.prompt is None:
        requires.append("prompt")
    if (request.media_type != "audio" and request.output.layout.type == "panel_grid"
            and request.output.layout.panel_count is None):
        requires.append("output.layout.panel_count")
    if not specified and operation not in _TEXT_OPERATIONS:
        requires.append("references")
    if not known:
        requires.append("reference_metadata")
    if model.validate_options:
        requires.append("adapter_options")
    return OperationControls(operation=operation, controls=controls, reference_inputs=slots,
        max_total_reference_bytes=technical.max_total_reference_bytes,
        max_prompt_characters=technical.max_prompt_characters, execution=technical.execution,
        video_resolution_formats=technical.video_resolution_formats,
        speech=model.metadata.speech, music=model.metadata.music, requires=tuple(requires))


def plan_media_capabilities(
    requirements: MediaPlanningRequest, models: Sequence[ModelAvailability], *,
    references: Sequence[ReferenceMetadata] | None = None,
) -> tuple[ModelCapabilityPlan, ...]:
    """Return viable controls per model/operation, without selecting or merging models."""
    index = _reference_index(references)
    operations = _OPERATIONS[requirements.media_type]
    if requirements.operation:
        operations = (requirements.operation,) if requirements.operation in operations else ()
    plans = []
    for model in _unique_models(models):
        options, reasons = [], []
        try:
            _validate_execution(model)
            declared = model.metadata.technical.operations if model.metadata.technical else ()
            possible = tuple(op for op in operations if op in declared)
            if not possible:
                raise MediaRequestValidationError("Model does not support the requested operation", code="OPERATION_UNSUPPORTED")
        except MediaRequestValidationError as error:
            possible = ()
            reasons.append(_reason(error))
        for operation in possible:
            try:
                options.append(_plan_option(requirements, model, operation, index))
            except MediaRequestValidationError as error:
                reason = _reason(error)
                if reason not in reasons:
                    reasons.append(reason)
        compatible = (True if any(not option.requires for option in options) else None) if options else False
        eligibility = _eligibility(model, compatible, () if options else reasons)
        plans.append(ModelCapabilityPlan(eligibility=eligibility.model_copy(update={"eligible": False}),
                                         options=tuple(options)))
    return tuple(plans)
