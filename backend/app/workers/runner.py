"""Durable stage worker: leases, bounded retries with backoff, org quotas, cancellation (§20.2.7).

PostgreSQL is the source of truth; the queue is only a delivery mechanism. A worker
claims an analysis lease, dispatches its stages in order through execute_stage, and
checks cancellation and quota at every stage boundary. Stage rows carry their own
attempt count, error classification and next_retry_at so retries resume without
duplicating completed work (deduplicated by input fingerprint).
"""

from __future__ import annotations

import argparse
import random
import signal
import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models.workflow import Analysis, StageExecution
from app.db.session import SessionLocal, bind_tenant
from app.shared.errors import AnalysisCancelledError, NotFoundError
from app.shared.observability.logging import get_logger, log_event
from app.shared.security.context import RequestContext, reset_context, set_context
from app.workflows.security_assessment import STAGES, run_security_assessment

logger = get_logger(__name__)
_STOP = False


def backoff_seconds(attempt: int, *, base: float = 0.5, cap: float = 30.0) -> float:
    """Exponential backoff with jitter; never negative.

    Purpose: Returns min(cap, base * 2^(attempt-1)) plus random jitter so retries avoid
             thundering herds and never go negative.
    Use case: A retryable provider error on stage attempt 2 schedules next_retry_at a few
              seconds later.
    Tables: none (pure helper)
    """
    return min(cap, base * (2 ** max(attempt - 1, 0))) + random.uniform(0.0, base)


def _within_org_quota(db: Session, organization_id: str) -> bool:
    """Check whether an organization has running analyses below quota.

    Purpose: Counts RUNNING analyses for the organization and compares with
             ORG_WORKER_QUOTA to bound concurrency per tenant.
    Use case: A tenant with two running analyses at quota keeps new analyses queued while
              other tenants proceed.
    Tables: analyses
    """
    running = db.execute(
        select(func.count(Analysis.id)).where(
            Analysis.organization_id == organization_id,
            Analysis.status == "RUNNING",
            Analysis.lease_expires_at > datetime.now(UTC),
        )
    ).scalar_one()
    return running < settings.org_worker_quota


def _next_stage(db: Session, analysis_id: str) -> StageExecution | None:
    """Select the next actionable stage for an analysis.

    Purpose: Loads stage_executions ordered by stage_ordinal, skipping terminal stages and
             RETRYING stages whose next_retry_at is still in the future, returning the
             first pending/failed stage.
    Use case: After a successful infrastructure_scan the worker picks policy_resolution
              next.
    Tables: stage_executions
    """
    rows = (
        db.execute(
            select(StageExecution)
            .where(StageExecution.analysis_id == analysis_id)
            .order_by(StageExecution.stage_ordinal, StageExecution.created_at)
        )
        .scalars()
        .all()
    )
    for row in rows:
        if row.status in ("SUCCEEDED", "SKIPPED", "CANCELLED"):
            continue
        if row.status == "RETRYING" and row.next_retry_at and row.next_retry_at > datetime.now(UTC):
            return None
        return row
    return None


def claim_work(db: Session, *, worker_id: str | None = None) -> Analysis | None:
    """Atomically claim the next eligible analysis without blocking other workers.

    Purpose: Selects a QUEUED or PARTIAL analysis with no or expired lease (SKIP LOCKED
             on PostgreSQL), skips analyses with no actionable next stage, fails exhausted
             ones, enforces the org quota, sets lease_owner and lease_expires_at, moves
             status to RUNNING and commits.
    Use case: Two worker containers polling the queue each claim different analyses
              without double-processing.
    Tables: analyses, stage_executions
    """
    owner = worker_id or f"worker-{uuid.uuid4().hex[:8]}"
    now = datetime.now(UTC)
    q = (
        select(Analysis)
        .where(
            Analysis.status.in_(("QUEUED", "PARTIAL")),
            (Analysis.lease_expires_at.is_(None)) | (Analysis.lease_expires_at <= now),
        )
        .order_by(Analysis.created_at, Analysis.id)
    )
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        q = q.with_for_update(skip_locked=True)
    for analysis in db.execute(q).scalars().all():
        if analysis.claim_envelope.get("cancelled"):
            continue
        stage = _next_stage(db, analysis.id)
        if stage is None:
            continue
        if stage.status == "FAILED" or stage.attempt_count >= stage.max_attempts:
            analysis.status = "FAILED"
            analysis.finished_at = now
            db.commit()
            continue
        if not _within_org_quota(db, analysis.organization_id):
            continue
        analysis.status = "RUNNING"
        analysis.started_at = analysis.started_at or now
        analysis.lease_owner = owner
        analysis.lease_expires_at = now + timedelta(seconds=settings.worker_lease_seconds)
        db.commit()
        return analysis
    db.commit()
    return None


