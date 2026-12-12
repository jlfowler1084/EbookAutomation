"""EB-406 Unit 5 (EB-403 R3): does the Spark read scan-like pages at least as well as the R9700?

An objective, paired OCR comparison through the production OCR page path
(``local_vlm_ocr._local_pages``). The verdict is taken from simulated scans: born-digital pages from the
baseline corpus are drawn once with a fixed seed, degraded once with a seeded recipe, and wrapped as
one-page, image-only PDFs, so each machine renders them at its own production DPI as it would a real scan.
Clean renders are reported for reference only. VQA is out of scope.

Subcommands (each prints exactly one JSON line on stdout when it ends; logging goes to stderr):

* ``draw``    pick the page set (eligibility rules + fixed seed) and write ``ocr-page-set.json``. Only
              digests of the reference text are stored, never page text. This file is the freeze.
* ``build``   render each drawn page at 300 DPI, degrade it, and wrap it in a one-page image-only PDF under
              the local work folder.
* ``sample``  a small raw sample (default 2 pages) per arm and condition, transcriptions written locally so
              a person can read them before the degradation and the page set are frozen.
* ``run``     one run of one arm (``r9700`` or ``spark``) over every page, clean and degraded. Identity is
              read before the run and after every page; a changed identity hash or ``run_id`` makes the run
              "could not assess". ``--arm spark`` needs ``--quiet-attested-by`` (see below).
* ``report``  apply the frozen R3 margin to the degraded pages, per run pair, and write
              ``ocr-<stamp>.md`` and ``.json`` (counts and metrics only, never transcription text).
* ``clean``   delete the raw outputs under the local work folder once the verdict is recorded.

Raw outputs (degraded PDFs, transcriptions, run records, samples) live under
``%LOCALAPPDATA%\\EbookAutomation\\eb403\\ocr\\`` and never in the repo.

Quiet window: the Spark tunnel exposes only ``/tier-status``, which reports no running requests, and the
serving engine's load endpoints are not forwarded. So a Spark run cannot prove nothing else was using the
machine; the operator attests to it with ``--quiet-attested-by NAME`` and the name and time are recorded.

Targets are given explicitly from ``llm.targets`` (``base_url``, ``model``) and ``n_ctx`` comes from the
identity reader; the process environment is pinned for each page, so nothing depends on ``.env`` and no
cloud key can be used.

Exit codes: 0 ok (``report``: verdict "no worse"); 1 ``report`` verdict "worse"; 2 could not assess (target
unavailable, identity changed, or ``report`` verdict "could not tell"); 3 configuration, argument or refusal.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import math
import os
import random
import re
import shutil
import sys
import time
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from llm_targets import pins as _pins  # noqa: E402
from llm_targets.identity import (  # noqa: E402
    TargetConfig,
    TargetConfigError,
    TargetIdentity,
    load_targets_from_file,
    make_session,
    read_identity,
    same_build,
)

logger = logging.getLogger("ocr_bench")

PAGE_SET_SCHEMA = "eb403-ocr-page-set-v1"
RUN_SCHEMA = "eb403-ocr-run-v1"
REPORT_SCHEMA = "eb403-ocr-report-v1"
BUILD_SCHEMA = "eb403-ocr-build-v1"
JOB_KIND = "measurement"

EXIT_OK, EXIT_WORSE, EXIT_COULD_NOT_ASSESS, EXIT_CONFIG = 0, 1, 2, 3

ARMS = ("r9700", "spark")
DEFAULT_OUT_DIR = Path("data") / "batch_reports" / "eb403-spark"
DEFAULT_PAGE_SET = DEFAULT_OUT_DIR / "ocr-page-set.json"
DEFAULT_BASELINES = Path("tests") / "expected_baselines.json"
DEFAULT_SETTINGS = Path("config") / "settings.json"

DRAW_SEED = 406005
PAGES_PER_BOOK = 4
MIN_REFERENCE_CHARS = 400
PRODUCTION_DPI = 200  # remediate_pages_ocr / extract_text_ocr default; _local_pages caps it by n_ctx
CER_CAP = 1.0
SAMPLE_PAGES = 2

CONDITIONS = ("clean", "degraded")

# Order matters: a page that fails several rules is counted once, under the first that applies.
EXCLUSION_REASONS = (
    "ocr_producer", "cid_text", "replacement_char", "short_text", "invisible_text",
    "image_under_text", "multi_column",
)

ELIGIBILITY_RULES = [
    "text layer of at least 400 characters after normalisation",
    "no '(cid:' and no U+FFFD in the text layer",
    "born digital: no image of 1% of the page or more under any text line, no invisible-mode text, "
    "and a producer/creator that is not an OCR tool",
    "text lines fall in a single column band",
    "a page failing several rules is counted once, under the first of: " + ", ".join(EXCLUSION_REASONS),
    "per book, up to 4 pages drawn with random.Random(f'{seed}|{book}').sample over the eligible pages",
]

NORMALISATION_RULES = [
    "NFKC (this expands ligatures such as U+FB01 to 'fi')",
    "the markup the production OCR prompt asks for is removed, in both texts: footnote markers [^N] become N; "
    "'*' runs touching a word (italic, bold) are dropped; a line-leading '#'..'######' heading marker or '>' "
    "quote marker is dropped. Other markup (links, other footnote forms) is kept and counts as error",
    "soft hyphens (U+00AD) removed (after the line-end join)",
    "line-end hyphenation joined: letter or digit, hyphen (or U+2010 or a soft hyphen), line break, letter or digit",
    "curly quotes folded to ASCII quotes; en and em dashes, minus and other dash forms folded to '-'",
    "all whitespace runs collapsed to one space; ends stripped",
    "case kept",
    "CER = edit distance / reference length, capped at 1.0",
]

DEGRADATION = {
    "name": "simulated_scan_v2",
    "status": (
        "frozen 2026-12-12 after the 2-page raw sample (plan: Execution note). v1 (scan_dpi 200, blur 1.2, "
        "noise_blend 0.3, JPEG 55, no contrast step) left degraded pages almost clean; v2 was checked by eye "
        "(grey paper, faded ink, grain, still legible) and on the R9700 and Spark samples loses superscript "
        "note numbers and punctuation first while body words stay readable"
    ),
    "steps": [
        "render the page at render_dpi, grey",
        "skew: rotate by a seeded uniform angle within +/- skew_max_degrees (bicubic, white fill, no expand)",
        "blur: Gaussian, blur_radius_px at render_dpi",
        "downsample to scan_dpi (Lanczos)",
        "contrast: grey levels mapped linearly from 0..255 to ink_level..paper_level (grey paper, faded ink)",
        "noise: seeded, approximately Gaussian (mean of four uniform planes) blended into mid-grey at "
        "noise_blend and added to the page",
        "JPEG at jpeg_quality, embedded unchanged in a one-page image-only PDF of the original page size",
    ],
    "render_dpi": 300,
    "scan_dpi": 150,
    "skew_max_degrees": 1.5,
    "blur_radius_px": 1.8,
    "ink_level": 70,
    "paper_level": 200,
    "noise_blend": 0.55,
    "noise_sd_grey_levels_approx": 20,
    "jpeg_quality": 30,
    "seed": 406004,
    "rng": "random.Random(f'{seed}|{book_slug}|{page}'); angle first, then noise planes via randbytes",
    "library": "Pillow (no numpy)",
}

R3_MARGIN = {
    "mean_diff_upper_bound_pp": 0.5,
    "upper_bound_quantile": 0.95,
    "bootstrap_resamples": 10_000,
    "bootstrap_seed": 406006,
    "tail_points": 5.0,
    "tail_max_pages": 2,
    "failure_slack": 1,
    "text": (
        "R3 margin: each pair of runs (Spark run 1 against R9700 run 1, run 2 against run 2) must satisfy all "
        "of the following on the degraded pages: (1) the mean paired CER difference (Spark minus R9700) has a "
        "one-sided 95% upper bound of at most +0.5 percentage points (cluster bootstrap over books, then "
        "pages; 10,000 resamples; seed frozen); (2) at most 2 pages where the Spark's CER exceeds the R9700's "
        "by more than 5 points; (3) the Spark's failed pages (refusals, truncations, timeouts, and any other "
        "request error) are at most the R9700's plus one. The verdict is 'no worse' if both pairs pass, "
        "'worse' if both fail, and 'could not tell' otherwise, including when any run could not be assessed "
        "or an arm's served build changed between its two runs."
    ),
}

CLOUD_ENV_KEYS = _pins.CLOUD_KEY_VARS  # one shared list (tools/llm_targets/pins.py)

_OCR_PRODUCER_RE = re.compile(
    r"ocr|abbyy|finereader|tesseract|readiris|omnipage|paper\s*capture|clearscan|scansoft|nuance|cuneiform|kofax",
    re.IGNORECASE,
)


class BenchError(Exception):
    """A refusal or a configuration problem. ``code`` is a short fixed token; the message names no text."""

    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


# =========================================================================== normalisation and CER
_QUOTES = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "\u00b4": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
}
_DASHES = {
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
}
_FOLD = str.maketrans({**_QUOTES, **_DASHES})
_HYPHEN_JOIN_RE = re.compile(r"(?<=[^\W_])[-\u2010\u00ad][ \t]*\r?\n[ \t]*(?=[^\W_])")
_WS_RE = re.compile(r"\s+")
# The production prompt (gemini_ocr._GEMINI_TRANSCRIPTION_PROMPT, also used by local_vlm_ocr) asks for this
# markup; the reference is a plain text layer, so it is folded out of both texts before CER.
_FOOTNOTE_MARK_RE = re.compile(r"\[\^(\w+)\]")
_EMPHASIS_RE = re.compile(r"\*{1,3}(?=\S)|(?<=\S)\*{1,3}")
_LINE_MARKUP_RE = re.compile(r"(?m)^[ \t]*(?:#{1,6}[ \t]+|>[ \t]?)")


def normalise(text: str) -> str:
    """The frozen normalisation applied to both the reference and the transcription."""
    text = unicodedata.normalize("NFKC", text)
    text = _FOOTNOTE_MARK_RE.sub(r"\1", text)
    text = _EMPHASIS_RE.sub("", text)
    text = _LINE_MARKUP_RE.sub("", text)
    text = _HYPHEN_JOIN_RE.sub("", text)
    text = text.replace("\u00ad", "")
    text = text.translate(_FOLD)
    return _WS_RE.sub(" ", text).strip()


def edit_distance(a: str, b: str) -> int:
    """Levenshtein distance by Hyyro's bit-parallel algorithm (Python ints; no dependency)."""
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) < len(b):
        a, b = b, a  # the pattern (bit-vector side) is the shorter string
    m = len(b)
    peq: dict[str, int] = {}
    for i, ch in enumerate(b):
        peq[ch] = peq.get(ch, 0) | (1 << i)
    mask = (1 << m) - 1
    high = 1 << (m - 1)
    pv, mv, score = mask, 0, m
    for ch in a:
        eq = peq.get(ch, 0)
        xv = eq | mv
        xh = (((eq & pv) + pv) ^ pv) | eq
        ph = mv | (~(xh | pv) & mask)
        mh = pv & xh
        if ph & high:
            score += 1
        elif mh & high:
            score -= 1
        ph = ((ph << 1) | 1) & mask
        mh = (mh << 1) & mask
        pv = mh | (~(xv | ph) & mask)
        mv = ph & xv
    return score


