"""EB-420: a scan's own OCR text layer against whole-book OCR on the Spark, measured book by book.

    python tools/text_layer_bench.py prepare --books FILE      the drawn controls and each book's passage pages
    python tools/text_layer_bench.py draw --books FILE [--force]   write the set file (the first freeze)
    python tools/text_layer_bench.py census --library-root DIR    S0 to S3 and the hours a route-all rule would cost
    python tools/text_layer_bench.py draw --freeze [--census FILE] [--force]   seal the judging code's digest
    python tools/text_layer_bench.py run --arm text|ocr --book ID [--book ID ...] [--quiet-attested-by NAME] [--again]
    python tools/text_layer_bench.py measure [--book ID ...] [--reseal ID]   each route's numbers from its first record
    python tools/text_layer_bench.py report [--interim]        the verdicts, the class, report-<stamp>.json/.md
    python tools/text_layer_bench.py clean --run STAMP         delete one run's local outputs

A scan whose OCR layer is hidden routes ``text`` (EB-394), so it converts from that layer. This bench converts the
same books by both routes and judges them on wrong words in passages the judge transcribed from the scan, chapters
found, false headings and linked notes. The pass marks and the order of the recommendation classes are in the set
file, written and committed before any scored run. Plan:
``docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md``.

Files:
- The books file (``%LOCALAPPDATA%\\EbookAutomation\\eb420\\books.json``, local: file names carry titles) lists
  ``{"id", "role", "path", "sha256"}``. A scan-bench id (A1 to B6) takes its path and hash from
  ``data/scan_bench/manifest.json`` unless the row gives its own; a row's own path keeps the manifest's hash, so a
  copy of a bench book must be the same file. Roles: ``problem``, ``control``, ``smoke`` and ``pool`` (the books
  the two drawn controls come from).
- The judge's reference file for each book (``reference/<id>.json``: contents pages and entries, first and last body
  pages, pages to skip) and transcription file (``transcriptions/<id>.json``: the drawn passages, and Joe's check of
  one) stay in the work folder. They hold book text; the set file holds only their digests, counts and page numbers.
- The set file, ``data/batch_reports/eb420-text-layer/set.json``, is tracked.
- Each route of each book runs in ``runs/<stamp>/<id>/<arm>/`` of the work folder: ``out/`` (what
  ``Convert-ToKindle`` writes, never ``output/kindle``), ``tmp/`` (the child's TEMP, where the extractor leaves its
  log), ``convert.log`` and ``record.json``. The record holds codes, counts and digests; the logs hold book text.
- ``measure`` judges the first record of each route (later attempts are listed, never scored) and writes
  ``measures/<id>.json`` (numbers, page numbers and codes) and ``absent/<id>.json`` (the passages the aligner could
  not place, with three of their rarer words to search the route for: book text, local). The judge answers each in
  ``judgments/<id>.json``, ``{"<arm>:<page>": "absent" | "aligner_miss"}``; its digest is sealed at first use in the
  tracked ``judgments-seal.json`` beside the set file, and a later edit is refused unless ``--reseal ID`` records it.
- ``report`` gives each scored book its verdict and the run its class (both decided in ``text_layer_judge.py``), and
  writes ``report-<stamp>.json`` and ``.md`` beside the set file: counts, page numbers, digests and codes only. It
  gives could_not_assess naming the field (``changed:<field>``) when the judging code, the census, or a book's set,
  reference, transcription, judgments or source digest differs from the freeze. ``--interim`` asks whether the class
  is already decided whatever the books not yet run (or not yet judged) give.

Exit codes: 0 done, 1 a verdict that is not a routing candidate (``report``), 2 could not assess, 3 configuration,
argument or refusal. stdout is one JSON line per command, ``{"event": "<command>_finished", ...}``; ``run`` prints a
``run_started`` line before it.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import logging
import math
import os
import random
import re
import shutil
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOLS_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from ocr_bench import file_sha256, text_sha256, write_json  # noqa: E402,F401 - shared helpers, re-exported
import hidden_text  # noqa: E402
import text_layer_judge as judge  # noqa: E402 - the frozen judging code

logger = logging.getLogger("text_layer_bench")

SET_SCHEMA = "eb420-text-layer-set-v1"
SECOND_SET_SCHEMA = "eb494-hidden-layer-set-v1"  # written by hidden_layer_bench.py; run and measure take both
JOB_KIND = "bench"
DEFAULT_OUT_DIR = Path("data") / "batch_reports" / "eb420-text-layer"
DEFAULT_SET = DEFAULT_OUT_DIR / "set.json"
DEFAULT_MANIFEST = Path("data") / "scan_bench" / "manifest.json"

DRAW_SEED = 420001
PASSAGES_PER_BOOK = 8
PASSAGE_WORDS = 80
CONTROLS_DRAWN = 2
CONTROL_MAX_PAGES = 600
S0_THRESHOLD = 0.90
S0_SAMPLE_PAGES = 25

LAYER_KINDS = ("one_font", "several_fonts")  # EB-494: a scored book's role is its kind of hidden layer
ROLES = ("problem", "control", "smoke", "pool", *LAYER_KINDS)
BOOK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
RUN_NAME_RE = re.compile(r"^\d{8}-\d{6}(?:-[a-z0-9]{1,16})?$")

# The pass marks, frozen into the set file by ``draw`` (plan, "Pass Marks"). One route is clearly better on a
# measure only when both its ratio and its difference clear the mark.
MARKS: dict[str, Any] = {
    "E": {"ratio": 0.5, "min_diff": 10},            # wrong words per 1,000: at most half, and at least 10 lower
    "F": {"min_diff": 0.25},                        # share of contents entries found: at least 0.25 higher
    "P": {"ratio": 0.5, "min_diff": 10},            # false headings: at most half, and at least 10 fewer
    "N": {"ratio": 1.5, "min_diff": 50},            # linked notes: at least 1.5 times, and at least 50 more
    "heading_similarity": 0.85,
    "absent_window": 0.30,
    "body_words_ratio": [0.85, 1.15],
    "unanswered_pages_max": 0.02,
    "text_run_differ_max": 0.01,
}
TEXT_OF_MARKS = [
    "E, wrong words per 1,000 transcribed words over a book's passages: a route is clearly better when its E is at "
    "most half the other's and at least 10 lower.",
    "F, the share of printed-contents entries that open an h1 to h3: clearly better when at least 0.25 higher.",
    "P, h1 to h3 headings beyond the one that opens each contents entry (matched as for F, so a running head that "
    "repeats a title counts): clearly better when at most half the other's and at least 10 fewer.",
    "N, note references that link to a note which links back: clearly better when at least 1.5 times the other's "
    "and at least 50 more.",
    "Structure is clearly better for a route when it is clearly better on at least one of F, P and N and clearly "
    "worse on none.",
    "A route that failed (refused, timed out, not result=ok, a changed identity, a cache hit, no intermediate HTML) "
    "gives could_not_assess, never a value.",
    "Recommendation classes, the first that matches: could not assess; keep routing; candidate: route "
    "invisible-layer scans (S0); OCR helps bad layers only; fix structure first; split.",
    "An interim report takes each book not yet run, or not yet judged, to give any verdict but could_not_assess, "
    "and calls the class decided when every such outcome gives the same class.",
]
TIME_LIMITS = {"ocr": {"base_s": 600, "per_page_s": 20}, "text": {"base_s": 600, "per_page_s": 2},
               "text_check": {"base_s": 600, "per_page_s": 20}}
NORMALISATION_RULES = [
    "case is ignored",
    "punctuation is ignored, curly quotes included",
    "ligatures are read as their letters",
    "a word broken at a line end by a hyphen is joined",
    "an old spelling is right only if it matches the print",
    "a route's text is read as a reader sees it: tags and line breaks are spaces, and a note mark is not a word",
]

CENSUS_SCHEMA = "eb420-census-v1"
SPARK_S_PER_PAGE = 12      # whole-book OCR on the Spark (EB-422 measured about 12 s a page for OCR alone)
TEXT_CHECK_S_PER_PAGE = 2  # tools/text_check_book.py on the Blackwell
_CID_RE = re.compile(r"\(cid:\d+\)")
_WORD_RE = re.compile(r"[A-Za-z]+")
_RUN_RE = re.compile(r"([A-Za-z])\1{3,}")  # four or more of one letter: "KKKKK" once, "Mississippi" never
# S3's list, frozen with the census (the planning probe's list): the share of a text's words that are on it.
COMMON_WORDS = frozenset((
    "the of and to a in that is was he for it with as his on be at by i this had not are but from or have an they "
    "which one you were her all she there would their we him been has when who will more no if out so said what up "
    "its about into than them can only other new some could time these two may then do first any my now such like "
    "our over man me even most made after also did many before must through back years where much your way well "
    "down should because each just those people how too little state good very make world still own see men work "
    "long get here between both life being under never day same another know while last might us great old year "
    "off come since against go came right used take three").split())

# The judging code: one file, so the freeze digest covers exactly the code that decides a verdict.
JUDGING_CODE = ("text_layer_judge.py",)

EXIT_OK, EXIT_VERDICT, EXIT_NOT_ASSESSED, EXIT_CONFIG = 0, 1, 2, 3


class BenchError(Exception):
    """A refusal or a configuration fault, with a fixed code (``reason`` on the stdout line)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _default_run_child(cmd: list[str], timeout: int, env: dict[str, str], log_path: Path) -> Any:
    """``scan_bench.run_with_tree_kill``: a kill-on-close job, and the whole process tree stopped at the limit."""
    return _scan_bench().run_with_tree_kill(cmd, timeout, env=env, log_path=log_path)


def _default_read_identity(name: str) -> Any:
    from llm_targets import identity

    return identity.read_identity(name, identity.load_targets_from_file(), session=identity.make_session())


def _default_endpoints() -> dict[str, str | None]:
    import llm_calllog
    from llm_targets import identity

    targets = identity.load_targets_from_file()
    return {name: llm_calllog.endpoint_of(targets[name].base_url) if name in targets else None
            for name in ("spark", "blackwell")}


def _default_call_log(env: Mapping[str, str]) -> Path | None:
    import llm_calllog

    config = llm_calllog.load_config()
    return llm_calllog.resolve_path(env=env, config=config) if llm_calllog.is_enabled(config) else None


def _default_git_state(root: Path) -> dict:
    """The checked-out commit, and whether the code a conversion runs (``tools/``, ``module/``) has local changes."""
    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    status = git("status", "--porcelain", "--", "tools", "module")
    return {"commit": git("rev-parse", "HEAD"), "dirty": None if status is None else bool(status)}


