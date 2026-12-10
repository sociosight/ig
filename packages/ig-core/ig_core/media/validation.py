import re
from collections.abc import Sequence
from typing import TYPE_CHECKING

from pydantic import ValidationError

if TYPE_CHECKING:
    from ig_core.media.catalog import ModelMetadata

from ig_core.media.selection import CapabilityConstraint
from ig_core.media.schemas import (
    MediaGenerationRequest,
)
from ig_core.media.constraints import (
    IMAGE_ASPECT_RATIOS, MAX_IMAGE_REFERENCES, EXPLICIT_SELECTION_LEVELS,
)

#### Validation logic for media generation requests

class MediaRequestValidationError(ValueError):
    def __init__(self, message: str, *, code: str = "TECHNICAL_INCOMPATIBILITY",
                 constraint: CapabilityConstraint | None = None):
        super().__init__(message)
        self.code = code
        self.constraint = constraint


ALLOWED_ASPECT_RATIOS = {
    "image": frozenset(IMAGE_ASPECT_RATIOS),
}


def validate_media_request(
    request: MediaGenerationRequest,
) -> None:
    if request.media_type == "audio":
        if (request.operation not in {"text_to_speech", "text_to_music"} or request.strategy != "single" or request.references
                or not request.intent.description.strip() or (request.advanced and request.advanced.parameters)):
            raise MediaRequestValidationError("Audio requires text_to_speech or text_to_music, nonblank text and no references or provider parameters")
        if request.advanced is not None and request.interface_level not in EXPLICIT_SELECTION_LEVELS:
            raise MediaRequestValidationError("Advanced provider/model settings are only available in hard mode")
        return
    if request.operation is not None:
        raise MediaRequestValidationError("Audio operation requires audio media")
    layout = request.output.layout
    aspect_ratio = request.output.aspect_ratio
    allowed_ratios = ALLOWED_ASPECT_RATIOS.get(request.media_type)
    if aspect_ratio is not None and allowed_ratios is not None and aspect_ratio not in allowed_ratios:
        raise MediaRequestValidationError(
            f"Unsupported {request.media_type} aspect ratio: {aspect_ratio}"
        )

    if request.media_type == "video":
        if request.strategy != "single" or layout.type != "single":
            raise MediaRequestValidationError("Video supports only single strategy and layout")
        if request.advanced and request.advanced.parameters:
            raise MediaRequestValidationError("Video accepts generic controls, not provider parameters")
        if not request.intent.description.strip():
            raise MediaRequestValidationError("Video intent must not be blank")
        replace_video_reference_mentions(request.intent.description, ("",) * len(request.references))

    if (
        request.media_type != "image"
        and layout.type == "panel_grid"
    ):
        raise MediaRequestValidationError(
            "panel_grid layout is only supported "
            "for image generation"
        )

    if layout.type == "panel_grid":
        if layout.panel_count is None:
            raise MediaRequestValidationError(
                "panel_count is required for "
                "panel_grid layout"
            )

    if (
        layout.type == "single"
        and layout.panel_count is not None
    ):
        raise MediaRequestValidationError(
            "panel_count may only be specified "
            "for panel_grid layout"
        )

    if (
        request.interface_level not in EXPLICIT_SELECTION_LEVELS
        and request.advanced is not None
    ):
        raise MediaRequestValidationError(
            "advanced provider/model settings "
            "are only available in hard mode"
        )

    if (
        layout.type == "single"
        and layout.arrangement is not None
    ):
        raise MediaRequestValidationError(
            "arrangement may only be specified "
            "for panel_grid layout"
        )

    if (
        layout.arrangement is not None
        and request.interface_level not in EXPLICIT_SELECTION_LEVELS
    ):
        raise MediaRequestValidationError(
            "panel arrangement override is only "
            "available in hard mode"
        )

    if (
        layout.arrangement in {
            "2x2",
            "1x4",
            "4x1",
        }
        and layout.panel_count != 4
    ):
        raise MediaRequestValidationError(
            "This arrangement requires "
            "panel_count=4"
        )

    if request.media_type == "image" and len(request.references) > MAX_IMAGE_REFERENCES:
        raise MediaRequestValidationError(
            f"A maximum of {MAX_IMAGE_REFERENCES} reference images "
            "is supported"
        )


_VIDEO_REFERENCE_MENTION = re.compile(r"\[\[reference:([0-9]+)\]\]")


def replace_video_reference_mentions(prompt: str, labels: Sequence[str]) -> str:
    """Translate one-based attachment ordinals using the adapter's original input IDs."""
    def label(match: re.Match[str]) -> str:
        ordinal = match[1]
        if len(ordinal) > len(str(len(labels))) or not 1 <= int(ordinal) <= len(labels):
            raise MediaRequestValidationError("Prompt reference does not match an attached input",
                                              code="REFERENCE_MENTION_INVALID")
        return labels[int(ordinal) - 1]

    return _VIDEO_REFERENCE_MENTION.sub(label, prompt)


