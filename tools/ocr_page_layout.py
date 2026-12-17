"""Page layout of a whole book transcribed by vision OCR (EB-412).

The OCR step returns one text per printed page. Read line by line, such a text cannot be told
apart into page headers, titles and sentences: "The Old Mill." may be any of the three. This
module looks at the whole book first (which lines repeat on neighbouring pages, which number each
page should carry, what the printed contents lists) and only then decides.

``layout_book`` turns the ``<<PAGE:N>>`` text into blocks; ``render_book_body`` turns those into
HTML. The result is final: it does not pass through ``format_paragraphs_as_html``, whose guesses
(font sizes, repeated headings, bookmark lists) were made for other kinds of source.

Used for whole-book vision OCR only. Pure functions, no model calls, no files.
"""

from __future__ import annotations

import html as html_lib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

# Marks carried inside a text until it is rendered: page turn, linked note, plain superscript.
_OPEN, _CLOSE = "", ""
_TOKEN = re.compile(f"{_OPEN}([pns])([^{_CLOSE}]*){_CLOSE}")

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_SUPER_CHARS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_CONFUSED_DIGITS = str.maketrans({"O": "0", "o": "0", "Q": "0", "I": "1", "l": "1", "|": "1", "i": "1",
                                  "S": "5", "s": "5", "B": "8", "Z": "2", "z": "2"})
