"""Internal v1 endpoints for orchestration, approvals and decision packages (§20.7)."""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.recommendation import DecisionPackageRecord, RecommendationAnchorRecord
from app.db.models.workflow import Analysis, StageExecution
from app.db.session import bind_tenant, get_db
from app.shared.errors import NotFoundError, UnauthorizedError
from app.shared.security.context import RequestContext, require_context
from app.workers.runner import cancel_analysis
from app.workflows.policy_ingestion import approve_policy_version
from app.workflows.security_assessment import STAGES, run_security_assessment

router = APIRouter(prefix="/internal/v1", tags=["internal"])


def internal_context(
    x_organization_id: str | None = Header(None, alias="X-Organization-Id"),
    x_actor: str = Header("system", alias="X-Actor"),
    x_role: str = Header("ANALYST", alias="X-Role"),
) -> RequestContext:
    """Build the internal request context from trusted headers.

    Purpose: Constructs a RequestContext from the X-Organization-Id, X-Actor and X-Role
             headers so internal orchestration calls are tenant-scoped and attributable.
    Use case: Worker or orchestrator calls POST /internal/v1/analyses/{id}/run with
              X-Organization-Id: demo-org, X-Actor: worker-1, X-Role: ANALYST.
    Tables: none (pure helper)
    """
    if not x_organization_id or not x_organization_id.strip():
        raise UnauthorizedError("X-Organization-Id is required")
    return RequestContext(organization_id=x_organization_id.strip(), actor=x_actor, role=x_role)


def scoped_db(
    ctx: RequestContext = Depends(internal_context), db: Session = Depends(get_db)
) -> Generator[Session, None, None]:
    """Yield a database session with PostgreSQL RLS bound to the caller tenant.

    Purpose: FastAPI dependency that opens a session and binds app.current_org_id for
             PostgreSQL row-level security before the endpoint runs.
    Use case: Every /internal/v1 request under demo-org gets a session that can only
              read/write demo-org rows until the response completes.
    Tables: none (pure helper)
    """
    # RequestContext is bound in the HTTP middleware (same async context for all
    # threadpool hops); bind RLS on this session for the duration of the request.
    bind_tenant(db, organization_id=ctx.organization_id)
    yield db


class CreateAnalysisRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)
    environment_id: str | None = None
    repository_id: str | None = None
    commit_sha: str | None = None
    root_module: str | None = None
    analysis_mode: str = "SOURCE_STATIC"
    snapshot_root: str | None = None
    idempotency_key: str | None = None
    claim_envelope: dict[str, Any] = Field(default_factory=dict)


