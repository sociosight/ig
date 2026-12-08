"""Resume external operations with committed leases and fenced finalization.

No database session or transaction survives across the provider status read.
Status reads may repeat after lease expiry; they must never submit generation.
"""

import math
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from app.core.time import utc_now

from sqlalchemy import and_, or_, select, update

from app.db.database import SessionLocal
from app.db.models import Execution, Job
from app.executions.service import apply_execution_result, complete_execution, wait_execution, fail_execution
from ig_core.artifacts.media_metadata import inspect_media
from app.artifacts.service import stage_media_result, persist_media_result
from app.artifacts.previews import generate_preview_for_artifact
from app.jobs.cancellation import (
    JobCancelled, cancellation_scope, check_cancellation, acknowledge_cancellation,
)
from app.jobs.handlers import get_resume_handler
from app.jobs.provider import get_job_queue
from app.tenancy.nexus import NexusDenied
from app.tenancy.nexus_access import WorkOrigin, authorize_work, check_work_authorization, work_authorization_scope, work_origin
from ig_core.execution.result import Completed, HandlerResult, Pending, ProviderOperation, TerminalOperationError

CONTINUATION_DELAY_SECONDS = 30
# Internal lease policy. Provider status-read timeouts must be shorter than this.
POLL_LEASE_SECONDS = 120


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _lease_time(value: datetime) -> str:
    # Fixed-width UTC strings sort chronologically in PostgreSQL and SQLite JSON.
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


@dataclass(frozen=True)
class _PollClaim:
    job_id: str
    execution_id: str
    continuation_id: str
    claim_id: str
    tenant_id: str
    user_id: str
    capability: str
    operation: ProviderOperation
    origin: WorkOrigin | None


def schedule_continuation(job_id: str) -> bool:
    """Republish waiting work or an expired polling lease; never reset a Job.

    Internal repair entry point, not an HTTP API. Active leases are left alone.
    """
    with SessionLocal() as db:
        execution = db.scalar(
            select(Execution).join(Job, Job.job_id == Execution.job_id).where(
                Job.job_id == job_id, Job.status == Execution.status,
                or_(
                    Execution.status == "waiting",
                    and_(
                        Execution.status == "polling",
                        Execution.metadata_json["continuation"]["lease_expires_at"].as_string()
                        <= _lease_time(_utc_now()),
                    ),
                ),
            )
        )
        if execution is None:
            return False
        delay = CONTINUATION_DELAY_SECONDS
        if job_id and (execution.metadata_json or {}).get("capability") == "video.generate":
            from app.jobs.video_lifecycle import expired, terminal_failure, instant, poll_interval
            job = db.scalar(select(Job).where(Job.job_id == job_id).with_for_update())
            execution = db.get(Execution, execution.execution_id, populate_existing=True)
            if job.status not in {"waiting", "polling"} or execution.status != job.status:
                return False
            lease = (execution.metadata_json or {}).get("continuation", {}).get("lease_expires_at")
            if job.status == "polling" and lease and instant(lease) > _utc_now():
                return False
            if expired(execution, _utc_now()):
                terminal_failure(job, execution, "VIDEO_PENDING_TIMEOUT", _utc_now())
                db.commit()
                return False
            lifecycle = execution.metadata_json["video_lifecycle"]
            due = lifecycle.get("next_poll_at")
            delay = max(0, math.ceil((instant(due) - _utc_now()).total_seconds())) if due else poll_interval()
            db.commit()
        continuation_id = (execution.metadata_json or {}).get("continuation", {}).get("id")
        if not continuation_id:
            raise RuntimeError("Execution has no continuation checkpoint token")

    get_job_queue().enqueue(
        job_id, kind="continue", continuation_id=continuation_id,
        delay_seconds=delay,
    )
    return True


