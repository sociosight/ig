from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ig_core.media.music import MusicOptions
from ig_core.media.speech import SpeechOptions
from ig_core.media.selection import ModelSelectionPolicy

### Collection of schemas for media generation requests and responses

MediaType = Literal[
    "image",
    "video",
    "audio",
]

InterfaceLevel = Literal[
    "easy",
    "medium",
    "hard",
]

MediaQuality = Literal[
    "draft",
    "standard",
    "high",
]

ImagePurpose = Literal["general", "thumbnail"]

MediaLayoutType = Literal[
    "single",
    "panel_grid",
]

AspectRatio = Literal[
    "2:3",
    "4:5",
    "1:1",
    "16:9",
    "9:16",
]

GridArrangement = Literal[
    "2x2",
    "1x4",
    "4x1",
]

GenerationStrategy = Literal[
    "single",
    "variations",
    "compare",
]

ReferenceRole = Literal[
    "character",
    "outfit",
    "style",
    "pose",
    "composition",
    "environment",
    "object",
    "vehicle",
    "previous_output",
]

ImageStyle = Literal[
    "auto",
    "photoreal",
    "anime",
    "3d",
    "painterly",
    "illustration",
    "comic",
    "cinematic",
]

class MediaReference(BaseModel):
    artifact_id: str

    role: ReferenceRole = "previous_output"

    strength: Literal[
        "loose",
        "normal",
        "strong",
    ] = "normal"

class MediaIntent(BaseModel):
    description: str = Field(
        min_length=1,
    )


class MediaLayout(BaseModel):
    type: MediaLayoutType = "single"

    panel_count: int | None = Field(
        default=None,
        ge=2,
        le=4,
    )

    arrangement: GridArrangement | None = None


class MediaOutputPreferences(BaseModel):
    purpose: ImagePurpose = "general"
    quality: MediaQuality = "standard"

    aspect_ratio: AspectRatio | None = None

    style: ImageStyle = "auto"

    count: int = Field(
        default=1,
        ge=1,
        le=4,
    )

    layout: MediaLayout = Field(
        default_factory=MediaLayout,
    )

class MediaAdvancedOptions(BaseModel):
    provider: str | None = None

    model: str | None = None

    parameters: dict[str, Any] = Field(
        default_factory=dict,
    )


VideoDurationSeconds = Annotated[int, Field(ge=1, le=86400, strict=True)]


class VideoOutputPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    duration_seconds: VideoDurationSeconds = 5
    aspect_ratio: str | None = Field(default="16:9", pattern=r"^[0-9]{1,3}:[0-9]{1,3}$")
    resolution: str = Field(default="720p", min_length=1, max_length=32)
    audio: bool = Field(default=False, strict=True)
    count: Literal[1] = 1
    style: Literal["auto"] = "auto"
    quality: Literal["standard"] = "standard"
    layout: MediaLayout = Field(default_factory=MediaLayout)


class VideoReference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    artifact_id: str = Field(min_length=1)
    role: str = Field(default="first_frame", min_length=1, max_length=40)


class MediaGenerationRequest(BaseModel):
    media_type: MediaType
    operation: Literal["text_to_speech", "text_to_music"] | None = Field(default=None, exclude_if=lambda value: value is None)

    interface_level: InterfaceLevel = "easy"

    strategy: GenerationStrategy = "single"

    intent: MediaIntent

    output: MediaOutputPreferences | VideoOutputPreferences | SpeechOptions | MusicOptions = Field(
        default_factory=MediaOutputPreferences,
    )

    references: list[MediaReference | VideoReference] = Field(
        default_factory=list,
    )

    selection_policy: ModelSelectionPolicy | None = Field(default=None, exclude_if=lambda value: value is None)

    advanced: MediaAdvancedOptions | None = None

    @model_validator(mode="before")
    @classmethod
    def parse_media_preferences(cls, value):
        if not isinstance(value, dict):
            return value
        value = dict(value)
        if value.get("media_type") == "audio":
            if set(value) - set(cls.model_fields):
                raise ValueError("Unsupported audio request fields")
            options = MusicOptions if value.get("operation") == "text_to_music" else SpeechOptions
            if options is MusicOptions:
                for name, allowed in (("intent", {"description"}), ("advanced", {"provider", "model", "parameters"})):
                    if isinstance(value.get(name), dict) and set(value[name]) - allowed:
                        raise ValueError(f"Unsupported music {name} fields")
            value["output"] = options.model_validate(value.get("output", {}))
        elif value.get("media_type") == "video":
            if set(value) - set(cls.model_fields):
                raise ValueError("Unsupported video request fields")
            if isinstance(value.get("intent"), dict) and set(value["intent"]) - {"description"}:
                raise ValueError("Unsupported video intent fields")
            advanced = value.get("advanced")
            if isinstance(advanced, dict) and set(advanced) - {"provider", "model", "parameters"}:
                raise ValueError("Unsupported advanced video fields")
            value["output"] = VideoOutputPreferences.model_validate(value.get("output", {}))
            value["references"] = [VideoReference.model_validate(ref) for ref in value.get("references", [])]
        else:
            value["output"] = MediaOutputPreferences.model_validate(value.get("output", {}))
            value["references"] = [MediaReference.model_validate(ref) for ref in value.get("references", [])]
        return value
