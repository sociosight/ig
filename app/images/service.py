import uuid

from sqlalchemy.orm import Session
from app.db.models import ImageRequest
from app.jobs.service import create_job
from app.media.routing import MediaSelection, resolve_image_selection
from app.media.selection import accept_selection, legacy_snapshot
from ig_core.media.schemas import MediaGenerationRequest
from ig_core.media.validation import validate_media_request

def submit_image_generation(
    db: Session,
    *,
    prompt: str,
    tenant_id: str,
    user_id: str,
    media_request: dict | None = None,
    defer_dispatch: bool = False,
    accepted_candidate=None,
    work_origin=None,
) -> ImageRequest:
    if media_request is None:
        job_input = {
            "request_version": "1", "media_type": "image", "interface_level": "easy",
            "intent": {"description": prompt},
            "output": {
                "quality": "standard", "aspect_ratio": None, "style": "auto", "count": 1,
                "layout": {"type": "single", "panel_count": None},
            },
            "references": [], "advanced": None,
        }
    else:
        job_input = dict(media_request)
    request = MediaGenerationRequest.model_validate({
        key: value for key, value in job_input.items() if key in MediaGenerationRequest.model_fields
    })
    validate_media_request(request)
    if request.selection_policy is not None:
        candidate, audit = accept_selection(db, request, tenant_id=tenant_id, user_id=user_id, accepted_candidate=accepted_candidate)
        selection = MediaSelection(provider=candidate.provider, model=candidate.model,
                                   purpose=request.output.purpose, reason=audit["reason"])
    else:
        selection = resolve_image_selection(db, request, tenant_id=tenant_id)
        from app.artifacts.references import reference_slots, resolve_references
        resolve_references(db, request.references, slots=reference_slots(selection.provider, selection.model, "image"),
                           tenant_id=tenant_id, user_id=user_id)
        audit = legacy_snapshot(request, selection.provider, selection.model, selection.reason)
    request_id = str(uuid.uuid4())
    job_input = {**job_input, "request_id": request_id, "selection": selection.model_dump()}
    if media_request is not None:
        job_input["selection_audit"] = audit

    image_record = ImageRequest(
        request_id=request_id, tenant_id=tenant_id, user_id=user_id,
        prompt=prompt, model=None, status="generating",
    )
    db.add(image_record)
    if defer_dispatch:
        db.flush()
    else:
        db.commit()
        db.refresh(image_record)

    try:
        create_job(db, capability="image.generate", input_data=job_input,
                   tenant_id=tenant_id, user_id=user_id, defer_dispatch=defer_dispatch, work_origin=work_origin)
    except Exception:
        if defer_dispatch:
            raise
        image_record.status = "failed"
        db.commit()
        raise
    return image_record
