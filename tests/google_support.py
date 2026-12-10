"""Synthetic Google HTTP fixtures; no credentials or external calls."""
import base64
import json
from io import BytesIO

from PIL import Image

from ig_core.providers.base import ResolvedImageReference

def image_bytes(color=(12, 23, 34), *, format="PNG", size=(16, 16)):
    with BytesIO() as out:
        Image.new("RGB", size, color).save(out, format=format)
        return out.getvalue()


PNG = image_bytes()
JPEG = image_bytes(format="JPEG")
WEBP = image_bytes(format="WEBP")
TEST_CREDENTIAL = "test-only-not-a-google-key"
MODEL = "gemini-3.1-flash-lite-image"

FLASH = "gemini-3.1-flash-image"
SCENE = (
    ("character", "character's identity"),
    ("outfit", "clothing design"),
    ("environment", "location characteristics"),
    ("object", "object's recognizable shape"),
    ("vehicle", "vehicle's silhouette"),
    ("style", "visual style"),
)


def scene_references(count):
    return [ResolvedImageReference(
        f"artifact-{index}", SCENE[index % len(SCENE)][0], "strong", "image/png",
        f"scene-{index}.png", image_bytes((index, 23, 34)),
    ) for index in range(count)]


def response_body(*, data=PNG, mime_type="image/png"):
    return {
        "candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": "Provider prose that must not be persisted"},
            {"inlineData": {"mimeType": mime_type, "data": base64.b64encode(data).decode("ascii")}},
        ]}}],
        "responseId": "test-response-1", "usageMetadata": {
            "promptTokenCount": 10, "candidatesTokenCount": 20, "totalTokenCount": 30,
            "private": "not-for-persistence",
        }, "raw_secret": TEST_CREDENTIAL,
    }


class GoogleResponse:
    def __init__(self, body=None, *, status=200, raw=None):
        self.status_code = status
        self.data = raw if raw is not None else json.dumps(body if body is not None else response_body()).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.data), chunk_size):
            yield self.data[offset:offset + chunk_size]
