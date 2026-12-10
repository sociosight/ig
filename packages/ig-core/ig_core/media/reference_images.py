"""Validate original image bytes before a provider receives them."""
from io import BytesIO
from struct import error as StructError

from PIL import Image

from ig_core.media.technical import ReferenceInputSlot
from ig_core.media.validation import validate_reference_shape, MediaRequestValidationError
from ig_core.providers.base import ImageProviderConfigurationError, ResolvedImageReference

IMAGE_FORMAT = {"image/png": "PNG", "image/jpeg": "JPEG", "image/jpg": "JPEG", "image/webp": "WEBP"}
MAX_REFERENCE_IMAGE_EDGE = 8192
MAX_REFERENCE_IMAGE_PIXELS = 20_000_000


def validate_image_dimensions(slot: ReferenceInputSlot, width: int, height: int) -> None:
    if (width <= 0 or height <= 0
        or (slot.min_image_edge is not None and min(width, height) < slot.min_image_edge)
        or (slot.max_image_edge is not None and max(width, height) > slot.max_image_edge)
        or (slot.max_image_pixels is not None and width * height > slot.max_image_pixels)
        or (slot.min_image_aspect is not None and width / height < slot.min_image_aspect)
        or (slot.max_image_aspect is not None and width / height > slot.max_image_aspect)):
        raise MediaRequestValidationError("Unsupported reference image dimensions or aspect ratio")


def validate_image_references(references: list[ResolvedImageReference], slot: ReferenceInputSlot) -> None:
    try:
        validate_reference_shape(
            [{"role": ref.role, "strength": ref.strength} for ref in references], (slot,))
        if slot.max_total_bytes is not None and sum(len(ref.data) for ref in references) > slot.max_total_bytes:
            raise MediaRequestValidationError("References exceed the combined size limit")
        for ref in references:
            if ref.strength is None:
                raise MediaRequestValidationError("Unsupported reference strength")
            if ref.mime_type not in slot.mime_types or not 0 < len(ref.data) <= slot.max_bytes:
                raise MediaRequestValidationError("Unsupported reference MIME type or size")
            validate_reference_image(ref.data, ref.mime_type, slot)
    except MediaRequestValidationError as exc:
        raise ImageProviderConfigurationError(str(exc)) from None


def validate_reference_image(data: bytes, mime_type: str, slot: ReferenceInputSlot) -> None:
    """Verify that the original bytes match their advertised format and image bounds."""
    try:
        with Image.open(BytesIO(data), formats=[IMAGE_FORMAT[mime_type]]) as image:
            validate_image_dimensions(slot, *image.size)
            image.verify()
    except MediaRequestValidationError:
        raise
    except (KeyError, OSError, ValueError, SyntaxError, StructError, Image.DecompressionBombError):
        raise MediaRequestValidationError("Invalid reference image or MIME type") from None