def video_operation(roles):
    roles = tuple(roles)
    if "voice_track" in roles:
        return "image_audio_to_video" if any(role != "voice_track" for role in roles) else "audio_to_video"
    if any(role not in {"first_frame", "last_frame"} for role in roles):
        return "reference_to_video"
    return "image_to_video" if roles else "text_to_video"


def request_operation(request):
    if request.media_type == "video":
        return video_operation(ref.role for ref in request.references)
    if request.media_type == "audio":
        return request.operation
    return "image_to_image" if request.references else "text_to_image"


def _limited(field, value, *, minimum=None, maximum=None, allowed=()):
    return CapabilityConstraint(field=field, requested=value, minimum=minimum,
                                maximum=maximum, allowed=tuple(allowed))


def validate_model_capabilities(
    request: MediaGenerationRequest, metadata: "ModelMetadata", *,
    planning_operation=None, references_specified=True,
    interface_specified=True,
) -> None:
    """Validate a declaration without tenant or provider I/O.

    The planning path evaluates only explicitly set output fields and the
    supplied operation. Complete media requests retain their execution defaults.
    """
    technical = metadata.technical
    controls = metadata.capabilities
    output = request.output
    planning = planning_operation is not None
    operation = planning_operation if planning else request_operation(request)

    def specified(field):
        return not planning or field in output.model_fields_set

    if technical is None:
        raise MediaRequestValidationError("Model capabilities are unknown", code="OPERATION_UNSUPPORTED")
    if request.media_type not in technical.output_media:
        raise MediaRequestValidationError("Model does not support requested output media", code="OUTPUT_MEDIA_UNSUPPORTED",
                                          constraint=_limited("media_type", request.media_type, allowed=technical.output_media))
    if request.references and request.media_type == "image" and (
        "image" not in technical.input_media or "reference_image_conditioning" not in technical.operations
    ):
        raise MediaRequestValidationError("Model does not support reference images", code="INPUT_MEDIA_UNSUPPORTED")
    if operation not in technical.operations:
        raise MediaRequestValidationError("Model does not support the requested operation", code="OPERATION_UNSUPPORTED",
                                          constraint=_limited("operation", operation, allowed=technical.operations))
    if "text" not in technical.input_media:
        raise MediaRequestValidationError("Model does not accept text input", code="INPUT_MEDIA_UNSUPPORTED")
    if interface_specified and request.interface_level not in metadata.supported_interface_levels:
        raise MediaRequestValidationError("Unsupported interface level for model", code="INTERFACE_LEVEL_UNSUPPORTED",
                                          constraint=_limited("interface_level", request.interface_level, allowed=metadata.supported_interface_levels))

    if request.media_type == "audio":
        from ig_core.media.speech import SpeechGenerationRequest, resolve_model_speech
        if not planning:
            validate_media_request(request)
        try:
            if operation == "text_to_music":
                from ig_core.media.music import MusicGenerationRequest, resolve_model_music
                resolve_model_music(metadata, MusicGenerationRequest(
                    description=request.intent.description, **output.model_dump()), request.interface_level)
            else:
                resolve_model_speech(metadata, SpeechGenerationRequest(
                    text=request.intent.description, **output.model_dump()), request.interface_level)
        except ValidationError:
            raise MediaRequestValidationError("Invalid audio generation options", code="MODEL_OPTIONS_UNSUPPORTED") from None
        except ValueError as exc:
            raise MediaRequestValidationError(str(exc), code="MODEL_OPTIONS_UNSUPPORTED") from None
        return

    references = validate_reference_shape(request.references, technical.reference_inputs,
                                          require_minimum=references_specified)
    if specified("count") and not controls.count.min <= output.count <= controls.count.max:
        raise MediaRequestValidationError("Unsupported model count", code="COUNT_UNSUPPORTED",
                                          constraint=_limited("output.count", output.count, minimum=controls.count.min,
                                                              maximum=controls.count.max))
    layout = output.layout
    if specified("layout") and (not planning or "type" in layout.model_fields_set) and layout.type not in controls.layout_types:
        raise MediaRequestValidationError("Unsupported model layout", code="LAYOUT_UNSUPPORTED",
                                          constraint=_limited("output.layout.type", layout.type, allowed=controls.layout_types))
    if layout.type == "panel_grid" and (not planning or layout.panel_count is not None) and layout.panel_count not in controls.panel_counts:
        raise MediaRequestValidationError("Unsupported model panel count", code="LAYOUT_UNSUPPORTED",
                                          constraint=_limited("output.layout.panel_count", layout.panel_count,
                                                              allowed=map(str, controls.panel_counts)))
    if layout.arrangement is not None and (layout.arrangement not in controls.panel_arrangements
            or (interface_specified and controls.panel_arrangements_selectable_in
                and request.interface_level not in controls.panel_arrangements_selectable_in)):
        raise MediaRequestValidationError("Unsupported model panel arrangement", code="LAYOUT_UNSUPPORTED",
                                          constraint=_limited("output.layout.arrangement", layout.arrangement,
                                                              allowed=controls.panel_arrangements))
    if request.media_type == "image":
        for field, options in (("quality", controls.quality_profiles), ("style", controls.styles)):
            if specified(field) and (value := getattr(output, field)) not in options:
                raise MediaRequestValidationError(f"Unsupported model {field}", code="MODEL_OPTIONS_UNSUPPORTED",
                                                  constraint=_limited(f"output.{field}", value, allowed=options))

    if request.media_type == "video" and operation == "text_to_video" and not controls.text_to_media:
        raise MediaRequestValidationError("Unsupported model generation inputs", code="OPERATION_UNSUPPORTED")
    if len(references) > controls.max_references:
        raise MediaRequestValidationError("Unsupported model generation inputs", code="REFERENCE_COUNT_UNSUPPORTED",
                                          constraint=_limited("references", len(references), maximum=controls.max_references))
    if request.media_type == "video" and any(
        ("audio" if values.get("role") == "voice_track" else "image") not in technical.input_media
        for values, _ in references
    ):
        raise MediaRequestValidationError("Model does not support requested video inputs", code="INPUT_MEDIA_UNSUPPORTED")
    image_reference_count = sum("image" in slot.media_types and values.get("role") != "voice_track"
                                for values, slot in references)
    if image_reference_count > 1 and "multi_reference_conditioning" not in technical.operations:
        raise MediaRequestValidationError("Model does not support multiple references", code="REFERENCE_COUNT_UNSUPPORTED",
                                          constraint=_limited("references", image_reference_count, maximum=1))

    ratio = output.aspect_ratio
    source_aspect = (request.media_type == "video" and controls.first_frame_aspect_from_source
                     and operation == "image_to_video")
    if source_aspect and ratio is not None and "aspect_ratio" in output.model_fields_set:
        message = ("This model uses adaptive aspect ratio for frame inputs" if "last_frame" in controls.reference_roles
                   else "This model uses the first-frame image aspect ratio")
        raise MediaRequestValidationError(message, code="ASPECT_RATIO_UNSUPPORTED",
                                          constraint=_limited("output.aspect_ratio", ratio))
    if not planning and request.media_type == "video" and ratio is None and not source_aspect:
        raise MediaRequestValidationError("An explicit video aspect ratio is required", code="ASPECT_RATIO_UNSUPPORTED")
    if specified("aspect_ratio") and not source_aspect and ratio is not None and ratio not in controls.aspect_ratios:
        message = f"Unsupported video aspect ratio: {ratio}" if request.media_type == "video" else "Unsupported model aspect ratio"
        raise MediaRequestValidationError(message, code="ASPECT_RATIO_UNSUPPORTED",
                                          constraint=_limited("output.aspect_ratio", ratio, allowed=controls.aspect_ratios))
    if technical.max_prompt_characters and len(request.intent.description) > technical.max_prompt_characters:
        raise MediaRequestValidationError("Prompt exceeds model limit", code="PROMPT_LIMIT_EXCEEDED",
                                          constraint=_limited("intent.description.length", len(request.intent.description),
                                                              maximum=technical.max_prompt_characters))
    duration = getattr(output, "duration_seconds", None)
    if specified("duration_seconds") and duration is not None and (controls.duration_seconds is None or not
        controls.duration_seconds.min <= duration <= controls.duration_seconds.max):
        bounds = controls.duration_seconds
        raise MediaRequestValidationError(f"Unsupported model duration. Enter {bounds.min}–{bounds.max} seconds."
            if bounds else "This model does not accept a duration", code="DURATION_UNSUPPORTED",
            constraint=_limited("output.duration_seconds", duration,
                                minimum=bounds.min if bounds else None, maximum=bounds.max if bounds else None))
    resolution = getattr(output, "resolution", None)
    if specified("resolution") and resolution is not None and resolution not in controls.resolutions:
        raise MediaRequestValidationError("Unsupported model resolution", code="RESOLUTION_UNSUPPORTED",
                                          constraint=_limited("output.resolution", resolution, allowed=controls.resolutions))
    native_format = technical.video_resolution_formats.get(resolution) if specified("resolution") else None
    if native_format and native_format.dimensions_by_aspect and specified("aspect_ratio") and (
        ratio is not None and not source_aspect and ratio not in native_format.dimensions_by_aspect
    ):
        raise MediaRequestValidationError("Unsupported aspect ratio for selected resolution", code="ASPECT_RATIO_UNSUPPORTED",
            constraint=_limited("output.aspect_ratio", ratio, allowed=native_format.dimensions_by_aspect))
    if (request.media_type == "video" and controls.native_audio_required
            and "audio" in output.model_fields_set and not output.audio):
        raise MediaRequestValidationError("Selected video model requires native audio", code="NATIVE_AUDIO_REQUIRED",
                                          constraint=_limited("output.audio", False))
    if getattr(output, "audio", False) and not controls.audio:
        raise MediaRequestValidationError("Model does not support audio output", code="NATIVE_AUDIO_UNSUPPORTED",
                                          constraint=_limited("output.audio", True))


