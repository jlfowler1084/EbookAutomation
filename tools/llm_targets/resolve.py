"""EB-407 (Stage C of EB-403): may one job use a named machine for one task, and is the build at the end the
build at the start?

One rule, used from Python and (through ``cli.py``) from PowerShell:

* ``resolve(task, name)`` answers for one named target. Naming ``blackwell`` or ``r9700`` is the same as
  naming nothing, apart from recording the identity. Naming ``spark`` is allowed only when its served
  identity is listed in ``llm.targets.spark.cleared_for.<task>``. Joe adds those entries; the committed
  lists are empty. A task that has no list (``conversion_text`` failed R2, so none exists) is always
  refused with ``not_cleared``.
* ``check(name, pin)`` reads the identity again and requires the same hash and the same ``run_id``.
* ``check_input(path)`` refuses an input that lies under an intake source root (R13).

Refusals are fixed codes: ``unavailable`` (carrying the identity reader's own reason), ``not_cleared``,
``reopen_eligible`` (the served build differs from a cleared one only in ``image_id`` or ``source_revision``,
so a passing R1 probe on the new hash is enough evidence for Joe to add it), ``conflict`` (a paid-provider
switch together with a named Spark target), ``changed`` (the end check) and ``intake_source``. Nothing here
falls back to another machine or to a cloud provider, and no text from a server is ever copied into a reason.

An entry in ``cleared_for.<task>`` is validated strictly. An entry that is malformed, has an unknown key, or
whose hash is not the SecondBrain hash of its own eight fields clears nothing (the others still count).

This module only reads: it never starts, stops or repairs a tunnel and never parks or unparks a machine.
"""
from __future__ import annotations

import datetime
import os
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .identity import (
    SPARK_IDENTITY_FIELDS,
    TARGET_NAMES,
    TargetConfig,
    TargetIdentity,
    load_targets,
    read_identity,
    same_build,
    spark_identity_sha,
)
from .pins import PAID_SWITCH_VARS

# Task types with a cleared_for list. conversion_text is deliberately absent: it failed R2 (EB-406), so no list
# exists and the resolver refuses it. A new task type is added here only after its evidence passes.
CLEARABLE_TASKS: tuple[str, ...] = ("ocr",)
KNOWN_TASKS: tuple[str, ...] = ("ocr", "conversion_text")
# The timeouts key in llm.targets.<name>.timeouts that each task uses.
TASK_TIMEOUT_KEY = {"ocr": "vision", "conversion_text": "text"}
# Fields that must be identical for a changed build to count as reopen-eligible. Only ``image_id`` and
# ``source_revision`` may differ.
REOPEN_STABLE_FIELDS = ("checkpoint", "revision", "precision", "kv_precision", "context", "alias")

ENTRY_KEYS = frozenset({"identity_sha256", "fields", "evidence", "date", "cleared_by"})
_SHA_RE = re.compile(r"[0-9a-f]{64}")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_MAX_FIELD_LEN = 200

Reader = Callable[[str, "dict[str, TargetConfig]"], TargetIdentity]


class ResolveUsageError(ValueError):
    """The caller asked for something that is not a valid question (unknown target, incomplete pin)."""


@dataclass(frozen=True)
class Resolution:
    ok: bool
    task: str
    target: str
    refusal: str = ""  # unavailable | not_cleared | reopen_eligible | conflict | changed | intake_source
    reason: str = ""  # a fixed code; "" when ok
    directed: bool = False  # True only when the job must be pointed at a machine (a cleared Spark)
    base_url: str = ""
    model: str = ""
    timeout_s: float | None = None
    n_ctx: int | None = None
    identity: dict = field(default_factory=dict)
    identity_sha: str = ""
    run_id: str | None = None
    identity_reason: str = ""  # why the identity could not be read, when naming r9700/blackwell
    invalid_entries: int = 0

    def to_json(self) -> dict:
        out: dict[str, Any] = {"ok": self.ok, "task": self.task, "target": self.target}
        if not self.ok:
            out["refusal"] = self.refusal
            out["reason"] = self.reason
            if self.identity_sha:
                out["identity_sha"] = self.identity_sha
            if self.run_id:
                out["run_id"] = self.run_id
            if self.invalid_entries:
                out["invalid_entries"] = self.invalid_entries
            return out
        out["directed"] = self.directed
        if self.identity_sha:
            out["identity_sha"] = self.identity_sha
        if self.run_id:
            out["run_id"] = self.run_id
        if self.identity:
            out["identity"] = self.identity
        if self.identity_reason:
            out["identity_reason"] = self.identity_reason
        if self.directed:
            out.update(base_url=self.base_url, model=self.model, timeout_s=self.timeout_s, n_ctx=self.n_ctx,
                       pin={"target": self.target, "identity_sha": self.identity_sha, "run_id": self.run_id})
        return out


