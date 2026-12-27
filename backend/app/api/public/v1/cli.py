from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.policy import Policy, PolicyAssignment, PolicyVersion
from app.db.models.tenancy import (
    AuditLog,
    BusinessUnit,
    CliSession,
    Environment,
    Organization,
    OrganizationDomain,
    PolicyAssignmentSelection,
    Project,
    Repository,
    TerraformRoot,
)
from app.db.session import bind_tenant, get_db
from app.shared.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.shared.security.auth import normalize_role, require_capability, require_scope
from app.shared.security.context import RequestContext, require_context
from app.shared.security.sessions import issue_cli_session

router = APIRouter(prefix="/cli", tags=["cli"])
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class DiscoverRequest(BaseModel):
    email: str
    repo_remote: str | None = None
    workspace_fingerprint: str | None = None


class ContextSelectRequest(BaseModel):
    organization_key: str
    business_unit_key: str | None = None
    project_key: str | None = None
    environment_key: str | None = None
    repository_key: str | None = None
    terraform_root_key: str | None = None
    workspace_fingerprint: str | None = None
    policy_selection: dict[str, Any] = Field(default_factory=dict)


class DemoLoginRequest(BaseModel):
    email: str
    organization_key: str | None = None
    role: str = "ORG_ADMIN"
    project_key: str | None = None
    business_unit_key: str | None = None


def _norm_email(email: str) -> str:
    """Normalize and validate an email address.

    Purpose: Trims and lowercases the email, then rejects malformed addresses with
             InvalidInputError before discovery or demo login.
    Use case: CLI runs `ei init --email Harshal.Solanki@godigitaltc.com`; it becomes
              harshal.solanki@godigitaltc.com for domain mapping.
    Tables: none (pure helper)
    """
    v = (email or "").strip().lower()
    if not EMAIL_RE.match(v):
        raise InvalidInputError("Invalid email address")
    return v


def _audit(
    db: Session,
    *,
    org: str,
    actor: str,
    action: str,
    resource_type: str,
    resource_id: str,
    details: dict | None = None,
) -> None:
    """Append a CLI-related audit log row.

    Purpose: Small helper that stages an AuditLog entry with organization, actor, action,
             resource and details for CLI bootstrap/context/assignment events.
    Use case: Successful `ei context select` records cli.context.selected and
              policy.selection.auto_applied in the audit trail.
    Tables: audit_logs
    """
    db.add(
        AuditLog(
            organization_id=org,
            actor=actor,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details or {},
        )
    )


def _org_by_key(db: Session, key: str) -> Organization:
    """Load an organization by its tenant key or raise 404.

    Purpose: Resolves the stable organization key (for example demo-org) to an
             Organization row for CLI context and policy endpoints.
    Use case: `ei context select --org demo-org` resolves demo-org before checking
              business unit and project keys.
    Tables: organizations
    """
    org = db.execute(select(Organization).where(Organization.key == key)).scalar_one_or_none()
    if org is None:
        raise NotFoundError(f"Organization not found: {key}")
    return org


def _resolve_org_policy(db: Session, *, organization_id: str) -> dict | None:
    """Resolve the active organization-level policy assignment and approved version.

    Purpose: Finds the latest active ORG PolicyAssignment, resolves its pinned or newest
             APPROVED PolicyVersion, and returns a policy reference summary for automatic
             org policy selection.
    Use case: Bootstrap discovery and `ei context select` auto-select ORG-BASELINE v1.0
              for demo-org without letting the CLI mutate the policy.
    Tables: policies, policy_assignments, policy_versions
    """
    assignment = (
        db.execute(
            select(PolicyAssignment)
            .where(
                PolicyAssignment.organization_id == organization_id,
                PolicyAssignment.scope_type == "ORG",
                PolicyAssignment.active.is_(True),
            )
            .order_by(PolicyAssignment.updated_at.desc())
        )
        .scalars()
        .first()
    )
    if assignment is None:
        return None
    version = (
        db.get(PolicyVersion, assignment.pinned_version_id)
        if assignment.pinned_version_id
        else None
    )
    if version is None:
        version = (
            db.execute(
                select(PolicyVersion)
                .where(
                    PolicyVersion.policy_id == assignment.policy_id,
                    PolicyVersion.status == "APPROVED",
                )
                .order_by(PolicyVersion.effective_from.desc(), PolicyVersion.updated_at.desc())
            )
            .scalars()
            .first()
        )
    if version is None:
        return None
    policy = db.get(Policy, assignment.policy_id)
    return {
        "policy_id": assignment.policy_id,
        "policy_key": policy.key if policy else None,
        "policy_version_id": version.id,
        "version": version.version,
        "status": version.status,
        "source": "ORG_ASSIGNMENT",
    }


