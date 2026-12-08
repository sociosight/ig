"""Alibaba Model Studio Wan API translation. No job/control-plane dependency."""
from ig_core.media.technical import TechnicalCapabilities, ExecutionBehavior, ReferenceInputSlot

import base64
import json
import logging
import re
import time
from urllib.parse import urlparse, quote

import requests

from ig_core.providers.video_download import download_mp4
from ig_core.media.catalog import GenerationControls, IntegerRange, ModelMetadata, ProviderMetadata


from ig_core.providers.video import (
    ResolvedVideoRequest, VideoProviderAdapter, VideoProviderCompleted,
    VideoProviderConfigurationError, VideoProviderError, VideoProviderPending,
    VideoProviderTerminalError,
)

MAX_VIDEO_BYTES = 100 * 1024 * 1024
DOWNLOAD_DEADLINE_SECONDS = 60
API_TIMEOUT = (5, 20)
DOWNLOAD_TIMEOUT = (5, 10)
MAX_ERROR_JSON_BYTES = 16 * 1024
logger = logging.getLogger(__name__)

ERROR_CATEGORIES = {
    "InvalidParameter": "parameters",
    "invalid_request": "parameters",
    "InvalidApiKey": "authentication",
    "invalid_api_key": "authentication",
    "AccessDenied": "access",
    "access_denied": "access",
    "Arrearage": "balance",
    "ModelNotFound": "model",
    "Throttling.AllocationQuota": "quota",
    "insufficient_quota": "quota",
    "Throttling.RateQuota": "rate_limit",
    "InternalError": "transient",
    "ServiceUnavailable": "transient",
}
TASK_STATES = {"PENDING", "RUNNING", "SUCCEEDED", "FAILED", "CANCELED", "UNKNOWN"}


