from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from ig_core.media.resolver import (
    ExecutionRequirements, MediaPlanningRequest, ModelAvailability, evaluate_models, plan_media_capabilities,
    resolve_model_selection,
)
from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.selection import ModelCandidate, ModelSelectionPolicy
from ig_core.media.technical import ReferenceMetadata
from ig_core.providers.alibaba.video import AlibabaWanVideoProvider
from ig_core.providers.byteplus.video import BytePlusSeedanceVideoProvider
from ig_core.providers.google.music import GoogleMusicProvider
from ig_core.providers.kling.video import KlingVideoProvider
from ig_core.providers.openai.speech import OpenAISpeechProvider


def availability(provider, model, **overrides):
    values = {"configured": True, "enabled": True, "lifecycle_available": True, **overrides}
    return ModelAvailability(provider=provider, metadata=model, **values)


def source(id_, **overrides):
    return ReferenceMetadata(**{"artifact_id": id_, "media_type": "image", "mime_type": "image/png",
                               "size_bytes": 128, "width": 512, "height": 512, **overrides})


def video(*, refs=(), **options):
    return MediaGenerationRequest.model_validate({
        "media_type": "video", "intent": {"description": "Pan across a still harbor."},
        "output": options, "references": [{"artifact_id": id_, "role": role} for id_, role in refs],
    })