@dataclass
class Deps:
    """What a command needs from outside, so tests can stand in for it."""

    repo_root: Path
    check_input: Callable[[str], str | None]  # an intake-root refusal code for a path, or None
    now: Callable[[], datetime]
    manifest: Path | None
    run_child: Callable[[list[str], int, dict[str, str], Path], Any] = _default_run_child
    read_identity: Callable[[str], Any] = _default_read_identity
    endpoints: Callable[[], dict[str, str | None]] = _default_endpoints
    call_log: Callable[[Mapping[str, str]], Path | None] = _default_call_log
    pwsh: Callable[[], str | None] = lambda: shutil.which("pwsh")
    git_state: Callable[[Path], dict] = _default_git_state
    base_env: Mapping[str, str] | None = None


@lru_cache(maxsize=1)
def _intake_sources() -> tuple:
    import intake_input_check

    return tuple(intake_input_check.default_find_sources(None))


def _default_check_input(path: str) -> str | None:
    from llm_targets import resolve as rs

    res = rs.check_input(path, find_sources=_intake_sources)
    return None if res.ok else res.reason


def default_deps() -> Deps:
    return Deps(repo_root=REPO_ROOT, check_input=_default_check_input,
                now=lambda: datetime.now(timezone.utc), manifest=REPO_ROOT / DEFAULT_MANIFEST)


def default_work_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "EbookAutomation" / "eb420"


@lru_cache(maxsize=1)
def _scan_bench():
    """``tools/scan_bench.py``, imported when first needed (it pulls in the vision provider)."""
    return importlib.import_module("scan_bench")


def bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def judging_code_sha256(names: Iterable[str] = JUDGING_CODE) -> str:
    return text_sha256("\0".join((TOOLS_DIR / name).read_text(encoding="utf-8") for name in names))


def set_code_sha256(set_data: Mapping) -> str:
    """The digest of the judging files a set names; the first set (EB-420) names none and has its one file."""
    names = set_data.get("judging_code")
    return judging_code_sha256(names) if names else judging_code_sha256()


def second_run_counts(set_data: Mapping, code: str | None) -> bool:
    """Whether a set lets one more run count after a first record that failed with ``code`` (EB-494: a timeout, or the
    Spark went away: such a failure says nothing about the book)."""
    return bool(code) and str(code).split(":")[0] in (set_data.get("second_run_after") or ())


def _scored_index(set_data: Mapping, records: list[tuple[Path, dict]]) -> int:
    """Which of a route's records is judged: the first, or the second where the set lets it count."""
    first = records[0][1]
    return 1 if len(records) > 1 and first.get("status") == "finished" and second_run_counts(
        set_data, first.get("code")) else 0


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# =========================================================================== the books
def load_books(path: Path, manifest: Path | None) -> list[dict]:
    """The books file's rows as ``{"id", "role", "path", "sha256"}``; a scan-bench id fills in from the manifest."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BenchError("books_unreadable") from None
    rows = data.get("books") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        raise BenchError("books_invalid")
    bench: dict[str, dict] = {}
    if manifest is not None and Path(manifest).is_file():
        try:
            bench = {str(r.get("id")): r for r in json.loads(Path(manifest).read_text(encoding="utf-8"))["books"]}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise BenchError("manifest_unreadable") from None
    out: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise BenchError("books_invalid")
        book_id = str(row.get("id", ""))
        if not BOOK_ID_RE.match(book_id) or book_id in seen or row.get("role") not in ROLES:
            raise BenchError(f"books_invalid:{book_id or '?'}")
        seen.add(book_id)
        known = bench.get(book_id, {})
        path_text = row.get("path") or known.get("source_path")
        if not path_text:
            raise BenchError(f"books_invalid:{book_id}")
        out.append({"id": book_id, "role": row["role"], "path": str(path_text),
                    "sha256": row.get("sha256") or known.get("sha256") or None})
    return out


def book_facts(path: Path) -> dict:
    """The file's sha256 and page count."""
    import pymupdf

    try:
        with pymupdf.open(path) as doc:
            pages = doc.page_count
    except Exception:  # noqa: BLE001 - an unreadable book is a refusal, not a crash
        raise BenchError("book_unreadable") from None
    return {"sha256": file_sha256(Path(path)), "pages": pages}


def hidden_share(path: Path, sample_pages: int = S0_SAMPLE_PAGES) -> dict:
    """S0 of the PDF at ``path``: the share of its sampled characters drawn invisible (``hidden_text.hidden_share``)."""
    import pymupdf

    with pymupdf.open(path) as doc:
        return hidden_text.hidden_share(doc, sample_pages)


# =========================================================================== the draws
def draw_controls(pool: list[dict], seed: int, exclude_sha: set[str], k: int = CONTROLS_DRAWN) -> dict:
    """Draw ``k`` controls by seed from the eligible pool rows (``id``, ``sha256``, ``pages``, ``s0``).

    Eligible: an invisible layer (S0 at least the threshold), at most 600 pages, not a scored book, not refused
    for an intake root (``refusal``), and the first of its hash. Every row is listed with its reason.
    """
    seen: set[str] = set()
    listed: list[dict] = []
    for row in sorted(pool, key=lambda r: r["id"]):
        sha = row["sha256"]
        if row.get("refusal"):
            reason = row["refusal"]
        elif sha in exclude_sha:
            reason = "scored_book"
        elif sha in seen:
            reason = "duplicate"
        elif row["pages"] > CONTROL_MAX_PAGES:
            reason = "too_long"
        elif row.get("s0") is None:
            reason = "no_text"
        elif row["s0"] < S0_THRESHOLD:
            reason = "not_invisible"
        else:
            reason = "eligible"
        seen.add(sha)
        listed.append({"id": row["id"], "sha256": sha, "pages": row["pages"], "s0": row.get("s0"), "reason": reason})
    eligible = [r["id"] for r in listed if r["reason"] == "eligible"]
    drawn = sorted(random.Random(f"{seed}:controls").sample(eligible, min(k, len(eligible))))
    return {"seed": seed, "pool": listed, "drawn": drawn, "short": len(eligible) < k}


def prepare_controls(pool: list[dict], *, seed: int, exclude_sha: set[str],
                     check_input: Callable[[str], str | None]) -> dict:
    """``draw_controls`` after the intake check of each pool row's ``path`` (a refused book is never drawn)."""
    rows = []
    for row in pool:
        refusal = check_input(row["path"])
        rows.append({k: v for k, v in row.items() if k != "path"} | ({"refusal": refusal} if refusal else {}))
    return draw_controls(rows, seed, exclude_sha)


def draw_passages(reference: dict, book_id: str, seed: int, n: int = PASSAGES_PER_BOOK) -> dict:
    """The body pages a book's passages come from, drawn by seed, and the one Joe checks.

    Each book draws on its own stream, so adding a book never moves another's passages. A body with ``n`` pages
    or fewer gives every page once, flagged ``short`` when fewer.
    """
    skip = set(reference["skip_pages"])
    pages = [p for p in range(reference["body_first"], reference["body_last"] + 1) if p not in skip]
    if not pages:
        raise BenchError(f"no_body_pages:{book_id}")
    if len(pages) <= n:
        chosen = pages
    else:
        chosen = sorted(random.Random(f"{seed}:passages:{book_id}").sample(pages, n))
    check = random.Random(f"{seed}:check:{book_id}").choice(chosen)
    return {"pages": chosen, "short": len(chosen) < n, "check_page": check}


def _read_json(path: Path, missing: str, invalid: str) -> tuple[dict, bytes]:
    try:
        raw = path.read_bytes()
    except OSError:
        raise BenchError(missing) from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise BenchError(invalid) from None
    if not isinstance(data, dict):
        raise BenchError(invalid)
    return data, raw


def _int_list(value: Any) -> bool:
    return isinstance(value, list) and all(isinstance(v, int) and not isinstance(v, bool) for v in value)


def load_reference(work_dir: Path, book_id: str) -> dict:
    data, _ = _read_reference(work_dir, book_id)
    return data


def _read_reference(work_dir: Path, book_id: str) -> tuple[dict, bytes]:
    data, raw = _read_json(Path(work_dir) / "reference" / f"{book_id}.json",
                           f"missing_reference:{book_id}", f"reference_invalid:{book_id}")
    first, last = data.get("body_first"), data.get("body_last")
    entries = data.get("contents_entries")
    if (not isinstance(first, int) or not isinstance(last, int) or first < 1 or last < first
            or not _int_list(data.get("skip_pages")) or not _int_list(data.get("contents_pages"))
            or not isinstance(entries, list) or not all(isinstance(e, str) and e.strip() for e in entries)):
        raise BenchError(f"reference_invalid:{book_id}")
    return data, raw


def _read_transcription(work_dir: Path, book_id: str, drawn: dict) -> tuple[dict, bytes]:
    data, raw = _read_json(Path(work_dir) / "transcriptions" / f"{book_id}.json",
                           f"missing_transcription:{book_id}", f"transcription_invalid:{book_id}")
    passages = data.get("passages")
    if not isinstance(passages, list) or not all(
            isinstance(p, dict) and isinstance(p.get("page"), int) and isinstance(p.get("text"), str)
            and p["text"].split() for p in passages):
        raise BenchError(f"transcription_invalid:{book_id}")
    pages = sorted(p["page"] for p in passages)
    if pages != drawn["pages"]:
        raise BenchError(f"transcription_pages:{book_id}:expected={','.join(map(str, drawn['pages']))}")
    checked = data.get("checked")
    if (not isinstance(checked, dict) or checked.get("page") != drawn["check_page"]
            or not str(checked.get("by", "")).strip()):
        raise BenchError(f"unchecked:{book_id}")
    return data, raw


# =========================================================================== draw and freeze
def _check_book(entry: dict, deps: Deps) -> dict:
    """Hash, page count and S0 of a book, after its expected hash and the intake check."""
    path = Path(entry["path"])
    if not path.is_file():
        raise BenchError(f"book_missing:{entry['id']}")
    refusal = deps.check_input(str(path))
    if refusal and entry["role"] != "pool":
        raise BenchError(f"{refusal}:{entry['id']}")
    try:
        facts = book_facts(path)
    except BenchError:
        raise BenchError(f"book_unreadable:{entry['id']}") from None
    if entry["sha256"] and facts["sha256"] != entry["sha256"].lower():
        raise BenchError(f"sha_mismatch:{entry['id']}")
    return {**facts, "s0": hidden_share(path)["s0"], "refusal": refusal}


