import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, sanitize_query_string
from app.core.metrics import ops_metrics
from app.core.rate_limit import get_client_ip
from app.modules.assessments.router import router as assessments_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.background_jobs.router import router as background_jobs_router
from app.modules.credentials.router import router as credentials_router
from app.modules.extraction.router import router as extraction_router
from app.modules.health.router import router as health_router
from app.modules.ingestion.router import router as ingestion_router
from app.modules.integrations.router import router as integrations_router
from app.modules.jobs.router import router as jobs_router
from app.modules.mcp_server.router import router as mcp_router
from app.modules.mlops.router import router as mlops_router
from app.modules.privacy.router import router as privacy_router
from app.modules.profiles.router import router as profiles_router
from app.modules.resumes.router import router as resumes_router
from app.modules.search.router import router as search_router
from app.modules.talent_graph.router import router as talent_graph_router
from app.modules.voice.router import router as voice_router
from app.modules.workflows.router import router as workflows_router
from app.modules.workspace.router import router as workspace_router


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()

    enable_docs = settings.app_env != "production" or settings.expose_api_docs_in_production
    app = FastAPI(
        title="RoleBridge API",
        description="Evidence-Based Recruitment & Candidate Assessment Platform API",
        version="0.1.0",
        docs_url=f"{settings.api_prefix}/docs" if enable_docs else None,
        redoc_url=f"{settings.api_prefix}/redoc" if enable_docs else None,
        openapi_url=f"{settings.api_prefix}/openapi.json" if enable_docs else None,
    )

    hosts = settings.allowed_host_list
    if hosts and "*" not in hosts:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=hosts)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Tenant-Key"],
    )

    _access_logger = logging.getLogger("rolebridge.access")

    @app.middleware("http")
    async def attach_security_and_request_context(request: Request, call_next):
        request.state.request_id = str(uuid.uuid4())
        t0 = time.perf_counter()
        response = await call_next(request)
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        ops_metrics.record_request(status_code=response.status_code, latency_ms=latency_ms)

        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if get_settings().cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        access_extra = {
            "request_id": request.state.request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "latency_ms": latency_ms,
            "client_ip": get_client_ip(request),
        }
        sanitized_query = sanitize_query_string(request.url.query)
        if sanitized_query:
            access_extra["query"] = sanitized_query
        _access_logger.info("http_request", extra=access_extra)
        return response

    register_exception_handlers(app)

    app.include_router(health_router, prefix=settings.api_prefix)
    app.include_router(auth_router, prefix=settings.api_prefix)
    app.include_router(jobs_router, prefix=settings.api_prefix)
    app.include_router(resumes_router, prefix=settings.api_prefix)
    app.include_router(extraction_router, prefix=settings.api_prefix)
    app.include_router(profiles_router, prefix=settings.api_prefix)
    app.include_router(search_router, prefix=settings.api_prefix)
    app.include_router(assessments_router, prefix=settings.api_prefix)
    app.include_router(audit_router, prefix=settings.api_prefix)
    app.include_router(background_jobs_router, prefix=settings.api_prefix)
    app.include_router(credentials_router, prefix=settings.api_prefix)
    app.include_router(privacy_router, prefix=settings.api_prefix)
    app.include_router(voice_router, prefix=settings.api_prefix)
    app.include_router(ingestion_router, prefix=settings.api_prefix)
    app.include_router(integrations_router, prefix=settings.api_prefix)
    app.include_router(workspace_router, prefix=settings.api_prefix)
    app.include_router(talent_graph_router, prefix=settings.api_prefix)
    app.include_router(workflows_router, prefix=settings.api_prefix)
    app.include_router(mcp_router, prefix=settings.api_prefix)
    app.include_router(mlops_router, prefix=settings.api_prefix)

    return app


app = create_app()
