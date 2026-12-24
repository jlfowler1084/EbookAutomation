"""Footnote marks of a scan, told by their ink on the page picture (EB-508).

A scan's text layer often gives a raised footnote mark the height and the place of any other figure, so the text alone
does not tell the mark in "river.7" from a number. The picture behind the text does: the ink of a mark stands clearly
above the line, that of a number or a verse number stands on it.

``is_raised`` measures one figure, ``pair_with_footnotes`` decides for the whole book which raised figures are marks and
which footnote each one has. Neither knows about PDF files or the converted book: ``extract_tts_text`` reads the pages
(``_read_ink_note_marks``) and links what comes out.

Measured on the 23 scans of the 50-book kit: 4,454 marks in four books, none in the others; each mark was compared with
the scan, and all are right. numpy and scipy are optional: without them no mark is read this way and the conversion goes on.
"""
from __future__ import annotations

from collections import Counter
from statistics import median
from typing import Any, Callable, Sequence

from ocr_page_layout import _sure_pairs

DOTS_PER_INCH = 300
MARKS_LEAST = 20            # fewer in a book are no sign ...
_MARKS_A_PAGE = 0.1         # ... nor is less than a mark in ten pages: 4 books have 0.5 or more a page, the others 0.05 at most

# Lengths in heights of a small letter ("x") of the figure's own row.
_LIFT = (0.33, 0.95)        # how high a mark's foot stands above the line; other figures stand up to 0.2 above it
_FIGURE_HEIGHT = 0.82       # a raised figure is higher than this (about 1.05), a raised letter read as one 0.62 to 0.74
_JOINED = 1.2               # ink wider than this is a figure together with its neighbour

_NOTE_WORDS = 4             # a footnote has at least so many letters and figures behind its number
_LARGEST_NOTE = 1.1         # a line of the text that begins with a number has letters 1.16 times as high as a footnote
_NEARBY = 3                 # so many marks before and behind show whether the count goes on

_ON_THE_LINE = frozenset("acemnorsuvwxzhikbdfltABCDEFGHIKLMNOPRSTUVWXYZ")     # letters whose foot is the line
_SMALL = frozenset("acemnorsuvwxz")

Box = Sequence[float]


def available(log: Callable[[str], None]) -> bool:
    """Whether the pictures can be measured here; says so in the log when they cannot."""
    try:
        import numpy  # noqa: F401
        import scipy.ndimage  # noqa: F401
    except ImportError:
        log("  Footnote marks by their ink: numpy or scipy not installed, none read (EB-508)")
        return False
    return True


def is_raised(dark: Any, text: str, boxes: Sequence[Box | None], first: int, end: int) -> bool:
    """Whether the figures ``text[first:end]`` are printed raised, by the page picture; the lowest of them decides.

    ``dark`` is the page at DOTS_PER_INCH, true where there is ink; ``boxes`` are the places of the characters in
    points. The line and the height of a small letter come from the ink of the letters in the same row. The boxes of a
    text layer lie beside the print now and then: two or three figures may all stand up to 0.7 of a figure's width to
    one side of theirs. One figure alone would then fit the ink of its neighbours. An old-style 1, 2 or 0 is as low as
    a letter, so the tallest figure of a number tells that it is one.
    """
    import numpy as np
    from scipy import ndimage

    scale = DOTS_PER_INCH / 72
    left, right = boxes[first][0], boxes[end - 1][2]
    middle, height = (boxes[first][1] + boxes[first][3]) / 2, boxes[first][3] - boxes[first][1]
    row = [k for k in range(max(0, first - 400), min(len(text), end + 400))
           if boxes[k] and text[k] in _ON_THE_LINE
           and abs((boxes[k][1] + boxes[k][3]) / 2 - middle) < 0.45 * max(height, boxes[k][3] - boxes[k][1])
           and left - 110 < (boxes[k][0] + boxes[k][2]) / 2 < right + 110]
    if len(row) < 3:
        return False
    line_height = median(boxes[k][3] - boxes[k][1] for k in row)
    x0 = max(0, int((min([left, *(boxes[k][0] for k in row)]) - 3) * scale))
    y0 = max(0, int((min(boxes[k][1] for k in row) - 0.35 * line_height) * scale))
    x1 = int((max([right, *(boxes[k][2] for k in row)]) + 3) * scale) + 1
    y1 = int((max(boxes[k][3] for k in row) + 0.25 * line_height) * scale) + 1
    labels, _ = ndimage.label(dark[y0:y1, x0:x1], structure=np.ones((3, 3)))
    # every piece of ink: left, top, right, foot, its label and its place in `labels`
    ink = [((x.start + x0) / scale, (y.start + y0) / scale, (x.stop + x0) / scale, (y.stop + y0) / scale, k, (y, x))
           for k, (y, x) in enumerate(ndimage.find_objects(labels), start=1)]

    letters = []        # foot and height of the ink of each letter in the row, how far from the figure, small or not
    for k in row:
        centre = (boxes[k][0] + boxes[k][2]) / 2
        own = [piece for piece in ink
               if piece[0] - 0.3 <= centre <= piece[2] + 0.3 and 0.2 * line_height < piece[3] - piece[1] < 1.1 * line_height
               and abs((piece[1] + piece[3]) / 2 - middle) < 0.6 * line_height]
        if own:
            piece = min(own, key=lambda p: abs((p[0] + p[2]) / 2 - centre))
            letters.append((abs(centre - left), piece[3], piece[3] - piece[1], text[k] in _SMALL))
    if len(letters) < 3:
        return False
    line = median(foot for _, foot, _, _ in sorted(letters)[:25])
    small = [tall for _, foot, tall, is_small in letters if is_small and abs(foot - line) < 0.12 * line_height]
    if len(small) < 2:
        return False
    x_height = median(small)

    figures = [piece for piece in ink if piece[3] - piece[1] >= 0.62 * x_height
               and (line - piece[3]) / x_height < 1.15 and 0.55 < (line - piece[1]) / x_height < 2.6]

    def lift(piece: tuple, at: float, width: float) -> float:
        """How high the figure at this place stands above the line."""
        x_left, top, x_right, foot, label, place = piece
        if x_right - x_left > _JOINED * x_height:       # only the part of the ink under this figure
            columns = slice(max(0, int((at - 0.4 * width - x_left) * scale)), max(1, int((at + 0.4 * width - x_left) * scale) + 1))
            rows = np.flatnonzero((labels[place] == label)[:, columns].any(axis=1))
            foot = top + (rows[-1] + 1) / scale if len(rows) else foot
        return (line - foot) / x_height

    wanted = [((boxes[k][0] + boxes[k][2]) / 2, boxes[k][2] - boxes[k][0]) for k in range(first, end)]
    for step in range(-7, 8) if len(wanted) > 1 else (0,):
        shift = step / 10 * wanted[0][1]
        nearest = [(min(figures, key=lambda p: abs((p[0] + p[2]) / 2 - at - shift)), at + shift, width) for at, width in wanted]
        away = sum(abs((piece[0] + piece[2]) / 2 - at) for piece, at, _ in nearest)
        tallest = max(piece[3] - piece[1] for piece, _, _ in nearest)
        if (away <= 1.2 * len(wanted) * wanted[0][1] and tallest >= _FIGURE_HEIGHT * x_height
                and _LIFT[0] <= min(lift(*figure) for figure in nearest) < _LIFT[1]):
            return True
    return False


