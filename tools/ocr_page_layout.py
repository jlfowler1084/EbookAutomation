"""Page layout of a whole book transcribed by vision OCR (EB-412).

The OCR step returns one text per printed page. Read line by line, such a text cannot be told
apart into page headers, titles and sentences: "The Old Mill." may be any of the three. This
module looks at the whole book first (which lines repeat on neighbouring pages, which number each
page should carry, what the printed contents lists) and only then decides.

``layout_book`` turns the ``<<PAGE:N>>`` text into blocks; ``render_book_body`` turns those into
HTML. The result is final: it does not pass through ``format_paragraphs_as_html``, whose guesses
(font sizes, repeated headings, bookmark lists) were made for other kinds of source.

Used for whole-book vision OCR only. No model calls; the one file read is the spelling list.
"""

from __future__ import annotations

import html as html_lib
import re
from array import array
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import cache
from operator import add

# Marks carried inside a text until it is rendered: page turn, linked note, plain superscript.
_OPEN, _CLOSE = "", ""
_TOKEN = re.compile(f"{_OPEN}([pns])([^{_CLOSE}]*){_CLOSE}")

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_SUPER_CHARS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_CONFUSED_DIGITS = str.maketrans({"O": "0", "o": "0", "Q": "0", "I": "1", "l": "1", "|": "1", "i": "1",
                                  "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2", "r": "1"})
_NUMBER_WORDS = {word: n for n, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split(), 1)}
_NUMBER_WORDS.update({f"{tens}{'-' * bool(unit)}{unit}": 10 * n + _NUMBER_WORDS.get(unit, 0) for n, tens in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), 2) for unit in ("", *list(_NUMBER_WORDS)[:9])})
_ORDINALS = {word: n for n, word in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1)}

_ROMAN = re.compile(r"(?=[ivxlc])(c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})", re.I)
_WORDED = "|".join(sorted(_NUMBER_WORDS, key=len, reverse=True)).replace("-", "[- ]")      # "Twenty-one" before "Twenty"
_NUMERAL = rf"(?:[ivxlc]+|\d{{1,3}}|{_WORDED}|{'|'.join(_ORDINALS)})"
_NUMBERED = re.compile(rf"^(\d{{1,3}}|[IVXLC]+|(?i:{_WORDED}))\s*[.:]?\s+(\S.*)$")      # "One The Old Mill", "1. The Old Mill"
_SECTION = re.compile(rf"^(?:§+|sect(?:ion)?\b\.?)\s*([ivxlc]+|\d{{1,3}})\b\s*([.,:]?\s*[—–-]+|[.:,])?\s*(.*)$", re.I)
_CHAPTER = re.compile(rf"^(chapter|chap\.|lecture|letter|sermon|essay|canto|act)\s+({_NUMERAL})\b\s*[.:,]?\s*[—–-]*\s*(.*)$",
                      re.I)
_PART = re.compile(rf"^(part|book|volume|vol\.)\s+({_NUMERAL})\b\s*[.:,]?\s*[—–-]*\s*(.*)$", re.I)
_MATTER = re.compile(
    r"^(table of )?contents$|^(translator'?s |author'?s |editor'?s |publisher'?s )?(preface|foreword|introduction|"
    r"prologue|epilogue|afterword|conclusion|appendix|appendices|index|bibliography|glossary|notes|errata|corrigenda|"
    r"addenda|dedication|acknowledge?ments|postscript|advertisement|notice|list of illustrations)\b|"
    r"^(list of |some )?(books|works|authorities) (consulted|cited|quoted|used|referred to)\b|"
    r"^list of (books|works|authorities)\b|^some books$", re.I)
_CREDIT = re.compile(r"digiti[sz]ed by|internet archive|archive\.org|google books|^google$", re.I)
_PRINTERS_MARK = re.compile(r"^(?:[A-Za-z]{1,2}\s?\d{0,2}|\d{1,3}\s?[A-Z]{1,2}\d?)\.?$")
_LEADERS = re.compile(r"(?:\s*[.·…]){4,}")
_PAGE_AT_END = re.compile(r"^(.*?)(?:(?:\s*[.·…]){2,}|[,\s])\s*(\d{1,4}|[ivxlc]{1,7})\.?$")
_NOTE_LINE = (re.compile(r"^\[\^([^\]\s]{1,4})\]\s*:?\s*(.*)$"),
              re.compile(rf"^([{_SUPER_CHARS}]{{1,3}})\s*(\S.*)$"),
              re.compile(r"^<sup>([^<]{1,4})</sup>\s*:?\s*(.*)$"),
              re.compile(r"^\^(\d{1,2})\s+(\S.*)$"))
# Notes whose small number was lost ("^ Smith, p. 4.") or read as a plain figure ("2 Smith, p. 4.").
_CARET_NOTE = re.compile(r"^\^\s*(?=[^\W\d_]|[\"“'‘*])(?=.*\d|\S+\s+\S+\s+\S)(.+)$")
_FIGURE_NOTE = re.compile(r"^(\d{1,2})\s+(?=[A-ZÀ-Þ\"“'‘*]|[cp]{1,2}\. ?\d)(?!(?:Cor|Tim|Thess?|Pet|Jo?hn|Jno|Jn|Sam|Kings|Chron|Macc|Esd)[a-z]*\b)(.+)$")
_NOTE_REF = re.compile(rf"\[\^([^\]\s]{{1,4}})\]|<sup>([^<]{{1,4}})</sup>|([{_SUPER_CHARS}]{{1,3}})"
                       r"|\$\^\{?(\d{1,3})\}?\$|(?<=[^\s\[$])\^(\d{1,2})(?!\w)|(?<=[^\s\[$]) \^(\d{1,2})(?!\w)")
_BEFORE_NOTE = re.compile(rf"(?<=\S)\s+(?=[{_SUPER_CHARS}]|\^\d|\[\^\d|<sup>\d)")
# An apostrophe after a word or stop: a note number too small to read, or the end of a quotation.
_STRAY_MARK = re.compile(r"(?P<opens>(?<!\w)['‘](?=\w))|(?<=[^\W\d_s]|[.,;:!?)”\"])(?P<stray>['’])(?=[\s—–]|$)")
_SHELF_MARK = re.compile(r"^(?:\d{2,6}[\s.]{0,2}[a-z][\s.]{1,2}\d{1,4}\.?|[A-Z]{2,3}\s?\d{4,6})$")
_BREAK = re.compile(r"^[\s*_⁂•·~=—–-]{1,30}$")
_CAPTION = re.compile(r"^(?:\d{1,2}\.\s*(?=fig))?(?:fig(?:ure)?s?|plate|illustration|photo(?:graph)?|frontispiece|map|table)\b\.?\s*"
                      r"(?:\d|[ivxlc]+\b|[.:—–-])", re.I)
_CAPTION_LINE = re.compile(r"^\W*(?:fig(?:ure)?s?|plate|illustration)\b\.?\s*(?:\d+|[ivxlc]+\b)\.?\s*([—–:]|$)", re.I)
_SHOWS = re.compile(r"\w+\.?\s*[\d.]+\s+[a-z]{3}")               # "Figure 3 shows that", no caption
_TABLE = re.compile(r"\W*table\b", re.I)
# A figure mark and nothing more ("Fig. 2", "Fig.3."): the title of its picture is printed elsewhere, below it (EB-425).
_BARE_MARK = re.compile(r"^\W*(?:fig(?:ure)?s?|plate|map)\b\.?\s*(?:\d{1,3}|[ivxlc]+)\.?$", re.I)
_TITLE_WORDS = 3                                   # a picture's title in capitals has as many words of two letters or more
# The OCR model's own notes on pictures: their place on the page, or what it saw there.
_PICTURE = re.compile(r"<!--.*?-->|^\s*\[(?:image|illustration|picture|figure|photo(?:graph)?|drawing|engraving|diagram|map)\b[^\]]*\]\s*$",
                      re.I)
_LIST_OF = re.compile(r"^(?:list of )?(?:illustrations|figures|plates|maps|engravings|tables)$", re.I)
_LIST_ITEM = re.compile(r"^(?:\(?\d{1,4}[.)]|[•·–-])\s")
_AFTER_UNIT = re.compile(r"\d\s?(?:[kcmd]?m|ft|yd|in)$")          # 40 m² is an area, not note 2
# Several marks read as one ("[^82, 83, 84]"), in the text or before a note.
_MARKS_IN_ONE = re.compile(r"\[\^(\d{1,4}(?:,\s*\d{1,4}){1,3})\](?P<note>\s*:)?")
_BETWEEN_MARKS = re.compile(rf"(?<=[\]{_CLOSE}]),\s?(?=\[\^|{_OPEN})")
# A note printed as a paragraph of its own: "12. Smith", "12 Smith", "¹² Smith"; not "1.5 miles".
_LISTED_NOTE = re.compile(rf"^[\s*_]*(?:(\d{{1,4}})(?:[.)](?!\d)\s*|\s+)|([{_SUPER_CHARS}]{{1,4}})\s*)(?=\S)")
_NOTES_TITLE = re.compile(r"^(?:(?:end|foot)[ -]?)?notes(?:\s+(?:to|for|and)\b.*)?[.:]?$", re.I)
_NOTES_OF_PAGES = re.compile(r"^notes to (?:pages?|pp?\.?) \d+\s*(?:[–—-]|to)\s*\d+\.?$", re.I)     # never a title
_OPEN_MARK = re.compile(rf"{_OPEN}s([^{_CLOSE}]*){_CLOSE}|([{_SUPER_CHARS}]{{1,4}})")    # one that found no note yet
# Notes marked with a sign. The asterisk gets a look-alike, since a real one is markdown.
_SIGNS = {"*": "∗", "†": "†", "‡": "‡"}
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
_SMALL_WORDS = frozenset("a an and as at by for from in nor of on or the to with".split())
_KEEPS_HYPHEN = frozenset(
    "self ill well half quasi ex vice non anti ultra semi all cross so to co re pre arch pseudo neo mid counter fellow "
    "two three four five six seven eight nine ten twenty thirty forty fifty sixty seventy eighty ninety".split())
_ENDINGS = frozenset("tion tions sion sions ment ments ness ity ities ous ence ances ences ating ively ically".split())
_CUT_WORD = re.compile(r"\d|(?:tis|twas|twere|twill|twould|em|gainst|neath|midst|til)\b", re.I)    # 'tis, '69
_OPENS_A_WORD = frozenset("in un im en em".split())
_JOINS_PARTS = frozenset("and or to nor but than as und oder bis et ou".split())
_NEARBY = 8
_FAR = 50              # printed pages: from further off a page number says nothing about another page (EB-465)


@dataclass
class Block:
    """One piece of the book: heading, para, line (verse, index), quote, table, display line,
    scene break or contents entry."""

    kind: str
    text: str
    page: int
    marks: list[int] = field(default_factory=list)      # pages that begin just before this block
    wrapped: bool = False                               # its lines were the printed ones
    hashes: int = 0                                     # markdown heading level as transcribed
    level: int = 0                                      # decided heading level
    role: str = ""                                      # part, chapter, section, matter, named; plate (a picture's words)
    number: int | None = None
    title: str = ""
    anchor: str = ""
    orphans: list[int] = field(default_factory=list)    # notes of this page that nothing refers to
    printed_page: int | None = None                     # contents entry: page as printed
    note: int | None = None                             # the endnote that this paragraph is, by key


@dataclass
class Note:
    key: int
    label: str
    text: str
    page: int
    references: int = 0
    listed: bool = False                                # an endnote: printed where the book has it, as a block


@dataclass
class _Page:
    number: int
    lines: list[str]
    blocks: list[Block] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    body: list[str] = field(default_factory=list)       # the lines its blocks were read from


@dataclass(frozen=True)
class _Head:
    """A line at the top of a page, as compared with the tops of other pages."""

    core: str
    words: tuple[str, ...]
    number: str                                         # a number in it that is not the page number
    is_title: bool
    is_caps: bool

    def same_as(self, other: "_Head") -> bool:
        """Chapter 1 and Chapter 2 are two titles; a header with a misread page number is one header."""
        if self.is_title != other.is_title:
            return False
        if self.number != other.number and (self.is_title or (self.number and other.number)):
            return False
        if self.core == other.core:
            return True
        if all(len(word) <= 3 for word in self.words):
            return False                                # "to the" is not a misread "or the"
        if len(self.words) != len(other.words):
            return _alike(self.core, other.core, 0.9)
        # Misread letters within a word are one header; another word makes another title.
        return _alike(self.core, other.core) and all(
            max(len(a), len(b)) <= 3 or a.translate(_LOOK_ALIKES) == b.translate(_LOOK_ALIKES)
            or SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85
            for a, b in zip(self.words, other.words))


@dataclass
class BookLayout:
    blocks: list[Block]
    notes: dict[int, Note]
    pages: list[int]
    report: dict
    dropped: list[tuple[int, str, str]]                 # page, reason, line: for checking by eye
    trailing_marks: list[int] = field(default_factory=list)


# ── Reading a line ────────────────────────────────────────────────────────


def _plain(line: str) -> str:
    """The words of a line without markdown."""
    line = re.sub(r"^\s*#{1,6}\s+", "", line.strip())
    line = re.sub(r"^>(?:\s+|(?=[^\W\d_]))", "", line)
    return re.sub(r"\s+", " ", re.sub(r"\*+|</?(?:em|strong|i|b|u)>", "", line)).strip()


def _is_picture_text(lines: list[str]) -> bool:
    """Captions only, or the short labels of one picture and the caption below them."""
    filled = [line for line in lines if line.strip()]
    above = next((n for n, line in enumerate(filled) if _is_caption(line)), 5)
    return above <= 4 and all(map(_is_caption, filled[above:])) and all(
        len(_plain(line).split()) <= 6 and not _starts_lower(line) for line in filled[:above])


def _is_caption(text: str) -> bool:
    plain = _plain(text)
    return bool(_CAPTION.match(plain)) and not _SHOWS.match(plain)


def _hashes(line: str) -> int:
    match = re.match(r"^(#{1,6})\s+\S", line.strip())
    return len(match.group(1)) if match else 0


def _is_caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 3 and all(c.isupper() for c in letters)


def _is_marked(line: str) -> bool:
    """A line set apart from running text: heading mark, all italic or bold, or all capitals."""
    text = line.strip()
    return bool(_hashes(line) or re.fullmatch(r"(\*{1,3})[^*]+\1[.,]?", text) or _is_caps(_plain(line)))


def _roman(token: str) -> int | None:
    match = _ROMAN.fullmatch(token)
    if not token or not match:
        return None
    values = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
    total, low = 0, token.lower()
    for here, following in zip(low, low[1:] + "i"):
        total += -values[here] if values[here] < values[following] else values[here]
    return total


def _numeral(token: str) -> int | None:
    token = token.lower().strip(".").replace(" ", "-")
    if token.isdigit():
        return int(token)
    return _NUMBER_WORDS.get(token) or _ORDINALS.get(token) or _roman(token)


def _is_numeral(plain: str) -> bool:
    """A number and nothing else, as some books head their chapters."""
    return bool(re.fullmatch(rf"\d{{1,3}}|[IVXLC]+|(?i:{_WORDED})", plain.strip(" ."))) and _numeral(plain.strip(" .")) is not None


def _number_alone(plain: str) -> set[tuple[str, int]]:
    """The page numbers that a line with nothing else may be: "78", "[78]", "clxxviii"."""
    return _as_page_numbers(plain) if len(plain) <= 9 and " " not in plain else set()


def _bare_number(plain: str) -> str:
    """The number of a line that has nothing else but ornaments ("⚡ 2 ⚡", "— II —"), or ""."""
    bare = re.sub(r"^[^\w§(\[]+|[^\w)\]]+$", "", plain)
    return bare if _is_numeral(bare) else ""


def _as_page_numbers(token: str) -> set[tuple[str, int]]:
    """Every printed page number a token may stand for: ``IO`` is 10, ``xi`` is xi."""
    token = token.strip(" .,;:—–-[]()*")
    found: set[tuple[str, int]] = set()
    if re.fullmatch(r"[0-9OoQIl|iSsBZz]{1,4}|(?=.*\d)[0-9r]{2,4}", token):
        found.add(("arabic", int(token.translate(_CONFUSED_DIGITS))))
    roman = _roman(token)
    if roman:
        found.add(("roman", roman))
    return found


_LOOK_ALIKES = str.maketrans("ltfjeouhb", "iiiiccnnn")   # letters a misreading swaps in small print


def _core(text: str) -> str:
    return "".join(c for c in _plain(text).lower() if c.isalpha())


def _alike(first: str, second: str, at_least: float = 0.8) -> bool:
    if not first or not second:
        return False
    if first == second:
        return True
    if min(len(first), len(second)) < 4 or min(len(first), len(second)) / max(len(first), len(second)) < 0.6:
        return False
    return SequenceMatcher(None, first, second, autojunk=False).ratio() >= at_least


def _stems(text: str) -> set[str]:
    return {w[:5].lower() for w in _WORD.findall(_plain(text)) if len(w) >= 4}


