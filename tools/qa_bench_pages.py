"""EB-411: build the QA bench pages: clean passages from EPUBs, and twins with one planted defect.

Why EPUBs: their markup is already correct, so a clean page is clean by construction, and a defect planted in
the HTML has a known type and place. Every page is then rendered by the same Calibre step the visual QA uses
(``visual_qa.convert_to_pdf``), so it looks like a page of a converted book.

A passage is a list of ``Block``s (a heading, paragraph, list item, ...). Each planter takes the blocks of a
clean page and returns new blocks plus the "needles": the strings that mark where the damage is in the page
text. A visual defect has no needle, because it leaves the text unchanged.

Pure functions plus one Calibre call. Nothing here talks to a model.
"""
from __future__ import annotations

import html
import math
import random
import re
import unicodedata
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

BLOCK_TAGS = ("h1", "h2", "h3", "h4", "p", "blockquote", "pre", "li")
HEADINGS = ("h1", "h2", "h3", "h4")
_SKIP_TAGS = ("script", "style", "svg", "table", "nav")
_IMAGE_TAGS = ("img", "image", "svg", "table", "math")
# A page holds 37 lines of about 72 characters. The biggest planted gap or image box takes 10 lines.
MIN_CHARS, MAX_LINES, CHARS_PER_LINE = 1150, 26, 68
_NOTE_RE = re.compile(r"\s*\*?\d{1,3}\s*")
_WS_RE = re.compile(r"\s+")
_BAD_CHARS_RE = re.compile("[\ufffd\u25a0-\u25ff\u2610\ue000-\uf8ff\u00ad\u200b-\u200f]")


@dataclass(frozen=True)
class Block:
    tag: str
    runs: tuple[tuple[str, str], ...]  # (text, style); style is "", "i", "b" or "sup"
    css: str = ""
    raw: str = ""  # literal HTML instead of runs (the missing-image box)
    clip: bool = False  # cut off what runs past the text area

    @property
    def text(self) -> str:
        return "".join(t for t, _s in self.runs)


@dataclass(frozen=True)
class Planted:
    blocks: tuple[Block, ...]
    needles: tuple[str, ...] = ()


@dataclass
class Passage:
    doc: str  # the EPUB document's name
    start: int
    count: int
    kind: str  # "chapter" (opens with a heading) or "body"
    blocks: tuple[Block, ...] = field(default=())

    @property
    def chars(self) -> int:
        return sum(len(b.text) for b in self.blocks)


# =========================================================================== reading an EPUB
def blocks_of(markup: str | bytes) -> list[Block | None]:
    """The innermost block elements in reading order. ``None`` marks a passage break: a picture, a table, or a
    block with forced line breaks (verse, address, list), which would not render as ordinary prose."""
    import warnings

    from bs4 import BeautifulSoup, NavigableString, XMLParsedAsHTMLWarning

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        body = BeautifulSoup(markup, "lxml").body
    if body is None:
        return []
    out: list[Block | None] = []
    for el in body.find_all(BLOCK_TAGS + _IMAGE_TAGS):
        if el.name in _IMAGE_TAGS:
            out.append(None)
            continue
        if el.find(BLOCK_TAGS) or el.find_parent(_SKIP_TAGS):
            continue
        if el.find("br"):
            out.append(None)
            continue
        tag = el.name
        if tag == "p":
            outer = el.find_parent(("blockquote", "li"))
            tag = outer.name if outer else "p"
        runs: list[tuple[str, str]] = []
        for node in el.descendants:
            if type(node) is not NavigableString:  # skips comments, which subclass it
                continue
            names = {p.name for p in node.parents if p is not el.parent}
            # Many books raise their note numbers in the stylesheet, which the test page does not carry: a linked
            # number that runs straight on from the text is one of these. Left flat it would be damage we added.
            note = "a" in names and _NOTE_RE.fullmatch(str(node)) and runs and not runs[-1][0][-1:].isspace()
            style = "sup" if "sup" in names or note else "i" if names & {"i", "em", "cite"} else \
                "b" if names & {"b", "strong"} and tag not in HEADINGS else ""
            text = str(node) if tag == "pre" else _WS_RE.sub(" ", str(node))
            if runs and runs[-1][1] == style:
                runs[-1] = (runs[-1][0] + text, style)
            else:
                runs.append((text, style))
        block = _tidy(Block(tag, tuple(runs)))
        if block.text.strip():
            out.append(block)
    return out


