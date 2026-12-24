"""The one rule for a picture that may become a book's cover (EB-496, stage 2; R23).

Every source of a cover goes through :func:`check`: a published cover from a book site, a picture Joe
gives by name, the front cut out of a jacket, and later a generated one. It answers with this
project's own JPEG or with one fixed code, and it never raises.

* Only JPEG and PNG are opened, and only a file of one frame.
* The pixel count is read from the header and capped before anything is decoded; the bytes are capped
  too. The picture is then decoded in full, so a file cut off in the middle is refused.
* What is written out is upright by the file's own orientation mark, 8-bit RGB, laid on white where
  it was transparent, at most ``MAX_LONG_SIDE`` px on its long side and never enlarged. It is built
  from the pixels alone, so no EXIF block, colour profile, comment or thumbnail of the source file is
  carried over.
* Refused as a cover: a picture wider than high, a near-uniform one, and one under ``MIN_LONG_SIDE``.

Known limit: the colours of a picture with a colour profile other than sRGB are read as sRGB.

Nothing here prints or logs. The codes say what was wrong, never what the picture shows.
"""
from __future__ import annotations

import hashlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps, ImageStat

MAX_PIXELS = 40_000_000
"""Stage 1's cap (``book_own_cover.MAX_COVER_PIXELS``). Read from the header, before decoding."""

MAX_BYTES = 64 * 1024 * 1024
"""No file larger than this is opened at all."""

MIN_LONG_SIDE = 500
"""The floor: the smaller of the two test covers (333 x 500 and 700 px high) that Joe looked at on
his Kindle on 2026-12-24 and found fine. Nothing smaller was tried. It was 1,000 px before, which is
KDP's minimum for a book on sale and no measure of how a cover looks in a Kindle library."""

MAX_LONG_SIDE = 2_560
JPEG_QUALITY = 90

BLANK_SPREAD = 4.0
"""A picture whose grey levels have a standard deviation under this (of 255) is near-uniform."""

SAME_MEAN_DIFFERENCE = 8.0
"""Two pictures of one size whose pixels differ by less than this on average (of 255) are the same
picture saved twice. Two different covers differ by several times as much."""

OK = "ok"
NOT_A_PICTURE = "not_a_picture"
SEVERAL_FRAMES = "several_frames"
TOO_LARGE = "too_large"
TOO_SMALL = "too_small"
LANDSCAPE = "landscape"
BLANK = "blank"
BROKEN = "broken"
BAD_CUT = "bad_cut"

_FORMATS = ("JPEG", "PNG")
_PROOF_SIDE = 1_600


@dataclass(frozen=True)
class Checked:
    """What :func:`check` says of one picture.

    ``source_size`` is the upright size of the picture as it came, whenever it could be decoded; a
    refusal as ``too_small`` carries it, so the size can be reported. ``jpeg``, ``sha256`` and
    ``size`` are set only when ``code`` is ``ok``.
    """

    code: str
    source_size: tuple[int, int] | None = None
    jpeg: bytes | None = None
    sha256: str | None = None
    size: tuple[int, int] | None = None

    @property
    def ok(self) -> bool:
        return self.code == OK


def check(data: bytes) -> Checked:
    """The picture as a cover of this project's own, or the one reason it cannot be one."""
    image, code = _decode(data)
    if image is None:
        return Checked(code)
    return _judge(image)


def cut(data: bytes, left: float, top: float, right: float, bottom: float) -> Checked:
    """The part of a picture between four fractions of its width and height, judged like any cover.

    The whole picture need not be a cover itself: a jacket is wider than high, and its front is the
    part to the right of the spine.
    """
    try:
        box = [float(left), float(top), float(right), float(bottom)]
    except (TypeError, ValueError):
        return Checked(BAD_CUT)
    if not all(0.0 <= value <= 1.0 for value in box) or box[0] >= box[2] or box[1] >= box[3]:
        return Checked(BAD_CUT)
    image, code = _decode(data)
    if image is None:
        return Checked(code)
    width, height = image.size
    edges = (round(box[0] * width), round(box[1] * height), round(box[2] * width), round(box[3] * height))
    if edges[0] >= edges[2] or edges[1] >= edges[3]:
        return Checked(BAD_CUT)
    return _judge(image.crop(edges))


def same_picture(first: bytes, second: bytes) -> bool:
    """Whether two files hold the same picture: equal bytes, or one size and nearly equal pixels."""
    if first and first == second:
        return True
    one, _ = _decode(first)
    other, _ = _decode(second)
    if one is None or other is None or one.size != other.size:
        return False
    means = ImageStat.Stat(ImageChops.difference(one, other)).mean
    return sum(means) / len(means) < SAME_MEAN_DIFFERENCE


