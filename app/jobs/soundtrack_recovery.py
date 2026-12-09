"""Finalize interrupted deterministic workers after both queue deadlines."""

from datetime import timedelta

from sqlalchemy import select, update

from app.core.time import utc_now
from app.db.models import Execution, Job
from app.executions.service import fail_execution
from app.jobs.cancellation import acknowledge_cancellation
from ig_core.media.soundtrack import OPERATION


def recover_stale_soundtracks(db, *, job_id=None):
    now = utc_now()
    cutoff = now - timedelta(minutes=11)
    query = select(Job).where(Job.capability == OPERATION, Job.status.in_(("running", "cancel_requested")),
                              Job.started_at < cutoff)
    if job_id is not None:
        query = query.where(Job.job_id == job_id)
    for job in db.scalars(query.order_by(Job.started_at).limit(50).with_for_update(skip_locked=True)).all():
        owned = db.execute(update(Job).where(Job.job_id == job.job_id, Job.status == job.status,
                                              Job.started_at < cutoff).values(status=Job.status))
        if owned.rowcount != 1 or acknowledge_cancellation(db, job.job_id):
            continue
        execution = db.scalar(select(Execution).where(Execution.job_id == job.job_id, Execution.status == "running"))
        message = "Soundtrack worker stopped before publication"
        if execution is not None:
            fail_execution(db, execution, error_message=message)
        job.status, job.error_message, job.completed_at = "failed", message, now
    db.commit()