def _claim_operation(job_id: str, continuation_id: str) -> _PollClaim | None:
    with SessionLocal() as db:
        locked = db.scalar(select(Job).where(Job.job_id == job_id).with_for_update())
        if locked is None:
            return None
        if locked.status == "cancel_requested":
            acknowledge_cancellation(db, job_id)
            db.commit()
            return None
        row = db.execute(select(Execution, Job).join(Job, Job.job_id == Execution.job_id).where(
            Job.job_id == job_id, Job.status == Execution.status,
            Execution.status.in_(("waiting", "polling")),
            Execution.metadata_json["continuation"]["id"].as_string() == continuation_id,
        )).first()
        if row is None:
            return None
        execution, job = row
        if (
            not job.user_id or not job.tenant_id
            or execution.user_id != job.user_id or execution.tenant_id != job.tenant_id
        ):
            raise RuntimeError("Continuation ownership does not match trusted Job ownership")

        if job.capability == "video.generate":
            from app.jobs.video_lifecycle import expired, terminal_failure, instant, ensure_lifecycle
            if expired(execution, _utc_now()):
                terminal_failure(job, execution, "VIDEO_PENDING_TIMEOUT", _utc_now())
                db.commit()
                return None
            due = ensure_lifecycle(execution).get("next_poll_at")
            if execution.status == "waiting" and due and instant(due) > _utc_now():
                db.commit()
                return None
        metadata = deepcopy(execution.metadata_json)
        if job.capability == "video.generate":
            metadata["video_lifecycle"]["poll_count"] = metadata["video_lifecycle"].get("poll_count", 0) + 1
        continuation = metadata["continuation"]
        checkpoint = metadata.get("provider_operation") or {}
        saved = Pending(
            provider=execution.provider, model=execution.model,
            operation_id=checkpoint.get("operation_id"),
            operation_metadata=deepcopy(checkpoint.get("metadata", {})),
        )
        operation = ProviderOperation(
            saved.provider, saved.model, saved.operation_id, saved.operation_metadata,
        )
        now = _utc_now()
        previous_claim_id = continuation.get("claim_id")
        claim_id = str(uuid4())
        continuation.update(
            claim_id=claim_id,
            lease_expires_at=_lease_time(now + timedelta(seconds=POLL_LEASE_SECONDS)),
        )

        # The read only supplies a snapshot. This conditional write atomically
        # claims waiting work OR reclaims an expired lease. The claim-ID guard
        # rejects a competing owner even when the checkpoint token is unchanged.
        job_claimed = db.execute(update(Job).where(
            Job.job_id == job_id, Job.status == execution.status,
            Job.tenant_id == job.tenant_id, Job.user_id == job.user_id,
            Job.capability == job.capability,
        ).values(status="polling").execution_options(synchronize_session=False))
        if job_claimed.rowcount != 1:
            db.rollback()
            return None
        claimed = db.execute(update(Execution).where(
            Execution.execution_id == execution.execution_id,
            Execution.tenant_id == job.tenant_id, Execution.user_id == job.user_id,
            Execution.provider == operation.provider, Execution.model == operation.model,
            Execution.metadata_json["provider_operation"]["operation_id"].as_string() == operation.operation_id,
            Execution.metadata_json["continuation"]["id"].as_string() == continuation_id,
            Execution.metadata_json["continuation"]["claim_id"].as_string() == previous_claim_id,
            or_(
                Execution.status == "waiting",
                and_(
                    Execution.status == "polling",
                    Execution.metadata_json["continuation"]["lease_expires_at"].as_string()
                    <= _lease_time(now),
                ),
            ),
        ).values(status="polling", metadata_json=metadata)
          .execution_options(synchronize_session=False))
        if claimed.rowcount != 1:
            db.rollback()
            return None

        # Capture plain data BEFORE commit expires ORM attributes. Do not return
        # ORM objects that could lazily open another transaction during polling.
        claim = _PollClaim(
            job_id, execution.execution_id, continuation_id, claim_id,
            job.tenant_id, job.user_id, job.capability, operation, work_origin(job),
        )
        if job.capability == "video.generate":
            from app.jobs.video_lifecycle import audit
            db.refresh(execution)
            db.refresh(job)
            audit(job, execution, "poll_claimed", now)
        db.commit()
        return claim