def heartbeat(db: Session, analysis_id: str, *, worker_id: str) -> bool:
    """Extend an active lease; returns False when the lease was lost or cancelled.

    Purpose: Verifies the analysis is still RUNNING under the same lease owner, not
             cancelled and not expired, then pushes lease_expires_at forward; returns
             False when ownership was lost.
    Use case: A long policy evaluation stage keeps its lease alive so another worker does
              not requeue the analysis.
    Tables: analyses
    """
    analysis = db.execute(select(Analysis).where(Analysis.id == analysis_id)).scalar_one_or_none()
    now = datetime.now(UTC)
    if (
        analysis is None
        or analysis.status != "RUNNING"
        or analysis.lease_owner != worker_id
        or analysis.claim_envelope.get("cancelled")
        or (analysis.lease_expires_at and analysis.lease_expires_at <= now)
    ):
        return False
    analysis.lease_expires_at = now + timedelta(seconds=settings.worker_lease_seconds)
    db.commit()
    return True


def _release_lease(analysis: Analysis) -> None:
    """Clear lease ownership fields on an analysis.

    Purpose: Sets lease_owner and lease_expires_at to None when a run finishes, fails or
             is recovered.
    Use case: After process_once completes the analysis is reclaimable or terminal with no
              stale lease.
    Tables: analyses
    """
    analysis.lease_owner = None
    analysis.lease_expires_at = None


def _status_from_stages(db: Session, analysis: Analysis) -> str:
    """Derive the analysis status from its stage execution states.

    Purpose: Maps stage states to CANCELLED when any stage is cancelled, PARTIAL when
             retryable stages remain, FAILED when any stage failed,
             COMPLETED_WITH_WARNINGS for optional AI failures and COMPLETED otherwise.
    Use case: If ai_explanation is optional and fails, the analysis finishes
              COMPLETED_WITH_WARNINGS instead of FAILED.
    Tables: analyses, stage_executions
    """
    rows = (
        db.execute(
            select(StageExecution).where(
                StageExecution.analysis_id == analysis.id,
                StageExecution.stage_name.in_(STAGES),
            )
        )
        .scalars()
        .all()
    )
    if any(r.status == "CANCELLED" for r in rows):
        return "CANCELLED"
    if any(r.status == "RETRYING" for r in rows):
        return "PARTIAL"
    if any(r.status == "FAILED" for r in rows):
        return "FAILED"
    if rows and all(r.status in ("SUCCEEDED", "SKIPPED") for r in rows):
        return (
            "COMPLETED"
            if analysis.status != "COMPLETED_WITH_WARNINGS"
            else "COMPLETED_WITH_WARNINGS"
        )
    return "PARTIAL"


def process_once(
    db: Session, *, worker_id: str | None = None, claimed: Analysis | None = None
) -> tuple[bool, str]:
    """Claim and execute one analysis with lease, context and retry handling.

    Purpose: Claims work, binds RLS and worker context, runs run_security_assessment,
             derives final status, marks retryable provider/timeout failures RETRYING with
             backoff or terminal FAILED, persists status/lease changes and returns
             (processed, outcome).
    Use case: The worker loop calls process_once every poll interval; a transient provider
              error leaves the analysis PARTIAL with a future retry time.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, business_units,
            coverage_records, decision_packages, environments, evidence, finding_occurrences,
            findings, modules, policy_assignments, policy_evaluations, policy_exceptions,
            policy_requirements, policy_snapshots, policy_versions, projects,
            recommendation_anchors, recommendation_options, recommendations, remediation_patches,
            repositories, repository_snapshots, resource_attributes, resource_relationships,
            resources, stage_executions, terraform_files, terraform_roots, validation_reports,
            validation_results
    """
    analysis = claimed or claim_work(db, worker_id=worker_id)
    if analysis is None:
        return False, "idle"
    owner = analysis.lease_owner or worker_id or "worker"
    token = set_context(
        RequestContext(analysis.organization_id, analysis.project_id, analysis.id, actor=owner)
    )
    try:
        bind_tenant(db, organization_id=analysis.organization_id)
        run_security_assessment(db, analysis.id)
        analysis.status = _status_from_stages(db, analysis)
        analysis.finished_at = (
            datetime.now(UTC)
            if analysis.status in ("COMPLETED", "COMPLETED_WITH_WARNINGS", "FAILED", "CANCELLED")
            else None
        )
        _release_lease(analysis)
        db.commit()
        return True, analysis.status.lower()
    except AnalysisCancelledError:
        analysis.status = "CANCELLED"
        analysis.finished_at = datetime.now(UTC)
        _release_lease(analysis)
        db.commit()
        return True, "cancelled"
    except Exception as exc:
        stage = _next_stage(db, analysis.id)
        if stage is not None:
            retryable = (
                "provider" in type(exc).__name__.lower() or "timeout" in type(exc).__name__.lower()
            )
            exhausted = stage.attempt_count >= stage.max_attempts
            stage.status = "RETRYING" if retryable and not exhausted else "FAILED"
            stage.error_classification = (
                "RETRYABLE"
                if retryable and not exhausted
                else ("EXHAUSTED" if exhausted else "NON_RETRYABLE")
            )
            stage.error_message = f"{type(exc).__name__}: {getattr(exc, 'detail', str(exc))}"[:2048]
            stage.ended_at = datetime.now(UTC)
            if stage.status == "RETRYING":
                stage.next_retry_at = datetime.now(UTC) + timedelta(
                    seconds=backoff_seconds(stage.attempt_count)
                )
        analysis.status = _status_from_stages(db, analysis)
        if analysis.status == "PARTIAL":
            analysis.finished_at = None
        else:
            analysis.finished_at = datetime.now(UTC)
        _release_lease(analysis)
        db.commit()
        log_event(
            logger,
            "worker_stage_failed",
            analysis_id=analysis.id,
            stage=stage.stage_name if stage else None,
            error_class=stage.error_classification if stage else "NON_RETRYABLE",
            attempt=stage.attempt_count if stage else 0,
        )
        return True, "failed"
    finally:
        reset_context(token)


