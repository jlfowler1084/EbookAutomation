"""EB-482: which printed lines of a page make one paragraph, and which of them cannot be a heading.

The extractor starts a paragraph where the type changes from one line to the next: another size, bold or slanted type,
a line that stands in the middle of the page. A scan's text layer in several fonts changes all of that inside a
sentence, and so does ordinary print: the short last line of a paragraph counts as centred, a title in italics fills a
line, a footnote's first line has a raised number. The pieces were then taken for headings (csapp: 862 false ones).

The printer said it with white space, and these rules read that. A line goes on with the paragraph of the line above
when it stands at the usual distance under it, at the same left edge (or the line above is set in, as a first line is),
in type of about the same size, and the line above is full; a sentence that stops in the middle and goes on in small
letters needs no full line. Bold type, a bullet, a number alone and a line that the book repeats begin something new.

Two things are never told from one page: the usual line distance of a type size, and the lines that repeat. ``learn``
takes them from the whole book.

A line is a dict with x0, x1, y0 (from the foot of the page), size, text (with tags), bold, italic, ``bold_ends``
(whether its first and its last letter are bold) and, where its type is mostly bold or slanted, ``styled_text``: the
text in which those letters carry their tags too. A page is a list of lines in reading order.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable
from typing import Any, NamedTuple

Line = dict[str, Any]

SAME_ROW = 0.35         # pieces closer than this many line distances stand on one printed row
CLOSE = 1.25            # the next line of a paragraph is at most this many line distances below
UNDER_TEXT = 1.3        # a line this close under another one does not stand free, as a heading does
NEAR_SIZE = 1.5         # lines whose sizes differ by more points than this are different texts
SAME_SIZE = 0.5
SAME_EDGE = 0.4         # left edges this many letter heights apart are one edge
SET_IN = 4              # a first line is set in by up to this many letter heights
FULL = 2                # a line that ends this many letter heights before the text's right edge is still full
SHORT = 8               # a line under this many letter heights is a label or a cell, no line of text
ROW_GAP = 1.2           # pieces of one row up to this many letter heights apart are one line of text
TYPE_DISTANCE = 1.2     # the line distance of a type size the book has too few lines of
FEW = 5                 # fewer gaps than this do not tell a line distance
WIDE = 120              # points: only lines of text tell it
REPEATED = 5            # a short line on this many pages repeats
SHORT_TEXT = 60         # letters

_ENDED = re.compile(r'[.!?:;"\u201d\u2019\')\]]\s*(\d+)?$')         # a sentence, with the number of its note
_NUMBER_ALONE = re.compile(r'[\W\d]*')
_ITEM = re.compile(r'[\u2022\u25aa\u25a0\u25cf\u25cb\u25e6\u2023*\u2020\u2021\u00a7]')     # a bullet, a footnote's sign
_SMALL = re.compile(r'(?!\d+\.\s)[^A-Za-z]*[a-z]')
_NUMBERED = re.compile(r'\d+[.)\s]')
_HEADINGS_NUMBER = re.compile(r'\d+|[IVXLC]+|[A-Za-z]')


def plain(line: Line) -> str:
    """The text of a line without its tags."""
    return re.sub(r'<[^>]+>', '', line['text']).strip()


def _letters(line: Line) -> str:
    return re.sub(r'[\W_]', '', plain(line))


class Habits(NamedTuple):
    """What the lines of a book have in common."""
    distances: dict[float, int]     # type size: the usual distance from line to line
    repeated: frozenset[str]        # short lines that stand on several pages (a running head, "[Return]")

    def distance(self, size: float) -> float:
        return self.distances.get(size, TYPE_DISTANCE * size)


def learn(pages: Iterable[list[Line]]) -> Habits:
    """The habits of the book that these pages are."""
    gaps: dict[float, Counter[int]] = {}
    seen: Counter[str] = Counter()
    for lines in pages:
        seen.update({text for text in map(plain, lines) if len(text) < SHORT_TEXT})
        for above, below in zip(lines, lines[1:]):
            gap = above['y0'] - below['y0']
            if (abs(above['x0'] - below['x0']) < 2 and above['x1'] - above['x0'] > WIDE and 0 < gap < 4 * above['size']
                    and above['size'] == below['size']):        # not from a heading to its text
                gaps.setdefault(above['size'], Counter())[round(gap)] += 1
    return Habits({size: found.most_common(1)[0][0] for size, found in gaps.items() if sum(found.values()) >= FEW},
                  frozenset(text for text, count in seen.items() if count >= REPEATED))


def _is_number(line: Line) -> bool:
    return bool(_HEADINGS_NUMBER.fullmatch(_letters(line)))


def _is_text(other: Line, line: Line) -> bool:
    """Whether ``other`` is text beside or above ``line``: no speck of the scan (a letter or signs alone), no number in much
    smaller type (a speck again, or a note's mark), and nothing in the other column of the page."""
    letters = _letters(other)
    if {other.get('_column_side'), line.get('_column_side')} == {'left', 'right'}:
        return False
    if letters.isdigit():
        return other['size'] >= line['size'] - NEAR_SIZE
    return len(letters) > 1 or any(sign.isdigit() for sign in letters)


def mark_rows(lines: list[Line], habits: Habits) -> None:
    """Mark each line of a page with ``_left``, where its printed row begins, and ``_no_heading``: it shares its row with
    other text, or stands close under another line. A number before or above it ("3.1", "IV") is a heading's own."""
    for line in lines:
        distance = habits.distance(line['size'])
        row = [other for other in lines if other is not line and abs(other['y0'] - line['y0']) < SAME_ROW * distance]
        text = [other for other in row if _is_text(other, line)]
        own_number = all(_is_number(other) and other['x1'] < line['x0'] for other in text)
        close = any(distance / 2 < other['y0'] - line['y0'] <= UNDER_TEXT * distance and _is_text(other, line)
                    and not _is_number(other) for other in lines)
        line['_no_heading'] = close or not own_number
        line['_left'] = line['x0']
        for other in sorted(row, key=lambda other: -other['x1']):
            if other['x0'] < line['_left'] and line['_left'] - other['x1'] <= ROW_GAP * line['size']:
                line['_left'] = other['x0']


def no_heading(lines: list[Line]) -> bool:
    """Whether the paragraph that these lines make cannot be a heading (see mark_rows). Its first line with words tells:
    in "3.1 Of the Mills" that is the title, and the number before it shares its row."""
    words = (line for line in lines if not _is_number(line))
    return bool(next(words, lines[0]).get('_no_heading'))


def goes_on(above: Line, line: Line, lines: list[Line], habits: Habits) -> bool:
    """Whether ``line`` goes on with the paragraph that ``above`` belongs to, on the page ``lines`` (see mark_rows)."""
    if above.get('code_x0') is not None or line.get('code_x0') is not None or line.get('_starts_paragraph'):
        return False
    if abs(above['size'] - line['size']) > NEAR_SIZE:
        return False
    size = min(above['size'], line['size'])
    distance = max(habits.distance(above['size']), habits.distance(line['size']))
    gap = above['y0'] - line['y0']
    # Bold type begins something new, but not a word in bold that goes on over the line's end.
    bold_goes_on = above['bold'] == line['bold'] or above['bold_ends'][1] == line['bold_ends'][0]
    if abs(gap) < SAME_ROW * distance:
        return bold_goes_on and -1 <= line['x0'] - above['x1'] <= size
    if not 0 < gap <= CLOSE * distance:
        return False

    ended, text = _ENDED.search(plain(above)), plain(line)
    if _NUMBER_ALONE.fullmatch(text) or _ITEM.match(text):
        return False
    small = _SMALL.match(text)
    if not small and (text in habits.repeated or any(ln.get('_column_text') or ln.get('_column_side') for ln in (above, line))):
        return False                    # in a column a capital begins the next entry (EB-463)
    left = above.get('_left', above['x0'])
    if small and not ended and bold_goes_on and abs(left - line['x0']) <= SET_IN * size and above['x1'] - left > SHORT * size:
        return True

    if above['bold'] != line['bold'] or not (-SAME_EDGE * size <= left - line['x0'] <= SET_IN * size):
        return False
    right = max((other['x1'] for other in lines if abs(other['size'] - size) <= NEAR_SIZE
                 and other['x0'] <= line['x0'] + SET_IN * size and other['x1'] > left + SHORT * size), default=None)
    if right is None or above['x1'] < right - FULL * size:
        return False
    return bool(small or not ended or (not _NUMBERED.match(text) and above['italic'] == line['italic']
                                       and abs(above['size'] - line['size']) <= SAME_SIZE))


def _tidy(text: str) -> str:
    """No bold or slanted space alone, or at the ends of a span: "16.<em> New" hid the number of a note."""
    text = re.sub(r'<(em|strong)>(\s*)</\1>', r'\2', text)
    text = re.sub(r'<(em|strong)>(\s+)', r'\2<\1>', text)
    return re.sub(r'(\s+)</(em|strong)>', r'</\2>\1', text)


def one_paragraph(lines: list[Line]) -> tuple[list[Line], tuple[float, float]]:
    """The lines of a paragraph in one style, the first with the size that most of its letters have; and the sizes of its
    first and last line. Lines of several styles make a plain paragraph, with its bold and slanted letters tagged."""
    ends = lines[0]['size'], lines[-1]['size']
    if len({(line['bold'], line['italic']) for line in lines}) > 1:
        lines = [{**line, 'bold': False, 'italic': False, 'text': _tidy(line.get('styled_text') or line['text'])}
                 for line in lines]
    letters: Counter[float] = Counter()
    for line in lines:
        letters[line['size']] += len(line['text'])
    if len(letters) > 1:
        lines = [{**lines[0], 'size': letters.most_common(1)[0][0]}, *lines[1:]]
    return lines, ends
