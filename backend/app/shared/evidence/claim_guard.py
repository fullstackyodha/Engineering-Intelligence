"""Analysis mode claim boundary enforcement (§20.2.1, ADR-045/046)."""

from __future__ import annotations

from enum import Enum

from app.shared.errors import UnsupportedClaimError


class AnalysisMode(str, Enum):
    SOURCE_STATIC = "SOURCE_STATIC"
    RESOLVED_CONFIG = "RESOLVED_CONFIG"
    PLAN_ANALYSIS = "PLAN_ANALYSIS"
    LIVE_CLOUD = "LIVE_CLOUD"
    CORRELATED = "CORRELATED"


ALLOWED_CLAIMS: dict[AnalysisMode, frozenset[str]] = {
    AnalysisMode.SOURCE_STATIC: frozenset(
        {
            "declared_resources",
            "declared_expressions",
            "source_locations",
            "static_rule_outcomes",
            "unknown_values",
            "coverage_gaps",
            "declared_graph_relationships",
        }
    ),
    AnalysisMode.RESOLVED_CONFIG: frozenset(
        {
            "declared_resources",
            "declared_expressions",
            "source_locations",
            "static_rule_outcomes",
            "unknown_values",
            "coverage_gaps",
            "declared_graph_relationships",
            "resolved_module_context",
            "resolved_provider_context",
            "terraform_validation_results",
        }
    ),
    AnalysisMode.PLAN_ANALYSIS: frozenset(
        {
            "declared_resources",
            "declared_expressions",
            "source_locations",
            "static_rule_outcomes",
            "unknown_values",
            "coverage_gaps",
            "declared_graph_relationships",
            "resolved_module_context",
            "resolved_provider_context",
            "terraform_validation_results",
            "planned_actions",
            "plan_visible_values",
        }
    ),
    AnalysisMode.LIVE_CLOUD: frozenset(
        {
            "observed_resources",
            "observed_configurations",
            "observation_timestamp",
            "permission_denied_scope",
            "coverage_gaps",
        }
    ),
    AnalysisMode.CORRELATED: frozenset(
        {
            "declared_resources",
            "declared_expressions",
            "source_locations",
            "static_rule_outcomes",
            "unknown_values",
            "coverage_gaps",
            "declared_graph_relationships",
            "resolved_module_context",
            "resolved_provider_context",
            "terraform_validation_results",
            "planned_actions",
            "plan_visible_values",
            "observed_resources",
            "observed_configurations",
            "observation_timestamp",
            "correlations",
            "drift_candidates",
        }
    ),
}

FORBIDDEN_CLAIMS = frozenset(
    {
        "live_resource_existence",
        "deployed_values",
        "effective_network_reachability",
        "full_compliance",
        "plan_applied",
        "unmapped_cross_account_correlation",
    }
)


def assert_claim_allowed(mode: AnalysisMode, claim: str) -> None:
    """Reject claims outside the analysis mode's claim envelope.

    Purpose: Blocks FORBIDDEN_CLAIMS and any claim not in ALLOWED_CLAIMS for the mode
             (SOURCE_STATIC, RESOLVED_CONFIG or LIVE_CLOUD) by raising
             UnsupportedClaimError.
    Use case: AI output claiming live reachability from a SOURCE_STATIC analysis is marked
              UNSUPPORTED during claim verification.
    Tables: none (pure helper)
    """
    if claim in FORBIDDEN_CLAIMS or claim not in ALLOWED_CLAIMS[mode]:
        raise UnsupportedClaimError(f"Claim '{claim}' is not allowed in mode {mode.value}")
