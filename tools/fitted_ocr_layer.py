"""EB-434: the type size of a line in a scan's hidden OCR layer that was fitted to the letter boxes.

Some scanners rebuild the page's type (several fonts, sizes that agree from line to line). Others put the text down in
one font and set each line at whatever size fills the boxes of its letters. In such a fitted layer a line without tall
letters is "smaller" than its neighbours, and every size is too small for the distance between the lines. The extractor
starts a paragraph where the size changes or where a gap is large against the size, so it broke sentences in the
middle and took the pieces for headings.

The distance between the lines and their two ends are what the printer set. In a run of lines at one distance:

- lines as far apart as the book's running text are running text and get the size of the running text;
- a stretch of lines set closer and in smaller type (notes, long quotations) gets the middle size of its lines;
- notes of a line or two under the text, after a little more white space, are left as they are;
- a short line amid the text (verse, a speech in a play) gets the size of the text round it;
- a line much larger than its neighbours keeps its size: real headings are larger, or stand apart;
- a paragraph begins after a line that ends short, or at a line set in or out where the page sets its paragraphs so.

Lines that are all short, with white space round them (a title, a running head, a page number), are set apart: they
are no part of a sentence that goes on after them.

A line is a dict with x0, x1, y0, size and text; the functions work on one page, in reading order.
"""
from __future__ import annotations

from itertools import groupby
from statistics import median
from typing import Any

Line = dict[str, Any]

HIDDEN_SHARE = 0.90     # the layer is hidden text (EB-420's census: 0 or 1 in almost every book)
RUN_GAP = 1.35          # lines up to this many line distances apart belong to one run
SAME_ROW = 0.3          # pieces closer than this many line distances stand on one printed line
SPLIT_GAP = 1.15        # notes under the text, and text under a running head, stand this many line distances below
AROUND = 3              # the middle size is taken over a line and this many lines on each side of it
RUNNING_GAP = 0.95      # lines at least this many of the book's line distances apart are running text
RUNNING_SIZE = (0.75, 1.3)   # ... when their middle size is this near the book's
SMALL_TYPE = 0.93       # lines set closer are notes only when their middle size is under this share of the book's
LARGER = 1.25           # a line this much larger than the lines around it keeps its size (a heading)
NEAR = 1.2              # ... unless it fills the line and the lines above and below are this near
SMALLER = 0.6           # so does one this much smaller (a note mark, a speck)
MARGIN = 3.2            # line distances from the run's edge that still count as reaching it (about four letters m)
MIN_RUN = 3
EDGE_ROWS = 2           # a running head and a page number stand in the first or last rows of a page
SHORT = 0.6             # a line under this share of the page's widest line is short
SHORT_END = 1.5         # a line that stops this many line distances before the right edge ends a paragraph
INDENT = 0.5            # a line this many line distances to the right of its neighbours is indented
OVERLAP = 0.25          # pieces of one printed line may overlap by this many line distances


def _rows(lines: list[Line], pitch: float) -> list[list[int]]:
    """The indexes of the lines, pieces of one printed line together."""
    rows: list[list[int]] = []
    for i, ln in enumerate(lines):
        if rows and abs(lines[rows[-1][0]]["y0"] - ln["y0"]) < SAME_ROW * pitch:
            rows[-1].append(i)
        else:
            rows.append([i])
    return rows


def _runs(lines: list[Line], pitch: float) -> list[list[list[int]]]:
    """Rows that follow each other down the page without a gap."""
    runs: list[list[list[int]]] = []
    for row in _rows(lines, pitch):
        gap = lines[runs[-1][-1][0]]["y0"] - lines[row[0]]["y0"] if runs else 0
        if runs and 0 < gap <= RUN_GAP * pitch:
            runs[-1].append(row)
        else:
            runs.append([row])
    return runs


def _all_short(lines: list[Line], run: list[list[int]], widest: float) -> bool:
    """A title, a running head, a page number. A running head and the page number at the other margin are one row, of
    short pieces; three rows or more of short pieces are a table or two columns."""
    parts = run if len(run) >= MIN_RUN else [[i] for row in run for i in row]
    return all(max(lines[i]["x1"] for i in part) - min(lines[i]["x0"] for i in part) < SHORT * widest
               for part in parts)


