"""Optional LangGraph orchestration adapter over the durable stage state machine (§20.7).

The relational stage tables remain the source of truth. When LANGGRAPH_ENABLED=true
and the optional `langgraph` package is installed, stage dependencies are expressed
as a directed graph executed in topological order; otherwise the deterministic
ordered dispatcher is used. No autonomous replanning or apply is permitted.
"""

from __future__ import annotations

from typing import Any

from app.workflows.security_assessment import STAGES

STAGE_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "infrastructure_scan": (),
    "policy_resolution": ("infrastructure_scan",),
    "policy_evaluation": ("policy_resolution", "infrastructure_scan"),
    "ai_explanation": ("policy_evaluation",),
    "recommendation": ("policy_evaluation",),
    "validation": ("recommendation",),
    "ai_recommendation_enrichment": ("validation",),
    "decision_package": ("validation", "ai_explanation", "ai_recommendation_enrichment"),
}


def topological_stages() -> list[str]:
    """Return STAGES in dependency order; deterministically tie-break by STAGES order.

    Purpose: Repeatedly selects ready stages whose dependencies are satisfied,
             tie-breaking deterministically by STAGES order and raising on cycles.
    Use case: The workflow adapter exposes the dependency-ordered stage plan while
              stage_executions remains the authoritative state.
    Tables: none (pure helper)
    """
    remaining = set(STAGES)
    ordered: list[str] = []
    while remaining:
        ready = sorted(
            (s for s in remaining if set(STAGE_DEPENDENCIES.get(s, ())) <= set(ordered)),
            key=lambda s: STAGES.index(s),
        )
        if not ready:
            raise ValueError("Cycle detected in stage dependency graph")
        ordered.append(ready[0])
        remaining.remove(ready[0])
    return ordered


def execution_plan(*, enabled: bool) -> dict[str, Any]:
    """Build the stage execution plan description.

    Purpose: Returns orchestrator mode, ordered stages, dependency map, authoritative
             state marker and autonomous_apply=false for inspection.
    Use case: The LangGraph adapter can report its plan to operators while guaranteeing no
              autonomous apply.
    Tables: none (pure helper)
    """
    stages = topological_stages() if enabled else list(STAGES)
    return {
        "orchestrator": "langgraph" if enabled else "deterministic_stage_machine",
        "stages": stages,
        "dependencies": {k: list(v) for k, v in STAGE_DEPENDENCIES.items()},
        "authoritative_state": "stage_executions",
        "autonomous_apply": False,
    }
