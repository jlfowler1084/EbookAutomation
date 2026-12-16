"""EB-411: do the two quality checks find planted damage, and do they leave clean pages alone?

* the **text check** (``text_qa``) on the Blackwell, and
* the **layout check** (``layout_qa``) on the Spark, beside the R9700 page grader in use today
  (``visual_qa``'s detection pass).

Pages come from ``qa_bench_pages``: passages from EPUBs, rendered clean, plus twins that differ only in one
planted defect of known type. Two sets use different books: ``dev`` for trying prompts, and ``test``, which is
frozen and committed before any scored run. The pass marks are part of the frozen file.

Subcommands (each prints one JSON line on stdout; logging goes to stderr):

* ``draw``    choose passages and defects, render them, and write ``qa-set-<set>.json``: digests, defect types and
              pass marks, never book text. The page images and texts stay in the local work folder.
* ``run``     one run of one arm over a set. The served identity is read before the run and after every page.
* ``report``  apply the frozen pass marks to the test runs and write ``qa-<stamp>.md`` and ``.json`` (counts only).
* ``clean``   delete the page images, page texts and run records from the work folder.

Rules the scoring keeps:

* A failed, truncated or malformed answer is a failure. It is never "no defects found" (EB-410).
* Text check: a planted defect is found when a claim's quote, verified on the page, overlaps the damage.
* Layout check: a planted defect is found when the page gets a claim of the one kind that names it (two kinds for
  ``font_jump``). Page grader: a claim of at least moderate severity in any category that could fit. For both, the
  clean twin must get no such claim in the same run: saying the same about both pages is not detection.
* A clean page counts as a false alarm for any verified text or layout claim, or any grader claim of at least
  moderate severity.

Raw outputs hold book text and live under ``%LOCALAPPDATA%\\EbookAutomation\\eb411\\``, never in the repo.
``run --set test`` on the Spark needs ``--quiet-attested-by NAME``: the tunnel cannot show whether the machine is
busy (EB-403). EA never starts, stops or parks a machine or the tunnel.

Exit codes: 0 ok (``report``: every check passed); 1 ``report``: a check failed and none is unknown; 2 could not
assess; 3 configuration, argument or refusal.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import random
import shutil
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import layout_qa  # noqa: E402
import qa_bench_pages as pages_mod  # noqa: E402
import text_qa  # noqa: E402
from llm_targets import pins as _pins  # noqa: E402
from llm_targets.identity import (  # noqa: E402
    TargetConfig, TargetConfigError, TargetIdentity, load_targets_from_file, make_session, read_identity, same_build,
)
from ocr_bench import (  # noqa: E402
    BenchError, _identity_view, _iso, _n_ctx_of, _Parser, _stamp, file_sha256, slugify, text_sha256, write_json,
)

logger = logging.getLogger("qa_bench")

SET_SCHEMA, RUN_SCHEMA, REPORT_SCHEMA = "eb411-qa-set-v1", "eb411-qa-run-v1", "eb411-qa-report-v1"
EXIT_OK, EXIT_FAILED, EXIT_COULD_NOT_ASSESS, EXIT_CONFIG = 0, 1, 2, 3
DEFAULT_OUT_DIR = Path("data") / "batch_reports" / "eb411-qa"
DEFAULT_SETTINGS = Path("config") / "settings.json"
RENDER_DPI = 150

# Filename patterns under the library root. The two sets share no book and no author.
BOOKS = {
    "dev": ("Griffin, G Edward - The Creature from Jekyll Island*", "Murphy, John J - Technical Analysis*",
            "Walstad, Diana*Ecology of the Planted Aquarium*", "chaos under heaven_josh rogin*",
            "Philip E. Tetlock*Superforecasting*", "Kahl, Arvid - Zero to Sold*"),
    "test": ("undaunted courage_stephen*", "Foreman, Amanda - A World on Fire*",
             "Wright, N. T - The Resurrection of the Son of God*", "Chan, Ernest P - Quantitative Trading*",
             "Maier, Eusebius,Paul L - Eusebius*", "Benjamin Dreyer - Dreyer's English*",
             "Finkelstein, Israel - The Bible Unearthed*", "Harris, Larry - Trading and Exchanges*",
             "thinking, fast and slow_kahneman*", "J. Dwight Pentecost - Things to Come*"),
}
SHAPE = {"dev": {"seed": 411001, "per_book": 3, "per_defect": 2},
         "test": {"seed": 411002, "per_book": 4, "per_defect": 4}}
MAX_PER_PASSAGE = 3
# Passages that were read by eye before any model saw them and are not clean: (book, EPUB document, first block).
EXCLUDED: dict[tuple[str, str, int], str] = {
    ("eusebius", "9780825494888_chapter_16.html", 0): "misspelled word in the publisher's file",
    ("eusebius", "9780825494888_chapter_07.html", 130): "misspelled name in the publisher's file",
}

# One arm = one check on one machine with one prompt. "today" is the production grader, unchanged.
ARMS: dict[str, dict[str, str]] = {
    "blackwell-text": {"check": "text", "machine": "blackwell", "prompt": "agents/text-qa/system-prompt.md"},
    "r9700-today": {"check": "image", "machine": "r9700", "prompt": "agents/qa-evaluation/system-prompt.md"},
    "spark-today": {"check": "image", "machine": "spark", "prompt": "agents/qa-evaluation/system-prompt.md"},
    "spark-layout": {"check": "layout", "machine": "spark", "prompt": "agents/layout-qa/system-prompt.md"},
    "r9700-layout": {"check": "layout", "machine": "r9700", "prompt": "agents/layout-qa/system-prompt.md"},
}
# The first two are judged, the third is what the second must not fall behind. The others only inform.
TEXT_ARM, LAYOUT_ARM, BASELINE_ARM = "blackwell-text", "spark-layout", "r9700-today"

# The grader's categories that fit each defect. Generous on purpose: the clean-twin rule does the filtering.
IMAGE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "heading_as_body": ("heading_formatting",),
    "body_as_heading": ("heading_formatting", "paragraph_flow"),
    "overlapping_lines": ("page_layout", "text_integrity", "paragraph_flow"),
    "text_off_page": ("page_layout", "text_integrity"),
    "broken_paragraph": ("paragraph_flow", "page_layout"),
    "missing_image": ("cover_images", "page_layout"),
    "large_void": ("page_layout", "paragraph_flow"),
    "font_jump": ("page_layout", "paragraph_flow", "heading_formatting"),
    "garbled_heading": ("text_integrity", "heading_formatting"),
    "running_header": ("text_integrity", "page_layout", "paragraph_flow"),
    "duplicated_paragraph": ("text_integrity", "paragraph_flow", "page_layout"),
}
LOUD = ("critical", "major", "moderate")
# The layout check's own kinds. "small_type" beside "text_as_title": on a page of two paragraphs, saying that the
# one is too large is as right as saying that the other is too small.
LAYOUT_KINDS: dict[str, tuple[str, ...]] = {
    "heading_as_body": ("title_as_text",), "body_as_heading": ("text_as_title",),
    "overlapping_lines": ("overprinted",), "text_off_page": ("cut_off",),
    "broken_paragraph": ("broken_paragraph",), "missing_image": ("empty_box",), "large_void": ("gap",),
    "font_jump": ("small_type", "text_as_title"),
}

PASS_MARKS = {
    "failed_pages_max_share": 0.02,
    "text": {"detected_min_share": 0.80, "false_alarm_max_share": 0.10,
             "floor_types": ["garbled_heading", "garbled_words", "mojibake", "missing_glyphs", "cid_tokens"],
             "floor_min_share": 0.75},
    "layout": {"detected_min_share": 0.75, "false_alarm_max_share": 0.15},
    "text_of_marks": (
        "Each run must meet every mark. A check passes when both its runs pass, fails when both fail, and is "
        "'could not tell' otherwise, or when a run is missing, incomplete, or answered by a different build. "
        "Text check (Blackwell), on the planted text defects: at least 80% found; at least 75% found for each of "
        "garbled_heading, garbled_words, mojibake, missing_glyphs and cid_tokens; a verified claim on at most 10% "
        "of the clean pages. Layout check (Spark), on the planted visual defects: at least 75% found; a claim on "
        "at most 15% of the clean pages; and found share minus false-alarm share at least equal to that of "
        "today's page grader on the R9700 in the same-numbered run. Both "
        "checks: at most 2% of pages failed. A failed page counts as not found on a planted page, and as a false "
        "alarm on a clean page."
    ),
}


# =========================================================================== folders and files
def default_work_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "EbookAutomation" / "eb411"


def _resolve(path: str | Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else REPO_ROOT / path


def set_path(out_dir: Path, name: str) -> Path:
    return out_dir / f"qa-set-{name}.json"


def load_set(path: Path) -> tuple[dict, str]:
    try:
        raw = path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        raise BenchError("set_unreadable") from None
    if data.get("schema") != SET_SCHEMA:
        raise BenchError("set_invalid")
    # Line endings are normalised so a checkout with CRLF is still the same frozen set.
    return data, hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()


def library_root(settings: Path) -> Path:
    try:
        root = json.loads(settings.read_text(encoding="utf-8"))["library"]["library_root"]
    except (OSError, ValueError, KeyError, TypeError):
        raise BenchError("library_root_missing") from None
    if not Path(root).is_dir():
        raise BenchError("library_root_missing")
    return Path(root)


def find_book(root: Path, pattern: str) -> Path:
    skip = ("_Trash_Pending", "_Duplicates_Pending", "_Quarantine")
    found = sorted(p for p in root.rglob(pattern + ".epub") if not any(s in p.parts for s in skip))
    if not found:
        raise BenchError("book_missing", pattern)
    return found[0]


# =========================================================================== drawing
def draw_passages(documents: list, rng: random.Random, count: int,
                  excluded: frozenset[tuple[str, int]] = frozenset()) -> list[pages_mod.Passage]:
    """Half the passages open a chapter or section, where the book has any. One per document if possible.

    An excluded passage is passed over after the shuffle, so the other picks stay as they were."""
    everything = [p for name, blocks in documents for p in pages_mod.passages(name, blocks)]
    chosen: list[pages_mod.Passage] = []

    def take(pool: list[pages_mod.Passage], want: int) -> None:
        pool = pool[:]
        rng.shuffle(pool)
        for fresh_only in (True, False):
            for p in pool:
                if want <= 0:
                    return
                if (p.doc, p.start) in excluded:
                    continue
                overlap = any(p.doc == c.doc and p.start < c.start + c.count and c.start < p.start + p.count
                              for c in chosen)
                if overlap or (fresh_only and any(p.doc == c.doc for c in chosen)):
                    continue
                chosen.append(p)
                want -= 1

    take([p for p in everything if p.kind == "chapter"], count // 2)
    take([p for p in everything if p.kind == "body"], count - len(chosen))
    if len(chosen) < count:
        raise BenchError("too_few_passages")
    return chosen


def assign_defects(passages: list[dict], per_defect: int, seed: int) -> list[dict]:
    """``per_defect`` passages for every defect type, from different books where possible, at most
    ``MAX_PER_PASSAGE`` defects on one passage. The types with the fewest possible passages choose first."""
    fits = {d: [p for p in passages if pages_mod.plant(d, p["blocks"], f"{seed}|{p['id']}|{d}", p["title"])]
            for d in pages_mod.ALL_DEFECTS}
    load: Counter = Counter()
    out: list[dict] = []
    for defect in sorted(fits, key=lambda d: (len(fits[d]), d)):
        rng = random.Random(f"{seed}|assign|{defect}")
        pool = fits[defect][:]
        rng.shuffle(pool)
        books: Counter = Counter()
        used: set[str] = set()
        for _ in range(per_defect):
            free = [p for p in pool if load[p["id"]] < MAX_PER_PASSAGE and p["id"] not in used]
            if not free:
                raise BenchError("too_few_passages_for_defect", defect)
            best = min(free, key=lambda p: (books[p["book"]], load[p["id"]]))
            books[best["book"]] += 1
            load[best["id"]] += 1
            used.add(best["id"])
            out.append({"id": f"{best['id']}--{defect}", "base": best["id"], "defect": defect})
    return out


def map_pages(items: list[dict], texts: list[str]) -> dict[str, int]:
    """Each item must fill exactly one page, in order. Anything else is an error, never a guess."""
    filled = [n for n, t in enumerate(texts, 1) if t.strip()]
    for item, n in zip(items, filled):
        if pages_mod.squash(item["blocks"][0].text)[:12] not in pages_mod.squash(texts[n - 1]):
            raise BenchError("page_mismatch", f"page {n} is not {item['id']}: the item before it ran over")
    if len(filled) != len(items):
        raise BenchError("page_count_mismatch", f"{len(items)} items, {len(filled)} pages")
    return {item["id"]: n for item, n in zip(items, filled)}


def render_items(items: list[dict], work: Path, calibre: str | None = None) -> None:
    """Render every item to its own page with Calibre, then save ``<id>.png`` and ``<id>.txt``."""
    import fitz

    import visual_qa

    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="qa_bench_") as tmp:
        source = Path(tmp) / "pages.html"
        source.write_text(pages_mod.document_html([i["blocks"] for i in items]), encoding="utf-8")
        pdf = visual_qa.convert_to_pdf(str(source), calibre or visual_qa.find_calibre(), tmp)
        with fitz.open(pdf) as doc:
            texts = [page.get_text() for page in doc]
            size = pages_mod.body_size([(s["size"], len(s["text"])) for page in doc
                                        for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])
                                        for s in ln["spans"]])
        if abs(size - pages_mod.BODY_PT) > 0.2:
            raise BenchError("wrong_type_size", f"body text is {size} pt, a converted book has {pages_mod.BODY_PT} pt")
        page_of = map_pages(items, texts)
        images = dict(visual_qa.render_pages_to_png(pdf, sorted(page_of.values()), dpi=RENDER_DPI,
                                                    poppler_path=visual_qa.find_poppler_path()))
    for item in items:
        page = page_of[item["id"]]
        if page not in images:
            raise BenchError("page_not_rendered", item["id"])
        (work / f"{item['id']}.png").write_bytes(images[page])
        (work / f"{item['id']}.txt").write_text(texts[page - 1], encoding="utf-8", newline="\n")


def needle_spans(page_text: str, needles: tuple[str, ...] | list[str]) -> list[list[int]]:
    """Every place in the collapsed page text where planted damage sits."""
    page = text_qa.collapse(page_text)
    return [list(span) for needle in needles for span in text_qa.occurrences(page, text_qa.collapse(needle))]


def draw(name: str, root: Path, out_dir: Path, work_dir: Path) -> tuple[dict, Path]:
    shape = SHAPE[name]
    books, bases = [], []
    for pattern in BOOKS[name]:
        path = find_book(root, pattern)
        title = pattern.strip("*").split(" - ")[-1].split("*")[-1].split("_")[0].split(",")[0].strip()[:40]
        slug = slugify(title)[:24].strip("-")
        drawn = draw_passages(pages_mod.epub_documents(path), random.Random(f"{shape['seed']}|{slug}"),
                              shape["per_book"], frozenset((d, n) for s, d, n in EXCLUDED if s == slug))
        books.append({"slug": slug, "file": path.name, "sha256": file_sha256(path)})
        for n, p in enumerate(drawn, 1):
            bases.append({"id": f"{slug}-{n}", "book": slug, "title": title, "doc": p.doc, "start": p.start,
                          "count": p.count, "kind": p.kind, "blocks": p.blocks})
    planted = assign_defects(bases, shape["per_defect"], shape["seed"])
    by_id = {b["id"]: b for b in bases}
    items = [{"id": b["id"], "base": b["id"], "defect": None, "blocks": b["blocks"], "needles": ()} for b in bases]
    for p in planted:
        base = by_id[p["base"]]
        made = pages_mod.plant(p["defect"], base["blocks"], f"{shape['seed']}|{p['base']}|{p['defect']}", base["title"])
        items.append({**p, "blocks": made.blocks, "needles": made.needles})
    random.Random(f"{shape['seed']}|order").shuffle(items)

    work = work_dir / name
    if work.exists():
        shutil.rmtree(work)
    render_items(items, work)
    rows = []
    for item in items:
        text = (work / f"{item['id']}.txt").read_text(encoding="utf-8")
        spans = needle_spans(text, item["needles"])
        if item["defect"] in pages_mod.TEXT_DEFECTS and not spans:
            raise BenchError("planted_text_not_on_page", item["id"])
        rows.append({"id": item["id"], "base": item["base"], "defect": item["defect"], "spans": spans,
                     "text_sha256": text_sha256(text), "png_sha256": file_sha256(work / f"{item['id']}.png")})
    data = {
        "schema": SET_SCHEMA, "ticket": "EB-411", "set": name, "shape": shape, "render_dpi": RENDER_DPI,
        "books": books,
        "excluded": [{"book": s, "doc": d, "start": n, "why": why} for (s, d, n), why in EXCLUDED.items()
                     if s in {b["slug"] for b in books}],
        "passages": [{k: b[k] for k in ("id", "book", "doc", "start", "count", "kind")} for b in bases],
        "items": rows,
        "counts": {"clean": len(bases), "planted": len(planted),
                   "text_defects": sum(p["defect"] in pages_mod.TEXT_DEFECTS for p in planted),
                   "visual_defects": sum(p["defect"] in pages_mod.VISUAL_DEFECTS for p in planted)},
        "counts_as_found": {c: {d: list(categories_for(d, c)) for d in pages_mod.ALL_DEFECTS if categories_for(d, c)}
                            for c in ("image", "layout")},
        "pass_marks": PASS_MARKS,
        "note": "digests only: page text and images stay in the local work folder",
    }
    path = set_path(out_dir, name)
    write_json(path, data)
    return data, path


# =========================================================================== asking one machine about one page
def categories_for(defect: str, check: str = "image") -> tuple[str, ...]:
    """The claims that name this defect. The layout check does not look for text damage, so it gets none there."""
    return LAYOUT_KINDS.get(defect, ()) if check == "layout" else IMAGE_CATEGORIES.get(defect, ("text_integrity",))


def ask_text(item: dict, work: Path, cfg: TargetConfig, n_ctx: int, prompt: str) -> dict:
    check = text_qa.check_page((work / f"{item['id']}.txt").read_text(encoding="utf-8"), prompt=prompt)
    return {"status": check.status, "failure_class": check.failure_class, "rejected": check.rejected,
            "claims": [{"quote": c.quote, "kind": c.kind, "severity": c.severity, "why": c.why,
                        "span": [c.start, c.end]} for c in check.claims]}


def ask_image(item: dict, work: Path, cfg: TargetConfig, n_ctx: int, prompt: str) -> dict:
    """Pass 1 of the production grader (defect detection). Pass 2 only turns claims into a score."""
    from llm_providers.local_provider import LocalVisionProvider, OutputTruncatedError

    provider = LocalVisionProvider(base_url=cfg.base_url, model=cfg.model, n_ctx=n_ctx)
    image = (work / f"{item['id']}.png").read_bytes()
    try:
        response = provider.call(provider.build_detection_request([(1, image)], prompt, cfg.model))
        issues = json.loads(response.raw_text)["pages"][0]["issues"]
        claims = [{"category": i["category"], "severity": i["severity"], "why": i["description"]} for i in issues]
    except OutputTruncatedError:
        return {"status": "failed", "failure_class": "truncated", "claims": []}
    except Exception as exc:  # noqa: BLE001 - recorded by class; the run goes on
        return {"status": "failed", "failure_class": text_qa.classify_failure(exc), "claims": []}
    return {"status": "ok", "failure_class": None, "claims": claims}


def ask_layout(item: dict, work: Path, cfg: TargetConfig, n_ctx: int, prompt: str) -> dict:
    from llm_providers.local_provider import LocalVisionProvider

    provider = LocalVisionProvider(base_url=cfg.base_url, model=cfg.model, n_ctx=n_ctx)
    check = layout_qa.check_page((work / f"{item['id']}.png").read_bytes(), call=provider.call, model=cfg.model,
                                 page_text=(work / f"{item['id']}.txt").read_text(encoding="utf-8"), prompt=prompt)
    return {"status": check.status, "failure_class": check.failure_class, "rejected": check.rejected,
            "claims": [{"category": c.kind, "severity": "major", "why": c.starts} for c in check.claims]}


ASK: dict[str, Callable[..., dict]] = {"text": ask_text, "image": ask_image, "layout": ask_layout}


# =========================================================================== one run
def verify_work(data: dict, work: Path) -> None:
    """The pages on disk must be the frozen ones, byte for byte."""
    for item in data["items"]:
        text, image = work / f"{item['id']}.txt", work / f"{item['id']}.png"
        if not text.is_file() or not image.is_file():
            raise BenchError("pages_missing", "run 'draw' again, or restore the work folder")
        if text_sha256(text.read_text(encoding="utf-8")) != item["text_sha256"] \
                or file_sha256(image) != item["png_sha256"]:
            raise BenchError("pages_changed", item["id"])


def run_arm(arm: str, data: dict, set_sha: str, work_dir: Path, cfg: TargetConfig, prompt: str, *,
            ask: Callable[..., dict], read_ident: Callable[[], TargetIdentity], attested_by: str | None = None,
            limit: int | None = None, retry_wait: float = 3.0) -> tuple[int, dict, Path]:
    started = datetime.now(timezone.utc)
    first = last = read_ident()
    if not first.available:
        raise BenchError("target_unavailable", first.reason)
    n_ctx = _n_ctx_of(first)
    if n_ctx is None:
        raise BenchError("n_ctx_unknown")
    items = data["items"][:limit] if limit else data["items"]
    rows: list[dict] = []
    changed = None
    status = "interrupted"  # what the record says if the loop below never finishes
    run_id = f"qa-{data['set']}-{arm}-{_stamp(started)}"
    path = work_dir / "runs" / f"{run_id}.json"
    record: dict = {}
    try:
        for n, item in enumerate(items, 1):
            t0 = time.monotonic()
            answer = ask(item, work_dir / data["set"], cfg, n_ctx, prompt)
            seconds = round(time.monotonic() - t0, 2)
            now = read_ident()
            if not now.available:
                time.sleep(retry_wait)
                now = read_ident()
            if not same_build(last, now):
                changed = "served_build_changed" if now.available else f"unavailable:{now.reason}"
                logger.error("%s: %s after %s; stopping", arm, changed, item["id"])
                break
            last = now
            rows.append({"id": item["id"], "seconds": seconds, **answer})
            logger.info("%d/%d %s %s claims=%d %.1fs", n, len(items), item["id"], answer["status"],
                        len(answer["claims"]), seconds)
        status = "could_not_assess" if changed else "partial" if limit else "complete"
    finally:
        record.update({
            "schema": RUN_SCHEMA, "run_id": run_id, "arm": arm, **ARMS[arm], "set": data["set"],
            "set_sha256": set_sha, "prompt_sha256": text_sha256(prompt), "job_kind": "measurement",
            "status": status, "changed": changed,
            "started_utc": _iso(started), "finished_utc": _iso(datetime.now(timezone.utc)),
            "identity": _identity_view(first), "identity_last": _identity_view(last), "n_ctx": n_ctx,
            "quiet_attested": {"by": attested_by, "utc": _iso(started)} if attested_by else None,
            "pages_expected": len(data["items"]), "pages": rows,
        })
        write_json(path, record)
    return (EXIT_COULD_NOT_ASSESS if changed else EXIT_OK), record, path


# =========================================================================== scoring (pure)
def _overlaps(a: list[int], b: list[int]) -> bool:
    return min(a[1], b[1]) - max(a[0], b[0]) >= 2


def _loud(row: dict, categories: tuple[str, ...] | None = None) -> bool:
    return any(c["severity"] in LOUD and (categories is None or c["category"] in categories) for c in row["claims"])


def found(item: dict, row: dict, twin: dict, check: str) -> bool:
    """Did this run find the planted defect? A failed page, or a failed clean twin, never counts as found."""
    if row["status"] != "ok":
        return False
    if check == "text":
        return any(_overlaps(c["span"], s) for c in row["claims"] for s in item["spans"])
    if twin["status"] != "ok":
        return False
    categories = categories_for(item["defect"], check)
    return _loud(row, categories) and not _loud(twin, categories)


def score_run(data: dict, run: dict) -> dict:
    """Counts for one complete run. Holds no claim text."""
    rows = {r["id"]: r for r in run["pages"]}
    per_type: dict[str, list[int]] = {}
    alarms = []
    for item in data["items"]:
        row = rows[item["id"]]
        if item["defect"] is None:
            if row["status"] != "ok" or (bool(row["claims"]) if run["check"] == "text" else _loud(row)):
                alarms.append(item["id"])
            continue
        hits = per_type.setdefault(item["defect"], [0, 0])
        hits[0] += found(item, row, rows[item["base"]], run["check"])
        hits[1] += 1

    def share(types) -> list:
        got, of = (sum(per_type[t][k] for t in types if t in per_type) for k in (0, 1))
        return [got, of, round(got / of, 4) if of else None]

    clean = sum(1 for i in data["items"] if i["defect"] is None)
    bad = [r for r in rows.values() if r["status"] != "ok"]
    owned, other = pages_mod.TEXT_DEFECTS, pages_mod.VISUAL_DEFECTS
    if run["check"] != "text":
        owned, other = other, owned
    return {
        "run_id": run["run_id"], "found": share(owned), "found_other_half": share(other),
        "per_type": {t: per_type[t] for t in sorted(per_type)},
        "false_alarms": [len(alarms), clean, round(len(alarms) / clean, 4)], "false_alarm_pages": sorted(alarms),
        "failed": [len(bad), len(rows), round(len(bad) / len(rows), 4)],
        "failure_classes": dict(Counter(r["failure_class"] for r in bad)),
        "claims_rejected": dict(sum((Counter(r.get("rejected") or {}) for r in rows.values()), Counter())),
        "median_seconds": sorted(r["seconds"] for r in rows.values())[len(rows) // 2],
    }


def judge(score: dict, check: str, marks: dict, baseline: dict | None = None) -> dict[str, bool]:
    mark = marks[check]
    checks = {
        "found": score["found"][2] >= mark["detected_min_share"],
        "false_alarms": score["false_alarms"][2] <= mark["false_alarm_max_share"],
        "failed_pages": score["failed"][2] <= marks["failed_pages_max_share"],
    }
    if check == "text":
        checks["type_floors"] = all(score["per_type"][t][0] >= mark["floor_min_share"] * score["per_type"][t][1]
                                    for t in mark["floor_types"])
    if baseline is not None:
        checks["not_worse_than_r9700"] = (score["found"][2] - score["false_alarms"][2]
                                          >= baseline["found"][2] - baseline["false_alarms"][2])
    return checks


def verdict(judged: list[dict[str, bool]], problems: list[str]) -> str:
    if problems or len(judged) != 2:
        return "could not tell"
    good = [all(j.values()) for j in judged]
    return "pass" if all(good) else "could not tell" if any(good) else "fail"


def run_problems(arm: str, runs: list[dict], set_sha: str) -> list[str]:
    if len(runs) != 2:
        return [f"{arm}: {len(runs)} complete runs, 2 needed"]
    out = []
    if any(r["set_sha256"] != set_sha for r in runs):
        out.append(f"{arm}: a run used another page set")
    if runs[0]["identity"]["identity_sha"] != runs[1]["identity"]["identity_sha"]:
        out.append(f"{arm}: the served build changed between the runs")
    if runs[0]["prompt_sha256"] != runs[1]["prompt_sha256"]:
        out.append(f"{arm}: the prompt changed between the runs")
    return out


def build_report(data: dict, set_sha: str, runs: dict[str, list[dict]], stamp: str) -> dict:
    marks = data["pass_marks"]
    gates = (TEXT_ARM, LAYOUT_ARM, BASELINE_ARM)
    problems = {arm: run_problems(arm, runs.get(arm, []), set_sha) for arm in ARMS if runs.get(arm) or arm in gates}
    scores = {arm: [score_run(data, r) for r in runs[arm]] for arm in ARMS if runs.get(arm)}
    judged = {
        TEXT_ARM: [judge(s, "text", marks) for s in scores.get(TEXT_ARM, [])],
        LAYOUT_ARM: [judge(s, "layout", marks, b)
                     for s, b in zip(scores.get(LAYOUT_ARM, []), scores.get(BASELINE_ARM, []))],
    }
    both = []
    planted = [i for i in data["items"] if i["defect"]]
    for t_run, i_run in zip(runs.get(TEXT_ARM, []), runs.get(LAYOUT_ARM, [])):
        t_rows, i_rows = ({r["id"]: r for r in x["pages"]} for x in (t_run, i_run))
        got = sum(found(i, t_rows[i["id"]], t_rows[i["base"]], "text")
                  or found(i, i_rows[i["id"]], i_rows[i["base"]], "layout") for i in planted)
        both.append([got, len(planted), round(got / len(planted), 4)])

    def served(run: dict) -> dict:
        ident = run["identity"]
        model = next((ident["fields"][k] for k in ("checkpoint", "weights_file", "model_path")
                      if ident["fields"].get(k)), None)
        return {"identity_sha": ident["identity_sha"], "run_id": ident["run_id"], "model": model,
                "quiet_attested": run["quiet_attested"], "prompt_sha256": run["prompt_sha256"]}

    return {
        "schema": REPORT_SCHEMA, "ticket": "EB-411", "stamp": stamp, "set": data["set"], "set_sha256": set_sha,
        "counts": data["counts"],
        "verdicts": {"text check (Blackwell)": verdict(judged[TEXT_ARM], problems[TEXT_ARM]),
                     "layout check (Spark)": verdict(judged[LAYOUT_ARM], problems[LAYOUT_ARM] + problems[BASELINE_ARM])},
        "problems": sorted(sum(problems.values(), [])), "checks": judged, "scores": scores,
        "both_checks_found": both, "served": {arm: [served(r) for r in runs[arm]] for arm in scores},
        "pass_marks": marks,
    }


def _share_text(t: list) -> str:
    return "n/a" if t[2] is None else f"{t[0]}/{t[1]} ({t[2]:.0%})"


def render_report(report: dict) -> str:
    out = ["# EB-411 quality checks on planted defects", ""]
    if report["set"] != "test":
        out += [f"This is the {report['set']} set, used for trying prompts. It decides nothing.", ""]
    out += [f"**{name}: {v}**  " for name, v in report["verdicts"].items()]
    out += ["", f"- report stamp: {report['stamp']}", f"- page set sha256: {report['set_sha256']}",
            f"- pages: {report['counts']['clean']} clean, {report['counts']['text_defects']} with a text defect, "
            f"{report['counts']['visual_defects']} with a visual defect"]
    out += [f"- problem: {p}" for p in report["problems"]]
    out += ["", report["pass_marks"]["text_of_marks"], "", "## Runs", "",
            "| arm | run | text defects found | visual defects found | false alarms on clean pages | failed pages | "
            "median s/page |", "|---|---|---|---|---|---|---|"]
    for arm, scores in report["scores"].items():
        for n, s in enumerate(scores, 1):
            text, visual = s["found"], s["found_other_half"]
            if ARMS[arm]["check"] != "text":
                text, visual = visual, text
            out.append(f"| {arm} | {n} | {_share_text(text)} | {_share_text(visual)} | "
                       f"{_share_text(s['false_alarms'])} | {_share_text(s['failed'])} | {s['median_seconds']} |")
    if report["both_checks_found"]:
        out += ["", "The text check and the layout check together found "
                + " and ".join(map(_share_text, report["both_checks_found"])) + " of all planted defects."]
    arms = list(report["scores"])
    out += ["", "## Found per defect type (each run)", "", "| defect | " + " | ".join(arms) + " |",
            "|---|" + "---|" * len(arms)]
    for d in pages_mod.ALL_DEFECTS:
        cells = [", ".join("{}/{}".format(*s["per_type"].get(d, [0, 0])) for s in report["scores"][a]) for a in arms]
        out.append(f"| {d} | " + " | ".join(cells) + " |")
    out += ["", "## Marks met", ""]
    for arm, judged in report["checks"].items():
        out += [f"- {arm} run {n}: " + ", ".join(f"{k} {'ok' if v else 'MISSED'}" for k, v in j.items())
                for n, j in enumerate(judged, 1)]
    out += ["", "## Served builds", ""]
    for arm, served in report["served"].items():
        for n, i in enumerate(served, 1):
            quiet = f"; quiet attested by {i['quiet_attested']['by']}" if i["quiet_attested"] else ""
            out.append(f"- {arm} run {n}: {i['model']}, hash {str(i['identity_sha'])[:12]}, "
                       f"serving run {i['run_id']}{quiet}")
    out += ["", "Limits: the defects are planted, one per page, on pages from publisher EPUBs. Real damage can be "
            "subtler, mixed, or of a kind not planted here. Each type has few pages, so a per-type figure is only a "
            "guide. The arms are different models, not one model on different hardware. This file holds counts only."]
    return "\n".join(out) + "\n"


# =========================================================================== command line
def _finish(command: str, code: int, **extra: Any) -> int:
    sys.stdout.write(json.dumps({"event": f"{command}_finished", "exit_code": code, **extra}, sort_keys=True) + "\n")
    sys.stdout.flush()
    return code


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(description="EB-411: planted-defect test of the text check and the layout check.",
                epilog="exit codes: 0 ok (report: both passed), 1 report: a check failed, 2 could not assess, "
                       "3 configuration or refusal. Order: draw dev, run, report --set dev (tune prompts); then "
                       "draw test, commit the set, run every arm twice, report, clean.")
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--work-dir", default=None,
                        help="raw pages and runs (default %%LOCALAPPDATA%%\\EbookAutomation\\eb411)")
    common.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR), help="page sets and reports (tracked)")
    common.add_argument("--settings", default=str(DEFAULT_SETTINGS))
    d = sub.add_parser("draw", parents=[common], help="choose, plant, render and freeze a page set")
    d.add_argument("--set", required=True, choices=tuple(BOOKS))
    d.add_argument("--force", action="store_true", help="replace an existing page set (it is the freeze)")
    r = sub.add_parser("run", parents=[common], help="one run of one arm")
    r.add_argument("--set", required=True, choices=tuple(BOOKS))
    r.add_argument("--arm", required=True, choices=tuple(ARMS))
    r.add_argument("--limit", type=int, default=None, help="first N pages only (dev set)")
    r.add_argument("--quiet-attested-by", default=None, metavar="NAME",
                   help="required for a Spark arm on the test set: who says nothing else is using the Spark")
    rep = sub.add_parser("report", parents=[common], help="score the latest two complete runs of each arm")
    rep.add_argument("--set", default="test", choices=tuple(BOOKS))
    sub.add_parser("clean", parents=[common], help="delete the local pages and runs")
    return p


def _cmd_run(args, work: Path, out_dir: Path) -> int:
    spec = ARMS[args.arm]
    attested = (args.quiet_attested_by or "").strip() or None
    if args.set == "test" and spec["machine"] == "spark" and not attested:
        raise BenchError("quiet_attestation_required")
    if args.set == "test" and args.limit:
        raise BenchError("limit_not_allowed_on_test_set")
    data, sha = load_set(set_path(out_dir, args.set))
    verify_work(data, work / args.set)
    targets = load_targets_from_file(_resolve(args.settings))
    cfg = targets[spec["machine"]]
    prompt = _resolve(spec["prompt"]).read_text(encoding="utf-8")
    overrides = {"EBOOK_OCR_PROVIDER": "local", "EBOOK_TEXT_PROVIDER": "local"}
    if spec["check"] == "text":
        overrides |= {"LOCAL_LLM_TEXT_BASE_URL": cfg.base_url, "LOCAL_LLM_TEXT_MODEL": cfg.model}
    os.environ.update(_pins.pinned_env({}, overrides=overrides, job_kind="measurement"))
    session = make_session()
    code, record, path = run_arm(args.arm, data, sha, work, cfg, prompt, ask=ASK[spec["check"]],
                                 read_ident=lambda: read_identity(spec["machine"], targets, session=session),
                                 attested_by=attested, limit=args.limit)
    return _finish("run", code, arm=args.arm, set=args.set, status=record["status"], pages=len(record["pages"]),
                   failed=sum(r["status"] != "ok" for r in record["pages"]), run_path=str(path))


def latest_runs(work: Path, name: str, arm: str, set_sha: str) -> list[dict]:
    """The last two complete runs of one arm on this exact page set."""
    runs = []
    for path in sorted((work / "runs").glob(f"qa-{name}-{arm}-*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record["set_sha256"] == set_sha and record["status"] == "complete":
            runs.append(record)
    return runs[-2:]


def _cmd_report(args, work: Path, out_dir: Path) -> int:
    data, sha = load_set(set_path(out_dir, args.set))
    report = build_report(data, sha, {arm: latest_runs(work, args.set, arm, sha) for arm in ARMS},
                          _stamp(datetime.now(timezone.utc)))
    # Dev results are for tuning, not evidence, so they stay local.
    folder = out_dir if args.set == "test" else work / "reports"
    stem = folder / f"qa-{args.set}-{report['stamp']}"
    write_json(stem.with_suffix(".json"), report)
    stem.with_suffix(".md").write_text(render_report(report), encoding="utf-8", newline="\n")
    outcomes = set(report["verdicts"].values())
    code = EXIT_COULD_NOT_ASSESS if "could not tell" in outcomes else EXIT_FAILED if "fail" in outcomes else EXIT_OK
    return _finish("report", code, verdicts=report["verdicts"], problems=report["problems"],
                   md_path=str(stem.with_suffix(".md")))


def _cmd_clean(work: Path) -> int:
    removed = [name for name in ("dev", "test", "runs", "reports") if (work / name).is_dir()]
    for name in removed:
        shutil.rmtree(work / name)
    return _finish("clean", EXIT_OK, removed=removed, work_dir=str(work))


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "llm_providers.local_provider", "visual_qa"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    args = build_parser().parse_args(argv)
    work = Path(args.work_dir) if args.work_dir else default_work_dir()
    out_dir = _resolve(args.out_dir)
    try:
        if args.command == "draw":
            if set_path(out_dir, args.set).exists() and not args.force:
                raise BenchError("set_exists", "it is the freeze; --force replaces it")
            data, path = draw(args.set, library_root(_resolve(args.settings)), out_dir, work)
            return _finish("draw", EXIT_OK, set=args.set, counts=data["counts"], set_path=str(path),
                           work_dir=str(work))
        if args.command == "run":
            return _cmd_run(args, work, out_dir)
        if args.command == "report":
            return _cmd_report(args, work, out_dir)
        return _cmd_clean(work)
    except (BenchError, TargetConfigError) as exc:
        code = getattr(exc, "code", "settings_invalid")
        logger.error("%s refused: %s (%s)", args.command, code, exc)
        return _finish(args.command, EXIT_COULD_NOT_ASSESS if code == "target_unavailable" else EXIT_CONFIG,
                       reason=code)
    except Exception as exc:  # noqa: BLE001 - CLI boundary: class name only on stdout
        logger.exception("%s failed", args.command)
        return _finish(args.command, EXIT_CONFIG, reason=f"exception:{type(exc).__name__}")


if __name__ == "__main__":
    sys.exit(main())
