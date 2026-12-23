"""EB-494: the rules that decide whether scans with one kind of hidden text layer go to whole-book OCR by default.

Wrong words (E), chapters found (F), linked notes (N), the margins and the verdict table are EB-420's, from the frozen
``text_layer_judge.py``. New here (plan: docs/plans/2026-12-23-001-feat-eb494-hidden-layer-routing-new-draw-plan.md):

- P counts false headings only. ``extra_headings`` gives the headings EB-420's P counted; ``sample`` draws twelve of a
  route; a judge who does not know the route compares them with the page; P is the count times the share that is no
  printed heading (``false_headings``).
- Each kind of hidden layer (set in one font, or in several) gets its own answer from its three books (``kind_answer``).

``hidden_layer_bench.py`` seals the digest of this file and of ``text_layer_judge.py`` before the first scored run.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from itertools import combinations_with_replacement

import text_layer_judge as judge

KINDS = ("one_font", "several_fonts")
BOOKS_PER_KIND = 3
PER_ROUTE = 12
HEADING_ANSWERS = ("heading", "running_head", "title_matter", "other", "not_on_page")
KIND_ANSWERS = ("route", "leave", "open")
_SIDES = {"ocr_better": "ocr", "ocr_structure_only": "ocr", "text_better": "text", "text_structure_only": "text",
          "mixed": "text", "no_clear_difference": "none", "could_not_assess": "open"}
_MARK = re.compile(r'id="page_(\d+)"|<h([1-3])\b[^>]*>(.*?)</h\2\s*>', re.IGNORECASE | re.DOTALL)


def digest(*parts: object) -> str:
    return hashlib.sha256(":".join(str(p) for p in parts).encode("utf-8")).hexdigest()


def extra_headings(html: str, entries: list[str], similarity: float) -> list[dict]:
    """Every h1 to h3 left after each contents entry has taken its first match, with the page mark before it."""
    heads = judge.headings(html)
    pages, page = [], None
    for match in _MARK.finditer(html):
        if match.group(1):
            page = int(match.group(1))
        else:
            pages.append(page)
    if len(pages) != len(heads):
        raise ValueError(f"{len(pages)} headings with a page, the judge reads {len(heads)}")
    used: set[int] = set()
    for entry in entries:
        for i, (_, text) in enumerate(heads):
            if i not in used and judge.heading_matches(text, entry, similarity):
                used.add(i)
                break
    return [{"index": i, "level": level, "text": text, "page": pages[i]}
            for i, (level, text) in enumerate(heads) if i not in used]


def sample(extra: Iterable[Mapping], book_id: str, route: str) -> list[dict]:
    """The headings of a route that are compared with the page: up to twelve, chosen by digest."""
    return sorted((dict(h) for h in extra), key=lambda h: digest("eb494-headings", book_id, route, h["index"]))[:PER_ROUTE]


def false_headings(extra: int | None, answers: Iterable[str] | None) -> float | None:
    """P: the extra headings times the share of the judged ones that is no printed heading. None while unjudged."""
    if extra == 0:
        return 0.0
    if extra is None or answers is None:
        return None
    answers = list(answers)
    if len(answers) != min(extra, PER_ROUTE) or not set(answers) <= set(HEADING_ANSWERS):
        raise ValueError("one answer is needed for each heading of the sample")
    return extra * sum(a != "heading" for a in answers) / len(answers)


def book_verdict(ocr: Mapping, text: Mapping, false: Mapping[str, float | None], marks: Mapping) -> dict:
    """EB-420's verdict table with P as the false headings (``{"ocr": ..., "text": ...}``)."""
    return judge.book_verdict({**ocr, "P": false["ocr"]}, {**text, "P": false["text"]}, marks)


def side(verdict: str) -> str:
    """Which route a verdict puts ahead: ``ocr``, ``text`` (mixed included), ``none``, or ``open``."""
    return _SIDES[verdict]


def kind_answer(sides: Iterable[str]) -> str:
    """``leave`` when the text layer is ahead in one book or nothing is clearly better in two; ``route`` when OCR is
    ahead in all three; else ``open``, and the routing stays as it is."""
    sides = list(sides)
    if "text" in sides or sides.count("none") >= 2:
        return "leave"
    if sides.count("ocr") == len(sides) == BOOKS_PER_KIND:
        return "route"
    return "open"


def possible_answers(sides: Iterable[str], pending: int) -> list[str]:
    """The answers a kind can still get whatever ``pending`` more books show."""
    sides = list(sides)
    found = {kind_answer(sides + list(more)) for more in combinations_with_replacement(("ocr", "text", "none"), pending)}
    return [a for a in KIND_ANSWERS if a in found]
