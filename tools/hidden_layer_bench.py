"""EB-494: six scans no rule was made on, by both routes, and an answer for each kind of hidden text layer.

    python tools/hidden_layer_bench.py pool --library-root DIR [--library-root DIR] --used FILE   which books can be drawn
    python tools/hidden_layer_bench.py books [--trial ID=PATH] [--seed N] [--force]    the seeded order of each kind
    python tools/hidden_layer_bench.py prepare                 the six books, their passage pages, what is still missing
    python tools/hidden_layer_bench.py draw [--force]          write the set file (committed before any run)
    python tools/hidden_layer_bench.py freeze [--force]        seal the digest of the judging files
    python tools/hidden_layer_bench.py run|measure|clean ...   as text_layer_bench.py, with this set and work folder
    python tools/hidden_layer_bench.py headings --book ID      the blind sheet of headings to compare with the page
    python tools/hidden_layer_bench.py headings --book ID --score   count its answers for each route
    python tools/hidden_layer_bench.py report                  each book's verdict, each kind's answer

EB-420 (``text_layer_bench.py``) could not say whether scans with a hidden text layer should go to whole-book OCR by
default. This asks again with books no rule was tuned on, three for each kind of layer: set in one font, or in
several. Converting, measuring and the margins are EB-420's; false headings and the answers are in
``hidden_layer_judge.py``. Plan: ``docs/plans/2026-12-23-001-feat-eb494-hidden-layer-routing-new-draw-plan.md``.

Files:
- Local, in ``%LOCALAPPDATA%\\EbookAutomation\\eb494\\`` (they hold titles or book text): ``pool.json``, ``books.json``
  (ids F1, F2, ... for one font and S1, S2, ... for several, in the seeded order), ``passed-over.json``
  (``{"S2": "no_contents"}``: that book gives way to the next of its kind; the codes are in ``PASSED_OVER``), and
  EB-420's ``reference/``, ``transcriptions/``, ``runs/``, ``measures/``, ``absent/`` and ``judgments/``.
- ``headings/<id>/`` holds the sheet, the page images and ``answers.json`` (``{"1": "heading", ...}``: ``heading`` a
  heading printed there, ``running_head`` a page header or footer, ``title_matter`` title page or half-title,
  ``other`` something else printed there, ``not_on_page``). The route of each line is in ``heading-keys/``, which the
  judge does not open. ``heading-scores/`` has the counts.
- Tracked, in ``data/batch_reports/eb494-hidden-layer/``: ``set.json``, ``judgments-seal.json`` and
  ``report-<stamp>.json`` and ``.md``: ids, counts, page numbers, digests and codes only.

Exit codes: 0 done (``report``: some kind should be routed to OCR), 1 no kind should and at least one should be left as
it is, 2 could not assess or still open, 3 configuration, argument or refusal. stdout is one JSON line a command.
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import timezone
from pathlib import Path
from typing import Any

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import batch_limits  # noqa: E402
import hidden_layer_judge as hlj  # noqa: E402 - judging code, sealed by the freeze
import text_layer_bench as tlb  # noqa: E402
from text_layer_bench import BenchError, Deps  # noqa: E402

logger = logging.getLogger("hidden_layer_bench")

TICKET = "EB-494"
DEFAULT_OUT_DIR = Path("data") / "batch_reports" / "eb494-hidden-layer"
DEFAULT_SET = DEFAULT_OUT_DIR / "set.json"
REPORT_SCHEMA = "eb494-report-v1"
JUDGING_CODE = ("hidden_layer_judge.py", "text_layer_judge.py")
SECOND_RUN_AFTER = ("timeout", "identity_unreadable")
TIME_LIMITS = {**tlb.TIME_LIMITS, "ocr": {"base_s": 600, "per_page_s": 45}}

ORDER_SEED = 494001  # which books; the passages keep EB-420's seed, so its trial book keeps its copied passages
MIN_PAGES, MAX_PAGES = 150, 350
LATIN_MIN = 0.90
SAMPLE_PAGES = 25
SHEET_DPI = 80
PASSED_OVER = ("second_scan", "no_contents", "not_latin", "no_running_text", "unreadable_print")
_ID_LETTER = {"one_font": "F", "several_fonts": "S"}
_PASSED_ON = ("run", "measure", "clean")  # text_layer_bench.py's own commands
_ROUTES = ("ocr", "text")

TEXT_OF_MARKS = [
    *(t for t in tlb.TEXT_OF_MARKS if t.startswith(("E,", "F,", "N,", "Structure", "A route that failed"))),
    "P, false headings: the h1 to h3 beyond the one that opens each contents entry, times the share of a blind sample "
    "(12 a route, compared with the page) that is no printed heading there. Clearly better when at most half the "
    "other's and at least 10 fewer.",
    "OCR is ahead in a book when its verdict is ocr_better or ocr_structure_only; the text layer is ahead when it is "
    "text_better, text_structure_only or mixed.",
    "A kind of layer is routed to OCR when OCR is ahead in all three of its books; it is left as it is when the text "
    "layer is ahead in one or nothing is clearly better in two; else it stays open, and the routing stays as it is.",
    "After a timeout, or when the Spark could not be reached after the run, one more run counts.",
]
ODDS = ("Three books of a kind are few: if OCR were not ahead in one such book in three, all three would still show it "
        "ahead three times in ten.")


# =========================================================================== the pool and the order
def latin_share(text: str) -> float | None:
    """The share of a text's letters that are plain Latin, or None for a text without letters."""
    letters = [c for c in text if c.isalpha()]
    return sum(c.isascii() for c in letters) / len(letters) if letters else None


