"""Task-based model routing tests: §7.1 model router, §7.3 single provider, ADR-029."""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any

import pytest

from app import config
from app.domains.ai_intelligence import gateway as gateway_module
from app.domains.ai_intelligence.gateway import (
    CompletionRequest,
    LLMGateway,
    ModelRouter,
)
from app.domains.ai_intelligence.providers import (
    DeterministicMockProvider,
    OpenAICompatibleProvider,
    ProviderResponse,
)
from app.shared.contracts.ai import AITask
from app.shared.errors import InvalidInputError, ProviderError


@dataclass
class RecordingProvider:
    calls: list[dict[str, Any]]

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        self.calls.append(
            {
                "system": system,
                "user": user,
                "max_tokens": max_tokens,
                "model": model,
                "timeout_seconds": timeout_seconds,
            }
        )
        return ProviderResponse(
            content='{"observations": []}',
            model_version=model or "unknown",
            tokens_in=10,
            tokens_out=5,
            latency_ms=1,
            cost_usd=0.01,
        )


def test_router_profiles_are_task_specific() -> None:
    router = ModelRouter(
        {
            AITask.POLICY_REQUIREMENT_EXTRACTION.value: {"model": "fast-extract"},
            AITask.TRADEOFF_ANALYSIS.value: {
                "model": "deep-reason",
                "max_tokens": 2500,
                "timeout_seconds": 18.0,
                "max_cost_usd": 0.30,
            },
        }
    )
    fast = router.profile_for(AITask.POLICY_REQUIREMENT_EXTRACTION)
    deep = router.profile_for(AITask.TRADEOFF_ANALYSIS)
    assert fast.tier == "FAST_EXTRACTION"
    assert deep.tier == "DEEP_REASONING"
    assert router.select_model(AITask.POLICY_REQUIREMENT_EXTRACTION) == "fast-extract"
    assert router.select_model(AITask.TRADEOFF_ANALYSIS) == "deep-reason"
    assert fast.max_tokens < deep.max_tokens
    assert fast.max_cost_usd < deep.max_cost_usd
    assert deep.max_tokens == 2500
    assert deep.timeout_seconds == 18.0
    assert deep.max_cost_usd == 0.30
    assert len(router._profiles) == len(AITask)
    assert router.profile_for(AITask.FINDING_CONTEXTUALIZATION).model == config.settings.llm_model


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ("not-json", "valid JSON"),
        ("[]", "JSON object"),
        ('{"UNKNOWN_TASK": {"model": "m"}}', "Unknown AI task"),
        ('{"TRADEOFF_ANALYSIS": {"unknown_key": 1}}', "Invalid model profile"),
        ('{"TRADEOFF_ANALYSIS": {"model": "  "}}', "Invalid model"),
        ('{"TRADEOFF_ANALYSIS": {"max_tokens": -1}}', "Invalid max_tokens"),
        ('{"TRADEOFF_ANALYSIS": {"max_tokens": 1.5}}', "Invalid max_tokens"),
        ('{"TRADEOFF_ANALYSIS": {"timeout_seconds": true}}', "Invalid timeout_seconds"),
        ('{"TRADEOFF_ANALYSIS": {"max_cost_usd": 0}}', "Invalid max_cost_usd"),
    ],
)
def test_router_rejects_invalid_configuration(
    monkeypatch: pytest.MonkeyPatch, payload: str, match: str
) -> None:
    monkeypatch.setattr(
        gateway_module,
        "settings",
        replace(config.settings, llm_task_model_profiles=payload),
    )
    with pytest.raises(InvalidInputError, match=match):
        ModelRouter()


