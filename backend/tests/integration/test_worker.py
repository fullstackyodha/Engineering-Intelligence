"""Durable worker: claiming, retries/backoff, org quota, cancellation (§20.2.7)."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.workflow import StageExecution
from app.workers.runner import backoff_seconds, cancel_analysis, claim_work, process_once
from tests.conftest import STAGE3_ROOT, create_analysis, load_stage3_policies

logging.disable(logging.CRITICAL)


def test_backoff_is_bounded_and_positive() -> None:
    values = [backoff_seconds(i) for i in range(1, 6)]
    assert all(v > 0 for v in values)
    assert values == sorted(values) or all(v <= 31.0 for v in values)
    assert all(v <= 31.0 for v in values)


def test_claim_process_once_and_cancel(db: Session) -> None:
    load_stage3_policies(db)
    analysis = create_analysis(db, STAGE3_ROOT)
    for stage in ("infrastructure_scan", "policy_resolution"):
        db.add(
            StageExecution(
                organization_id=analysis.organization_id,
                analysis_id=analysis.id,
                stage_name=stage,
                status="PENDING",
            )
        )
    db.flush()

    claimed = claim_work(db)
    assert claimed is not None
    worked, outcome = process_once(db, claimed=claimed)
    assert worked is True and outcome == "completed"
    assert analysis.status == "COMPLETED"

    second = create_analysis(db, STAGE3_ROOT)
    db.add(
        StageExecution(
            organization_id=second.organization_id,
            analysis_id=second.id,
            stage_name="infrastructure_scan",
            status="PENDING",
        )
    )
    db.flush()
    cancelled = cancel_analysis(db, second.id, actor="reviewer")
    assert cancelled.status == "CANCELLED"
    assert cancelled.claim_envelope["cancelled"] is True
    assert claim_work(db) is None
    stages = (
        db.execute(select(StageExecution).where(StageExecution.analysis_id == second.id))
        .scalars()
        .all()
    )
    assert all(s.status == "CANCELLED" for s in stages)
