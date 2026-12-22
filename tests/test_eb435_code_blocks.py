"""EB-435 and EB-363: lines set in a monospaced face are code, whatever the face is called, and code keeps its
indentation and inner spacing. A scan's hidden OCR layer stays prose (EB-430).

The pages are invented and built with PyMuPDF: a code face is Courier's outlines under another name (the name is
rewritten after the page is drawn), because the extractor reads the name and the positions, not the shapes.
"""

import subprocess
import sys
from pathlib import Path

import fitz
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import extract_tts_text as ett  # noqa: E402

CODE_FONT = "ABCDEF+TheSansMono-SemiLight"
CELL = 6.0                       # advance of one code character at 10 pt (600 / 1000 em)
PROSE = [
    "The mill stood by the river for a hundred years and nobody in",
    "the valley could say who had built it. Some held that it was",
    "older than the bridge, and some that the bridge was built for it.",
    "The miller kept no books, and the parish kept them badly.",
]
LISTING = [(0, "def grind(corn):"), (4, "total = 0"), (4, "for sack in corn:"), (8, "total = total + sack"),
           (4, "return total")]


def _rename_code_fonts(doc, name):
    for x in range(1, doc.xref_length()):
        obj = doc.xref_object(x, compressed=False)
        if "Nimbus" not in obj:
            continue
        if "/BaseFont" in obj:
            doc.xref_set_key(x, "BaseFont", "/" + name)
        if "/FontName" in obj:
            doc.xref_set_key(x, "FontName", "/" + name)


def _make_pdf(path, build, face=CODE_FONT, flags=None):
    """``build(page, put_code, put_prose)``; put_code(x, y, text) draws a code line, put_prose(x, y, text, size)
    a line in a proportional face. ``face`` renames the code font."""
    doc = fitz.open()
    page = doc.new_page()
    page.insert_font(fontname="F0", fontbuffer=fitz.Font("cour").buffer)

    def put_code(x, y, text, size=10, mode=0):
        page.insert_text((x, y), text, fontsize=size, fontname="F0", render_mode=mode)

    def put_prose(x, y, text, size=10):
        page.insert_text((x, y), text, fontsize=size, fontname="helv")

    build(page, put_code, put_prose)
    _rename_code_fonts(doc, face)
    if flags is not None:                                   # the descriptor's flags, as a face declares them
        for x in range(1, doc.xref_length()):
            if "/Flags" in doc.xref_object(x, compressed=False) and "Nimbus" in doc.xref_object(x, compressed=False):
                doc.xref_set_key(x, "Flags", str(flags))
    doc.save(path)


def _paras(path):
    paras, _ = ett.extract_with_pdfminer_html(str(path), lambda *a, **k: None)
    return [p for p in paras if not p.get("is_page_marker") and p.get("text", "").strip()]


def _listing_page(page, put_code, put_prose, listing=LISTING, left=72):
    for i, line in enumerate(PROSE):
        put_prose(left, 80 + i * 14, line, 11)
    y = 200
    for indent, text in listing:
        put_code(left + indent * CELL, y, text)
        y += 13


# ---- detection by name ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [
    "ABCDEF+TheSansMono-SemiLight", "TheSansMonoCondensed-Plain", "TheSansMonoConNormal-Italic", "FreeMono",
    "FreeMonoBold", "Monospace", "SourceCodePro-Regular", "Courier", "ABCDEF+CourierNewPSMT", "UbuntuMono-Bold",
])
def test_a_monospaced_face_is_found_by_its_name(name):
    assert ett._is_monospace_font(name)


@pytest.mark.parametrize("name", [
    "Monotype Corsiva", "MonotypeSorts", "ABCDEF+MonotypeCorsiva", "Monoton", "Monofett", "Monoton-Regular",
    "Helvetica", "TimesNewRomanPSMT", "GlyphLessFont", "", None,
])
def test_a_face_that_only_has_mono_in_its_name_is_not_code(name):
    assert not ett._is_monospace_font(name)


# ---- one listing, one code paragraph, indentation kept ---------------------------------------------------------------

def test_a_listing_in_a_face_with_mono_in_its_name_is_one_code_paragraph(tmp_path):
    pdf = tmp_path / "code.pdf"
    _make_pdf(pdf, _listing_page)
    code = [p for p in _paras(pdf) if p.get("is_monospace")]
    assert len(code) == 1
    assert code[0]["font_name"] == CODE_FONT
    assert code[0]["line_count"] == len(LISTING)
    assert not any(p.get("is_monospace") for p in _paras(pdf) if "mill" in p["text"])


