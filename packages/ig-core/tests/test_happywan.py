from base64 import b64decode
from dataclasses import replace
from io import BytesIO
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from ig_core.media.validation import MediaRequestValidationError
from ig_core.providers.alibaba.video import AlibabaWanVideoProvider
from ig_core.providers.video import (
    ResolvedVideoReference, ResolvedVideoRequest, VideoProviderConfigurationError, VideoProviderError,
    VideoProviderRejected, VideoProviderTerminalError,
)

ORIGIN = "https://workspace-test.ap-southeast-1.maas.aliyuncs.com"
MODELS = ("happywan", "happywan-prime")


def reference(role, color="red", size=(256, 256)):
    with BytesIO() as data:
        Image.new("RGB", size, color).save(data, "PNG")
        return ResolvedVideoReference(color, "image/png", data.getvalue(), role)


def response(body, status=200):
    import json
    reply = Mock(status_code=status, content=json.dumps(body).encode())
    reply.json.return_value = body
    reply.__enter__ = Mock(return_value=reply)
    reply.__exit__ = Mock(return_value=False)
    return reply


class HappyWanAdapterTests(unittest.TestCase):
    def setUp(self):
        self.http = self.enterContext(patch("ig_core.providers.alibaba.video.requests.request"))
        self.http.return_value = response({"output": {"task_id": "task-1", "task_status": "PENDING"}})

    def adapter(self, model="happywan", origin=ORIGIN):
        return AlibabaWanVideoProvider(api_key="test-not-a-key", base_url=origin, model=model)

    def request(self, model="happywan", **fields):
        request = ResolvedVideoRequest("A mountain at sunrise", "alibaba", model, 45, "16:9", "480p", False)
        return replace(request, **fields)

    def test_models_post_exact_native_duration_and_audio(self):
        for model in MODELS:
            entry = next(item for item in AlibabaWanVideoProvider.CAPABILITIES.models if item.id == model)
            self.assertEqual(entry.capabilities.duration_seconds.model_dump(), {"min": 2, "max": 45})
            self.assertEqual(entry.technical.output_frame_rate, 24)
            for duration in (2, 5, 15, 30, 31, 45):
                with self.subTest(model=model, duration=duration):
                    enabled = duration % 2 == 0
                    self.http.reset_mock()
                    result = self.adapter(model).submit(self.request(model, duration_seconds=duration, audio=enabled))
                    self.http.assert_called_once()
                    self.assertEqual(result.operation_id, "task-1")
                    self.assertEqual(self.http.call_args.args, ("POST", f"{ORIGIN}/api/v1/services/aigc/video-generation/video-synthesis"))
                    kwargs = self.http.call_args.kwargs
                    self.assertEqual(kwargs["headers"]["X-DashScope-Async"], "enable")
                    self.assertFalse(kwargs["allow_redirects"])
                    self.assertEqual(kwargs["json"], {
                        "model": model, "input": {"prompt": "A mountain at sunrise"},
                        "parameters": {"reference_task_type": "auto", "duration": duration, "ratio": "16:9",
                                       "audio": enabled, "resolution": "480P", "output_format": "mp4"},
                    })
            for duration in (1, 46):
                with self.assertRaises(MediaRequestValidationError):
                    self.adapter(model).submit(self.request(model, duration_seconds=duration))

    def test_frame_modes_and_ordered_private_reference_mode(self):
        first, last = reference("first_frame"), reference("last_frame", "blue")
        for refs in ([first], [last], [last, first]):
            self.adapter().submit(self.request(description="Start from [[reference:1]].", aspect_ratio=None, references=refs))
            payload = self.http.call_args.kwargs["json"]
            self.assertEqual(payload["parameters"]["ratio"], "adaptive")
            self.assertEqual(payload["input"]["prompt"], f'Start from {refs[0].role.replace("_", " ")}.')
            self.assertEqual(payload["parameters"]["reference_task_type"], "auto")
            self.assertEqual([entry["type"] for entry in payload["input"]["media"]], [ref.role for ref in refs])
        refs = [reference("character"), reference("environment", "green"), reference("reference", "blue")]
        prompt = "Image 3 stands beside Image 1 in Image 2."
        self.adapter().submit(self.request(description=prompt, aspect_ratio="21:9", references=refs))
        payload = self.http.call_args.kwargs["json"]
        self.assertEqual(payload["parameters"]["reference_task_type"], "reference")
        self.assertEqual(payload["parameters"]["ratio"], "21:9")
        self.assertEqual(payload["input"]["prompt"].splitlines(), [
            prompt, "Use Image 1 as the character reference.", "Use Image 2 as the environment reference.",
        ])
        for item, ref in zip(payload["input"]["media"], refs, strict=True):
            self.assertEqual(item["type"], "reference_image")
            self.assertTrue(item["url"].startswith("data:image/png;base64,"))
            self.assertEqual(b64decode(item["url"].split(",", 1)[1]), ref.data)

    def test_six_roles_and_eight_image_boundary(self):
        roles = ("character", "outfit", "environment", "object", "vehicle", "style", "pose", "composition")
        colors = ("red", "orange", "green", "blue", "purple", "white", "black", "gray")
        refs = [reference(role, color) for role, color in zip(roles, colors)]
        for model in MODELS:
            self.adapter(model).submit(self.request(model, references=refs[:6],
                description="[[reference:1]] wears [[reference:2]] in [[reference:3]], holding [[reference:4]] beside [[reference:5]], in the style of [[reference:6]]."))
            payload = self.http.call_args.kwargs["json"]["input"]
            self.assertEqual(payload["prompt"].splitlines()[0],
                "Image 1 wears Image 2 in Image 3, holding Image 4 beside Image 5, in the style of Image 6.")
            self.assertEqual([b64decode(entry["url"].split(",", 1)[1]) for entry in payload["media"]],
                             [ref.data for ref in refs[:6]])
            self.adapter(model).submit(self.request(model, references=refs))
            self.assertEqual(len(self.http.call_args.kwargs["json"]["input"]["media"]), 8)
        self.http.reset_mock()
        with self.assertRaises(MediaRequestValidationError):
            self.adapter().submit(self.request(references=refs + [reference("object")]))
        with self.assertRaisesRegex(MediaRequestValidationError, "does not match an attached input"):
            self.adapter().submit(self.request(description="Use [[reference:7]]", references=refs[:6]))
        self.http.assert_not_called()

    def test_invalid_references_no_transport(self):
        first = reference("first_frame")
        for refs in ([first, reference("character")], [first, first], [reference("voice_track")],
                     [reference("last_frame", size=(239, 256))], [replace(first, data=b"not PNG")],
                     [replace(first, data=b"x" * (1024 * 1024 + 1))],
                     [replace(first, mime_type="image/jpeg")], [reference("last_frame", size=(4600, 4600))]):
            with self.assertRaises(MediaRequestValidationError):
                self.adapter().submit(self.request(description="Start from [[reference:1]].", aspect_ratio=None, references=refs))
        with self.assertRaisesRegex(MediaRequestValidationError, "adaptive"):
            self.adapter().submit(self.request(references=[first]))
        for origin in ("https://dashscope-intl.aliyuncs.com", "https://example.test", ORIGIN + ":8443"):
            with self.assertRaises(VideoProviderConfigurationError):
                self.adapter(origin=origin)
        self.http.assert_not_called()

    def test_nonretryable_states_and_safe_quota_diagnostics(self):
        adapter = self.adapter()
        for status in ("FAILED", "CANCELED", "UNKNOWN"):
            self.http.return_value = response({"output": {"task_status": status, "task_id": "task-1"}})
            with self.assertRaises(VideoProviderTerminalError):
                adapter.poll("task-1", {})
        self.http.return_value = response({"code": "Throttling.AllocationQuota", "message": "private-canary"}, 429)
        with self.assertLogs("ig_core.providers.alibaba.video", "INFO") as logs, self.assertRaises(VideoProviderRejected) as err:
            adapter.submit(self.request())
        self.assertEqual(err.exception.code, "VIDEO_PROVIDER_QUOTA")
        self.assertNotIn("private-canary", str(logs.output))
        self.http.return_value = response({"output": {"task_status": "RUNNING", "task_id": "other-task"}})
        with self.assertRaisesRegex(VideoProviderError, "identity mismatch"):
            adapter.poll("task-1", {})

    def test_usage_separates_output_duration_and_singapore_cost(self):
        self.http.return_value = response({
            "output": {"task_id": "task-1", "task_status": "SUCCEEDED",
                       "video_url": "https://example.oss-ap-southeast-1.aliyuncs.com/secret"},
            "usage": {"duration": 45.0, "input_video_duration": 0.0, "output_video_duration": 45.0,
                      "video_count": 1, "fps": 24, "SR": 480, "ratio": "16:9", "secret": "private-canary"},
        })
        for model, cost in (("happywan", 2.25), ("happywan-prime", 3.06)):
            adapter = self.adapter(model)
            with patch.object(adapter, "_download", return_value=b"video"):
                result = adapter.poll("task-1", {})
            self.assertEqual(result.metadata["estimated_cost"]["amount_usd"], cost)
            self.assertEqual(result.metadata["task_id"], "task-1")
            self.assertEqual(result.metadata["usage"], {
                "video_count": 1, "duration_seconds": 45, "total_duration_seconds": 45,
                "input_video_duration_seconds": 0, "fps": 24, "resolution": "480p", "aspect_ratio": "16:9",
            })
            self.assertNotIn("secret", str(result.metadata))
            self.assertEqual(self.http.call_args.args, ("GET", f"{ORIGIN}/api/v1/tasks/task-1"))
