"""Verify the declared image limits and provider wire order without paid calls."""
from dataclasses import replace
import base64
import unittest
from unittest.mock import patch

import httpx2
from openai import OpenAI

from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.validation import MediaRequestValidationError, validate_media_request, validate_model_capabilities
from ig_core.providers.base import ImageProviderConfigurationError, ResolvedImageRequest
from ig_core.providers.google.image import GoogleImageProvider
from ig_core.providers.openai.image import OpenAIImageProvider
from tests.google_support import FLASH, SCENE, GoogleResponse, PNG, TEST_CREDENTIAL, image_bytes, scene_references


def image_request(provider, model, references):
    return ResolvedImageRequest(
        "Use reference image 4 as a foreground detail." if len(references) >= 4 else "A test scene.",
        "standard", "1:1", "auto", "single", None, None, references, provider, model,
    )


class ImageReferenceAdapterTests(unittest.TestCase):
    def assert_prompt(self, prompt, references):
        instructions = dict(SCENE)
        lines = [line for line in prompt.splitlines() if line.startswith("Reference image ")]
        self.assertEqual(len(lines), len(references))
        for index, (line, reference) in enumerate(zip(lines, references), 1):
            self.assertTrue(line.startswith(f"Reference image {index}: "))
            self.assertIn(instructions[reference.role], line)
            self.assertIn("Match it closely", line)
        if len(references) >= 4:
            self.assertIn("Use reference image 4 as a foreground detail.", prompt)

    def test_openai_multipart_order_and_each_model_limit(self):
        requests = []

        def handle(request):
            requests.append(request)
            request.read()
            return httpx2.Response(200, json={"created": 1, "data": [{"b64_json": base64.b64encode(PNG).decode()}]})

        with httpx2.Client(transport=httpx2.MockTransport(handle)) as transport:
            client = OpenAI(api_key=TEST_CREDENTIAL, http_client=transport)
            with patch("ig_core.providers.openai.image.OpenAI", return_value=client):
                adapter = OpenAIImageProvider(api_key=TEST_CREDENTIAL)
            for model in adapter.CAPABILITIES.models:
                slot, = model.technical.reference_inputs
                self.assertEqual(slot.max_count, 16)
                self.assertEqual(model.capabilities.max_references, slot.max_count)
                for count in (0, 1, 2, 4, 6, slot.max_count):
                    with self.subTest(model=model.id, count=count):
                        references = scene_references(count)[::-1]
                        adapter.generate(image_request("openai", model.id, references))
                        wire = requests[-1]
                        self.assertEqual(wire.url.path, "/v1/images/edits" if count else "/v1/images/generations")
                        if count:
                            positions = [wire.content.index(ref.data) for ref in references]
                            self.assertEqual(positions, sorted(positions))
                            self.assert_prompt(wire.content.decode("utf-8", errors="replace"), references)
                before = len(requests)
                with self.assertRaises(ImageProviderConfigurationError):
                    adapter.generate(image_request("openai", model.id, scene_references(slot.max_count + 1)))
                self.assertEqual(len(requests), before)

    @patch("ig_core.providers.google.image.requests.post", return_value=GoogleResponse())
    def test_google_inline_order_and_each_model_limit(self, http):
        adapter = GoogleImageProvider(api_key=TEST_CREDENTIAL)
        for model, expected_limit in ((adapter.DEFAULT_MODEL, 1), (FLASH, 14)):
            slot, = adapter.MODELS[model].technical.reference_inputs
            self.assertEqual(slot.max_count, expected_limit)
            self.assertEqual(adapter.MODELS[model].capabilities.max_references, slot.max_count)
            counts = (0, 1) if slot.max_count == 1 else (0, 1, 2, 4, 6, slot.max_count)
            for count in counts:
                with self.subTest(model=model, count=count):
                    references = scene_references(count)[::-1]
                    adapter.generate(image_request("google", model, references))
                    self.assertTrue(http.call_args.args[0].endswith(f"/{model}:generateContent"))
                    parts = http.call_args.kwargs["json"]["contents"][0]["parts"]
                    self.assertEqual([base64.b64decode(part["inlineData"]["data"]) for part in parts[1:]],
                                     [ref.data for ref in references])
                    self.assert_prompt(parts[0]["text"], references)
            http.reset_mock()
            with self.assertRaises(ImageProviderConfigurationError):
                adapter.generate(image_request("google", model, scene_references(slot.max_count + 1)))
            http.assert_not_called()

    @patch("ig_core.providers.google.image.requests.post")
    def test_rejects_invalid_strength_mime_dimensions_and_sizes_without_http(self, http):
        adapter = GoogleImageProvider(api_key=TEST_CREDENTIAL)
        reference, = scene_references(1)
        slot, = adapter.MODELS[FLASH].technical.reference_inputs
        large = replace(reference, data=b"x" * (slot.max_total_bytes // 2 + 1))
        for refs, message in (
            ([replace(reference, strength="extreme")], "strength"),
            ([replace(reference, mime_type="image/jpeg")], "MIME"),
            ([replace(reference, data=b"invalid image")], "MIME"),
            ([replace(reference, data=image_bytes(size=(8193, 1)))], "dimensions"),
            ([replace(reference, data=b"x" * (slot.max_bytes + 1))], "size"),
            ([large, large], "combined"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ImageProviderConfigurationError, message):
                adapter.generate(image_request("google", FLASH, refs))
        http.assert_not_called()

    def test_schema_and_catalog_reject_above_limits(self):
        for metadata in (*OpenAIImageProvider.CAPABILITIES.models, *GoogleImageProvider.CAPABILITIES.models):
            limit = metadata.capabilities.max_references
            refs = [{"artifact_id": ref.artifact_id, "role": ref.role, "strength": ref.strength}
                    for ref in scene_references(limit + 1)]
            for count in (limit, limit + 1):
                with self.subTest(model=metadata.id, count=count):
                    request = MediaGenerationRequest.model_validate({
                        "media_type": "image", "intent": {"description": "Scene"}, "references": refs[:count],
                    })
                    if count == limit:
                        validate_media_request(request)
                        validate_model_capabilities(request, metadata)
                    else:
                        with self.assertRaises(MediaRequestValidationError):
                            validate_media_request(request)
                            validate_model_capabilities(request, metadata)