def test_lines_indented_0_4_and_8_characters_keep_0_4_and_8_spaces(tmp_path):
    pdf = tmp_path / "indent.pdf"
    _make_pdf(pdf, _listing_page)
    code = next(p for p in _paras(pdf) if p.get("is_monospace"))
    lines = code["text"].split("\n")
    assert [len(ln) - len(ln.lstrip(" ")) for ln in lines] == [i for i, _ in LISTING]
    assert [ln.strip() for ln in lines] == [t for _, t in LISTING]


def test_indentation_is_the_same_whether_it_is_set_as_spaces_or_as_positions(tmp_path):
    def spaces(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_prose(72, 80 + i * 14, line, 11)
        for i, (indent, text) in enumerate(LISTING):
            put_code(72, 200 + i * 13, " " * indent + text)
    pdf = tmp_path / "spaces.pdf"
    _make_pdf(pdf, spaces)
    code = next(p for p in _paras(pdf) if p.get("is_monospace"))
    assert [len(ln) - len(ln.lstrip(" ")) for ln in code["text"].split("\n")] == [i for i, _ in LISTING]


def test_a_listing_set_in_courier_keeps_its_indentation_too(tmp_path):
    pdf = tmp_path / "courier.pdf"
    _make_pdf(pdf, _listing_page, face="Courier")
    code = next(p for p in _paras(pdf) if p.get("is_monospace"))
    assert [len(ln) - len(ln.lstrip(" ")) for ln in code["text"].split("\n")] == [i for i, _ in LISTING]


def test_inner_runs_of_spaces_stay_in_code_and_are_cleaned_in_prose(tmp_path):
    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_prose(72, 80 + i * 14, line, 11)
        put_code(72, 200, "x  =  1")
        put_code(72, 213, "y = 2")
        put_prose(72, 400, "x  =  1", 10)
    pdf = tmp_path / "spacing.pdf"
    _make_pdf(pdf, build)
    paras = _paras(pdf)
    code = next(p for p in paras if p.get("is_monospace"))
    assert code["text"].split("\n")[0] == "x  =  1"
    prose = next(p for p in paras if not p.get("is_monospace") and p["text"].startswith("x"))
    assert prose["text"] == "x = 1"


def test_a_gap_set_by_position_becomes_the_spaces_it_measures(tmp_path):
    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_prose(72, 80 + i * 14, line, 11)
        put_code(72, 200, "ab")
        put_code(72 + 3.7 * CELL, 200, "cd")          # a gap of 1.7 cells after "ab": two spaces, one text line
        put_code(72, 213, "efgh")
    pdf = tmp_path / "gap.pdf"
    _make_pdf(pdf, build)
    code = next(p for p in _paras(pdf) if p.get("is_monospace"))
    assert code["text"].split("\n")[0] == "ab  cd"


# ---- what is not code ------------------------------------------------------------------------------------------------

def test_a_prose_line_with_one_code_word_stays_prose(tmp_path):
    def build(page, put_code, put_prose):
        put_prose(72, 100, "To print a line, call", 11)
        put_code(72 + 100, 100, "print", 11)
        put_prose(72 + 100 + 5 * 6.6, 100, "with the text in brackets.", 11)
        put_prose(72, 114, "The miller kept no books, and the parish kept them badly.", 11)
    pdf = tmp_path / "inline.pdf"
    _make_pdf(pdf, build)
    paras = _paras(pdf)
    assert paras and not any(p.get("is_monospace") for p in paras)


def test_a_code_line_with_one_glyph_in_another_face_stays_code(tmp_path):
    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_prose(72, 80 + i * 14, line, 11)
        put_code(72, 200, "ab")
        put_prose(72 + 2 * CELL, 200, "c", 10)
        put_code(72 + 3 * CELL, 200, "de")
        put_code(72, 213, "fghij")
    pdf = tmp_path / "glyph.pdf"
    _make_pdf(pdf, build)
    code = [p for p in _paras(pdf) if p.get("is_monospace")]
    assert len(code) == 1 and code[0]["line_count"] == 2


def test_a_prose_paragraph_with_a_line_that_is_mostly_inline_code_stays_one_prose_paragraph(tmp_path):
    """Measured on Python Crash Course and Pro Python: a prose line made mostly of code words is set in the code
    face for most of its glyphs. The paragraph is not code (not every line is), and it is not broken there."""
    def build(page, put_code, put_prose):
        put_prose(72, 100, "We add a new food to each list, and then we", 10)
        put_code(72, 113, "add_food(my_foods, friend_foods)", 10)
        put_prose(72, 126, "and print the two lists to see the result.", 10)
    pdf = tmp_path / "inline_line.pdf"
    _make_pdf(pdf, build)
    paras = _paras(pdf)
    assert len(paras) == 1 and paras[0]["line_count"] == 3 and not paras[0]["is_monospace"]


@pytest.mark.parametrize("mode", [3])
def test_hidden_text_in_a_face_with_mono_in_its_name_is_not_code(tmp_path, mode):
    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_code(72, 80 + i * 14, line, 11, mode)
    pdf = tmp_path / "hidden.pdf"
    _make_pdf(pdf, build)
    paras = _paras(pdf)
    assert paras and not any(p.get("is_monospace") for p in paras)


def test_hidden_text_in_a_face_that_declares_fixed_pitch_but_has_no_mono_in_its_name_is_not_code(tmp_path):
    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_code(72, 80 + i * 14, line, 11, 3)
    pdf = tmp_path / "glyphless.pdf"
    _make_pdf(pdf, build, face="GlyphLessFont", flags=33)       # fixed pitch (bit 1) and symbolic
    paras = _paras(pdf)
    assert paras and not any(p.get("is_monospace") for p in paras)


def test_visible_text_in_a_face_that_declares_fixed_pitch_but_is_named_plainly_is_not_code(tmp_path):
    pdf = tmp_path / "plain.pdf"
    _make_pdf(pdf, _listing_page, face="ABCDEF+Mystic", flags=33)
    assert not any(p.get("is_monospace") for p in _paras(pdf))


# ---- end to end -------------------------------------------------------------------------------------------------------

def _convert(pdf, out):
    from test_pipeline import harness_env
    cmd = [sys.executable, str(ROOT / "tools" / "extract_tts_text.py"), "--input", str(pdf), "--mode", "kindle",
           "--html-extraction", "--no-cache", "--no-images", "--output-dir", str(out)]
    done = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=harness_env(), cwd=str(ROOT))
    assert done.returncode == 0, done.stderr[-2000:]
    return next(out.rglob("*.html")).read_text(encoding="utf-8")


