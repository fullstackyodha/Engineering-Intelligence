"""Human-authorized approval and apply/PR execution boundary (§8.6, ADR-052/053).

No autonomous deployment: an execution is permitted only with an explicit human
APPROVER/ADMIN decision, matching plan/decision fingerprints, APPLY_ENABLED=true,
and a complete append-only audit record. Scoped credentials come from the
environment at execution time and are never logged or persisted.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.recommendation import (
    ApprovalDecisionRecord,
    AuthorizedExecutionRecord,
    DecisionPackageRecord,
)
from app.db.models.workflow import Analysis
from app.shared.errors import ConflictError, ForbiddenError, NotFoundError
from app.shared.security.audit import record_audit
from app.shared.security.context import RequestContext
from app.shared.versioning import sha256_canonical


def _fingerprint(value: Any) -> str:
    """Hash a canonical JSON value with SHA-256.

    Purpose: Deterministic fingerprint helper used for plan and approval tamper detection.
    Use case: Approving an option binds the approval to the hash of the option's plan
              actions and unified diff.
    Tables: none (pure helper)
    """
    return hashlib.sha256(sha256_canonical(value).encode("utf-8")).hexdigest()


def approve_option(
    db: Session,
    *,
    analysis_id: str,
    option_id: str,
    plan_fingerprint: str | None,
    ctx: RequestContext,
    reason: str,
) -> ApprovalDecisionRecord:
    """Record a human approval decision for one validated remediation option.

    Purpose: Requires APPROVER/ADMIN-class role in the caller organization, loads the
             analysis and decision package, checks validation status and plan fingerprint,
             rejects duplicate decisions and inserts the immutable approval_decisions row
             with an audit entry.
    Use case: An approver approves the preferred ORG-NET-01 option in the console; later
              attempts to approve the same option return 409.
    Tables: analyses, approval_decisions, audit_logs, decision_packages
    """
    if ctx.role not in ("APPROVER", "ADMIN", "SECURITY_APPROVER", "ORG_ADMIN"):
        raise ForbiddenError("APPROVER or ADMIN role is required to approve a remediation")
    analysis = db.execute(
        select(Analysis).where(
            Analysis.id == analysis_id, Analysis.organization_id == ctx.organization_id
        )
    ).scalar_one_or_none()
    if analysis is None:
        raise NotFoundError("Analysis not found in organization")
    pkg_row = db.execute(
        select(DecisionPackageRecord).where(DecisionPackageRecord.analysis_id == analysis_id)
    ).scalar_one_or_none()
    if pkg_row is None:
        raise ConflictError("Decision package not yet produced")
    payload = pkg_row.payload
    if payload.get("organization_id") != ctx.organization_id:
        raise ConflictError("Decision package scope mismatch")
    options = payload.get("recommendation", {}).get("options", [])
    option = next((o for o in options if o.get("option_id") == option_id), None)
    if option is None:
        raise NotFoundError("Option not found in decision package")
    if payload.get("validation", {}).get("status") not in ("VALIDATED", "STATIC_ASSESSED"):
        raise ConflictError("Only validated/static-assessed options may be approved")
    static_only = settings.terraform_runner == "none"
    package_validation_status = payload.get("validation", {}).get("status")
    if option.get("validation_status") not in ("VALIDATED", "TERRAFORM_VALIDATED"):
        if not (static_only and package_validation_status == "STATIC_ASSESSED"):
            raise ConflictError("Option has not reached a validatable state")
    expected_fp = _fingerprint(
        {
            "analysis_id": analysis_id,
            "option_id": option_id,
            "plan_actions": payload.get("validation", {}).get("plan_actions", {}),
            "unified_diff": next(
                (
                    p.get("unified_diff")
                    for p in payload.get("patches", [])
                    if p.get("option_id") == option_id
                ),
                "",
            ),
        }
    )
    if plan_fingerprint and plan_fingerprint != expected_fp:
        raise ConflictError("Plan fingerprint does not match the validated decision package")
    existing = db.execute(
        select(ApprovalDecisionRecord).where(
            ApprovalDecisionRecord.analysis_id == analysis_id,
            ApprovalDecisionRecord.option_id == option_id,
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise ConflictError("An approval decision already exists for this option")
    decision = ApprovalDecisionRecord(
        organization_id=ctx.organization_id,
        analysis_id=analysis_id,
        option_id=option_id,
        decision="APPROVED",
        actor=ctx.actor,
        actor_role=ctx.role,
        reason=reason,
        plan_fingerprint=plan_fingerprint or expected_fp,
        decision_fingerprint=expected_fp,
    )
    db.add(decision)
    record_audit(
        db,
        action="option_approved",
        resource_type="approval_decision",
        resource_id=option_id,
        reason=reason,
        details={"analysis_id": analysis_id, "plan_fingerprint": decision.plan_fingerprint},
    )
    db.commit()
    return decision


def execute_authorized(
    db: Session,
    *,
    approval_id: str,
    mode: str,
    ctx: RequestContext,
    root_module: str | None = None,
) -> AuthorizedExecutionRecord:
    """Execute an explicitly approved action; supports APPLY (local CLI) and PR (no cloud changes).

    Purpose: Verifies role, approval existence, recomputed plan/decision fingerprint and
             APPLY_ENABLED, writes an authorized_executions row, then in PR mode writes a
             reviewable patch artifact without cloud changes or in APPLY/DEPLOY mode runs
             local terraform apply with environment credentials, updating status and
             emitting start/finish audit events.
    Use case: After approving rds.tf:46 the user chooses PR mode and receives a .patch
              handoff file; apply only runs when APPLY_ENABLED=true and
              TERRAFORM_RUNNER=local.
    Tables: analyses, approval_decisions, audit_logs, authorized_executions,
            decision_packages
    """
    if ctx.role not in ("APPROVER", "ADMIN", "SECURITY_APPROVER", "ORG_ADMIN"):
        raise ForbiddenError("APPROVER or ADMIN role is required to execute an approved change")
    if mode not in ("APPLY", "PR", "DEPLOY"):
        raise ConflictError("mode must be APPLY, PR or DEPLOY")
    if mode in ("APPLY", "DEPLOY") and not settings.apply_enabled:
        raise ConflictError("APPLY_ENABLED is false; autonomous or unapproved apply is forbidden")
    approval = db.execute(
        select(ApprovalDecisionRecord).where(
            ApprovalDecisionRecord.id == approval_id,
            ApprovalDecisionRecord.organization_id == ctx.organization_id,
        )
    ).scalar_one_or_none()
    if approval is None or approval.decision != "APPROVED":
        raise NotFoundError("Approved decision not found")
    analysis = db.execute(
        select(Analysis).where(
            Analysis.id == approval.analysis_id, Analysis.organization_id == ctx.organization_id
        )
    ).scalar_one_or_none()
    if analysis is None:
        raise NotFoundError("Analysis not found")
    pkg_row = db.execute(
        select(DecisionPackageRecord).where(DecisionPackageRecord.analysis_id == analysis.id)
    ).scalar_one_or_none()
    expected_fp = _fingerprint(
        {
            "analysis_id": analysis.id,
            "option_id": approval.option_id,
            "plan_actions": (pkg_row.payload if pkg_row else {})
            .get("validation", {})
            .get("plan_actions", {}),
            "unified_diff": next(
                (
                    p.get("unified_diff")
                    for p in (pkg_row.payload if pkg_row else {}).get("patches", [])
                    if p.get("option_id") == approval.option_id
                ),
                "",
            ),
        }
    )
    if approval.plan_fingerprint != expected_fp:
        raise ConflictError("Approval fingerprint no longer matches the immutable decision package")

    execution = AuthorizedExecutionRecord(
        organization_id=ctx.organization_id,
        analysis_id=analysis.id,
        approval_id=approval.id,
        option_id=approval.option_id,
        plan_fingerprint=approval.plan_fingerprint,
        mode=mode,
        status="RUNNING",
        actor=ctx.actor,
    )
    db.add(execution)
    db.flush()
    record_audit(
        db,
        action="authorized_execution_started",
        resource_type="authorized_execution",
        resource_id=execution.id,
        reason="human-approved execution",
        details={"mode": mode, "approval_id": approval.id, "analysis_id": analysis.id},
    )
    db.commit()

    result_ref: str | None = None
    error_message: str | None = None
    try:
        if mode == "PR":
            # Artifact-only handoff: generate the reviewable patch file, never merge or apply.
            patch = next(
                (
                    p.get("unified_diff")
                    for p in (pkg_row.payload if pkg_row else {}).get("patches", [])
                    if p.get("option_id") == approval.option_id
                ),
                "",
            )
            out_dir = os.path.join(settings.artifact_root, ctx.organization_id, analysis.id)
            os.makedirs(out_dir, exist_ok=True)
            result_ref = os.path.join(out_dir, f"{approval.option_id}.patch")
            with open(result_ref, "w", encoding="utf-8") as handle:
                handle.write(patch)
            execution.status = "SUCCEEDED"
        else:
            if settings.terraform_runner != "local":
                raise ConflictError("TERRAFORM_RUNNER=local is required for authorized apply")
            root = root_module or analysis.root_module
            if not root:
                raise ConflictError("root_module is required for authorized apply")
            # Short-lived scoped credentials are read from process env only, never persisted.
            env = {
                k: v
                for k, v in os.environ.items()
                if k.startswith(
                    (
                        "AWS_ACCESS_KEY_ID",
                        "AWS_SECRET_ACCESS_KEY",
                        "AWS_SESSION_TOKEN",
                        "AWS_REGION",
                        "AWS_PROFILE",
                    )
                )
            }
            completed = subprocess.run(  # noqa: S603 - explicit human-approved apply only
                ["terraform", "apply", "-auto-approve", "-input=false"],
                cwd=root,
                env={**os.environ, **env},
                capture_output=True,
                text=True,
                timeout=settings.terraform_timeout_seconds,
                check=False,
            )
            result_ref = completed.stdout[-4000:] or "ok"
            if completed.returncode != 0:
                error_message = completed.stderr[-2000:]
                execution.status = "FAILED"
            else:
                execution.status = "SUCCEEDED"
    except Exception as exc:  # noqa: BLE001 - execution status must be persisted
        execution.status = "FAILED"
        error_message = f"{type(exc).__name__}: {exc}"[:2048]
    execution.result_ref = result_ref[:512] if result_ref else None
    execution.error_message = error_message
    record_audit(
        db,
        action="authorized_execution_finished",
        resource_type="authorized_execution",
        resource_id=execution.id,
        reason="human-approved execution",
        details={"mode": mode, "status": execution.status},
    )
    db.commit()
    return execution