def cancel_analysis(db: Session, analysis_id: str, *, actor: str) -> Analysis:
    """Record cancellation; already-created immutable artifacts remain auditable.

    Purpose: Marks the analysis CANCELLED with finished_at, stores cancelled flags in the
             claim envelope and sets pending/retrying stages CANCELLED while preserving
             immutable artifacts and recording the actor.
    Use case: POST /internal/v1/analyses/{id}/cancel stops pending stages for
              stage3-project without deleting evidence.
    Tables: analyses, stage_executions
    """
    analysis = db.execute(select(Analysis).where(Analysis.id == analysis_id)).scalar_one_or_none()
    if analysis is None:
        raise NotFoundError("Analysis not found")
    analysis.status = "CANCELLED"
    analysis.finished_at = datetime.now(UTC)
    analysis.claim_envelope = {**analysis.claim_envelope, "cancelled": True, "cancelled_by": actor}
    for stage in (
        db.execute(
            select(StageExecution).where(
                StageExecution.analysis_id == analysis_id,
                StageExecution.status.in_(("PENDING", "RETRYING", "WAITING")),
            )
        )
        .scalars()
        .all()
    ):
        stage.status = "CANCELLED"
        stage.cancelled = True
        stage.next_retry_at = None
    db.commit()
    return analysis


def recover_expired_leases(db: Session) -> int:
    """Requeue analyses whose worker lease expired before completion.

    Purpose: Finds RUNNING analyses with expired lease_expires_at, releases their leases,
             marks interrupted stages RETRYING with backoff and returns the recovered
             count.
    Use case: After a worker pod crash, the next worker loop recovers the orphaned
              analysis and resumes at its current stage.
    Tables: analyses, stage_executions
    """
    now = datetime.now(UTC)
    rows = (
        db.execute(
            select(Analysis).where(
                Analysis.status == "RUNNING",
                Analysis.lease_expires_at <= now,
            )
        )
        .scalars()
        .all()
    )
    for analysis in rows:
        _release_lease(analysis)
        analysis.status = "PARTIAL"
        for stage in (
            db.execute(
                select(StageExecution).where(
                    StageExecution.analysis_id == analysis.id,
                    StageExecution.status == "RUNNING",
                )
            )
            .scalars()
            .all()
        ):
            stage.status = "RETRYING" if stage.attempt_count < stage.max_attempts else "FAILED"
            stage.error_classification = (
                "RETRYABLE" if stage.attempt_count < stage.max_attempts else "EXHAUSTED"
            )
            stage.next_retry_at = now + timedelta(seconds=backoff_seconds(stage.attempt_count))
    db.commit()
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for the durable analysis worker loop.

    Purpose: Parses --once, --poll and --worker-id, recovers expired leases, calls
             process_once repeatedly and sleeps between idle polls until interrupted.
    Use case: The infra-worker Compose service runs `python -m app.workers.runner` against
              the shared PostgreSQL queue.
    Tables: ai_claims, ai_context_snapshots, ai_task_runs, analyses, business_units,
            coverage_records, decision_packages, environments, evidence, finding_occurrences,
            findings, modules, policy_assignments, policy_evaluations, policy_exceptions,
            policy_requirements, policy_snapshots, policy_versions, projects,
            recommendation_anchors, recommendation_options, recommendations, remediation_patches,
            repositories, repository_snapshots, resource_attributes, resource_relationships,
            resources, stage_executions, terraform_files, terraform_roots, validation_reports,
            validation_results
    """
    parser = argparse.ArgumentParser(description="Engineering Intelligence durable stage worker")
    parser.add_argument(
        "--once", action="store_true", help="Process at most one claimed analysis and exit"
    )
    parser.add_argument("--poll", type=float, default=2.0, help="Idle poll interval in seconds")
    parser.add_argument(
        "--worker-id", default=settings.worker_id, help="Stable lease owner identifier"
    )
    args = parser.parse_args(argv)
    worker_id = args.worker_id

    def _stop(_signum: int, _frame: object) -> None:
        global _STOP
        _STOP = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    db = SessionLocal()
    try:
        while not _STOP:
            recovered = recover_expired_leases(db)
            worked, outcome = process_once(db, worker_id=worker_id)
            log_event(logger, "worker_tick", worked=worked, outcome=outcome, recovered=recovered)
            if args.once:
                return 0
            if not worked:
                time.sleep(args.poll)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
