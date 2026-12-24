"""EB-498: a PDF's links to the web are links in the Kindle file; its links to its own pages are not (Joe, 2026-12-23).

No link of a PDF had ever reached the Kindle file: the line builder writes them into the text, the escape step turns
them into visible markup, and a clean-up took the markup out. The clean-up now writes down which characters of the
text a web link covers, and the links go back to their places once the notes are linked.

Every book and every address here is invented.
"""

from __future__ import annotations

import copy
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import MagicMock

import fitz
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline  # noqa: E402

BODY = ("When the lodge met that winter the members spoke of little else, and the minutes record the matter "
        "at length over several evenings, with every objection noted.")
WEB = "https://lodge.example/minutes?year=1901&page=2"
WEB_HTML = "https://lodge.example/minutes?year=1901&amp;page=2"


def _para(text: str, page: int, size: float = 12.0) -> dict:
    return {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": False, "is_centered": False, "char_count": len(text)}


def _marker(page: int) -> dict:
    return {"is_page_marker": True, "page_number": page, "text": ""}


def _written(address: str, text: str) -> str:
    """A link as the line builder writes it into the text."""
    from html import escape
    return f'<a href="{escape(address, quote=True)}">{text}</a>'


def _run(tmp_path, monkeypatch, paragraphs: list[dict], **kwargs) -> tuple[str, list[str]]:
    """process_kindle_html on paragraphs as the line builder writes them."""
    from pypdf import PdfWriter

    tmp_path.mkdir(exist_ok=True)
    pdf = tmp_path / "book.pdf"
    writer = PdfWriter()
    for _ in range(4):
        writer.add_blank_page(width=612, height=792)
    with open(pdf, "wb") as handle:
        writer.write(handle)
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


def _book(link=_written) -> list[dict]:
    """Three pages with references, one page of notes; ``link`` writes the links, or leaves their text alone."""
    paragraphs = []
    for page in (1, 2, 3):
        paragraphs.append(_marker(page))
        for i in range(8):
            n = (page - 1) * 8 + i + 1
            source = " See " + link(WEB, "the printed minutes") + "." if n % 5 == 0 else ""
            paragraphs.append(_para(f"{BODY}{source}<sup>{n}</sup>", page))
    paragraphs.append(_para(BODY, 3))
    paragraphs.append(_marker(4))
    for n in range(1, 25):
        where = link(f"https://archive.example/{n}", f"archive.example/{n}") if n % 2 else "the archive"
        paragraphs.append(_para(f"{n}. Letter {n} of the lodge, kept in {where}.", 4))
    return paragraphs


def _plain(address: str, text: str) -> str:
    return text


class _Nesting(HTMLParser):
    """Raises when a tag closes out of order, or a link stands in a link."""

    def __init__(self) -> None:
        super().__init__()
        self.open: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("a", "em", "strong", "sup", "p", "h1", "h2", "h3"):
            assert not (tag == "a" and "a" in self.open), "a link inside a link"
            self.open.append(tag)

    def handle_endtag(self, tag):
        if tag in ("a", "em", "strong", "sup", "p", "h1", "h2", "h3"):
            assert self.open and self.open[-1] == tag, f"</{tag}> closes {self.open}"
            self.open.pop()


def _nested_well(html: str) -> bool:
    checker = _Nesting()
    checker.feed(html)
    return not checker.open


def _web_links(html: str) -> list[tuple[str, str]]:
    return re.findall(r'<a href="(https?:[^"]*)">(.*?)</a>', html, re.S)


def _without_web_links(html: str) -> str:
    return re.sub(r'<a href="https?:[^"]*">(.*?)</a>', r"\1", html, flags=re.S)


def _no_marks(html: str) -> bool:
    return not re.search("[\ufdd1\ufdd2]", html)


def _escaped(html: str) -> str:
    """``html``, its links as the line builder writes them, after the escape step."""
    return re.sub(r'<a href="([^"]*)">(.*?)</a>',
                  lambda m: f'&lt;a href="{m[1].replace("&", "&amp;")}"&gt;{m[2]}&lt;/a&gt;', html, flags=re.S)


def _through(html: str, linker=lambda text: text, log=lambda _m: None) -> str:
    """The two steps on their own: markup out, links in, with ``linker`` in the place of the note linker."""
    links: list = []
    out = pipeline._take_out_escaped_links(_escaped(html), log, links)
    assert out == pipeline._take_out_escaped_links(_escaped(html), log) and _no_marks(out)
    return pipeline._put_in_web_links(linker(out), links, log)


# ---- the whole route ------------------------------------------------------------------------------------------------

def test_a_web_link_in_the_text_is_a_link_in_the_book(tmp_path, monkeypatch) -> None:
    html, messages = _run(tmp_path, monkeypatch, _book())
    links = _web_links(html)
    assert links.count((WEB_HTML, "the printed minutes")) == 4
    assert [t for a, t in links if "archive" in a] == [f"archive.example/{n}" for n in range(1, 25, 2)]
    assert _no_marks(html) and "&lt;a href" not in html
    assert any("Web links: 16" in m for m in messages)


def test_nothing_else_of_the_book_changes(tmp_path, monkeypatch) -> None:
    """Text, headings and note links are those of the same book without links."""
    with_links, _ = _run(tmp_path / "a", monkeypatch, _book())
    without, _ = _run(tmp_path / "b", monkeypatch, _book(_plain))
    assert without.count('<sup><a id="noteref_') == 24
    assert _without_web_links(with_links) == without
    assert _nested_well(with_links[with_links.index("<body"):])


@pytest.mark.parametrize("number_in_link", [False, True])
def test_a_note_that_begins_with_a_web_link_is_linked_as_ever(tmp_path, monkeypatch, number_in_link) -> None:
    """The note linker reads a note's first letters: it must not find a link, or the mark of one, there."""
    def book(link):
        paragraphs = _book(_plain)
        for n, note in enumerate(paragraphs[-24:], 1):
            address = f"https://archive.example/{n}"
            note["text"] = (link(address, f"{n}. archive.example/{n}") if number_in_link else
                            f"{n}. " + link(address, f"archive.example/{n}")) + ", as read."
        return paragraphs
    with_links, _ = _run(tmp_path / "a", monkeypatch, book(_written))
    without, _ = _run(tmp_path / "b", monkeypatch, book(_plain))
    assert without.count('<sup><a id="noteref_') == 24 and len(_web_links(with_links)) == 24
    assert _without_web_links(with_links) == without


def test_the_links_are_there_when_the_notes_are_not_linked(tmp_path, monkeypatch) -> None:
    html, _ = _run(tmp_path, monkeypatch, _book(), skip_footnotes=True)
    assert len(_web_links(html)) == 16 and _no_marks(html)


def test_the_remediation_path_keeps_them_too(tmp_path, monkeypatch) -> None:
    import local_vlm_ocr

    monkeypatch.setattr(local_vlm_ocr, "remediate_pages_ocr", MagicMock(return_value={
        "pages": {2: "unused"}, "provider": "local", "provider_resolved": {}, "cost_usd": 0}))
    monkeypatch.setattr(pipeline, "_replace_ocr_pages", lambda paragraphs, pages, body_size, log: [2])
    html, messages = _run(tmp_path, monkeypatch, _book(), gemini_remediate=True)
    assert any("Remediated HTML written" in m for m in messages)
    assert len(_web_links(html)) == 16 and _no_marks(html)


def test_a_pdf_with_a_web_link_and_a_page_link(tmp_path) -> None:
    """A real PDF: the web link is a link, the page link is text, and an address no reader can open is text."""
    doc = fitz.open()
    for page_no in range(4):
        page = doc.new_page()
        for i in range(6):
            for k in range(4):
                page.insert_text((72, 80 + i * 90 + k * 14), "The members met again that winter and wrote it down"
                                 + (", as before," if k < 3 else "."), fontsize=11, fontname="tiro")
        page.insert_text((72, 640), "Read the full minutes in the archive, or turn to the second chapter, or ask us.",
                         fontsize=11, fontname="tiro")
    page = doc[1]
    for words, link in (("full minutes", {"kind": fitz.LINK_URI, "uri": WEB}),
                        ("second chapter", {"kind": fitz.LINK_GOTO, "page": 3, "to": fitz.Point(0, 0)}),
                        ("ask us", {"kind": fitz.LINK_URI, "uri": "mailto:lodge@lodge.example"})):
        area = page.search_for(words)[0]
        page.insert_link({**link, "from": area + (0.6, 0, -0.6, 0)})
    pdf = tmp_path / "links.pdf"
    doc.save(pdf)
    out = tmp_path / "links.html"
    pipeline.process_kindle_html(str(pdf), str(out), lambda *_a: None, no_cache=True, extract_images=False)
    html = out.read_text(encoding="utf-8")
    assert _web_links(html) == [(WEB_HTML, "full minutes")]
    assert html.count("second chapter, or ask us.") == 4
    assert "mailto:" not in html and "__goto_page_" not in html and _no_marks(html)


# ---- links out and in again ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("address", [
    "news:lodge.minutes", "mailto:lodge@lodge.example", "javascript:open()", "file:///C:/lodge.pdf", "#__goto_page_7",
    "ftp://lodge.example/minutes", "minutes.html", "http://", "https:///minutes", "http://[lodge", "http://lodge"])