def layer_kind(path: str) -> str:
    """Whether a hidden layer is set in one font and fitted to its letters (EB-434's test) or in several."""
    from pdfminer.layout import LAParams

    import extract_tts_text

    fitted = extract_tts_text._fitted_layer_type(str(path), LAParams(word_margin=0.05))
    return "one_font" if fitted is not None else "several_fonts"


def pool_facts(path: str) -> dict:
    """What decides whether a PDF can be drawn. The slow parts only for a book of the right length."""
    import hidden_text
    import pymupdf

    row: dict[str, Any] = {"path": str(path), "pages": None, "sha256": None, "s0": None, "latin": None, "kind": None}
    try:
        pymupdf.TOOLS.mupdf_display_errors(False)
        with pymupdf.open(path) as doc:
            if doc.needs_pass or not doc.page_count:
                return row
            pages = doc.page_count
            if MIN_PAGES <= pages <= MAX_PAGES:
                row["s0"] = hidden_text.hidden_share(doc, SAMPLE_PAGES)["s0"]
                row["latin"] = latin_share(" ".join(doc[i].get_text()
                                                    for i in hidden_text.pick_pages(pages, SAMPLE_PAGES)))
        if row["s0"] is not None:
            row["sha256"] = tlb.file_sha256(Path(path))
        if (row["s0"] or 0) >= tlb.S0_THRESHOLD:
            row["kind"] = layer_kind(path)
        row["pages"] = pages
    except Exception:  # noqa: BLE001 - listed as unreadable: the pool goes on
        row["pages"] = None
    return row


def pool_reason(row: dict, *, used: bool, seen: bool) -> str:
    """Why a PDF cannot be drawn, or ``eligible``."""
    if row["pages"] is None:
        return "unreadable"
    if row["pages"] < MIN_PAGES:
        return "too_short"
    if row["pages"] > MAX_PAGES:
        return "too_long"
    if used:
        return "used"
    if seen:
        return "duplicate"
    if row["s0"] is None:
        return "no_text"
    if row["s0"] < tlb.S0_THRESHOLD:
        return "not_invisible"
    if row["latin"] is None or row["latin"] < LATIN_MIN:
        return "not_latin"
    return "eligible"


