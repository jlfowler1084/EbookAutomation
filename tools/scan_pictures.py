"""Pictures cut from the page scans of a book read by OCR (EB-414).

A scanned book's PDF holds one image per page, the scan. The OCR model gives its text; its pictures
are still inside the scans. They are found here from the ink itself and never by asking a model: on a
real scan the model's own picture boxes pointed at the wrong place on most pages.

Every size is counted in the page's own letter height, so the rules hold at any resolution:

- a letter is a small mark set in a line; an engraving, a woodcut or a symbol is a large mark;
- a line drawing of separate fine strokes is held together by its long strokes, which are thin
  (a word whose letters touch in the scan is long but a whole letter high, and stays out);
- pictures on a page with hardly any text are one plate;
- two pictures whose corners meet are two pictures when one box round both would take in the text
  beside them; text a picture encloses (an inscription in its frame) stays in it;
- a scan of two book pages side by side is searched one page at a time: the dark fold between them is
  then the dark edge of each (EB-470), a picture that crosses the fold is one picture, and a strip of
  the scanner's bed beside the book, however wide, is no part of the page (EB-490);
- left out: drop capitals, rules, braces, the dark edge of the scan (a band along its border; a
  plate cut tight reaches the border too but lies mostly inside), the ruled frame round a page of
  text (an older page reprinted inside a rule: the pictures inside it are found on their own; on a
  page of few letters the frame is a plate's and stays), a page that is mostly dark (the
  binding: a board or endpaper), a mark wholly outside the text
  (a thumb or a shadow in the margin), the first page (the conversion makes the Kindle cover of
  it), and before the text begins, any mark smaller than a plate (a library's stamp).

numpy and scipy are optional: without them no picture is cut and the conversion goes on.
"""

from __future__ import annotations

import os
from typing import Callable, Iterable

Box = tuple[int, int, int, int]                         # x0, y0, x1, y1 in pixels; x1 and y1 excluded

DETECT_DPI = 100                                        # pages are searched at this resolution
MAX_CUT_DPI = 300                                       # pictures are cut at the scan's own, at most this
SCAN_SHARE = 0.6                                        # an image this large is the scan of its page
STAMP_SHARE = 0.03                                      # a smaller image beside it is the scanner's stamp
FRONT_PLATE_SHARE = 0.25                                # before the text, only a plate is a picture
LARGE = 3.5                                             # a mark this many letters high and wide is large
LETTERS_OF_A_TEXT_PAGE = 300                            # a page with fewer letters has no text area
EDGE_BAND = 0.08                                        # the scan's dark edge lies this close to its border
TAKEN_IN = 40                                           # open letters a picture's box may hold: labels
FRAME_RULE = 0.5                                        # a frame's rule is at most this many letters thick
PAGE_FRAME_HOLDS = 0.5                                  # a frame round this share of a page's letters is the page's
DARK_COLUMN = 0.7                                       # a fold or a strip of the scanner's bed is ink on this share of rows
PAGE_SIZED = 0.5                                        # a picture this share of its page covers most of it


def _threshold(gray) -> int:
    """Otsu's split between paper and ink: the lightest grey that is ink. Never lighter than 200.

    Ink is darker than the paper, and most of a page is paper, so the split is only looked for
    below the page's median grey. Otherwise, on a nearly empty page of yellowed paper, the biggest
    contrast is between that paper and the white of the page beyond the scan, and the whole scan
    would be taken for ink.
    """
    import numpy as np

    paper = int(np.median(gray))
    if paper == 0:
        return -1
    counts = np.bincount(gray.ravel(), minlength=256).astype(float)
    share = counts / counts.sum()
    below = np.cumsum(share)
    mean_below = np.cumsum(share * np.arange(256))
    between = (mean_below[-1] * below - mean_below) ** 2 / (below * (1 - below) + 1e-12)
    return min(int(np.argmax(between[:paper])), 200)


def _letter_height(heights, page_height: int) -> float:
    """The median height of the small marks; a page of few letters assumes a normal size of type."""
    import numpy as np

    small = heights[(heights >= 3) & (heights <= page_height / 25)]
    return float(np.median(small)) if len(small) >= 10 else page_height / 110


def _merge_overlapping(boxes: list[Box]) -> list[Box]:
    merged = list(boxes)
    joined = True
    while joined:
        joined = False
        for i, a in enumerate(merged):
            for j in range(i + 1, len(merged)):
                b = merged[j]
                if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                    merged[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                    del merged[j]
                    joined = True
                    break
            if joined:
                break
    return merged


def _reading_order(boxes: list[Box]) -> list[Box]:
    """Top to bottom; pictures side by side, left to right."""
    rows: list[list[Box]] = []
    for box in sorted(boxes, key=lambda b: b[1]):
        for row in rows:
            top, bottom = min(b[1] for b in row), max(b[3] for b in row)
            if min(bottom, box[3]) - max(top, box[1]) > 0.5 * min(box[3] - box[1], bottom - top):
                row.append(box)
                break
        else:
            rows.append([box])
    return [box for row in rows for box in sorted(row)]


def _area(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])


