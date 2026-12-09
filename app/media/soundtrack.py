"""IG admission, immutable input resolution and worker glue for soundtrack composition."""

from contextlib import closing
from hashlib import sha256
import logging
from pathlib import Path
import re
from shutil import disk_usage
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import NAMESPACE_URL, uuid5

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.artifacts.retention import unavailable
from app.artifacts.storage.provider import artifact_store
from app.auth.service_access import fail
from app.db.database import SessionLocal
from app.db.models import Artifact, Tenant, TenantMembership
from app.jobs.cancellation import JobCancelled, check_cancellation
from app.jobs.provider import get_job_queue
from app.jobs.service import create_job, get_job
from app.media.submissions import digest
from app.tenancy.nexus_access import check_work_authorization
from ig_core.artifacts.types import ArtifactPayload
from ig_core.execution.result import Completed
from ig_storage import ByteRange
from ig_core.media.soundtrack import (
    MAX_MUSIC_BYTES, MAX_OUTPUT_BYTES, MAX_VIDEO_BYTES, OPERATION, SoundtrackError, SoundtrackRequest, compose_soundtrack,
)

logger = logging.getLogger(__name__)
_SOURCE_LIMITS = {"video": MAX_VIDEO_BYTES, "audio": MAX_MUSIC_BYTES}
_AUDIO_TYPES = {"audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave"}


def _sources(db, request, tenant_id, user_id, *, lock=False):
    sources = []
    for kind, artifact_id in (("video", request.video_artifact_id), ("audio", request.music_artifact_id)):
        query = select(Artifact).where(Artifact.artifact_id == artifact_id, Artifact.tenant_id == tenant_id,
                                       Artifact.user_id == user_id, Artifact.media_type == kind)
        source = db.scalar(query.with_for_update().execution_options(populate_existing=True) if lock else query)
        if source is None or unavailable(source):
            raise SoundtrackError("Source Artifact is unavailable")
        if source.size_bytes is not None and not 0 < source.size_bytes <= _SOURCE_LIMITS[kind]:
            raise SoundtrackError("Source Artifact exceeds the composition size limit")
        allowed = {"video/mp4"} if kind == "video" else _AUDIO_TYPES
        if source.mime_type and source.mime_type not in allowed:
            raise SoundtrackError("Use an MP4 video and WAV or MP3 audio")
        if source.storage_uri.startswith("gdrive:") and not source.sha256:
            raise SoundtrackError("Drive source requires a recorded Artifact checksum")
        sources.append(source)
    return sources


def _pin(source):
    return {"artifact_id": source.artifact_id, "sha256": source.sha256, "size_bytes": source.size_bytes,
            "locator_digest": sha256(source.storage_uri.encode()).hexdigest()}


def _check_membership(db, tenant_id, user_id, *, lock=False):
    for model, clauses in (
        (Tenant, (Tenant.tenant_id == tenant_id, Tenant.status == "active")),
        (TenantMembership, (TenantMembership.tenant_id == tenant_id,
                            TenantMembership.user_id == user_id, TenantMembership.status == "active")),
    ):
        query = select(model).where(*clauses)
        if db.scalar(query.with_for_update(read=True) if lock else query) is None:
            raise SoundtrackError("Composition is unavailable to this tenant membership")


def _check_sources(db, data, tenant_id, user_id, *, lock=False):
    _check_membership(db, tenant_id, user_id, lock=lock)
    request = SoundtrackRequest.model_validate(data["composition"])
    sources = _sources(db, request, tenant_id, user_id, lock=lock)
    for pin, source in zip(data["sources"], sources, strict=True):
        current = _pin(source)
        # Legacy managed records can be backfilled with a checksum while queued.
        if pin["sha256"] is None:
            current["sha256"] = None
        if pin != current:
            raise SoundtrackError("Source Artifact changed after submission")
    return request, sources


def require_soundtrack_sources(db, data, tenant_id, user_id):
    """Recheck inside the output publication transaction."""
    _check_sources(db, data, tenant_id, user_id, lock=True)


