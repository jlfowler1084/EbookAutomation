"""EB-402 Unit 5: the decision record's format, and the one answer to "where is this row now".

The decision record is append-only, one JSON object a line, with a running number on every entry. Each
batch has its own journal. In this unit both are only read; a missing record means no row is decided.

An entry: ``n``, ``row_id``, ``action``, and for an approval ``content_hash``, ``route``, ``shelf``,
``name``, ``folder``, ``token``, ``flags``, ``how``, ``corrected``, ``typed_shelf``, ``typed_name``,
``time``. A journal record: ``state`` (intent, commit, skip), ``seq``, ``row_id``, ``decision`` (the
entry's number), and for intent ``src`` and ``dst``, for skip ``outcome`` (void, retry) and ``reason``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

DECISIONS_FILE = "decisions.jsonl"
BATCHES_DIR = "batches"
JOURNAL_FILE = "journal.jsonl"

ACTION_APPROVE = "approve"
ACTION_SKIP = "skip"
ACTION_DOCUMENT = "document"
ACTION_UNDONE = "undone"

OPEN = "open"
DECIDED = "decided"
SKIPPED = "skipped"
MOVED = "moved"


class StateError(RuntimeError):
    """A record that cannot be read. The reason names the file's role, never its content."""


@dataclass(frozen=True)
class RowState:
    status: str = OPEN
    decision: dict | None = None
    batch: str = ""
    src: str = ""
    dst: str = ""
    void_reason: str = ""


def read_jsonl(path: Path) -> list[dict]:
    """Every whole line. A last line with no line break is a write that was cut off and is left out."""
    if not path.exists():
        return []
    out: list[dict] = []
    for line in path.read_bytes().split(b"\n")[:-1]:
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except ValueError:
            raise StateError(f"a line of {path.name} cannot be read") from None
        out.append(record)
    return out


def row_states(review_dir: Path) -> dict[str, RowState]:
    """{row id: state} for every row a decision or a journal speaks of."""
    review_dir = Path(review_dir)
    latest: dict[str, dict] = {}
    undone: dict[str, int] = {}  # row id -> number of its last "undone" entry
    for entry in sorted(read_jsonl(review_dir / DECISIONS_FILE), key=lambda e: e["n"]):
        latest[entry["row_id"]] = entry
        if entry["action"] == ACTION_UNDONE:
            undone[entry["row_id"]] = entry["n"]

    moved: dict[str, tuple[str, str, str, int]] = {}  # row id -> batch, src, dst, decision
    voided: dict[str, tuple[int, str]] = {}
    for journal in sorted((review_dir / BATCHES_DIR).glob(f"*/{JOURNAL_FILE}")):
        intents: dict[str, dict] = {}
        for record in read_jsonl(journal):
            row_id, state = record.get("row_id"), record.get("state")
            if state == "intent":
                intents[row_id] = record
            elif state == "commit":
                intent = intents.get(row_id, {})
                moved[row_id] = (journal.parent.name, intent.get("src", ""), intent.get("dst", ""), record["decision"])
            elif state == "skip" and record.get("outcome") == "void":
                voided[row_id] = (record["decision"], record.get("reason", ""))

    out: dict[str, RowState] = {}
    for row_id in set(latest) | set(moved):
        entry = latest.get(row_id)
        action = entry["action"] if entry else None
        move = moved.get(row_id)
        if move and not undone.get(row_id, 0) > move[3]:
            out[row_id] = RowState(MOVED, entry, batch=move[0], src=move[1], dst=move[2])
        elif action in (ACTION_APPROVE, ACTION_DOCUMENT):
            void = voided.get(row_id)
            if void and void[0] == entry["n"]:
                out[row_id] = RowState(OPEN, void_reason=void[1])
            else:
                out[row_id] = RowState(DECIDED, entry)
        elif action == ACTION_SKIP:
            out[row_id] = RowState(SKIPPED, entry)
        else:
            out[row_id] = RowState(OPEN)
    return out
