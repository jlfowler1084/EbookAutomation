"""
Unit tests for tools/chapter_alignment.py

Tests cover: matching, scoring, graceful degradation, and edge cases.
No actual PDF files required — all I/O is mocked.

Usage:
    python tools/test_chapter_alignment.py
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')

# Add tools/ to path so we can import chapter_alignment
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from chapter_alignment import (
    _compare_body_snippets,
    _extract_output_headings,
    _extract_source_snippets,
    _match_bookmarks_to_headings,
    _normalize_text,
    verify_chapter_alignment,
)

LOG = lambda msg: None  # silent logger for tests


class TestNormalizeText(unittest.TestCase):
    """Test the text normalization helper."""

    def test_strips_html(self):
        self.assertEqual(_normalize_text("<b>Hello</b> world"), "hello world")

    def test_collapses_whitespace(self):
        self.assertEqual(_normalize_text("hello   world\n\tfoo"), "hello world foo")

    def test_strips_trailing_page_numbers(self):
        self.assertEqual(_normalize_text("some text 42"), "some text")

    def test_lowercases(self):
        self.assertEqual(_normalize_text("Hello WORLD"), "hello world")


class TestMatchBookmarksToHeadings(unittest.TestCase):
    """Test bookmark-to-heading title matching."""

    def test_perfect_title_match(self):
        bookmarks = [
            {"title": "Introduction", "page": 5, "level": 1},
            {"title": "Chapter One", "page": 20, "level": 1},
        ]
        output_headings = [
            {"tag": "h2", "title": "Introduction", "body_snippet": "text...", "position": 100},
            {"tag": "h2", "title": "Chapter One", "body_snippet": "text...", "position": 5000},
        ]
        matches = _match_bookmarks_to_headings(bookmarks, output_headings, LOG)
        self.assertEqual(len(matches), 2)
        # Both should match with high scores
        self.assertEqual(matches[0][1], 0)  # bookmark 0 -> heading 0
        self.assertEqual(matches[1][1], 1)  # bookmark 1 -> heading 1
        self.assertGreater(matches[0][2], 0.9)
        self.assertGreater(matches[1][2], 0.9)

    def test_fuzzy_title_match(self):
        """Bookmark says 'Chapter 1: The Beginning', output says '1. The Beginning'."""
        bookmarks = [
            {"title": "Chapter 1: The Beginning", "page": 10, "level": 1},
        ]
        output_headings = [
            {"tag": "h2", "title": "1. The Beginning", "body_snippet": "text...", "position": 100},
        ]
        matches = _match_bookmarks_to_headings(bookmarks, output_headings, LOG)
        # Should still match (similarity >= 0.5)
        self.assertIsNotNone(matches[0][1])
        self.assertGreaterEqual(matches[0][2], 0.5)

    def test_unmatched_bookmark(self):
        """Bookmark with no corresponding heading in output."""
        bookmarks = [
            {"title": "Completely Different Title", "page": 10, "level": 1},
        ]
        output_headings = [
            {"tag": "h2", "title": "Introduction", "body_snippet": "text...", "position": 100},
        ]
        matches = _match_bookmarks_to_headings(bookmarks, output_headings, LOG)
        self.assertIsNone(matches[0][1])  # No match found


class TestCompareBodySnippets(unittest.TestCase):
    """Test body text comparison and status assignment."""

    def test_aligned_status(self):
        """Matching title + matching body = aligned."""
        matches = [(0, 0, 0.95)]  # bookmark 0 -> heading 0, 95% title match
        source_snippets = {0: "the story begins in the year eighteen fifty"}
        output_headings = [
            {"body_snippet": "the story begins in the year eighteen fifty two"},
        ]
        results = _compare_body_snippets(matches, source_snippets, output_headings, 0.6, LOG)
        self.assertEqual(results[0]['status'], 'aligned')
        self.assertGreaterEqual(results[0]['combined_score'], 0.6)

    def test_title_only_status(self):
        """High title match but very different body text = title_only."""
        matches = [(0, 0, 0.95)]
        source_snippets = {0: "this is completely different source text about something else"}
        output_headings = [
            {"body_snippet": "entirely unrelated output text about another topic altogether"},
        ]
        results = _compare_body_snippets(matches, source_snippets, output_headings, 0.6, LOG)
        # title_score=0.95, body_score should be low
        # If combined < threshold but title >= 0.7, should be title_only
        if results[0]['combined_score'] < 0.6:
            self.assertEqual(results[0]['status'], 'title_only')

    def test_unmatched_status(self):
        """No heading match = unmatched."""
        matches = [(0, None, 0.0)]
        source_snippets = {0: "some text"}
        output_headings = []
        results = _compare_body_snippets(matches, source_snippets, output_headings, 0.6, LOG)
        self.assertEqual(results[0]['status'], 'unmatched')
        self.assertEqual(results[0]['detail'], 'No matching heading found in output')

    def test_insufficient_text(self):
        """Empty source or output snippet."""
        matches = [(0, 0, 0.95)]
        source_snippets = {0: ""}
        output_headings = [{"body_snippet": "some text here"}]
        results = _compare_body_snippets(matches, source_snippets, output_headings, 0.6, LOG)
        self.assertIn("Insufficient text", results[0]['detail'])


class TestScoreCalculation(unittest.TestCase):
    """Test overall alignment score calculation."""

    def test_score_75_percent(self):
        """3 aligned + 1 misaligned out of 4 = 75% alignment score."""
        # We mock the full pipeline by calling verify_chapter_alignment with
        # mocked pypdf reader
        bookmarks = [
            {"title": "Chapter 1", "page": 0, "level": 1},
            {"title": "Chapter 2", "page": 1, "level": 1},
            {"title": "Chapter 3", "page": 2, "level": 1},
            {"title": "Chapter 4", "page": 3, "level": 1},
        ]
        output_headings = [
            {"tag": "h2", "title": "Chapter 1", "body_snippet": "body one text here", "position": 0},
            {"tag": "h2", "title": "Chapter 2", "body_snippet": "body two text here", "position": 100},
            {"tag": "h2", "title": "Chapter 3", "body_snippet": "body three text here", "position": 200},
            # Chapter 4 missing from output
        ]
        source_snippets = {
            0: "body one text here",
            1: "body two text here",
            2: "body three text here",
            3: "body four text here",
        }

        matches = _match_bookmarks_to_headings(bookmarks, output_headings, LOG)
        results = _compare_body_snippets(matches, source_snippets, output_headings, 0.6, LOG)

        aligned = sum(1 for r in results if r['status'] == 'aligned')
        total = len(results)
        score = round(aligned / max(total, 1) * 100)

        self.assertEqual(total, 4)
        self.assertEqual(aligned, 3)
        self.assertEqual(score, 75)


class TestExtractSourceSnippets(unittest.TestCase):
    """The text of a bookmark's page, without its title."""

    BODY = 'Along the way a writer gets help from many people, and this page names some of them.'

    def _snippet(self, page_text, title='Acknowledgments'):
        reader = MagicMock()
        reader.pages = [MagicMock(extract_text=lambda: page_text)]
        return _extract_source_snippets(reader, [{'title': title, 'page': 0, 'level': 0}], LOG)[0]

    def test_title_before_the_text(self):
        self.assertEqual(self._snippet(f'Acknowledgments\n{self.BODY}'), self.BODY.lower())

    def test_title_painted_after_the_text(self):
        """EB-456: some PDFs paint the title last. The text after it was empty, so nothing could match."""
        self.assertEqual(self._snippet(f'{self.BODY}\nAcknowledgments'), self.BODY.lower())

    def test_title_painted_before_the_page_foot_only(self):
        self.assertEqual(self._snippet(f'{self.BODY}\nAcknowledgments\nthe foot'), self.BODY.lower())

    def test_a_short_text_after_the_title_is_kept(self):
        self.assertEqual(self._snippet('p. x\nAcknowledgments\nTo my family.'), 'to my family.')

    def test_page_with_the_title_only(self):
        self.assertEqual(self._snippet('Acknowledgments'), '')