def _structure(plain: str) -> tuple[str, int | None, str]:
    """Role, number and title of a heading text."""
    for role, pattern in (("part", _PART), ("chapter", _CHAPTER)):
        match = pattern.match(plain)
        if match and _numeral(match.group(2)) is not None:
            return role, _numeral(match.group(2)), match.group(3)
    match = _SECTION.match(plain)
    if match and _numeral(match.group(1)) is not None:
        return "section", _numeral(match.group(1)), match.group(3)
    if _MATTER.match(plain.strip(" .,:;")):
        return "matter", None, plain
    return "named", None, plain


def _is_standalone_title(plain: str) -> bool:
    """A numbered title the transcription left as ordinary text. A sentence that only mentions
    one ("§ 4 of the statute says ...") has no stop after the number, or is too long."""
    if len(plain.split()) > 15:
        return False
    match = _SECTION.match(plain)
    if match:
        return bool(match.group(2)) and (not match.group(3) or not match.group(3)[0].islower())
    for pattern in (_PART, _CHAPTER):
        match = pattern.match(plain)
        if match and _numeral(match.group(2)) is not None:
            return not match.group(3) or (match.group(3)[0].isupper() and not plain.endswith((",", ";")))
    return False


# ── Evidence from the whole book ──────────────────────────────────────────


def _split_pages(text: str) -> list[_Page]:
    pieces = re.split(r"^[ \t]*<<PAGE:(\d+)>>[ \t]*$", text, flags=re.M)
    pages = [_Page(int(pieces[i]), pieces[i + 1].split("\n")) for i in range(1, len(pieces), 2)]
    if pieces[0].strip():
        pages.insert(0, _Page(pages[0].number - 1 if pages else 1, pieces[0].split("\n")))
    return pages


def _take_out_pictures(pages: list[_Page]) -> list[tuple[int, str, str]]:
    """Remove the model's notes on pictures. The text above and below one closes up where it goes on."""
    found = []
    for page in pages:
        lines: list[str] = []
        closes_up = False
        for i, line in enumerate(page.lines):
            notes = _PICTURE.findall(line)
            if notes:
                found += [(page.number, "picture", note.strip()) for note in notes]
                line = _PICTURE.sub("", line).strip()
                above = next((x for x in reversed(lines) if x.strip()), "")
                below = next((x for x in page.lines[i + 1:] if x.strip() and not _PICTURE.search(x)), "")
                if not line and above and not _is_finished(above) and _starts_lower(below):
                    closes_up = True
                    while not lines[-1].strip():
                        lines.pop()
                    continue
            if closes_up and not line.strip():
                continue
            closes_up = False
            lines.append(line)
        page.lines = lines
    return found


def _filled(lines: list[str]) -> list[int]:
    return [i for i, line in enumerate(lines) if line.strip()]


def _edge_numbers(plain: str) -> list[tuple[set[tuple[str, int]], str]]:
    """Page numbers at either end of a line, each with the rest of the line."""
    words = plain.split()
    if len(words) < 2:
        return []
    return [(values, rest) for values, rest in ((_as_page_numbers(words[0]), " ".join(words[1:])),
                                                (_as_page_numbers(words[-1]), " ".join(words[:-1]))) if values]


class _Evidence:
    """What the book as a whole says about its page numbers and page headers."""

    def __init__(self, pages: list[_Page]):
        self.pages = len(pages)
        self.votes: dict[int, set[tuple[str, int]]] = defaultdict(set)
        tops: dict[int, list[str]] = {}
        marked: list[tuple[int, int]] = []              # page, number: a number alone, marked as a heading
        self.alone: dict[int, set[tuple[str, int]]] = defaultdict(set)      # votes of a number on a line of its own
        self.first, self.inside = Counter(), Counter()  # lines that open a page or its text, short lines within one
        for page in pages:
            filled = _filled(page.lines)
            top = tops[page.number] = []
            for i in filled[:3]:
                plain = _plain(page.lines[i])
                if len(plain) > 90:
                    break
                top.append(plain)
                self._vote(page.number, plain, self.votes)
                if _hashes(page.lines[i]) and _is_numeral(plain):
                    marked.append((page.number, _numeral(plain)))
                elif _as_page_numbers(plain):
                    self._vote(page.number, plain, self.alone)
            for i in filled[-2:]:
                plain = _plain(page.lines[i])
                if len(plain) <= 6 or _number_alone(plain):
                    self._vote(page.number, plain, self.votes)
            self.first.update(_core(plain) for plain in [x for x in top if not _as_page_numbers(x)][:1])
            self.inside.update(_core(page.lines[i]) for i in filled[2:] if len(page.lines[i]) <= 60)
        # Votes of lines that are the page number, or a page header with it, and not just text with a number.
        rests = Counter(_core(self._without_number(plain)) for top in tops.values() for plain in top)
        self.sure: dict[int, set[tuple[str, int]]] = defaultdict(set)
        for number, top in tops.items():
            for plain in top:
                rest = self._without_number(plain)
                if _as_page_numbers(plain) or (rest != plain and rests[_core(rest)] > 1):
                    self._vote(number, plain, self.sure)
        self.heads = {number: [h for h in (self.head(plain, number) for plain in top) if len(h.core) >= 3]
                      for number, top in tops.items()}
        self.everywhere: dict[str, list[_Head]] = defaultdict(list)
        for heads in self.heads.values():
            for head in set(heads):
                self.everywhere[head.core].append(head)
        self.chapter_numbers = self._chapters_among(marked)
        self.located: dict[str, list[tuple[int, int]]] | None = None        # kind: (page, its number), when asked for
        self.sheets = self._sheets(pages)

    @staticmethod
    def _chapters_among(marked: list[tuple[int, int]]) -> set[int]:
        """Pages where a number alone is a chapter: 1, 2, 3 ... at more than a page each."""
        run: list[tuple[int, int]] = []
        for page, number in marked:
            if number == (run[-1][1] + 1 if run else 1):
                run.append((page, number))
        if len(run) > 1 and run[-1][0] - run[0][0] <= run[-1][1] - run[0][1]:
            return set()
        return {page for page, _ in run}

    @staticmethod
    def _sheets(pages: list[_Page]) -> tuple[int, int] | None:
        """Printer's marks stand on the first page of every folded sheet: every 8, 12 or 16 pages."""
        marked = []
        for page in pages:
            filled = _filled(page.lines)
            if len(filled) > 1 and _PRINTERS_MARK.match(_plain(page.lines[filled[-1]])):
                marked.append(page.number)
        best = max(((count, size, rest) for size in (8, 12)
                    for rest, count in Counter(n % size for n in marked).items()), default=(0, 0, 0))
        return best[1:] if best[0] >= 3 and best[0] * 5 >= len(marked) * 3 else None

    def begins_sheet(self, page: int) -> bool:
        return self.sheets is not None and page % self.sheets[0] == self.sheets[1]

    def head(self, plain: str, page: int) -> _Head:
        is_title = self._is_numbered_title(plain)
        if is_title:
            return _Head(_core(plain), self._words(plain), str(_structure(plain)[1]), True, _is_caps(plain))
        rest = self._without_number(plain)
        edge = plain.replace(rest, "", 1).strip() if rest != plain else ""
        own = edge and not _as_page_numbers(edge) & self.expected(page) and re.search(r"\d", edge)
        numbers = re.findall(r"\d+", rest) + (re.findall(r"\d+", edge) if own else [])
        return _Head(_core(rest), self._words(rest), " ".join(numbers), False, _is_caps(plain))

    @staticmethod
    def _words(plain: str) -> tuple[str, ...]:
        return tuple(filter(None, map(_core, plain.split())))

    def is_spoken_inside(self, core: str) -> bool:
        """A line that stands within pages about as often as on top of them (a speaker's name)."""
        return self.inside[core] >= 2 and self.inside[core] * 2 >= self.first[core]

    @staticmethod
    def _is_numbered_title(plain: str) -> bool:
        return _structure(plain)[0] in ("part", "chapter", "section")

    @staticmethod
    def _without_number(plain: str) -> str:
        words = plain.split()
        if len(words) > 1 and any(c.isdigit() for c in words[0]) and _as_page_numbers(words[0]):
            return " ".join(words[1:])
        if len(words) > 1 and _as_page_numbers(words[-1]) and (any(c.isdigit() for c in words[-1])
                                                                or words[-1].islower()):
            return " ".join(words[:-1])
        return plain

    def _vote(self, page: int, plain: str, votes: dict[int, set[tuple[str, int]]]) -> None:
        """Only clean numbers vote; misread ones are then judged against the result."""
        words = plain.split()
        for token in words[:1] + words[1:][-1:]:
            token = token.strip(" .,—–-[]()")
            if re.fullmatch(r"\d{1,4}", token):
                votes[page].add(("arabic", page - int(token)))
            elif re.fullmatch(r"[ivxlc]{2,7}", token) and _roman(token):
                votes[page].add(("roman", page - _roman(token)))

    def expected(self, page: int) -> set[tuple[str, int]]:
        """The number this page should carry, going by the pages around it."""
        # Sorted: of votes with one count the first is taken, and the order of a set changes from run to run.
        tally = Counter(vote for p in range(page - 25, page + 26) for vote in sorted(self.votes.get(p, ())))
        best = {vote for vote, count in tally.most_common(2) if count >= 3}
        # Unnumbered plates shift the numbers every few pages; the nearest pages know the latest shift.
        beside = Counter(vote for p in range(page - 3, page + 4) if p != page for vote in self.sure.get(p, ()))
        best.update(vote for vote, count in beside.items() if count >= 2)
        # Two pages that agree are enough where each shows the number on a line of its own.
        best.update(vote for vote in self.alone.get(page, ()) if any(
            vote in self.alone.get(p, ()) for p in range(page - _NEARBY, page + _NEARBY + 1) if p != page))
        for kind, offset in self.sure.get(page, ()):    # between two plates: it fits its neighbours' count
            before, after = ([o for p in near for k, o in self.sure.get(p, ()) if k == kind]
                             for near in (range(page - 5, page), range(page + 1, page + 6)))
            if any(low <= offset <= high <= low + 5 for low in before for high in after):
                best.add((kind, offset))
        return {(kind, page - offset) for kind, offset in best if page - offset > 0}

    def page_of(self, kind: str, number: int) -> int | None:
        """The page that carries a printed number, going by the nearest page that shows its own.

        None when no such page is near: plates in between may have moved the count (EB-465)."""
        if self.located is None:
            first: dict[tuple[str, int], int] = {}
            for page, votes in sorted(self.votes.items()):
                for own_kind, offset in votes:
                    if (own_kind, page - offset) in self.expected(page):
                        first.setdefault((own_kind, page - offset), page)
            self.located = {own: self._rising([(page, other) for (its, other), page in first.items() if its == own])
                            for own in ("arabic", "roman")}
        shown = [(abs(other - number), page - other) for page, other in self.located.get(kind, [])]
        return min(shown)[1] + number if len(shown) >= 3 and min(shown)[0] <= _FAR else None

    @staticmethod
    def _rising(shown: list[tuple[int, int]]) -> list[tuple[int, int]]:
        """The longest run of (page, number) in which the number grows, and never by more than the pages do.

        A book's own page numbers do that, plates and all; the numbers of notes on top of a page do not."""
        shown = sorted(shown)
        runs: list[list[tuple[int, int]]] = []
        for page, number in shown:
            before = [run for run in runs if run[-1][0] < page and 0 < number - run[-1][1] <= page - run[-1][0]]
            runs.append(max(before, key=len, default=[]) + [(page, number)])
        return max(runs, key=len, default=[])

    def similar_pages(self, page: int, head: _Head) -> list[tuple[int, bool]]:
        """Nearby pages with the same header, and whether it is in capitals there."""
        found = []
        for other in range(page - _NEARBY, page + _NEARBY + 1):
            same = next((h for h in self.heads.get(other, ()) if h.same_as(head)), None) if other != page else None
            if same:
                found.append((other, same.is_caps))
        return found


def _vocabulary(text: str) -> Counter:
    return Counter(_WORD.findall(re.sub(r"\*+", "", text)))


# ── Joining words and lines ───────────────────────────────────────────────


@cache
def _dictionary() -> frozenset[str]:
    """English words, or nothing where the spelling package is not installed."""
    try:
        from spellchecker import SpellChecker
        return frozenset(SpellChecker(language="en", distance=1).word_frequency.words())
    except (ImportError, OSError, ValueError):          # only hyphens the book itself explains are mended then
        return frozenset()


def _in_dictionary(word: str) -> bool:
    return word.lower() in _dictionary()


class _Words:
    """Decides whether a hyphen at a line end belongs to the word."""

    def __init__(self, text: str):
        self.seen = _vocabulary(text)
        self.lower = Counter()
        # Capitals count as a word's own spelling (USA) only inside ordinary text, not in titles.
        self.in_text = _vocabulary("\n".join(line for line in text.split("\n") if any(c.islower() for c in line)))
        for word, count in self.seen.items():
            self.lower[word.lower()] += count
        # Pieces of words cut at a line end or a page turn ("tion of the") are no words of the book.
        self.standing = {word.lower() for word in _vocabulary(
            re.sub(r"[^\W\d_]+(?:-[ \t]?[^\W\d_]+)+|[^\W\d_]+-(?=\s*\n)|(?<=\n)[^\W\d_A-Z]+", " ", text))}

    def rejoin(self, first: str, second: str) -> str:
        whole, hyphenated = (first + second).lower(), f"{first}-{second}".lower()
        if self.lower[hyphenated] > self.lower[whole]:
            return f"{first}-{second}"
        if self.lower[whole]:
            return first + second
        if second[:1].isupper() or (first.lower() in _KEEPS_HYPHEN and self.lower[second.lower()]):
            return f"{first}-{second}"
        if min(len(first), len(second)) > 2 and _in_dictionary(first) and _in_dictionary(second) and (
                not _in_dictionary(whole)):
            return f"{first}-{second}"                  # newly-baptized
        return first + second

    def _is_word(self, word: str) -> bool:
        return word in self.standing or _in_dictionary(word)

    def _is_cut(self, first: str, second: str, whole: int, hyphenated: int) -> bool:
        """``whole`` and ``hyphenated``: how often the book has the word either way."""
        if whole:
            needed = 1
            if first in _KEEPS_HYPHEN:
                needed = 3
            elif first in self.standing and second in self.standing:
                needed = 5
            return whole >= needed * hyphenated
        if second in _ENDINGS and first not in self.standing:
            return True
        if first in ("ex", "co", "re", "pre"):          # ex-pope, but expectatives
            begins = first + second[:5]
            return not self._is_word(second) and any(word.startswith(begins) for word in _dictionary())
        if first in _KEEPS_HYPHEN:
            return False
        known = _in_dictionary(first + second)
        if first in _OPENS_A_WORD:
            return known or not self._is_word(second)
        if known:
            return not (self._is_word(first) and self._is_word(second))     # to-day is meant, sup-plements is not
        # No English word: a name or another language, cut where neither half is a word. Not pell-mell.
        return (bool(_dictionary()) and hyphenated == 1 and first[-3:] != second[-3:]
                and len(first + second) <= 14 and not (_roman(first) and _roman(second))
                and not self._is_word(first) and not self._is_word(second))

    def mend(self, text: str) -> str:
        """Take out a hyphen that the OCR carried from a line end into the line (``contro-versy``).

        Only where the book has the word in one piece, and more clearly so when the hyphen could
        be meant: after a prefix, or between two words."""
        def piece(match: re.Match) -> str:
            first, second = match.group(1), match.group(2)
            whole, hyphenated = self.lower[(first + second).lower()], self.lower[f"{first}-{second}".lower()]
            return first + second if self._is_cut(first.lower(), second, whole, hyphenated) else match.group(0)

        def spaced(match: re.Match) -> str:             # "in- vented", but not "two- and three-fold"
            first, second = match.group(1), match.group(2)
            if second in _JOINS_PARTS or (not self.lower[(first + second).lower()] and not _in_dictionary(first + second)
                                          and self._is_word(first.lower()) and self._is_word(second)):
                return match.group(0)
            return self.rejoin(first, second)

        def inside(match: re.Match) -> str:             # "pre-exist-ence", but not "mother-in-law"
            whole, second = (match.group(1) + match.group(2)).lower(), match.group(2)
            known = self.lower[whole] or _in_dictionary(whole)
            return match.group(1) + second if known and not self._is_word(second) else match.group(0)

        text = re.sub(r"([^\W\d_]+)- ([^\W\d_A-Z][^\W\d_]*)", spaced, text)
        text = re.sub(r"(?<=[^\W\d_]-)([^\W\d_]{2,})-([^\W\d_A-Z][^\W\d_]*)(?![\w-])", inside, text)
        return re.sub(r"(?<![\w'’-])([^\W\d_]{2,})-([^\W\d_A-Z][^\W\d_]*)(?![\w-])", piece, text)

    def join(self, first: str, second: str, between: str = "") -> str:
        """Two pieces of one paragraph. ``between`` (a page mark) goes before a word split in two."""
        split = re.compile(r"([^\W\d_]+)-(\*{0,3})$").search(first, max(0, len(first) - 80))
        start = re.match(r"(\*{0,3})([^\W\d_]+)", second)
        if split and start:
            head, tail = first[:split.start()], second[start.end():]
            markup = "" if split.group(2) and split.group(2) == start.group(1) else split.group(2) + start.group(1)
            word = self.rejoin(split.group(1), start.group(2))
            if markup:                                  # italics end or begin inside the word
                return first[:split.start()] + between + word + markup + tail
            cut = max(head.rfind(" "), head.rfind("—")) + 1
            return head[:cut] + between + head[cut:] + word + tail
        glue = "" if re.search(r"[—–]$", first) else " "
        return f"{first}{glue}{between}{second}"