def cer(reference: str, hypothesis: str) -> float:
    """Character error rate of two ALREADY NORMALISED strings, capped at 1.0."""
    if not reference:
        return 0.0 if not hypothesis else CER_CAP
    return min(CER_CAP, edit_distance(reference, hypothesis) / len(reference))


# =========================================================================== bootstrap and margin
def cluster_bootstrap_upper(
    diffs_by_book: dict[str, list[float]], *, resamples: int, seed: int, quantile: float
) -> float | None:
    """One-sided upper bound of the mean paired difference: cluster bootstrap over books, then pages.

    Each resample draws books with replacement, then, within each drawn book, its pages with replacement;
    the statistic is the pooled mean over all drawn pages. Returns the ``quantile`` of the resampled means,
    or ``None`` when there is no data.
    """
    books = [v for v in diffs_by_book.values() if v]
    if not books:
        return None
    rng = random.Random(seed)
    n_books = len(books)
    means: list[float] = []
    for _ in range(resamples):
        total = 0.0
        count = 0
        for _b in range(n_books):
            pages = books[rng.randrange(n_books)]
            n = len(pages)
            for _p in range(n):
                total += pages[rng.randrange(n)]
            count += n
        means.append(total / count)
    means.sort()
    index = min(len(means) - 1, max(0, math.ceil(quantile * len(means)) - 1))
    return means[index]


def pair_condition(spark: dict, r9700: dict, condition: str, margin: dict) -> dict:
    """Paired statistics for one condition of one run pair. Pure: two run records in, numbers out."""
    sp = {p["key"]: p for p in spark["pages"] if p["condition"] == condition}
    rp = {p["key"]: p for p in r9700["pages"] if p["condition"] == condition}
    common = sorted(set(sp) & set(rp))
    diffs_by_book: dict[str, list[float]] = {}
    diffs: list[float] = []
    tail = 0
    for key in common:
        a, b = sp[key], rp[key]
        if a.get("cer") is None or b.get("cer") is None:
            continue
        d = a["cer"] - b["cer"]
        diffs.append(d)
        diffs_by_book.setdefault(a["book"], []).append(d)
        if d * 100.0 > margin["tail_points"] + 1e-9:
            tail += 1
    mean = sum(diffs) / len(diffs) if diffs else None
    upper = cluster_bootstrap_upper(
        diffs_by_book, resamples=margin["bootstrap_resamples"], seed=margin["bootstrap_seed"],
        quantile=margin["upper_bound_quantile"],
    ) if diffs else None

    def fails(run_pages: dict) -> dict:
        out = {"refusal": 0, "truncated": 0, "timeout": 0, "failed": 0}
        for p in run_pages.values():
            if p["status"] in out:
                out[p["status"]] += 1
        out["total"] = sum(out.values())
        return out

    sf, rf = fails(sp), fails(rp)
    result = {
        "condition": condition,
        "pages_in_spark_run": len(sp),
        "pages_in_r9700_run": len(rp),
        "pages_paired": len(diffs),
        "pages_unpaired": len(set(sp) | set(rp)) - len(diffs),
        "mean_diff_pp": None if mean is None else round(mean * 100.0, 4),
        "upper_bound_pp": None if upper is None else round(upper * 100.0, 4),
        "tail_pages": tail,
        "spark_failures": sf,
        "r9700_failures": rf,
    }
    return result


def judge_pair(stats: dict, margin: dict) -> dict:
    """Apply the frozen margin to the degraded-condition stats of one pair.

    Every clause must hold. With no page paired, the mean and tail clauses cannot be computed, but the
    failures clause still can: failing it fails the pair (a Spark that fails every page is worse, not
    unknown); otherwise the pair could not be assessed."""
    failures_ok = stats["spark_failures"]["total"] <= stats["r9700_failures"]["total"] + margin["failure_slack"]
    if stats["pages_paired"] == 0 or stats["upper_bound_pp"] is None:
        if not failures_ok:
            return {"status": "fail", "reason": "no_paired_pages", "checks": {"failures": False}}
        return {"status": "could_not_assess", "reason": "no_paired_pages", "checks": {"failures": True}}
    checks = {
        "mean_upper_bound": stats["upper_bound_pp"] <= margin["mean_diff_upper_bound_pp"] + 1e-9,
        "tail_pages": stats["tail_pages"] <= margin["tail_max_pages"],
        "failures": failures_ok,
    }
    return {"status": "pass" if all(checks.values()) else "fail", "reason": "", "checks": checks}


def overall_verdict(pair_judgements: list[dict], arms_stable: bool) -> str:
    if not arms_stable or len(pair_judgements) != 2:
        return "could not tell"
    statuses = [j["status"] for j in pair_judgements]
    if "could_not_assess" in statuses:
        return "could not tell"
    if all(s == "pass" for s in statuses):
        return "no worse"
    if all(s == "fail" for s in statuses):
        return "worse"
    return "could not tell"


