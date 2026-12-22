"""Fail-closed single-file move primitive (EB-373 R4/R7).

Move one file via a same-volume atomic rename, or refuse -- never overwrite, never
traverse a reparse point (the SCRUM-301 junction-traversal data-loss class). The
pure DECISION (`plan_move`) is separated from the SIDE EFFECT (`execute_move`) so
the actuator's dry-run reuses `plan_move` with zero mutation, and the fail-closed
invariants are re-asserted at the destructive moment (TOCTOU defense).
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

if __package__:
    from .pathsafe import unique_path
    from .reparse import has_reparse_in_ancestry
else:  # imported with tools/ on sys.path but no package context (mirrors scan.py)
    from book_filer.pathsafe import unique_path
    from book_filer.reparse import has_reparse_in_ancestry

_HASH_CHUNK = 1 << 20  # 1 MiB, matches scan._hash_file

# What a move came to, as a fixed code (EB-402 Unit 7). The free-text ``reason`` is for people and may
# hold a path; a caller that must tell void from retry reads the code. Windows only: the strict rename
# relies on os.rename failing when the destination exists.
CODE_MOVED = "moved"
CODE_DEST_EXISTS = "destination_exists"
CODE_IN_USE = "file_in_use"
CODE_SOURCE_MISSING = "source_missing"
CODE_REFUSED = "refused"
CODE_OTHER = "failed"
CODE_SKIP = "skip"
_SHARING_VIOLATION = 32


def sha256_file(path: Path) -> str:
    """sha256 hex of a file, read-only in 'rb' chunks. The single hashing primitive the
    actuator shares (binding, backup-proof, journal idempotency, undo verification) so
    they can never compute divergent digests for the same bytes."""
    h = hashlib.sha256()
    with open(path, "rb", buffering=_HASH_CHUNK) as fh:
        for chunk in iter(lambda: fh.read(_HASH_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class MoveDecision:
    action: str          # "move" | "skip"
    src: Path
    dst: Path            # collision-resolved target when action == "move"
    reason: str
    code: str = ""       # fixed code for a skip made in strict mode; "" in the default mode


@dataclass(frozen=True)
class MoveOutcome:
    moved: bool
    src: Path
    dst: Path
    reason: str
    code: str = ""       # set by execute_move in strict mode; "" in the default mode


def plan_move(src: Path, dst: Path, *, allow_unique: bool = True, strict: bool = False) -> MoveDecision:
    """Decide whether `src` may move to `dst`. Pure: performs no filesystem mutation.

    Fail-closed decision matrix: a reparse point anywhere in the src OR dst ancestry,
    a missing/irregular source, or a destination collision (when unique routing is
    disallowed) all yield action="skip" with a reason. A collision with allow_unique
    routes to `unique_path(dst)`; the original is never overwritten.

    ``strict=True`` (EB-402): a taken destination is reported and never worked around, whatever
    ``allow_unique`` says, and every skip carries a fixed ``code``.
    """
    src, dst = Path(src), Path(dst)
    if strict:
        return _plan_strict(src, dst)
    if has_reparse_in_ancestry(src):
        return MoveDecision("skip", src, dst, f"reparse point in source ancestry: {src}")
    if has_reparse_in_ancestry(dst):
        return MoveDecision("skip", src, dst, f"reparse point in destination ancestry: {dst}")
    if not src.is_file():
        return MoveDecision("skip", src, dst, f"source missing or not a regular file: {src}")
    if dst.exists():
        if not allow_unique:
            return MoveDecision("skip", src, dst, f"destination exists; unique routing disallowed: {dst}")
        resolved = unique_path(dst)
        return MoveDecision("move", src, resolved, f"destination existed; routed to {resolved.name}")
    return MoveDecision("move", src, dst, "clean move")


def _plan_strict(src: Path, dst: Path) -> MoveDecision:
    if has_reparse_in_ancestry(src):
        return MoveDecision("skip", src, dst, "reparse point in source ancestry", CODE_REFUSED)
    if has_reparse_in_ancestry(dst):
        return MoveDecision("skip", src, dst, "reparse point in destination ancestry", CODE_REFUSED)
    if not src.is_file():
        return MoveDecision("skip", src, dst, "source missing or not a regular file", CODE_SOURCE_MISSING)
    if dst.exists():
        return MoveDecision("skip", src, dst, "destination exists", CODE_DEST_EXISTS)
    return MoveDecision("move", src, dst, "clean move")


def _strict_rename(src: Path, dst: Path) -> str:
    """The plain rename and nothing else. On Windows it fails when the destination exists, so the
    check and the act are one operation. There is no second route and no other name. Returns a code."""
    if os.name != "nt":  # elsewhere os.rename replaces an existing file: refuse rather than overwrite
        return CODE_REFUSED
    try:
        os.rename(src, dst)
    except FileExistsError:
        return CODE_DEST_EXISTS
    except FileNotFoundError:
        return CODE_SOURCE_MISSING if not src.exists() else CODE_OTHER
    except PermissionError as e:
        if dst.exists():  # a held or protected destination is a taken destination, never a retry
            return CODE_DEST_EXISTS
        # only a sharing violation is a file in use; any other access denied will not pass by waiting
        return CODE_IN_USE if getattr(e, "winerror", None) == _SHARING_VIOLATION else CODE_OTHER
    except OSError:
        return CODE_DEST_EXISTS if dst.exists() else CODE_OTHER
    return CODE_MOVED


def _execute_strict(decision: MoveDecision) -> MoveOutcome:
    src, dst = Path(decision.src), Path(decision.dst)
    if decision.action != "move":
        return MoveOutcome(False, src, dst, decision.reason, decision.code or CODE_SKIP)
    if has_reparse_in_ancestry(src) or has_reparse_in_ancestry(dst):
        return MoveOutcome(False, src, dst, "reparse point in src/dst ancestry at execute time", CODE_REFUSED)
    if not src.is_file():
        return MoveOutcome(False, src, dst, "source missing at execute time", CODE_SOURCE_MISSING)
    if dst.exists():
        return MoveOutcome(False, src, dst, "destination exists at execute time", CODE_DEST_EXISTS)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return MoveOutcome(False, src, dst, "destination folder could not be made", CODE_OTHER)
    code = _strict_rename(src, dst)
    reasons = {CODE_MOVED: decision.reason, CODE_DEST_EXISTS: "destination exists; nothing overwritten",
               CODE_IN_USE: "file in use", CODE_SOURCE_MISSING: "source missing at execute time",
               CODE_REFUSED: "strict rename needs Windows"}
    return MoveOutcome(code == CODE_MOVED, src, dst, reasons.get(code, "move failed"), code)


def execute_move(decision: MoveDecision, *, strict: bool = False) -> MoveOutcome:
    """Realize a `plan_move` decision.

    A skip is a no-op. A move re-asserts the fail-closed invariants right before the
    irreversible step (reparse ancestry, source still present, destination still
    free), creates the destination directories, and performs an atomic same-volume
    rename. Any failure -- a locked/unreadable source, a race that created the
    destination -- returns moved=False. Never raises; never overwrites.

    ``strict=True`` (EB-402) is the plain rename (`os.rename`) in place of `os.replace`, with no
    other route, and the outcome carries a fixed ``code``.
    """
    if strict:
        return _execute_strict(decision)
    src, dst = Path(decision.src), Path(decision.dst)
    if decision.action != "move":
        return MoveOutcome(False, src, dst, decision.reason)
    if has_reparse_in_ancestry(src) or has_reparse_in_ancestry(dst):
        return MoveOutcome(False, src, dst, "reparse point in src/dst ancestry at execute time (refused)")
    if not src.is_file():
        return MoveOutcome(False, src, dst, f"source missing/not a file at execute time: {src}")
    if dst.exists():
        return MoveOutcome(False, src, dst, f"destination exists at execute time; refusing to overwrite: {dst}")
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)  # atomic same-volume rename
    except OSError as e:
        return MoveOutcome(False, src, dst, f"move failed (locked/unreadable?): {e}")
    return MoveOutcome(True, src, dst, decision.reason)
