"""Pydantic schema validation with bounded retry (§7.5, ADR-027)."""

from __future__ import annotations

from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.domains.ai_intelligence.gateway import CompletionRequest, LLMGateway
from app.shared.errors import ProviderError
from app.shared.observability import metrics

T = TypeVar("T", bound=BaseModel)


def parse_structured(content: str, schema: type[T]) -> T:
    """Validate raw model content against a Pydantic schema.

    Purpose: Parses JSON content into the requested schema, emits ai_schema_invalid on
             failure and raises ProviderError so the caller can retry.
    Use case: A malformed model response triggers a retry instead of crashing the
              assessment.
    Tables: none (pure helper)
    """
    try:
        return schema.model_validate_json(content)
    except (ValidationError, ValueError) as exc:
        metrics.increment("ai_schema_invalid", schema=schema.__name__)
        raise ProviderError(
            f"Invalid structured AI output for {schema.__name__}: {type(exc).__name__}"
        ) from exc


def run_structured(
    gateway: LLMGateway, request: CompletionRequest, schema: type[T], max_attempts: int = 2
) -> tuple[T, object]:
    """Return validated output and last raw provider response; raises on exhausted retries.

    Purpose: Retries gateway.complete up to max_attempts until the response parses into
             the target schema, returning the validated object and last raw provider
             response.
    Use case: Policy requirement extraction retries once when the model returns JSON
              missing a required field.
    Tables: none (pure helper)
    """
    last = None
    last_err: Exception | None = None
    for _ in range(max_attempts):
        last = gateway.complete(request)
        try:
            return parse_structured(last.content, schema), last
        except ProviderError as exc:
            last_err = exc
    raise ProviderError(f"Structured output failed after {max_attempts} attempts: {last_err}")
