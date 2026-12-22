"""EB-144: a picture the page draws flipped, mirrored or turned is saved the way the page shows it.

All pages here are invented. PyMuPDF's placement transform (``page.get_image_info()['transform']``,
``(a, b, c, d, e, f)``) maps the stored image, as fractions (u across the columns, v down the rows), to the
page in top-left, y-down units without the page's /Rotate:  x = a*u + c*v + e,  y = b*u + d*v + f.
An upright placement is ``(w, 0, 0, +h, x0, y0)``; Fate of Empires' cover has ``d = -584``, so it is drawn
flipped. ``test_the_sign_convention`` pins this on an invented page, by looking at what the page renders.
"""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline

pymupdf = pytest.importorskip("pymupdf")
PIL_Image = pytest.importorskip("PIL.Image")

W, H = 200, 120            # stored size of the invented picture
PAGE_W, PAGE_H = 400, 500
# the placement box on the page: 160 x 100 at (100, 150)
BOX = (100.0, 150.0, 160.0, 100.0)


def make_image(fmt: str = "PNG") -> bytes:
    """Noise (so the file is over 3 KB) with a red 50 x 50 block at the stored top-left corner."""
    image = PIL_Image.new("RGB", (W, H))
    pixels = image.load()
    for x in range(W):
        for y in range(H):
            pixels[x, y] = ((x * 37 + y * 11) % 90, (x * y) % 90 + 100, (x * 5 + y * 13) % 90)
    for x in range(50):
        for y in range(50):
            pixels[x, y] = (255, 0, 0)
    buffer = io.BytesIO()
    if fmt == "JPEG":
        image.save(buffer, format="JPEG", quality=95, subsampling=0)
    else:
        image.save(buffer, format="PNG")
    return buffer.getvalue()


def cm_for(transform, page_height=PAGE_H):
    """The PDF ``cm`` operands (y up) that give PyMuPDF's y-down ``transform``."""
    a, b, c, d, e, f = transform
    return (a, -b, -c, d, c + e, page_height - f - d)


def place(page, transforms, data):
    """Draw the picture once per transform (each a y-down matrix), by writing the page's content stream."""
    page.insert_image(pymupdf.Rect(0, 0, 10, 10), stream=data)           # registers the XObject
    document = page.parent
    name = page.get_images(full=True)[0][7]
    ops = "".join("q {:.4f} {:.4f} {:.4f} {:.4f} {:.4f} {:.4f} cm /{} Do Q\n".format(*cm_for(t), name)
                  for t in transforms)
    document.update_stream(page.get_contents()[0], ops.encode("ascii"))


def matrix(kind, box=BOX):
    """A y-down placement matrix of the given kind, filling ``box`` (x, y, w, h)."""
    x, y, w, h = box
    return {
        "identity": (w, 0, 0, h, x, y),
        "flip": (w, 0, 0, -h, x, y + h),
        "mirror": (-w, 0, 0, h, x + w, y),
        "rot180": (-w, 0, 0, -h, x + w, y + h),
        # quarter turns: the stored image is drawn on its side, so its columns run down the page
        "rot90": (0, -h, w, 0, x, y + h),         # counter-clockwise: stored top-left lands bottom-left
        "rot270": (0, h, -w, 0, x + w, y),        # clockwise: stored top-left lands top-right
        "transpose": (0, h, w, 0, x, y),          # stored top-left stays top-left, axes swapped
        "transverse": (0, -h, -w, 0, x + w, y + h),
    }[kind]


def build(tmp_path, transforms, data=None, rotate=0, name="book.pdf"):
    data = data or make_image()
    document = pymupdf.open()
    page = document.new_page(width=PAGE_W, height=PAGE_H)
    place(page, transforms, data)
    if rotate:
        page.set_rotation(rotate)
    path = tmp_path / name
    document.save(path)
    document.close()
    return str(path)


def extract(path, tmp_path):
    lines: list[str] = []
    result = pipeline.extract_pdf_images(path, str(tmp_path / "out"), lines.append)
    return result, lines


def red_corner(image) -> str:
    """Which corner of ``image`` holds the red block: tl, tr, bl or br."""
    image = image.convert("RGB")
    w, h = image.size
    probes = {"tl": (5, 5), "tr": (w - 6, 5), "bl": (5, h - 6), "br": (w - 6, h - 6)}
    red = [name for name, xy in probes.items()
           if (lambda p: p[0] > 200 and p[1] < 60 and p[2] < 60)(image.getpixel(xy))]
    assert len(red) == 1, red
    return red[0]


def page_red_corner(path) -> str:
    """Where the red block shows on the rendered page: a corner of the placement's bounding box."""
    document = pymupdf.open(path)
    page = document[0]
    pixmap = page.get_pixmap(dpi=72)
    box = page.get_image_info()[0]["bbox"]
    xs, ys = [], []
    for y in range(pixmap.height):
        for x in range(pixmap.width):
            r, g, b = pixmap.pixel(x, y)[:3]
            if r > 200 and g < 60 and b < 60:
                xs.append(x)
                ys.append(y)
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    mid_x, mid_y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return ("t" if cy < mid_y else "b") + ("l" if cx < mid_x else "r")