# =========================================================================== page eligibility
def slugify(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "book"


def page_key(slug: str, page: int) -> str:
    return f"{slug}|p{page}"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Running headers, running footers and page numbers: the production prompt tells the model to leave them out,
# so they are left out of the reference too. A text block is one when it lies wholly in the top or bottom
# EDGE_BAND of the page, is at most EDGE_MAX_CHARS long, and either is a bare page number or, with its digits
# and spaces removed, also appears at the same edge within NEIGHBOUR_SPAN pages (verso and recto headers
# alternate). Repetition, not position alone, is the test: cropped books put body text, footnotes and section
# headings in the same bands. Blocks only decide what to drop: the text itself always comes from
# get_text("text", sort=True) (blocks-mode text splits words at span breaks and orders blocks differently),
# clipped to cut off the dropped edge blocks. A cut that would cross a kept block is not made.
EDGE_BAND = 0.12
EDGE_MAX_CHARS = 100
NEIGHBOUR_SPAN = 2
_PAGE_NUMBER_RE = re.compile(r"^(?:\d{1,4}|[ivxlcdm]{1,7})$", re.IGNORECASE)
_KEY_STRIP_RE = re.compile(r"[\d\s]+")


def _text_blocks(page) -> list[tuple[float, float, float, float, str]]:
    """``(x0, y0, x1, y1, text)`` of each text block (page coordinates)."""
    return [(b[0], b[1], b[2], b[3], b[4]) for b in page.get_text("blocks", sort=True) if b[6] == 0]


def _edge_of(page, y0: float, y1: float) -> str | None:
    top, height = page.rect.y0, page.rect.height or 1.0
    if (y1 - top) / height <= EDGE_BAND:
        return "top"
    if (y0 - top) / height >= 1.0 - EDGE_BAND:
        return "bottom"
    return None


def _edge_candidate(page, block) -> tuple[str, str] | None:
    """``(edge, normalised text)`` when the block is short and wholly in an edge band, else None."""
    edge = _edge_of(page, block[1], block[3])
    if not edge:
        return None
    norm = normalise(block[4])
    return (edge, norm) if len(norm) <= EDGE_MAX_CHARS else None


def _edge_keys(doc, index: int, cache: dict) -> set[tuple[str, str]]:
    """``(edge, text without digits or spaces)`` for the short edge blocks of one page (cached per document)."""
    if index not in cache:
        page = doc[index]
        keys: set[tuple[str, str]] = set()
        for block in _text_blocks(page):
            cand = _edge_candidate(page, block)
            if cand and (key := _KEY_STRIP_RE.sub("", cand[1])):
                keys.add((cand[0], key))
        cache[index] = keys
    return cache[index]


def extract_reference(page, edge_cache: dict | None = None) -> str:
    """The reference text: the page's own text layer in reading order, running headers, running footers
    and page numbers left out, normalised. ``edge_cache`` is per document (the draw reuses it)."""
    full = page.get_text("text", sort=True)
    if page.rotation:
        return normalise(full)
    cache = {} if edge_cache is None else edge_cache
    doc, index = page.parent, page.number
    neighbours: set[tuple[str, str]] = set()
    for j in range(max(0, index - NEIGHBOUR_SPAN), min(doc.page_count, index + NEIGHBOUR_SPAN + 1)):
        if j != index:
            neighbours |= _edge_keys(doc, j, cache)
    dropped: dict[str, list[tuple]] = {"top": [], "bottom": []}
    kept: list[tuple] = []
    for block in _text_blocks(page):
        cand = _edge_candidate(page, block)
        if cand:
            edge, norm = cand
            key = _KEY_STRIP_RE.sub("", norm)
            if _PAGE_NUMBER_RE.match(norm.replace(" ", "")) or (key and (edge, key) in neighbours):
                dropped[edge].append(block)
                continue
        kept.append(block)
    clip = page.rect
    y0, y1 = clip.y0, clip.y1
    if dropped["top"]:
        cut = max(b[3] for b in dropped["top"])
        if all(b[1] >= cut for b in kept):
            y0 = cut
    if dropped["bottom"]:
        cut = min(b[1] for b in dropped["bottom"])
        if all(b[3] <= cut for b in kept):
            y1 = cut
    if (y0, y1) == (clip.y0, clip.y1):
        return normalise(full)
    return normalise(page.get_text("text", sort=True, clip=(clip.x0, y0, clip.x1, y1)))


def _line_boxes(page) -> list[tuple[float, float, float, float]]:
    boxes = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            if "".join(span.get("text", "") for span in line.get("spans", [])).strip():
                boxes.append(tuple(line["bbox"]))
    return boxes


def is_multi_column(lines: list[tuple[float, float, float, float]]) -> bool:
    """True when the text lines fall in two column bands separated by a gutter."""
    if len(lines) < 6:
        return False
    left = min(b[0] for b in lines)
    right = max(b[2] for b in lines)
    width = right - left
    if width <= 0:
        return False
    narrow = sorted((b[0], b[2]) for b in lines if (b[2] - b[0]) <= 0.6 * width)
    if len(narrow) < 6:
        return False
    merged: list[list[float]] = []
    for x0, x1 in narrow:
        if merged and x0 <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], x1)
        else:
            merged.append([x0, x1])
    for (_a1, b1), (a2, _b2) in zip(merged, merged[1:]):
        mid = (b1 + a2) / 2
        if (a2 - b1) >= 0.02 * width and left + 0.25 * width <= mid <= right - 0.25 * width:
            n_left = sum(1 for _x0, x1 in narrow if x1 <= b1 + 1e-6)
            n_right = sum(1 for x0, _x1 in narrow if x0 >= a2 - 1e-6)
            if n_left >= 3 and n_right >= 3:
                return True
    return False


def producer_is_ocr(metadata: dict | None) -> bool:
    meta = metadata or {}
    return any(_OCR_PRODUCER_RE.search(str(meta.get(k) or "")) for k in ("producer", "creator"))


def assess_page(page, *, ocr_producer: bool, edge_cache: dict | None = None) -> tuple[str | None, str]:
    """Return ``(exclusion_reason_or_None, reference_text)`` for one page. Pure given the page and its
    neighbours (the running-header test reads up to NEIGHBOUR_SPAN pages either side)."""
    import fitz

    raw = page.get_text("text", sort=True)
    if ocr_producer:
        return "ocr_producer", ""
    if "(cid:" in raw:
        return "cid_text", ""
    if "\ufffd" in raw:
        return "replacement_char", ""
    reference = extract_reference(page, edge_cache)
    if len(reference) < MIN_REFERENCE_CHARS:
        return "short_text", ""
    try:
        invisible = any(t.get("type") == 3 for t in page.get_texttrace())
    except Exception:  # noqa: BLE001 - a page whose trace cannot be read is not born-digital evidence
        invisible = True
    if invisible:
        return "invisible_text", ""
    lines = _line_boxes(page)
    page_area = page.rect.get_area() or 1.0
    line_rects = [fitz.Rect(b) for b in lines]
    for info in page.get_image_info():
        rect = fitz.Rect(info["bbox"])
        if rect.get_area() < 0.01 * page_area:
            continue
        if any((rect & lr).get_area() > 0 for lr in line_rects):
            return "image_under_text", ""
    if is_multi_column(lines):
        return "multi_column", ""
    return None, reference


# =========================================================================== draw
def _find_book_pdf(archive_dir: Path, entry: dict) -> tuple[Path | None, str]:
    """``(path, "")`` for the PDF, ``(None, "source_not_pdf")`` when only a non-PDF matches, else missing."""
    pattern = entry.get("pdf_pattern")
    if not isinstance(pattern, str) or not pattern:
        return None, "no_pdf_pattern"
    exclude = entry.get("pdf_exclude")
    matches = sorted(archive_dir.glob(pattern + ".pdf"))
    if exclude:
        matches = [m for m in matches if exclude not in m.name]
    if matches:
        return matches[0], ""
    others = sorted(archive_dir.glob(pattern))
    if exclude:
        others = [m for m in others if exclude not in m.name]
    if others and all(o.suffix.lower() != ".pdf" for o in others):
        return None, "source_not_pdf"
    return None, "missing"