def _finalize_claim(claim: _PollClaim, result: HandlerResult | TerminalOperationError) -> bool:
    with SessionLocal() as db:
        if acknowledge_cancellation(db, claim.job_id):
            db.commit()
            return False
    if claim.capability == "video.generate":
        from app.jobs.video_lifecycle import expired, terminal_failure
        with SessionLocal() as db:
            job = db.scalar(select(Job).where(Job.job_id == claim.job_id).with_for_update())
            execution = db.get(Execution, claim.execution_id)
            if job.status in {"completed", "failed", "canceled"} or execution.status in {"completed", "failed", "canceled"}:
                return False
            if expired(execution, _utc_now()):
                terminal_failure(job, execution, "VIDEO_PENDING_TIMEOUT", _utc_now())
                db.commit()
                return False
    operation = claim.operation
    if isinstance(result, Pending):
        if (result.provider, result.model, result.operation_id) != (
            operation.provider, operation.model, operation.operation_id,
        ):
            raise ValueError("Continuation cannot replace the persisted provider operation")
    elif isinstance(result, Completed):
        if result.provider not in (None, operation.provider) or result.model not in (None, operation.model):
            raise ValueError("Continuation cannot replace the persisted provider/model")
        result = replace(result, provider=operation.provider, model=operation.model)
    elif not isinstance(result, TerminalOperationError):
        raise TypeError("Handler must return Completed or Pending")

    staged = None
    media_properties = None
    if isinstance(result, Completed) and result.artifact is not None:
        # Avoid uploading already-stale results; repeat the atomic fence below
        # after upload. No DB transaction spans storage network I/O either.
        with SessionLocal() as db:
            if db.scalar(select(Job.status).where(Job.job_id == claim.job_id)) != "polling":
                acknowledge_cancellation(db, claim.job_id)
                db.commit()
                return False
            execution = db.get(Execution, claim.execution_id)
            if (
                not execution or execution.status != "polling"
                or execution.metadata_json.get("continuation", {}).get("claim_id") != claim.claim_id
            ):
                return False
            from app.artifacts.storage.selection import select_write_store
            from app.artifacts.service import artifact_store
            writer = select_write_store(db, tenant_id=claim.tenant_id, user_id=claim.user_id, managed_store=artifact_store)
        media_properties = inspect_media(result.artifact.data, result.artifact.media_type)
        if claim.capability == "video.generate":
            from app.media.video_service import validate_video_output
            if not validate_video_output(operation, media_properties):
                result = TerminalOperationError("Unverified native video output", code="VIDEO_PROVIDER_NATIVE_FORMAT")
        if isinstance(result, Completed):
            authorize_work(SessionLocal, claim.origin, claim.tenant_id, claim.user_id)
            staged = stage_media_result(result.artifact, writer=writer)

    artifact_published = False
    try:
        publication = None
        if isinstance(result, Completed):
            publication = authorize_work(SessionLocal, claim.origin, claim.tenant_id, claim.user_id)
        with SessionLocal() as db:
            # A conditional no-op update both fences stale workers and locks the row
            # for this short finalization transaction. Lease expiry alone does not
            # invalidate an owner; a replacement claim does.
            job_owned = db.execute(update(Job).where(
                Job.job_id == claim.job_id, Job.status == "polling",
                Job.tenant_id == claim.tenant_id, Job.user_id == claim.user_id,
                Job.capability == claim.capability,
            ).values(status="polling").execution_options(synchronize_session=False))
            if job_owned.rowcount != 1:
                acknowledge_cancellation(db, claim.job_id)
                db.commit()
                return False
            owned = db.execute(update(Execution).where(
                Execution.execution_id == claim.execution_id,
                Execution.job_id == claim.job_id, Execution.status == "polling",
                Execution.tenant_id == claim.tenant_id, Execution.user_id == claim.user_id,
                Execution.metadata_json["continuation"]["id"].as_string() == claim.continuation_id,
                Execution.metadata_json["continuation"]["claim_id"].as_string() == claim.claim_id,
                Execution.provider == operation.provider, Execution.model == operation.model,
                Execution.metadata_json["provider_operation"]["operation_id"].as_string() == operation.operation_id,
            ).values(status="polling").execution_options(synchronize_session=False))
            if owned.rowcount != 1:
                db.rollback()
                return False

            execution = db.get(Execution, claim.execution_id)
            job = db.scalar(select(Job).where(Job.job_id == claim.job_id))
            if claim.capability == "video.generate":
                from app.jobs.video_lifecycle import expired, terminal_failure
                if expired(execution, _utc_now()):
                    terminal_failure(job, execution, "VIDEO_PENDING_TIMEOUT", _utc_now())
                    db.commit()
                    return False
            prior_operation = deepcopy(execution.metadata_json["provider_operation"])
            prior_continuation = dict(execution.metadata_json["continuation"])
            if isinstance(result, TerminalOperationError):
                prior_continuation.pop("claim_id", None)
                prior_continuation.pop("lease_expires_at", None)
                execution.metadata_json = {**execution.metadata_json, "continuation": prior_continuation}
                if claim.capability == "video.generate":
                    from app.jobs.video_lifecycle import terminal_failure
                    terminal_failure(job, execution, result.code, _utc_now())
                    db.commit()
                    return True
                fail_execution(db, execution, error_message=str(result))
                job.status = "failed"
                job.error_message = str(result)
                job.completed_at = utc_now()
                db.commit()
                return True
            if staged is not None:
                storage_uri, filename = staged
                artifact = persist_media_result(
                    db, payload=result.artifact, storage_uri=storage_uri, filename=filename,
                    tenant_id=claim.tenant_id, user_id=claim.user_id,
                    provider=operation.provider, model=operation.model,
                    job_id=job.job_id, execution_id=execution.execution_id,
                    inputs=(job.input_json.get("request") or job.input_json).get("references") or [],
                    media_properties=media_properties,
                )
                result = replace(result, metadata={**result.metadata, "artifact_id": artifact.artifact_id})
            apply_execution_result(execution, result)
            if isinstance(result, Pending):
                # apply_execution_result rotates the token and drops the old lease.
                wait_execution(db, execution)
                job.status = "waiting"
            else:
                prior_continuation.pop("claim_id", None)
                prior_continuation.pop("lease_expires_at", None)
                execution.metadata_json = {
                    **execution.metadata_json,
                    "provider_operation": prior_operation,
                    "continuation": prior_continuation,
                }
                complete_execution(db, execution)
                job.status = "completed"
                job.completed_at = utc_now()
            if claim.capability == "video.generate":
                from app.jobs.video_lifecycle import audit
                audit(job, execution, "poll_finalized", _utc_now())
            if publication is not None:
                publication.require_current()
            db.commit()
            artifact_published = staged is not None
            if staged is not None:
                generate_preview_for_artifact(db, artifact, authorize=lambda: authorize_work(
                    SessionLocal, claim.origin, claim.tenant_id, claim.user_id))
            return True
    finally:
        if staged is not None and not artifact_published:
            from app.artifacts.orphans import discard_unpublished
            from app.artifacts.service import artifact_store
            discard_unpublished(staged[0], artifact_store, sessions=SessionLocal)


