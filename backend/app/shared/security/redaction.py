"""Secret detection and redaction before persistence, logs or LLM context (§11.1, §7.6)."""

from __future__ import annotations

import re

_PATTERNS = [
    re.compile(
        r"(?i)\b(password|passwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|client[_-]?secret)\b\s*[:=]\s*[\"']?(?!\[REDACTED\])[^\s\"',}\]]+"
    ),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:ghp|gho|github_pat)_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]

REDACTED = "[REDACTED]"


def contains_likely_secret(value: str) -> bool:
    """Detect whether text contains credential-like patterns.

    Purpose: Matches known secret formats (AWS access keys, private keys, bearer tokens,
             passwords) to block secret exfiltration.
    Use case: assert_no_credentials rejects an AI prompt containing an AKIA... access key.
    Tables: none (pure helper)
    """
    return any(p.search(value) for p in _PATTERNS)


def redact_secrets(text: str) -> tuple[str, int]:
    """Return redacted text and redaction count.

    Purpose: Applies all secret regex patterns, replacing matches with [REDACTED] while
             preserving key names, and returns the cleaned text and count.
    Use case: Repository snippets and prompts pass through redaction before reaching an
              LLM provider.
    Tables: none (pure helper)
    """
    count = 0
    out = text
    for pattern in _PATTERNS:

        def _sub(match: re.Match[str], *, _pattern: re.Pattern[str] = pattern) -> str:
            nonlocal count
            count += 1
            raw = match.group(0)
            if _pattern.pattern.startswith("-----BEGIN"):
                return REDACTED
            # Preserve the key name so source location remains understandable.
            prefix = (
                raw.split(":", 1)[0] if ":" in raw else raw.split("=", 1)[0] if "=" in raw else ""
            )
            return f"{prefix}={REDACTED}" if prefix else REDACTED

        out = pattern.sub(_sub, out)
    return out, count


def redact_value(value: object) -> tuple[object, bool]:
    """Recursively redact secrets in strings, lists and dictionaries.

    Purpose: Walks a parsed HCL value redacting string secrets and returns the redacted
             structure plus whether anything changed.
    Use case: Terraform attributes that look like secrets are stored as [REDACTED] with
              ValueStatus.SENSITIVE instead of raw values.
    Tables: none (pure helper)
    """
    if isinstance(value, str):
        cleaned, n = redact_secrets(value)
        return (cleaned, True) if n else (value, False)
    if isinstance(value, dict):
        changed = False
        result: dict[str, object] = {}
        for k, v in value.items():
            cleaned_v, c = redact_value(v)
            changed |= c
            if any(p.search(str(k)) for p in _PATTERNS[:1]):
                result[str(k)] = REDACTED
                changed = True
            else:
                result[str(k)] = cleaned_v
        return result, changed
    if isinstance(value, list):
        out = []
        changed = False
        for item in value:
            cleaned_v, c = redact_value(item)
            changed |= c
            out.append(cleaned_v)
        return out, changed
    return value, False