def _draw_inputs(books: list[dict], deps: Deps, seed: int) -> tuple[dict, dict, list[dict]]:
    """Facts of every book and the control draw. Returns (facts by id, controls, the books to transcribe)."""
    facts = {b["id"]: _check_book(b, deps) for b in books}
    scored_sha = {facts[b["id"]]["sha256"] for b in books if b["role"] != "pool"}
    pool = [{"id": b["id"], "path": b["path"], **{k: facts[b["id"]][k] for k in ("sha256", "pages", "s0")}}
            for b in books if b["role"] == "pool"]
    controls = prepare_controls(pool, seed=seed, exclude_sha=scored_sha,
                                check_input=lambda p: next((facts[b["id"]]["refusal"] for b in books
                                                            if b["path"] == p), None))
    drawn = set(controls["drawn"])
    chosen = [b for b in books if b["role"] != "pool" or b["id"] in drawn]
    return facts, controls, chosen


def build_set(books: list[dict], deps: Deps, work_dir: Path, seed: int) -> dict:
    facts, controls, chosen = _draw_inputs(books, deps, seed)
    rows = []
    for book in chosen:
        ref, ref_raw = _read_reference(work_dir, book["id"])
        drawn = draw_passages(ref, book["id"], seed)
        trans, trans_raw = _read_transcription(work_dir, book["id"], drawn)
        checked = trans["checked"]
        f = facts[book["id"]]
        rows.append({
            "id": book["id"],
            "role": "control" if book["role"] == "pool" else book["role"],
            "drawn_control": book["role"] == "pool",
            "sha256": f["sha256"], "pages": f["pages"], "s0": f["s0"],
            "contents_pages": sorted(ref["contents_pages"]), "contents_entries": len(ref["contents_entries"]),
            "body_first": ref["body_first"], "body_last": ref["body_last"], "skip_pages": sorted(ref["skip_pages"]),
            "passage_pages": drawn["pages"], "passages_short": drawn["short"],
            "passage_words": [len(p["text"].split()) for p in sorted(trans["passages"], key=lambda p: p["page"])],
            "checked_page": drawn["check_page"], "checked_by": str(checked["by"]).strip(),
            "check_corrections": checked.get("corrections"),
            "reference_sha256": bytes_sha256(ref_raw), "transcription_sha256": bytes_sha256(trans_raw),
        })
    return {
        "schema": SET_SCHEMA, "ticket": "EB-420", "created": _iso(deps.now()), "seed": seed,
        "job_kind": JOB_KIND, "books": rows,
        "controls": {"pool": controls["pool"], "drawn": controls["drawn"], "short": controls["short"],
                     "max_pages": CONTROL_MAX_PAGES},
        "passages_per_book": PASSAGES_PER_BOOK, "passage_words": PASSAGE_WORDS,
        "marks": MARKS, "text_of_marks": TEXT_OF_MARKS, "time_limits": TIME_LIMITS,
        "normalisation": NORMALISATION_RULES, "s0_threshold": S0_THRESHOLD, "s0_sample_pages": S0_SAMPLE_PAGES,
        "waiver": None, "code_sha256": None, "frozen_at": None, "redrawn": [], "freeze_history": [],
    }


def load_set(path: Path) -> tuple[dict, str]:
    """The set file and the sha256 of its bytes."""
    data, raw = _read_json(Path(path), "no_set", "set_invalid")
    if data.get("schema") not in (SET_SCHEMA, SECOND_SET_SCHEMA) or not isinstance(data.get("books"), list):
        raise BenchError("set_invalid")
    return data, bytes_sha256(raw)


def freeze_set(path: Path, now: datetime, *, force: bool = False, census: Path | None = None) -> dict:
    data, _ = load_set(path)
    if data.get("code_sha256"):
        if not force:
            raise BenchError("already_frozen")
        data.setdefault("freeze_history", []).append(
            {"code_sha256": data["code_sha256"], "frozen_at": data.get("frozen_at")})
    data["code_sha256"] = set_code_sha256(data)
    data["frozen_at"] = _iso(now)
    if census is not None:
        if not Path(census).is_file():
            raise BenchError("census_missing")
        data["census_sha256"] = file_sha256(Path(census))
        data["census_file"] = Path(census).name
    write_json(path, data)
    return data


# =========================================================================== the census (unit 2)
def text_signals(text: str) -> dict:
    """S1 to S3 of a text: ``(cid:N)`` codes and runs of one letter per 1,000 words, and the common-word share.

    Words are runs of Latin letters, counted after the cid codes are taken out. No words gives ``None`` shares.
    """
    cids = len(_CID_RE.findall(text))
    words = _WORD_RE.findall(_CID_RE.sub(" ", text))
    n = len(words)
    if not n:
        return {"words": 0, "cid_per_1kw": None, "runs_per_1kw": None, "common_share": None, "cid": cids}
    return {"words": n, "cid_per_1kw": round(1000 * cids / n, 2),
            "runs_per_1kw": round(1000 * len(_RUN_RE.findall(" ".join(words))) / n, 2),
            "common_share": round(sum(1 for w in words if w.lower() in COMMON_WORDS) / n, 3), "cid": cids}


def book_text_signals(path: Path) -> dict:
    """S1 to S3 on every page, read by pdfminer as the text route reads it."""
    from pdfminer.high_level import extract_text

    return text_signals(extract_text(str(path)))


def route_hours(pages: list[int]) -> dict:
    """What a route-all rule costs for books of these page counts: per book first, then in all."""
    if not pages:
        return {"books": 0}
    ordered = sorted(pages)
    p90 = ordered[max(0, math.ceil(0.9 * len(ordered)) - 1)]  # nearest rank
    median = statistics.median(ordered)
    total = sum(ordered)
    return {"books": len(ordered), "pages_median": median, "pages_p90": p90, "pages_total": total,
            "spark_hours_median": round(median * SPARK_S_PER_PAGE / 3600, 2),
            "spark_hours_p90": round(p90 * SPARK_S_PER_PAGE / 3600, 2),
            "spark_hours_total": round(total * SPARK_S_PER_PAGE / 3600, 2),
            "text_check_hours_total": round(total * TEXT_CHECK_S_PER_PAGE / 3600, 2)}


def edge_lists(rows: Iterable[dict]) -> dict:
    """The books a rule on S0 would have to look at: S0 from 0.50 to under 0.90, and the invisible books the
    classifier calls ``digital_native``."""
    rows = list(rows)
    return {
        "s0_0_50_to_0_90": [r["id"] for r in rows if r.get("s0") is not None and 0.50 <= r["s0"] < S0_THRESHOLD],
        "invisible_but_digital_native": [r["id"] for r in rows if r.get("s0") is not None
                                         and r["s0"] >= S0_THRESHOLD and r.get("classification") == "digital_native"],
    }


def _classification(path: Path) -> str | None:
    try:
        from classify_source import classify_pdf

        return classify_pdf(str(path)).get("classification")
    except Exception:  # noqa: BLE001 - a book the classifier cannot read has no verdict
        return None


def bench_archive_rows(manifest: Path | None, archive_dir: Path) -> list[tuple[str, Path, str | None]]:
    """The scan-bench rows, then the archive's PDFs as ``ARC00``... in sorted order, as the EB-394 record."""
    rows: list[tuple[str, Path, str | None]] = []
    if manifest is not None and Path(manifest).is_file():
        for book in json.loads(Path(manifest).read_text(encoding="utf-8"))["books"]:
            rows.append((str(book["id"]), Path(book["source_path"]), book.get("track")))
    for index, path in enumerate(sorted(Path(archive_dir).glob("*.pdf"))):
        rows.append((f"ARC{index:02d}", path, "archive"))
    return rows


def _s0_row(book_id: str, path: Path) -> dict:
    try:
        facts = book_facts(path)
        share = hidden_share(path)
    except Exception:  # noqa: BLE001 - listed and passed over: the census goes on
        return {"id": book_id, "error": "unreadable"}
    return {"id": book_id, "sha256": facts["sha256"], "pages": facts["pages"], "s0": share["s0"],
            "pages_with_text": share["pages_with_text"], "pages_sampled": share["pages_sampled"],
            "pages_unreadable": share["pages_unreadable"], "classification": _classification(path)}


def library_rows(root: Path, check_input: Callable[[str], str | None]) -> tuple[list[dict], int]:
    """S0 of every distinct PDF under ``root`` (one per size and page count), with no name kept."""
    import pymupdf

    seen: set[tuple[int, int]] = set()
    rows: list[dict] = []
    errors = 0
    for path in sorted(Path(root).rglob("*.pdf")):
        try:
            size = path.stat().st_size
            with pymupdf.open(path) as doc:
                if doc.needs_pass:
                    errors += 1
                    continue
                pages = doc.page_count
            if pages == 0 or (size, pages) in seen:
                continue
            seen.add((size, pages))
            rows.append({"pages": pages, "s0": hidden_share(path)["s0"], "intake": bool(check_input(str(path)))})
        except Exception:  # noqa: BLE001 - counted, never named
            errors += 1
    return rows, errors


def _bands(rows: list[dict]) -> dict:
    values = [r["s0"] for r in rows]
    return {"none": sum(1 for v in values if v is None),
            "lt_0_50": sum(1 for v in values if v is not None and v < 0.50),
            "0_50_to_0_90": sum(1 for v in values if v is not None and 0.50 <= v < S0_THRESHOLD),
            "ge_0_90": sum(1 for v in values if v is not None and v >= S0_THRESHOLD)}


