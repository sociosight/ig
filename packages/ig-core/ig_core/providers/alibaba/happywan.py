"""HappyWan catalog, private request translation and bounded usage evidence."""

from base64 import b64encode
from decimal import Decimal
import re
from urllib.parse import urlsplit

from ig_core.media.catalog import GenerationControls, IntegerRange, ModelMetadata
from ig_core.media.reference_images import MAX_REFERENCE_IMAGE_PIXELS, validate_reference_image
from ig_core.media.technical import ExecutionBehavior, ReferenceInputSlot, TechnicalCapabilities
from ig_core.media.validation import MediaRequestValidationError, replace_video_reference_mentions, video_operation

MODEL_STUDIO_ORIGIN = re.compile(
    r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\."
    r"(?:ap-southeast-1|ap-northeast-1|cn-beijing|cn-hongkong|eu-central-1|us-east-1)\.maas\.aliyuncs\.com/?"
)
ASPECTS = ("16:9", "21:9", "4:3", "1:1", "3:4", "9:16")
RESOLUTIONS = ("480p", "720p", "1080p")
IMAGE_FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}
SEMANTIC_ROLES = ("reference", "character", "outfit", "style", "pose", "composition",
                  "environment", "object", "vehicle", "previous_output")
MAX_IMAGE_REFERENCES = 8
MAX_IMAGE_BYTES = 1024 * 1024
MAX_TOTAL_IMAGE_BYTES = MAX_IMAGE_REFERENCES * MAX_IMAGE_BYTES
MAX_PROMPT_CHARACTERS = 25_000
SINGAPORE_OUTPUT_RATES = {
    "happywan": dict(zip(RESOLUTIONS, ("0.05", "0.10", "0.20"))),
    "happywan-prime": dict(zip(RESOLUTIONS, ("0.068", "0.14", "0.28"))),
}
HAPPYWAN_MODELS = frozenset(SINGAPORE_OUTPUT_RATES)


def model_metadata(model, label):
    image_slot = {"media_types": ("image",), "mime_types": tuple(IMAGE_FORMATS), "max_bytes": MAX_IMAGE_BYTES,
                  "min_image_edge": 240, "max_image_edge": 8000, "max_image_pixels": MAX_REFERENCE_IMAGE_PIXELS,
                  "min_image_aspect": 1 / 8, "max_image_aspect": 8}
    slots = (
        ReferenceInputSlot(name="first_frame", roles=("first_frame",), max_count=1, exclusive_group="frames", **image_slot),
        ReferenceInputSlot(name="last_frame", roles=("last_frame",), max_count=1, exclusive_group="frames", **image_slot),
        ReferenceInputSlot(name="reference_images", roles=SEMANTIC_ROLES, max_count=MAX_IMAGE_REFERENCES,
                           exclusive_group="references", prompt_label="Image", **image_slot),
    )
    return ModelMetadata(model, label, GenerationControls(
        aspect_ratios=list(ASPECTS), resolutions=list(RESOLUTIONS), default_resolution="720p",
        duration_seconds=IntegerRange(min=2, max=45),
        reference_roles=["first_frame", "last_frame", *SEMANTIC_ROLES], max_references=MAX_IMAGE_REFERENCES,
        audio=True, first_frame_aspect_from_source=True, count=IntegerRange(min=1, max=1), layout_types=["single"],
    ), technical=TechnicalCapabilities(
        input_media=("text", "image"), output_media=("video",),
        operations=("text_to_video", "image_to_video", "reference_to_video",
                    "reference_image_conditioning", "multi_reference_conditioning"),
        execution=ExecutionBehavior(mode="asynchronous", polling_required=True),
        reference_inputs=slots, reference_mime_types=tuple(IMAGE_FORMATS), output_mime_types=("video/mp4",),
        max_total_reference_bytes=MAX_TOTAL_IMAGE_BYTES, max_prompt_characters=MAX_PROMPT_CHARACTERS, output_frame_rate=24,
    ), automatic_selection=False, enabled_by_default=False)


def request_parts(request, inputs, parameters, model):
    operation = video_operation(ref.role for ref in request.references)
    parameters["reference_task_type"] = "reference" if operation == "reference_to_video" else "auto"
    parameters["output_format"] = "mp4"
    if operation == "image_to_video":
        parameters["ratio"] = "adaptive"
    if not request.references:
        return
    semantic = operation == "reference_to_video"
    labels = [f"Image {index}" if semantic else ref.role.replace("_", " ")
              for index, ref in enumerate(request.references, start=1)]
    prompt = replace_video_reference_mentions(request.description, labels)
    if semantic:
        guidance = [f"\nUse {label} as the {ref.role.replace('_', ' ')} reference."
                    for label, ref in zip(labels, request.references) if ref.role != "reference"]
        prompt += "".join(guidance)
    if len(prompt) > MAX_PROMPT_CHARACTERS:
        raise MediaRequestValidationError("Prompt and reference instructions exceed model limit")
    slots = model.technical.reference_inputs
    inputs["prompt"] = prompt
    media = []
    for ref in request.references:
        slot = next(slot for slot in slots if ref.role in slot.roles)
        validate_reference_image(ref.data, ref.mime_type, slot)
        media.append({
            "type": "reference_image" if semantic else ref.role,
            "url": f"data:{ref.mime_type};base64,{b64encode(ref.data).decode('ascii')}",
        })
    inputs["media"] = media


def usage_metadata(body):
    usage = body.get("usage")
    if not isinstance(usage, dict):
        return {}
    names = {"duration": "total_duration_seconds", "input_video_duration": "input_video_duration_seconds"}
    fields = {target: usage[key] for key, target in names.items()
              if type(usage.get(key)) in (int, float) and 0 <= usage[key] <= 90}
    if type(usage.get("SR")) is int and usage["SR"] in (480, 720, 1080):
        fields["resolution"] = f'{usage["SR"]}p'
    if usage.get("ratio") in ASPECTS:
        fields["aspect_ratio"] = usage["ratio"]
    return fields


def singapore_estimate(base_url, model, usage):
    if not urlsplit(base_url).hostname.endswith(".ap-southeast-1.maas.aliyuncs.com"):
        return None
    rate = SINGAPORE_OUTPUT_RATES[model].get(usage.get("resolution"))
    seconds = usage.get("duration_seconds")
    # This adapter sends image references only. A nonzero reported video
    # input makes the output-only estimate inapplicable.
    if rate is not None and seconds is not None and usage.get("input_video_duration_seconds", 0) == 0:
        return {"amount_usd": float(Decimal(rate) * Decimal(str(seconds))),
                "unit_price_usd_per_output_second": float(rate), "region": "ap-southeast-1"}
