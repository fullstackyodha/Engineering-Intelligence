"""Lightweight in-process counters for required operational signals (§11.3)."""

from __future__ import annotations

import threading
from collections import defaultdict

_lock = threading.Lock()
_counters: dict[str, float] = defaultdict(float)


def increment(name: str, value: float = 1.0, **labels: str) -> None:
    """Add a value to a labelled in-process counter.

    Purpose: Thread-safely accumulates numeric metrics keyed by metric name and sorted
             label pairs.
    Use case: AI evaluation increments ai_groundedness and ai_latency_ms labelled by task
              for the /metrics snapshot.
    Tables: none (pure helper)
    """
    key = name + ("|" + ",".join(f"{k}={v}" for k, v in sorted(labels.items())) if labels else "")
    with _lock:
        _counters[key] += value


def snapshot() -> dict[str, float]:
    """Return a copy of all current counter values.

    Purpose: Thread-safely copies the metrics dictionary for the GET /metrics endpoint.
    Use case: Monitoring scrapes GET /metrics and receives current counters without
              mutating them.
    Tables: none (pure helper)
    """
    with _lock:
        return dict(_counters)


def reset() -> None:
    """Clear all in-process counters.

    Purpose: Thread-safely empties the metrics dictionary, primarily for test isolation.
    Use case: Test fixtures call reset() so groundedness assertions do not accumulate
              across tests.
    Tables: none (pure helper)
    """
    with _lock:
        _counters.clear()
