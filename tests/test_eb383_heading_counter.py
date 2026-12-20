"""EB-383 F4: the heading counter counts a heading the extractor writes over two lines.

tools/test_pipeline.extract_baseline_from_html (used by the baseline validator, test_pipeline and
batch_qa's sweep) and test_pipeline.validate_html matched headings without DOTALL, so
"<h1>Chapter 1.<br/>\nThe Watchers</h1>" or "<h2>Chapter 1\n</h2>" was not counted. On master's own
output that hid 52 h1 and 52 h2 in Return of the Gods, the 12 story titles of Sherlock Holmes and both
volume headings of Decline of the West.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))


_TWO_LINE = ('<h1 id="heading_1">Chapter 1.<br/>\nThe Watchers</h1>\n<p>Text.</p>\n'
             '<h2 id="heading_2">Chapter 2</h2>\n<p>More.</p>\n'
             '<h3>A section<br/>\non two lines</h3>\n<p>End.</p>\n')


def test_baseline_counter_counts_headings_across_line_breaks() -> None:
    import test_pipeline
    base = test_pipeline.extract_baseline_from_html(_TWO_LINE)
    assert (base["h1_count"], base["h2_count"], base["h3_count"]) == (1, 1, 1)


def test_sweep_chapter_count_includes_a_two_line_chapter_heading() -> None:
    import batch_qa
    diag = {"structure": {}, "text_quality": {}}
    batch_qa._analyze_html_structure(diag, _TWO_LINE)
    assert diag["structure"]["chapter_count"] == 2