_NUMBER_WORDS = {word: n for n, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split(), 1)}
_ORDINALS = {word: n for n, word in enumerate(
    "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1)}

_ROMAN = re.compile(r"(?=[ivxlc])(c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})", re.I)
_NUMERAL = r"(?:[ivxlc]+|\d{1,3}|" + "|".join(list(_NUMBER_WORDS) + list(_ORDINALS)) + r")"
_SECTION = re.compile(rf"^(?:§+|sect(?:ion)?\b\.?)\s*([ivxlc]+|\d{{1,3}})\b\s*([.,:]?\s*[—–-]+|[.:,])?\s*(.*)$", re.I)
_CHAPTER = re.compile(rf"^(chapter|chap\.|lecture|letter|sermon|essay|canto|act)\s+({_NUMERAL})\b\s*[.:,]?\s*[—–-]*\s*(.*)$",
                      re.I)
_PART = re.compile(rf"^(part|book|volume|vol\.)\s+({_NUMERAL})\b\s*[.:,]?\s*[—–-]*\s*(.*)$", re.I)
_MATTER = re.compile(
    r"^(table of )?contents$|^(translator'?s |author'?s |editor'?s |publisher'?s )?(preface|foreword|introduction|"
    r"prologue|epilogue|afterword|conclusion|appendix|appendices|index|bibliography|glossary|notes|errata|corrigenda|"
    r"addenda|dedication|acknowledge?ments|postscript|advertisement|notice|list of illustrations)\b", re.I)
_CREDIT = re.compile(r"digiti[sz]ed by|internet archive|archive\.org|google books|^google$", re.I)
_PRINTERS_MARK = re.compile(r"^(?:[A-Za-z]{1,2}\s?\d{0,2}|\d{1,3}\s?[A-Z]{1,2}\d?)\.?$")
_LEADERS = re.compile(r"(?:\s*[.·…]){4,}")
_PAGE_AT_END = re.compile(r"^(.*?)(?:(?:\s*[.·…]){2,}|[,\s])\s*(\d{1,4}|[ivxlc]{1,7})\.?$")
_NOTE_LINE = (re.compile(r"^\[\^([^\]\s]{1,4})\]\s*:?\s*(.*)$"),
              re.compile(rf"^([{_SUPER_CHARS}]{{1,3}})\s*(\S.*)$"),
              re.compile(r"^<sup>([^<]{1,4})</sup>\s*:?\s*(.*)$"),
              re.compile(r"^\^(\d{1,2})\s+(\S.*)$"))
_NOTE_REF = re.compile(rf"\[\^([^\]\s]{{1,4}})\]|<sup>([^<]{{1,4}})</sup>|([{_SUPER_CHARS}]{{1,3}})"
                       r"|\$\^\{?(\d{1,3})\}?\$|(?<=[^\s\[$])\^(\d{1,2})(?!\w)")
_SHELF_MARK = re.compile(r"^\d{2,6}\W{0,2}[a-z]{1,2}\W{1,2}\d{1,4}\.?$")
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
_SMALL_WORDS = frozenset("a an and as at by for from in nor of on or the to with".split())
_KEEPS_HYPHEN = frozenset("self ill well half quasi ex vice non anti ultra semi all cross so to co re pre".split())
_ENDINGS = frozenset("tion tions sion sions ment ments ness ity ities ous ence ances ences ating ively ically".split())
_NEARBY = 8


@dataclass
class Block:
    """One piece of the book: heading, para, quote, table, display line or contents entry."""

    kind: str
    text: str
    page: int
    marks: list[int] = field(default_factory=list)      # pages that begin just before this block
    wrapped: bool = False
    hashes: int = 0                                     # markdown heading level as transcribed
    level: int = 0                                      # decided heading level
    role: str = ""                                      # part, chapter, section, matter or named
    number: int | None = None
    title: str = ""
    anchor: str = ""
    orphans: list[int] = field(default_factory=list)    # notes of this page that nothing refers to
    printed_page: int | None = None                     # contents entry: page as printed


@dataclass
class Note:
    key: int
    label: str
    text: str
    page: int
    references: int = 0


@dataclass
class _Page:
    number: int
    lines: list[str]
    blocks: list[Block] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    body: list[str] = field(default_factory=list)       # the lines its blocks were read from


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
    line = re.sub(r"^>\s+", "", line)
    return re.sub(r"\s+", " ", re.sub(r"\*+|</?(?:em|strong|i|b|u)>", "", line)).strip()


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
    token = token.lower().strip(".")
    if token.isdigit():
        return int(token)
    return _NUMBER_WORDS.get(token) or _ORDINALS.get(token) or _roman(token)


def _as_page_numbers(token: str) -> set[tuple[str, int]]:
    """Every printed page number a token may stand for: ``IO`` is 10, ``xi`` is xi."""
    token = token.strip(" .,;:—–-[]()*")
    found: set[tuple[str, int]] = set()
    if re.fullmatch(r"[0-9OoQIl|iSsBZz]{1,4}", token):
        found.add(("arabic", int(token.translate(_CONFUSED_DIGITS))))
    roman = _roman(token)
    if roman:
        found.add(("roman", roman))
    return found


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
        self.votes: dict[int, set[tuple[str, int]]] = defaultdict(set)
        self.heads: dict[int, list[tuple[str, bool, bool]]] = {}        # core, is numbered title, is caps
        self.order = [page.number for page in pages]
        for page in pages:
            filled = _filled(page.lines)
            cores = []
            for i in filled[:3]:
                plain = _plain(page.lines[i])
                if len(plain) > 90:
                    break
                cores.append((_core(self._without_number(plain)), self._is_numbered_title(plain), _is_caps(plain)))
                self._vote(page.number, plain)
            self.heads[page.number] = [c for c in cores if len(c[0]) >= 3]
            for i in filled[-2:]:
                plain = _plain(page.lines[i])
                if len(plain) <= 6:
                    self._vote(page.number, plain)
        self.everywhere = Counter(core for heads in self.heads.values() for core in {c[0] for c in heads})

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

    def _vote(self, page: int, plain: str) -> None:
        """Only clean numbers vote; misread ones are then judged against the result."""
        candidates = [plain] if len(plain.split()) == 1 else [plain.split()[0], plain.split()[-1]]
        for token in candidates:
            token = token.strip(" .,—–-[]()")
            if re.fullmatch(r"\d{1,4}", token):
                self.votes[page].add(("arabic", page - int(token)))
            elif re.fullmatch(r"[ivxlc]{2,7}", token) and _roman(token):
                self.votes[page].add(("roman", page - _roman(token)))

    def expected(self, page: int) -> set[tuple[str, int]]:
        """The number this page should carry, going by the pages around it."""
        tally = Counter(vote for p in range(page - 25, page + 26) for vote in self.votes.get(p, ()))
        best = [vote for vote, count in tally.most_common(2) if count >= 3]
        return {(kind, page - offset) for kind, offset in best if page - offset > 0}

    def offset(self) -> dict[str, int]:
        tally = Counter(vote for votes in self.votes.values() for vote in votes)
        result: dict[str, int] = {}
        for (kind, offset), count in tally.most_common():
            if count >= 3 and kind not in result:
                result[kind] = offset
        return result

    def similar_pages(self, page: int, core: str, numbered_title: bool) -> list[tuple[int, bool]]:
        """Nearby pages with the same header, and whether it is in capitals there."""
        found = []
        for other in range(page - _NEARBY, page + _NEARBY + 1):
            if other == page:
                continue
            for head, is_title, caps in self.heads.get(other, ()):
                if is_title == numbered_title and _alike(core, head):
                    found.append((other, caps))
                    break
        return found


def _vocabulary(text: str) -> Counter:
    return Counter(_WORD.findall(re.sub(r"\*+", "", text)))


# ── Joining words and lines ───────────────────────────────────────────────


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
            re.sub(r"[^\W\d_]+-(?=\s*\n)|(?<=\n)[^\W\d_A-Z]+", "", text))}

    def rejoin(self, first: str, second: str) -> str:
        whole, hyphenated = (first + second).lower(), f"{first}-{second}".lower()
        if self.lower[hyphenated] > self.lower[whole]:
            return f"{first}-{second}"
        if self.lower[whole]:
            return first + second
        if second[:1].isupper() or (first.lower() in _KEEPS_HYPHEN and self.lower[second.lower()]):
            return f"{first}-{second}"
        return first + second

    def mend(self, text: str) -> str:
        """Take out a hyphen that the OCR carried from a line end into the line (``contro-versy``).

        Only where the book has the word in one piece, and more clearly so when the hyphen could
        be meant: after a prefix, or between two words."""
        def piece(match: re.Match) -> str:
            first, second = match.group(1), match.group(2)
            whole, hyphenated = self.lower[(first + second).lower()], self.lower[f"{first}-{second}".lower()]
            needed = 1
            if first.lower() in _KEEPS_HYPHEN:
                needed = 3
            elif first.lower() in self.standing and second in self.standing:
                needed = 5
            broken = whole >= needed * hyphenated if whole else (
                second in _ENDINGS and first.lower() not in self.standing)
            return first + second if broken else match.group(0)

        return re.sub(r"(?<![\w'’-])([^\W\d_]{2,})-([^\W\d_A-Z][^\W\d_]*)(?![\w-])", piece, text)

    def join(self, first: str, second: str, between: str = "") -> str:
        """Two pieces of one paragraph. ``between`` (a page mark) goes before a word split in two."""
        split = re.search(r"([^\W\d_]+)-(\*{0,3})$", first)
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
    text = _TOKEN.sub("", text)
    text = _NOTE_REF.sub("", text)
    return re.sub(r"[\s*\"'”’)\]]+$", "", text)