def build_census(*, books: list[dict], manifest: Path | None, archive_dir: Path, library_root: Path,
                 deps: Deps, drawn_controls: Iterable[str] = ()) -> dict:
    started = time.monotonic()
    bench = bench_archive_rows(manifest, archive_dir)
    archive_rows = [_s0_row(book_id, path) for book_id, path, _ in bench]
    tracks = {book_id: track for book_id, _, track in bench}
    paths = {book_id: path for book_id, path, _ in bench}
    drawn = set(drawn_controls)
    scored = [(b["id"], Path(b["path"]), b["role"]) for b in books if b["role"] != "pool" or b["id"] in drawn]
    known = {s[0] for s in scored}
    scored += [(book_id, paths[book_id], "track_b") for book_id, track in tracks.items()
               if track == "B" and book_id not in known]
    signals = []
    for book_id, path, role in scored:
        row = {"id": book_id, "role": "control" if role == "pool" else role}
        try:
            row.update({"pages": book_facts(path)["pages"], "s0": hidden_share(path)["s0"],
                        **book_text_signals(path)})
        except Exception:  # noqa: BLE001 - listed and passed over
            row["error"] = "unreadable"
        signals.append(row)
    lib, lib_errors = library_rows(library_root, deps.check_input)
    invisible = [r for r in lib if r["s0"] is not None and r["s0"] >= S0_THRESHOLD]
    return {
        "schema": CENSUS_SCHEMA, "ticket": "EB-420", "created": _iso(deps.now()),
        "s0_threshold": S0_THRESHOLD, "s0_sample_pages": S0_SAMPLE_PAGES,
        "rates": {"spark_s_per_page": SPARK_S_PER_PAGE, "text_check_s_per_page": TEXT_CHECK_S_PER_PAGE},
        "common_words_sha256": text_sha256(" ".join(sorted(COMMON_WORDS))),
        "bench_archive": archive_rows, "edges": edge_lists(archive_rows), "scored_signals": signals,
        "library": {"pdfs_distinct": len(lib), "errors": lib_errors, "s0_bands": _bands(lib),
                    "under_intake": sum(1 for r in lib if r["intake"]),
                    "invisible_rows": sorted([r["pages"], r["intake"]] for r in invisible)},
        "hours": {"bench_archive": route_hours([r["pages"] for r in archive_rows
                                                if r.get("s0") is not None and r["s0"] >= S0_THRESHOLD]),
                  "library": route_hours([r["pages"] for r in invisible]),
                  "library_outside_intake": route_hours([r["pages"] for r in invisible if not r["intake"]])},
        "seconds": round(time.monotonic() - started, 1),
    }


def render_census_markdown(census: dict) -> str:
    def num(v: Any) -> str:
        return "-" if v is None else str(v)

    lines = [f"# EB-420 census, {census['created']}", "",
             "Counts, ids and digests only. S0 is the share of characters drawn invisible on "
             f"{census['s0_sample_pages']} sampled pages; S1 to S3 are read by pdfminer on every page.", "",
             "## Scored books, A1 and Track B", "",
             "| id | role | pages | S0 | S1 cid/1kw | S2 runs/1kw | S3 common |", "|---|---|---|---|---|---|---|"]
    for r in census["scored_signals"]:
        lines.append(f"| {r['id']} | {r['role']} | {num(r.get('pages'))} | {num(r.get('s0'))} | "
                     f"{num(r.get('cid_per_1kw'))} | {num(r.get('runs_per_1kw'))} | {num(r.get('common_share'))} |")
    lines += ["", "## Bench and archive", "", "| id | pages | S0 | sampled pages with text | classifier |",
              "|---|---|---|---|---|"]
    for r in census["bench_archive"]:
        with_text = f"{r['pages_with_text']} of {r['pages_sampled']}" if "pages_with_text" in r else "-"
        lines.append(f"| {r['id']} | {num(r.get('pages'))} | {num(r.get('s0', r.get('error')))} | {with_text} | "
                     f"{num(r.get('classification'))} |")
    edges = census["edges"]
    lib = census["library"]
    lines += ["", "## Edges", "",
              f"- S0 from 0.50 to under 0.90: {', '.join(edges['s0_0_50_to_0_90']) or 'none'}",
              f"- S0 0.90 or more but called digital_native: "
              f"{', '.join(edges['invisible_but_digital_native']) or 'none'}", "",
              "## Library", "",
              f"{lib['pdfs_distinct']} distinct PDFs ({lib['errors']} unreadable or encrypted), "
              f"{lib['under_intake']} under an intake root. S0 bands: " +
              ", ".join(f"{k} {v}" for k, v in lib["s0_bands"].items()) + ".", "",
              "## Hours of a route-all rule", "",
              f"At {census['rates']['spark_s_per_page']} s a page on the Spark and "
              f"{census['rates']['text_check_s_per_page']} s a page for the text check.", "",
              "| books | n | pages median | p90 | Spark h per book (median) | Spark h total | text check h total |",
              "|---|---|---|---|---|---|---|"]
    for name, h in census["hours"].items():
        lines.append(f"| {name} | {h['books']} | {num(h.get('pages_median'))} | {num(h.get('pages_p90'))} | "
                     f"{num(h.get('spark_hours_median'))} | {num(h.get('spark_hours_total'))} | "
                     f"{num(h.get('text_check_hours_total'))} |")
    return "\n".join(lines) + "\n"



# =========================================================================== the two routes (unit 3)
RUN_SCHEMA = "eb420-run-v1"
ARMS = ("text", "ocr")
SCORED_ROLES = ("problem", "control", *LAYER_KINDS)
# D3: the text route reads fresh; D4: the OCR route asks for the Spark and keeps the pages it saved (no -NoCache).
ROUTE_SWITCHES = {"text": "-NoCache -NoTextCheck", "ocr": "-UseOCR -OcrTarget spark -NoTextCheck"}
# D3's second text run compared two runs while the extractor's order could change between them. PR #285 (EB-429)
# merged on 2026-12-21, before any run, so one text run is the conversion.
SECOND_TEXT_RUN = "not_needed:eb429_merged"

_OCR_START_RE = re.compile(r"Kindle: ocr-target start target=(\S+) identity_sha=(\S+) run_id=(\S+)")
_LAYOUT_RE = re.compile(r"Kindle: page layout: (\d+) headings, (\d+) of (\d+) printed contents entries matched, "
                        r"(\d+) of (\d+) notes linked")
_LAYOUT_KEYS = ("headings", "contents_matched", "contents_entries", "notes_linked", "notes")
_LAYOUT_WARNINGS = {
    "contents_without_heading": re.compile(r"Kindle: page layout: (\d+) printed contents entries have no heading"),
    "unaccounted_lines": re.compile(r"Kindle: page layout: (\d+) lines that were read are not in the book"),
    "broken_off_paragraphs": re.compile(r"Kindle: page layout: (\d+) paragraphs stop in mid-sentence"),
    "picture_pages_missing": re.compile(r"Kindle: page layout: pictures on (\d+) pages are not in the book"),
    "whole_page_pictures": re.compile(r"Kindle: page layout: the pictures cut from (\d+) of \d+ pages"),
}
# The module's result cache ("cache HIT"), and the extractor's cache in its own log and as the module repeats it.
_CACHE_HIT_RES = (re.compile(r"Kindle: cache HIT"), re.compile(r"EXTRACTION CACHE HIT"),
                  re.compile(r"Kindle: served from extraction cache"))
_CACHE_BYPASS_RE = re.compile(r"Extraction cache bypassed")  # extract_tts_text.py, under --no-cache


def build_route_command(pwsh: str, module_psd1: Path, source: Path, out_dir: Path, arm: str) -> list[str]:
    """The pwsh argv for one route. Every path is a single-quoted literal (``ps_quote``), never interpolated.

    ``Convert-ToKindle`` returns ``Success``; a conversion that did not succeed exits 1, as a thrown error does.
    """
    if arm not in ROUTE_SWITCHES:
        raise ValueError(f"arm must be one of {ARMS}, not {arm!r}")
    from ps_quote import ps_quote

    script = (f"Import-Module {ps_quote(module_psd1)} -Force; "
              f"$r = @(Convert-ToKindle -InputFile {ps_quote(source)} -OutputDir {ps_quote(out_dir)} "
              f"{ROUTE_SWITCHES[arm]}); "
              f"if (-not ($r.Count -and $r[-1].Success)) {{ exit 1 }}")
    return [pwsh, "-NoProfile", "-NonInteractive", "-Command", script]


def parse_route_log(log_text: str, extractor_log: str = "") -> dict:
    """What a route's logs say: the route and any refusal (``scan_bench.parse_route_lines``), the OCR start identity,
    the page-layout counts, and the cache lines. ``extractor_log`` is the extractor's own log, which the module does
    not repeat: only there does "Extraction cache bypassed" count."""
    text = log_text or ""
    facts = _scan_bench().parse_route_lines(text)
    start = _OCR_START_RE.search(text)
    facts["ocr_start"] = ({"target": start.group(1), "identity_sha": start.group(2), "run_id": start.group(3)}
                          if start else None)
    layout = _LAYOUT_RE.search(text)
    if layout:
        counts = dict(zip(_LAYOUT_KEYS, (int(g) for g in layout.groups())))
        for key, pattern in _LAYOUT_WARNINGS.items():
            found = pattern.search(text)
            counts[key] = int(found.group(1)) if found else 0
        facts["layout"] = counts
    else:
        facts["layout"] = None
    both = text + "\n" + (extractor_log or "")
    facts["cache_hit"] = any(p.search(both) for p in _CACHE_HIT_RES)
    facts["cache_bypassed"] = bool(_CACHE_BYPASS_RE.search(extractor_log or ""))
    return facts


def pipeline_hash(tools_dir: Path) -> str | None:
    """``extract_tts_text._PIPELINE_HASH``, worked out the same way without importing the extractor."""
    h = hashlib.sha256()
    try:
        for name in ("extract_tts_text.py", "ocr_page_layout.py", "ocr_double_pages.py", "blank_pages.py",
                     "fitted_ocr_layer.py", "hidden_text.py", "scan_pictures.py", "ink_note_marks.py",
                     "printed_lines.py"):
            h.update((Path(tools_dir) / name).read_bytes())
    except OSError:
        return None
    return h.hexdigest()[:16]


def bench_env(base: Mapping[str, str] | None, temp_dir: Path) -> dict[str, str]:
    """The pinned harness environment (``pins.pinned_env``), job kind ``bench``, with the run's own TEMP and TMP."""
    from llm_targets import pins

    env = pins.pinned_env(os.environ if base is None else base, job_kind=JOB_KIND)
    env["TEMP"] = env["TMP"] = str(temp_dir)
    return env


def intermediate_html(out_dir: Path) -> dict | None:
    """The HTML Calibre was given (``.intermediates/*_kindle.html``), or None unless there is exactly one."""
    found = sorted((Path(out_dir) / ".intermediates").glob("*_kindle.html"))
    if len(found) != 1:
        return None
    return {"file": found[0].relative_to(out_dir).as_posix(), "sha256": file_sha256(found[0]),
            "bytes": found[0].stat().st_size}


