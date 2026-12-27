"""Recommendations, options, patches and validation results (§8.5, §20.3.5)."""

from __future__ import annotations

from sqlalchemy import Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IDMixin, JSONBType, TimestampMixin


class RecommendationRecord(Base, IDMixin, TimestampMixin):
    __tablename__ = "recommendations"
    __table_args__ = (UniqueConstraint("analysis_id", "recommendation_id", name="uq_rec_analysis"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    recommendation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    policy_snapshot_id: Mapped[str] = mapped_column(String(128), nullable=False)
    target_resources: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    finding_ids: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    preferred_option_id: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(32), default="SUGGESTED", nullable=False)
    generator_version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    ranking_version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)


class RecommendationOptionRecord(Base, IDMixin):
    __tablename__ = "recommendation_options"
    __table_args__ = (
        UniqueConstraint("recommendation_row_id", "option_id", name="uq_option_in_rec"),
    )
    recommendation_row_id: Mapped[str] = mapped_column(
        ForeignKey("recommendations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    option_id: Mapped[str] = mapped_column(String(128), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONBType, nullable=False)


class RemediationPatchRecord(Base, IDMixin):
    __tablename__ = "remediation_patches"
    __table_args__ = (
        UniqueConstraint("recommendation_row_id", "option_id", name="uq_patch_option"),
    )
    recommendation_row_id: Mapped[str] = mapped_column(
        ForeignKey("recommendations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    option_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_file: Mapped[str] = mapped_column(String(1024), nullable=False)
    source_range: Mapped[list] = mapped_column(JSONBType, nullable=False)
    before: Mapped[str] = mapped_column(JSONBType, nullable=False)
    after: Mapped[str] = mapped_column(JSONBType, nullable=False)
    unified_diff: Mapped[str] = mapped_column(JSONBType, nullable=False)
    generated_by: Mapped[str] = mapped_column(
        String(128), default="deterministic_pattern", nullable=False
    )


class ValidationResultRecord(Base, IDMixin, TimestampMixin):
    __tablename__ = "validation_results"
    recommendation_row_id: Mapped[str] = mapped_column(
        ForeignKey("recommendations.id", ondelete="CASCADE"), index=True, nullable=False
    )
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    destructive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONBType, nullable=False)


class DecisionPackageRecord(Base, IDMixin, TimestampMixin):
    __tablename__ = "decision_packages"
    analysis_id: Mapped[str] = mapped_column(String(36), unique=True, index=True, nullable=False)
    payload: Mapped[dict] = mapped_column(JSONBType, nullable=False)
    immutable: Mapped[bool] = mapped_column(default=True, nullable=False)


class RecommendationAnchorRecord(Base, IDMixin):
    """Line-anchored, tenant-scoped, immutable recommendation record for IDE display."""

    __tablename__ = "recommendation_anchors"
    __table_args__ = (
        UniqueConstraint(
            "analysis_id", "option_id", "file_path", "line_start", name="uq_anchor_line_option"
        ),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    workspace_fingerprint: Mapped[str | None] = mapped_column(String(64), index=True)
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    line_start: Mapped[int] = mapped_column(Integer, nullable=False)
    line_end: Mapped[int] = mapped_column(Integer, nullable=False)
    requirement_id: Mapped[str] = mapped_column(String(128), nullable=False)
    option_id: Mapped[str] = mapped_column(String(128), nullable=False)
    preferred_option_id: Mapped[str | None] = mapped_column(String(128))
    payload: Mapped[dict] = mapped_column(JSONBType, nullable=False)
    immutable: Mapped[bool] = mapped_column(default=True, nullable=False)


class ApprovalDecisionRecord(Base, IDMixin):
    """Auditable human approval/rejection of a decision package or option (§8.6)."""

    __tablename__ = "approval_decisions"
    __table_args__ = (
        UniqueConstraint("analysis_id", "option_id", name="uq_approval_analysis_option"),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    option_id: Mapped[str] = mapped_column(String(128), nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)  # APPROVED / REJECTED
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(1024))
    plan_fingerprint: Mapped[str | None] = mapped_column(String(64))
    decision_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    immutable: Mapped[bool] = mapped_column(default=True, nullable=False)


class AuthorizedExecutionRecord(Base, IDMixin):
    """Human-authorized apply/PR execution attempt; never autonomous (ADR-052)."""

    __tablename__ = "authorized_executions"
    __table_args__ = (UniqueConstraint("approval_id", name="uq_execution_approval"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    approval_id: Mapped[str] = mapped_column(
        ForeignKey("approval_decisions.id", ondelete="RESTRICT"), nullable=False
    )
    option_id: Mapped[str] = mapped_column(String(128), nullable=False)
    plan_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)  # APPLY / PR / DEPLOY
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    result_ref: Mapped[str | None] = mapped_column(String(512))
    error_message: Mapped[str | None] = mapped_column(String(2048))
    immutable: Mapped[bool] = mapped_column(default=True, nullable=False)