def _is_finished(text: str) -> bool:
    end = _bare_end(text)
    return not end or end[-1] in ".!?:"


def _starts_lower(text: str) -> bool:
    match = re.match(r"[\s*\"'“‘(\[]*(\w)", _TOKEN.sub("", text))
    return bool(match) and match.group(1).islower()


# ── One page: edges, notes, blocks ────────────────────────────────────────


class _Reader:
    """Turns the pages into blocks, dropping what belongs to the printed page and not the text."""

    def __init__(self, pages: list[_Page], text: str, contents: list[Block]):
        self.pages = pages
        self.words = _Words(text)
        self.evidence = _Evidence(pages)
        self.contents = [(_core(e.title), _stems(e.title)) for e in contents if e.role != "sub"]
        self.dropped: list[tuple[int, str, str]] = []
        self.notes: dict[int, Note] = {}
        self.report = Counter()

    def _drop(self, page: _Page, index: int, reason: str) -> None:
        self.dropped.append((page.number, reason, page.lines[index].strip()))
        self.report[f"dropped_{reason}"] += 1
        page.lines[index] = ""

    def read(self) -> None:
        recent: list[tuple[int, str]] = []
        unfinished = False
        for page in self.pages:
            self._strip_foot(page)
            self._strip_head(page, recent, unfinished)
            body, note_lines = self._separate_notes(page.lines)
            page.notes = self._read_notes(page, note_lines)
            page.body = body
            page.blocks = self._read_blocks(page, body)
            recent = [(n, t) for n, t in recent if page.number - n <= 3]
            recent += [(page.number, b.text) for b in page.blocks if b.kind == "heading"]
            if page.blocks:
                unfinished = page.blocks[-1].kind == "para" and not _is_finished(page.blocks[-1].text)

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
            elif _PRINTERS_MARK.match(plain) and not _hashes(page.lines[last]) and (
                    alone or re.fullmatch(r"[B-HJ-Z]|A", plain)):
                after_number = re.fullmatch(r"\d{1,4}", page.lines[last - 1].strip())
                self._drop(page, last, "printers_mark")
                if after_number:
                    self._drop(page, last - 1, "printers_mark")
            else:
                return

    # Head: page number and running header, in either order, on one line or two.

    def _strip_head(self, page: _Page, recent: list[tuple[int, str]], unfinished: bool) -> None:
        expected = self.evidence.expected(page.number)
        header_seen = False
        for _ in range(3):
            filled = _filled(page.lines)
            if not filled:
                return
            first = filled[0]
            line, plain = page.lines[first], _plain(page.lines[first])
            if _CREDIT.search(plain) and len(plain) < 60:
                self._drop(page, first, "credit")
            elif len(plain) <= 6 and _as_page_numbers(plain) and " " not in plain:
                if not _as_page_numbers(plain) & expected:
                    return
                self._drop(page, first, "number")
            elif not header_seen and len(plain) <= 90 and self._is_header(page, line, plain, filled[1:], expected,
                                                                           recent, unfinished):
                self._drop(page, first, "header")
                header_seen = True
            else:
                return

    def _is_header(self, page: _Page, line: str, plain: str, below: list[int], expected: set[tuple[str, int]],
                   recent: list[tuple[int, str]], unfinished: bool) -> bool:
        numbered_title = self.evidence._is_numbered_title(plain)
        for values, _rest in _edge_numbers(plain):
            if values & expected and not numbered_title and len(plain.split()) <= 14:
                return True
        core = _core(self.evidence._without_number(plain))
        if len(core) < 3:
            return False
        similar = self.evidence.similar_pages(page.number, core, numbered_title)
        following = next((page.lines[i] for i in below if not _as_page_numbers(_plain(page.lines[i]))), "")
        has_number = any(_as_page_numbers(_plain(page.lines[i])) & expected for i in below[:1])
        cuts_sentence = _starts_lower(following) and not _hashes(following)
        if not similar and self.evidence.everywhere[core] < 4:
            if numbered_title or _starts_lower(plain) or not _is_marked(line):
                return False
            return cuts_sentence and (unfinished or not _is_caps(plain)) or (has_number and unfinished)
        if cuts_sentence or (unfinished and not _is_caps(plain)):
            return True
        # The same words head other pages. Is this one the title they repeat?
        if _is_caps(plain) and similar and not all(caps for _, caps in similar):
            return False
        if any(other < page.number for other, _ in similar):
            return not (_is_caps(plain) and _hashes(line))
        headings = [text for _, text in recent] + [
            page.lines[i] for i in below if _hashes(page.lines[i]) or _is_standalone_title(_plain(page.lines[i]))]
        mine = _stems(plain)
        for heading in headings:
            theirs = _stems(heading)
            if _alike(core, _core(_structure(_plain(heading))[2])) or (mine and len(mine & theirs) >= len(mine) / 2):
                return True
        if self.contents and not numbered_title:
            return not any(_alike(core, entry, 0.75) for entry, _ in self.contents)
        return not (_hashes(line) or _is_caps(plain))

    # Notes.

    @staticmethod
    def _note_start(line: str) -> tuple[str, str] | None:
        for pattern in _NOTE_LINE:
            match = pattern.match(line.strip())
            if match:
                return match.group(1).translate(_SUPERSCRIPTS), match.group(2)
        return None

    def _separate_notes(self, lines: list[str]) -> tuple[list[str], list[str]]:
        """Body lines and note lines. Text below a note is more of the note, unless a heading
        further down shows that the page went on (a notice under the end of another)."""
        starts = [i for i, line in enumerate(lines) if self._note_start(line)]
        if not starts:
            return lines, []
        last_heading = max((i for i, line in enumerate(lines) if _hashes(line)), default=-1)
        body, notes, in_note = [], [], False
        for i, line in enumerate(lines):
            if self._note_start(line):
                in_note = True
            elif in_note and i <= last_heading and (_hashes(line) or not lines[i - 1].strip()):
                in_note = not line.strip()
            (notes if in_note else body).append(line)
        return body, notes

    def _read_notes(self, page: _Page, lines: list[str]) -> list[Note]:
        notes: list[Note] = []
        groups: list[tuple[str, list[str]]] = []
        for line in lines:
            start = self._note_start(line)
            if start:
                groups.append((start[0], [start[1]]))
            elif groups:
                groups[-1][1].append(line)
        for label, texts in groups:
            paragraphs = [text for text, _ in self._paragraphs(texts)]
            note = Note(len(self.notes) + 1, label, "\n".join(paragraphs), page.number)
            self.notes[note.key] = note
            notes.append(note)
        return notes

    # Paragraphs and headings.

    def _paragraphs(self, lines: list[str]) -> list[tuple[str, bool]]:
        """Paragraphs of a run of text lines, and whether their lines follow the printed ones."""
        lengths = sorted(len(line.strip()) for line in lines if line.strip())
        wrapped = len(lengths) >= 4 and lengths[-1] <= 100
        width = lengths[int(len(lengths) * 0.8)] if lengths else 0
        result: list[str] = []
        previous = ""
        for line in lines:
            line = line.strip()
            if not line:
                previous = ""
                continue
            continues = previous and (not _is_finished(previous) or _starts_lower(line)
                                      or (wrapped and len(previous) >= 0.85 * width))
            if continues:
                result[-1] = self.words.join(result[-1], line)
            else:
                result.append(line)
            previous = line
        return [(text, wrapped) for text in result]

    def _read_blocks(self, page: _Page, lines: list[str]) -> list[Block]:
        blocks: list[Block] = []
        buffer: list[str] = []

        def flush() -> None:
            for text, wrapped in self._paragraphs(buffer):
                plain = _plain(text)
                title = _is_standalone_title(plain) or (
                    _is_caps(plain) and len(plain.split()) <= 12 and len(buffer) <= 2
                    and any(len(w) >= 3 for w in _WORD.findall(plain)) and not plain.endswith((",", ";")))
                blocks.append(Block("heading" if title else "para", text, page.number, wrapped=wrapped))
            buffer.clear()

        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line:
                # A blank line ends the paragraph; keep it in the buffer so lengths are judged together.
                buffer.append("")
            elif _hashes(line):
                flush()
                previous = blocks[-1] if blocks else None
                text = re.sub(r"^#{1,6}\s+", "", line)
                adjacent = i > 0 and _hashes(lines[i - 1]) and previous is not None
                if not _plain(text) or (_starts_lower(text) and not _is_standalone_title(_plain(text))):
                    buffer.append(text)
                elif (adjacent and previous.hashes == _hashes(line) and _structure(_plain(text))[0] == "named"
                      and _structure(_plain(previous.text))[0] == "named"):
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
            elif line.startswith("> "):
                flush()
                collected = [line[2:]]
                while i + 1 < len(lines) and lines[i + 1].strip().startswith(">"):
                    i += 1
                    collected.append(lines[i].strip().lstrip(">").strip())
                blocks += [Block("quote", text, page.number) for text, _ in self._paragraphs(collected)]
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
        if not _is_headed_contents(page):
            continue
        found = [page]
        for following in pages[position + 1:]:
            if not _is_headed_contents(following) and not _looks_like_contents(_contents_lines(following)):
                break
            found.append(following)
        return found
    return []


