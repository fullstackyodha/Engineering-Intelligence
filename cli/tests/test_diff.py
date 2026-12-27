"""Parity tests mirroring ide/vscode/src/diff.test.ts."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ei.diff import (  # noqa: E402
    after_lines,
    anchor_key,
    before_lines,
    compute_inline_diff,
    document_lines,
    locate_block,
    plan_file_edits,
    proposed_lines,
    removed_lines,
)


def make_anchor(**overrides: object) -> dict:
    anchor: dict = {
        "schema_version": "1.3",
        "analysis_id": "analysis-1",
        "organization_id": "demo-org",
        "project_id": "stage3-project",
        "file_path": "rds.tf",
        "line_start": 46,
        "line_end": 46,
        "tf_address": "aws_security_group_rule.db_ingress_bad",
        "requirement_id": "ORG-NET-01",
        "policy_version_id": "ORG-BASELINE-v1.0",
        "policy_scope": "ORG",
        "option_id": "opt:a4756962948f",
        "is_preferred": True,
        "before_text": "\n".join(
            [
                'resource "aws_security_group_rule" "db_ingress_bad" {',
                '  type              = "ingress"',
                '  description       = "BAD: Postgres open to internet"',
                "  from_port         = 5432",
                "  to_port           = 5432",
                '  protocol          = "tcp"',
                '  cidr_blocks       = ["0.0.0.0/0"]',
                "  security_group_id = aws_security_group.db.id",
                "}",
            ]
        ),
        "after_text": "\n".join(
            [
                'resource "aws_security_group_rule" "db_ingress_bad" {',
                '  type              = "ingress"',
                '  description       = "BAD: Postgres open to internet"',
                "  from_port         = 5432",
                "  to_port           = 5432",
                '  protocol          = "tcp"',
                "  security_group_id = aws_security_group.db.id",
                "  source_security_group_id = aws_security_group.ecs_tasks.id",
                "}",
            ]
        ),
        "unified_diff": "\n".join(
            [
                "--- a/rds.tf",
                "+++ b/rds.tf",
                "@@ -43,8 +43,8 @@",
                "   from_port         = 5432",
                "   to_port           = 5432",
                '   protocol          = "tcp"',
                '-  cidr_blocks       = ["0.0.0.0/0"]',
                "   security_group_id = aws_security_group.db.id",
                "+  source_security_group_id = aws_security_group.ecs_tasks.id",
                " }",
            ]
        ),
        "summary": "Replace open CIDR with ECS tasks security group",
        "plan_action": "update",
        "destructive": False,
        "validation_status": "VALIDATED",
        "evidence_refs": [],
        "assumptions": [],
        "ai_assumptions": [],
        "evidence_gaps": [],
        "reviewer_questions": [],
    }
    anchor.update(overrides)
    return anchor


FILE = "\n".join(
    [
        "# Terraform",
        "",
        'resource "aws_security_group_rule" "db_ingress_bad" {',
        '  type              = "ingress"',
        '  description       = "BAD: Postgres open to internet"',
        "  from_port         = 5432",
        "  to_port           = 5432",
        '  protocol          = "tcp"',
        '  cidr_blocks       = ["0.0.0.0/0"]',
        "  security_group_id = aws_security_group.db.id",
        "}",
        "",
        'resource "aws_db_instance" "postgres" {',
        '  identifier = "postgres"',
        "}",
    ]
)


def test_diff_helpers_extract_proposed_and_removed_lines():
    a = make_anchor()
    assert proposed_lines(a["unified_diff"]) == [
        "  source_security_group_id = aws_security_group.ecs_tasks.id"
    ]
    assert removed_lines(a["unified_diff"]) == ['  cidr_blocks       = ["0.0.0.0/0"]']
    assert len(before_lines(a)) == 9
    assert len(after_lines(a)) == 9


def test_compute_inline_diff_isolates_changed_red_and_green_lines():
    diff = compute_inline_diff(make_anchor())
    assert diff.redOffsets == [6]
    assert diff.greenLines == ["  source_security_group_id = aws_security_group.ecs_tasks.id"]
    assert diff.greenAfterOffset == 6


def test_locate_block_matches_and_relocates_after_line_shifts():
    a = make_anchor(line_start=9, line_end=9)
    lines = document_lines(FILE)
    loc = locate_block(a, lines)
    assert loc is not None and (loc.startLine1, loc.endLine1) == (3, 11)

    shifted = document_lines("\n".join(["# extra 1", "# extra 2", *lines]))
    loc = locate_block(a, shifted)
    assert loc is not None and (loc.startLine1, loc.endLine1) == (5, 13)

    edited = [line.replace("0.0.0.0/0", "10.0.0.0/8") for line in lines]
    assert locate_block(a, edited) is None


def test_plan_file_edits_orders_descending_and_skips_stale_or_overlapping():
    lines = document_lines(FILE)
    first = make_anchor(line_start=9, line_end=9, option_id="opt:1")
    second = make_anchor(
        line_start=14,
        line_end=14,
        option_id="opt:2",
        requirement_id="ORG-DATA-01",
        before_text='resource "aws_db_instance" "postgres" {\n  identifier = "postgres"\n}',
        after_text='resource "aws_db_instance" "postgres" {\n  identifier = "postgres"\n  encrypted = true\n}',
    )
    overlapping = make_anchor(
        line_start=9, line_end=9, option_id="opt:3", requirement_id="ORG-NET-02"
    )
    stale = make_anchor(
        line_start=20,
        line_end=20,
        option_id="opt:4",
        requirement_id="ORG-NET-03",
        before_text='resource "aws_stale" "missing" {\n  value = true\n}',
        after_text='resource "aws_stale" "missing" {\n  value = false\n}',
    )

    plan = plan_file_edits([first, second, overlapping, stale], lines)
    assert [(e.key, e.startLine1, e.endLine1) for e in plan.edits] == [
        (anchor_key(second), 13, 15),
        (anchor_key(first), 3, 11),
    ]
    assert len(plan.skipped) == 2
    assert any(s.reason == "overlaps another suggestion" for s in plan.skipped)
    assert any(s.reason == "anchor text no longer matches buffer" for s in plan.skipped)


def test_anchor_key_is_stable_across_path_separators():
    a = make_anchor(file_path="sub\\dir\\main.tf")
    b = make_anchor(file_path="sub/dir/main.tf")
    assert anchor_key(a) == anchor_key(b)