def test_a_code_pdf_keeps_its_indentation_through_the_whole_extractor(tmp_path):
    listing = [(0, "1. start"), (0, "def grind(corn):"), (4, "total  =  0"), (4, "if total < 3 and corn > 0:"),
               (8, "total = total + 1"), (4, "return total")]

    def build(page, put_code, put_prose):
        y = 90
        for rep in range(3):
            for line in PROSE:
                put_prose(72, y, line, 11)
                y += 14
            y += 14
        y += 20
        for indent, text in listing:
            put_code(72 + indent * CELL, y, text)
            y += 13

    pdf = tmp_path / "book.pdf"
    _make_pdf(pdf, build)
    html = _convert(pdf, tmp_path / "out")
    pre = html[html.index("<pre>") + 5:html.index("</pre>")]
    lines = pre.split("\n")
    assert [len(ln) - len(ln.lstrip(" ")) for ln in lines] == [i for i, _ in listing]
    assert "total  =  0" in pre                                  # inner spacing survives the finished-HTML cleanup
    assert "if total &lt; 3" in pre
    assert html.count("<pre>") == 1
    assert "noteref" not in pre and "<h" not in pre                # "1." is not a note, and code is not a heading
    assert not any(tag in html[html.index("<pre>") - 20:html.index("<pre>")] for tag in ("<h1", "<h2", "<h3"))


def test_a_listing_broken_by_a_blank_line_is_one_block_with_one_left_margin(tmp_path):
    listing = [(0, "def grind(corn):"), (4, "total = 0"), None, (4, "for sack in corn:"), (8, "total = total + sack"),
               (4, "return total")]

    def build(page, put_code, put_prose):
        y = 90
        for rep in range(3):
            for line in PROSE:
                put_prose(72, y, line, 11)
                y += 14
            y += 14
        y += 20
        for item in listing:
            if item is None:
                y += 13                                       # a blank line: the gap is two lines, over 1.8
                continue
            put_code(72 + item[0] * CELL, y, item[1])
            y += 13

    pdf = tmp_path / "blank.pdf"
    _make_pdf(pdf, build)
    html = _convert(pdf, tmp_path / "out")
    assert html.count("<pre>") == 1
    pre = html[html.index("<pre>") + 5:html.index("</pre>")]
    assert pre.split("\n") == ["def grind(corn):", "    total = 0", "", "    for sack in corn:",
                               "        total = total + sack", "    return total"]


