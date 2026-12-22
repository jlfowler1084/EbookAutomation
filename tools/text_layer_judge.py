"""EB-420: the judging code of the text-layer bench: what counts, and how a book and a run are judged.

Everything that decides a verdict lives in this file and nowhere else, so ``draw --freeze`` can seal it with one
digest (``text_layer_bench.judging_code_sha256``): the normalisation, the heading matcher, the note counter, the
aligner, the measures and the verdict function. A change here after the freeze needs a new dated freeze and an
entry in ``data/batch_reports/eb420-text-layer/deviations.md`` naming both digests.

It reads no file and asks no model: callers pass text and numbers in, and get numbers and fixed codes back.
Plan: ``docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md``.
"""
from __future__ import annotations

import html as html_lib
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import combinations_with_replacement
from typing import Any, NamedTuple

# =========================================================================== normalisation
# Both sides get the same rules: case, punctuation (curly quotes and apostrophes included) and ligatures do not
# matter, a word broken at a printed line end by a hyphen is one word, and spelling is never corrected. A route's
# HTML is first read as a reader sees it (html_text): tags and line breaks are spaces, and a note mark is not a word.
_APOSTROPHES = re.compile("['’ʼ`‘]")
_LINE_END_HYPHEN = re.compile(r"(\w)[-‐‑]\s*\n\s*(\w)")
_WORD = re.compile(r"[^\W_]+")


def words(text: str) -> list[str]:
    """The words of a text after the frozen normalisation (NFKC, casefold, line-end hyphens joined)."""
    text = unicodedata.normalize("NFKC", text or "").replace("­", "")
    text = _LINE_END_HYPHEN.sub(r"\1\2", text)
    text = _APOSTROPHES.sub("", text.casefold())
    return _WORD.findall(text)


_HIDDEN = re.compile(r"<(head|style|script)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
_SUP = re.compile(r"<sup\b.*?</sup\s*>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]*>")
_SPACE = re.compile(r"\s+")


def html_text(html: str) -> str:
    """The text a reader sees: no head, style or script, no note marks (``<sup>``), tags and line breaks as spaces."""
    text = _SUP.sub(" ", _HIDDEN.sub(" ", html or ""))
    return _SPACE.sub(" ", html_lib.unescape(_TAG.sub(" ", text))).strip()


# =========================================================================== headings (F and P)
_HEADING = re.compile(r"<h([123])\b[^>]*>(.*?)</h\1\s*>", re.IGNORECASE | re.DOTALL)
_LABEL_KINDS = frozenset(("chapter", "chap", "part", "book", "section", "sect", "lecture", "letter", "volume", "vol",
                          "canto", "article", "question", "lesson", "sermon", "appendix"))
_NUMBER_WORDS = {w: i for i, w in enumerate(
    ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
     "seventeen eighteen nineteen twenty").split())}
_NUMBER_WORDS.update({"thirty": 30, "forty": 40, "fifty": 50})
_ROMAN = re.compile(r"^m{0,4}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$")
_ROMAN_VALUES = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
_BARE_NUMBER = re.compile(r"^\s*(?:[ivxlcdm]+\s*[.:)\]]|\d+\s*[.:)\]]?\s)", re.IGNORECASE)


def headings(html: str) -> list[tuple[int, str]]:
    """The ``h1`` to ``h3`` headings in order, as (level, text); a heading over two lines is one heading."""
    out = []
    for level, inner in _HEADING.findall(html or ""):
        text = _SPACE.sub(" ", html_lib.unescape(_TAG.sub(" ", inner))).strip()
        out.append((int(level), text))
    return out


