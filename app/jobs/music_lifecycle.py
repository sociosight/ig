"""Durable fence and stale-job finalization for synchronous music generation."""
from datetime import timedelta

from sqlalchemy import select, update

from app.core.time import utc_iso, utc_now
from app.db.models import Execution, Job
from app.executions.context import current_execution
from app.executions.service import fail_execution
from app.jobs.cancellation import JobCancelled, acknowledge_cancellation

# Outlive the hard worker deadline (RQ 600s, Preview subscriber 300s).
STALE_AFTER = timedelta(minutes=11)


def checkpoint_music(sessions, phase, evidence=None):
    identity = current_execution()
    if identity is None:
        raise RuntimeError("Music generation requires a claimed execution")
    with sessions() as db:
        statuses = ("running",) if phase == "submitting" else ("running", "cancel_requested")
        owned = db.execute(update(Job).where(
            Job.job_id == identity.job_id, Job.status.in_(statuses),
        ).values(status=Job.status))
        if owned.rowcount != 1:
            raise JobCancelled("IG job no longer permits further work")
        execution = db.get(Execution, identity.execution_id)
        if not execution or execution.job_id != identity.job_id or execution.status != "running":
            raise JobCancelled("Music execution is no longer active")
        metadata = dict(execution.metadata_json or {})
        previous = (metadata.get("music_submission") or {}).get("phase")
        if previous != (None if phase == "submitting" else "submitting"):
            raise JobCancelled("Music submission already fenced")
        metadata["music_submission"] = {"phase": phase, "updated_at": utc_iso(utc_now())}
        if evidence:
            metadata["provider_evidence"] = evidence
        execution.metadata_json = metadata
        db.commit()


def music_interruption(execution):
    phase = ((execution.metadata_json or {}).get("music_submission") or {}).get("phase")
    if phase == "received":
        return "MUSIC_PUBLICATION_INTERRUPTED", "Google returned audio, but IG could not publish the result"
    if phase == "submitting":
        return "MUSIC_SUBMISSION_UNCERTAIN", "Google completion and billing could not be confirmed"
    return "MUSIC_PREPARATION_INTERRUPTED", "IG stopped before sending the music request"


def fail_music(db, job, execution, code, message, *, evidence=None):
    if execution:
        metadata = {**(execution.metadata_json or {}), "error_code": code}
        if evidence:
            metadata["provider_evidence"] = evidence
        execution.metadata_json = metadata
        fail_execution(db, execution, error_message=message)
    job.status = "failed"
    job.error_message = message
    job.completed_at = utc_now()


def recover_stale_music(db, *, job_id=None):
    """Resolve interrupted claims without dispatching another generation."""
    cutoff = utc_now() - STALE_AFTER
    query = select(Job).where(
        Job.capability == "audio.generate", Job.input_json["request"]["operation"].as_string() == "text_to_music",
        Job.status.in_(("running", "cancel_requested")), Job.started_at < cutoff,
    )
    if job_id is not None:
        query = query.where(Job.job_id == job_id)
    jobs = db.scalars(query.order_by(Job.started_at).limit(50).with_for_update(skip_locked=True)).all()
    for job in jobs:
        # Acquire the same row lock through UPDATE on SQLite as well.
        owned = db.execute(update(Job).where(
            Job.job_id == job.job_id, Job.status == job.status, Job.started_at < cutoff,
        ).values(status=Job.status))
        if owned.rowcount != 1 or acknowledge_cancellation(db, job.job_id):
            continue
        execution = db.scalar(select(Execution).where(Execution.job_id == job.job_id, Execution.status == "running"))
        code, message = music_interruption(execution) if execution else (
            "MUSIC_PREPARATION_INTERRUPTED", "IG stopped before sending the music request")
        fail_music(db, job, execution, code, f"{code}: {message}")
    db.commit()
