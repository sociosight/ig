from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    HTTPException,
    Request,
)
from fastapi.responses import (
    RedirectResponse,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.dependencies import (
    SESSION_COOKIE_NAME,
    get_current_user,
    get_db,
    get_optional_current_user,
)
from app.auth.is_oidc import (
    create_authorization_request,
    exchange_authorization_code,
    get_userinfo,
    get_oidc_discovery,
    get_post_login_redirect,
    verify_id_token,
)
from app.api.auth_nexus import complete_consumer_callback, matches_consumer_transaction
from app.auth.is_oidc_transaction import claim_transaction, start_transaction, state_hash
from app.auth.session import create_session, get_session_by_token, is_session_active
from app.db.models import IsOidcFlow, TenantMembership, User, UserIdentity, UserSession
from app.tenancy.context import (
    TenantContext,
)
from app.tenancy.dependencies import (
    get_tenant_context,
)
from app.tenancy.membership import (
    get_tenant_membership,
)
from app.users.identities import (
    create_user_identity,
    get_user_by_external_identity,
)
from app.users.service import (
    create_external_user,
    update_last_login,
)
from app.tenancy.settings import (
    get_tenant_settings,
)


router = APIRouter(
    prefix="/auth/is",
    tags=["auth-is"],
)


OIDC_STATE_COOKIE = (
    "ig_oidc_state"
)

OIDC_NONCE_COOKIE = (
    "ig_oidc_nonce"
)

OIDC_VERIFIER_COOKIE = (
    "ig_oidc_verifier"
)

OIDC_FLOW_COOKIE = (
    "ig_oidc_flow"
)


def set_transient_cookie(
    response: RedirectResponse,
    *,
    key: str,
    value: str,
) -> None:
    response.set_cookie(
        key=key,
        value=value,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=10 * 60,
        path="/",
    )


def clear_transient_cookies(
    response: RedirectResponse,
) -> None:
    for key in (
        OIDC_STATE_COOKIE,
        OIDC_NONCE_COOKIE,
        OIDC_VERIFIER_COOKIE,
        OIDC_FLOW_COOKIE,
    ):
        response.delete_cookie(
            key,
            path="/",
        )


@router.get("/login")
def login_with_is(db: Session = Depends(get_db)):
    return start_is_flow(db, flow="login")


def _browser_session(request, db):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return get_session_by_token(db, token) if token else None


@router.get("/link")
def link_is_identity(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = _browser_session(request, db)
    if session is None or not is_session_active(session) or session.user_id != current_user.user_id:
        raise HTTPException(403, "An active IG session is required to link an IS identity")
    return start_is_flow(db, flow="link", session_id=session.session_id)


@router.get("/callback")
def is_callback(
    request: Request,
    oidc_state: str | None = Cookie(default=None, alias=OIDC_STATE_COOKIE),
    oidc_nonce: str | None = Cookie(default=None, alias=OIDC_NONCE_COOKIE),
    oidc_verifier: str | None = Cookie(default=None, alias=OIDC_VERIFIER_COOKIE),
    current_user: User | None = Depends(get_optional_current_user),
    tenant_context: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    params = request.query_params
    state = params.get("state")
    digest = state_hash(state)
    if (not digest or len(params.getlist("state")) != 1
            or any(len(params.getlist(name)) > 1 for name in ("code", "error", "iss"))):
        raise HTTPException(400, "Invalid OAuth callback state")

    # A browser-supplied state is only a lookup key. Resolve the flow from its
    # persisted transaction and never retry a callback through another client.
    ordinary = db.get(IsOidcFlow, digest)
    session = _browser_session(request, db)
    if ordinary is None:
        if matches_consumer_transaction(db, session, digest):
            return complete_consumer_callback(request, tenant_context, db)
        raise HTTPException(400, "Invalid or expired OAuth callback state")

    if oidc_state is None or state_hash(oidc_state) != digest:
        raise HTTPException(400, "OIDC state mismatch")
    active_session_id = session.session_id if session is not None and is_session_active(session) else None
    oidc_flow = claim_transaction(
        db, ordinary, nonce=oidc_nonce, verifier=oidc_verifier, session_id=active_session_id,
    )
    if oidc_flow is None:
        raise HTTPException(400, "Invalid or expired OIDC transaction")
    if "error" in params:
        raise HTTPException(401, "IS authorization was declined")
    code = params.get("code")
    if not code or len(code) > 4096:
        raise HTTPException(400, "Incomplete OIDC callback")

    try:
        token_response = (
            exchange_authorization_code(
                code=code,
                code_verifier=(
                    oidc_verifier
                ),
            )
        )

        claims = verify_id_token(
            id_token=(
                token_response[
                    "id_token"
                ]
            ),
            expected_nonce=oidc_nonce,
        )

        access_token = token_response.get(
            "access_token"
        )

        if not access_token:
            raise RuntimeError(
                "IS token response did not contain an access_token"
            )

        userinfo = get_userinfo(
            access_token=access_token,
        )

    except Exception as exc:
        raise HTTPException(
            status_code=401,
            detail=(
                "IS authentication failed"
            ),
        ) from exc

    issuer = get_oidc_discovery()[
        "issuer"
    ]

    subject = str(
        claims["sub"]
    )

    if str(userinfo["sub"]) != subject:
        raise HTTPException(
            status_code=401,
            detail=(
                "IS userinfo subject does not match ID token subject"
            ),
        )

    user = (
        get_user_by_external_identity(
            db,
            issuer=issuer,
            subject=subject,
        )
    )

    if oidc_flow == "link":
        link_session = db.get(UserSession, active_session_id, populate_existing=True, with_for_update=True)
        if (current_user is None or link_session is None or not is_session_active(link_session)
                or link_session.user_id != current_user.user_id):
            raise HTTPException(
                status_code=401,
                detail=(
                    "An existing IG session is required to link IS identity"
                ),
            )

        if (
            user is not None
            and user.user_id
            != current_user.user_id
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "This IS identity is already linked to another IG user"
                ),
            )

        if user is None:
            create_user_identity(
                db,
                user_id=current_user.user_id,
                issuer=issuer,
                subject=subject,
            )

        response = RedirectResponse(
            get_post_login_redirect(),
            status_code=302,
        )

        clear_transient_cookies(
            response
        )

        return response

    if oidc_flow != "login":
        raise HTTPException(
            status_code=400,
            detail="Unknown OIDC flow",
        )

    from app.tenancy.governance import tenancy_mode
    if tenancy_mode() == "enforce":
        if user is None:
            email = userinfo.get("email")
            if not isinstance(email, str) or not email.strip():
                raise HTTPException(400, "IS identity does not contain an email address")
            name, picture = userinfo.get("name"), userinfo.get("picture")
            try:
                with db.begin_nested():
                    user = create_external_user(db, email=email, name=name if isinstance(name, str) else None,
                                                picture_url=picture if isinstance(picture, str) else None, commit=False)
                    create_user_identity(db, user_id=user.user_id, issuer=issuer, subject=subject, commit=False)
            except IntegrityError:
                user = get_user_by_external_identity(db, issuer=issuer, subject=subject)
                if user is None:
                    raise
    else:
        user, _ = get_or_create_is_user(
            db, tenant_id=tenant_context.tenant.tenant_id, issuer=issuer, claims=userinfo,
        )
    identity_id = db.scalar(select(UserIdentity.identity_id).where(
        UserIdentity.user_id == user.user_id, UserIdentity.issuer == issuer,
        UserIdentity.subject == subject,
    ))
    if identity_id is None:
        raise HTTPException(403, "Verified IS identity is unavailable")

    update_last_login(
        db,
        user,
    )

    _, session_token = create_session(
        db,
        user_id=user.user_id,
        oidc_identity_id=identity_id,
    )

    response = RedirectResponse(
        get_post_login_redirect(),
        status_code=302,
    )

    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=session_token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=30 * 24 * 60 * 60,
        path="/",
    )

    clear_transient_cookies(
        response
    )

    return response

def start_is_flow(
    db: Session, *, flow: str, session_id: str | None = None,
) -> RedirectResponse:
    (
        authorization_url,
        state,
        nonce,
        verifier,
    ) = create_authorization_request()

    start_transaction(db, state=state, nonce=nonce, verifier=verifier, purpose=flow, session_id=session_id)
    response = RedirectResponse(
        authorization_url,
        status_code=302,
    )

    set_transient_cookie(
        response,
        key=OIDC_STATE_COOKIE,
        value=state,
    )

    set_transient_cookie(
        response,
        key=OIDC_NONCE_COOKIE,
        value=nonce,
    )

    set_transient_cookie(
        response,
        key=OIDC_VERIFIER_COOKIE,
        value=verifier,
    )

    return response

def get_or_create_is_user(
    db: Session,
    *,
    tenant_id: str,
    issuer: str,
    claims: dict,
) -> tuple[User, TenantMembership]:
    subject = str(
        claims["sub"]
    )

    user = get_user_by_external_identity(
        db,
        issuer=issuer,
        subject=subject,
    )

    settings = get_tenant_settings(
        db,
        tenant_id,
    )

    if settings is None:
        raise HTTPException(
            status_code=500,
            detail=(
                "Tenant settings are not configured"
            ),
        )

    # Existing IS identity.
    if user is not None:
        membership = db.get(
            TenantMembership,
            (
                tenant_id,
                user.user_id,
            ),
        )

        if membership is not None:
            if membership.status != "active":
                raise HTTPException(
                    status_code=403,
                    detail=(
                        "Tenant membership is inactive"
                    ),
                )

            return user, membership

        if not settings.allow_self_registration:
            raise HTTPException(
                status_code=403,
                detail=(
                    "User is not admitted to this IG tenant"
                ),
            )

        membership = TenantMembership(
            tenant_id=tenant_id,
            user_id=user.user_id,
            role="member",
            status="active",
        )

        db.add(membership)
        db.commit()
        db.refresh(membership)

        return user, membership

    # New IS identity.
    #
    # Do not create an orphan IG principal when
    # this tenant does not permit admission.
    if not settings.allow_self_registration:
        raise HTTPException(
            status_code=403,
            detail=(
                "This tenant does not allow self-registration"
            ),
        )

    email = claims.get("email")

    if (
        not isinstance(email, str)
        or not email.strip()
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "IS identity does not contain an email address"
            ),
        )

    name = claims.get("name")

    if not isinstance(name, str):
        name = None

    picture_url = claims.get("picture")

    if not isinstance(
        picture_url,
        str,
    ):
        picture_url = None

    user = create_external_user(
        db,
        email=email,
        name=name,
        picture_url=picture_url,
    )

    create_user_identity(
        db,
        user_id=user.user_id,
        issuer=issuer,
        subject=subject,
    )

    membership = TenantMembership(
        tenant_id=tenant_id,
        user_id=user.user_id,
        role="member",
        status="active",
    )

    db.add(membership)
    db.commit()
    db.refresh(membership)

    return user, membership