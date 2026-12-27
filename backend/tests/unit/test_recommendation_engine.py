"""Recommendation Engine unit tests: options, filtering, patch, plan safety (§8, §20.4.4)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.domains.infrastructure_intelligence.service import analyze_repository
from app.domains.policy_engine.effective_policy import resolve_effective_policy
from app.domains.policy_engine.evaluators import evaluate_policy
from app.domains.recommendation_engine.candidate_generation import generate_candidates
from app.domains.recommendation_engine.policy_filtering import filter_candidates
from app.domains.recommendation_engine.ranking import rank_candidates
from app.domains.recommendation_engine.remediation_patterns import (
    assert_hcl_valid,
    generate_source_patch,
)
from app.domains.recommendation_engine.tradeoff_analysis import analyze_tradeoffs
from app.domains.recommendation_engine.validation import derive_plan_actions
from app.shared.contracts.recommendation import PlanAction, RecommendationStatus
from tests.conftest import STAGE3_ROOT, create_analysis, load_stage3_policies


def _prepare(db: Session):
    load_stage3_policies(db)
    analysis = create_analysis(db, STAGE3_ROOT)
    infra = analyze_repository(db, analysis)
    policy = resolve_effective_policy(
        db,
        organization_id=analysis.organization_id,
        project_id=analysis.project_id,
        environment_id=analysis.environment_id,
        analysis_id=analysis.id,
    )
    evaluations = evaluate_policy(policy, infra)
    return infra, policy, evaluations


def test_generates_two_feasible_options_and_preferred_app_sg(db: Session) -> None:
    infra, policy, evaluations = _prepare(db)
    cset = generate_candidates(infra, policy, evaluations, root=STAGE3_ROOT)
    assert len(cset.candidates) >= 2
    filt = filter_candidates(
        cset, snapshot=infra, policy_snapshot=policy, evaluations=evaluations, root=STAGE3_ROOT
    )
    assert len(filt.feasible) >= 2
    assert all(c.policy_compatible for c in filt.feasible)
    tradeoffs = analyze_tradeoffs(filt.feasible)
    options, preferred, notes = rank_candidates(
        filt.feasible,
        snapshot=infra,
        policy_snapshot=policy,
        evaluations=evaluations,
        tradeoffs=tradeoffs,
    )
    assert notes
    change = cset.changes[preferred]
    assert change.pattern_id == "sg-restrict-to-app-sg"
    assert "aws_security_group.ecs_tasks.id" in change.replacements.values()

    patch = generate_source_patch(
        STAGE3_ROOT,
        option_id=preferred,
        source_file=change.source_file,
        resource_type=change.resource_type,
        resource_name=change.resource_name,
        replacements=change.replacements,
        pattern_id=change.pattern_id,
    )
    assert '-  cidr_blocks       = ["0.0.0.0/0"]' in patch.unified_diff
    assert "+  source_security_group_id = aws_security_group.ecs_tasks.id" in patch.unified_diff
    assert patch.generated_by.startswith("deterministic_pattern:")

    actions, destructive, plan_notes = derive_plan_actions(
        infra,
        filt.proposed_state[preferred],
        change.subject,
    )
    assert actions == {change.subject: PlanAction.UPDATE}
    assert destructive is False
    assert plan_notes
    updated = (STAGE3_ROOT / change.source_file).read_text(encoding="utf-8")
    assert_hcl_valid(
        updated, resource_type=change.resource_type, resource_name=change.resource_name
    )
    assert RecommendationStatus.APPROVAL_PENDING.value != "VALIDATED"


def test_unknown_cidr_never_generates_precise_fix(db: Session, tmp_path: Path) -> None:
    root = tmp_path / "unknown_case"
    root.mkdir()
    (root / "main.tf").write_text(
        'resource "aws_security_group_rule" "db" {\n'
        '  type = "ingress"\n'
        "  cidr_blocks = [var.db_cidr]\n"
        "  from_port = 5432\n"
        "  to_port = 5432\n"
        '  protocol = "tcp"\n'
        "}\n",
        encoding="utf-8",
    )
    analysis = create_analysis(db, root)
    infra = analyze_repository(db, analysis)
    policy = resolve_effective_policy(
        db,
        organization_id=analysis.organization_id,
        project_id=analysis.project_id,
        environment_id=analysis.environment_id,
        analysis_id=analysis.id,
    )
    evaluations = evaluate_policy(policy, infra)
    cset = generate_candidates(infra, policy, evaluations, root=root)
    assert cset.candidates == []