def _bare_end(text: str) -> str:
    """The end of a text without marks, markup and closing quotes."""
    text = _TOKEN.sub("", _BETWEEN_MARKS.sub("", text[-400:]))
    text = _NOTE_REF.sub("", text)
    return re.sub(r"[\s*\"'”’)\]]+$", "", text)


# A name or number follows these; their stop does not end a sentence.
_SHORT_FORM = re.compile(r"(?<![^\W\d_])(?:Sts?|Mrs?|Messrs|Drs?|Rev|Revd|Prof|Figs?|viz|i\. ?e|e\. ?g)\.$")


def _is_finished(text: str) -> bool:
    end = _bare_end(text)
    return not end or (end[-1] in ".!?:" and not _SHORT_FORM.search(end))


def _stops_short(text: str) -> bool:
    """Whether a text breaks off in mid-sentence, at a word, a comma, a hyphen or "St."."""
    end = _bare_end(text)
    return bool(re.search(r"[^\W\d_][,-]?$", end) or _SHORT_FORM.search(end))


def _is_closed_note(text: str) -> bool:
    """Notes often end without a stop: at a page number, a date or a bracket. One that ends after a
    short word and a stop ("St.", "vol.") may go on."""
    end = _bare_end(text)
    if re.search(r"(?:\d|\b[ivxlc]+)\.?$", end) or re.search(r"\b(?:ibid|id|etc|seq)\.$", end, re.I):
        return True
    return end[-1:] in ("", ".", "!", "?") and not re.search(r"(?:^|\W)[^\W\d_]{1,4}\.$", end)


def _note_refs(text: str) -> set[str]:
    """Labels of the notes a text refers to."""
    return {_label(m) for m in _NOTE_REF.finditer(text) if not _is_unit(m)}


def _label(match: re.Match) -> str:
    return next(group for group in match.groups() if group).translate(_SUPERSCRIPTS)


def _is_unit(match: re.Match) -> bool:
    return bool(match.group(3) and _AFTER_UNIT.search(match.string[max(0, match.start() - 8):match.start()]))


def _starts_lower(text: str) -> bool:
    match = re.match(r"[\s*\"'“‘(\[]*(\w)", _TOKEN.sub("", text[:400]))
    return bool(match) and match.group(1).islower()


def _last_page(block: Block) -> int:
    """The page a paragraph ends on; it may have begun on an earlier one."""
    return max([block.page] + [int(value) for kind, value in _TOKEN.findall(block.text) if kind == "p"])


def _opens_like_prose(text: str) -> bool:
    """A word and a space or a stop; not ``print(``, ``a = 8`` or an address."""
    return bool(re.match(r"[\s*\"'“‘(\[]*[^\W\d_]+(?:[-'’][^\W\d_]+)*[*\"'”’,.;:!?)\]]*(?:$|\s+(?![=+*/%<>-]=?\s))",
                         _TOKEN.sub("", text[:400])))


def _marks_apart(text: str) -> str:
    """Marks read as one ("[^82, 83, 84]") are a mark for each note, if they count up by one. Before a
    note, which cannot be a note to all of them, the first stays."""

    def apart(match: re.Match) -> str:
        numbers = [int(number) for number in match.group(1).split(",")]
        if numbers != list(range(numbers[0], numbers[0] + len(numbers))):
            return match.group(0)
        return f"[^{numbers[0]}]:" if match.group("note") else ",".join(f"[^{number}]" for number in numbers)

    return _MARKS_IN_ONE.sub(apart, text)


def _sign_notes(lines: list[str]) -> list[str]:
    """Notes marked with ``*`` or ``†`` instead of a number, where the page has both mark and note."""
    lines = [line.replace("[^*]", f"[^{_SIGNS['*']}]") for line in lines]

    def stars(text: str) -> int:
        return len(re.findall(r"(?<!\*)\*(?!\*)", text))

    for sign, label in _SIGNS.items():
        mark = re.escape(sign)
        for i in range(len(lines) - 1, 0, -1):
            note = re.match(rf"^{mark}(?!{mark})\s*(\S.*)$", lines[i].strip())
            if not note or (sign == "*" and stars(lines[i]) % 2 == 0):
                continue
            for j in range(i - 1, -1, -1):
                refs = [m for m in re.finditer(rf"(?<=[^\s*]){mark}(?!{mark})(?=[\s.,;:)!?—–-]|$)", lines[j])
                        if sign != "*" or (stars(lines[j]) % 2 and stars(lines[j][:m.start()]) % 2 == 0)]
                if refs:
                    lines[j] = f"{lines[j][:refs[-1].start()]}[^{label}]{lines[j][refs[-1].end():]}"
                    lines[i] = f"[^{label}]: {note.group(1)}"
                    break
            break
    return lines


# ── One page: edges, notes, blocks ────────────────────────────────────────


