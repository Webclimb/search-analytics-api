"""Structured JSON logging to stdout with redaction (SP-6).

Cloud Run captures stdout; Cloud Logging parses `severity` and `message`.
Log calls must pass counts, IDs and status codes only. `redact()` is a second
line of defence for exception text, which can carry tokens or URLs.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import traceback
from typing import Any

# SP-6: patterns removed from every log record and every stored error message.
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"), "[token]"),
    (re.compile(r"(?i)bearer\s+[0-9A-Za-z_\-\.=]+"), "Bearer [token]"),
    (re.compile(r"(?i)(access_token|refresh_token|id_token)[\"'=:\s]+[0-9A-Za-z_\-\.]+"), r"\1=[token]"),
    (re.compile(r"eyJ[0-9A-Za-z_\-]+\.[0-9A-Za-z_\-]+\.[0-9A-Za-z_\-]*"), "[jwt]"),
    (re.compile(r"(?i)\b(?:https?|sc-domain):[^\s\"'<>]*"), "[url]"),
)
_MAX_MESSAGE = 500


def redact(text: object) -> str:
    """Return `text` with tokens and URLs removed, truncated to 500 chars (SP-6)."""
    out = str(text)
    for pattern, repl in _REDACTIONS:
        out = pattern.sub(repl, out)
    return out[:_MAX_MESSAGE]


def describe_exception(exc: BaseException) -> str:
    """Exception type, redacted message and code locations; never locals or args (SP-6)."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = " < ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno}" for f in reversed(frames[-5:]))
    return f"{type(exc).__name__}: {redact(exc)} [{where}]"


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "severity": record.levelname,
            "message": redact(record.getMessage()),
            "logger": record.name,
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for key, value in fields.items():
                payload[str(key)] = value if isinstance(value, (int, float, bool)) or value is None else redact(value)
        if record.exc_info and record.exc_info[1] is not None:
            payload["error"] = describe_exception(record.exc_info[1])
        return json.dumps(payload, default=str)


def configure(level: int = logging.INFO) -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # Library loggers can print request URLs and bodies at DEBUG (SP-6).
    for noisy in ("urllib3", "google", "google.auth", "google.cloud", "requests"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def log(_logger: logging.Logger, _severity: int, _message: str, /, **fields: Any) -> None:
    """Log a message with structured fields. Pass counts, IDs and status codes only (SP-6)."""
    _logger.log(_severity, _message, extra={"fields": fields})