def submit_soundtrack(db, context, request, key):
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", key):
        fail(400, "INVALID_IDEMPOTENCY_KEY")
    tenant_id, user_id = context.tenant.tenant_id, context.membership.user_id
    service = getattr(context, "service_id", None)
    # Existing unique Job UUID atomically reserves the client key and Job.
    scope = digest([OPERATION, tenant_id, user_id, service, key])
    job_id = str(uuid5(NAMESPACE_URL, f"ig:{scope}"))
    body = request.model_dump(mode="json")
    job = get_job(db, job_id=job_id)
    if job is None:
        try:
            sources = _sources(db, request, tenant_id, user_id)
            job = create_job(
                db, OPERATION, {"composition": body, "sources": [_pin(s) for s in sources],
                                "references": [{"artifact_id": s.artifact_id} for s in sources]},
                tenant_id, user_id, defer_dispatch=True, work_origin=context.work_origin, job_id=job_id,
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            job = get_job(db, job_id=job_id)
            if job is None:
                fail(503, "SUBMISSION_UNAVAILABLE")
    if (job.capability != OPERATION or job.tenant_id != tenant_id or job.user_id != user_id
            or job.input_json.get("composition") != body):
        fail(409, "IDEMPOTENCY_CONFLICT")
    response = {"operation": OPERATION, "job_id": job_id, "status": job.status}
    db.rollback()
    if response["status"] == "queued":
        try:
            get_job_queue().enqueue(job_id)
        except Exception:
            logger.warning("soundtrack.dispatch_unconfirmed job_id=%s", job_id)
            raise HTTPException(503, detail={"code": "SUBMISSION_DISPATCH_UNCONFIRMED",
                                            "message": "Retry this submission with the same idempotency key"}) from None
    return response


def _materialize(uri, path, kind, expected_size, expected_hash):
    check_cancellation()
    check_work_authorization()
    checksum = sha256()
    size, deadline = 0, monotonic() + 40
    try:
        if expected_size is None:
            stat = artifact_store.stat(uri)
            expected_size = stat.size_bytes if stat is not None else 0
        if not 0 < expected_size <= _SOURCE_LIMITS[kind]:
            raise SoundtrackError("Source Artifact exceeds the composition size limit or is unavailable")
        byte_range = ByteRange(0, expected_size, expected_size)
        with closing(artifact_store.iter_range(uri, byte_range)) as chunks, path.open("xb") as output:
            check_at = monotonic() + 2
            for chunk in chunks:
                now = monotonic()
                size += len(chunk)
                if size > expected_size or now > deadline:
                    raise SoundtrackError("Source Artifact exceeded the read budget")
                if now >= check_at:
                    check_cancellation()
                    check_at = now + 2
                checksum.update(chunk)
                output.write(chunk)
    except (SoundtrackError, JobCancelled):
        raise
    except (OSError, RuntimeError, ValueError):
        raise SoundtrackError("Source Artifact could not be read") from None
    digest_ = checksum.hexdigest()
    if size != expected_size or (expected_hash and digest_ != expected_hash):
        raise SoundtrackError("Source Artifact failed integrity verification")
    return {"sha256": digest_, "size_bytes": size}


def execute_soundtrack(data, *, tenant_id, user_id):
    from app.executions.context import current_execution

    started = monotonic()
    with SessionLocal() as db:
        request, sources = _check_sources(db, data, tenant_id, user_id)
        descriptors = [(s.artifact_id, s.storage_uri, s.media_type, s.size_bytes, s.sha256) for s in sources]
    with TemporaryDirectory(prefix="ig-soundtrack-") as directory:
        paths = [Path(directory) / name for name in ("video.mp4", "music", "composed.mp4")]
        temp_free = disk_usage(directory).free
        temp_budget = sum(size if size is not None else _SOURCE_LIMITS[kind]
                          for _, _, kind, size, _ in descriptors) + MAX_OUTPUT_BYTES
        if temp_free < temp_budget:
            raise SoundtrackError("Worker has insufficient temporary storage for composition")
        evidence = []
        for path, (artifact_id, uri, kind, size, checksum) in zip(paths[:2], descriptors, strict=True):
            evidence.append({"artifact_id": artifact_id, "media_type": kind,
                             **_materialize(uri, path, kind, size, checksum)})
        render_started = monotonic()
        properties = compose_soundtrack(*paths, request.plan, check=check_cancellation)
        render_seconds = round(monotonic() - render_started, 3)
        output = paths[2].read_bytes()
    properties["sha256"] = sha256(output).hexdigest()
    worker_seconds = round(monotonic() - started, 3)
    identity = current_execution()
    provenance = {"operation": OPERATION, "plan": request.plan.model_dump(mode="json"), "sources": evidence,
                  "properties": properties, "render_seconds": render_seconds,
                  "processing_seconds": worker_seconds, "output_bytes": len(output), "temp_free_bytes_at_start": temp_free}
    logger.info("soundtrack.rendered job_id=%s video_bytes=%d music_bytes=%d output_bytes=%d processing_seconds=%.3f",
                identity.job_id if identity else None, evidence[0]["size_bytes"], evidence[1]["size_bytes"],
                len(output), worker_seconds)
    return Completed(metadata={"composition": provenance},
                     artifact=ArtifactPayload("video", "video/mp4", "mp4", output,
                                              {"composition": provenance}))
