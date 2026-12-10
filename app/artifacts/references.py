"""Shared capability-driven artifact checks. Every lookup remains actor scoped."""
from hashlib import sha256

from sqlalchemy import select
from ig_storage import StorageRouter
from app.db.models import Artifact
from ig_core.media.reference_images import validate_reference_metadata
from ig_core.media.technical import ReferenceMetadata
from ig_core.media.validation import (
    MediaRequestValidationError, validate_reference_shape, validate_reference_sizes,
)
from app.media.providers.registry import image_provider_registration, video_provider_registration


def reference_slots(provider: str, model: str, media_type: str):
    registration = (image_provider_registration if media_type == "image" else video_provider_registration)(provider)
    metadata = next((item for item in registration.CAPABILITIES.models if item.id == model), None)
    if metadata is None:
        raise MediaRequestValidationError("Model capabilities are unknown")
    return metadata.technical.reference_inputs if metadata.technical else ()


def scoped_reference_artifacts(db, ids, *, tenant_id, user_id):
    return {row.artifact_id: row for row in db.scalars(select(Artifact).where(
        Artifact.artifact_id.in_(ids), Artifact.tenant_id == tenant_id, Artifact.user_id == user_id,
    ))} if ids else {}


def artifact_reference_metadata(row):
    return ReferenceMetadata(artifact_id=row.artifact_id, media_type=row.media_type, mime_type=row.mime_type,
                             size_bytes=row.size_bytes, width=row.width, height=row.height)


def scoped_reference_metadata(db, references, *, tenant_id, user_id):
    rows = scoped_reference_artifacts(db, [ref.artifact_id for ref in references], tenant_id=tenant_id, user_id=user_id)
    return tuple(artifact_reference_metadata(row) for row in rows.values()
                 if row.cleanup_started_at is None and row.content_removed_at is None)


def resolve_references(db, references, *, slots, tenant_id, user_id, store=None, read_bytes=False, rows=None,
                       max_total_reference_bytes=None, verify_checksum=False):
    selected = validate_reference_shape(references, slots)
    if rows is None:
        rows = scoped_reference_artifacts(db, [values.get("artifact_id") for values, _ in selected],
                                          tenant_id=tenant_id, user_id=user_id)
    resolved = []
    for values, slot in selected:
        row = rows.get(values.get("artifact_id"))
        if row is None:
            raise MediaRequestValidationError("Reference artifact not found or not accessible")
        if row.cleanup_started_at is not None or row.content_removed_at is not None:
            raise MediaRequestValidationError("Reference artifact content was removed")
        if row.media_type is None or row.mime_type is None:
            raise MediaRequestValidationError("Unsupported reference media or MIME type")
        validate_reference_metadata(artifact_reference_metadata(row), slot)
        resolved.append((row, values, slot))

    validate_reference_sizes(((row.size_bytes, slot) for row, _, slot in resolved), max_total_reference_bytes)
    if not read_bytes:
        return [(row, values, None) for row, values, _ in resolved]

    # Check all buffered objects before starting any original download.
    sizes = []
    for row, _, slot in resolved:
        size = row.size_bytes
        if verify_checksum or max_total_reference_bytes is not None or slot.max_total_bytes is not None:
            try:
                backend = store.store_for_locator(row.storage_uri) if isinstance(store, StorageRouter) else store
                capabilities = getattr(backend, "capabilities", None)
                if capabilities is not None and not capabilities.streaming_read:
                    stat = backend.stat(row.storage_uri)
                    size = stat.size_bytes if stat is not None else None
                    if size is None:
                        raise MediaRequestValidationError("Reference artifact size is unavailable")
            except MediaRequestValidationError:
                raise
            except Exception:
                raise MediaRequestValidationError("Reference artifact content is unavailable") from None
        sizes.append((size, slot))
    validate_reference_sizes(sizes, max_total_reference_bytes)

    result = []
    read_totals = {}
    combined_bytes = 0
    for row, values, slot in resolved:
        chunks, total = [], 0
        digest = sha256() if verify_checksum and row.sha256 else None
        slot_bytes = read_totals.get(slot.name, 0)
        try:
            for chunk in store.iter_bytes(row.storage_uri):
                total += len(chunk)
                if total > slot.max_bytes:
                    raise MediaRequestValidationError("Reference artifact exceeds supported size")
                if ((slot.max_total_bytes is not None and slot_bytes + total > slot.max_total_bytes)
                        or (max_total_reference_bytes is not None and combined_bytes + total > max_total_reference_bytes)):
                    raise MediaRequestValidationError("References exceed the combined size limit")
                if digest is not None:
                    digest.update(chunk)
                chunks.append(chunk)
        except MediaRequestValidationError:
            raise
        except Exception:
            raise MediaRequestValidationError("Reference artifact content is unavailable") from None
        if not total:
            raise MediaRequestValidationError("Reference artifact content is missing")
        if digest is not None and digest.hexdigest() != row.sha256:
            raise MediaRequestValidationError("Reference artifact checksum does not match the original")
        read_totals[slot.name] = slot_bytes + total
        combined_bytes += total
        result.append((row, values, b"".join(chunks)))
    return result
