"""Prompt registry, content-addressed AI context, runs and claim verification (§7.1, §20.3.4)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IDMixin, JSONBType, TimestampMixin, utcnow


class PromptVersion(Base, IDMixin, TimestampMixin):
    __tablename__ = "prompt_versions"
    __table_args__ = (UniqueConstraint("task", "version", name="uq_task_prompt_version"),)
    task: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    instructions: Mapped[str] = mapped_column(
        JSONBType, nullable=False
    )  # trusted system/task instructions
    output_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    active: Mapped[bool] = mapped_column(default=True, nullable=False)


class AIContextSnapshotRecord(Base, IDMixin):
    __tablename__ = "ai_context_snapshots"
    __table_args__ = (
        UniqueConstraint("organization_id", "content_hash", name="uq_ai_context_hash"),
    )
    organization_id: Mapped[str] = mapped_column(String(64), index=True)
    context_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONBType, nullable=False)
    immutable: Mapped[bool] = mapped_column(default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class AITaskRun(Base, IDMixin, TimestampMixin):
    __tablename__ = "ai_task_runs"
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    task: Mapped[str] = mapped_column(String(64), nullable=False)
    context_id: Mapped[str] = mapped_column(String(128), nullable=False)
    model_version: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(32), nullable=False)
    output_schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(default=0.0, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="SUCCEEDED", nullable=False)
    error: Mapped[str | None] = mapped_column(String(1024))
    result: Mapped[dict | None] = mapped_column(JSONBType)


class AIClaimRecord(Base, IDMixin):
    __tablename__ = "ai_claims"
    __table_args__ = (UniqueConstraint("task_run_id", "claim_text", name="uq_claim_per_run"),)
    task_run_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    analysis_id: Mapped[str] = mapped_column(String(36), index=True, nullable=False)
    claim_text: Mapped[str] = mapped_column(JSONBType, nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(32), default="UNSUPPORTED", index=True, nullable=False
    )
    reasons: Mapped[list] = mapped_column(JSONBType, default=list, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