def test_only_an_address_on_the_web_becomes_a_link(address) -> None:
    assert _through(f"<p>See {_written(address, 'the minutes')} for it.</p>") == "<p>See the minutes for it.</p>"


@pytest.mark.parametrize("address", ["http://lodge.example", "HTTPS://Lodge.Example/A", "https://lodge.example:8080/a b"])
def test_the_address_is_kept_as_the_pdf_gives_it(address) -> None:
    kept = address.replace(" ", "%20")
    assert _through(f"<p>See {_written(address, 'the minutes')}.</p>") == f'<p>See <a href="{kept}">the minutes</a>.</p>'


def test_quotes_in_an_address_cannot_end_it() -> None:
    html = _through("<p>" + _written('https://lodge.example/?q="a"<b>&c', "it") + "</p>")
    assert html == '<p><a href="https://lodge.example/?q=&quot;a&quot;&lt;b&gt;&amp;c">it</a></p>'


def test_a_link_over_two_lines_is_one_link() -> None:
    """The line builder ends a link at the end of each line and begins it again on the next."""
    html = _through(f"<p>See {_written(WEB, 'the printed')} {_written(WEB, 'minutes of 1901')} there.</p>")
    assert html == f'<p>See <a href="{WEB_HTML}">the printed minutes of 1901</a> there.</p>'


