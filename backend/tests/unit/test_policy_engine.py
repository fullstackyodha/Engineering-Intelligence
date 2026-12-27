"""Policy Engine unit tests: deterministic evaluation, conflicts, exceptions (§6, §20.3.2)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app.db.models.policy import PolicyExceptionRecord
from app.domains.infrastructure_intelligence.service import analyze_repository
from app.domains.policy_engine.effective_policy import resolve_effective_policy
from app.domains.policy_engine.evaluators import evaluate_policy
from app.shared.contracts.policy import Outcome
from tests.conftest import STAGE3_ROOT, create_analysis, load_stage3_policies


def test_effective_snapshot_and_evaluations(db: Session) -> None:
    load_stage3_policies(db)
    analysis = create_analysis(db, STAGE3_ROOT)
    infra = analyze_repository(db, analysis)
    snapshot = resolve_effective_policy(
        db,
        organization_id=analysis.organization_id,
        project_id=analysis.project_id,
        environment_id=analysis.environment_id,
        analysis_id=analysis.id,
        analysis_time=infra.metadata.captured_at,
    )
    assert {r.requirement_id for r in snapshot.requirements} == {
        "ORG-NET-01",
        "ORG-DB-02",
        "ORG-DB-03",
        "ORG-IAM-04",
        "PROJECT-OPS-01",
    }
    assert len(snapshot.policy_versions) == 2
    outcomes = {
        (e.requirement_id, e.subject_id): e.outcome for e in evaluate_policy(snapshot, infra)
    }
    assert outcomes[("ORG-NET-01", "aws_security_group_rule.db_ingress_bad")] == Outcome.FAIL
    assert outcomes[("ORG-DB-02", "aws_db_instance.postgres")] == Outcome.PASS
    assert outcomes[("ORG-DB-03", "aws_db_instance.postgres")] == Outcome.PASS
    assert outcomes[("ORG-IAM-04", "aws_ecs_task_definition.app")] == Outcome.PASS
    assert outcomes[("PROJECT-OPS-01", "aws_cloudwatch_log_group.app")] == Outcome.PASS


def test_expired_exception_does_not_suppress_fail(db: Session) -> None:
    load_stage3_policies(db)
    analysis = create_analysis(db, STAGE3_ROOT)
    infra = analyze_repository(db, analysis)
    snapshot = resolve_effective_policy(
        db,
        organization_id=analysis.organization_id,
        project_id=analysis.project_id,
        environment_id=analysis.environment_id,
        analysis_id=analysis.id,
    )
    now = datetime.now(UTC)
    db.add(
        PolicyExceptionRecord(
            organization_id=analysis.organization_id,
            exception_id="exc-expired",
            requirement_id="ORG-NET-01",
            scope={"organization_id": analysis.organization_id},
            reason="temporary",
            compensating_controls=["manual review"],
            approver="reviewer",
            status="ACTIVE",
            valid_from=now - timedelta(days=10),
            expires_at=now - timedelta(days=1),
        )
    )
    db.flush()
    snapshot = resolve_effective_policy(
        db,
        organization_id=analysis.organization_id,
        project_id=analysis.project_id,
        environment_id=analysis.environment_id,
        analysis_id=analysis.id,
    )
    assert snapshot.resolved_exceptions == []
    evs = evaluate_policy(snapshot, infra)
    assert any(e.requirement_id == "ORG-NET-01" and e.outcome == Outcome.FAIL for e in evs)
