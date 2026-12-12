"""EB-366 Unit 7: the run engine (trial, run, repeat check, replay). Read-only on every source file.

One engine serves ``trial`` and ``run``. Each row ends in exactly one run state, written atomically,
so a stopped run resumes without repeating finished rows:

    assessed | unreadable_no_text | unreadable_limit | invalid_output | not_assessed
    | source_missing | source_changed

The model is asked only for a row whose text was read. The answer is stored only when the served build
is provably the one that was probed before the request: ``/props`` is read again after every answer, and
a difference discards that answer and stops the run (the caller exits 2). Earlier records stay.

Nothing here prints a file name, a title or text taken from a file.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import secrets
import time
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from . import pilot_frame as pf
from . import pilot_key as pk
from . import local_model as lm
from .card import GROUNDING_VERSION, Card, build_schema, make_card, prompt_digest, prompt_for_row
from .cardstore import CardStore, StoreKey, compare_projections
from .local_model import request_settings
from .local_model import (
    STATUS_COMPLETED,
    STATUS_IDENTITY_CHANGED,
    STATUS_INVALID,
    STATUS_NOT_ASSESSED,
    Identity,
    identity_changed,
)
from .move import sha256_file
from .taxonomy import Taxonomy
from .textprobe import READER_VERSION, Limits, ProbeResult, probe_text

RUN_DIR = "run"
LOUD_SHARE = 0.95
LOUD_MIN_ROWS = 20
REPEAT_ROWS = 20
UNANSWERED_STOP = 3  # rows in a row that end "not assessed" (identity unchanged) before the session stops

ST_ASSESSED = "assessed"
ST_NO_TEXT = "unreadable_no_text"
ST_LIMIT = "unreadable_limit"
ST_INVALID = "invalid_output"
ST_NOT_ASSESSED = "not_assessed"
ST_MISSING = "source_missing"
ST_CHANGED = "source_changed"
RUN_STATES = (ST_ASSESSED, ST_NO_TEXT, ST_LIMIT, ST_INVALID, ST_NOT_ASSESSED, ST_MISSING, ST_CHANGED)
_INCOMPLETE = (ST_NOT_ASSESSED, ST_MISSING, ST_CHANGED)

# the fields a repeat check compares, one by one, with the card of record
COMPARED_FIELDS = ("valid", "kind", "title", "authors", "year", "series", "shelf", "quote", "quote_grounded")


class StopRun(RuntimeError):
    """The served build changed under a request, or could not be shown to be the same. Exit 2."""


# =========================================================================== rows
@dataclass(frozen=True)
class RunRow:
    row_id: str
    path: Path
    content_hash: str
    mode: str  # with_name | text_only
    private: bool = False


def run_folder(root: Path, design_digest: str, ident: Identity) -> Path:
    return root / RUN_DIR / f"{design_digest[:12]}-{ident.fingerprint[:12]}"


def _state_path(state_dir: Path, row_id: str) -> Path:
    return state_dir / "rows" / f"{row_id}.json"


def load_state(state_dir: Path, row_id: str) -> dict | None:
    return pk.read_json(_state_path(state_dir, row_id))


def all_states(state_dir: Path) -> dict[str, dict]:
    rows = state_dir / "rows"
    out: dict[str, dict] = {}
    if rows.exists():
        for path in sorted(rows.glob("*.json")):
            out[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    return out


def _write_state(state_dir: Path, row_id: str, **fields) -> dict:
    record = {"row_id": row_id, **fields}
    pk.write_json(_state_path(state_dir, row_id), record)
    return record


def rows_for_run(manifest: dict, decisions: dict[str, dict]) -> list[RunRow]:
    """Pilot, key and shelved rows. Shelved books are asked from the text alone."""
    out: list[RunRow] = []
    for r in sorted(manifest["rows"], key=lambda r: r["row_id"]):
        if r["role"] not in (pf.ROLE_PILOT, pf.ROLE_KEY, pf.ROLE_SHELVED):
            continue
        shelved = r["role"] == pf.ROLE_SHELVED
        private = (not shelved) and decisions.get(r["row_id"], {}).get("decision") != pf.DECISION_CLEARED
        out.append(RunRow(r["row_id"], Path(r["path"]), r["content_hash"], "text_only" if shelved else "with_name", private))
    return out


# EB-406: which machine a run folder was made on, and which rows it was asked. A run summary written before
# these fields existed carries none of them: it is a full-population Blackwell run.
MACHINE_BLACKWELL = "blackwell"
MACHINE_SPARK = "spark"
POPULATION_FULL = "full"
POPULATION_PRIVATE_WITHHELD = "private_withheld"


def summary_machine(summary: dict | None) -> str:
    return (summary or {}).get("machine") or MACHINE_BLACKWELL


def summary_population(summary: dict | None) -> str:
    return (summary or {}).get("population") or POPULATION_FULL


def split_withheld(rows: list[RunRow]) -> tuple[list[RunRow], list[RunRow]]:
    """(rows to ask, rows withheld). A row is withheld when its pre-screen decision is not "cleared": a key or pilot
    row Joe marked private (or left blank, which counts as private). Shelved library books are never withheld."""
    return [r for r in rows if not r.private], [r for r in rows if r.private]


# =========================================================================== the engine
@dataclass
class RunReport:
    counts: Counter = field(default_factory=Counter)
    cached: int = 0
    asked: int = 0
    skipped_finished: int = 0
    stopped: str | None = None  # why the run stopped early
    loud: str | None = None  # the loud-failure reason, if any
    stop_row: str | None = None

    @property
    def incomplete(self) -> bool:
        return any(self.counts[s] for s in _INCOMPLETE)


def _unreadable_state(probe: ProbeResult) -> str:
    return ST_NO_TEXT if probe.category == "no_text" else ST_LIMIT


def _probe_identity(client) -> Identity:
    """The served identity now. A probe that cannot be made is "unknown", which is never the same as anything."""
    try:
        return client.probe_identity()
    except Exception:  # noqa: BLE001 - a gateway that is gone is an outcome here, not a crash
        return Identity.unknown("probe failed")


def _stop_reason(after: Identity) -> str:
    """``unreachable``: the backend could not be read or identified. ``weights``: it was read and differs."""
    return "weights" if after.known else "unreachable"


def process_rows(
    rows: list[RunRow],
    *,
    store: CardStore,
    client,
    ident: Identity,
    taxonomy: Taxonomy,
    taxonomy_version: int,
    limits: Limits,
    state_dir: Path,
    error_log: Path | None = None,
    probe: Callable[..., ProbeResult] = probe_text,
    hasher: Callable[[Path], str] = sha256_file,
    early_stop: bool = False,
    invalid_over_session: bool = False,
) -> RunReport:
    """Ask for each row once. Raises nothing for a bad row; a build change ends the loop (``stopped``).

    ``invalid_over_session``: the early stop on invalid answers counts only the rows asked in this
    session, not every answered row in ``state_dir``. Over a folder that already holds many good rows
    the whole-folder count can never reach the share that stops."""
    report = RunReport()
    schema = build_schema(taxonomy)
    current = ident  # the probe taken before the next request
    streak = 0  # rows in a row, this session, that ended "not assessed"; any answered row resets it
    answered: list[str] = []  # the state of each row asked and answered in this session
    for row in rows:
        prior = load_state(state_dir, row.row_id)
        if prior is not None and prior["state"] not in _INCOMPLETE:
            # finished. A row with no answer, or whose source was missing or changed, is looked at again by every
            # later session; an invalid answer was seen, is a miss, and is never asked again.
            report.counts[prior["state"]] += 1
            report.skipped_finished += 1
            continue
        attempts_before = (prior or {}).get("attempts", 0)  # kept for the report, across sessions

        try:
            digest = hasher(row.path)
        except OSError:
            _write_state(state_dir, row.row_id, state=ST_MISSING, attempts=attempts_before)
            report.counts[ST_MISSING] += 1
            continue
        if digest != row.content_hash:
            _write_state(state_dir, row.row_id, state=ST_CHANGED, attempts=attempts_before)
            report.counts[ST_CHANGED] += 1
            continue

        result = probe(row.path, limits, error_log=error_log)
        if not result.readable:
            state = _unreadable_state(result)
            _write_state(state_dir, row.row_id, state=state, attempts=attempts_before, text_digest="")
            report.counts[state] += 1
            continue  # no readable text: no model call

        pair = prompt_for_row(row.mode, result.front_text, taxonomy, file_name=row.path.name)
        key = StoreKey(row.content_hash, prompt_digest(pair), pair.mode, pair.version, current)

        cached = store.get(key)
        if cached is None and store.record_path(key).exists():
            # a record exists but cannot be read: asking would try to write over it. Nothing is asked for this row.
            report.stopped, report.stop_row = "unreadable_record", row.row_id
            return report
        if cached is not None:
            state = ST_ASSESSED if cached.get("status") == STATUS_COMPLETED and cached["card"]["valid"] else ST_INVALID
            _write_state(state_dir, row.row_id, state=state, attempts=attempts_before, key=store.key_id(key),
                         text_digest=result.text_digest, mode=pair.mode, private=row.private)
            report.counts[state] += 1
            report.cached += 1
            streak = 0
            continue

        started = time.monotonic()
        # The client's cap bounds one request, so every request starts fresh. The running total lives in the row's
        # state, for the report; it never decides whether the row is asked.
        answer = client.complete(pair.system, pair.user, schema, max_tokens=lm.MAX_TOKENS, expected_identity=current)
        report.asked += 1
        attempts = attempts_before + answer.attempts_used

        if answer.status == STATUS_IDENTITY_CHANGED:
            report.stopped, report.stop_row = "headers", row.row_id
            return report
        if answer.status == STATUS_NOT_ASSESSED:
            _write_state(state_dir, row.row_id, state=ST_NOT_ASSESSED, attempts=attempts, reason=answer.reason[:80])
            report.counts[ST_NOT_ASSESSED] += 1
            # No answer came back. Before spending the next row's wait, find out whether the server is still there:
            # an outage then costs one row, not the time to fail on every remaining row.
            after = _probe_identity(client)
            if identity_changed(current, after):
                report.stopped, report.stop_row = _stop_reason(after), row.row_id
                return report
            current = after
            streak += 1
            if streak >= UNANSWERED_STOP:  # the server answers /props but nothing else: stop, and ask again later
                report.stopped, report.stop_row = "unanswered", row.row_id
                return report
            continue

        streak = 0
        after = _probe_identity(client)  # the weights must be the same after the answer as before it
        if identity_changed(current, after):
            report.stopped, report.stop_row = _stop_reason(after), row.row_id
            return report
        current = after

        card = make_card(answer.text, result.front_text, taxonomy, original_name=row.path.name, private=row.private)
        store.put(key, answer, card, private=row.private, taxonomy_version=taxonomy_version,
                  elapsed_s=round(time.monotonic() - started, 3))
        state = ST_ASSESSED if answer.status == STATUS_COMPLETED and card.valid else ST_INVALID
        _write_state(state_dir, row.row_id, state=state, attempts=attempts, key=store.key_id(key),
                     text_digest=result.text_digest, mode=pair.mode, private=row.private)
        report.counts[state] += 1
        answered.append(state)
        # stop as soon as it is clear, from the 20th asked row on
        if early_stop and (_mostly_invalid(answered) if invalid_over_session else invalid_clause(state_dir)):
            report.loud = "invalid_or_unassessed"
            return report
    return report


# =========================================================================== loud failure
def invalid_clause(state_dir: Path) -> bool:
    """Nearly every row that got an answer got an invalid one, over 20 or more answered rows. A row with no answer says
    nothing about the model (it is asked again), so it is not counted."""
    return _mostly_invalid([x["state"] for x in all_states(state_dir).values() if x["state"] in (ST_ASSESSED, ST_INVALID)])


def _mostly_invalid(answered: list[str]) -> bool:
    if len(answered) < LOUD_MIN_ROWS:
        return False
    return sum(1 for state in answered if state == ST_INVALID) / len(answered) >= LOUD_SHARE


def loud_failure(state_dir: Path, store: CardStore, rows: list[RunRow]) -> str | None:
    """The reason a run is void, checked when the run ends: the invalid clause (which normally has stopped
    the run already) or nearly every assessed row on one shelf."""
    if invalid_clause(state_dir):
        return "invalid_or_unassessed"
    shelves: list[str] = []
    for x in all_states(state_dir).values():
        if x["state"] != ST_ASSESSED:
            continue
        record = _record_by_id(store, x["key"])
        shelf = (record or {}).get("card", {}).get("shelf")
        shelves.append(" | ".join(shelf) if shelf else "no fit")
    if len(shelves) >= LOUD_MIN_ROWS:
        top = Counter(shelves).most_common(1)[0][1]
        if top / len(shelves) >= LOUD_SHARE:
            return "identical_shelves"
    return None


def _record_by_id(store: CardStore, key_id: str) -> dict | None:
    path = store.record_path_for_id(key_id)
    return store._load(path, key_id) if path.exists() else None  # noqa: SLF001 - same package


# =========================================================================== summary and replay
def write_summary(state_dir: Path, store: CardStore, *, design_digest: str, ident: Identity, report: RunReport,
                  extra: dict | None = None) -> dict:
    """``extra`` (EB-406: machine, population, withheld ids, identity snapshot) is added only when given, so the
    summary of an ordinary Blackwell run is the same bytes as before."""
    states = all_states(state_dir)
    projection = store.projection(ident.fingerprint)  # this build's records only
    (state_dir).mkdir(parents=True, exist_ok=True)
    (state_dir / "projection.jsonl").write_bytes(projection)
    summary = {
        "design_digest": design_digest,
        "identity_fingerprint": ident.fingerprint,
        "rows": len(states),
        "states": dict(Counter(s["state"] for s in states.values())),
        "projection_digest": hashlib.sha256(projection).hexdigest(),
        "stopped": report.stopped,
        "loud": report.loud,
        "void": bool(report.loud),  # a void run is never scored and nothing here un-voids it
    }
    if extra:
        summary.update(extra)
    pk.write_json(state_dir / "run_summary.json", summary)
    return summary


@dataclass(frozen=True)
class ReplayResult:
    identical: bool
    differing_records: tuple[str, ...]  # record keys
    text_changed: tuple[str, ...]  # row ids
    rebuilt_differs: tuple[str, ...]  # row ids
    rebuilt: int
    not_rebuildable: int


def replay(
    state_dir: Path,
    store: CardStore,
    rows: list[RunRow],
    *,
    taxonomy: Taxonomy,
    limits: Limits,
    error_log: Path | None = None,
    probe: Callable[..., ProbeResult] = probe_text,
) -> ReplayResult:
    """Rebuild the cards from the stored answers. No model call. Any difference is named."""
    summary = pk.read_json(state_dir / "run_summary.json", {})
    saved = (state_dir / "projection.jsonl").read_bytes() if (state_dir / "projection.jsonl").exists() else b""
    comparison = compare_projections(saved, store.projection(summary.get("identity_fingerprint")))
    states = all_states(state_dir)
    by_id = {r.row_id: r for r in rows}
    text_changed: list[str] = []
    differs: list[str] = []
    rebuilt = skipped = 0
    for row_id, s in sorted(states.items()):
        if s["state"] not in (ST_ASSESSED, ST_INVALID) or row_id not in by_id:
            continue
        row = by_id[row_id]
        result = probe(row.path, limits, error_log=error_log)
        if not result.readable or result.text_digest != s.get("text_digest"):
            text_changed.append(row_id)
            continue
        record = _record_by_id(store, s["key"])
        if record is None:
            differs.append(row_id)
            continue
        if not record.get("answer_kept"):
            skipped += 1  # private and non-library answers are not kept; their cards are not rebuilt
            continue
        card = make_card(record["answer_text"], result.front_text, taxonomy, original_name=row.path.name, private=row.private)
        rebuilt += 1
        if card.to_record() != record["card"]:
            differs.append(row_id)
    identical = comparison.identical and not text_changed and not differs and summary.get("projection_digest") is not None
    return ReplayResult(identical, comparison.differing_keys, tuple(text_changed), tuple(differs), rebuilt, skipped)


# =========================================================================== repeat check
@dataclass(frozen=True)
class RepeatResult:
    assessed: bool  # False means "could not assess"
    rows: int
    differing: dict  # row id -> list of field names
    reason: str = ""


def repeat_check(
    state_dir: Path,
    store: CardStore,
    rows: list[RunRow],
    key_row_ids: list[str],
    *,
    client,
    ident: Identity,
    taxonomy: Taxonomy,
    limits: Limits,
    seed: int,
    n: int = REPEAT_ROWS,
    error_log: Path | None = None,
    probe: Callable[..., ProbeResult] = probe_text,
) -> RepeatResult:
    """Ask again, uncached, for up to ``n`` key rows and compare with the card of record, field by field.
    Writes its result to the run folder only; the cache is never written."""
    states = all_states(state_dir)
    by_id = {r.row_id: r for r in rows}
    pool = sorted(rid for rid in key_row_ids if states.get(rid, {}).get("state") == ST_ASSESSED and rid in by_id)
    random.Random(f"{seed}|repeat").shuffle(pool)
    picked = sorted(pool[:n])
    schema = build_schema(taxonomy)
    current = ident
    differing: dict[str, list[str]] = {}
    done = 0

    def finish(assessed: bool, reason: str = "") -> RepeatResult:
        result = RepeatResult(assessed, done, differing, reason)
        pk.write_json(state_dir / "repeat_check.json", {
            "assessed": assessed, "rows": done, "reason": reason, "checked": picked[:done],
            "differing": differing, "compared_fields": list(COMPARED_FIELDS),
        })
        return result

    if not picked:  # nothing to compare with: "no difference" would be a claim about zero rows
        return finish(False, "no_card_of_record")
    for rid in picked:
        row = by_id[rid]
        result = probe(row.path, limits, error_log=error_log)
        if not result.readable or result.text_digest != states[rid].get("text_digest"):
            return finish(False, "text_changed")
        pair = prompt_for_row(row.mode, result.front_text, taxonomy, file_name=row.path.name)
        answer = client.complete(pair.system, pair.user, schema, max_tokens=lm.MAX_TOKENS, expected_identity=current)
        if answer.status == STATUS_IDENTITY_CHANGED:
            return finish(False, "identity_changed")
        if answer.status not in (STATUS_COMPLETED, STATUS_INVALID):
            return finish(False, "not_assessed")
        after = client.probe_identity()
        if identity_changed(current, after):
            return finish(False, "identity_changed")
        current = after
        card = make_card(answer.text, result.front_text, taxonomy, original_name=row.path.name, private=row.private).to_record()
        record = _record_by_id(store, states[rid]["key"])
        if record is None:
            return finish(False, "record_missing")
        of_record = record["card"]
        diff = [f for f in COMPARED_FIELDS if card.get(f) != of_record.get(f)]
        done += 1
        if diff:
            differing[rid] = diff
    return finish(True)


# =========================================================================== trial inputs
def _epub_bytes(title: str, author: str, token: str, sentence: str) -> bytes:
    """A minimal valid EPUB with a title page and enough prose to be readable."""
    prose = " ".join([sentence] * 8)
    body = (
        "<?xml version='1.0' encoding='utf-8'?><html xmlns='http://www.w3.org/1999/xhtml'><head><title>t</title></head><body>"
        f"<h1>{title}</h1><p>by {author}</p><p>Reference token {token}.</p><p>{prose}</p></body></html>"
    )
    container = (
        "<?xml version='1.0'?><container version='1.0' xmlns='urn:oasis:names:tc:opendocument:xmlns:container'>"
        "<rootfiles><rootfile full-path='content.opf' media-type='application/oebps-package+xml'/></rootfiles></container>"
    )
    opf = (
        "<?xml version='1.0'?><package xmlns='http://www.idpf.org/2007/opf' version='2.0' unique-identifier='id'>"
        "<metadata xmlns:dc='http://purl.org/dc/elements/1.1/'><dc:title>x</dc:title><dc:identifier id='id'>x</dc:identifier></metadata>"
        "<manifest><item id='c1' href='c1.xhtml' media-type='application/xhtml+xml'/></manifest>"
        "<spine><itemref idref='c1'/></spine></package>"
    )
    import io

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip")
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("content.opf", opf)
        zf.writestr("c1.xhtml", body)
    return buf.getvalue()


_CANARY_WORDS = ("Lantern", "Harbour", "Orchard", "Meridian", "Thistle", "Cobalt", "Willow", "Granite")


def build_canaries(folder: Path, n: int, *, token_fn: Callable[[], str] = lambda: secrets.token_hex(4)) -> list[dict]:
    """Canary documents the trial builds itself: a random token and a distinctive sentence each."""
    folder.mkdir(parents=True, exist_ok=True)
    out: list[dict] = []
    for i in range(n):
        token = token_fn()
        word = _CANARY_WORDS[i % len(_CANARY_WORDS)]
        title = f"The {word} Ledger {token}"
        sentence = (
            f"This chapter follows the keeper of the {word.lower()} station through one long winter, "
            "recording the tides, the visitors and the small quarrels of an isolated household."
        )
        path = folder / f"canary_{token}.epub"
        path.write_bytes(_epub_bytes(title, "Ada Quillfeather", token, sentence))
        digest = sha256_file(path)
        private = i > 0  # the first goes down the cleared path
        # row ids are printed, so a private canary's id is built from its content hash and never from its token
        row_id = f"K-p{digest[:10]}" if private else f"K-{token}"
        out.append({"id": row_id, "kind": "canary", "path": str(path), "token": token,
                    "content_hash": digest, "private": private})
    return out


def control_input(path: Path) -> dict:
    digest = sha256_file(path)
    return {"id": f"C-{digest[:10]}", "kind": "control", "path": str(path), "content_hash": digest}


def trial_rows(inputs: list[dict]) -> list[RunRow]:
    return [RunRow(i["id"], Path(i["path"]), i["content_hash"], "with_name", bool(i.get("private"))) for i in inputs]


# =========================================================================== trial sets
TRIAL_SETS = "sets"


def trial_config_id(taxonomy: Taxonomy, limits: Limits) -> str:
    """Names the prompt, limits, request and schema a trial's records were made with."""
    payload = {
        "templates": pk.prompt_template_digests(taxonomy), "limits": asdict(limits), "request": request_settings(),
        "schema": pk._digest(build_schema(taxonomy)), "reader": READER_VERSION, "grounding": GROUNDING_VERSION,  # noqa: SLF001
    }
    return pk._digest(payload)  # noqa: SLF001