def test_two_addresses_side_by_side_stay_two_links() -> None:
    html = _through(f"<p>{_written(WEB, 'one')} {_written('https://b.example/', 'two')}</p>")
    assert _web_links(html) == [(WEB_HTML, "one"), ("https://b.example/", "two")]


def test_a_heading_holds_no_link() -> None:
    """Calibre builds the contents list from the headings."""
    said: list[str] = []
    html = _through(f"<h2>The {_written('https://b.example/', 'Minutes')}</h2>\n<p>{_written(WEB, 'Minutes')}</p>",
                    log=said.append)
    assert html == f'<h2>The Minutes</h2>\n<p><a href="{WEB_HTML}">Minutes</a></p>'
    assert any("Web links: 1 in the text, to 1 addresses" in m for m in said)


def test_a_link_that_ends_inside_italics_nests_well() -> None:
    """Italics may begin before a link and end in it: the line builder closes them at the link's end."""
    html = _through(f'<p><em>See <a href="{WEB_HTML}">the minutes</em> of 1901</a> there.</p>')
    assert _nested_well(html)
    assert _without_web_links(html) == "<p><em>See the minutes</em> of 1901 there.</p>"
    assert [t for _, t in _web_links(html)] == ["the minutes", "of 1901"]


def test_a_note_link_inside_a_web_link_stays_a_note_link() -> None:
    html = _through(f"<p>{_written('https://lodge.example/', 'the minutes<sup>3</sup> of 1901')}</p>",
                    lambda t: t.replace("<sup>3</sup>", '<sup><a id="noteref_3" href="#footnote_3">3</a></sup>'))
    assert _nested_well(html)
    assert '<sup><a id="noteref_3" href="#footnote_3">3</a></sup>' in html
    assert [t for _, t in _web_links(html)] == ["the minutes", "of 1901"]


def test_a_link_ends_with_its_paragraph() -> None:
    """Its end may be lost with a line that is left out: the rest of the book is not a link then."""
    html = _through(f"<p>{_written('https://lodge.example/', 'The minutes.</p>|<p>Of 1901.')} And more.</p>")
    assert html == '<p><a href="https://lodge.example/">The minutes</a>.</p>|<p>Of 1901. And more.</p>'


def _number_linked(text: str) -> str:
    """What the note linker does to a note, the full stop it puts after a bare number included."""
    return re.sub(r"<p>(\d+)\.? ", r'<p><a id="footnote_\1"></a><a href="#noteref_\1">\1.</a> ', text)


@pytest.mark.parametrize("note", ["12. {}", "12 {}"])
def test_a_web_link_right_after_a_note_number(note) -> None:
    html = _through("<p>" + note.format(_written(WEB, "lodge.example/minutes")) + " is one.</p>", _number_linked)
    assert html == (f'<p><a id="footnote_12"></a><a href="#noteref_12">12.</a> <a href="{WEB_HTML}">'
                    f'lodge.example/minutes</a> is one.</p>')


def test_a_note_whose_number_is_in_a_web_link_is_still_a_note() -> None:
    html = _through(f"<p>{_written(WEB, '12. The minutes')} of 1901.</p>", _number_linked)
    assert html == (f'<p><a id="footnote_12"></a><a href="#noteref_12">12.</a> <a href="{WEB_HTML}">The minutes</a> '
                    f'of 1901.</p>')


def test_a_link_whose_text_has_moved_is_left_out() -> None:
    """Better no link than one on the wrong words."""
    said: list[str] = []
    html = _through(f"<p>See {_written(WEB, 'the minutes')}, or {_written('https://b.example/', 'the letters')}.</p>",
                    lambda t: t.replace("the letters", "all of the letters"), said.append)
    assert html == f'<p>See <a href="{WEB_HTML}">the minutes</a>, or all of the letters.</p>'
    assert any("[WARN] 1 web links left out" in m for m in said)


def test_spaces_round_a_link_collapse_as_they_did() -> None:
    assert _through(f"<p>See  {_written(WEB, ' the minutes ')} there.</p>") == (
        f'<p>See <a href="{WEB_HTML}">the minutes</a> there.</p>')


def test_a_printed_listing_that_shows_link_markup_stays_as_printed() -> None:
    code = '<pre>go  =  &lt;a href="https://lodge.example/"&gt;go&lt;/a&gt;</pre>'
    links: list = []
    html = pipeline._take_out_escaped_links(code, lambda *_a: None, links)
    assert pipeline._put_in_web_links(html, links, lambda *_a: None) == code
    assert links == []


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