def _read_contents(pages: list[_Page]) -> list[Block]:
    """Entries of the printed contents, wrapped lines joined and dotted leaders removed."""
    entries: list[Block] = []
    buffer = ""

    def add(text: str, page: int, printed: str = "") -> None:
        text = re.sub(r"\*+", "", _LEADERS.sub("", text)).strip(" ,.·…")
        text = re.sub(r"[,.]([”\"’])$", r"\1", text)
        if not text:
            return
        role, number, title = _structure(text)
        if role == "section":
            text = re.sub(r"^(?:§+|sect(?:ion)?\b\.?)\s*", "§ ", text, flags=re.I)
        values = _as_page_numbers(printed) if printed else set()
        wanted = "arabic" if printed.isdigit() else "roman"
        number_on_page = next((n for kind, n in values if kind == wanted), None)
        untitled_chapter = entries and entries[-1].role in ("part", "chapter") and not entries[-1].title
        if role == "named" and untitled_chapter:
            entries[-1].title = title
            entries[-1].text = f"{entries[-1].text}. {text}"
            if values and entries[-1].printed_page is None:
                entries[-1].printed_page, entries[-1].anchor = number_on_page, wanted
            return
        entries.append(Block("contents", text, page, role=role, number=number, title=title.strip(" .,"),
                             printed_page=number_on_page, anchor=wanted if values else ""))

    for page in pages:
        for line in _contents_lines(page):
            plain = _plain(line)
            if not plain or plain.strip(".").lower() in ("page", "pages") or _core(plain) in (
                    "contents", "tableofcontents") or re.fullmatch(r"[ivxlc\d]{1,6}", plain):
                continue
            if _core(_Evidence._without_number(plain)) in ("contents", "tableofcontents"):
                continue
            role = _structure(plain)[0]
            if buffer and role in ("part", "chapter", "section"):
                add(buffer, page.number)
                buffer = ""
            match = _PAGE_AT_END.match(plain)
            joined = f"{buffer[:-1]}" if re.search(r"[^\W\d_]-$", buffer) else f"{buffer} " if buffer else ""
            if match and (role != "chapter" or match.group(1).strip(" .,").lower() not in ("chapter", "part", "book")):
                add(joined + match.group(1), page.number, match.group(2))
                buffer = ""
            elif _LEADERS.search(plain) or _hashes(line) or _is_caps(plain) or re.search(r"[—–]$", plain) and (
                    role == "section"):
                add(joined + plain.rstrip("—– "), page.number)
                buffer = ""
            else:
                buffer = joined + plain
        if buffer:
            add(buffer, page.number)
            buffer = ""
    if any(e.role in ("part", "chapter", "section") for e in entries):
        for entry in entries:                           # below numbered chapters, unnumbered lines are details
            entry.role = "sub" if entry.role == "named" else entry.role
    return entries


