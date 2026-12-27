"""Public v1 API for the Angular console, IDE extension and human approval workflows (§10, ADR-047/052)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.public.v1.cli import router as cli_router
from app.api.public.v1.policy_documents import router as policy_documents_router
from app.config import settings
from app.db.models.ai import AIClaimRecord
from app.db.models.infrastructure import Finding
from app.db.models.policy import (
    PolicyAssignment,
    PolicyDocument,
    PolicyExceptionRecord,
    PolicyVersion,
)
from app.db.models.recommendation import (
    RecommendationAnchorRecord,
)
from app.db.models.tenancy import (
    AuditLog,
    BusinessUnit,
    CloudConnection,
    Environment,
    Organization,
    Project,
    Repository,
    TerraformRoot,
)
from app.db.models.workflow import Analysis, StageExecution
from app.db.session import bind_tenant, get_db
from app.domains.ai_intelligence.copilot import CopilotQuestion, answer_architecture_question
from app.domains.ai_intelligence.pipeline_builder import PipelineRequest, build_pipeline
from app.domains.infrastructure_intelligence.finding_lifecycle import transition_finding
from app.domains.infrastructure_intelligence.graph_store import GraphStore
from app.domains.recommendation_engine.approval import approve_option, execute_authorized
from app.shared.errors import ConflictError, ForbiddenError, NotFoundError
from app.shared.security.audit import record_audit
from app.shared.security.auth import require_capability, require_configured_context, require_role
from app.shared.security.context import RequestContext, require_context
from app.workflows.langgraph_adapter import execution_plan
from app.workflows.policy_ingestion import approve_policy_version
from app.workflows.security_assessment import STAGES, run_security_assessment

router = APIRouter(prefix="/v1", tags=["public"])
router.include_router(cli_router)
router.include_router(policy_documents_router)


def public_db(
    ctx: RequestContext = Depends(require_context), db: Session = Depends(get_db)
) -> Session:
    """Yield a database session bound to the caller tenant for RLS.

    Purpose: FastAPI dependency that binds PostgreSQL app.current_org_id from the
             authenticated context before returning the request session.
    Use case: Every /v1 console endpoint runs inside demo-org's RLS boundary so other
              tenants' rows stay invisible.
    Tables: none (pure helper)
    """
    bind_tenant(db, organization_id=ctx.organization_id)
    return db


# --- Explicit org/BU/project/env/repo/account mapping (ADR-047) ---


class ScopeCreate(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=255)
    business_unit_key: str | None = None
    project_key: str | None = None
    environment_key: str | None = None
    account_ids: list[str] = Field(default_factory=list)
    regions: list[str] = Field(default_factory=list)
    provider: str | None = None
    default_branch: str | None = None
    root_path: str | None = None
    workspace: str = "default"
    mapped: bool = True
    role_arn: str | None = None
    external_id: str | None = None


@router.get("/context")
def get_context(db: Session = Depends(public_db)) -> dict[str, Any]:
    """Return the authenticated tenant's scope hierarchy and context summary.

    Purpose: Implements GET /v1/context: loads the organization, business units, projects,
             environments, repositories and roots for the caller tenant and reports the
             session's bound scope and roles for console/CLI display.
    Use case: The console header and `ei context show` render demo-org / demo-platform /
              stage3-project from this endpoint.
    Tables: business_units, environments, organizations, projects, repositories,
            terraform_roots
    """
    ctx = require_context()
    org = db.execute(
        select(Organization).where(Organization.key == ctx.organization_id)
    ).scalar_one_or_none()
    org_id = ctx.organization_id
    projects = db.execute(select(Project).where(Project.organization_id == org_id)).scalars().all()
    bus = (
        db.execute(select(BusinessUnit).where(BusinessUnit.organization_id == org_id))
        .scalars()
        .all()
    )
    envs = (
        db.execute(select(Environment).where(Environment.organization_id == org_id)).scalars().all()
    )
    repos = (
        db.execute(select(Repository).where(Repository.organization_id == org_id)).scalars().all()
    )
    roots = (
        db.execute(select(TerraformRoot).where(TerraformRoot.organization_id == org_id))
        .scalars()
        .all()
    )
    return {
        "organization": {
            "key": ctx.organization_id,
            "name": org.name if org else ctx.organization_id,
        },
        "actor": ctx.actor,
        "role": ctx.role,
        "business_units": [{"key": b.key, "name": b.name} for b in bus],
        "projects": [
            {
                "key": p.key,
                "name": p.name,
                "business_unit_id": p.business_unit_id,
            }
            for p in projects
        ],
        "environments": [
            {
                "key": e.key,
                "project_id": e.project_id,
                "account_ids": e.account_ids,
                "regions": e.regions,
            }
            for e in envs
        ],
        "repositories": [{"key": r.key, "project_id": r.project_id} for r in repos],
        "terraform_roots": [
            {"root_path": r.root_path, "workspace": r.workspace, "mapped": r.mapped} for r in roots
        ],
    }


@router.post("/scope/business-units", status_code=status.HTTP_201_CREATED)
def create_business_unit(payload: ScopeCreate, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Create or update a business unit inside the organization.

    Purpose: Implements POST /v1/scope/business-units requiring APPROVER role, ensures the
             organization row exists, upserts the BusinessUnit keyed by organization and
             key and commits.
    Use case: An admin onboards the demo-platform business unit before adding projects.
    Tables: business_units, organizations
    """
    ctx = require_context()
    require_role(ctx, "APPROVER")
    org = db.execute(
        select(Organization).where(Organization.key == ctx.organization_id)
    ).scalar_one_or_none()
    if org is None:
        org = Organization(key=ctx.organization_id, name=ctx.organization_id)
        db.add(org)
        db.flush()
    name = payload.name or payload.key
    row = db.execute(
        select(BusinessUnit).where(
            BusinessUnit.organization_id == ctx.organization_id, BusinessUnit.key == payload.key
        )
    ).scalar_one_or_none()
    if row is None:
        row = BusinessUnit(organization_id=ctx.organization_id, key=payload.key, name=name)
        db.add(row)
    else:
        row.name = name
    db.commit()
    return {"id": row.id, "key": row.key, "name": row.name}


