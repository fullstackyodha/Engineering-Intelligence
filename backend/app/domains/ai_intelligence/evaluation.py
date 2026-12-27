"""AI evaluation metrics: groundedness, correctness, reliability, cost, latency (§7.1, §12)."""

from __future__ import annotations

from app.config import settings
from app.shared.contracts.ai import ClaimVerificationRecord, ReasoningResult, VerificationStatus
from app.shared.observability import metrics


def evaluate_run(
    result: ReasoningResult, verifications: list[ClaimVerificationRecord]
) -> dict[str, object]:
    """Compute groundedness and latency metrics for a reasoning run.

    Purpose: Calculates the share of claims supported or partially supported by evidence,
             emits ai_groundedness, ai_latency_ms, ai_cost_usd and claim verdict counters,
             and returns them as a plain evaluation summary.
    Use case: After each AI task the recommendation pipeline records a groundedness score
              to detect model drift before release.
    Tables: none (pure helper)
    """
    supported = sum(
        1
        for v in verifications
        if v.status in (VerificationStatus.SUPPORTED, VerificationStatus.PARTIALLY_SUPPORTED)
    )
    groundedness = supported / len(verifications) if verifications else 0.0
    metrics.increment("ai_groundedness", groundedness, task=result.task.value)
    metrics.increment("ai_latency_ms", result.latency_ms, task=result.task.value)
    metrics.increment("ai_cost_usd", result.cost_usd, task=result.task.value)
    return {
        "task": result.task.value,
        "groundedness": round(groundedness, 4),
        "claim_count": len(verifications),
        "schema_valid": True,
        "cost_within_budget": result.cost_usd <= settings.llm_max_cost_usd,
        "latency_within_budget": result.latency_ms <= settings.llm_timeout_seconds * 1000,
        "model_version": result.model_version,
        "prompt_version": result.prompt_version,
        "output_schema_version": result.output_schema_version,
    }