def pair_with_footnotes(pages: Sequence[dict[str, Any]]) -> list[tuple[int, dict[str, Any], dict[str, Any]]]:
    """(index of the page, mark, footnote) for every raised figure of a book that is a footnote mark.

    A page has ``figures`` (the raised ones with a row of their number lower on the page, in the order of the text:
    ``num``, ``left``, ``foot``), ``notes`` (every printed row that begins with a number: ``num``, ``way``, the sign
    behind the number, ``behind``, ``left``, ``top`` and ``size``, the height of its letters) and ``middle``, where its
    second column begins, or None.

    A figure is a mark when a footnote with its number stands lower on the page, marks and footnotes are paired in
    order, and the number before or behind it stands nearby. A book writes its footnotes one way ("7. Text" or
    "7 Text") and in small type; other rows are a list or a line of the text. Few such marks for the book are none.
    """
    ways = Counter(note["way"] for page in pages for figure in page["figures"] for note in page["notes"]
                   if note["num"] == figure["num"])
    if not ways:
        return []
    way = ways.most_common(1)[0][0]
    pairs: list[tuple[int, dict, dict]] = []
    for index, page in enumerate(pages):
        def column(place: dict) -> bool:
            return page["middle"] is not None and place["left"] > page["middle"]
        notes = [note for note in page["notes"] if note["way"] == way and len(note["behind"]) >= _NOTE_WORDS]
        figures = list(page["figures"])
        if page["middle"] is not None:
            figures.sort(key=lambda f: (column(f), round(f["foot"] / 4), f["left"]))
            notes.sort(key=lambda n: (column(n), n["top"]))
        matched = _sure_pairs([(i, figure["num"]) for i, figure in enumerate(figures)],
                              [(len(figures) + k, note["num"]) for k, note in enumerate(notes)])
        pairs += [(index, figures[i], notes[k]) for i, k in matched.items() if notes[k]["top"] > figures[i]["foot"]]
    if not pairs:
        return []

    largest = _LARGEST_NOTE * median(note["size"] for _, _, note in pairs)
    pairs = [pair for pair in pairs if pair[2]["size"] <= largest]
    numbers = [{note["num"] for note in page["notes"] if note["way"] == way and note["size"] <= largest} for page in pages]
    raised = [figure for page in pages for figure in page["figures"]]
    place = {id(figure): k for k, figure in enumerate(raised)}

    def goes_on(index: int, figure: dict) -> bool:
        k = place[id(figure)]
        behind = {f["num"] for f in raised[k + 1:k + 1 + _NEARBY]}.union(*numbers[index:index + 2])
        before = {f["num"] for f in raised[max(0, k - _NEARBY):k]}.union(*numbers[max(0, index - 1):index + 1])
        if figure["num"] == 1:
            return 2 in behind
        return bool({figure["num"] - 1, figure["num"] + 1} & (before | behind))
    marks = [pair for pair in pairs if goes_on(*pair[:2])]
    return marks if len(marks) >= max(MARKS_LEAST, _MARKS_A_PAGE * len(pages)) else []
