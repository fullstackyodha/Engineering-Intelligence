"""Task-oriented LLM Gateway: routing, limits, retries, usage metadata (§7.1, §7.3, ADR-029)."""

from __future__ import annotations

import json
import random
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.config import settings
from app.domains.ai_intelligence.providers import ProviderAdapter, ProviderResponse, get_provider
from app.shared.contracts.ai import AITask
from app.shared.errors import InvalidInputError, ProviderError
from app.shared.observability import metrics
from app.shared.observability.logging import get_logger, log_event
from app.shared.security.redaction import redact_secrets

logger = get_logger(__name__)


@dataclass(frozen=True)
class CompletionRequest:
    task: AITask
    system: str
    user: str
    max_tokens: int | None = None  # None uses the task profile ceiling


@dataclass(frozen=True)
class ModelProfile:
    tier: str
    model: str
    max_tokens: int
    timeout_seconds: float
    max_cost_usd: float


# Task needs by quality, latency and cost (§7.1). One provider in v1 (§7.3), with
# a single configured model by default; per-task models can be selected through
# LLM_TASK_MODEL_PROFILES without adding a provider or changing domain code.
_TASK_NEEDS: dict[AITask, tuple[str, int, float, float]] = {
    # (tier, max_tokens, timeout_seconds, max_cost_usd)
    AITask.POLICY_REQUIREMENT_EXTRACTION: ("FAST_EXTRACTION", 1600, 12.0, 0.15),
    AITask.POLICY_AMBIGUITY_ANALYSIS: ("DEEP_REASONING", 2200, 20.0, 0.25),
    AITask.FINDING_CONTEXTUALIZATION: ("BALANCED_EXPLANATION", 1800, 16.0, 0.20),
    AITask.FINDING_CORRELATION: ("DEEP_REASONING", 2200, 20.0, 0.25),
    AITask.REMEDIATION_CANDIDATE_GENERATION: ("DEEP_REASONING", 2400, 20.0, 0.30),
    AITask.TRADEOFF_ANALYSIS: ("DEEP_REASONING", 3000, 25.0, 0.40),
    AITask.ARCHITECTURE_ASSESSMENT: ("DEEP_REASONING", 3000, 25.0, 0.40),
}
_OVERRIDE_KEYS = frozenset({"model", "max_tokens", "timeout_seconds", "max_cost_usd"})


class ModelRouter:
    """Select model, token, timeout and cost budgets by task (§7.1, ADR-029)."""

    def __init__(self, overrides: Mapping[str, Any] | None = None) -> None:
        """Build per-task model profiles from defaults and overrides.

        Purpose: Parses LLM_TASK_MODEL_PROFILES overrides and builds a ModelProfile (tier,
                 model, token, timeout and cost caps) for every AI task at gateway
                 start-up.
        Use case: An operator raises max_tokens for POLICY_REQUIREMENT_EXTRACTION via
                  environment configuration; unrelated tasks keep their tier defaults.
        Tables: none (pure helper)
        """
        self._overrides = self._parse(overrides if overrides is not None else self._env_overrides())
        self._profiles: dict[AITask, ModelProfile] = {
            task: self._build_profile(task, need) for task, need in _TASK_NEEDS.items()
        }

    @staticmethod
    def _env_overrides() -> Mapping[str, Any]:
        """Parse task model overrides from the environment variable.

        Purpose: Reads LLM_TASK_MODEL_PROFILES and validates that it is a JSON object,
                 raising InvalidInputError on malformed configuration.
        Use case: A typo in the deployment configmap fails fast at gateway construction
                  with a clear configuration error.
        Tables: none (pure helper)
        """
        raw = settings.llm_task_model_profiles.strip() or "{}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise InvalidInputError("LLM_TASK_MODEL_PROFILES must be valid JSON") from exc
        if not isinstance(parsed, dict):
            raise InvalidInputError("LLM_TASK_MODEL_PROFILES must be a JSON object")
        return parsed

    @staticmethod
    def _parse(raw: Mapping[str, Any]) -> dict[AITask, dict[str, Any]]:
        """Validate override entries into typed AI task keys.

        Purpose: Converts raw override keys into AITask enum values and rejects unknown
                 tasks, unknown keys or non-string model names.
        Use case: Configuration referencing task 'SUMMARIZE' is rejected at startup
                  instead of silently ignored.
        Tables: none (pure helper)
        """
        parsed: dict[AITask, dict[str, Any]] = {}
        for key, value in raw.items():
            try:
                task = AITask(key)
            except ValueError as exc:
                raise InvalidInputError(f"Unknown AI task in model routing config: {key}") from exc
            if not isinstance(value, dict) or not set(value) <= _OVERRIDE_KEYS:
                raise InvalidInputError(f"Invalid model profile for AI task {key}")
            model = value.get("model")
            if model is not None and (not isinstance(model, str) or not model.strip()):
                raise InvalidInputError(f"Invalid model for AI task {key}")
            for field in ("max_tokens", "timeout_seconds", "max_cost_usd"):
                if field not in value:
                    continue
                number = value[field]
                if isinstance(number, bool) or not isinstance(number, (int, float)) or number <= 0:
                    raise InvalidInputError(f"Invalid {field} for AI task {key}")
                if field == "max_tokens" and not isinstance(number, int):
                    raise InvalidInputError(f"Invalid max_tokens for AI task {key}")
            parsed[task] = dict(value)
        return parsed

    def _build_profile(self, task: AITask, need: tuple[str, int, float, float]) -> ModelProfile:
        """Clamp a task's model profile to global safety caps.

        Purpose: Combines per-task tier defaults with validated overrides and clamps
                 max_tokens, timeout and cost to the global settings caps so no task can
                 exceed configured bounds.
        Use case: Even if an override asks for 32k tokens, the profile is clamped to
                  LLM_MAX_TOKENS before any provider call.
        Tables: none (pure helper)
        """
        tier, tokens, timeout, cost = need
        override = self._overrides.get(task, {})
        return ModelProfile(
            tier=tier,
            model=str(override.get("model") or settings.llm_model),
            max_tokens=min(int(override.get("max_tokens", tokens)), settings.llm_max_tokens),
            timeout_seconds=min(
                float(override.get("timeout_seconds", timeout)), settings.llm_timeout_seconds
            ),
            max_cost_usd=min(float(override.get("max_cost_usd", cost)), settings.llm_max_cost_usd),
        )

    def profile_for(self, task: AITask) -> ModelProfile:
        """Return the resolved profile for an AI task.

        Purpose: Looks up the computed ModelProfile for a task so callers can inspect
                 model, token, timeout and cost limits.
        Use case: LLMGateway.complete retrieves the COPILOT_QA profile to enforce its
                  timeout and cost budget.
        Tables: none (pure helper)
        """
        return self._profiles[task]

    def select_model(self, task: AITask) -> str:
        """Return the model identifier selected for a task.

        Purpose: Convenience accessor exposing the model name from the task profile for
                 logging and provenance.
        Use case: Run metadata displays which model handled POLICY_REQUIREMENT_EXTRACTION.
        Tables: none (pure helper)
        """
        return self._profiles[task].model


