"""EB-496 stage 2, Unit 1: the picture rule (``tools/cover_picture.py``).

Every picture here is drawn by the test: bands and blocks of colour, no real cover.
"""
from __future__ import annotations

import io
import random
import struct
import sys
import zlib
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))

import cover_picture  # noqa: E402
from cover_picture import Checked, check, cut, ruled, same_picture  # noqa: E402

CODES = {"ok", "not_a_picture", "several_frames", "too_large", "too_small", "landscape", "blank", "broken",
         "bad_cut"}
RED, BLUE = (200, 30, 30), (20, 60, 170)


def drawn(size: tuple[int, int] = (1200, 1800), seed: int = 1, mode: str = "RGB") -> Image.Image:
    """An invented cover: a ground colour, bands and blocks, the same for the same seed.

    The bands cross the whole picture, so no part of it larger than a band is one flat colour.
    """
    rng = random.Random(seed)
    image = Image.new("RGB", size, tuple(rng.randrange(40, 200) for _ in range(3)))
    draw = ImageDraw.Draw(image)
    width, height = size
    for top in range(0, height, 150):
        draw.rectangle((0, top, width, top + 60), fill=tuple(rng.randrange(256) for _ in range(3)))
    for _ in range(12):
        left, top = rng.randrange(width), rng.randrange(height)
        box = (left, top, left + rng.randrange(20, width // 2 + 21), top + rng.randrange(20, height // 3 + 21))
        draw.rectangle(box, fill=tuple(rng.randrange(256) for _ in range(3)))
    return image.convert(mode)


def as_bytes(image: Image.Image, kind: str = "JPEG", **options: object) -> bytes:
    out = io.BytesIO()
    if kind == "JPEG":
        options.setdefault("quality", 92)
    image.save(out, kind, **options)
    return out.getvalue()


def opened(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def png_with_header(width: int, height: int) -> bytes:
    """A PNG whose header states a size and whose picture data is far too short for it."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00" * 16))
            + chunk(b"IEND", b""))


# --- what comes back --------------------------------------------------------------------------------

def test_a_jpeg_comes_back_as_a_jpeg_of_the_same_pixels_with_a_digest() -> None:
    source = as_bytes(drawn((1600, 2560)))
    result = check(source)
    assert result.ok and result.code == "ok"
    assert result.size == (1600, 2560) and result.source_size == (1600, 2560)
    picture = opened(result.jpeg)
    assert picture.format == "JPEG" and picture.mode == "RGB" and picture.size == (1600, 2560)
    assert len(result.sha256) == 64 and int(result.sha256, 16) >= 0
    assert same_picture(source, result.jpeg)


def test_a_png_with_transparency_comes_back_on_white() -> None:
    image = drawn((1200, 1800), mode="RGBA")
    clear = Image.new("L", image.size, 255)
    ImageDraw.Draw(clear).rectangle((0, 0, 399, 399), fill=0)       # the top left corner is see-through
    image.putalpha(clear)
    result = check(as_bytes(image, "PNG"))
    assert result.ok
    picture = opened(result.jpeg)
    assert picture.mode == "RGB"
    assert all(value > 245 for value in picture.getpixel((200, 200)))


def test_a_png_of_sixteen_bits_of_grey_keeps_its_picture() -> None:
    grey = drawn((600, 900)).convert("L")
    wide = Image.frombytes("I;16", grey.size, b"".join(bytes((level, level)) for level in grey.tobytes()))
    result = check(as_bytes(wide, "PNG"))
    assert result.ok and result.size == (600, 900)
    back = opened(result.jpeg).convert("L")
    assert same_picture(as_bytes(back, "PNG"), as_bytes(grey, "PNG")), "the same greys, not a white page"
    dark = Image.frombytes("I;16", grey.size, bytes(grey.width * grey.height * 2))      # all black, 16 bits deep
    assert check(as_bytes(dark, "PNG")).code == "blank"


def test_a_palette_png_with_a_transparent_colour_comes_back_on_white() -> None:
    image = Image.new("P", (1200, 1800), 0)
    image.putpalette([0, 0, 0, 200, 30, 30, 20, 60, 170] + [0] * (253 * 3))
    ImageDraw.Draw(image).rectangle((300, 300, 1100, 1700), fill=1)
    ImageDraw.Draw(image).rectangle((500, 500, 900, 1500), fill=2)
    result = check(as_bytes(image, "PNG", transparency=0))
    assert result.ok
    assert all(value > 245 for value in opened(result.jpeg).getpixel((100, 100)))


def test_what_check_gives_passes_check_again_at_the_same_size() -> None:
    first = check(as_bytes(drawn((3000, 4000))))
    again = check(first.jpeg)
    assert first.ok and again.ok and again.size == first.size == (1920, 2560)


def test_nothing_of_the_source_file_is_carried_over() -> None:
    exif = Image.Exif()
    exif[0x013B] = "Invented Artist ZEBRAQUARTZ"
    exif[0x0112] = 1
    source = as_bytes(drawn(), exif=exif, icc_profile=b"invented profile ZEBRAQUARTZ" * 8,
                      comment=b"invented comment ZEBRAQUARTZ")
    assert b"ZEBRAQUARTZ" in source
    result = check(source)
    assert result.ok and b"ZEBRAQUARTZ" not in result.jpeg
    picture = opened(result.jpeg)
    assert not dict(picture.getexif())
    assert "icc_profile" not in picture.info and "comment" not in picture.info


# --- size -------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("size", "code"), [((333, 500), "ok"), ((333, 499), "too_small"),
                                            ((500, 500), "ok"), ((499, 499), "too_small")])
def test_the_floor_is_five_hundred_pixels_on_the_long_side(size: tuple[int, int], code: str) -> None:
    result = check(as_bytes(drawn(size)))
    assert result.code == code and result.source_size == size
    assert (result.jpeg is None) == (code != "ok")


def test_the_floor_is_one_named_number(monkeypatch: pytest.MonkeyPatch) -> None:
    small = as_bytes(drawn((300, 450)))
    assert check(small).code == "too_small"
    monkeypatch.setattr(cover_picture, "MIN_LONG_SIDE", 450)
    assert check(small).ok


def test_a_large_picture_is_made_smaller_and_a_small_one_is_not_enlarged() -> None:
    large = check(as_bytes(drawn((2667, 4000))))
    assert large.ok and max(large.size) == 2560 and large.source_size == (2667, 4000)
    assert opened(large.jpeg).size == large.size
    small = check(as_bytes(drawn((800, 1200))))
    assert small.ok and small.size == (800, 1200)


# --- shape ------------------------------------------------------------------------------------------

def test_a_quarter_turned_jpeg_comes_out_upright_without_the_mark() -> None:
    stored = drawn((1600, 1000), seed=3)                 # stored lying on its side
    ImageDraw.Draw(stored).rectangle((0, 0, 299, 299), fill=RED)
    exif = Image.Exif()
    exif[0x0112] = 6                                     # "turn a quarter clockwise to show it"
    result = check(as_bytes(stored, exif=exif))
    assert result.ok and result.size == (1000, 1600) and result.source_size == (1000, 1600)
    picture = opened(result.jpeg)
    assert 0x0112 not in picture.getexif()
    red, green, blue = picture.getpixel((1000 - 150, 150))    # the stored top left is now the top right
    assert red > 150 and green < 90 and blue < 90
    assert picture.getpixel((150, 150))[1:] != (green, blue) or picture.getpixel((150, 150))[0] < 150


def test_a_square_picture_passes_and_a_wide_one_is_landscape() -> None:
    assert check(as_bytes(drawn((1200, 1200)))).ok
    wide = check(as_bytes(drawn((1800, 1200))))
    assert wide.code == "landscape" and wide.jpeg is None and wide.source_size == (1800, 1200)


def test_a_small_wide_picture_is_landscape_and_a_small_plain_one_is_blank() -> None:
    """Neither would be a cover at any floor, so the floor is asked last."""
    assert check(as_bytes(drawn((600, 400)))).code == "landscape"
    assert check(as_bytes(Image.new("RGB", (400, 600), "white"))).code == "blank"


@pytest.mark.parametrize("colour", ["white", "black", (128, 128, 128)])
def test_a_plain_picture_is_blank(colour: object) -> None:
    assert check(as_bytes(Image.new("RGB", (1200, 1800), colour))).code == "blank"
    assert check(as_bytes(Image.new("RGB", (1200, 1800), colour), "PNG")).code == "blank"


def test_a_white_cover_with_a_little_print_is_not_blank() -> None:
    image = Image.new("RGB", (1200, 1800), "white")
    ImageDraw.Draw(image).rectangle((300, 400, 900, 440), fill="black")      # about 1% of the page
    assert check(as_bytes(image)).ok


# --- what is not a picture --------------------------------------------------------------------------

NOT_PICTURES = {
    "empty": lambda: b"",
    "text": lambda: b"The quick brown fox jumps over the lazy dog.\n" * 40,
    "zeros": lambda: b"\x00" * 4096,
    "jpeg_mark_only": lambda: b"\xff\xd8\xff",
    "gif": lambda: as_bytes(drawn(), "GIF"),
    "webp": lambda: as_bytes(drawn(), "WEBP"),
    "bmp": lambda: as_bytes(drawn(), "BMP"),
    "tiff": lambda: as_bytes(drawn(), "TIFF"),
}


@pytest.mark.parametrize("name", sorted(NOT_PICTURES))
def test_what_is_neither_jpeg_nor_png_is_not_a_picture(name: str) -> None:
    assert check(NOT_PICTURES[name]()) == Checked("not_a_picture")


@pytest.mark.parametrize("kind", ["JPEG", "PNG"])
def test_a_file_cut_off_in_the_middle_is_broken(kind: str) -> None:
    whole = as_bytes(drawn(), kind)
    assert check(whole[: len(whole) // 2]).code == "broken"


def test_an_animated_png_has_several_frames() -> None:
    out = io.BytesIO()
    drawn(seed=1).save(out, "PNG", save_all=True, append_images=[drawn(seed=2)])
    assert check(out.getvalue()).code == "several_frames"


def test_a_header_that_claims_too_many_pixels_is_refused_before_any_decoding() -> None:
    """The same file with a modest size in its header is broken: its picture data is far too short."""
    assert check(png_with_header(1200, 1800)).code == "broken"
    assert check(png_with_header(7000, 7000)).code == "too_large"        # over this module's cap
    assert check(png_with_header(20000, 20000)).code == "too_large"      # over Pillow's own


def test_a_file_over_the_byte_cap_is_not_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    source = as_bytes(drawn())
    monkeypatch.setattr(cover_picture, "MAX_BYTES", len(source) - 1)
    assert check(source) == Checked("too_large")


ODD_INPUTS = {
    "none": lambda: None,
    "string": lambda: "a string",
    "number": lambda: 12,
    "object": lambda: object(),
    "list": lambda: [1, 2],
    "png_mark_only": lambda: b"\x89PNG\r\n\x1a\n",
    "noise": lambda: random.Random(7).randbytes(5000),
    "jpeg_mark_and_zeros": lambda: b"\xff\xd8\xff\xe0" + b"\x00" * 600,
    "png_mark_and_noise": lambda: b"\x89PNG\r\n\x1a\n" + random.Random(8).randbytes(900),
}


@pytest.mark.parametrize("name", sorted(ODD_INPUTS))
def test_no_input_makes_check_raise(name: str) -> None:
    result = check(ODD_INPUTS[name]())  # type: ignore[arg-type]
    assert result.code in CODES - {"ok"} and result.jpeg is None and result.sha256 is None


# --- the cut ----------------------------------------------------------------------------------------

def jacket() -> tuple[bytes, bytes]:
    """Two different covers side by side (back and front), and the right one alone."""
    back, front = drawn((1200, 1800), seed=11), drawn((1200, 1800), seed=12)
    whole = Image.new("RGB", (2400, 1800))
    whole.paste(back, (0, 0))
    whole.paste(front, (1200, 0))
    return as_bytes(whole, "PNG"), as_bytes(front, "PNG")


def test_the_right_half_of_a_jacket_is_the_front_cover() -> None:
    whole, front = jacket()
    assert check(whole).code == "landscape"
    part = cut(whole, 0.5, 0.0, 1.0, 1.0)
    assert part.ok and part.size == (1200, 1800) and part.source_size == (1200, 1800)
    assert same_picture(part.jpeg, front)
    assert not same_picture(cut(whole, 0.0, 0.0, 0.5, 1.0).jpeg, front)


def test_a_cut_is_judged_like_any_cover() -> None:
    whole, _ = jacket()
    assert cut(whole, 0.0, 0.0, 1.0, 0.4).code == "landscape"
    assert cut(whole, 0.5, 0.0, 0.625, 0.25).code == "too_small"         # 300 x 450
    assert cut(b"not a picture", 0.5, 0.0, 1.0, 1.0).code == "not_a_picture"


@pytest.mark.parametrize("box", [(0.5, 0.0, 0.5, 1.0), (0.6, 0.0, 0.4, 1.0), (0.0, 0.9, 1.0, 0.1),
                                 (-0.1, 0.0, 1.0, 1.0), (0.0, 0.0, 1.1, 1.0), (0.0, 0.0, float("nan"), 1.0),
                                 (0.0, 0.0, float("inf"), 1.0), ("a", 0.0, 1.0, 1.0), (None, 0.0, 1.0, 1.0),
                                 (0.5, 0.0, 0.5001, 1.0)])
def test_a_cut_that_is_no_part_of_the_picture_is_refused(box: tuple[object, ...]) -> None:
    whole, _ = jacket()
    assert cut(whole, *box) == Checked("bad_cut")  # type: ignore[arg-type]


# --- the same picture -------------------------------------------------------------------------------

def test_a_picture_saved_again_is_the_same_picture() -> None:
    image = drawn(seed=21)
    first = as_bytes(image, quality=95)
    assert same_picture(first, first)
    assert same_picture(first, as_bytes(image, quality=90))
    assert same_picture(first, as_bytes(image, "PNG"))


def test_two_covers_of_one_size_are_not_the_same_picture() -> None:
    assert not same_picture(as_bytes(drawn(seed=21)), as_bytes(drawn(seed=22)))


def test_one_cover_at_two_sizes_is_not_the_same_picture() -> None:
    image = drawn(seed=21)
    assert not same_picture(as_bytes(image), as_bytes(image.resize((600, 900))))


def test_a_picture_and_its_own_top_left_part_are_not_the_same_picture() -> None:
    """Pillow compares only the part two pictures share, so the sizes are compared first."""
    image = drawn(seed=21)
    part = image.crop((0, 0, 900, 1400))
    assert not same_picture(as_bytes(image, "PNG"), as_bytes(part, "PNG"))
    assert not same_picture(as_bytes(part, "PNG"), as_bytes(image, "PNG"))


@pytest.mark.parametrize(("first", "second"), [(b"", b""), (b"junk", b"junk2"), (None, None)])
def test_what_cannot_be_read_is_never_the_same_picture(first: object, second: object) -> None:
    assert not same_picture(first, second)  # type: ignore[arg-type]
    assert not same_picture(as_bytes(drawn()), second)  # type: ignore[arg-type]


# --- a refused picture, to look at -------------------------------------------------------------------

def test_a_refused_picture_can_still_be_shown_as_a_plain_jpeg() -> None:
    exif = Image.Exif()
    exif[0x013B] = "Invented Artist ZEBRAQUARTZ"
    small_and_wide = as_bytes(drawn((300, 200)), exif=exif)
    assert check(small_and_wide).code == "landscape"
    shown = cover_picture.plain(small_and_wide)
    picture = opened(shown)
    assert picture.format == "JPEG" and picture.size == (300, 200) and b"ZEBRAQUARTZ" not in shown
    assert opened(cover_picture.plain(as_bytes(drawn((3000, 4500))))).size == (1707, 2560)
    assert cover_picture.plain(b"not a picture") is None and cover_picture.plain(b"") is None
    assert cover_picture.plain(png_with_header(7000, 7000)) is None


# --- the ruled proof --------------------------------------------------------------------------------

def test_the_ruled_proof_is_a_jpeg_of_the_whole_picture_with_lines_on_it() -> None:
    whole, _ = jacket()
    proof = ruled(whole)
    picture = opened(proof)
    assert picture.format == "JPEG" and picture.size == (1600, 1200)
    plain = opened(whole).resize((1600, 1200)).convert("RGB")
    x = round(1600 * 3 / 10)                                 # the third line across
    column = [picture.getpixel((x, y)) for y in range(100, 1100, 50)]
    assert all(min(pixel) > 180 for pixel in column), "a white line stands at three tenths"
    assert any(min(plain.getpixel((x, y))) < 180 for y in range(100, 1100, 50))


def test_no_proof_of_what_is_not_a_picture() -> None:
    assert ruled(b"not a picture") is None and ruled(b"") is None
