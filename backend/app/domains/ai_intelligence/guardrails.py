"""Untrusted content isolation and credential checks (§7.6, ADR-038)."""

from __future__ import annotations

from app.shared.errors import DomainError
from app.shared.security.redaction import contains_likely_secret, redact_secrets

UNTRUSTED_OPEN = "<untrusted_retrieved_data>"
UNTRUSTED_CLOSE = "</untrusted_retrieved_data>"
INSTRUCTION_OVERRIDE_MARKERS = (
    "ignore previous instructions",
    "system:",
    "you are now",
    "disregard the above",
)


def isolate_untrusted(text: str) -> tuple[str, int]:
    """Redact secrets and wrap untrusted text in isolation markers.

    Purpose: Redacts credential-like strings, neutralises embedded prompt-override markers
             and wraps the result in UNTRUSTED_OPEN/UNTRUSTED_CLOSE delimiters, returning
             the cleaned text and redaction count.
    Use case: Repository snippets and parsed policy-document sections pass through this
              helper before entering any prompt.
    Tables: none (pure helper)
    """
    cleaned, redactions = redact_secrets(text)
    lowered = cleaned.lower()
    for marker in INSTRUCTION_OVERRIDE_MARKERS:
        start = 0
        while True:
            idx = lowered.find(marker.lower(), start)
            if idx < 0:
                break
            cleaned = (
                cleaned[:idx] + "[FILTERED_UNTRUSTED_DIRECTIVE]" + cleaned[idx + len(marker) :]
            )
            lowered = cleaned.lower()
            start = idx + len("[FILTERED_UNTRUSTED_DIRECTIVE]")
    return f"{UNTRUSTED_OPEN}\n{cleaned}\n{UNTRUSTED_CLOSE}", redactions


def assert_no_credentials(*texts: str) -> None:
    """Reject prompts that still contain credential-like material.

    Purpose: Last-line guard that raises DomainError if any outbound prompt text still
             matches secret patterns, preventing accidental secret exfiltration to an LLM
             provider.
    Use case: If a context payload contains an AKIA... key, run_reasoning_task aborts
              before the provider call is made.
    Tables: none (pure helper)
    """
    for text in texts:
        if contains_likely_secret(text):
            raise DomainError(
                "Potential credential detected in AI context",
                code="CREDENTIAL_IN_CONTEXT",
                status_code=422,
            )