def _dark_columns(gray):
    """The share of each column's rows that is ink."""
    return (gray <= _threshold(gray)).mean(axis=0)


def _between_the_dark_sides(gray) -> tuple[int, int]:
    """The columns of a wide scan without the strip of the scanner's bed that shows beside the book (EB-490)."""
    paper = (_dark_columns(gray) < DARK_COLUMN).nonzero()[0]   # never empty: ink is darker than the median
    return int(paper[0]), int(paper[-1]) + 1


def _fold(gray) -> tuple[int, int] | None:
    """The dark fold where the two pages of a double page meet, as its first column and the one after it.

    The fold runs from top to bottom near the middle of a wide scan. On the 223 pages of a real book
    whose fold had been cut as a picture, its darkest column was ink on 81% of the rows or more; on the
    wide plates and tables of two others, on 51% or less.
    """
    dark = _dark_columns(gray)
    start, stop = int(0.4 * len(dark)), int(0.6 * len(dark))
    first = last = start + int(dark[start:stop].argmax())
    if dark[first] < DARK_COLUMN:
        return None
    while first > start and dark[first - 1] >= 0.5:     # its shadow, to where most rows are paper
        first -= 1
    while last < stop and dark[last + 1] >= 0.5:
        last += 1
    return first, last + 1


def find_pictures(gray) -> list[Box]:
    """The pictures on a page scan (a 2-D array of grey values), in reading order."""
    page_height, page_width = gray.shape
    if page_width <= page_height:
        return _pictures_of_a_page(gray)
    begin, end = _between_the_dark_sides(gray)          # wider than high: perhaps two pages of the book
    fold = _fold(gray[:, begin:end])
    if fold is None:
        return _moved(_pictures_of_a_page(gray[:, begin:end]), begin)
    first, after = begin + fold[0], begin + fold[1]
    left = _moved(_pictures_of_a_page(gray[:, begin:first]), begin)
    right = _moved(_pictures_of_a_page(gray[:, after:end]), after)
    reach = page_height / 110                           # a letter: how near the fold a picture across it comes
    for i, a in enumerate(left):
        for b in right:
            beside = min(a[3], b[3]) - max(a[1], b[1]) > 0.5 * max(a[3] - a[1], b[3] - b[1])
            if beside and first - a[2] <= reach and b[0] - after <= reach:
                left[i] = (a[0], min(a[1], b[1]), b[2], max(a[3], b[3]))
                right.remove(b)
                break
    return left + right


def _moved(boxes: list[Box], by: int) -> list[Box]:
    return [(x0 + by, y0, x1 + by, y1) for x0, y0, x1, y1 in boxes]