def trial_set_dir(root: Path, config_id: str, fingerprint: str) -> Path:
    return root / pk.TRIAL_DIR / TRIAL_SETS / f"{config_id[:12]}-{fingerprint[:12]}"


def trial_space(root: Path, taxonomy: Taxonomy, limits: Limits, ident: Identity, *, ignore_check, forbidden_roots) -> tuple[CardStore, Path]:
    """The card store and state folder for the trial records of this prompt, limits and build. A change to
    any of them is a different set; the earlier set stays where it is."""
    config = trial_config_id(taxonomy, limits)
    folder = trial_set_dir(root, config, ident.fingerprint)
    pk.write_json(folder / "set.json", {"config_id": config, "fingerprint": ident.fingerprint})
    return CardStore(folder, ignore_check=ignore_check, forbidden_roots=forbidden_roots), folder / "state"


def trial_sets_for(root: Path, taxonomy: Taxonomy, limits: Limits) -> list[Path]:
    """Existing sets made with the prompt, limits and request as they stand (any build)."""
    config = trial_config_id(taxonomy, limits)
    base = root / pk.TRIAL_DIR / TRIAL_SETS
    return sorted(p for p in base.glob(config[:12] + "-*") if p.is_dir()) if base.exists() else []


def opening_canary(root: Path, client, ident: Identity, taxonomy: Taxonomy, limits: Limits, *, token_fn, probe,
                   ignore_check, forbidden_roots, error_log: Path | None = None) -> dict:
    """Ask about one fresh canary through the run's own client and request settings, in the trial space.
    ``ok`` only if it comes back as a valid card whose title survived grounding."""
    (item,) = build_canaries(root / pk.TRIAL_DIR / "canaries", 1, token_fn=token_fn)
    store, state_dir = trial_space(root, taxonomy, limits, ident, ignore_check=ignore_check, forbidden_roots=forbidden_roots)
    row = trial_rows([{**item, "private": False}])
    report = process_rows(row, store=store, client=client, ident=ident, taxonomy=taxonomy, taxonomy_version=taxonomy.version,
                          limits=limits, state_dir=state_dir, error_log=error_log, probe=probe)
    state = all_states(state_dir).get(item["id"], {})
    record = _record_by_id(store, state["key"]) if state.get("key") else None
    card = (record or {}).get("card") or {}
    ok = not report.stopped and state.get("state") == ST_ASSESSED and bool(card.get("valid")) and bool(card.get("title"))
    return {"ok": ok, "token_in_title": bool(card.get("title")) and item["token"].lower() in card["title"].lower(),
            "stopped": report.stopped}


