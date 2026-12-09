"""Authenticated deterministic processing, independent of model discovery."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.auth.dependencies import get_db
from app.auth.service_access import fail
from app.media.soundtrack import submit_soundtrack
from app.tenancy.context import TenantContext
from app.tenancy.dependencies import get_authenticated_tenant_context, require_same_origin_write
from ig_core.media.soundtrack import (
    MAX_DURATION_MS, MAX_MUSIC_BYTES, MAX_OUTPUT_BYTES, MAX_VIDEO_BYTES, MAX_VIDEO_EDGE, MAX_VIDEO_FPS,
    MAX_VIDEO_PIXELS, OPERATION, SoundtrackError, SoundtrackRequest,
)
from ig_core.media.validation import MediaRequestValidationError

router = APIRouter(prefix="/media/compositions", tags=["media processing"])


@router.get("/capabilities")
def get_composition_capabilities(context: TenantContext = Depends(get_authenticated_tenant_context)):
    if getattr(context, "caller_type", None) == "editor":
        fail(403, "COMPOSITION_UNAVAILABLE")
    return {
        "operation": OPERATION, "version": 1, "fit": ["trim", "loop", "trim_or_loop"],
        "max_duration_ms": MAX_DURATION_MS, "max_video_bytes": MAX_VIDEO_BYTES, "max_music_bytes": MAX_MUSIC_BYTES,
        "max_output_bytes": MAX_OUTPUT_BYTES, "max_video_edge": MAX_VIDEO_EDGE, "max_video_pixels": MAX_VIDEO_PIXELS,
        "max_video_fps": MAX_VIDEO_FPS, "video_codecs": ["h264", "hevc"], "music_containers": ["wav", "mp3"],
    }


@router.post("/soundtrack", status_code=202, dependencies=[Depends(require_same_origin_write)])
def create_soundtrack(request: SoundtrackRequest, http_request: Request,
                      context: TenantContext = Depends(get_authenticated_tenant_context), db: Session = Depends(get_db)):
    if getattr(context, "caller_type", None) == "editor":
        fail(403, "COMPOSITION_UNAVAILABLE")
    keys = http_request.headers.getlist("idempotency-key")
    if len(keys) != 1:
        fail(400, "INVALID_IDEMPOTENCY_KEY")
    try:
        return submit_soundtrack(db, context, request, keys[0])
    except MediaRequestValidationError:
        raise HTTPException(404, detail="Source Artifact is unavailable") from None
    except SoundtrackError as exc:
        raise HTTPException(404 if str(exc) == "Source Artifact is unavailable" else 422, detail=str(exc)) from None
