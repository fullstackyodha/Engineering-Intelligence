"""Consistent output and exit codes."""

from __future__ import annotations

import json
import sys
from typing import Any

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_FORBIDDEN = 4
EXIT_CONTEXT_REQUIRED = 5
EXIT_API = 6
EXIT_CONFLICT = 7


def emit(payload: Any, *, as_json: bool = False) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, default=str))
    elif isinstance(payload, dict):
        for k, v in payload.items():
            print(f"{k}: {v}")
    else:
        print(payload)


def fail(message: str, code: int) -> None:
    print(f"ei: {message}", file=sys.stderr)
    raise SystemExit(code)