def book_output(out_dir: Path) -> Path | None:
    """The converted book: the one KFX, else the one AZW3."""
    for pattern in ("*.kfx", "*.azw3"):
        found = sorted(Path(out_dir).glob(pattern))
        if len(found) == 1:
            return found[0]
    return None


def _identity_view(identity: Any) -> dict | None:
    if identity is None:
        return None
    return {"available": bool(identity.available), "reason": identity.reason or None,
            "identity_sha": identity.identity_sha or None, "run_id": identity.run_id}


def route_problem(arm: str, *, timed_out: bool, exit_code: int | None, facts: dict, html: dict | None,
                  identity: tuple[Any, Any] | None, calls: dict) -> str | None:
    """Why a route's conversion cannot be judged, as a fixed code, or None. The order is the order of evidence: a
    timeout cuts the log short, a refusal starts nothing, and a cache or a changed machine makes the text not this
    run's."""
    if timed_out:
        return "timeout"
    if arm == "text" and facts.get("route") == "ocr":
        return "routes_ocr"
    if facts.get("refusal"):
        return str(facts["refusal"])
    if facts.get("cache_hit"):
        return "cache_hit"
    if facts.get("route") != arm:
        return f"route:{facts.get('route') or 'none'}"
    if arm == "text" and not facts.get("cache_bypassed"):
        return "cache_not_bypassed"
    if arm == "ocr":
        from llm_targets import identity as _identity

        before, after = identity
        if not after.available:
            return f"identity_unreadable:{after.reason}"
        start = facts.get("ocr_start") or {}
        if (not _identity.same_build(before, after) or start.get("identity_sha") != before.identity_sha
                or start.get("run_id") != before.run_id):
            return "identity_changed"
        if facts.get("ocr_result") != "ok":
            reason = facts.get("ocr_reason")
            return f"ocr_not_ok:{facts.get('ocr_result') or 'none'}" + (f":{reason}" if reason else "")
        pages, reused = facts.get("ocr_pages"), facts.get("ocr_reused")
        if pages is None or reused is None:
            return "ocr_counts_missing"
        if calls["spark"].get("ok", 0) < pages - reused:  # each page read anew needs an answer from the Spark
            return "spark_calls_short"
    if exit_code != 0:
        return f"convert_failed:{exit_code}"
    if html is None:
        return "no_intermediate_html"
    return None


def _time_limit(limits: Mapping, key: str, pages: int) -> int:
    block = limits[key]
    return int(block["base_s"] + block["per_page_s"] * int(pages))


def _child_logs(result: Any) -> str:
    return (getattr(result, "stdout", "") or "") + "\n" + (getattr(result, "stderr", "") or "")


def _text_check_line(stdout: str) -> dict | None:
    for raw in reversed((stdout or "").splitlines()):
        raw = raw.strip()
        if raw.startswith("{"):
            try:
                line = json.loads(raw)
            except ValueError:
                continue
            if isinstance(line, dict) and line.get("event") == "text_check_finished":
                return line
    return None


def run_text_check(book_file: Path | None, arm_dir: Path, env: dict[str, str], limit: int, deps: Deps) -> dict:
    """``text_check_book.py`` on the converted book: a secondary figure, so a failure marks only that figure."""
    if book_file is None:
        return {"outcome": "could_not_assess", "code": "no_book_output", "exit_code": None, "line": None}
    cmd = [sys.executable, str(Path(deps.repo_root) / "tools" / "text_check_book.py"), "--input", str(book_file),
           "--out-dir", str(arm_dir / "text-check")]
    result = deps.run_child(cmd, limit, env, arm_dir / "text-check.log")
    line = _text_check_line(getattr(result, "stdout", ""))
    code = getattr(result, "returncode", None)
    if getattr(result, "timed_out", False):
        outcome, why = "could_not_assess", "timeout"
    elif code in (0, 1) and line is not None:
        outcome, why = "ok", None
    elif code == 2:
        outcome, why = "could_not_assess", str((line or {}).get("reason") or "could_not_assess")
    else:
        outcome, why = "could_not_assess", f"error:{code}"
    return {"outcome": outcome, "code": why, "exit_code": code, "line": line,
            "elapsed_s": round(float(getattr(result, "elapsed", 0.0) or 0.0), 1)}


def _records(work_dir: Path, book_id: str, arm: str) -> list[tuple[Path, dict]]:
    """Every record of a book and route, oldest run first."""
    out = []
    found = (Path(work_dir) / "runs").glob(f"*/{book_id}/{arm}/record.json")
    for path in sorted(found, key=lambda p: p.parents[2].name):  # by run name, so a "-a2" rerun follows its stamp
        if not RUN_NAME_RE.match(path.parents[2].name):
            continue
        try:
            out.append((path.parent, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            out.append((path.parent, {"status": "unreadable"}))
    return out


def _summary(record: dict, **extra: Any) -> dict:
    return {"outcome": record.get("outcome"), "code": record.get("code"), "attempt": record.get("attempt"), **extra}


def run_route(*, book_id: str, row: dict, source: Path, arm: str, stamp: str, set_data: dict, set_sha: str,
              attested_by: str | None, again: bool, work_dir: Path, deps: Deps, endpoints: dict) -> dict:
    """One book by one route: start or resume its record, convert, judge what the logs and files show, then run the
    text check. Returns the line for ``run_finished``. A first record is never replaced; where the set allows it, the
    second counts in its place."""
    records = _records(work_dir, book_id, arm)
    if any(r.get("outcome") == "ok" and r.get("status") == "finished" for _, r in records):
        return _summary(next(r for _, r in records if r.get("outcome") == "ok"), skipped="finished")
    unfinished = [(d, r) for d, r in records if r.get("status") != "finished"]
    if unfinished:
        arm_dir, record = unfinished[-1]
        record["resumed"] = int(record.get("resumed") or 0) + 1
    elif records and not again:
        return _summary(records[0][1], skipped="not_assessed_first")
    else:
        attempt = len(records) + 1
        arm_dir = Path(work_dir) / "runs" / stamp / book_id / arm
        if (arm_dir / "record.json").exists():  # a run in the same second: never write over a record
            arm_dir = Path(work_dir) / "runs" / f"{stamp}-a{attempt}" / book_id / arm
        record = {"attempt": attempt, "resumed": 0}

    identity_before = None
    if arm == "ocr":
        identity_before = deps.read_identity("spark")
        if not identity_before.available:  # nothing is converted, so nothing is attempted or recorded
            return {"outcome": "not_started", "code": f"unavailable:{identity_before.reason}"}

    out_dir, temp_dir = arm_dir / "out", arm_dir / "tmp"
    for folder in (out_dir, temp_dir):
        if folder.exists():
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
    env = bench_env(deps.base_env, temp_dir)
    log_path = deps.call_log(env)
    git = deps.git_state(Path(deps.repo_root)) or {}
    instead = record["attempt"] == 2 and second_run_counts(set_data, records[0][1].get("code"))
    record.update({
        "schema": RUN_SCHEMA, "ticket": set_data.get("ticket"), "book": book_id, "arm": arm, "role": row.get("role"),
        "stamp": arm_dir.parents[1].name, "status": "started", "outcome": None, "code": None,
        "scored": (record["attempt"] == 1 or instead) and row.get("role") in SCORED_ROLES,
        "counts_for_attempt": 1 if instead else None,
        "started_at": _iso(deps.now()), "finished_at": None,
        "set_sha256": set_sha, "frozen": bool(set_data.get("code_sha256")),
        "code_sha256": set_data.get("code_sha256"), "judging_code_sha256": set_code_sha256(set_data),
        "commit": git.get("commit"), "code_dirty": git.get("dirty"),
        "pipeline_hash": pipeline_hash(Path(deps.repo_root) / "tools"), "source_sha256": row.get("sha256"),
        "quiet_attested_by": attested_by if arm == "ocr" else None,
        "waiver": bool(set_data.get("waiver")) if arm == "ocr" else False,
        "time_limit_s": _time_limit(set_data["time_limits"], arm, row["pages"]),
        "second_text_run": SECOND_TEXT_RUN if arm == "text" else None,
    })
    write_json(arm_dir / "record.json", record)

    module = Path(deps.repo_root) / "module" / "EbookAutomation.psd1"
    cmd = build_route_command(deps.pwsh() or "pwsh", module, source, out_dir, arm)
    from conversion_side_by_side import arm_calls, call_log_mark

    mark = call_log_mark(log_path)
    result = deps.run_child(cmd, record["time_limit_s"], env, arm_dir / "convert.log")
    calls = {name: arm_calls(log_path, mark, endpoints.get(name), job_kind=JOB_KIND) for name in ("spark", "blackwell")}
    identity_after = deps.read_identity("spark") if arm == "ocr" else None
    extractor_log = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                              for p in sorted(temp_dir.glob("kindle_py_out_*.txt")))
    facts = parse_route_log(_child_logs(result), extractor_log)
    timed_out = bool(getattr(result, "timed_out", False))
    html = None if timed_out else intermediate_html(out_dir)
    code = route_problem(arm, timed_out=timed_out, exit_code=getattr(result, "returncode", None), facts=facts,
                         html=html, identity=(identity_before, identity_after), calls=calls)
    warnings = []
    text_failed = calls["blackwell"].get("failed", 0) + calls["blackwell"].get("skipped", 0)
    if text_failed:
        warnings.append(f"text_model_calls_failed:{text_failed}")
    if arm == "text" and sum(calls["spark"].values()):
        warnings.append(f"spark_calls_on_text_route:{sum(calls['spark'].values())}")
    record.update({
        "exit_code": getattr(result, "returncode", None), "timed_out": timed_out,
        "elapsed_s": round(float(getattr(result, "elapsed", 0.0) or 0.0), 1),
        "route": {k: facts.get(k) for k in ("route", "route_reason", "refusal")},
        "cache": {"bypassed": facts["cache_bypassed"], "hit": facts["cache_hit"]},
        "ocr": ({"result": facts.get("ocr_result"), "reason": facts.get("ocr_reason"), "pages": facts.get("ocr_pages"),
                 "reused": facts.get("ocr_reused"), "failed_attempts": calls["spark"].get("failed", 0)}
                if arm == "ocr" else None),
        "layout": facts["layout"],
        "identity": ({"before": _identity_view(identity_before), "after": _identity_view(identity_after),
                      "logged": facts.get("ocr_start")} if arm == "ocr" else None),
        "calls": calls, "html": html, "warnings": warnings,
    })
    record["outcome"], record["code"] = ("could_not_assess", code) if code else ("ok", None)
    record["text_check"] = None
    if not code:
        limit = _time_limit(set_data["time_limits"], "text_check", row["pages"])
        record["text_check"] = run_text_check(book_output(out_dir), arm_dir, env, limit, deps)
    record["status"] = "finished"
    record["finished_at"] = _iso(deps.now())
    write_json(arm_dir / "record.json", record)
    return _summary(record)


# =========================================================================== the measures (unit 4)
MEASURE_SCHEMA = "eb420-measures-v1"
SEAL_SCHEMA = "eb420-judgments-seal-v1"
SEAL_FILE = "judgments-seal.json"
_JUDGMENT_KEY_RE = re.compile(r"^(?:text|ocr):\d+$")
_UNMEASURED = ("body_words", "debris", "debris_per_10k", "F", "F_found", "entries", "P", "headings", "N",
               "references", "E", "errors", "words", "absent", "text_check")


def _sealed_file(path: Path, expected: str | None, name: str, book_id: str) -> tuple[dict, str]:
    """A local file whose digest the set file holds: refused when it is missing or differs."""
    try:
        raw = path.read_bytes()
    except OSError:
        raise BenchError(f"missing_{name}:{book_id}") from None
    if bytes_sha256(raw) != expected:
        raise BenchError(f"{name}_changed:{book_id}")
    return json.loads(raw.decode("utf-8")), bytes_sha256(raw)


def _read_judgments(work_dir: Path, book_id: str) -> tuple[dict, str | None]:
    path = Path(work_dir) / "judgments" / f"{book_id}.json"
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}, None
    except OSError:
        raise BenchError(f"judgments_unreadable:{book_id}") from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise BenchError(f"judgments_invalid:{book_id}") from None
    if not isinstance(data, dict) or not all(
            _JUDGMENT_KEY_RE.match(k) and v in judge.JUDGMENTS for k, v in data.items()):
        raise BenchError(f"judgments_invalid:{book_id}")
    return data, bytes_sha256(raw)


