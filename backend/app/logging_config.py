"""Structured logging configuration with in-memory ring buffer for System Logs UI."""
from __future__ import annotations

import json
import logging
from collections import deque
from datetime import datetime
from typing import Any

from app.config import IST


class InMemoryLogHandler(logging.Handler):
    def __init__(self, capacity: int = 1000) -> None:
        super().__init__()
        self.records: deque[dict[str, Any]] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            payload: dict[str, Any] = {
                "timestamp": datetime.now(IST).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
                "context": getattr(record, "context", None),
            }
            self.records.appendleft(payload)
        except Exception:
            self.handleError(record)


class StructuredFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        log_obj: dict[str, Any] = {
            "ts": datetime.now(IST).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        ctx = getattr(record, "context", None)
        if ctx is not None:
            log_obj["context"] = ctx
        return json.dumps(log_obj, default=str)


log_buffer = InMemoryLogHandler(capacity=2000)


def configure_logging(level: int = logging.INFO) -> None:
    root = logging.getLogger()
    if getattr(root, "_nifty_configured", False):
        return
    root.setLevel(level)

    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(StructuredFormatter())
    root.addHandler(stream_handler)

    log_buffer.setLevel(level)
    root.addHandler(log_buffer)
    root._nifty_configured = True  # type: ignore[attr-defined]


def get_logger(name: str) -> logging.Logger:
    configure_logging()
    return logging.getLogger(name)
