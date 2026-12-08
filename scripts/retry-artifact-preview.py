"""Inspect or retry one explicitly selected failed preview; never call a provider."""
import argparse
import os
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.ops.database_safety import add_write_confirmation_arguments, require_safe_admin_target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-id", required=True)
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument("--execute", action="store_true", help="Retry the selected failed preview; default is inspection")
    parser.add_argument("--repair-video", action="store_true", help="Verify and repair one active MP4 original")
    parser.add_argument("--user-id", help="Owner required for --repair-video")
    parser.add_argument("--expected-sha256", help="Independently verified SHA-256 required for --repair-video")
    add_write_confirmation_arguments(parser)
    args = parser.parse_args()
    if args.repair_video and (not args.user_id or not re.fullmatch(r"[a-f0-9]{64}", args.expected_sha256 or "")):
        parser.error("--repair-video requires --user-id and --expected-sha256")
    if args.repair_video and any(os.environ.get(key, "").lower() == "production"
                                 for key in ("VERCEL_ENV", "VERCEL_TARGET_ENV")):
        parser.exit(2, "Video repair is restricted to the isolated Preview target\n")
    if args.execute:
        require_safe_admin_target(os.environ.get("DATABASE_URL"),
            allow_production_write=args.allow_production_write,
            confirm_database_target=args.confirm_database_target)
    from sqlalchemy import select
    from app.db.database import SessionLocal
    from app.db.models import Artifact, ArtifactPreview
    from app.artifacts.previews import retry_failed_preview, kind_for, VERSION
    from app.artifacts.video_recovery import VideoRecoveryError, recover_video_artifact
    from ig_core.artifacts.decoder import DecoderFailure

    with SessionLocal() as db:
        owned = select(Artifact).where(Artifact.artifact_id == args.artifact_id, Artifact.tenant_id == args.tenant_id)
        if args.repair_video:
            owned = owned.where(Artifact.user_id == args.user_id)
        artifact = db.scalar(owned)
        if artifact is None:
            parser.exit(1, "Artifact not found in selected tenant\n")
        row = db.get(ArtifactPreview, (artifact.artifact_id, kind_for(artifact.media_type, artifact.mime_type), VERSION))
        print(f"artifact_id={artifact.artifact_id} version={VERSION} status={row.status if row else 'missing'}")
        if args.repair_video and args.execute:
            try:
                measured, status = recover_video_artifact(db, artifact_id=args.artifact_id, tenant_id=args.tenant_id,
                    user_id=args.user_id, expected_sha256=args.expected_sha256)
            except DecoderFailure as exc:
                parser.exit(1, f"Inspection failed at {exc.stage} ({exc.exception_class})\n")
            except VideoRecoveryError as exc:
                parser.exit(1, f"{exc}\n")
            except Exception as exc:
                parser.exit(1, f"Video recovery failed ({type(exc).__name__})\n")
            print(f"media_properties={measured} preview_status={status}")
            if status != "ready":
                parser.exit(1, "Preview is not ready; inspect sanitized application diagnostics\n")
            return
        if args.execute:
            if row is None or row.status != "failed":
                parser.exit(1, "Selected preview is not failed; no preview was reset\n")
            row = retry_failed_preview(db, artifact)
            print(f"status={row.status if row else 'missing'}")
            if row is None or row.status != "ready":
                parser.exit(1, "Preview did not become ready; inspect sanitized application diagnostics\n")


if __name__ == "__main__":
    main()
