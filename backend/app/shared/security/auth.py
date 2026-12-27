"""Authentication, RBAC, scope enforcement and rate limiting (§11.1, ADR-047).

Supports signed HS256 JWTs and scoped API keys in production, and explicit trusted
headers only for local/dev. Header trust is forbidden when RUNTIME_PROFILE=production.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from threading import Lock

from app.config import settings
from app.shared.errors import ConflictError, ForbiddenError, RateLimitError, UnauthorizedError
from app.shared.security.context import RequestContext, ScopedRole

ROLE_RANK = {
    "VIEWER": 0,
    "ANALYST": 1,
    "APPROVER": 2,  # legacy alias of SECURITY_APPROVER
    "SECURITY_APPROVER": 2,
    "POLICY_OWNER": 3,  # legacy alias treated as org-admin policy capability
    "PROJECT_LEAD": 3,
    "BU_MANAGER": 4,
    "ADMIN": 5,
    "ORG_ADMIN": 5,
}

ROLE_ALIASES = {
    "ADMIN": "ORG_ADMIN",
    "APPROVER": "SECURITY_APPROVER",
    "POLICY_OWNER": "ORG_ADMIN",
}

CAPABILITY_MIN_ROLE = {
    "org.domain.manage": "ORG_ADMIN",
    "membership.manage": "BU_MANAGER",
    "policy.assignment.org.manage": "ORG_ADMIN",
    "policy.assignment.bu.manage": "BU_MANAGER",
    "policy.assignment.project.manage": "PROJECT_LEAD",
    "policy.document.org.manage": "ORG_ADMIN",
    "policy.document.bu.manage": "BU_MANAGER",
    "policy.document.project.manage": "PROJECT_LEAD",
    "policy.requirements.publish": "SECURITY_APPROVER",
    "policy.version.approve": "SECURITY_APPROVER",
    "context.select": "VIEWER",
    "analysis.run": "ANALYST",
    "analysis.read": "VIEWER",
    "approval.decide": "SECURITY_APPROVER",
    "audit.read": "VIEWER",
}


def normalize_role(role: str) -> str:
    """Upper-case a role and map legacy aliases to canonical names.

    Purpose: Normalises role strings so ADMIN maps to ORG_ADMIN, APPROVER to
             SECURITY_APPROVER and POLICY_OWNER to ORG_ADMIN before ranking or storage.
    Use case: A legacy X-Role: ADMIN header is treated as ORG_ADMIN for capability checks.
    Tables: none (pure helper)
    """
    r = str(role or "VIEWER").upper()
    return ROLE_ALIASES.get(r, r)


def role_satisfies(role: str, minimum: str) -> bool:
    """Return whether a role meets or exceeds a minimum role.

    Purpose: Compares normalized role ranks (VIEWER 0 through ORG_ADMIN 5), returning
             false for unknown roles.
    Use case: approve_policy_version checks role_satisfies(actor_role,
              'SECURITY_APPROVER') before allowing DRAFT to APPROVED.
    Tables: none (pure helper)
    """
    return ROLE_RANK.get(normalize_role(role), -1) >= ROLE_RANK.get(normalize_role(minimum), 99)


def require_role(ctx: RequestContext, minimum: str) -> None:
    """Raise ForbiddenError unless the context holds a minimum role.

    Purpose: Checks the primary role and every scoped role in the RequestContext against
             the minimum rank.
    Use case: A VIEWER calling an endpoint that requires ANALYST receives 403.
    Tables: none (pure helper)
    """
    # Backward-compatible: accept either primary role or any scoped role.
    candidates = [ctx.role, *(r.role for r in ctx.roles)]
    if not any(role_satisfies(c, minimum) for c in candidates):
        raise ForbiddenError(f"Role {minimum} or higher is required")


def require_scope(
    ctx: RequestContext, *, organization_id: str, project_id: str | None = None
) -> None:
    """Enforce tenant and project scope on the request context.

    Purpose: Raises UnauthorizedError on organization mismatch and ForbiddenError when the
             context's bound project differs from the requested project.
    Use case: A CLI session bound to stage3-project cannot read or mutate another
              project's analyses.
    Tables: none (pure helper)
    """
    if ctx.organization_id != organization_id:
        raise UnauthorizedError("Cross-tenant access blocked")
    if project_id and ctx.project_id and ctx.project_id != project_id:
        raise ForbiddenError("Project scope mismatch")


def _scope_matches(
    role: ScopedRole,
    *,
    scope_type: str,
    scope_id: str | None,
    business_unit_id: str | None = None,
    project_id: str | None = None,
) -> bool:
    """Test whether a scoped role covers a target scope.

    Purpose: Implements the role hierarchy: ORG_ADMIN covers all scopes, BU_MANAGER covers
             its BU and child projects/environments, PROJECT_LEAD covers its project and
             environments, and org-level roles cover everything below.
    Use case: A BU_MANAGER scoped to demo-platform passes a capability check for
              stage3-project but fails for another BU's project.
    Tables: none (pure helper)
    """
    nr = normalize_role(role.role)
    if nr == "ORG_ADMIN":
        return True
    if role.scope_type == "ORG":
        return scope_type in {"ORG", "BUSINESS_UNIT", "PROJECT", "ENVIRONMENT"}
    if nr == "BU_MANAGER" and role.scope_type == "BUSINESS_UNIT":
        if scope_type == "BUSINESS_UNIT":
            return scope_id == role.scope_id
        if scope_type in {"PROJECT", "ENVIRONMENT"}:
            return business_unit_id == role.scope_id or scope_id == role.scope_id
        return False
    if nr == "PROJECT_LEAD" and role.scope_type == "PROJECT":
        if scope_type == "PROJECT":
            return scope_id == role.scope_id
        if scope_type == "ENVIRONMENT":
            return project_id == role.scope_id or scope_id == role.scope_id
        return False
    # Analyst/viewer/approver scoped roles
    if role.scope_type == scope_type:
        return not role.scope_id or role.scope_id == (scope_id or "")
    if role.scope_type == "ORG":
        return True
    if role.scope_type == "BUSINESS_UNIT" and scope_type in {"PROJECT", "ENVIRONMENT"}:
        return business_unit_id == role.scope_id
    if role.scope_type == "PROJECT" and scope_type == "ENVIRONMENT":
        return project_id == role.scope_id
    return False


def require_capability(
    ctx: RequestContext,
    capability: str,
    *,
    organization_id: str,
    scope_type: str = "ORG",
    scope_id: str | None = None,
    business_unit_id: str | None = None,
    project_id: str | None = None,
) -> None:
    """Check a named capability at a specific scope using scoped roles.

    Purpose: Enforces tenant/project scope, looks up the minimum role for the capability,
             and accepts only if at least one scoped role has sufficient rank and scope
             coverage; otherwise raises ForbiddenError.
    Use case: Uploading a PROJECT-scope PDF requires policy.document.project.manage
              (PROJECT_LEAD) at project stage3-project; a VIEWER is denied.
    Tables: none (pure helper)
    """
    require_scope(
        ctx,
        organization_id=organization_id,
        project_id=project_id if scope_type == "PROJECT" else None,
    )
    minimum = CAPABILITY_MIN_ROLE.get(capability)
    if minimum is None:
        raise ForbiddenError(f"Unknown capability: {capability}")
    roles = list(ctx.roles) or [
        ScopedRole(
            role=ctx.role,
            scope_type=ctx.scope_type or "ORG",
            scope_id=ctx.scope_id or ctx.organization_id,
        )
    ]
    for sr in roles:
        if role_satisfies(sr.role, minimum) and _scope_matches(
            sr,
            scope_type=scope_type,
            scope_id=scope_id,
            business_unit_id=business_unit_id,
            project_id=project_id,
        ):
            return
    raise ForbiddenError(f"Capability denied: {capability}")


def require_configured_context(ctx: RequestContext, *, require_project: bool = False) -> None:
    """Require a configured CLI context before interactive domain endpoints.

    Purpose: When INTERACTIVE_CONTEXT_REQUIRED is enabled for non-service actors, checks
             organization, CLI session, project (when required) and configured context
             flag, raising ConflictError 409 CLI_CONTEXT_REQUIRED with missing items and
             remediation hints.
    Use case: An unconfigured CLI session calling an analysis endpoint receives 409
              telling the user to run `ei init` and `ei context show`.
    Tables: none (pure helper)
    """
    if not settings.interactive_context_required:
        return
    if ctx.actor_type == "service":
        return
    missing: list[str] = []
    if not ctx.organization_id or ctx.organization_id == "unscoped":
        missing.append("organization")
    if not ctx.session_id and settings.auth_mode != "trusted_headers":
        # In trusted-header local mode we allow explicit context headers; enterprise JWT/API key needs session.
        missing.append("cli_session")
    if require_project and not (ctx.project_id or ctx.cli_context.get("project_id")):
        missing.append("project")
    if (
        settings.enterprise_rbac_enabled
        and settings.auth_mode != "trusted_headers"
        and not ctx.cli_context.get("configured")
    ):
        missing.append("context")
    if missing:
        err = ConflictError("CLI context is required before running domain intelligence.")
        err.error_code = "CLI_CONTEXT_REQUIRED"
        err.details = {
            "missing": missing,
            "remediation": ["Run `ei init`", "Run `ei context show`"],
        }
        raise err


def _b64url_decode(segment: str) -> bytes:
    """Decode a base64url JWT segment with padding.

    Purpose: Adds missing padding and decodes URL-safe base64 into bytes for JWT header,
             payload and signature parsing.
    Use case: verify_hs256_jwt decodes the signature and claims segments of an incoming
              bearer token.
    Tables: none (pure helper)
    """
    padded = segment + "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def verify_hs256_jwt(token: str, secret: str, *, issuer: str = "", audience: str = "") -> dict:
    """Verify a signed HS256 JWT using stdlib crypto (constant-time signature check).

    Purpose: Uses stdlib HMAC-SHA256 and constant-time comparison to validate the token
             signature, requires alg HS256, enforces exp/nbf and optional issuer/audience,
             returning the claims dictionary.
    Use case: Production pods with AUTH_MODE=jwt authenticate console and CLI bearer
              tokens from the identity provider.
    Tables: none (pure helper)
    """
    parts = token.split(".")
    if len(parts) != 3 or not secret:
        raise UnauthorizedError("Invalid or unconfigured bearer token")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected = hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest()
    try:
        supplied = _b64url_decode(sig_b64)
    except (ValueError, UnicodeEncodeError) as exc:
        raise UnauthorizedError("Malformed token signature") from exc
    if not hmac.compare_digest(expected, supplied):
        raise UnauthorizedError("Invalid token signature")
    try:
        header = json.loads(_b64url_decode(header_b64))
        claims = json.loads(_b64url_decode(payload_b64))
    except (ValueError, json.JSONDecodeError) as exc:
        raise UnauthorizedError("Malformed token") from exc
    if header.get("alg") != "HS256":
        raise UnauthorizedError("Unsupported token algorithm")
    now = time.time()
    if claims.get("exp") is not None and float(claims["exp"]) <= now:
        raise UnauthorizedError("Token expired")
    if claims.get("nbf") is not None and float(claims["nbf"]) > now:
        raise UnauthorizedError("Token not yet valid")
    if issuer and claims.get("iss") != issuer:
        raise UnauthorizedError("Token issuer mismatch")
    if audience and audience not in (claims.get("aud") or []):
        raise UnauthorizedError("Token audience mismatch")
    return claims


def authenticate(
    *,
    authorization: str | None,
    api_key: str | None,
    x_organization_id: str | None,
    x_actor: str | None,
    x_role: str | None,
    x_project_id: str | None = None,
    x_actor_email: str | None = None,
    x_business_unit_id: str | None = None,
    x_scope_type: str | None = None,
    x_scope_id: str | None = None,
) -> RequestContext:
    """Authenticate a request into a tenant-scoped RequestContext.

    Purpose: In jwt mode validates API keys from API_KEYS or HS256 JWTs (mapping org,
             roles, project, actor/email), in local mode accepts trusted headers while
             forbidding them in production, and raises UnauthorizedError for
             missing/invalid credentials.
    Use case: Console requests with X-Organization-Id: demo-org and X-Role: ORG_ADMIN in
              local mode, or Bearer JWTs in production, become authenticated contexts.
    Tables: none (pure helper)
    """
    if settings.auth_mode == "jwt":
        if api_key:
            try:
                keys = json.loads(settings.api_keys)
            except ValueError as exc:
                raise UnauthorizedError("API key configuration invalid") from exc
            entry = keys.get(api_key)
            if not isinstance(entry, dict):
                raise UnauthorizedError("Invalid API key")
            role = normalize_role(str(entry.get("role", "VIEWER")))
            roles_raw = entry.get("roles") or [
                {"role": role, "scope_type": "ORG", "scope_id": str(entry["organization_id"])}
            ]
            roles = tuple(
                ScopedRole(
                    str(r.get("role", role)),
                    str(r.get("scope_type", "ORG")),
                    str(r.get("scope_id", "")),
                )
                for r in roles_raw
            )
            return RequestContext(
                organization_id=str(entry["organization_id"]),
                project_id=entry.get("project_id"),
                actor=str(entry.get("actor", "api-key")),
                actor_email=entry.get("email"),
                actor_type="service",
                role=role,
                roles=roles,
                scope_type="ORG",
                scope_id=str(entry["organization_id"]),
                auth_method="api_key",
            )
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization[7:].strip()
            if token.startswith("ei_sess_"):
                # Resolved in middleware where DB session is available.
                raise UnauthorizedError("CLI session token requires session resolution")
            claims = verify_hs256_jwt(
                token,
                settings.jwt_secret,
                issuer=settings.jwt_issuer,
                audience=settings.jwt_audience,
            )
            org = str(claims.get("org") or claims.get("organization_id") or "")
            if not org:
                raise UnauthorizedError("Token missing organization scope")
            role = normalize_role(str(claims.get("role") or "VIEWER"))
            roles_claim = claims.get("roles")
            if isinstance(roles_claim, list) and roles_claim:
                roles = tuple(
                    ScopedRole(
                        normalize_role(str(r.get("role", role))),
                        str(r.get("scope_type", "ORG")),
                        str(r.get("scope_id", org)),
                    )
                    for r in roles_claim
                    if isinstance(r, dict)
                )
            else:
                roles = (
                    ScopedRole(
                        role, str(claims.get("scope_type", "ORG")), str(claims.get("scope_id", org))
                    ),
                )
            return RequestContext(
                organization_id=org,
                project_id=claims.get("project_id"),
                business_unit_id=claims.get("business_unit_id"),
                actor=str(claims.get("sub") or claims.get("actor") or "jwt-actor"),
                actor_email=claims.get("email"),
                actor_subject=claims.get("sub"),
                actor_type=str(claims.get("actor_type", "human")),
                role=role,
                roles=roles,
                scope_type=claims.get("scope_type"),
                scope_id=claims.get("scope_id"),
                auth_method="jwt",
            )
        raise UnauthorizedError("Authentication credentials required")

    if settings.runtime_profile == "production":
        raise UnauthorizedError("Header-trust authentication forbidden in production")
    if not x_organization_id or not x_organization_id.strip():
        raise UnauthorizedError("X-Organization-Id is required")
    role = normalize_role(x_role or "ANALYST")
    stype = (x_scope_type or ("PROJECT" if x_project_id else "ORG")).upper()
    sid = x_scope_id or x_project_id or x_organization_id.strip()
    return RequestContext(
        organization_id=x_organization_id.strip(),
        project_id=x_project_id,
        business_unit_id=x_business_unit_id,
        actor=x_actor or "system",
        actor_email=x_actor_email,
        actor_type="human",
        role=role,
        roles=(ScopedRole(role, stype, str(sid)),),
        scope_type=stype,
        scope_id=str(sid),
        auth_method="trusted_headers",
    )


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float = 60.0) -> None:
        """Configure an in-memory sliding-window rate limiter.

        Purpose: Stores the per-key request limit (minimum 1), window seconds and
                 thread-safe hit deques.
        Use case: The global limiter is created from RATE_LIMIT_PER_MINUTE for middleware
                  checks.
        Tables: none (pure helper)
        """
        self.limit = max(limit, 1)
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def check(self, key: str) -> None:
        """Record a request hit or raise RateLimitError when over limit.

        Purpose: Thread-safely evicts timestamps outside the window and rejects the key
                 with 429 RateLimitError when the limit is reached.
        Use case: A client sending more than the configured requests per minute receives
                  429 until the window slides.
        Tables: none (pure helper)
        """
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                raise RateLimitError("Rate limit exceeded")
            hits.append(now)


limiter = SlidingWindowLimiter(settings.rate_limit_per_minute)


@dataclass(frozen=True)
class AuthInput:
    authorization: str | None
    api_key: str | None
    x_organization_id: str | None
    x_actor: str | None
    x_role: str | None
    x_project_id: str | None