def _number(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    if token in _NUMBER_WORDS:
        return _NUMBER_WORDS[token]
    if token and _ROMAN.match(token):
        values = [_ROMAN_VALUES[c] for c in token]
        return sum(-v if i + 1 < len(values) and v < values[i + 1] else v for i, v in enumerate(values))
    return None


class _Key(NamedTuple):
    full: str
    kind: str | None
    number: int | None
    rest: str


@lru_cache(maxsize=65536)
def _key(text: str) -> _Key:
    """A heading or entry as matched: all its words, and its leading label (kind, number) apart from the rest."""
    tokens = words(text)
    full = " ".join(tokens)
    if len(tokens) >= 2 and tokens[0] in _LABEL_KINDS and _number(tokens[1]) is not None:
        return _Key(full, tokens[0], _number(tokens[1]), " ".join(tokens[2:]))
    if tokens and _BARE_NUMBER.match(text or "") and _number(tokens[0]) is not None:
        return _Key(full, None, _number(tokens[0]), " ".join(tokens[1:]))
    return _Key(full, None, None, full)


def _similar(a: str, b: str, similarity: float) -> bool:
    return SequenceMatcher(None, a, b, autojunk=False).ratio() >= similarity


def heading_matches(heading: str, entry: str, similarity: float) -> bool:
    """Whether a heading opens a printed contents entry: the same words once a leading label ("Chapter III.") is set
    aside, or a similarity of ``similarity`` or more. A heading that is only a label matches the entry with the same
    label; two different numbers never match."""
    h, e = _key(heading), _key(entry)
    if not h.full or not e.full:
        return False
    if h.number is not None and e.number is not None and h.number != e.number:
        return False
    if h.rest and e.rest and (h.rest == e.rest or _similar(h.rest, e.rest, similarity)):
        return True
    if h.full == e.full or _similar(h.full, e.full, similarity):
        return True
    return (not h.rest or not e.rest) and h.number is not None and h.number == e.number and (
        h.kind == e.kind or h.kind is None or e.kind is None)


def structure(html: str, entries: list[str], similarity: float) -> dict:
    """F (the share of contents entries that open an ``h1`` to ``h3``, each heading used once) and P (``h1`` and
    ``h2`` headings that match no entry). Without contents entries neither is assessed."""
    found_headings = headings(html)
    counts = {f"h{n}": sum(1 for level, _ in found_headings if level == n) for n in (1, 2, 3)}
    if not entries:
        return {"F": None, "F_found": None, "entries": 0, "P": None, "headings": counts}
    used: set[int] = set()
    found = 0
    for entry in entries:
        for i, (_, text) in enumerate(found_headings):
            if i not in used and heading_matches(text, entry, similarity):
                used.add(i)
                found += 1
                break
    false = sum(1 for level, text in found_headings
                if level <= 2 and not any(heading_matches(text, entry, similarity) for entry in entries))
    return {"F": found / len(entries), "F_found": found, "entries": len(entries), "P": false, "headings": counts}


# =========================================================================== notes (N)
_ANCHOR = re.compile(r"<a\b([^>]*)>", re.IGNORECASE)
_ID_ATTR = re.compile(r"""\bid\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_HREF_ATTR = re.compile(r"""\bhref\s*=\s*["']#([^"']+)["']""", re.IGNORECASE)
_WITH_ID = re.compile(r"""<[a-z][a-z0-9]*\b[^>]*\bid\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_BLOCK_END = re.compile(r"</(?:p|li|div|aside|section|dd|td|blockquote|h[1-6])\s*>", re.IGNORECASE)
_NOTE_SPAN = 20000


def linked_notes(html: str) -> dict:
    """N: references (an ``<a>`` with its own id and a link inside the book) whose target's block links back to
    that reference. The block runs from the target to the end of the paragraph or other block it is in, so the
    text route's ``<a id="endnote_7"></a><a href="#noteref_7">`` and the OCR route's ``<p id="footnote_fn_1"><a
    href="#noteref_fn_1">`` count alike."""
    html = html or ""
    positions: dict[str, int] = {}
    for match in _WITH_ID.finditer(html):
        positions.setdefault(match.group(1), match.start())
    references = []
    for match in _ANCHOR.finditer(html):
        own, target = _ID_ATTR.search(match.group(1)), _HREF_ATTR.search(match.group(1))
        if own and target:
            references.append((own.group(1), target.group(1)))
    linked = 0
    backs: dict[str, set[str]] = {}
    for own, target in references:
        if target not in positions:
            continue
        if target not in backs:
            start = positions[target]
            end_match = _BLOCK_END.search(html, start, start + _NOTE_SPAN)
            block = html[start:end_match.end() if end_match else start + _NOTE_SPAN]
            backs[target] = {h.group(1) for a in _ANCHOR.finditer(block) for h in [_HREF_ATTR.search(a.group(1))] if h}
        linked += own in backs[target]
    return {"N": linked, "references": len(references)}


# =========================================================================== debris
# The rules of extract_tts_text.compute_ocr_debris_density (EB-394's warning), applied to every word, not a sample.
_DEBRIS_CHARS = frozenset("{}|\\^~�\x00")
_DEBRIS_PUNCT = re.compile(r"[!?*]{3,}")
_DEBRIS_MIX = re.compile(r"[a-zA-Z][(\[{][a-zA-Z]")


def debris(text: str) -> int:
    """Tokens the extractor's debris rules call OCR garbage."""
    return sum(1 for token in (text or "").split()
               if any(c in _DEBRIS_CHARS for c in token) or _DEBRIS_PUNCT.search(token) or _DEBRIS_MIX.search(token))


# =========================================================================== the aligner (E)
_RARE_MAX = 200     # a word on more places than this does not vote for where a passage starts
_BUCKET = 10        # starts this close together are one candidate
_CANDIDATES = 5
_SEARCH_WORDS = 3
# Each matched word earns this much against an edit's cost of 1. The window's ends are free, so without a reward the
# alignment would rather drop a passage's last words (one deletion each) than cross the extra words a route put before
# them: a running header 6 words long before the last 4 words would count 4, not 6. With it, matching words after an
# insertion pull the window over the insertion unless the insertion is more than 3 times as long; a stray match far
# away (50 words on for 1 word) still loses to a deletion.
_MATCH_REWARD = 2


def index_of(tokens: list[str]) -> dict[str, list[int]]:
    """Where each word of a route's text is."""
    found: dict[str, list[int]] = {}
    for i, token in enumerate(tokens):
        found.setdefault(token, []).append(i)
    return found


def _candidates(passage: list[str], index: Mapping[str, list[int]]) -> list[int]:
    for cap in (_RARE_MAX, None):
        votes: Counter[int] = Counter()
        for i, token in enumerate(passage):
            places = index.get(token, ())
            if places and (cap is None or len(places) <= cap):
                for j in places:
                    votes[(j - i) // _BUCKET] += 1
        if votes:
            return [bucket * _BUCKET for bucket, _ in votes.most_common(_CANDIDATES)]
    return []


def _semi_global(passage: list[str], window: list[str]) -> dict:
    """Every passage word aligned to the window, which may begin and end anywhere. The path has the lowest cost (an
    edit 1, a match -_MATCH_REWARD); its substitutions, deletions (passage words the route lacks) and insertions
    (route words inside the aligned span) are the wrong words."""
    m, n = len(passage), len(window)
    previous = [0] * (n + 1)
    moves = [[0] * (n + 1) for _ in range(m + 1)]   # 0 diagonal, 1 insertion, 2 deletion
    for i in range(1, m + 1):
        current = [i] + [0] * n
        moves[i][0] = 2
        word = passage[i - 1]
        for j in range(1, n + 1):
            best, move = previous[j - 1] + (1 if word != window[j - 1] else -_MATCH_REWARD), 0
            if previous[j] + 1 < best:
                best, move = previous[j] + 1, 2
            if current[j - 1] + 1 < best:
                best, move = current[j - 1] + 1, 1
            current[j] = best
            moves[i][j] = move
        previous = current
    j = min(range(n + 1), key=lambda k: (previous[k], k))
    i, matched, subs, dels, ins = m, 0, 0, 0, 0
    while i > 0:
        move = moves[i][j]
        if move == 0:
            if passage[i - 1] == window[j - 1]:
                matched += 1
            else:
                subs += 1
            i, j = i - 1, j - 1
        elif move == 2:
            dels += 1
            i -= 1
        else:
            ins += 1
            j -= 1
    return {"matched": matched, "subs": subs, "dels": dels, "ins": ins}


def _search_words(passage: list[str], index: Mapping[str, list[int]]) -> list[str]:
    distinct = list(dict.fromkeys(passage))
    ranked = sorted(distinct, key=lambda w: (len(index.get(w, ())), -len(w), distinct.index(w)))
    return ranked[:_SEARCH_WORDS]


def align_passage(passage: list[str], route: list[str], index: Mapping[str, list[int]],
                  absent_window: float = 0.30) -> dict:
    """The passage's window in a route's words and its wrong words. Below ``absent_window`` of the passage matched,
    the passage is ``possibly_absent``: it is not scored until the judge has searched the route for
    ``search_words``."""
    m = len(passage)
    if not m:
        raise ValueError("an empty passage")
    best: dict | None = None
    slack = max(20, m)
    for start in _candidates(passage, index):
        lo, hi = max(0, start - slack), min(len(route), start + m + slack)
        result = _semi_global(passage, route[lo:hi])
        key = (-(result["matched"]), result["subs"] + result["dels"] + result["ins"])
        if best is None or key < best["key"]:
            best = {**result, "key": key}
    matched = best["matched"] if best else 0
    share = matched / m
    out: dict[str, Any] = {"words": m, "matched_share": round(share, 4)}
    if best is None or share < absent_window:
        return {**out, "status": "possibly_absent", "errors": None, "subs": None, "dels": None, "ins": None,
                "search_words": _search_words(passage, index)}
    errors = best["subs"] + best["dels"] + best["ins"]
    return {**out, "status": "aligned", "errors": errors, "subs": best["subs"], "dels": best["dels"],
            "ins": best["ins"]}


# =========================================================================== E over a book
JUDGMENTS = ("absent", "aligner_miss")
_JUDGMENT_KEY = re.compile(r"^(text|ocr):(\d+)$")


def book_accuracy(passages: Mapping[str, Iterable[Mapping]], judgments: Mapping[str, str]) -> dict:
    """E for each route: wrong words per 1,000 transcribed words over the book's passages.

    ``judgments`` holds the judge's answer for a passage the aligner could not place, keyed ``<arm>:<page>``:
    ``absent`` (the judge searched the route and it is not there: every word wrong) or ``aligner_miss`` (it is
    there: the passage is dropped for both routes). A passage still unanswered leaves that route's E open."""
    for key, value in judgments.items():
        if not _JUDGMENT_KEY.match(str(key)) or value not in JUDGMENTS:
            raise ValueError(f"not a judgment: {key!r}: {value!r}")
    excluded = sorted({int(k.split(":")[1]) for k, v in judgments.items() if v == "aligner_miss"})
    out: dict[str, Any] = {"excluded": excluded}
    for arm, items in passages.items():
        errors = total = absent = 0
        unjudged: list[int] = []
        for passage in items:
            page = int(passage["page"])
            if page in excluded:
                continue
            if passage["status"] == "aligned":
                errors += int(passage["errors"])
                total += int(passage["words"])
            elif judgments.get(f"{arm}:{page}") == "absent":
                errors += int(passage["words"])
                total += int(passage["words"])
                absent += 1
            else:
                unjudged.append(page)
        e_value = None if unjudged or not total else 1000.0 * errors / total
        out[arm] = {"E": e_value, "errors": errors, "words": total, "absent": absent, "unjudged": unjudged}
    return out


# =========================================================================== one route of a book
def per_10k(count: int, total_words: int) -> float | None:
    return None if not total_words else 10000.0 * count / total_words


def route_measures(html: str, passages: Iterable[Mapping], entries: list[str], *, similarity: float,
                   absent_window: float) -> dict:
    """Every number of one route of a book, from the HTML Calibre was given, and the alignment of each transcribed
    passage (``{"page", "text"}``) with the route's words. A possibly absent passage carries ``search_words``."""
    text = html_text(html)
    tokens = words(text)
    index = index_of(tokens)
    found = debris(text)
    aligned = [{"page": int(p["page"]), **align_passage(words(p["text"]), tokens, index, absent_window)}
               for p in sorted(passages, key=lambda p: int(p["page"]))]
    return {"body_words": len(tokens), "debris": found, "debris_per_10k": per_10k(found, len(tokens)),
            **structure(html, entries, similarity), **linked_notes(html), "passages": aligned}


_CHECK_COUNTS = ("pages", "pages_empty", "pages_failed", "pages_not_checked", "claims")


def text_check_figure(check: Mapping | None, body_words: int, max_share: float) -> dict:
    """Text-check claims per 10,000 words, from the run's ``text_check`` block. Pages failed or not checked are
    unanswered; when more than ``max_share`` of the pages with text are, the figure is not assessed."""
    if not check:
        return {"code": "not_run", "claims_per_10k": None}
    if check.get("outcome") != "ok":
        return {"code": str(check.get("code") or "could_not_assess"), "claims_per_10k": None}
    line = check.get("line") or {}
    try:
        pages, empty, failed, not_checked, claims = (int(line[k]) for k in _CHECK_COUNTS)
    except (KeyError, TypeError, ValueError):
        return {"code": "line_incomplete", "claims_per_10k": None}
    answerable, unanswered = pages - empty, failed + not_checked
    out = {"claims": claims, "pages": pages, "answerable": answerable, "unanswered": unanswered,
           "unanswered_share": unanswered / answerable if answerable > 0 else None}
    if out["unanswered_share"] is None:
        return {**out, "code": "no_text_pages", "claims_per_10k": None}
    if out["unanswered_share"] > max_share:
        return {**out, "code": "unanswered_pages", "claims_per_10k": None}
    return {**out, "code": None, "claims_per_10k": per_10k(claims, body_words)}


# =========================================================================== margins, verdicts and the classes
STRUCTURE = ("F", "P", "N")
_LOWER_IS_BETTER = frozenset(("E", "P"))
_EPS = 1e-9  # a value exactly at a mark clears it, whatever floating point makes of the arithmetic (0.7 - 0.45)
VERDICTS = ("ocr_better", "text_better", "mixed", "ocr_structure_only", "text_structure_only", "no_clear_difference",
            "could_not_assess")
CLASSES = ("could_not_assess", "keep_routing", "candidate", "bad_layers_only", "fix_structure_first", "split")
_TEXT_SIDE = ("text_better", "text_structure_only", "mixed")
REMEDIES = {"P": "EB-434", "F": "contents_headings_on_text_route", "N": "note_linking_on_text_route"}
_REMEDY_ORDER = ("P", "F", "N")


def clearly_better(measure: str, a: float, b: float, marks: Mapping) -> bool:
    """Whether ``a`` is clearly better than ``b`` on one measure: it clears the mark's difference and, where the
    mark has one, its ratio. E and P are better lower; F and N higher."""
    mark = marks[measure]
    lower = measure in _LOWER_IS_BETTER
    gain = b - a if lower else a - b
    if gain < mark["min_diff"] - _EPS:
        return False
    ratio = mark.get("ratio")
    if ratio is None:
        return True
    return a <= ratio * b + _EPS if lower else a >= ratio * b - _EPS


def compare(measure: str, ocr: float | None, text: float | None, marks: Mapping) -> str | None:
    """``"ocr"`` or ``"text"`` for the route clearly better, None for no clear difference, ``"not_assessed"`` when
    either route has no value."""
    if ocr is None or text is None:
        return "not_assessed"
    if clearly_better(measure, ocr, text, marks):
        return "ocr"
    if clearly_better(measure, text, ocr, marks):
        return "text"
    return None


def book_verdict(ocr: Mapping, text: Mapping, marks: Mapping) -> dict:
    """The verdict table for one book. Accuracy is E. Structure is clearly better for a route that is clearly better
    on at least one of F, P and N and clearly worse on none; its tags name those sub-measures."""
    parts = {m: compare(m, ocr.get(m), text.get(m), marks) for m in ("E", *STRUCTURE)}
    ocr_wins = [m for m in STRUCTURE if parts[m] == "ocr"]
    text_wins = [m for m in STRUCTURE if parts[m] == "text"]
    flags: list[str] = []
    structure, tags = None, []
    if all(parts[m] == "not_assessed" for m in STRUCTURE):
        flags.append("structure_not_assessed")
    elif ocr_wins and text_wins:
        flags.append("structure_conflict")
    elif ocr_wins:
        structure, tags = "ocr", ocr_wins
    elif text_wins:
        structure, tags = "text", text_wins
    accuracy = parts["E"]
    if accuracy == "not_assessed":
        verdict = "could_not_assess"
    elif accuracy == "ocr":
        verdict = "mixed" if structure == "text" else "ocr_better"
    elif accuracy == "text":
        verdict = "mixed" if structure == "ocr" else "text_better"
    elif structure:
        verdict = f"{structure}_structure_only"
    else:
        verdict = "no_clear_difference"
    ratio = None
    if ocr.get("body_words") is not None and text.get("body_words"):
        ratio = ocr["body_words"] / text["body_words"]
        low, high = marks["body_words_ratio"]
        if verdict != "could_not_assess" and not low - _EPS <= ratio <= high + _EPS:
            flags.append("provisional")
    return {"verdict": verdict, "tags": tags, "flags": flags, "parts": parts,
            "body_words_ratio": None if ratio is None else round(ratio, 4)}


def recommendation(books: Iterable[Mapping]) -> dict:
    """The class of the run: the first in ``CLASSES`` whose test the scored books pass. Only problem books and
    controls count; each book is ``{"role", "verdict", "tags"}``."""
    books = list(books)
    problems = [b for b in books if b.get("role") == "problem"]
    controls = [b for b in books if b.get("role") == "control"]
    scored = problems + controls

    def count(group: list[Mapping], *verdicts: str) -> int:
        return sum(1 for b in group if b["verdict"] in verdicts)

    assessable = [b for b in scored if b["verdict"] != "could_not_assess"]
    problems_ok = len(problems) - count(problems, "could_not_assess")
    controls_ok = len(controls) - count(controls, "could_not_assess")
    text_side = count(scored, *_TEXT_SIDE)
    structure_only = count(assessable, "ocr_structure_only")
    if problems_ok < 3 or controls_ok < 2:
        cls = "could_not_assess"
    elif text_side >= 2 or not count(scored, "ocr_better", "ocr_structure_only"):
        cls = "keep_routing"
    elif not text_side and count(problems, "ocr_better") >= 3 and count(controls, "ocr_better") >= 2:
        cls = "candidate"
    elif (count(problems, "ocr_better") >= 3 and count(controls, "ocr_better") <= 1
          and not count(controls, "text_better")):
        cls = "bad_layers_only"
    elif 2 * structure_only >= len(assessable) and count(assessable, "ocr_better") < structure_only:
        cls = "fix_structure_first"
    else:
        cls = "split"
    tags = Counter(t for b in scored if b["verdict"] == "ocr_structure_only" for t in b.get("tags") or ())
    remedies = [REMEDIES[t] for t in _REMEDY_ORDER if tags.get(t)] if cls == "fix_structure_first" else []
    return {"class": cls, "counts": {v: count(scored, v) for v in VERDICTS}, "problems_assessable": problems_ok,
            "controls_assessable": controls_ok, "tags": dict(tags), "remedies": remedies}


# Every verdict a book not yet run could give, for the class tests: mixed tests as text_structure_only does, and
# could_not_assess is left out, because a run's failure is a fault to put right, not an answer.
_OUTCOMES = ("ocr_better", "ocr_structure_only", "text_better", "text_structure_only", "no_clear_difference")


def interim(books: Iterable[Mapping], not_run: Iterable[str]) -> dict:
    """Whether the class is already decided whatever the books not yet run give (``not_run``: their roles). A first
    record that failed is never replaced, so a book already could_not_assess stays so."""
    books = list(books)
    roles = Counter(not_run)
    possible: set[str] = set()
    for problems in combinations_with_replacement(_OUTCOMES, roles["problem"]):
        for controls in combinations_with_replacement(_OUTCOMES, roles["control"]):
            filled = books + [{"role": "problem", "verdict": v} for v in problems] + \
                [{"role": "control", "verdict": v} for v in controls]
            possible.add(recommendation(filled)["class"])
    ordered = [c for c in CLASSES if c in possible]
    return {"decided": len(ordered) == 1, "class": ordered[0] if len(ordered) == 1 else None, "possible": ordered}