def build_pool(paths: list[str], used_sha: set[str], deps: Deps, workers: int) -> list[dict]:
    if workers:
        with batch_limits.below_normal_priority(), ProcessPoolExecutor(workers) as pool:
            rows = list(pool.map(pool_facts, paths, chunksize=2))
    else:
        rows = [pool_facts(p) for p in paths]
    seen: set[str] = set()
    for row in rows:
        sha = row["sha256"]
        row["reason"] = pool_reason(row, used=sha in used_sha, seen=sha in seen)
        if row["reason"] == "eligible":
            row["reason"] = deps.check_input(row["path"]) or "eligible"
        if sha:
            seen.add(sha)
    return rows


def ordered_books(rows: list[dict], seed: int) -> list[dict]:
    """The eligible books, each kind in its own seeded order, under ids that name no book."""
    out = []
    for kind in hlj.KINDS:
        found = sorted((r for r in rows if r["reason"] == "eligible" and r["kind"] == kind), key=lambda r: r["sha256"])
        random.Random(f"{seed}:order:{kind}").shuffle(found)
        out += [{"id": f"{_ID_LETTER[kind]}{n}", "role": kind, "path": r["path"], "sha256": r["sha256"]}
                for n, r in enumerate(found, 1)]
    return out


def _passed_over(work_dir: Path, ids: set[str]) -> dict[str, str]:
    path = Path(work_dir) / "passed-over.json"
    if not path.exists():
        return {}
    data, _ = tlb._read_json(path, "passed_over_unreadable", "passed_over_invalid")
    for book_id, code in data.items():
        if book_id not in ids or code not in PASSED_OVER:
            raise BenchError(f"passed_over_invalid:{book_id}")
    return data


def chosen_books(work_dir: Path) -> tuple[list[dict], list[str], list[dict]]:
    """The first three books of each kind that are not passed over, the kinds with fewer, and the trial books."""
    rows = tlb.load_books(Path(work_dir) / "books.json", None)
    passed = _passed_over(work_dir, {r["id"] for r in rows if r["role"] in hlj.KINDS})
    chosen, short = [], []
    for kind in hlj.KINDS:
        of_kind = [r for r in rows if r["role"] == kind and r["id"] not in passed][:hlj.BOOKS_PER_KIND]
        chosen += of_kind
        if len(of_kind) < hlj.BOOKS_PER_KIND:
            short.append(kind)
    return chosen, short, [r for r in rows if r["role"] == "smoke"]


# =========================================================================== the set
def build_set(work_dir: Path, deps: Deps) -> dict:
    chosen, short, trial = chosen_books(work_dir)
    if short:
        raise BenchError(f"too_few_books:{short[0]}")
    data = tlb.build_set([*chosen, *trial], deps, work_dir, tlb.DRAW_SEED)
    for row in data["books"]:
        if row["role"] in hlj.KINDS and not row["contents_entries"]:
            raise BenchError(f"no_contents:{row['id']}")
    pool, _ = tlb._read_json(Path(work_dir) / "pool.json", "no_pool", "pool_invalid")
    books, _ = tlb._read_json(Path(work_dir) / "books.json", "books_unreadable", "books_invalid")
    ids = {r["sha256"]: r["id"] for r in books["books"]}
    eligible = [r for r in pool["rows"] if r["reason"] == "eligible"]
    del data["controls"]
    data.update({
        "schema": tlb.SECOND_SET_SCHEMA, "ticket": TICKET, "order_seed": books.get("seed"),
        "judging_code": list(JUDGING_CODE), "second_run_after": list(SECOND_RUN_AFTER),
        "text_of_marks": TEXT_OF_MARKS, "time_limits": TIME_LIMITS,
        "headings": {"per_route": hlj.PER_ROUTE, "answers": list(hlj.HEADING_ANSWERS), "dpi": SHEET_DPI},
        "pool": {
            "pages": [MIN_PAGES, MAX_PAGES], "latin_min": LATIN_MIN,
            "reasons": dict(sorted(Counter(r["reason"] for r in pool["rows"]).items())),
            "eligible": {k: sum(r["kind"] == k for r in eligible) for k in hlj.KINDS},
            "order": sorted(({"id": ids[r["sha256"]], "kind": r["kind"], "pages": r["pages"], "sha256": r["sha256"]}
                             for r in eligible if r["sha256"] in ids), key=lambda r: (r["kind"], int(r["id"][1:]))),
            "passed_over": _passed_over(work_dir, {r["id"] for r in books["books"]}),
        },
    })
    return data


