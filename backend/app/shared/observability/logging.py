"""Structured JSON logging with mandated correlation and scope fields."""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from app.config import settings
from app.shared.security.context import current_context


class JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        """Format a log record as a single-line JSON object.

        Purpose: Emits timestamp, level, logger, message, request context fields
                 (organization, actor, role), extra fields and exception text as
                 structured JSON.
        Use case: API and worker logs aggregate in CloudWatch/ELK with tenant and actor
                  fields attached automatically.
        Tables: none (pure helper)
        """
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        ctx = current_context()
        if ctx:
            payload.update(ctx.scope_values())
        if hasattr(record, "extra_fields"):
            payload.update(record.extra_fields)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, sort_keys=True, default=str)


def configure_logging() -> None:
    """Install the JSON stdout handler on the root logger once.

    Purpose: Idempotently adds a StreamHandler with JSONFormatter and sets the level from
             LOG_LEVEL.
    Use case: Importing app.main configures JSON logging for uvicorn and all application
              loggers.
    Tables: none (pure helper)
    """
    root = logging.getLogger()
    if root.handlers:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JSONFormatter())
    root.addHandler(handler)
    root.setLevel(getattr(logging, settings.log_level, logging.INFO))


def get_logger(name: str) -> logging.Logger:
    """Return a configured module logger.

    Purpose: Ensures JSON logging is configured then returns logging.getLogger(name).
    Use case: Each module calls get_logger(__name__) to emit consistent structured logs.
    Tables: none (pure helper)
    """
    configure_logging()
    return logging.getLogger(name)


def log_event(logger: logging.Logger, event: str, **fields: object) -> None:
    """Log a structured event with extra fields.

    Purpose: Wraps logger.info with an extra_fields dictionary so the JSON formatter
             includes event-specific data.
    Use case: The worker logs analysis_id, stage and status fields for each stage
              transition.
    Tables: none (pure helper)
    """
    logger.info(event, extra={"extra_fields": fields})