def draw_page_set(
    baselines_path: Path,
    archive_dir: Path,
    *,
    seed: int = DRAW_SEED,
    pages_per_book: int = PAGES_PER_BOOK,
    allow_missing: bool = False,
) -> dict:
    """Apply the eligibility rules and the seed to the PDF books of the baseline corpus."""
    import fitz

    try:
        baselines = json.loads(Path(baselines_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BenchError("baselines_unreadable") from None
    books: list[dict] = []
    excluded_books: list[dict] = []
    totals = {r: 0 for r in EXCLUSION_REASONS}
    missing: list[str] = []
    for name, entry in baselines.items():
        if name.startswith("__") or not isinstance(entry, dict):
            continue
        pdf, why = _find_book_pdf(Path(archive_dir), entry)
        if pdf is None:
            if why == "source_not_pdf":
                excluded_books.append({"book": name, "reason": why})
            elif why == "no_pdf_pattern":
                continue
            else:
                missing.append(name)
            continue
        slug = slugify(name)
        digest = file_sha256(pdf)
        doc = fitz.open(pdf)
        try:
            ocr_prod = producer_is_ocr(doc.metadata)
            counts = {r: 0 for r in EXCLUSION_REASONS}
            eligible: list[tuple[int, str]] = []
            edge_cache: dict = {}
            for index in range(doc.page_count):
                reason, reference = assess_page(doc[index], ocr_producer=ocr_prod, edge_cache=edge_cache)
                if reason:
                    counts[reason] += 1
                else:
                    eligible.append((index + 1, reference))
            page_count = doc.page_count
        finally:
            doc.close()
        rng = random.Random(f"{seed}|{name}")
        take = min(pages_per_book, len(eligible))
        chosen = sorted(rng.sample(eligible, take), key=lambda t: t[0]) if take else []
        for r, n in counts.items():
            totals[r] += n
        books.append({
            "book": name, "slug": slug, "file": pdf.name, "sha256": digest, "pdf_pages": page_count,
            "eligible_pages": len(eligible), "exclusions": counts,
            "pages": [{"page": p, "reference_chars": len(ref), "reference_sha256": text_sha256(ref)}
                      for p, ref in chosen],
        })
    if missing and not allow_missing:
        raise BenchError("books_missing", "source PDF not found in the archive for: " + ", ".join(missing))
    return {
        "schema": PAGE_SET_SCHEMA,
        "ticket": "EB-406",
        "purpose": "EB-403 R3 OCR bench page set (frozen before any arm runs)",
        "seed": seed,
        "pages_per_book": pages_per_book,
        "eligibility": ELIGIBILITY_RULES,
        "exclusions_total": totals,
        "normalisation": {"version": 2, "rules": NORMALISATION_RULES},
        "reference": {
            "extractor": "PyMuPDF page.get_text('blocks', sort=True), text blocks joined in that order, running "
                         "headers, running footers and page numbers removed, then the normalisation above",
            "pymupdf_version": getattr(fitz, "VersionBind", ""),
            "headers_and_footers": (
                f"removed: a text block wholly in the top or bottom {EDGE_BAND:.0%} of the page, at most "
                f"{EDGE_MAX_CHARS} characters, that is a bare page number or whose text without digits also "
                f"appears at the same edge within {NEIGHBOUR_SPAN} pages. The production prompt tells the model "
                "to leave these out (v1 kept them; changed after the 2-page raw sample)"
            ),
            "stored": "digests only; page text is never written to the repo",
        },
        "degradation": DEGRADATION,
        "r3_margin": R3_MARGIN,
        "books": books,
        "books_excluded": excluded_books,
        "books_missing": sorted(missing),
        "page_count": sum(len(b["pages"]) for b in books),
    }


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True) + "\n").encode("utf-8"))


def load_page_set(path: Path) -> tuple[dict, str]:
    """The page set and the sha256 of its file bytes (the freeze identity)."""
    try:
        raw = Path(path).read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError):
        raise BenchError("page_set_unreadable") from None
    if not isinstance(data, dict) or data.get("schema") != PAGE_SET_SCHEMA or not isinstance(data.get("books"), list):
        raise BenchError("page_set_invalid")
    return data, hashlib.sha256(raw).hexdigest()


# =========================================================================== degradation and build
def degrade_image(gray, rng: random.Random, recipe: dict) -> tuple[bytes, float]:
    """Apply the frozen recipe to a grey PIL image. Returns ``(jpeg_bytes, skew_degrees)``.

    Deterministic for a given Pillow build: the angle and the noise planes come only from ``rng``.
    """
    from PIL import Image, ImageChops, ImageFilter

    angle = rng.uniform(-recipe["skew_max_degrees"], recipe["skew_max_degrees"])
    img = gray.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False, fillcolor=255)
    img = img.filter(ImageFilter.GaussianBlur(recipe["blur_radius_px"]))
    scale = recipe["scan_dpi"] / recipe["render_dpi"]
    size = (max(1, round(img.width * scale)), max(1, round(img.height * scale)))
    img = img.resize(size, Image.Resampling.LANCZOS)
    ink, paper = recipe["ink_level"], recipe["paper_level"]
    img = img.point([round(ink + (paper - ink) * v / 255) for v in range(256)])
    n = size[0] * size[1]
    planes = [Image.frombytes("L", size, rng.randbytes(n)) for _ in range(4)]
    noise = ImageChops.add(ImageChops.add(planes[0], planes[1], 2.0), ImageChops.add(planes[2], planes[3], 2.0), 2.0)
    mid = Image.new("L", size, 128)
    noise = Image.blend(mid, noise, recipe["noise_blend"])
    img = ImageChops.add(img, noise, 1.0, -128)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=recipe["jpeg_quality"])
    return buf.getvalue(), angle


def wrap_jpeg_in_pdf(jpeg: bytes, width_pt: float, height_pt: float, out_path: Path) -> None:
    """A one-page, image-only PDF of the original page size holding the JPEG unchanged."""
    import fitz

    doc = fitz.open()
    try:
        page = doc.new_page(width=width_pt, height=height_pt)
        page.insert_image(page.rect, stream=jpeg)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(out_path), garbage=0, deflate=False)
    finally:
        doc.close()


def render_gray(page, dpi: int):
    from PIL import Image

    pix = page.get_pixmap(dpi=dpi, alpha=False)
    rgb = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    return rgb.convert("L")


def default_work_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "EbookAutomation" / "eb403" / "ocr"


def default_archive_dir() -> Path:
    return Path(os.environ.get("ARCHIVE_DIR", REPO_ROOT / "archive"))


def degraded_path(work_dir: Path, slug: str, page: int) -> Path:
    return Path(work_dir) / "degraded" / f"{slug}-p{page:04d}.pdf"


def build_degraded(page_set: dict, page_set_sha: str, archive_dir: Path, work_dir: Path) -> dict:
    """Render and degrade every drawn page. Writes ``build-manifest.json`` into ``work_dir``."""
    import fitz

    recipe = page_set["degradation"]
    seed = recipe["seed"]
    pages_meta: dict[str, dict] = {}
    for book in page_set["books"]:
        pdf = Path(archive_dir) / book["file"]
        if not pdf.is_file():
            raise BenchError(f"file_missing:{book['slug']}")
        if file_sha256(pdf) != book["sha256"]:
            raise BenchError(f"file_hash:{book['slug']}")
        doc = fitz.open(pdf)
        try:
            for entry in book["pages"]:
                page = doc[entry["page"] - 1]
                gray = render_gray(page, recipe["render_dpi"])
                rng = random.Random(f"{seed}|{book['slug']}|{entry['page']}")
                jpeg, angle = degrade_image(gray, rng, recipe)
                out = degraded_path(work_dir, book["slug"], entry["page"])
                wrap_jpeg_in_pdf(jpeg, page.rect.width, page.rect.height, out)
                pages_meta[page_key(book["slug"], entry["page"])] = {
                    "pdf": str(out.relative_to(work_dir)).replace("\\", "/"),
                    "jpeg_sha256": hashlib.sha256(jpeg).hexdigest(),
                    "pdf_sha256": file_sha256(out),
                    "skew_degrees": round(angle, 4),
                }
                logger.info("built %s page %d", book["slug"], entry["page"])
        finally:
            doc.close()
    try:
        import PIL
        pillow_version = PIL.__version__
    except Exception:  # noqa: BLE001
        pillow_version = ""
    manifest = {"schema": BUILD_SCHEMA, "page_set_sha256": page_set_sha, "pillow_version": pillow_version,
                "pages": pages_meta}
    write_json(Path(work_dir) / "build-manifest.json", manifest)
    return manifest


# =========================================================================== work items and verification
@dataclass
class Item:
    book: str
    slug: str
    page: int
    condition: str
    pdf: Path
    pdf_page: int
    reference: str = ""

    @property
    def key(self) -> str:
        return page_key(self.slug, self.page)

    @property
    def name(self) -> str:
        return f"{self.slug}-p{self.page:04d}-{self.condition}"