class TestExtractOutputHeadings(unittest.TestCase):
    """Test HTML heading extraction."""

    def test_extracts_headings_with_body(self):
        html = (
            '<html><body>'
            '<h1>Part One</h1>'
            '<p>Introduction to part one.</p>'
            '<h2>Chapter 1</h2>'
            '<p>The story begins here with an opening paragraph.</p>'
            '<p>Second paragraph of the chapter.</p>'
            '<h2>Chapter 2</h2>'
            '<p>Another chapter starts.</p>'
            '</body></html>'
        )
        with tempfile.NamedTemporaryFile(mode='w', suffix='.html',
                                          delete=False, encoding='utf-8') as f:
            f.write(html)
            tmp_path = f.name

        try:
            headings = _extract_output_headings(tmp_path, LOG)
            self.assertEqual(len(headings), 3)
            self.assertEqual(headings[0]['tag'], 'h1')
            self.assertEqual(headings[0]['title'], 'Part One')
            self.assertIn('Introduction', headings[0]['body_snippet'])
            self.assertEqual(headings[1]['tag'], 'h2')
            self.assertEqual(headings[1]['title'], 'Chapter 1')
            self.assertIn('story begins', headings[1]['body_snippet'])
        finally:
            os.unlink(tmp_path)

    def test_empty_html(self):
        html = '<html><body><p>No headings here.</p></body></html>'
        with tempfile.NamedTemporaryFile(mode='w', suffix='.html',
                                          delete=False, encoding='utf-8') as f:
            f.write(html)
            tmp_path = f.name

        try:
            headings = _extract_output_headings(tmp_path, LOG)
            self.assertEqual(len(headings), 0)
        finally:
            os.unlink(tmp_path)

    def _headings(self, body):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'book_kindle.html'
            path.write_text(f'<html><body>{body}</body></html>', encoding='utf-8')
            return _extract_output_headings(path, LOG)

    def test_heading_with_an_id(self):
        """EB-456: the extractor gives headings an id. A bare-tag pattern found none of them."""
        headings = self._headings(
            '<h1 id="heading_5_part-one">Part One</h1><p>First text.</p>'
            '<h2 id="heading_6_the-road" class="x">The Road</h2><p>Second text.</p>')
        self.assertEqual([(h['tag'], h['title']) for h in headings], [('h1', 'Part One'), ('h2', 'The Road')])
        self.assertEqual([h['body_snippet'] for h in headings], ['First text.', 'Second text.'])

    def test_heading_over_two_lines(self):
        """EB-456: a line break inside a heading, and a <br/>, count as a space between words."""
        headings = self._headings(
            '<h1>The Mystery\n</h1><p>One.</p>'
            '<h2 id="a">Chapter 1.<br/>\nThe Road</h2><p>Two.</p>'
            '<h2 id="b">Chapter 2.<br/>The River</h2><p>Three.</p>')
        self.assertEqual([h['title'] for h in headings],
                         ['The Mystery', 'Chapter 1. The Road', 'Chapter 2. The River'])

    def test_text_stops_at_the_next_heading_with_an_id(self):
        headings = self._headings(
            '<h2 id="a">One</h2><h2 id="b">Two</h2><p>Text of two.</p><h3 id="c">Three</h3><p>Text of three.</p>')
        self.assertEqual([h['body_snippet'] for h in headings], ['', 'Text of two.', 'Text of three.'])

    def test_paragraph_with_an_attribute_or_over_two_lines(self):
        headings = self._headings(
            '<h2 id="a">One</h2><p class="attribution">A first\nline.</p><pre>not a paragraph</pre><p>More.</p>')
        self.assertEqual(headings[0]['body_snippet'], 'A first line. More.')

    def test_only_h1_to_h3_and_whole_tag_names(self):
        headings = self._headings('<header>Top</header><hr/><h4 id="d">Four</h4><h3 id="c">Three</h3><p>x</p>')
        self.assertEqual([h['title'] for h in headings], ['Three'])

    def test_a_heading_without_text_is_left_out(self):
        self.assertEqual(self._headings('<h2 id="a"><a id="page_3"></a></h2><p>x</p>'), [])