def plain(data: bytes) -> bytes | None:
    """Any picture that can be decoded, as a JPEG of this project's own, whatever its shape or size.

    For looking at a picture that :func:`check` refused: a file from elsewhere is never opened by a
    viewer as it came.
    """
    image, _ = _decode(data)
    if image is None:
        return None
    try:
        image.thumbnail((MAX_LONG_SIDE, MAX_LONG_SIDE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=JPEG_QUALITY)
    except Exception:  # noqa: BLE001 - a picture that cannot be written is not shown
        return None
    return out.getvalue()


def ruled(data: bytes) -> bytes | None:
    """The picture under a numbered grid of tenths, as a JPEG, for choosing a cut; None if unreadable.

    The lines stand at each tenth of the width and of the height, numbered 1 to 9 along the top and
    down the left side: "from 5.4 to 10 across" is ``left=0.54, right=1``.
    """
    image, _ = _decode(data)
    if image is None:
        return None
    try:
        proof = image.copy()
        proof.thumbnail((_PROOF_SIDE, _PROOF_SIDE), Image.Resampling.LANCZOS)
        width, height = proof.size
        draw = ImageDraw.Draw(proof)
        font = ImageFont.load_default(size=max(14, min(width, height) // 28))
        for tenth in range(1, 10):
            x, y = round(width * tenth / 10), round(height * tenth / 10)
            for line in ((x, 0, x, height), (0, y, width, y)):
                draw.line(line, fill="black", width=3)
                draw.line(line, fill="white", width=1)
            for spot in ((x + 4, 2), (4, y + 2)):
                draw.text(spot, str(tenth), font=font, fill="white", stroke_width=2, stroke_fill="black")
        out = io.BytesIO()
        proof.save(out, "JPEG", quality=85)
    except Exception:  # noqa: BLE001 - a proof that cannot be drawn is no proof, never an error
        return None
    return out.getvalue()


def _decode(data: bytes) -> tuple[Image.Image | None, str]:
    """The picture decoded in full, upright, as RGB on white; or None and the reason."""
    if not isinstance(data, (bytes, bytearray)) or not data:
        return None, NOT_A_PICTURE
    if len(data) > MAX_BYTES:
        return None, TOO_LARGE
    try:
        with warnings.catch_warnings():     # Pillow's warnings would go to stderr
            warnings.simplefilter("ignore")
            try:
                image = Image.open(io.BytesIO(data), formats=_FORMATS)
            except Image.DecompressionBombError:
                return None, TOO_LARGE
            except Exception:  # noqa: BLE001 - anything Pillow cannot open as JPEG or PNG
                return None, NOT_A_PICTURE
            with image:
                if image.width * image.height > MAX_PIXELS:
                    return None, TOO_LARGE
                if getattr(image, "n_frames", 1) > 1:
                    return None, SEVERAL_FRAMES
                image.load()
                upright = ImageOps.exif_transpose(image)
                if upright.mode == "I" or upright.mode.startswith("I;16"):
                    # 16 bits of grey: brought down to 8 first. Converted as they are, all but the
                    # darkest 255 of 65,535 levels come out white.
                    upright = upright.point(lambda level: level * (1 / 256)).convert("L")
                if "A" in upright.getbands() or "transparency" in upright.info:
                    clear = upright.convert("RGBA")
                    flat = Image.new("RGB", clear.size, "white")
                    flat.paste(clear, mask=clear.getchannel("A"))
                else:
                    flat = upright.convert("RGB")
                # Built from the pixels alone: nothing of the source file travels with it.
                return Image.frombytes("RGB", flat.size, flat.tobytes()), OK
    except Image.DecompressionBombError:
        return None, TOO_LARGE
    except Exception:  # noqa: BLE001 - Pillow raises many kinds; a file that opens and does not decode
        return None, BROKEN


def _judge(image: Image.Image) -> Checked:
    """Whether a decoded picture is fit to be a cover, and if so its JPEG."""
    source = image.size
    width, height = source
    try:
        if width > height:
            return Checked(LANDSCAPE, source)
        if ImageStat.Stat(image.convert("L")).stddev[0] < BLANK_SPREAD:
            return Checked(BLANK, source)
        if max(source) < MIN_LONG_SIDE:
            return Checked(TOO_SMALL, source)
        if max(source) > MAX_LONG_SIDE:
            image = image.copy()
            image.thumbnail((MAX_LONG_SIDE, MAX_LONG_SIDE), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=JPEG_QUALITY)
    except Exception:  # noqa: BLE001 - never raises: a picture that cannot be written is broken
        return Checked(BROKEN, source)
    jpeg = out.getvalue()
    return Checked(OK, source, jpeg, hashlib.sha256(jpeg).hexdigest(), image.size)
