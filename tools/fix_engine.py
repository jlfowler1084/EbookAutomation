#!/usr/bin/env python3
"""fix_engine.py -- Rule-based text fixes for ebook conversion pipeline.

Applies deterministic corrections to intermediate TXT/HTML files between
text extraction and Calibre conversion. Each fix is logged and can be
recorded in the pattern database for learning.

Usage:
    # Apply all applicable fixes to an intermediate file
    python tools/fix_engine.py --input temp_kindle.txt --vqa-report report.json

    # Apply specific fix categories only
    python tools/fix_engine.py --input temp_kindle.txt --fixes whitespace,punctuation

    # Dry run -- show what would be fixed without modifying the file
    python tools/fix_engine.py --input temp_kindle.txt --dry-run

    # Called from PowerShell (typical):
    python tools/fix_engine.py --input "$tempTxt" --vqa-report "$vqaReport" --output "$fixedTxt"
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')


# ---------------------------------------------------------------------------
# Index detection constants
# ---------------------------------------------------------------------------

_BIBLE_BOOKS = {
    # Old Testament
    'genesis', 'exodus', 'leviticus', 'numbers', 'deuteronomy',
    'joshua', 'judges', 'ruth', '1 samuel', '2 samuel',
    '1 kings', '2 kings', '1 chronicles', '2 chronicles',
    'ezra', 'nehemiah', 'esther', 'job', 'psalms', 'psalm',
    'proverbs', 'ecclesiastes', 'song of solomon', 'isaiah',
    'jeremiah', 'lamentations', 'ezekiel', 'daniel', 'hosea',
    'joel', 'amos', 'obadiah', 'jonah', 'micah', 'nahum',
    'habakkuk', 'zephaniah', 'haggai', 'zechariah', 'malachi',
    # New Testament
    'matthew', 'mark', 'luke', 'john', 'acts', 'romans',
    '1 corinthians', '2 corinthians', 'galatians', 'ephesians',
    'philippians', 'colossians', '1 thessalonians', '2 thessalonians',
    '1 timothy', '2 timothy', 'titus', 'philemon', 'hebrews',
    'james', '1 peter', '2 peter', '1 john', '2 john', '3 john',
    'jude', 'revelation',
    # Common abbreviations
    'gen', 'exod', 'lev', 'num', 'deut', 'josh', 'judg',
    'sam', 'kgs', 'chr', 'neh', 'esth', 'ps', 'prov', 'eccl',
    'isa', 'jer', 'lam', 'ezek', 'dan', 'hos', 'mic', 'nah',
    'hab', 'zeph', 'hag', 'zech', 'mal', 'matt', 'mk', 'lk',
    'rom', 'cor', 'gal', 'eph', 'phil', 'col', 'thess', 'tim',
    'heb', 'jas', 'pet', 'rev',
    # Apocryphal / Deuterocanonical
    'tobit', 'judith', 'wisdom', 'sirach', 'baruch',
    '1 maccabees', '2 maccabees', '1 enoch', '2 enoch',
    '2 baruch', '3 baruch', '4 ezra', 'jubilees',
    '1 esdras', '2 esdras', 'susanna', 'bel',
    # Dead Sea Scrolls
    '1qs', '1qm', '1qh', '4qmmt', '11qtemple', 'cd',
    # Ancient authors / sources
    'josephus', 'philo', 'pliny', 'tacitus', 'eusebius',
    'origen', 'jerome', 'augustine', 'tertullian', 'clement',
    'irenaeus', 'athanasius', 'chrysostom',
}

_INDEX_HEADING_RE = re.compile(
    r'(?:index|scripture|biblical|references|sources|concordance)',
    re.IGNORECASE
)

# Matches verse references like 1:3, 12.14-17, 3:5-6
_VERSE_REF_RE = re.compile(
    r'\d{1,3}[.:]\d{1,3}(?:\s*[-\u2013\u2014]\s*\d{1,3})?'
)

# Matches subject index entries: "Capitalized word(s), page_numbers..."
# Lenient ending — fragmented entries may end with comma, dash, or digit
_SUBJECT_ENTRY_RE = re.compile(
    r'^[A-Z][a-zA-Z\s\'-]{2,},\s*\d'
)


# A paragraph of the HTML; not <pre>, which begins with the same letters
_PARAGRAPH_RE = re.compile(r'(<p(?:\s[^>]*)?>)(.*?)</p>', re.DOTALL)

# What may stand between two pieces of one line: white space and the marks of the pages (EB-514)
_ONLY_PAGE_MARKS_RE = re.compile(r'(?:\s|<a id="page_[^"]*"></a>)*')

# The anchor of a note, which its reference in the text links to
_NOTE_ANCHOR_RE = re.compile(r'\bid="(?:endnote|footnote)_')

# A line that stops behind a figure, or in the middle of a word: "325-", "cam-", "Pan-"
_CUT_FIGURE_RE = re.compile(r'\d\s*[-\u2013\u2014]$')
_CUT_WORD_RE = re.compile(r'([^\W\d_])[^\W\d_]*[-\u2013\u2014]$')

# A line with a number of its own: a verse, a contents line, a note without a full stop ("26 The river"), and a note
# with one ("12. See Baker"), which looks like a page number at the end of an entry ("184. See also Mills")
_OWN_NUMBER_RE = re.compile(r'\d+\s+["\'(\[\u201c\u2018]?[^\W\d_]')
_NOTE_NUMBER_RE = re.compile(r'\d{1,3}\.\s+\S')

# Blocks that no step may touch: in code every space counts (EB-514)
_KEPT_BLOCK_RE = re.compile(r'<(pre|script|style)\b.*?</\1>', re.DOTALL | re.IGNORECASE)


# Words that a name like ".psd1" follows with a space, where a file's own name has a stray one ("manage .py") (EB-515)
_BEFORE_A_NAME_RE = re.compile(
    r'(?:[,;:)"\u201d\u2019]|(?<!\S)[-/]\w+|(?<![^\s>("\u201c\u2018])(?:an?|the|this|that|these|those|my|your|his|her|its|our|their|in|into'
    r'|inside|of|to|for|from|with|within|without|on|by|as|at|and|or|any|each|every|no|not|all|some|most|is|are))$',
    re.IGNORECASE)


# ---------------------------------------------------------------------------
# Fix passes -- each returns (modified_text, fix_count)
# ---------------------------------------------------------------------------

def _own_stop(before, after):
    """Whether the mark that ``after`` begins with belongs to the word or figure behind it (EB-515): ".NET", "the .psd1 file",
    "a .22", "!=". ``before`` ends where the space before the mark begins; tags in it do not count."""
    if after.startswith('!'):
        return after.startswith('!=')
    before = re.sub(r'^[^<>]*>|<[^>]*>', '', before)
    if re.search(r'(?:^|[\s.])\.$', before):      # a row of dots
        return False
    if re.match(r'\.\d', after):
        return not before[-1:].isdigit()
    if re.match(r'\.[A-Z]{3}', after):
        return True
    return bool(re.match(r'\.[a-z]', after) and _BEFORE_A_NAME_RE.search(before))


def fix_whitespace(text, log):
    """Whitespace normalization."""
    fixes = 0

    # Collapse runs of 3+ spaces to single space
    text, n = re.subn(r' {3,}', ' ', text)
    fixes += n

    # Remove spaces immediately before punctuation: . , ; : ! ?
    stray = 0

    def close_up(mark):
        nonlocal stray
        if mark[1] in '.!' and _own_stop(text[max(0, mark.start() - 60):mark.start()], text[mark.end() - 1:mark.end() + 3]):
            return mark[0]
        stray += 1
        return mark[1]
    text = re.sub(r' +([.,;:!?])', close_up, text)
    fixes += stray

    # Collapse runs of 3+ blank lines to 2 blank lines
    text, n = re.subn(r'\n{4,}', '\n\n\n', text)
    fixes += n

    # Strip trailing whitespace from each line
    lines = text.split('\n')
    stripped_count = 0
    for i, line in enumerate(lines):
        stripped = line.rstrip()
        if stripped != line:
            lines[i] = stripped
            stripped_count += 1
    if stripped_count:
        text = '\n'.join(lines)
        fixes += stripped_count

    # Replace tabs with single space
    text, n = re.subn(r'\t', ' ', text)
    fixes += n

    if fixes:
        log(f"  [fix] whitespace: {fixes} corrections")
    return text, fixes


def fix_smart_quotes(text, log):
    """ASCII to Unicode quote conversion for TXT intermediates."""
    fixes = 0

    # Opening double quotes: after whitespace/line-start/paren, before word char
    # Use non-lookbehind approach for Python 3.8 compat (variable-width lookbehind unsupported)
    text, n = re.subn(
        r'(^|[\s(])"(?=\w)', lambda m: m.group(1) + '\u201c', text,
        flags=re.MULTILINE
    )
    fixes += n

    # Closing double quotes: after word char/punctuation, before whitespace/line-end/paren
    text, n = re.subn(
        r'(?<=[\w.,;:!?])"(?=[\s.,;:!?)]|$)', '\u201d', text,
        flags=re.MULTILINE
    )
    fixes += n

    # Remaining unmatched quotes at start of line (opening)
    text, n = re.subn(r'^"(?=\w)', '\u201c', text, flags=re.MULTILINE)
    fixes += n

    # Apostrophes inside words: word char + ' + word char
    text, n = re.subn(r"(?<=\w)'(?=\w)", '\u2019', text)
    fixes += n

    # Opening single quotes: after whitespace/paren, before word
    text, n = re.subn(
        r"(^|[\s(])'(?=\w)", lambda m: m.group(1) + '\u2018', text,
        flags=re.MULTILINE
    )
    fixes += n

    # Closing single quotes: after word, before whitespace/punct
    text, n = re.subn(
        r"(?<=\w)'(?=[\s.,;:!?]|$)", '\u2019', text, flags=re.MULTILINE
    )
    fixes += n

    if fixes:
        log(f"  [fix] smart_quotes: {fixes} replacements")
    return text, fixes


_HEADING_PATTERNS = re.compile(
    r'^(CHAPTER|PART|INTRODUCTION|CONCLUSION|APPENDIX|EPILOGUE|PROLOGUE|'
    r'PREFACE|FOREWORD|AFTERWORD|ACKNOWLEDGMENT|BIBLIOGRAPHY|GLOSSARY|INDEX)'
    r'(\s+[IVXLCDM\d]+)?(\s*[.:\-].*)?$',
    re.IGNORECASE
)


def fix_heading_formatting(text, log, file_type='txt'):
    """Heading tag normalization."""
    fixes = 0

    if file_type == 'txt':
        lines = text.split('\n')
        new_lines = []
        i = 0
        while i < len(lines):
            line = lines[i]

            # Strip duplicate headings: same heading text appears twice consecutively
            if (i + 1 < len(lines)
                    and line.strip()
                    and line.strip() == lines[i + 1].strip()
                    and (line.strip().startswith('#') or line.strip().isupper())):
                new_lines.append(line)
                i += 2  # skip the duplicate
                fixes += 1
                continue

            # Ensure # and ## headings have blank line before and after
            if line.strip().startswith('#'):
                # Blank line before (if previous line is non-empty and not blank)
                if new_lines and new_lines[-1].strip():
                    new_lines.append('')
                    fixes += 1
                new_lines.append(line)
                # Blank line after (if next line is non-empty)
                if i + 1 < len(lines) and lines[i + 1].strip():
                    new_lines.append('')
                    fixes += 1
                i += 1
                continue

            # Fix headings that lost their # prefix: ALL CAPS, short, between
            # blank lines, matching common heading patterns
            stripped = line.strip()
            if (stripped
                    and stripped.isupper()
                    and len(stripped) < 80
                    and _HEADING_PATTERNS.match(stripped)):
                prev_blank = (not new_lines or not new_lines[-1].strip())
                next_blank = (i + 1 >= len(lines) or not lines[i + 1].strip())
                if prev_blank and next_blank:
                    new_lines.append(f'## {stripped}')
                    fixes += 1
                    i += 1
                    continue

            new_lines.append(line)
            i += 1

        text = '\n'.join(new_lines)
    else:
        # HTML: ensure <h1>/<h2> tags have paragraph breaks around them
        text, n = re.subn(
            r'(?<!</p>)(<h[1-6][^>]*>)', r'\n\1', text
        )
        fixes += n
        text, n = re.subn(
            r'(</h[1-6]>)(?!\s*<)', r'\1\n', text
        )
        fixes += n

    if fixes:
        log(f"  [fix] heading_formatting: {fixes} corrections")
    return text, fixes


def fix_paragraph_spacing(text, log, file_type='txt'):
    """Paragraph structure cleanup."""
    fixes = 0

    if file_type == 'txt':
        # Merge lines that are clearly continuations: start with lowercase,
        # previous line doesn't end with terminal punctuation or heading marker
        lines = text.split('\n')
        merged_lines = []
        i = 0
        while i < len(lines):
            line = lines[i]
            # Check if this line should be merged with previous
            if (merged_lines
                    and line.strip()
                    and line.strip()[0].islower()
                    and merged_lines[-1].strip()
                    and not merged_lines[-1].strip().startswith('#')
                    and merged_lines[-1].strip()[-1] not in '.!?:;"\u201d'):
                # Merge with previous line
                merged_lines[-1] = merged_lines[-1].rstrip() + ' ' + line.strip()
                fixes += 1
            else:
                merged_lines.append(line)
            i += 1

        # Normalize paragraph spacing: collapse 3+ blank lines to 1 blank line
        # (whitespace pass already handles 4+; this handles exactly 3 blank lines
        # between paragraphs -> 1 blank line)
        text = '\n'.join(merged_lines)
    else:
        # HTML: remove empty <p></p> tags
        text, n = re.subn(r'<p>\s*</p>', '', text)
        fixes += n

    if fixes:
        log(f"  [fix] paragraph_spacing: {fixes} corrections")
    return text, fixes


def fix_orphan_fragments(text, log):
    """Remove extraction artifacts."""
    fixes = 0
    lines = text.split('\n')
    cleaned = []

    for i, line in enumerate(lines):
        stripped = line.strip()

        # Strip standalone single-character artifact lines
        if stripped in (')', ']', ',', '.', '-', '\u2013', '\u2014', '(', '['):
            # Check that it's isolated (prev and next lines are blank or content)
            prev_blank = (i == 0 or not lines[i - 1].strip())
            next_blank = (i + 1 >= len(lines) or not lines[i + 1].strip())
            if prev_blank or next_blank:
                fixes += 1
                continue

        # Merge orphaned short fragments (< 5 chars) into previous paragraph
        if (stripped
                and len(stripped) < 5
                and cleaned
                and cleaned[-1].strip()
                and not stripped.startswith('#')
                and not stripped[0].isupper()
                and i > 0
                and lines[i - 1].strip()):
            # Looks like a fragment of the previous line
            cleaned[-1] = cleaned[-1].rstrip() + ' ' + stripped
            fixes += 1
            continue

        cleaned.append(line)

    text = '\n'.join(cleaned)

    if fixes:
        log(f"  [fix] orphan_fragments: {fixes} removals/merges")
    return text, fixes


def _has_index_content(paragraphs, start_idx):
    """Check if paragraphs starting at start_idx contain index-like content."""
    sample = paragraphs[start_idx:start_idx + 15]
    if not sample:
        return False

    ref_hits = 0
    book_hits = 0
    subject_hits = 0
    numeric_fragments = 0
    for p in sample:
        stripped = p.strip()
        if not stripped:
            continue
        if _VERSE_REF_RE.search(stripped):
            ref_hits += 1
        # Check if line starts with a bible book name or known source
        lower = stripped.lower()
        first_words = ' '.join(lower.split()[:3])
        if any(first_words.startswith(book) for book in _BIBLE_BOOKS):
            book_hits += 1
        # Check for subject index entries (Capitalized term, page numbers)
        if _SUBJECT_ENTRY_RE.match(stripped):
            subject_hits += 1
        # Short numeric-only fragments indicate fragmented index entries
        if re.match(r'^[\d.\-\u2013\u2014,\s]{1,8}$', stripped):
            numeric_fragments += 1

    non_empty = max(1, sum(1 for p in sample if p.strip()))
    # Scripture index: 30%+ have verse refs OR 20%+ start with book names
    # Subject index: 20%+ match subject entry pattern
    # High numeric fragment density also indicates a fragmented index
    return (ref_hits >= non_empty * 0.3
            or book_hits >= non_empty * 0.2
            or subject_hits >= non_empty * 0.2
            or (subject_hits >= 1 and numeric_fragments >= non_empty * 0.2))


def _index_start(paragraphs, log):
    """Number of the first paragraph behind the heading of an index, or None. Only the last 60% of the book is looked at."""
    for i in range(int(len(paragraphs) * 0.4), len(paragraphs) - 1):
        if _INDEX_HEADING_RE.search(paragraphs[i]) and _has_index_content(paragraphs, i + 1):
            log(f"  [fix] index_fragments: detected index region at paragraph {i} ({i}/{len(paragraphs)})")
            return i + 1
    return None


def _joint(before, line):
    """What stands between two paragraphs that are one line cut in two: a space, or nothing in the middle of a word or a
    range of pages. None when the second is a line of its own (EB-514). Both without tags.

    Only a line that stops short goes on: at a comma, with more page numbers or a year, or at a hyphen or dash behind a
    word or a figure. That the line before holds a verse reference says nothing: it joined 2,227 notes, contents lines
    and lines of an index of verses in the 50 kit books, nearly all wrongly.
    """
    if not before or not line:
        return None
    if before[-1] == ',':
        # The end of a list of page numbers goes on with one also where "See also" stands behind it.
        own = _OWN_NUMBER_RE.match(line) or (_NOTE_NUMBER_RE.match(line) and not before[-2:-1].isdigit())
        return ' ' if re.match(r'\d', line) and len(line) < 40 and not own else None
    if _CUT_FIGURE_RE.search(before):
        return '' if re.match(r'\d', line) else None
    word = _CUT_WORD_RE.search(before)
    if word and (line[0].islower() or (before[-1] == '-' and word[1].isupper() and line[0].isupper())):
        return ''
    return None


def fix_index_fragments(text, log):
    """Put the pieces of index entries and book titles back together that stand as paragraphs of their own.

    Works from the heading of the first index to the end of the book (_index_start); _joint decides.
    """
    is_html = '<p>' in text or '<p ' in text
    text, fixes = (_fix_index_fragments_html if is_html else _fix_index_fragments_txt)(text, log)
    if fixes:
        log(f"  [fix] index_fragments: {fixes} fragments reassembled")
    return text, fixes


def _fix_index_fragments_txt(text, log):
    """Index fragments of a TXT, whose paragraphs stand between blank lines."""
    paragraphs = text.split('\n\n')
    start = _index_start(paragraphs, log)
    if start is None:
        return text, 0

    out = paragraphs[:start + 1]
    for paragraph in paragraphs[start + 1:]:
        before, line = out[-1].strip(), paragraph.strip()
        joint = None if before.startswith('#') else _joint(before, line)
        if joint is None:
            out.append(paragraph)
        else:
            out[-1] = out[-1].rstrip() + joint + line
    return '\n\n'.join(out), len(paragraphs) - len(out)


def _fix_index_fragments_html(text, log):
    """Index fragments of an HTML. The tags of both pieces stay, and a paragraph with a note's anchor stays one (EB-514)."""
    found = list(_PARAGRAPH_RE.finditer(text))
    plain = [re.sub(r'<[^>]+>', '', m[2]).strip() for m in found]
    start = _index_start(plain, log)
    if start is None:
        return text, 0

    out = [text[:found[start].end() - len('</p>')]]  # up to the end of the paragraph that may go on
    behind, before, fixes = '</p>', plain[start], 0  # what stands behind that paragraph so far, and its text
    for last, this, line in zip(found[start:], found[start + 1:], plain[start + 1:]):
        between = text[last.end():this.start()]
        joint = _joint(before, line) if _ONLY_PAGE_MARKS_RE.fullmatch(between) and not _NOTE_ANCHOR_RE.search(this[2]) else None
        if joint is None:
            out += [behind, between, this[1], this[2]]
            behind, before = '</p>', line
        else:
            out[-1] = out[-1].rstrip()
            out += [joint, this[2].lstrip()]
            behind, before = behind + between, before + joint + line
            fixes += 1
    return ''.join(out) + behind + text[found[-1].end():], fixes


