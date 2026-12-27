"""Claim envelope and coverage aggregation (§20.2.1, §20.2.2, ADR-045/046)."""

from __future__ import annotations

from app.shared.contracts.infrastructure import (
    AnalysisMetadata,
    ClaimEnvelope,
    Coverage,
    CoverageStatus,
    ValidationReport,
)
from app.shared.evidence.claim_guard import AnalysisMode, assert_claim_allowed


def build_claim_envelope(
    metadata: AnalysisMetadata,
    coverage: list[Coverage],
    validation_report: ValidationReport,
    limitation_notes: list[str] | None = None,
) -> ClaimEnvelope:
    """Build the claim envelope, aggregate coverage statuses and limitations.

    Purpose: Selects claims permitted for the analysis mode (static through correlated),
             validates them with assert_claim_allowed, folds parse errors/unresolved
             dependencies and unsupported/unknown coverage into limitations and worst-case
             per-capability statuses, and records scope, evidence timestamp and tool
             versions.
    Use case: A SOURCE_STATIC analysis of the seeded workspace gets declared_resources and
              static_rule_outcomes claims but never planned_actions or live reachability.
    Tables: none (pure helper)
    """
    claims = [
        "declared_resources",
        "declared_expressions",
        "source_locations",
        "static_rule_outcomes",
        "unknown_values",
        "coverage_gaps",
        "declared_graph_relationships",
    ]
    if metadata.analysis_mode in (
        AnalysisMode.RESOLVED_CONFIG,
        AnalysisMode.PLAN_ANALYSIS,
        AnalysisMode.CORRELATED,
    ):
        claims += [
            "resolved_module_context",
            "resolved_provider_context",
            "terraform_validation_results",
        ]
    if metadata.analysis_mode in (AnalysisMode.PLAN_ANALYSIS, AnalysisMode.CORRELATED):
        claims += ["planned_actions", "plan_visible_values"]
    if metadata.analysis_mode in (AnalysisMode.LIVE_CLOUD, AnalysisMode.CORRELATED):
        claims += ["observed_resources", "observed_configurations", "observation_timestamp"]
    if metadata.analysis_mode == AnalysisMode.CORRELATED:
        claims += ["correlations", "drift_candidates"]
    for claim in claims:
        assert_claim_allowed(metadata.analysis_mode, claim)

    limitations = list(limitation_notes or [])
    limitations += validation_report.parse_errors + validation_report.unresolved_dependencies
    limitations += validation_report.partial_result_reasons
    for cov in coverage:
        if cov.status in (
            CoverageStatus.UNSUPPORTED,
            CoverageStatus.UNKNOWN,
            CoverageStatus.PERMISSION_DENIED,
            CoverageStatus.NOT_ASSESSED,
        ):
            limitations.append(f"{cov.status.value}: {cov.scope}/{cov.capability}")

    status_by_capability: dict[str, CoverageStatus] = {}
    for cov in coverage:
        current = status_by_capability.get(cov.capability, CoverageStatus.ASSESSED)
        if cov.status in (
            CoverageStatus.UNSUPPORTED,
            CoverageStatus.UNKNOWN,
            CoverageStatus.PERMISSION_DENIED,
            CoverageStatus.NOT_ASSESSED,
            CoverageStatus.STALE,
        ):
            status_by_capability[cov.capability] = cov.status
        elif current == CoverageStatus.ASSESSED:
            status_by_capability[cov.capability] = cov.status

    return ClaimEnvelope(
        analysis_mode=metadata.analysis_mode,
        scope={
            "organization_id": metadata.organization_id,
            "project_id": metadata.project_id,
            "environment_id": metadata.environment_id,
            "repository_id": metadata.repository_id,
            "commit_sha": metadata.commit_sha,
            "root_module": metadata.root_module,
        },
        evidence_timestamp=metadata.captured_at,
        coverage=status_by_capability,
        limitations=sorted(set(limitations)),
        versions=metadata.tool_versions,
    )
