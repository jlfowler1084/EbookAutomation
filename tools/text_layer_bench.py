"""EB-420: a scan's own OCR text layer against whole-book OCR on the Spark, measured book by book.

    python tools/text_layer_bench.py prepare --books FILE      the drawn controls and each book's passage pages
    python tools/text_layer_bench.py draw --books FILE [--force]   write the set file (the first freeze)
    python tools/text_layer_bench.py census --library-root DIR    S0 to S3 and the hours a route-all rule would cost
    python tools/text_layer_bench.py draw --freeze [--census FILE] [--force]   seal the judging code's digest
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

Exit codes: 0 done, 1 a verdict that is not a routing candidate (``report``), 2 could not assess, 3 configuration,
argument or refusal. stdout is exactly one JSON line per command, ``{"event": "<command>_finished", ...}``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import random
import re
import shutil
import statistics
import sys
import time
from collections.abc import Callable, Iterable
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

logger = logging.getLogger("text_layer_bench")

SET_SCHEMA = "eb420-text-layer-set-v1"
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

ROLES = ("problem", "control", "smoke", "pool")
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
    "P, h1 and h2 headings that match no contents entry: clearly better when at most half the other's and at "
    "least 10 fewer.",
    "N, note references that link to a note which links back: clearly better when at least 1.5 times the other's "
    "and at least 50 more.",
    "Structure is clearly better for a route when it is clearly better on at least one of F, P and N and clearly "
    "worse on none.",
    "A route that failed (refused, timed out, not result=ok, a changed identity, a cache hit, no intermediate HTML) "
    "gives could_not_assess, never a value.",
    "Recommendation classes, the first that matches: could not assess; keep routing; candidate: route "
    "invisible-layer scans (S0); OCR helps bad layers only; fix structure first; split.",
]
TIME_LIMITS = {"ocr": {"base_s": 600, "per_page_s": 20}, "text": {"base_s": 600, "per_page_s": 2}}
NORMALISATION_RULES = [
    "case is ignored",
    "punctuation is ignored, curly quotes included",
    "ligatures are read as their letters",
    "a word broken at a line end by a hyphen is joined",
    "an old spelling is right only if it matches the print",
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


@dataclass
class Deps:
    """What a command needs from outside, so tests can stand in for it."""

    repo_root: Path
    check_input: Callable[[str], str | None]  # an intake-root refusal code for a path, or None
    now: Callable[[], datetime]
    manifest: Path | None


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


def bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def judging_code_sha256() -> str:
    return text_sha256("\0".join((TOOLS_DIR / name).read_text(encoding="utf-8") for name in JUDGING_CODE))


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


def _sample_pages(count: int, sample: int) -> list[int]:
    if count <= sample:
        return list(range(count))
    return sorted({round(i * (count - 1) / (sample - 1)) for i in range(sample)})


def hidden_share(path: Path, sample_pages: int = S0_SAMPLE_PAGES) -> dict:
    """S0: of the characters on up to ``sample_pages`` evenly spaced pages, the share drawn invisible.

    Invisible is PDF text render mode 3 or opacity 0, as a scan's OCR layer is drawn (EB-430's test without its
    font condition). A book with no characters gives ``None``, not 0. A page PyMuPDF cannot trace is counted
    unreadable and adds nothing. ``pages_with_text`` shows when a few pages decide it: a no-text scan whose
    downloader added a cover page of visible text gives 0.0 from that page alone (A5: 1 of 25).
    """
    import pymupdf

    hidden = chars = unreadable = with_text = 0
    with pymupdf.open(path) as doc:
        picks = _sample_pages(doc.page_count, sample_pages)
        for index in picks:
            try:
                spans = doc[index].get_texttrace()
            except Exception:  # noqa: BLE001 - counted, never read as visible
                unreadable += 1
                continue
            page_chars = 0
            for span in spans:
                count = len(span.get("chars", ()))
                page_chars += count
                chars += count
                if span.get("type") == 3 or span.get("opacity", 1) == 0:
                    hidden += count
            with_text += bool(page_chars)
    return {"s0": round(hidden / chars, 4) if chars else None, "chars": chars, "hidden": hidden,
            "pages_sampled": len(picks), "pages_with_text": with_text, "pages_unreadable": unreadable}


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
    if data.get("schema") != SET_SCHEMA or not isinstance(data.get("books"), list):
        raise BenchError("set_invalid")
    return data, bytes_sha256(raw)


def freeze_set(path: Path, now: datetime, *, force: bool = False, census: Path | None = None) -> dict:
    data, _ = load_set(path)
    if data.get("code_sha256"):
        if not force:
            raise BenchError("already_frozen")
        data.setdefault("freeze_history", []).append(
            {"code_sha256": data["code_sha256"], "frozen_at": data.get("frozen_at")})
    data["code_sha256"] = judging_code_sha256()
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
