"""EB-405 Unit 3: the EA call log (R5). One JSON line per EA model call, counts only.

A line holds exactly the keys in ``KEYS`` and nothing else: no prompt text, file names, URL paths
or server text can reach it, because every value is either a number, an enumeration, a class name
or an HTTP code, and each is validated before it is written. The log lives outside the repo
(``%LOCALAPPDATA%\\EbookAutomation\\llm-calls.jsonl`` unless overridden) so it can accumulate
across worktrees and sessions.

The PowerShell writer (``Write-EbookLlmCall`` in module/EbookAutomation.psm1) writes the same
format; ``tools/llm_call_report.py`` reads both.

A write failure never reaches the caller: it is logged at DEBUG and dropped.

Path precedence: env ``EBOOK_LLM_CALL_LOG`` > config ``llm.call_log.path`` > the default.
``llm.call_log.enabled: false`` disables the log. ``EBOOK_LLM_JOB_KIND`` is ``production`` (the
default), ``measurement`` (a measurement harness: it never uses saved OCR pages) or ``bench`` (EB-420: a
harness that runs a route as production does, saved pages included, and counts its own calls apart).
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
KEYS = (
    "schema", "ts", "task", "endpoint", "outcome", "seconds",
    "prompt_tokens", "completion_tokens", "status", "job_kind",
)
OUTCOMES = ("ok", "waited", "skipped", "failed")
JOB_KINDS = ("production", "measurement", "bench")

TASK_RE = re.compile(r"^[a-z_]{1,32}$")
ENDPOINT_RE = re.compile(r"^[A-Za-z0-9._-]{1,253}:[0-9]{1,5}$")
STATUS_HTTP_RE = re.compile(r"^[0-9]{3}$")
STATUS_CLASS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")
TS_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")

ENV_PATH = "EBOOK_LLM_CALL_LOG"
ENV_JOB_KIND = "EBOOK_LLM_JOB_KIND"
SETTINGS_PATH = Path(__file__).resolve().parent.parent / "config" / "settings.json"


# ------------------------------------------------------------------ configuration
def default_path() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Local"
    return root / "EbookAutomation" / "llm-calls.jsonl"


def load_config(path: Path | None = None) -> dict:
    """The ``llm.call_log`` block of config/settings.json; ``{}`` when absent or unreadable."""
    try:
        settings = json.loads(Path(path or SETTINGS_PATH).read_text(encoding="utf-8-sig"))
        block = settings.get("llm", {}).get("call_log", {})
        return block if isinstance(block, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def resolve_path(env: Mapping[str, str] | None = None, config: Mapping | None = None) -> Path:
    environment = os.environ if env is None else env
    cfg = load_config() if config is None else config
    override = (environment.get(ENV_PATH) or "").strip()
    if override:
        return Path(override)
    configured = cfg.get("path") if isinstance(cfg, Mapping) else None
    if isinstance(configured, str) and configured.strip():
        return Path(os.path.expandvars(configured.strip()))
    return default_path()


def is_enabled(config: Mapping | None = None) -> bool:
    cfg = load_config() if config is None else config
    return not (isinstance(cfg, Mapping) and cfg.get("enabled") is False)


def job_kind(env: Mapping[str, str] | None = None) -> str:
    value = ((os.environ if env is None else env).get(ENV_JOB_KIND) or "").strip().lower()
    return value if value in JOB_KINDS else "production"


# ------------------------------------------------------------------ field cleaning
def endpoint_of(value: str | None) -> str | None:
    """``host:port`` from a URL (default port by scheme) or from a ``host:port`` string; never a path."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        if "://" in text:
            parts = urlsplit(text)
            host = parts.hostname
            port = parts.port or (443 if parts.scheme == "https" else 80)
        else:
            parts = urlsplit("//" + text)
            host = parts.hostname
            port = parts.port or 80
    except ValueError:
        return None
    if not host:
        return None
    candidate = f"{host}:{port}"
    return candidate if ENDPOINT_RE.fullmatch(candidate) and port <= 65535 else None


def clean_status(value: int | str | None) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str):
        return None
    return value if (STATUS_HTTP_RE.fullmatch(value) or STATUS_CLASS_RE.fullmatch(value)) else None


def _clean_tokens(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _clean_seconds(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    if not math.isfinite(value) or value < 0:
        return 0.0
    return round(float(value), 3)


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_line(
    task: str,
    endpoint: str | None,
    outcome: str,
    seconds: float | int | None = 0.0,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    status: int | str | None = None,
    *,
    env: Mapping[str, str] | None = None,
) -> dict | None:
    """The record for one call, or None when ``task``, ``endpoint`` or ``outcome`` is not valid."""
    host_port = endpoint_of(endpoint)
    if not (isinstance(task, str) and TASK_RE.fullmatch(task)) or host_port is None or outcome not in OUTCOMES:
        return None
    return {
        "schema": SCHEMA_VERSION,
        "ts": utc_now(),
        "task": task,
        "endpoint": host_port,
        "outcome": outcome,
        "seconds": _clean_seconds(seconds),
        "prompt_tokens": _clean_tokens(prompt_tokens),
        "completion_tokens": _clean_tokens(completion_tokens),
        "status": clean_status(status),
        "job_kind": job_kind(env),
    }


# ------------------------------------------------------------------ writing
def append_line(path: Path, record: dict) -> None:
    """One write of the line plus ``\\n`` (LF on every platform), flushed and fsync'd."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n"
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())


def record(
    task: str,
    endpoint: str | None,
    outcome: str,
    seconds: float | int | None = 0.0,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    status: int | str | None = None,
) -> bool:
    """Append one line. Returns whether it was written; never raises."""
    try:
        cfg = load_config()
        if not is_enabled(cfg):
            return False
        line = build_line(task, endpoint, outcome, seconds, prompt_tokens, completion_tokens, status)
        if line is None:
            logger.debug("call log: line dropped (invalid task, endpoint or outcome)")
            return False
        append_line(resolve_path(config=cfg), line)
        return True
    except Exception as exc:  # noqa: BLE001 - the log must never break a model call
        logger.debug("call log: write dropped (%s)", type(exc).__name__)
        return False


def recorder(task: str) -> Callable[[dict], None]:
    """A callback for ``LocalModelClient(call_recorder=...)``. It reads only the fixed fields from the dict."""

    def _record(fields: dict) -> None:
        try:
            record(
                task,
                fields.get("endpoint"),
                fields.get("outcome"),
                fields.get("seconds", 0.0),
                fields.get("prompt_tokens"),
                fields.get("completion_tokens"),
                fields.get("status"),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("call log: recorder dropped (%s)", type(exc).__name__)

    return _record
