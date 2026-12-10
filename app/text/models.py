"""Tenant policy for the shared text catalog."""
from dataclasses import dataclass

from ig_core.media.selection import ModelCandidate
from ig_core.providers.openai.text_models import OPENAI_TEXT_MODELS
from ig_core.text_models import TextModelAvailability, TextModelMetadata, resolve_text_model

from app.media.model_governance import ModelGovernanceError, model_policy

PROVIDER = "openai"
MODE = "text"


class OpenAITextCatalog:
    """Governance view of the adapter-owned catalog."""

    @dataclass(frozen=True)
    class Catalog:
        models: tuple[TextModelMetadata, ...] = OPENAI_TEXT_MODELS

    CAPABILITIES = Catalog()
    DEFAULT_MODEL = next(model.id for model in OPENAI_TEXT_MODELS if model.recommended)

    @staticmethod
    def configuration_is_valid(config):
        # Text only uses the provider's official endpoint and shared key.
        return True


@dataclass(frozen=True)
class TenantTextModels:
    models: tuple[TextModelAvailability, ...]
    default: ModelCandidate | None
    configuration_error: str | None = None

    def discovery(self):
        decision = resolve_text_model(self.models, default=self.default)
        return {
            "default_model": self.default.model if self.default else OpenAITextCatalog.DEFAULT_MODEL,
            "default_source": "application" if self.default else "recommended",
            "default_reasons": [reason.model_dump(mode="json") for item in decision.rejected for reason in item.reasons],
            "models": [
                {
                    **host.metadata.model_dump(mode="json"),
                    "enabled": host.enabled,
                    "eligibility": evaluation.model_dump(mode="json"),
                }
                for host, evaluation in zip(self.models, decision.evaluations, strict=True)
            ],
        }


def tenant_text_models(row) -> TenantTextModels:
    config = row.config_json if row is not None else {}
    error = None
    try:
        policy = model_policy(OpenAITextCatalog, config, MODE)
        enabled = policy.enabled
        default = ModelCandidate(provider=PROVIDER, model=policy.default) if policy.source == "tenant_default" else None
    except (ModelGovernanceError, ValueError):
        enabled, default = (), None
        error = "Text model settings are invalid."
    return TenantTextModels(
        models=tuple(TextModelAvailability(
            metadata=model, enabled=model.id in enabled, configured=bool(row and row.encrypted_credentials),
            provider_enabled=bool(row and row.enabled), available=error is None,
        ) for model in OPENAI_TEXT_MODELS),
        default=default,
        configuration_error=error,
    )