def _tidy(block: Block) -> Block:
    if block.tag == "pre":
        return block
    runs = [[_WS_RE.sub(" ", t), s] for t, s in block.runs]
    for a, b in zip(runs, runs[1:]):
        if a[0].endswith(" ") and b[0].startswith(" "):
            b[0] = b[0][1:]
    if runs:
        runs[0][0] = runs[0][0].lstrip()
        runs[-1][0] = runs[-1][0].rstrip()
    return replace(block, runs=tuple((t, s) for t, s in runs if t))


def epub_documents(path: Path) -> list[tuple[str, list[Block | None]]]:
    """Every spine document of the EPUB as ``(name, blocks)``."""
    import warnings

    from ebooklib import epub

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        book = epub.read_epub(str(path), options={"ignore_ncx": True})
    docs = []
    for idref, *_rest in book.spine:
        item = book.get_item_with_id(idref)
        if item is not None:
            docs.append((item.get_name(), blocks_of(item.get_content())))
    return docs


def _looks_like_bare_heading(block: Block) -> bool:
    """A very short paragraph: in many EPUBs it is a heading, or a list entry, marked up as plain text.

    Rendered as body text it would be a real formatting fault on a page meant to be clean. Short lines of
    dialogue go too, which costs variety but leaves no doubt about what is clean."""
    return block.tag == "p" and len(block.text.strip()) < 70


def lines_of(blocks: tuple[Block, ...]) -> float:
    """Estimated height of the blocks on the page, in lines of body text."""
    extra = {"h1": 4.0, "h2": 2.5, "h3": 2.5, "h4": 2.5, "blockquote": 1.0, "pre": 1.0}
    total = 0.0
    for b in blocks:
        rows = sum(math.ceil(max(1, len(row)) / CHARS_PER_LINE) for row in
                   (b.text.split("\n") if b.tag == "pre" else [b.text]))
        total += rows * (1.15 if b.tag == "blockquote" else 1.0) + extra.get(b.tag, 0.0)
    return total


def passages(name: str, blocks: list[Block | None]) -> list[Passage]:
    """Every run of blocks that makes one page: long enough, unbroken, ends on a paragraph, has real prose."""
    found = []
    for i, first in enumerate(blocks):
        if first is None or (first.tag in HEADINGS and not 4 <= len(first.text) <= 60):
            continue
        total, j = 0, i
        while j < len(blocks) and blocks[j] is not None and total < MIN_CHARS:
            total += len(blocks[j].text)
            j += 1
        run = tuple(b for b in blocks[i:j] if b is not None)
        if total < MIN_CHARS or lines_of(run) > MAX_LINES or run[-1].tag in HEADINGS:
            continue
        if sum(1 for b in run if b.tag != "pre" and len(b.text) >= 120) < 2 or len(run) > 14:
            continue
        if any(_BAD_CHARS_RE.search(b.text) or "(cid:" in b.text or _looks_like_bare_heading(b) for b in run):
            continue
        kind = "chapter" if first.tag in HEADINGS and len(run) > 2 else "body"
        if first.tag in HEADINGS and kind == "body":
            continue
        found.append(Passage(name, i, j - i, kind, run))
    return found


def rebuild(path: Path, doc: str, start: int, count: int) -> tuple[Block, ...]:
    """The blocks of one drawn passage, read again from the EPUB."""
    for name, blocks in epub_documents(path):
        if name == doc:
            run = blocks[start:start + count]
            if len(run) == count and None not in run:
                return tuple(run)  # type: ignore[arg-type]
    raise LookupError("passage_not_found")


# =========================================================================== planting helpers
_WORD_RE = re.compile(r"[a-z]{4,}")


def _paras(blocks: tuple[Block, ...], lo: int = 120, hi: int = 10_000) -> list[int]:
    return [i for i, b in enumerate(blocks) if b.tag not in HEADINGS + ("pre",) and lo <= len(b.text) <= hi]


def _plain_run(block: Block, least: int = 80) -> int | None:
    """The longest unstyled run, where text can be changed without touching italics."""
    best = max(((len(t), i) for i, (t, s) in enumerate(block.runs) if s == ""), default=(0, -1))
    return best[1] if best[0] >= least else None


def _set_run(blocks: tuple[Block, ...], b: int, r: int, text: str) -> tuple[Block, ...]:
    runs = list(blocks[b].runs)
    runs[r] = (text, runs[r][1])
    return blocks[:b] + (replace(blocks[b], runs=tuple(runs)),) + blocks[b + 1:]


def _pick_run(blocks: tuple[Block, ...], rng: random.Random, least: int = 80) -> tuple[int, int, str] | None:
    options = [(b, r) for b in _paras(blocks) if (r := _plain_run(blocks[b], least)) is not None]
    if not options:
        return None
    b, r = rng.choice(options)
    return b, r, blocks[b].runs[r][0]


