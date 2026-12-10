import os

from dotenv import load_dotenv
load_dotenv()

from fastapi import FastAPI, Depends

from app.tenancy.context import TenantContext
from app.tenancy.dependencies import get_tenant_context,get_authenticated_tenant_context

from app.api.auth import router as auth_router
from app.api.auth_is import router as auth_is_router
from app.api.images import router as image_router
from app.api.jobs import router as job_router
from app.api.artifacts import (
    router as artifact_router,
)
from app.api.executions import (
    router as execution_router,
)

from app.api.tenant_settings import (
    router as tenant_settings_router,
)
from app.api.tenant_members import (
    router as tenant_members_router,
)
from app.api.tenant_invitations import (
    router as tenant_invitations_router,
)
from app.api.tenant_auth_providers import (
    router as tenant_auth_providers_router,
)
from app.api.tenant_auth_config import (
    router as tenant_auth_config_router,
)
from app.api.tenant_providers import (
    router as tenant_providers_router,
)

from app.api.media import (
    router as media_router,
)

from app.api.soundtrack import router as soundtrack_router
from app.api.workflows import router as workflows_router
from app.core.logging import configure_logging

configure_logging()

app = FastAPI(
    title="IG",
    version="0.1.0",
)

from app.api.auth_nexus import router as auth_nexus_router
from app.api.editor import router as editor_router
app.include_router(editor_router)
app.include_router(auth_nexus_router)

@app.middleware("http")
async def framing_policy(request, call_next):
    response = await call_next(request)
    if not request.url.path.startswith("/embed/generation/"):
        response.headers.setdefault("Content-Security-Policy", "frame-ancestors 'none'")
        response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith((
        "/v2/editor/", "/v2/auth/is/", "/v2/auth/nexus/", "/v2/user/storage", "/v2/tenant/settings/storage",
    )) or request.headers.get("x-ig-editor-token"):
        response.headers["Cache-Control"] = "no-store"
    return response


app.include_router(
    image_router,
    prefix="/v1"
)

app.include_router(
    media_router,
    prefix="/v2",
)

app.include_router(workflows_router, prefix="/v2")
app.include_router(soundtrack_router, prefix="/v2")

app.include_router(
    job_router,
    prefix="/v2"
)

app.include_router(
    auth_router,
    prefix="/v2"
)

app.include_router(
    auth_is_router,
    prefix="/v2"
)

app.include_router(
    artifact_router,
    prefix="/v2",
)

app.include_router(
    execution_router,
    prefix="/v2",
)

app.include_router(
    tenant_settings_router,
    prefix="/v2",
)

app.include_router(
    tenant_members_router,
    prefix="/v2",
)

app.include_router(
    tenant_invitations_router,
    prefix="/v2",
)

app.include_router(
    tenant_auth_providers_router,
    prefix="/v2",
)

app.include_router(
    tenant_auth_config_router,
    prefix="/v2",
)

app.include_router(
    tenant_providers_router,
    prefix="/v2",
)

@app.get("/v2/tenant")
def tenant_info(
    context: TenantContext = Depends(
        get_authenticated_tenant_context
    ),
):
    return {
        "tenant_id": context.tenant.tenant_id,
        "slug": context.tenant.slug,
        "name": context.tenant.name,
        "status": context.tenant.status,
        **({"nexus_consumer": True} if context.work_origin else {}),
        "membership": {
            "role": context.membership.role,
            "status": context.membership.status,
        },
    }

@app.get("/health")
def health():
    return {
        "status": "ok",
        "queue_provider": os.getenv(
            "JOB_QUEUE_PROVIDER",
            "rq",
        ),
    }
from app.api.artifact_cleanup import router as artifact_cleanup_router
app.include_router(artifact_cleanup_router, prefix="/v2")

from app.api.video_recovery import router as video_recovery_router
app.include_router(video_recovery_router, prefix="/v2")

from app.api.user_storage import router as user_storage_router
from app.storage_integrations.google_drive import DriveError
from fastapi.responses import JSONResponse
app.include_router(user_storage_router, prefix="/v2")

@app.exception_handler(DriveError)
async def drive_unavailable(request, exc):
    return JSONResponse(status_code=503, content={"detail": {"code": "DRIVE_UNAVAILABLE", "message": str(exc)}},
                        headers={"Cache-Control": "no-store"})

from app.api.model_governance import router as model_governance_router
app.include_router(model_governance_router, prefix="/v2")

from app.api.text import router as text_router
app.include_router(text_router, prefix="/v2")
