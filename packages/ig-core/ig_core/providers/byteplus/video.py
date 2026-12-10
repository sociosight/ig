"""International BytePlus ModelArk Seedance 2.5 video transport."""
import base64
from io import BytesIO
import json
import logging
import re
from urllib.parse import urlsplit

from PIL import Image
import requests

from ig_core.artifacts.preview_policy import MAX_VIDEO_BYTES
from ig_core.media.catalog import GenerationControls, IntegerRange, ModelMetadata, ProviderMetadata
from ig_core.media.technical import ExecutionBehavior, ReferenceInputSlot, TechnicalCapabilities
from ig_core.media.validation import MediaRequestValidationError, replace_video_reference_mentions, validate_resolved_video
from ig_core.providers.video import (
    ResolvedVideoRequest, VideoProviderAdapter, VideoProviderCompleted, VideoProviderConfigurationError,
    VideoProviderError, VideoProviderPending, VideoProviderRejected, VideoProviderTerminalError,
)
from ig_core.providers.video_download import VideoOutputLimitError, download_mp4

BASE_URL = "https://ark.ap-southeast.bytepluses.com"
TASKS = "/api/v3/contents/generations/tasks"
OUTPUT_HOST = "ark-content-generation-ap-southeast-1.tos-ap-southeast-1.volces.com"
FLASH = "dreamina-seedance-2-5-flash-261115"
STANDARD = "dreamina-seedance-2-5-260628"
ASPECTS = ("16:9", "4:3", "1:1", "3:4", "9:16", "21:9")
RESOLUTIONS = ("480p", "720p", "1080p", "4k")
HIGH_RESOLUTIONS = ("1080p", "4k")
DIMENSIONS = {
    "480p": ((854, 480), (752, 560), (640, 640), (560, 752), (480, 854), (992, 432)),
    "720p": ((1280, 720), (1112, 834), (960, 960), (834, 1112), (720, 1280), (1470, 630)),
    "1080p": ((1920, 1080), (1664, 1248), (1440, 1440), (1248, 1664), (1080, 1920), (2206, 946)),
    "4k": ((3840, 2160), (3326, 2494), (2880, 2880), (2494, 3326), (2160, 3840), (4398, 1886)),
}
FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}
IMAGE_LIMIT = 10 * 1024 * 1024
PENDING_STATES = {"queued", "running"}
TERMINAL_STATES = {"failed", "expired", "cancelled"}
TASK_ID = re.compile(r"cgt-[A-Za-z0-9-]{1,100}", re.ASCII)
REQUEST_ID = re.compile(r"(?:[a-fA-F0-9]{16,80}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})")
ERROR_CODES = {
    "AuthenticationError": "VIDEO_PROVIDER_ACCESS",
    "InvalidAuthentication": "VIDEO_PROVIDER_ACCESS",
    "AccessDenied": "VIDEO_PROVIDER_ACCESS",
    "ModelNotOpen": "VIDEO_PROVIDER_ACCESS",
    "InvalidEndpoint.NotFound": "VIDEO_PROVIDER_ACCESS",
    "AccountOverdue": "VIDEO_PROVIDER_QUOTA",
    "InsufficientBalance": "VIDEO_PROVIDER_QUOTA",
    "QuotaExceeded": "VIDEO_PROVIDER_QUOTA",
    "RateLimitExceeded": "VIDEO_PROVIDER_RATE_LIMIT",
    "InvalidParameter": "VIDEO_PROVIDER_INVALID_REQUEST",
    "MissingParameter": "VIDEO_PROVIDER_INVALID_REQUEST",
    "InputImageSensitiveContentDetected": "VIDEO_PROVIDER_REFERENCE_POLICY",
    "InputImageSensitiveContentDetected.Face": "VIDEO_PROVIDER_REFERENCE_POLICY",
    "InputTextSensitiveContentDetected": "VIDEO_PROVIDER_INVALID_REQUEST",
}
logger = logging.getLogger(__name__)


def _model(model_id, name, resolutions, *, automatic_selection=True):
    return ModelMetadata(model_id, name, GenerationControls(
        aspect_ratios=list(ASPECTS), resolutions=list(resolutions), default_resolution="720p", duration_seconds=IntegerRange(min=4, max=30),
        audio=True, reference_roles=["first_frame"], max_references=1, first_frame_aspect_from_source=True,
        count=IntegerRange(min=1, max=1), layout_types=["single"],
        higher_cost_resolutions=[value for value in resolutions if value in HIGH_RESOLUTIONS],
    ), technical=TechnicalCapabilities(
        input_media=("text", "image"), output_media=("video",), operations=("text_to_video", "image_to_video"),
        execution=ExecutionBehavior(mode="asynchronous", polling_required=True),
        reference_inputs=(ReferenceInputSlot(
            name="first_frame", media_types=("image",), mime_types=tuple(FORMATS.values()), roles=("first_frame",),
            max_count=1, max_bytes=IMAGE_LIMIT, min_image_edge=300, max_image_edge=6000,
            min_image_aspect=0.4, max_image_aspect=2.5,
        ),),
        reference_mime_types=tuple(FORMATS.values()), output_mime_types=("video/mp4",),
        output_frame_rate=24,
        video_resolution_formats={value: {
            "bit_depth": 10 if value in HIGH_RESOLUTIONS else 8,
            "codec": "hevc" if value in HIGH_RESOLUTIONS else None,
            "dimensions_by_aspect": dict(zip(ASPECTS, DIMENSIONS[value])),
        } for value in resolutions},
    ), automatic_selection=automatic_selection)


