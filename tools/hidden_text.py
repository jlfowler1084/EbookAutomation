"""Whether the text of a PDF is drawn invisibly, as the OCR layer of a scan is (EB-420, EB-479).

A scanner's OCR text is put behind the page picture so that it can be searched but not seen: PDF text render mode 3,
or opacity 0. That is a fact about how the text is drawn, so text extraction cannot tell; PyMuPDF's text trace can.
"""
from __future__ import annotations

from typing import Any

SAMPLE_PAGES = 25


def is_hidden_span(span: dict[str, Any]) -> bool:
    """Whether a span of ``Page.get_texttrace()`` is drawn so that nobody sees it."""
    return span.get("type") == 3 or span.get("opacity", 1) == 0


def pick_pages(count: int, sample: int) -> list[int]:
    """Up to ``sample`` page indexes, evenly spaced from the first page to the last."""
    if count <= sample:
        return list(range(count))
    return sorted({round(i * (count - 1) / (sample - 1)) for i in range(sample)})


def hidden_share(doc: Any, sample_pages: int = SAMPLE_PAGES) -> dict[str, Any]:
    """S0 of an open PyMuPDF document: of the characters on the sampled pages, the share drawn invisible.

    A book with no characters gives ``None``, not 0. A page PyMuPDF cannot trace is counted unreadable and adds
    nothing. ``pages_with_text`` shows when a few pages decide it: a no-text scan whose downloader added a cover page
    of visible text gives 0.0 from that page alone (A5: 1 of 25).
    """
    hidden = chars = unreadable = with_text = 0
    picks = pick_pages(doc.page_count, sample_pages)
    for index in picks:
        try:
            spans = doc[index].get_texttrace()
        except Exception:  # noqa: BLE001 - counted, never read as visible
            unreadable += 1
            continue
        page_chars = 0
        for span in spans:
            count = len(span.get("chars", ()))
            page_chars += count
            chars += count
            if is_hidden_span(span):
                hidden += count
        with_text += bool(page_chars)
    return {"s0": round(hidden / chars, 4) if chars else None, "chars": chars, "hidden": hidden,
            "pages_sampled": len(picks), "pages_with_text": with_text, "pages_unreadable": unreadable}
