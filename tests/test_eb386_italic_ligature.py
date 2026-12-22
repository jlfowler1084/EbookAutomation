"""EB-386: an italic word split at a ligature is joined after italic runs merge.

pdfminer gives the "Th" of "The" (one glyph, a ligature) and the rest of the word as two pieces. When
the space between them is not set in the italic font, each piece is its own italic run:
``<em>Th </em> <em>e Foo</em>``. STEP 1c (``_fix_ligature_splits``) mends "Th e" in plain text but skips
any word that holds a tag, so this split reached STEP 2 intact, and the merge of adjacent italic runs
then printed "Th e" (Mexico: 21 of its 22 ligature splits, all in italic titles).

The merge (``_merge_italic_runs``, run in STEP 2 and again in STEP 3's remediation) now closes such a
joint when the piece before it is a ligature as STEP 1c reads one (a "Th" on its own, or a word ending
in fi or fl) and the two pieces make a dictionary word. Every other joint becomes one space, as before.
"""

from __future__ import annotations

import copy
import re
import sys
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import extract_tts_text as pipeline  # noqa: E402
from test_pipeline import LIGATURE_SPLIT_RE, extract_baseline_from_html  # noqa: E402

BODY = ("When the lodge met that winter the members spoke of little else, and the minutes record the matter "
        "at length over several evenings, with every objection noted.")


def _quiet(_msg: str) -> None:
    pass


def para(text: str, page: int, size: float = 12.0, **extra) -> dict:
    base = {"text": text, "page_number": page, "font_size": size, "is_bold": False, "is_italic": False,
            "is_all_caps": text.isupper(), "is_centered": False, "char_count": len(text)}
    base.update(extra)
    return base


def marker(page: int) -> dict:
    return {"is_page_marker": True, "page_number": page, "text": ""}


def _book_html(text: str) -> str:
    """One paragraph through STEP 1c, STEP 2's formatter and the italic merge, in the pipeline's order."""
    paragraphs = [marker(1), para(BODY, 1), para(text, 1), para(BODY, 1)]
    pipeline._fix_ligature_splits(paragraphs, _quiet)
    result = pipeline.format_paragraphs_as_html(paragraphs, 12.0, bookmarks=[], log=_quiet)
    html = result[0] if isinstance(result, tuple) else result
    return pipeline._merge_italic_runs(html)


def _plain(html: str) -> str:
    """The paragraphs' text as a reader sees it (tags gone, spaces collapsed)."""
    body = html[html.index("<body"):]
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", body))


def _splits(html: str) -> int:
    """batch_qa's own count of ligature splits (test_pipeline.extract_baseline_from_html)."""
    return extract_baseline_from_html(html)["ligature_splits_remaining"]


# -- the defect ---------------------------------------------------------------------------------------


def test_an_italic_the_split_at_its_ligature_is_one_word() -> None:
    html = _book_html("<em>Th </em> <em>e Foo</em> bar.")
    assert "<em>The Foo</em> bar." in html
    assert "Th e" not in _plain(html)
    assert _splits(html) == 0


def test_an_italic_that_split_at_its_ligature_is_one_word() -> None:
    html = _book_html("<em>Th </em> <em>at Foo</em> bar.")
    assert "<em>That Foo</em> bar." in html
    assert _splits(html) == 0


def test_a_title_set_word_by_word_in_italic_runs_is_mended() -> None:
    """Mexico's own shape: each word of the title is its own run, the split inside the first."""
    html = _book_html("In <em>Th </em> <em>e </em> <em>Harbour </em> <em>Ledger</em> , 2011.")
    assert "<em>The Harbour Ledger</em>" in html
    assert _splits(html) == 0


def test_words_the_split_counter_does_not_list_are_joined_too() -> None:
    """LIGATURE_SPLIT_RE lists a dozen "Th" words; Mexico also had "Th eory", "Th ings" and "Th ird"."""
    html = _book_html("<em>A </em> <em>Th </em> <em>eory of </em> <em>Th </em> <em>ings</em> , in the "
                      "<em>Th </em> <em>ird</em> edition.")
    assert "A Theory of Things , in the Third edition." in _plain(html)


def test_a_lower_case_th_split_is_joined() -> None:
    html = _book_html("<em>in all </em> <em>th </em> <em>e world</em> again.")
    assert "<em>in all the world</em> again." in html


def test_an_italic_fi_split_at_a_run_joint_is_joined() -> None:
    html = _book_html("See <em>fi </em> <em>gures</em> and <em>signifi </em> <em>cant</em> points.")
    assert "See <em>figures</em> and <em>significant</em> points." in html
    assert _splits(html) == 0


def test_a_plain_fi_split_still_repairs() -> None:
    """STEP 1c's own repair is untouched: a split with no tag in it is mended before formatting."""
    html = _book_html("the fi gures show it.")
    assert "the figures show it." in _plain(html)
    assert _splits(html) == 0


def test_a_plain_th_split_still_repairs() -> None:
    html = _book_html("Th e harbour was quiet.")
    assert "The harbour was quiet." in _plain(html)


# -- what stays as it was -----------------------------------------------------------------------------


def test_two_italic_words_stay_two_words() -> None:
    html = _book_html("<em>The</em> <em>end</em> of it.")
    assert "<em>The end</em> of it." in html


def test_a_word_that_ends_in_th_is_not_the_ligature() -> None:
    """"Macbeth" + "at" is not "Th at": only a "Th" standing alone is the ligature's piece."""
    html = _book_html("<em>Macbeth </em> <em>at </em> <em>Court</em> again.")
    assert "<em>Macbeth at Court</em> again." in html


