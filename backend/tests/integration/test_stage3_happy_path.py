"""Stage 3 §20.4.4 happy path, determinism and failure behavior."""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.recommendation import (
    RecommendationOptionRecord,
    RecommendationRecord,
    RemediationPatchRecord,
    ValidationResultRecord,
)
from app.domains.infrastructure_intelligence.execution import ALLOWED_COMMANDS
from app.shared.contracts.policy import Outcome
from app.shared.contracts.recommendation import PlanAction, RecommendationStatus
from app.workflows.security_assessment import run_security_assessment
from tests.conftest import STAGE3_ROOT, create_analysis, load_stage3_policies


def _package_signature(pkg) -> tuple:
    outcomes = sorted(
        (o["requirement_id"], o["subject_id"], o["outcome"])
        for o in pkg.policy_outcomes
        if o["outcome"] != Outcome.NOT_APPLICABLE.value
    )
    options = sorted(
        (c.option_id, c.pattern_id, c.priority_band, c.policy_compatible)
        for c in pkg.recommendation.options
    )
    claims = sorted((c["status"], c["claim_text"]) for c in pkg.ai_verified_claims)
    return (
        outcomes,
        options,
        claims,
        pkg.recommendation.preferred_option_id,
        pkg.validation.plan_actions,
        pkg.validation.post_change_policy_outcomes,
    )


def test_stage3_end_to_end_and_repeatability(db: Session) -> None:
    logging.disable(logging.CRITICAL)
    load_stage3_policies(db)
    results = []
    for _ in range(2):
        analysis = create_analysis(db, STAGE3_ROOT)
        pkg = run_security_assessment(db, analysis.id)
        results.append((analysis, pkg))

    first, pkg = results[0]
    assert first.status == "COMPLETED"
    outcomes = {
        (o["requirement_id"], o["subject_id"]): o["outcome"]
        for o in pkg.policy_outcomes
        if o["outcome"] != Outcome.NOT_APPLICABLE.value
    }
    assert outcomes[("ORG-NET-01", "aws_security_group_rule.db_ingress_bad")] == Outcome.FAIL.value
    assert outcomes[("ORG-DB-02", "aws_db_instance.postgres")] == Outcome.PASS.value
    assert outcomes[("ORG-DB-03", "aws_db_instance.postgres")] == Outcome.PASS.value
    assert outcomes[("ORG-IAM-04", "aws_ecs_task_definition.app")] == Outcome.PASS.value
    assert outcomes[("PROJECT-OPS-01", "aws_cloudwatch_log_group.app")] == Outcome.PASS.value

    assert len(pkg.recommendation.options) >= 2
    assert pkg.ai_verified_claims and all(
        c["status"] == "SUPPORTED" for c in pkg.ai_verified_claims
    )
    preferred = pkg.recommendation.preferred_option_id
    assert preferred in {c.option_id for c in pkg.recommendation.options}
    assert pkg.validation.status == "STATIC_ASSESSED"
    assert pkg.recommendation.validation_status == RecommendationStatus.APPROVAL_PENDING
    assert pkg.validation.plan_actions == {
        "aws_security_group_rule.db_ingress_bad": PlanAction.UPDATE
    }
    assert pkg.validation.destructive is False
    assert pkg.validation.post_change_policy_outcomes == {"ORG-NET-01": Outcome.PASS.value}
    assert len(pkg.patches) == 1
    assert (
        "source_security_group_id = aws_security_group.ecs_tasks.id" in pkg.patches[0].unified_diff
    )
    assert "apply" not in ALLOWED_COMMANDS
    assert pkg.versions["contract_schema"] == "1.0.0"
    assert pkg.versions["ai_model"] and pkg.versions["ai_prompt"]
    assert len(pkg.versions) >= 10

    assert _package_signature(results[0][1]) == _package_signature(results[1][1])

    # Persistence of immutable decision artifacts
    assert db.execute(select(RecommendationRecord)).scalars().all()
    assert db.execute(select(RecommendationOptionRecord)).scalars().all()
    assert db.execute(select(RemediationPatchRecord)).scalars().all()
    assert db.execute(select(ValidationResultRecord)).scalars().all()


def test_provider_outage_keeps_deterministic_results(db: Session) -> None:
    from app.db.models.workflow import StageExecution
    from app.domains.ai_intelligence.gateway import LLMGateway
    from app.shared.errors import ProviderError

    class OutageGateway(LLMGateway):
        def complete(self, request):  # type: ignore[no-untyped-def]
            raise ProviderError("upstream timeout")

    load_stage3_policies(db)
    analysis = create_analysis(db, STAGE3_ROOT)
    pkg = run_security_assessment(db, analysis.id, gateway=OutageGateway())
    stage = db.execute(
        select(StageExecution).where(
            StageExecution.analysis_id == analysis.id, StageExecution.stage_name == "ai_explanation"
        )
    ).scalar_one()
    assert analysis.status == "COMPLETED_WITH_WARNINGS"
    assert stage.status == "RETRYING"
    assert stage.error_classification == "RETRYABLE"
    assert pkg.policy_outcomes and pkg.patches
    assert "AI explanation unavailable" in " ".join(analysis.limitations)