class _Reader:
    """Turns the pages into blocks, dropping what belongs to the printed page and not the text."""

    def __init__(self, pages: list[_Page], text: str, contents: list[Block]):
        self.pages = pages
        self.words = _Words(text)
        self.evidence = _Evidence(pages)
        self.contents = [_core(e.title) for e in contents if e.role != "sub"]
        self.has_notes = sum(bool(self._note_start(line)) for page in pages for line in page.lines) >= 10
        self.dropped: list[tuple[int, str, str]] = []
        self.notes: dict[int, Note] = {}
        self.report = Counter()
        self.titled: set[str] = set()                   # the headings so far
        self.title_pages = {page.number for page in pages if any(map(str.strip, page.lines)) and self._is_sparse(page)}

    def _drop(self, page: _Page, index: int, reason: str) -> None:
        self.dropped.append((page.number, reason, page.lines[index].strip()))
        self.report[f"dropped_{reason}"] += 1
        page.lines[index] = ""

    def read(self) -> None:
        recent: list[tuple[int, str]] = []
        unfinished = False
        open_refs: set[str] = set()                     # of the page before, with no note there
        last_listed: int | None = None                  # number of the last endnote, on a page of them
        for page, following in zip(self.pages, self.pages[1:] + [None]):
            self._strip_edge(page)
            self._strip_foot(page)
            self._strip_head(page, recent, unfinished)
            page.lines = self._number_notes(_sign_notes(page.lines))
            self._strip_rule(page)
            if self._lists_notes(page, open_refs, last_listed):
                body, note_lines = self._as_list(page.lines), []
                last_listed = next((int(start[0]) for start in map(self._note_start, reversed(page.lines))
                                    if start and start[0].isdigit()), None)
            else:
                # The first full line of the next page; what stands above it is a header.
                opening = next((x for x in following.lines if len(_plain(x)) >= 40), "") if following else ""
                body, note_lines = self._separate_notes(page.lines, _starts_lower(opening))
                last_listed = self._last_in_list(page.lines)
            page.notes = self._read_notes(page, note_lines)
            open_refs = set().union(*map(_note_refs, body)) - {n.label for n in page.notes} if body else set()
            page.body = body
            page.blocks = self._read_blocks(page, body)
            self.titled.update(_core(block.text) for block in page.blocks if block.kind == "heading")
            recent = [(n, t) for n, t in recent if page.number - n <= 3]
            recent += [(page.number, b.text) for b in page.blocks if b.kind == "heading" or (
                _is_caps(_plain(b.text)) and len(b.text.split()) <= 15)]
            if page.blocks:
                unfinished = page.blocks[-1].kind == "para" and not _is_finished(page.blocks[-1].text)

    def _strip_edge(self, page: _Page) -> None:
        """An empty page can show the edge of the next one: a column of line beginnings."""
        filled = _filled(page.lines)
        pieces = [page.lines[i].strip() for i in filled]
        if len(pieces) >= 8 and max(map(len, pieces)) <= 8 and sum(map(_starts_lower, pieces)) >= len(pieces) / 2 and (
                sum(not _in_dictionary(word) for piece in pieces for word in _WORD.findall(piece)) >= len(pieces) / 3):
            for i in filled:
                self._drop(page, i, "page_edge")

    # Foot: page number, printer's signature, scanner's credit.

    def _strip_foot(self, page: _Page) -> None:
        for _ in range(3):
            filled = _filled(page.lines)
            if len(filled) < 2:
                return
            last = filled[-1]
            plain = _plain(page.lines[last])
            alone = not page.lines[last - 1].strip() or any(p.match(page.lines[last - 1].strip()) for p in _NOTE_LINE)
            if _CREDIT.search(plain) and len(plain) < 60:
                self._drop(page, last, "credit")
            elif _as_page_numbers(plain) & self.evidence.expected(page.number):
                self._drop(page, last, "number")
            elif self._numbers_sheet(plain, page.number):
                self._drop(page, last, "printers_mark")
            elif _PRINTERS_MARK.match(plain) and not _hashes(page.lines[last]) and (
                    alone or re.fullmatch(r"[B-HJ-Z]|A", plain)) and (
                    self.evidence.begins_sheet(page.number) or not re.fullmatch(r"[IVXLC]+\.?|[A-Za-z]{2}\.?", plain)
                    or not _is_finished(page.lines[filled[-2]])):
                after_number = re.fullmatch(r"\d{1,4}", page.lines[last - 1].strip())
                self._drop(page, last, "printers_mark")
                if after_number:
                    self._drop(page, last - 1, "printers_mark")
            else:
                return

    def _numbers_sheet(self, plain: str, page: int) -> bool:
        """The second sheet of 16 pages has a small 2 at the foot of its first page, page 17. Of two
        small figures one may be misread."""
        if not re.fullmatch(r"\d{1,3}", plain):
            return False
        sheets = [str((number - 1) // size + 1) for kind, number in self.evidence.expected(page) for size in (8, 12, 16)
                  if kind == "arabic" and number > size and number % size == 1]
        return any(len(sheet) == len(plain) and sum(a != b for a, b in zip(sheet, plain)) <= (len(plain) > 1)
                   for sheet in sheets)

    # Head: page number and running header, in either order, on one line or two.

    def _strip_head(self, page: _Page, recent: list[tuple[int, str]], unfinished: bool) -> None:
        expected = self.evidence.expected(page.number)
        header_seen = number_seen = False
        for _ in range(3):
            filled = _filled(page.lines)
            if not filled:
                return
            first = filled[0]
            line, plain = page.lines[first], _plain(page.lines[first])
            if _CREDIT.search(plain) and len(plain) < 60:
                self._drop(page, first, "credit")
            elif re.fullmatch(r"[.,;:'’`]{1,3}", plain):
                self._drop(page, first, "speck")
            elif _number_alone(plain):
                if not _number_alone(plain) & expected:
                    return
                if (page.number in self.evidence.chapter_numbers and _hashes(line) and not unfinished
                        and len(filled) > 1 and not _starts_lower(page.lines[filled[1]])):
                    return
                self._drop(page, first, "number")
                number_seen = True
            elif not header_seen and len(plain) <= 90 and not self._begins_list([page.lines[i] for i in filled]) and (
                    self._is_header(page, line, plain, filled[1:], expected, recent, unfinished, number_seen)):
                self._drop(page, first, "header")
                header_seen = True
            else:
                return

    def _begins_list(self, lines: list[str]) -> bool:
        """Whether a page opens with an entry of a numbered list: the next numbered line goes on with the count.

        On pages of endnotes "10. Ibid., p. 77." is no page header, though "Ibid., p. 38." opens the next page and
        the page number may be 10 (EB-468). A header has its number written in another way, or is in capitals."""
        def entry(line: str) -> tuple[int, str, str] | None:
            note, listed = self._note_start(line), _LISTED_NOTE.match(line)
            if note and note[0].isdigit():
                return int(note[0]), line.strip()[0] if line.strip()[0] in "[^" else ".", note[1]
            if listed and listed.group(1):
                return int(listed.group(1)), listed.group(0).strip(" *_")[-1:].strip("0123456789"), line[listed.end():]
            return None

        first = entry(lines[0])
        if not first or _is_caps(_plain(first[2])) or _NOTES_TITLE.match(_plain(first[2])):
            return False
        following = next(filter(None, map(entry, lines[1:])), None)
        return following is not None and following[:2] == (first[0] + 1, first[1])

    @staticmethod
    def _is_sparse(page: _Page) -> bool:
        """A page of a few short lines, as title pages and dedications are."""
        lines = [line for line in page.lines if line.strip()]
        return max(map(len, lines)) < 90 and sum(len(line.split()) for line in lines) < 80

    def _shortens(self, plain: str, following: str) -> bool:
        """Whether a line at a page top is the page header made from the section title right below it."""
        title = _plain(following)
        mine, role = _stems(plain), _structure(title)[0]
        return (role == "section" and bool(_hashes(following)) and len(mine) >= 2 and mine < _stems(title)
                and not any(_alike(_core(plain), entry, 0.75) for entry in self.contents))

    def _is_header(self, page: _Page, line: str, plain: str, below: list[int], expected: set[tuple[str, int]],
                   recent: list[tuple[int, str]], unfinished: bool, number_above: bool) -> bool:
        if _NOTES_OF_PAGES.match(plain):
            return True
        numbered_title = self.evidence._is_numbered_title(plain)
        for values, _rest in _edge_numbers(plain):
            if values & expected and not numbered_title and len(plain.split()) <= 14:
                return True
        head = self.evidence.head(plain, page.number)
        core = head.core
        has_number = any(_as_page_numbers(_plain(page.lines[i])) & expected for i in below[:1])
        if len(core) >= 3 and has_number and not (_is_marked(line) or numbered_title or _starts_lower(plain)):
            return True                                 # a title has its text below it, not the page number
        if len(core) < 3 or self.evidence.is_spoken_inside(core):
            return False
        similar = self.evidence.similar_pages(page.number, head)
        following = next((page.lines[i] for i in below if not _as_page_numbers(_plain(page.lines[i]))), "")
        cuts_sentence = unfinished and _starts_lower(following) and not _hashes(following)
        # A title comes first, and the pages after it repeat it (EB-469). A half-title gives it before its time.
        earlier = [(other, caps) for other, caps in similar if other < page.number and other not in self.title_pages]
        if not earlier and (_hashes(line) or _is_caps(plain)) and not cuts_sentence and self._is_sparse(page):
            return False                                # the title page: the headers repeat its title
        if not similar and sum(h.same_as(head) for h in self.evidence.everywhere[core]) < 4:
            if numbered_title or _starts_lower(plain) or not _is_marked(line) or len(plain.split()) > 10:
                return False
            if _hashes(line) and _MATTER.match(plain) and not has_number:
                return False                            # a preface has its own title, once
            return cuts_sentence or (has_number and unfinished) or self._shortens(plain, following)
        given = 0 if numbered_title else sum(_alike(core, entry, 0.75) for entry in self.contents)
        opens = (bool(_hashes(line)) and not (has_number or number_above or core in self.titled)
                 and bool(given or _MATTER.match(plain)))
        if cuts_sentence or (unfinished and not _is_caps(plain) and not opens):
            return True
        if numbered_title and not similar:
            return False                                # Chapter III of another part of the book heads no page near here
        # The same words head other pages. Is this one the title they repeat? Only if most of them are not in capitals:
        # among headers in capitals, the one first page that prints the title in small letters is no contrast (EB-432).
        # The first copy, that is: once a page has the words in small letters, those in capitals repeat them as well.
        if (_is_caps(plain) and similar and sum(caps for _, caps in similar) * 2 <= len(similar)
                and all(caps for _, caps in earlier)):
            return False
        if has_number and similar and not _hashes(line):
            return True                                 # a title has its text below it, not the page number
        headings = [text for _, text in recent] + [
            page.lines[i] for i in below if _hashes(page.lines[i]) or _is_standalone_title(_plain(page.lines[i]))]
        before = [page.number - other for other, _ in similar if other < page.number]
        if not _is_marked(line) and len(similar) < 2 and not any(_alike(core, _core(text)) for text in headings):
            return False                                # twice the same line is not yet a header
        all_through = sum(h.same_as(head) for h in self.evidence.everywhere[core]) >= max(8, self.evidence.pages / 5)
        so_far = sum(_core(self.evidence._without_number(_plain(text))) == core for *_, text in self.dropped)
        headed_since = given == 1 and so_far >= 3       # that title has had its page and headed others since
        if before and (min(before) <= 2 or len(similar) >= 3 or all_through):
            return bool(earlier) or not _hashes(line)
        if before:
            return headed_since                         # a header stands on every page, or every other one
        mine = _stems(plain)
        for heading in headings:
            theirs = _stems(heading)
            if _alike(core, _core(_structure(_plain(heading))[2])) or (
                    mine and len(mine & theirs) >= len(mine) / 2 and not opens):
                return True
        if self.contents and not numbered_title:
            return headed_since or not (given or opens)
        return not (_hashes(line) or _is_caps(plain))

    # Notes.

    @staticmethod
    def _note_start(line: str) -> tuple[str, str] | None:
        for pattern in _NOTE_LINE:
            match = pattern.match(line.strip())
            if match:
                return match.group(1).translate(_SUPERSCRIPTS), match.group(2)
        return None

    def _number_notes(self, lines: list[str]) -> list[str]:
        """Give notes whose number was lost or read as a plain figure the number that is next in the count.

        A line that only starts with a figure is a note in a book with notes at the foot of its pages,
        where the count goes on, or begins right at the end of the page."""
        pieces: list[str] = []
        for line in lines:
            is_note = self._note_start(line) or _CARET_NOTE.match(line.strip())
            pieces += re.split(r"(?<=\S)\s+(?=\^\s*[^\W\d_])", line) if is_note else [line]
        filled = _filled(pieces)
        count = 0
        for position, i in enumerate(filled):
            line = pieces[i].strip()
            start, caret, figure = self._note_start(line), _CARET_NOTE.match(line), _FIGURE_NOTE.match(line)
            if start:
                count = int(start[0]) if start[0].isdigit() else count
            elif caret:
                count += 1
                pieces[i] = f"[^{count}]: {caret.group(1)}"
            elif figure and self.has_notes and int(figure.group(1)) == count + 1:
                below = [pieces[j].strip() for j in filled[position + 1:]]
                if count or len(below) <= 2 or any(re.match(r"(?:2\s|\^|²|\[\^2)", text) for text in below[:4]):
                    count += 1
                    pieces[i] = f"[^{count}]: {figure.group(2)}"
        # "¹" is in the text and the notes begin with "²": a short line above them, below a sentence that
        # the page cuts, is the first note.
        first = next((n for n, i in enumerate(filled) if self._note_start(pieces[i])), 0)
        if first >= 2:
            label, line = self._note_start(pieces[filled[first]])[0], pieces[filled[first - 1]].strip()
            lost = str(int(label) - 1) if label.isdigit() else ""
            refs = {_label(m) for i in filled[:first - 1] for m in _NOTE_REF.finditer(pieces[i])}
            labels = {(self._note_start(pieces[i]) or ("",))[0] for i in filled}
            if (lost in refs - labels and len(line.split()) <= 25 and not _starts_lower(line) and not _hashes(line)
                    and not _NOTE_REF.search(line) and not _is_caption(line) and _stops_short(pieces[filled[first - 2]])):
                pieces[filled[first - 1]] = f"[^{lost}]: {line}"
        return pieces

    def _strip_rule(self, page: _Page) -> None:
        """The line the OCR draws between text and notes is not a scene break."""
        filled = _filled(page.lines)
        for i, following in zip(filled, filled[1:]):
            if _BREAK.match(page.lines[i]) and self._note_start(page.lines[following]):
                page.lines[i] = ""

    @staticmethod
    def _last_in_list(lines: list[str]) -> int | None:
        """The last number on a page of endnotes that are numbered with plain figures ("63 Smith, p. 4.")."""
        filled = [line for line in lines if line.strip()]
        numbers = [int(match.group(1)) for match in map(_LISTED_NOTE.match, filled) if match and match.group(1)]
        in_order = sum(after == before + 1 for before, after in zip(numbers, numbers[1:]))
        return numbers[-1] if len(numbers) >= 3 and in_order * 2 >= len(filled) else None

    def _lists_notes(self, page: _Page, open_refs: set[str], last_listed: int | None) -> bool:
        """Whether the "notes" of a page are its text: endnotes, or numbered verses.

        Nothing on this page or left open on the last one refers to most of them, and they follow a
        heading, carry on the numbers of the page before, or have next to no other text above them. A page
        that opens with the title "Notes" lists them in any case: the marks left open on the page before,
        the last one of the text, may have the numbers of the first chapter's notes (EB-468)."""
        starts = [i for i, line in enumerate(page.lines) if self._note_start(line)]
        if not starts:
            return False
        above = [_plain(line) for line in page.lines[:starts[0]] if line.strip()]
        if any(map(_NOTES_TITLE.match, above)) and max(len(line.split()) for line in above) <= 15:
            return True
        labels = [self._note_start(page.lines[i])[0] for i in starts]
        rest = [line for i, line in enumerate(page.lines) if i not in starts]
        used = set(open_refs).union(*map(_note_refs, rest))
        if sum(label in used for label in labels) * 2 >= len(labels):
            return False
        if last_listed is not None and labels[0].isdigit() and int(labels[0]) in (1, last_listed + 1):
            return True
        above = [line for line in page.lines[:starts[0]] if line.strip()]
        if not above or _hashes(above[-1]):
            return True
        words = sum(len(line.split()) for line in rest if not _hashes(line))
        return len(labels) >= 3 and words * 4 < sum(len(page.lines[i].split()) for i in starts)

    def _as_list(self, lines: list[str]) -> list[str]:
        """Endnotes as numbered paragraphs; numbers set as superscripts stay as they are."""
        result: list[str] = []
        for line in lines:
            start = self._note_start(line)
            if start:
                result.append("")
                if line.strip()[0] in "[^" and start[0].isdigit():
                    line = f"{start[0]}. {start[1]}"
            result.append(line)
        return result

    def _separate_notes(self, lines: list[str], text_goes_on: bool) -> tuple[list[str], list[str]]:
        """Body lines and note lines. Text below a note is more of the note, unless a heading further
        down shows that the page went on (a notice under the end of another), or the note is finished
        and the text takes up where the body stopped (two columns, two pages in one scan).

        Not if the sentence the body stops in is the one the next page goes on with (``text_goes_on``)."""
        starts = [i for i, line in enumerate(lines) if self._note_start(line)]
        if not starts:
            return lines, []
        last_heading = max((i for i, line in enumerate(lines) if _hashes(line)), default=-1)
        ends = _is_finished(next(x for x in reversed(lines) if x.strip()))
        body, notes, in_note = [], [], False
        for i, line in enumerate(lines):
            if self._note_start(line):
                in_note = True
            elif in_note and i <= last_heading and (_hashes(line) or not lines[i - 1].strip()):
                in_note = not line.strip()
            elif in_note and line.strip() and _is_picture_text(lines[i:]) and (
                    _is_caption(line) or not lines[i - 1].strip()):
                in_note = False                         # a picture at the foot of the page
                body.append("")
            elif in_note and line.strip() and not lines[i - 1].strip():
                last_text = next((x for x in reversed(body) if x.strip()), "")
                last_note = next((x for x in reversed(notes) if x.strip()), "")
                below = next((x for x in lines[i:] if x.strip() and not _is_caption(x)), line)
                in_note = not (_is_closed_note(last_note) and last_text and any(
                    _is_finished(last_text) != _starts_lower(x) for x in (line, below))) or (
                    text_goes_on and ends and _stops_short(last_text))
            (notes if in_note else body).append(line)
        return body, notes

    def _one_note_a_line(self, lines: list[str]) -> list[str]:
        """Short notes stand side by side: a line is cut where the next number in the count begins."""
        starts = {start[0] for start in map(self._note_start, lines) if start}
        result: list[str] = []
        label = ""
        for line in lines:
            start = self._note_start(line)
            label = start[0] if start else label
            begin = 0
            for gap in _BEFORE_NOTE.finditer(line):
                inner = self._note_start(line[gap.end():])
                if inner and label.isdigit() and inner[0] == str(int(label) + 1) and inner[0] not in starts:
                    result.append(line[begin:gap.start()])
                    begin, label = gap.end(), inner[0]
            result.append(line[begin:])
        return result

    def _read_notes(self, page: _Page, lines: list[str]) -> list[Note]:
        notes: list[Note] = []
        groups: list[tuple[str, list[str]]] = []
        for line in self._one_note_a_line(lines):
            start = self._note_start(line)
            if start:
                groups.append((start[0], [start[1]]))
            elif groups:
                groups[-1][1].append(line)
        for label, texts in groups:
            paragraphs = [text for text, _ in self._paragraphs(texts, keep_lines=False)]
            if not paragraphs:                          # a bare number that the transcription gave twice
                continue
            if re.sub(r"\W", "", _NOTE_REF.sub("", "".join(paragraphs))) in ("", label):
                self.report["empty_notes"] += 1         # "[^29]: 29": its note stands elsewhere (EB-468)
                continue
            note = Note(len(self.notes) + 1, label, "\n".join(paragraphs), page.number)
            self.notes[note.key] = note
            notes.append(note)
        return notes

    # Paragraphs and headings.

    def _paragraphs(self, lines: list[str], keep_lines: bool = True) -> list[tuple[str, str]]:
        """Paragraphs of a run of text lines, each with its kind: ``wrapped`` if its lines were the
        printed ones, ``para``, or ``line`` for verse, index entries and other lines kept as they are."""
        lines = [line.strip() for line in lines]
        runs: list[list[str]] = [[]]
        for line in lines:
            caption = _CAPTION_LINE.match(_plain(line)) if runs[-1] else None
            if caption and (caption.group(1) or _is_finished(runs[-1][-1])):
                runs.append([line])                     # no blank line above the caption
            elif line:
                runs[-1].append(line)
            elif runs[-1]:
                runs.append([])
        runs = [run for run in runs if run]
        filled = [line for run in runs for line in run]
        lengths = sorted(map(len, filled))
        width = lengths[int(len(lengths) * 0.8)] if lengths else 0
        wrapped = self._is_hard_wrapped(runs, width)
        result: list[tuple[str, str]] = []
        for run in runs:
            if _is_caption(run[0]):
                lines_of_it = next((n for n, line in enumerate(run[:4], 1) if _is_finished(line)), 1)
                result.append((" ".join(run[:lines_of_it]), "para"))
                run = run[lines_of_it:]
                if not run:
                    continue
            if keep_lines and not wrapped and self._is_set_in_lines(run, lengths[-1]):
                result += [(line, "line") for line in run]
                continue
            previous, count = "", None
            for line in run:
                item = _LISTED_NOTE.match(line)
                number = int(item.group(1)) if item and item.group(1) else None
                goes_on = number is not None and count is not None and number == count + 1
                count = number if goes_on or not previous else count    # the next in a list, not a wrapped line
                if previous and not goes_on and (not _is_finished(previous) or _starts_lower(line)
                                                 or (wrapped and len(previous) >= 0.85 * width)):
                    result[-1] = (self.words.join(result[-1][0], line), result[-1][1])
                else:
                    result.append((line, "wrapped" if wrapped else "para"))
                previous = line
        return result

    @staticmethod
    def _is_hard_wrapped(runs: list[list[str]], width: int) -> bool:
        """Lines of one width, broken wherever the width ran out, not where a new thing begins."""
        inner = [line for run in runs for line in run[:-1]]
        following = [line for run in runs for line in run[1:]]
        if sum(map(len, runs)) < 4 or not inner or width < 30 or max(len(x) for run in runs for x in run) > 100:
            return False
        if sum(x[-1].isdigit() for x in inner) > len(inner) / 2:
            return False                                # an index
        if len(inner) < 3:
            return True
        begins = sum(not _starts_lower(line) for line in following) / len(following)
        full = sum(len(line) >= 0.75 * width for line in inner) / len(inner)
        return begins < 0.8 and (full >= 0.5 or begins < 0.5)

    @staticmethod
    def _is_set_in_lines(run: list[str], longest: int) -> bool:
        """Short lines the OCR kept apart on a page where a paragraph is one long line."""
        if len(run) < 2 or max(map(len, run)) > 75 or (len(run) == 2 and longest <= 100):
            return False
        return not any(re.search(r"[^\W\d_]-$", line) for line in run) and not all(map(_is_caps, run))

    def _read_blocks(self, page: _Page, lines: list[str]) -> list[Block]:
        blocks: list[Block] = []
        buffer: list[str] = []

        def flush() -> None:
            for text, kind in self._paragraphs(buffer):
                plain = _plain(text)
                if kind == "line" and not _is_standalone_title(plain):
                    blocks.append(Block("line", text, page.number))
                    continue
                title = _is_standalone_title(plain) or (
                    _is_caps(plain) and len(plain.split()) <= 12 and len(buffer) <= 2
                    and any(len(w) >= 3 for w in _WORD.findall(plain)) and not plain.endswith((",", ";")))
                blocks.append(Block("heading" if title else "para", text, page.number, wrapped=kind == "wrapped"))
            buffer.clear()

        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line:
                # A blank line ends the paragraph; keep it in the buffer so lengths are judged together.
                buffer.append("")
            elif _BREAK.match(line):
                flush()
                blocks.append(Block("break", "* * *", page.number))
            elif _hashes(line):
                flush()
                previous = blocks[-1] if blocks else None
                text = re.sub(r"^#{1,6}\s+", "", line)
                adjacent = i > 0 and _hashes(lines[i - 1]) and previous is not None
                if not _plain(text) or (_starts_lower(text) and not _is_standalone_title(_plain(text))):
                    buffer.append(text)
                elif _is_caption(text):
                    blocks.append(Block("para", text, page.number))
                elif (adjacent and previous.hashes == _hashes(line) and _structure(_plain(text))[0] == "named"
                      and _structure(_plain(previous.text))[0] == "named" and not _bare_number(_plain(previous.text))):
                    previous.text = f"{previous.text} {text}"
                else:
                    blocks.append(Block("heading", text, page.number, hashes=_hashes(line)))
            elif re.match(r"<table\b", line, re.I):
                flush()
                collected = [line]
                while "</table>" not in collected[-1].lower() and i + 1 < len(lines):
                    i += 1
                    collected.append(lines[i].strip())
                blocks.append(Block("table", "\n".join(collected), page.number))
            elif re.fullmatch(r"\|.*\|", line):
                flush()
                collected = [line]
                while i + 1 < len(lines) and re.fullmatch(r"\|.*\|", lines[i + 1].strip()):
                    i += 1
                    collected.append(lines[i].strip())
                blocks.append(Block("table", "\n".join(collected), page.number))
            elif re.match(r">(?:\s|[^\W\d_])", line):
                flush()
                collected = [line[1:].strip()]
                while i + 1 < len(lines) and lines[i + 1].strip().startswith(">"):
                    i += 1
                    collected.append(lines[i].strip().lstrip(">").strip())
                verse = False
                for text, kind in self._paragraphs(collected):
                    if verse and kind == "line":
                        blocks[-1].text += f"\n{text}"
                    else:
                        blocks.append(Block("para" if _is_caption(text) else "quote", text, page.number))
                    verse = kind == "line"
            else:
                buffer.append(line)
            i += 1
        flush()
        return blocks


# ── Printed contents ──────────────────────────────────────────────────────


def _contents_lines(page: _Page) -> list[str]:
    """Lines of a contents page; a table becomes one line per row."""
    text = "\n".join(page.lines)
    text = re.sub(r"</tr\s*>", "\n", text, flags=re.I)
    text = re.sub(r"</t[dh]\s*>", " ", text, flags=re.I)
    text = re.sub(r"</?(?:table|tbody|thead|tr|td|th)\b[^>]*>", "", text, flags=re.I)
    lines = [re.sub(r"\s*\|\s*", " ", line).strip() if line.strip().startswith("|") else line for line in text.split("\n")]
    return [line for line in lines if not re.fullmatch(r"[\s|:-]+", line or "x")]


def _looks_like_contents(lines: list[str]) -> bool:
    filled = [_plain(line) for line in lines if line.strip()]
    entries = [p for p in filled if _PAGE_AT_END.match(p) or _LEADERS.search(p)]
    return len(entries) >= 2 and len(entries) >= 0.35 * len(filled)


def _is_headed_contents(page: _Page) -> bool:
    heads = [_core(_Evidence._without_number(_plain(page.lines[i]))) for i in _filled(page.lines)[:3]]
    return any(head in ("contents", "tableofcontents") for head in heads)


def _find_contents(pages: list[_Page]) -> list[_Page]:
    for position, page in enumerate(pages[:40]):
        if not _is_headed_contents(page) or _lists_nothing(page, pages[position + 1:], pages[position + 1:40]):
            continue
        found = [page]
        for following in pages[position + 1:]:
            if not _is_headed_contents(following) and not _looks_like_contents(_contents_lines(following)):
                break
            found.append(following)
        return found
    return []


def _lists_nothing(page: _Page, later: list[_Page], front: list[_Page]) -> bool:
    """A page headed Contents that is not the contents, because a page further on is (EB-465).

    The word shows through from the contents page behind it and is read on a dedication. Such a page has
    no entries with page numbers, and its lines are no titles: hardly any comes back later in the book.
    """
    if _looks_like_contents(_contents_lines(page)) or not any(
            _is_headed_contents(other) and _looks_like_contents(_contents_lines(other)) for other in front):
        return False
    lines = {_core(_plain(line)) for line in _contents_lines(page)} - {"", "contents", "tableofcontents"}
    return len(lines & {_core(_plain(line)) for other in later for line in other.lines}) < 2


def _take_out_false_contents_heads(pages: list[_Page], contents: list[_Page]) -> list[tuple[int, str, str]]:
    """The word Contents on the pages passed over for the real contents page."""
    taken = []
    for page in pages:
        if not contents or page is contents[0]:
            break
        if _is_headed_contents(page):
            at = next(i for i in _filled(page.lines)
                      if _core(_Evidence._without_number(_plain(page.lines[i]))) in ("contents", "tableofcontents"))
            taken.append((page.number, "contents_head", page.lines[at].strip()))
            page.lines[at] = ""
    return taken


def _title_above_contents(page: _Page) -> _Page | None:
    """Title lines over the word Contents are no entries of it."""
    for i in _filled(page.lines)[:3]:
        if _core(_Evidence._without_number(_plain(page.lines[i]))) in ("contents", "tableofcontents"):
            if not any(len(_core(line)) >= 3 and not _as_page_numbers(_plain(line)) for line in page.lines[:i]):
                return None
            title = _Page(page.number, page.lines[:i])
            page.lines = page.lines[i:]
            return title
    return None


def _text_on_contents_page(pages: list[_Page]) -> _Page | None:
    """In a short work the text begins on the contents page: at a title the contents has just listed."""
    seen: set[tuple[str, str]] = set()
    for page in pages:
        for i, line in enumerate(page.lines):
            plain = _plain(line)
            match = _PAGE_AT_END.match(plain)
            key = (_core(match.group(1) if match else plain), " ".join(re.findall(r"\d+", match.group(1) if match else plain)))
            below = [_plain(x) for x in page.lines[i + 1:] if x.strip()][:3]
            if _hashes(line) and key in seen and any(
                    _is_finished(_NOTE_REF.sub("", x)) and not _PAGE_AT_END.match(x) for x in below):
                text = _Page(page.number, page.lines[i:])
                page.lines = page.lines[:i]
                return text
            if key[0] and "contents" not in key[0]:
                seen.add(key)
    return None


def _read_contents(pages: list[_Page], last_page: int) -> list[Block]:
    """Entries of the printed contents, wrapped lines joined and dotted leaders removed."""
    entries: list[Block] = []
    buffer = ""

    def add(text: str, page: int, printed: str = "") -> None:
        text = re.sub(r"\*+", "", _LEADERS.sub("", text)).strip(" ,.·…")
        text = re.sub(r"[\s.]+(?:PAGES?|Pages?)$", "", text) if printed else text
        text = re.sub(r"[,.]([”\"’])$", r"\1", text)
        if not text:
            return
        role, number, title = _structure(text)
        if role == "section":
            text = re.sub(r"^(?:§+|sect(?:ion)?\b\.?)\s*", "§ ", text, flags=re.I)
        values = _as_page_numbers(printed) if printed else set()
        wanted = "arabic" if printed.isdigit() else "roman"
        number_on_page = next((n for kind, n in values if kind == wanted), None)
        untitled_chapter = entries and entries[-1].role in ("part", "chapter", "section") and not entries[-1].title
        if untitled_chapter and (role == "named" or role == "matter" and entries[-1].role == "chapter"
                                 and entries[-1].printed_page is None):     # Chapter One, called "Introduction"
            entries[-1].title = title
            entries[-1].text = f"{entries[-1].text}. {text}"
            if values and entries[-1].printed_page is None:
                entries[-1].printed_page, entries[-1].anchor = number_on_page, wanted
            return
        entries.append(Block("contents", text, page, role=role, number=number, title=title.strip(" .,"),
                             printed_page=number_on_page, anchor=wanted if values else ""))

    def page_at_end(plain: str) -> re.Match | None:
        """The line's page number, unless it is a year in the title ("The Crash of 1929")."""
        match = _PAGE_AT_END.match(re.sub(r"(?<=\d)\s*[–—-]\s*\d{1,4}\.?$", "", plain))      # 29-47: from page 29
        if (match and re.fullmatch(r"1\d{3}|20\d\d", match.group(2)) and int(match.group(2)) > last_page + 60
                and not _LEADERS.search(plain)):
            return None
        return match

    def is_entry(plain: str) -> bool:
        """Not the page's own heading, number or column title."""
        heads = {_core(plain), *(_core(rest) for _, rest in _edge_numbers(plain))}      # "viii CONTENTS"
        return not (not plain or plain.strip(".").lower() in ("page", "pages") or re.fullmatch(r"[ivxlc\d]{1,6}", plain)
                    or heads & {"contents", "tableofcontents"})

    def begins_numbered_title(plain: str) -> int | None:
        """The number of a line like "3. The Old Mill" or "Three The Old Mill", or of a number alone."""
        if _is_numeral(plain):
            return _numeral(plain.strip(" ."))
        match = _NUMBERED.match(plain)
        if not match or not re.match(r"\W*[A-ZÀ-Þ]", match.group(2)) or plain.startswith("I "):
            return None
        return _numeral(match.group(1))

    def runs_over(text: str) -> bool:
        """A number alone goes on in the next line, and a line that ends in a comma, a dash or a small word."""
        return _is_numeral(text) or bool(re.search(r"[,—–-]$", text)) or text.split()[-1].lower() in _SMALL_WORDS

    texts = [_plain(line) for page in pages for line in _contents_lines(page)]
    texts = [plain for plain in texts if _core(plain) not in ("", "contents", "tableofcontents")]
    has_numbers = sum(bool(page_at_end(plain)) for plain in texts) * 3 >= len(texts)
    last, width = "", 0                                 # the printed line before this one; the longest on the page
    lists: set[str] = set()                             # lists below the contents: illustrations, maps
    count = 0                                           # the number of the last numbered title

    def runs_on() -> bool:
        """A description below a chapter title goes on where its line was full."""
        return (len(last) >= max(60, 0.75 * width) and entries and entries[-1].role in ("part", "chapter", "section")
                and bool(entries[-1].title) and ("—" in buffer or not buffer.endswith(".")))

    for page, following in zip(pages, pages[1:] + [None]):
        width = max((len(_plain(line)) for line in _contents_lines(page)), default=0)
        for line in _contents_lines(page):
            plain = _plain(line)
            title = _core(_Evidence._without_number(plain))
            if not is_entry(plain) or title in lists:
                continue
            role = _structure(plain)[0]
            if _LIST_OF.match(plain.strip(" .")) and (_hashes(line) or _is_caps(plain)):
                if buffer:
                    add(buffer, page.number)
                buffer, last = "", plain
                lists.add(title)
                entries.append(Block("heading", plain, page.number, hashes=2, role="matter"))
                continue
            if buffer and (role in ("part", "chapter", "section") or _structure(buffer)[0] == "matter" or (
                    role == "matter" and not runs_over(buffer)) or not (
                    has_numbers or _is_numeral(buffer) or _starts_lower(plain) or re.search(r"[,—–-]$", buffer)
                    or runs_on())):
                add(buffer, page.number)
                buffer = ""
            last = plain
            number = begins_numbered_title(plain)
            if number in (count + 1, 1):
                if buffer and not runs_over(buffer):
                    add(buffer, page.number)             # a part's title or an author's name above the next title
                    buffer = ""
                count = number
            if _is_numeral(plain):                       # a chapter number above its title
                if buffer and not _is_numeral(buffer):
                    add(buffer, page.number)
                buffer = plain
                continue
            match = page_at_end(plain)
            joined = buffer[:-1] if re.search(r"[^\W\d_]-$", buffer) else buffer if (
                not buffer or buffer[-1] in "—–" or plain[0] in "—–") else f"{buffer} "
            if match and (role != "chapter" or match.group(1).strip(" .,").lower() not in ("chapter", "part", "book")):
                add(joined + match.group(1), page.number, match.group(2))
                buffer = ""
            elif _LEADERS.search(plain) or _hashes(line) or _is_caps(plain) or re.search(r"[—–]$", plain) and (
                    role == "section"):
                add(joined + plain.rstrip("—– "), page.number)
                buffer = ""
            elif _PAGE_AT_END.match(plain):
                add(joined + plain, page.number)
                buffer = ""
            else:
                buffer = joined + plain
        next_entry = next(filter(is_entry, map(_plain, _contents_lines(following))), "") if following else ""
        if buffer and not _starts_lower(next_entry):
            add(buffer, page.number)
            buffer = ""
    in_list = False
    for entry in entries:
        in_list = in_list or entry.kind == "heading"
        if in_list and entry.kind == "contents":
            entry.role, entry.level = "sub", 1
    _number_titles(entries)
    if any(e.role in ("chapter", "section") for e in entries):
        for above, entry in zip([None] + entries, entries):
            if entry.role != "named":
                continue
            entry.role = "sub"                          # below numbered chapters, unnumbered lines are details
            if len(entry.text.split()) > 15 or re.search(r"\w[.?!]\s?—", entry.text):
                # A description; its page is the chapter's.
                if above is not None and above.role in ("part", "chapter", "section") and above.printed_page is None:
                    above.printed_page, above.anchor = entry.printed_page, entry.anchor
                entry.printed_page, entry.anchor = None, ""
    return entries


def _number_titles(entries: list[Block]) -> None:
    """Titles with a number before them ("One The Old Mill", "1. The Old Mill") get that number, where the numbers
    count on. Where they go on counting over sections, the sections are the parts of the book and the titles its
    chapters (EB-466); numbers that begin again in every section are details of it."""
    found = []
    for entry in entries:
        match = _NUMBERED.match(entry.text) if entry.kind == "contents" and entry.role == "named" else None
        if match and _numeral(match.group(1)) is not None:
            found.append((entry, _numeral(match.group(1)), match.group(1), match.group(2)))
    numbers = [number for _, number, _, _ in found]
    steps = list(zip([0] + numbers, numbers))
    if len(found) < 3 or sum(number in (before + 1, 1) for before, number in steps) < 0.8 * len(found):
        return
    for entry, number, printed, title in found:
        entry.number, entry.title, entry.text = number, title.strip(" .,"), f"{printed}. {title}"
    place = {id(entry): i for i, entry in enumerate(entries)}
    first, last = place[id(found[0][0])], place[id(found[-1][0])]
    sections = [entry for entry in entries if entry.role == "section"]
    if (any(entry.role == "chapter" for entry in entries) or any(number <= before for before, number in steps)
            or not any(first < place[id(section)] < last for section in sections)):
        return
    for entry, *_ in found:
        entry.role = "chapter"
    for section in sections:
        numeral = re.match(r"§ (\w+)", section.text)
        section.role = "part"
        section.text = f"Section {numeral.group(1) if numeral else section.number}" + f". {section.title}" * bool(section.title)


# ── The whole book ────────────────────────────────────────────────────────


def _display_pages(reader: _Reader) -> None:
    """Title pages and printer's imprints: short lines set in the middle, not headings."""
    pages = reader.pages

    def is_display(page: _Page, longest_sentence: int) -> bool:
        if any(b.kind == "heading" and any(_alike(_core(b.text), entry) for entry in reader.contents)
               for b in page.blocks):
            return False
        words = [len(_LEADERS.sub(" ", _plain(b.text)).split()) for b in page.blocks]
        has_title = any(b.kind == "heading" for b in page.blocks)
        structured = any(b.kind == "heading" and (_is_numeral(_plain(b.text)) or _structure(_plain(b.text))[0] != "named")
                         for b in page.blocks)
        prose = any(b.kind == "para" and n > longest_sentence and _is_finished(b.text) and not _LEADERS.search(b.text)
                    for b, n in zip(page.blocks, words))
        imprint = sum(words) < 80 and not any(c.islower() for b in page.blocks for c in _plain(b.text))
        return not structured and (imprint or (has_title and not prose and sum(words) < 80))

    for ordered, longest_sentence in ((pages, 11), (pages[::-1], 3)):
        for page in ordered:
            if not page.blocks:
                continue
            if page.notes or not is_display(page, longest_sentence):
                break
            for i in _filled(page.lines):
                if _SHELF_MARK.match(_plain(page.lines[i])):
                    reader._drop(page, i, "shelf_mark")
            lines = [line for line in page.lines if line.strip()]
            page.blocks = [Block("break", "* * *", page.number) if _BREAK.match(line) else Block("display", re.sub(r"^#{1,6}\s+", "", _LEADERS.sub(" ", line).strip()), page.number,
                                 hashes=_hashes(line)) for line in lines]


def _find_plates(reader: _Reader) -> None:
    """A page of a picture and its few words, inside a sentence of the text. They belong to the picture
    if the sentence does not go on in them but on the page after, or if they have a title that the
    printed contents does not know."""

    def has_unknown_title(page: _Page, titles: list[str]) -> bool:
        return len(reader.contents) >= 5 and all(
            _structure(title)[0] == "named" and not _is_numeral(title)
            and not any(_alike(_core(title), entry, 0.75) for entry in reader.contents) for title in titles) and not any(
            b.kind == "para" and (_starts_lower(b.text) or (_is_finished(b.text) and not _is_caption(b.text)))
            for b in page.blocks)

    cut = False                                         # the last paragraph runs on over this page
    for i, page in enumerate(reader.pages):
        titles = [_plain(b.text) for b in page.blocks if b.kind == "heading"]
        below = next((b for p in reader.pages[i + 1:i + 4] for b in p.blocks
                      if re.search(r"[^\W\d_]{2}", b.text) and not _is_caption(b.text)), None)
        if (cut and page.blocks and not page.notes and below is not None and below.kind == "para"
                and sum(len(b.text.split()) for b in page.blocks) < 30
                and all(b.kind in ("heading", "para") for b in page.blocks)
                and (has_unknown_title(page, titles) if titles else
                     _is_finished(page.blocks[-1].text) and _starts_lower(below.text))):
            for block in page.blocks:
                block.kind, block.role = "para", "plate"
        text = [b for b in page.blocks if b.role != "plate" and not _is_caption(b.text)]
        if text:
            cut = text[-1].kind == "para" and len(text[-1].text.split()) > 12 and _stops_short(text[-1].text)


def _map_words(reader: _Reader, noted: set[int]) -> None:
    """A picture inside a sentence whose own words the OCR read as lines (EB-425): a bare figure mark, or the model's
    note on a picture, then the words printed inside the picture (places, a date, the scale, the engraver), then its
    title in capitals; the sentence stops above the picture and goes on below the title. The mark and the title become
    the caption, which the sentence then goes on over. The words inside the picture are left out: the picture shows
    them. Without that evidence, or without a title in capitals to say where the picture ends, nothing changes."""

    def beside(block: Block) -> bool:
        plain = _plain(block.text)
        size = len(plain.split())
        return block.kind in ("para", "line") and (size <= 6 or (_is_caps(plain) and size <= 25))

    def is_title(block: Block) -> bool:
        plain = _plain(block.text)
        return (_is_caps(plain) and not _is_caption(block.text)
                and sum(len(word) > 1 for word in _WORD.findall(plain)) >= _TITLE_WORDS)

    flat = [(page, block) for page in reader.pages for block in page.blocks]
    i = -1
    while i + 1 < len(flat):
        i += 1
        above = flat[i][1]
        if (above.kind != "para" or len(above.text.split()) <= 6 or not _stops_short(above.text)
                or _is_caption(above.text)):
            continue
        j = i + 1
        while j < len(flat) and beside(flat[j][1]):
            j += 1
        if j == i + 1 or j == len(flat):
            continue
        page, below = flat[i + 1][0], flat[j][1]          # a picture and its words lie on one page
        run = [block for _, block in flat[i + 1:j]]
        marks = [block for block in run if _BARE_MARK.match(_plain(block.text))]
        title: list[Block] = []
        for block in reversed(run):
            if not is_title(block):
                break
            title.insert(0, block)
        goes_on = below.kind == "para" and len(below.text.split()) > 6 and _starts_lower(below.text) and (
            _opens_like_prose(below.text))
        if (not goes_on or not title or any(p is not page for p, _ in flat[i + 2:j])
                or any(_is_caption(block.text) for block in run if not any(block is mark for mark in marks))
                or not (marks or page.number in noted)):
            continue
        kept = {id(block) for block in marks + title}
        for block in run:
            if id(block) not in kept:
                reader.dropped.append((block.page, "picture_words", block.text.strip()))
                reader.report["dropped_picture_words"] += 1
        caption = Block("para", " ".join(block.text.strip() for block in marks + title), page.number, role="plate")
        at = next(n for n, block in enumerate(page.blocks) if block is run[0])
        page.blocks[at:at + len(run)] = [caption]
        flat[i + 1:j] = [(page, caption)]


def _find_misread_marks(page: _Page, report: Counter) -> None:
    """Small note numbers read as apostrophes ("He sold the mill.'") are note marks again, where
    between two marks that were read there are as many of them as notes without a mark."""
    labels = [note.label for note in page.notes]
    if not labels or not all(label.isdigit() for label in labels) or [*map(int, labels)] != sorted({*map(int, labels)}):
        return
    read: list[tuple[int, int | None, int]] = []       # block, number read there (none: an apostrophe), position
    for i, block in enumerate(page.blocks):
        found = [(m.start(), int(_label(m))) for m in _NOTE_REF.finditer(block.text)
                 if _label(m) in labels and not _is_unit(m)]
        quoted = False
        for match in _STRAY_MARK.finditer(block.text):
            if match.group("opens"):
                quoted = not _CUT_WORD.match(block.text, match.end())
            elif quoted:
                quoted = False
            else:
                found.append((match.start(), None))
        read += [(i, number, position) for position, number in sorted(found, key=lambda item: item[0])]
    known = [number for _, number, _ in read if number is not None]
    if known != sorted(set(known)):
        return
    edges = [-1] + [at for at, (_, number, _) in enumerate(read) if number is not None] + [len(read)]
    marks: list[tuple[int, int, int]] = []
    for start, end in zip(edges, edges[1:]):
        low = read[start][1] if start >= 0 else 0
        high = read[end][1] if end < len(read) else 10 ** 6
        wanted = [number for number in map(int, labels) if low < number < high]
        if len(wanted) == end - start - 1:
            marks += [(i, position, number) for (i, _, position), number in zip(read[start + 1:end], wanted)]
    for i, position, number in reversed(marks):
        text = page.blocks[i].text
        page.blocks[i].text = f"{text[:position]}[^{number}]{text[position + 1:]}"
        report["misread_note_marks"] += 1


def _note_tokens(pages: list[_Page], notes: dict[int, Note], report: Counter) -> None:
    """Replace the note numbers in the text with marks that name the note."""
    for page in pages:
        _find_misread_marks(page, report)
    for page, following in zip(pages, pages[1:] + [None]):
        own = {note.label: note for note in page.notes}
        after = {note.label: note for note in following.notes} if following else {}
        refs_after = set().union(*(_note_refs(block.text) for block in following.blocks)) if following else set()

        def replace(match: re.Match) -> str:
            if _is_unit(match):
                return match.group(0)
            label = _label(match)
            note = own.get(label) or (after.get(label) if label not in refs_after else None)
            if note is None:
                report["references_without_note"] += 1
                return match.group(0) if match.group(3) else f"{_OPEN}s{label}{_CLOSE}"
            note.references += 1
            return f"{_OPEN}n{note.key}{_CLOSE}"

        for block in page.blocks:
            block.text = _NOTE_REF.sub(replace, re.sub(r"(?<=[^\s—–]) (?=\[\^[^\]\s]{1,4}\])", "", block.text))
    for page in pages:
        loose = [note.key for note in page.notes if not note.references]
        if loose and not page.blocks:
            # Nothing else on the page to hang them on: they are its text.
            page.blocks = [Block("para", f"{notes[key].label}. {notes[key].text}", page.number) for key in loose]
            for key in loose:
                page.notes.remove(notes[key])
                del notes[key]
        elif loose:
            page.blocks[-1].orphans += loose


# ── Endnotes (EB-468) ─────────────────────────────────────────────────────
#
# Notes printed together, at the end of a chapter or of the book, come in the order of their marks. So
# the marks that found no note on their page are matched, all at once and in order, with the paragraphs
# that begin with a number. The place decides which of the twelve notes 1 of a book belongs to a mark 1.

_FEWEST_ENDNOTES = 5            # fewer pairs do not show that numbered paragraphs are notes, unless a title says so
_MOST_MATCHES = 40_000_000      # marks times numbered paragraphs; more would take minutes, and no book has them


def _match_score(number: int) -> int:
    """Every chapter has a note 1, few have a note 74: a high number says more."""
    return 3 if number > 9 else 2


def _follow_score(before: int, number: int) -> int:
    """For a pair right after another, in the text and in the notes: the count goes on, or begins again in both."""
    return 2 if number == before + 1 else 1 if number == 1 else 0


def _sure_pairs(marks: list[tuple[int, int]], listed: list[tuple[int, int]]) -> dict[int, int]:
    """The marks (place, number) and the numbered paragraphs that belong together in every best match.

    A match pairs equal numbers, keeps the order of both lists, and has each note after its mark. Where
    two matches are equally good, the marks they treat differently are left out."""
    width = len(listed)
    if not marks or not listed or len(marks) * width > _MOST_MATCHES:
        return {}
    # best[i][k]: the best score of the first i marks and the first k paragraphs; ending[i]: of those
    # that end in the pair of mark i and paragraph k. Then the same from the other end.
    best = [array("i", [0] * (width + 1))]
    ending: list[dict[int, int]] = []
    for i, (place, number) in enumerate(marks):
        above, before = best[-1], ending[-1] if ending else {}
        follow = _follow_score(marks[i - 1][1], number) if i else 0
        here: dict[int, int] = {}
        row, highest = array("i", [0]), 0
        for k, (where, given) in enumerate(listed):
            highest = max(highest, above[k + 1])
            if given == number and where > place:
                here[k] = _match_score(number) + max(above[k], before[k - 1] + follow if k - 1 in before else 0)
                highest = max(highest, here[k])
            row.append(highest)
        best.append(row)
        ending.append(here)
    total = best[-1][width]
    below, after = array("i", [0] * (width + 1)), {}
    sure: dict[int, int] = {}
    for i in range(len(marks) - 1, -1, -1):
        place, number = marks[i]
        follow = _follow_score(number, marks[i + 1][1]) if i + 1 < len(marks) else 0
        here = {k: _match_score(number) + max(below[k + 1], after[k + 1] + follow if k + 1 in after else 0) for k in ending[i]}
        possible = [k for k, score in here.items() if score + ending[i][k] - _match_score(number) == total]
        if len(possible) == 1 and max(map(add, best[i], below)) < total:
            sure[i] = possible[0]
        row, highest = array("i", [0] * (width + 1)), 0
        for k in range(width - 1, -1, -1):
            highest = max(highest, below[k], here.get(k, 0))
            row[k] = highest
        below, after = row, here
    return dict(sorted(sure.items()))


def _fill_between(marks: list[tuple[int, int]], listed: list[tuple[int, int]],
                  sure: dict[int, int]) -> tuple[dict[int, int], dict[int, int]]:
    """The marks between two sure ones, where the notes between count up without a gap, up to the second
    one or to the end of their chapter, when that one is a note 1.

    A mark that has the number of one of these notes is that note's (the same mark twice, or two columns
    read one after the other). Else, with as many marks as notes, they are misread and belong together in
    order: a figure was lost ("1" for 51), or the count began again on the page (1, 2, 3 for 13, 14, 15)."""
    again: dict[int, int] = {}
    misread: dict[int, int] = {}
    pairs = list(sure.items())
    for (i, first), (j, last) in zip(pairs, pairs[1:]):
        between, notes = range(i + 1, j), range(first + 1, last)
        run = [listed[k][1] for k in range(first, last)]
        if not between or not notes or run != list(range(run[0], run[0] + len(run))) or (
                listed[last][1] not in (run[-1] + 1, 1)):
            continue
        named = {listed[k][1]: k for k in notes}
        found = {m: named[marks[m][1]] for m in between if marks[m][1] in named}
        again.update(found)
        if found or len(between) != len(notes):
            continue
        count = 0
        for m, k in zip(between, notes):
            read, number = marks[m][1], listed[k][1]
            count = count + 1 if read == count + 1 else 0
            if read >= number or not (count or read % 10 == number % 10):
                break
        else:
            misread.update(zip(between, notes))
    return again, misread


def _pair_endnotes(marks: list[tuple[int, int]], listed: list[tuple[int, int]],
                   titles: list[int]) -> tuple[dict[int, int], set[int], int]:
    """Which mark belongs to which numbered paragraph, the marks that were misread, and how many of the
    paragraphs are notes.

    Numbered paragraphs with no mark between them are one list. Points of an argument are such a list
    too: it holds notes only if most of it is paired, with most of the marks that stand between its own,
    and it has some length or the title "Notes" (``titles``: their places)."""
    places = [place for place, _ in marks]
    kept = list(range(len(listed)))
    while True:
        chosen = [listed[k] for k in kept]
        sure = _sure_pairs(marks, chosen)
        again, misread = _fill_between(marks, chosen, sure)
        pairs = {**sure, **again, **misread}
        lists: dict[int, list[int]] = defaultdict(list)     # by the number of marks before them
        for k, (place, _) in enumerate(chosen):
            lists[bisect_left(places, place)].append(k)
        count, wrong = 0, set()
        for of_list in lists.values():
            mine = sorted(m for m, k in pairs.items() if of_list[0] <= k <= of_list[-1])
            if not mine:
                continue
            used = {pairs[m] for m in mine}
            span = max(used) - min(used) + 1
            last_mark = marks[bisect_left(places, chosen[of_list[0]][0]) - 1][0]
            titled = any(last_mark <= title < chosen[max(used)][0] for title in titles)
            if (len(used) >= _FEWEST_ENDNOTES or titled) and len(used) * 2 >= span and len(mine) * 2 > mine[-1] - mine[0]:
                count += span
            else:
                wrong.update(of_list)
        if not wrong:
            return {m: kept[k] for m, k in pairs.items()}, set(misread), count
        kept = [at for k, at in enumerate(kept) if k not in wrong]


def _link_endnotes(blocks: list[Block], notes: dict[int, Note], report: Counter) -> None:
    """Give the marks that found no note on their page the note that is printed with others further on."""
    marks: list[tuple[int, int]] = []
    found: list[tuple[int, int, int]] = []              # the same marks: block, start and end in its text
    listed: list[tuple[int, int]] = []
    titles: list[int] = []
    other = 0                                           # marks that are no number
    for at, block in enumerate(blocks):
        if _NOTES_TITLE.match(_plain(_TOKEN.sub("", block.text))):
            titles.append(at)
        if block.kind in ("heading", "contents", "break"):
            continue
        first = _LISTED_NOTE.match(_TOKEN.sub("", block.text)) if block.kind in ("para", "line") else None
        if first:
            listed.append((at, int((first.group(1) or first.group(2)).translate(_SUPERSCRIPTS))))
        own_number = bool(first and first.group(2))
        for match in _OPEN_MARK.finditer(block.text):
            if match.group(2) and own_number:
                own_number = False
                continue
            if match.group(2) and _AFTER_UNIT.search(block.text[max(0, match.start() - 8):match.start()]):
                continue
            number = (match.group(1) or match.group(2) or "").translate(_SUPERSCRIPTS)
            if number.isdigit():
                marks.append((at, int(number)))
                found.append((at, match.start(), match.end()))
            else:
                other += 1
    pairs, misread, count = _pair_endnotes(marks, listed, titles)
    for m in sorted(pairs, reverse=True):               # from the end, so that the places before stay right
        at, start, end = found[m]
        place, number = listed[pairs[m]]
        entry = blocks[place]
        if entry.note is None:
            entry.note = max(notes, default=0) + 1
            notes[entry.note] = Note(entry.note, str(number), "", entry.page, listed=True)
        notes[entry.note].references += 1
        text = blocks[at].text
        blocks[at].text = f"{text[:start]}{_OPEN}n{entry.note}{_CLOSE}{text[end:]}"
    report.update({"endnotes": count, "repaired_note_marks": len(misread)})
    report["references_without_note"] = len(marks) - len(pairs) + other


def _split_off_note_rest(reader: _Reader, note: Note, page: _Page) -> None:
    """The rest of a note set straight under the text, with no line between, was read as its last
    line. A page whose lines are whole paragraphs shows it: that text breaks off and the line ends."""
    filled = _filled(page.body)
    if len(filled) < 2 or not page.blocks or page.blocks[-1].kind != "para" or page.blocks[-1].wrapped:
        return
    before, rest = page.body[filled[-2]].strip(), page.body[filled[-1]].strip()
    if (filled[-1] - filled[-2] == 1 and len(before) >= 120 and not _is_finished(before) and _is_finished(rest)
            and (before.endswith("-") or _starts_lower(rest)) and not _is_finished(note.text)
            and _core(page.blocks[-1].text).endswith(_core(rest))):
        page.blocks = reader._read_blocks(page, page.body[:filled[-1]]) + [Block("para", rest, page.number)]


def _carry_notes_over(reader: _Reader) -> None:
    """A note that runs on to the next page stands there, unnumbered, below the text.

    Told by the note breaking off, or (a note may break off after "St.") by the text above and
    the page after continuing each other across the paragraph in between. The OCR may also have
    given the rest a number: one that another note of the page has, or that its text never uses."""
    pages, notes, words, report = reader.pages, reader.notes, reader.words, reader.report
    for i, (page, following) in enumerate(zip(pages, pages[1:])):
        if page.notes and following.notes:
            first = following.notes[0]
            used = set().union(*(_note_refs(block.text) for block in following.blocks))
            spare = first.label in {n.label for n in following.notes[1:]} or first.label not in used
            if spare and _starts_lower(first.text) and not _is_finished(page.notes[-1].text):
                page.notes[-1].text = words.join(page.notes[-1].text, first.text)
                following.notes.remove(first)
                del notes[first.key]
                report["notes_carried_over"] += 1
                continue
        if page.notes:
            _split_off_note_rest(reader, page.notes[-1], following)
        if not page.notes or _is_closed_note(page.notes[-1].text):
            continue
        breaks_off = not _is_finished(page.notes[-1].text)
        after = next((p.blocks[0] for p in pages[i + 2:i + 4] if p.blocks), None)
        goes_on = after is not None and after.kind == "para" and _starts_lower(after.text)
        for count in range(1, min(4 if breaks_off else 2, len(following.blocks))):
            before, rest = following.blocks[-count - 1], following.blocks[-count:]
            if rest[0].kind not in ("para", "line") or _CAPTION.match(_plain(rest[0].text)):
                break
            both_stop_short = _stops_short(page.notes[-1].text) and _stops_short(before.text)
            stands_between = ((goes_on or both_stop_short) and before.kind == "para"
                              and not _is_finished(before.text) and _is_finished(rest[-1].text))
            if stands_between or (count == 1 and breaks_off and _starts_lower(rest[0].text)
                                  and before.kind not in ("heading", "break")):
                for block in rest:
                    page.notes[-1].text = words.join(page.notes[-1].text, block.text)
                del following.blocks[-count:]
                report["notes_carried_over"] += 1
                break


def _drop_repeated_text(pages: list[_Page], reader: _Reader) -> None:
    """Text of another page showing where a slip or a folded leaf covered this one."""
    whole = {page.number: "".join(_core(block.text) for block in page.blocks) for page in pages}
    for page in pages:
        for block in [b for b in page.blocks if b.kind == "para"]:
            core = _core(_TOKEN.sub("", block.text))
            if _starts_lower(block.text) and len(core) >= 80 and any(
                    core in whole.get(other, "") and len(whole[other]) > len(whole[page.number])
                    for other in range(page.number - 4, page.number + 5) if other != page.number):
                page.blocks.remove(block)
                reader.dropped.append((page.number, "repeated_text", block.text))
                reader.report["dropped_repeated_text"] += 1


def _is_display_line(text: str) -> bool:
    """A short line that stands by itself, as a name or an address does, not the start of a sentence."""
    words = _plain(_TOKEN.sub("", text)).split()
    if len(words) > 8 or words[-1].lower() in _SMALL_WORDS or words[-1].endswith(","):
        return False
    return len(words) <= 4 or not any(word[0].islower() for word in words if word.lower() not in _SMALL_WORDS)


def _join_pages(pages: list[_Page], words: _Words, entries: list[Block], report: Counter) -> tuple[list[Block], list[int]]:
    """One list of blocks; a paragraph cut by a page turn is whole, with the mark inside it. The number of a chapter
    above its title belongs to no paragraph.

    A caption or table that stands inside a sentence follows the paragraph it interrupted, with the
    words set beside the picture: a label above the caption, an inscription below it."""
    flat = [(page, position, block) for page in pages for position, block in enumerate(page.blocks or [None])]

    def is_inset(block: Block) -> bool:
        return block.kind == "table" or block.role == "plate" or (
            block.kind in ("para", "heading") and _is_caption(block.text))

    def where_it_goes_on(text: str, start: int) -> int:
        """Where the sentence that ``text`` breaks off in is taken up again below a caption, or ``start``."""
        inset_seen, first = False, None
        for j, (_, _, block) in enumerate(flat[start:start + 8], start):
            if block is None:
                continue
            if is_inset(block):
                inset_seen = True
                continue
            size = len(_plain(block.text).split())
            inscription = _is_caps(_plain(block.text)) and size <= 25
            if block.kind in ("para", "line") and (size <= 6 or inscription) and not (
                    inset_seen and (_starts_lower(block.text) or not any(
                        below and is_inset(below) for _, _, below in flat[j + 1:j + 4]))):
                continue
            if block.kind != "para" or not inset_seen:
                break
            if _starts_lower(block.text):
                return j
            first = j if first is None else first
            if size > 40 or not _is_finished(block.text):
                break
        if first is None or not _stops_short(text) or len(text.split()) <= 12:
            return start
        page, position, block = flat[first]
        goes_over = all(map(is_inset, page.blocks[position + 1:][:1]))  # the page or the next picture cuts it
        below = _plain(block.text)
        return first if len(below.split()) > 40 or (
            (goes_over or _is_finished(below)) and not _is_display_line(below)) else start

    blocks: list[Block] = []
    held: list[Block] = []
    waiting: list[int] = []
    resume = 0
    for i, (page, position, block) in enumerate(flat):
        if position == 0 and waiting[-1:] != [page.number]:
            waiting.append(page.number)
        if block is None:
            continue
        last = blocks[-1] if blocks else None
        goes_on_here = bool(held) and i == resume       # below what stood inside the sentence
        if i >= resume and not goes_on_here and last is not None and last.kind == "para" and (
                not _is_finished(last.text) and not _starts_lower(block.text)):
            resume = where_it_goes_on(last.text, i)
        if i < resume:
            held.append(block)
            continue
        beside_picture = (last is not None and _starts_lower(block.text) and _opens_like_prose(block.text)
                          and _stops_short(last.text) and len(last.text.split()) > 12)  # lines end early there
        numbers_title = any(_numbers_chapter(block, below, entries) for below in page.blocks[position + 1:][:1])
        if (position == 0 or goes_on_here or beside_picture) and last is not None and not is_inset(block) and (
                last.kind == block.kind and block.kind in ("para", "quote")) and not numbers_title:
            split_word = re.search(r"[^\W\d_]-\*{0,3}$", _TOKEN.sub("", last.text[-200:])) and re.match(
                r"\*{0,3}[^\W\d_]", block.text)
            short_line = _is_display_line(last.text) and not _starts_lower(block.text)
            quotation = re.search(r"[:—–]$", _bare_end(last.text)) and re.match(r"[*\s]*[\"“‘]", block.text)
            items = _LIST_ITEM.match(last.text) and _LIST_ITEM.match(block.text)
            if split_word or _starts_lower(block.text) or (
                    not _is_finished(last.text) and not short_line and not quotation and not items):
                marks = "".join(f"{_OPEN}p{n}{_CLOSE}" for n in waiting)
                last.text = words.join(last.text, block.text, marks)
                last.orphans += block.orphans
                waiting = []
                report["joined_words" if split_word else "joined_sentences"] += 1
                continue
        blocks += held
        held = []
        block.marks, waiting = waiting, []
        blocks.append(block)
    return blocks + held, waiting


def _curl_quotes(text: str) -> str:
    """Curly quotation marks and apostrophes for straight ones; the transcription has either, page by
    page. A straight mark after a number, with no quotation open, may stand for inches and stays."""
    unseen = [False] * len(text)                        # markup and marks between a word and its quotation mark
    for match in re.finditer(f"{_TOKEN.pattern}|\\*+", text):
        unseen[match.start():match.end()] = [True] * (match.end() - match.start())
    out: list[str] = []
    before, is_open, drop_space = "", {'"': False, "'": False}, False
    for i, char in enumerate(text):
        if unseen[i] or (drop_space and char == " "):
            out += [char] if unseen[i] else []
            drop_space = drop_space and unseen[i]
            continue
        if char in "\"'":
            after = next((text[j] for j in range(i + 1, len(text)) if not unseen[j]), "")
            opens = not before.strip() or before in "([{“‘—–-/"
            if opens and not after.strip():             # printed with a space after it, or a closing mark
                opens = char == '"' and not is_open[char] and after == " "
                drop_space = opens
            opening, closing = ("“", "”") if char == '"' else ("‘", "’")
            if char == "'" and opens and _CUT_WORD.match(text, i + 1):
                char = "’"
            elif opens:
                char, is_open[char] = opening, True
            elif before.strip() and (is_open[char] or not before.isdigit()):
                char, is_open[char] = closing, False
        elif char in "“”":
            is_open['"'] = char == "“"
        out.append(char)
        before = char
    return "".join(out)


def _clean_title(text: str, words: _Words) -> str:
    """Heading text without markup and final stop; all capitals become ordinary title case."""
    text = _TOKEN.sub("", text)
    text = re.sub(r"\s+", " ", re.sub(r"\*+", "", text)).strip()
    if not re.search(r"(?:\b[A-Z]\.){2,}$|\betc\.$", text):
        text = text.rstrip(" .,;:—–")
    text = re.sub(r"(?<=[.:])\s*([—–])\s+", r"\1", text)
    text = re.sub(r"(?<=\w)\s+(?=[:;]\s)", "", text)
    if not _is_caps(text):
        return text

    def recase(match: re.Match) -> str:
        word = match.group(0)
        starts = not re.search(r"[^\s.:—–]\s*$", text[:match.start()])
        if word.lower() in _SMALL_WORDS and not starts:
            return word.lower()
        ordinary = words.in_text[word.lower()] + words.in_text[word.capitalize()] or (
            starts and _structure(text)[0] in ("part", "chapter"))
        return word if _roman(word) or (words.in_text[word] and not ordinary) else word.capitalize()

    return re.sub(r"[^\W\d_]+(?:['’][^\W\d_]+)*", recase, text)


def _names_chapter(above: Block, block: Block, entries: list[Block]) -> bool:
    """Whether a line the transcription left as text is the title of the bare chapter number above it."""
    if (block.kind != "para" or above.kind != "heading" or above.page != block.page or above.title
            or above.role not in ("part", "chapter", "section")):
        return False
    plain = _plain(_TOKEN.sub("", block.text))
    if len(plain.split()) > 15 or plain.endswith((",", ";")):
        return False
    return (_is_caps(plain) and any(len(word) >= 3 for word in _WORD.findall(plain))) or any(
        entry.role == above.role and entry.number == above.number and entry.title
        and _alike(_core(plain), _core(entry.title)) for entry in entries)


def _numbers_chapter(block: Block, below: Block, entries: list[Block]) -> bool:
    """Whether a line the transcription left as text is the number of the chapter whose title stands below it. The
    contents has to give that title that number; it may give the subtitle with it."""
    number = _bare_number(_plain(block.text)) if block.kind == "para" and below.kind == "heading" else ""
    if not number:
        return False
    title = _core(_TOKEN.sub("", below.text))
    return len(title) >= 4 and any(
        entry.number == _numeral(number) and entry.role in ("chapter", "named")
        and (_alike(title, _core(entry.title)) or _core(entry.title).startswith(title)) for entry in entries)


def _is_listed_topic(above: Block, block: Block, below: Block, topics: list[str]) -> bool:
    """Whether a short line between two paragraphs is a topic that the contents names in a chapter's
    description, set in the middle of the page as a sub-heading. An italic one may be worded a little
    differently there."""
    text = _TOKEN.sub("", block.text)
    plain, core, mine = _plain(text), _core(text), _stems(text)
    if not (block.kind == above.kind == below.kind == "para" and block.role != "plate" and len(plain.split()) <= 8 and len(core) >= 6
            and plain[0].isupper() and not re.search(r"\d", plain)
            and _is_finished(above.text) and not _starts_lower(below.text)):
        return False
    return any(core in _core(topic) for topic in topics) or (
        bool(re.fullmatch(r"\*[^*]+\*\.?", text.strip()))
        and any(len(mine & _stems(topic)) >= max(2, 0.6 * len(mine)) for topic in topics))


def _settle_headings(blocks: list[Block], words: _Words, entries: list[Block], notes: dict[int, Note],
                     dropped: list[tuple[int, str, str]], report: Counter) -> list[Block]:
    """Merge a chapter number with its title, drop a title given twice, and set the levels."""
    parts = {entry.number for entry in entries if entry.role == "part" and entry.text.startswith("Section ")}
    topics = [topic for entry in entries if entry.role == "sub" and not entry.level
              for topic in re.split(r"\s*[—–]\s*", entry.text)]
    for above, block, below in zip([None] + blocks, blocks, blocks[1:] + [None]):
        if above is not None and _names_chapter(above, block, entries):
            block.kind = "heading"
        elif above is not None and below is not None and _is_listed_topic(above, block, below, topics):
            block.kind, block.hashes = "heading", 3
        elif below is not None and _numbers_chapter(block, below, entries):
            block.kind, block.hashes = "heading", below.hashes
        if block.kind == "heading":
            # A note to a title is printed with the section; a mark in the title would show in the contents.
            for kind, key in _TOKEN.findall(block.text):
                if kind == "n":
                    block.orphans.append(int(key))
                    notes[int(key)].references -= 1
            plain = _plain(_TOKEN.sub("", block.text))
            block.role, block.number, block.title = _structure(plain)
            if _bare_number(plain):
                block.text = _bare_number(plain)
                block.role, block.number, block.title = "chapter", _numeral(block.text), ""
            elif block.role == "section" and block.number in parts:
                block.role = "part"
            block.text = _clean_title(block.text, words)
            block.title = block.title.strip(" .,")

    merged: list[Block] = []
    for block in blocks:
        last = merged[-1] if merged else None
        two_headings = last is not None and block.kind == last.kind == "heading"
        if (two_headings and not last.title and last.role in ("part", "chapter", "section")
                and block.role in ("named", "matter")):
            last.text, last.title = f"{last.text}. {block.text}", block.title
        elif two_headings and last.role == "matter" and any(
                _alike(_core(last.text + block.text), _core(entry.title)) for entry in entries):
            last.text = last.title = f"{last.text}: {block.text}"   # "Epilogue:" over "The Last Flood", one entry
        else:
            merged.append(block)
            continue
        last.marks += block.marks
        last.orphans += block.orphans

    result: list[Block] = []
    carried: list[int] = []
    for i, block in enumerate(merged):
        block.marks, carried = carried + block.marks, []
        following = merged[i + 1] if i + 1 < len(merged) else None
        if block.kind == "heading" and following is not None and following.kind == "heading" and any(
                other.kind == "heading" and other.page - block.page <= 4 and other.role == block.role
                and other.number == block.number and re.findall(r"\d+", other.text) == re.findall(r"\d+", block.text)
                and _alike(_core(block.text), _core(other.text), 0.9) for other in merged[i + 1:i + 40]):
            carried = block.marks
            following.orphans = block.orphans + following.orphans
            report["repeated_titles"] += 1
            dropped.append((block.page, "repeated_title", block.text))
            continue
        result.append(block)

    result = _drop_book_title(result, entries, dropped, report)
    headings = [b for b in result if b.kind == "heading"]
    roles = {b.role for b in headings}
    base = _base_levels(headings, entries)
    in_contents = [e for e in entries if e.role in ("named", "matter")]
    listed = len(entries) >= 5
    inside = 0
    for block in headings:
        if block.role in base:
            block.level = min(3, base[block.role])
            inside = block.level
        elif block.role == "matter":
            block.level, inside = 1, 0
        elif any(_alike(_core(block.text), _core(e.title), 0.75) for e in in_contents):
            block.level, inside = base["chapter"], 0
        elif block.hashes > 2 or listed or (inside and roles & {"part", "chapter", "section"}):
            block.level = 3
        else:
            block.level = 1
    return result


def _base_levels(headings: list[Block], entries: list[Block]) -> dict[str, int]:
    """The level of parts, chapters and sections: which of them the book has, its headings and its contents say."""
    roles = {block.role for block in headings + entries}
    chapter = 2 if "part" in roles else 1
    return {"part": 1, "chapter": chapter, "section": chapter + 1 if roles & {"part", "chapter"} else 1}


def _level_by_contents(entries: list[Block], blocks: list[Block]) -> None:
    """A heading that an entry of the printed contents leads to has the level of that entry, also where only the
    contents calls it a part or a chapter (EB-472)."""
    base = _base_levels([b for b in blocks if b.kind == "heading"], entries)
    found = {int(entry.anchor.split(":")[1]): entry for entry in entries
             if entry.anchor.startswith("heading:") and entry.role != "sub"}
    for i, entry in found.items():
        blocks[i].level = min(3, 1 if entry.role == "matter" else base.get(entry.role, base["chapter"]))
    titles = [entry for entry in entries if entry.role in ("named", "matter")]
    for i, block in enumerate(blocks):
        if block.kind == "heading" and block.role == "named" and i not in found:
            alike = [entry for entry in titles if _alike(_core(block.text), _core(entry.title), 0.75)]
            if alike and all(entry in found.values() for entry in alike):
                block.level = 3                         # a section with the words of a title that stands elsewhere


def _drop_book_title(blocks: list[Block], entries: list[Block], dropped: list[tuple[int, str, str]],
                     report: Counter) -> list[Block]:
    """The title of the book stands again above its first chapter. The title page has given it."""
    headers = Counter(_core(_Evidence._without_number(_plain(line))) for _, reason, line in dropped if reason == "header")
    given: set[str] = {_core(entry.title) for entry in entries}
    seen: set[str] = set()
    for i, block in enumerate(blocks[:-1]):
        core = _core(_TOKEN.sub("", block.text))
        j = i + 1 + (blocks[i + 1].kind == "break" and i + 2 < len(blocks))      # over a rule below the title
        following = blocks[j]
        if (block.kind == "heading" and block.role == "named" and core in seen and core not in given
                and headers[core] >= 3 and following.kind == "heading" and following.role != "named"):
            following.marks = block.marks + following.marks
            following.orphans += block.orphans
            report["repeated_titles"] += 1
            dropped.append((block.page, "repeated_title", block.text))
            return blocks[:i] + blocks[j:]
        seen.add(core)
    return blocks


def _match_contents(entries: list[Block], blocks: list[Block], evidence: _Evidence, pages: set[int],
                    words: _Words, report: Counter) -> list[str]:
    """Point every entry of the printed contents at its heading, or at least at its page.

    A title the transcription left as ordinary text is found by its page and made a heading."""
    missing: list[str] = []
    taken: set[int] = set()
    floor = -1
    for entry in entries:
        page = None
        if entry.printed_page is not None and entry.anchor:
            page = evidence.page_of(entry.anchor, entry.printed_page)
        entry.anchor = ""
        core = _core(entry.title)
        best = None
        for i, block in enumerate(blocks):
            if block.kind != "heading" or i in taken or i < floor:
                continue
            same_number = entry.role == block.role and entry.number is not None and entry.number == block.number
            title = _core(block.title or block.text)
            same_title = bool(core) and _alike(core, title, 0.7)
            near = page is None or abs(block.page - page) <= 2
            if page is not None and len(title) >= 8 and core.startswith(title):
                same_title = True                       # the contents gives the subtitle with it
            if entry.role in ("part", "chapter", "section"):
                # Without a page to go by, its title tells a part from the notes to it ("Part One") at the back (EB-465).
                fits = (same_number and (near or same_title)
                        or same_title and near and (block.role in (entry.role, "named", "matter") or page is None))
            else:
                fits = same_title and near
            if fits:
                best = i
                break
        if best is None and page is not None and core:
            for i, block in enumerate(blocks):
                plain = _plain(_TOKEN.sub("", block.text))
                if (block.kind == "para" and block.role != "plate" and abs(block.page - page) <= 1 and len(plain.split()) <= 15
                        and not _is_caption(plain)
                        and _alike(core, _core(_structure(plain)[2]), 0.8)):
                    block.kind, block.level = "heading", 3 if entry.role == "sub" else 2
                    block.role, block.number, block.title = _structure(plain)
                    block.text = _clean_title(block.text, words)
                    report["promoted_from_contents"] += 1
                    best = i
                    break
        if best is not None:
            taken.add(best)
            if entry.role != "sub":
                floor = best
            entry.anchor = f"heading:{best}"
        else:
            if entry.role != "sub":
                missing.append(entry.text)
            if page in pages:
                entry.anchor = f"page_{page}"
    return missing


def _drop_stray_bold(blocks: list[Block], notes: dict[int, Note], report: Counter) -> None:
    """Bold type in next to no sentence of a long book is heavy ink, not print.

    A page full of bold between pages without any is the model's own idea: one page of an index."""
    paragraphs = [block for block in blocks if block.kind == "para"]
    inside = [block for block in paragraphs if re.search(r"\*\*[^*]+\*\*", block.text)
              and not re.fullmatch(r"\W*\*\*[^*]+\*\*\W*", block.text)]
    on_page = Counter(block.page for block in inside)
    printed = sum(count for page, count in on_page.items() if count < 5 or on_page[page - 1] or on_page[page + 1])
    if len(paragraphs) < 100 or printed * 50 >= len(paragraphs):
        return
    for piece in inside + list(notes.values()):
        piece.text, count = re.subn(r"\*\*([^*]+)\*\*", r"\1", piece.text)
        report["stray_bold"] += count


def _fix_drop_capitals(blocks: list[Block], words: _Words) -> None:
    """``I T will`` and ``THE mill`` after a heading, or after the summary below it: a large initial
    and small capitals."""
    since = 9
    for block in blocks:
        since = 0 if block.kind == "heading" else since + 1
        if block.kind != "para" or since > 2:
            continue
        match = re.match(r"^([\"“‘']?)([A-Z]) ([A-Z]+)\b(?= [A-Z]?[a-z])", block.text)
        whole = (match.group(2) + match.group(3)).lower() if match else ""
        if match and (words.lower[whole] or (match.group(2) not in "AIO" and not _in_dictionary(match.group(3).lower()))):
            block.text = match.group(1) + match.group(2) + match.group(3) + block.text[match.end():]
        match = re.match(r"^([\"“‘']?)([A-Z]{2,})\b(?= [A-Z]?[a-z])", block.text)
        if match and words.seen[match.group(2).lower()]:
            block.text = match.group(1) + match.group(2).capitalize() + block.text[match.end():]


_LOOKALIKES = str.maketrans("аеорсухіАВЕКМНОРСТХ", "aeopcyxiABEKMHOPCTX")


def _latin_lookalikes(text: str) -> str:
    """A Cyrillic letter inside a Latin word looks right but breaks search, hyphens and speech."""
    return re.sub(r"[^\W\d_]*[A-Za-z][^\W\d_]*", lambda m: m.group(0).translate(_LOOKALIKES), text)


def _unaccounted(transcribed: list[tuple[int, list[str]]], blocks: list[Block],
                 reader: _Reader) -> list[tuple[int, str, str]]:
    """Lines that are neither in the book nor among the dropped ones. There should be none."""

    def letters(text: str) -> str:
        return "".join(c for c in re.sub(r"<[^>]+>", "", _TOKEN.sub("", text)).lower() if c.isalpha())

    printed = ["".join(letters(block.text) for block in blocks),
               "".join(letters(note.text) for note in reader.notes.values())]
    at = [0, 0]                                         # the text comes in order: look on from the last find
    dropped: dict[int, str] = defaultdict(str)
    for page, _, line in reader.dropped:
        dropped[page] += letters(line) + " "
    lost = []
    for page, lines in transcribed:
        for line in lines:
            for piece in map(letters, _NOTE_REF.sub("\n", line).split("\n")):
                if len(piece) < 4 or piece in dropped[page]:
                    continue
                for k, text in enumerate(printed):
                    found = text.find(piece, max(0, at[k] - 5000))
                    found = text.find(piece) if found < 0 else found
                    if found >= 0:
                        at[k] = found
                        break
                else:
                    lost.append((page, "unaccounted", line.strip()))
                    break
    return lost


def layout_book(text: str) -> BookLayout:
    """Decide the layout of a whole transcribed book. See the module text."""
    from ocr_double_pages import book_pages, by_scan    # it reads lines with the functions above

    text = _marks_apart(_latin_lookalikes(text))
    pages = _split_pages(text)
    halves = book_pages(pages)
    pages, dropped_heads = halves or (pages, [])
    words = _Words(text)
    pictures = _take_out_pictures(pages)
    contents_pages = _find_contents(pages)
    false_heads = _take_out_false_contents_heads(pages, contents_pages)
    above = _title_above_contents(contents_pages[0]) if contents_pages else None
    if above:
        pages.insert(next(i for i, page in enumerate(pages) if page is contents_pages[0]), above)
    begins = _text_on_contents_page(contents_pages)
    if begins:
        position = max(i for i, page in enumerate(pages) if page.number == begins.number)
        pages.insert(position + 1, begins)
        contents_pages = [page for page in contents_pages if page.number <= begins.number]
    listed = _read_contents(contents_pages, pages[-1].number if pages else 0)
    entries = [block for block in listed if block.kind == "contents"]

    reader = _Reader([p for p in pages if not any(p is page for page in contents_pages)], text, entries)
    transcribed = [(page.number, list(page.lines)) for page in reader.pages]
    reader.dropped += pictures + false_heads + dropped_heads
    reader.read()
    report = reader.report
    report.update(f"dropped_{reason}" for _, reason, _ in dropped_heads)
    _display_pages(reader)
    _find_plates(reader)
    _drop_repeated_text(reader.pages, reader)
    _carry_notes_over(reader)
    _note_tokens(reader.pages, reader.notes, report)
    _map_words(reader, {page for page, _, _ in pictures})

    if contents_pages:
        first = contents_pages[0]
        first.blocks = [Block("heading", "Contents", first.number, hashes=2)] + listed
        for page in contents_pages[1:]:
            page.blocks = []
    blocks, trailing = _join_pages(pages, words, entries, report)
    blocks = _settle_headings(blocks, words, entries, reader.notes, reader.dropped, report)
    missing = _match_contents(entries, blocks, reader.evidence, {p.number for p in pages}, words, report)
    _level_by_contents(entries, blocks)
    _fix_drop_capitals(blocks, words)
    _drop_stray_bold(blocks, reader.notes, report)
    pieces = [b for b in blocks if b.kind != "table"] + list(reader.notes.values())
    both_styles = sum(text.count(mark) for mark in "“”‘’") >= 4
    for piece in pieces:
        piece.text = words.mend(piece.text)
        if both_styles:
            piece.text = _curl_quotes(piece.text)
    footnotes = len(reader.notes)
    _link_endnotes(blocks, reader.notes, report)

    count = 0
    for block in blocks:
        if block.kind == "heading":
            count += 1
            block.anchor = f"sec_{count}"
    for entry in entries:
        if entry.anchor.startswith("heading:"):
            entry.anchor = blocks[int(entry.anchor.split(":")[1])].anchor

    titles = sum(e.role != "sub" for e in entries)
    report.update({
        "pages": len(pages), "contents_entries": titles, "contents_matched": titles - len(missing),
        "notes": footnotes + report["endnotes"], "notes_linked": sum(1 for n in reader.notes.values() if n.references),
        **{f"h{level}": sum(1 for b in blocks if b.kind == "heading" and b.level == level) for level in (1, 2, 3)},
    })
    lost = _unaccounted(transcribed, blocks, reader)
    reader.dropped += lost
    report["unaccounted_lines"] = len(lost)
    result = dict(report)
    result["picture_pages"] = sorted({page for page, _, _ in pictures} | {
        b.page for b in blocks if b.role == "plate" or (_is_caption_block(b) and not _TABLE.match(b.text))})
    result["contents_missing"] = missing
    result["broken_off_pages"] = sorted({_last_page(a) for a, b in zip(blocks, blocks[1:]) if a.kind == b.kind == "para"
                                         and _stops_short(a.text) and not _is_display_line(a.text)
                                         and not (a.role == "plate" or _is_caption(a.text) or _is_caps(_plain(a.text)))})
    result["double_pages"] = 0
    layout = BookLayout(blocks, reader.notes, [p.number for p in pages], result, reader.dropped, trailing)
    return by_scan(layout) if halves else layout


# ── HTML ──────────────────────────────────────────────────────────────────

BOOK_CSS = """
p.display { text-align: center; text-indent: 0; margin: 0.4em 0; }
p.contents-entry { text-indent: -1.5em; margin: 0.2em 0 0.2em 1.5em; text-align: left; }
p.contents-section { margin-left: 3em; }
p.contents-sub { margin-left: 4.5em; }
p.caption { text-align: center; text-indent: 0; margin: 0.5em 0; }
p.line { text-indent: -1.5em; margin: 0 0 0 1.5em; text-align: left; }
p.scene-break { text-align: center; text-indent: 0; margin: 1em 0; }
"""

_TABLE_TAG = re.compile(r"</?(?:table|thead|tbody|tr|td|th)\b(?:\s+(?:colspan|rowspan)=\"?\d+\"?)*\s*/?>", re.I)
_INLINE_TAG = re.compile(r"</?(?:sup|sub|em|strong)>", re.I)


def _nested(text: str) -> str:
    """Emphasis that crosses (``**a *b** c*``) as properly nested tags."""
    out, stack, end = [], [], 0
    for match in re.finditer(r"<(/?)(em|strong|sup|sub)>", text):
        out.append(text[end:match.start()])
        end = match.end()
        name = match.group(2)
        if not match.group(1):
            stack.append(name)
            out.append(f"<{name}>")
        elif name in stack:
            inner = stack[len(stack) - stack[::-1].index(name):]
            out += [f"</{tag}>" for tag in reversed(inner)] + [f"</{name}>"] + [f"<{tag}>" for tag in inner]
            del stack[len(stack) - len(inner) - 1]
    out.append(text[end:])
    return "".join(out + [f"</{tag}>" for tag in reversed(stack)])


def _inline(text: str) -> str:
    """Markdown emphasis to tags, everything else escaped. Marks stay for the caller."""
    text = re.sub(r"<(/?)(?:i)>", r"<\1em>", text, flags=re.I)
    text = re.sub(r"<(/?)(?:b)>", r"<\1strong>", text, flags=re.I)
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.I)
    text = re.sub(r"</?(?:table|thead|tbody|tr|td|th|p|div|span|u|center|font)\b[^>]*>", " ", text, flags=re.I)
    kept: list[str] = []

    def keep(match: re.Match) -> str:
        kept.append(match.group(0).lower())
        return f"{len(kept) - 1}"

    text = html_lib.escape(_INLINE_TAG.sub(keep, text), quote=False)
    text = re.sub(r"\*\*\*(?=\S)(.+?)(?<=\S)\*\*\*", r"<strong><em>\1</em></strong>", text)
    text = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*(?=[^\s*])([^*]+?)(?<=[^\s*])\*(?!\*)", r"<em>\1</em>", text)
    text = re.sub("(\\d+)", lambda m: kept[int(m.group(1))], text)
    return re.sub(r"[ \t]{2,}", " ", _nested(text)).strip()