# =========================================================================== the blind heading check
def _score_path(work_dir: Path, book_id: str) -> Path:
    return Path(work_dir) / "heading-scores" / f"{book_id}.json"


def draw_headings(book_id: str, set_data: dict, work_dir: Path) -> dict[str, int]:
    """Write the sheet, the page images and the key for one book. Returns the headings drawn from each route."""
    import pymupdf

    folder = Path(work_dir) / "headings" / book_id
    if (folder / "answers.json").exists() or _score_path(work_dir, book_id).exists():
        raise BenchError(f"already_judged:{book_id}")  # a second draw would let its result choose the sample
    measures, _ = tlb._read_json(Path(work_dir) / "measures" / f"{book_id}.json", f"not_measured:{book_id}",
                                 f"measures_invalid:{book_id}")
    entries = tlb.load_reference(work_dir, book_id)["contents_entries"]
    items, totals, digests = [], {}, {}
    for arm in _ROUTES:
        view = measures["records"].get(arm) or {}
        found = [(d, r) for d, r in tlb._records(work_dir, book_id, arm)
                 if (r.get("stamp"), r.get("attempt")) == (view.get("stamp"), view.get("attempt"))]
        code, html = tlb._route_html(*found[0]) if found else ("not_run", None)
        if code:
            raise BenchError(f"no_route_html:{book_id}:{arm}")
        extra = hlj.extra_headings(html, entries, set_data["marks"]["heading_similarity"])
        if len(extra) != measures["routes"][arm]["P"]:
            raise BenchError(f"headings_differ:{book_id}:{arm}")
        totals[arm], digests[arm] = len(extra), view["html_sha256"]
        items += [{**h, "route": arm} for h in hlj.sample(extra, book_id, arm)]
    items.sort(key=lambda h: hlj.digest("eb494-mix", book_id, h["route"], h["index"]))
    source = next(b for b in tlb.load_books(Path(work_dir) / "books.json", None) if b["id"] == book_id)
    sheet, wanted = [], set()
    with pymupdf.open(source["path"]) as pdf:
        for n, h in enumerate(items, 1):
            middle = h["page"] or 2  # a heading before the first page mark: the book's first three pages
            pages = [p for p in (middle - 1, middle, middle + 1) if 1 <= p <= pdf.page_count]
            wanted.update(pages)
            sheet.append({"n": n, "page": h["page"], "images": [f"p{p:04d}.png" for p in pages], "line": h["text"]})
        folder.mkdir(parents=True, exist_ok=True)
        for page in sorted(wanted):
            pdf[page - 1].get_pixmap(dpi=SHEET_DPI).save(folder / f"p{page:04d}.png")
    tlb.write_json(Path(work_dir) / "heading-keys" / f"{book_id}.json", {
        "totals": totals, "html_sha256": digests,
        "items": [{"n": n, "route": h["route"], "index": h["index"]} for n, h in enumerate(items, 1)]})
    (folder / "sheet.json").write_text(json.dumps(sheet, ensure_ascii=False, indent=1), encoding="utf-8")
    return dict(Counter(h["route"] for h in items))


def score_headings(book_id: str, work_dir: Path) -> dict:
    """The counts of one judged sheet, and P for each route. The first answers are the ones that count."""
    key, _ = tlb._read_json(Path(work_dir) / "heading-keys" / f"{book_id}.json", f"no_sheet:{book_id}",
                            f"sheet_invalid:{book_id}")
    answers, raw = tlb._read_json(Path(work_dir) / "headings" / book_id / "answers.json", f"no_answers:{book_id}",
                                  f"answers_invalid:{book_id}")
    if set(answers) != {str(i["n"]) for i in key["items"]} or not set(answers.values()) <= set(hlj.HEADING_ANSWERS):
        raise BenchError(f"answers_incomplete:{book_id}")
    sha = tlb.bytes_sha256(raw)
    path = _score_path(work_dir, book_id)
    if path.exists() and json.loads(path.read_text(encoding="utf-8")).get("answers_sha256") != sha:
        raise BenchError(f"answers_changed:{book_id}")
    routes = {}
    for arm, total in key["totals"].items():
        given = [answers[str(i["n"])] for i in key["items"] if i["route"] == arm]
        routes[arm] = {"extra_headings": total, "judged": len(given), "P": hlj.false_headings(total, given),
                       **{a: given.count(a) for a in hlj.HEADING_ANSWERS}}
    score = {"book": book_id, "answers_sha256": sha, "html_sha256": key["html_sha256"], "routes": routes}
    tlb.write_json(path, score)
    return score