@router.post("/bootstrap/discover")
def discover(req: DiscoverRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Discover the organization for an email domain and report its default policy.

    Purpose: Implements POST /v1/cli/bootstrap/discover: validates the email, matches
             verified organization_domains, returns ORG_NOT_CONFIGURED / AMBIGUOUS_ORG /
             ORG_DISCOVERED, resolves the default org policy and audits the discovery
             attempt.
    Use case: `ei init --email harshal.solanki@godigitaltc.com` discovers demo-org through
              the verified godigitaltc.com domain and learns ORG-BASELINE is pre-assigned.
    Tables: audit_logs, organization_domains, organizations, policies, policy_assignments,
            policy_versions
    """
    email = _norm_email(req.email)
    domain = email.split("@", 1)[1]
    rows = db.execute(
        select(OrganizationDomain, Organization)
        .join(Organization, Organization.id == OrganizationDomain.organization_id)
        .where(OrganizationDomain.domain == domain, OrganizationDomain.is_verified.is_(True))
    ).all()
    if not rows:
        return {
            "discovery_status": "ORG_NOT_CONFIGURED",
            "email_domain": domain,
            "requires_verification": True,
            "allowed_auth_methods": ["oidc_device", "demo"]
            if settings.runtime_profile != "production"
            else ["oidc_device"],
            "default_org_policy": None,
            "next_action": "CONTACT_ORG_ADMIN",
            "message": "No verified organization domain mapping found. Ask ORG_ADMIN to register and verify the domain.",
        }
    if len(rows) > 1:
        return {
            "discovery_status": "AMBIGUOUS_ORG",
            "email_domain": domain,
            "organizations": [{"id": o.id, "key": o.key, "name": o.name} for _, o in rows],
            "next_action": "SELECT_ORG",
        }
    _, org = rows[0]
    bind_tenant(db, organization_id=org.key)
    policy = _resolve_org_policy(db, organization_id=org.key)
    _audit(
        db,
        org=org.key,
        actor=email,
        action="cli.bootstrap.discovered",
        resource_type="organization",
        resource_id=org.key,
        details={
            "email_domain": domain,
            "repo_remote": req.repo_remote,
            "workspace_fingerprint": req.workspace_fingerprint,
            "policy_version_id": (policy or {}).get("policy_version_id"),
        },
    )
    db.commit()
    return {
        "discovery_status": "ORG_DISCOVERED",
        "organization": {"id": org.id, "key": org.key, "name": org.name},
        "email_domain": domain,
        "requires_verification": settings.runtime_profile == "production",
        "allowed_auth_methods": ["oidc_device"]
        if settings.runtime_profile == "production"
        else ["demo", "trusted_headers"],
        "default_org_policy": policy,
        "next_action": "LOGIN" if policy else "LOGIN_POLICY_NOT_ASSIGNED",
        "message": None
        if policy
        else "Organization discovered, but no approved org policy assignment exists. Scans remain blocked until ORG_ADMIN assigns one.",
    }


@router.post("/auth/demo")
def demo_login(req: DemoLoginRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Issue a demo CLI session token for a verified organization member.

    Purpose: Implements POST /v1/cli/auth/demo, refused in production: resolves the
             organization by key or verified domain, issues a hashed ei_sess_ token for
             the requested role/scope, and writes an audit entry.
    Use case: `ei init` in local demo mode logs in as demo-org / ORG_ADMIN and receives a
              short-lived session_token stored in the CLI config.
    Tables: audit_logs, cli_sessions, organization_domains, organizations
    """
    if settings.runtime_profile == "production":
        raise ForbiddenError("Demo CLI login is disabled in production")
    email = _norm_email(req.email)
    domain = email.split("@", 1)[1]
    org = _org_by_key(db, req.organization_key) if req.organization_key else None
    if org is None:
        row = db.execute(
            select(OrganizationDomain, Organization)
            .join(Organization, Organization.id == OrganizationDomain.organization_id)
            .where(OrganizationDomain.domain == domain, OrganizationDomain.is_verified.is_(True))
        ).first()
        if row:
            _, org = row
    if org is None:
        raise NotFoundError("Organization could not be resolved for demo login")
    bind_tenant(db, organization_id=org.key)
    role = normalize_role(req.role)
    scope_type, scope_id = "ORG", org.key
    if role == "PROJECT_LEAD" and req.project_key:
        scope_type, scope_id = "PROJECT", req.project_key
    elif role == "BU_MANAGER" and req.business_unit_key:
        scope_type, scope_id = "BUSINESS_UNIT", req.business_unit_key
    roles = [{"role": role, "scope_type": scope_type, "scope_id": scope_id}]
    raw, session = issue_cli_session(
        db,
        organization_id=org.key,
        actor=email,
        actor_email=email,
        role=role,
        roles=roles,
        scope_type=scope_type,
        scope_id=scope_id,
        business_unit_id=req.business_unit_key,
        project_id=req.project_key,
        auth_method="demo",
    )
    _audit(
        db,
        org=org.key,
        actor=email,
        action="cli.auth.verified",
        resource_type="cli_session",
        resource_id=session.id,
        details={"email": email, "role": role, "auth_method": "demo"},
    )
    db.commit()
    return {
        "status": "AUTHORIZED",
        "session_token": raw,
        "expires_at": session.expires_at.isoformat(),
        "actor": {"email": email, "subject": email},
        "organization": {"key": org.key, "name": org.name},
        "roles": roles,
    }


@router.get("/context")
def get_context(
    ctx: RequestContext = Depends(require_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    """Return the current CLI session context and selected policy references.

    Purpose: Implements GET /v1/cli/context so the CLI can show the bound organization,
             role, BU/project/environment/root, workspace fingerprint and effective policy
             selection for its session.
    Use case: `ei context show` prints the demo-org / demo-platform / stage3-project
              context and the auto-selected ORG policy.
    Tables: cli_sessions
    """
    if not ctx.session_id:
        raise ConflictError("No CLI session context")
    bind_tenant(db)
    row = db.get(CliSession, ctx.session_id)
    if row is None:
        raise NotFoundError("CLI session not found")
    return {
        "session_id": row.id,
        "organization_id": row.organization_id,
        "actor": row.actor,
        "actor_email": row.actor_email,
        "role": row.role,
        "roles": row.roles_json,
        "context": {
            "business_unit_id": row.business_unit_id,
            "project_id": row.project_id,
            "environment_id": row.environment_id,
            "repository_id": row.repository_id,
            "terraform_root_id": row.terraform_root_id,
            "workspace_fingerprint": row.workspace_fingerprint,
        },
        "selected_policy_refs": row.selected_policy_refs or {},
        "expires_at": row.expires_at.isoformat(),
    }


@router.get("/context/options")
def context_options(
    ctx: RequestContext = Depends(require_context), db: Session = Depends(get_db)
) -> dict[str, Any]:
    """List selectable organization scope entities and the default org policy.

    Purpose: Implements GET /v1/cli/context/options, returning the organization's business
             units, projects, environments, repositories and terraform roots plus the
             default org policy for interactive CLI setup.
    Use case: `ei init` lists demo-platform / stage3-project / production / demo-infra /
              stage3_ecs_alb_rds so the user can confirm the scope.
    Tables: business_units, environments, organizations, policies, policy_assignments,
            policy_versions, projects, repositories, terraform_roots
    """
    bind_tenant(db)
    org = db.execute(
        select(Organization).where(Organization.key == ctx.organization_id)
    ).scalar_one_or_none()
    if org is None:
        raise NotFoundError("Organization not found")
    bus = (
        db.execute(select(BusinessUnit).where(BusinessUnit.organization_id == org.key))
        .scalars()
        .all()
    )
    projects = db.execute(select(Project).where(Project.organization_id == org.key)).scalars().all()
    envs = (
        db.execute(select(Environment).where(Environment.organization_id == org.key))
        .scalars()
        .all()
    )
    repos = (
        db.execute(select(Repository).where(Repository.organization_id == org.key)).scalars().all()
    )
    roots = (
        db.execute(select(TerraformRoot).where(TerraformRoot.organization_id == org.key))
        .scalars()
        .all()
    )
    return {
        "organization": {"id": org.id, "key": org.key, "name": org.name},
        "business_units": [{"id": b.id, "key": b.key, "name": b.name} for b in bus],
        "projects": [
            {"id": p.id, "key": p.key, "name": p.name, "business_unit_id": p.business_unit_id}
            for p in projects
        ],
        "environments": [{"id": e.id, "key": e.key, "project_id": e.project_id} for e in envs],
        "repositories": [{"id": r.id, "key": r.key, "project_id": r.project_id} for r in repos],
        "terraform_roots": [
            {
                "id": t.id,
                "root_path": t.root_path,
                "workspace": t.workspace,
                "repository_id": t.repository_id,
                "environment_id": t.environment_id,
            }
            for t in roots
        ],
        "default_org_policy": _resolve_org_policy(db, organization_id=org.key),
    }


def _select_version_for_policy(
    db: Session, *, org_key: str, policy_key: str, version: str | None
) -> tuple[Policy, PolicyVersion]:
    """Resolve an approved policy version by key and optional version label.

    Purpose: Looks up a Policy by key in the organization and selects either the exact
             requested version or the latest APPROVED version, rejecting DRAFT/unapproved
             versions with 409.
    Use case: User selects ORG-BASELINE v2.0 for project scope; if v2.0 is still DRAFT the
              selection fails until it is human-approved.
    Tables: policies, policy_versions
    """
    policy = db.execute(
        select(Policy).where(Policy.organization_id == org_key, Policy.key == policy_key)
    ).scalar_one_or_none()
    if policy is None:
        raise NotFoundError(f"Policy not found: {policy_key}")
    q = select(PolicyVersion).where(PolicyVersion.policy_id == policy.id)
    q = (
        q.where(PolicyVersion.version == version)
        if version
        else q.where(PolicyVersion.status == "APPROVED").order_by(
            PolicyVersion.effective_from.desc(), PolicyVersion.updated_at.desc()
        )
    )
    pv = db.execute(q).scalars().first()
    if pv is None:
        raise NotFoundError(f"Policy version not found for {policy_key}")
    if pv.status != "APPROVED":
        raise ConflictError("Only APPROVED policy versions can be selected")
    return policy, pv


@router.post("/context/select")
def select_context(
    req: ContextSelectRequest,
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Bind the CLI session to an explicit org/BU/project context and policy selections.

    Purpose: Implements POST /v1/cli/context/select: validates every referenced scope
             entity, enforces role scope and capabilities, auto-applies the org policy
             (AUTO_ORG_DOMAIN audited), records user-selected BU/project policies in
             policy_assignment_selections, and updates the cli_sessions row.
    Use case: `ei init` selects demo-org / demo-platform / stage3-project and the session
              stores selected_policy_refs for approved policy versions before scan
              creation.
    Tables: audit_logs, business_units, cli_sessions, environments, organizations,
            policies, policy_assignment_selections, policy_assignments, policy_versions,
            projects, repositories, terraform_roots
    """
    bind_tenant(db)
    org = _org_by_key(db, req.organization_key)
    require_scope(ctx, organization_id=org.key)
    bu = (
        db.execute(
            select(BusinessUnit).where(
                BusinessUnit.organization_id == org.key, BusinessUnit.key == req.business_unit_key
            )
        ).scalar_one_or_none()
        if req.business_unit_key
        else None
    )
    project = (
        db.execute(
            select(Project).where(
                Project.organization_id == org.key, Project.key == req.project_key
            )
        ).scalar_one_or_none()
        if req.project_key
        else None
    )
    env = (
        db.execute(
            select(Environment).where(
                Environment.organization_id == org.key, Environment.key == req.environment_key
            )
        ).scalar_one_or_none()
        if req.environment_key
        else None
    )
    repo = (
        db.execute(
            select(Repository).where(
                Repository.organization_id == org.key, Repository.key == req.repository_key
            )
        ).scalar_one_or_none()
        if req.repository_key
        else None
    )
    root = db.get(TerraformRoot, req.terraform_root_key) if req.terraform_root_key else None
    for name, val, found in (
        ("Business unit", req.business_unit_key, bu),
        ("Project", req.project_key, project),
        ("Environment", req.environment_key, env),
        ("Repository", req.repository_key, repo),
        ("Terraform root", req.terraform_root_key, root),
    ):
        if val and found is None:
            raise NotFoundError(f"{name} not found")
    target_scope_type = "PROJECT" if project else ("BUSINESS_UNIT" if bu else "ORG")
    target_scope_id = project.key if project else (bu.key if bu else org.key)
    require_capability(
        ctx,
        "context.select",
        organization_id=org.key,
        scope_type=target_scope_type,
        scope_id=target_scope_id,
        business_unit_id=bu.key if bu else None,
        project_id=project.key if project else None,
    )

    selected_policy_refs: dict[str, Any] = {}
    org_policy = _resolve_org_policy(db, organization_id=org.key)
    if org_policy:
        selected_policy_refs["org"] = org_policy | {"selection_source": "AUTO_ORG_DOMAIN"}
        db.add(
            PolicyAssignmentSelection(
                organization_id=org.key,
                cli_session_id=ctx.session_id,
                scope_type="ORG",
                scope_id=org.key,
                policy_id=org_policy["policy_id"],
                policy_version_id=org_policy["policy_version_id"],
                source="AUTO_ORG_DOMAIN",
                selected_by=ctx.actor,
            )
        )
    else:
        selected_policy_refs["org"] = None

    for scope_name, scope_key in (
        ("business_unit", bu.key if bu else None),
        ("project", project.key if project else None),
    ):
        sel = (req.policy_selection or {}).get(scope_name)
        if not sel or not sel.get("policy_key"):
            continue
        scope_type = "BUSINESS_UNIT" if scope_name == "business_unit" else "PROJECT"
        require_capability(
            ctx,
            "policy.assignment.project.manage"
            if scope_type == "PROJECT"
            else "policy.assignment.bu.manage",
            organization_id=org.key,
            scope_type=scope_type,
            scope_id=scope_key or "",
            business_unit_id=bu.key if bu else None,
            project_id=project.key if project else None,
        )
        policy, pv = _select_version_for_policy(
            db, org_key=org.key, policy_key=sel["policy_key"], version=sel.get("version")
        )
        selected_policy_refs[scope_name] = {
            "policy_id": policy.id,
            "policy_key": policy.key,
            "policy_version_id": pv.id,
            "version": pv.version,
            "status": pv.status,
            "selection_source": "USER_SELECTED",
        }
        db.add(
            PolicyAssignmentSelection(
                organization_id=org.key,
                cli_session_id=ctx.session_id,
                scope_type=scope_type,
                scope_id=scope_key or "",
                policy_id=policy.id,
                policy_version_id=pv.id,
                source="USER_SELECTED",
                selected_by=ctx.actor,
            )
        )

    if not ctx.session_id:
        raise ConflictError("CLI session required. Run `ei auth login` / `ei init`.")
    row = db.get(CliSession, ctx.session_id)
    if row is None:
        raise NotFoundError("CLI session not found")
    # RequestContext uses tenant-level keys (not UUIDs) for scope identifiers.
    row.business_unit_id = bu.key if bu else None
    row.project_id = project.key if project else None
    row.environment_id = env.key if env else None
    row.repository_id = repo.key if repo else None
    row.terraform_root_id = root.id if root else None
    row.workspace_fingerprint = req.workspace_fingerprint
    row.selected_policy_refs = selected_policy_refs
    row.scope_type = target_scope_type
    row.scope_id = target_scope_id
    row.last_seen_at = datetime.now(UTC)
    db.add(row)
    _audit(
        db,
        org=org.key,
        actor=ctx.actor,
        action="cli.context.selected",
        resource_type="cli_session",
        resource_id=row.id,
        details={
            "scope_type": target_scope_type,
            "scope_id": target_scope_id,
            "selected_policy_refs": selected_policy_refs,
            "workspace_fingerprint": req.workspace_fingerprint,
        },
    )
    if org_policy:
        _audit(
            db,
            org=org.key,
            actor=ctx.actor,
            action="policy.selection.auto_applied",
            resource_type="policy_version",
            resource_id=org_policy["policy_version_id"],
            details={"scope_type": "ORG", "scope_id": org.key},
        )
    db.commit()
    return {
        "status": "CONFIGURED",
        "context": {
            "organization_key": org.key,
            "business_unit_key": bu.key if bu else None,
            "project_key": project.key if project else None,
            "environment_key": env.key if env else None,
            "repository_key": repo.key if repo else None,
            "terraform_root_id": root.id if root else None,
            "workspace_fingerprint": req.workspace_fingerprint,
        },
        "effective_policy": selected_policy_refs,
        "missing": [] if org_policy else ["org_policy_assignment"],
    }


class PolicyAssignmentRequest(BaseModel):
    organization_key: str
    scope_type: str = Field(pattern="^(ORG|BUSINESS_UNIT|PROJECT|ENVIRONMENT)$")
    scope_key: str | None = None
    policy_key: str
    version: str
    version_strategy: str = Field(default="PINNED", pattern="^(PINNED|EFFECTIVE_DATE)$")
    reason: str | None = None


@router.get("/policies/catalog")
def policy_catalog(
    organization_key: str,
    scope_type: str = "ORG",
    scope_key: str | None = None,
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """List organization policies with approved versions and current scope assignment.

    Purpose: Implements GET /v1/cli/policies/catalog so the CLI can display policy keys,
             APPROVED versions and the active assignment at a given scope without exposing
             unapproved drafts.
    Use case: `ei policy catalog --scope PROJ` lists ORG-BASELINE and PROJECT-ADDON with
              their approved version IDs and pinned assignments.
    Tables: organizations, policies, policy_assignments, policy_versions
    """
    bind_tenant(db)
    org = _org_by_key(db, organization_key)
    require_scope(ctx, organization_id=org.key)
    if scope_type not in {"ORG", "BUSINESS_UNIT", "PROJECT", "ENVIRONMENT"}:
        raise InvalidInputError(f"Unsupported scope_type: {scope_type}")
    policies = (
        db.execute(select(Policy).where(Policy.organization_id == org.key).order_by(Policy.key))
        .scalars()
        .all()
    )
    items = []
    for p in policies:
        versions = (
            db.execute(
                select(PolicyVersion)
                .where(PolicyVersion.policy_id == p.id)
                .order_by(PolicyVersion.updated_at.desc())
            )
            .scalars()
            .all()
        )
        assignment = (
            db.execute(
                select(PolicyAssignment)
                .where(
                    PolicyAssignment.organization_id == org.key,
                    PolicyAssignment.policy_id == p.id,
                    PolicyAssignment.scope_type == scope_type,
                    PolicyAssignment.scope_id == (scope_key or org.key),
                    PolicyAssignment.active.is_(True),
                )
                .order_by(PolicyAssignment.updated_at.desc())
            )
            .scalars()
            .first()
        )
        items.append(
            {
                "policy_id": p.id,
                "policy_key": p.key,
                "name": p.name,
                "approved_versions": [
                    {
                        "policy_version_id": v.id,
                        "version": v.version,
                        "status": v.status,
                        "effective_from": v.effective_from.isoformat()
                        if v.effective_from
                        else None,
                    }
                    for v in versions
                    if v.status == "APPROVED"
                ],
                "current_assignment": (
                    {
                        "policy_version_id": assignment.pinned_version_id,
                        "version_strategy": assignment.version_strategy,
                        "scope_type": assignment.scope_type,
                        "scope_id": assignment.scope_id,
                    }
                    if assignment
                    else None
                ),
            }
        )
    return {
        "organization_key": org.key,
        "scope_type": scope_type,
        "scope_key": scope_key,
        "items": items,
    }


@router.put("/policy-assignments")
def upsert_policy_assignment(
    req: PolicyAssignmentRequest,
    ctx: RequestContext = Depends(require_context),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Assign an approved policy version to an org, BU, project or environment scope.

    Purpose: Implements PUT /v1/cli/policy-assignments: verifies scope-management
             capability, resolves the approved version, deactivates prior active
             assignments for the same scope/policy, inserts a new PINNED or EFFECTIVE_DATE
             assignment, records an ADMIN_ASSIGNED selection and audits the change.
    Use case: ORG_ADMIN pins approved PROJECT-ADDON v1.0 to stage3-project so later
              assessments evaluate its requirements.
    Tables: audit_logs, business_units, environments, organizations, policies,
            policy_assignment_selections, policy_assignments, policy_versions, projects
    """
    bind_tenant(db)
    org = _org_by_key(db, req.organization_key)
    require_scope(ctx, organization_id=org.key)
    scope_key = req.scope_key or org.key
    cap = {
        "ORG": "policy.assignment.org.manage",
        "BUSINESS_UNIT": "policy.assignment.bu.manage",
        "PROJECT": "policy.assignment.project.manage",
        "ENVIRONMENT": "policy.assignment.project.manage",
    }[req.scope_type]
    # Resolve BU/project ids for scope checks
    bu = (
        db.execute(
            select(BusinessUnit).where(
                BusinessUnit.organization_id == org.key, BusinessUnit.key == scope_key
            )
        ).scalar_one_or_none()
        if req.scope_type == "BUSINESS_UNIT"
        else None
    )
    project = (
        db.execute(
            select(Project).where(Project.organization_id == org.key, Project.key == scope_key)
        ).scalar_one_or_none()
        if req.scope_type == "PROJECT"
        else None
    )
    env = (
        db.execute(
            select(Environment).where(
                Environment.organization_id == org.key, Environment.key == scope_key
            )
        ).scalar_one_or_none()
        if req.scope_type == "ENVIRONMENT"
        else None
    )
    if req.scope_type == "BUSINESS_UNIT" and bu is None:
        raise NotFoundError("Business unit not found")
    if req.scope_type == "PROJECT" and project is None:
        raise NotFoundError("Project not found")
    if req.scope_type == "ENVIRONMENT" and env is None:
        raise NotFoundError("Environment not found")
    project_bu_key = None
    target_project = project or (
        db.get(Project, env.project_id) if env and env.project_id else None
    )
    project_key = target_project.key if target_project else None
    if target_project and target_project.business_unit_id:
        parent_bu = db.execute(
            select(BusinessUnit).where(
                BusinessUnit.organization_id == org.key,
                BusinessUnit.id == target_project.business_unit_id,
            )
        ).scalar_one_or_none()
        project_bu_key = parent_bu.key if parent_bu else None
    require_capability(
        ctx,
        cap,
        organization_id=org.key,
        scope_type=req.scope_type,
        scope_id=scope_key,
        business_unit_id=bu.key if bu else project_bu_key,
        project_id=project_key,
    )
    policy, pv = _select_version_for_policy(
        db, org_key=org.key, policy_key=req.policy_key, version=req.version
    )
    # Deactivate existing active assignment for same scope+policy.
    existing = (
        db.execute(
            select(PolicyAssignment).where(
                PolicyAssignment.organization_id == org.key,
                PolicyAssignment.policy_id == policy.id,
                PolicyAssignment.scope_type == req.scope_type,
                PolicyAssignment.scope_id == scope_key,
                PolicyAssignment.active.is_(True),
            )
        )
        .scalars()
        .all()
    )
    for row in existing:
        row.active = False
        db.add(row)
    assignment = PolicyAssignment(
        organization_id=org.key,
        policy_id=policy.id,
        scope_type=req.scope_type,
        scope_id=scope_key,
        version_strategy=req.version_strategy,
        pinned_version_id=pv.id if req.version_strategy == "PINNED" else None,
        active=True,
    )
    db.add(assignment)
    db.flush()
    db.add(
        PolicyAssignmentSelection(
            organization_id=org.key,
            cli_session_id=ctx.session_id,
            scope_type=req.scope_type,
            scope_id=scope_key,
            policy_id=policy.id,
            policy_version_id=pv.id,
            source="ADMIN_ASSIGNED",
            selected_by=ctx.actor,
        )
    )
    _audit(
        db,
        org=org.key,
        actor=ctx.actor,
        action="policy.assignment.upserted",
        resource_type="policy_assignment",
        resource_id=assignment.id,
        details={
            "scope_type": req.scope_type,
            "scope_id": scope_key,
            "policy_key": policy.key,
            "policy_version_id": pv.id,
            "version": pv.version,
            "reason": req.reason,
        },
    )
    db.commit()
    return {
        "status": "ASSIGNED",
        "assignment_id": assignment.id,
        "scope_type": req.scope_type,
        "scope_id": scope_key,
        "policy_key": policy.key,
        "version": pv.version,
        "policy_version_id": pv.id,
    }