def verify_page_set(
    page_set: dict, page_set_sha: str, archive_dir: Path, work_dir: Path
) -> tuple[list[str], dict[str, str]]:
    """Check the page set against the files on disk. Returns ``(mismatch_codes, reference_by_key)``.

    Source files must hash as recorded, each drawn page's reference text must reproduce its recorded digest,
    and every degraded PDF must be present and match the build manifest made for this very page set.
    """
    import fitz

    problems: list[str] = []
    references: dict[str, str] = {}
    for book in page_set["books"]:
        pdf = Path(archive_dir) / book["file"]
        if not pdf.is_file():
            problems.append(f"file_missing:{book['slug']}")
            continue
        if file_sha256(pdf) != book["sha256"]:
            problems.append(f"file_hash:{book['slug']}")
            continue
        doc = fitz.open(pdf)
        try:
            for entry in book["pages"]:
                ref = extract_reference(doc[entry["page"] - 1])
                if text_sha256(ref) != entry["reference_sha256"]:
                    problems.append(f"reference_digest:{book['slug']}:p{entry['page']}")
                else:
                    references[page_key(book["slug"], entry["page"])] = ref
        finally:
            doc.close()
    manifest_path = Path(work_dir) / "build-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        problems.append("build_missing")
        return problems, references
    if manifest.get("page_set_sha256") != page_set_sha:
        problems.append("build_page_set_mismatch")
        return problems, references
    for book in page_set["books"]:
        for entry in book["pages"]:
            key = page_key(book["slug"], entry["page"])
            meta = manifest.get("pages", {}).get(key)
            path = degraded_path(work_dir, book["slug"], entry["page"])
            if not meta or not path.is_file():
                problems.append(f"degraded_missing:{key}")
            elif file_sha256(path) != meta.get("pdf_sha256"):
                problems.append(f"degraded_hash:{key}")
    return problems, references


def build_items(page_set: dict, archive_dir: Path, work_dir: Path, references: dict[str, str]) -> list[Item]:
    items: list[Item] = []
    for book in page_set["books"]:
        for entry in book["pages"]:
            key = page_key(book["slug"], entry["page"])
            ref = references.get(key, "")
            items.append(Item(book["book"], book["slug"], entry["page"], "clean",
                              Path(archive_dir) / book["file"], entry["page"], ref))
            items.append(Item(book["book"], book["slug"], entry["page"], "degraded",
                              degraded_path(work_dir, book["slug"], entry["page"]), 1, ref))
    return items


# =========================================================================== the production OCR call
@dataclass
class OcrOutcome:
    text: str | None  # the page text as production returns it; None when the page failed
    failure_class: str | None = None
    provider_resolved: dict = field(default_factory=dict)


OcrFn = Callable[[Path, int, TargetConfig, int], OcrOutcome]


@contextmanager
def arm_env(cfg: TargetConfig, n_ctx: int) -> Iterator[None]:
    """Set this process's environment for one arm's OCR call, then restore it.

    The OCR runs in-process (``local_vlm_ocr``), so the shared pins (``pins.pinned_env``) are applied to
    ``os.environ`` for the duration: the vision routing is set to this arm's explicit values, every cloud key
    and paid switch is blanked (``EBOOK_OCR_PROVIDER`` is set to ``local``), and the call log's job kind is
    ``measurement``. Values are set, never deleted: an existing value, even an empty one, beats ``.env`` under
    ``load_dotenv(override=False)``.
    """
    pins = _pins.pinned_env(
        {}, text=False, vision=True, cloud=True, job_kind=JOB_KIND,
        overrides={"LOCAL_LLM_BASE_URL": cfg.base_url, "LOCAL_LLM_VISION_MODEL": cfg.model,
                   "LOCAL_LLM_N_CTX": str(n_ctx), "EBOOK_OCR_PROVIDER": "local"},
    )
    saved = {k: os.environ.get(k) for k in pins}
    os.environ.update(pins)
    try:
        yield
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def production_ocr(pdf: Path, page: int, cfg: TargetConfig, n_ctx: int) -> OcrOutcome:
    """One page through ``local_vlm_ocr._local_pages`` (the production path) at the production DPI."""
    with arm_env(cfg, n_ctx):
        import local_vlm_ocr

        sink: dict[str, Any] = {}
        result = local_vlm_ocr._local_pages(
            str(pdf), [page], lambda message: logger.debug("%s", message), None, PRODUCTION_DPI,
            False, failure_sink=sink,
        )
    resolved = sink.get("provider_resolved") or (result or {}).get("provider_resolved") or {}
    if result and page in result.get("pages", {}):
        return OcrOutcome(result["pages"][page], None, resolved)
    cls = (sink.get("failure_class") or {}).get(page) or "unknown"
    return OcrOutcome(None, cls, resolved)


# =========================================================================== scoring one page
def score_page(item: Item, outcome: OcrOutcome, seconds: float) -> tuple[dict, str]:
    """Return ``(metrics_row, hypothesis_text)``. The row holds no transcription text."""
    row: dict[str, Any] = {
        "key": item.key, "book": item.book, "page": item.page, "condition": item.condition,
        "status": "", "failure_class": None, "cer": None, "reference_chars": len(item.reference),
        "hypothesis_chars": None, "hypothesis_sha256": None, "seconds": round(seconds, 3),
        "dpi_effective": outcome.provider_resolved.get("dpi_effective"),
    }
    if outcome.text is None:
        cls = outcome.failure_class or "unknown"
        if cls == "empty":  # a blank reply is a refusal to transcribe
            row.update(status="refusal", failure_class="refusal", cer=CER_CAP, hypothesis_chars=0)
        elif cls in ("truncated", "timeout"):  # kept apart from CER
            row.update(status=cls, failure_class=cls)
        else:
            row.update(status="failed", failure_class=cls)
        return row, ""
    hyp = normalise(outcome.text)
    row["hypothesis_chars"] = len(hyp)
    row["hypothesis_sha256"] = text_sha256(hyp)
    if not hyp:  # the page marker alone: the model said there was no text
        row.update(status="refusal", failure_class="refusal", cer=CER_CAP)
    else:
        row.update(status="ok", cer=round(cer(item.reference, hyp), 6))
    return row, outcome.text


# =========================================================================== running an arm
def _identity_view(ident: TargetIdentity) -> dict:
    fields = dict(ident.fields)
    path = fields.get("model_path")
    if isinstance(path, str):
        fields["model_path"] = re.split(r"[\\/]", path)[-1]
    return {"machine": ident.machine, "available": ident.available, "reason": ident.reason,
            "identity_sha": ident.identity_sha or None, "run_id": ident.run_id, "age_s": ident.age_s,
            "fields": fields}


def _n_ctx_of(ident: TargetIdentity) -> int | None:
    for key in ("context", "n_ctx"):
        value = ident.fields.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def _safe_resolved(resolved: dict) -> dict:
    keep = ("model_served", "n_ctx", "n_ctx_source", "total_slots", "probe_ok", "dpi_effective")
    return {k: resolved.get(k) for k in keep if k in resolved}


@dataclass
class RunResult:
    exit_code: int
    record: dict | None = None
    path: Path | None = None
    reason: str = ""


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _next_run_index(runs_dir: Path, arm: str, page_set_sha: str) -> int:
    count = 0
    for path in Path(runs_dir).glob(f"ocr-{arm}-*.json"):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if rec.get("page_set_sha256") == page_set_sha:
            count += 1
    return count + 1