def fix_vqa_targeted(text, log, vqa_report):
    """VQA-guided fixes based on top_issues from a previous VQA report."""
    if not vqa_report:
        return text, 0

    fixes = 0
    top_issues = vqa_report.get('top_issues', [])
    category_scores = vqa_report.get('category_scores', {})

    for issue in top_issues:
        cat = issue.get('category', '')
        desc = (issue.get('description', '') or '').lower()

        # text_integrity + spaces before punctuation -> already handled by whitespace
        if cat == 'text_integrity' and 'space' in desc and 'punctuation' in desc:
            log(f"  [fix] vqa_targeted: text_integrity/spacing handled by whitespace pass")
            fixes += 1

        # heading_formatting + unstyled -> scan for heading patterns and inject ##
        if cat == 'heading_formatting' and ('unstyled' in desc or 'missing' in desc):
            lines = text.split('\n')
            heading_fixes = 0
            for j, line in enumerate(lines):
                stripped = line.strip()
                if (stripped
                        and not stripped.startswith('#')
                        and stripped.isupper()
                        and len(stripped) < 80
                        and _HEADING_PATTERNS.match(stripped)):
                    lines[j] = f'## {stripped}'
                    heading_fixes += 1
            if heading_fixes:
                text = '\n'.join(lines)
                fixes += heading_fixes
                log(f"  [fix] vqa_targeted: injected {heading_fixes} heading markers")

        # paragraph_flow + split mid-sentence -> merge broken paragraphs
        if cat == 'paragraph_flow' and ('split' in desc or 'break' in desc):
            lines = text.split('\n')
            merged = []
            merge_count = 0
            for j, line in enumerate(lines):
                if (merged
                        and line.strip()
                        and line.strip()[0].islower()
                        and merged[-1].strip()
                        and not merged[-1].strip().startswith('#')
                        and merged[-1].strip()[-1] not in '.!?:;"\u201d'):
                    merged[-1] = merged[-1].rstrip() + ' ' + line.strip()
                    merge_count += 1
                else:
                    merged.append(line)
            if merge_count:
                text = '\n'.join(merged)
                fixes += merge_count
                log(f"  [fix] vqa_targeted: merged {merge_count} split paragraphs")

        # toc_navigation + missing anchors -> inject anchors for endnote patterns
        if cat == 'toc_navigation' and 'anchor' in desc:
            # Only for HTML files
            anchor_count = 0
            for m in re.finditer(r'(?<!\bid=["\'])(\bnote\s*(\d+))', text, re.IGNORECASE):
                note_num = m.group(2)
                anchor = f'<a id="note{note_num}"></a>'
                if anchor not in text:
                    text = text.replace(m.group(0), anchor + m.group(0), 1)
                    anchor_count += 1
                    if anchor_count >= 50:  # safety cap
                        break
            if anchor_count:
                fixes += anchor_count
                log(f"  [fix] vqa_targeted: injected {anchor_count} note anchors")

    if fixes:
        log(f"  [fix] vqa_targeted: {fixes} total targeted fixes")
    return text, fixes


