"""Administrative contracts for the adapters registered in this application."""

import re
from dataclasses import dataclass
from typing import Literal

from app.media.model_governance import ModelGovernanceError
from ig_core.providers.byteplus.video import BASE_URL as BYTEPLUS_ORIGIN
from ig_core.providers.kling.video import BASE_URL as KLING_ORIGIN


@dataclass(frozen=True)
class ProviderField:
    name: str
    label: str
    required: bool = False
    choices: tuple[str, ...] = ()
    input_type: Literal["text", "url"] = "text"
    example: str | None = None


API_KEY = (ProviderField("api_key", "API key", required=True),)
CREDENTIAL_FIELDS = dict.fromkeys(("openai", "google", "alibaba", "kling", "byteplus"), API_KEY)
SETTING_FIELDS = {
    "alibaba": (ProviderField(
        "base_url", "Model Studio workspace HTTPS origin", required=True, input_type="url",
        example="https://workspace-id.ap-southeast-1.maas.aliyuncs.com",
    ),),
    "byteplus": (ProviderField("base_url", "ModelArk Singapore HTTPS origin", choices=(BYTEPLUS_ORIGIN,)),),
    "kling": (ProviderField("base_url", "Kling HTTPS origin", choices=(KLING_ORIGIN,)),),
}
GOVERNANCE_FIELDS = {"enabled_models", "default_models", "default_model"}

# Workspace-scoped public Model Studio endpoints. Exact matching excludes
# credentials, ports, redirects encoded in a path, and internal hostnames.
_ALIBABA_ORIGIN = re.compile(
    r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\."
    r"(?:ap-southeast-1|ap-northeast-1|cn-beijing|cn-hongkong|eu-central-1|us-east-1)\.maas\.aliyuncs\.com/?"
)


def valid_credential(value):
    return (
        isinstance(value, str)
        and 0 < len(value) <= 4096
        and all("!" <= character <= "~" for character in value)
        and not set(value) <= {"*", "."}
    )


def credentials_supplied(provider, credentials):
    return all(valid_credential(credentials.get(field.name)) for field in CREDENTIAL_FIELDS[provider] if field.required)


def validate_settings(provider, config):
    for field in SETTING_FIELDS.get(provider, ()):
        value = config.get(field.name)
        if value is None and not field.required:
            continue
        if not isinstance(value, str) or not (
            _ALIBABA_ORIGIN.fullmatch(value) if provider == "alibaba" else value.removesuffix("/") in field.choices
        ):
            raise ModelGovernanceError("A supported public provider HTTPS origin is required")