@router.post("/analyses", status_code=status.HTTP_201_CREATED)
def create_analysis(
    payload: CreateAnalysisRequest, db: Session = Depends(scoped_db)
) -> dict[str, Any]:
    """Create a queued analysis with all stage-execution rows.

    Purpose: Implements POST /internal/v1/analyses: honours idempotency keys, inserts a
             QUEUED Analysis with claim envelope, and pre-creates PENDING StageExecution
             rows for every assessment stage.
    Use case: Orchestrator enqueues a SOURCE_STATIC assessment for stage3-project with
              snapshot_root; duplicate retries return the existing analysis_id.
    Tables: analyses, stage_executions
    """
    ctx = require_context()
    if payload.idempotency_key:
        existing = db.execute(
            select(Analysis).where(
                Analysis.organization_id == ctx.organization_id,
                Analysis.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return {"analysis_id": existing.id, "status": existing.status, "duplicate": True}
    envelope = {**payload.claim_envelope, "analysis_mode": payload.analysis_mode}
    if payload.snapshot_root is not None:
        envelope["scope"] = {**envelope.get("scope", {}), "snapshot_root": payload.snapshot_root}
    analysis = Analysis(
        organization_id=ctx.organization_id,
        project_id=payload.project_id,
        environment_id=payload.environment_id,
        repository_id=payload.repository_id,
        commit_sha=payload.commit_sha,
        root_module=payload.root_module,
        analysis_mode=payload.analysis_mode,
        status="QUEUED",
        idempotency_key=payload.idempotency_key,
        claim_envelope=envelope,
        created_by=ctx.actor,
    )
    db.add(analysis)
    db.flush()
    for ordinal, stage_name in enumerate(STAGES):
        db.add(
            StageExecution(
                organization_id=ctx.organization_id,
                analysis_id=analysis.id,
                stage_name=stage_name,
                status="PENDING",
                stage_ordinal=ordinal,
            )
        )
    db.commit()
    return {"analysis_id": analysis.id, "status": analysis.status, "duplicate": False}


def _get_analysis(db: Session, analysis_id: str) -> Analysis:
    """Load an analysis in the caller tenant or raise NotFoundError.

    Purpose: Tenant-scoped lookup helper shared by internal analysis endpoints so
             cross-tenant IDs are indistinguishable from missing rows.
    Use case: GET /internal/v1/analyses/{id} for another org's analysis returns 404
              instead of leaking existence.
    Tables: analyses
    """
    ctx = require_context()
    row = db.execute(
        select(Analysis).where(
            Analysis.id == analysis_id, Analysis.organization_id == ctx.organization_id
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Analysis not found in organization")
    return row


@router.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: str, db: Session = Depends(scoped_db)) -> dict[str, Any]:
    """Return analysis status, coverage, versions and stage history.

    Purpose: Implements GET /internal/v1/analyses/{id}, exposing durable stage progress
             and error classification for orchestration and console inspection.
    Use case: Operator polls an analysis after a worker retry to see which stage failed
              and why.
    Tables: analyses, stage_executions
    """
    analysis = _get_analysis(db, analysis_id)
    stages = (
        db.execute(
            select(StageExecution)
            .where(StageExecution.analysis_id == analysis_id)
            .order_by(StageExecution.created_at)
        )
        .scalars()
        .all()
    )
    return {
        "analysis_id": analysis.id,
        "status": analysis.status,
        "analysis_mode": analysis.analysis_mode,
        "coverage": analysis.coverage,
        "limitations": analysis.limitations,
        "versions": analysis.versions,
        "stages": [
            {
                "name": s.stage_name,
                "status": s.status,
                "attempts": s.attempt_count,
                "error_classification": s.error_classification,
                "error_message": s.error_message,
            }
            for s in stages
        ],
    }


@router.post("/analyses/{analysis_id}/run")
def run_analysis(analysis_id: str, db: Session = Depends(scoped_db)) -> Any:
    """Run an analysis via the durable worker or inline assessment.

    Purpose: Implements POST /internal/v1/analyses/{id}/run: when WORKER_ENABLED is true
             it marks the analysis QUEUED and returns 202 for the worker, otherwise it
             runs the security assessment synchronously and returns the preferred option.
    Use case: Local demo without a worker calls run and receives the completed
              recommendation inline; production enqueues it for the worker pool.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, business_units,
            coverage_records, decision_packages, environments, evidence, finding_occurrences,
            findings, modules, policy_assignments, policy_evaluations, policy_exceptions,
            policy_requirements, policy_snapshots, policy_versions, projects,
            recommendation_anchors, recommendation_options, recommendations, remediation_patches,
            repositories, repository_snapshots, resource_attributes, resource_relationships,
            resources, stage_executions, terraform_files, terraform_roots, validation_reports,
            validation_results
    """
    analysis = _get_analysis(db, analysis_id)
    if settings.worker_enabled:
        analysis.status = "QUEUED"
        analysis.queued_at = datetime.now(UTC)
        db.commit()
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={"analysis_id": analysis_id, "status": "QUEUED", "execution": "worker"},
        )
    package = run_security_assessment(db, analysis_id)
    return {
        "analysis_id": analysis_id,
        "status": "COMPLETED",
        "preferred_option_id": package.recommendation.preferred_option_id,
        "validation_status": package.recommendation.validation_status.value,
    }


@router.post("/analyses/{analysis_id}/cancel")
def cancel(analysis_id: str, db: Session = Depends(scoped_db)) -> dict[str, Any]:
    """Cancel an analysis through the worker state machine.

    Purpose: Implements POST /internal/v1/analyses/{id}/cancel by delegating to
             cancel_analysis so pending stages stop while immutable artifacts remain
             auditable.
    Use case: Analyst cancels a long-running SOURCE_STATIC assessment for stage3-project
              after the code snapshot changed.
    Tables: analyses, stage_executions
    """
    ctx = require_context()
    _get_analysis(db, analysis_id)
    cancelled = cancel_analysis(db, analysis_id, actor=ctx.actor)
    return {"analysis_id": cancelled.id, "status": cancelled.status}


@router.get("/analyses/{analysis_id}/decision-package")
def get_decision_package(analysis_id: str, db: Session = Depends(scoped_db)) -> dict[str, Any]:
    """Return the immutable decision package payload for an analysis.

    Purpose: Implements GET /internal/v1/analyses/{id}/decision-package and enforces an
             extra organization_id check so no cross-tenant package payload can leak.
    Use case: Console Decision Package tab loads the package for the seeded analysis to
              show policy outcomes, options and patches.
    Tables: analyses, decision_packages
    """
    ctx = require_context()
    _get_analysis(db, analysis_id)
    row = db.execute(
        select(DecisionPackageRecord).where(DecisionPackageRecord.analysis_id == analysis_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Decision package not yet produced")
    if row.payload.get("organization_id") != ctx.organization_id:
        raise UnauthorizedError("Cross-tenant access blocked")
    return row.payload


@router.get("/analyses/{analysis_id}/anchors")
def get_analysis_anchors(
    analysis_id: str,
    file_path: str | None = None,
    preferred_only: bool = False,
    db: Session = Depends(scoped_db),
) -> dict[str, Any]:
    """List recommendation anchors for an analysis with optional file and preferred-only filters.

    Purpose: Implements GET /internal/v1/analyses/{id}/anchors, returning persisted anchor
             payloads ordered by file and line for IDE/console review.
    Use case: Clients fetch anchors for rds.tf with preferred_only=true to render the
              ORG-NET-01 hunk.
    Tables: analyses, recommendation_anchors
    """
    ctx = require_context()
    _get_analysis(db, analysis_id)
    q = select(RecommendationAnchorRecord).where(
        RecommendationAnchorRecord.analysis_id == analysis_id,
        RecommendationAnchorRecord.organization_id == ctx.organization_id,
    )
    if file_path:
        q = q.where(RecommendationAnchorRecord.file_path == file_path)
    rows = (
        db.execute(
            q.order_by(RecommendationAnchorRecord.file_path, RecommendationAnchorRecord.line_start)
        )
        .scalars()
        .all()
    )
    anchors = [r.payload for r in rows]
    if preferred_only:
        anchors = [a for a in anchors if a.get("is_preferred")]
    return {"analysis_id": analysis_id, "count": len(anchors), "anchors": anchors}


class ApprovePolicyRequest(BaseModel):
    approver: str | None = None


@router.post("/policies/{version_id}/approve")
def approve_policy(
    version_id: str,
    payload: ApprovePolicyRequest,
    ctx: RequestContext = Depends(internal_context),
    db: Session = Depends(scoped_db),
) -> dict[str, Any]:
    """Approve an immutable policy version after a human security review.

    Purpose: Implements POST /internal/v1/policies/{version_id}/approve, restricting
             approval to approver-capable roles and delegating to the DRAFT -> APPROVED
             workflow.
    Use case: ORG_ADMIN approves ORG-BASELINE v2.0 after its requirements were published
              from the uploaded PDF.
    Tables: audit_logs, policy_requirements, policy_versions
    """
    if ctx.role not in ("APPROVER", "ADMIN", "SECURITY_APPROVER", "ORG_ADMIN"):
        raise UnauthorizedError("Approver role required")
    pv = approve_policy_version(
        db,
        version_id=version_id,
        organization_id=ctx.organization_id,
        actor=payload.approver or ctx.actor,
        actor_role=ctx.role,
    )
    db.commit()
    return {"policy_version_id": pv.id, "status": pv.status, "approved_by": pv.approved_by}
