"""Documented Responses API models with native Structured Outputs."""
from ig_core.text_models import TextModelMetadata

OPENAI_TEXT_MODELS = (
    # https://developers.openai.com/api/docs/models/gpt-6-luna
    TextModelMetadata(provider="openai", id="gpt-6-luna", display_name="GPT-6 Luna",
                      operations=("text_generation",), structured_outputs=True,
                      max_output_tokens=128_000, recommended=True),
    # https://developers.openai.com/api/docs/models/gpt-6.1-terra
    TextModelMetadata(provider="openai", id="gpt-6.1-terra", display_name="GPT-6.1 Terra",
                      operations=("text_generation",), structured_outputs=True, max_output_tokens=128_000),
)