def _split(lines: list[Line], run: list[list[int]], pitch: float, widest: float) -> list[list[list[int]]]:
    """The run in two where notes begin under the text, or the text under a running head: a little more white space,
    and smaller type from there to the end. One or two such lines would else be taken for a part of the text."""
    for n in range(len(run) - 1, 0, -1):
        if (lines[run[n - 1][0]]["y0"] - lines[run[n][0]]["y0"] >= SPLIT_GAP * pitch
                and (n >= MIN_RUN or _all_short(lines, run[:n], widest))):
            above, below = (median(_row_size(lines, row) for row in part) for part in (run[:n], run[n:]))
            if below < SMALL_TYPE * above:
                return [run[:n], run[n:]]
    return [run]


def _running_rows(lines: list[Line], run: list[list[int]], pitch: float) -> list[int]:
    """Of a run, the rows that are its text: a row that reaches the right edge, or follows one that does (the last
    line of a paragraph), and starts near the left edge or in line with others near it (a long quotation, a list with
    its entries set in). A centred title or a line of verse is neither."""
    starts = [min(lines[i]["x0"] for i in row) for row in run]
    ends = [max(lines[i]["x1"] for i in row) for row in run]
    left, right, reach = min(starts), max(ends), MARGIN * pitch
    full = [end >= right - reach for end in ends]
    in_line = [sum(abs(lines[i]["x0"] - start) < SAME_ROW * pitch for row in _around(run, n) for i in row) >= MIN_RUN
               for n, start in enumerate(starts)]
    return [n for n, start in enumerate(starts)
            if (start <= left + reach or in_line[n]) and (full[n] or (n and full[n - 1]))]


def _starts(lines: list[Line], run: list[list[int]], pitch: float) -> list[bool]:
    """Which rows of a run begin a paragraph: a row after one that ends short of the right edge, and a row set in from
    its neighbours, or out from them (notes, a bibliography), where most rows after a short one are set that way. The
    first row is not judged."""
    left = [min(lines[i]["x0"] for i in row) for row in run]
    right = [max(lines[i]["x1"] for i in row) for row in run]
    edge = max(right)
    after_short = [n > 0 and right[n - 1] < edge - SHORT_END * pitch for n in range(len(run))]
    middle = [median(_around(left, n)) for n in range(len(run))]
    begins = list(after_short)
    for side in (1, -1):
        off = [side * (x - m) >= INDENT * pitch for x, m in zip(left, middle)]
        first = [o for o, short in zip(off, after_short) if short]
        if sum(first) * 2 > len(first):
            begins = [b or (n > 0 and off[n] and not off[n - 1]) for n, b in enumerate(begins)]
    return begins


def _amid(lines: list[Line], run: list[list[int]], n: int, pitch: float, size: float) -> bool:
    """A row that goes on a paragraph, whatever its size: it is as near to the row above as the rest, its size fits
    between them (type is not larger than the distance between its lines), and it begins with a small letter or
    fills the line with the next row as near."""
    y = [lines[row[0]]["y0"] for row in run]
    if n == 0 or size > pitch or y[n - 1] - y[n] > NEAR * pitch:
        return False
    if lines[run[n][0]]["text"][:1].islower():
        return True
    reach = MARGIN * pitch
    return (n + 1 < len(run) and y[n] - y[n + 1] <= NEAR * pitch
            and max(lines[i]["x1"] for i in run[n]) >= max(lines[i]["x1"] for row in run for i in row) - reach)


def _around(values: list, k: int) -> list:
    return values[max(0, k - AROUND):k + AROUND + 1]


def _row_size(lines: list[Line], row: list[int]) -> float:
    return lines[max(row, key=lambda i: len(lines[i]["text"]))]["size"]


def book_type(pages: list[list[Line]]) -> tuple[float, float] | None:
    """(line distance, size) of a book's running text, from the lines of some of its pages; None when too few of
    them show it."""
    gaps: list[float] = []
    sizes: list[float] = []
    for lines in pages:
        wide = sorted(ln["x1"] - ln["x0"] for ln in lines)
        if len(wide) < 8:
            continue
        full = wide[int(len(wide) * 0.8)]
        prev = None
        for ln in lines:
            if ln["x1"] - ln["x0"] >= 0.85 * full and len(ln["text"]) > 25:
                if prev is not None and prev["y0"] - ln["y0"] > 0.5 * ln["size"]:
                    gaps.append(prev["y0"] - ln["y0"])
                    sizes.append(ln["size"])
                prev = ln
            else:
                prev = None
    if len(gaps) < 20:
        return None
    pitch = median(gaps)
    of_text = [s for g, s in zip(gaps, sizes) if abs(g - pitch) <= 0.1 * pitch]
    return pitch, round(median(of_text) * 2) / 2


