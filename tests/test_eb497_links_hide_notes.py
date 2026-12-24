"""EB-497: the PDF's own links round note numbers no longer hide the notes from the note linker.

The line builder writes a PDF's link into the text as ``<a href="...">``; ``format_paragraphs_as_html`` escapes it,
and the clean-up took the escaped markup out only after the notes had been linked. So a note "12." whose number is a
link back to the text read ``<p>&lt;a href="..."&gt;12.&lt;/a&gt; ...`` there, and was no note: two books of the kit
had no note linked at all.

Every book here is invented.
"""

from __future__ import annotations

import copy
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline  # noqa: E402

NOTES = 24
BODY = ("When the lodge met that winter the members spoke of little else, and the minutes record the matter "
        "at length over several evenings, with every objection noted.")


def _para(text: str, page: int, size: float = 12.0) -> dict:
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": False, "is_centered": False, "char_count": len(text)}


def _marker(page: int) -> dict:
    return {"is_page_marker": True, "page_number": page, "text": ""}


def _ref(n: int, linked: bool = True) -> str:
    return f'<sup><a href="#__goto_page_4">{n}</a></sup>' if linked else f"<sup>{n}</sup>"


def _note(n: int, linked: bool = True) -> str:
    number = f'<a href="#__goto_page_2">{n}.</a>' if linked else f"{n}."
    return f"{number} Letter {n} of the lodge, kept in the archive."


def _run_book(tmp_path, monkeypatch, linked: bool = True, **kwargs) -> tuple[str, list[str]]:
    """process_kindle_html on paragraphs as the line builder writes them, the PDF's links in the text."""
    from pypdf import PdfWriter

    pdf = tmp_path / "book.pdf"
    writer = PdfWriter()
    for _ in range(4):
        writer.add_blank_page(width=612, height=792)
    with open(pdf, "wb") as handle:
        writer.write(handle)
    paragraphs = []
    for page in (1, 2, 3):
        paragraphs.append(_marker(page))
        for i in range(8):
            paragraphs.append(_para(BODY + _ref((page - 1) * 8 + i + 1, linked), page))
    paragraphs.append(_para(BODY, 3))           # ends in a full stop: nothing is joined to it over the page turn
    paragraphs.append(_marker(4))
    paragraphs += [_para(_note(n, linked), 4) for n in range(1, NOTES + 1)]
    quality = {"score": 95, "recommendation": "accept", "tier_suggestion": 1,
               "details": {"multi_sample": {"problem_regions": [{"position": 0.5}]}}}
    monkeypatch.setattr(pipeline, "extract_bookmarks", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "resolve_bookmarks_by_coordinates", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "extract_with_pdfminer_html", lambda *a, **k: (copy.deepcopy(paragraphs), 12.0))
    monkeypatch.setattr(pipeline, "score_text_layer_quality", lambda *a, **k: quality)
    monkeypatch.setattr(pipeline, "compute_ocr_debris_density", lambda text: 0.0)
    monkeypatch.setattr(pipeline, "extract_text_ocr", MagicMock(side_effect=AssertionError("OCR")))
    messages: list[str] = []
    output = tmp_path / "book.html"
    pipeline.process_kindle_html(str(pdf), str(output), messages.append, no_cache=True, extract_images=False, **kwargs)
    return output.read_text(encoding="utf-8"), messages


def _linked_notes(html: str) -> list[tuple[int, int]]:
    """(number of the reference, number of the note it leads to)."""
    found = []
    for m in re.finditer(r'<sup><a id="noteref_([^"]+)" href="#footnote_[^"]+">(\d+)</a></sup>', html):
        note = re.search(rf'<a id="footnote_{re.escape(m[1])}"></a><a href="[^"]*">\d+\.</a> Letter (\d+) of', html)
        found.append((int(m[2]), int(note[1]) if note else 0))
    return found


ALL = [(n, n) for n in range(1, NOTES + 1)]


def test_notes_whose_numbers_are_links_are_linked_to_their_references(tmp_path, monkeypatch) -> None:
    html, _ = _run_book(tmp_path, monkeypatch)
    assert _linked_notes(html) == ALL
    assert "&lt;a href" not in html and "__goto_page_" not in html


def test_the_remediation_path_links_them_too(tmp_path, monkeypatch) -> None:
    """STEP 3 formats the paragraphs again and links the notes a second time."""
    import local_vlm_ocr

    monkeypatch.setattr(local_vlm_ocr, "remediate_pages_ocr", MagicMock(return_value={
        "pages": {2: "unused"}, "provider": "local", "provider_resolved": {}, "cost_usd": 0}))
    monkeypatch.setattr(pipeline, "_replace_ocr_pages", lambda paragraphs, pages, body_size, log: [2])
    html, messages = _run_book(tmp_path, monkeypatch, gemini_remediate=True)
    assert any("Remediated HTML written" in m for m in messages)
    assert _linked_notes(html) == ALL
    assert "&lt;a href" not in html


def test_a_book_with_links_comes_out_as_the_same_book_without_them(tmp_path, monkeypatch) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with_links, _ = _run_book(tmp_path / "a", monkeypatch)
    without, _ = _run_book(tmp_path / "b", monkeypatch, linked=False)
    assert with_links == without