def test_th_as_a_symbol_keeps_its_space_when_the_pieces_make_no_word() -> None:
    """Thorium's symbol: "Th" + "and" is no word, so the joint is a space."""
    html = _book_html("The <em>Th </em> <em>and U</em> ratio.")
    assert "<em>Th and U</em> ratio." in html


def test_an_abbreviation_keeps_its_point_and_its_space() -> None:
    """A citation of the Summa ("S. Th.") ends its run with a point, not with the ligature, though
    "Th" + "at" would make a word."""
    html = _book_html("The <em>S. Th. </em> <em>at </em> <em>q. 2</em> citation.")
    assert "<em>S. Th. at q. 2</em> citation." in html


def test_a_word_ending_in_fi_keeps_its_space_when_the_pieces_make_no_word() -> None:
    html = _book_html("The <em>Sufi </em> <em>masters</em> taught.")
    assert "<em>Sufi masters</em> taught." in html


def test_the_merge_itself_is_unchanged_elsewhere() -> None:
    """Joints that are not ligature splits become one space, whatever whitespace they had."""
    html = "<p><em>New </em> <em>York</em>,<em>a</em><em>b</em> <em>c</em>\n<em>d</em></p>"
    assert pipeline._merge_italic_runs(html) == "<p><em>New York</em>,<em>a b c d</em></p>"


def test_without_a_dictionary_the_joint_is_a_space(monkeypatch) -> None:
    monkeypatch.setattr(pipeline, "_broken_word_dictionary", lambda: None)
    assert pipeline._merge_italic_runs("<em>Th </em> <em>e Foo</em>") == "<em>Th e Foo</em>"


def test_every_split_the_counter_lists_is_one_word_after_the_merge() -> None:
    """Each "Th" word in LIGATURE_SPLIT_RE, split at an italic joint, comes out whole."""
    words = re.findall(r"\[Tt\]h (\w+)", LIGATURE_SPLIT_RE.pattern)
    assert len(words) == 12
    for word in words:
        html = pipeline._merge_italic_runs(f"<p><em>Th </em> <em>{word} Foo</em></p>")
        assert f"<em>Th{word} Foo</em>" in html, word


# -- both copies of the merge in process_kindle_html --------------------------------------------------


def _pages(split_text: str) -> list[dict]:
    """Three pages of ordinary prose (well over STEP 1d's 200 words), the split on page 2."""
    paragraphs = []
    for page in (1, 2, 3):
        paragraphs.append(marker(page))
        paragraphs += [para(BODY, page) for _ in range(4)]
        if page == 2:
            paragraphs.append(para(split_text, page))
    return paragraphs


def _run_book(tmp_path, monkeypatch, split_text: str, **kwargs) -> tuple[str, list[str]]:
    from pypdf import PdfWriter

    pdf = tmp_path / "book.pdf"
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(width=612, height=792)
    writer.write(pdf)
    paragraphs = _pages(split_text)
    quality = {"score": 95, "recommendation": "accept", "tier_suggestion": 1,
               "details": {"multi_sample": {"problem_regions": [{"position": 0.5}]}}}
    monkeypatch.setattr(pipeline, "extract_bookmarks", lambda *args, **kw: [])
    monkeypatch.setattr(pipeline, "resolve_bookmarks_by_coordinates", lambda *args, **kw: None)
    monkeypatch.setattr(pipeline, "extract_with_pdfminer_html",
                        lambda *args, **kw: (copy.deepcopy(paragraphs), 12.0))
    monkeypatch.setattr(pipeline, "score_text_layer_quality", lambda *args, **kw: quality)
    monkeypatch.setattr(pipeline, "compute_ocr_debris_density", lambda text: 0.0)
    monkeypatch.setattr(pipeline, "extract_text_ocr", MagicMock(side_effect=AssertionError("OCR")))
    messages: list[str] = []
    output = tmp_path / "book.html"
    pipeline.process_kindle_html(str(pdf), str(output), messages.append, no_cache=True,
                                 extract_images=False, skip_footnotes=True, **kwargs)
    return output.read_text(encoding="utf-8"), messages


def test_the_main_path_writes_the_word_whole(tmp_path, monkeypatch) -> None:
    html, _ = _run_book(tmp_path, monkeypatch, "Cited in <em>Th </em> <em>e </em> <em>Foo </em> <em>Report</em> .")
    assert "The Foo Report" in _plain(html)
    assert _splits(html) == 0


def test_the_remediation_path_writes_the_word_whole(tmp_path, monkeypatch) -> None:
    """STEP 3 formats the paragraphs again and runs its own copy of the merge; it must mend the joint too."""
    import local_vlm_ocr

    monkeypatch.setattr(local_vlm_ocr, "remediate_pages_ocr", MagicMock(return_value={
        "pages": {2: "unused"}, "provider": "local", "provider_resolved": {}, "cost_usd": 0}))
    # The page counts as repaired but keeps its paragraphs, so STEP 3 re-formats the same split.
    monkeypatch.setattr(pipeline, "_replace_ocr_pages", lambda paragraphs, pages, body_size, log: [2])
    html, messages = _run_book(tmp_path, monkeypatch, "Cited in <em>Th </em> <em>at </em> <em>Foo</em> .",
                               gemini_remediate=True)
    assert any("Remediated HTML written" in m for m in messages)
    assert "That Foo" in _plain(html)
    assert _splits(html) == 0
