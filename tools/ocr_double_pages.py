"""Scans that show two book pages on every PDF page (EB-487).

The rules of ``ocr_page_layout`` know a page by its number, its head and its foot. On such a scan the
right-hand page has all three in the middle of the text, and the printed numbers grow by two from one PDF
page to the next, so that no number fits. ``book_pages`` takes every scan apart into the two pages of the
book, 2p and 2p + 1 for PDF page p. Printed number and page then grow together again, and the ordinary rules
work. ``by_scan`` gives the finished layout the numbers of the PDF pages back.

A book is known by its numbers: n on a scan and n + 1 further down it, with the same n - 2p on many scans.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from ocr_page_layout import (_CLOSE, _NOTE_LINE, _OPEN, _TOKEN, BookLayout, _as_page_numbers, _core, _filled, _hashes,
                             _is_caps, _is_finished, _is_standalone_title, _looks_like_contents, _Page, _plain,
                             _starts_lower)

Count = tuple[str, int]     # arabic or roman, and the number of the left page less twice the PDF page

_FEWEST = 5                 # scans that show n and n + 1, to tell such a book
_LISTED = re.compile(r"\d{1,4}[.)]\s")                 # "12. A sack of corn": the number of a thing, not of the page
_CONTENTS = ("contents", "tableofcontents")
_NEAR = 8                   # PDF pages: a head without its number is known by the scans this near
_TOP = 3                    # lines: the number and the head of a page stand among the first ones


class _Scan:
    """One PDF page, line by line without the empty ones."""

    def __init__(self, page: _Page):
        self.number, self.lines = page.number, page.lines
        self.at = _filled(page.lines)
        self.plain = [_plain(page.lines[i]) for i in self.at]
        self.core = [_core(plain) if len(plain) <= 60 else "" for plain in self.plain]
        self.numbers = [self._numbers(k) for k in range(len(self.at))]
        self.left: int | None = None                    # the lines that hold the two page numbers
        self.right: int | None = None

    def apart(self, k: int) -> bool:
        return self.at[k] == 0 or not self.lines[self.at[k] - 1].strip()

    def is_note(self, k: int) -> bool:
        return any(pattern.match(self.plain[k]) for pattern in _NOTE_LINE)

    def _numbers(self, k: int) -> set[tuple[str, int]]:
        """The page numbers that a line may be: a number alone, or at one end of a head."""
        plain = self.plain[k]
        if not plain:
            return set()                                # a break: "***"
        alone = _as_page_numbers(plain)
        if _LISTED.match(plain) or self.is_note(k):
            return set()
        if alone:
            return alone
        if len(plain) > 60 or not (k < _TOP or self.apart(k)):
            return set()
        ends = [word.strip(".,;:()[]—–-") for word in (plain.split()[0], plain.split()[-1])]
        return {number for word in ends if re.fullmatch(r"\d{1,4}|[ivxlc]{2,7}", word) for number in _as_page_numbers(word)}

    def has_text(self, start: int, end: int) -> bool:
        """Whether there is more than a number and a head between two lines."""
        return end - start >= _TOP or any(len(plain) > 60 for plain in self.plain[start:end])

    def is_foot(self, k: int) -> bool:
        return all(len(plain) <= 6 for plain in self.plain[k + 1:])

    def edges(self) -> set[tuple[str, int]]:
        """The page numbers at the top and at the foot."""
        return set().union(*(numbers for k, numbers in enumerate(self.numbers) if k < _TOP or self.is_foot(k)))

    def pairs(self) -> set[Count]:
        """What the count would be, for every n and n + 1 of which one stands at the top or the foot."""
        return {(kind, n - 2 * self.number)
                for a, first in enumerate(self.numbers) for kind, n in first
                for b in range(a + 1, len(self.at)) if (kind, n + 1) in self.numbers[b] and (a < _TOP or self.is_foot(b))}

    def find_numbers(self, counts: set[Count]) -> None:
        """The lines with the two numbers this scan should have."""
        def line(add: int) -> int | None:
            wanted = {(kind, 2 * self.number + count + add) for kind, count in counts}
            return next((k for k, numbers in enumerate(self.numbers) if numbers & wanted), None)
        self.left, self.right = line(0), line(1)

    def share(self, k: int) -> float:
        """How much of the text stands above a line."""
        sizes = [len(plain) for plain in self.plain]
        return sum(sizes[:k]) / max(1, sum(sizes))

    def in_the_middle(self, lines: list[int]) -> int | None:
        return min(lines, key=lambda k: abs(self.share(k) - 0.5), default=None)


def _counts(scans: list[_Scan]) -> dict[int, set[Count]] | None:
    """For every PDF page the counts that hold there, or None for a book with one page to a scan.

    Front matter has a count of its own, and a plate without a number moves the count: the nearest scans know. Two
    numbered things on a page can look the same: most of the scans with a number must agree, and the pages of an
    ordinary book must not fit their own numbers as well."""
    pairs = {scan.number: scan.pairs() for scan in scans}
    tally = Counter(count for found in pairs.values() for count in found)
    sure = {number: {count for count in found if tally[count] >= 3} for number, found in pairs.items()}
    known = sorted(number for number, found in sure.items() if found)
    ordinary = Counter((kind, n - scan.number) for scan in scans for kind, n in scan.edges())
    most = max(tally.values(), default=0)
    if (most < _FEWEST or most <= max(ordinary.values(), default=0)
            or len(known) * 2 < sum(bool(scan.edges()) for scan in scans)):
        return None
    result = {}
    for scan in scans:
        beside = [n for n in known if n <= scan.number][-1:] + [n for n in known if n >= scan.number][:1]
        result[scan.number] = set().union(*(sure[n] for n in beside))
    return result


class _Heads:
    """The running heads of the right-hand pages: the lines just above their numbers."""

    def __init__(self, scans: list[_Scan]):
        self.pages: dict[str, list[int]] = defaultdict(list)
        tops = Counter(core for scan in scans for core in {
            scan.core[k] for k in range(min(_TOP, len(scan.at))) if not scan.has_text(0, k)} if len(core) >= 3)
        above = [(scan, k) for scan in scans for k in [self._above(scan), *self._breaks(scan)] if k is not None]
        self.repeated = {core for core, n in (tops + Counter(scan.core[k] for scan, k in above)).items() if n >= 2}
        for scan, k in above:
            if self._may_be_head(scan, k) and (k == self._above(scan) or scan.core[k] in self.repeated):
                self.pages[scan.core[k]].append(scan.number)

    @staticmethod
    def _above(scan: _Scan) -> int | None:
        if scan.right is None or scan.right == 0 or not _as_page_numbers(scan.plain[scan.right]):
            return None
        return scan.right - 1

    @staticmethod
    def _breaks(scan: _Scan) -> list[int]:
        """The lines that break a sentence in two, on a scan that does not show the number of the right page."""
        if scan.right is not None:
            return []
        return [k for k in range(1, len(scan.at) - 1) if scan.core[k] and scan.apart(k) and _starts_lower(scan.plain[k + 1])]

    def _may_be_head(self, scan: _Scan, k: int) -> bool:
        """A full stop ends a head only when the book repeats it; else it ends the last words of the left page."""
        return len(scan.core[k]) >= 3 and not _starts_lower(scan.plain[k]) and (
            scan.core[k] in self.repeated or not _is_finished(scan.plain[k]))

    def above_number(self, scan: _Scan) -> int | None:
        """The head over the number of the right page. One seen on this scan only has an empty line above it."""
        k = self._above(scan)
        if k is None or not self._may_be_head(scan, k):
            return None
        alone = scan.apart(k) and not scan.is_foot(scan.right)
        return k if alone or len(self.pages[scan.core[k]]) >= 2 else None

    def without_number(self, scan: _Scan) -> int | None:
        """A head of the right pages nearby, on a scan that does not give the number. Before the first of them the
        same words are the title that they repeat."""
        return scan.in_the_middle([
            k for k, core in enumerate(scan.core) if core in self.pages and scan.has_text(0, k)
            and self.pages[core][0] <= scan.number and any(abs(page - scan.number) <= _NEAR for page in self.pages[core])])


def _title(scan: _Scan) -> int | None:
    """Where the right page begins that has its number at the foot: with a title, as the first page of a chapter."""
    titles = [bool(_hashes(scan.lines[i]) or _is_standalone_title(plain) or _is_caps(plain))
              for i, plain in zip(scan.at, scan.plain)]
    return scan.in_the_middle([k for k, found in enumerate(titles) if found and not (k and titles[k - 1]) and scan.has_text(0, k)])


def _same_head(scan: _Scan) -> int | None:
    """The head on top of the scan comes again below the text of the left page."""
    tops = {core for k, core in enumerate(scan.core[:_TOP]) if len(core) >= 3 and not scan.has_text(0, k)}
    return scan.in_the_middle([k for k, core in enumerate(scan.core) if core in tops and scan.apart(k) and scan.has_text(0, k)])


def _after_notes(scan: _Scan) -> int | None:
    """The notes of the left page stand in the middle, and the right page begins where the text goes on after them."""
    found, in_notes = [], False
    for k in range(len(scan.at)):
        if scan.is_note(k):
            in_notes = True
        elif scan.apart(k) and not (in_notes and _LISTED.match(scan.plain[k])):
            if in_notes:
                found.append(k)
            in_notes = False
    return scan.in_the_middle(found)


def _contents_turn(scan: _Scan, begins: list[int]) -> int | None:
    """The printed contents begins on the right page, or ends on the left one. ``begins``: the scans with its title.
    Notes that end in page numbers look the same, far from it."""
    for k in range(1, len(scan.at)):
        if scan.core[k] in _CONTENTS and any(len(scan.core[i]) >= 3 and not scan.numbers[i] for i in range(k)):
            return k
    if not any(0 <= scan.number - page <= _NEAR for page in begins):
        return None
    for k in range(2, len(scan.at)):
        if _hashes(scan.lines[scan.at[k]]) and _looks_like_contents(scan.plain[:k]) and not _looks_like_contents(scan.plain[k:]):
            return k
    return None


def _turn(scan: _Scan, heads: _Heads, contents: list[int]) -> int | None:
    """The line that the right page begins with, or None where nothing shows it. Then nothing of its
    number or its head is in the text either, and the scan stays in one piece."""
    left, right = scan.left, scan.right
    left_at_foot = left is not None and scan.has_text(0, left) and left + 1 < len(scan.at)
    if right is None:
        if left_at_foot:
            return left + 1
        signs = (heads.without_number(scan), _same_head(scan), _after_notes(scan), _contents_turn(scan, contents))
        return next((k for k in signs if k is not None), None)
    head = heads.above_number(scan)
    if head is not None:
        return head
    if not scan.is_foot(right):
        return right
    if left_at_foot:
        return left + 1
    return next(k for k in (_title(scan), _after_notes(scan), right) if k is not None)


def _take_out(scan: _Scan, start: int, end: int, dropped: list[tuple[int, str, str]]) -> None:
    for k in range(start, end):
        dropped.append((2 * scan.number + 1, "number" if k == scan.right else "header", scan.plain[k]))
        scan.lines[scan.at[k]] = ""


def book_pages(pages: list[_Page]) -> tuple[list[_Page], list[tuple[int, str, str]]] | None:
    """The pages of the book, two for every scan that shows both; None for a book with one page to a scan.

    Where the heads of both pages stand on top, the text below them stays in one piece. The right-hand head is
    then left out here: it and its number are certain, and a page with nothing but its head looks like a title page."""
    scans = [_Scan(page) for page in pages]
    counts = _counts(scans)
    if counts is None:
        return None
    for scan in scans:
        scan.find_numbers(counts[scan.number])
    heads = _Heads(scans)
    contents = [scan.number for scan in scans if any(core in _CONTENTS for core in scan.core)]
    result, dropped = [], []
    for scan in scans:
        turn = _turn(scan, heads, contents)
        if turn is not None and scan.right is not None and scan.right < 5 and not scan.has_text(0, turn):
            _take_out(scan, turn, scan.right + 1, dropped)
            turn = _after_notes(scan)
        cut = len(scan.lines) if turn is None else scan.at[turn]
        result.append(_Page(2 * scan.number, scan.lines[:cut]))
        if turn is not None:
            result.append(_Page(2 * scan.number + 1, scan.lines[cut:]))
    return result, dropped


def by_scan(layout: BookLayout) -> BookLayout:
    """Give everything the number of its PDF page. A PDF page has one mark, where its first line stands."""
    marked: set[int] = set()

    def first(pages: list[int]) -> list[int]:
        found = [page for page in dict.fromkeys(n // 2 for n in pages) if page not in marked]
        marked.update(found)
        return found

    def turn(match: re.Match) -> str:
        if match.group(1) != "p":
            return match.group(0)
        return "".join(f"{_OPEN}p{page}{_CLOSE}" for page in first([int(match.group(2))]))

    for block in layout.blocks:
        block.page //= 2
        block.marks = first(block.marks)
        block.text = _TOKEN.sub(turn, block.text)
        if block.anchor.startswith("page_"):
            block.anchor = f"page_{int(block.anchor[5:]) // 2}"
    layout.trailing_marks = first(layout.trailing_marks)
    for note in layout.notes.values():
        note.page //= 2
    layout.report["double_pages"] = len({n // 2 for n in [*layout.pages, *(n for n, _, _ in layout.dropped)] if n % 2})
    layout.pages = list(dict.fromkeys(n // 2 for n in layout.pages))
    layout.report["pages"] = len(layout.pages)
    for name in ("picture_pages", "broken_off_pages"):
        layout.report[name] = sorted({n // 2 for n in layout.report[name]})
    layout.dropped = [(n // 2, reason, line) for n, reason, line in layout.dropped]
    return layout