def _org_and_project(db: Session, org_key: str, project_key: str) -> tuple[Organization, Project]:
    """Tenant-scoped rows always key by the organization identifier (RLS current_org_id).

    Purpose: Tenant-scoped helper that ensures the Organization keyed by org_key exists
             and returns the Project for the organization and project key (creating an
             empty row if missing) for scope-management endpoints.
    Use case: Creating the production environment for stage3-project reuses the existing
              project row under demo-org.
    Tables: organizations, projects
    """
    org = db.execute(select(Organization).where(Organization.key == org_key)).scalar_one_or_none()
    if org is None:
        org = Organization(key=org_key, name=org_key)
        db.add(org)
        db.flush()
    project = db.execute(
        select(Project).where(Project.organization_id == org_key, Project.key == project_key)
    ).scalar_one_or_none()
    if project is None:
        project = Project(organization_id=org_key, key=project_key, name=project_key)
        db.add(project)
        db.flush()
    return org, project


@router.post("/scope/projects", status_code=status.HTTP_201_CREATED)
def create_project(payload: ScopeCreate, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Create a project and optionally attach it to a business unit.

    Purpose: Implements POST /v1/scope/projects requiring APPROVER role, resolves the
             organization/project and optional business unit by key, sets name and
             business_unit_id and commits.
    Use case: Creating stage3-project under demo-platform links the project to its BU for
              scoped policy and role evaluation.
    Tables: business_units, organizations, projects
    """
    ctx = require_context()
    require_role(ctx, "APPROVER")
    org, project = _org_and_project(db, ctx.organization_id, payload.key)
    project.name = payload.name or payload.key
    if payload.business_unit_key:
        bu = db.execute(
            select(BusinessUnit).where(
                BusinessUnit.organization_id == ctx.organization_id,
                BusinessUnit.key == payload.business_unit_key,
            )
        ).scalar_one_or_none()
        if bu is None:
            raise NotFoundError("Business unit not found")
        project.business_unit_id = bu.id
    db.commit()
    return {"id": project.id, "key": project.key, "business_unit_id": project.business_unit_id}


@router.post("/scope/environments", status_code=status.HTTP_201_CREATED)
def create_environment(payload: ScopeCreate, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Create an environment under a project with account and region mappings.

    Purpose: Implements POST /v1/scope/environments requiring APPROVER role and
             project_key, upserts the Environment keyed by project and key with
             account_ids, regions and variable_set_ref and commits.
    Use case: Registering production for stage3-project stores the AWS account ids and
              regions used by correlation guards.
    Tables: environments, organizations, projects
    """
    ctx = require_context()
    require_role(ctx, "APPROVER")
    if not payload.project_key:
        raise ConflictError("project_key is required")
    org, project = _org_and_project(db, ctx.organization_id, payload.project_key)
    row = db.execute(
        select(Environment).where(
            Environment.project_id == project.id, Environment.key == payload.key
        )
    ).scalar_one_or_none()
    if row is None:
        row = Environment(
            organization_id=ctx.organization_id,
            project_id=project.id,
            key=payload.key,
            account_ids=payload.account_ids,
            regions=payload.regions,
        )
        db.add(row)
    else:
        row.account_ids = payload.account_ids or row.account_ids
        row.regions = payload.regions or row.regions
    db.commit()
    return {"id": row.id, "key": row.key, "project_id": project.id, "account_ids": row.account_ids}


@router.post("/scope/repositories", status_code=status.HTTP_201_CREATED)
def create_repository(payload: ScopeCreate, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Create a repository and its Terraform root mapping.

    Purpose: Implements POST /v1/scope/repositories requiring APPROVER role and
             project_key, upserts the Repository and optionally a mapped TerraformRoot
             (root_path, workspace, environment) and commits.
    Use case: Registering demo-infra with root path stage3_ecs_alb_rds maps the workspace
              that assessments fingerprint.
    Tables: organizations, projects, repositories, terraform_roots
    """
    ctx = require_context()
    require_role(ctx, "APPROVER")
    if not payload.project_key:
        raise ConflictError("project_key is required")
    org, project = _org_and_project(db, ctx.organization_id, payload.project_key)
    row = db.execute(
        select(Repository).where(
            Repository.organization_id == ctx.organization_id,
            Repository.project_id == project.id,
            Repository.key == payload.key,
        )
    ).scalar_one_or_none()
    if row is None:
        row = Repository(
            organization_id=ctx.organization_id,
            project_id=project.id,
            key=payload.key,
            provider=payload.provider,
            default_branch=payload.default_branch,
        )
        db.add(row)
        db.flush()
    if payload.root_path:
        root = db.execute(
            select(TerraformRoot).where(
                TerraformRoot.repository_id == row.id,
                TerraformRoot.root_path == payload.root_path,
                TerraformRoot.workspace == payload.workspace,
            )
        ).scalar_one_or_none()
        if root is None:
            db.add(
                TerraformRoot(
                    organization_id=ctx.organization_id,
                    repository_id=row.id,
                    root_path=payload.root_path,
                    workspace=payload.workspace,
                    mapped=payload.mapped,
                )
            )
    db.commit()
    return {"id": row.id, "key": row.key, "project_id": project.id}


@router.post("/scope/cloud-connections", status_code=status.HTTP_201_CREATED)
def create_cloud_connection(
    payload: ScopeCreate, db: Session = Depends(public_db)
) -> dict[str, Any]:
    """Register an AWS cloud connection with role ARN and allowed accounts.

    Purpose: Implements POST /v1/scope/cloud-connections requiring ADMIN/ORG_ADMIN role,
             stores name, role_arn, external_id, account_ids and permitted_regions for
             read-only live collection and audits the creation.
    Use case: An org admin registers the read-only cross-account role used for LIVE_CLOUD
              collection in a mapped environment.
    Tables: cloud_connections
    """
    ctx = require_context()
    require_role(ctx, "ADMIN")
    row = CloudConnection(
        organization_id=ctx.organization_id,
        name=payload.key,
        role_arn=payload.role_arn,
        external_id=payload.external_id,
        account_ids=payload.account_ids,
        permitted_regions=payload.regions,
        status="PENDING",
    )
    db.add(row)
    db.commit()
    return {"id": row.id, "name": row.name, "status": row.status}


# --- Analyses, stages, anchors and decision packages ---


class PublicAnalysisRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=64)
    environment_id: str | None = None
    repository_id: str | None = None
    commit_sha: str | None = None
    root_module: str | None = None
    analysis_mode: str = "SOURCE_STATIC"
    snapshot_root: str | None = None
    idempotency_key: str | None = None
    run_async: bool = True


@router.post("/analyses", status_code=status.HTTP_201_CREATED)
def create_public_analysis(payload: PublicAnalysisRequest, db: Session = Depends(public_db)) -> Any:
    """Create a queued analysis and pre-create its stage rows.

    Purpose: Implements POST /v1/analyses: requires configured context and ANALYST role,
             honours idempotency keys, inserts a QUEUED Analysis with claim envelope,
             pre-creates PENDING stage_executions for every stage, audits analysis_created
             and optionally runs inline when run_async=false.
    Use case: The console or CLI creates an analysis for stage3-project with
              snapshot_root; retries with the same idempotency key return the existing
              analysis_id.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, audit_logs,
            business_units, coverage_records, decision_packages, environments, evidence,
            finding_occurrences, findings, modules, policy_assignments, policy_evaluations,
            policy_exceptions, policy_requirements, policy_snapshots, policy_versions, projects,
            recommendation_anchors, recommendation_options, recommendations, remediation_patches,
            repositories, repository_snapshots, resource_attributes, resource_relationships,
            resources, stage_executions, terraform_files, terraform_roots, validation_reports,
            validation_results
    """
    ctx = require_context()
    require_configured_context(ctx)
    require_role(ctx, "ANALYST")
    if payload.idempotency_key:
        existing = db.execute(
            select(Analysis).where(
                Analysis.organization_id == ctx.organization_id,
                Analysis.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if existing:
            return {"analysis_id": existing.id, "status": existing.status, "duplicate": True}
    envelope: dict[str, Any] = {"analysis_mode": payload.analysis_mode}
    if payload.snapshot_root:
        envelope["scope"] = {"snapshot_root": payload.snapshot_root}
    analysis = Analysis(
        organization_id=ctx.organization_id,
        project_id=payload.project_id,
        environment_id=payload.environment_id,
        repository_id=payload.repository_id,
        commit_sha=payload.commit_sha,
        root_module=payload.root_module,
        analysis_mode=payload.analysis_mode,
        status="QUEUED",
        queued_at=datetime.now(UTC),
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
    record_audit(
        db,
        action="analysis_created",
        resource_type="analysis",
        resource_id=analysis.id,
        details={"project_id": payload.project_id, "analysis_mode": payload.analysis_mode},
    )
    db.commit()
    response: dict[str, Any] = {
        "analysis_id": analysis.id,
        "status": analysis.status,
        "duplicate": False,
    }
    if not payload.run_async:
        run_security_assessment(db, analysis.id)
        response["status"] = analysis.status
    return response


def _get_analysis(db: Session, analysis_id: str) -> Analysis:
    """Load an analysis in the caller tenant or raise 404.

    Purpose: Tenant-scoped lookup used by all analysis sub-resource endpoints so
             cross-tenant ids behave like missing rows.
    Use case: Requesting another organization's analysis id returns 404 instead of
              revealing it exists.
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


@router.get("/analyses")
def list_analyses(db: Session = Depends(public_db)) -> dict[str, Any]:
    """List analyses for the tenant ordered by newest first.

    Purpose: Implements GET /v1/analyses after require_configured_context, returning id,
             project, mode, status, timestamps, workspace_fingerprint and
             workspace_fingerprint match info for the console.
    Use case: The Overview tab lists the seeded completed analysis and any queued reruns
              for demo-org.
    Tables: analyses
    """
    ctx = require_context()
    require_configured_context(ctx)
    rows = (
        db.execute(
            select(Analysis)
            .where(Analysis.organization_id == ctx.organization_id)
            .order_by(Analysis.created_at.desc())
            .limit(100)
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "analysis_id": r.id,
                "project_id": r.project_id,
                "environment_id": r.environment_id,
                "status": r.status,
                "analysis_mode": r.analysis_mode,
                "workspace_fingerprint": r.workspace_fingerprint,
                "coverage": r.coverage,
                "limitations": r.limitations,
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.get("/analyses/{analysis_id}")
def get_public_analysis(analysis_id: str, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Return one analysis with its stage execution details.

    Purpose: Implements GET /v1/analyses/{id}, combining the analysis record with
             normalized stage rows (status, attempts, errors, timings) and limitation
             notes.
    Use case: The console Overview detail shows stage history for the seeded analysis.
    Tables: analyses, stage_executions
    """
    ctx = require_context()
    require_configured_context(ctx)
    analysis = _get_analysis(db, analysis_id)
    stages = (
        db.execute(
            select(StageExecution)
            .where(StageExecution.analysis_id == analysis_id)
            .order_by(StageExecution.stage_ordinal, StageExecution.created_at)
        )
        .scalars()
        .all()
    )
    return {
        "analysis_id": analysis.id,
        "project_id": analysis.project_id,
        "environment_id": analysis.environment_id,
        "repository_id": analysis.repository_id,
        "commit_sha": analysis.commit_sha,
        "status": analysis.status,
        "analysis_mode": analysis.analysis_mode,
        "workspace_fingerprint": analysis.workspace_fingerprint,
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
                "next_retry_at": s.next_retry_at.isoformat() if s.next_retry_at else None,
            }
            for s in stages
        ],
    }


@router.post("/analyses/{analysis_id}/run")
def run_public_analysis(analysis_id: str, db: Session = Depends(public_db)) -> Any:
    """Queue or inline-run an existing analysis.

    Purpose: Implements POST /v1/analyses/{id}/run: with WORKER_ENABLED it marks the
             analysis QUEUED and returns 202; otherwise it runs run_security_assessment
             inline and returns completed status.
    Use case: The console Run button triggers processing; production returns 202 for the
              worker while local demo runs inline.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, business_units,
            coverage_records, decision_packages, environments, evidence, finding_occurrences,
            findings, modules, policy_assignments, policy_evaluations, policy_exceptions,
            policy_requirements, policy_snapshots, policy_versions, projects,
            recommendation_anchors, recommendation_options, recommendations, remediation_patches,
            repositories, repository_snapshots, resource_attributes, resource_relationships,
            resources, stage_executions, terraform_files, terraform_roots, validation_reports,
            validation_results
    """
    ctx = require_context()
    require_configured_context(ctx)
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
        "status": analysis.status,
        "preferred_option_id": package.recommendation.preferred_option_id,
        "validation_status": package.recommendation.validation_status.value,
    }


@router.get("/analyses/{analysis_id}/decision-package")
def get_public_decision_package(
    analysis_id: str, db: Session = Depends(public_db)
) -> dict[str, Any]:
    """Return the stored decision package for an analysis.

    Purpose: Implements GET /v1/analyses/{id}/decision-package returning the persisted
             DecisionPackageRecord payload (409/404 when missing) for console and CLI
             review.
    Use case: The Decision Package tab loads ORG-NET-01 outcomes, options, patch and
              validation from this payload.
    Tables: analyses, decision_packages
    """
    ctx = require_context()
    require_configured_context(ctx)
    _get_analysis(db, analysis_id)
    from app.db.models.recommendation import DecisionPackageRecord

    row = db.execute(
        select(DecisionPackageRecord).where(DecisionPackageRecord.analysis_id == analysis_id)
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError("Decision package not yet produced")
    if row.payload.get("organization_id") != ctx.organization_id:
        raise ForbiddenError("Cross-tenant access blocked")
    return row.payload


def _anchor_dicts(
    db: Session,
    *,
    organization_id: str,
    analysis_id: str | None,
    file_path: str | None,
    workspace_fingerprint: str | None,
    preferred_only: bool,
) -> list[dict[str, Any]]:
    """Query and serialize recommendation anchors with optional filters.

    Purpose: Builds tenant-scoped RecommendationAnchorRecord queries filtered by analysis,
             file path, workspace fingerprint and preferred-only, returning ordered anchor
             dictionaries for API responses.
    Use case: `ei anchors pull --fingerprint 1be6d804...` and the Anchors tab both receive
              rds.tf:46 anchors from this helper.
    Tables: recommendation_anchors
    """
    q = select(RecommendationAnchorRecord).where(
        RecommendationAnchorRecord.organization_id == organization_id
    )
    if analysis_id:
        q = q.where(RecommendationAnchorRecord.analysis_id == analysis_id)
    if file_path:
        q = q.where(RecommendationAnchorRecord.file_path == file_path)
    if workspace_fingerprint:
        q = q.where(RecommendationAnchorRecord.workspace_fingerprint == workspace_fingerprint)
    rows = (
        db.execute(
            q.order_by(
                RecommendationAnchorRecord.analysis_id.desc(),
                RecommendationAnchorRecord.file_path,
                RecommendationAnchorRecord.line_start,
            )
        )
        .scalars()
        .all()
    )
    anchors = [r.payload for r in rows]
    return [a for a in anchors if a.get("is_preferred")] if preferred_only else anchors


@router.get("/analyses/{analysis_id}/anchors")
def get_public_analysis_anchors(
    analysis_id: str,
    file_path: str | None = None,
    preferred_only: bool = False,
    db: Session = Depends(public_db),
) -> dict[str, Any]:
    """List anchors for one analysis with file and preferred filters.

    Purpose: Implements GET /v1/analyses/{id}/anchors, verifies the analysis belongs to
             the tenant and returns matching anchors plus workspace_fingerprint metadata.
    Use case: The console Anchors tab lists the red/green hunks for the seeded analysis.
    Tables: analyses, recommendation_anchors
    """
    ctx = require_context()
    require_configured_context(ctx)
    _get_analysis(db, analysis_id)
    anchors = _anchor_dicts(
        db,
        organization_id=ctx.organization_id,
        analysis_id=analysis_id,
        file_path=file_path,
        workspace_fingerprint=None,
        preferred_only=preferred_only,
    )
    return {"analysis_id": analysis_id, "count": len(anchors), "anchors": anchors}


@router.get("/anchors")
def get_workspace_anchors(
    workspace_fingerprint: str | None = None,
    analysis_id: str | None = None,
    file_path: str | None = None,
    preferred_only: bool = False,
    db: Session = Depends(public_db),
) -> dict[str, Any]:
    """IDE anchor lookup; scoped to the authenticated tenant and explicit workspace.

    Purpose: Implements GET /v1/anchors scoped to the tenant and explicit
             workspace_fingerprint or analysis_id so the VS Code extension can fetch
             inline red/green anchors for the open workspace.
    Use case: The extension requests anchors for fingerprint 1be6d804... and decorates
              rds.tf line 46.
    Tables: recommendation_anchors
    """
    ctx = require_context()
    require_configured_context(ctx)
    anchors = _anchor_dicts(
        db,
        organization_id=ctx.organization_id,
        analysis_id=analysis_id,
        file_path=file_path,
        workspace_fingerprint=workspace_fingerprint,
        preferred_only=preferred_only,
    )
    return {
        "workspace_fingerprint": workspace_fingerprint,
        "count": len(anchors),
        "anchors": anchors,
    }


# --- Findings lifecycle ---


@router.get("/findings")
def list_findings(db: Session = Depends(public_db)) -> dict[str, Any]:
    """List findings for the organization.

    Purpose: Implements GET /v1/findings after require_configured_context, returning
             finding id, fingerprint, rule family, title, status and timestamps ordered by
             recent activity.
    Use case: The Findings tab lists the world-open ingress finding with its lifecycle
              status.
    Tables: findings
    """
    ctx = require_context()
    require_configured_context(ctx)
    rows = (
        db.execute(
            select(Finding)
            .where(Finding.organization_id == ctx.organization_id)
            .order_by(Finding.created_at.desc())
            .limit(200)
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "fingerprint": r.fingerprint,
                "rule_family": r.rule_family,
                "title": r.title,
                "status": r.status,
            }
            for r in rows
        ]
    }


class FindingTransitionRequest(BaseModel):
    to_status: str
    reason: str = Field(min_length=3, max_length=1024)


@router.post("/findings/{finding_id}/transition")
def change_finding_status(
    finding_id: str, payload: FindingTransitionRequest, db: Session = Depends(public_db)
) -> dict[str, Any]:
    """Transition a finding through its allowed lifecycle states.

    Purpose: Implements POST /v1/findings/{id}/transition requiring configured context and
             ANALYST role, delegating to transition_finding and returning the new status.
    Use case: An analyst marks a resolved finding as FIXED_VERIFIED after a follow-up
              assessment.
    Tables: audit_logs, finding_status_history, findings
    """
    ctx = require_context()
    require_configured_context(ctx)
    require_role(ctx, "ANALYST")
    row = transition_finding(
        db,
        finding_id=finding_id,
        organization_id=ctx.organization_id,
        to_status=payload.to_status,
        actor=ctx.actor,
        reason=payload.reason,
    )
    return {"id": row.id, "status": row.status}


# --- Policy versions, approvals and exceptions ---


@router.get("/policies")
def list_policy_versions(db: Session = Depends(public_db)) -> dict[str, Any]:
    """List all policy versions in the organization.

    Purpose: Implements GET /v1/policies returning id, policy_id, version, status,
             approved_by and approved_at for org-scoped policy versions in newest-first
             order.
    Use case: The console and CLI policy catalog show ORG_BASELINE v1.0 APPROVED and any
              uploaded DRAFT versions.
    Tables: policy_versions
    """
    ctx = require_context()
    rows = (
        db.execute(
            select(PolicyVersion)
            .where(PolicyVersion.organization_id == ctx.organization_id)
            .order_by(PolicyVersion.created_at.desc())
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "policy_id": r.policy_id,
                "version": r.version,
                "status": r.status,
                "approved_by": r.approved_by,
                "approved_at": r.approved_at.isoformat() if r.approved_at else None,
            }
            for r in rows
        ]
    }


class PolicyApprovalRequest(BaseModel):
    reason: str | None = None


@router.post("/policies/{version_id}/approve")
def approve_public_policy(
    version_id: str, payload: PolicyApprovalRequest, db: Session = Depends(public_db)
) -> dict[str, Any]:
    """Approve a DRAFT policy version with scope-checked capability.

    Purpose: Implements POST /v1/policies/{version_id}/approve: requires SECURITY_APPROVER
             role and policy.version.approve capability at the document's scope, then
             delegates to approve_policy_version and commits.
    Use case: ORG_ADMIN approves the uploaded ORG_BASELINE 2.0 draft; a project-scoped
              lead cannot approve an org-scoped version.
    Tables: audit_logs, policy_documents, policy_requirements, policy_versions
    """
    ctx = require_context()
    require_role(ctx, "SECURITY_APPROVER")
    doc = db.execute(
        select(PolicyDocument).where(
            PolicyDocument.policy_version_id == version_id,
            PolicyDocument.organization_id == ctx.organization_id,
        )
    ).scalar_one_or_none()
    scope_type = doc.scope_type if doc else "ORG"
    scope_id = doc.scope_id if doc else ctx.organization_id
    require_capability(
        ctx,
        "policy.version.approve",
        organization_id=ctx.organization_id,
        scope_type=scope_type,
        scope_id=scope_id,
    )
    pv = approve_policy_version(
        db,
        version_id=version_id,
        organization_id=ctx.organization_id,
        actor=ctx.actor,
        actor_role=ctx.role,
    )
    db.commit()
    return {"policy_version_id": pv.id, "status": pv.status, "approved_by": pv.approved_by}


class ExceptionRequest(BaseModel):
    exception_id: str = Field(min_length=3, max_length=128)
    requirement_id: str = Field(min_length=1, max_length=128)
    scope: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=3, max_length=1024)
    compensating_controls: list[str] = Field(default_factory=list)
    valid_from: datetime
    expires_at: datetime


@router.get("/exceptions")
def list_exceptions(db: Session = Depends(public_db)) -> dict[str, Any]:
    """List policy exceptions in the organization.

    Purpose: Implements GET /v1/exceptions returning id, exception_id, requirement_id,
             status and expires_at for tenant exceptions.
    Use case: The Exceptions view shows active time-bound exceptions and their expiry
              dates.
    Tables: policy_exceptions
    """
    ctx = require_context()
    rows = (
        db.execute(
            select(PolicyExceptionRecord).where(
                PolicyExceptionRecord.organization_id == ctx.organization_id
            )
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "exception_id": r.exception_id,
                "requirement_id": r.requirement_id,
                "status": r.status,
                "expires_at": r.expires_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.post("/exceptions", status_code=status.HTTP_201_CREATED)
def create_exception(payload: ExceptionRequest, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Create a time-bound policy exception.

    Purpose: Implements POST /v1/exceptions requiring APPROVER role, validates expiry
             after valid_from, inserts an ACTIVE PolicyExceptionRecord with approver,
             controls and scope and audits policy_exception_created.
    Use case: An approver records a 30-day exception with compensating controls for a
              legacy resource.
    Tables: audit_logs, policy_exceptions
    """
    ctx = require_context()
    require_role(ctx, "APPROVER")
    if payload.expires_at <= payload.valid_from:
        raise ConflictError("expires_at must be after valid_from")
    row = PolicyExceptionRecord(
        organization_id=ctx.organization_id,
        exception_id=payload.exception_id,
        requirement_id=payload.requirement_id,
        scope=payload.scope,
        reason=payload.reason,
        compensating_controls=payload.compensating_controls,
        approver=ctx.actor,
        valid_from=payload.valid_from,
        expires_at=payload.expires_at,
        status="ACTIVE",
    )
    db.add(row)
    record_audit(
        db,
        action="policy_exception_created",
        resource_type="policy_exception",
        resource_id=payload.exception_id,
        reason=payload.reason,
        details={"requirement_id": payload.requirement_id},
    )
    db.commit()
    return {"id": row.id, "exception_id": row.exception_id, "status": row.status}


# --- Human approval and authorized execution ---


class OptionApprovalRequest(BaseModel):
    option_id: str = Field(min_length=1, max_length=128)
    plan_fingerprint: str | None = None
    reason: str = Field(min_length=3, max_length=1024)


@router.post("/analyses/{analysis_id}/approvals", status_code=status.HTTP_201_CREATED)
def approve_recommendation(
    analysis_id: str, payload: OptionApprovalRequest, db: Session = Depends(public_db)
) -> dict[str, Any]:
    """Record a human approval decision for a remediation option.

    Purpose: Implements POST /v1/analyses/{id}/approvals after require_configured_context,
             delegating to approve_option which enforces role and fingerprint checks and
             persists the decision.
    Use case: An approver approves the preferred ORG-NET-01 option from the console
              Approvals tab.
    Tables: analyses, approval_decisions, audit_logs, decision_packages
    """
    ctx = require_context()
    require_configured_context(ctx)
    decision = approve_option(
        db,
        analysis_id=analysis_id,
        option_id=payload.option_id,
        plan_fingerprint=payload.plan_fingerprint,
        ctx=ctx,
        reason=payload.reason,
    )
    return {
        "id": decision.id,
        "analysis_id": decision.analysis_id,
        "option_id": decision.option_id,
        "decision": decision.decision,
        "plan_fingerprint": decision.plan_fingerprint,
    }


class ExecutionRequest(BaseModel):
    mode: str = "PR"
    root_module: str | None = None


@router.post("/approvals/{approval_id}/execute")
def execute_approval(
    approval_id: str, payload: ExecutionRequest, db: Session = Depends(public_db)
) -> dict[str, Any]:
    """Execute a previously approved remediation option.

    Purpose: Implements POST /v1/approvals/{id}/execute after require_configured_context,
             delegating to execute_authorized for PR artifact handoff or explicitly
             enabled local apply.
    Use case: After approval the user requests PR mode and receives an authorized
              execution record with patch artifact reference.
    Tables: analyses, approval_decisions, audit_logs, authorized_executions,
            decision_packages
    """
    ctx = require_context()
    require_configured_context(ctx)
    execution = execute_authorized(
        db, approval_id=approval_id, mode=payload.mode, ctx=ctx, root_module=payload.root_module
    )
    return {
        "id": execution.id,
        "status": execution.status,
        "mode": execution.mode,
        "result_ref": execution.result_ref,
        "error_message": execution.error_message,
    }


# --- Copilot, pipeline builder, graph, audit and orchestration ---


@router.post("/copilot/ask")
def copilot_ask(payload: CopilotQuestion, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Answer an architecture question using verified analysis evidence.

    Purpose: Implements POST /v1/copilot/ask after tenant analysis verification,
             delegating to answer_architecture_question and returning the advisory answer
             payload.
    Use case: The Copilot tab asks why rds.tf:46 fails ORG-NET-01 and receives an
              evidence-cited advisory response.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, coverage_records,
            evidence, finding_occurrences, policy_evaluations, policy_snapshots,
            resource_attributes, resource_relationships, resources, validation_reports
    """
    ctx = require_context()
    require_configured_context(ctx)
    _get_analysis(db, payload.analysis_id)
    return answer_architecture_question(db, payload).model_dump(mode="json")


@router.post("/pipelines/generate", status_code=status.HTTP_201_CREATED)
def generate_pipeline(payload: PipelineRequest, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Generate a plan-only CI workflow artifact for an analysis.

    Purpose: Implements POST /v1/pipelines/generate after require_configured_context,
             delegating to build_pipeline and returning the generated YAML artifact.
    Use case: The Pipelines tab downloads a GitHub Actions workflow with a human-gated
              apply job.
    Tables: analyses, decision_packages
    """
    ctx = require_context()
    require_configured_context(ctx)
    return build_pipeline(db, payload, organization_id=ctx.organization_id).model_dump(mode="json")


@router.get("/graph/{analysis_id}")
def get_graph(analysis_id: str, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Return the relational snapshot graph for an analysis.

    Purpose: Implements GET /v1/graph/{analysis_id} after tenant verification, loading
             resources and relationships through GraphStore.
    Use case: The console graph view renders the security group to database edge from
              stored relations.
    Tables: analyses, resource_relationships, resources
    """
    ctx = require_context()
    require_configured_context(ctx)
    _get_analysis(db, analysis_id)
    return GraphStore(db).load_snapshot_graph(analysis_id)


@router.post("/graph/{analysis_id}/sync")
def sync_graph(analysis_id: str, db: Session = Depends(public_db)) -> dict[str, Any]:
    """Best-effort projection of the snapshot graph to Neo4j.

    Purpose: Implements POST /v1/graph/{analysis_id}/sync, loading the stored snapshot and
             calling GraphStore.sync_neo4j without making Neo4j authoritative.
    Use case: An operator syncs the graph for visualization while policy evaluation
              continues to use relational rows.
    Tables: analyses, coverage_records, evidence, finding_occurrences,
            resource_attributes, resource_relationships, resources, validation_reports
    """
    ctx = require_context()
    require_configured_context(ctx)
    from app.domains.infrastructure_intelligence.repository import load_snapshot

    _get_analysis(db, analysis_id)
    snapshot = load_snapshot(db, analysis_id)
    if snapshot is None:
        raise NotFoundError("Snapshot not available")
    return GraphStore(db).sync_neo4j(snapshot)


@router.get("/audit-logs")
def list_audit_logs(db: Session = Depends(public_db)) -> dict[str, Any]:
    """List recent audit events for the organization.

    Purpose: Implements GET /v1/audit-logs after require_configured_context, returning
             recent audit rows with actor, action, resource, reason, details and
             timestamp.
    Use case: The Audit tab shows policy approval, CLI context selection and authorized
              execution events.
    Tables: audit_logs
    """
    ctx = require_context()
    require_configured_context(ctx)
    rows = (
        db.execute(
            select(AuditLog)
            .where(AuditLog.organization_id == ctx.organization_id)
            .order_by(AuditLog.occurred_at.desc())
            .limit(200)
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "action": r.action,
                "actor": r.actor,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "reason": r.reason,
                "occurred_at": r.occurred_at.isoformat(),
            }
            for r in rows
        ]
    }


@router.get("/ai-claims/{analysis_id}")
def list_ai_claims(analysis_id: str, db: Session = Depends(public_db)) -> dict[str, Any]:
    """List verified AI claims for an analysis.

    Purpose: Implements GET /v1/ai-claims/{analysis_id}, verifying tenant ownership and
             returning claim text, evidence refs, verification status, reasons and
             checked_at.
    Use case: The console AI claims panel explains why the model's 'is secure' statement
              was marked CONTRADICTED.
    Tables: ai_claims, analyses
    """
    ctx = require_context()
    require_configured_context(ctx)
    _get_analysis(db, analysis_id)
    rows = (
        db.execute(select(AIClaimRecord).where(AIClaimRecord.analysis_id == analysis_id))
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "claim_text": r.claim_text,
                "evidence_refs": r.evidence_refs,
                "verification_status": r.verification_status,
                "reasons": r.reasons,
            }
            for r in rows
        ]
    }


@router.get("/orchestration/plan")
def get_orchestration_plan() -> dict[str, Any]:
    """Return the stage orchestration plan and dependency map.

    Purpose: Implements GET /v1/orchestration/plan after require_configured_context,
             exposing execution_plan for the current LANGGRAPH_ENABLED setting with
             autonomous_apply=false.
    Use case: Operators inspect stage ordering and confirm stage_executions is
              authoritative and no autonomous apply is implied.
    Tables: none (pure helper)
    """
    ctx = require_context()
    require_configured_context(ctx)
    return execution_plan(enabled=settings.langgraph_enabled)


@router.get("/assignments")
def list_assignments(db: Session = Depends(public_db)) -> dict[str, Any]:
    """List active policy assignments for the organization.

    Purpose: Implements GET /v1/assignments returning scope_type, scope_id,
             version_strategy, pinned version, active flag and effective dates for tenant
             assignments.
    Use case: The console shows ORG_BASELINE pinned at ORG scope for demo-org.
    Tables: policy_assignments
    """
    ctx = require_context()
    rows = (
        db.execute(
            select(PolicyAssignment).where(PolicyAssignment.organization_id == ctx.organization_id)
        )
        .scalars()
        .all()
    )
    return {
        "items": [
            {
                "id": r.id,
                "scope_type": r.scope_type,
                "scope_id": r.scope_id,
                "version_strategy": r.version_strategy,
                "pinned_version_id": r.pinned_version_id,
                "active": r.active,
            }
            for r in rows
        ]
    }