def run_arm(
    arm: str,
    cfg: TargetConfig,
    items: list[Item],
    *,
    page_set_sha: str,
    work_dir: Path,
    ocr_fn: OcrFn,
    identity_reader: Callable[[], TargetIdentity],
    attested_by: str | None = None,
    record: bool = True,
    transcripts_name: str | None = None,
    now: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    identity_retries: int = 1,
) -> RunResult:
    """One run of one arm over ``items``. Identity is read before and after every page."""
    clock = now or (lambda: datetime.now(timezone.utc))
    started = clock()
    before = identity_reader()
    if not before.available:
        logger.error("target %s is unavailable (%s); nothing was sent", arm, before.reason)
        return RunResult(EXIT_COULD_NOT_ASSESS, reason=before.reason)
    n_ctx = _n_ctx_of(before)
    if n_ctx is None:
        logger.error("target %s reports no context window; nothing was sent", arm)
        return RunResult(EXIT_CONFIG, reason="n_ctx_unknown")

    runs_dir = Path(work_dir) / "runs"
    run_id = f"ocr-{arm}-{_stamp(started)}"
    transcripts = Path(work_dir) / "transcripts" / (transcripts_name or run_id)
    transcripts.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    resolved_last: dict = {}
    last = before
    could_not_assess: dict | None = None

    def make_record(finished_at: datetime, status: str) -> dict:
        counts = {c: {"ok": 0, "refusal": 0, "truncated": 0, "timeout": 0, "failed": 0} for c in CONDITIONS}
        for row in rows:
            counts[row["condition"]][row["status"]] += 1
        return {
            "schema": RUN_SCHEMA, "run_id": run_id, "arm": arm, "job_kind": JOB_KIND, "status": status,
            "run_index": _next_run_index(runs_dir, arm, page_set_sha) if record else None,
            "started_utc": _iso(started), "finished_utc": _iso(finished_at),
            "page_set_sha256": page_set_sha, "pages_expected": len(items),
            "target": {"name": arm, "base_url": cfg.base_url, "model": cfg.model, "n_ctx_from_identity": n_ctx,
                       "production_dpi_requested": PRODUCTION_DPI},
            "provider_resolved": resolved_last,
            "identity_before": _identity_view(before), "identity_last": _identity_view(last),
            "quiet_attested": ({"by": attested_by, "utc": _iso(started)} if attested_by else None),
            "could_not_assess": could_not_assess,
            "counts": counts,
            "pages": rows,
        }

    try:
        for item in items:
            t0 = time.monotonic()
            try:
                outcome = ocr_fn(item.pdf, item.pdf_page, cfg, n_ctx)
            except Exception as exc:  # noqa: BLE001 - a page-level fault is a failed page, by class name
                from local_vlm_ocr import classify_page_failure

                outcome = OcrOutcome(None, classify_page_failure(exc), {})
            seconds = time.monotonic() - t0
            after = identity_reader()
            attempts = 0
            while not after.available and attempts < identity_retries:
                attempts += 1
                sleep(3.0)
                after = identity_reader()
            if not same_build(last, after):
                if not after.available:
                    field_name = f"unavailable:{after.reason}"
                elif last.identity_sha != after.identity_sha:
                    field_name = "identity_sha"
                else:
                    field_name = "run_id"
                could_not_assess = {"field": field_name, "after_page": item.key, "after_condition": item.condition}
                logger.error("identity changed during the run (%s); stopping", field_name)
                break
            row, hypothesis = score_page(item, outcome, seconds)
            rows.append(row)
            if outcome.provider_resolved:
                resolved_last = _safe_resolved(outcome.provider_resolved)
            (transcripts / f"{item.name}.txt").write_text(hypothesis, encoding="utf-8")
            logger.info("%s %s %s status=%s cer=%s", arm, item.key, item.condition, row["status"], row["cer"])
            last = after
    except BaseException as exc:
        # A crash or Ctrl-C still leaves evidence: the attempt is recorded as "interrupted". It counts as an
        # attempt, and ``report`` treats it as not complete, so a failed run cannot be silently re-run.
        if record:
            partial = make_record(clock(), "interrupted")
            partial["interrupted_by"] = type(exc).__name__
            try:
                write_json(runs_dir / f"{run_id}.json", partial)
            except OSError:
                logger.error("could not write the interrupted run record for %s", run_id)
        raise

    finished = clock()
    status = "could_not_assess" if could_not_assess else (
        "complete" if len(rows) == len(items) else "incomplete")
    run_record = make_record(finished, status)
    path = None
    if record:
        path = runs_dir / f"{run_id}.json"
        write_json(path, run_record)
    exit_code = EXIT_COULD_NOT_ASSESS if could_not_assess else EXIT_OK
    return RunResult(exit_code, run_record, path, "could_not_assess" if could_not_assess else "")


# =========================================================================== report
def load_run(path: Path) -> dict:
    try:
        rec = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BenchError("run_unreadable", str(path)) from None
    if not isinstance(rec, dict) or rec.get("schema") != RUN_SCHEMA:
        raise BenchError("run_invalid", str(path))
    return rec


def latest_two_runs(runs_dir: Path, arm: str, page_set_sha: str) -> list[Path]:
    found = []
    for path in Path(runs_dir).glob(f"ocr-{arm}-*.json"):
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if rec.get("page_set_sha256") == page_set_sha and rec.get("arm") == arm:
            found.append((rec.get("started_utc", ""), path.name, path))
    found.sort()
    return [p for _s, _n, p in found[-2:]]


def _same_serving_build(a: dict, b: dict) -> bool:
    ia, ib = a["identity_before"], b["identity_before"]
    if not ia.get("identity_sha") or ia.get("identity_sha") != ib.get("identity_sha"):
        return False
    if a["arm"] == "spark":
        return bool(ia.get("run_id")) and ia.get("run_id") == ib.get("run_id")
    return True


def run_to_run(run1: dict, run2: dict) -> dict:
    """An arm's own run-to-run difference on the degraded and clean pages."""
    out = {}
    for condition in CONDITIONS:
        p1 = {p["key"]: p for p in run1["pages"] if p["condition"] == condition}
        p2 = {p["key"]: p for p in run2["pages"] if p["condition"] == condition}
        common = sorted(set(p1) & set(p2))
        deltas = [abs(p1[k]["cer"] - p2[k]["cer"]) for k in common
                  if p1[k]["cer"] is not None and p2[k]["cer"] is not None]
        same_text = sum(1 for k in common if p1[k]["hypothesis_sha256"] and
                        p1[k]["hypothesis_sha256"] == p2[k]["hypothesis_sha256"])
        out[condition] = {
            "pages_compared": len(common),
            "mean_abs_cer_diff_pp": round(sum(deltas) / len(deltas) * 100.0, 4) if deltas else None,
            "max_abs_cer_diff_pp": round(max(deltas) * 100.0, 4) if deltas else None,
            "identical_transcriptions": same_text,
        }
    return out


def _confound_line(r_run: dict, s_run: dict) -> str:
    def desc(run: dict) -> str:
        res = run.get("provider_resolved") or {}
        return (f"{res.get('model_served') or run['target']['model']} "
                f"(n_ctx {res.get('n_ctx')}, {res.get('dpi_effective')} DPI)")
    return (f"Confound: the arms are different served models and production DPIs, not the same model on "
            f"different hardware. R9700: {desc(r_run)}. Spark: {desc(s_run)}.")


SIMULATED_SCAN_LIMIT = (
    "Limit: the degraded pages are simulated scans of born-digital pages (seeded skew, blur, noise, JPEG). "
    "Real scans (stains, bleed-through, warped spines, unusual typefaces) may behave differently."
)


def build_report(page_set: dict, page_set_sha: str, runs: dict[str, list[dict]], stamp: str) -> dict:
    """Pure: run records in, report dict out. ``runs`` maps arm to its two run records, in order."""
    margin = page_set["r3_margin"]
    r_runs, s_runs = runs["r9700"], runs["spark"]
    problems: list[str] = []
    if len(r_runs) != 2 or len(s_runs) != 2:
        problems.append("need_two_runs_per_arm")
    for arm, arm_runs in (("r9700", r_runs), ("spark", s_runs)):
        for rec in arm_runs:
            if rec.get("arm") != arm:  # a record given under the wrong arm (``--r9700``/``--spark`` swapped)
                problems.append(f"wrong_arm:{rec['run_id']}")
    run_ids = [rec["run_id"] for rec in r_runs + s_runs]
    problems += [f"duplicate_run:{rid}" for rid in sorted({r for r in run_ids if run_ids.count(r) > 1})]
    for rec in r_runs + s_runs:
        if rec["page_set_sha256"] != page_set_sha:
            problems.append(f"page_set_mismatch:{rec['run_id']}")
        if rec["status"] != "complete":
            problems.append(f"{rec['status']}:{rec['run_id']}")
    stable = True
    if not problems:
        for arm_runs in (r_runs, s_runs):
            if not _same_serving_build(arm_runs[0], arm_runs[1]):
                stable = False
                problems.append(f"served_build_changed_between_runs:{arm_runs[0]['arm']}")
    pairs: list[dict] = []
    judgements: list[dict] = []
    if len(r_runs) == 2 and len(s_runs) == 2:
        for index in (0, 1):
            deg = pair_condition(s_runs[index], r_runs[index], "degraded", margin)
            clean = pair_condition(s_runs[index], r_runs[index], "clean", margin)
            judged = judge_pair(deg, margin)
            if s_runs[index]["status"] != "complete" or r_runs[index]["status"] != "complete":
                judged = {"status": "could_not_assess", "reason": "run_not_complete", "checks": {}}
            judgements.append(judged)
            pairs.append({"pair": index + 1, "spark_run": s_runs[index]["run_id"],
                          "r9700_run": r_runs[index]["run_id"], "degraded": deg, "judgement": judged,
                          "clean_for_reference": clean})
    verdict = overall_verdict(judgements, stable and not problems)
    noise = {}
    if len(r_runs) == 2 and len(s_runs) == 2:
        noise = {"r9700": run_to_run(*r_runs), "spark": run_to_run(*s_runs)}
    report = {
        "schema": REPORT_SCHEMA, "ticket": "EB-406", "stamp": stamp, "verdict": verdict,
        "problems": problems, "page_set_sha256": page_set_sha, "margin": margin,
        "pairs": pairs, "run_to_run": noise,
        "identities": {
            arm: {"run1": rs[0]["identity_before"] if rs else None,
                  "run2": rs[1]["identity_before"] if len(rs) > 1 else None}
            for arm, rs in runs.items()
        },
        "quiet_attested": [r.get("quiet_attested") for r in s_runs],
        "confound": _confound_line(r_runs[0], s_runs[0]) if r_runs and s_runs else "",
        "simulated_scan_limit": SIMULATED_SCAN_LIMIT,
        "pages": {"books": len(page_set["books"]), "per_condition": page_set.get("page_count")},
        "runs": {arm: [r["run_id"] for r in rs] for arm, rs in runs.items()},
        "counts": {arm: [r["counts"] for r in rs] for arm, rs in runs.items()},
    }
    return report


