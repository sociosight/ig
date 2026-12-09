import base64
from hashlib import sha256
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch
import wave

import av
import requests

from ig_core.artifacts.audio import inspect_audio
from ig_core.media.music import MusicGenerationRequest, MusicProviderError
from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.validation import validate_media_request, validate_model_capabilities
from ig_core.providers.google import music
from ig_core.providers.runtime import ProviderRuntimeConfig


def wav_fixture():
    stream = BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        audio.writeframes(bytes(44100 * 4 // 4))
    return stream.getvalue()


def mp3_fixture():
    stream = BytesIO()
    with av.open(stream, "w", format="mp3") as container:
        audio = container.add_stream("libmp3lame", rate=44100)
        for _ in range(10):
            frame = av.AudioFrame(format="s16p", samples=1152, layout="stereo")
            frame.sample_rate = 44100
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            container.mux(audio.encode(frame))
        container.mux(audio.encode(None))
    return stream.getvalue()


def response_json(document, status=200):
    data = json.dumps(document).encode()
    response = Mock(status_code=status)
    response.headers = {"Content-Type": "application/json", "Content-Length": str(len(data))}
    response.raw = BytesIO(data)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    return response


def interaction(data, mime):
    return {"status": "completed", "model": music.MODEL, "id": "lyria_test_123",
            "usage": {"total_tokens": 22, "unexpected": "private"},
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": "Piano intro"}]},
                      {"type": "model_output", "content": [{"type": "audio", "mime_type": mime,
                                                           "data": base64.b64encode(data).decode()}]}]}


class MusicContractTests(unittest.TestCase):
    def setUp(self):
        self.adapter = music.GoogleMusicProvider.from_runtime(ProviderRuntimeConfig("google", {"api_key": "test-only"}, music.MODEL))
        self.post = self.enterContext(patch.object(music.requests, "post"))

    def test_music_schema_defaults_and_rejects_contradictory_or_unsupported_controls(self):
        body = {"media_type": "audio", "operation": "text_to_music", "intent": {"description": "Piano"}}
        request = MediaGenerationRequest.model_validate(body)
        self.assertTrue(request.output.instrumental)
        validate_media_request(request)
        model, = self.adapter.CAPABILITIES.models
        validate_model_capabilities(request, model)
        for output in ({"lyrics": "Words"}, {"voice": "marin"}, {"bpm": 70},
                       {"duration_seconds": True}, {"duration_seconds": 1.1}, {"output_format": "ogg"}):
            with self.subTest(output=output), self.assertRaises(ValueError):
                MediaGenerationRequest.model_validate({**body, "output": output})
        for bad in ({"references": [{"artifact_id": "image"}]}, {"intent": {"description": " "}}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_media_request(MediaGenerationRequest.model_validate({**body, **bad}))
        with self.assertRaisesRegex(ValueError, "180"):
            validate_model_capabilities(MediaGenerationRequest.model_validate(
                {**body, "output": {"duration_seconds": 181}}), model)
        with self.assertRaises(ValueError):
            validate_model_capabilities(MediaGenerationRequest.model_validate(
                {**body, "operation": "text_to_speech"}), model)
        with self.assertRaises(ValueError):
            music.GoogleMusicProvider("test-only", "lyria-3-pro-preview")

    def test_mp3_exact_submission_and_verified_artifact(self):
        audio = mp3_fixture()
        self.post.return_value = response_json(interaction(audio, "audio/mp3"))
        result = self.adapter.generate(MusicGenerationRequest(description="Gentle piano", duration_seconds=60))
        self.post.assert_called_once()
        args, kwargs = self.post.call_args
        self.assertEqual(args, ("https://generativelanguage.googleapis.com/v1beta/interactions",))
        self.assertEqual(kwargs["headers"]["Api-Revision"], "2026-05-20")
        self.assertEqual(kwargs["headers"]["x-goog-api-key"], "test-only")
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(set(kwargs["json"]), {"input", "model", "store"})
        self.assertEqual(kwargs["json"]["model"], "lyria-3.5")
        self.assertFalse(kwargs["json"]["store"])
        for guidance in ("Gentle piano", "approximately 60 seconds", "Instrumental only", "No singing",
                         "No spoken words", "No vocal accompaniment"):
            self.assertIn(guidance, kwargs["json"]["input"])
        self.assertEqual(result.artifact.data, audio)
        self.assertEqual(result.artifact.mime_type, "audio/mpeg")
        self.assertEqual(result.artifact.metadata["sha256"], sha256(audio).hexdigest())
        measured = result.artifact.metadata
        self.assertEqual(measured["requested_music"]["duration_seconds"], 60)
        self.assertGreater(measured["duration_seconds"], 0.2)
        self.assertLess(measured["duration_seconds"], 0.4)
        self.assertEqual((measured["channels"], measured["sample_rate"], measured["codec"]), (2, 44100, "mp3"))
        self.assertEqual(measured["generated_music_text"], "Piano intro")
        self.assertEqual(result.metadata["provider_evidence"]["usage"], {"total_tokens": 22})
        self.assertEqual(result.metadata["provider_evidence"]["list_price_estimate"]["amount_minor"], 8)

    def test_wav_song_with_lyrics_and_structure(self):
        audio = wav_fixture()
        document = interaction(audio, "audio/wav")
        del document["id"]
        self.post.return_value = response_json(document)
        result = self.adapter.generate(MusicGenerationRequest(
            description="Gentle piano", instrumental=False, lyrics="A light across the water",
            structure="Piano intro, one verse", output_format="wav", mood="hopeful", style="cinematic"))
        body = self.post.call_args.kwargs["json"]
        self.assertEqual(body["response_format"], {"type": "audio", "mime_type": "audio/wav"})
        for text in ("sung vocals", "A light across the water", "Piano intro, one verse", "hopeful", "cinematic"):
            self.assertIn(text, body["input"])
        self.assertNotIn("No singing", body["input"])
        self.assertEqual(result.artifact.data, audio)
        self.assertEqual(result.artifact.metadata["duration_seconds"], 0.25)
        self.assertTrue(result.artifact.metadata["creator_lyrics_supplied"])

    def test_rejects_corrupt_missing_mismatched_duplicate_and_oversized_audio(self):
        mp3 = mp3_fixture()
        for format_, audio in (("mp3", mp3[:-1]), ("mp3", mp3[:len(mp3)//2]),
                               ("mp3", b"ID3" + bytes(100)), ("wav", wav_fixture()[:-2])):
            with self.subTest(format_=format_, size=len(audio)), self.assertRaises(ValueError):
                inspect_audio(audio, format_)
        valid = interaction(mp3, "audio/mpeg")
        block = valid["steps"][1]["content"][0]
        for items in ([], [block, block], [{**block, "mime_type": "audio/wav"}],
                      [{**block, "data": "%%%"}], [{**block, "data": base64.b64encode(wav_fixture()).decode()}]):
            with self.subTest(count=len(items)), self.assertRaisesRegex(MusicProviderError, "MUSIC_INVALID_AUDIO"):
                self.post.return_value = response_json({**valid, "steps": [{"type": "model_output", "content": items}]})
                self.adapter.generate(MusicGenerationRequest(description="Piano"))
        self.post.return_value = response_json(valid)
        self.post.return_value.headers["Content-Length"] = str(music.MAX_RESPONSE_BYTES + 1)
        with self.assertRaisesRegex(MusicProviderError, "MUSIC_SUBMISSION_UNCERTAIN"):
            self.adapter.generate(MusicGenerationRequest(description="Piano"))
        with patch.object(music, "MAX_ENCODED_AUDIO", 8):
            self.post.return_value = response_json(valid)
            with self.assertRaisesRegex(MusicProviderError, "MUSIC_INVALID_AUDIO"):
                self.adapter.generate(MusicGenerationRequest(description="Piano"))

    def test_safe_errors_and_no_transport_retry(self):
        cases = [(429, {}, "MUSIC_PROVIDER_QUOTA"), (403, {}, "MUSIC_PROVIDER_ACCESS"),
                 (400, {"error": {"code": "recitation", "message": "private"}}, "MUSIC_PROVIDER_MODERATION"),
                 (200, {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}, "MUSIC_PROVIDER_MODERATION"),
                 (500, {"error": {"message": "private"}}, "MUSIC_SUBMISSION_UNCERTAIN"),
                 (200, {"status": "in_progress"}, "MUSIC_SUBMISSION_UNCERTAIN")]
        for status, payload, code in cases:
            with self.subTest(status=status, code=code):
                self.post.return_value = response_json(payload, status)
                with self.assertRaises(MusicProviderError) as error:
                    self.adapter.generate(MusicGenerationRequest(description="Piano"))
                self.assertEqual(error.exception.code, code)
                self.assertNotIn("private", str(error.exception))
        self.post.reset_mock()
        self.post.side_effect = requests.ReadTimeout("private key and URL")
        with self.assertRaisesRegex(MusicProviderError, "MUSIC_SUBMISSION_UNCERTAIN") as error:
            self.adapter.generate(MusicGenerationRequest(description="Piano"))
        self.assertNotIn("private", str(error.exception))
        self.post.assert_called_once()