def test_gateway_routes_model_and_budgets_per_task(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gateway_module,
        "settings",
        replace(
            config.settings,
            llm_timeout_seconds=30.0,
            llm_task_model_profiles=json.dumps(
                {
                    "POLICY_REQUIREMENT_EXTRACTION": {"model": "extract-fast"},
                    "TRADEOFF_ANALYSIS": {"model": "tradeoff-deep"},
                }
            ),
        ),
    )
    provider = RecordingProvider([])
    gw = LLMGateway(provider=provider, max_attempts=1)
    first = gw.complete(
        CompletionRequest(
            task=AITask.POLICY_REQUIREMENT_EXTRACTION, system="trusted", user='{"task": "x"}'
        )
    )
    second = gw.complete(
        CompletionRequest(
            task=AITask.TRADEOFF_ANALYSIS, system="trusted", user='{"task": "y"}', max_tokens=500
        )
    )
    assert first.model_version == "extract-fast"
    assert second.model_version == "tradeoff-deep"
    assert provider.calls[0]["model"] == "extract-fast"
    assert provider.calls[0]["max_tokens"] == 1600
    assert provider.calls[0]["timeout_seconds"] == 12.0
    assert provider.calls[1]["model"] == "tradeoff-deep"
    assert provider.calls[1]["max_tokens"] == 500  # explicit cap beats profile ceiling
    assert provider.calls[1]["timeout_seconds"] == 25.0


def test_profiles_respect_global_ceilings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gateway_module,
        "settings",
        replace(
            config.settings,
            llm_max_tokens=500,
            llm_timeout_seconds=5.0,
            llm_max_cost_usd=0.10,
            llm_task_model_profiles=json.dumps(
                {
                    "TRADEOFF_ANALYSIS": {
                        "max_tokens": 4000,
                        "timeout_seconds": 60.0,
                        "max_cost_usd": 5.0,
                    }
                }
            ),
        ),
    )
    profile = ModelRouter().profile_for(AITask.TRADEOFF_ANALYSIS)
    assert (profile.max_tokens, profile.timeout_seconds, profile.max_cost_usd) == (500, 5.0, 0.10)


def test_gateway_enforces_task_cost_ceiling(monkeypatch: pytest.MonkeyPatch) -> None:
    class ExpensiveProvider(RecordingProvider):
        def complete(self, system: str, user: str, **kwargs: Any) -> ProviderResponse:
            response = super().complete(system, user, **kwargs)
            return replace(response, cost_usd=0.9)

    monkeypatch.setattr(
        gateway_module,
        "settings",
        replace(
            config.settings,
            llm_max_cost_usd=1.0,
            llm_task_model_profiles=json.dumps(
                {"POLICY_REQUIREMENT_EXTRACTION": {"max_cost_usd": 0.05}}
            ),
        ),
    )
    gw = LLMGateway(provider=ExpensiveProvider([]), max_attempts=1)
    with pytest.raises(ProviderError, match="cost limit"):
        gw.complete(
            CompletionRequest(
                task=AITask.POLICY_REQUIREMENT_EXTRACTION, system="s", user='{"task": "x"}'
            )
        )


def test_openai_compatible_provider_uses_routed_model_and_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 4, "completion_tokens": 2},
            }

    def fake_post(url: str, **kwargs: Any) -> FakeResponse:
        captured.update(kwargs)
        captured["url"] = url
        return FakeResponse()

    monkeypatch.setattr("app.domains.ai_intelligence.providers.httpx.post", fake_post)
    provider = OpenAICompatibleProvider(
        "https://llm.invalid/v1", "sk-secret-key", "default-model", 9.0
    )
    response = provider.complete(
        "system", "user", max_tokens=100, model="routed-model", timeout_seconds=3.0
    )
    assert captured["json"]["model"] == "routed-model"
    assert captured["json"]["max_tokens"] == 100
    assert captured["timeout"] == 3.0
    assert response.model_version == "routed-model"
    assert "sk-secret-key" not in json.dumps(captured["json"])


def test_deterministic_mock_stays_grounded_with_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gateway_module,
        "settings",
        replace(
            config.settings,
            llm_task_model_profiles=json.dumps(
                {"FINDING_CONTEXTUALIZATION": {"model": "mock-reasoning"}}
            ),
        ),
    )
    gw = LLMGateway(provider=DeterministicMockProvider(), max_attempts=1)
    response = gw.complete(
        CompletionRequest(
            task=AITask.FINDING_CONTEXTUALIZATION,
            system="trusted",
            user=json.dumps({"task": "FINDING_CONTEXTUALIZATION", "evidence_refs": ["ev:1"]}),
        )
    )
    assert response.model_version == "deterministic-mock-1"
    assert json.loads(response.content)["evidence_refs"] == ["ev:1"]
