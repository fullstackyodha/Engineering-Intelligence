"""Infrastructure Intelligence unit tests: parser, graph, scanners, coverage (§4, §18)."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import Session

from app.domains.infrastructure_intelligence.service import analyze_repository
from app.shared.contracts.infrastructure import CoverageStatus, RelationshipType, ValueStatus
from tests.conftest import AWS_CASES, STAGE3_ROOT, create_analysis


def test_stage3_parser_preserves_declared_references_and_graph_edges(db: Session) -> None:
    analysis = create_analysis(db, STAGE3_ROOT)
    infra = analyze_repository(db, analysis)
    addrs = {r.terraform_address for r in infra.resources}
    assert "aws_security_group_rule.db_ingress_bad" in addrs
    assert "aws_db_instance.postgres" in addrs
    assert "aws_ecs_service.app" in addrs

    db_rule = next(
        r
        for r in infra.resources
        if r.terraform_address == "aws_security_group_rule.db_ingress_bad"
    )
    assert db_rule.attributes["cidr_blocks"].value == ["0.0.0.0/0"]
    assert db_rule.attributes["security_group_id"].value_status == ValueStatus.INFERRED

    edges = {(e.source_id, e.relationship_type, e.target_id) for e in infra.relationships}
    assert (
        "aws_db_instance.postgres",
        RelationshipType.ATTACHED_TO,
        "aws_security_group.db",
    ) in edges
    assert (
        "aws_ecs_service.app",
        RelationshipType.ATTACHED_TO,
        "aws_security_group.ecs_tasks",
    ) in edges
    assert (
        "aws_ecs_task_definition.app",
        RelationshipType.REFERENCES,
        "aws_db_instance.postgres",
    ) in edges
    assert (
        "aws_ecs_task_definition.app",
        RelationshipType.ASSUMES_ROLE,
        "aws_iam_role.ecs_task",
    ) in edges


def test_stage3_scanner_detects_bad_db_ingress(db: Session) -> None:
    analysis = create_analysis(db, STAGE3_ROOT)
    infra = analyze_repository(db, analysis)
    db_findings = [
        f
        for f in infra.findings
        if "aws_security_group_rule.db_ingress_bad" in f.affected_resources
    ]
    assert len(db_findings) == 1
    assert db_findings[0].rule_id == "EI-NET-001"
    assert db_findings[0].severity == "HIGH"
    assert db_findings[0].evidence_refs
    assert infra.claim_envelope.analysis_mode.value == "SOURCE_STATIC"
    assert "live_aws" not in infra.claim_envelope.coverage


def test_aws_cases_parse_without_crash_and_honor_unknowns(db: Session, tmp_path: Path) -> None:
    assert len(AWS_CASES) == 10
    for path in AWS_CASES:
        case_dir = tmp_path / path.stem
        case_dir.mkdir()
        (case_dir / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
        analysis = create_analysis(db, case_dir, project=path.stem)
        infra = analyze_repository(db, analysis)
        assert infra.resources, path.name
        assert infra.claim_envelope.analysis_mode.value == "SOURCE_STATIC"
        if path.name.startswith("aws10"):
            unknown = [c for c in infra.coverage if c.status == CoverageStatus.UNKNOWN]
            unsupported = [c for c in infra.coverage if c.status == CoverageStatus.UNSUPPORTED]
            assert unknown and unsupported


def test_rds_slice_detects_public_ingress(db: Session) -> None:
    from tests.conftest import RDS_SLICE_ROOT

    analysis = create_analysis(db, RDS_SLICE_ROOT)
    infra = analyze_repository(db, analysis)
    assert any("0.0.0.0/0" in f.description for f in infra.findings)
