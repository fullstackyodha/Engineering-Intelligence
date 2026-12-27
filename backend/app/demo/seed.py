"""Deterministic local demo seed: org hierarchy, Stage 3 policies and one completed assessment.

Usage: python -m app.demo.seed
Idempotent: re-running reuses existing hierarchy/policies and creates a fresh analysis.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from sqlalchemy import select

from app.db.models.tenancy import (
    BusinessUnit,
    Environment,
    Organization,
    OrganizationDomain,
    Project,
    Repository,
    TerraformRoot,
)
from app.db.models.workflow import Analysis, StageExecution
from app.db.session import SessionLocal, bind_tenant
from app.shared.evidence.workspace import resolve_scope_mapping
from app.shared.security.context import RequestContext, reset_context, set_context
from app.workflows.policy_ingestion import load_policy_fixture
from app.workflows.security_assessment import STAGES, run_security_assessment

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

ORG_KEY = "demo-org"
BU_KEY = "demo-platform"
PROJECT_KEY = "stage3-project"
ENV_KEY = "production"
REPO_KEY = "demo-infra"
ROOT_PATH = "stage3_ecs_alb_rds"


def seed() -> dict[str, str]:
    """Idempotently seed the demo organization, policies and a completed assessment.

    Purpose: Creates the demo-org -> demo-platform -> stage3-project -> production ->
             demo-infra hierarchy, verified godigitaltc.com domain, ORG-BASELINE and
             PROJECT-ADDON policies, then runs one SOURCE_STATIC assessment for the Stage
             3 fixtures.
    Use case: docker compose --profile demo runs this seed so the console and CLI have an
              analysis with workspace fingerprint 1be6d804... and anchor ORG-NET-01 on
              rds.tf:46.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, business_units,
            coverage_records, decision_packages, environments, evidence, finding_occurrences,
            findings, modules, organization_domains, organizations, policies, policy_assignments,
            policy_evaluations, policy_exceptions, policy_requirements, policy_snapshots,
            policy_versions, projects, recommendation_anchors, recommendation_options,
            recommendations, remediation_patches, repositories, repository_snapshots,
            resource_attributes, resource_relationships, resources, stage_executions,
            terraform_files, terraform_roots, validation_reports, validation_results
    """
    db = SessionLocal()
    token = set_context(RequestContext(ORG_KEY, PROJECT_KEY, actor="demo-seed", role="ADMIN"))
    try:
        bind_tenant(db, organization_id=ORG_KEY)
        org = db.execute(
            select(Organization).where(Organization.key == ORG_KEY)
        ).scalar_one_or_none()
        if org is None:
            org = Organization(key=ORG_KEY, name="Demo Organization")
            db.add(org)
            db.flush()
        # Enterprise CLI bootstrap mapping (verified domain -> org). Safe discovery only.
        domain = db.execute(
            select(OrganizationDomain).where(OrganizationDomain.domain == "godigitaltc.com")
        ).scalar_one_or_none()
        if domain is None:
            db.add(
                OrganizationDomain(
                    organization_id=org.id,
                    domain="godigitaltc.com",
                    is_verified=True,
                    verification_method="ADMIN_SEED",
                    created_by="demo-seed",
                )
            )
            db.flush()
        bu = db.execute(
            select(BusinessUnit).where(
                BusinessUnit.organization_id == ORG_KEY, BusinessUnit.key == BU_KEY
            )
        ).scalar_one_or_none()
        if bu is None:
            bu = BusinessUnit(organization_id=ORG_KEY, key=BU_KEY, name="Platform Engineering")
            db.add(bu)
            db.flush()
        project = db.execute(
            select(Project).where(Project.organization_id == ORG_KEY, Project.key == PROJECT_KEY)
        ).scalar_one_or_none()
        if project is None:
            project = Project(
                organization_id=ORG_KEY,
                key=PROJECT_KEY,
                name="Stage 3 ECS/ALB/RDS",
                business_unit_id=bu.id,
            )
            db.add(project)
            db.flush()
        env = db.execute(
            select(Environment).where(
                Environment.project_id == project.id, Environment.key == ENV_KEY
            )
        ).scalar_one_or_none()
        if env is None:
            env = Environment(
                organization_id=ORG_KEY,
                project_id=project.id,
                key=ENV_KEY,
                account_ids=["111122223333"],
                regions=["us-east-1"],
            )
            db.add(env)
            db.flush()
        repo = db.execute(
            select(Repository).where(
                Repository.organization_id == ORG_KEY,
                Repository.project_id == project.id,
                Repository.key == REPO_KEY,
            )
        ).scalar_one_or_none()
        if repo is None:
            repo = Repository(
                organization_id=ORG_KEY, project_id=project.id, key=REPO_KEY, provider="local"
            )
            db.add(repo)
            db.flush()
        root = db.execute(
            select(TerraformRoot).where(
                TerraformRoot.repository_id == repo.id, TerraformRoot.root_path == ROOT_PATH
            )
        ).scalar_one_or_none()
        if root is None:
            db.add(
                TerraformRoot(
                    organization_id=ORG_KEY,
                    repository_id=repo.id,
                    root_path=ROOT_PATH,
                    workspace="default",
                    environment_id=env.id,
                    mapped=True,
                )
            )
        stage3 = Path(os.getenv("FIXTURES_ROOT", "/fixtures")) / ROOT_PATH
        if not stage3.is_dir():
            db.commit()
            logger.warning("Fixtures not found at %s; hierarchy seeded without analysis", stage3)
            return {"analysis_id": "", "workspace_fingerprint": ""}
        load_policy_fixture(
            db,
            organization_id=ORG_KEY,
            key="ORG-BASELINE",
            name="Org Baseline",
            version="v1.0",
            requirements_path=stage3 / "policies" / "org_baseline.json",
            scope_type="ORG",
        )
        load_policy_fixture(
            db,
            organization_id=ORG_KEY,
            key="PROJECT-ADDON",
            name="Project Addon",
            version="v1.0",
            requirements_path=stage3 / "policies" / "project_addon.json",
            scope_type="PROJECT",
            scope_id=PROJECT_KEY,
        )
        db.commit()
        analysis = Analysis(
            organization_id=ORG_KEY,
            project_id=PROJECT_KEY,
            environment_id=ENV_KEY,
            repository_id=REPO_KEY,
            analysis_mode="SOURCE_STATIC",
            status="QUEUED",
            created_by="demo-seed",
            claim_envelope={
                "scope": {"snapshot_root": str(stage3)},
                "analysis_mode": "SOURCE_STATIC",
            },
        )
        db.add(analysis)
        db.flush()
        for ordinal, stage in enumerate(STAGES):
            db.add(
                StageExecution(
                    organization_id=ORG_KEY,
                    analysis_id=analysis.id,
                    stage_name=stage,
                    status="PENDING",
                    stage_ordinal=ordinal,
                )
            )
        db.commit()
        run_security_assessment(db, analysis.id)
        db.commit()
        mapping = resolve_scope_mapping(
            db,
            organization_id=ORG_KEY,
            project_id=PROJECT_KEY,
            environment_id=ENV_KEY,
            repository_id=REPO_KEY,
            root_path=ROOT_PATH,
        )
        result = {
            "analysis_id": analysis.id,
            "workspace_fingerprint": analysis.workspace_fingerprint or "",
        }
        logger.info(
            "demo_seeded analysis_id=%s workspace_fingerprint=%s business_unit=%s",
            result["analysis_id"],
            result["workspace_fingerprint"],
            mapping["business_unit_id"],
        )
        return result
    finally:
        reset_context(token)
        db.close()


if __name__ == "__main__":
    seed()
