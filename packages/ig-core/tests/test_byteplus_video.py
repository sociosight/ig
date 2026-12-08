"""Standalone non-billable transport tests for the installed Seedance adapter."""
from dataclasses import replace
from io import BytesIO
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image
import requests

from ig_core.media.validation import MediaRequestValidationError
from ig_core.providers.byteplus.video import BASE_URL, FLASH, OUTPUT_HOST, STANDARD, TASKS, BytePlusSeedanceVideoProvider
from ig_core.providers.runtime import ProviderRuntimeConfig, create_video_adapter
from ig_core.providers.video import ResolvedVideoReference, ResolvedVideoRequest, VideoProviderError, VideoProviderRejected
from ig_core.providers.video import VideoProviderTerminalError

TASK = "cgt-test-123"
URL = f"https://{OUTPUT_HOST}/file.mp4?X-Signed=private"
MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00"


def response(body, status=200, **headers):
    item = MagicMock(status_code=status, headers=headers)
    item.json.return_value = body
    item.__enter__.return_value = item
    return item


def request(model=FLASH, **changes):
    return replace(ResolvedVideoRequest("A moving sea", "byteplus", model, 5, "16:9", "720p", False), **changes)


class BytePlusTests(unittest.TestCase):
    def adapter(self, model=FLASH):
        return create_video_adapter(BytePlusSeedanceVideoProvider,
            ProviderRuntimeConfig(provider="byteplus", credentials={"api_key": "test-only"}, model=model))

    def test_models_translate_exact_output_without_an_implicit_upgrade(self):
        for model, resolution, seconds, audio in (
            (FLASH, "480p", 4, False), (FLASH, "720p", 30, True),
            (STANDARD, "1080p", 4, True), (STANDARD, "4k", 30, False),
        ):
            with self.subTest(model=model, resolution=resolution), patch(
                "ig_core.providers.byteplus.video.requests.request", return_value=response({"id": TASK}),
            ) as call:
                result = self.adapter(model).submit(request(model, resolution=resolution, duration_seconds=seconds, audio=audio))
                self.assertEqual((result.operation_id, result.model), (TASK, model))
                self.assertEqual(call.call_args.args, ("POST", BASE_URL + TASKS))
                self.assertEqual(call.call_args.kwargs["json"], {"model": model,
                    "content": [{"type": "text", "text": "A moving sea"}], "duration": seconds, "resolution": resolution,
                    "ratio": "16:9", "generate_audio": audio, "output_format": "mp4"})
                self.assertFalse(call.call_args.kwargs["allow_redirects"])
        with patch("ig_core.providers.byteplus.video.requests.request") as call:
            for bad in (request(resolution="4k"), request(duration_seconds=3), request(duration_seconds=31)):
                with self.assertRaises(MediaRequestValidationError):
                    self.adapter().submit(bad)
            call.assert_not_called()

    def test_first_frame_uses_direct_base64_and_source_aspect(self):
        encoded = BytesIO()
        Image.new("RGB", (360, 480)).save(encoded, "PNG")
        ref = ResolvedVideoReference("image", "image/png", encoded.getvalue())
        for model in (FLASH, STANDARD):
            with self.subTest(model=model), patch(
                "ig_core.providers.byteplus.video.requests.request", return_value=response({"id": TASK}),
            ) as call:
                self.adapter(model).submit(request(model, references=[ref], aspect_ratio=None))
                body = call.call_args.kwargs["json"]
                self.assertNotIn("ratio", body)
                self.assertEqual(body["content"][1]["role"], "first_frame")
                self.assertTrue(body["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
            with self.assertRaisesRegex(MediaRequestValidationError, "first-frame image aspect ratio"):
                self.adapter(model).submit(request(model, references=[ref]))

    def test_checkpoints_states_safe_diagnostics_and_download_security(self):
        adapter = self.adapter(STANDARD)
        checkpoint = {"requested": {"resolution": "4k", "duration_seconds": 5}}
        states = [response({"id": TASK, "status": "queued"}), response({"id": TASK, "status": "running"}),
            response({"id": TASK, "model": STANDARD, "status": "succeeded", "content": {"video_url": URL},
                      "resolution": "4k", "duration": 5, "framespersecond": 24, "usage": {"completion_tokens": 42}},
                     **{"X-Request-Id": "0123456789abcdef"})]
        output = response({})
        output.iter_content.return_value = [MP4]
        output.headers["Content-Type"] = "video/mp4"
        with patch("ig_core.providers.byteplus.video.requests.request", side_effect=states) as call, patch(
            "ig_core.providers.video_download.requests.get", return_value=output,
        ) as get, self.assertLogs("ig_core.providers.byteplus.video", "INFO") as logs:
            for _ in range(2):
                self.assertEqual(adapter.poll(TASK, checkpoint).operation_id, TASK)
            result = adapter.poll(TASK, checkpoint)
        self.assertEqual(result.data, MP4)
        self.assertEqual(result.metadata["usage"], {"completion_tokens": 42})
        self.assertEqual(result.metadata["reported_output"]["framespersecond"], 24)
        self.assertEqual([item.args for item in call.call_args_list], [("GET", BASE_URL + TASKS + "/" + TASK)] * 3)
        self.assertNotIn("headers", get.call_args.kwargs)
        self.assertFalse(get.call_args.kwargs["allow_redirects"])
        self.assertTrue(any("0123456789abcdef" in log for log in logs.output))
        self.assertTrue(all("private" not in log and "test-only" not in log for log in logs.output))

        for location in ("http://" + OUTPUT_HOST, f"https://user:secret@{OUTPUT_HOST}/x",
                         f"https://{OUTPUT_HOST}:444/x", f"https://{OUTPUT_HOST}.invalid/x",
                         "https://another-bucket.tos-ap-southeast-1.volces.com/x", f"https://{OUTPUT_HOST}/x#y"):
            with self.subTest(location=location), patch("ig_core.providers.video_download.requests.get") as get:
                with self.assertRaises(VideoProviderTerminalError):
                    adapter._download(location)
                get.assert_not_called()
        oversized = response({})
        oversized.headers.update({"Content-Type": "video/mp4", "Content-Length": str(100 * 1024**2 + 1)})
        with patch("ig_core.providers.video_download.requests.get", return_value=oversized):
            with self.assertRaisesRegex(VideoProviderRejected, "VIDEO_PROVIDER_OUTPUT_TOO_LARGE"):
                adapter._download(URL)
        oversized.iter_content.assert_not_called()

    def test_definite_rejections_do_not_expose_body_and_transport_stays_ambiguous(self):
        for status, error, expected in (
            (401, "AuthenticationError", "VIDEO_PROVIDER_ACCESS"),
            (403, "AccountOverdue", "VIDEO_PROVIDER_QUOTA"),
            (429, "RateLimitExceeded", "VIDEO_PROVIDER_RATE_LIMIT"),
            (400, "InvalidParameter", "VIDEO_PROVIDER_INVALID_REQUEST"),
            (400, "InputImageSensitiveContentDetected", "VIDEO_PROVIDER_REFERENCE_POLICY"),
        ):
            with patch("ig_core.providers.byteplus.video.requests.request",
                       return_value=response({"error": {"code": error, "message": "private"}}, status)) as call:
                with self.assertRaisesRegex(VideoProviderRejected, expected):
                    self.adapter().submit(request())
                call.assert_called_once()
        with patch("ig_core.providers.byteplus.video.requests.request", side_effect=requests.Timeout("private")) as call:
            with self.assertRaisesRegex(VideoProviderError, "^Video provider HTTP response unavailable$"):
                self.adapter().submit(request())
            call.assert_called_once()
        for state in ("failed", "expired", "cancelled"):
            with patch("ig_core.providers.byteplus.video.requests.request", return_value=response({"id": TASK, "status": state})):
                with self.assertRaises(VideoProviderTerminalError):
                    self.adapter().poll(TASK, {})