def _refuse(task: str, target: str, refusal: str, reason: str, **extra: Any) -> Resolution:
    return Resolution(False, task, target, refusal=refusal, reason=reason, **extra)


def _default_reader(name: str, targets: "dict[str, TargetConfig]") -> TargetIdentity:
    return read_identity(name, targets)


# =========================================================================== cleared_for
@dataclass(frozen=True)
class ClearedEntry:
    identity_sha: str
    fields: dict
    evidence: tuple[str, ...]
    date: str
    cleared_by: str


def _nonblank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _valid_entry(raw: Any) -> ClearedEntry | None:
    """Return the entry, or None when it is malformed in any way. Strict: no unknown keys, no coercion."""
    if not isinstance(raw, dict) or set(raw) != ENTRY_KEYS:
        return None
    fields = raw["fields"]
    if not isinstance(fields, dict) or set(fields) != set(SPARK_IDENTITY_FIELDS):
        return None
    for key in SPARK_IDENTITY_FIELDS:
        value = fields[key]
        if key == "context":
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                return None
        elif not isinstance(value, str) or not 0 < len(value) <= _MAX_FIELD_LEN:
            return None
    sha = raw["identity_sha256"]
    if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha) or sha != spark_identity_sha(fields):
        return None
    evidence = raw["evidence"]
    if not isinstance(evidence, list) or not evidence or not all(_nonblank(e) for e in evidence):
        return None
    date = raw["date"]
    if not isinstance(date, str) or not _DATE_RE.fullmatch(date):
        return None
    try:
        datetime.date.fromisoformat(date)
    except ValueError:
        return None
    if not _nonblank(raw["cleared_by"]):
        return None
    return ClearedEntry(sha, dict(fields), tuple(evidence), date, raw["cleared_by"])


def cleared_entries(settings: Any, task: str) -> tuple[list[ClearedEntry], int]:
    """The valid entries of ``llm.targets.spark.cleared_for.<task>`` and a count of the invalid ones.

    A task with no list in :data:`CLEARABLE_TASKS` has no entries, whatever the config says.
    """
    if task not in CLEARABLE_TASKS:
        return [], 0
    try:
        container = settings["llm"]["targets"]["spark"].get("cleared_for")
    except (KeyError, TypeError, AttributeError):
        return [], 0
    if container is None:
        return [], 0
    if not isinstance(container, dict):
        return [], 1
    raw_list = container.get(task)
    if raw_list is None:
        return [], 0
    if not isinstance(raw_list, list):
        return [], 1
    valid: list[ClearedEntry] = []
    invalid = 0
    for raw in raw_list:
        entry = _valid_entry(raw)
        if entry is None:
            invalid += 1
        else:
            valid.append(entry)
    return valid, invalid


# =========================================================================== conflict
def _paid_conflict(settings: Any, task: str, env: Mapping[str, str]) -> str:
    """The name of the paid-provider switch that is set, or "". Blank and ``local`` are not paid."""
    for var in PAID_SWITCH_VARS:
        value = (env.get(var) or "").strip().lower()
        if value and value != "local":
            return var
    if task == "ocr" and not (env.get("EBOOK_OCR_PROVIDER") or "").strip():
        try:
            configured = settings["llm"]["ocr"].get("provider")
        except (KeyError, TypeError, AttributeError):
            configured = None
        if isinstance(configured, str) and configured.strip() and configured.strip().lower() != "local":
            return "llm.ocr.provider"
    return ""


# =========================================================================== resolve / check
def _view(ident: TargetIdentity) -> dict:
    return dict(ident.fields)


