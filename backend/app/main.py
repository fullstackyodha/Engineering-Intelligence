"""Modular monolith FastAPI application: internal, public v1 and Angular console (/ui)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from app.api.internal.v1.router import router as internal_router
from app.api.public.v1.router import router as public_router
from app.config import settings
from app.db.session import SessionLocal
from app.shared.errors import DomainError, RateLimitError
from app.shared.observability.logging import configure_logging, get_logger, log_event
from app.shared.observability.metrics import snapshot as metrics_snapshot
from app.shared.security.auth import authenticate, limiter
from app.shared.security.context import RequestContext, reset_context, set_context
from app.shared.security.sessions import resolve_cli_session_token

configure_logging()
logger = get_logger(__name__)


def assert_production_guardrails() -> None:
    """Enforce JWT-only authentication settings for production.

    Purpose: Fails fast at startup when RUNTIME_PROFILE=production is combined with
             trusted-header auth or missing JWT secret/issuer/audience.
    Use case: EKS production deployment with AUTH_MODE=jwt and JWT_SECRET configured
              starts; a misconfigured trusted-header production pod refuses to boot.
    Tables: none (pure helper)
    """
    if settings.runtime_profile == "production":
        if settings.auth_mode != "jwt":
            raise RuntimeError("Production requires AUTH_MODE=jwt (trusted headers are disabled)")
        if not (settings.jwt_secret and settings.jwt_issuer and settings.jwt_audience):
            raise RuntimeError("Production requires JWT_SECRET, JWT_ISSUER and JWT_AUDIENCE")


@asynccontextmanager
async def lifespan(_application: FastAPI):
    """Run startup guardrails before the API accepts traffic.

    Purpose: FastAPI lifespan hook that validates production guardrails before serving
             routes.
    Use case: Production container startup aborts immediately if JWT settings are
              incomplete.
    Tables: none (pure helper)
    """
    assert_production_guardrails()
    yield


app = FastAPI(
    title="Engineering Intelligence",
    version="1.3.0",
    description="Evidence-grounded, human-authorized engineering intelligence platform.",
    lifespan=lifespan,
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "X-API-Key",
        "X-Organization-Id",
        "X-Actor",
        "X-Actor-Email",
        "X-Role",
        "X-Project-Id",
        "X-Business-Unit-Id",
        "X-Scope-Type",
        "X-Scope-Id",
        "Content-Type",
    ],
)
app.include_router(internal_router)
app.include_router(public_router)

_PUBLIC_PATHS = frozenset({"/health", "/ready", "/metrics"})
_PUBLIC_PREFIXES_NO_AUTH = ("/ui", "/v1/cli/bootstrap", "/v1/cli/auth/demo")


@app.middleware("http")
async def security_context_middleware(request: Request, call_next) -> object:
    """Authenticate requests, enforce limits and bind the request context.

    Purpose: HTTP middleware that skips auth for public paths/SPA assets, enforces
             MAX_REQUEST_BYTES, authenticates JWT/API-key/trusted-header or ei_sess CLI
             sessions, applies rate limiting, binds RequestContext and logs each request.
    Use case: Console request with X-Organization-Id: demo-org and X-Role: ANALYST is
              authenticated, rate-limited and bound for RLS; a Bearer ei_sess token
              resolves to the CLI session context.
    Tables: cli_sessions
    """
    path = request.url.path
    if (
        path in _PUBLIC_PATHS
        or path.startswith(_PUBLIC_PREFIXES_NO_AUTH)
        or request.method == "OPTIONS"
    ):
        token = set_context(RequestContext("unscoped", actor="anonymous", role="VIEWER"))
        try:
            return await call_next(request)
        finally:
            reset_context(token)

    content_length = request.headers.get("content-length")
    if content_length and int(content_length) > settings.max_request_bytes:
        return JSONResponse(
            status_code=413,
            content={
                "type": "urn:ei:error:payload-too-large",
                "status": 413,
                "detail": "Request exceeds MAX_REQUEST_BYTES",
            },
            media_type="application/problem+json",
        )
    try:
        authz = request.headers.get("authorization") or ""
        if authz.lower().startswith("bearer ei_sess_"):
            db = SessionLocal()
            try:
                ctx = resolve_cli_session_token(db, raw_token=authz[7:].strip(), fallback=None)
            finally:
                db.close()
        else:
            ctx = authenticate(
                authorization=request.headers.get("authorization"),
                api_key=request.headers.get("x-api-key"),
                x_organization_id=request.headers.get("x-organization-id"),
                x_actor=request.headers.get("x-actor"),
                x_role=request.headers.get("x-role"),
                x_project_id=request.headers.get("x-project-id"),
                x_actor_email=request.headers.get("x-actor-email"),
                x_business_unit_id=request.headers.get("x-business-unit-id"),
                x_scope_type=request.headers.get("x-scope-type"),
                x_scope_id=request.headers.get("x-scope-id"),
            )
        limiter.check(f"{ctx.organization_id}:{ctx.actor}")
    except DomainError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_problem(),
            media_type="application/problem+json",
        )
    except ValueError:
        return JSONResponse(
            status_code=400,
            content={
                "type": "urn:ei:error:invalid-input",
                "status": 400,
                "detail": "Invalid Content-Length header",
            },
            media_type="application/problem+json",
        )

    token = set_context(ctx)
    try:
        response = await call_next(request)
        log_event(
            logger,
            "http_request",
            method=request.method,
            path=path,
            status_code=response.status_code,
            organization_id=ctx.organization_id,
        )
        return response
    except RateLimitError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content=exc.to_problem(),
            media_type="application/problem+json",
        )
    finally:
        reset_context(token)


@app.exception_handler(DomainError)
async def domain_error_handler(_request: Request, exc: DomainError) -> JSONResponse:
    """Render DomainError exceptions as RFC 7807 problem JSON.

    Purpose: Global exception handler so domain errors such as ForbiddenError or
             ConflictError return consistent application/problem+json payloads
    Use case: A VIEWER attempting policy upload receives 403 with a typed problem detail
              instead of a stack trace.
    Tables: none (pure helper)
    """
    return JSONResponse(
        status_code=exc.status_code, content=exc.to_problem(), media_type="application/problem+json"
    )


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness probe endpoint.

    Purpose: Returns a static ok payload for load balancers and container health checks.
    Use case: ALB target group and Docker healthcheck poll GET /health while the API is
              starting.
    Tables: none (pure helper)
    """
    return {"status": "ok", "service": "engineering-intelligence"}


