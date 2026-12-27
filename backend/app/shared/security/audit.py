"""Append-only audit trail helper (§11.1, ADR-033/047)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.db.models.tenancy import AuditLog
from app.shared.security.context import RequestContext, current_context


def record_audit(
    db: Session,
    *,
    action: str,
    resource_type: str,
    resource_id: str,
    reason: str | None = None,
    details: dict[str, Any] | None = None,
    actor: str | None = None,
    organization_id: str | None = None,
) -> AuditLog:
    """Stage an audit_logs row using the current request context.

    Purpose: Creates an AuditLog row defaulting organization_id, actor and ip/request_id
             from current_context when not supplied and adds it to the session for the
             caller to commit.
    Use case: Approving an option records action option_approved with the analysis id and
              fingerprint in details.
    Tables: audit_logs
    """
    ctx: RequestContext | None = current_context()
    row = AuditLog(
        organization_id=organization_id or (ctx.organization_id if ctx else "unscoped"),
        actor=actor or (ctx.actor if ctx else "system"),
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        reason=reason,
        details=details or {},
    )
    db.add(row)
    db.flush()
    return row
