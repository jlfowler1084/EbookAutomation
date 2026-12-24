"""The pictures of a cover sheet that are drawn from its rows (EB-496): for now, the proof pages.

A proof page holds about twenty covers, each with its row id beneath it, for the session that makes the
first guess. That session is a hosted model, so a page shows row ids and no other text, and the rows of
Joe's own books are on none (his decision).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

PROOF_PER_PAGE = 20
PROOF_COLUMNS = 5
CELL_WIDTH, CELL_HEIGHT = 300, 400     # the box a cover is fitted into
LABEL_HEIGHT = 56
LABEL_SIZE = 40
GAP = 16
# Dark, so that a blank white cover still shows its edges.
PAGE = (64, 64, 64)
TILE = (176, 176, 176)                 # a row without a picture
INK = (255, 255, 255)


def _cell_corner(index: int) -> tuple[int, int]:
    line, column = divmod(index, PROOF_COLUMNS)
    return GAP + column * (CELL_WIDTH + GAP), GAP + line * (CELL_HEIGHT + LABEL_HEIGHT + GAP)


def cell_centre(index: int) -> tuple[int, int]:
    """The middle of the cover box of the ``index``-th cell of a page, from 0."""
    left, top = _cell_corner(index)
    return left + CELL_WIDTH // 2, top + CELL_HEIGHT // 2


def render_proofs(rows: Sequence[Mapping], sheet_dir: Path, per_page: int = PROOF_PER_PAGE) -> list[dict]:
    """Write ``proofs/proof-NN.png`` under ``sheet_dir`` and return which row ids are on which page.

    A row's ``cover`` is its picture, relative to ``sheet_dir``, or None. Own rows are left out first.
    """
    sheet_dir = Path(sheet_dir)
    shown = [row for row in rows if not row["own"]]
    pages: list[dict] = []
    for start in range(0, len(shown), per_page):
        chunk = shown[start:start + per_page]
        name = f"proofs/proof-{len(pages) + 1:02d}.png"
        (sheet_dir / "proofs").mkdir(exist_ok=True)
        _render_page(chunk, sheet_dir).save(sheet_dir / name, "PNG")
        pages.append({"file": name, "ids": [row["id"] for row in chunk]})
    return pages


def _render_page(rows: Sequence[Mapping], sheet_dir: Path) -> Image.Image:
    columns = min(len(rows), PROOF_COLUMNS)
    lines = (len(rows) + PROOF_COLUMNS - 1) // PROOF_COLUMNS
    page = Image.new("RGB", (GAP + columns * (CELL_WIDTH + GAP),
                             GAP + lines * (CELL_HEIGHT + LABEL_HEIGHT + GAP)), PAGE)
    draw = ImageDraw.Draw(page)
    font = ImageFont.load_default(size=LABEL_SIZE)
    for index, row in enumerate(rows):
        left, top = _cell_corner(index)
        if row["cover"]:
            with Image.open(sheet_dir / row["cover"]) as cover:
                fitted = ImageOps.contain(cover.convert("RGB"), (CELL_WIDTH, CELL_HEIGHT),
                                          Image.Resampling.LANCZOS)
            page.paste(fitted, (left + (CELL_WIDTH - fitted.width) // 2, top + (CELL_HEIGHT - fitted.height) // 2))
        else:
            draw.rectangle((left, top, left + CELL_WIDTH - 1, top + CELL_HEIGHT - 1), fill=TILE)
        draw.text((left + CELL_WIDTH // 2, top + CELL_HEIGHT + LABEL_HEIGHT // 2), row["id"],
                  fill=INK, font=font, anchor="mm")
    return page