# =========================================================================== the report
def _judged_records(work_dir: Path, book_id: str, measures: dict) -> dict[str, dict]:
    out = {}
    for arm in _ROUTES:
        view = (measures.get("records") or {}).get(arm)
        for _, record in tlb._records(work_dir, book_id, arm) if view else []:
            if (record.get("stamp"), record.get("attempt")) == (view["stamp"], view["attempt"]):
                out[arm] = record
    return out


def book_entry(row: dict, measures: dict | None, score: dict | None, records: dict, marks: dict) -> dict:
    """A book's line in the report. ``side`` is ``pending`` until both routes ran and every answer is there."""
    entry, pending = tlb.report_entry(row, measures, marks, None)
    entry = {"kind": row["role"], "pages": row["pages"], **{k: v for k, v in entry.items()
                                                            if k not in ("role", "signals")}}
    entry.update(verdict="could_not_assess", tags=[], flags=[], parts=None, body_words_ratio=None, headings=None)
    if measures is not None:
        routes, false = measures["routes"], {}
        for arm in _ROUTES:
            extra = routes[arm].get("P")
            judged = ((score or {}).get("routes") or {}).get(arm)
            false[arm] = 0.0 if extra == 0 else judged["P"] if judged else None
            seconds = (records.get(arm) or {}).get("elapsed_s")
            entry["routes"][arm].update(P_extra=extra, P=false[arm], elapsed_s=seconds)
        entry["headings"] = score and {"answers_sha256": score["answers_sha256"], "routes": score["routes"]}
        if not entry["codes"]:
            entry["codes"] = {arm: "headings_unjudged" for arm in _ROUTES if false[arm] is None}
            pending = bool(entry["codes"])
            if not pending:
                entry.update(hlj.book_verdict(routes["ocr"], routes["text"], false, marks))
    entry["side"] = "pending" if pending else hlj.side(entry["verdict"])
    return entry


def kind_entry(books: dict[str, dict]) -> dict:
    """A kind's answer, and the answers it can still get while some of its books are pending."""
    sides = {book_id: b["side"] for book_id, b in books.items()}
    done = [s for s in sides.values() if s != "pending"]
    possible = hlj.possible_answers(done, len(sides) - len(done))
    return {"answer": possible[0] if len(possible) == 1 else "open", "decided": len(possible) == 1,
            "possible": possible, "books": sides}


def render_report(report: dict) -> str:
    num = tlb._num
    lines = [f"# EB-494 report {report['stamp']}", "", "| Kind of hidden layer | Answer | Decided | Books |",
             "|---|---|---|---|"]
    lines += [f"| {k} | {v['answer']} | {'yes' if v['decided'] else 'no: ' + ' or '.join(v['possible'])} | "
              f"{', '.join(f'{b} {s}' for b, s in v['books'].items())} |" for k, v in report["kinds"].items()]
    lines += ["", *(f"- {k}: **{v['answer']}**" for k, v in report["kinds"].items()), "", ODDS, "",
              "| Book | Kind | Pages | Verdict | Tags | E ocr/text | F ocr/text | P ocr/text | Extra headings ocr/text | "
              "N ocr/text | Words ocr/text | OCR s a page | Codes |", "|" + "---|" * 13]
    for book_id, b in report["books"].items():
        r = b["routes"] or {"ocr": {}, "text": {}}
        pair = {k: f"{num(r['ocr'].get(k))} / {num(r['text'].get(k))}" for k in ("E", "F", "P", "P_extra", "N")}
        seconds = r["ocr"].get("elapsed_s")
        lines.append("| " + " | ".join([
            book_id, b["kind"], str(b["pages"]), b["verdict"], ", ".join(b["tags"]) or "-", *pair.values(),
            num(b["body_words_ratio"]), num(seconds / b["pages"] if seconds else None),
            ", ".join(f"{arm}: {code}" for arm, code in b["codes"].items()) or "-"]) + " |")
    lines += ["", f"Set `{report['set_sha256'][:12]}`, judging files `{report['code_sha256'][:12]}`, converter "
              f"`{report['pipeline_hash'] or '-'}`.", "", tlb.F_NOTE, ""]
    return "\n".join(lines)