# ── The whole book ────────────────────────────────────────────────────────


def _display_pages(pages: list[_Page], contents: set[int]) -> None:
    """Title pages and printer's imprints: short lines set in the middle, not headings."""

    def is_display(page: _Page) -> bool:
        if not page.blocks or page.number in contents:
            return False
        words = [len(_LEADERS.sub(" ", _plain(b.text)).split()) for b in page.blocks]
        has_title = any(b.kind == "heading" for b in page.blocks)
        structured = any(b.kind == "heading" and _structure(_plain(b.text))[0] != "named" for b in page.blocks)
        prose = any(b.kind == "para" and n >= 12 and _is_finished(b.text) and not _LEADERS.search(b.text)
                    for b, n in zip(page.blocks, words))
        imprint = sum(words) < 40 and all(_is_caps(_plain(b.text)) for b in page.blocks)
        return not structured and (imprint or (has_title and not prose and sum(words) < 80))

    for ordered in (pages, pages[::-1]):
        for page in ordered:
            if not page.blocks:
                continue
            if not is_display(page):
                break
            lines = [line for line in page.lines if line.strip() and not _SHELF_MARK.match(_plain(line))]
            page.blocks = [Block("display", re.sub(r"^#{1,6}\s+", "", _LEADERS.sub(" ", line).strip()), page.number,
                                 hashes=_hashes(line)) for line in lines]


def _note_tokens(pages: list[_Page], notes: dict[int, Note], report: Counter) -> None:
    """Replace the note numbers in the text with marks that name the note."""
    for position, page in enumerate(pages):
        own = {note.label: note for note in page.notes}
        following = {n.label: n for n in pages[position + 1].notes} if position + 1 < len(pages) else {}
        own_refs = set()

        def replace(match: re.Match) -> str:
            label = next(group for group in match.groups() if group).translate(_SUPERSCRIPTS)
            note = own.get(label)
            if note is None and label not in refs_after:
                note = following.get(label)
            if note is None:
                report["references_without_note"] += 1
                return match.group(0) if match.group(3) else f"{_OPEN}s{label}{_CLOSE}"
            note.references += 1
            own_refs.add(label)
            return f"{_OPEN}n{note.key}{_CLOSE}"

        refs_after = set()
        if following:
            for block in pages[position + 1].blocks:
                refs_after |= {next(g for g in m.groups() if g).translate(_SUPERSCRIPTS)
                               for m in _NOTE_REF.finditer(block.text)}
        for block in page.blocks:
            if block.kind != "table":
                block.text = _NOTE_REF.sub(replace, block.text)
    for page in pages:
        loose = [note.key for note in page.notes if not note.references]
        if loose and page.blocks:
            page.blocks[-1].orphans += loose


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
            used = {next(g for g in m.groups() if g).translate(_SUPERSCRIPTS)
                    for block in following.blocks for m in _NOTE_REF.finditer(block.text)}
            spare = first.label in {n.label for n in following.notes[1:]} or first.label not in used
            if spare and _starts_lower(first.text) and not _is_finished(page.notes[-1].text):
                page.notes[-1].text = words.join(page.notes[-1].text, first.text)
                following.notes.remove(first)
                del notes[first.key]
                report["notes_carried_over"] += 1
                continue
        if page.notes:
            _split_off_note_rest(reader, page.notes[-1], following)
        if not page.notes or len(following.blocks) < 2 or following.blocks[-1].kind != "para":
            continue
        rest, before = following.blocks[-1], following.blocks[-2]
        breaks_off = not _is_finished(page.notes[-1].text) and (
            _starts_lower(rest.text) or not _is_finished(before.text))
        after = next((p.blocks[0] for p in pages[i + 2:i + 4] if p.blocks), None)
        stands_between = (before.kind == "para" and not _is_finished(before.text) and _is_finished(rest.text)
                          and after is not None and after.kind == "para" and _starts_lower(after.text))
        if breaks_off or stands_between:
            page.notes[-1].text = words.join(page.notes[-1].text, rest.text)
            following.blocks.remove(rest)
            report["notes_carried_over"] += 1