def continue_job(job_id: str, continuation_id: str) -> None:
    """Claim/commit, poll without a DB session, then finalize under the fence."""
    if not isinstance(continuation_id, str) or not continuation_id:
        raise ValueError("Continuation requires a checkpoint token")
    claim = _claim_operation(job_id, continuation_id)
    if claim is None:
        # Also repairs scheduling when an older delivery committed a successor
        # but failed to enqueue it. Active polling leases are not republished.
        schedule_continuation(job_id)
        return

    handler = get_resume_handler(claim.capability)

    def authorize():
        return authorize_work(SessionLocal, claim.origin, claim.tenant_id, claim.user_id)

    try:
        with cancellation_scope(job_id, SessionLocal), work_authorization_scope(authorize):
            check_cancellation()
            check_work_authorization()
            result = handler(claim.operation, tenant_id=claim.tenant_id, user_id=claim.user_id)
    except NexusDenied:
        result = TerminalOperationError("Nexus authorization denied", code="NEXUS_AUTHORIZATION_REQUIRED")
    except TerminalOperationError as exc:
        result = exc
    except JobCancelled:
        with SessionLocal() as db:
            acknowledge_cancellation(db, job_id)
            db.commit()
        return
    except Exception:
        with SessionLocal() as db:
            if claim.capability == "video.generate":
                from app.jobs.video_lifecycle import audit
                execution = db.get(Execution, claim.execution_id)
                job = db.scalar(select(Job).where(Job.job_id == job_id))
                audit(job, execution, "poll_retryable_error", _utc_now())
            canceled = acknowledge_cancellation(db, job_id)
            db.commit()
        if canceled:
            return
        raise
    try:
        if not _finalize_claim(claim, result):
            return  # A newer owner/checkpoint superseded this worker.
    except NexusDenied:
        _finalize_claim(claim, TerminalOperationError(
            "Nexus authorization denied", code="NEXUS_AUTHORIZATION_REQUIRED"))
        return
    if isinstance(result, Pending):
        schedule_continuation(job_id)
