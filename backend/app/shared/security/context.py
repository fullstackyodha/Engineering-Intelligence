"""Tenant and correlation context propagated through requests and workers (§11.1, §11.3)."""

from __future__ import annotations

import contextvars
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.shared.errors import UnauthorizedError


@dataclass(frozen=True)
class ScopedRole:
    role: str
    scope_type: str = "ORG"  # ORG|BUSINESS_UNIT|PROJECT|ENVIRONMENT
    scope_id: str = ""


@dataclass(frozen=True)
class RequestContext:
    organization_id: str
    project_id: str | None = None
    analysis_id: str | None = None
    correlation_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    actor: str = "system"
    role: str = "ANALYST"
    # Enterprise CLI / scoped RBAC (additive; defaults preserve existing behavior)
    actor_email: str | None = None
    actor_subject: str | None = None
    actor_type: str = "human"  # human|service|cli
    business_unit_id: str | None = None
    environment_id: str | None = None
    scope_type: str | None = None
    scope_id: str | None = None
    session_id: str | None = None
    roles: tuple[ScopedRole, ...] = ()
    auth_method: str = "unknown"
    cli_context: dict[str, Any] = field(default_factory=dict)

    def scope_values(self) -> dict[str, str]:
        """Return non-null scope identifiers as a dictionary.

        Purpose: Exposes organization, business unit, project, environment, repository and
                 terraform root ids for policy, session and audit helpers.
        Use case: select_context uses scope_values to persist the CLI session's chosen
                  scope ids.
        Tables: none (pure helper)
        """
        return {
            k: v
            for k, v in {
                "organization_id": self.organization_id,
                "project_id": self.project_id,
                "analysis_id": self.analysis_id,
                "correlation_id": self.correlation_id,
                "actor": self.actor,
                "actor_email": self.actor_email,
                "session_id": self.session_id,
            }.items()
            if v is not None
        }


_ctx: contextvars.ContextVar[RequestContext | None] = contextvars.ContextVar(
    "ei_request_context", default=None
)


def set_context(ctx: RequestContext) -> contextvars.Token:
    """Bind a RequestContext to the current async context.

    Purpose: Stores the authenticated tenant/actor/role context in a ContextVar and
             returns the reset token.
    Use case: Authentication middleware sets context before calling route handlers so
              require_context and RLS binding see the caller.
    Tables: none (pure helper)
    """
    return _ctx.set(ctx)


def reset_context(token: contextvars.Token) -> None:
    """Restore the previous RequestContext after a request.

    Purpose: Resets the ContextVar using the token returned by set_context in a finally
             block.
    Use case: Middleware cleanup after a demo-org request clears context before the next
              request on the same worker task.
    Tables: none (pure helper)
    """
    _ctx.reset(token)


def current_context() -> RequestContext | None:
    """Return the bound RequestContext or None.

    Purpose: Safe accessor for optional context usage in logging, audit and metrics
             without raising.
    Use case: JSONFormatter attaches organization_id and actor to log records when a
              request context exists.
    Tables: none (pure helper)
    """
    return _ctx.get()


def require_context() -> RequestContext:
    """Return the bound RequestContext or raise UnauthorizedError.

    Purpose: FastAPI dependency and helper that guarantees an authenticated tenant context
             exists.
    Use case: Every public API endpoint depends on require_context so unscoped calls fail
              with 401.
    Tables: none (pure helper)
    """
    ctx = _ctx.get()
    if ctx is None:
        raise UnauthorizedError("Missing tenant scope context")
    return ctx


def require_tenant(organization_id: str) -> None:
    """Assert that the current context belongs to a tenant.

    Purpose: Compares the requested organization_id with the bound context and raises
             UnauthorizedError on cross-tenant access.
    Use case: Fetching an analysis by id for a different organization than the session's
              is blocked before querying.
    Tables: none (pure helper)
    """
    ctx = require_context()
    if ctx.organization_id != organization_id:
        raise UnauthorizedError("Cross-tenant access blocked")