class LLMGateway:
    def __init__(
        self,
        provider: ProviderAdapter | None = None,
        max_attempts: int = 2,
        router: ModelRouter | None = None,
    ):
        """Create a gateway with provider, retry budget and model router.

        Purpose: Wires a provider adapter (configured provider by default), the maximum
                 structured-output attempts and a ModelRouter into one entry point for all
                 AI calls.
        Use case: The deterministic mock provider is default in local demo, while
                  production injects OpenAI, Anthropic, Azure or Bedrock from settings.
        Tables: none (pure helper)
        """
        self.provider = provider or get_provider()
        self.max_attempts = max_attempts
        self.router = router or ModelRouter()

    def complete(self, request: CompletionRequest) -> ProviderResponse:
        """Run a redacted, budget-limited provider completion with retries.

        Purpose: Applies the task profile, caps tokens and cost, redacts secrets from
                 system and user prompts, calls the provider within the timeout budget,
                 retries transient provider errors up to max_attempts and records usage
                 metrics.
        Use case: A POLICY_EXPLANATION request is redacted, sent to the configured model
                  with its task budget, retried once on timeout and returned with token
                  and cost accounting.
        Tables: none (pure helper)
        """
        profile = self.router.profile_for(request.task)
        max_tokens = (
            min(request.max_tokens, profile.max_tokens, settings.llm_max_tokens)
            if request.max_tokens is not None
            else profile.max_tokens
        )
        cost_limit = min(profile.max_cost_usd, settings.llm_max_cost_usd)
        user, _ = redact_secrets(request.user)
        system, _ = redact_secrets(request.system)
        log_event(
            logger,
            "ai_task_routed",
            task=request.task.value,
            profile=profile.tier,
            model=profile.model,
            max_tokens=max_tokens,
            timeout_seconds=profile.timeout_seconds,
            max_cost_usd=cost_limit,
        )
        last_error: Exception | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.provider.complete(
                    system,
                    user,
                    max_tokens=max_tokens,
                    model=profile.model,
                    timeout_seconds=profile.timeout_seconds,
                )
                if response.cost_usd > cost_limit:
                    raise ProviderError("AI task exceeded configured cost limit")
                metrics.increment(
                    "ai_task_success",
                    task=request.task.value,
                    profile=profile.tier,
                    model=response.model_version,
                    routed_model=profile.model,
                )
                metrics.increment(
                    "ai_tokens", response.tokens_in + response.tokens_out, task=request.task.value
                )
                log_event(
                    logger,
                    "ai_task_completed",
                    task=request.task.value,
                    profile=profile.tier,
                    model=response.model_version,
                    tokens_in=response.tokens_in,
                    tokens_out=response.tokens_out,
                    latency_ms=response.latency_ms,
                )
                return response
            except ProviderError as exc:
                last_error = exc
                metrics.increment(
                    "ai_provider_error", task=request.task.value, attempt=str(attempt)
                )
                if attempt < self.max_attempts:
                    time.sleep(min(0.5, 0.05 * (2 ** (attempt - 1))) + random.uniform(0, 0.05))
        raise ProviderError(f"AI provider exhausted retries: {last_error}")