def saved(images, tmp_path, n=0):
    entries = [i for page in images.values() for i in page]
    return PIL_Image.open(tmp_path / "out" / entries[n]["path"]), entries[n]


def test_the_sign_convention(tmp_path):
    """On an upright placement the transform is (w, 0, 0, +h, x, y); a negative d is a vertical flip."""
    path = build(tmp_path, [matrix("identity")])
    info = pymupdf.open(path)[0].get_image_info()[0]
    assert tuple(round(v, 3) for v in info["transform"]) == tuple(float(v) for v in matrix("identity"))
    assert page_red_corner(path) == "tl"
    flipped = build(tmp_path, [matrix("flip")], name="flipped.pdf")
    info = pymupdf.open(flipped)[0].get_image_info()[0]
    assert tuple(round(v, 3) for v in info["transform"]) == tuple(float(v) for v in matrix("flip"))
    assert page_red_corner(flipped) == "bl"


EXPECTED = {"identity": "tl", "flip": "bl", "mirror": "tr", "rot180": "br",
            "rot90": "bl", "rot270": "tr", "transpose": "tl", "transverse": "br"}


@pytest.mark.parametrize("kind", list(EXPECTED))
@pytest.mark.parametrize("fmt", ["PNG", "JPEG"])
def test_every_flip_and_turn_is_saved_as_the_page_shows_it(tmp_path, kind, fmt):
    path = build(tmp_path, [matrix(kind)], data=make_image(fmt))
    assert page_red_corner(path) == EXPECTED[kind]          # the page itself shows it so
    images, _ = extract(path, tmp_path)
    image, entry = saved(images, tmp_path)
    assert red_corner(image) == EXPECTED[kind]
    assert image.format == fmt                               # same format
    turned = kind in ("rot90", "rot270", "transpose", "transverse")
    assert image.size == ((H, W) if turned else (W, H))
    assert (entry["width"], entry["height"]) == image.size


def test_an_identity_placement_keeps_master_bytes(tmp_path):
    data = make_image("JPEG")
    path = build(tmp_path, [matrix("identity")], data=data)
    images, lines = extract(path, tmp_path)
    _, entry = saved(images, tmp_path)
    document = pymupdf.open(path)
    raw = document.extract_image(document[0].get_images(full=True)[0][0])["image"]
    assert (tmp_path / "out" / entry["path"]).read_bytes() == raw
    assert not any("oriented" in line for line in lines)


def test_a_skewed_placement_is_saved_as_before_and_counted(tmp_path):
    x, y, w, h = BOX
    skew = (w, h * 0.5, -h * 0.5, h, x + 40, y)             # a real turn of about 27 degrees
    path = build(tmp_path, [skew])
    images, lines = extract(path, tmp_path)
    image, entry = saved(images, tmp_path)
    assert red_corner(image) == "tl"                        # the stored pixels, as master saves them
    log = " ".join(lines)
    assert re.search(r"\b1 placed at an angle", log), log


def test_a_picture_placed_twice_keeps_its_first_orientation(tmp_path):
    path = build(tmp_path, [matrix("identity"), matrix("flip", (100.0, 300.0, 160.0, 100.0))])
    images, lines = extract(path, tmp_path)
    entries = [i for page in images.values() for i in page]
    assert len(entries) == 1
    image, _ = saved(images, tmp_path)
    assert red_corner(image) == "tl"
    assert re.search(r"\b1 later placement\b", " ".join(lines)), lines


def test_first_placement_decides_when_it_is_the_flipped_one(tmp_path):
    path = build(tmp_path, [matrix("flip"), matrix("identity", (100.0, 300.0, 160.0, 100.0))])
    images, lines = extract(path, tmp_path)
    image, _ = saved(images, tmp_path)
    assert red_corner(image) == "bl"
    assert re.search(r"\b1 later placement\b", " ".join(lines)), lines


def test_the_transform_does_not_include_the_pages_rotate(tmp_path):
    """An upright placement on a /Rotate 90 page: the transform is the content's own, so the picture is
    saved as the content stream draws it (upright to the page's text), not turned with the sheet."""
    path = build(tmp_path, [matrix("identity")], rotate=90)
    info = pymupdf.open(path)[0].get_image_info()[0]
    assert info["transform"][1] == 0 and info["transform"][2] == 0 and info["transform"][0] > 0
    images, lines = extract(path, tmp_path)
    image, _ = saved(images, tmp_path)
    assert red_corner(image) == "tl"
    assert not any("oriented" in line for line in lines)


def test_a_flip_on_a_rotated_page_is_still_a_flip_of_the_content(tmp_path):
    path = build(tmp_path, [matrix("flip")], rotate=90)
    images, _ = extract(path, tmp_path)
    image, _ = saved(images, tmp_path)
    assert red_corner(image) == "bl"


def test_the_log_counts_what_was_oriented(tmp_path):
    path = build(tmp_path, [matrix("flip")])
    _, lines = extract(path, tmp_path)
    assert re.search(r"\b1 oriented", " ".join(lines)), lines
