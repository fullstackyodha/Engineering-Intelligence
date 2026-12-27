"""Policy management, immutable versions, assignments, snapshots and evaluations (§6.5)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IDMixin, JSONBType, TimestampMixin, utcnow


class Policy(Base, IDMixin, TimestampMixin):
    __tablename__ = "policies"
    __table_args__ = (UniqueConstraint("organization_id", "key", name="uq_policy_org_key"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    key: Mapped[str] = mapped_column(String(128), nullable=False)  # e.g. ORG-SECURITY-BASELINE
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    owner: Mapped[str] = mapped_column(String(128), nullable=False)
    platform_safeguard: Mapped[bool] = mapped_column(default=False, nullable=False)


class PolicyDocument(Base, IDMixin, TimestampMixin):
    """Append-only record of an uploaded PDF/DOCX policy document and its parsed content."""

    __tablename__ = "policy_documents"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "policy_id", "content_hash", name="uq_policy_doc_content"
        ),
        Index("ix_policy_doc_scope", "organization_id", "scope_type", "scope_id"),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    policy_id: Mapped[str] = mapped_column(
        ForeignKey("policies.id", ondelete="RESTRICT"), index=True
    )
    policy_version_id: Mapped[str] = mapped_column(
        ForeignKey("policy_versions.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_size_bytes: Mapped[int] = mapped_column(nullable=False)
    page_count: Mapped[int] = mapped_column(default=0, nullable=False)
    s3_bucket: Mapped[str] = mapped_column(String(128), nullable=False)
    s3_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    s3_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    parsed_text: Mapped[str] = mapped_column(Text, nullable=False)
    parsed_sections: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    ai_draft: Mapped[str | None] = mapped_column(Text)
    ai_draft_model_version: Mapped[str | None] = mapped_column(String(128))
    ai_draft_prompt_version: Mapped[str | None] = mapped_column(String(64))
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_id: Mapped[str | None] = mapped_column(String(128))
    uploaded_by: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="AVAILABLE", nullable=False)


class PolicyVersion(Base, IDMixin, TimestampMixin):
    __tablename__ = "policy_versions"
    __table_args__ = (UniqueConstraint("policy_id", "version", name="uq_policy_version"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    policy_id: Mapped[str] = mapped_column(
        ForeignKey("policies.id", ondelete="RESTRICT"), index=True
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(128))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    change_summary: Mapped[str | None] = mapped_column(String(1024))
    immutable: Mapped[bool] = mapped_column(default=True, nullable=False)


class PolicyRequirementRecord(Base, IDMixin):
    __tablename__ = "policy_requirements"
    __table_args__ = (
        UniqueConstraint("policy_version_id", "requirement_id", name="uq_req_in_version"),
    )
    policy_version_id: Mapped[str] = mapped_column(
        ForeignKey("policy_versions.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    requirement_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONBType, nullable=False)  # PolicyRequirement contract
    is_active: Mapped[bool] = mapped_column(default=True, nullable=False)


class PolicyRuleBundle(Base, IDMixin, TimestampMixin):
    __tablename__ = "policy_rule_bundles"
    policy_version_id: Mapped[str] = mapped_column(
        ForeignKey("policy_versions.id", ondelete="RESTRICT"), index=True, nullable=False
    )
    evaluator_version_map: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)
    validation_report: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)


class PolicyAssignment(Base, IDMixin, TimestampMixin):
    __tablename__ = "policy_assignments"
    __table_args__ = (Index("ix_assignment_scope", "organization_id", "scope_type", "scope_id"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    policy_id: Mapped[str] = mapped_column(
        ForeignKey("policies.id", ondelete="RESTRICT"), nullable=False
    )
    scope_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # PLATFORM/ORG/BU/PROJECT/ENVIRONMENT
    scope_id: Mapped[str | None] = mapped_column(String(128))
    version_strategy: Mapped[str] = mapped_column(String(32), default="PINNED", nullable=False)
    pinned_version_id: Mapped[str | None] = mapped_column(
        ForeignKey("policy_versions.id", ondelete="RESTRICT")
    )
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    active: Mapped[bool] = mapped_column(default=True, nullable=False)


class PolicySnapshotRecord(Base, IDMixin):
    __tablename__ = "policy_snapshots"
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    analysis_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONBType, nullable=False)  # PolicySnapshot contract
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    immutable: Mapped[bool] = mapped_column(default=True, nullable=False)


class PolicyEvaluationRecord(Base, IDMixin):
    __tablename__ = "policy_evaluations"
    __table_args__ = (Index("ix_eval_snapshot_outcome", "analysis_id", "outcome"),)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    policy_snapshot_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    requirement_id: Mapped[str] = mapped_column(String(128), nullable=False)
    subject_id: Mapped[str | None] = mapped_column(String(1024))
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(1024), nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    evaluator: Mapped[dict] = mapped_column(JSONBType, nullable=False)
    evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class PolicyExceptionRecord(Base, IDMixin, TimestampMixin):
    __tablename__ = "policy_exceptions"
    __table_args__ = (UniqueConstraint("organization_id", "exception_id", name="uq_exception_org"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    exception_id: Mapped[str] = mapped_column(String(128), nullable=False)
    requirement_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    scope: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)
    reason: Mapped[str] = mapped_column(String(1024), nullable=False)
    compensating_controls: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    approver: Mapped[str] = mapped_column(String(128), nullable=False)
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ACTIVE", nullable=False)