def _drop_repeated_text(pages: list[_Page], reader: _Reader) -> None:
    """Text of another page showing where a slip or a folded leaf covered this one."""
    whole = {page.number: "".join(_core(block.text) for block in page.blocks) for page in pages}
    for page in pages:
        for block in [b for b in page.blocks if b.kind == "para"]:
            core = _core(_TOKEN.sub("", block.text))
            if len(core) >= 60 and any(
                    core in whole.get(other, "") and len(whole[other]) > len(whole[page.number])
                    for other in range(page.number - 4, page.number + 5) if other != page.number):
                page.blocks.remove(block)
                reader.dropped.append((page.number, "repeated_text", block.text))
                reader.report["dropped_repeated_text"] += 1


def _join_pages(pages: list[_Page], words: _Words, report: Counter) -> tuple[list[Block], list[int]]:
    """One list of blocks; a paragraph cut by a page turn is whole, with the mark inside it."""
    blocks: list[Block] = []
    waiting: list[int] = []
    for page in pages:
        waiting.append(page.number)
        for position, block in enumerate(page.blocks):
            last = blocks[-1] if blocks else None
            if position == 0 and last is not None and last.kind == block.kind and block.kind in ("para", "quote"):
                split_word = re.search(r"[^\W\d_]-\*{0,3}$", _TOKEN.sub("", last.text)) and re.match(
                    r"\*{0,3}[^\W\d_]", block.text)
                short_line = len(last.text.split()) <= 8 and not _starts_lower(block.text)
                quotation = re.search(r"[:—–]$", _bare_end(last.text)) and re.match(r"[*\s]*[\"“‘]", block.text)
                if split_word or _starts_lower(block.text) or (
                        not _is_finished(last.text) and not short_line and not quotation):
                    marks = "".join(f"{_OPEN}p{n}{_CLOSE}" for n in waiting)
                    last.text = words.join(last.text, block.text, marks)
                    last.orphans += block.orphans
                    waiting = []
                    report["joined_words" if split_word else "joined_sentences"] += 1
                    continue
            block.marks, waiting = waiting, []
            blocks.append(block)
    return blocks, waiting


def _clean_title(text: str, words: _Words) -> str:
    """Heading text without markup and final stop; all capitals become ordinary title case."""
    text = _TOKEN.sub("", text)
    text = re.sub(r"\s+", " ", re.sub(r"\*+", "", text)).strip()
    if not re.search(r"(?:\b[A-Z]\.){2,}$|\betc\.$", text):
        text = text.rstrip(" .,;:—–")
    if not _is_caps(text):
        return text

    def recase(match: re.Match) -> str:
        word = match.group(0)
        starts = not re.search(r"[^\s.:—–]\s*$", text[:match.start()])
        if word.lower() in _SMALL_WORDS and not starts:
            return word.lower()
        ordinary = words.in_text[word.lower()] + words.in_text[word.capitalize()]
        return word if _roman(word) or (words.in_text[word] and not ordinary) else word.capitalize()

    return re.sub(r"[^\W\d_]+(?:['’][^\W\d_]+)*", recase, text)


def _settle_headings(blocks: list[Block], words: _Words, entries: list[Block], report: Counter) -> list[Block]:
    """Merge a chapter number with its title, drop a title given twice, and set the levels."""
    for block in blocks:
        if block.kind == "heading":
            block.role, block.number, block.title = _structure(_plain(_TOKEN.sub("", block.text)))
            block.text = _clean_title(block.text, words)
            block.title = block.title.strip(" .,")

    merged: list[Block] = []
    for block in blocks:
        last = merged[-1] if merged else None
        if (block.kind == "heading" and last is not None and last.kind == "heading" and not last.title
                and last.role in ("part", "chapter") and block.role in ("named", "matter")):
            last.text, last.title = f"{last.text}. {block.text}", block.title
            last.marks += block.marks
            continue
        merged.append(block)

    result: list[Block] = []
    carried: list[int] = []
    for i, block in enumerate(merged):
        block.marks, carried = carried + block.marks, []
        following = merged[i + 1] if i + 1 < len(merged) else None
        if block.kind == "heading" and following is not None and following.kind == "heading" and any(
                other.kind == "heading" and other.page - block.page <= 4 and other.role == block.role
                and _alike(_core(block.text), _core(other.text), 0.9) for other in merged[i + 1:i + 40]):
            carried = block.marks
            report["repeated_titles"] += 1
            continue
        result.append(block)

    headings = [b for b in result if b.kind == "heading"]
    roles = {b.role for b in headings}
    base = {"part": 1, "chapter": 2 if "part" in roles else 1}
    base["section"] = base["chapter"] + 1 if roles & {"part", "chapter"} else 1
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
            block.level, inside = 1, 0
        elif block.hashes > 2 or listed or (inside and roles & {"part", "chapter", "section"}):
            block.level = 3
        else:
            block.level = 1
    return result


