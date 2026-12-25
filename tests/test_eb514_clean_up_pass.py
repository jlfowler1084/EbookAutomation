"""EB-514: the clean-up pass between the extractor and Calibre (tools/fix_engine.py) leaves the book's notes and code whole.

Its index step glued every short line that begins with a number to the paragraph before it, as soon as that paragraph held
a verse reference anywhere. It took the text without its tags, so a note lost its anchor and the references to it led
nowhere: 899 of the 16,684 references of the 50 kit books. A backslash in the book ended the whole pass. The other steps
took the indentation out of code. Now a line is joined to the one before it only where that one stops short: at a comma
before more page numbers, or in the middle of a word or a range of pages.

Every book here is invented.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))

import fix_engine  # noqa: E402
import test_pipeline as tp  # noqa: E402
import validate_against_baseline as vb  # noqa: E402

BODY = ["The miller walked to the river and back."] * 8
INDEX = ["Index of names", "Abbot, 12", "Baker, 14", "Cooper, 21"]
BLOCK = re.compile(r'</?(?:h\d|hr|pre|img|div|blockquote)\b|<a id="page_')


def _html(*paragraphs: str) -> str:
    """A book whose index begins after its text, with the paragraphs and other blocks behind it."""
    lines = [p if BLOCK.match(p) else f"<p>{p}</p>" for p in (*BODY, *INDEX, *paragraphs)]
    return "<html><body>\n" + "\n".join(lines) + "\n</body></html>"


def _txt(*paragraphs: str) -> str:
    return "\n\n".join((*BODY, *INDEX, *paragraphs))


def _cleaned(tmp_path: Path, text: str, name: str = "book.html") -> str:
    """The text after the whole pass, as the module runs it."""
    book = tmp_path / name
    book.write_text(text, encoding="utf-8")
    fix_engine.apply_fixes(book, log=lambda _msg: None)
    return book.read_text(encoding="utf-8")


def _last(tmp_path: Path, *paragraphs: str) -> list[str]:
    """What the pass makes of the paragraphs behind the index, with their tags."""
    out = _cleaned(tmp_path, _html(*paragraphs))
    return re.findall(r"<p>(.*?)</p>", out, re.S)[len(BODY) + len(INDEX):]


def _last_txt(tmp_path: Path, *paragraphs: str) -> list[str]:
    out = _cleaned(tmp_path, _txt(*paragraphs), "book.txt")
    return [p for p in out.split("\n\n") if p.strip()][len(BODY) + len(INDEX):]


def _note(number: int, text: str, kind: str = "endnote") -> str:
    return f'<a id="{kind}_{number}"></a><a href="#noteref_{number}">{number}.</a> {text}'


def _reference(number: int, kind: str = "endnote") -> str:
    return f'<sup><a id="noteref_{number}" href="#{kind}_{number}">{number}</a></sup>'


# ---- notes -----------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["endnote", "footnote"])
@pytest.mark.parametrize("before", ["See Gen. 1:3 and 2:4.", "Compare the mill,", "He speaks of verses 31-", "The end of a sen-"])
def test_a_note_is_never_joined_to_the_paragraph_before_it(tmp_path, kind, before):
    book = _html("Text" + _reference(1, kind) + " and more" + _reference(2, kind) + ".", _note(1, before, kind), _note(2, "Ibid., 5.", kind))
    out = _cleaned(tmp_path, book)
    assert tp.note_link_faults(out) == ([], [])
    assert f"<p>{_note(2, 'Ibid., 5.', kind)}</p>" in out


def test_the_rest_of_a_note_goes_to_its_note(tmp_path):
    assert _last(tmp_path, _note(1, "Abbot, <em>The Mill</em> (Oxford: Mill Press,"), "1999), 127.") == [
        _note(1, "Abbot, <em>The Mill</em> (Oxford: Mill Press, 1999), 127.")]


# ---- lines that are whole --------------------------------------------------------------------------------------------

WHOLE = [
    ("Genesis 1:1, 12", "2:4, 15"),  # two lines of an index of verses
    ("See Gen. 1:3.", "10 The Miller's Fall"),  # a contents line
    ("Ibid.", "24."),  # the number of the next note
    ("7", "8"),
    ("Because of the mill that you built,", "26 I walked to the river"),  # verse of a poem
    ("This is the name of the mill,", "1 Baker, Mills, 45."),  # a note that no reference points to
    ("This is the name of the mill,", "12 \u201cThe Mill\u201d, 45."),
    ("According to the miller,", "12. See Baker, Mills."),
    ("Dyer, 142, 149,", "and the river"),
    ("For such\u2014", "Appendix K"),
    ("For such Mills\u2014", "Appendix K"),
    ("Verses 12.4-", "Immaculate the mill"),
    ("the old mill-", "The river rose"),
    ("the old mill-", "12. See Baker."),
    ("Mills 3 -", "the river"),
]


@pytest.mark.parametrize("before, line", WHOLE)
def test_a_whole_line_stays_a_paragraph(tmp_path, before, line):
    assert _last(tmp_path, before, line) == [before, line]


@pytest.mark.parametrize("before, line", WHOLE)
def test_a_whole_line_stays_a_paragraph_in_plain_text(tmp_path, before, line):
    out = fix_engine.fix_index_fragments(_txt(before, line), lambda _msg: None)[0]
    assert out == _txt(before, line)


# ---- lines that are cut ----------------------------------------------------------------------------------------------

CUT = [
    ("Dyer, 142, 149,", "153, 155", "Dyer, 142, 149, 153, 155"),
    ("Farmer, John,", "8 7 ,9 3 ,9 5", "Farmer, John, 8 7,9 3,9 5"),
    ("Glover, 169, 180,", "184. See also Mills", "Glover, 169, 180, 184. See also Mills"),
    ("Hatter, <em>The Mill</em> (Oxford: Mill Press,", "2014), 55.", "Hatter, <em>The Mill</em> (Oxford: Mill Press, 2014), 55."),
    ("Hatter, The Mill. Oxford: Mill Press,", "2014.", "Hatter, The Mill. Oxford: Mill Press, 2014."),
    ("on the appointment of the miller,", "53; on the river, 54", "on the appointment of the miller, 53; on the river, 54"),
    ("Mills, 325\u2013", "26, 339", "Mills, 325\u201326, 339"),
    ("Mills, 325-", "326; and the river", "Mills, 325-326; and the river"),
    ("Mills, 3 8 -", "4 0", "Mills, 3 8 -4 0"),
    ("and the river cam-", "paign of 1914, 172", "and the river cam-paign of 1914, 172"),
    ("https://mill.example/William-", "Wright-Jr, accessed June 8", "https://mill.example/William-Wright-Jr, accessed June 8"),
]


@pytest.mark.parametrize("before, line, whole", CUT)
def test_a_line_that_was_cut_is_joined(tmp_path, before, line, whole):
    assert _last(tmp_path, before, line) == [whole]


@pytest.mark.parametrize("before, line, whole", CUT)
def test_a_line_that_was_cut_is_joined_in_plain_text(tmp_path, before, line, whole):
    assert _last_txt(tmp_path, before, line) == [whole]


def test_a_heading_of_a_plain_text_takes_no_line(tmp_path):
    assert _last_txt(tmp_path, "## Mills, rivers,", "47, 48") == ["## Mills, rivers,", "47, 48"]


def test_a_long_line_behind_a_comma_stays_a_paragraph(tmp_path):
    line = "47 and 48, where the miller walked to the river and back"
    assert _last(tmp_path, "Dyer, 46,", line.replace("47 and", "47;")) == ["Dyer, 46,", line.replace("47 and", "47;")]


def test_several_lines_in_a_row_become_one(tmp_path):
    assert _last(tmp_path, "Dyer, 1, 2,", "3, 4,", "5-", "7", "Farmer, 9") == ["Dyer, 1, 2, 3, 4, 5-7", "Farmer, 9"]


def test_a_join_keeps_the_tags_of_both_lines(tmp_path):
    line = f'47, <em>48</em>{_reference(3)} <a href="https://mill.example">49</a>'
    assert _last(tmp_path, "Dyer, <strong>46</strong>,", line) == [f"Dyer, <strong>46</strong>, {line}"]


@pytest.mark.parametrize("line", [r"47\1, \d+", r"47, C:\mill\g<0>", "47\\"])
def test_a_backslash_in_the_text_is_a_letter_like_any_other(tmp_path, line):
    assert _last(tmp_path, "Dyer, 46,", line) == [f"Dyer, 46, {line}"]


@pytest.mark.parametrize("between", [
    "<h2>Notes</h2>", "<h3 id=\"heading_9\">Mills</h3>", "<hr/>", "<pre>mill()</pre>", '<img src="images/mill.png"/>', '<div class="footnotes">', "</div>",
    "<blockquote>The mill</blockquote>",
])
def test_nothing_is_joined_over_what_stands_between(tmp_path, between):
    assert _last(tmp_path, "Dyer, 46,", between, "47, 48") == ["Dyer, 46,", "47, 48"]


def test_a_line_is_joined_over_the_mark_of_a_page_and_the_mark_stays(tmp_path):
    out = _cleaned(tmp_path, _html("Dyer, 46,", '<a id="page_9"></a>', "47, 48", "Farmer, 50"))
    assert "<p>Dyer, 46, 47, 48</p>" in out
    assert out.index("47, 48") < out.index('<a id="page_9"></a>') < out.index("Farmer, 50")


# ---- code ------------------------------------------------------------------------------------------------------------

CODE = ("<pre>def mill(river):\n    for wheel in river :\n        if wheel  ==  1 :\n\t    grind()\n        i\n    }\n\n\n\n\n"
        "    return   1, \\1\n)\n</pre>")


def test_code_comes_out_as_it_went_in(tmp_path):
    out = _cleaned(tmp_path, _html("The mill   grinds .", CODE, "Dyer, 46,", "47", CODE.replace("mill", "wheel")))
    assert CODE in out and CODE.replace("mill", "wheel") in out
    assert "<p>The mill grinds.</p>" in out  # the text beside it is still cleaned
    assert "<p>Dyer, 46, 47</p>" in out


def test_the_index_step_takes_no_code_for_a_paragraph():
    book = _html("Dyer, 46,", "<pre>47, 48</pre>", "49")
    assert fix_engine.fix_index_fragments(book, lambda _msg: None) == (book, 0)


def test_code_stays_whole_when_a_visual_report_asks_for_joined_lines(tmp_path):
    book, report = tmp_path / "book.html", tmp_path / "report.json"
    book.write_text(_html(CODE), encoding="utf-8")
    report.write_text('{"top_issues": [{"category": "paragraph_flow", "description": "Split paragraphs"}]}', encoding="utf-8")
    fix_engine.apply_fixes(book, vqa_report_path=report, log=lambda _msg: None)
    assert CODE in book.read_text(encoding="utf-8")


# ---- the check after the extractor -----------------------------------------------------------------------------------

GOOD = _html("Text" + _reference(1) + ".", _note(1, "See Gen. 1:3."), CODE)


def test_the_baseline_check_runs_the_pass_and_finds_nothing_wrong():
    assert tp.clean_up_faults(GOOD) == []


@pytest.mark.parametrize("damage, fault", [
    (lambda t: t.replace('<a id="endnote_1"></a>', ""), "1 note links lead nowhere"),
    (lambda t: t.replace("</body>", '<p><a id="endnote_1"></a></p></body>'), "1 ids stand twice"),
    (lambda t: t.replace(_reference(1), "1"), "references linked: 1 before, 0 after"),
    (lambda t: t.replace("        i\n", " i\n"), "1 of 1 code blocks changed"),
    (lambda t: t.replace("Cooper, 21", "Cooper"), "letters and figures: "),
])
def test_the_baseline_check_names_what_the_pass_breaks(monkeypatch, damage, fault):
    monkeypatch.setattr(fix_engine, "fix_index_fragments", lambda text, _log: (text, 0))
    monkeypatch.setattr(fix_engine, "_put_back", lambda text, _kept, _whole=fix_engine._put_back: damage(_whole(text, _kept)))
    assert any(fault in line for line in tp.clean_up_faults(GOOD)), tp.clean_up_faults(GOOD)


def test_the_baseline_check_says_so_when_the_pass_fails(monkeypatch):
    def broken(_text, _log):
        raise ValueError("bad escape")
    monkeypatch.setattr(fix_engine, "fix_index_fragments", broken)
    assert tp.clean_up_faults(GOOD) == ["the clean-up pass failed (ValueError)"]


@pytest.mark.parametrize("faults, failed", [([], 0), (["2 note links lead nowhere"], 1)])
def test_a_baseline_book_fails_on_what_the_pass_breaks(monkeypatch, tmp_path, faults, failed):
    page = tmp_path / "book.html"
    page.write_text(GOOD, encoding="utf-8")
    monkeypatch.setattr(vb._tp, "find_pdf", lambda *_a, **_k: "book.pdf")
    monkeypatch.setattr(vb._tp, "run_extraction", lambda *_a, **_k: (str(page), "", ""))
    monkeypatch.setattr(vb._tp, "clean_up_faults", lambda _html: faults)
    now = tp.extract_baseline_from_html(GOOD)
    entry = {"pdf_pattern": "x", "headings": {k: now[f"{k}_count"] for k in ("h1", "h2", "h3")}, "toc_entries": 0, "toc_max_depth": 1,
             "footnote_linked_pairs": 1, "footnote_unlinked": 0}
    failures = vb.run_and_compare("Mill", entry)[1]
    assert len([f for f in failures if f.startswith("clean-up pass")]) == failed


def test_the_module_and_the_harness_find_the_same_faults():
    """tests/Convert-ToKindle.CleanUpPass.Tests.ps1 asks the module's Get-EbookNoteLinkFault for the same on the same file."""
    page = (ROOT / "tests" / "fixtures" / "note_links_with_faults.html").read_text(encoding="utf-8")
    assert tp.note_link_faults(page) == (["endnote_2", "noteref_7"], ["footnote_3"])
