from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class ProviderModelPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled_models: list[str] | None = Field(max_length=100)
    default_model: str | None = Field(max_length=200)


class TenantProviderConfigUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool | None = None
    credentials: dict[str, SecretStr] | None = None
    config: dict[str, Any] | None = None
    model_policies: dict[Literal["image", "video", "audio", "text"], ProviderModelPolicy] | None = None


class TenantProviderConfigResponse(BaseModel):
    provider: str
    enabled: bool
    has_credentials: bool
    config: dict[str, Any] = Field(default_factory=dict)
