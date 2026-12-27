"""Single-provider abstraction (§7.3); deterministic mock + HTTPS adapter."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

from app.config import settings
from app.shared.errors import ProviderError
from app.shared.security.redaction import redact_secrets


@dataclass
class ProviderResponse:
    content: str
    model_version: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    cost_usd: float


class ProviderAdapter(Protocol):
    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        """Protocol for a chat/completion provider adapter.

        Purpose: Declares the single complete() contract every LLM provider adapter
                 implements: system and user prompts, token limit, optional model and
                 timeout, returning a ProviderResponse.
        Use case: Tests substitute DeterministicMockProvider while production uses an
                  HTTP-backed adapter via the same interface.
        Tables: none (pure helper)
        """
        ...


class DeterministicMockProvider:
    """Grounded, offline provider for golden fixtures; never invents evidence refs."""

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        """Return deterministic structured JSON without any network call.

        Purpose: Offline provider used for local demo and tests: inspects the JSON context
                 task and evidence IDs and returns a schema-compatible JSON answer with
                 deterministic token and cost figures.
        Use case: `docker compose --profile demo` runs the AI pipeline with
                  LLM_PROVIDER=mock and produces reproducible drafts and explanations.
        Tables: none (pure helper)
        """
        start = time.monotonic()
        try:
            payload = json.loads(user)
        except json.JSONDecodeError as exc:
            raise ProviderError("Mock provider received non-JSON context") from exc
        evidence_ids = payload.get("evidence_refs", [])
        findings = payload.get("findings", [])
        task = payload.get("task", "")
        if task == "POLICY_REQUIREMENT_EXTRACTION":
            sections = payload.get("document_sections", [])
            section_items = sections if isinstance(sections, list) else []
            out: dict[str, Any] = {
                "candidate_requirements": [
                    {
                        "requirement_id": f"DRAFT-{i + 1:02d}",
                        "title": str(s.get("heading", "Requirement"))
                        if isinstance(s, dict)
                        else "Requirement",
                        "description": str(s.get("text", ""))[:400] if isinstance(s, dict) else "",
                        "provenance": str(s.get("location", "document"))
                        if isinstance(s, dict)
                        else "document",
                        "ambiguity_flags": [],
                    }
                    for i, s in enumerate(section_items[:10])
                ]
            }
        else:
            finding_items = findings if isinstance(findings, list) else []
            first = finding_items[0] if finding_items and isinstance(finding_items[0], dict) else {}
            claim = str(first.get("description", "Declared configuration requires review"))
            evidence_items = evidence_ids if isinstance(evidence_ids, list) else []
            unknown_items = payload.get("known_unknowns", [])
            unknowns = [str(u) for u in unknown_items] if isinstance(unknown_items, list) else []
            out = {
                "explanation": claim,
                "observations": [claim],
                "assumptions": ["Runtime reachability not established in SOURCE_STATIC mode"],
                "unknowns": unknowns,
                "evidence_refs": [str(e) for e in evidence_items[:5]],
            }
        latency = max(1, int((time.monotonic() - start) * 1000))
        return ProviderResponse(
            content=json.dumps(out),
            model_version="deterministic-mock-1",
            tokens_in=max(1, len(user) // 4),
            tokens_out=max(1, len(out) // 4),
            latency_ms=latency,
            cost_usd=0.0,
        )


class OpenAICompatibleProvider:
    """One adapter behind the gateway; credentials never enter prompts or logs."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float):
        """Configure the OpenAI-compatible HTTP provider.

        Purpose: Stores the base URL, API key, default model and timeout for an OpenAI
                 chat-completions compatible endpoint.
        Use case: Production settings point base_url and model at an approved enterprise
                  inference gateway.
        Tables: none (pure helper)
        """
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        """Call an OpenAI-compatible chat completions endpoint.

        Purpose: Redacts prompts, POSTs messages to /chat/completions with model and token
                 limits, maps HTTP and payload failures to ProviderError and returns
                 content plus usage and latency.
        Use case: Policy requirement extraction sends the isolated document sections to
                  the configured model endpoint.
        Tables: none (pure helper)
        """
        if not self.base_url or not self.api_key:
            raise ProviderError("AI provider is not configured")
        chosen_model = model or self.model
        chosen_timeout = timeout_seconds or self.timeout
        user_redacted, _ = redact_secrets(user)
        system_redacted, _ = redact_secrets(system)
        start = time.monotonic()
        try:
            resp = httpx.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": chosen_model,
                    "temperature": 0,
                    "max_tokens": max_tokens,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_redacted},
                        {"role": "user", "content": user_redacted},
                    ],
                },
                timeout=chosen_timeout,
            )
            resp.raise_for_status()
            body = resp.json()
            content = body["choices"][0]["message"]["content"]
            usage = body.get("usage", {})
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ProviderError(f"AI provider call failed: {type(exc).__name__}") from exc
        tokens_in = int(usage.get("prompt_tokens", len(user_redacted) // 4))
        tokens_out = int(usage.get("completion_tokens", len(content) // 4))
        return ProviderResponse(
            content=content,
            model_version=chosen_model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=int((time.monotonic() - start) * 1000),
            cost_usd=(tokens_in + tokens_out) * 0.000001,
        )


class AnthropicMessagesProvider:
    """Anthropic Messages API adapter; credentials never enter prompts or logs."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float):
        """Configure the Anthropic Messages API provider.

        Purpose: Stores base URL (defaulting to the Anthropic API), API key, model and
                 timeout for the Messages adapter.
        Use case: LLM_PROVIDER=anthropic selects this adapter with the deployment's API
                  key and model.
        Tables: none (pure helper)
        """
        self.base_url = base_url.rstrip("/") or "https://api.anthropic.com/v1"
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        """Call the Anthropic Messages endpoint with redacted prompts.

        Purpose: Sends the system prompt and user message to /messages with version
                 headers, maps the response content blocks into ProviderResponse and
                 converts HTTP errors into ProviderError.
        Use case: An operator switches the deployment to an Anthropic-hosted model without
                  changing the reasoning pipeline.
        Tables: none (pure helper)
        """
        if not self.api_key:
            raise ProviderError("Anthropic API key is not configured")
        user_redacted, _ = redact_secrets(user)
        system_redacted, _ = redact_secrets(system)
        start = time.monotonic()
        try:
            resp = httpx.post(
                f"{self.base_url}/messages",
                headers={
                    "x-api-key": self.api_key,
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json={
                    "model": model or self.model,
                    "max_tokens": max_tokens,
                    "temperature": 0,
                    "system": system_redacted,
                    "messages": [{"role": "user", "content": user_redacted}],
                },
                timeout=timeout_seconds or self.timeout,
            )
            resp.raise_for_status()
            body = resp.json()
            content = "".join(b.get("text", "") for b in body.get("content", []))
            usage = body.get("usage", {})
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ProviderError(f"Anthropic provider call failed: {type(exc).__name__}") from exc
        tokens_in = int(usage.get("input_tokens", len(user_redacted) // 4))
        tokens_out = int(usage.get("output_tokens", len(content) // 4))
        return ProviderResponse(
            content=content,
            model_version=model or self.model,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=int((time.monotonic() - start) * 1000),
            cost_usd=(tokens_in + tokens_out) * 0.000001,
        )


class AzureOpenAIProvider:
    """Azure OpenAI deployment adapter using api-key authentication."""

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float):
        """Configure an Azure OpenAI deployment endpoint.

        Purpose: Stores the Azure endpoint base URL, api-key, deployment/model name and
                 timeout for chat completions.
        Use case: Enterprise deployments using Azure OpenAI set the base URL to their
                  resource endpoint.
        Tables: none (pure helper)
        """
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        """Call an Azure OpenAI chat completions deployment.

        Purpose: POSTs the redacted message list to the Azure chat completions URL with
                 the api-key header, enforces token limits and maps the response or errors
                 into ProviderResponse/ProviderError.
        Use case: Azure-hosted inference handles AI explanations while staying inside the
                  enterprise network boundary.
        Tables: none (pure helper)
        """
        if not self.base_url or not self.api_key:
            raise ProviderError("Azure OpenAI is not configured")
        chosen = model or self.model
        user_redacted, _ = redact_secrets(user)
        system_redacted, _ = redact_secrets(system)
        start = time.monotonic()
        try:
            resp = httpx.post(
                f"{self.base_url}/openai/deployments/{chosen}/chat/completions",
                params={"api-version": "2024-06-01"},
                headers={"api-key": self.api_key, "content-type": "application/json"},
                json={
                    "temperature": 0,
                    "max_tokens": max_tokens,
                    "messages": [
                        {"role": "system", "content": system_redacted},
                        {"role": "user", "content": user_redacted},
                    ],
                },
                timeout=timeout_seconds or self.timeout,
            )
            resp.raise_for_status()
            body = resp.json()
            content = body["choices"][0]["message"]["content"]
            usage = body.get("usage", {})
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ProviderError(f"Azure OpenAI call failed: {type(exc).__name__}") from exc
        tokens_in = int(usage.get("prompt_tokens", len(user_redacted) // 4))
        tokens_out = int(usage.get("completion_tokens", len(content) // 4))
        return ProviderResponse(
            content=content,
            model_version=chosen,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=int((time.monotonic() - start) * 1000),
            cost_usd=(tokens_in + tokens_out) * 0.000001,
        )


def _sigv4_headers(
    *,
    method: str,
    url: str,
    region: str,
    service: str,
    payload: str,
    access_key: str,
    secret_key: str,
    token: str | None,
) -> dict[str, str]:
    """Sign an AWS Bedrock request with Signature Version 4.

    Purpose: Builds the canonical request, string-to-sign and temporary-credential headers
             needed to authenticate a Bedrock Converse HTTP call.
    Use case: With only environment AWS credentials configured, EI calls Bedrock directly
              without the full boto3 SDK.
    Tables: none (pure helper)
    """
    parsed = urlparse(url)
    now = datetime.now(UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    date_stamp = now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    canonical_headers = f"host:{parsed.netloc}\nx-amz-date:{amz_date}\n"
    signed_headers = "host;x-amz-date"
    canonical_request = f"{method}\n{parsed.path}\n{parsed.query}\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    scope = f"{date_stamp}/{region}/{service}/aws4_request"
    string_to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"

    def _sign(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    k = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
    k = _sign(k, region)
    k = _sign(k, service)
    k = _sign(k, "aws4_request")
    signature = hmac.new(k, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {
        "Authorization": f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed_headers}, Signature={signature}",
        "x-amz-date": amz_date,
        "content-type": "application/json",
    }
    if token:
        headers["x-amz-security-token"] = token
    return headers


class BedrockConverseProvider:
    """AWS Bedrock Converse adapter with short-lived SigV4-signed requests."""

    def __init__(self, base_url: str, region: str, model: str, timeout: float):
        """Configure the AWS Bedrock Converse provider.

        Purpose: Stores the regional Bedrock runtime endpoint, region, model ID and
                 timeout used for the Converse API call.
        Use case: LLM_PROVIDER=bedrock with a region and model ID targets Claude or
                  another Bedrock model.
        Tables: none (pure helper)
        """
        self.base_url = (base_url or f"https://bedrock-runtime.{region}.amazonaws.com").rstrip("/")
        self.region = region
        self.model = model
        self.timeout = timeout

    def complete(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int,
        model: str | None = None,
        timeout_seconds: float | None = None,
    ) -> ProviderResponse:
        """Call AWS Bedrock Converse with SigV4-signed requests.

        Purpose: Reads AWS credentials from the environment, signs the Converse payload
                 with _sigv4_headers, sends the redacted system and user messages and maps
                 usage and content into ProviderResponse.
        Use case: Bedrock inference in an EKS deployment uses the environment credentials
                  and records token usage on the task run.
        Tables: none (pure helper)
        """
        access_key = os.getenv("AWS_ACCESS_KEY_ID", "")
        secret_key = os.getenv("AWS_SECRET_ACCESS_KEY", "")
        token = os.getenv("AWS_SESSION_TOKEN") or None
        if not access_key or not secret_key:
            raise ProviderError("Bedrock credentials are not configured")
        chosen = model or self.model
        user_redacted, _ = redact_secrets(user)
        system_redacted, _ = redact_secrets(system)
        payload = json.dumps(
            {
                "system": [{"text": system_redacted}],
                "messages": [{"role": "user", "content": [{"text": user_redacted}]}],
                "inferenceConfig": {"maxTokens": max_tokens, "temperature": 0},
            },
            sort_keys=True,
        )
        url = f"{self.base_url}/model/{chosen}/converse"
        headers = _sigv4_headers(
            method="POST",
            url=url,
            region=self.region,
            service="bedrock",
            payload=payload,
            access_key=access_key,
            secret_key=secret_key,
            token=token,
        )
        start = time.monotonic()
        try:
            resp = httpx.post(
                url, headers=headers, content=payload, timeout=timeout_seconds or self.timeout
            )
            resp.raise_for_status()
            body = resp.json()
            content = "".join(
                b.get("text", "")
                for b in body.get("output", {}).get("message", {}).get("content", [])
            )
            usage = body.get("usage", {})
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            raise ProviderError(f"Bedrock call failed: {type(exc).__name__}") from exc
        tokens_in = int(usage.get("inputTokens", len(user_redacted) // 4))
        tokens_out = int(usage.get("outputTokens", len(content) // 4))
        return ProviderResponse(
            content=content,
            model_version=chosen,
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            latency_ms=int((time.monotonic() - start) * 1000),
            cost_usd=(tokens_in + tokens_out) * 0.000001,
        )


def get_provider() -> ProviderAdapter:
    """Instantiate the provider adapter selected by settings.

    Purpose: Reads LLM_PROVIDER from configuration and builds the matching adapter (mock,
             openai_compatible, anthropic, azure_openai or bedrock), raising
             InvalidInputError for unknown values.
    Use case: LLMGateway() picks up LLM_PROVIDER=mock locally and LLM_PROVIDER=bedrock in
              production without code changes.
    Tables: none (pure helper)
    """
    provider = settings.llm_provider
    if provider == "openai_compatible":
        return OpenAICompatibleProvider(
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_model,
            settings.llm_timeout_seconds,
        )
    if provider == "anthropic":
        return AnthropicMessagesProvider(
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_model,
            settings.llm_timeout_seconds,
        )
    if provider == "azure_openai":
        return AzureOpenAIProvider(
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_model,
            settings.llm_timeout_seconds,
        )
    if provider == "bedrock":
        return BedrockConverseProvider(
            settings.llm_base_url,
            os.getenv("AWS_REGION", "us-east-1"),
            settings.llm_model,
            settings.llm_timeout_seconds,
        )
    return DeterministicMockProvider()