def codes(result):
    return {reason.code for reason in result.reasons}


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("provider I/O")))
        alibaba = {model.id: model for model in AlibabaWanVideoProvider.CAPABILITIES.models}
        self.happy = availability("alibaba", alibaba["happywan"])
        self.wan = availability("alibaba", alibaba["wan3.0-video"], default_preference="default")
        self.kling = availability("kling", KlingVideoProvider.CAPABILITIES.models[0], default_preference="default")
        seedance = BytePlusSeedanceVideoProvider.CAPABILITIES.models
        flash = next(model for model in seedance if model.id == BytePlusSeedanceVideoProvider.DEFAULT_MODEL)
        self.flash = availability("byteplus", flash, priority=(1,))
        self.standard = availability("byteplus", next(model for model in seedance if model.id != flash.id))
        self.catalog = (self.wan, self.happy, self.kling)

    def tearDown(self):
        self.http.assert_not_called()

    def test_auto_order_host_priority_defaults_and_opt_in(self):
        self.assertEqual(resolve_model_selection(video(), self.catalog).selected, self.wan.candidate)
        self.assertEqual(resolve_model_selection(video(), (self.kling, self.wan)).selected, self.kling.candidate)
        self.assertEqual(resolve_model_selection(video(), (
            replace(self.wan, priority=(2,)), self.flash)).selected, self.flash.candidate)
        self.assertIsNone(resolve_model_selection(video(duration_seconds=45), self.catalog).selected)
        happy = replace(self.happy, default_preference="explicit")
        self.assertEqual(resolve_model_selection(video(duration_seconds=45), (self.wan, happy)).selected, happy.candidate)
        self.assertEqual(resolve_model_selection(video(), (self.wan, happy)).selected, happy.candidate)

    def test_preferred_and_locked_and_ambiguous_ids(self):
        policies = [
            (ModelSelectionPolicy(mode="LOCKED", candidates=(self.wan.candidate,)), None),
            (ModelSelectionPolicy(mode="PREFERRED", candidates=(self.wan.candidate,)), None),
            (ModelSelectionPolicy(mode="PREFERRED", candidates=(self.wan.candidate,), allow_fallback=True),
             self.kling.candidate),
            (ModelSelectionPolicy(mode="PREFERRED", candidates=(self.wan.candidate, self.kling.candidate)),
             self.kling.candidate),
        ]
        for policy, expected in policies:
            with self.subTest(policy=policy):
                result = resolve_model_selection(video(resolution="4k"), self.catalog, policy=policy)
                self.assertEqual(result.selected, expected)
                self.assertEqual(result.fallback_used, policy.allow_fallback)
        duplicate_name = replace(self.kling, provider="other")
        policy = ModelSelectionPolicy(mode="PREFERRED", candidates=(ModelCandidate(model=self.kling.metadata.id),))
        result = resolve_model_selection(video(), (self.kling, duplicate_name), policy=policy)
        self.assertIsNone(result.selected)
        self.assertIn("MODEL_AMBIGUOUS", codes(result.rejected[0]))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            evaluate_models(video(), (self.kling, self.kling))

    def test_availability_is_independent_of_technical_compatibility(self):
        for changes, code in (
            ({"configured": False}, "PROVIDER_NOT_CONFIGURED"),
            ({"provider_enabled": False}, "PROVIDER_DISABLED"),
            ({"enabled": False}, "MODEL_DISABLED"),
            ({"lifecycle_available": False}, "MODEL_SUNSET"),
        ):
            with self.subTest(code=code):
                candidate, = evaluate_models(video(), (replace(self.wan, **changes),))
                self.assertFalse(candidate.eligible)
                self.assertFalse(candidate.available)
                self.assertTrue(candidate.compatible)
                self.assertIn(code, codes(candidate))
        unsupported, = evaluate_models(video(), (
            replace(self.wan, execution=ExecutionRequirements(supports_polling=False)),
        ))
        self.assertTrue(unsupported.available)
        self.assertIn("EXECUTION_UNSUPPORTED", codes(unsupported))

    def test_45_second_constraint_and_native_4k_reason_serialization(self):
        request = video(duration_seconds=45)
        accepted, rejected = evaluate_models(request, (self.happy, self.wan))
        self.assertTrue(accepted.compatible)
        constraint = rejected.model_dump(mode="json")["reasons"][0]["constraint"]
        self.assertEqual(constraint, {"field": "output.duration_seconds", "requested": 45, "minimum": 2, "maximum": 30})
        flash, standard = evaluate_models(video(resolution="4k", aspect_ratio="21:9"), (self.flash, self.standard))
        self.assertIn("RESOLUTION_UNSUPPORTED", codes(flash))
        self.assertTrue(standard.compatible)
        self.assertEqual(standard.candidate, self.standard.candidate)
        self.assertIn("NATIVE_AUDIO_REQUIRED", codes(evaluate_models(video(audio=False), (self.kling,))[0]))

    def test_metadata_unknown_unavailable_and_known(self):
        request = video(refs=(("vehicle", "vehicle"),))
        candidate, = evaluate_models(request, (self.happy,))
        self.assertIsNone(candidate.compatible)
        self.assertFalse(candidate.eligible)
        self.assertNotIn("vehicle", candidate.reasons[0].message)
        candidate, = evaluate_models(request, (self.happy,), references=())
        self.assertEqual(codes(candidate), {"REFERENCE_INCOMPATIBLE"})
        candidate, = evaluate_models(request, (self.happy,), references=(source("vehicle", width=None),))
        self.assertIsNone(candidate.compatible)
        self.assertFalse(candidate.eligible)
        self.assertTrue(evaluate_models(
            request, (self.happy,), references=(source("vehicle", width=None),), allow_unverified_references=True,
        )[0].eligible)
        for updates, code in (
            ({"mime_type": "image/gif"}, "REFERENCE_MIME_UNSUPPORTED"),
            ({"media_type": "video"}, "INPUT_MEDIA_UNSUPPORTED"),
            ({"width": 20}, "REFERENCE_DIMENSIONS_UNSUPPORTED"),
            ({"width": 7000, "height": 7000}, "REFERENCE_DIMENSIONS_UNSUPPORTED"),
            ({"size_bytes": 1024 * 1024 + 1}, "REFERENCE_SIZE_UNSUPPORTED"),
        ):
            item, = evaluate_models(request, (self.happy,), references=(source("vehicle", **updates),))
            self.assertIn(code, codes(item))

    def test_frame_combinations_and_combined_budget(self):
        refs = (("first", "first_frame"), ("last", "last_frame"))
        meta = tuple(source(id_) for id_, _ in refs)
        accepted, rejected = evaluate_models(video(refs=refs, aspect_ratio=None), (self.happy, self.kling), references=meta)
        self.assertTrue(accepted.compatible)
        self.assertIn("REFERENCE_SLOT_UNSUPPORTED", codes(rejected))
        mix = (("first", "first_frame"), ("car", "vehicle"))
        happy, kling = evaluate_models(video(refs=mix), (self.happy, self.kling),
                                       references=(source("car"), source("first")))
        self.assertIn("REFERENCE_SLOT_UNSUPPORTED", codes(happy))
        self.assertTrue(kling.compatible)
        refs = mix + (("object", "object"), ("pose", "pose"))
        result, = evaluate_models(video(refs=refs), (self.kling,),
                                  references=tuple(source(id_, size_bytes=10 * 1024 * 1024) for id_, _ in refs))
        self.assertIn("REFERENCE_SIZE_UNSUPPORTED", codes(result))
        self.assertEqual(result.reasons[0].constraint.maximum, 30 * 1024 * 1024)
        too_many, = evaluate_models(video(refs=tuple(("same", "vehicle") for _ in range(9))), (self.happy,))
        self.assertIn("REFERENCE_COUNT_UNSUPPORTED", codes(too_many))

    def test_hook_is_pure_from_host_and_does_not_mutate_request(self):
        request = video()
        original = request.model_dump()

        def hook(value):
            value.output.resolution = "4k"
            raise ValueError("untrusted adapter internals")

        checked = Mock(side_effect=hook)
        candidate, = evaluate_models(request, (replace(self.wan, validate_options=checked),))
        self.assertEqual(request.model_dump(), original)
        checked.assert_called_once()
        self.assertEqual(codes(candidate), {"MODEL_OPTIONS_UNSUPPORTED"})
        self.assertNotIn("internals", candidate.reasons[0].message)

    def test_partial_intent_does_not_union_duration_and_resolution(self):
        models = (self.happy, self.standard)
        duration = MediaPlanningRequest(media_type="video", output={"duration_seconds": 45})
        preferred, unsuitable = plan_media_capabilities(duration, models)
        self.assertIsNone(preferred.eligibility.compatible)
        self.assertTrue(preferred.options)
        self.assertFalse(preferred.eligibility.eligible)
        self.assertIn("DURATION_UNSUPPORTED", codes(unsuitable.eligibility))
        self.assertTrue(all(not plan.options for plan in plan_media_capabilities(
            duration.model_copy(update={"output": {"duration_seconds": 45, "resolution": "4k"}}), models)))
        planned, = plan_media_capabilities(MediaPlanningRequest(media_type="video", output={"resolution": "4k"}), (self.standard,))
        self.assertTrue(planned.options[0].video_resolution_formats["4k"].dimensions_by_aspect)

    def test_partial_model_first_controls_follow_operation_and_reference_metadata(self):
        plan, = plan_media_capabilities(MediaPlanningRequest(media_type="video", operation="image_to_video"), (self.happy,))
        option, = plan.options
        self.assertEqual(option.controls.aspect_ratios, [])
        self.assertEqual(option.controls.reference_roles, ["first_frame", "last_frame"])
        self.assertEqual(set(option.requires), {"prompt", "references"})
        with_ratio, = plan_media_capabilities(MediaPlanningRequest(
            media_type="video", operation="image_to_video", output={"aspect_ratio": "16:9"}), (self.happy,))
        self.assertFalse(with_ratio.eligibility.compatible)
        self.assertIn("ASPECT_RATIO_UNSUPPORTED", codes(with_ratio.eligibility))
        planned, = plan_media_capabilities(MediaPlanningRequest(media_type="video", operation="reference_to_video",
            prompt="Use this vehicle", output={"duration_seconds": 45},
            references=({"artifact_id": "car", "role": "vehicle"},)), (self.happy,), references=(source("car"),))
        self.assertTrue(planned.eligibility.compatible)
        self.assertFalse(planned.eligibility.eligible)
        self.assertEqual([slot.name for slot in planned.options[0].reference_inputs], ["reference_images"])

    def test_speech_and_music_options_remain_separate(self):
        speech = availability("openai", OpenAISpeechProvider.CAPABILITIES.models[0])
        music = availability("google", GoogleMusicProvider.CAPABILITIES.models[0])
        for op, intended, other in (("text_to_speech", speech, music), ("text_to_music", music, speech)):
            request = MediaGenerationRequest.model_validate(
                {"media_type": "audio", "operation": op, "intent": {"description": "A quiet harbor"}})
            intended_result, other_result = evaluate_models(request, (intended, other))
            self.assertTrue(intended_result.compatible)
            self.assertIn("OPERATION_UNSUPPORTED", codes(other_result))
        speech_plan, music_plan = plan_media_capabilities(MediaPlanningRequest(media_type="audio",
            output={"voice": "coral"}), (speech, music))
        self.assertEqual([option.operation for option in speech_plan.options], ["text_to_speech"])
        self.assertFalse(music_plan.options)
        unknown_voice, = plan_media_capabilities(MediaPlanningRequest(media_type="audio", operation="text_to_speech",
            output={"voice": "unknown-voice"}), (speech,))
        self.assertIn("MODEL_OPTIONS_UNSUPPORTED", codes(unknown_voice.eligibility))
        bad_duration, = plan_media_capabilities(MediaPlanningRequest(media_type="audio", operation="text_to_music",
            output={"duration_seconds": 86400}), (music,))
        self.assertIn("MODEL_OPTIONS_UNSUPPORTED", codes(bad_duration.eligibility))
