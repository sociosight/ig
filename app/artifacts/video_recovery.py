"""Targeted operator repair of an existing video original and its derivative."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.artifacts import previews
from app.artifacts.retention import unavailable
from app.artifacts.storage.provider import artifact_store
from app.db.models import Artifact, ArtifactPreview
from ig_core.artifacts.media_metadata import inspect_video_file
from ig_core.artifacts.preview_policy import MAX_VIDEO_BYTES, VERSION


class VideoRecoveryError(ValueError):
    """An operator-safe recovery precondition failure."""


def recover_video_artifact(db: Session, *, artifact_id: str, tenant_id: str, user_id: str,
                           expected_sha256: str) -> tuple[dict, str]:
    owned = select(Artifact).where(Artifact.artifact_id == artifact_id, Artifact.tenant_id == tenant_id,
                                   Artifact.user_id == user_id)
    artifact = db.scalar(owned)
    if artifact is None or unavailable(artifact) or (artifact.media_type, artifact.mime_type) != ("video", "video/mp4"):
        raise VideoRecoveryError("Active MP4 Artifact not found for the selected owner")
    if not artifact.sha256 or artifact.sha256 != expected_sha256:
        raise VideoRecoveryError("Stored original checksum does not match the expected checksum")
    uri, stored_size = artifact.storage_uri, artifact.size_bytes
    db.rollback()
    with TemporaryDirectory(prefix="ig-video-repair-") as directory:
        source = Path(directory) / "original.mp4"
        digest = sha256()
        total = 0
        with source.open("wb") as destination:
            for chunk in artifact_store.iter_bytes(uri):
                total += len(chunk)
                if total > MAX_VIDEO_BYTES:
                    raise VideoRecoveryError("Original exceeds the video inspection limit")
                digest.update(chunk)
                destination.write(chunk)
        if not total or (stored_size is not None and total != stored_size) or digest.hexdigest() != expected_sha256:
            raise VideoRecoveryError("Downloaded original failed integrity verification")
        native = inspect_video_file(source)
        measured = {key: native[key] for key in ("width", "height", "duration_seconds", "fps")}

    # Coordinate with retention and verify the same immutable original is still
    # active before making any writes.
    current = db.scalar(owned.with_for_update().execution_options(populate_existing=True))
    if current is None or unavailable(current) or current.storage_uri != uri or current.sha256 != expected_sha256:
        db.rollback()
        raise VideoRecoveryError("Original Artifact changed or became unavailable during inspection")
    for key, value in measured.items():
        if getattr(current, key) is None:
            setattr(current, key, value)
    db.commit()

    row = db.get(ArtifactPreview, (artifact_id, "contact_sheet", VERSION))
    if row is not None and row.status == "failed":
        try:
            row = previews.retry_failed_preview(db, current)
        except ValueError:
            # Another operator may have admitted a repair after our read.
            row = db.get(ArtifactPreview, (artifact_id, "contact_sheet", VERSION), populate_existing=True)
    elif row is None or row.status == "processing":
        row = previews.generate_preview_for_artifact(db, current)
    return measured, row.status if row is not None else "unavailable"