def test_stripping_escaped_link_markup_leaves_code_as_printed():
    """_resolve_internal_links strips escaped <a href> text and collapses the double spaces that leaves: not in <pre>."""
    code = '<pre>if x:\n    y  =  &lt;a href="#t"&gt;go&lt;/a&gt;</pre>'
    html = '<p>See &lt;a href="#t"&gt;the  table&lt;/a&gt;  here.</p>\n' + code + "\n"
    out = ett._resolve_internal_links(html, {}, lambda *a, **k: None)
    assert code in out
    assert out.startswith("<p>See the table here.</p>")


def test_a_hidden_ocr_layer_reads_as_prose_text_not_as_code_text(tmp_path):
    """The text of a paragraph is built as code before the page is known to be a hidden layer: it must go back to
    the prose text (hyphen joined, spaces collapsed, lines run together), exactly as a book of prose reads."""
    lines = ["The mill stood by the river for years, and it was a real chal-",
             "lenge for the  parish; the miller kept no books at all, ok."]

    def build(page, put_code, put_prose):
        for i, line in enumerate(lines):
            put_code(72, 100 + i * 14, line, 11, 3)
    pdf = tmp_path / "hidden_prose.pdf"
    _make_pdf(pdf, build)
    paras = _paras(pdf)
    assert len(paras) == 1 and not paras[0]["is_monospace"]
    assert "\n" not in paras[0]["text"] and "challenge for the parish" in paras[0]["text"]


def test_two_pieces_of_one_printed_line_stay_one_line_of_code(tmp_path):
    """A title and its folio are separate text boxes at one height: one row of the block, spaced by position."""
    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_prose(72, 80 + i * 14, line, 11)
        put_code(72, 200, "VICTORY")
        put_code(72 + 20 * CELL, 200, "529")
        put_code(72, 213, "next row")
    pdf = tmp_path / "pieces.pdf"
    _make_pdf(pdf, build)
    code = next(p for p in _paras(pdf) if p.get("is_monospace"))
    rows = code["text"].split("\n")
    assert len(rows) == 2 and rows[0].startswith("VICTORY") and rows[0].endswith("529")
    assert len(rows[0]) == len("VICTORY") + 13 + 3         # the gap between "VICTORY" and "529", in code characters


def test_a_sentence_printed_after_a_listing_survives_the_bookmark_heading_fallback(tmp_path):
    """The zero-heading fallback puts a bookmark's title at the first <p> after the page anchor. With code in <pre>
    that <p> can be the sentence that follows a listing: it must stay, whole and outside the <pre>."""
    sentence = "In a terminal session the interpreter simply returns the result of the operation."

    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_prose(72, 80 + i * 14, line, 11)

    pdf = tmp_path / "fallback.pdf"
    _make_pdf(pdf, build)
    doc = fitz.open(pdf)
    page = doc.new_page()
    page.insert_font(fontname="F0", fontbuffer=fitz.Font("cour").buffer)
    for i, text in enumerate([">>> 3 / 2", "1.5"]):
        page.insert_text((72, 100 + i * 13), text, fontsize=10, fontname="F0")
    page.insert_text((72, 140), sentence, fontsize=10, fontname="helv")
    page.insert_text((72, 154), "Python uses two multiplication symbols to write powers.", fontsize=10, fontname="helv")
    _rename_code_fonts(doc, CODE_FONT)
    doc.set_toc([[1, "Floats", 2]])
    doc.saveIncr()
    html = _convert(pdf, tmp_path / "out")
    flat = " ".join(html.split())
    assert sentence in flat
    assert f"<p>{sentence}" in flat
    assert flat.index("<h2") < flat.index(sentence)            # the heading went in front of it
    assert sentence not in html[html.index("<pre>"):html.index("</pre>")]


def test_a_link_over_a_code_line_leaves_no_markup_in_the_block(tmp_path):
    """A hyperlink over code (a URL set in the code face) was written as <a href> text, which the block shows as
    markup. Code keeps its characters and carries no link tags."""
    url = "http://example.org/projects/mill/"

    def build(page, put_code, put_prose):
        for i, line in enumerate(PROSE):
            put_prose(72, 80 + i * 14, line, 11)
        put_code(72, 200, url)
        page.insert_link({"kind": fitz.LINK_URI, "from": fitz.Rect(70, 190, 70 + len(url) * CELL, 202),
                          "uri": url})
    pdf = tmp_path / "link.pdf"
    _make_pdf(pdf, build)
    html = _convert(pdf, tmp_path / "out")
    pre = html[html.index("<pre>") + 5:html.index("</pre>")]
    assert pre.strip() == url