def validate_resolved_video(request, metadata):
    """Adapter defense uses the same declaration as submission validation."""
    normalized = MediaGenerationRequest.model_validate({"media_type": "video",
        "intent": {"description": request.description},
        "output": {"duration_seconds": request.duration_seconds, "aspect_ratio": request.aspect_ratio,
                   "resolution": request.resolution, "audio": request.audio},
        "references": [{"artifact_id": item.artifact_id, "role": item.role} for item in request.references]})
    validate_media_request(normalized)
    validate_model_capabilities(normalized, metadata)
    selected = validate_reference_shape(normalized.references, metadata.technical.reference_inputs)
    references_with_slots = [(reference, slot) for reference, (_, slot) in zip(request.references, selected)]
    if any(reference.mime_type not in slot.mime_types for reference, slot in references_with_slots):
        raise MediaRequestValidationError("Unsupported reference MIME type")
    validate_reference_sizes(((len(ref.data), slot) for ref, slot in references_with_slots),
                             metadata.technical.max_total_reference_bytes)


def validate_reference_sizes(sizes, max_total_bytes=None):
    """Check known source sizes, with both slot and model byte budgets."""
    totals = {}
    combined = 0
    for size, slot in sizes:
        if size is None:
            continue
        if not 0 < size <= slot.max_bytes:
            raise MediaRequestValidationError("Reference artifact exceeds supported size", code="REFERENCE_SIZE_UNSUPPORTED",
                                              constraint=_limited("references.size_bytes", size, minimum=1, maximum=slot.max_bytes))
        combined += size
        totals[slot.name] = totals.get(slot.name, 0) + size
        if max_total_bytes is not None and combined > max_total_bytes:
            raise MediaRequestValidationError("References exceed the combined size limit", code="REFERENCE_SIZE_UNSUPPORTED",
                                              constraint=_limited("references.total_bytes", combined, maximum=max_total_bytes))
        if slot.max_total_bytes is not None and totals[slot.name] > slot.max_total_bytes:
            raise MediaRequestValidationError("References exceed the combined size limit", code="REFERENCE_SIZE_UNSUPPORTED",
                                              constraint=_limited("references.slot_bytes", totals[slot.name], maximum=slot.max_total_bytes))


