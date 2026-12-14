from datetime import date
import unittest

from ig_core.media.catalog import ModelLifecycle
from ig_core.media.selection import ModelCandidate
from ig_core.providers.openai.text_models import OPENAI_TEXT_MODELS
from ig_core.text_models import TextModelAvailability, TextRequirements, evaluate_text_models, resolve_text_model


class TextModelTests(unittest.TestCase):
    def setUp(self):
        self.luna, self.terra = OPENAI_TEXT_MODELS
        self.host = tuple(TextModelAvailability(metadata=model, configured=True, enabled=True)
                          for model in OPENAI_TEXT_MODELS)

    def test_default_override_and_explicit(self):
        self.assertEqual(resolve_text_model(self.host).selected, self.luna.candidate)
        self.assertEqual(resolve_text_model(self.host, default=self.terra.candidate).selected, self.terra.candidate)
        decision = resolve_text_model(self.host, default=self.terra.candidate, explicit=self.luna.candidate)
        self.assertEqual((decision.selected, decision.reason, decision.fallback_used), (self.luna.candidate, "explicit", False))

    def test_disabled_default_and_unknown_model_do_not_fall_back(self):
        models = (self.host[0].model_copy(update={"enabled": False}), self.host[1])
        decision = resolve_text_model(models)
        self.assertIsNone(decision.selected)
        self.assertEqual(decision.reason, "MODEL_DISABLED")
        self.assertTrue(decision.evaluations[1].eligible)
        self.assertEqual(resolve_text_model(models, explicit=self.terra.candidate).selected, self.terra.candidate)
        decision = resolve_text_model(models, default=ModelCandidate(provider="openai", model="unknown"))
        self.assertFalse(decision.rejected[0].registered)
        self.assertEqual(decision.reason, "MODEL_UNREGISTERED")

    def test_technical_and_host_constraints_are_independent(self):
        lifecycle = ModelLifecycle(deprecated=True, sunset_at=date(2026, 12, 10))
        metadata = self.luna.model_copy(update={"lifecycle": lifecycle, "structured_outputs": False})
        model = TextModelAvailability(metadata=metadata, configured=False, enabled=True, provider_enabled=False, available=False)
        before, = evaluate_text_models((model,), as_of=date(2026, 12, 9))
        self.assertFalse(before.available)
        self.assertFalse(before.configured)
        self.assertFalse(before.enabled)
        self.assertFalse(before.compatible)
        self.assertEqual({reason.code for reason in before.reasons},
                         {"PROVIDER_NOT_CONFIGURED", "PROVIDER_DISABLED", "MODEL_UNAVAILABLE", "STRUCTURED_OUTPUT_UNSUPPORTED"})
        after, = evaluate_text_models((model,), TextRequirements(operation="chat", max_output_tokens=3), as_of=date(2026, 12, 10))
        reasons = {reason["code"]: reason for reason in after.model_dump(mode="json")["reasons"]}
        self.assertIn("MODEL_SUNSET", reasons)
        self.assertIn("OPERATION_UNSUPPORTED", reasons)
        self.assertEqual(reasons["OUTPUT_TOKENS_UNSUPPORTED"]["constraint"],
                         {"field": "max_output_tokens", "requested": 3, "minimum": 16, "maximum": 128000})

    def test_output_caps_and_lower_model_limit_do_not_trigger_fallback(self):
        self.assertEqual((self.luna.max_output_tokens, self.terra.max_output_tokens), (128000, 128000))
        self.assertEqual(resolve_text_model(self.host, TextRequirements(max_output_tokens=128000)).selected,
                         self.luna.candidate)
        limited = self.luna.model_copy(update={"max_output_tokens": 32768})
        models = (self.host[0].model_copy(update={"metadata": limited}), self.host[1])
        decision = resolve_text_model(models, TextRequirements(max_output_tokens=32769))
        self.assertIsNone(decision.selected)
        self.assertEqual(decision.reason, "OUTPUT_TOKENS_UNSUPPORTED")
        self.assertTrue(decision.evaluations[1].eligible)
        constraint = decision.rejected[0].reasons[0].constraint
        self.assertEqual((constraint.requested, constraint.maximum), (32769, 32768))

    def test_ambiguous_unqualified_model_never_selects(self):
        other = self.host[0].model_copy(update={"metadata": self.luna.model_copy(update={"provider": "other"})})
        decision = resolve_text_model((*self.host, other), explicit=ModelCandidate(model=self.luna.id))
        self.assertEqual(decision.reason, "AMBIGUOUS_MODEL")
        self.assertIsNone(decision.selected)
        self.assertEqual(resolve_text_model((*self.host, other), explicit=other.metadata.candidate).selected,
                         other.metadata.candidate)