def _table(text: str) -> str:
    if text.lstrip().startswith("|"):
        rows = [[cell.strip() for cell in line.strip().strip("|").split("|")] for line in text.split("\n")]
        rows = [row for row in rows if not all(re.fullmatch(r":?-{2,}:?", cell) for cell in row)]
        return "<table>" + "".join("<tr>" + "".join(f"<td>{_inline(cell)}</td>" for cell in row) + "</tr>"
                                   for row in rows) + "</table>"
    parts, end = [], 0
    for match in _TABLE_TAG.finditer(text):
        parts += [_inline(text[end:match.start()]), match.group(0).lower()]
        end = match.end()
    return "".join(parts + [_inline(text[end:])])


def plain_paragraphs(layout: BookLayout) -> list[dict]:
    """The text as the plain paragraph records the pipeline's scores and reports read."""
    result = []
    for block in layout.blocks:
        pages = block.marks + [int(value) for kind, value in _TOKEN.findall(block.text) if kind == "p"]
        result += [{"text": "", "font_size": 0, "is_bold": False, "is_italic": False, "is_centered": False,
                    "is_all_caps": False, "page_number": page, "line_count": 0, "char_count": 0,
                    "is_page_marker": True} for page in pages]
        if block.kind == "break":
            continue
        text = re.sub(r"<[^>]+>", " ", _plain(_TOKEN.sub("", block.text)))
        result.append({"text": text, "font_size": 18.0 if block.kind == "heading" else 12.0,
                       "is_bold": block.kind == "heading", "is_italic": False, "is_centered": False,
                       "is_all_caps": _is_caps(text), "page_number": block.page, "char_count": len(text)})
    return result