# =========================================================================== command line
def build_parser() -> argparse.ArgumentParser:
    p = tlb._Parser(description="EB-494: should scans with a hidden text layer go to whole-book OCR by default?",
                    epilog="exit codes:" + __doc__.split("Exit codes:", 1)[1],
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--work-dir", default=None,
                   help="local work folder (default %%LOCALAPPDATA%%\\EbookAutomation\\eb494)")
    p.add_argument("--set", default=str(DEFAULT_SET), help="the set file (default %(default)s)")
    sub = p.add_subparsers(dest="command", required=True, parser_class=tlb._Parser)
    po = sub.add_parser("pool", help="which PDFs of a library could be drawn, and why the others cannot (local)")
    po.add_argument("--library-root", required=True, action="append")
    po.add_argument("--used", required=True, help="a JSON list of the paths of books already used for tuning")
    po.add_argument("--workers", type=int, default=None, help="processes (0: none; default 1 to 8, by free RAM)")
    b = sub.add_parser("books", help="the seeded order of the eligible books of each kind (local)")
    b.add_argument("--seed", type=int, default=ORDER_SEED)
    b.add_argument("--trial", action="append", default=[], metavar="ID=PATH", help="a book for the trial, never scored")
    b.add_argument("--force", action="store_true", help="draw the order again")
    sub.add_parser("prepare", help="the chosen books, their passage pages, and what is missing")
    d = sub.add_parser("draw", help="write the set file")
    d.add_argument("--force", action="store_true", help="write it again before the freeze (recorded)")
    f = sub.add_parser("freeze", help="seal the digest of the judging files in the set file")
    f.add_argument("--force", action="store_true", help="freeze again (recorded)")
    h = sub.add_parser("headings", help="the blind check of headings for one measured book")
    h.add_argument("--book", required=True)
    h.add_argument("--score", action="store_true", help="count the answers")
    sub.add_parser("report", help="the verdicts and the answers, report-<stamp>.json and .md")
    for name in _PASSED_ON:
        sub.add_parser(name, add_help=False, help=f"text_layer_bench.py {name}, with this set and work folder")
    return p


def _cmd_pool(args, deps: Deps, work_dir: Path) -> int:
    roots = [Path(r) for r in args.library_root]
    if not all(r.is_dir() for r in roots):
        raise BenchError("library_root_missing")
    try:
        listed = json.loads(Path(args.used).read_text(encoding="utf-8"))
        used = [Path(p) for p in listed]
    except (OSError, ValueError, TypeError):
        raise BenchError("used_unreadable") from None
    lost = sum(not p.is_file() for p in used)
    if lost:  # a used book that cannot be read could be drawn
        raise BenchError(f"used_missing:{lost}")
    paths = sorted({str(p) for r in roots for p in r.rglob("*.pdf")})
    workers = batch_limits.worker_limit() if args.workers is None else args.workers
    rows = build_pool(paths, {tlb.file_sha256(p) for p in used}, deps, workers)
    tlb.write_json(work_dir / "pool.json", {"created": tlb._iso(deps.now()), "rows": rows})
    return tlb._finish("pool", tlb.EXIT_OK, files=len(rows),
                       reasons=dict(sorted(Counter(r["reason"] for r in rows).items())),
                       eligible={k: sum(r["reason"] == "eligible" and r["kind"] == k for r in rows) for k in hlj.KINDS})


