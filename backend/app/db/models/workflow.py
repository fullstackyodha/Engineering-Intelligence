"""Durable analysis and stage execution state (§20.2.7, ADR-048)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IDMixin, JSONBType, TimestampMixin


class Analysis(Base, IDMixin, TimestampMixin):
    __tablename__ = "analyses"
    __table_args__ = (
        UniqueConstraint("organization_id", "idempotency_key", name="uq_analysis_idempotency"),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(String(64), index=True)
    environment_id: Mapped[str | None] = mapped_column(String(64))
    repository_id: Mapped[str | None] = mapped_column(String(64))
    commit_sha: Mapped[str | None] = mapped_column(String(128))
    root_module: Mapped[str | None] = mapped_column(String(512))
    analysis_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="CREATED", nullable=False, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128))
    claim_envelope: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)
    coverage: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)
    limitations: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    versions: Mapped[dict] = mapped_column(JSONBType, default=dict, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), default="system", nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    workspace_fingerprint: Mapped[str | None] = mapped_column(String(64))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class StageExecution(Base, IDMixin, TimestampMixin):
    __tablename__ = "stage_executions"
    __table_args__ = (UniqueConstraint("analysis_id", "stage_name", name="uq_analysis_stage"),)
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    stage_name: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="PENDING", nullable=False, index=True)
    input_fingerprint: Mapped[str | None] = mapped_column(String(64))
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    error_classification: Mapped[str | None] = mapped_column(String(32))
    error_message: Mapped[str | None] = mapped_column(String(2048))
    output_artifact_ref: Mapped[str | None] = mapped_column(String(512))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_owner: Mapped[str | None] = mapped_column(String(128))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stage_ordinal: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
