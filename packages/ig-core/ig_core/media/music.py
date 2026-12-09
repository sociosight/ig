"""Provider-neutral controls and execution protocol for text-to-music."""
from typing import Annotated, ClassVar, Literal, Protocol, TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from ig_core.execution.result import Completed

if TYPE_CHECKING:
    from ig_core.media.catalog import ModelMetadata, ProviderMetadata
    from ig_core.providers.runtime import ProviderRuntimeConfig

Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8192)]
CreativeDirection = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)]
AudioFormat = Literal["mp3", "wav"]
AUDIO_MIME_TYPES = {"mp3": "audio/mpeg", "wav": "audio/wav"}


class MusicOptions(BaseModel):
    """Creative preferences for one original track."""
    model_config = ConfigDict(extra="forbid", frozen=True)

    instrumental: bool = Field(default=True, strict=True)
    duration_seconds: int | None = Field(default=None, ge=1, le=86400, strict=True)
    mood: CreativeDirection | None = None
    style: CreativeDirection | None = None
    structure: CreativeDirection | None = None
    lyrics: Description | None = None
    output_format: AudioFormat | None = None

    @model_validator(mode="after")
    def validate_lyrics(self):
        if self.instrumental and self.lyrics is not None:
            raise ValueError("Lyrics require a vocal song. Set instrumental to false.")
        return self


class MusicGenerationRequest(MusicOptions):
    operation: Literal["text_to_music"] = "text_to_music"
    description: Description


class MusicCapabilities(BaseModel):
    formats: tuple[AudioFormat, ...]
    default_format: AudioFormat
    max_prompt_characters: int
    vocals: bool = False
    max_lyrics_characters: int | None = None
    max_target_duration_seconds: int | None = None
    prompt_guided_structure: bool = False

    def resolve(self, request: MusicGenerationRequest) -> MusicGenerationRequest:
        if len(request.description) > self.max_prompt_characters:
            raise ValueError(f"Music description exceeds {self.max_prompt_characters} characters")
        if not request.instrumental and not self.vocals:
            raise ValueError("Model does not support vocal music")
        if request.lyrics and len(request.lyrics) > (self.max_lyrics_characters or 0):
            raise ValueError("Unsupported lyrics or lyrics length")
        if request.duration_seconds is not None:
            if self.max_target_duration_seconds is None:
                raise ValueError("Model does not support a target music duration")
            if request.duration_seconds > self.max_target_duration_seconds:
                raise ValueError(f"Target music duration cannot exceed {self.max_target_duration_seconds} seconds")
        if request.structure is not None and not self.prompt_guided_structure:
            raise ValueError("Model does not support music structure guidance")
        output_format = request.output_format or self.default_format
        if output_format not in self.formats:
            raise ValueError("Unsupported music output format")
        return request.model_copy(update={"output_format": output_format})


def resolve_model_music(metadata: "ModelMetadata", request: MusicGenerationRequest, level: str) -> MusicGenerationRequest:
    technical = metadata.technical
    if (technical is None or request.operation not in technical.operations
            or "text" not in technical.input_media or "audio" not in technical.output_media
            or metadata.music is None or level not in metadata.supported_interface_levels):
        raise ValueError("Model does not support requested music generation")
    return metadata.music.resolve(request)


class MusicProviderError(RuntimeError):
    """Sanitized failure with bounded evidence suitable for durable execution records."""

    def __init__(self, code: str, message: str, *, evidence: dict | None = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.evidence = evidence or {}


class MusicProvider(Protocol):
    CAPABILITIES: ClassVar["ProviderMetadata"]

    @classmethod
    def configuration_is_valid(cls, config: dict) -> bool: ...

    @classmethod
    def from_runtime(cls, runtime: "ProviderRuntimeConfig") -> "MusicProvider": ...

    def generate(self, request: MusicGenerationRequest) -> Completed: ...