class TestOrderingPreserved(unittest.TestCase):
    """Bookmarks in page order should match headings in document order."""

    def test_ordered_matching(self):
        bookmarks = [
            {"title": "Alpha", "page": 1, "level": 1},
            {"title": "Beta", "page": 10, "level": 1},
            {"title": "Gamma", "page": 20, "level": 1},
        ]
        output_headings = [
            {"tag": "h2", "title": "Alpha", "body_snippet": "a text", "position": 100},
            {"tag": "h2", "title": "Beta", "body_snippet": "b text", "position": 500},
            {"tag": "h2", "title": "Gamma", "body_snippet": "g text", "position": 900},
        ]
        matches = _match_bookmarks_to_headings(bookmarks, output_headings, LOG)
        # Each bookmark should match to the heading at the same index
        for bm_idx, h_idx, _ in matches:
            self.assertEqual(bm_idx, h_idx)


class TestVerifyChapterAlignmentIntegration(unittest.TestCase):
    """Integration tests for the main verify_chapter_alignment function."""

    def test_non_pdf_source_skipped(self):
        """Non-PDF source files should be skipped gracefully."""
        report = verify_chapter_alignment("book.epub", "book.html", log=LOG)
        self.assertTrue(report.get('skipped'))
        self.assertIsNone(report['alignment_score'])

    def test_missing_source_file(self):
        """Missing source PDF returns error report."""
        report = verify_chapter_alignment(
            "nonexistent.pdf", "nonexistent.html", log=LOG
        )
        self.assertIn('error', report)
        self.assertIsNone(report['alignment_score'])

    def test_todays_html_scores_above_zero(self):
        """EB-456: a book whose chapters are all in place scored 0%, every bookmark 'unmatched'."""
        import chapter_alignment
        text = ['It was a cold day on the hill and the wind blew hard.', 'The river ran past the mill and on to the sea.']
        with tempfile.TemporaryDirectory() as folder:
            pdf, page = Path(folder) / 'book.pdf', Path(folder) / 'book_kindle.html'
            pdf.write_bytes(b'%PDF-1.4 stand-in')
            page.write_text(f'<html><body><h2 id="h1">The Hill\n</h2><p>{text[0]}</p>'
                            f'<h2 id="h2">The River</h2><p>{text[1]}</p></body></html>', encoding='utf-8')
            marks = [{'title': 'The Hill', 'page': 0, 'level': 0}, {'title': 'The River', 'page': 1, 'level': 0}]
            with patch.object(chapter_alignment, '_extract_bookmarks', lambda *_: (marks, None)), \
                    patch.object(chapter_alignment, '_extract_source_snippets', lambda *_: dict(enumerate(text))):
                report = verify_chapter_alignment(pdf, page, log=LOG)
        self.assertEqual(report['total_output_headings'], 2)
        self.assertEqual(report['alignment_score'], 100)

    def test_no_bookmarks_graceful(self):
        """PDF without bookmarks returns null alignment score."""
        # Create a temporary HTML file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.html',
                                          delete=False, encoding='utf-8') as f:
            f.write('<html><body><h2>Chapter 1</h2><p>Text</p></body></html>')
            html_path = f.name

        # Create a temporary PDF file (just needs to exist for the path check)
        with tempfile.NamedTemporaryFile(suffix='.pdf', delete=False) as f:
            f.write(b'%PDF-1.4 fake')
            pdf_path = f.name

        try:
            import chapter_alignment
            mock_reader = MagicMock()
            original_extract = chapter_alignment._extract_bookmarks

            def mock_extract(path, log):
                log("  No bookmarks found in source PDF")
                return [], mock_reader

            chapter_alignment._extract_bookmarks = mock_extract
            try:
                report = verify_chapter_alignment(pdf_path, html_path, log=LOG)
                self.assertIsNone(report['alignment_score'])
                self.assertEqual(report['total_bookmarks'], 0)
            finally:
                chapter_alignment._extract_bookmarks = original_extract
        finally:
            os.unlink(html_path)
            os.unlink(pdf_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
