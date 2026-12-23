"""Pages of a scan that carry no print, although the OCR model gave a text for them (EB-465).

Paper lets the print of its other side through. On a blank page the model reads that print, or makes
up a text from it: a page of invented notes, a chapter title a second time. The picture settles it.
Show-through is a little darker than the paper, print is much darker, and a page cannot hold more
letters than it has marks. So a page is taken for blank only when all of this is true:

- hardly any mark on it is as dark as print, and none of these is larger than a letter;
- its faint marks are few, and at most one for every ten letters of the text;
- nothing on it is lighter than the paper (light lettering on a dark cover).

Every doubt leaves the text as the model gave it: a page that says only "Notes" has as many marks as
letters, pencil notes have many faint marks, and strong show-through is not told from print.

Pages are judged at one height in pixels, whatever paper size the PDF declares. numpy and scipy are
optional for the caller: importing this module does not need them.
"""

from __future__ import annotations

import io
import re
from collections.abc import Mapping

PAGE_HEIGHT = 1100                                      # pixels; a page of 11 inches at 100 dpi
DARK = 0.65                                             # print is darker than this share of the paper's grey
FAINT = 0.85                                            # pencil, pale print, strong show-through
LIGHT = 1.15                                            # lettering lighter than its ground
LETTER_MIN, LETTER_HIGH, LETTER_WIDE = 4, 40, 60        # a letter's size in pixels; a larger mark holds many
EDGE_STRIP = 0.1                                        # the scan's dark edge is at most this share of the page
MAX_DARK = 3                                            # specks: 13 blank pages had none, the shortest text 7
MAX_FAINT = 50                                          # 13 blank pages had 0 to 25, two of pencil notes 115 or more
LETTERS_PER_MARK = 10                                   # blank pages: 15 or more; print and pencil notes: 7 or fewer


def letters_in(text: str) -> int:
    """Letters and figures of a transcription, without tags, note marks and notes on pictures."""
    return sum(ch.isalnum() for ch in re.sub(r"<[^>]*>|\[[^\]]*\]", "", text))


def _marks(mask) -> tuple[int, int]:
    """Marks of a letter's size and larger ones, without the scan's dark edge.

    What touches the border is the edge of the scan, and so are the crumbs inside the strip it covers.
    """
    import numpy as np
    from scipy import ndimage

    height, width = mask.shape
    labels, _ = ndimage.label(mask, structure=np.ones((3, 3), bool))
    edge, inner = [], []
    for rows, cols in ndimage.find_objects(labels):
        box = (rows.start, cols.start, rows.stop, cols.stop)
        at_border = box[0] <= 2 or box[1] <= 2 or box[2] >= height - 2 or box[3] >= width - 2
        (edge if at_border else inner).append(box)
    strips = [(top, left, bottom, right) for top, left, bottom, right in edge
              if bottom - top <= EDGE_STRIP * height or right - left <= EDGE_STRIP * width]
    small = large = 0
    for top, left, bottom, right in inner:
        if any(t <= top and l <= left and b >= bottom and r >= right for t, l, b, r in strips):
            continue
        high, wide = bottom - top, right - left
        if high > LETTER_HIGH or wide > LETTER_WIDE:
            large += 1
        elif high >= LETTER_MIN and wide >= 2:
            small += 1
    return small, large


def is_without_print(gray, letters: int) -> bool:
    """Whether a page's picture (grey values, ``PAGE_HEIGHT`` high) cannot hold a text of ``letters``."""
    import numpy as np

    paper = float(np.median(gray))
    dark = gray < paper * DARK
    height, width = gray.shape
    middle = dark[height // 8:-height // 8, width // 8:-width // 8]
    if middle.mean() > 0.01:                            # a page of text: no need to count its marks
        return False
    dark_marks, dark_shapes = _marks(dark)
    if dark_shapes or dark_marks > MAX_DARK:
        return False
    light_marks, light_shapes = _marks(gray > paper * LIGHT)
    if light_shapes:
        return False
    faint_marks = sum(_marks(gray < paper * FAINT)) + light_marks
    return faint_marks <= MAX_FAINT and faint_marks * LETTERS_PER_MARK <= letters


def gray_of_png(png: bytes):
    """A rendered page as grey values, ``PAGE_HEIGHT`` high."""
    import numpy as np
    from PIL import Image

    with Image.open(io.BytesIO(png)) as image:
        width = max(1, round(image.width * PAGE_HEIGHT / image.height))
        return np.asarray(image.convert("L").resize((width, PAGE_HEIGHT), Image.Resampling.BOX))


def pages_without_print(pdf_path: str, pages: Mapping[int, str]) -> list[int]:
    """The pages (number and transcribed text) whose picture shows no print that the text could come from."""
    import numpy as np
    import pymupdf

    found = []
    with pymupdf.open(pdf_path) as doc:
        for number, text in sorted(pages.items()):
            letters = letters_in(text)
            if not letters:
                continue
            page = doc[number - 1]
            pix = page.get_pixmap(dpi=max(1, round(PAGE_HEIGHT * 72 / page.rect.height)), colorspace=pymupdf.csGRAY)
            gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.stride)[:, :pix.width]
            if is_without_print(gray, letters):
                found.append(number)
    return found