def _load_seal(path: Path, ticket: str | None = "EB-420") -> dict:
    if not path.exists():
        return {"schema": SEAL_SCHEMA, "ticket": ticket, "books": {}}
    data, _ = _read_json(path, "seal_unreadable", "seal_invalid")
    if data.get("schema") != SEAL_SCHEMA or not isinstance(data.get("books"), dict):
        raise BenchError("seal_invalid")
    return data


def _check_seal(seal: dict, book_id: str, digest: str | None, reseal: set[str]) -> None:
    entry = seal["books"].get(book_id)
    if entry is None:
        return
    if digest is None:
        raise BenchError(f"judgments_missing:{book_id}")
    if digest != entry.get("sha256") and book_id not in reseal:
        raise BenchError(f"judgments_changed:{book_id}")


def _seal(seal: dict, book_id: str, digest: str | None, now: str) -> bool:
    """Seal a book's judgments at first use, or record a reseal; True when the seal changed."""
    if digest is None:
        return False
    entry = seal["books"].get(book_id)
    if entry is None:
        seal["books"][book_id] = {"sha256": digest, "sealed_at": now, "history": []}
        return True
    if entry.get("sha256") == digest:
        return False
    entry.setdefault("history", []).append(
        {"sha256": entry.get("sha256"), "sealed_at": entry.get("sealed_at"), "replaced_at": now})
    entry["sha256"], entry["sealed_at"] = digest, now
    return True


def _route_html(arm_dir: Path | None, record: dict | None) -> tuple[str | None, str | None]:
    """The route's code when it cannot be measured, else its intermediate HTML as the run recorded it."""
    if record is None:
        return "not_run", None
    if record.get("status") == "unreadable":
        return "record_unreadable", None
    if record.get("status") != "finished":
        return "unfinished", None
    if record.get("outcome") != "ok":
        return str(record.get("code") or "could_not_assess"), None
    html = record.get("html") or {}
    try:
        raw = (Path(arm_dir) / "out" / str(html["file"])).read_bytes()
    except (KeyError, OSError):
        return "html_missing", None
    if bytes_sha256(raw) != html.get("sha256"):
        return "html_changed", None
    return None, raw.decode("utf-8", errors="replace")


def _record_view(record: dict) -> dict:
    return {"stamp": record.get("stamp"), "attempt": record.get("attempt"), "outcome": record.get("outcome"),
            "code": record.get("code"), "set_sha256": record.get("set_sha256"), "frozen": record.get("frozen"),
            "source_sha256": record.get("source_sha256"), "html_sha256": (record.get("html") or {}).get("sha256")}


def measure_book(*, book_id: str, row: dict, set_data: dict, set_sha: str, work_dir: Path, seal: dict,
                 reseal: set[str], now: str) -> dict:
    """The measures of both routes of one book, the passages to search, and the judgments' digest. Refuses (raises)
    before anything is written."""
    ref, ref_sha = _sealed_file(Path(work_dir) / "reference" / f"{book_id}.json", row.get("reference_sha256"),
                                "reference", book_id)
    trans, trans_sha = _sealed_file(Path(work_dir) / "transcriptions" / f"{book_id}.json",
                                    row.get("transcription_sha256"), "transcription", book_id)
    judgments, judgments_sha = _read_judgments(work_dir, book_id)
    _check_seal(seal, book_id, judgments_sha, reseal)
    marks = set_data["marks"]
    routes: dict[str, dict] = {}
    records: dict[str, dict | None] = {}
    listed: dict[str, list[dict]] = {}
    measured: dict[str, dict] = {}
    for arm in ARMS:
        found = _records(work_dir, book_id, arm)
        judged = _scored_index(set_data, found) if found else 0
        arm_dir, record = found[judged] if found else (None, None)
        records[arm] = _record_view(record) if record is not None else None
        listed[arm] = [_record_view(r) for i, (_, r) in enumerate(found) if i != judged]
        code, html = _route_html(arm_dir, record)
        layout = (record or {}).get("layout")
        if code:
            routes[arm] = {"code": code, **dict.fromkeys(_UNMEASURED), "passages": [], "unjudged": [],
                           "layout": layout}
            continue
        try:
            numbers = judge.route_measures(html, trans["passages"], ref["contents_entries"],
                                           similarity=marks["heading_similarity"],
                                           absent_window=marks["absent_window"])
        except ValueError:
            raise BenchError(f"transcription_invalid:{book_id}") from None
        numbers["text_check"] = judge.text_check_figure(record.get("text_check"), numbers["body_words"],
                                                        marks["unanswered_pages_max"])
        measured[arm] = numbers
        routes[arm] = {"code": None, **numbers, "layout": layout}
    possibly = {f"{arm}:{p['page']}": (arm, p) for arm, numbers in measured.items()
                for p in numbers["passages"] if p["status"] == "possibly_absent"}
    if any(key not in possibly for key in judgments):
        raise BenchError(f"judgment_unlisted:{book_id}")
    accuracy = judge.book_accuracy({arm: numbers["passages"] for arm, numbers in measured.items()}, judgments)
    for arm in measured:
        routes[arm].update(accuracy[arm])
    absent = [{"arm": arm, "page": p["page"], "matched_share": p["matched_share"], "search_words": p["search_words"],
               "judgment": judgments.get(key)} for key, (arm, p) in possibly.items()]
    for numbers in measured.values():  # the words to search for are book text: only the local absent file has them
        for p in numbers["passages"]:
            p.pop("search_words", None)
    measures = {
        "schema": MEASURE_SCHEMA, "ticket": set_data.get("ticket"), "book": book_id, "role": row.get("role"),
        "scored": row.get("role") in SCORED_ROLES, "measured_at": now, "set_sha256": set_sha,
        "frozen_code_sha256": set_data.get("code_sha256"), "code_sha256": set_code_sha256(set_data),
        "reference_sha256": ref_sha, "transcription_sha256": trans_sha, "judgments_sha256": judgments_sha,
        "marks": {k: marks[k] for k in ("heading_similarity", "absent_window", "unanswered_pages_max")},
        "records": records, "listed": listed, "accuracy": {"excluded": accuracy["excluded"]}, "routes": routes,
    }
    return {"measures": measures, "absent": {"book": book_id, "passages": absent}, "judgments_sha256": judgments_sha}


# =========================================================================== the report (unit 5)
REPORT_SCHEMA = "eb420-report-v1"
F_NOTE = "The OCR route builds its headings from the printed contents, so F favours it by construction."
_ROUTE_FIGURES = ("E", "F", "F_found", "entries", "P", "N", "body_words", "debris_per_10k")


def _measure_changes(row: dict, measures: dict, set_data: dict, set_sha: str, seal: dict) -> list[dict]:
    """The fields of a book's measures that differ from the freeze."""
    book_id = row["id"]
    records = [r for r in (measures.get("records") or {}).values() if r]
    checks = [
        ("set_sha256", measures.get("set_sha256") == set_sha),
        ("code_sha256", measures.get("code_sha256") == set_data["code_sha256"]),
        ("reference_sha256", measures.get("reference_sha256") == row.get("reference_sha256")),
        ("transcription_sha256", measures.get("transcription_sha256") == row.get("transcription_sha256")),
        ("judgments_sha256", measures.get("judgments_sha256") == (seal["books"].get(book_id) or {}).get("sha256")),
        ("source_sha256", all(r.get("source_sha256") == row.get("sha256") for r in records)),
        ("frozen", all(r.get("frozen") is True for r in records)),
    ]
    return [{"book": book_id, "field": field} for field, same in checks if not same]


def _route_codes(routes: dict) -> dict:
    """Why a route has no E: its own code, passages the judge has not answered, or nothing left to score."""
    codes = {}
    for arm in ("ocr", "text"):
        route = routes.get(arm) or {}
        if route.get("code"):
            codes[arm] = str(route["code"])
        elif route.get("E") is None:
            codes[arm] = f"unjudged:{len(route['unjudged'])}" if route.get("unjudged") else "no_passage_scored"
    return codes


def _passage_rows(measures: dict) -> list[dict]:
    """E's parts page by page: each route's wrong words where its passage was placed."""
    excluded = set((measures.get("accuracy") or {}).get("excluded") or [])
    pages: dict[int, dict] = {}
    for arm in ("ocr", "text"):
        for p in (measures["routes"].get(arm) or {}).get("passages") or []:
            row = pages.setdefault(p["page"], {"page": p["page"], "words": p["words"], "ocr": None, "text": None,
                                               "excluded": p["page"] in excluded})
            row[arm] = p["errors"] if p.get("status") == "aligned" else None
    return [pages[page] for page in sorted(pages)]