def _is_caption_block(block: Block) -> bool:
    return block.kind == "para" and (block.role == "plate" or (_is_caption(block.text) and len(block.text.split()) <= 40))


def _figure(image: dict) -> str:
    caption = html_lib.escape(re.sub(r"<[^>]+>", "", image.get("caption", "") or ""))
    tail = f"<figcaption>{caption}</figcaption>" if caption else ""
    return f'<figure><img src="{image["path"]}" alt="{caption}"/>{tail}</figure>\n'


def _pictures_before_captions(layout: BookLayout, images: dict) -> dict[int, list[dict]]:
    """A page's pictures go just before its captions (EB-414): each before its own when there are as
    many captions as pictures, else all before the first. Those pages leave ``images``."""
    captions: dict[int, list[Block]] = {}
    for block in layout.blocks:
        if _is_caption_block(block):
            captions.setdefault(block.page, []).append(block)
    before: dict[int, list[dict]] = {}
    for page in [p for p in images if p in captions]:
        pictures, under = images.pop(page), captions[page]
        if len(pictures) == len(under):
            for image, caption in zip(pictures, under):
                before.setdefault(id(caption), []).append(image)
        else:
            before.setdefault(id(under[0]), []).extend(pictures)
    return before


def first_text_page(layout: BookLayout) -> int | None:
    """The page where the book's own text begins: its introduction or first chapter."""
    start = _start_of_reading(layout.blocks)
    return start.page if start is not None else None


