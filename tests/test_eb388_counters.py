"""EB-388: the double-space and ligature-split counters count what a reader sees.

The counters in test_pipeline feed the baselines, scan-bench and batch_qa's DOUBLE_SPACES and
LIGATURE_SPLITS_HIGH flags. They read text taken out of the HTML, and took it out two wrong ways:

- Double spaces: tags were removed with nothing, so ``word <sup>1 </sup> next`` read as two spaces
  (one each side of ``</sup>``), and the CSS in ``<head>`` was counted as well. A reader sees one
  space there (Hinman: 35 such pairs, no real double space). Now a run of spaces counts only inside
  one text node of the body, outside ``<pre>``.
- Ligature splits: tags became spaces, so ``Th<em>e`` read as "Th e" (Codex Magica: 4 of its 5).
  Now inline tags (em, strong, sup, a, ...) are removed with nothing and every other tag (p, h2,
  br, ...) becomes a space, so a split a reader can see, ``<em>Th</em> <em>ese</em>``, still counts.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from test_pipeline import (  # noqa: E402
    count_double_spaces,
    count_ligature_splits,
    extract_baseline_from_html,
    validate_html,
)

CSS = "<style>\np {\n  margin: 0;\n  text-indent: 1.5em;\n}\n</style>"


def doc(body: str, head: str = "") -> str:
    return f"<html><head><title>T</title>{head}</head><body>\n{body}\n</body></html>"


class TestDoubleSpaces:
    def test_space_each_side_of_an_inline_tag_is_not_counted(self):
        html = doc("<p>word <sup>1 </sup> next, and <em>more </em> words</p>")
        assert count_double_spaces(html) == 0
        assert extract_baseline_from_html(html)["double_spaces"] == 0

    def test_literal_double_space_in_the_text_is_counted(self):
        assert count_double_spaces(doc("<p>an  EPUB keeps  its spaces</p>")) == 2

    def test_run_of_four_spaces_counts_two_as_before(self):
        assert count_double_spaces(doc("<p>a    b</p>")) == 2

    def test_double_space_inside_an_inline_tag_is_counted(self):
        assert count_double_spaces(doc("<p>a <em>b  c</em> d</p>")) == 1

    def test_indentation_after_a_line_break_is_not_counted(self):
        # An EPUB's HTML wraps long lines and indents the next one; a reader sees one space.
        html = doc("<div>\n    This eBook is for the use of anyone anywhere\n    in the world</div>")
        assert count_double_spaces(html) == 0

    def test_double_space_after_a_wrapped_line_is_still_counted(self):
        assert count_double_spaces(doc("<p>the floor on\nwhich  we were</p>")) == 1

    def test_code_in_pre_is_not_counted(self):
        html = doc("<pre>def f():\n    return  1</pre>\n<p>one  two</p>")
        assert count_double_spaces(html) == 1

    def test_css_in_head_is_not_counted(self):
        assert count_double_spaces(doc("<p>plain text</p>", head=CSS)) == 0

    def test_document_without_a_body_is_counted_whole(self):
        assert count_double_spaces("<p>one  two</p>") == 1

    def test_validate_html_uses_the_same_count(self):
        html = doc("<p>word <sup>1 </sup> next</p>", head=CSS)
        passes, failures = validate_html(html, {"max_double_spaces": 0})
        assert failures == []
        assert any(p.startswith("max_double_spaces") for p in passes)


class TestLigatureSplits:
    def test_word_split_by_an_inline_tag_is_not_counted(self):
        html = doc("<p>Th<em>e</em> end of <strong>th</strong>ese days</p>")
        assert count_ligature_splits(html) == 0
        assert extract_baseline_from_html(html)["ligature_splits_remaining"] == 0

    def test_split_a_reader_sees_across_inline_tags_still_counts(self):
        html = doc("<p><em>Th</em> <em>ese</em> words, and Th <em>ey</em> said</p>")
        assert count_ligature_splits(html) == 2

    def test_plain_split_counts(self):
        assert count_ligature_splits(doc("<p>Th e end of a fi ne day</p>")) == 2

    def test_block_tag_still_separates_words(self):
        # A paragraph break inside a word is a split a reader sees.
        assert count_ligature_splits(doc("<p>Th</p>\n<p>ese words</p>")) == 1

    def test_title_in_head_is_not_counted(self):
        html = "<html><head><title>Th e Title</title></head><body><p>The end</p></body></html>"
        assert count_ligature_splits(html) == 0

    def test_validate_html_uses_the_same_count(self):
        passes, failures = validate_html(doc("<p>Th<em>e</em> end</p>"), {"max_ligature_splits": 0})
        assert failures == []
        assert any(p.startswith("max_ligature_splits") for p in passes)
