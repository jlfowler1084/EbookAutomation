"""EB-406 Unit 6 (tools/llm_text_identity.py): which text target did a harness resolve, and which build answered there?

The record goes into scan-bench ``run-meta.json`` and the baseline ``__metadata__`` block. The resolved
target (provider, base_url, model, timeout) always comes from ``text_provider.resolve_text_target`` using
the harness's own (pinned) environment. A backend identity is added only when the resolved base_url is the
configured Blackwell's (``llm.targets.blackwell.base_url``); any other target is recorded with the identity
unknown, and nothing is requested from it.

``compare_text_identity`` returns warning strings and never raises: a differing or unreadable identity is a
reason to read a regression diff with care, not a failure.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

# This lives beside ``llm_calllog`` rather than in ``llm_targets``: that package must not import
# ``llm_providers`` (tests/test_llm_targets_identity.py enforces it).
try:  # tools/ on sys.path (the harnesses), or the repo root (pytest from the root)
    from llm_providers import text_provider
    from llm_targets import identity
except ImportError:  # pragma: no cover
    from tools.llm_providers import text_provider
    from tools.llm_targets import identity

logger = logging.getLogger(__name__)

SETTINGS_PATH = Path(__file__).resolve().parent.parent / "config" / "settings.json"  # tools/ -> repo root
BACKEND_FIELDS = ("weights_file", "quantisation", "build", "n_ctx", "backend_model", "tier")

Reader = Callable[[str, dict], "identity.TargetIdentity"]


def _norm(url: str) -> str:
    return (url or "").strip().rstrip("/").lower()


def text_identity_record(
    env: Mapping[str, str] | None = None,
    *,
    settings: dict | None = None,
    reader: Reader | None = None,
) -> dict[str, Any]:
    """The resolved text target plus, where cheap, the Blackwell's identity. Never raises.

    ``reader`` replaces ``identity.read_identity`` (tests). It is called only for a target whose base_url
    matches the configured Blackwell's, so any other endpoint is never contacted.
    """
    if settings is None:
        try:
            settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            settings = {}
    try:
        target = text_provider.resolve_text_target(
            (settings.get("llm") or {}).get("text") or {}, env,
        )
    except ValueError as exc:
        return {"resolved": False, "error": str(exc)[:200], "identity_known": False}
    record: dict[str, Any] = {
        "resolved": True,
        "provider": target["provider"],
        "base_url": target["base_url"],
        "model": target["model"],
        "timeout_s": target["timeout"],
        "target": None,
        "identity_known": False,
        "identity_sha": None,
        "backend": None,
        "reason": None,
    }
    if target["provider"] != "local":
        record["reason"] = "not_a_local_target"
        return record
    try:
        targets = identity.load_targets(settings)
    except identity.TargetConfigError:
        record["reason"] = "targets_unconfigured"
        return record
    blackwell = targets.get("blackwell")
    if blackwell is None or _norm(blackwell.base_url) != _norm(target["base_url"]):
        record["reason"] = "target_not_read"
        return record
    record["target"] = "blackwell"
    try:
        found = (reader or identity.read_identity)("blackwell", targets)
    except Exception as exc:  # noqa: BLE001 - recording must never stop a harness
        logger.warning("text identity read failed: %s", type(exc).__name__)
        record["reason"] = "internal_error"
        return record
    if not found.available:
        record["reason"] = found.reason or "unavailable"
        return record
    record["identity_known"] = True
    record["identity_sha"] = found.identity_sha
    record["backend"] = {k: found.fields.get(k) for k in BACKEND_FIELDS}
    return record


def compare_text_identity(recorded: Any, current: Any) -> list[str]:
    """Warnings for differences between the recorded and current text identity. Empty means no news.

    A recorded identity that is absent or unknown is treated as unknown: no warning. Only values both
    sides know can differ, except that a known recorded build with an unreadable current one is reported.
    """
    if not isinstance(recorded, dict) or not recorded.get("resolved"):
        return []
    if not isinstance(current, dict) or not current.get("resolved"):
        return ["text target could not be resolved now (recorded one: "
                f"{recorded.get('base_url')} / {recorded.get('model')})"]
    warnings: list[str] = []
    for key in ("provider", "base_url", "model"):
        if recorded.get(key) != current.get(key):
            warnings.append(f"text {key} differs: recorded {recorded.get(key)!r}, now {current.get(key)!r}")
    if recorded.get("identity_known"):
        if not current.get("identity_known"):
            warnings.append(
                "recorded text backend identity is known but the current one could not be read "
                f"({current.get('reason') or 'unknown'})"
            )
        elif recorded.get("identity_sha") != current.get("identity_sha"):
            rec, cur = recorded.get("backend") or {}, current.get("backend") or {}
            changed = [k for k in BACKEND_FIELDS if rec.get(k) != cur.get(k)]
            warnings.append(
                "text backend identity differs from the capture"
                + (f" ({', '.join(changed)})" if changed else "")
            )
    return warnings