def report_entry(row: dict, measures: dict | None, marks: dict, signal: dict | None) -> tuple[dict, bool]:
    """A book's line in the report, and whether it is still pending (not measured, a route not run, or passages not
    yet judged): under ``--interim`` a pending book may still give any verdict."""
    entry: dict[str, Any] = {
        "role": row["role"], "signals": {k: v for k, v in (signal or {}).items() if k not in ("id", "role")} or None,
        "verdict": "could_not_assess", "tags": [], "flags": [], "parts": None, "body_words_ratio": None,
        "routes": None, "passages": [], "layout": None, "later_attempts": None,
    }
    if measures is None:
        return {**entry, "codes": {"ocr": "not_measured", "text": "not_measured"}}, True
    routes = measures["routes"]
    codes = _route_codes(routes)
    entry.update({
        "codes": codes,
        "routes": {arm: {**{k: (routes[arm] or {}).get(k) for k in _ROUTE_FIGURES},
                         "claims_per_10k": ((routes[arm] or {}).get("text_check") or {}).get("claims_per_10k"),
                         "text_check_code": ((routes[arm] or {}).get("text_check") or {}).get("code"),
                         "unjudged": len((routes[arm] or {}).get("unjudged") or [])} for arm in ("ocr", "text")},
        "passages": _passage_rows(measures), "layout": (routes.get("ocr") or {}).get("layout"),
        "later_attempts": {arm: len(v) for arm, v in (measures.get("listed") or {}).items()},
    })
    pending = any(c == "not_run" or c.startswith("unjudged:") for c in codes.values())
    if not codes:
        entry.update({k: v for k, v in judge.book_verdict(routes["ocr"], routes["text"], marks).items()})
    return entry, pending


def _num(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.2f}"
    return str(value)


def render_report_markdown(report: dict) -> str:
    lines = [f"# EB-420 report {report['stamp']}{' (interim)' if report['interim'] else ''}", "",
             f"Class: **{report['class'] or 'not decided'}** (exit {report['exit_code']}). The classes, tested in this "
             f"order: {', '.join(report['classes'])}.", "",
             f"Set `{report['set_sha256'][:12]}`, judging code `{report['code_sha256'][:12]}`, census "
             f"`{report['census_sha256'][:12]}`.", "",
             "| Book | Role | Verdict | Tags | Flags | E ocr | E text | F ocr | F text | P ocr | P text | N ocr | "
             "N text | Words ocr/text | S0 | Codes |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for book_id, b in report["books"].items():
        r = b["routes"] or {"ocr": {}, "text": {}}
        lines.append("| " + " | ".join([
            book_id, b["role"], b["verdict"], ", ".join(b["tags"]) or "-", ", ".join(b["flags"]) or "-",
            _num(r["ocr"].get("E")), _num(r["text"].get("E")), _num(r["ocr"].get("F")), _num(r["text"].get("F")),
            _num(r["ocr"].get("P")), _num(r["text"].get("P")), _num(r["ocr"].get("N")), _num(r["text"].get("N")),
            _num(b["body_words_ratio"]), _num((b["signals"] or {}).get("s0")),
            ", ".join(f"{arm}: {code}" for arm, code in b["codes"].items()) or "-"]) + " |")
    rec = report["recommendation"]
    lines += ["", f"Problem books assessable: {rec['problems_assessable']}; controls assessable: "
              f"{rec['controls_assessable']}. Verdicts: "
              + ", ".join(f"{v} {n}" for v, n in rec["counts"].items() if n) + "."]
    if rec["remedies"]:
        lines.append(f"Structure tags: {rec['tags']}; remedies: {', '.join(rec['remedies'])}.")
    if report["interim"]:
        it = report["interim"]
        lines.append(f"Interim: {'decided' if it['decided'] else 'not decided'}; possible classes: "
                     f"{', '.join(it['possible'])}; not run or not judged: {', '.join(it['not_run']) or '-'}.")
    for scope, hours in (report["hours"] or {}).items():
        lines.append(f"Routing all invisible-layer scans, {scope}: {hours.get('books', 0)} books, "
                     f"{_num(hours.get('spark_hours_total'))} Spark hours.")
    lines += ["", F_NOTE, ""]
    return "\n".join(lines)


# =========================================================================== command line
class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # exit 3, not argparse's 2 (2 means "could not assess" here)
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        raise SystemExit(EXIT_CONFIG)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(description="EB-420: a scan's own text layer against whole-book OCR on the Spark.",
                epilog="exit codes:" + __doc__.split("Exit codes:", 1)[1],
                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work-dir", default=None,
                   help="local work folder (default %%LOCALAPPDATA%%\\EbookAutomation\\eb420)")
    p.add_argument("--set", default=str(DEFAULT_SET), help="the set file (default %(default)s)")
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)

    pr = sub.add_parser("prepare", help="draw the controls and list each book's passage pages")
    pr.add_argument("--books", default=None, help="books file (default <work-dir>\\books.json)")
    pr.add_argument("--seed", type=int, default=DRAW_SEED)

    d = sub.add_parser("draw", help="write the set file, or with --freeze seal the judging code")
    d.add_argument("--books", default=None, help="books file (default <work-dir>\\books.json)")
    d.add_argument("--seed", type=int, default=DRAW_SEED)
    d.add_argument("--freeze", action="store_true", help="record the judging code's digest in the set file")
    d.add_argument("--force", action="store_true", help="overwrite the set file, or freeze again (recorded)")

    d.add_argument("--census", default=None, help="with --freeze: the committed census record to seal")

    ce = sub.add_parser("census", help="S0 on the bench, archive and library; S1 to S3 on the scored books")
    ce.add_argument("--books", default=None, help="books file (default <work-dir>\\books.json)")
    ce.add_argument("--archive-dir", default=None, help="archive PDFs (default $ARCHIVE_DIR or archive/)")
    ce.add_argument("--library-root", required=True, help="the library to count (names are never written)")
    ce.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="where census-<stamp>.json/.md go")

    r = sub.add_parser("run", help="convert books by one route and record what happened")
    r.add_argument("--arm", required=True, choices=ARMS)
    r.add_argument("--book", required=True, action="append", help="a set-file id; repeat for more books")
    r.add_argument("--books", default=None, help="books file (default <work-dir>\\books.json)")
    r.add_argument("--quiet-attested-by", default=None, metavar="NAME",
                   help="who attests the Spark is otherwise quiet (Joe, in person; never given for him)")
    r.add_argument("--again", action="store_true",
                   help="after a first record that could not be assessed, run again (listed, never scored)")

    m = sub.add_parser("measure", help="each route's measures from its first record; the passages to search")
    m.add_argument("--book", action="append", default=None,
                   help="a set-file id; repeat for more (default every book with a record)")
    m.add_argument("--reseal", action="append", default=[], metavar="ID",
                   help="seal a book's changed judgments again (the digest it replaces is kept)")

    rp = sub.add_parser("report", help="the verdicts, the class and the tracked report")
    rp.add_argument("--interim", action="store_true",
                    help="is the class already decided whatever the books not yet run or judged give?")

    c = sub.add_parser("clean", help="delete one run's local outputs")
    c.add_argument("--run", required=True, metavar="STAMP")
    return p


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    sys.stdout.flush()


def _finish(command: str, code: int, **extra: Any) -> int:
    _emit({"event": f"{command}_finished", "exit_code": code, **extra})
    return code


def _refuse(command: str, code: str) -> int:
    logger.error("%s refused: %s", command, code)
    return _finish(command, EXIT_CONFIG, reason=code, outcome="refused")


def _main_tree_only(deps: Deps) -> None:
    if ".worktrees" in Path(deps.repo_root).resolve().parts:
        raise BenchError("worktree")


def _set_path(args, deps: Deps) -> Path:
    path = Path(args.set)
    return path if path.is_absolute() else Path(deps.repo_root) / path


def _cmd_prepare(args, deps: Deps, work_dir: Path) -> int:
    _main_tree_only(deps)
    books = load_books(Path(args.books) if args.books else work_dir / "books.json", deps.manifest)
    _, controls, chosen = _draw_inputs(books, deps, args.seed)
    passages: dict[str, dict] = {}
    missing: list[str] = []
    for book in chosen:
        try:
            passages[book["id"]] = draw_passages(load_reference(work_dir, book["id"]), book["id"], args.seed)
        except BenchError as exc:
            if not exc.code.startswith("missing_reference:"):
                raise
            missing.append(book["id"])
    return _finish("prepare", EXIT_OK, controls=controls["drawn"], controls_short=controls["short"],
                   pool={r["id"]: r["reason"] for r in controls["pool"]}, passages=passages,
                   missing_reference=missing)


def _cmd_draw(args, deps: Deps, work_dir: Path) -> int:
    _main_tree_only(deps)
    out = _set_path(args, deps)
    if args.freeze:
        data = freeze_set(out, deps.now(), force=args.force, census=Path(args.census) if args.census else None)
        return _finish("draw", EXIT_OK, frozen=True, code_sha256=data["code_sha256"],
                       set_sha256=load_set(out)[1])
    previous = out.read_bytes() if out.exists() else None
    if previous is not None and not args.force:
        raise BenchError("set_exists")
    books = load_books(Path(args.books) if args.books else work_dir / "books.json", deps.manifest)
    data = build_set(books, deps, work_dir, args.seed)
    if previous is not None:
        try:
            old = json.loads(previous.decode("utf-8"))
            data["redrawn"] = list(old.get("redrawn", [])) if isinstance(old, dict) else []
        except ValueError:
            data["redrawn"] = []
        data["redrawn"].append({"at": _iso(deps.now()), "previous_sha256": bytes_sha256(previous)})
    write_json(out, data)
    return _finish("draw", EXIT_OK, books=len(data["books"]), controls=data["controls"]["drawn"],
                   set_sha256=load_set(out)[1])


