"""Scoped, authorized, time-bound exception validation (§6.7, §6.8, ADR-033)."""

from __future__ import annotations

from datetime import datetime

from app.shared.contracts.policy import PolicyException
from app.shared.errors import UnauthorizedError


def validate_exception(
    exc: PolicyException, *, analysis_time: datetime, actor_role: str
) -> list[str]:
    """Validate a time-bound policy exception before approval.

    Purpose: Requires ADMIN/APPROVER role, approver, justification, compensating controls,
             expiry after valid_from and validity covering the analysis time, returning a
             list of validation errors.
    Use case: An ORG_ADMIN submits a 30-day exception with compensating controls for a
              legacy database; missing controls block approval.
    Tables: none (pure helper)
    """
    errors: list[str] = []
    if actor_role not in ("ADMIN", "APPROVER"):
        raise UnauthorizedError("Exception approval requires ADMIN or APPROVER role")
    if not exc.approver or not exc.reason.strip():
        errors.append("Exception requires approver and justification")
    if not exc.compensating_controls:
        errors.append("Exception requires compensating controls")
    if exc.expires_at <= exc.valid_from:
        errors.append("Exception expiry must be after valid_from")
    if not (exc.valid_from <= analysis_time < exc.expires_at):
        errors.append("Exception is not valid at analysis timestamp")
    return errors


def exception_applies(
    exc: PolicyException,
    *,
    requirement_id: str,
    project_id: str,
    environment_id: str | None,
    analysis_time: datetime,
) -> bool:
    """Determine whether an active exception covers a requirement at analysis time.

    Purpose: Checks requirement id, ACTIVE status, time window and optional
             project/environment scope filters.
    Use case: An exception covering PROJ/stage3-project suppresses a non-BLOCK finding for
              one requirement during its validity window.
    Tables: none (pure helper)
    """
    if exc.requirement_id != requirement_id or exc.status != "ACTIVE":
        return False
    if not (exc.valid_from <= analysis_time < exc.expires_at):
        return False
    scope = exc.scope
    if scope.get("project_id") and scope["project_id"] != project_id:
        return False
    if scope.get("environment_id") and scope["environment_id"] != environment_id:
        return False
    return True