def test_the_markup_goes_also_when_the_notes_are_not_linked(tmp_path, monkeypatch) -> None:
    html, messages = _run_book(tmp_path, monkeypatch, skip_footnotes=True)
    assert "&lt;a href" not in html and "noteref_" not in html
    assert "Letter 7 of the lodge" in html
    assert any("48" in m and "SCRUM-301" in m for m in messages)           # 24 references and 24 notes, said once
    assert sum("SCRUM-301" in m for m in messages) == 1


def test_a_pdf_with_links_on_its_note_numbers(tmp_path) -> None:
    """The whole text-layer route on a real PDF: link annotations over the references and over the note numbers."""
    doc = fitz.open()
    for page_no in range(4):
        page = doc.new_page()
        for i in range(6):
            n, y = page_no * 6 + i + 1, 80 + i * 90
            line = "The members met again that winter and wrote it down"
            for k in range(4):
                page.insert_text((72, y + k * 14), line + (", as before," if k < 3 else "."), fontsize=11,
                                 fontname="tiro")
            x = 72 + fitz.get_text_length(line + ".", fontname="tiro", fontsize=11)
            page.insert_text((x, y + 42 - 4), str(n), fontsize=6.5, fontname="tiro")
    back = doc.new_page()                       # the notes end well above the foot of the page, where footnotes stand
    for n in range(1, NOTES + 1):
        back.insert_text((72, 60 + n * 18), f"{n}. Letter {n} of the lodge, kept in the archive.", fontsize=9,
                         fontname="tiro")
    for page in doc:
        for x0, y0, x1, y1, word, *_ in page.get_text("words"):
            number = re.fullmatch(r"(?:down\.)?(\d+)\.?", word)
            if number and (page.number == 4) == word.endswith("."):
                target = 4 if page.number < 4 else (int(number[1]) - 1) // 6
                left = x0 if page.number == 4 else x1 - 3.3 * len(number[1])
                page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(left, y0, x1, y1), "page": target,
                                  "to": fitz.Point(0, 0)})
    pdf = tmp_path / "links.pdf"
    doc.save(pdf)
    messages: list[str] = []
    out = tmp_path / "links.html"
    pipeline.process_kindle_html(str(pdf), str(out), messages.append, no_cache=True, extract_images=False)
    assert any("48 internal" in m for m in messages), "the test's own links are missing"
    html = out.read_text(encoding="utf-8")
    assert _linked_notes(html) == ALL
    assert "&lt;a href" not in html


# ---- a note that opens in italics keeps them ------------------------------------------------------------------------

def _balanced(html: str) -> bool:
    depth = 0
    for m in re.finditer(r"<(/?)em>|</p>", html):
        if m[0] == "</p>":
            if depth:
                return False
            continue
        depth += -1 if m[1] else 1
        if depth < 0:
            return False
    return depth == 0


def _link(html: str) -> str:
    return pipeline._link_inline_note_paragraphs(html, len(re.findall(r"<sup>\d+</sup>", html)), lambda _m: None)


def test_a_note_that_opens_in_italics_keeps_them() -> None:
    refs = "".join(f"<p>{BODY}<sup>{n}</sup></p>\n" for n in range(1, NOTES + 1))
    notes = "".join(f"<p><em>{n}. Annals</em>, vol. {n}.</p>\n" for n in range(1, NOTES + 1))
    out = _link(refs + notes)
    assert out.count('<sup><a id="noteref_') == NOTES
    assert _balanced(out)
    assert re.search(r'<a href="#noteref_[^"]+">7\.</a> <em>Annals</em>, vol\. 7\.</p>', out)


def test_a_note_that_opens_in_italics_keeps_them_when_the_runs_are_paired() -> None:
    """Notes at the back, numbered again for each chapter: paired run by run (EB-427), with its own markup."""
    filler = f"<p>{BODY * 12}</p>\n" * 30
    chapters = "".join(
        f"<h1>Part {who}</h1>\n" + filler + "".join(f"<p>{BODY}<sup>{n}</sup></p>\n" for n in range(1, 13))
        for who in ("one", "two", "three"))
    notes = "".join(f"<p><em>{n}. Annals {who}</em>, vol. {n}.</p>\n"
                    for who in ("one", "two", "three") for n in range(1, 13))
    log: list[str] = []
    html = chapters + "<h1>Notes</h1>\n" + notes
    out = pipeline._link_inline_note_paragraphs(html, 36, log.append)
    assert any("Run pairing: 36 references paired" in m for m in log)
    assert _balanced(out)
    assert len(re.findall(r'<a href="#noteref_[^"]+">\d+\.</a> <em>Annals \w+</em>, vol\.', out)) == 36


def test_a_note_without_italics_gets_none() -> None:
    refs = "".join(f"<p>{BODY}<sup>{n}</sup></p>\n" for n in range(1, NOTES + 1))
    out = _link(refs + "".join(f"<p>{n}. Annals, vol. {n}.</p>\n" for n in range(1, NOTES + 1)))
    assert out.count('<sup><a id="noteref_') == NOTES
    assert "<em>" not in out


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
