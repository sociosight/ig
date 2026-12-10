"""Versioned, provider-neutral execution contracts declared by adapters."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ig_core.media.schemas import ReferenceRole

MediaKind = Literal["text", "image", "video", "audio"]
InputRole = Literal[ReferenceRole, "reference", "first_frame", "last_frame", "voice_track"]
GenerationOperation = Literal[
    "text_to_image", "image_to_image", "reference_image_conditioning",
    "multi_reference_conditioning", "text_to_video", "image_to_video",
    "image_editing", "inpainting", "variation", "upscale",
    "text_to_speech", "text_to_music", "image_audio_to_video", "audio_to_video", "reference_to_video",
]


class ReferenceMetadata(BaseModel):
    """An authorized source snapshot supplied by the host, without a locator."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    artifact_id: str = Field(min_length=1)
    media_type: str | None = None
    mime_type: str | None = None
    size_bytes: int | None = None
    width: int | None = None
    height: int | None = None


class ExecutionBehavior(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    mode: Literal["synchronous", "asynchronous"]
    polling_required: bool = False
    webhook_supported: bool = False
    # IG cancellation fences work/results; it does not stop billable provider calls.
    cancellation: Literal["none", "queue_only", "cooperative"] = "cooperative"
    provider_cancellation_supported: bool = False


class ReferenceInputSlot(BaseModel):
    """A bounded group of artifact inputs, selected unambiguously by role."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")
    media_types: tuple[MediaKind, ...] = Field(min_length=1)
    mime_types: tuple[str, ...] = Field(min_length=1)
    roles: tuple[InputRole, ...] = Field(min_length=1)
    exclusive_group: str | None = Field(default=None, exclude_if=lambda value: value is None)
    prompt_label: str | None = Field(default=None, exclude_if=lambda value: value is None)
    min_count: int = Field(default=0, ge=0)
    max_count: int = Field(ge=1)
    max_bytes: int = Field(gt=0)
    max_total_bytes: int | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    min_image_edge: int | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    max_image_edge: int | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    max_image_pixels: int | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    min_image_aspect: float | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    max_image_aspect: float | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    strengths: tuple[Literal["loose", "normal", "strong"], ...] = ()

    @model_validator(mode="after")
    def valid_bounds(self):
        if self.min_count > self.max_count or len(set(self.roles)) != len(self.roles):
            raise ValueError("Invalid reference slot bounds/roles")
        return self


class VideoResolutionFormat(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    bit_depth: int = Field(gt=0)
    codec: str | None = Field(default=None, exclude_if=lambda value: value is None)
    dimensions_by_aspect: dict[str, tuple[int, int]] = Field(default_factory=dict, exclude_if=lambda value: not value)


class TechnicalCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    input_media: tuple[MediaKind, ...]
    output_media: tuple[MediaKind, ...]
    operations: tuple[GenerationOperation, ...]
    execution: ExecutionBehavior
    reference_inputs: tuple[ReferenceInputSlot, ...] = ()
    max_total_reference_bytes: int | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    reference_mime_types: tuple[str, ...] = ()
    output_mime_types: tuple[str, ...] = ()
    max_prompt_characters: int | None = Field(default=None, gt=0)
    output_frame_rate: int | None = Field(default=None, gt=0, exclude_if=lambda value: value is None)
    video_resolution_formats: dict[str, VideoResolutionFormat] = Field(default_factory=dict, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def unique_slots(self):
        names = [slot.name for slot in self.reference_inputs]
        roles = [role for slot in self.reference_inputs for role in slot.roles]
        if len(set(names)) != len(names) or len(set(roles)) != len(roles):
            raise ValueError("Reference slots must have unique names and non-overlapping roles")
        return self
