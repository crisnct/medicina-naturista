"""The details of a failed learning run for the admin's error window (plan 2026-11-30, 5.2).

Pure: the exception, the run's context and the environment come in. The corpus text a message may
quote stays (only the admin reads it, on the local machine); the secrets of the environment do not.
"""

from __future__ import annotations

import os
import platform
import re
import traceback
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from backend.core.errors import ApplicationError
from backend.core.learning import Job

# Environment variables whose values are secrets, by the words in their names.
SECRET_NAME = re.compile(r"PASSWORD|SECRET|TOKEN|KEY", re.IGNORECASE)
# The password of a connection URL: scheme://user:password@host.
_URL_PASSWORD = re.compile(r"(\b[a-z][a-z0-9+.-]*://[^:/\s@]+:)[^@/\s]+@", re.IGNORECASE)
# The shortest secret value worth searching for (a shorter one would blot out ordinary words).
_MIN_SECRET_CHARS = 4
# The log lines of a failed process kept for an error before any run existed.
MAX_LOG_LINES = 500
# The longest stack trace stored, the end of it when longer (the cause is last).
MAX_TRACE_CHARS = 200_000


def redact(text: str, environ: Mapping[str, str] | None = None) -> str:
    environment = os.environ if environ is None else environ
    text = _URL_PASSWORD.sub(r"\1***@", text)
    for name, value in environment.items():
        if SECRET_NAME.search(name) and len(value) >= _MIN_SECRET_CHARS:
            text = text.replace(value, "***")
    return text


def error_report(
    error: BaseException,
    *,
    level: Job | None,
    language: str | None = None,
    run_id: int | None = None,
    step: str | None = None,
    units_done: int | None = None,
    units_total: int | None = None,
    model: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    code, _, detail = str(error).partition(":")
    has_code = bool(re.fullmatch(r"[A-Z][A-Z0-9_]+", code)) and bool(detail)
    # An application error carries its code apart from its (translated) message.
    if isinstance(error, ApplicationError):
        code, has_code = error.code, True
    trace = "".join(traceback.format_exception(error))
    if len(trace) > MAX_TRACE_CHARS:
        trace = "...\n" + trace[-MAX_TRACE_CHARS:]
    report: dict[str, Any] = {
        "code": code if has_code else None,
        "type": type(error).__name__,
        "message": redact(str(error), environ),
        "trace": redact(trace, environ),
        "level": level,
        "language": language,
        "runId": run_id,
        "step": step,
        "unitsDone": units_done,
        "unitsTotal": units_total,
        "model": model,
        "timeUtc": datetime.now(UTC).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "host": platform.node(),
        "pid": os.getpid(),
    }
    return report


# The end of a process's log, from the line that announced it, without secrets.
def log_section(text: str, marker: str, environ: Mapping[str, str] | None = None) -> str:
    start = text.rfind(marker)
    lines = (text[start:] if start >= 0 else text).splitlines()[-MAX_LOG_LINES:]
    return redact("\n".join(lines), environ)