# ---------------------------------------------------------------------------
# Main interface
# ---------------------------------------------------------------------------

def _take_out(text):
    """The text with a comment in the place of each block that no step may touch, and those blocks (EB-514)."""
    kept = []

    def mark(block):
        kept.append(block[0])
        return f'<!--fix_engine {len(kept) - 1}-->'
    return _KEPT_BLOCK_RE.sub(mark, text), kept


def _put_back(text, kept):
    """The text with the blocks of _take_out in their places again."""
    return re.sub(r'<!--fix_engine (\d+)-->', lambda mark: kept[int(mark[1])], text)


ALL_FIX_CATEGORIES = [
    'whitespace', 'smart_quotes', 'heading_formatting',
    'paragraph_spacing', 'orphan_fragments', 'index_fragments',
    'vqa_targeted',
]


def apply_fixes(input_path, output_path=None, vqa_report_path=None,
                fix_categories=None, dry_run=False, log=None):
    """Apply all applicable fixes to an intermediate text/HTML file.

    Args:
        input_path: Path to the intermediate TXT or HTML file
        output_path: Where to write the fixed file (default: overwrite input)
        vqa_report_path: Path to _visual_qa_report.json from previous iteration
        fix_categories: List of specific categories to run (default: all)
        dry_run: If True, report what would be fixed without modifying
        log: Logging function (default: print to stderr)

    Returns:
        dict with:
            total_fixes: int
            fixes_by_category: dict
            issues_addressed: list
            file_modified: bool
    """
    if log is None:
        log = lambda msg: print(msg, file=sys.stderr)

    input_path = Path(input_path)
    if not input_path.exists():
        log(f"  [fix] ERROR: input file not found: {input_path}")
        return {
            'total_fixes': 0,
            'fixes_by_category': {},
            'issues_addressed': [],
            'file_modified': False,
        }

    # Determine file type
    file_type = 'html' if input_path.suffix.lower() == '.html' else 'txt'

    # Read the file
    text = input_path.read_text(encoding='utf-8', errors='replace')
    original_text = text

    # Load VQA report if provided
    vqa_report = None
    issues_addressed = []
    if vqa_report_path:
        vqa_path = Path(vqa_report_path)
        if vqa_path.exists():
            try:
                vqa_report = json.loads(vqa_path.read_text(encoding='utf-8'))
                issues_addressed = [
                    i.get('category', 'unknown')
                    for i in vqa_report.get('top_issues', [])
                ]
                log(f"  [fix] Loaded VQA report with {len(issues_addressed)} top issues")
            except (json.JSONDecodeError, KeyError) as e:
                log(f"  [fix] Could not parse VQA report: {e}")
        else:
            log(f"  [fix] VQA report not found: {vqa_path}")

    # Determine which categories to run
    if fix_categories:
        categories = [c.strip() for c in fix_categories if c.strip() in ALL_FIX_CATEGORIES]
    else:
        categories = list(ALL_FIX_CATEGORIES)

    # Run fix passes
    fixes_by_category = {}
    kept = []
    if file_type == 'html':
        text, kept = _take_out(text)

    if 'whitespace' in categories:
        text, count = fix_whitespace(text, log)
        if count:
            fixes_by_category['whitespace'] = count

    if 'smart_quotes' in categories and file_type == 'txt':
        text, count = fix_smart_quotes(text, log)
        if count:
            fixes_by_category['smart_quotes'] = count

    if 'heading_formatting' in categories:
        text, count = fix_heading_formatting(text, log, file_type)
        if count:
            fixes_by_category['heading_formatting'] = count

    if 'paragraph_spacing' in categories:
        text, count = fix_paragraph_spacing(text, log, file_type)
        if count:
            fixes_by_category['paragraph_spacing'] = count

    if 'orphan_fragments' in categories:
        text, count = fix_orphan_fragments(text, log)
        if count:
            fixes_by_category['orphan_fragments'] = count

    if 'index_fragments' in categories:
        text, count = fix_index_fragments(text, log)
        if count:
            fixes_by_category['index_fragments'] = count

    if 'vqa_targeted' in categories and vqa_report:
        text, count = fix_vqa_targeted(text, log, vqa_report)
        if count:
            fixes_by_category['vqa_targeted'] = count

    text = _put_back(text, kept)
    total_fixes = sum(fixes_by_category.values())
    file_modified = text != original_text

    if dry_run:
        log(f"  [fix] DRY RUN: would apply {total_fixes} fixes across {len(fixes_by_category)} categories")
    elif file_modified:
        out = Path(output_path) if output_path else input_path
        out.write_text(text, encoding='utf-8')
        log(f"  [fix] Written {total_fixes} fixes to {out}")
    else:
        log(f"  [fix] No changes needed")

    return {
        'total_fixes': total_fixes,
        'fixes_by_category': fixes_by_category,
        'issues_addressed': issues_addressed,
        'file_modified': file_modified and not dry_run,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Rule-based text fixes for ebook conversion"
    )
    parser.add_argument("--input", required=True,
                        help="Path to intermediate TXT/HTML file")
    parser.add_argument("--output", default=None,
                        help="Output path (default: overwrite input)")
    parser.add_argument("--vqa-report", default=None,
                        help="Path to VQA report JSON from previous iteration")
    parser.add_argument("--fixes", default=None,
                        help="Comma-separated list of fix categories to apply")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would be fixed without modifying")
    parser.add_argument("--verbose", action="store_true",
                        help="Detailed logging")

    args = parser.parse_args()

    fix_categories = None
    if args.fixes:
        fix_categories = [c.strip() for c in args.fixes.split(',')]

    def log(msg):
        print(msg, file=sys.stderr)

    result = apply_fixes(
        input_path=args.input,
        output_path=args.output,
        vqa_report_path=args.vqa_report,
        fix_categories=fix_categories,
        dry_run=args.dry_run,
        log=log,
    )

    # JSON summary to stdout (for PowerShell to parse)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
