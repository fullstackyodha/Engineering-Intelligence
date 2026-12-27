"""Tenant, project, repository/root, environment and cloud mapping (§20.2.5)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IDMixin, JSONBType, TimestampMixin, utcnow


class Organization(Base, IDMixin, TimestampMixin):
    __tablename__ = "organizations"
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    def __init__(self, **kwargs: object) -> None:
        # Tenant-scoped FKs (business_units, projects, repositories, organization_domains)
        # reference organizations.id using the organization key / RLS current_org_id.
        """Default the organization id to its key.

        Purpose: Allows tenant-scoped foreign keys such as business_units.organization_id
                 to reference organizations by the stable organization key (demo-org).
        Use case: Creating Organization(key='demo-org', name='Demo Organization')
                  automatically sets id='demo-org'.
        Tables: none (pure helper)
        """
        if "id" not in kwargs and "key" in kwargs:
            kwargs["id"] = kwargs["key"]
        super().__init__(**kwargs)


class BusinessUnit(Base, IDMixin, TimestampMixin):
    __tablename__ = "business_units"
    __table_args__ = (UniqueConstraint("organization_id", "key", name="uq_bu_org_key"),)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)


class Project(Base, IDMixin, TimestampMixin):
    __tablename__ = "projects"
    __table_args__ = (UniqueConstraint("organization_id", "key", name="uq_project_org_key"),)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    business_unit_id: Mapped[str | None] = mapped_column(
        ForeignKey("business_units.id", ondelete="SET NULL"), index=True
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)


class Repository(Base, IDMixin, TimestampMixin):
    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint("organization_id", "project_id", "key", name="uq_repo_scope"),
    )
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    key: Mapped[str] = mapped_column(String(255), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(64))
    default_branch: Mapped[str | None] = mapped_column(String(128))


class TerraformRoot(Base, IDMixin, TimestampMixin):
    __tablename__ = "terraform_roots"
    __table_args__ = (
        UniqueConstraint("repository_id", "root_path", "workspace", name="uq_tf_root"),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    repository_id: Mapped[str] = mapped_column(
        ForeignKey("repositories.id", ondelete="RESTRICT"), index=True
    )
    root_path: Mapped[str] = mapped_column(String(512), nullable=False)
    workspace: Mapped[str] = mapped_column(String(128), default="default", nullable=False)
    environment_id: Mapped[str | None] = mapped_column(
        ForeignKey("environments.id", ondelete="SET NULL")
    )
    mapped: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Environment(Base, IDMixin, TimestampMixin):
    __tablename__ = "environments"
    __table_args__ = (UniqueConstraint("project_id", "key", name="uq_env_project_key"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="RESTRICT"), index=True
    )
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    account_ids: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    regions: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    variable_set_ref: Mapped[str | None] = mapped_column(String(255))


class CloudConnection(Base, IDMixin, TimestampMixin):
    __tablename__ = "cloud_connections"
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    role_arn: Mapped[str | None] = mapped_column(String(255))
    external_id: Mapped[str | None] = mapped_column(String(128))
    account_ids: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    permitted_regions: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False)


class ResourceIdentity(Base, IDMixin, TimestampMixin):
    __tablename__ = "resource_identities"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "provider",
            "account_id",
            "region",
            "physical_id",
            name="uq_physical_resource",
        ),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str | None] = mapped_column(String(36))
    environment_id: Mapped[str | None] = mapped_column(String(36))
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    account_id: Mapped[str | None] = mapped_column(String(32))
    region: Mapped[str | None] = mapped_column(String(64))
    physical_id: Mapped[str | None] = mapped_column(String(512))
    terraform_address: Mapped[str | None] = mapped_column(String(1024))


class Membership(Base, IDMixin, TimestampMixin):
    __tablename__ = "memberships"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "actor",
            "scope_type",
            "scope_id",
            "role",
            name="uq_membership_scope_role",
        ),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # ORG_ADMIN/BU_MANAGER/PROJECT_LEAD/SECURITY_APPROVER/ANALYST/VIEWER (+ legacy)
    scope_type: Mapped[str] = mapped_column(String(32), default="ORG", nullable=False)
    scope_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), index=True)
    identity_subject: Mapped[str | None] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE", nullable=False)
    invited_by: Mapped[str | None] = mapped_column(String(255))


class OrganizationDomain(Base, IDMixin, TimestampMixin):
    __tablename__ = "organization_domains"
    __table_args__ = (UniqueConstraint("domain", name="uq_org_domain"),)
    organization_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), index=True
    )
    domain: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    verification_method: Mapped[str] = mapped_column(String(32), default="MANUAL", nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str] = mapped_column(String(255), nullable=False, default="system")


class UserIdentity(Base, IDMixin, TimestampMixin):
    __tablename__ = "user_identities"
    __table_args__ = (UniqueConstraint("provider", "subject", name="uq_identity_provider_subject"),)
    organization_id: Mapped[str | None] = mapped_column(String(64), index=True)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    email_normalized: Mapped[str] = mapped_column(String(320), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="local")
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CliSession(Base, IDMixin, TimestampMixin):
    __tablename__ = "cli_sessions"
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    organization_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    actor: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    actor_email: Mapped[str | None] = mapped_column(String(320), index=True)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    roles_json: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    scope_type: Mapped[str] = mapped_column(String(32), default="ORG", nullable=False)
    scope_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    business_unit_id: Mapped[str | None] = mapped_column(String(64))
    project_id: Mapped[str | None] = mapped_column(String(64))
    environment_id: Mapped[str | None] = mapped_column(String(64))
    repository_id: Mapped[str | None] = mapped_column(String(64))
    terraform_root_id: Mapped[str | None] = mapped_column(String(64))
    workspace_fingerprint: Mapped[str | None] = mapped_column(String(128), index=True)
    selected_policy_refs: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)
    auth_method: Mapped[str] = mapped_column(String(32), default="demo", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PolicyAssignmentSelection(Base, IDMixin):
    """Append-only audit record of policy context selections made via CLI/UI."""

    __tablename__ = "policy_assignment_selections"
    organization_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    cli_session_id: Mapped[str | None] = mapped_column(String(64), index=True)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_id: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    policy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version_id: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # AUTO_ORG_DOMAIN|USER_SELECTED|ADMIN_ASSIGNED
    selected_by: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    immutable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class AuditLog(Base, IDMixin):
    __tablename__ = "audit_logs"
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1024))
    details: Mapped[dict | None] = mapped_column(JSONBType)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