def _safe_fields(body):
    usage = body.get("usage")
    usage = usage if isinstance(usage, dict) else {}
    safe_usage = {name: usage[name] for name in ("completion_tokens", "total_tokens")
                  if type(usage.get(name)) is int and 0 <= usage[name] <= 10**10}
    media = {name: body[name] for name, values in (("resolution", RESOLUTIONS), ("ratio", ASPECTS))
             if body.get(name) in values}
    for name, limit in (("duration", 30), ("frames", 720), ("framespersecond", 60)):
        if type(body.get(name)) is int and 0 < body[name] <= limit:
            media[name] = body[name]
    if type(body.get("generate_audio")) is bool:
        media["generate_audio"] = body["generate_audio"]
    return {"usage": safe_usage, "reported_output": media}


def _safe_id(value, pattern):
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


class BytePlusSeedanceVideoProvider(VideoProviderAdapter):
    DEFAULT_MODEL = FLASH
    MODELS = frozenset({FLASH, STANDARD})
    CAPABILITIES = ProviderMetadata("BytePlus ModelArk", (
        _model(FLASH, "Seedance 2.5 Flash", RESOLUTIONS[:2]),
        _model(STANDARD, "Seedance 2.5 Standard", RESOLUTIONS, automatic_selection=False),
    ))

    @classmethod
    def configuration_is_valid(cls, config):
        return isinstance(config, dict) and config.get("base_url") in (None, BASE_URL, BASE_URL + "/")

    @classmethod
    def from_config(cls, *, credentials, config, model):
        key = credentials.get("api_key")
        if not isinstance(key, str) or not 0 < len(key) <= 4096 or any(not "!" <= char <= "~" for char in key):
            raise VideoProviderConfigurationError("BytePlus requires a valid API key")
        if not cls.configuration_is_valid(config):
            raise VideoProviderConfigurationError("BytePlus requires the official Singapore API origin")
        return cls(key, cls.resolve_model(model))

    def __init__(self, api_key, model):
        self._api_key = api_key
        self.model = self.resolve_model(model)

    def _api(self, method, path, *, operation_id=None, requested=None, payload=None):
        status, request_id = None, None
        try:
            with requests.request(method, BASE_URL + path, json=payload, timeout=(5, 20), allow_redirects=False,
                                  headers={"Authorization": "Bearer " + self._api_key, "Accept": "application/json"}) as response:
                status = response.status_code
                request_id = _safe_id(response.headers.get("X-Request-Id") or response.headers.get("X-Tt-Logid"), REQUEST_ID)
                try:
                    body = response.json()
                except ValueError:
                    body = None
        except requests.RequestException:
            body = None
        requested = requested if isinstance(requested, dict) else {}
        requested_resolution = requested.get("resolution")
        requested_duration = requested.get("duration_seconds")
        fields = body if isinstance(body, dict) else {}
        state = fields.get("status")
        error = fields.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        code = code if isinstance(code, str) and code in ERROR_CODES else None
        logger.info("video.byteplus.response %s", json.dumps({
            "phase": "submit" if method == "POST" else "poll", "http_status": status,
            "provider_request_id": request_id, "provider_task_id": operation_id or _safe_id(fields.get("id"), TASK_ID),
            "task_state": state if isinstance(state, str) and state in PENDING_STATES | TERMINAL_STATES | {"succeeded"} else None,
            "provider_error_code": code, "requested_model": self.model,
            "requested_resolution": requested_resolution if requested_resolution in RESOLUTIONS else None,
            "requested_duration_seconds": requested_duration if type(requested_duration) is int and 4 <= requested_duration <= 30 else None, **_safe_fields(fields),
        }, separators=(",", ":")))
        # Transport errors, 5xx and malformed successful submissions remain
        # ambiguous. No reply can authorize a second paid submission.
        if method == "GET" and status == 429:
            raise VideoProviderError("Video provider polling is temporarily rate limited")
        if status in (400, 401, 403, 404, 422, 429):
            fallback = {401: "VIDEO_PROVIDER_ACCESS", 403: "VIDEO_PROVIDER_ACCESS",
                        429: "VIDEO_PROVIDER_RATE_LIMIT"}.get(status, "VIDEO_PROVIDER_INVALID_REQUEST")
            raise VideoProviderRejected(ERROR_CODES.get(code, fallback))
        if status not in (200, 201) or not isinstance(body, dict):
            raise VideoProviderError("Video provider HTTP response unavailable")
        if method == "POST" and error:
            raise VideoProviderError("Video provider submission outcome is uncertain")
        return body, request_id

    def submit(self, request: ResolvedVideoRequest):
        if request.provider != "byteplus" or request.model != self.model:
            raise VideoProviderConfigurationError("Video request does not match selected provider/model")
        model = next(item for item in self.CAPABILITIES.models if item.id == self.model)
        validate_resolved_video(request, model)
        prompt = replace_video_reference_mentions(request.description, ("first frame",) if request.references else ())
        content = [{"type": "text", "text": prompt}]
        if request.references:
            reference = request.references[0]
            self._validate_image(reference)
            encoded = base64.b64encode(reference.data).decode("ascii")
            content.append({"type": "image_url", "role": "first_frame",
                            "image_url": {"url": f"data:{reference.mime_type};base64,{encoded}"}})
        requested = {"resolution": request.resolution, "duration_seconds": request.duration_seconds}
        payload = {"model": self.model, "content": content, "duration": request.duration_seconds,
                   "resolution": request.resolution, "generate_audio": request.audio, "output_format": "mp4"}
        if not request.references:
            payload["ratio"] = request.aspect_ratio
        body, request_id = self._api("POST", TASKS, requested=requested, payload=payload)
        task_id = _safe_id(body.get("id"), TASK_ID)
        if task_id is None:
            raise VideoProviderError("Video provider did not return a valid task ID")
        return VideoProviderPending("byteplus", self.model, task_id,
                                    {"requested": requested, "submit_request_id": request_id})

    def poll(self, operation_id, checkpoint):
        if not _safe_id(operation_id, TASK_ID):
            raise VideoProviderTerminalError("Invalid video provider task ID")
        requested = checkpoint.get("requested", {})
        body, request_id = self._api("GET", f"{TASKS}/{operation_id}", operation_id=operation_id, requested=requested)
        if body.get("id") != operation_id:
            raise VideoProviderTerminalError("Video provider task identity mismatch")
        if body.get("model") not in (None, self.model):
            raise VideoProviderTerminalError("Video provider returned a different model")
        state = body.get("status")
        if not isinstance(state, str):
            raise VideoProviderError("Video provider returned an invalid task state")
        if state in PENDING_STATES:
            return VideoProviderPending("byteplus", self.model, operation_id, checkpoint)
        if state in TERMINAL_STATES:
            error = body.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            raise VideoProviderRejected(ERROR_CODES.get(code, "VIDEO_PROVIDER_FAILED")
                                        if isinstance(code, str) else "VIDEO_PROVIDER_FAILED")
        if state != "succeeded":
            raise VideoProviderError("Video provider returned an unsupported task state")
        resolution = body.get("resolution")
        if resolution is not None and requested.get("resolution") and (
                not isinstance(resolution, str) or resolution.lower() != requested["resolution"]):
            raise VideoProviderTerminalError("Video provider returned a different resolution")
        content = body.get("content")
        data = self._download(content.get("video_url") if isinstance(content, dict) else None)
        return VideoProviderCompleted("byteplus", self.model, data, len(data),
            {**_safe_fields(body), "task_id": operation_id, "request_id": request_id,
             "submit_request_id": checkpoint.get("submit_request_id")})

    @staticmethod
    def _validate_image(reference):
        try:
            with Image.open(BytesIO(reference.data), formats=list(FORMATS)) as image:
                if (FORMATS.get(image.format) != reference.mime_type or not all(300 <= edge <= 6000 for edge in image.size)
                    or not 0.4 <= image.width / image.height <= 2.5 or getattr(image, "is_animated", False)):
                    raise ValueError
                image.verify()
        except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
            raise MediaRequestValidationError("Unsupported first-frame image dimensions or format") from None

    @staticmethod
    def _download(url):
        try:
            parsed = urlsplit(url) if isinstance(url, str) else None
            if (not parsed or parsed.scheme != "https" or parsed.hostname != OUTPUT_HOST or not parsed.path
                or parsed.port not in (None, 443) or parsed.username is not None or parsed.password is not None
                or parsed.fragment or any(ord(char) < 33 for char in url)):
                raise ValueError
        except ValueError:
            raise VideoProviderTerminalError("Video provider returned an unsupported output location") from None
        try:
            return download_mp4(url, max_bytes=MAX_VIDEO_BYTES, deadline_seconds=60, timeout=(5, 10))
        except VideoOutputLimitError:
            raise VideoProviderRejected("VIDEO_PROVIDER_OUTPUT_TOO_LARGE") from None
