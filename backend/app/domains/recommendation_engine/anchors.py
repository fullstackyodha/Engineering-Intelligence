"""Derive line-anchored, policy-bound recommendations for IDE inline display (§8.5, ADR-047)."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.recommendation import RecommendationAnchorRecord
from app.domains.recommendation_engine.remediation_patterns import _BLOCK_RE, locate_block
from app.shared.contracts.infrastructure import InfrastructureSnapshot
from app.shared.contracts.recommendation import (
    DecisionPackage,
    PlanAction,
    RecommendationAnchor,
)
from app.shared.versioning import CONTRACT_SCHEMA_VERSION

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _anchored_lines(diff: str, *, removed: bool = True) -> list[int]:
    """Return 1-based line numbers in the before-file (or after-file for pure additions).

    Purpose: Parses unified diff hunk headers to return the 1-based lines in the
             before-file that the patch touches (falling back to after-file lines for pure
             additions).
    Use case: The ORG-NET-01 remediation diff yields anchor line 46 on rds.tf for the
              inline VS Code decoration.
    Tables: none (pure helper)
    """
    old_line = 0
    new_line = 0
    removed_lines: list[int] = []
    added_lines: list[int] = []
    for raw in diff.splitlines():
        hunk = _HUNK_RE.match(raw)
        if hunk:
            old_line = int(hunk.group(1))
            new_line = int(hunk.group(2))
            continue
        if raw.startswith("---") or raw.startswith("+++"):
            continue
        if raw.startswith("-"):
            removed_lines.append(old_line)
            old_line += 1
        elif raw.startswith("+"):
            added_lines.append(new_line)
            new_line += 1
        elif raw.startswith(" "):
            old_line += 1
            new_line += 1
    return removed_lines if removed and removed_lines else added_lines


def _policy_binding(
    package: DecisionPackage, target_resources: list[str]
) -> tuple[str, str | None, str, list[str]]:
    """Find the FAIL evaluation that triggered this recommendation and its policy lineage.

    Purpose: Matches decision-package policy outcomes against the recommendation's target
             resources to return the triggering requirement id, policy version, scope and
             related requirement ids.
    Use case: The anchor for rds.tf:46 is labelled ORG-NET-01 and the policy version that
              produced the failure.
    Tables: none (pure helper)
    """
    for outcome in package.policy_outcomes:
        if outcome.get("outcome") != "FAIL":
            continue
        subject = str(outcome.get("subject_id") or "")
        if not target_resources or any(
            t == subject or t.endswith(subject) for t in target_resources
        ):
            return (
                str(outcome.get("requirement_id") or ""),
                outcome.get("policy_version_id"),
                str(outcome.get("policy_scope") or "ORG"),
                [str(r) for r in outcome.get("evidence_refs", [])],
            )
    fails = [o for o in package.policy_outcomes if o.get("outcome") == "FAIL"]
    if fails:
        first = fails[0]
        return (
            str(first.get("requirement_id") or ""),
            first.get("policy_version_id"),
            str(first.get("policy_scope") or "ORG"),
            [str(r) for r in first.get("evidence_refs", [])],
        )
    return "", None, "ORG", []


def _tf_address(
    snapshot: InfrastructureSnapshot, source_file: str, line: int, root: Path | None = None
) -> str:
    """Resolve the exact Terraform resource block containing the anchored line.

    Purpose: Scans the source file (or snapshot resources fallback) to find the
             resource/data block whose braces span the anchor line and returns its
             provider address such as aws_security_group_rule.db_ingress.
    Use case: A red line inside rds.tf line 46 is attributed to the enclosing
              aws_security_group_rule block for review.
    Tables: none (pure helper)
    """
    lines: list[str] | None = None
    if root is not None:
        path = (root / source_file).resolve()
        if path.is_relative_to(root.resolve()) and path.is_file():
            lines = path.read_text(encoding="utf-8").splitlines()
    if lines is not None:
        for raw in lines:
            match = _BLOCK_RE.match(raw)
            if not match:
                continue
            try:
                start, end = locate_block(lines, match.group("type"), match.group("name"))
            except Exception:  # noqa: BLE001 - best-effort block location
                continue
            if start + 1 <= line <= end + 1:
                return f"{match.group('type')}.{match.group('name')}"
    for resource in snapshot.resources:
        if resource.source_file != source_file:
            continue
        start, end = (
            (resource.source_line_range or [0, 0])[0],
            (resource.source_line_range or [0, 0])[-1],
        )
        if start <= line <= max(end, start + 200):
            return resource.terraform_address
    return source_file


def _finding_id(snapshot: InfrastructureSnapshot, source_file: str, tf_address: str) -> str | None:
    """Map a source file and resource address to a scanner finding id.

    Purpose: Finds the first snapshot finding affected by the given Terraform address or
             source file so anchors can reference it.
    Use case: The anchor payload includes the finding id of the world-open ingress rule.
    Tables: none (pure helper)
    """
    for finding in snapshot.findings:
        if tf_address in finding.affected_resources or (
            finding.source_location and source_file in finding.source_location
        ):
            return finding.finding_id
    return None


def build_anchors(
    package: DecisionPackage,
    snapshot: InfrastructureSnapshot,
    *,
    workspace_fingerprint: str | None = None,
    business_unit_id: str | None = None,
    policy_scopes: dict[str, tuple[str | None, str]] | None = None,
    root: Path | None = None,
) -> list[RecommendationAnchor]:
    """Produce one anchor per (option, changed line span) from validated patches.

    Purpose: For every remediation patch with a unified diff, computes anchored line
             spans, resolves the Terraform address, binds the triggering policy
             requirement, marks preferred options and emits RecommendationAnchor payloads
             with before/after replacement context.
    Use case: The seeded assessment produces red anchor rds.tf:46 for ORG-NET-01 with the
              suggested source_security_group_id line so `ei review` and VS Code can
              decorate it.
    Tables: none (pure helper)
    """
    options = {o.option_id: o for o in package.recommendation.options}
    plan_actions = (package.validation.plan_actions if package.validation else {}) or {}
    anchors: list[RecommendationAnchor] = []
    policy_scopes = policy_scopes or {}

    for patch in package.patches:
        option = options.get(patch.option_id)
        if option is None:
            continue
        lines = _anchored_lines(patch.unified_diff)
        if not lines:
            lines = [int(patch.source_range[0])] if patch.source_range else [1]
        start = min(lines)
        end = max(min(start + 3, max(lines)), max(lines))
        requirement_id, version_id, scope, evidence_refs = _policy_binding(
            package, option.target_resources
        )
        if requirement_id in policy_scopes:
            version_id, scope = policy_scopes[requirement_id]
        tf_address = _tf_address(snapshot, patch.source_file, start, root)
        anchors.append(
            RecommendationAnchor(
                schema_version=CONTRACT_SCHEMA_VERSION,
                analysis_id=package.analysis_id,
                organization_id=package.organization_id,
                business_unit_id=business_unit_id,
                project_id=package.project_id,
                environment_id=snapshot.metadata.environment_id,
                repository_id=snapshot.metadata.repository_id,
                commit_sha=snapshot.metadata.commit_sha,
                workspace_fingerprint=workspace_fingerprint,
                file_path=patch.source_file,
                line_start=start,
                line_end=end,
                tf_address=tf_address,
                requirement_id=requirement_id,
                policy_version_id=version_id,
                policy_scope=scope,
                finding_id=_finding_id(snapshot, patch.source_file, tf_address),
                option_id=patch.option_id,
                preferred_option_id=package.recommendation.preferred_option_id,
                is_preferred=patch.option_id == package.recommendation.preferred_option_id,
                before_text=patch.before,
                after_text=patch.after,
                unified_diff=patch.unified_diff,
                summary=option.summary,
                plan_action=plan_actions.get(tf_address, PlanAction.NO_OP),
                destructive=bool(package.validation and package.validation.destructive),
                validation_status=option.validation_status,
                evidence_refs=evidence_refs,
                assumptions=list(option.assumptions),
                ai_assumptions=list(option.ai_assumptions),
                evidence_gaps=list(option.evidence_gaps),
                reviewer_questions=list(option.reviewer_questions),
            )
        )
    return anchors


def persist_anchors(db: Session, anchors: list[RecommendationAnchor]) -> int:
    """Idempotently store recommendation anchors for an analysis.

    Purpose: Inserts anchors that do not already exist for the (analysis_id, option_id,
             file_path, line_start) key and returns the number of newly created rows.
    Use case: Re-running an assessment pipeline or seeding demo data never duplicates the
              rds.tf:46 anchor row.
    Tables: recommendation_anchors
    """
    existing = (
        {
            (r.analysis_id, r.option_id, r.file_path, r.line_start)
            for r in db.execute(
                select(RecommendationAnchorRecord).where(
                    RecommendationAnchorRecord.analysis_id == anchors[0].analysis_id
                )
            )
            .scalars()
            .all()
        }
        if anchors
        else set()
    )
    created = 0
    for anchor in anchors:
        key = (anchor.analysis_id, anchor.option_id, anchor.file_path, anchor.line_start)
        if key in existing:
            continue
        db.add(
            RecommendationAnchorRecord(
                organization_id=anchor.organization_id,
                analysis_id=anchor.analysis_id,
                workspace_fingerprint=anchor.workspace_fingerprint,
                file_path=anchor.file_path,
                line_start=anchor.line_start,
                line_end=anchor.line_end,
                requirement_id=anchor.requirement_id,
                option_id=anchor.option_id,
                preferred_option_id=anchor.preferred_option_id,
                payload=anchor.model_dump(mode="json"),
            )
        )
        existing.add(key)
        created += 1
    db.flush()
    return created