def pieces_in_order(lines: list[Line], pitch: float) -> list[Line]:
    """The lines with the pieces of each printed line from left to right: the boxes of one line's pieces differ a
    little in height, so a full stop could come before its sentence. Pieces that overlap stay as they are."""
    out: list[Line] = []
    for row in _rows(lines, pitch):
        pieces = sorted((lines[i] for i in row), key=lambda ln: ln["x0"])
        apart = all(b["x0"] >= a["x1"] - OVERLAP * pitch for a, b in zip(pieces, pieces[1:]))
        out.extend(pieces if apart else (lines[i] for i in row))
    return out


def even_out_sizes(lines: list[Line], pitch: float, size: float) -> int:
    """Give the running lines of a page their type size, in place, and their line distance as ``_pitch``; mark the
    line a paragraph begins with ``_starts_paragraph``, lines among running text and away from the page's edges
    ``_inside``, and short lines with white space above and below (a title, a running head, a page number) ``_set_apart``.

    ``pitch`` and ``size`` are the book's (``book_type``). Returns how many lines changed size."""
    changed = 0
    widest = max((ln["x1"] - ln["x0"] for ln in lines), default=0)
    page = _rows(lines, pitch)
    inside = {i for row in page[EDGE_ROWS:-EDGE_ROWS] for i in row}
    for run in (part for whole in _runs(lines, pitch) for part in _split(lines, whole, pitch, widest)):
        if _all_short(lines, run, widest):
            of_run = [i for row in run for i in row]
            middle = median(_row_size(lines, row) for row in run)
            for i in of_run:
                lines[i]["_set_apart"] = True
                if len(run) >= MIN_RUN and SMALLER * middle <= lines[i]["size"] <= LARGER * middle:
                    changed += lines[i]["size"] != middle      # the lines of one title
                    lines[i]["size"] = middle
            continue
        if len(run) < MIN_RUN:
            continue
        rows = _running_rows(lines, run, pitch)
        if len(rows) < MIN_RUN:
            continue
        for i in inside.intersection(i for row in run for i in row):
            lines[i]["_inside"] = True
        gaps = [lines[a[0]]["y0"] - lines[b[0]]["y0"] for a, b in zip(run, run[1:])]
        starts = _starts(lines, run, pitch)
        sizes = [_row_size(lines, run[n]) for n in rows]
        middles = [median(_around(sizes, k)) for k in range(len(rows))]
        near = [median(gaps[max(0, n - AROUND):n + AROUND]) for n in rows]
        running = [RUNNING_SIZE[0] <= m / size <= RUNNING_SIZE[1]
                   and (gap >= RUNNING_GAP * pitch or m > SMALL_TYPE * size) for m, gap in zip(middles, near)]
        running = [median(_around(running, k)) > 0.5 for k in range(len(rows))]
        given: dict[int, float] = {}
        for is_running, stretch in groupby(range(len(rows)), key=running.__getitem__):
            ks = list(stretch)
            new = size if is_running else round(median(sizes[k] for k in ks) * 2) / 2
            for k in ks:
                given[rows[k]] = new
                if sizes[k] > LARGER * middles[k] and not _amid(lines, run, rows[k], pitch, sizes[k]):
                    continue
                for i in run[rows[k]]:
                    if lines[i]["size"] >= SMALLER * middles[k]:
                        changed += lines[i]["size"] != new
                        lines[i]["size"] = new
                        lines[i]["_pitch"] = pitch if is_running else near[k]
        for n, row in enumerate(run):
            lines[row[0]]["_starts_paragraph"] = starts[n]
            if n not in given:     # a short line amid the text: verse, a speech
                new = given[min(given, key=lambda m: abs(m - n))]
                for i in row:
                    if SMALLER * new <= lines[i]["size"] <= LARGER * new:
                        changed += lines[i]["size"] != new
                        lines[i]["size"] = new
    return changed