def _inner_words(text: str, pattern: re.Pattern = _WORD_RE) -> list[re.Match]:
    """Lower-case words away from the ends of the run, so a change has context on both sides."""
    return [m for m in pattern.finditer(text)
            if m.start() > 20 and m.end() < len(text) - 20
            and not text[m.start() - 1].isalnum() and not text[m.end()].isalnum()
            and text[m.start() - 1] not in "-'\u2019" and text[m.end()] not in "-'\u2019"]


# =========================================================================== text defects
_OCR_SWAPS = {"e": "c", "h": "b", "m": "rn", "l": "1", "o": "0", "i": "j", "u": "ii", "d": "cl", "t": "f",
              "s": "5", "n": "ri", "a": "@", "r": "v", "g": "q"}


def garbled_heading(blocks, rng):
    heads = [i for i, b in enumerate(blocks) if b.tag in HEADINGS and len(b.text) >= 6]
    if not heads:
        return None
    i = heads[0]
    junk = "".join(rng.choice("T5RFIELDSB8P") for _ in range(min(14, max(8, len(blocks[i].text)))))
    return Planted(blocks[:i] + (replace(blocks[i], runs=((junk, ""),)),) + blocks[i + 1:], (junk,))


def garbled_words(blocks, rng):
    picked = _pick_run(blocks, rng)
    if not picked:
        return None
    b, r, text = picked
    phrases = [m for m in re.finditer(r"(?<= )[a-z]{3,}(?: [a-z]{3,}){2}(?= )", text)]
    if not phrases:
        return None
    m = rng.choice(phrases)

    def spoil(word: str) -> str:
        spots = rng.sample(range(len(word)), max(2, len(word) // 2))
        return "".join(_OCR_SWAPS.get(c, c) if k in spots else c for k, c in enumerate(word))

    bad = " ".join(spoil(w) for w in m.group().split(" "))
    return Planted(_set_run(blocks, b, r, text[:m.start()] + bad + text[m.end():]), (bad,))


def mojibake(blocks, rng):
    table = {c: c.encode("utf-8").decode("cp1252", errors="ignore") for c in "\u2019\u2018\u201c\u201d\u2014\u2013\u00e9\u2026"}
    options = [i for i in _paras(blocks, 60) if sum(blocks[i].text.count(c) for c in table) >= 2]
    if not options:
        return None
    i = rng.choice(options)
    runs = tuple(("".join(table.get(c, c) for c in t), s) for t, s in blocks[i].runs)
    needles = tuple(sorted({table[c] for c in blocks[i].text if c in table}))
    return Planted(blocks[:i] + (replace(blocks[i], runs=runs),) + blocks[i + 1:], needles)


def missing_glyphs(blocks, rng):
    picked = _pick_run(blocks, rng)
    words = _inner_words(picked[2], re.compile(r"[A-Za-z]{4,}|\d{2,}")) if picked else []
    if not words:
        return None
    b, r, text = picked
    m = rng.choice([w for w in words if w.group().isdigit()] or words)
    bad = "\u25a1" * min(6, len(m.group()))
    return Planted(_set_run(blocks, b, r, text[:m.start()] + bad + text[m.end():]), (bad,))


def cid_tokens(blocks, rng):
    picked = _pick_run(blocks, rng)
    words = [m for m in _inner_words(picked[2]) if len(m.group()) <= 6] if picked else []
    if not words:
        return None
    b, r, text = picked
    m = rng.choice(words)
    bad = "".join(f"(cid:{rng.randint(3, 240)})" for _ in m.group())
    return Planted(_set_run(blocks, b, r, text[:m.start()] + bad + text[m.end():]), (bad,))


def split_words(blocks, rng):
    picked = _pick_run(blocks, rng, 120)
    words = [m for m in _inner_words(picked[2]) if len(m.group()) >= 6] if picked else []
    if len(words) < 3:
        return None
    b, r, text = picked
    needles = []
    for m in sorted(rng.sample(words, 3), key=lambda m: -m.start()):
        cut = rng.randint(2, len(m.group()) - 2)
        bad = m.group()[:cut] + " " + m.group()[cut:]
        needles.append(bad)
        text = text[:m.start()] + bad + text[m.end():]
    return Planted(_set_run(blocks, b, r, text), tuple(reversed(needles)))


def merged_words(blocks, rng):
    picked = _pick_run(blocks, rng, 120)
    pairs = list(re.finditer(r"(?<= )([a-z]{3,}) ([a-z]{3,})(?= )", picked[2])) if picked else []
    if len(pairs) < 3:
        return None
    b, r, text = picked
    needles = []
    for m in sorted(rng.sample(pairs, 3), key=lambda m: -m.start()):
        bad = m.group(1) + m.group(2)
        needles.append(bad)
        text = text[:m.start()] + bad + text[m.end():]
    return Planted(_set_run(blocks, b, r, text), tuple(reversed(needles)))


def running_header(blocks, rng, title: str = "THE BOOK"):
    picked = _pick_run(blocks, rng, 120)
    gaps = [m for m in re.finditer(r"(?<=[a-z]) (?=[a-z])", picked[2])
            if 40 < m.start() < len(picked[2]) - 40] if picked else []
    if not gaps:
        return None
    b, r, text = picked
    at = rng.choice(gaps).start()
    bad = f"{rng.randint(12, 380)} {title.upper()}"
    return Planted(_set_run(blocks, b, r, text[:at] + " " + bad + text[at:]), (bad,))


def dropped_text(blocks, rng):
    """Cut from the middle of one sentence to the middle of the next, as a lost line does."""
    picked = _pick_run(blocks, rng, 250)
    if not picked:
        return None
    b, r, text = picked
    options = []
    for stop in re.finditer(r"[a-z][.;] [A-Z]", text):
        left = [m.start() for m in re.finditer(r"(?<=[a-z]) (?=[a-z])", text[:stop.start()])][-9:-2]
        right = [stop.end() + m.start() for m in re.finditer(r"(?<=[a-z]) (?=[a-z])", text[stop.end():])][3:9]
        options += [(x, y) for x in left for y in right if 40 <= x and y <= len(text) - 40 and 40 <= y - x <= 160]
    if not options:
        return None
    x, y = rng.choice(options)
    return Planted(_set_run(blocks, b, r, text[:x] + text[y:]), (text[x - 35:x] + text[y:y + 35],))


def duplicated_paragraph(blocks, rng):
    options = _paras(blocks, 120, 360)
    if not options:
        return None
    i = rng.choice(options)
    return Planted(blocks[:i + 1] + (blocks[i],) + blocks[i + 1:], (blocks[i].text,))


def literal_markup(blocks, rng):
    picked = _pick_run(blocks, rng)
    words = _inner_words(picked[2]) if picked else []
    if not words:
        return None
    b, r, text = picked
    m = rng.choice(words)
    tags = rng.choice([('<i class="calibre3">', "</i>"), ('<span class="c12">', "</span>"), ("&nbsp;", "&nbsp;")])
    bad = tags[0] + m.group() + tags[1]
    return Planted(_set_run(blocks, b, r, text[:m.start()] + bad + text[m.end():]), (bad,))


# =========================================================================== visual defects (text unchanged)
def _restyle(blocks, i, **changes):
    return blocks[:i] + (replace(blocks[i], **changes),) + blocks[i + 1:]


def heading_as_body(blocks, rng):
    heads = [i for i, b in enumerate(blocks) if b.tag in HEADINGS and len(b.text) >= 6]
    return Planted(_restyle(blocks, heads[0], tag="p")) if heads else None


def body_as_heading(blocks, rng):
    options = _paras(blocks, 120, 330)
    return Planted(_restyle(blocks, rng.choice(options), tag="h2", css="text-align:left")) if options else None


def overlapping_lines(blocks, rng):
    options = [i for i in _paras(blocks, 100) if i > 0 and blocks[i - 1].tag not in HEADINGS]
    if not options:
        return None
    return Planted(_restyle(blocks, rng.choice(options), css="margin-top:-1.8em"))


def text_off_page(blocks, rng):
    # Clipped in a box of its own: anything wider than the page makes Calibre shrink the whole document to fit.
    options = _paras(blocks, 200)
    return Planted(_restyle(blocks, rng.choice(options), css="margin-right:-13em", clip=True)) if options else None


def broken_paragraph(blocks, rng):
    picked = _pick_run(blocks, rng, 260)
    if not picked or len(blocks[picked[0]].runs) > 3:
        return None
    b, r, text = picked
    gaps = [m.start() for m in re.finditer(r"(?<=[a-z]) (?=[a-z])", text)]
    cuts = []
    for want in (0.3, 0.55, 0.8):
        near = min(gaps, key=lambda g: abs(g - want * len(text)), default=None)
        if near is not None and near not in cuts:
            cuts.append(near)
    if len(cuts) < 3:
        return None
    pieces, last = [], 0
    for cut in cuts + [len(text)]:
        pieces.append(text[last:cut].strip())
        last = cut
    old, gap = blocks[b], "margin-top:.9em"
    new = [replace(old, runs=old.runs[:r] + ((pieces[0], ""),))]
    new += [Block(old.tag, ((p, ""),), css=gap) for p in pieces[1:-1]]
    new.append(Block(old.tag, ((pieces[-1] + (" " if old.runs[r + 1:] else ""), ""),) + old.runs[r + 1:], css=gap))
    return Planted(blocks[:b] + tuple(new) + blocks[b + 1:])


def missing_image(blocks, rng):
    i = rng.choice(_paras(blocks, 60))
    box = ('<div style="margin:.8em auto;width:17em;height:7em;border:1px solid #888;color:#666;text-align:left;'
           'text-indent:0"><span style="font-size:.7em">&#x2612;</span></div>')
    caption = Block("p", ((f"Figure {rng.randint(2, 9)}.", "b"),), css="text-align:center;text-indent:0")
    return Planted(blocks[:i + 1] + (Block("p", (), raw=box), caption) + blocks[i + 1:])


def large_void(blocks, rng):
    options = [i for i in _paras(blocks, 60) if i > 0]
    return Planted(_restyle(blocks, rng.choice(options), css="margin-top:11em")) if options else None


def font_jump(blocks, rng):
    options = _paras(blocks, 150)
    return Planted(_restyle(blocks, rng.choice(options), css="font-size:.6em")) if options else None


Planter = Callable[..., "Planted | None"]
TEXT_DEFECTS: dict[str, Planter] = {
    f.__name__: f for f in (garbled_heading, garbled_words, mojibake, missing_glyphs, cid_tokens, split_words,
                            merged_words, running_header, dropped_text, duplicated_paragraph, literal_markup)}
VISUAL_DEFECTS: dict[str, Planter] = {
    f.__name__: f for f in (heading_as_body, body_as_heading, overlapping_lines, text_off_page,
                            broken_paragraph, missing_image, large_void, font_jump)}
ALL_DEFECTS = {**TEXT_DEFECTS, **VISUAL_DEFECTS}


def plant(defect: str, blocks: tuple[Block, ...], seed: str, title: str) -> Planted | None:
    """One planted defect, the same every time for the same seed. ``None`` when the passage has no room for it."""
    rng = random.Random(seed)
    if defect == "running_header":
        return running_header(blocks, rng, title)
    return ALL_DEFECTS[defect](blocks, rng)


# =========================================================================== rendering
# Relative sizes only. Calibre rescales an absolute body size, but sets a page without one the way it sets a
# converted book: Times New Roman 15 pt, 17.25 pt apart, 36 lines a page (measured on two of our KFX files).
STYLE = """
div.item{page-break-before:always}
p{margin:0;text-indent:1.4em}
li{margin:0 0 0 1.6em;text-indent:0;list-style:none}
blockquote{margin:.6em 1.6em;text-indent:0}
pre{margin:.6em 0;font-family:'Courier New',monospace;font-size:.75em;white-space:pre-wrap}
p.h1{font-size:1.4em;font-weight:bold;text-align:center;margin:1.4em 0 1.1em;text-indent:0}
p.h2,p.h3,p.h4{font-size:1.13em;font-weight:bold;margin:1.3em 0 .8em;text-indent:0}
sup{font-size:.6em;line-height:0}
"""
BODY_PT = 15.0


def block_html(block: Block) -> str:
    """Headings are styled paragraphs: Calibre starts a new page at every real h1 and h2, and an item is one page."""
    if block.raw:
        return block.raw
    inner = "".join(f"<{s}>{html.escape(t)}</{s}>" if s else html.escape(t) for t, s in block.runs)
    style = f' style="{html.escape(block.css)}"' if block.css else ""
    if block.tag in HEADINGS:
        return f'<p class="{block.tag}"{style}>{inner}</p>'
    made = f"<{block.tag}{style}>{inner}</{block.tag}>"
    return f'<div style="overflow:hidden">{made}</div>' if block.clip else made


def document_html(items: list[tuple[Block, ...]]) -> str:
    body = "\n".join('<div class="item">' + "\n".join(map(block_html, blocks)) + "</div>" for blocks in items)
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>qa bench</title>'
            f"<style>{STYLE}</style></head><body>{body}</body></html>")


def body_size(spans: list[tuple[float, int]]) -> float:
    """The type size that most characters have, from ``(size, characters)`` pairs."""
    totals: dict[float, int] = {}
    for size, count in spans:
        totals[round(size, 1)] = totals.get(round(size, 1), 0) + count
    return max(totals, key=lambda s: totals[s]) if totals else 0.0


def squash(text: str) -> str:
    """Letters and digits only, for matching a rendered page to the passage it came from."""
    return "".join(c for c in unicodedata.normalize("NFKC", text) if c.isalnum())
