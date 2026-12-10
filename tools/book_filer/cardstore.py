"""EB-366 Unit 4: the answer cache and its canonical projection.

Each completed model answer is stored once, under a key made of the file's content hash, a digest
of the *full prompt text*, and the identity fingerprint of the weights that answered. A change in
any of them is a different entry. Invalid answers are stored too and never re-asked: asking again
on a server that does not repeat itself would be picking the best of several tries. Transport
failures and identity changes store nothing.

Cards are derived from the stored answer and the text; they are recorded beside it. For a private
row, or a card judged a non-library document, the raw answer is not kept (R18): the record holds
the derived card without its quote, and a digest of the answer.

The cache refuses to open on a folder git would track, on a folder outside any repository, and on
a folder inside the library or a download source, so file-derived text cannot be committed or
written next to the originals.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Sequence

from .card import KIND_NON_LIBRARY, Card
from .local_model import Identity, ModelAnswer

SCHEMA_VERSION = 1
_STORABLE = ("completed", "invalid_output")
_REQUIRED = ("schema", "key", "content_hash", "prompt_digest", "status", "card", "identity")


class StoreError(RuntimeError):
    """Base class. Messages are fixed phrases; they never carry file-derived text."""


class AlreadyStored(StoreError):
    pass


class UnknownIdentity(StoreError):
    pass


class RootRefused(StoreError):
    pass


@dataclass(frozen=True)
class StoreKey:
    content_hash: str
    prompt_digest: str
    prompt_mode: str
    prompt_version: str
    identity: Identity


@dataclass(frozen=True)
class Comparison:
    identical: bool
    differing_keys: tuple[str, ...]


def git_ignores(root: Path) -> bool:
    """True only if git ignores a path *inside* ``root``.

    Asking about the folder itself is wrong for a folder that does not exist yet: with a
    trailing-slash rule git reports "not ignored" (exit 1). A path outside any repository exits
    128. Exit 0 is the only pass; everything else, including a missing git, is a refusal.
    """
    probe = (Path(root).resolve() / "answers" / "probe.json")
    anchor = probe.parent
    while not anchor.exists() and anchor != anchor.parent:
        anchor = anchor.parent
    try:
        result = subprocess.run(
            ["git", "-C", str(anchor), "check-ignore", "-q", "--", str(probe)],
            capture_output=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


class CardStore:
    def __init__(
        self,
        root: Path | str,
        *,
        ignore_check: Callable[[Path], bool] | None = None,
        forbidden_roots: Sequence[Path | str] = (),
    ) -> None:
        self.root = Path(root)
        resolved = self.root.resolve()
        for forbidden in forbidden_roots:
            if _inside(resolved, Path(forbidden).resolve()):
                raise RootRefused("working root is inside the library or a download source")
        if not (ignore_check or git_ignores)(self.root):
            raise RootRefused("working root is not git-ignored")
        self.corrupt_keys: set[str] = set()

    # ------------------------------------------------------------------ keys and paths
    @staticmethod
    def key_id(key: StoreKey) -> str:
        if not key.identity.known or not key.identity.fingerprint:
            raise UnknownIdentity("model identity is unknown")
        raw = "\0".join((key.content_hash, key.prompt_digest, key.identity.fingerprint))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def record_path_for_id(self, key_id: str) -> Path:
        return self.root / "answers" / key_id[:2] / f"{key_id}.json"

    def record_path(self, key: StoreKey) -> Path:
        return self.record_path_for_id(self.key_id(key))

    # ------------------------------------------------------------------ read
    @staticmethod
    def _valid(record: object, key_id: str) -> bool:
        return isinstance(record, dict) and all(k in record for k in _REQUIRED) and record["key"] == key_id

    def _load(self, path: Path, key_id: str) -> dict | None:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.corrupt_keys.add(key_id)
            return None
        if not self._valid(record, key_id):
            self.corrupt_keys.add(key_id)
            return None
        return record

    def get(self, key: StoreKey) -> dict | None:
        key_id = self.key_id(key)
        path = self.record_path_for_id(key_id)
        if not path.exists():
            return None
        return self._load(path, key_id)

    # ------------------------------------------------------------------ write
    def put(
        self,
        key: StoreKey,
        answer: ModelAnswer,
        card: Card,
        *,
        private: bool,
        taxonomy_version: int,
        elapsed_s: float | None = None,
    ) -> dict:
        key_id = self.key_id(key)  # refuses an unknown identity
        if answer.status not in _STORABLE:
            raise ValueError("only completed or invalid answers are stored")
        path = self.record_path_for_id(key_id)
        if path.exists():
            raise AlreadyStored("a record already exists for this key")

        card_record = card.to_record()
        keep_answer = not (private or card.kind == KIND_NON_LIBRARY)
        if not keep_answer:
            card_record["quote"] = ""
            card_record["raw"] = {**card_record["raw"], "quote": ""} if card_record["raw"] else {}

        ident = key.identity
        record = {
            "schema": SCHEMA_VERSION,
            "key": key_id,
            "content_hash": key.content_hash,
            "prompt_digest": key.prompt_digest,
            "prompt_mode": key.prompt_mode,
            "prompt_version": key.prompt_version,
            "taxonomy_version": taxonomy_version,
            "identity_fingerprint": ident.fingerprint,
            "identity": {
                "weights_file": ident.weights_file,
                "quantisation": ident.quantisation,
                "n_ctx": ident.n_ctx,
                "build": ident.build,
                "tier": ident.tier,
                "backend_model": ident.backend_model,
            },
            "status": answer.status,
            "finish_reason": answer.finish_reason,
            "reason": answer.reason,
            "private": private,
            "answer_kept": keep_answer,
            "answer_text": answer.text if keep_answer else None,
            "answer_digest": hashlib.sha256(answer.text.encode("utf-8")).hexdigest(),
            "card": card_record,
            "volatile": {
                "attempts_used": answer.attempts_used,
                "elapsed_s": elapsed_s,
                "prompt_tokens": answer.prompt_tokens,
                "completion_tokens": answer.completion_tokens,
                "selection_id": ident.selection_id,
                "recorded_at": time.time(),
            },
        }
        self._write_once(path, record)
        return record

    @staticmethod
    def _write_once(path: Path, record: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        data = json.dumps(record, sort_keys=True, ensure_ascii=False, indent=1).encode("utf-8")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.rename(tmp, path)  # fails if the destination exists on Windows; never overwrites
        except FileExistsError:
            tmp.unlink(missing_ok=True)
            raise AlreadyStored("a record already exists for this key") from None
        # any other OSError leaves the temp file, like a crash would; loading ignores *.tmp

    def get_or_compute(
        self,
        key: StoreKey,
        compute: Callable[[], tuple[ModelAnswer, Card]],
        *,
        private: bool,
        taxonomy_version: int,
    ) -> tuple[dict, bool]:
        """Return (record, from_cache). ``compute`` is called only when no record exists."""
        self.key_id(key)  # refuse an unknown identity before any model call
        existing = self.get(key)
        if existing is not None:
            return existing, True
        started = time.monotonic()
        answer, card = compute()
        record = self.put(
            key, answer, card, private=private, taxonomy_version=taxonomy_version,
            elapsed_s=round(time.monotonic() - started, 3),
        )
        return record, False

    # ------------------------------------------------------------------ canonical projection
    def _records(self) -> list[dict]:
        out: list[dict] = []
        if not self.root.exists():
            return out
        for path in sorted((self.root / "answers").glob("*/*.json")):
            rec = self._load(path, path.stem)
            if rec is not None:
                out.append(rec)
        return out

    def projection(self, fingerprint: str | None = None) -> bytes:
        """JSON Lines, UTF-8, LF, fixed key order, sorted by content hash and prompt mode.

        ``fingerprint`` limits it to the records one build made. Timings, attempt counts, token counts and session ids are dropped, so two runs that
        agree on every answer are byte-identical. Sorting is explicit; it never relies on hash
        or directory order.
        """
        pool = [r for r in self._records() if fingerprint is None or r.get("identity_fingerprint") == fingerprint]
        records = sorted(pool, key=lambda r: (r["content_hash"], r.get("prompt_mode", ""), r["key"]))
        lines = []
        for rec in records:
            projected = {k: v for k, v in rec.items() if k != "volatile"}
            lines.append(json.dumps(projected, sort_keys=True, ensure_ascii=False, separators=(",", ":")))
        return ("\n".join(lines) + "\n").encode("utf-8") if lines else b""

    def projection_digest(self) -> str:
        return hashlib.sha256(self.projection()).hexdigest()


def compare_projections(a: bytes, b: bytes) -> Comparison:
    """Whether two projections are identical and, if not, the record keys that differ."""
    if a == b:
        return Comparison(True, ())

    def index(blob: bytes) -> dict[str, bytes]:
        out: dict[str, bytes] = {}
        for line in blob.splitlines():
            try:
                out[json.loads(line)["key"]] = line
            except (ValueError, KeyError, TypeError):
                out[hashlib.sha256(line).hexdigest()] = line
        return out

    ia, ib = index(a), index(b)
    differing = tuple(sorted(k for k in set(ia) | set(ib) if ia.get(k) != ib.get(k)))
    return Comparison(False, differing)