def render_report_markdown(report: dict) -> str:
    m = report["margin"]
    lines = [
        "# R3 OCR bench on degraded pages: Spark against R9700", "",
        f"**Verdict: {report['verdict']}**", "",
        f"- report stamp: {report['stamp']}",
        f"- page set sha256: {report['page_set_sha256']}",
        f"- pages: {report['pages']['per_condition']} per condition, {report['pages']['books']} books",
        f"- runs: R9700 {', '.join(report['runs']['r9700']) or '-'}; Spark {', '.join(report['runs']['spark']) or '-'}",
    ]
    if report["problems"]:
        lines += ["", "Problems: " + "; ".join(report["problems"])]
    lines += ["", m["text"], ""]
    for pair in report["pairs"]:
        d, j = pair["degraded"], pair["judgement"]
        lines += [
            f"## Pair {pair['pair']} (degraded pages): {j['status']}", "",
            f"- pages paired: {d['pages_paired']} (unpaired: {d['pages_unpaired']})",
            f"- mean paired CER difference (Spark minus R9700): {d['mean_diff_pp']} pp; "
            f"95% upper bound {d['upper_bound_pp']} pp (limit +{m['mean_diff_upper_bound_pp']})",
            f"- pages where Spark exceeds R9700 by more than {m['tail_points']} points: {d['tail_pages']} "
            f"(limit {m['tail_max_pages']})",
            f"- failed pages: Spark {d['spark_failures']['total']} "
            f"(refusal {d['spark_failures']['refusal']}, truncated {d['spark_failures']['truncated']}, "
            f"timeout {d['spark_failures']['timeout']}, other {d['spark_failures']['failed']}); "
            f"R9700 {d['r9700_failures']['total']} "
            f"(refusal {d['r9700_failures']['refusal']}, truncated {d['r9700_failures']['truncated']}, "
            f"timeout {d['r9700_failures']['timeout']}, other {d['r9700_failures']['failed']}); "
            f"limit R9700 + {m['failure_slack']}",
            f"- checks: {json.dumps(j['checks'], sort_keys=True)}", "",
        ]
    if report["run_to_run"]:
        lines += ["## Each arm's own run-to-run difference", ""]
        for arm in ("r9700", "spark"):
            for cond, v in report["run_to_run"][arm].items():
                lines.append(f"- {arm}, {cond}: {v['pages_compared']} pages, mean abs CER difference "
                             f"{v['mean_abs_cer_diff_pp']} pp, max {v['max_abs_cer_diff_pp']} pp, "
                             f"identical transcriptions {v['identical_transcriptions']}")
        lines.append("")
    if report["pairs"]:
        lines += ["## Clean pages, for reference only (not part of the verdict)", ""]
        for pair in report["pairs"]:
            c = pair["clean_for_reference"]
            lines.append(f"- pair {pair['pair']}: {c['pages_paired']} pages paired, mean difference "
                         f"{c['mean_diff_pp']} pp, upper bound {c['upper_bound_pp']} pp, tail pages "
                         f"{c['tail_pages']}, failed pages Spark {c['spark_failures']['total']} / "
                         f"R9700 {c['r9700_failures']['total']}")
        lines.append("")
    lines += ["## Identities", ""]
    for arm in ("r9700", "spark"):
        ids = report["identities"][arm]
        for label in ("run1", "run2"):
            ident = ids[label]
            if ident:
                lines.append(f"- {arm} {label}: hash {ident['identity_sha']}, run id {ident['run_id']}")
    for att in report["quiet_attested"]:
        if att:
            lines.append(f"- Spark quiet window attested by {att['by']} at {att['utc']}")
    lines += ["", report["confound"], "", report["simulated_scan_limit"], "",
              "Transcriptions are not in this report: only counts and metrics.", ""]
    return "\n".join(lines)


# =========================================================================== clean
def clean_work_dir(work_dir: Path, keep_runs: bool = False) -> list[str]:
    """Delete the raw outputs this tool owns under ``work_dir``. Returns what was removed."""
    removed: list[str] = []
    work_dir = Path(work_dir)
    targets = ["degraded", "transcripts", "samples"] + ([] if keep_runs else ["runs"])
    for name in targets:
        path = work_dir / name
        if path.is_dir():
            shutil.rmtree(path)
            removed.append(name)
    manifest = work_dir / "build-manifest.json"
    if manifest.is_file():
        manifest.unlink()
        removed.append("build-manifest.json")
    return removed


# =========================================================================== sample
def select_sample_items(items: list[Item], count: int) -> list[Item]:
    """The first drawn page of each of the first ``count`` books, clean and degraded."""
    first_page: dict[str, int] = {}
    for item in items:  # items are in book, page order
        first_page.setdefault(item.slug, item.page)
    slugs = list(first_page)[:count]
    return [it for it in items if it.slug in slugs and it.page == first_page[it.slug]]


def write_sample_files(result: RunResult, items: list[Item], work_dir: Path, name: str) -> Path:
    """Human-readable sample: reference, transcription and metrics side by side, all local."""
    out = Path(work_dir) / "samples" / name
    out.mkdir(parents=True, exist_ok=True)
    transcripts = Path(work_dir) / "transcripts" / name
    by_key = {(r["key"], r["condition"]): r for r in (result.record or {}).get("pages", [])}
    for item in items:
        row = by_key.get((item.key, item.condition))
        if row is None:
            continue
        stem = out / item.name
        stem.with_suffix(".reference.txt").write_text(item.reference, encoding="utf-8")
        hyp = transcripts / f"{item.name}.txt"
        stem.with_suffix(".transcription.txt").write_text(
            hyp.read_text(encoding="utf-8") if hyp.is_file() else "", encoding="utf-8")
        stem.with_suffix(".metrics.json").write_text(json.dumps(row, indent=2, sort_keys=True) + "\n",
                                                     encoding="utf-8")
    return out


# =========================================================================== cli
class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # exit 3, not argparse's 2 (2 means "could not assess" here)
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        raise SystemExit(EXIT_CONFIG)