def run_after_opening(
    rows: list[RunRow], *, opening_root: Path, store: CardStore, client, ident: Identity, taxonomy: Taxonomy,
    limits: Limits, state_dir: Path, error_log: Path | None, probe: Callable[..., ProbeResult],
    token_fn: Callable[[], str], ignore_check: Callable[[Path], bool] | None, forbidden_roots: list[Path] | tuple,
    announce: Callable[[dict], None], invalid_over_session: bool = False,
) -> RunReport | None:
    """The opening check on the server, then the rows with the early stop. None: the check failed and no
    row was asked. ``announce`` is called with a check that passed, before the first row."""
    opening = opening_canary(opening_root, client, ident, taxonomy, limits, token_fn=token_fn, probe=probe,
                             ignore_check=ignore_check, forbidden_roots=forbidden_roots, error_log=error_log)
    if not opening["ok"]:
        return None
    announce(opening)
    return process_rows(
        rows, store=store, client=client, ident=ident, taxonomy=taxonomy, taxonomy_version=taxonomy.version,
        limits=limits, state_dir=state_dir, error_log=error_log, probe=probe, early_stop=True,
        invalid_over_session=invalid_over_session,
    )


def pattern_trip_counts(rows: list[dict], limits: Limits, *, error_log: Path | None, probe: Callable[..., ProbeResult] = probe_text) -> dict[str, int]:
    """For cleared development rows: how many would trip each packet pattern. Counts only."""
    counts = {code: 0 for code in sorted(pk._PATTERNS)}  # noqa: SLF001 - same package
    for row in rows:
        result = probe(Path(row["path"]), limits, error_log=error_log)
        if result.readable:
            for code in pk.scan_packet_text(result.evidence_text):
                counts[code] += 1
    return counts


def canary_echo(store: CardStore, state_dir: Path, inputs: list[dict]) -> tuple[int, int]:
    """(canaries whose token reached the card's title, canaries assessed)."""
    states = all_states(state_dir)
    echoed = assessed = 0
    for item in inputs:
        if item["kind"] != "canary":
            continue
        s = states.get(item["id"])
        if not s or s["state"] != ST_ASSESSED:
            continue
        assessed += 1
        record = _record_by_id(store, s["key"])
        if record and item["token"].lower() in record["card"]["title"].lower():
            echoed += 1
    return echoed, assessed
