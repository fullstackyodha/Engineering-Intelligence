"""Infrastructure snapshot, graph, finding, evidence and coverage tables (§4.9, §20.2.2)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IDMixin, JSONBType, TimestampMixin, utcnow


class RepositorySnapshot(Base, IDMixin, TimestampMixin):
    __tablename__ = "repository_snapshots"
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(String(64), index=True)
    commit_sha: Mapped[str | None] = mapped_column(String(128))
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    manifest: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    snapshot_root: Mapped[str] = mapped_column(String(1024), nullable=False)
    immutable: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class TerraformFile(Base, IDMixin):
    __tablename__ = "terraform_files"
    __table_args__ = (UniqueConstraint("snapshot_id", "path", name="uq_snapshot_file"),)
    snapshot_id: Mapped[str] = mapped_column(
        ForeignKey("repository_snapshots.id", ondelete="RESTRICT"), index=True
    )
    path: Mapped[str] = mapped_column(String(1024), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, nullable=False)
    redactions: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Module(Base, IDMixin):
    __tablename__ = "modules"
    __table_args__ = (UniqueConstraint("analysis_id", "module_path", name="uq_analysis_module"),)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    module_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    source: Mapped[str | None] = mapped_column(String(1024))
    version: Mapped[str | None] = mapped_column(String(128))
    resolution_status: Mapped[str] = mapped_column(String(32), default="RESOLVED", nullable=False)


class DBResource(Base, IDMixin):
    __tablename__ = "resources"
    __table_args__ = (
        Index("ix_resources_analysis_type", "analysis_id", "resource_type"),
        UniqueConstraint("analysis_id", "terraform_address", name="uq_analysis_tf_address"),
    )
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    resource_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    terraform_address: Mapped[str] = mapped_column(String(1024), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_source: Mapped[str | None] = mapped_column(String(255))
    provider_alias: Mapped[str | None] = mapped_column(String(64))
    module_path: Mapped[str] = mapped_column(String(1024), default="root", nullable=False)
    source_file: Mapped[str | None] = mapped_column(String(1024))
    source_line_range: Mapped[list | None] = mapped_column(JSONBType)
    account_id: Mapped[str | None] = mapped_column(String(32))
    region: Mapped[str | None] = mapped_column(String(64))
    physical_id: Mapped[str | None] = mapped_column(String(512))
    classification: Mapped[str] = mapped_column(String(32), default="resource", nullable=False)


class ResourceAttribute(Base, IDMixin):
    __tablename__ = "resource_attributes"
    __table_args__ = (
        Index("ix_res_attr_path", "resource_row_id", "attribute_path"),
        Index("ix_res_attr_value_gin", "value", postgresql_using="gin"),
    )
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    resource_row_id: Mapped[str] = mapped_column(
        ForeignKey("resources.id", ondelete="CASCADE"), nullable=False
    )
    attribute_path: Mapped[str] = mapped_column(String(512), nullable=False)
    value: Mapped[dict | None] = mapped_column(JSONBType)
    value_status: Mapped[str] = mapped_column(String(32), nullable=False)
    expression: Mapped[str | None] = mapped_column(Text)
    provenance: Mapped[str | None] = mapped_column(String(1024))
    sensitivity: Mapped[str] = mapped_column(String(32), default="public", nullable=False)


class ResourceRelationship(Base, IDMixin):
    __tablename__ = "resource_relationships"
    __table_args__ = (
        Index("ix_edges_source", "analysis_id", "source_id"),
        Index("ix_edges_target", "analysis_id", "target_id"),
        Index("ix_edges_type", "analysis_id", "relationship_type"),
    )
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    edge_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_id: Mapped[str] = mapped_column(String(128), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String(64), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), default="FORWARD", nullable=False)
    derivation_method: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="DECLARED", nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    confidence: Mapped[str] = mapped_column(String(16), default="HIGH", nullable=False)
    limitations: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)


class EvidenceRecord(Base, IDMixin):
    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("analysis_id", "evidence_id", name="uq_analysis_evidence"),)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    evidence_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_locator: Mapped[str] = mapped_column(String(1024), nullable=False)
    subject_resource: Mapped[str | None] = mapped_column(String(1024))
    captured_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    classification: Mapped[str] = mapped_column(
        String(32), default="TERRAFORM_DECLARED", nullable=False
    )
    redaction_state: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    provenance: Mapped[str] = mapped_column(
        String(128), default="infrastructure_intelligence", nullable=False
    )
    content: Mapped[str | None] = mapped_column(Text)


class Finding(Base, IDMixin, TimestampMixin):
    """Long-lived logical finding identity (§20.3.3, ADR-050)."""

    __tablename__ = "findings"
    __table_args__ = (
        UniqueConstraint("organization_id", "fingerprint", name="uq_finding_fingerprint"),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_family: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="NEW", nullable=False)


class FindingOccurrence(Base, IDMixin, TimestampMixin):
    __tablename__ = "finding_occurrences"
    __table_args__ = (UniqueConstraint("analysis_id", "fingerprint", name="uq_occurrence"),)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    finding_id: Mapped[str] = mapped_column(
        ForeignKey("findings.id", ondelete="RESTRICT"), index=True
    )
    occurrence_id: Mapped[str] = mapped_column(String(128), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    rule_id: Mapped[str] = mapped_column(String(128), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    affected_resources: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    source_location: Mapped[str | None] = mapped_column(String(1024))
    description: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    lifecycle_status: Mapped[str] = mapped_column(String(32), default="NEW", nullable=False)


class FindingStatusHistory(Base, IDMixin):
    __tablename__ = "finding_status_history"
    finding_id: Mapped[str] = mapped_column(
        ForeignKey("findings.id", ondelete="RESTRICT"), index=True
    )
    analysis_id: Mapped[str | None] = mapped_column(String(36))
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32))
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1024))
    recommendation_id: Mapped[str | None] = mapped_column(String(36))
    exception_id: Mapped[str | None] = mapped_column(String(36))
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class CoverageRecord(Base, IDMixin):
    __tablename__ = "coverage_records"
    __table_args__ = (Index("ix_coverage_analysis_capability", "analysis_id", "capability"),)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    scope: Mapped[str] = mapped_column(String(512), nullable=False)
    capability: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    limitation: Mapped[str | None] = mapped_column(String(512))


class ToolExecution(Base, IDMixin):
    __tablename__ = "tool_executions"
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False)
    tool_version: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    diagnostics: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    files_checked: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    duration_ms: Mapped[int | None] = mapped_column(Integer)


class ValidationReportRecord(Base, IDMixin):
    __tablename__ = "validation_reports"
    analysis_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, nullable=False)
    report: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)