def _cmd_books(args, deps: Deps, work_dir: Path) -> int:
    out = work_dir / "books.json"
    if out.exists() and not args.force:
        raise BenchError("books_exist")
    pool, _ = tlb._read_json(work_dir / "pool.json", "no_pool", "pool_invalid")
    rows = ordered_books(pool["rows"], args.seed)
    for given in args.trial:
        book_id, _, path = given.partition("=")
        if not path or not Path(path).is_file():
            raise BenchError(f"trial_missing:{book_id}")
        rows.append({"id": book_id, "role": "smoke", "path": path, "sha256": tlb.file_sha256(Path(path))})
    tlb.write_json(out, {"seed": args.seed, "books": rows})
    return tlb._finish("books", tlb.EXIT_OK, order=[r["id"] for r in rows])


def _cmd_prepare(args, deps: Deps, work_dir: Path) -> int:
    chosen, short, trial = chosen_books(work_dir)
    passages, missing, uncopied = {}, [], []
    for book in [*chosen, *trial]:
        try:
            passages[book["id"]] = tlb.draw_passages(tlb.load_reference(work_dir, book["id"]), book["id"],
                                                     tlb.DRAW_SEED)
        except BenchError as exc:
            if not exc.code.startswith("missing_reference:"):
                raise
            missing.append(book["id"])
            continue
        if not (work_dir / "transcriptions" / f"{book['id']}.json").is_file():
            uncopied.append(book["id"])
    return tlb._finish("prepare", tlb.EXIT_NOT_ASSESSED if short else tlb.EXIT_OK, chosen=[b["id"] for b in chosen],
                       short=short, trial=[b["id"] for b in trial], passages=passages, missing_reference=missing,
                       missing_transcription=uncopied)


def _cmd_draw(args, deps: Deps, work_dir: Path, set_path: Path) -> int:
    redrawn = []
    if set_path.exists():
        if not args.force:
            raise BenchError("set_exists")
        old, old_sha = tlb.load_set(set_path)
        if old.get("code_sha256"):
            raise BenchError("already_frozen")
        redrawn = [*old.get("redrawn", []), {"at": tlb._iso(deps.now()), "previous_sha256": old_sha}]
    data = {**build_set(work_dir, deps), "redrawn": redrawn}
    tlb.write_json(set_path, data)
    return tlb._finish("draw", tlb.EXIT_OK, books=[b["id"] for b in data["books"]],
                       set_sha256=tlb.load_set(set_path)[1])


def _cmd_headings(args, deps: Deps, work_dir: Path, set_path: Path) -> int:
    set_data, _ = tlb.load_set(set_path)
    if args.book not in {r["id"] for r in set_data["books"]}:
        raise BenchError(f"not_in_set:{args.book}")
    if args.score:
        return tlb._finish("headings", tlb.EXIT_OK, book=args.book,
                           routes=score_headings(args.book, work_dir)["routes"])
    return tlb._finish("headings", tlb.EXIT_OK, book=args.book, drawn=draw_headings(args.book, set_data, work_dir))