def resolve(
    task: str,
    name: str,
    *,
    settings: Any,
    env: Mapping[str, str] | None = None,
    reader: Reader | None = None,
) -> Resolution:
    """May this job use ``name`` for ``task``? Raises :class:`ResolveUsageError` for an unknown target and
    ``TargetConfigError`` for bad ``llm.targets`` config; every other answer is a :class:`Resolution`."""
    if name not in TARGET_NAMES:
        raise ResolveUsageError("unknown target")
    env = os.environ if env is None else env
    read = reader or _default_reader
    targets = load_targets(settings)

    if name != "spark":  # the same as naming nothing, apart from recording the identity
        ident = read(name, targets)
        return Resolution(True, task, name, directed=False, identity=_view(ident) if ident.available else {},
                          identity_sha=ident.identity_sha, run_id=ident.run_id,
                          identity_reason="" if ident.available else ident.reason)

    if task not in CLEARABLE_TASKS:
        return _refuse(task, name, "not_cleared", "not_cleared")
    var = _paid_conflict(settings, task, env)
    if var:  # refused before any request is made to any host
        return _refuse(task, name, "conflict", f"conflict:{var}")

    ident = read("spark", targets)
    if not ident.available:
        return _refuse(task, name, "unavailable", f"unavailable:{ident.reason}")
    entries, invalid = cleared_entries(settings, task)
    if any(e.identity_sha == ident.identity_sha for e in entries):
        cfg = targets["spark"]
        context = ident.fields.get("context")
        return Resolution(True, task, name, directed=True, base_url=cfg.base_url, model=cfg.model,
                          timeout_s=cfg.timeouts.get(TASK_TIMEOUT_KEY.get(task, ""), None),
                          n_ctx=context if isinstance(context, int) else None, identity=_view(ident),
                          identity_sha=ident.identity_sha, run_id=ident.run_id, invalid_entries=invalid)
    stable = {k: ident.fields.get(k) for k in REOPEN_STABLE_FIELDS}
    if any({k: e.fields.get(k) for k in REOPEN_STABLE_FIELDS} == stable for e in entries):
        return _refuse(task, name, "reopen_eligible", "reopen_eligible", identity_sha=ident.identity_sha,
                       run_id=ident.run_id, invalid_entries=invalid)
    return _refuse(task, name, "not_cleared", "not_cleared", identity_sha=ident.identity_sha,
                   run_id=ident.run_id, invalid_entries=invalid)


def check(
    name: str,
    pin: Mapping[str, Any],
    *,
    settings: Any,
    reader: Reader | None = None,
) -> Resolution:
    """Read the identity again; it must be the pinned hash and the pinned ``run_id``."""
    if name != "spark":
        raise ResolveUsageError("only the spark has a pin to check")
    sha, run_id = pin.get("identity_sha"), pin.get("run_id")
    if not isinstance(sha, str) or not sha or not isinstance(run_id, str) or not run_id:
        raise ResolveUsageError("incomplete pin")
    targets = load_targets(settings)
    now = (reader or _default_reader)(name, targets)
    if not now.available:
        return _refuse("check", name, "unavailable", f"unavailable:{now.reason}")
    if now.identity_sha != sha:
        return _refuse("check", name, "changed", "changed:identity_sha")
    if now.run_id != run_id:
        return _refuse("check", name, "changed", "changed:run_id")
    pinned = TargetIdentity(name, True, "", {}, sha, run_id)
    if not same_build(pinned, now):  # belt and braces: the two checks above are the same rule
        return _refuse("check", name, "changed", "changed:identity_sha")
    return Resolution(True, "check", name, directed=False, identity_sha=now.identity_sha, run_id=now.run_id)


# =========================================================================== input location (R13)
def _norm(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(path)))


def check_input(path: str | os.PathLike, *, find_sources: Callable[[], Iterable[Any]]) -> Resolution:
    """Refuse an input that is, or lies under, an intake source root (links resolved, case-insensitive).

    ``find_sources`` returns the intake sources (objects with a ``root``). It is injected because this package
    must not import ``book_filer``: ``tools/intake_input_check.py`` supplies the real one. A layout that cannot
    be read refuses too: an unknown pile is never read as an empty one.
    """
    try:
        sources = list(find_sources())
        roots = [_norm(s.root) for s in sources]
    except Exception:  # noqa: BLE001 - fail closed on any fault, without echoing its text
        return _refuse("input", "", "intake_source", "intake_source:unreadable")
    target = _norm(path)
    for root in roots:
        if target == root or target.startswith(root.rstrip("\\/") + os.sep):
            return _refuse("input", "", "intake_source", "intake_source:under_root")
    return Resolution(True, "input", "")