@app.get("/ready")
def ready() -> dict[str, str]:
    """Readiness probe endpoint with runtime profile details.

    Purpose: Reports that the API finished startup and exposes which runtime profile and
             service role are active.
    Use case: Compose and Kubernetes readiness probes call GET /ready before routing
              traffic to the pod.
    Tables: none (pure helper)
    """
    return {
        "status": "ready",
        "profile": settings.runtime_profile,
        "service_role": settings.service_role,
    }


@app.get("/metrics")
def metrics() -> dict[str, object]:
    """Expose in-process counters for scraping.

    Purpose: Returns the current in-memory metrics snapshot for observability endpoints.
    Use case: Monitoring scrapes GET /metrics to view authentication or rate-limit
              counters.
    Tables: none (pure helper)
    """
    return {"counters": metrics_snapshot()}


def mount_ui(application: FastAPI, dist_root: Path) -> None:
    """Serve the built Angular SPA at /ui with path-traversal protection.

    Purpose: Registers the /ui static route and returns index.html for client-side routes
             while blocking path traversal outside the dist directory.
    Use case: Browser refresh on /ui/policy-documents returns the Angular shell so the
              lazy policy documents route can load.
    Tables: none (pure helper)
    """
    dist = dist_root.resolve()
    if not dist.is_dir():
        return

    @application.get("/ui/{full_path:path}")
    def ui_spa(full_path: str = "") -> FileResponse:
        candidate = (dist / full_path).resolve()
        if candidate.is_relative_to(dist) and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(dist / "index.html")


if settings.ui_enabled:
    mount_ui(app, Path(settings.ui_dist))