def _cmd_report(args, deps: Deps, work_dir: Path, set_path: Path) -> int:
    set_data, set_sha = tlb.load_set(set_path)
    if not set_data.get("code_sha256"):
        raise BenchError("not_frozen")
    changes: list[dict] = []
    if set_data["code_sha256"] != tlb.set_code_sha256(set_data):
        changes.append({"book": None, "field": "code_sha256"})
    seal = tlb._load_seal(set_path.parent / tlb.SEAL_FILE, TICKET)
    books, hashes = {}, set()
    for row in (r for r in set_data["books"] if r["role"] in hlj.KINDS):
        book_id, measures, score, records = row["id"], None, None, {}
        path = work_dir / "measures" / f"{book_id}.json"
        if path.is_file():
            measures, _ = tlb._read_json(path, f"measures_unreadable:{book_id}", f"measures_invalid:{book_id}")
            changes += tlb._measure_changes(row, measures, set_data, set_sha, seal)
            records = _judged_records(work_dir, book_id, measures)
            hashes |= {r.get("pipeline_hash") for r in records.values()}
            if _score_path(work_dir, book_id).is_file():
                score, _ = tlb._read_json(_score_path(work_dir, book_id), "", f"score_invalid:{book_id}")
                if any(sha != (measures["records"].get(arm) or {}).get("html_sha256")
                       for arm, sha in score["html_sha256"].items()):
                    changes.append({"book": book_id, "field": "headings"})
        books[book_id] = book_entry(row, measures, score, records, set_data["marks"])
    if len(hashes) > 1:  # the routes were converted by different code
        changes.append({"book": None, "field": "pipeline_hash"})
    if changes:
        return tlb._finish("report", tlb.EXIT_NOT_ASSESSED, reason=f"changed:{changes[0]['field']}",
                           outcome="could_not_assess", changes=changes)
    kinds = {k: kind_entry({i: b for i, b in books.items() if b["kind"] == k}) for k in hlj.KINDS}
    answers = {k: v["answer"] for k, v in kinds.items()}
    code = (tlb.EXIT_OK if "route" in answers.values() else tlb.EXIT_VERDICT if "leave" in answers.values()
            else tlb.EXIT_NOT_ASSESSED)
    stamp = deps.now().astimezone(timezone.utc).strftime("%Y%m%d-%H%M%S")
    report = {"schema": REPORT_SCHEMA, "ticket": TICKET, "stamp": stamp, "created": tlb._iso(deps.now()),
              "exit_code": code, "kinds": kinds, "books": books, "set_sha256": set_sha,
              "code_sha256": set_data["code_sha256"], "pipeline_hash": next(iter(hashes), None),
              "marks": set_data["marks"], "notes": [ODDS, tlb.F_NOTE]}
    record, markdown = (set_path.parent / f"report-{stamp}{ext}" for ext in (".json", ".md"))
    tlb.write_json(record, report)
    markdown.write_text(render_report(report), encoding="utf-8")
    return tlb._finish("report", code, record=str(record), markdown=str(markdown), answers=answers,
                       verdicts={i: b["verdict"] for i, b in books.items()},
                       pending=[i for i, b in books.items() if b["side"] == "pending"])


def main(argv: list[str] | None = None, *, deps: Deps | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    parser = build_parser()
    args, rest = parser.parse_known_args(sys.argv[1:] if argv is None else argv)
    deps = deps or tlb.default_deps()
    work_dir = Path(args.work_dir) if args.work_dir else tlb.default_work_dir().with_name("eb494")
    if args.command in _PASSED_ON:
        return tlb.main(["--work-dir", str(work_dir), "--set", args.set, args.command, *rest], deps=deps)
    if rest:
        parser.error(f"unrecognized arguments: {' '.join(rest)}")
    try:
        tlb._main_tree_only(deps)
        set_path = tlb._set_path(args, deps)
        if args.command == "pool":
            return _cmd_pool(args, deps, work_dir)
        if args.command == "books":
            return _cmd_books(args, deps, work_dir)
        if args.command == "prepare":
            return _cmd_prepare(args, deps, work_dir)
        if args.command == "draw":
            return _cmd_draw(args, deps, work_dir, set_path)
        if args.command == "freeze":
            data = tlb.freeze_set(set_path, deps.now(), force=args.force)
            return tlb._finish("freeze", tlb.EXIT_OK, code_sha256=data["code_sha256"],
                               set_sha256=tlb.load_set(set_path)[1])
        if args.command == "headings":
            return _cmd_headings(args, deps, work_dir, set_path)
        return _cmd_report(args, deps, work_dir, set_path)
    except BenchError as exc:
        return tlb._refuse(args.command, exc.code)
    except Exception as exc:  # noqa: BLE001 - one JSON line and exit 3, never a traceback as the answer
        logger.exception("unexpected error")
        return tlb._finish(args.command, tlb.EXIT_CONFIG, reason=f"internal_error:{type(exc).__name__}",
                           outcome="error")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