def _provider_uuid(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        return value


def _diagnostic_error_body(response):
    try:
        if len(response.content) <= MAX_ERROR_JSON_BYTES:
            return response.json()
    except (ValueError, requests.RequestException):
        pass
    return None


class AlibabaWanVideoProvider(VideoProviderAdapter):
    DEFAULT_MODEL = "wan3.0-video"
    CAPABILITIES = ProviderMetadata("Alibaba Model Studio", (ModelMetadata(
        DEFAULT_MODEL, "Wan 3.0 Video", GenerationControls(
            aspect_ratios=["16:9", "9:16", "1:1"], resolutions=["480p", "720p", "1080p"],
            duration_seconds=IntegerRange(min=2, max=30),
            reference_roles=["first_frame"], max_references=1,
            audio=True, count=IntegerRange(min=1, max=1), layout_types=["single"],
        ), technical=TechnicalCapabilities(
            input_media=("text", "image"), output_media=("video",),
            operations=("text_to_video", "image_to_video", "reference_image_conditioning",),
            execution=ExecutionBehavior(mode="asynchronous", polling_required=True),
            reference_inputs=(ReferenceInputSlot(name="first_frame", media_types=("image",), mime_types=("image/png", "image/jpeg", "image/webp"), roles=("first_frame",), max_count=1, max_bytes=10 * 1024 * 1024),),
            reference_mime_types=("image/png", "image/jpeg", "image/webp"),
            output_mime_types=("video/mp4",),
            max_prompt_characters=20000),
    ),))

    MODELS = frozenset(model.id for model in CAPABILITIES.models)

    @staticmethod
    def configuration_is_valid(config: dict) -> bool:
        base_url = config.get("base_url")
        try:
            parsed = urlparse(base_url) if isinstance(base_url, str) else None
            return bool(
                parsed and parsed.scheme == "https" and parsed.hostname
                and not (parsed.username or parsed.password or parsed.query or parsed.fragment)
                and parsed.path in ("", "/")
                and isinstance(config.get("default_models") or {}, dict)
            )
        except ValueError:
            return False

    def __init__(self, *, api_key: str, base_url: str, model: str):
        if not isinstance(api_key, str) or not api_key.strip():
            raise VideoProviderConfigurationError("Video provider credential api_key is required")
        if not self.configuration_is_valid({"base_url": base_url}):
            raise VideoProviderConfigurationError("Video provider requires an HTTPS base_url origin")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = self.resolve_model(model)

    @classmethod
    def from_config(cls, *, credentials: dict[str, str], config: dict, model: str):
        return cls(api_key=credentials.get("api_key"), base_url=config.get("base_url"), model=model)

    @staticmethod
    def _identifier(value) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", value):
            raise VideoProviderError("Video provider returned an invalid operation identifier")
        return value

    def _api(self, method: str, path: str, payload: dict | None = None, *, operation_id: str | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-DashScope-Async": "enable"})
        status = None
        try:
            with requests.request(
                method, self.base_url + path, headers=headers, json=payload,
                timeout=API_TIMEOUT, allow_redirects=False,
            ) as response:
                status = response.status_code
                if status != 200 and logger.isEnabledFor(logging.INFO):
                    self._log_response(method, status, payload, _diagnostic_error_body(response), operation_id)
                if status in (400, 401, 403, 404, 422):
                    raise VideoProviderTerminalError("Video provider rejected the request")
                if status != 200:
                    raise VideoProviderError("Video provider HTTP request failed")
                body = response.json()
        except (requests.RequestException, ValueError):
            self._log_response(method, status, payload, None, operation_id)
            # Do not retain raw error text, URLs, response bodies or headers.
            raise VideoProviderError("Video provider HTTP response unavailable") from None
        self._log_response(method, status, payload, body, operation_id)
        if not isinstance(body, dict):
            raise VideoProviderError("Video provider returned an invalid response")
        if body.get("code"):
            raise VideoProviderTerminalError("Video provider rejected the operation")
        return body

    def _log_response(self, method, status, payload, body, operation_id):
        if not logger.isEnabledFor(logging.INFO):
            return
        body = body if isinstance(body, dict) else {}
        output = body.get("output")
        output = output if isinstance(output, dict) else {}
        error = next((code for code in (body.get("code"), output.get("code"))
                      if isinstance(code, str) and code in ERROR_CATEGORIES), None)
        task_status = output.get("task_status")
        parameters = payload["parameters"] if payload else {}
        logger.info("video.wan.response %s", json.dumps({
            "phase": "submit" if method == "POST" else "poll",
            "http_status": status,
            "provider_error_code": error,
            "error_category": ERROR_CATEGORIES.get(error),
            "provider_request_id": _provider_uuid(body.get("request_id")),
            "provider_task_id": _provider_uuid(operation_id or output.get("task_id")),
            "provider_task_status": task_status if isinstance(task_status, str) and task_status in TASK_STATES else None,
            "requested_model": self.model,
            "requested_duration_seconds": parameters.get("duration"),
            "requested_resolution": parameters.get("resolution"),
            "usage": self._metadata(body).get("usage", {}),
        }, separators=(",", ":")))

    @staticmethod
    def _metadata(body: dict) -> dict:
        metadata = {}
        request_id = body.get("request_id")
        if isinstance(request_id, str) and re.fullmatch(r"[a-fA-F0-9-]{32,36}", request_id):
            metadata["request_id"] = request_id
        usage = body.get("usage")
        if isinstance(usage, dict):
            names = {"video_count": "video_count", "output_video_duration": "duration_seconds", "fps": "fps"}
            metadata["usage"] = {
                target: usage[key] for key, target in names.items()
                if type(usage.get(key)) in (int, float) and 0 <= usage[key] <= 10000
            }
        return metadata

    def submit(self, request: ResolvedVideoRequest) -> VideoProviderPending:
        if request.provider != "alibaba" or self.resolve_model(request.model) != self.model:
            raise VideoProviderConfigurationError("Video request does not match selected provider/model")
        from ig_core.media.validation import validate_resolved_video
        metadata = next(item for item in self.CAPABILITIES.models if item.id == self.model)
        validate_resolved_video(request, metadata)
        inputs = {"prompt": request.description}
        if request.references:
            reference = request.references[0]
            inputs["media"] = [{
                "type": "first_frame",
                "url": f"data:{reference.mime_type};base64,{base64.b64encode(reference.data).decode('ascii')}",
            }]
        body = self._api("POST", "/api/v1/services/aigc/video-generation/video-synthesis", {
            "model": self.model, "input": inputs,
            "parameters": {
                "resolution": request.resolution.upper(), "ratio": request.aspect_ratio,
                "duration": request.duration_seconds, "audio": request.audio,
            },
        })
        output = body.get("output") or {}
        if not isinstance(output, dict):
            raise VideoProviderError("Video provider returned an invalid submission")
        if output.get("task_status") not in {"PENDING", "RUNNING", "SUCCEEDED"}:
            raise VideoProviderTerminalError("Video provider could not start the operation")
        return VideoProviderPending("alibaba", self.model, self._identifier(output.get("task_id")), self._metadata(body))

    def poll(self, operation_id: str, checkpoint: dict) -> VideoProviderPending | VideoProviderCompleted:
        operation_id = self._identifier(operation_id)
        body = self._api("GET", f"/api/v1/tasks/{quote(operation_id, safe='')}", operation_id=operation_id)
        output = body.get("output") or {}
        if not isinstance(output, dict) or output.get("task_id") != operation_id:
            raise VideoProviderError("Video provider operation identity mismatch")
        status = output.get("task_status")
        if status in {"PENDING", "RUNNING"}:
            return VideoProviderPending("alibaba", self.model, operation_id, self._metadata(body))
        if status in {"FAILED", "CANCELED", "UNKNOWN"}:
            raise VideoProviderTerminalError("Video provider operation terminated without output")
        if status != "SUCCEEDED":
            raise VideoProviderError("Video provider returned an unsupported operation state")
        data = self._download(output.get("video_url"))
        return VideoProviderCompleted("alibaba", self.model, data, len(data), self._metadata(body))

    @staticmethod
    def _download(url: str) -> bytes:
        parsed = urlparse(url) if isinstance(url, str) else None
        if (
            not parsed or parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".aliyuncs.com") or parsed.username or parsed.password
            or parsed.fragment
        ):
            raise VideoProviderTerminalError("Video provider returned an unsupported output location")
        return download_mp4(url, max_bytes=MAX_VIDEO_BYTES, deadline_seconds=DOWNLOAD_DEADLINE_SECONDS,
                            timeout=DOWNLOAD_TIMEOUT, monotonic=time.monotonic)
