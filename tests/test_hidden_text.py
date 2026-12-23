"""EB-479: the shared rule for text a PDF draws so that nobody sees it (a scan's own OCR layer)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

fitz = pytest.importorskip("fitz")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import hidden_text  # noqa: E402


def _doc(*pages):
    """One page for each dict of ``insert_text`` options; None for a page without text."""
    doc = fitz.open()
    for options in pages:
        page = doc.new_page()
        if options is not None:
            page.insert_text((72, 72), "a" * 40, **options)
    return fitz.open("pdf", doc.tobytes())


@pytest.mark.parametrize("options, share", [
    ({"render_mode": 3}, 1.0),
    ({"fill_opacity": 0}, 1.0),
    ({}, 0.0),
    ({"fill_opacity": 0.4}, 0.0),
    ({"color": (1, 1, 1)}, 0.0),   # white text is drawn: only the PDF's own ways of hiding it count
])
def test_what_counts_as_hidden(options, share):
    assert hidden_text.hidden_share(_doc(options))["s0"] == share


def test_the_share_is_of_characters_and_a_page_without_text_adds_nothing():
    got = hidden_text.hidden_share(_doc({"render_mode": 3}, {}, None, {"render_mode": 3}, {"render_mode": 3}))
    assert (got["s0"], got["chars"], got["hidden"], got["pages_with_text"]) == (0.75, 160, 120, 4)


def test_a_page_that_cannot_be_traced_is_counted_and_not_read_as_visible():
    class Page:
        def __init__(self, spans):
            self.spans = spans

        def get_texttrace(self):
            if self.spans is None:
                raise RuntimeError("damaged page")
            return self.spans

    class Doc(list):
        page_count = 2

    got = hidden_text.hidden_share(Doc([Page([{"type": 3, "chars": "abcd"}]), Page(None)]))
    assert (got["s0"], got["pages_unreadable"], got["pages_sampled"]) == (1.0, 1, 2)


def test_the_pages_looked_at_are_spread_over_the_whole_book():
    assert hidden_text.pick_pages(3, 25) == [0, 1, 2]
    picks = hidden_text.pick_pages(500, 25)
    assert (len(picks), picks[0], picks[-1]) == (25, 0, 499)
    assert max(b - a for a, b in zip(picks, picks[1:])) <= 21
