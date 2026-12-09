"""Google Gemini Interactions adapter for a single, stateless Lyria generation."""
import base64
from hashlib import sha256
import json
import re
from time import monotonic

import requests

from ig_core.artifacts.audio import MAX_AUDIO_BYTES, inspect_audio
from ig_core.artifacts.types import ArtifactPayload
from ig_core.execution.result import Completed
from ig_core.media.catalog import GenerationControls, IntegerRange, ModelMetadata, ProviderMetadata
from ig_core.media.music import AUDIO_MIME_TYPES, MusicCapabilities, MusicGenerationRequest, MusicProviderError
from ig_core.media.technical import ExecutionBehavior, TechnicalCapabilities
from ig_core.providers.runtime import ProviderRuntimeConfig

MODEL = "lyria-3.5"
INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"
MAX_ENCODED_AUDIO = 4 * ((MAX_AUDIO_BYTES + 2) // 3)
MAX_RESPONSE_BYTES = MAX_ENCODED_AUDIO + 128 * 1024
MAX_TEXT_OUTPUT = 8192
REQUEST_SECONDS = 150
_BLOCK_REASONS = {"safety", "prohibited_content", "recitation", "blocked", "blocklist"}
_USAGE_FIELDS = ("total_input_tokens", "total_output_tokens", "total_tokens")


def music_prompt(request: MusicGenerationRequest) -> str:
    parts = [f"Compose one original piece of music.\n\n{request.description}"]
    if request.mood:
        parts.append(f"Mood: {request.mood}")
    if request.style:
        parts.append(f"Musical style: {request.style}")
    if request.duration_seconds is not None:
        parts.append(f"Aim for approximately {request.duration_seconds} seconds of music.")
    if request.structure:
        parts.append(f"Intended musical structure: {request.structure}")
    if request.instrumental:
        parts.append("Instrumental only. No singing. No spoken words. No vocal accompaniment.")
    else:
        parts.append("Compose a song with sung vocals.")
        if request.lyrics:
            parts.append(f"Use these creator-provided original lyrics:\n{request.lyrics}")
    return "\n\n".join(parts)


def _json_body(response, limit, deadline):
    size = response.headers.get("Content-Length")
    if size is not None and (not size.isdecimal() or int(size) > limit):
        raise ValueError("Response size is outside bounds")
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError("Unexpected response encoding")
    body = bytearray()
    # read1 returns available bytes, so a slow trickle cannot keep a large read
    # open while bypassing the elapsed-time check.
    while monotonic() < deadline:
        part = response.raw.read1(min(65536, limit - len(body) + 1))
        if not part and monotonic() < deadline:
            return json.loads(body)
        if not part:
            break
        body.extend(part)
        if len(body) > limit:
            break
    raise ValueError("Response exceeded time or size bounds")


def _blocked(document):
    for name in ("error", "promptFeedback", "prompt_feedback"):
        value = document.get(name)
        if isinstance(value, dict):
            for field in ("code", "status", "blockReason", "block_reason", "reason"):
                reason = value.get(field)
                if isinstance(reason, str) and reason.lower() in _BLOCK_REASONS:
                    return True
    return False


def _evidence(document):
    values = {"api_revision": API_REVISION}
    interaction_id = document.get("id")
    if isinstance(interaction_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,240}", interaction_id):
        values["interaction_id"] = interaction_id
    usage = document.get("usage")
    if isinstance(usage, dict):
        counters = {key: usage[key] for key in _USAGE_FIELDS
                    if type(usage.get(key)) is int and 0 <= usage[key] <= 10**9}
        if counters:
            values["usage"] = counters
    return values


def _parse_output(document, expected_format, evidence):
    compatible_mimes = ("audio/mpeg", "audio/mp3") if expected_format == "mp3" else ("audio/wav",)
    def invalid():
        return MusicProviderError("MUSIC_INVALID_AUDIO", "Provider returned missing or invalid audio", evidence=evidence)

    steps = document.get("steps")
    if not isinstance(steps, list) or len(steps) > 64:
        raise invalid()
    audio = None
    text = ""
    for step in steps:
        if not isinstance(step, dict):
            raise invalid()
        if step.get("type") != "model_output":
            continue
        content = step.get("content")
        if not isinstance(content, list) or len(content) > 64:
            raise invalid()
        for block in content:
            if not isinstance(block, dict):
                raise invalid()
            if block.get("type") == "text" and isinstance(block.get("text"), str) and len(text) < MAX_TEXT_OUTPUT:
                text = (text + ("\n" if text else "") + block["text"][:MAX_TEXT_OUTPUT])[:MAX_TEXT_OUTPUT]
            if block.get("type") == "audio":
                encoded = block.get("data")
                if (audio is not None or block.get("mime_type") not in compatible_mimes
                        or not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_ENCODED_AUDIO):
                    raise invalid()
                try:
                    audio = base64.b64decode(encoded, validate=True)
                except ValueError:
                    raise invalid() from None
    if audio is None:
        raise invalid()
    try:
        measured = inspect_audio(audio, expected_format)
    except ValueError:
        raise invalid() from None
    return audio, measured, text


class GoogleMusicProvider:
    DEFAULT_MODEL = MODEL
    MUSIC = MusicCapabilities(
        formats=("mp3", "wav"), default_format="mp3", max_prompt_characters=8192,
        vocals=True, max_lyrics_characters=8192, max_target_duration_seconds=180, prompt_guided_structure=True,
    )
    CAPABILITIES = ProviderMetadata("Google", (ModelMetadata(
        MODEL, "Lyria 3.5", GenerationControls(
            aspect_ratios=[], count=IntegerRange(min=1, max=1), layout_types=["single"]),
        technical=TechnicalCapabilities(
            input_media=("text",), output_media=("audio",), operations=("text_to_music",),
            execution=ExecutionBehavior(mode="synchronous"), output_mime_types=tuple(AUDIO_MIME_TYPES.values()),
            max_prompt_characters=MUSIC.max_prompt_characters),
        music=MUSIC, enabled_by_default=False,
    ),))

    def __init__(self, api_key: str, model: str):
        if model != MODEL:
            raise ValueError("Unsupported Google music model")
        if not isinstance(api_key, str) or not api_key or not all("!" <= char <= "~" for char in api_key):
            raise ValueError("Google music requires tenant Gemini API credentials")
        self._api_key = api_key

    @classmethod
    def configuration_is_valid(cls, config: dict) -> bool:
        return isinstance(config, dict)

    @classmethod
    def from_runtime(cls, runtime: ProviderRuntimeConfig):
        if runtime.provider != "google" or runtime.endpoint is not None:
            raise ValueError("Google music uses the Gemini Developer API endpoint")
        return cls(runtime.credentials.get("api_key"), runtime.model or cls.DEFAULT_MODEL)

    def generate(self, request: MusicGenerationRequest) -> Completed:
        resolved = self.MUSIC.resolve(request)
        output_format = resolved.output_format
        mime = AUDIO_MIME_TYPES[output_format]
        body = {"model": MODEL, "input": music_prompt(resolved), "store": False}
        if output_format == "wav":
            body["response_format"] = {"type": "audio", "mime_type": mime}
        deadline = monotonic() + REQUEST_SECONDS
        try:
            with requests.post(INTERACTIONS_URL, json=body, headers={
                "x-goog-api-key": self._api_key, "Api-Revision": API_REVISION,
                "Accept-Encoding": "identity",
            }, timeout=(5, 110), allow_redirects=False, stream=True) as response:
                status = response.status_code
                if status in {401, 403, 404}:
                    raise MusicProviderError("MUSIC_PROVIDER_ACCESS", "Verify Gemini API key, billing and model access")
                if status in {402, 429}:
                    raise MusicProviderError("MUSIC_PROVIDER_QUOTA", "Google reported a billing, quota or rate limit")
                if status in {400, 422}:
                    try:
                        details = _json_body(response, 65536, deadline)
                    except (OSError, ValueError, requests.RequestException):
                        details = {}
                    if isinstance(details, dict) and _blocked(details):
                        raise MusicProviderError("MUSIC_PROVIDER_MODERATION", "Google blocked the music request")
                    raise MusicProviderError("MUSIC_PROVIDER_REJECTED", "Google rejected the music request")
                if status != 200:
                    raise MusicProviderError("MUSIC_SUBMISSION_UNCERTAIN", "Google completion and billing could not be confirmed")
                content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
                if content_type != "application/json":
                    raise ValueError("Unexpected response content type")
                document = _json_body(response, MAX_RESPONSE_BYTES, deadline)
        except MusicProviderError:
            raise
        except Exception:
            # Neither request exceptions nor provider body fragments are safe to log.
            raise MusicProviderError("MUSIC_SUBMISSION_UNCERTAIN", "Google response could not be confirmed") from None
        if not isinstance(document, dict):
            raise MusicProviderError("MUSIC_SUBMISSION_UNCERTAIN", "Google response could not be confirmed")
        evidence = _evidence(document)
        if _blocked(document):
            raise MusicProviderError("MUSIC_PROVIDER_MODERATION", "Google blocked the music request", evidence=evidence)
        if (document.get("status", "completed") != "completed" or "error" in document
                or document.get("model", MODEL) != MODEL):
            raise MusicProviderError("MUSIC_SUBMISSION_UNCERTAIN", "Google did not confirm Lyria 3.5 completion", evidence=evidence)
        data, measured, text = _parse_output(document, output_format, evidence)
        evidence["list_price_estimate"] = {"amount_minor": 8, "currency": "USD", "unit": "song"}
        payload = ArtifactPayload("audio", mime, output_format, data, {
            **measured, "sha256": sha256(data).hexdigest(),
            "operation": resolved.operation, "provider": "google", "model": MODEL,
            "requested_music": resolved.model_dump(exclude={"description", "operation", "lyrics"}, exclude_none=True),
            "creator_lyrics_supplied": resolved.lyrics is not None,
            "provider_evidence": evidence,
            **({"generated_music_text": text} if text else {}),
        })
        return Completed(provider="google", model=MODEL, artifact=payload, metadata={"provider_evidence": evidence})