def _pictures_of_a_page(gray) -> list[Box]:
    """The pictures on the scan of one page, in reading order."""
    import numpy as np
    from scipy import ndimage

    page_height, page_width = gray.shape
    if np.median(gray) < 128:                           # the binding: a board or endpaper, no page
        return []
    ink = gray <= _threshold(gray)
    labels, count = ndimage.label(ink, structure=np.ones((3, 3), bool))
    if not count:
        return []
    slices = ndimage.find_objects(labels)
    top = np.array([s[0].start for s in slices])
    bottom = np.array([s[0].stop for s in slices])
    left = np.array([s[1].start for s in slices])
    right = np.array([s[1].stop for s in slices])
    heights, widths = bottom - top, right - left
    # The dark edge of the scan lies along its border. A plate cut tight reaches the border too, but
    # most of its ink lies well inside the page.
    at_border = (top <= 2) | (left <= 2) | (bottom >= page_height - 2) | (right >= page_width - 2)
    inside = ~at_border
    if at_border.any():
        rows, cols = np.arange(page_height)[:, None], np.arange(page_width)[None, :]
        from_border = np.minimum(np.minimum(rows, page_height - 1 - rows), np.minimum(cols, page_width - 1 - cols))
        touching = np.flatnonzero(at_border) + 1
        in_band = ndimage.mean(from_border < EDGE_BAND * min(page_height, page_width), labels=labels, index=touching)
        inside[touching[np.asarray(in_band) < 0.9] - 1] = True
    letter = _letter_height(heights[inside], page_height)
    pixels = np.bincount(labels.ravel())[1:]
    middle_x, middle_y = (left + right) // 2, (top + bottom) // 2
    small = inside & (heights >= 3) & (heights <= 2 * letter) & (widths <= 3 * letter)
    if small.sum() >= LETTERS_OF_A_TEXT_PAGE:
        # A ruled frame round the page's text (an older page reprinted inside a rule) is no picture:
        # a thin outline that holds most of the page's letters. It is left out as the dark edge is,
        # and the pictures inside it are found on their own (EB-424). A page of few letters keeps
        # its frame: there it frames a plate.
        letters_at = np.flatnonzero(small)
        for m in np.flatnonzero(inside & (heights >= LARGE * letter) & (widths >= LARGE * letter)) + 1:
            i = m - 1
            if pixels[i] > FRAME_RULE * letter * 2 * (heights[i] + widths[i]):
                continue                                # ink across its box, not a rule round it
            held = ndimage.binary_fill_holes(labels[top[i]:bottom[i], left[i]:right[i]] == m)
            xs, ys = middle_x[letters_at], middle_y[letters_at]
            within = (xs >= left[i]) & (xs < right[i]) & (ys >= top[i]) & (ys < bottom[i])
            holds = held[ys[within] - top[i], xs[within] - left[i]].sum()
            if holds >= PAGE_FRAME_HOLDS * len(letters_at):
                inside[i] = False

    large = inside & (heights >= LARGE * letter) & (widths >= LARGE * letter)
    # A stroke is long and fine: thin, or a slanting line that leaves its box nearly empty. A word
    # whose letters touch in the scan is long too, but a whole letter high and full.
    fine = (np.minimum(heights, widths) <= letter / 2) | (pixels <= 0.15 * heights * widths)
    stroke = inside & ~large & fine & (np.maximum(heights, widths) >= LARGE * letter)
    if not large.any():
        return []
    members = np.flatnonzero(large | stroke) + 1        # labels of the marks a picture is made of
    # Marks less than two letters apart are one picture; a picture needs at least one large mark.
    near = ndimage.binary_dilation(np.isin(labels, members), structure=np.ones((3, 3), bool),
                                   iterations=max(1, round(letter)))
    groups, _ = ndimage.label(near)
    group_of = ndimage.maximum(groups, labels=labels, index=members).astype(int)
    parts: dict[int, list[int]] = {}
    for label, group in zip(members, group_of):
        parts.setdefault(int(group), []).append(int(label))

    def box_of(marks: list[int]) -> Box:
        return (int(min(left[m - 1] for m in marks)), int(min(top[m - 1] for m in marks)),
                int(max(right[m - 1] for m in marks)), int(max(bottom[m - 1] for m in marks)))

    letters = np.flatnonzero(inside & ~large & ~stroke) + 1
    found = []
    for marks in parts.values():
        anchors = [m for m in marks if large[m - 1]]
        if not anchors:
            continue
        box = box_of(marks)
        # Text the picture encloses (an inscription in its frame) belongs to it; open text that only
        # its box takes in (the column beside two pictures whose corners meet) does not.
        # Only letters outside the large marks' own boxes count, and only as many as a page of type
        # would set there: a picture's sky of small separate strokes is no text.
        enclosed = ndimage.binary_fill_holes(np.isin(labels[box[1]:box[3], box[0]:box[2]], marks))
        free = np.ones_like(enclosed)
        for m in anchors:
            free[top[m - 1] - box[1]:bottom[m - 1] - box[1], left[m - 1] - box[0]:right[m - 1] - box[0]] = False
        free &= ~enclosed
        held = [m for m in letters if box[0] <= middle_x[m - 1] < box[2] and box[1] <= middle_y[m - 1] < box[3]]
        open_letters = sum(bool(free[middle_y[m - 1] - box[1], middle_x[m - 1] - box[0]]) for m in held)
        type_would_set = free.sum() / (1.6 * letter ** 2)
        if open_letters > TAKEN_IN and open_letters >= 0.25 * type_would_set and len(anchors) > 1:
            found += [box_of([m]) for m in anchors]
        else:
            found.append(box)
    found = _merge_overlapping(found)

    # A drop capital is a few lines high; the smallest symbol is eight letters at its longest side.
    found = [b for b in found if max(b[2] - b[0], b[3] - b[1]) >= 8 * letter
             and min(b[2] - b[0], b[3] - b[1]) >= 4 * letter]

    if small.sum() >= LETTERS_OF_A_TEXT_PAGE:
        text_left, text_right = np.percentile(left[small], 1), np.percentile(right[small], 99)
        found = [b for b in found if b[2] > text_left and b[0] < text_right]
    elif len(found) > 1:                                # pictures and hardly any text: a plate
        found = [(min(b[0] for b in found), min(b[1] for b in found),
                  max(b[2] for b in found), max(b[3] for b in found))]
    return _reading_order(found)


# ── Cutting them out of the PDF ───────────────────────────────────────────────