def _cmd_census(args, deps: Deps, work_dir: Path) -> int:
    _main_tree_only(deps)
    library = Path(args.library_root)
    if not library.is_dir():
        raise BenchError("library_root_missing")
    archive = Path(args.archive_dir) if args.archive_dir else Path(
        os.environ.get("ARCHIVE_DIR") or Path(deps.repo_root) / "archive")
    if not archive.is_dir():
        raise BenchError("archive_missing")
    books = load_books(Path(args.books) if args.books else work_dir / "books.json", deps.manifest)
    drawn: list[str] = []
    set_path = _set_path(args, deps)
    if set_path.is_file():
        drawn = load_set(set_path)[0].get("controls", {}).get("drawn", [])
    census = build_census(books=books, manifest=deps.manifest, archive_dir=archive, library_root=library,
                          deps=deps, drawn_controls=drawn)
    out_dir = Path(args.out_dir)
    out_dir = out_dir if out_dir.is_absolute() else Path(deps.repo_root) / out_dir
    stamp = deps.now().astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    record = out_dir / f"census-{stamp}.json"
    markdown = out_dir / f"census-{stamp}.md"
    write_json(record, census)
    markdown.write_text(render_census_markdown(census), encoding="utf-8")
    return _finish("census", EXIT_OK, record=str(record), markdown=str(markdown),
                   census_sha256=file_sha256(record), edges=census["edges"],
                   library_distinct=census["library"]["pdfs_distinct"])


def _cmd_run(args, deps: Deps, work_dir: Path) -> int:
    _main_tree_only(deps)
    set_data, set_sha = load_set(_set_path(args, deps))
    rows = {r.get("id"): r for r in set_data["books"]}
    books = {b["id"]: b for b in load_books(Path(args.books) if args.books else work_dir / "books.json",
                                            deps.manifest)}
    ids = list(dict.fromkeys(args.book))
    for book_id in ids:
        if book_id not in rows:
            raise BenchError(f"not_in_set:{book_id}")
        if rows[book_id].get("role") in SCORED_ROLES:
            if not set_data.get("code_sha256"):
                raise BenchError("not_frozen")
            if set_data["code_sha256"] != set_code_sha256(set_data):
                raise BenchError("code_changed")
        if book_id not in books:
            raise BenchError(f"not_in_books:{book_id}")
        source = Path(books[book_id]["path"])
        if not source.is_file():
            raise BenchError(f"book_missing:{book_id}")
        if file_sha256(source) != rows[book_id].get("sha256"):
            raise BenchError(f"sha_mismatch:{book_id}")
        if args.arm == "ocr":
            refusal = deps.check_input(str(source))
            if refusal:
                raise BenchError(f"{refusal}:{book_id}")
    attested = (args.quiet_attested_by or "").strip() or None
    if args.arm == "ocr" and not attested and not set_data.get("waiver"):
        raise BenchError("quiet_not_attested")
    if deps.call_log(bench_env(deps.base_env, work_dir)) is None:
        raise BenchError("call_log_disabled")
    if not deps.pwsh():
        raise BenchError("pwsh_missing")
    if not (Path(deps.repo_root) / "module" / "EbookAutomation.psd1").is_file():
        raise BenchError("module_missing")
    endpoints = deps.endpoints()
    stamp = deps.now().astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    _emit({"event": "run_started", "stamp": stamp, "arm": args.arm, "books": ids})
    results: dict[str, dict] = {}
    for book_id in ids:
        results[book_id] = run_route(
            book_id=book_id, row=rows[book_id], source=Path(books[book_id]["path"]), arm=args.arm, stamp=stamp,
            set_data=set_data, set_sha=set_sha, attested_by=attested, again=args.again, work_dir=work_dir,
            deps=deps, endpoints=endpoints)
    assessed = all(r.get("outcome") == "ok" for r in results.values())
    return _finish("run", EXIT_OK if assessed else EXIT_NOT_ASSESSED, stamp=stamp, arm=args.arm, books=results)


def _cmd_measure(args, deps: Deps, work_dir: Path) -> int:
    _main_tree_only(deps)
    set_path = _set_path(args, deps)
    set_data, set_sha = load_set(set_path)
    rows = {r.get("id"): r for r in set_data["books"]}
    if args.book:
        ids = list(dict.fromkeys(args.book))
        for book_id in ids:
            if book_id not in rows:
                raise BenchError(f"not_in_set:{book_id}")
    else:
        ids = [r["id"] for r in set_data["books"] if any(_records(work_dir, r["id"], arm) for arm in ARMS)]
    seal_path = set_path.parent / SEAL_FILE
    seal = _load_seal(seal_path, set_data.get("ticket"))
    reseal = set(args.reseal)
    now = _iso(deps.now())
    results: dict[str, dict] = {}
    for book_id in ids:  # every refusal before anything is written
        if rows[book_id].get("role") in SCORED_ROLES:
            if not set_data.get("code_sha256"):
                raise BenchError("not_frozen")
            if set_data["code_sha256"] != set_code_sha256(set_data):
                raise BenchError("code_changed")
        results[book_id] = measure_book(book_id=book_id, row=rows[book_id], set_data=set_data, set_sha=set_sha,
                                        work_dir=work_dir, seal=seal, reseal=reseal, now=now)
    sealed = False
    for book_id, result in results.items():
        sealed = _seal(seal, book_id, result["judgments_sha256"], now) or sealed
        write_json(work_dir / "measures" / f"{book_id}.json", result["measures"])
        write_json(work_dir / "absent" / f"{book_id}.json", result["absent"])
    if sealed:
        write_json(seal_path, seal)
    books: dict[str, dict] = {}
    for book_id, result in results.items():
        routes = result["measures"]["routes"]
        books[book_id] = {arm: {"E": routes[arm]["E"], "code": routes[arm]["code"]} for arm in ARMS}
        books[book_id]["unjudged"] = sum(len(routes[arm]["unjudged"]) for arm in ARMS)
    assessed = bool(books) and all(b[arm]["E"] is not None for b in books.values() for arm in ARMS)
    return _finish("measure", EXIT_OK if assessed else EXIT_NOT_ASSESSED, books=books,
                   **({} if books else {"reason": "no_records"}))


def _cmd_report(args, deps: Deps, work_dir: Path) -> int:
    _main_tree_only(deps)
    set_path = _set_path(args, deps)
    set_data, set_sha = load_set(set_path)
    if not set_data.get("code_sha256"):
        raise BenchError("not_frozen")
    if not set_data.get("census_sha256") or not set_data.get("census_file"):
        raise BenchError("census_not_sealed")
    out_dir = set_path.parent
    changes: list[dict] = []
    if set_data["code_sha256"] != set_code_sha256(set_data):
        changes.append({"book": None, "field": "code_sha256"})
    census_path = out_dir / set_data["census_file"]
    census: dict = {}
    if not census_path.is_file() or file_sha256(census_path) != set_data["census_sha256"]:
        changes.append({"book": None, "field": "census_sha256"})
    else:
        census = json.loads(census_path.read_text(encoding="utf-8"))
    seal = _load_seal(out_dir / SEAL_FILE)
    scored = [r for r in set_data["books"] if r.get("role") in SCORED_ROLES]
    measures: dict[str, dict] = {}
    for row in scored:
        path = work_dir / "measures" / f"{row['id']}.json"
        if path.is_file():
            measures[row["id"]], _ = _read_json(path, f"measures_unreadable:{row['id']}",
                                                f"measures_invalid:{row['id']}")
            changes += _measure_changes(row, measures[row["id"]], set_data, set_sha, seal)
    if changes:
        return _finish("report", EXIT_NOT_ASSESSED, reason=f"changed:{changes[0]['field']}",
                       outcome="could_not_assess", changes=changes, **{"class": None})
    signals = {r.get("id"): r for r in census.get("scored_signals") or []}
    books: dict[str, dict] = {}
    judged: list[dict] = []
    not_run: list[dict] = []
    for row in scored:
        entry, pending = report_entry(row, measures.get(row["id"]), set_data["marks"], signals.get(row["id"]))
        books[row["id"]] = entry
        if args.interim and pending:
            not_run.append(row)
        else:
            judged.append({"role": row["role"], "verdict": entry["verdict"], "tags": entry["tags"]})
    rec = judge.recommendation(judged)
    interim = None
    cls = rec["class"]
    if args.interim:
        interim = {**judge.interim(judged, [r["role"] for r in not_run]), "not_run": [r["id"] for r in not_run]}
        cls = interim["class"]
    code = EXIT_NOT_ASSESSED if cls in (None, "could_not_assess") else EXIT_OK if cls == "candidate" else EXIT_VERDICT
    stamp = deps.now().astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    report = {
        "schema": REPORT_SCHEMA, "ticket": "EB-420", "stamp": stamp, "created": _iso(deps.now()),
        "class": cls, "exit_code": code, "classes": list(judge.CLASSES), "recommendation": rec, "interim": interim,
        "set_sha256": set_sha, "code_sha256": set_data["code_sha256"], "census_sha256": set_data["census_sha256"],
        "marks": set_data["marks"], "books": books, "hours": census.get("hours"), "note": F_NOTE,
    }
    record, markdown = out_dir / f"report-{stamp}.json", out_dir / f"report-{stamp}.md"
    write_json(record, report)
    markdown.write_text(render_report_markdown(report), encoding="utf-8")
    extra = {"reason": "interim_undecided"} if args.interim and cls is None else {}
    return _finish("report", code, record=str(record), markdown=str(markdown),
                   books={book_id: b["verdict"] for book_id, b in books.items()},
                   interim=None if interim is None else interim["decided"], **{"class": cls}, **extra)


def _cmd_clean(args, work_dir: Path) -> int:
    if not RUN_NAME_RE.match(args.run):
        raise BenchError("bad_run_name")
    target = work_dir / "runs" / args.run
    removed = target.is_dir()
    if removed:
        shutil.rmtree(target)
    return _finish("clean", EXIT_OK, removed=removed)


def main(argv: list[str] | None = None, *, deps: Deps | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    deps = deps or default_deps()
    work_dir = Path(args.work_dir) if args.work_dir else default_work_dir()
    try:
        if args.command == "prepare":
            return _cmd_prepare(args, deps, work_dir)
        if args.command == "draw":
            return _cmd_draw(args, deps, work_dir)
        if args.command == "census":
            return _cmd_census(args, deps, work_dir)
        if args.command == "run":
            return _cmd_run(args, deps, work_dir)
        if args.command == "measure":
            return _cmd_measure(args, deps, work_dir)
        if args.command == "report":
            return _cmd_report(args, deps, work_dir)
        if args.command == "clean":
            return _cmd_clean(args, work_dir)
    except BenchError as exc:
        return _refuse(args.command, exc.code)
    except Exception as exc:  # noqa: BLE001 - one JSON line and exit 3, never a traceback as the answer
        logger.exception("unexpected error")
        return _finish(args.command, EXIT_CONFIG, reason=f"internal_error:{type(exc).__name__}", outcome="error")
    return _refuse(args.command, "unknown_command")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