def _epilog() -> str:
    return (
        "exit codes:\n"
        "  0  ok (report: verdict 'no worse')\n"
        "  1  report verdict 'worse'\n"
        "  2  could not assess (target unavailable, identity changed during a run, or report verdict "
        "'could not tell')\n"
        "  3  configuration, argument or refusal (page set does not match the files on disk, spark run "
        "without --quiet-attested-by, ...)\n"
        "\n"
        "stdout: exactly one JSON line per command, {\"event\": \"<command>_finished\", ..., \"exit_code\"}.\n"
        "\n"
        "typical order: draw, build, sample (read it), freeze (commit the page set), then run r9700, run "
        "spark, run r9700, run spark, report, record the verdict, clean.\n"
    )


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(description="EB-403 R3: OCR bench on degraded pages, Spark against R9700.",
                epilog=_epilog(), formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True, parser_class=_Parser)

    def common(sp: argparse.ArgumentParser, *, page_set: bool = True, work: bool = True, archive: bool = True) -> None:
        if page_set:
            sp.add_argument("--page-set", default=str(DEFAULT_PAGE_SET),
                            help="page set file (default data/batch_reports/eb403-spark/ocr-page-set.json)")
        if work:
            sp.add_argument("--work-dir", default=None,
                            help="raw outputs folder (default %%LOCALAPPDATA%%\\EbookAutomation\\eb403\\ocr)")
        if archive:
            sp.add_argument("--archive-dir", default=None, help="source PDFs (default $ARCHIVE_DIR or archive/)")

    d = sub.add_parser("draw", help="draw the page set and write it (the freeze)")
    common(d, work=False)
    d.add_argument("--baselines", default=str(DEFAULT_BASELINES))
    d.add_argument("--seed", type=int, default=DRAW_SEED)
    d.add_argument("--pages-per-book", type=int, default=PAGES_PER_BOOK)
    d.add_argument("--allow-missing", action="store_true", help="draw even if a baseline PDF is not in the archive")
    d.add_argument("--force", action="store_true", help="overwrite an existing page set (it is the freeze)")

    b = sub.add_parser("build", help="render and degrade the drawn pages into one-page image-only PDFs")
    common(b)

    for name, helptext in (("run", "one run of one arm over every page"),
                           ("sample", "a small raw sample for a person to read")):
        r = sub.add_parser(name, help=helptext)
        common(r)
        r.add_argument("--arm", required=True, choices=ARMS)
        r.add_argument("--settings", default=str(DEFAULT_SETTINGS))
        r.add_argument("--quiet-attested-by", default=None, metavar="NAME",
                       help="required for --arm spark in 'run': the person attesting that nothing else is "
                            "using the Spark (recorded with the time)")
        if name == "sample":
            r.add_argument("--count", type=int, default=SAMPLE_PAGES, help="books sampled (default 2)")

    rep = sub.add_parser("report", help="apply the frozen margin and write ocr-<stamp>.md/.json")
    common(rep, archive=False)
    rep.add_argument("--r9700", nargs=2, metavar=("RUN1", "RUN2"), help="run records (default: latest two)")
    rep.add_argument("--spark", nargs=2, metavar=("RUN1", "RUN2"), help="run records (default: latest two)")
    rep.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))

    c = sub.add_parser("clean", help="delete the raw outputs under the work folder")
    common(c, page_set=False, archive=False)
    c.add_argument("--keep-runs", action="store_true", help="keep the run records (metrics only)")
    return p


def _resolve(path_text: str | Path) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else REPO_ROOT / path


def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, sort_keys=True) + "\n")
    sys.stdout.flush()


def _finish(command: str, code: int, **extra: Any) -> int:
    _emit({"event": f"{command}_finished", "exit_code": code, **extra})
    return code


def _refuse(command: str, code: str, message: str = "") -> int:
    logger.error("%s refused: %s%s", command, code, f" ({message})" if message else "")
    return _finish(command, EXIT_CONFIG, reason=code, outcome="refused")


def _cmd_draw(args) -> int:
    archive = Path(args.archive_dir) if args.archive_dir else default_archive_dir()
    if not archive.is_dir():
        return _refuse("draw", "archive_missing")
    out = _resolve(args.page_set)
    if out.exists() and not args.force:  # the drawn page set is the freeze; redrawing it is deliberate
        return _refuse("draw", "page_set_exists", f"{out} exists; pass --force to redraw it")
    page_set = draw_page_set(_resolve(args.baselines), archive, seed=args.seed,
                             pages_per_book=args.pages_per_book, allow_missing=args.allow_missing)
    write_json(out, page_set)
    return _finish("draw", EXIT_OK, page_set=str(out), books=len(page_set["books"]),
                   pages=page_set["page_count"], exclusions=page_set["exclusions_total"],
                   books_missing=page_set["books_missing"], page_set_sha256=file_sha256(out))


def _cmd_build(args) -> int:
    page_set, sha = load_page_set(_resolve(args.page_set))
    archive = Path(args.archive_dir) if args.archive_dir else default_archive_dir()
    work = Path(args.work_dir) if args.work_dir else default_work_dir()
    manifest = build_degraded(page_set, sha, archive, work)
    return _finish("build", EXIT_OK, work_dir=str(work), pages=len(manifest["pages"]), page_set_sha256=sha)


def _prepare_run(args, command: str) -> tuple[dict, str, Path, Path, list[Item]]:
    page_set, sha = load_page_set(_resolve(args.page_set))
    archive = Path(args.archive_dir) if args.archive_dir else default_archive_dir()
    work = Path(args.work_dir) if args.work_dir else default_work_dir()
    problems, references = verify_page_set(page_set, sha, archive, work)
    if problems:
        raise BenchError("page_set_mismatch", ", ".join(problems[:8]))
    return page_set, sha, archive, work, build_items(page_set, archive, work, references)


def _cmd_run_or_sample(args, *, ocr_fn, identity_reader, targets) -> int:
    command = args.command
    if command == "run" and args.arm == "spark" and not (args.quiet_attested_by or "").strip():
        return _refuse(command, "quiet_attestation_required",
                       "the Spark tunnel exposes no running-request field; pass --quiet-attested-by NAME")
    page_set, sha, archive, work, items = _prepare_run(args, command)
    if targets is None:
        try:
            targets = load_targets_from_file(_resolve(args.settings))
        except TargetConfigError as exc:
            return _refuse(command, "settings_invalid", str(exc))
    cfg = targets[args.arm]
    reader = identity_reader or (lambda s=make_session(): read_identity(args.arm, targets, session=s))
    fn = ocr_fn or production_ocr
    attested = (args.quiet_attested_by or "").strip() or None
    if command == "sample":
        items = select_sample_items(items, max(1, args.count))
    name = None
    if command == "sample":
        name = f"sample-{args.arm}-{_stamp(datetime.now(timezone.utc))}"
    result = run_arm(args.arm, cfg, items, page_set_sha=sha, work_dir=work, ocr_fn=fn, identity_reader=reader,
                     attested_by=attested, record=(command == "run"), transcripts_name=name)
    extra: dict[str, Any] = {"arm": args.arm, "reason": result.reason}
    if result.record:
        extra.update(run_id=result.record["run_id"], status=result.record["status"],
                     counts=result.record["counts"], pages=len(result.record["pages"]),
                     run_path=str(result.path) if result.path else None)
    if command == "sample" and result.record:
        extra["sample_dir"] = str(write_sample_files(result, items, work, name))
    return _finish(command, result.exit_code, **extra)


def _cmd_report(args) -> int:
    page_set, sha = load_page_set(_resolve(args.page_set))
    work = Path(args.work_dir) if args.work_dir else default_work_dir()
    runs: dict[str, list[dict]] = {}
    for arm in ARMS:
        chosen = getattr(args, arm)
        paths = [Path(p) for p in chosen] if chosen else latest_two_runs(work / "runs", arm, sha)
        runs[arm] = [load_run(p) for p in paths]
    stamp = _stamp(datetime.now(timezone.utc))
    report = build_report(page_set, sha, runs, stamp)
    out_dir = _resolve(args.out_dir)
    write_json(out_dir / f"ocr-{stamp}.json", report)
    (out_dir / f"ocr-{stamp}.md").write_text(render_report_markdown(report), encoding="utf-8")
    code = {"no worse": EXIT_OK, "worse": EXIT_WORSE}.get(report["verdict"], EXIT_COULD_NOT_ASSESS)
    return _finish("report", code, verdict=report["verdict"], problems=report["problems"],
                   json_path=str(out_dir / f"ocr-{stamp}.json"), md_path=str(out_dir / f"ocr-{stamp}.md"))


def _cmd_clean(args) -> int:
    work = Path(args.work_dir) if args.work_dir else default_work_dir()
    removed = clean_work_dir(work, keep_runs=args.keep_runs)
    return _finish("clean", EXIT_OK, work_dir=str(work), removed=removed)


def main(
    argv: list[str] | None = None,
    *,
    ocr_fn: OcrFn | None = None,
    identity_reader: Callable[[], TargetIdentity] | None = None,
    targets: dict[str, TargetConfig] | None = None,
) -> int:
    """CLI entry. The keyword hooks exist for tests; nothing in a real run passes them."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "draw":
            return _cmd_draw(args)
        if args.command == "build":
            return _cmd_build(args)
        if args.command in ("run", "sample"):
            return _cmd_run_or_sample(args, ocr_fn=ocr_fn, identity_reader=identity_reader, targets=targets)
        if args.command == "report":
            return _cmd_report(args)
        return _cmd_clean(args)
    except BenchError as exc:
        return _refuse(args.command, exc.code, str(exc) if str(exc) != exc.code else "")
    except Exception as exc:  # noqa: BLE001 - CLI boundary: the class name only
        logger.error("%s failed (%s)", args.command, type(exc).__name__)
        return _finish(args.command, EXIT_CONFIG, reason=f"exception:{type(exc).__name__}", outcome="error")


if __name__ == "__main__":
    sys.exit(main())
