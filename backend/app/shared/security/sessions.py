"""CLI session token issuance/resolution (enterprise mode)."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.tenancy import CliSession
from app.shared.errors import UnauthorizedError
from app.shared.security.context import RequestContext, ScopedRole


def _hash_token(token: str) -> str:
    """Hash a raw CLI session token with SHA-256.

    Purpose: Produces the token_hash stored in cli_sessions so raw ei_sess_ tokens are
             never persisted.
    Use case: Issued session token and later Authorization Bearer token both hash to the
              stored token_hash.
    Tables: none (pure helper)
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def issue_cli_session(
    db: Session,
    *,
    organization_id: str,
    actor: str,
    actor_email: str | None,
    role: str,
    roles: list[dict],
    scope_type: str,
    scope_id: str,
    business_unit_id: str | None = None,
    project_id: str | None = None,
    auth_method: str = "demo",
    selected_policy_refs: dict | None = None,
) -> tuple[str, CliSession]:
    """Create a hashed CLI session token and persist its metadata.

    Purpose: Generates a random ei_sess_ token, stores its SHA-256 hash with tenant,
             actor, roles, scope ids, expiry and selected policy refs in cli_sessions, and
             returns the raw token once.
    Use case: Demo login or `ei context select` issues the CLI session used as Bearer
              token for subsequent commands.
    Tables: cli_sessions
    """
    raw = "ei_sess_" + secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    row = CliSession(
        token_hash=_hash_token(raw),
        organization_id=organization_id,
        actor=actor,
        actor_email=actor_email,
        role=role,
        roles_json=roles,
        scope_type=scope_type,
        scope_id=scope_id,
        business_unit_id=business_unit_id,
        project_id=project_id,
        selected_policy_refs=selected_policy_refs or {},
        auth_method=auth_method,
        expires_at=now + timedelta(minutes=settings.cli_session_ttl_minutes),
        last_seen_at=now,
    )
    db.add(row)
    db.flush()
    return raw, row


def resolve_cli_session_token(
    db: Session, *, raw_token: str, fallback: RequestContext | None = None
) -> RequestContext:
    """Validate a CLI session token and rebuild its RequestContext.

    Purpose: Looks up the token hash in cli_sessions, rejects missing, revoked or expired
             sessions, updates last_seen_at, reconstructs scoped roles and returns the CLI
             RequestContext with cli_context details.
    Use case: Each CLI API call sends Authorization: Bearer ei_sess_... and the middleware
              resolves it to the demo-org/stage3-project context bound to that session.
    Tables: cli_sessions
    """
    token_hash = _hash_token(raw_token)
    row = db.execute(
        select(CliSession).where(CliSession.token_hash == token_hash)
    ).scalar_one_or_none()
    if row is None:
        raise UnauthorizedError("Invalid CLI session token")
    now = datetime.now(UTC)
    expires = row.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if row.revoked_at is not None or expires <= now:
        raise UnauthorizedError("CLI session expired or revoked")
    row.last_seen_at = now
    db.add(row)
    db.commit()
    roles = tuple(
        ScopedRole(
            str(r.get("role", row.role)),
            str(r.get("scope_type", "ORG")),
            str(r.get("scope_id", row.organization_id)),
        )
        for r in (row.roles_json or [])
        if isinstance(r, dict)
    ) or (ScopedRole(row.role, row.scope_type, row.scope_id),)
    return RequestContext(
        organization_id=row.organization_id,
        project_id=row.project_id,
        business_unit_id=row.business_unit_id,
        environment_id=row.environment_id,
        actor=row.actor,
        actor_email=row.actor_email,
        actor_type="cli",
        role=row.role,
        roles=roles,
        scope_type=row.scope_type,
        scope_id=row.scope_id,
        session_id=row.id,
        auth_method=row.auth_method,
        cli_context={
            "configured": bool(
                row.project_id
                or row.business_unit_id
                or row.workspace_fingerprint
                or row.selected_policy_refs
            ),
            "business_unit_id": row.business_unit_id,
            "project_id": row.project_id,
            "environment_id": row.environment_id,
            "repository_id": row.repository_id,
            "terraform_root_id": row.terraform_root_id,
            "workspace_fingerprint": row.workspace_fingerprint,
            "selected_policy_refs": row.selected_policy_refs or {},
        },
    )