def render_book_body(layout: BookLayout, page_images: dict | None = None, with_notes: bool = True) -> str:
    """The book as HTML, without the document head. Footnotes stand at the end of their section, endnotes
    where the book prints them."""
    images = dict(page_images or {})
    before_caption = _pictures_before_captions(layout, images)
    out: list[str] = []
    waiting: list[int] = []                             # notes of this section, by key
    numbers: dict[int, int] = {}                        # their numbers
    printed: dict[int, int] = {}                        # numbers of notes of earlier sections
    used: Counter = Counter()
    last_page = 0

    def anchor(page: int) -> str:
        return f'<a id="page_{page}"></a>'

    def mark(match: re.Match) -> str:
        kind, value = match.groups()
        if kind == "p":
            return anchor(int(value))
        if not with_notes:
            return ""
        if kind == "s":
            return f"<sup>{html_lib.escape(value)}</sup>"
        key = int(value)
        if layout.notes[key].listed:
            printed[key] = int(layout.notes[key].label)
        elif key not in numbers and key not in printed:
            waiting.append(key)
            numbers[key] = len(waiting)
        used[key] += 1
        own = f"noteref_fn_{key}" + (f"_{used[key]}" if used[key] > 1 else "")
        return f'<sup><a id="{own}" href="#footnote_fn_{key}">{numbers.get(key) or printed[key]}</a></sup>'

    def rendered(text: str) -> str:
        return _TOKEN.sub(mark, _inline(text))

    def endnote(block: Block, text: str) -> tuple[str, str]:
        """The id of a paragraph that is an endnote, and its text with the number leading back to the mark."""
        if block.note is None or not with_notes:
            return "", text
        back = rf'\1<a href="#noteref_fn_{block.note}">\2</a>'
        return f' id="footnote_fn_{block.note}"', re.sub(rf"^((?:<[^>]+>|\s)*)(\d+|[{_SUPER_CHARS}]+)", back, text, count=1)

    def flush_notes() -> None:
        if not waiting:
            return
        out.append('<hr class="footnote-separator">\n<div class="footnotes">\n')
        for key in waiting:
            paragraphs = [_TOKEN.sub("", _inline(p)) for p in layout.notes[key].text.split("\n")]
            # A note whose mark was not read leads back to its page.
            back = f"noteref_fn_{key}" if used[key] else f"page_{layout.notes[key].page}"
            label = f'<a href="#{back}">{numbers[key]}</a>'
            out.append(f'<p id="footnote_fn_{key}">{label}. {paragraphs[0]}</p>\n')
            out.extend(f"<p>{p}</p>\n" for p in paragraphs[1:])
        out.append("</div>\n")
        waiting.clear()
        printed.update(numbers)
        numbers.clear()

    def flush_images(up_to: int) -> None:
        for page in sorted(p for p in images if p < up_to):
            out.extend(map(_figure, images.pop(page)))

    sub = " contents-sub" if any(b.kind == "contents" and b.role == "section" for b in layout.blocks) else " contents-section"
    start = _start_of_reading(layout.blocks)
    for block in layout.blocks:
        last_page = max([last_page, block.page] + block.marks)
        flush_images(min(block.marks, default=block.page))
        if block.kind == "heading" and block.level <= 2:
            flush_notes()
        out.extend(anchor(n) + "\n" for n in block.marks)
        out.extend(map(_figure, before_caption.pop(id(block), [])))
        if block.kind == "heading":
            css = ' class="start-reading"' if block is start else ""
            out.append(f'<h{block.level} id="{block.anchor}"{css}>{html_lib.escape(block.text, quote=False)}'
                       f"</h{block.level}>\n")
        elif block.kind == "contents":
            css = "" if block.level else {"section": " contents-section", "sub": sub}.get(block.role, "")
            text = html_lib.escape(_entry_title(block.text), quote=False)
            link = f'<a href="#{block.anchor}">{text}</a>' if block.anchor else text
            out.append(f'<p class="contents-entry{css}">{link}</p>\n')
        elif block.kind == "table":
            out.append(_TOKEN.sub(mark, _table(block.text)) + "\n")
        elif block.kind == "break":
            out.append('<p class="scene-break">* * *</p>\n')
        elif block.kind == "line":
            name, text = endnote(block, rendered(block.text))
            out.append(f'<p class="line"{name}>{text}</p>\n')
        elif block.kind == "quote":
            text = rendered(block.text).replace("\n", "<br/>")
            out.append(f"<blockquote><p>{text}</p></blockquote>\n")
        elif block.kind == "display":
            text = rendered(block.text)
            out.append(f'<p class="display">{f"<strong>{text}</strong>" if block.hashes else text}</p>\n')
        else:
            css = ' class="caption"' if _is_caption_block(block) else ""
            name, text = endnote(block, rendered(block.text))
            out.append(f"<p{css}{name}>{text}</p>\n")
        for key in block.orphans:
            if with_notes and key not in numbers and key not in printed:
                waiting.append(key)
                numbers[key] = len(waiting)
    flush_notes()
    out.extend(anchor(n) + "\n" for n in layout.trailing_marks)
    flush_images(10 ** 9)
    return "".join(out)


def _entry_title(text: str) -> str:
    """Contents entries printed in capitals read as ordinary titles."""
    if not _is_caps(text):
        return text
    return re.sub(r"[^\W\d_]+", lambda m: m.group(0) if _roman(m.group(0)) else (
        m.group(0).lower() if m.group(0).lower() in _SMALL_WORDS and re.search(r"[^\s.:—–]\s*$", text[:m.start()])
        else m.group(0).capitalize()), text)


_READ_AFTER_START = 0.5     # at least this share of the book's text follows the start of its reading


def _start_of_reading(blocks: list[Block]) -> Block | None:
    """Where the Kindle should open: the introduction or the first chapter, not the front matter.

    A heading with less than half of the book's text after it starts nothing: at the end of a paper reprinted
    alone, it is the next paper's (EB-431). With no heading left, the reading starts at the beginning."""
    total = left = sum(len(b.text) for b in blocks)
    headings = []
    for block in blocks:
        if block.kind == "heading" and block.level <= 2 and left >= _READ_AFTER_START * total:
            headings.append(block)
        left -= len(block.text)
    for block in headings:
        if block.role in ("part", "chapter", "section") or _core(block.text).startswith("introduction"):
            return block
    return next((b for b in headings if b.role != "matter"), None)