def _match_contents(entries: list[Block], blocks: list[Block], offsets: dict[str, int], pages: set[int],
                    words: _Words, report: Counter) -> list[str]:
    """Point every entry of the printed contents at its heading, or at least at its page.

    A title the transcription left as ordinary text is found by its page and made a heading."""
    missing: list[str] = []
    taken: set[int] = set()
    floor = -1
    for entry in entries:
        page = None
        if entry.printed_page is not None and entry.anchor in offsets:
            page = entry.printed_page + offsets[entry.anchor]
        entry.anchor = ""
        core = _core(entry.title)
        best = None
        for i, block in enumerate(blocks):
            if block.kind != "heading" or i in taken or i < floor:
                continue
            same_number = entry.role == block.role and entry.number is not None and entry.number == block.number
            same_title = bool(core) and _alike(core, _core(block.title or block.text), 0.7)
            near = page is None or abs(block.page - page) <= 2
            if entry.role in ("part", "chapter", "section"):
                fits = same_number and (near or same_title) or (same_title and near and block.role == entry.role)
            else:
                fits = same_title and near
            if fits:
                best = i
                break
        if best is None and page is not None and core:
            for i, block in enumerate(blocks):
                plain = _plain(_TOKEN.sub("", block.text))
                if (block.kind == "para" and abs(block.page - page) <= 1 and len(plain.split()) <= 15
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


def _fix_drop_capitals(blocks: list[Block], words: _Words) -> None:
    """``I T will`` and ``THE mill`` after a heading: a large initial and small capitals."""
    for before, block in zip(blocks, blocks[1:]):
        if before.kind != "heading" or block.kind != "para":
            continue
        match = re.match(r"^([\"“‘']?)([A-Z]) ([A-Z]+)\b(?= [a-z])", block.text)
        if match and words.lower[(match.group(2) + match.group(3)).lower()]:
            block.text = match.group(1) + match.group(2) + match.group(3) + block.text[match.end():]
        match = re.match(r"^([\"“‘']?)([A-Z]{2,})\b(?= [a-z])", block.text)
        if match and words.seen[match.group(2).lower()]:
            block.text = match.group(1) + match.group(2).capitalize() + block.text[match.end():]


_LOOKALIKES = str.maketrans("аеорсухіАВЕКМНОРСТХ", "aeopcyxiABEKMHOPCTX")


def _latin_lookalikes(text: str) -> str:
    """A Cyrillic letter inside a Latin word looks right but breaks search, hyphens and speech."""
    return re.sub(r"[^\W\d_]*[A-Za-z][^\W\d_]*", lambda m: m.group(0).translate(_LOOKALIKES), text)


def layout_book(text: str) -> BookLayout:
    """Decide the layout of a whole transcribed book. See the module text."""
    text = _latin_lookalikes(text)
    pages = _split_pages(text)
    words = _Words(text)
    contents_pages = _find_contents(pages)
    entries = _read_contents(contents_pages)
    contents_numbers = {page.number for page in contents_pages}

    reader = _Reader([p for p in pages if p.number not in contents_numbers], text, entries)
    reader.read()
    report = reader.report
    _display_pages(reader.pages, contents_numbers)
    _drop_repeated_text(reader.pages, reader)
    _carry_notes_over(reader)
    _note_tokens(reader.pages, reader.notes, report)

    if contents_pages:
        first = contents_pages[0]
        first.blocks = [Block("heading", "Contents", first.number, hashes=2)] + entries
        for page in contents_pages[1:]:
            page.blocks = []
    blocks, trailing = _join_pages(pages, words, report)
    blocks = _settle_headings(blocks, words, entries, report)
    missing = _match_contents(entries, blocks, reader.evidence.offset(), {p.number for p in pages}, words, report)
    _fix_drop_capitals(blocks, words)
    for piece in [b for b in blocks if b.kind != "table"] + list(reader.notes.values()):
        piece.text = words.mend(piece.text)

    count = 0
    for block in blocks:
        if block.kind == "heading":
            count += 1
            block.anchor = f"sec_{count}"
    for entry in entries:
        if entry.anchor.startswith("heading:"):
            entry.anchor = blocks[int(entry.anchor.split(":")[1])].anchor

    listed = [e for e in entries if e.role != "sub"]
    report.update({
        "pages": len(pages), "contents_entries": len(listed), "contents_matched": len(listed) - len(missing),
        "notes": len(reader.notes), "notes_linked": sum(1 for n in reader.notes.values() if n.references),
        **{f"h{level}": sum(1 for b in blocks if b.kind == "heading" and b.level == level) for level in (1, 2, 3)},
    })
    result = dict(report)
    result["contents_missing"] = missing
    return BookLayout(blocks, reader.notes, [p.number for p in pages], result, reader.dropped, trailing)


# ── HTML ──────────────────────────────────────────────────────────────────

BOOK_CSS = """
p.display { text-align: center; text-indent: 0; margin: 0.4em 0; }
p.contents-entry { text-indent: -1.5em; margin: 0.2em 0 0.2em 1.5em; text-align: left; }
p.contents-section { margin-left: 3em; }
p.contents-sub { margin-left: 4.5em; }
"""

_TABLE_TAG = re.compile(r"</?(?:table|thead|tbody|tr|td|th)\b(?:\s+(?:colspan|rowspan)=\"?\d+\"?)*\s*/?>", re.I)
_INLINE_TAG = re.compile(r"</?(?:sup|sub|em|strong)>", re.I)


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
    return re.sub(r"[ \t]{2,}", " ", text).strip()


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
        text = re.sub(r"<[^>]+>", " ", _plain(_TOKEN.sub("", block.text)))
        result.append({"text": text, "font_size": 18.0 if block.kind == "heading" else 12.0,
                       "is_bold": block.kind == "heading", "is_italic": False, "is_centered": False,
                       "is_all_caps": _is_caps(text), "page_number": block.page, "char_count": len(text)})
    return result


def render_book_body(layout: BookLayout, page_images: dict | None = None, with_notes: bool = True) -> str:
    """The book as HTML, without the document head. Notes stand at the end of their section."""
    images = dict(page_images or {})
    out: list[str] = []
    waiting: list[tuple[int, int | None]] = []          # note key, its number in this section
    numbers: dict[int, int] = {}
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
        if key not in numbers:
            waiting.append((key, None))
            numbers[key] = len(waiting)
        used[key] += 1
        own = f"noteref_fn_{key}" + (f"_{used[key]}" if used[key] > 1 else "")
        return f'<sup><a id="{own}" href="#footnote_fn_{key}">{numbers[key]}</a></sup>'

    def rendered(text: str) -> str:
        return _TOKEN.sub(mark, _inline(text))

    def flush_notes() -> None:
        if not waiting:
            return
        out.append('<hr class="footnote-separator">\n<div class="footnotes">\n')
        for key, _ in waiting:
            paragraphs = [_TOKEN.sub("", _inline(p)) for p in layout.notes[key].text.split("\n")]
            label = f'<a href="#noteref_fn_{key}">{numbers[key]}</a>' if used[key] else str(numbers[key])
            out.append(f'<p id="footnote_fn_{key}">{label}. {paragraphs[0]}</p>\n')
            out.extend(f"<p>{p}</p>\n" for p in paragraphs[1:])
        out.append("</div>\n")
        waiting.clear()
        numbers_done.update(numbers)
        numbers.clear()

    numbers_done: dict[int, int] = {}

    def flush_images(up_to: int) -> None:
        for page in sorted(p for p in images if p < up_to):
            for image in images.pop(page):
                caption = html_lib.escape(re.sub(r"<[^>]+>", "", image.get("caption", "") or ""))
                tail = f"<figcaption>{caption}</figcaption>" if caption else ""
                out.append(f'<figure><img src="{image["path"]}" alt="{caption}"/>{tail}</figure>\n')

    start = _start_of_reading(layout.blocks)
    for block in layout.blocks:
        last_page = max([last_page, block.page] + block.marks)
        flush_images(min(block.marks, default=block.page))
        if block.kind == "heading" and block.level <= 2:
            flush_notes()
        out.extend(anchor(n) + "\n" for n in block.marks)
        if block.kind == "heading":
            css = ' class="start-reading"' if block is start else ""
            out.append(f'<h{block.level} id="{block.anchor}"{css}>{html_lib.escape(block.text, quote=False)}'
                       f"</h{block.level}>\n")
        elif block.kind == "contents":
            css = {"section": " contents-section", "sub": " contents-sub"}.get(block.role, "")
            text = html_lib.escape(_entry_title(block.text), quote=False)
            link = f'<a href="#{block.anchor}">{text}</a>' if block.anchor else text
            out.append(f'<p class="contents-entry{css}">{link}</p>\n')
        elif block.kind == "table":
            out.append(_table(block.text) + "\n")
        elif block.kind == "quote":
            out.append(f"<blockquote><p>{rendered(block.text)}</p></blockquote>\n")
        elif block.kind == "display":
            text = rendered(block.text)
            out.append(f'<p class="display">{f"<strong>{text}</strong>" if block.hashes else text}</p>\n')
        else:
            out.append(f"<p>{rendered(block.text)}</p>\n")
        for key in block.orphans:
            if with_notes and key not in numbers:
                waiting.append((key, None))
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


def _start_of_reading(blocks: list[Block]) -> Block | None:
    """Where the Kindle should open: the introduction or the first chapter, not the front matter."""
    headings = [b for b in blocks if b.kind == "heading" and b.level <= 2]
    for block in headings:
        if block.role in ("part", "chapter", "section") or _core(block.text).startswith("introduction"):
            return block
    return next((b for b in headings if b.role != "matter"), None)