def _scan_of(page) -> dict | None:
    """The image that is the scan of this page, if the page is a scan."""
    area = page.rect.width * page.rect.height
    images = [info for info in page.get_image_info() if info.get("width", 0) > 1]
    if not images:
        return None
    scan = max(images, key=lambda info: (info["bbox"][2] - info["bbox"][0]) * (info["bbox"][3] - info["bbox"][1]))
    x0, y0, x1, y1 = scan["bbox"]
    return scan if (x1 - x0) * (y1 - y0) >= SCAN_SHARE * area else None


def _render(page, dpi: int):
    """The page in grey, the scanner's stamp and other small images laid over it blanked out."""
    import numpy as np
    import pymupdf

    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width).copy()
    area = page.rect.width * page.rect.height
    scale = dpi / 72
    for info in page.get_image_info():
        x0, y0, x1, y1 = info["bbox"]
        if info.get("width", 0) > 1 and 0 < (x1 - x0) * (y1 - y0) < STAMP_SHARE * area:
            gray[max(0, int(y0 * scale)):int(y1 * scale) + 1, max(0, int(x0 * scale)):int(x1 * scale) + 1] = 255
    return gray


def whole_page_pictures(found: dict[int, list[dict]], pages: int) -> list[int]:
    """The pages whose cut picture covers most of the page, when that is so on most of the book's pages.

    A book of text with a plate here and there names none. When most pages give a page-sized picture,
    something on every page was taken for one (EB-424: the ruled frame round a reprinted page), and the
    pages are worth a look.
    """
    sized = sorted(page for page, pictures in found.items()
                   if any(p.get("page_share", 0) >= PAGE_SIZED for p in pictures))
    return sized if pages and len(sized) > pages / 2 else []


def cut_scan_pictures(pdf_path: str, output_dir: str, log: Callable[[str], None], *,
                      first_text_page: int | None = None, skip_pages: Iterable[int] = ()) -> dict[int, list[dict]]:
    """Cut the pictures out of the page scans into ``output_dir/images``.

    Returns ``{page: [{"path": "images/...", "width": w, "height": h, "page_share": s}, ...]}``, the
    shape of ``extract_pdf_images`` plus the share of its page each picture covers. Pages in
    ``skip_pages`` have pictures of their own and are left alone; before ``first_text_page`` only a
    plate counts as a picture.
    """
    try:
        import numpy  # noqa: F401
        import scipy.ndimage  # noqa: F401
    except ImportError:
        log("  Pictures of the scan: numpy or scipy not installed, none cut")
        return {}
    import pymupdf

    skip = set(skip_pages)
    images_dir = os.path.join(output_dir, "images")
    found: dict[int, list[dict]] = {}
    doc = pymupdf.open(pdf_path)
    pages = len(doc)
    try:
        for index, page in enumerate(doc):
            number = index + 1
            # The first page is the book's cover; the conversion already makes the Kindle cover of it.
            scan = None if number == 1 or number in skip else _scan_of(page)
            if scan is None:
                continue
            gray = _render(page, DETECT_DPI)
            boxes = find_pictures(gray)
            if first_text_page and number < first_text_page:
                boxes = [b for b in boxes if _area(b) >= FRONT_PLATE_SHARE * gray.size]
            if not boxes:
                continue
            x0, _, x1, _ = scan["bbox"]
            dpi = int(max(DETECT_DPI, min(MAX_CUT_DPI, scan["width"] / ((x1 - x0) / 72))))
            colour = pymupdf.csRGB if scan.get("colorspace", 1) >= 3 else pymupdf.csGRAY
            to_points = 72 / DETECT_DPI
            os.makedirs(images_dir, exist_ok=True)
            pictures = []
            for n, (bx0, by0, bx1, by1) in enumerate(boxes, 1):
                clip = pymupdf.Rect(bx0 * to_points - 2, by0 * to_points - 2,
                                    bx1 * to_points + 2, by1 * to_points + 2) & page.rect
                pix = page.get_pixmap(dpi=dpi, clip=clip, colorspace=colour)
                name = f"scan_{number:03d}_{n:02d}.jpg"
                pix.save(os.path.join(images_dir, name), jpg_quality=85)
                pictures.append({"path": f"images/{name}", "width": pix.width, "height": pix.height,
                                 "page_share": round(_area((bx0, by0, bx1, by1)) / gray.size, 3)})
            found[number] = pictures
    finally:
        doc.close()
    total = sum(map(len, found.values()))
    log(f"  Pictures cut from the page scans: {total} picture{'' if total == 1 else 's'}"
        f" on {len(found)} page{'' if len(found) == 1 else 's'}")
    whole = whole_page_pictures(found, pages)
    if whole:
        log(f"  WARNING: the pictures cut from {len(whole)} of {pages} pages cover most of their page"
            f" (pages {', '.join(map(str, whole))}): look at them; a frame round the text may have been cut as a picture")
    return found