def validate_reference_shape(references, slots, *, require_minimum=True):
    counts = {slot.name: 0 for slot in slots}
    selected = []
    for ref in references:
        values = ref if isinstance(ref, dict) else ref.model_dump()
        slot = next((slot for slot in slots if values.get("role", "previous_output") in slot.roles), None)
        if slot is None:
            raise MediaRequestValidationError("Unsupported reference role", code="REFERENCE_SLOT_UNSUPPORTED",
                                              constraint=_limited("references.role", values.get("role"),
                                                                  allowed=[role for item in slots for role in item.roles]))
        strength = values.get("strength")
        if strength is not None and strength not in slot.strengths:
            raise MediaRequestValidationError("Unsupported reference strength", code="REFERENCE_STRENGTH_UNSUPPORTED",
                                              constraint=_limited("references.strength", strength, allowed=slot.strengths))
        counts[slot.name] += 1
        selected.append((values, slot))
    groups = {slot.exclusive_group for _, slot in selected if slot.exclusive_group is not None}
    if len(groups) > 1:
        raise MediaRequestValidationError("Frame inputs and reference images must be submitted separately",
                                          code="REFERENCE_SLOT_UNSUPPORTED")
    for slot in slots:
        if counts[slot.name] > slot.max_count or (require_minimum and counts[slot.name] < slot.min_count):
            raise MediaRequestValidationError(
                f"Input {slot.name} supports {slot.min_count}–{slot.max_count} references "
                f"({counts[slot.name]} supplied)", code="REFERENCE_COUNT_UNSUPPORTED",
                constraint=_limited("references.slot_count", counts[slot.name], minimum=slot.min_count,
                                    maximum=slot.max_count))
    return selected
