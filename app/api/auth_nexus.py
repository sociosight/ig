"""Browser entry points for the dedicated Nexus Consumer."""

from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse

from app.auth.dependencies import SESSION_COOKIE_NAME, get_db
from app.auth.nexus_oauth import AUTHORIZE_PATH, CALLBACK_PATH, assertion_key, configuration, exchange_code
from app.auth.nexus_store import FLOW_TTL, claim_flow, finish_flow, start_flow
from app.auth.session import get_session_by_token, is_session_active
from app.db.models import NexusConsumerFlow
from app.tenancy.dependencies import get_tenant_context
from app.tenancy.governance import tenancy_mode
from app.tenancy.nexus import NexusDenied, NexusUnavailable

router = APIRouter()
NONCE_COOKIE = "__Secure-ig_nexus_nonce"


def _request_context(request, db):
    if tenancy_mode() == "legacy":
        raise HTTPException(404, "Nexus Consumer unavailable")
    config = configuration()
    if request.url.netloc != urlsplit(config.profile.origin).netloc or (
        request.headers.get("authorization") or request.headers.get("x-ig-editor-token")
    ):
        raise NexusDenied("Invalid Nexus browser context")
    token = request.cookies.get(SESSION_COOKIE_NAME)
    session = get_session_by_token(db, token) if token else None
    if session is None:
        raise NexusDenied("IG login required")
    return config, session.session_id


@router.post(AUTHORIZE_PATH, include_in_schema=False)
def authorize(request: Request, tenant=Depends(get_tenant_context), db=Depends(get_db)):
    try:
        config, session_id = _request_context(request, db)
        if request.headers.getlist("origin") != [config.profile.origin]:
            raise NexusDenied("Invalid Nexus browser origin")
        assertion_key()
        url, nonce = start_flow(db, session_id, tenant.tenant.tenant_id, config)
    except NexusDenied:
        raise HTTPException(403, "Nexus authorization could not start") from None
    except NexusUnavailable:
        raise HTTPException(503, "Nexus authorization unavailable") from None
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(NONCE_COOKIE, nonce, max_age=int(FLOW_TTL.total_seconds()), path=CALLBACK_PATH,
                        secure=True, httponly=True, samesite="lax")
    return response


def matches_consumer_transaction(db, session, state_digest):
    if tenancy_mode() == "legacy" or session is None or not is_session_active(session):
        return False
    row = db.get(NexusConsumerFlow, session.session_id)
    return row is not None and row.state_hash == state_digest


def complete_consumer_callback(request: Request, tenant, db):
    params = request.query_params
    try:
        config, session_id = _request_context(request, db)
        if (len(params.getlist("state")) != 1 or len(params.getlist("code")) != 1 or "error" in params
                or len(params.getlist("iss")) > 1 or params.get("iss", config.profile.issuer) != config.profile.issuer
                or not 0 < len(params["code"]) <= 4096):
            raise NexusDenied("Invalid Nexus authorization response")
        tenant_id = tenant.tenant.tenant_id
        flow = claim_flow(db, session_id, tenant_id, config, params["state"], request.cookies.get(NONCE_COOKIE))
        token, expiry = exchange_code(config, code=params["code"], verifier=flow.verifier,
                                      subject=flow.subject, sender_key=flow.key)
        finish_flow(db, session_id, tenant_id, config, flow, token, expiry)
    except NexusDenied:
        raise HTTPException(403, "Nexus authorization was denied. Start authorization again.") from None
    except NexusUnavailable:
        raise HTTPException(503, "Nexus authorization unavailable. Start authorization again.") from None
    response = RedirectResponse("/", status_code=303)
    response.delete_cookie(NONCE_COOKIE, path=CALLBACK_PATH, secure=True, httponly=True, samesite="lax")
    return response
