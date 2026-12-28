#!/usr/bin/env python3
"""
TTS Text Extraction Engine (formerly pdf_to_balabolka.py — renamed EB-317 after
Balabolka was replaced by Kokoro TTS in SCRUM-325).

Extracts and cleans ebook text (PDF, EPUB, MOBI, AZW, DJVU),
removes front/back matter, and formats chapter headings in ALL CAPS
for TTS splitting.

Usage:
    GUI mode (no arguments):
        python extract_tts_text.py

    CLI mode (for pipeline / PowerShell automation):
        python extract_tts_text.py --input book.pdf --output-dir output/balabolka-txt
        python extract_tts_text.py --input book.epub --output-dir output/balabolka-txt
        python extract_tts_text.py --input book.pdf --output-dir . --suffix _tts.txt
        python extract_tts_text.py --input book.pdf   (output defaults to same folder as input)

Requirements: pip install pypdf ebooklib beautifulsoup4
"""

import argparse
import logging
import shutil
import sys
import tkinter as tk
from tkinter import filedialog, ttk, messagebox
import threading
import time
import json
import re
import statistics
import os
from dotenv import load_dotenv
from html import escape, unescape
from pathlib import Path
from collections.abc import Callable
from urllib.parse import urlsplit
from llm_providers.text_provider import request_text, text_llm_enabled

load_dotenv(Path(__file__).resolve().parent.parent / '.env')

SUPPORTED_FORMATS = ['pdf', 'epub', 'mobi', 'azw', 'azw3', 'djvu']


# Pipeline version hash — computed once at import time.
# Any code change to this file, the OCR page layout or the blank-page rule auto-invalidates the extraction cache.
def _compute_pipeline_hash():
    """SHA-256 of the extraction code, truncated to 16 hex chars."""
    import hashlib
    h = hashlib.sha256()
    here = Path(__file__).resolve()
    for source in (here, here.with_name('ocr_page_layout.py'), here.with_name('ocr_double_pages.py'),
                   here.with_name('blank_pages.py'), here.with_name('fitted_ocr_layer.py'),
                   here.with_name('hidden_text.py'), here.with_name('scan_pictures.py'),
                   here.with_name('ink_note_marks.py'), here.with_name('printed_lines.py')):
        h.update(source.read_bytes())
    return h.hexdigest()[:16]

_PIPELINE_HASH = _compute_pipeline_hash()


def _load_api_model(tier="haiku"):
    """Load API model string from config/settings.json, falling back to defaults."""
    import json as _json
    from pathlib import Path as _Path
    _defaults = {
        "haiku": "claude-haiku-4-5-20251001",
        "sonnet": "claude-sonnet-4-20250514",
        "sonnet_latest": "claude-sonnet-4-6",
        "gemini_flash": "gemini-2.5-flash",
    }
    try:
        settings_path = _Path(__file__).resolve().parent.parent / "config" / "settings.json"
        if settings_path.exists():
            with open(settings_path, 'r', encoding='utf-8') as f:
                cfg = _json.load(f)
            return cfg.get("api_models", {}).get(tier, _defaults.get(tier, _defaults["haiku"]))
    except Exception as e:
        print(f"  [warn] API model config load failed: {e}", file=sys.stderr)
    return _defaults.get(tier, _defaults["haiku"])

# ── OCR Substitution Table Loader ──────────────────────────────────────

_OCR_SUBSTITUTIONS_CACHE = None


def load_ocr_substitutions(custom_path=None):
    """Load OCR substitution table from config/ocr_substitutions.json.

    Falls back to hardcoded defaults if file is missing.
    Caches the loaded table for subsequent calls.

    Args:
        custom_path: Optional path to a custom substitution JSON file.
                     Merged on top of the base config (custom entries win).
    Returns:
        dict with keys: mojibake_map, unicode_normalization, backtick_replacements,
                        merged_word_splits, ligature_map, chapter_keywords
    """
    global _OCR_SUBSTITUTIONS_CACHE

    if _OCR_SUBSTITUTIONS_CACHE is not None and custom_path is None:
        return _OCR_SUBSTITUTIONS_CACHE

    result = _get_hardcoded_defaults()

    # Default path: config/ocr_substitutions.json relative to project root
    script_dir = os.path.dirname(os.path.abspath(__file__))
    default_path = os.path.join(os.path.dirname(script_dir), 'config', 'ocr_substitutions.json')

    if os.path.isfile(default_path):
        try:
            with open(default_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            result = _merge_substitution_data(result, data)
        except (json.JSONDecodeError, IOError):
            pass  # fall back to hardcoded defaults silently

    if custom_path and os.path.isfile(custom_path):
        try:
            with open(custom_path, 'r', encoding='utf-8') as f:
                custom_data = json.load(f)
            result = _merge_substitution_data(result, custom_data)
        except (json.JSONDecodeError, IOError):
            pass

    if custom_path is None:
        _OCR_SUBSTITUTIONS_CACHE = result

    return result


def _get_hardcoded_defaults():
    """Return hardcoded defaults as fallback if JSON file is missing."""
    return {
        'mojibake_map': {
            '\xe2\x80\x99': '\u2019', '\xe2\x80\x98': '\u2018',
            '\xe2\x80\x9c': '\u201C', '\xe2\x80\x9d': '\u201D',
            '\xe2\x80\x93': '\u2013', '\xe2\x80\x94': '\u2014',
            '\xe2\x80\xa6': '\u2026', '\xe2\x80\xa2': '\u2022',
            '\xe2\x80\xb2': '\u2032', '\xe2\x80\xb3': '\u2033',
            '\xe2\x84\xa2': '\u2122',
            '\xc3\xa9': 'é', '\xc3\xa8': 'è', '\xc3\xaa': 'ê', '\xc3\xab': 'ë',
            '\xc3\xa0': 'à', '\xc3\xa1': 'á', '\xc3\xa2': 'â', '\xc3\xa4': 'ä',
            '\xc3\xa7': 'ç', '\xc3\xad': 'í', '\xc3\xaf': 'ï', '\xc3\xb1': 'ñ',
            '\xc3\xb3': 'ó', '\xc3\xb6': 'ö', '\xc3\xba': 'ú', '\xc3\xbc': 'ü',
            '\xc3\x9f': 'ß', '\xc3\x86': 'Æ', '\xc3\xa6': 'æ',
            '\xc3\x98': 'Ø', '\xc3\xb8': 'ø',
            '\xc2\xa3': '£', '\xc2\xa9': '©', '\xc2\xae': '®',
            '\xc2\xb0': '°', '\xc2\xb7': '·',
            '\xc2\xbd': '½', '\xc2\xbc': '¼', '\xc2\xbe': '¾',
        },
        'unicode_normalization': {
            '\u2018': "'", '\u2019': "'",
            '\u201c': '"', '\u201d': '"',
            '\u2013': '-', '\u2014': '--',
            '\u2026': '...',
        },
        'backtick_replacements': ['bl', 'dd', 'ff', 'fi', 'fl', 'tt', 'll', 'ft', 'fb', 'ffi', 'ffl'],
        'merged_word_splits': {
            'ofthe': 'of the', 'ofthis': 'of this', 'ofthat': 'of that',
            'oftheir': 'of their', 'inthe': 'in the', 'inthis': 'in this',
            'inthat': 'in that', 'tothe': 'to the', 'forthe': 'for the',
            'onthe': 'on the', 'atthe': 'at the', 'bythe': 'by the',
            'isthe': 'is the', 'andthe': 'and the', 'fromthe': 'from the',
            'withthe': 'with the', 'asthe': 'as the', 'butthe': 'but the',
        },
        'ligature_map': {
            '\ufb01': 'fi', '\ufb02': 'fl', '\ufb00': 'ff',
            '\ufb03': 'ffi', '\ufb04': 'ffl',
        },
        'chapter_keywords': [
            'Genesis', 'Exodus', 'Leviticus', 'Numbers', 'Deuteronomy',
            'Chapter', 'Chapters', 'chapter', 'chapters',
            'Samuel', 'Kings', 'Chronicles', 'Corinthians',
            'Thessalonians', 'Timothy', 'Peter', 'John',
            'Psalm', 'Isaiah', 'Jeremiah', 'Ezekiel', 'Daniel',
            'verse', 'verses', 'Verse', 'Verses',
        ],
    }


def _merge_substitution_data(base, overlay):
    """Deep-merge overlay onto base. Overlay values win for conflicts."""
    result = dict(base)
    for key in overlay:
        if key.startswith('_'):
            continue  # skip _comment, _version
        if key not in result:
            result[key] = overlay[key]
            continue
        ov = overlay[key]
        bv = result[key]
        # Handle JSON wrapper structure: {entries: {...}}, {candidates: [...]}, {words: [...]}
        if isinstance(ov, dict):
            if 'entries' in ov and isinstance(bv, dict):
                result[key] = dict(bv)
                result[key].update(ov['entries'])
            elif 'candidates' in ov and isinstance(bv, list):
                result[key] = ov['candidates']
            elif 'words' in ov and isinstance(bv, list):
                result[key] = ov['words']
            elif isinstance(bv, dict):
                result[key] = dict(bv)
                result[key].update(ov)
            else:
                result[key] = ov
        elif isinstance(ov, list) and isinstance(bv, list):
            result[key] = ov
        else:
            result[key] = ov
    return result


# Module-level storage for font inventory (set by extract_with_pdfminer_html)
_last_font_inventory = []

# ── TTS Enhancement Constants ─────────────────────────────────────────
EMPHATIC_MAX_WORDS = 18        # Max words for a sentence to qualify as emphatic closer
EMPHATIC_MIN_WORDS = 3         # Min words (avoid tagging fragments)
CHAPTER_SILENCE_MS = 800       # Silence after chapter headings
PART_SILENCE_MS = 1200         # Silence after part headings
SCENE_BREAK_SILENCE_MS = 600   # Silence for scene breaks (*** etc.)
EMPHATIC_SILENCE_MS = 500      # Silence after emphatic closers
EMPHATIC_RATE = "-1"           # Rate for emphatic closers (slower)

# ── Vision Transcription Prompt (Tier 3) ─────────────────────────────
_VISION_TRANSCRIPTION_PROMPT = """You are a precise document transcription engine. Your task is to transcribe the text from each page image EXACTLY as it appears, preserving all content.

RULES:
1. Transcribe ALL text on each page. Never summarize, skip, or paraphrase.
2. Preserve paragraph breaks as blank lines between paragraphs.
3. Mark chapter/section headings with ## (level 2) or ### (level 3) prefix.
4. Preserve italic text with *italic* markers and bold text with **bold** markers.
5. Preserve footnote reference numbers as superscript markers: [^1], [^2], etc.
6. For block quotes, prefix each line with >
7. Transcribe non-Latin scripts (Hebrew, Greek, German, etc.) accurately in their original script. Do NOT transliterate.
8. If a word is hyphenated across a line break, rejoin it (e.g., "con-\\ntinue" -> "continue").
9. Do NOT include page numbers, running headers, or running footers.
10. Do NOT include any commentary, notes, or metadata about the transcription itself.
11. Separate each page's transcription with a page marker on its own line: <<PAGE:N>> where N is the page number.
12. If a page is blank or contains only images/diagrams with no text, output just the page marker.

OUTPUT FORMAT:
<<PAGE:1>>
[transcribed text of page 1]

<<PAGE:2>>
[transcribed text of page 2]

Begin transcription now."""


# ───────────────────────────────────────────────────────────
#  CORE PROCESSING LOGIC
# ───────────────────────────────────────────────────────────

# ── Common English Words (top ~750 high-frequency words from COCA) ────────
# Used by score_text_layer_quality() for word plausibility checks.
# Includes academic/religious terms since the corpus is heavy on those.
_COMMON_ENGLISH_WORDS = {
    # Function words & pronouns
    'the', 'be', 'to', 'of', 'and', 'a', 'in', 'that', 'have', 'i', 'it',
    'for', 'not', 'on', 'with', 'he', 'as', 'you', 'do', 'at', 'this',
    'but', 'his', 'by', 'from', 'they', 'we', 'say', 'her', 'she', 'or',
    'an', 'will', 'my', 'one', 'all', 'would', 'there', 'their', 'what',
    'so', 'up', 'out', 'if', 'about', 'who', 'get', 'which', 'go', 'me',
    'when', 'make', 'can', 'like', 'time', 'no', 'just', 'him', 'know',
    'take', 'people', 'into', 'year', 'your', 'good', 'some', 'could',
    'them', 'see', 'other', 'than', 'then', 'now', 'look', 'only', 'come',
    'its', 'over', 'think', 'also', 'back', 'after', 'use', 'two', 'how',
    'our', 'work', 'first', 'well', 'way', 'even', 'new', 'want',
    'because', 'any', 'these', 'give', 'day', 'most', 'us',
    # Common verbs & adjectives
    'great', 'has', 'had', 'was', 'were', 'been', 'said', 'each', 'more',
    'may', 'such', 'much', 'should', 'very', 'made', 'did', 'where',
    'before', 'between', 'being', 'under', 'never', 'same', 'another',
    'while', 'last', 'might', 'own', 'still', 'found', 'many', 'through',
    'long', 'those', 'does', 'down', 'part', 'must', 'world', 'again',
    'here', 'both', 'during', 'set', 'three', 'small', 'right', 'house',
    'place', 'high', 'every', 'hand', 'large', 'old', 'off', 'left',
    'end', 'along', 'little', 'state', 'men', 'man', 'life', 'head',
    'too', 'went', 'few', 'without', 'against', 'until', 'since',
    # Academic/religious terms (corpus-relevant)
    'god', 'church', 'chapter', 'king', 'however', 'power', 'book',
    'given', 'among', 'rather', 'often', 'already', 'lord', 'son',
    'point', 'fact', 'general', 'name', 'upon', 'though', 'second',
    'called', 'case', 'number', 'water', 'money', 'really', 'body',
    'father', 'keep', 'eyes', 'mind', 'children', 'city', 'earth',
    'mother', 'light', 'story', 'young', 'night', 'home', 'turn',
    'play', 'run', 'read', 'help', 'line', 'things', 'move', 'live',
    'believe', 'tell', 'hold', 'bring', 'happen', 'next', 'put',
    'need', 'late', 'hard', 'start', 'open', 'try', 'walk', 'begin',
    'show', 'hear', 'close', 'seem', 'stop', 'change', 'call', 'pay',
    'let', 'mean', 'leave', 'keep', 'form', 'become', 'different',
    'important', 'always', 'country', 'thought', 'find', 'thing',
    'might', 'went', 'made', 'world', 'enough', 'almost', 'took',
    'away', 'something', 'nothing', 'got', 'own', 'really', 'being',
    'above', 'below', 'within', 'later', 'done', 'political',
    'government', 'woman', 'following', 'number', 'four', 'five',
    'six', 'seven', 'eight', 'nine', 'ten', 'hundred', 'thousand',
    # Content words (extended)
    'able', 'across', 'act', 'actually', 'age', 'ago', 'agree', 'air',
    'although', 'american', 'answer', 'appear', 'area', 'ask', 'away',
    'bad', 'based', 'became', 'best', 'better', 'big', 'black', 'blood',
    'blue', 'boy', 'brought', 'build', 'business', 'buy', 'came',
    'car', 'care', 'carry', 'cause', 'central', 'certain', 'child',
    'clear', 'coming', 'common', 'community', 'company', 'complete',
    'continue', 'control', 'course', 'court', 'cut', 'dark', 'data',
    'dead', 'deal', 'death', 'deep', 'development', 'early', 'east',
    'economic', 'effect', 'either', 'else', 'enough', 'entire',
    'especially', 'ever', 'evidence', 'example', 'experience', 'eye',
    'face', 'family', 'far', 'feel', 'field', 'figure', 'final',
    'fire', 'follow', 'food', 'force', 'foreign', 'free', 'front',
    'full', 'further', 'future', 'girl', 'going', 'green', 'ground',
    'group', 'grow', 'growth', 'guy', 'half', 'having', 'health',
    'human', 'idea', 'include', 'including', 'increase', 'indeed',
    'individual', 'information', 'instead', 'interest', 'issue',
    'job', 'kind', 'known', 'land', 'language', 'law', 'least',
    'less', 'level', 'local', 'looking', 'lose', 'lost', 'love',
    'low', 'making', 'market', 'matter', 'member', 'military',
    'million', 'moment', 'month', 'morning', 'move', 'national',
    'natural', 'nature', 'near', 'necessary', 'nor', 'north', 'note',
    'office', 'once', 'order', 'own', 'past', 'period', 'perhaps',
    'person', 'personal', 'place', 'plan', 'point', 'police',
    'policy', 'position', 'possible', 'present', 'president',
    'problem', 'process', 'produce', 'program', 'provide', 'public',
    'question', 'quite', 'rate', 'real', 'reason', 'receive',
    'recent', 'record', 'red', 'region', 'remain', 'remember',
    'report', 'require', 'research', 'result', 'return', 'road',
    'room', 'rule', 'school', 'sense', 'serve', 'service', 'several',
    'shall', 'short', 'side', 'significant', 'similar', 'simply',
    'single', 'sit', 'situation', 'social', 'society', 'south',
    'space', 'speak', 'special', 'stand', 'strong', 'study',
    'subject', 'support', 'sure', 'system', 'table', 'taken',
    'talk', 'tell', 'term', 'test', 'themselves', 'therefore',
    'third', 'today', 'together', 'toward', 'true', 'try',
    'type', 'understand', 'united', 'value', 'view', 'voice',
    'war', 'week', 'west', 'whether', 'white', 'whole', 'whose',
    'why', 'wife', 'wish', 'woman', 'word', 'write', 'written',
    'wrong', 'year', 'yes', 'yet',
    # Religious/theological (corpus-heavy)
    'spirit', 'temple', 'priest', 'prophet', 'israel', 'jerusalem',
    'jewish', 'christian', 'bible', 'scripture', 'faith', 'prayer',
    'heaven', 'holy', 'ancient', 'text', 'verse', 'psalm', 'prophet',
    'worship', 'covenant', 'kingdom', 'salvation', 'divine', 'sacred',
    'doctrine', 'tradition', 'teaching', 'revelation', 'angel',
    'sin', 'grace', 'soul', 'blessing', 'people', 'law', 'truth',
    # Academic/scholarly
    'theory', 'analysis', 'approach', 'argument', 'author',
    'century', 'chapter', 'claim', 'concept', 'conclusion',
    'context', 'critical', 'cultural', 'discussion', 'editor',
    'essay', 'focus', 'historical', 'history', 'interpretation',
    'introduction', 'journal', 'literature', 'method', 'modern',
    'moral', 'movement', 'noted', 'original', 'page', 'particular',
    'passage', 'perspective', 'philosophical', 'practice',
    'primary', 'principle', 'published', 'reference', 'role',
    'scholar', 'section', 'series', 'source', 'suggests', 'theory',
    'thesis', 'thus', 'university', 'volume', 'according',
}


def detect_scripts(text, sample_size=10000):
    """Detect Unicode script blocks present in text.

    Returns a dict of script names to percentages.
    Used to identify multi-script books needing Vision extraction.
    """
    if not text or len(text.strip()) < 50:
        return {"latin": 100.0}

    text_len = len(text)
    start = text_len // 10
    end = min(start + sample_size, text_len * 9 // 10)
    sample = text[start:end]

    script_ranges = {
        'latin':    lambda cp: (0x0000 <= cp <= 0x024F) or (0x1E00 <= cp <= 0x1EFF),
        'greek':    lambda cp: (0x0370 <= cp <= 0x03FF) or (0x1F00 <= cp <= 0x1FFF),
        'cyrillic': lambda cp: (0x0400 <= cp <= 0x04FF) or (0x0500 <= cp <= 0x052F),
        'hebrew':   lambda cp: (0x0590 <= cp <= 0x05FF) or (0xFB1D <= cp <= 0xFB4F),
        'arabic':   lambda cp: (0x0600 <= cp <= 0x06FF) or (0x0750 <= cp <= 0x077F) or (0xFB50 <= cp <= 0xFDFF),
        'cjk':      lambda cp: (0x4E00 <= cp <= 0x9FFF) or (0x3400 <= cp <= 0x4DBF) or (0xF900 <= cp <= 0xFAFF),
        'devanagari': lambda cp: (0x0900 <= cp <= 0x097F),
        'thai':     lambda cp: (0x0E00 <= cp <= 0x0E7F),
    }

    counts = {name: 0 for name in script_ranges}
    counts['other'] = 0
    total_alpha = 0

    for ch in sample:
        if not ch.isalpha():
            continue
        total_alpha += 1
        cp = ord(ch)
        matched = False
        for name, check in script_ranges.items():
            if check(cp):
                counts[name] += 1
                matched = True
                break
        if not matched:
            counts['other'] += 1

    if total_alpha == 0:
        return {"latin": 100.0}

    return {name: round((count / total_alpha) * 100, 1)
            for name, count in counts.items() if count > 0}


def _score_single_sample(sample):
    """Score a single text sample on 5 quality checks. Returns weighted score (0-100)."""
    total_chars = len(sample)
    if total_chars < 50:
        return 50  # Not enough data

    # Check 1: Unicode printable ratio (25%)
    printable_count = sum(
        1 for ch in sample
        if (ch.isprintable() or ch in ('\n', '\r', '\t'))
        and not (0xE000 <= ord(ch) <= 0xF8FF)
    )
    printable_ratio = printable_count / max(total_chars, 1)
    if printable_ratio > 0.99:
        c1 = 100
    elif printable_ratio < 0.85:
        c1 = 0
    else:
        c1 = int(((printable_ratio - 0.85) / 0.14) * 100)

    # Check 2: Common word hit rate (25%)
    raw_words = sample.split()
    stripped_words = [
        w.lower().strip('.,;:!?()[]{}"\'-—–…»«""''')
        for w in raw_words
    ]
    stripped_words = [w for w in stripped_words if w and w.isalpha() and len(w) > 1]
    word_sample = stripped_words[:500]
    if word_sample:
        hits = sum(1 for w in word_sample if w in _COMMON_ENGLISH_WORDS)
        hit_rate = hits / len(word_sample)
    else:
        hit_rate = 0.0
    if hit_rate > 0.40:
        c2 = 100
    elif hit_rate < 0.10:
        c2 = 0
    else:
        c2 = int(((hit_rate - 0.10) / 0.30) * 100)

    # Check 3: Word length distribution (15%)
    word_lengths = [len(w) for w in word_sample] if word_sample else []
    if len(word_lengths) >= 10:
        avg_len = statistics.mean(word_lengths)
        std_len = statistics.stdev(word_lengths)
        penalty = 0
        if avg_len < 4.0:
            penalty += min(40, int((4.0 - avg_len) * 20))
        elif avg_len > 7.0:
            penalty += min(40, int((avg_len - 7.0) * 15))
        if std_len < 2.0:
            penalty += min(30, int((2.0 - std_len) * 15))
        elif std_len > 5.0:
            penalty += min(30, int((std_len - 5.0) * 10))
        c3 = max(0, 100 - penalty)
    else:
        c3 = 50

    # Check 4: Encoding artifacts (20%)
    fffd_count = sample.count('\ufffd')
    latin1_debris = len(re.findall(r'[ÃÂ][\x80-\xBF]|â€[^\w]', sample))
    win1252_count = sum(1 for ch in sample if 0x0080 <= ord(ch) <= 0x009F)
    non_ascii_seqs = re.findall(r'[^\x00-\x7F\u00C0-\u024F]{3,}', sample)
    # cid glyphs: pdfminer emits literal "(cid:N)" when a CIDFont lacks ToUnicode.
    # These are 100% ASCII so they evade every other check; count each token x2.
    cid_tokens = re.findall(r'\(cid:\d+\)', sample)
    artifact_count = fffd_count + latin1_debris + win1252_count + len(non_ascii_seqs) + len(cid_tokens) * 2
    per_1000 = (artifact_count / max(total_chars, 1)) * 1000
    if per_1000 == 0:
        c4 = 100
    elif per_1000 < 1:
        c4 = 80
    elif per_1000 > 10:
        c4 = 0
    else:
        c4 = max(0, int(80 - ((per_1000 - 1) / 9) * 80))

    # Check 5: Repeated lines (15%)
    lines = [l.strip() for l in sample.split('\n') if l.strip()]
    if len(lines) >= 10:
        from collections import Counter as _Counter
        line_counts = _Counter(lines)
        repeated = sum(c for _, c in line_counts.items() if c >= 3)
        repeat_ratio = repeated / len(lines)
        if repeat_ratio < 0.02:
            c5 = 100
        elif repeat_ratio > 0.15:
            c5 = 0
        else:
            c5 = max(0, int(100 - ((repeat_ratio - 0.02) / 0.13) * 100))
    else:
        c5 = 80

    return max(0, min(100, int(round(
        c1 * 0.25 + c2 * 0.25 + c3 * 0.15 + c4 * 0.20 + c5 * 0.15
    ))))


def score_text_layer_quality(text, log=None, multi_sample=False):
    """Score extracted text quality on a 0-100 scale.

    Used as a quality gate after extraction to decide whether the result
    is good enough to proceed, or should escalate to a higher extraction tier.

    Checks:
    - Character validity (Unicode printable ratio)
    - Word plausibility (common word hit rate)
    - Word length distribution (detects merges and garbling)
    - Encoding artifacts (replacement chars, Latin-1 debris)
    - Repetition (detects OCR stuttering, header/footer repeats)

    Args:
        text: Extracted text string (at least 1000 chars for reliable scoring)
        log: Optional logging function
        multi_sample: If True, sample 5 positions and report quality variance

    Returns:
        dict with keys:
            'score': int (0-100)
            'details': dict of per-check scores and findings
            'recommendation': str ('accept', 'try_reocr', 'try_vision', 'manual_review')
            'tier_suggestion': int (1=accept, 2=re-ocr, 3=vision)
    """
    if log is None:
        log = lambda msg: None

    # Short-circuit for empty or very short text
    if not text or len(text.strip()) < 100:
        return {
            'score': 0,
            'details': {'error': 'Text too short for reliable scoring'},
            'recommendation': 'manual_review',
            'tier_suggestion': 3,
        }

    # ── Sample from the middle of the book (avoid front/back matter) ──
    text_len = len(text)
    start = text_len // 10
    end = text_len * 9 // 10
    if (end - start) > 5000:
        sample = text[start:start + 5000]
    else:
        sample = text[start:end] if end > start else text

    details = {}

    # ── Check 1: Unicode printable ratio (25% weight) ──────────────
    printable_count = 0
    total_chars = len(sample)
    for ch in sample:
        cp = ord(ch)
        if ch.isprintable() or ch in ('\n', '\r', '\t'):
            if not (0xE000 <= cp <= 0xF8FF):
                printable_count += 1
    printable_ratio = printable_count / max(total_chars, 1)
    if printable_ratio > 0.99:
        check1_score = 100
    elif printable_ratio < 0.85:
        check1_score = 0
    else:
        check1_score = int(((printable_ratio - 0.85) / 0.14) * 100)
    details['unicode_printable'] = {
        'score': check1_score,
        'ratio': round(printable_ratio, 4),
        'non_printable_count': total_chars - printable_count,
    }

    # ── Check 2: Common word hit rate (25% weight) ─────────────────
    raw_words = sample.split()
    stripped_words = []
    for w in raw_words:
        cleaned = w.lower().strip('.,;:!?()[]{}"\'-—–…»«""''')
        if cleaned and cleaned.isalpha() and len(cleaned) > 1:
            stripped_words.append(cleaned)
    if stripped_words:
        word_sample = stripped_words[:500]
        hits = sum(1 for w in word_sample if w in _COMMON_ENGLISH_WORDS)
        hit_rate = hits / len(word_sample)
    else:
        hit_rate = 0.0
    if hit_rate > 0.40:
        check2_score = 100
    elif hit_rate < 0.10:
        check2_score = 0
    else:
        check2_score = int(((hit_rate - 0.10) / 0.30) * 100)
    details['common_word_rate'] = {
        'score': check2_score,
        'hit_rate': round(hit_rate, 4),
        'words_sampled': len(stripped_words[:500]),
        'hits': hits if stripped_words else 0,
    }

    # ── Check 3: Word length distribution (15% weight) ─────────────
    word_lengths = [len(w) for w in stripped_words[:500]] if stripped_words else []
    if len(word_lengths) >= 10:
        avg_len = statistics.mean(word_lengths)
        std_len = statistics.stdev(word_lengths)
        avg_ok = 4.0 <= avg_len <= 7.0
        std_ok = 2.0 <= std_len <= 5.0
        if avg_ok and std_ok:
            check3_score = 100
        else:
            penalty = 0
            if avg_len < 4.0:
                penalty += min(40, int((4.0 - avg_len) * 20))
            elif avg_len > 7.0:
                penalty += min(40, int((avg_len - 7.0) * 15))
            if std_len < 2.0:
                penalty += min(30, int((2.0 - std_len) * 15))
            elif std_len > 5.0:
                penalty += min(30, int((std_len - 5.0) * 10))
            check3_score = max(0, 100 - penalty)
    else:
        check3_score = 50
        avg_len = 0.0
        std_len = 0.0
    details['word_length_distribution'] = {
        'score': check3_score,
        'avg_length': round(avg_len, 2),
        'stddev': round(std_len, 2),
        'words_measured': len(word_lengths),
    }

    # ── Check 4: Encoding artifact count (20% weight) ──────────────
    artifact_count = 0
    fffd_count = sample.count('\ufffd')
    artifact_count += fffd_count
    latin1_debris = len(re.findall(r'[ÃÂ][\x80-\xBF]|â€[^\w]', sample))
    artifact_count += latin1_debris
    win1252_count = sum(1 for ch in sample if 0x0080 <= ord(ch) <= 0x009F)
    artifact_count += win1252_count
    non_ascii_seqs = re.findall(r'[^\x00-\x7F\u00C0-\u024F]{3,}', sample)
    artifact_count += len(non_ascii_seqs)
    # cid glyphs: pdfminer emits literal "(cid:N)" when a CIDFont lacks ToUnicode.
    # These are 100% ASCII so they evade every other check; count each token x2.
    cid_tokens = re.findall(r'\(cid:\d+\)', sample)
    cid_count = len(cid_tokens)
    artifact_count += cid_count * 2

    per_1000 = (artifact_count / max(total_chars, 1)) * 1000
    if per_1000 == 0:
        check4_score = 100
    elif per_1000 < 1:
        check4_score = 80
    elif per_1000 > 10:
        check4_score = 0
    else:
        check4_score = max(0, int(80 - ((per_1000 - 1) / 9) * 80))
    details['encoding_artifacts'] = {
        'score': check4_score,
        'total_artifacts': artifact_count,
        'per_1000_chars': round(per_1000, 2),
        'fffd_count': fffd_count,
        'latin1_debris': latin1_debris,
        'win1252_control': win1252_count,
        'non_ascii_sequences': len(non_ascii_seqs),
        'cid_glyph_tokens': cid_count,
    }

    # ── Check 5: Repeated line ratio (15% weight) ──────────────────
    lines = [l.strip() for l in sample.split('\n') if l.strip()]
    total_lines = len(lines)
    if total_lines >= 10:
        from collections import Counter as _Counter
        line_counts = _Counter(lines)
        repeated_occurrences = sum(
            count for line, count in line_counts.items() if count >= 3
        )
        repeat_ratio = repeated_occurrences / total_lines
        if repeat_ratio < 0.02:
            check5_score = 100
        elif repeat_ratio > 0.15:
            check5_score = 0
        else:
            check5_score = max(0, int(100 - ((repeat_ratio - 0.02) / 0.13) * 100))
    else:
        check5_score = 80
        repeat_ratio = 0.0
    details['repeated_lines'] = {
        'score': check5_score,
        'ratio': round(repeat_ratio, 4) if total_lines >= 10 else 0.0,
        'total_lines': total_lines,
    }

    # ── Weighted overall score ─────────────────────────────────────
    weighted_score = (
        check1_score * 0.25 +
        check2_score * 0.25 +
        check3_score * 0.15 +
        check4_score * 0.20 +
        check5_score * 0.15
    )
    score = max(0, min(100, int(round(weighted_score))))

    # ── Multi-sample quality variance (FU-1) ───────────────────────
    if multi_sample and text_len > 2000:
        positions = [0.10, 0.25, 0.50, 0.75, 0.90]
        sample_scores = []
        for pos in positions:
            s = int(text_len * pos)
            e = min(s + 2000, text_len)
            chunk = text[s:e]
            if len(chunk.strip()) < 100:
                continue
            sample_scores.append({
                'position': pos,
                'score': _score_single_sample(chunk),
            })
        if sample_scores:
            scores = [ss['score'] for ss in sample_scores]
            details['multi_sample'] = {
                'samples': sample_scores,
                'variance': max(scores) - min(scores),
                'min_score': min(scores),
                'max_score': max(scores),
                'problem_regions': [ss for ss in sample_scores if ss['score'] < 60],
            }

    # ── Recommendation logic ───────────────────────────────────────
    if score >= 75:
        recommendation = 'accept'
        tier_suggestion = 1
    elif score >= 50:
        recommendation = 'try_reocr'
        tier_suggestion = 2
    elif score >= 30:
        recommendation = 'try_vision'
        tier_suggestion = 3
    else:
        recommendation = 'manual_review'
        tier_suggestion = 3

    return {
        'score': score,
        'details': details,
        'recommendation': recommendation,
        'tier_suggestion': tier_suggestion,
    }


# Chars that signal OCR garbage — never appear in correctly typeset prose
_DEBRIS_CHARS = frozenset('{}|\\^~�\x00')
_DEBRIS_PUNCT_RE = re.compile(r'[!?*]{3,}')
_DEBRIS_MIX_RE = re.compile(r'[a-zA-Z][(\[{][a-zA-Z]')


def compute_ocr_debris_density(text, sample_chars=60_000):
    """Compute ratio of OCR-garbage tokens to total tokens (0.0–1.0).

    Targets catastrophic OCR from bad scan layers: structural/bracket chars
    embedded in tokens ({'.ir, I(J), replacement chars, punctuation bursts.
    Moderate artifacts (hyphenated splits, ligature remnants) do NOT trigger.

    Samples up to ``sample_chars`` from 5 evenly-spaced windows to avoid
    being dominated by front-matter or back-matter.
    """
    if not text:
        return 0.0
    if len(text) > sample_chars:
        window = sample_chars // 5
        step = max(window, len(text) // 5)
        chunks = [text[i:i + window] for i in range(0, len(text), step)][:5]
        text = ' '.join(chunks)

    tokens = text.split()
    if not tokens:
        return 0.0

    debris = 0
    for tok in tokens:
        if any(c in _DEBRIS_CHARS for c in tok):
            debris += 1
        elif _DEBRIS_PUNCT_RE.search(tok):
            debris += 1
        elif _DEBRIS_MIX_RE.search(tok):
            debris += 1

    return debris / len(tokens)


def extract_cover_image(pdf_path, output_path, log, dpi=300, poppler_path=None):
    """
    Render the first page of a PDF as a JPEG cover image.

    Uses pdf2image (poppler) to render at high DPI for crisp Kindle display.
    Pass poppler_path to specify the poppler bin directory explicitly.
    Returns the output path if successful, None if failed.
    """
    try:
        from pdf2image import convert_from_path

        log("  Rendering first page as cover image...")
        kwargs = {
            'first_page': 1,
            'last_page': 1,
            'dpi': dpi,
            'fmt': 'jpeg',
        }
        if poppler_path:
            kwargs['poppler_path'] = poppler_path

        images = convert_from_path(pdf_path, **kwargs)

        if images:
            images[0].save(output_path, 'JPEG', quality=90)
            width, height = images[0].size
            file_size_kb = os.path.getsize(output_path) / 1024
            log(f"  Cover image saved: {output_path}")
            log(f"  Dimensions: {width}x{height}, Size: {file_size_kb:.0f} KB")
            return output_path
        else:
            log("  No pages rendered from PDF")
            return None

    except ImportError:
        log("  pdf2image not installed -- skipping cover extraction (pip install pdf2image)")
        return None
    except Exception as e:
        log(f"  Cover extraction failed: {e}")
        return None


def extract_bookmarks(pdf_path, log):
    """Extract bookmarks/outline from PDF with page numbers."""
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        outline = reader.outline
        if not outline:
            log("  No bookmarks found in PDF")
            return []

        bookmarks = []
        def walk(items, depth=0):
            for item in items:
                if isinstance(item, list):
                    walk(item, depth + 1)
                else:
                    try:
                        page = reader.get_destination_page_number(item) + 1  # convert 0-indexed to 1-indexed
                        title = item.title.strip()
                        # Normalize garbage Unicode: strip replacement chars, control chars
                        title = re.sub(r'[\ufffd\x00-\x1f]+', ' ', title)
                        title = re.sub(r'\s+', ' ', title).strip()
                        title_lower = title.lower()

                        # Always skip these (truly not useful)
                        skip_always = ['e n d', 'end', 'finis', 'half title', 'frontmatter']
                        if title_lower.strip() in skip_always:
                            continue
                        if title.startswith('\xa9') or title.startswith('\u00a9'):
                            continue

                        # Strip author names after *** separator
                        if '***' in title:
                            title = title.split('***')[0].strip()

                        # Detect front matter sections
                        front_matter_patterns = ['title', 'copyright', 'contents',
                                                'contributor', 'acknowledgment',
                                                'dedication', 'colophon', 'foreword',
                                                'preface']
                        is_front_matter = any(title_lower.startswith(s) for s in front_matter_patterns)
                        # Also catch © symbol
                        if title.startswith('\xa9') or '\xa9' in title:
                            is_front_matter = True

                        # Detect back matter sections (keep as navigable headings)
                        back_matter_patterns = ['index', 'bibliography', 'references',
                                               'notes', 'endnotes', 'footnotes', 'appendix',
                                               'glossary', 'works cited', 'further reading',
                                               'selected bibliography', 'abbreviation']
                        is_back_matter = any(bm_pat in title_lower for bm_pat in back_matter_patterns)

                        # Determine level and classification
                        top_level_patterns = [
                            r'^(?:Part|PART|Volume|VOLUME)\b',
                            r'^(?:Epilogue|EPILOGUE)\b',
                            r'^(?:Prologue|PROLOGUE)\b',
                            r'^(?:About|ABOUT)\b',
                            r'^(?:Afterword|AFTERWORD)\b',
                            r'^(?:Conclusion|CONCLUSION)\b',
                        ]
                        is_top_level = any(re.match(pat, title, re.IGNORECASE) for pat in top_level_patterns)
                        if is_back_matter:
                            is_top_level = True

                        # Front matter entries are level 2 (nested under "Front Matter" h1)
                        # Top-level entries are level 1
                        # Everything else is level 2 (chapters)
                        if is_front_matter:
                            level = 2  # will be nested under synthetic "Front Matter" h1
                        elif is_top_level:
                            level = 1
                        else:
                            level = 2

                        # Capture destination coordinates if available.
                        # pypdf's Destination.top/left come from the PDF /Dest array.
                        # .top is the y-coordinate in PDF space (y=0 at page BOTTOM).
                        # May be None for /Fit or /FitH destinations without exact coords.
                        dest_top = None
                        dest_left = None
                        try:
                            if hasattr(item, 'top') and item.top is not None:
                                dest_top = float(item.top)
                            if hasattr(item, 'left') and item.left is not None:
                                dest_left = float(item.left)
                        except (TypeError, ValueError):
                            pass  # Some Destination objects have non-numeric top/left

                        bookmarks.append({
                            'title': title,
                            'page': page,
                            'level': level,
                            'front_matter': is_front_matter,
                            'back_matter': is_back_matter,
                            'dest_top': dest_top,
                            'dest_left': dest_left,
                        })
                    except Exception as e:
                        log(f"  [warn] bookmark extraction failed for entry: {e}")
                        continue

        walk(outline)

        # Fix common OCR artifact: "rn" ligature extracted as "m" in bookmark titles.
        # E.g., "Modem Science" → "Modern Science", "Modem Authors" → "Modern Authors".
        # Strategy: extract body text, then for each "m" word in a bookmark, check
        # if the "rn" version appears in the body text. This handles any word
        # without needing a predefined context list.
        try:
            from spellchecker import SpellChecker
            _spell = SpellChecker()

            # Build a set of words from the body text for lookup
            body_words = set()
            try:
                from pypdf import PdfReader
                reader = PdfReader(pdf_path)
                sample_pages = min(50, len(reader.pages))
                for pg in reader.pages[:sample_pages]:
                    page_text = pg.extract_text() or ''
                    body_words.update(w.lower().strip('.,;:!?()[]"\'')
                                      for w in page_text.split() if len(w) > 3)
            except Exception:
                pass  # body text extraction failed — fall back to spellchecker only

            for bm in bookmarks:
                words = bm['title'].split()
                fixed_words = []
                changed = False
                for wi, w in enumerate(words):
                    clean = w.strip('.,;:!?()[]"\'')
                    if 'm' not in clean.lower() or len(clean) <= 3:
                        fixed_words.append(w)
                        continue
                    # Try replacing each internal 'm' with 'rn'
                    best_candidate = None
                    for pos in range(1, len(clean)):
                        if clean[pos].lower() != 'm':
                            continue
                        repl = 'rn' if clean[pos].islower() else 'Rn'
                        candidate = clean[:pos] + repl + clean[pos+1:]
                        cand_lower = candidate.lower()
                        # Case 1: m version is unknown word → fix if rn version is known
                        if _spell.unknown([clean.lower()]) and not _spell.unknown([cand_lower]):
                            best_candidate = candidate
                            break
                        # Case 2: both are valid words → check if rn version appears
                        # in the body text (e.g., "Modern" in body but "Modem" in bookmark)
                        if cand_lower in body_words and clean.lower() not in body_words:
                            best_candidate = candidate
                            break
                        # Case 3: rn version in body text AND is a more common word
                        if not _spell.unknown([cand_lower]) and cand_lower in body_words:
                            orig_freq = _spell.word_usage_frequency(clean.lower())
                            cand_freq = _spell.word_usage_frequency(cand_lower)
                            if cand_freq > orig_freq * 3:
                                best_candidate = candidate
                                break
                    if best_candidate:
                        w = w.replace(clean, best_candidate)
                        changed = True
                    fixed_words.append(w)
                if changed:
                    old_title = bm['title']
                    bm['title'] = ' '.join(fixed_words)
                    log(f"    [bookmark fix] '{old_title[:50]}' → '{bm['title'][:50]}'")
        except ImportError:
            pass  # pyspellchecker not installed — skip

        coords_available = sum(1 for bm in bookmarks if bm.get('dest_top') is not None)
        log(f"  Found {len(bookmarks)} content bookmarks ({coords_available} with destination coordinates)")
        for bm in bookmarks:
            log(f"    [{bm['level']}] p.{bm['page']}: {bm['title'][:60]}")
        _mark_picture_titled_bookmarks(pdf_path, bookmarks, log)
        return bookmarks
    except Exception as e:
        log(f"  Bookmark extraction failed: {e}")
        return []


def _mark_picture_titled_bookmarks(pdf_path, bookmarks, log):
    """Flag bookmarks whose chapter title is printed as a picture (EB-383).

    A title set as a picture (a banner across the top of the opening page) leaves
    no text for its bookmark to match, so the chapter gets no heading. A bookmark is
    flagged ``title_is_picture`` when the top picture on its page starts in the top
    fifth of the page, is at least 0.3 of the page wide, lies above the page's first
    line of text, and the page has text below it (a half-title or a plate is not a
    chapter opening). Front- and back-matter bookmarks are left out. Never raises.
    """
    candidates = [bm for bm in bookmarks if bm.get('page')
                  and not bm.get('front_matter') and not bm.get('back_matter')]
    if not candidates:
        return
    try:
        import pymupdf
        doc = pymupdf.open(pdf_path)
    except Exception as e:
        log(f"  [INFO] Picture-titled chapter check skipped: {e}")
        return
    flagged = 0
    try:
        for bm in candidates:
            idx = bm['page'] - 1
            if not 0 <= idx < doc.page_count:
                continue
            page = doc[idx]
            width, height = page.rect.width, page.rect.height
            pictures = [info['bbox'] for info in page.get_image_info()]
            if not pictures or width <= 0 or height <= 0:
                continue
            x0, y0, x1, y1 = min(pictures, key=lambda box: box[1])
            if y0 > 0.20 * height or (x1 - x0) < 0.30 * width:
                continue
            blocks = [b for b in page.get_text('blocks') if b[6] == 0 and b[4].strip()]
            if sum(len(b[4].strip()) for b in blocks) < 200:
                continue
            if min(b[1] for b in blocks) < y1 - 0.01 * height:
                continue  # text above the picture: the title is text
            bm['title_is_picture'] = True
            flagged += 1
    except Exception as e:
        log(f"  [WARN] Picture-titled chapter check failed: {e}")
    finally:
        doc.close()
    if flagged:
        log(f"  Picture-titled chapters: {flagged} bookmark page(s) open with the title as a picture")


def resolve_bookmarks_by_coordinates(pdf_path, bookmarks, log):
    """Resolve unmatched bookmark destinations to text via pdfplumber coordinates.

    For each bookmark that has dest_top coordinates, opens the PDF page with
    pdfplumber and extracts the text at the bookmark's destination position.
    Stores the resolved text in bookmark['dest_text'] for use as a fallback
    when _match_bookmark() text matching fails.

    COORDINATE SYSTEM NOTE:
    - pypdf dest_top: PDF space, y=0 at page BOTTOM, increases upward
    - pdfplumber bbox: top-down, y=0 at page TOP, increases downward
    - Conversion: pdfplumber_y = page.height - pypdf_dest_top
    """
    try:
        import pdfplumber
    except ImportError:
        log("  [INFO] pdfplumber not installed — coordinate-based heading resolution unavailable")
        log("  [INFO] Install with: python -m pip install pdfplumber")
        return

    # Only process bookmarks that have coordinates
    coords_bookmarks = [bm for bm in bookmarks if bm.get('dest_top') is not None]
    if not coords_bookmarks:
        log("  No bookmarks with destination coordinates — skipping coordinate resolution")
        return

    log(f"  Resolving {len(coords_bookmarks)} bookmark destinations via pdfplumber coordinates...")

    resolved_count = 0
    try:
        with pdfplumber.open(pdf_path) as pdf:
            total_pages = len(pdf.pages)
            for bm in coords_bookmarks:
                page_num = bm['page']  # 1-indexed
                if page_num < 1 or page_num > total_pages:
                    continue

                page = pdf.pages[page_num - 1]  # 0-indexed

                # Convert from PDF coordinate space to pdfplumber coordinate space
                # PDF: y=0 at bottom, increases upward
                # pdfplumber: y=0 at top, increases downward
                pdf_top = bm['dest_top']
                plumber_y = page.height - pdf_top

                # Page bounding box (some PDFs have non-zero origins)
                px0, py0, px1, py1 = page.bbox

                # When plumber_y is near the top of the page content area,
                # the bookmark is a "go to page top" destination. In that case,
                # search a larger region to find the first heading text.
                near_top = (plumber_y - py0) < 20  # within 20pt of content top

                if near_top:
                    # Grab the top ~200pt of the page (heading zone)
                    y_min = py0
                    y_max = min(py1, py0 + 200)
                else:
                    # Narrow band around the specific destination coordinate
                    tolerance_up = 5
                    tolerance_down = 50
                    y_min = max(py0, plumber_y - tolerance_up)
                    y_max = min(py1, plumber_y + tolerance_down)

                x_min = px0
                x_max = px1

                try:
                    # Use crop() not within_bbox(): crop clips text that
                    # intersects the region, while within_bbox requires full
                    # containment (misses headings whose bounding box extends
                    # beyond the tolerance band).
                    cropped = page.crop((x_min, y_min, x_max, y_max))
                    text = cropped.extract_text()
                except Exception:
                    text = None

                if text and text.strip():
                    clean = text.strip()
                    if near_top:
                        # For top-of-page destinations, take only the first
                        # line(s) — the heading, not body text below it.
                        lines = clean.split('\n')
                        # Take lines until we hit one that looks like body text
                        # (long paragraph line), max 3 lines for multi-line headings
                        heading_lines = []
                        for line in lines[:3]:
                            if len(line.strip()) > 80:
                                break  # body text
                            heading_lines.append(line.strip())
                            if len(heading_lines) >= 2 and len(line.strip()) < 5:
                                break  # short separator line
                        clean = ' '.join(heading_lines).strip()

                    # Only keep if it looks like a heading (short, not a full paragraph)
                    if clean and len(clean) <= 150:
                        bm['dest_text'] = clean
                        resolved_count += 1

    except Exception as e:
        log(f"  [WARN] pdfplumber coordinate resolution failed: {e}")
        return

    log(f"  Coordinate resolution: {resolved_count}/{len(coords_bookmarks)} bookmarks resolved to text")
    if resolved_count > 0:
        for bm in bookmarks:
            if 'dest_text' in bm:
                log(f"    p.{bm['page']}: '{bm.get('dest_text', '')[:60]}' (bookmark: '{bm['title'][:40]}')")


def extract_pdf_links(pdf_path, log):
    """Extract hyperlinks from PDF with bounding boxes per page.

    Uses PyMuPDF to read /Link annotations: external URI links (kind==2).
    Internal GoTo links (kind==1) are only counted: they do not reach the
    book (EB-498), and written into the text their markup misled the line
    joining and the heading step (EB-499).

    Coordinates are converted from PyMuPDF's top-left origin to pdfminer's
    bottom-left origin (y increases upward).

    Returns:
        dict mapping page_number (1-based) to list of link dicts:
        [{'uri': str, 'rect': (x0, y0, x1, y1)}]
        Returns empty dict if pymupdf is not installed or no links found.
    """
    try:
        import pymupdf
    except ImportError:
        log("  [INFO] pymupdf not installed — hyperlink preservation unavailable")
        return {}

    links_by_page = {}
    total_links = 0
    total_internal = 0
    pages_with_links = set()

    try:
        doc = pymupdf.open(pdf_path)
        try:
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                page_height = page.rect.height
                page_links = []

                for link in page.get_links():
                    kind = link.get('kind')
                    rect = link.get('from')
                    if rect is None:
                        continue

                    # Convert rect from PyMuPDF (top-left origin, y down) to
                    # pdfminer (bottom-left origin, y up)
                    pdfminer_rect = (
                        rect.x0,
                        page_height - rect.y1,   # pdfminer y0 (bottom)
                        rect.x1,
                        page_height - rect.y0,   # pdfminer y1 (top)
                    )

                    if kind == 2:
                        # External URI link (LINK_URI)
                        uri = link.get('uri', '').strip()
                        if not uri:
                            continue
                        if uri.lower().startswith('javascript:'):
                            continue
                        page_links.append({'uri': uri, 'rect': pdfminer_rect})
                        total_links += 1
                        pages_with_links.add(page_idx)

                    elif kind == 1:
                        # Internal GoTo link (LINK_GOTO) — target page jump
                        target_page = link.get('page', -1)
                        if target_page < 0:
                            continue
                        total_internal += 1
                        pages_with_links.add(page_idx)

                if page_links:
                    links_by_page[page_idx + 1] = page_links  # 1-based
        finally:
            doc.close()
    except Exception as e:
        log(f"  [WARN] Failed to extract PDF links: {e}")
        return {}

    if total_links > 0 or total_internal > 0:
        parts = []
        if total_links > 0:
            parts.append(f"{total_links} external")
        if total_internal > 0:
            parts.append(f"{total_internal} internal (left out)")
        log(f"  Hyperlinks: found {', '.join(parts)} across {len(pages_with_links)} pages")

    return links_by_page


def _small_image_places(doc):
    """Where each page has a picture of less than 3% of its area: one box per page and picture."""
    places = []
    for page in doc:
        area = page.rect.width * page.rect.height
        for info in page.get_image_info():
            x0, y0, x1, y1 = info["bbox"]
            if 0 < (x1 - x0) * (y1 - y0) < area * 0.03:
                places.append((x0, y0, x1, y1))
    return places


_TURNED_ORIENTATIONS = ("rot90", "rot270", "transpose", "transverse")


def _placement_orientation(transform):
    """How a page draws a picture, from PyMuPDF's placement transform (EB-144).

    ``transform`` is ``(a, b, c, d, e, f)`` from ``page.get_image_info()``: it maps the stored image, as
    fractions (u across the columns, v down the rows), to the page in top-left, y-down units, without the
    page's /Rotate:  x = a*u + c*v + e,  y = b*u + d*v + f.  An upright placement has a > 0 and d > 0.

    Returns 'identity', 'flip' (upside down), 'mirror' (left to right), 'rot180', 'rot90' (counter-clockwise),
    'rot270' (clockwise), 'transpose' or 'transverse' (a turn with a mirror), or 'other' for anything that is
    not a flip or a quarter turn (a real skew or an angle, or a picture with no size).
    """
    try:
        a, b, c, d = (float(v) for v in tuple(transform)[:4])
    except (TypeError, ValueError):
        return "other"
    near = 0.02                                   # a tilt under 2% of the side is a rounding of the matrix
    if abs(a) > 0 and abs(d) > 0 and abs(b) <= near * abs(a) and abs(c) <= near * abs(d):
        return {(True, True): "identity", (True, False): "flip",
                (False, True): "mirror", (False, False): "rot180"}[(a > 0, d > 0)]
    if abs(b) > 0 and abs(c) > 0 and abs(a) <= near * abs(b) and abs(d) <= near * abs(c):
        return {(True, True): "rot90", (False, False): "rot270",
                (False, True): "transpose", (True, False): "transverse"}[(b < 0, c > 0)]
    return "other"


def _orient_image_bytes(image_bytes, ext, orientation, log):
    """Turn a saved picture's pixels to match ``orientation``; same format, JPEG at quality 95.

    Returns ``(bytes, ext, (width, height))``, or ``None`` when the picture cannot be turned (it stays as
    saved, and the log says so).
    """
    try:
        import io
        from PIL import Image as _PILImage
        ops = {"flip": _PILImage.Transpose.FLIP_TOP_BOTTOM, "mirror": _PILImage.Transpose.FLIP_LEFT_RIGHT,
               "rot180": _PILImage.Transpose.ROTATE_180, "rot90": _PILImage.Transpose.ROTATE_90,
               "rot270": _PILImage.Transpose.ROTATE_270, "transpose": _PILImage.Transpose.TRANSPOSE,
               "transverse": _PILImage.Transpose.TRANSVERSE}
        with _PILImage.open(io.BytesIO(image_bytes)) as pil_img:
            fmt = pil_img.format
            icc = pil_img.info.get("icc_profile")
            turned = pil_img.transpose(ops[orientation])
            buf = io.BytesIO()
            if fmt == "JPEG":
                turned.save(buf, format="JPEG", quality=95, icc_profile=icc)
            elif fmt == "PNG":
                turned.save(buf, format="PNG", icc_profile=icc)
            else:
                raise ValueError(f"unexpected format {fmt}")
            return buf.getvalue(), ext, turned.size
    except Exception as e:
        log(f"  [warn] image orientation ({orientation}) failed, saved as stored: {e}")
        return None


def _page_placements(page):
    """Each picture placement on ``page`` as ``(xref, bbox, orientation)``, in the order PyMuPDF lists them."""
    try:
        infos = page.get_image_info(xrefs=True)
    except Exception:
        return []
    return [(info.get("xref", 0), tuple(info["bbox"]), _placement_orientation(info.get("transform")))
            for info in infos if info.get("bbox") is not None and info.get("transform") is not None]


def _first_placement(placements, xref, rect):
    """The orientation of the placement at ``rect`` (the first one PyMuPDF reports for ``xref``), or None."""
    box = (rect.x0, rect.y0, rect.x1, rect.y1)
    for p_xref, bbox, orientation in placements:
        if p_xref == xref and all(abs(a - b) <= 0.5 for a, b in zip(bbox, box)):
            return orientation
    return None


PAGE_TEXT_SHARE = 0.9      # EB-184: a 1-bit picture holding this share of its page's text-layer characters


def _is_one_bit(doc, img_info):
    """A picture stored at 1 bit a pixel: an image mask, or 1 bit per component (JBIG2, CCITT)."""
    if len(img_info) > 4 and img_info[4] == 1:
        return True
    try:
        return doc.xref_get_key(img_info[0], "ImageMask")[1] == "true"
    except Exception:
        return False


def _text_layer_words(page):
    """``(x0, y0, x1, y1, characters)`` for each word of the page's text layer (hidden text included)."""
    try:
        return [(w[0], w[1], w[2], w[3], len(w[4])) for w in page.get_text("words")]
    except Exception:
        return []


def _holds_page_text(words, rect, share=PAGE_TEXT_SHARE):
    """True when ``rect`` holds at least ``share`` of the page's text-layer characters, a word counting
    where its middle is. A page without a text layer gives no evidence: False."""
    total = sum(n for *_, n in words)
    if not total:
        return False
    inside = sum(n for x0, y0, x1, y1, n in words
                 if rect.x0 <= (x0 + x1) / 2 <= rect.x1 and rect.y0 <= (y0 + y1) / 2 <= rect.y1)
    return inside >= share * total


def extract_pdf_images(pdf_path, output_dir, log, min_width=100, min_height=100,
                       min_size_kb=3, skip_full_page=True, max_page_share=None, skip_page_text=True):
    """Extract embedded images from a PDF, saving to output_dir/images/.

    Uses PyMuPDF for reliable image extraction with bounding box positions.
    Filters out tiny decorative images, very small files, page-spanning scan
    images, and duplicate images (same xref appearing on multiple pages).

    ``max_page_share`` (books read by OCR, EB-412) also skips an image that covers more than this
    share of its page: it is the scan of the page whose text we already have. It skips stamps too:
    "Digitized by ..." is a small picture at the same spot on every page, each with its own specks.

    ``skip_page_text`` (EB-184) skips a 1-bit picture (an image mask, or 1 bit per component, such as
    JBIG2 or CCITT) whose box holds at least 90% of its page's text-layer characters: a scan's picture
    of the text the book already has (Kass, Schurer). Saved, each showed as a dark box and the Kindle
    file grew to 50 times the PDF. A page without a text layer keeps its pictures. Books laid out from
    OCR pass False: their pictures are EB-443's.

    Returns:
        dict mapping page_number (1-based) to list of image dicts:
        {1: [{'path': 'images/img_001_01.jpg', 'rect': (x0, y0, x1, y1),
              'width': W, 'height': H, 'size_kb': float}]}
        Coordinates are in pdfminer coordinate space (bottom-left origin, y-up).
    """
    try:
        import pymupdf
    except ImportError:
        log("  [INFO] pymupdf not installed — image extraction unavailable")
        return {}

    images_dir = os.path.join(output_dir, 'images')
    os.makedirs(images_dir, exist_ok=True)

    images_by_page = {}
    seen_xrefs = set()
    small_images = []
    total_extracted = 0
    total_skipped = 0
    saved_orientation = {}       # xref -> how its first placement draws it (EB-144)
    n_oriented = n_angled = n_unknown = n_later = 0
    n_page_text = 0              # 1-bit pictures of their page's text (EB-184)

    try:
        doc = pymupdf.open(pdf_path)
        try:
            for page_idx in range(len(doc)):
                page = doc[page_idx]
                page_height = page.rect.height
                page_width = page.rect.width
                page_images = []
                placements = None
                page_words = None        # read only for a page with a 1-bit picture (EB-184)
                if max_page_share and page_idx == 0:
                    small_images = _small_image_places(doc)

                image_list = page.get_images(full=True)

                # Collect SMask xrefs — these are alpha masks, not content images
                smask_xrefs = set()
                for img_info in image_list:
                    smask_xref = img_info[1] if len(img_info) > 1 else 0
                    if smask_xref:
                        smask_xrefs.add(smask_xref)

                for img_index, img_info in enumerate(image_list):
                    xref = img_info[0]

                    # Skip SMask (alpha channel) images
                    if xref in smask_xrefs:
                        total_skipped += 1
                        continue

                    # Skip duplicate xrefs (logos, watermarks reused across pages)
                    if xref in seen_xrefs:
                        total_skipped += 1
                        if xref in saved_orientation:
                            if placements is None:
                                placements = _page_placements(page)
                            n_later += sum(1 for p_xref, _, o in placements
                                           if p_xref == xref and o != saved_orientation[xref])
                        continue
                    seen_xrefs.add(xref)

                    try:
                        base_image = doc.extract_image(xref)
                    except Exception:
                        continue
                    if not base_image or not base_image.get("image"):
                        continue

                    img_width = base_image.get("width", 0)
                    img_height = base_image.get("height", 0)

                    # Skip tiny decorative images
                    if img_width < min_width or img_height < min_height:
                        total_skipped += 1
                        continue

                    # Skip very small files (spacers, 1-pixel lines, etc.)
                    img_size_kb = len(base_image["image"]) / 1024
                    if img_size_kb < min_size_kb:
                        total_skipped += 1
                        continue

                    # Get bounding box on page
                    try:
                        rects = page.get_image_rects(img_info)
                    except Exception:
                        rects = []
                    if not rects:
                        total_skipped += 1
                        continue
                    r = rects[0]  # use first rect

                    # Skip full-page scan images
                    if skip_full_page:
                        rect_w = r.x1 - r.x0
                        rect_h = r.y1 - r.y0
                        if rect_w > page_width * 0.9 and rect_h > page_height * 0.9:
                            total_skipped += 1
                            continue
                        if max_page_share and rect_w * rect_h > page_width * page_height * max_page_share:
                            total_skipped += 1
                            continue
                    if sum(all(abs(a - b) <= 8 for a, b in zip(place, (r.x0, r.y0, r.x1, r.y1)))
                           for place in small_images) >= 3:
                        total_skipped += 1
                        continue

                    # A scan's 1-bit picture of its page's text (EB-184): the text layer is already the book.
                    if skip_page_text and _is_one_bit(doc, img_info):
                        if page_words is None:
                            page_words = _text_layer_words(page)
                        if _holds_page_text(page_words, r):
                            n_page_text += 1
                            continue

                    # How the page draws this picture, from its first placement (EB-144). The transform is
                    # the page's own for that placement: PyMuPDF reports it in the content's coordinates,
                    # without the page's /Rotate, so a turned sheet does not turn its pictures.
                    if placements is None:
                        placements = _page_placements(page)
                    orientation = _first_placement(placements, xref, r)
                    if orientation is None:
                        n_unknown += 1
                    elif orientation == "other":
                        n_angled += 1
                    saved_orientation[xref] = orientation
                    n_later += sum(1 for p_xref, bbox, o in placements
                                   if p_xref == xref and o != orientation
                                   and not all(abs(a - b) <= 0.5 for a, b in zip(bbox, (r.x0, r.y0, r.x1, r.y1))))

                    # Save image — convert JPEG2000/CMYK to standard JPEG/PNG
                    ext = base_image["ext"]
                    image_bytes = base_image["image"]
                    needs_conversion = ext in ('jpx', 'jp2', 'j2k') or ext not in ('png', 'jpeg', 'jpg', 'jpe')

                    if needs_conversion:
                        converted = False
                        try:
                            from PIL import Image as _PILImage
                            import io
                            with _PILImage.open(io.BytesIO(image_bytes)) as pil_img:
                                # Convert non-RGB modes to RGB for JPEG compatibility
                                if pil_img.mode in ('CMYK', 'RGBA', 'LA', 'PA', 'P', 'I', 'F'):
                                    pil_img = pil_img.convert('RGB')
                                elif pil_img.mode == 'L':
                                    pass  # Grayscale is fine for JPEG
                                elif pil_img.mode != 'RGB':
                                    pil_img = pil_img.convert('RGB')
                                buf = io.BytesIO()
                                pil_img.save(buf, format='JPEG', quality=85)
                                image_bytes = buf.getvalue()
                                ext = 'jpeg'
                                converted = True
                        except Exception as e:
                            log(f"  [warn] image format conversion failed: {e}")
                        # Fallback: render via PyMuPDF Pixmap (lossless PNG)
                        if not converted:
                            try:
                                pix = pymupdf.Pixmap(doc, xref)
                                if pix.alpha:
                                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                                image_bytes = pix.tobytes("png")
                                ext = 'png'
                                pix = None
                            except Exception:
                                total_skipped += 1
                                continue  # Skip entirely — undecodable image

                    if orientation in ("flip", "mirror", "rot180") + _TURNED_ORIENTATIONS:
                        turned = _orient_image_bytes(image_bytes, ext, orientation, log)
                        if turned is not None:
                            image_bytes, ext, (img_width, img_height) = turned
                            n_oriented += 1

                    filename = f"img_{page_idx + 1:03d}_{img_index:02d}.{ext}"
                    filepath = os.path.join(images_dir, filename)

                    with open(filepath, 'wb') as f:
                        f.write(image_bytes)

                    # Convert to pdfminer coordinates
                    pdfminer_rect = (
                        r.x0,
                        page_height - r.y1,   # pdfminer y0 (bottom)
                        r.x1,
                        page_height - r.y0,   # pdfminer y1 (top)
                    )

                    page_images.append({
                        'path': f'images/{filename}',
                        'rect': pdfminer_rect,
                        'width': img_width,
                        'height': img_height,
                        'size_kb': round(img_size_kb, 1),
                        '_pymupdf_rect_bottom': r.y1,  # PyMuPDF y (top-left origin)
                    })
                    total_extracted += 1

                # Best-effort caption detection for images on this page
                if page_images:
                    _caption_prefixes = ('figure', 'fig.', 'fig ', 'table', 'chart',
                                         'map', 'plate', 'photo', 'illustration')
                    try:
                        blocks = page.get_text("blocks")  # (x0, y0, x1, y1, text, block_no, block_type)
                        for img_info in page_images:
                            if 'caption' in img_info:
                                continue
                            img_bottom_y = img_info['_pymupdf_rect_bottom']
                            # Find the closest text block below the image (within 30pt)
                            best_caption = None
                            best_dist = 999
                            for bx0, by0, bx1, by1, btxt, bno, btype in blocks:
                                if btype != 0:  # text blocks only
                                    continue
                                btxt = btxt.strip()
                                if not btxt or len(btxt) > 200:
                                    continue
                                dist = by0 - img_bottom_y
                                if 0 < dist < 30 and dist < best_dist:
                                    if (btxt.lower().startswith(_caption_prefixes)
                                            or len(btxt) < 150):
                                        best_caption = btxt.replace('\n', ' ').strip()
                                        best_dist = dist
                            if best_caption and best_caption.lower().startswith(_caption_prefixes):
                                img_info['caption'] = normalize_encoding(best_caption)[0]
                    except Exception as e:
                        log(f"  [warn] caption extraction failed: {e}")
                    # Clean up internal key
                    for img_info in page_images:
                        img_info.pop('_pymupdf_rect_bottom', None)
                    images_by_page[page_idx + 1] = page_images
        finally:
            doc.close()
    except Exception as e:
        log(f"  [WARN] Image extraction failed: {e}")
        return {}

    if total_extracted > 0:
        log(f"  Images: extracted {total_extracted} across {len(images_by_page)} pages"
            f" ({total_skipped} skipped: small/full-page/duplicate)")
        if n_oriented or n_angled or n_unknown or n_later:
            log(f"  Images: {n_oriented} oriented to match the page (flip or turn), "
                f"{n_angled} placed at an angle (saved as stored), "
                f"{n_unknown} placement not found (saved as stored), "
                f"{n_later} later placement(s) drawn another way (first placement kept)")
    elif total_skipped > 0:
        log(f"  Images: none suitable ({total_skipped} skipped: small/full-page/duplicate)")
    if n_page_text:
        log(f"  Images: {n_page_text} left out as pictures of their page's text "
            f"(1-bit, holding {PAGE_TEXT_SHARE:.0%} or more of the page's text-layer characters)")

    return images_by_page


def _inject_images_into_html(html, page_images, log):
    """Post-process HTML to insert <figure> tags after page anchors.

    Used when serving from extraction cache — the cached HTML predates image
    extraction, so images must be injected after the fact.
    Strips any existing <figure>/<div class="book-image"> image tags first
    to prevent duplicates when the cache holds stale image references.
    """
    if not page_images:
        return html
    # Remove existing image tags to prevent duplicates from stale cache
    html = re.sub(r'<figure><img\s+src="images/[^"]*"[^>]*/>\s*(?:<figcaption>[^<]*</figcaption>\s*)?</figure>\s*', '', html)
    html = re.sub(r'<div class="book-image"><img\s+src="images/[^"]*"[^>]*/>\s*</div>\s*', '', html)
    injected = 0
    for page_num in sorted(page_images):
        anchor = f'<a id="page_{page_num}"></a>'
        if anchor not in html:
            continue
        img_html = ''
        for img in page_images[page_num]:
            cap = img.get('caption', '')
            if cap:
                cap_esc = re.sub(r'  +', ' ', re.sub(r'<[^>]+>', '', cap))
                img_html += f'<figure><img src="{img["path"]}" alt="{cap_esc}"/><figcaption>{cap_esc}</figcaption></figure>\n'
            else:
                img_html += f'<figure><img src="{img["path"]}" alt=""/></figure>\n'
            injected += 1
        html = html.replace(anchor, anchor + '\n' + img_html, 1)
    if injected > 0:
        log(f"  Images injected into cached HTML: {injected}")
    return html


def _heading_id(text, counter):
    """Generate a stable, unique heading anchor ID from heading text."""
    clean = re.sub(r'<[^>]+>', '', text)  # strip any inner HTML tags
    slug = re.sub(r'[^a-z0-9]+', '-', clean.lower().strip()).strip('-')[:60]
    counter[0] += 1
    return f"heading_{counter[0]}_{slug}" if slug else f"heading_{counter[0]}"


def _inject_heading_ids(html, log=None):
    """Add id= attributes to all <h1>/<h2>/<h3> tags and build a heading registry.

    Scans the HTML for page anchors (<a id="page_N">) to track which page
    each heading belongs to.  Returns (html_with_ids, heading_registry) where
    heading_registry maps page_number → [heading_id, ...].
    """
    counter = [0]
    registry = {}   # page_number → [heading_id, ...]
    current_page = [0]
    total_headings = [0]

    def _replace_heading(match):
        tag = match.group(1)
        content = match.group(2)
        hid = _heading_id(content, counter)
        registry.setdefault(current_page[0], []).append(hid)
        total_headings[0] += 1
        return f'<{tag} id="{hid}">{content}</{tag}>'

    lines = html.split('\n')
    for i, line in enumerate(lines):
        page_match = re.search(r'<a id="page_(\d+)">', line)
        if page_match:
            current_page[0] = int(page_match.group(1))
        lines[i] = re.sub(r'<(h[123])>(.*?)</\1>', _replace_heading, line)
    html = '\n'.join(lines)

    if log and total_headings[0] > 0:
        pages_with = len(registry)
        log(f"  Heading anchors: {total_headings[0]} IDs generated across {pages_with} pages")

    return html, registry


# EB-498: the beginning and the end of a web link, only inside _take_out_escaped_links. Unicode keeps these two for a
# program's own use: no text has them.
_WEB_LINK_BEGINS, _WEB_LINK_ENDS = '\ufdd1', '\ufdd2'
_TAG_PAT = re.compile(r'(<[^>]*>)')
_INLINE_TAGS = frozenset(('a', 'em', 'strong', 'sup', 'sub', 'span'))


def _tag_name(tag):
    """'p' for ``<p class="x">`` and for ``</p>``, '' for a comment."""
    m = re.match(r'</?([a-z]+[1-6]?)', tag)
    return m.group(1) if m else ''


def _counted(char):
    """Whether a character of the text counts for the place of a web link: any but white space and full stops, which
    the note linker may put after a note's number."""
    return char != '.' and not char.isspace()


def _web_address(written):
    """The address of a link as the text holds it (escaped twice: by the line builder and by _html_escape), ready for
    an ``href``; '' when it is not on the web. A reader on a Kindle can open nothing else: not a page of the PDF,
    a news group or a mail address."""
    address = unescape(unescape(written)).strip()
    try:
        parts = urlsplit(address)               # gives the scheme in small letters, also of "HTTPS://..."
        on_the_web = parts.scheme in ('http', 'https') and '.' in (parts.hostname or '')
    except ValueError:                          # "http://[lodge"
        return ''
    return escape(re.sub(r'\s+', '%20', address), quote=True) if on_the_web else ''


def _take_out_escaped_links(html, log, web_links=None):
    """Take escaped ``<a href="...">text</a>`` markup out of the book's text and keep the text (SCRUM-301).

    The markup is the extractor's own: extract_with_pdfminer_html writes a PDF's links into the text, and
    _html_escape, which keeps only <sup>, <em> and <strong>, escapes them. Left in, a reader sees the markup.
    Run it before the notes are linked (EB-497): a note whose number is a link begins with the markup and not with
    its number, and the note linker does not see it. Links to the PDF's own pages, as note numbers often are, no
    longer reach the text at all (EB-499).

    ``web_links`` (EB-498): a list that gets [first, end, address, text] for each web link, its place counted in
    characters of the text (see _counted). _put_in_web_links makes links of them once the notes are linked. The HTML
    that comes back is the same with and without the list, so the note linker never meets a web link.
    """
    taken = 0
    addresses = []

    def _text_only(m):
        nonlocal taken
        taken += 1
        address = _web_address(m.group(1)) if web_links is not None else ''
        if not address:
            return m.group(2)
        addresses.append(address)
        return f'{_WEB_LINK_BEGINS}{m.group(2)}{_WEB_LINK_ENDS}'
    # Not inside <pre>: a code listing may show link markup, and it stays as printed (EB-363).
    html = _apply_outside_code(html, lambda chunk: re.sub(
        r'&lt;a href="([^"]*)"&gt;(.*?)&lt;/a&gt;', _text_only, chunk, flags=re.DOTALL))
    if addresses:
        html = _note_web_links(html, addresses, web_links)
    if taken:
        # Collapse double spaces left by stripped tag boundaries
        html = _apply_outside_code(html, lambda chunk: re.sub(r'  +', ' ', chunk))   # not in <pre> (EB-363)
        log(f"  Stripped {taken} escaped <a href> markup instances (SCRUM-301)")
    return html


def _note_web_links(html, addresses, web_links):
    """Write down where the marked links stand, and take the marks out. A link ends with its paragraph: its end may
    be lost with a line that is left out. One that goes on over the next printed line is one link."""
    count = begun = 0
    text = None                                 # the counted characters of the link that is open
    out = []

    def _end():
        nonlocal text
        if text:
            first, address = count - len(text), addresses[begun - 1]
            if web_links and web_links[-1][1:3] == [first, address]:
                web_links[-1][1] = count
                web_links[-1][3] += text
            else:
                web_links.append([first, count, address, text])
        text = None
    for piece in re.split(f'(<[^>]*>|[{_WEB_LINK_BEGINS}{_WEB_LINK_ENDS}])', html):
        if piece == _WEB_LINK_BEGINS:
            text, begun = '', begun + 1
        elif piece == _WEB_LINK_ENDS:
            _end()
        else:
            if not piece.startswith('<'):
                counted = ''.join(filter(_counted, piece))
                count += len(counted)
                if text is not None:
                    text += counted
            elif piece.startswith('</') and _tag_name(piece) not in _INLINE_TAGS:
                _end()
            out.append(piece)
    return ''.join(out)


def _put_in_web_links(html, web_links, log):
    """Make links again of the web links that _take_out_escaped_links wrote down (EB-498).

    Each piece of text between two tags that a link covers becomes a link of its own: so a link never crosses the end
    of an italic run and never holds a note link or a page anchor. A heading holds none, because Calibre builds the
    contents list from the headings. A link whose text does not stand in its place any more is left out.
    """
    if not web_links:
        return html
    text = ''.join(filter(_counted, _TAG_PAT.sub('', html)))
    found = [link for link in web_links if text[link[0]:link[1]] == link[3]]
    if len(found) < len(web_links):
        log(f"  [WARN] {len(web_links) - len(found)} web links left out: the text has changed since they were read "
            f"(EB-498)")
    web_links = found
    count = at = written = 0
    addresses = set()
    in_link = in_heading = False
    out = []
    for piece in _TAG_PAT.split(html):
        if piece.startswith('<'):
            name = _tag_name(piece)
            if name == 'a':
                in_link = not piece.startswith('</')
            elif re.fullmatch(r'h[1-6]', name):
                in_heading = not piece.startswith('</')
            out.append(piece)
            continue
        places = [i for i, char in enumerate(piece) if _counted(char)]
        done = 0
        while places and at < len(web_links) and web_links[at][0] < count + len(places):
            first, end, address, _ = web_links[at]
            covered = places[max(first - count, 0):max(end - count, 0)]
            if covered and not in_link and not in_heading:
                out += [piece[done:covered[0]], f'<a href="{address}">', piece[covered[0]:covered[-1] + 1], '</a>']
                done = covered[-1] + 1
                written += 1
                addresses.add(address)
            if end > count + len(places):
                break                           # it goes on behind the next tag
            at += 1
        out.append(piece[done:])
        count += len(places)
    log(f"  Web links: {written} in the text, to {len(addresses)} addresses (EB-498)")
    return ''.join(out)


def detect_pdf_type(pdf_path, log):
    """Detect whether a PDF contains extractable text or is image-only (scanned).

    Samples pages evenly through the document and checks text density.
    Returns dict with 'pdf_type' ('structured' or 'image'), stats.
    """
    try:
        from pypdf import PdfReader
    except ImportError:
        log("  pypdf not installed -- assuming structured PDF")
        return {'pdf_type': 'structured', 'avg_chars_per_page': -1,
                'pages_sampled': 0, 'total_pages': 0}

    try:
        reader = PdfReader(pdf_path)
        total_pages = len(reader.pages)

        if total_pages == 0:
            log("  PDF type detection: empty PDF (0 pages)")
            return {'pdf_type': 'image', 'avg_chars_per_page': 0,
                    'pages_sampled': 0, 'total_pages': 0}

        # Sample up to 10 pages evenly distributed through the document
        if total_pages <= 5:
            sample_indices = list(range(total_pages))
        else:
            num_samples = min(10, total_pages)
            sample_indices = [int(total_pages * (i + 1) / (num_samples + 1))
                              for i in range(num_samples)]
            # Clamp to valid range
            sample_indices = [min(i, total_pages - 1) for i in sample_indices]
            # Deduplicate while preserving order
            seen = set()
            sample_indices = [i for i in sample_indices if not (i in seen or seen.add(i))]

        total_chars = 0
        for idx in sample_indices:
            try:
                text = reader.pages[idx].extract_text() or ''
                non_ws = len(re.sub(r'\s', '', text))
                total_chars += non_ws
            except Exception:
                pass  # skip unreadable pages

        avg_chars = total_chars / len(sample_indices) if sample_indices else 0
        pdf_type = 'structured' if avg_chars >= 50 else 'image'

        log(f"  PDF type detection: {pdf_type} (avg {avg_chars:.0f} chars/page "
            f"from {len(sample_indices)}/{total_pages} pages)")

        return {
            'pdf_type': pdf_type,
            'avg_chars_per_page': avg_chars,
            'pages_sampled': len(sample_indices),
            'total_pages': total_pages,
        }
    except Exception as e:
        log(f"  PDF type detection failed: {e} -- assuming structured")
        return {'pdf_type': 'structured', 'avg_chars_per_page': -1,
                'pages_sampled': 0, 'total_pages': 0}


def _page_column_bounds(page, page_width=None):
    """Whether a PyMuPDF page shows two columns: the per-page test of detect_column_layout (EB-387 made it a function
    of its own, to run it on every page of a book read single-column).

    Returns the column boundaries [(x0, x1), (x0, x1)] when the page's text blocks fall in a left and a right
    cluster, else None. ``page_width`` sizes the histogram's bins: detect_column_layout passes the width of its first
    sample page, for the same bins on every sample; by default the page's own.
    """
    if page_width is None:
        page_width = page.rect.width
    blocks = page.get_text("blocks")
    # block format: (x0, y0, x1, y1, text, block_no, block_type)
    page_height = page.rect.height
    page_width_local = page.rect.width
    text_blocks = [b for b in blocks
                   if b[6] == 0                                     # text blocks only
                   and len((b[4] or '').strip()) >= 50              # not too short
                   and b[1] / page_height <= 0.88                   # exclude bottom 12% (footnotes)
                   and (b[2] - b[0]) / page_width_local <= 0.70]   # exclude full-width blocks

    if len(text_blocks) < 2:
        return None  # too few blocks to classify this page

    # Special case: exactly 2 blocks with one clearly left and one clearly right
    # is direct evidence of two-column layout (each column is a single large block).
    # Check that one block's x0 is in the left 45% and the other in the right 45%
    # of the page, with a gap of at least 10% of page width between them.
    if len(text_blocks) == 2:
        b_left, b_right = sorted(text_blocks, key=lambda b: b[0])
        left_x0 = b_left[0]
        right_x0 = b_right[0]
        gap_ratio = (right_x0 - left_x0) / page_width_local
        left_in_left_half = left_x0 < page_width_local * 0.45
        right_in_right_half = right_x0 > page_width_local * 0.45
        if left_in_left_half and right_in_right_half and gap_ratio >= 0.10:
            col1_start = 0
            col1_end = right_x0 - (page_width_local * 0.02)
            col2_start = right_x0
            col2_end = page_width_local
            return [(col1_start, col1_end), (col2_start, col2_end)]
        return None  # handled the 2-block case

    x0_values = [b[0] for b in text_blocks]

    # Histogram approach: divide page width into 20 bins, find the gap
    bin_width = page_width / 20
    histogram = [0] * 20
    for x0 in x0_values:
        bin_idx = min(int(x0 / bin_width), 19)
        histogram[bin_idx] += 1

    # Find left cluster (bins 1-8) and right cluster (bins 9-16)
    left_bins  = [(i, histogram[i]) for i in range(0, 9)  if histogram[i] > 0]
    right_bins = [(i, histogram[i]) for i in range(9, 20) if histogram[i] > 0]

    if left_bins and right_bins:
        left_peak_bin  = max(left_bins,  key=lambda x: x[1])[0]
        right_peak_bin = max(right_bins, key=lambda x: x[1])[0]
        gap = (right_peak_bin - left_peak_bin) * bin_width
        gap_threshold = page_width * 0.15  # gap must be >15% of page width

        if gap >= gap_threshold:
            col1_start = 0
            col1_end   = left_peak_bin * bin_width + bin_width * 2
            col2_start = right_peak_bin * bin_width - bin_width
            col2_end   = page_width
            return [(col1_start, col1_end), (col2_start, col2_end)]
    return None


def detect_column_layout(pdf_path, log, sample_pages=8):
    """Detect whether a PDF uses a multi-column layout by analyzing text block positions.

    Uses PyMuPDF to extract text blocks with coordinates, then checks whether blocks
    cluster into distinct x-coordinate ranges (indicating columns).

    Returns:
        dict with keys:
            'is_multicolumn': bool
            'num_columns': int (1, 2, or 3)
            'column_boundaries': list of (x_start, x_end) tuples
            'confidence': float (0.0 to 1.0)
            'page_width': float
    """
    try:
        import pymupdf
    except ImportError:
        log("  [WARN] pymupdf not installed — column detection unavailable")
        log("  [WARN] Run: python -m pip install pymupdf")
        return {'is_multicolumn': False, 'num_columns': 1,
                'column_boundaries': [], 'confidence': 0.0, 'page_width': 0.0}

    try:
        doc = pymupdf.open(pdf_path)
        total_pages = len(doc)

        # Skip first 5 pages (often title/TOC with different layout)
        start_page = min(5, max(0, total_pages // 2))
        n_sample = min(sample_pages, total_pages - start_page)
        if n_sample <= 0:
            doc.close()
            return {'is_multicolumn': False, 'num_columns': 1,
                    'column_boundaries': [], 'confidence': 0.0, 'page_width': 0.0}

        # Evenly sample pages from the body of the document
        sample_indices = [start_page + int(i * (total_pages - start_page) / n_sample)
                          for i in range(n_sample)]
        sample_indices = list(dict.fromkeys(sample_indices))  # deduplicate

        # page_width: used for histogram bins only — first sample page is intentional for consistency across the loop.
        # Per-page actual width is computed by _page_column_bounds as page_width_local (used only for the full-width
        # filter).
        page_width = doc[sample_indices[0]].rect.width
        pages_with_two_clusters = 0
        column_boundaries_list = []

        for pg_idx in sample_indices:
            bounds = _page_column_bounds(doc[pg_idx], page_width)
            if bounds:
                pages_with_two_clusters += 1
                column_boundaries_list.append(bounds)

        doc.close()

        confidence = pages_with_two_clusters / len(sample_indices) if sample_indices else 0.0
        is_multicolumn = confidence >= 0.6

        # Use median column boundaries across sampled pages for consistency
        if column_boundaries_list:
            col_bounds = column_boundaries_list[len(column_boundaries_list) // 2]
        else:
            col_bounds = []

        log(f"  Column detection: {pages_with_two_clusters}/{len(sample_indices)} pages "
            f"show 2-column layout (confidence: {confidence:.0%})")

        return {
            'is_multicolumn': is_multicolumn,
            'num_columns': 2 if is_multicolumn else 1,
            'column_boundaries': col_bounds,
            'confidence': confidence,
            'page_width': page_width,
        }

    except Exception as e:
        log(f"  [WARN] Column layout detection failed: {e}")
        return {'is_multicolumn': False, 'num_columns': 1,
                'column_boundaries': [], 'confidence': 0.0, 'page_width': 0.0}


def detect_image_density(pdf_path, log, sample_pages=10):
    """Detect embedded image density in a PDF (DE-4).

    A PDF with ~1 image per page is likely a scan.
    Returns dict: {total_images, pages_sampled, images_per_page, likely_scan}
    """
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        total_pages = len(reader.pages)
        if total_pages == 0:
            return {'total_images': 0, 'pages_sampled': 0,
                    'images_per_page': 0, 'likely_scan': False}

        num_samples = min(sample_pages, total_pages)
        if total_pages <= sample_pages:
            sample_indices = list(range(total_pages))
        else:
            sample_indices = list(set(
                min(int(total_pages * (i + 1) / (num_samples + 1)), total_pages - 1)
                for i in range(num_samples)
            ))

        total_images = 0
        for idx in sample_indices:
            try:
                page = reader.pages[idx]
                resources = page.get('/Resources')
                if resources:
                    xobjects = resources.get('/XObject')
                    if xobjects:
                        xobj = xobjects.get_object() if hasattr(xobjects, 'get_object') else xobjects
                        if isinstance(xobj, dict):
                            for _, obj_ref in xobj.items():
                                try:
                                    obj = obj_ref.get_object() if hasattr(obj_ref, 'get_object') else obj_ref
                                    if isinstance(obj, dict) and obj.get('/Subtype') == '/Image':
                                        total_images += 1
                                except Exception:
                                    pass
            except Exception:
                pass

        images_per_page = total_images / len(sample_indices) if sample_indices else 0
        likely_scan = images_per_page >= 0.8 and total_images >= len(sample_indices) * 0.8

        return {
            'total_images': total_images,
            'pages_sampled': len(sample_indices),
            'images_per_page': round(images_per_page, 2),
            'likely_scan': likely_scan,
        }
    except Exception as e:
        log(f"  Image density detection failed: {e}")
        return {'total_images': 0, 'pages_sampled': 0,
                'images_per_page': 0, 'likely_scan': False}


def analyze_encoding_distribution(text, sample_size=10000):
    """Analyze character encoding distribution of extracted text (DE-5).

    Returns percentages of characters in different Unicode ranges.
    High latin_ext_pct correlates with encoding confusion.
    """
    if not text or len(text.strip()) < 50:
        return {'ascii_pct': 0, 'latin_ext_pct': 0, 'high_unicode_pct': 0,
                'control_chars': 0, 'replacement_chars': 0}

    text_len = len(text)
    start = text_len // 10
    end = min(start + sample_size, text_len * 9 // 10)
    sample = text[start:end] if end > start else text[:sample_size]

    total = len(sample)
    ascii_count = 0
    latin_ext = 0
    high_unicode = 0
    control = 0
    replacement = 0

    for ch in sample:
        cp = ord(ch)
        if cp == 0xFFFD:
            replacement += 1
        elif cp < 32 and ch not in ('\n', '\r', '\t'):
            control += 1
        elif cp < 128:
            ascii_count += 1
        elif cp < 256:
            latin_ext += 1
        else:
            high_unicode += 1

    return {
        'ascii_pct': round(ascii_count / max(total, 1) * 100, 1),
        'latin_ext_pct': round(latin_ext / max(total, 1) * 100, 1),
        'high_unicode_pct': round(high_unicode / max(total, 1) * 100, 1),
        'control_chars': control,
        'replacement_chars': replacement,
    }


def normalize_encoding(text, log=None):
    """Fix common encoding corruption patterns in extracted PDF text.

    Handles three main corruption types:
    1. Latin-1/Windows-1252 bytes misinterpreted as UTF-8 (mojibake)
       e.g., "\xe2\x80\x99" should be "\u2019", "\xc3\xa9" should be "é"
    2. Replacement characters (U+FFFD) from failed decoding
    3. Control characters that shouldn't appear in text

    Runs after extraction, before formatting. Non-destructive on clean text —
    only modifies characters that are clearly encoding artifacts.

    Returns: (cleaned_text, stats_dict)
        stats_dict: {replacements_made, mojibake_fixed, control_chars_removed,
                     replacement_chars_found}
    """
    if not text:
        return text, {'replacements_made': 0}

    if log is None:
        log = lambda msg: None

    stats = {
        'replacements_made': 0,
        'mojibake_fixed': 0,
        'control_chars_removed': 0,
        'replacement_chars_found': 0,
        'adobe_glyphs_fixed': 0,
    }

    # Adobe legacy expert-font glyphs (e.g. FournierExpertMT) survive PDF
    # extraction as PUA characters but render as boxes after font substitution.
    # Only these defined oldstyle-digit/small-cap ranges are mapped; other
    # private-use characters may be mathematics or custom symbols.
    def _fix_adobe_glyph(match):
        codepoint = ord(match.group())
        stats['adobe_glyphs_fixed'] += 1
        stats['replacements_made'] += 1
        if 0xF730 <= codepoint <= 0xF739:
            return chr(ord('0') + codepoint - 0xF730)
        return chr(ord('A') + codepoint - 0xF761)

    text = re.sub(r'[\uf730-\uf739\uf761-\uf77a]', _fix_adobe_glyph, text)

    # ── Pattern 1: UTF-8 mojibake from Windows-1252 / Latin-1 ──────────
    # Loaded from substitution table (config/ocr_substitutions.json)
    _subs_for_mojibake = load_ocr_substitutions()
    mojibake_map = _subs_for_mojibake.get('mojibake_map', {})

    for bad, good in mojibake_map.items():
        if bad in text:
            count = text.count(bad)
            text = text.replace(bad, good)
            stats['mojibake_fixed'] += count
            stats['replacements_made'] += count

    # ── Pattern 1b: Generic Latin-1 -> UTF-8 mojibake detection ─────────
    # Catch remaining Ã+byte patterns that aren't in the explicit map
    # Only fix if the result is a valid printable character
    def _fix_c3_mojibake(match):
        """Fix Ã+byte mojibake: try decoding the two bytes as UTF-8."""
        try:
            b1 = ord('\xc3')  # 0xC3
            b2 = ord(match.group(1))
            decoded = bytes([b1, b2]).decode('utf-8')
            if decoded.isprintable():
                stats['mojibake_fixed'] += 1
                stats['replacements_made'] += 1
                return decoded
        except (UnicodeDecodeError, ValueError):
            pass
        return match.group(0)  # Return unchanged if can't fix

    # Match Ã followed by a byte in the 0x80-0xBF range (UTF-8 continuation bytes)
    text = re.sub(r'\xc3([\x80-\xbf])', _fix_c3_mojibake, text)

    # Match Â followed by a byte in the 0x80-0xBF range
    def _fix_c2_mojibake(match):
        try:
            b1 = ord('\xc2')  # 0xC2
            b2 = ord(match.group(1))
            decoded = bytes([b1, b2]).decode('utf-8')
            if decoded.isprintable() or decoded in ('\u00a0',):  # Allow NBSP
                stats['mojibake_fixed'] += 1
                stats['replacements_made'] += 1
                return decoded
        except (UnicodeDecodeError, ValueError):
            pass
        return match.group(0)

    text = re.sub(r'\xc2([\x80-\xbf])', _fix_c2_mojibake, text)

    # ── Pattern 2: Replacement characters (U+FFFD) ────────────────────
    # Count them but don't remove — they indicate data loss that can't be recovered
    replacement_count = text.count('\ufffd')
    if replacement_count > 0:
        stats['replacement_chars_found'] = replacement_count
        log(f"  Encoding: found {replacement_count} replacement characters (U+FFFD)")

    # ── Pattern 3: Control characters ─────────────────────────────────
    # Remove ASCII control characters (0x00-0x1F) except tab, newline, carriage return
    control_pattern = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')
    control_matches = control_pattern.findall(text)
    if control_matches:
        text = control_pattern.sub('', text)
        stats['control_chars_removed'] = len(control_matches)
        stats['replacements_made'] += len(control_matches)

    # ── Pattern 4: Stray Windows-1252 characters in the 0x80-0x9F range ──
    # These are control characters in Latin-1 but printable in Windows-1252
    win1252_map = {
        '\x80': '\u20AC',  # Euro sign €
        '\x85': '\u2026',  # Ellipsis …
        '\x91': '\u2018',  # Left single quote '
        '\x92': '\u2019',  # Right single quote '
        '\x93': '\u201C',  # Left double quote "
        '\x94': '\u201D',  # Right double quote "
        '\x95': '\u2022',  # Bullet •
        '\x96': '\u2013',  # En dash –
        '\x97': '\u2014',  # Em dash —
        '\x99': '\u2122',  # Trademark ™
    }

    for bad, good in win1252_map.items():
        if bad in text:
            count = text.count(bad)
            text = text.replace(bad, good)
            stats['mojibake_fixed'] += count
            stats['replacements_made'] += count

    # ── Log summary ──────────────────────────────────────────────────
    total = stats['replacements_made']
    if total > 0:
        log(f"  Encoding normalization: {total} fixes "
            f"({stats['mojibake_fixed']} mojibake, "
            f"{stats['control_chars_removed']} control chars, "
            f"{stats['adobe_glyphs_fixed']} Adobe glyphs)")

    return text, stats


def extract_text_ocr(pdf_path, log, tesseract_path=None, poppler_path=None, dpi=300):
    """Extract text from an image-only PDF using Tesseract OCR.

    Renders each page as an image, runs OCR, returns text with
    <<PAGE:N>> markers matching the format of extract_text().

    Requires: pytesseract, pdf2image, Tesseract executable, poppler
    """
    try:
        import pytesseract
    except ImportError:
        raise RuntimeError(
            "pytesseract is required for OCR extraction. "
            "Install with: python -m pip install pytesseract")

    try:
        from pdf2image import convert_from_path
    except ImportError:
        raise RuntimeError(
            "pdf2image is required for OCR extraction. "
            "Install with: python -m pip install pdf2image")

    if tesseract_path:
        pytesseract.pytesseract.tesseract_cmd = tesseract_path

    # Verify Tesseract is actually reachable before processing 400+ pages
    try:
        pytesseract.get_tesseract_version()
    except Exception:
        cmd = pytesseract.pytesseract.tesseract_cmd
        raise RuntimeError(
            f"Tesseract executable not found at '{cmd}'. "
            "Install from github.com/UB-Mannheim/tesseract/wiki "
            "or pass --tesseract-path pointing to tesseract.exe")

    # Get total page count first
    try:
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        total_pages = len(reader.pages)
    except Exception:
        # Fall back to pdf2image info if pypdf fails
        from pdf2image import pdfinfo_from_path
        kwargs = {}
        if poppler_path:
            kwargs['poppler_path'] = poppler_path
        info = pdfinfo_from_path(pdf_path, **kwargs)
        total_pages = info.get('Pages', 0)

    if total_pages == 0:
        log("  OCR: PDF has 0 pages")
        return ""

    log(f"  OCR: Rendering {total_pages} pages at {dpi} DPI...")

    pages_text = []
    pages_with_text = 0
    total_chars = 0
    batch_size = 25

    for batch_start in range(1, total_pages + 1, batch_size):
        batch_end = min(batch_start + batch_size - 1, total_pages)

        try:
            kwargs = {
                'first_page': batch_start,
                'last_page': batch_end,
                'dpi': dpi,
            }
            if poppler_path:
                kwargs['poppler_path'] = poppler_path

            images = convert_from_path(pdf_path, **kwargs)
        except Exception as e:
            log(f"  OCR: Failed to render pages {batch_start}-{batch_end}: {e}")
            continue

        for i, image in enumerate(images):
            page_num = batch_start + i
            try:
                text = pytesseract.image_to_string(image, lang='eng')
                text = text.strip()
                if text:
                    pages_text.append(f"<<PAGE:{page_num}>>\n{text}")
                    pages_with_text += 1
                    total_chars += len(text)
            except Exception as e:
                log(f"  OCR: Page {page_num} failed: {e}")
                continue

        # Log progress every batch
        if batch_end % batch_size == 0 or batch_end == total_pages:
            log(f"  OCR: Processed {batch_end}/{total_pages} pages...")

    result = "\n".join(pages_text)
    log(f"  OCR: Extracted text from {pages_with_text}/{total_pages} pages "
        f"({total_chars:,} characters)")

    return result


def ocr_text_to_para_dicts(ocr_text, log):
    """Convert OCR-extracted text (with <<PAGE:N>> markers) into paragraph dicts
    compatible with the HTML formatting pipeline.

    Since OCR doesn't provide font metadata, heading detection relies on
    pattern-based promotion (Chapter X, ALL CAPS) in format_paragraphs_as_html().

    Returns: (para_dicts, body_size) tuple matching extract_with_pdfminer_html() signature.
    """
    if not ocr_text or not ocr_text.strip():
        log("  OCR->HTML bridge: no text to convert")
        return [], 12.0

    para_dicts = []
    current_page = 1
    body_size = 12.0  # Default — OCR doesn't know real font sizes

    lines = ocr_text.split('\n')
    current_paragraph = []

    for line in lines:
        page_match = re.match(r'<<PAGE:(\d+)>>', line)
        if page_match:
            if current_paragraph:
                text = ' '.join(current_paragraph).strip()
                if text:
                    para_dicts.append({
                        'text': text, 'sz': body_size,
                        'bold': False, 'italic': False,
                        'page': current_page, 'tag': None,
                    })
                current_paragraph = []
            current_page = int(page_match.group(1))
            continue

        stripped = line.strip()

        if not stripped:
            if current_paragraph:
                text = ' '.join(current_paragraph).strip()
                if text:
                    para_dicts.append({
                        'text': text, 'sz': body_size,
                        'bold': False, 'italic': False,
                        'page': current_page, 'tag': None,
                    })
                current_paragraph = []
            continue

        # Detect likely headings by heuristic
        is_likely_heading = False
        if len(stripped) < 80:
            words = stripped.split()
            if stripped == stripped.upper() and any(c.isalpha() for c in stripped):
                alpha_words = [w for w in words if len(w) >= 2 and w.isalpha()]
                if alpha_words:
                    is_likely_heading = True
            if re.match(r'^(?:Chapter|CHAPTER|Part|PART|Section|SECTION)\s+[\dIVXLCivxlc]+',
                        stripped, re.IGNORECASE):
                is_likely_heading = True

        if is_likely_heading:
            if current_paragraph:
                text = ' '.join(current_paragraph).strip()
                if text:
                    para_dicts.append({
                        'text': text, 'sz': body_size,
                        'bold': False, 'italic': False,
                        'page': current_page, 'tag': None,
                    })
                current_paragraph = []
            para_dicts.append({
                'text': stripped, 'sz': body_size * 1.5,
                'bold': True, 'italic': False,
                'page': current_page, 'tag': None,
            })
            continue

        current_paragraph.append(stripped)

    if current_paragraph:
        text = ' '.join(current_paragraph).strip()
        if text:
            para_dicts.append({
                'text': text, 'sz': body_size,
                'bold': False, 'italic': False,
                'page': current_page, 'tag': None,
            })

    log(f"  OCR->HTML bridge: {len(para_dicts)} paragraphs from {current_page} pages")
    return para_dicts, body_size


def _stop_if_directed(exc):
    """EB-413: a job that named its OCR machine (Convert-ToKindle -OcrTarget) must not go on with other text.

    Called first in every handler that would otherwise treat an OCR failure as "use another extractor".
    """
    if (os.environ.get('EBOOK_OCR_TARGET') or '').strip():
        raise exc


def _ocr_book_facts(result):
    """Who transcribed the whole book, for the caller's log: provider, page count, pages reused."""
    return {'provider': result.get('provider', 'local'),
            'pages': result.get('pages_processed', 0),
            'reused': result.get('pages_reused', 0)}


def extract_text_vision(pdf_path, log, api_key=None, poppler_path=None,
                        dpi=200, batch_size=3, cost_limit=15.0, reuse_pages=True):
    """Legacy vision entry point using configured OCR (local by default).

    api_key is retained for compatibility with the former Claude-only API;
    paid Gemini uses GEMINI_API_KEY when explicitly selected as OCR provider.
    """
    from local_vlm_ocr import extract_text_ocr as extract_text_vlm_ocr

    return extract_text_vlm_ocr(
        pdf_path, log, poppler_path=poppler_path, dpi=dpi,
        batch_size=batch_size, cost_limit=cost_limit, reuse_pages=reuse_pages,
    )


def _unaccounted_pages(layout):
    """Pages with a line that was read but is neither in the book nor left out for a named reason."""
    return sorted({page for page, reason, _ in layout.dropped if reason == 'unaccounted'})


def _layout_ocr_book(text, log):
    """EB-412: lay out a whole book read by vision OCR.

    Returns ``(para_dicts, body_size, layout)``. The paragraphs serve the quality score and the
    reports; the HTML is rendered from ``layout`` itself (see tools/ocr_page_layout.py).
    """
    from ocr_page_layout import layout_book, plain_paragraphs

    layout = layout_book(text)
    facts = layout.report
    log(f"  OCR layout: {facts['h1']} h1, {facts['h2']} h2, {facts['h3']} h3; "
        f"{facts.get('dropped_header', 0)} page headers, {facts.get('dropped_number', 0)} page numbers and "
        f"{facts.get('dropped_printers_mark', 0)} printer's marks left out")
    if facts['double_pages']:       # EB-487
        log(f"  OCR layout: two book pages on a scan; {facts['double_pages']} of {facts['pages']} scans taken apart, "
            f"the others show no sign of the right page")
    repaired, open_marks = facts.get('repaired_note_marks', 0), facts.get('references_without_note', 0)     # EB-468
    log(f"  OCR layout: {facts.get('joined_words', 0)} words and {facts.get('joined_sentences', 0)} sentences "
        f"joined across page turns; {facts['notes_linked']} of {facts['notes']} notes linked"
        + (f"; {repaired} misread marks put right" if repaired else "")
        + (f"; {open_marks} marks have no note" if open_marks else ""))
    if facts['contents_entries']:
        log(f"  OCR layout: {facts['contents_matched']} of {facts['contents_entries']} entries of the printed "
            f"contents have their heading")
        for entry in facts['contents_missing']:
            log(f"  [WARN] OCR layout: no heading found for '{entry[:70]}'")
    lost = facts['unaccounted_lines']
    if lost:
        pages = _unaccounted_pages(layout)
        log(f"  [WARN] OCR layout: {lost} lines that were read are not in the book "
            f"(pages {', '.join(map(str, pages[:20]))}{' ...' if len(pages) > 20 else ''})")
    return plain_paragraphs(layout), 12.0, layout


def vision_text_to_para_dicts(vision_text, log):
    """Convert Vision-transcribed Markdown text into paragraph dicts.

    Handles: ## headings, *italic*, **bold**, > blockquotes,
    [^N] footnotes, <<PAGE:N>> page markers.

    Output keys match format_paragraphs_as_html() expectations:
      font_size, is_bold, is_italic, is_centered, is_all_caps,
      page_number, char_count, is_page_marker.

    Returns: (para_dicts, body_size) tuple.
    """
    if not vision_text or not vision_text.strip():
        log("  Vision->HTML bridge: no text to convert")
        return [], 12.0

    para_dicts = []
    current_page = 1
    body_size = 12.0
    heading_count = 0
    last_emitted_page = 0  # track which page markers we've emitted

    lines = vision_text.split('\n')
    current_paragraph = []

    def _emit_page_marker_if_needed():
        """Emit a page marker entry when the page changes."""
        nonlocal last_emitted_page
        if current_page != last_emitted_page:
            para_dicts.append({
                'text': '', 'font_size': 0, 'is_bold': False,
                'is_italic': False, 'is_centered': False,
                'is_all_caps': False, 'page_number': current_page,
                'line_count': 0, 'char_count': 0,
                'is_page_marker': True,
            })
            last_emitted_page = current_page

    def _make_para(text, font_size=None, is_bold=False, is_italic=False,
                   is_all_caps=False):
        """Build a paragraph dict with correct keys for format_paragraphs_as_html."""
        _emit_page_marker_if_needed()
        return {
            'text': text,
            'font_size': font_size if font_size is not None else body_size,
            'is_bold': is_bold,
            'is_italic': is_italic,
            'is_centered': False,
            'is_all_caps': is_all_caps,
            'page_number': current_page,
            'char_count': len(text),
        }

    def flush_paragraph():
        nonlocal current_paragraph
        if current_paragraph:
            text = ' '.join(current_paragraph).strip()
            if text:
                text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', text)
                text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)',
                              r'<em>\1</em>', text)
                text = re.sub(r'\[\^(\d+)\]', r'<sup>\1</sup>', text)
                para_dicts.append(_make_para(text))
            current_paragraph = []

    for line in lines:
        page_match = re.match(r'<<PAGE:(\d+)>>', line)
        if page_match:
            flush_paragraph()
            current_page = int(page_match.group(1))
            _emit_page_marker_if_needed()
            continue

        stripped = line.strip()

        if not stripped:
            flush_paragraph()
            continue

        words_in_line = stripped.split()

        # Rule 1: ## HEADING markers from Gemini/Vision
        heading_match = re.match(r'^(#{1,3})\s+(.+)$', stripped)
        if heading_match:
            flush_paragraph()
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            heading_text = re.sub(r'\*\*(.+?)\*\*', r'\1', heading_text)
            sz_multiplier = {1: 2.0, 2: 1.5, 3: 1.25}.get(level, 1.25)
            para_dicts.append(_make_para(
                heading_text, font_size=body_size * sz_multiplier,
                is_bold=True, is_all_caps=(heading_text == heading_text.upper()),
            ))
            heading_count += 1
            continue

        # Rule 2: ALL CAPS heading detection
        if len(stripped) < 100 and stripped == stripped.upper() and any(c.isalpha() for c in stripped):
            alpha_words = [w for w in words_in_line if len(w) >= 2 and w.isalpha()]
            if alpha_words:
                # Filter: not ending with period (running headers), not starting
                # with digit (page numbers), has a word with 3+ letters
                has_long_word = any(len(w) >= 3 for w in alpha_words)
                if (has_long_word
                        and not stripped.endswith('.')
                        and not stripped[0].isdigit()):
                    flush_paragraph()
                    sz_mult = 1.5 if len(alpha_words) <= 4 else 1.25
                    para_dicts.append(_make_para(
                        stripped, font_size=body_size * sz_mult,
                        is_bold=True, is_all_caps=True,
                    ))
                    heading_count += 1
                    continue

        # Rule 3: Chapter/Part/Section keyword heading detection
        chapter_match = re.match(
            r'^(?:Chapter|CHAPTER|Part|PART|Section|SECTION|Book|BOOK|'
            r'Introduction|INTRODUCTION|Preface|PREFACE|Foreword|FOREWORD|'
            r'Prologue|PROLOGUE|Epilogue|EPILOGUE|Conclusion|CONCLUSION|'
            r'Appendix|APPENDIX|Bibliography|BIBLIOGRAPHY|Index|INDEX)'
            r'(?:\s+[\dIVXLCivxlc]+)?(?:[.:]\s+.*)?$',
            stripped, re.IGNORECASE
        )
        if chapter_match and len(stripped) < 120:
            flush_paragraph()
            para_dicts.append(_make_para(
                stripped, font_size=body_size * 1.5,
                is_bold=True,
                is_all_caps=(stripped == stripped.upper()),
            ))
            heading_count += 1
            continue

        # Short standalone line heuristic — lines at paragraph boundaries
        # that look like headings (short, no terminal punctuation, capitalized)
        if (len(words_in_line) <= 7 and len(stripped) < 80
                and stripped[-1] not in '.!?,;:)'
                and not current_paragraph
                and stripped[0].isupper()):
            flush_paragraph()
            para_dicts.append(_make_para(
                stripped, font_size=body_size * 1.25,
                is_bold=True,
                is_all_caps=(stripped == stripped.upper()),
            ))
            heading_count += 1
            continue

        if stripped.startswith('> '):
            flush_paragraph()
            quote_text = stripped[2:].strip()
            quote_text = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', quote_text)
            quote_text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)',
                                r'<em>\1</em>', quote_text)
            para_dicts.append(_make_para(
                quote_text, is_italic=True,
            ))
            continue

        current_paragraph.append(stripped)

    flush_paragraph()

    total_paras = sum(1 for p in para_dicts if not p.get('is_page_marker'))
    log(f"  Vision->HTML bridge: {heading_count} headings detected "
        f"from {total_paras} paragraphs ({current_page} pages)")
    return para_dicts, body_size


def _parse_ocr_pages(value: str) -> list[int]:
    """Parse explicit one-based source PDF pages for targeted remediation."""
    try:
        pages = [int(part.strip()) for part in value.split(',')]
    except ValueError as exc:
        raise argparse.ArgumentTypeError('Use comma-separated source page numbers, e.g. 2,5,9') from exc
    if not pages or any(page < 1 for page in pages):
        raise argparse.ArgumentTypeError('OCR page numbers must be positive (one-based)')
    return sorted(set(pages))


def _replace_ocr_pages(para_dicts: list[dict], pages: dict,
                       body_size: float, log) -> list[int]:
    """Replace source pages using the formatter's paragraph schema and markers."""
    applied = []
    for page_number, text in pages.items():
        page_number = int(page_number)
        indices = [i for i, para in enumerate(para_dicts)
                   if para.get('page_number') == page_number]
        if not indices:
            log(f'  OCR remediation: source page {page_number} has no paragraph anchor; skipped')
            continue
        replacements, ocr_body_size = vision_text_to_para_dicts(
            f'<<PAGE:{page_number}>>\n{text}', log)
        for para in replacements:
            if not para.get('is_page_marker'):
                para['font_size'] *= body_size / ocr_body_size
        insert_at = indices[0]
        for index in reversed(indices):
            para_dicts.pop(index)
        para_dicts[insert_at:insert_at] = replacements
        applied.append(page_number)
    return applied


def extract_text(pdf_path, log, force_columns=False, compare_extractors_enabled=False):
    """Extract raw text from all pages, auto-selecting the best extraction backend.

    Tries pypdf first (faster). Samples a few pages and checks for word-merging
    artifacts. If the merge rate is high, falls back to pdfminer.six which handles
    complex font encodings and text positioning much better.
    """
    # --- Column layout detection ---
    # Check if PDF uses multi-column layout (academic papers, commentaries).
    # If detected, route to PyMuPDF column-aware extractor instead.
    # Single-column PDFs fall through to the standard pypdf/pdfminer path below,
    # unless force_columns=True overrides the detection result.
    try:
        column_info = detect_column_layout(pdf_path, log)
        if column_info['is_multicolumn']:
            log(f"  Multi-column layout detected: {column_info['num_columns']} columns "
                f"(confidence: {column_info['confidence']:.0%})")
            return extract_text_columns(pdf_path, log)
        elif force_columns:
            log("  --force-columns set, using column extraction despite low confidence")
            return extract_text_columns(pdf_path, log)
        elif column_info['page_width'] > 0:
            log("  Single-column layout detected — using standard extraction")
        # page_width == 0.0 means pymupdf unavailable; detect_column_layout already
        # logged the WARN, so fall through silently.
    except Exception as e:
        log(f"  [WARN] Column detection failed: {e} — falling back to standard extraction")

    try:
        from pypdf import PdfReader
    except ImportError:
        raise RuntimeError("pypdf is not installed. Run: pip install pypdf")

    reader = PdfReader(pdf_path)
    total = len(reader.pages)
    log(f"  PDF loaded: {total} pages")

    # -- Sample pypdf extraction quality --------------------------
    import re as _re
    sample_start = min(15, total)
    sample_end = min(45, total)
    merge_score = 0
    sample_chars = 0
    for pg_idx in range(sample_start, sample_end):
        text = reader.pages[pg_idx].extract_text() or ""
        if not text.strip():
            continue
        sample_chars += len(text)
        # camelCase merges: "theCouncil", "inAlexandria"
        merge_score += len(_re.findall(r'[a-z][A-Z][a-z]', text))
        # Words longer than 20 chars (likely merged)
        words = text.split()
        merge_score += sum(1 for w in words if len(w) > 20 and not w.startswith('http'))

    merge_rate = (merge_score / max(sample_chars, 1)) * 1000
    log(f"  pypdf quality check: {merge_score} merge indicators in {sample_end - sample_start} sample pages (rate: {merge_rate:.1f}/1000 chars)")

    if merge_rate > 2.0:
        log(f"  High word-merge rate detected -- switching to pdfminer.six")
        return _extract_with_pdfminer(pdf_path, total, log)

    log(f"  Using pypdf extraction (merge rate OK)")
    pages = []
    for i, page in enumerate(reader.pages):
        text = page.extract_text()
        if text:
            pages.append(f"<<PAGE:{i+1}>>\n{text}")
        if (i + 1) % 50 == 0:
            log(f"  Extracted {i + 1}/{total} pages...")

    full_text = "\n".join(pages)

    # ── Text layer quality scoring ──────────────────────────────────
    quality = score_text_layer_quality(full_text, log)
    log(f"  Text layer quality score: {quality['score']}/100 — {quality['recommendation']}")
    if quality['score'] < 75:
        log(f"  ⚠ Quality below threshold. Details:")
        for check, detail in quality['details'].items():
            if isinstance(detail, dict) and 'score' in detail:
                log(f"    {check}: {detail['score']}/100")

    # Multi-extractor comparison for borderline quality
    if compare_extractors_enabled and 60 <= quality['score'] <= 80:
        log(f"  Borderline quality ({quality['score']}/100) — comparing extractors")
        comparison = compare_extractors(
            pdf_path, log,
            current_text=full_text,
            current_score=quality['score'],
            current_extractor='pypdf',
        )
        if comparison['improved']:
            log(f"  Switching to {comparison['winner']} "
                f"(score: {quality['score']} -> {comparison['score']})")
            full_text = comparison['text']

    return full_text


def extract_text_from_epub(epub_path, log):
    """Extract text from an EPUB file using ebooklib + BeautifulSoup.

    Iterates spine items in reading order, extracts text from XHTML chapters,
    and returns a single joined string matching the contract of extract_text().
    """
    try:
        import ebooklib
        from ebooklib import epub
    except ImportError:
        raise RuntimeError(
            "ebooklib is not installed. Run: python -m pip install ebooklib"
        )
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise RuntimeError(
            "beautifulsoup4 is not installed. Run: python -m pip install beautifulsoup4"
        )

    book = epub.read_epub(epub_path, options={'ignore_ncx': True})
    spine_ids = [item_id for item_id, _ in book.spine]
    items = {item.get_id(): item for item in book.get_items()
             if item.get_type() == ebooklib.ITEM_DOCUMENT}

    spine_items = [items[sid] for sid in spine_ids if sid in items]
    log(f"  EPUB loaded: {len(spine_items)} spine items")

    all_text = []
    for idx, item in enumerate(spine_items):
        soup = BeautifulSoup(item.get_content(), 'html.parser')
        blocks = []
        for tag in soup.find_all(['p', 'div', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6']):
            text = tag.get_text(separator=' ', strip=True)
            if text:
                # Normalize whitespace within the paragraph
                text = re.sub(r'\s+', ' ', text).strip()
                blocks.append(text)
        if blocks:
            all_text.append('\n\n'.join(blocks))
        if (idx + 1) % 10 == 0:
            log(f"  Extracted {idx + 1}/{len(spine_items)} chapters...")

    log(f"  EPUB extraction complete: {len(all_text)} chapters with text")
    return '\n\n'.join(all_text)


def _rewrite_epub_links(soup, spine_filenames):
    """Rewrite cross-file EPUB links to in-document fragment anchors.

    'split_020.html#footnote_87' → '#footnote_87'
    'chapter3.xhtml#ref_42'      → '#ref_42'
    'text/split_005.html' (no fragment) → '#'
    """
    for a_tag in soup.find_all('a', href=True):
        href = a_tag['href']

        # Skip external links and pure fragment links
        if href.startswith(('http://', 'https://', 'mailto:', '#')):
            continue

        # Strip ../ relative path prefixes
        clean_href = href
        while clean_href.startswith('../'):
            clean_href = clean_href[3:]

        # Split into file part and fragment part
        if '#' in clean_href:
            file_part, fragment = clean_href.rsplit('#', 1)
        else:
            file_part = clean_href
            fragment = None

        # Check if the file part matches a known spine item
        file_basename = file_part.rsplit('/', 1)[-1] if '/' in file_part else file_part

        if file_part in spine_filenames or file_basename in spine_filenames:
            if fragment:
                a_tag['href'] = f'#{fragment}'
            else:
                a_tag['href'] = '#'


def _rewrite_image_paths(soup, image_path_map):
    """Rewrite <img src="..."> to point to extracted image files."""
    for img_tag in soup.find_all('img', src=True):
        src = img_tag['src']

        clean_src = src
        while clean_src.startswith('../'):
            clean_src = clean_src[3:]

        basename = clean_src.rsplit('/', 1)[-1] if '/' in clean_src else clean_src

        if clean_src in image_path_map:
            img_tag['src'] = image_path_map[clean_src]
        elif basename in image_path_map:
            img_tag['src'] = image_path_map[basename]

    # Also handle SVG <image> references
    for img_tag in soup.find_all('image'):
        for attr in ['href', 'xlink:href']:
            if img_tag.get(attr):
                src = img_tag[attr]
                clean_src = src
                while clean_src.startswith('../'):
                    clean_src = clean_src[3:]
                basename = clean_src.rsplit('/', 1)[-1] if '/' in clean_src else clean_src
                if clean_src in image_path_map:
                    img_tag[attr] = image_path_map[clean_src]
                elif basename in image_path_map:
                    img_tag[attr] = image_path_map[basename]


def extract_html_from_epub(epub_path, log, output_dir=None):
    """Extract and merge EPUB chapter HTML into a single document.

    Unlike extract_text_from_epub() which flattens to plain text, this
    preserves the EPUB's native HTML structure: headings, bold, italic,
    links, block quotes, lists, etc.

    Cross-file links (footnotes, TOC entries) are rewritten to in-document
    anchors.  Embedded images are extracted to output_dir/images/.

    Returns a dict: {'html': str, 'cover_image': str|None}
    """
    try:
        import ebooklib
        from ebooklib import epub
    except ImportError:
        raise RuntimeError(
            "ebooklib is not installed. Run: python -m pip install ebooklib"
        )
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        raise RuntimeError(
            "beautifulsoup4 is not installed. Run: python -m pip install beautifulsoup4"
        )

    book = epub.read_epub(epub_path, options={'ignore_ncx': True})
    spine_ids = [item_id for item_id, _ in book.spine]
    items = {item.get_id(): item for item in book.get_items()
             if item.get_type() == ebooklib.ITEM_DOCUMENT}

    spine_items = [items[sid] for sid in spine_ids if sid in items]
    log(f"  EPUB loaded: {len(spine_items)} spine items")

    # Build set of all spine item filenames for cross-file link detection
    spine_filenames = set()
    for item in spine_items:
        name = item.get_name()
        spine_filenames.add(name)
        basename = name.rsplit('/', 1)[-1] if '/' in name else name
        spine_filenames.add(basename)

    # Extract images from the EPUB container
    image_path_map = {}
    cover_image_path = None

    if output_dir:
        image_items = [item for item in book.get_items()
                       if item.get_type() == ebooklib.ITEM_IMAGE
                       or (hasattr(item, 'media_type') and
                           item.media_type and
                           item.media_type.startswith('image/'))]

        if image_items:
            images_dir = os.path.join(output_dir, 'images')
            os.makedirs(images_dir, exist_ok=True)
            images_extracted = 0

            for img_item in image_items:
                try:
                    img_name = img_item.get_name()
                    img_basename = img_name.rsplit('/', 1)[-1] if '/' in img_name else img_name

                    img_output = os.path.join(images_dir, img_basename)
                    with open(img_output, 'wb') as f:
                        f.write(img_item.get_content())

                    new_rel_path = f'images/{img_basename}'
                    image_path_map[img_name] = new_rel_path
                    image_path_map[img_basename] = new_rel_path
                    if '/' in img_name:
                        image_path_map[img_name.rsplit('/', 1)[-1]] = new_rel_path

                    images_extracted += 1
                except Exception as e:
                    log(f"  EPUB image extraction failed for {img_item.get_name()}: {e}")

            if images_extracted:
                log(f"  EPUB: extracted {images_extracted} images to {images_dir}")

            # Identify cover image
            for img_item in image_items:
                if 'cover' in img_item.get_name().lower():
                    img_basename = img_item.get_name().rsplit('/', 1)[-1] if '/' in img_item.get_name() else img_item.get_name()
                    cover_image_path = os.path.join(images_dir, img_basename)
                    break

            # Fallback: check OPF metadata for cover id
            if not cover_image_path:
                for meta in book.get_metadata('OPF', 'cover'):
                    if meta and meta[1]:
                        cover_id = meta[1].get('content', meta[1].get('name', None))
                        if cover_id:
                            cover_item = book.get_item_with_id(cover_id)
                            if cover_item:
                                img_basename = cover_item.get_name().rsplit('/', 1)[-1] if '/' in cover_item.get_name() else cover_item.get_name()
                                cover_image_path = os.path.join(images_dir, img_basename)
                                break

            if cover_image_path and not os.path.isfile(cover_image_path):
                cover_image_path = None

    # Collect the <body> content from each spine item
    body_parts = []
    for idx, item in enumerate(spine_items):
        soup = BeautifulSoup(item.get_content(), 'html.parser')

        # Rewrite cross-file links to in-document anchors
        _rewrite_epub_links(soup, spine_filenames)

        # Rewrite image paths to point to extracted files
        if image_path_map:
            _rewrite_image_paths(soup, image_path_map)

        # Extract the <body> content (or the whole document if no body tag)
        body = soup.find('body')
        if body:
            content = ''.join(str(child) for child in body.children)
        else:
            content = str(soup)

        if content.strip():
            body_parts.append(f'<!-- EPUB chapter {idx + 1}: {item.get_name()} -->')
            body_parts.append(content)

        if (idx + 1) % 10 == 0:
            log(f"  Extracted {idx + 1}/{len(spine_items)} chapters...")

    links_rewritten = sum(1 for part in body_parts if '#' in part) // 2  # rough count
    log(f"  EPUB HTML extraction complete: {len(body_parts) // 2} chapters")

    merged_html = (
        '<!DOCTYPE html>\n<html>\n<head><meta charset="utf-8"></head>\n<body>\n'
        + '\n'.join(body_parts)
        + '\n</body>\n</html>'
    )

    return {'html': merged_html, 'cover_image': cover_image_path}


def _extract_epub_nav_headings(book):
    """Extract headings from an EPUB3 nav document or EPUB2 NCX.

    Returns list of {'title': str, 'level': int} in reading order.
    Depth-0 nav entries → level 1; depth-1+ → level 2.
    Returns [] when no navigation document is found or parseable.
    """
    try:
        from bs4 import BeautifulSoup
        import ebooklib
    except ImportError:
        return []

    nav_items = list(book.get_items_of_type(ebooklib.ITEM_NAVIGATION))
    if not nav_items:
        return []

    for nav_item in nav_items:
        try:
            soup = BeautifulSoup(nav_item.get_content(), 'html.parser')
            headings = []

            # EPUB3: <nav epub:type="toc"> or first <nav>
            nav_toc = (soup.find('nav', attrs={'epub:type': 'toc'})
                       or soup.find('nav', attrs={'role': 'doc-toc'})
                       or soup.find('nav'))
            if nav_toc:
                def _walk(ol_or_ul, depth=0):
                    result = []
                    for li in ol_or_ul.find_all('li', recursive=False):
                        a = li.find('a')
                        if a:
                            text = re.sub(r'\s+', ' ', a.get_text(separator=' ').strip())
                            if text:
                                result.append({'title': text, 'level': 1 if depth == 0 else 2})
                        nested = li.find(['ol', 'ul'])
                        if nested:
                            result.extend(_walk(nested, depth + 1))
                    return result

                top_list = nav_toc.find(['ol', 'ul'])
                if top_list:
                    headings = _walk(top_list)

            if headings:
                return headings

            # EPUB2 NCX: <navPoint> elements
            navpoints = soup.find_all('navpoint')
            if navpoints:
                for np in navpoints:
                    label = np.find('text') or np.find('navlabel')
                    if label:
                        text = re.sub(r'\s+', ' ', label.get_text(separator=' ').strip())
                        if text:
                            depth = len(np.find_parents('navpoint'))
                            headings.append({'title': text, 'level': 1 if depth == 0 else 2})

            if headings:
                return headings

        except Exception:
            continue

    return []


def extract_epub_headings(epub_path, log):
    """Extract chapter headings from an EPUB for use in chapter detection.

    Tries the NCX/nav navigation document first (structured, reliable).
    Falls back to scanning HTML h1-h3 tags across spine items.
    Returns list of {'title': str, 'level': int} in reading order, or [].
    """
    try:
        import ebooklib
        from ebooklib import epub
        from bs4 import BeautifulSoup
    except ImportError:
        log("  [warn] ebooklib/beautifulsoup4 not installed — EPUB heading extraction skipped")
        return []

    try:
        book = epub.read_epub(epub_path, options={'ignore_ncx': False})
    except Exception as e:
        log(f"  [warn] EPUB heading extraction failed: {e}")
        return []

    nav_headings = _extract_epub_nav_headings(book)
    if nav_headings:
        log(f"  EPUB headings: {len(nav_headings)} from NCX/nav")
        return nav_headings

    # Fallback: scan spine items for <h1>-<h3>
    spine_ids = [item_id for item_id, _ in book.spine]
    items = {item.get_id(): item for item in book.get_items()
             if item.get_type() == ebooklib.ITEM_DOCUMENT}
    spine_items = [items[sid] for sid in spine_ids if sid in items]

    headings = []
    for item in spine_items:
        try:
            soup = BeautifulSoup(item.get_content(), 'html.parser')
            for tag in soup.find_all(['h1', 'h2', 'h3']):
                text = re.sub(r'\s+', ' ', tag.get_text(separator=' ').strip())
                if text:
                    level = min(int(tag.name[1]), 2)
                    headings.append({'title': text, 'level': level})
        except Exception:
            continue

    if headings:
        log(f"  EPUB headings: {len(headings)} from HTML h1-h3 tags")
    else:
        log("  EPUB headings: none found — falling back to regex chapter detection")
    return headings


def match_epub_headings_to_paragraphs(paragraphs, epub_headings, log):
    """Match EPUB heading titles to paragraph indices.

    Mirrors the bookmark-based heading detection used for PDF files.
    Level 1 → 'parts'; level 2 → 'chapters'.
    When all headings are top-level (flat NCX), they are treated as 'chapters'.
    Unmatched headings are logged and skipped.
    Returns {'parts': [indices], 'chapters': [indices]}.
    """
    heading_dict = {'parts': [], 'chapters': []}
    if not epub_headings or not paragraphs:
        return heading_dict

    def _norm(text):
        return re.sub(r'\s+', ' ', text.lower().strip())

    para_norms = [_norm(p) for p in paragraphs]
    used = set()
    matched = 0

    for hdg in epub_headings:
        title = hdg['title']
        level = hdg['level']
        norm_title = _norm(title)
        if not norm_title or len(norm_title) < 2:
            continue

        # Exact match first
        best = None
        for i, np_ in enumerate(para_norms):
            if i in used and np_ == norm_title:
                continue
            if np_ == norm_title:
                best = i
                break

        # Substring match — prefer short paragraphs (headings are short)
        if best is None:
            for i, np_ in enumerate(para_norms):
                if i in used:
                    continue
                if (norm_title in np_ or np_ in norm_title) and len(paragraphs[i].split()) <= 20:
                    best = i
                    break

        if best is not None:
            used.add(best)
            if level == 1:
                heading_dict['parts'].append(best)
            else:
                heading_dict['chapters'].append(best)
            matched += 1
            log(f"  [epub-hdg] L{level} para {best}: {title[:60]}")
        else:
            log(f"  [epub-hdg] no match: {title[:60]}")

    # When all headings mapped to 'parts' (flat NCX), demote to 'chapters'
    if not heading_dict['chapters'] and heading_dict['parts']:
        heading_dict['chapters'] = heading_dict['parts']
        heading_dict['parts'] = []
        log("  EPUB: flat structure — all headings treated as chapters")

    heading_dict['parts'] = sorted(heading_dict['parts'])
    heading_dict['chapters'] = sorted(heading_dict['chapters'])
    log(f"  EPUB heading match: {matched}/{len(epub_headings)} headings found")
    return heading_dict


def extract_text_via_calibre(input_path, log, calibre_path=None):
    """Convert an ebook to plain text via Calibre's ebook-convert CLI.

    Supports MOBI, AZW, AZW3, DJVU, and any other format Calibre handles.
    Returns the extracted text string.
    """
    import subprocess
    import tempfile

    ext = Path(input_path).suffix.lstrip('.').lower()

    # Find Calibre — explicit path wins, then Windows install locations, then PATH
    if calibre_path and os.path.isfile(calibre_path):
        calibre = calibre_path
    elif os.path.isfile(r"C:\Program Files\Calibre2\ebook-convert.exe"):
        calibre = r"C:\Program Files\Calibre2\ebook-convert.exe"
    else:
        calibre = shutil.which("ebook-convert") or "ebook-convert"

    log(f"  Converting {ext.upper()} via Calibre...")

    tmp_dir = tempfile.mkdtemp(prefix='ebook_calibre_')
    tmp_txt = os.path.join(tmp_dir, 'output.txt')
    try:
        result = subprocess.run(
            [calibre, str(input_path), tmp_txt],
            capture_output=True, text=True, encoding='utf-8',
        )
        if result.returncode != 0:
            for line in (result.stderr or '').splitlines():
                if line.strip():
                    log(f"[CALIBRE_STDERR] {line}")
            for line in (result.stdout or '').splitlines():
                if line.strip():
                    log(f"[CALIBRE_STDOUT] {line}")
            raise RuntimeError(
                f"Calibre conversion failed (exit {result.returncode}):\n{result.stderr}"
            )
        if not os.path.isfile(tmp_txt):
            raise RuntimeError("Calibre produced no output file")

        with open(tmp_txt, 'r', encoding='utf-8', errors='replace') as f:
            text = f.read()

        log(f"  Calibre conversion complete: {len(text):,} chars")
        return text
    finally:
        # Clean up temp directory
        import shutil
        shutil.rmtree(tmp_dir, ignore_errors=True)


def compare_extractors(pdf_path, log, current_text=None, current_score=None,
                       current_extractor=None, force_columns=False):
    """Run all available Tier 1 extractors and pick the best result.

    Tries up to 3 extractors (pypdf, pdfminer, PyMuPDF), scores each with
    score_text_layer_quality(), and returns the winner.

    Returns:
        dict with keys: winner, text, score, comparison, improved
    """
    import time as _t

    results = {}

    if current_text and current_extractor:
        results[current_extractor] = {
            'text': current_text,
            'score': current_score or 0,
            'word_count': len(current_text.split()),
            'time_seconds': 0,
        }

    extractors = []

    if current_extractor != 'pypdf':
        def _extract_pypdf():
            try:
                from pypdf import PdfReader
            except ImportError:
                return None
            reader = PdfReader(pdf_path)
            pages = []
            for i, page in enumerate(reader.pages):
                text = page.extract_text()
                if text:
                    pages.append(f"<<PAGE:{i+1}>>\n{text}")
            return "\n".join(pages) if pages else None
        extractors.append(('pypdf', _extract_pypdf))

    if current_extractor != 'pdfminer':
        def _extract_pdfminer():
            try:
                from pdfminer.layout import LAParams
                from pdfminer.pdfpage import PDFPage
                from pdfminer.pdfinterp import PDFResourceManager, PDFPageInterpreter
                from pdfminer.converter import TextConverter
            except ImportError:
                return None
            import io
            laparams = LAParams()
            all_pages = []
            with open(pdf_path, 'rb') as f:
                for i, page in enumerate(PDFPage.get_pages(f)):
                    rsrcmgr = PDFResourceManager()
                    output = io.StringIO()
                    device = TextConverter(rsrcmgr, output, laparams=laparams)
                    interpreter = PDFPageInterpreter(rsrcmgr, device)
                    try:
                        interpreter.process_page(page)
                        text = output.getvalue()
                        if text and text.strip():
                            all_pages.append(f"<<PAGE:{i+1}>>\n{text}")
                    except Exception:
                        pass
                    device.close()
                    output.close()
            return "\n".join(all_pages) if all_pages else None
        extractors.append(('pdfminer', _extract_pdfminer))

    if current_extractor != 'pymupdf':
        def _extract_pymupdf():
            try:
                import pymupdf
            except ImportError:
                return None
            doc = pymupdf.open(pdf_path)
            pages = []
            for pg_idx in range(len(doc)):
                page = doc[pg_idx]
                text = page.get_text("text")
                if text and text.strip():
                    pages.append(f"<<PAGE:{pg_idx+1}>>\n{text}")
            doc.close()
            return "\n".join(pages) if pages else None
        extractors.append(('pymupdf', _extract_pymupdf))

    log(f"  Multi-extractor comparison: testing {len(extractors)} additional extractor(s)...")

    for name, func in extractors:
        start = _t.time()
        try:
            text = func()
            elapsed = round(_t.time() - start, 1)
            if text and len(text.strip()) >= 100:
                quality = score_text_layer_quality(text)
                score = quality.get('score', 0) if quality else 0
                word_count = len(text.split())
                results[name] = {
                    'text': text,
                    'score': score,
                    'word_count': word_count,
                    'time_seconds': elapsed,
                }
                log(f"    {name}: score={score}/100, words={word_count}, time={elapsed}s")
            else:
                log(f"    {name}: insufficient text output ({elapsed}s)")
        except Exception as e:
            elapsed = round(_t.time() - start, 1)
            log(f"    {name}: failed ({e}) ({elapsed}s)")

    if not results:
        log(f"  No extractors produced usable output")
        return {
            'winner': current_extractor or 'none',
            'text': current_text or '',
            'score': current_score or 0,
            'comparison': {},
            'improved': False,
        }

    winner_name = max(results.keys(),
                      key=lambda k: (results[k]['score'], results[k]['word_count']))
    winner = results[winner_name]

    improved = (winner_name != current_extractor) if current_extractor else False
    improvement = winner['score'] - (current_score or 0)

    if improved:
        log(f"  Winner: {winner_name} (score={winner['score']}/100, "
            f"+{improvement} over {current_extractor})")
    else:
        log(f"  Original extractor wins: {winner_name} (score={winner['score']}/100)")

    comparison = {
        name: {
            'score': r['score'],
            'word_count': r['word_count'],
            'time_seconds': r['time_seconds'],
        }
        for name, r in results.items()
    }

    return {
        'winner': winner_name,
        'text': winner['text'],
        'score': winner['score'],
        'comparison': comparison,
        'improved': improved,
    }


def _plain_text_to_para_dicts(text, log):
    """Convert plain text (with <<PAGE:N>> markers) to para_dicts format.

    Used when multi-extractor comparison switches to a non-pdfminer extractor.
    Font metadata is unavailable, so all paragraphs get default styling.
    """
    para_dicts = []
    current_page = 1

    for line in text.split('\n'):
        line = line.strip()
        if not line:
            continue

        page_match = re.match(r'<<PAGE:(\d+)>>', line)
        if page_match:
            current_page = int(page_match.group(1))
            para_dicts.append({
                'text': line,
                'font_size': 0,
                'is_bold': False,
                'is_italic': False,
                'page_number': current_page,
                'is_page_marker': True,
            })
            continue

        is_heading = (line == line.upper() and len(line) < 80
                      and len(line.split()) <= 8 and len(line) > 0
                      and line[0].isalpha())

        para_dicts.append({
            'text': line,
            'font_size': 14 if is_heading else 10,
            'is_bold': is_heading,
            'is_italic': False,
            'page_number': current_page,
            'is_page_marker': False,
            'char_count': len(line),
        })

    log(f"  Converted {len(para_dicts)} paragraphs from plain text (no font metadata)")
    body_size = 10
    return para_dicts, body_size


def extract_text_auto(input_path, log, calibre_path=None, force_columns=False):
    """Dispatch text extraction to the best method based on file extension.

    Routes: pdf -> extract_text(), epub -> extract_text_from_epub(),
    mobi/azw/azw3/djvu -> extract_text_via_calibre().
    Returns the raw text string (same contract as extract_text()).
    """
    ext = Path(input_path).suffix.lstrip('.').lower()

    if ext == 'pdf':
        return extract_text(input_path, log, force_columns=force_columns)
    elif ext == 'epub':
        return extract_text_from_epub(input_path, log)
    elif ext in ('mobi', 'azw', 'azw3', 'djvu'):
        return extract_text_via_calibre(input_path, log, calibre_path=calibre_path)
    else:
        raise ValueError(
            f"Unsupported format: .{ext} "
            f"(supported: {', '.join(SUPPORTED_FORMATS)})"
        )


def extract_text_columns(pdf_path, log):
    """Extract text from a multi-column PDF using PyMuPDF, reading left column then right.

    For each page:
      1. Classify text blocks into left or right column by x-midpoint.
      2. Full-width blocks (>70% page width) are emitted at their natural y-position.
      3. Within each column, blocks are sorted top-to-bottom by y0.
      4. Output format: <<PAGE:N>>\\n{text} per page, joined with \\n —
         compatible with extract_text() so all downstream processing works unchanged.
    """
    try:
        import pymupdf
    except ImportError:
        raise RuntimeError(
            "pymupdf is required for column extraction. "
            "Run: python -m pip install pymupdf"
        )

    doc = pymupdf.open(pdf_path)
    total_pages = len(doc)
    log(f"  Column extraction: {total_pages} pages via PyMuPDF")

    pages_text = []
    try:
        for pg_idx in range(total_pages):
            page = doc[pg_idx]
            page_width  = page.rect.width
            page_height = page.rect.height
            midpoint    = page_width / 2.0
            footnote_y  = page_height * 0.85   # bottom 15% = footnote zone

            blocks = page.get_text("blocks")
            # block format: (x0, y0, x1, y1, text, block_no, block_type)
            text_blocks = [(b[0], b[1], b[2], b[3], (b[4] or '').strip())
                           for b in blocks if b[6] == 0 and (b[4] or '').strip()]

            left_col   = []  # (y0, text)
            right_col  = []  # (y0, text)
            full_width = []  # (y0, x0, text) — spans both columns
            footnotes  = []  # (y0, text) — bottom 15%

            for x0, y0, x1, y1, text in text_blocks:
                if not text:
                    continue
                block_width = x1 - x0

                # Footnote zone: separate regardless of column
                if y0 >= footnote_y:
                    footnotes.append((y0, text))
                    continue

                # Full-width: block spans more than 70% of page
                if block_width >= page_width * 0.70:
                    full_width.append((y0, x0, text))
                    continue

                # Column assignment by block center x
                block_center_x = (x0 + x1) / 2.0
                if block_center_x <= midpoint:
                    left_col.append((y0, text))
                else:
                    right_col.append((y0, text))

            # Sort each group top-to-bottom
            left_col.sort(key=lambda t: t[0])
            right_col.sort(key=lambda t: t[0])
            full_width.sort(key=lambda t: t[0])
            footnotes.sort(key=lambda t: t[0])

            parts = []

            # Full-width blocks above any column content go first
            col_start_y = min(
                (left_col[0][0]  if left_col  else 999999),
                (right_col[0][0] if right_col else 999999)
            )
            top_full = [(y, x, t) for y, x, t in full_width if y < col_start_y]
            mid_full = [(y, x, t) for y, x, t in full_width if y >= col_start_y]

            for _, _, t in sorted(top_full, key=lambda item: item[0]):
                parts.append(t)

            # Band-based assembly: for each mid-page full-width block (section headings,
            # figures), emit left+right column content ABOVE it first, then the block.
            # This preserves reading order: finish the section above the heading, then
            # output the heading, then continue with content below.
            left_ptr = 0
            right_ptr = 0

            for break_y, _, fw_text in mid_full:
                # Left column content before this breakpoint
                while left_ptr < len(left_col) and left_col[left_ptr][0] < break_y:
                    parts.append(left_col[left_ptr][1])
                    left_ptr += 1
                # Right column content before this breakpoint
                while right_ptr < len(right_col) and right_col[right_ptr][0] < break_y:
                    parts.append(right_col[right_ptr][1])
                    right_ptr += 1
                # The full-width block itself
                parts.append(fw_text)

            # Remaining column content after all full-width breaks (or all content if
            # there were no mid_full blocks)
            for _, t in left_col[left_ptr:]:
                parts.append(t)
            for _, t in right_col[right_ptr:]:
                parts.append(t)

            for _, t in footnotes:
                parts.append(t)

            if parts:
                page_text = "\n".join(parts)
                pages_text.append(f"<<PAGE:{pg_idx + 1}>>\n{page_text}")

            if (pg_idx + 1) % 50 == 0:
                log(f"  Column extraction: {pg_idx + 1}/{total_pages} pages processed...")
    finally:
        doc.close()

    log(f"  Column extraction complete: {len(pages_text)} pages with text")
    return "\n".join(pages_text)


def _extract_with_pdfminer(pdf_path, total_pages, log):
    """Extract text using pdfminer.six -- handles complex font encodings better than pypdf."""
    try:
        from pdfminer.layout import LAParams
        from pdfminer.pdfpage import PDFPage
        from pdfminer.pdfinterp import PDFResourceManager, PDFPageInterpreter
        from pdfminer.converter import TextConverter
    except ImportError:
        log("  [WARN] pdfminer.six not installed -- falling back to pypdf despite merge issues")
        log("  [WARN] Run: pip install pdfminer.six")
        from pypdf import PdfReader
        reader = PdfReader(pdf_path)
        pages = []
        for page in reader.pages:
            text = page.extract_text()
            if text:
                pages.append(text)
        return "\n".join(pages)

    import io
    laparams = LAParams()
    all_pages = []

    with open(pdf_path, 'rb') as f:
        for i, page in enumerate(PDFPage.get_pages(f)):
            rsrcmgr = PDFResourceManager()
            output = io.StringIO()
            device = TextConverter(rsrcmgr, output, laparams=laparams)
            interpreter = PDFPageInterpreter(rsrcmgr, device)
            try:
                interpreter.process_page(page)
                text = output.getvalue()
                if text and text.strip():
                    all_pages.append(f"<<PAGE:{i+1}>>\n{text}")
            except Exception as e:
                log(f"  [WARN] pdfminer failed on page {i+1}: {e}")
            device.close()
            output.close()

            if (i + 1) % 50 == 0:
                log(f"  Extracted {i + 1}/{total_pages} pages (pdfminer)...")

    log(f"  pdfminer extraction complete: {len(all_pages)} pages with content")
    full_text = "\n".join(all_pages)

    # ── Text layer quality scoring ──────────────────────────────────
    quality = score_text_layer_quality(full_text, log)
    log(f"  Text layer quality score: {quality['score']}/100 — {quality['recommendation']}")
    if quality['score'] < 75:
        log(f"  ⚠ Quality below threshold. Details:")
        for check, detail in quality['details'].items():
            if isinstance(detail, dict) and 'score' in detail:
                log(f"    {check}: {detail['score']}/100")

    return full_text


# Regex patterns for structural heading detection (used by clean_and_join)
_HEADING_KEYWORD_RE = re.compile(
    r"^(chapter|part|section|prologue|epilogue|introduction|foreword|"
    r"afterword|conclusion|appendix|preface)\b",
    re.IGNORECASE,
)
_NUMBERED_HEADING_RE = re.compile(r"^\d{1,3}[\.\)]\s+[A-Z]")
_ROMAN_HEADING_RE = re.compile(r"^[IVXLC]+[\.\)]\s+[A-Z]")
_PART_HEADING_RE = re.compile(r"^part\s+[IVXLC\d]+", re.IGNORECASE)


def _looks_like_heading(line):
    """Return True if *line* looks like a structural chapter/part heading.

    Rules 1-4 are unconditional strong signals.
    """
    # Rule 1: keyword-prefixed heading
    # Require either multiple words ("Chapter 1", "Introduction to...")
    # or a standalone keyword that works alone ("Introduction", "Conclusion").
    # A bare "Chapter" or "Part" alone is likely a styled text fragment.
    if _HEADING_KEYWORD_RE.match(line):
        words = line.split()
        if len(words) >= 2:
            return True
        # Single-word standalone keywords (not "Chapter" or "Part" which need a number)
        kw = words[0].lower()
        if kw not in ('chapter', 'part', 'section'):
            return True
    # Rule 2: numbered heading like "1. How Should..." or "12) Title"
    if _NUMBERED_HEADING_RE.match(line):
        return True
    # Rule 3: Roman numeral heading like "IV. The Hermeneutics"
    if _ROMAN_HEADING_RE.match(line):
        return True
    # Rule 4: "Part I", "Part III:", "Part 2" etc.
    if _PART_HEADING_RE.match(line):
        return True
    return False


def fix_ocr_artifacts(paragraphs, log, bookmark_titles=None, heading_indices=None, ocr_table_path=None):
    """
    Fix common pypdf text extraction artifacts using dictionary-based validation.

    Most common issues:
      - 'rn' extracted as 'm' or vice versa (kerned fonts): "modern" -> "modem"
      - 'fi'/'fl' ligature decomposition failures
      - Smart quote/dash normalization

    Uses pyspellchecker for dictionary validation to avoid false positives.
    """
    try:
        from spellchecker import SpellChecker
    except ImportError:
        log("  pyspellchecker not installed -- skipping OCR cleanup (pip install pyspellchecker)")
        return paragraphs, {}

    spell = SpellChecker()

    # Load OCR substitution tables (from JSON config, with hardcoded fallback)
    subs = load_ocr_substitutions(custom_path=ocr_table_path)

    # Pre-scan: Detect repeated short paragraphs (running headers) before any phase
    # modifies them. Save these fragments for use in Phase 9 embedded stripping.
    # This catches mixed-case running headers like "C.E. RoltDionysius the Areopagite..."
    # that Phase 0's ALL-CAPS detection won't find.
    _prescan_fragments = set()
    _prescan_candidates = {}
    _prescan_nonum_candidates = {}  # same but with trailing page numbers stripped
    _prescan_leading_candidates = {}  # same but with leading page numbers stripped
    for i, p in enumerate(paragraphs):
        s = p.strip()
        if not s or len(s) > 150 or len(s) < 15:
            continue
        if s.startswith('#') or s.startswith('<<PAGE:'):
            continue
        if heading_indices and i in heading_indices:
            continue
        norm = re.sub(r'\s+', ' ', s).strip()
        if norm not in _prescan_candidates:
            _prescan_candidates[norm] = []
        _prescan_candidates[norm].append(i)
        # Also group by text with trailing page numbers stripped
        norm_nonum = re.sub(r'\s+\d{1,4}\s*$', '', norm).strip()
        if len(norm_nonum) >= 15 and norm_nonum != norm:
            if norm_nonum not in _prescan_nonum_candidates:
                _prescan_nonum_candidates[norm_nonum] = []
            _prescan_nonum_candidates[norm_nonum].append(i)
        # Also group by text with leading page numbers stripped
        # (catches "4 the brother of jesus", "66 the brother of jesus", etc.)
        norm_leadnum = re.sub(r'^\d{1,4}\s+', '', norm).strip()
        if len(norm_leadnum) >= 15 and norm_leadnum != norm:
            if norm_leadnum not in _prescan_leading_candidates:
                _prescan_leading_candidates[norm_leadnum] = []
            _prescan_leading_candidates[norm_leadnum].append(i)
    for norm, indices in _prescan_candidates.items():
        if len(indices) >= 5:
            _prescan_fragments.add(norm)
    # Mixed-case running headers with varying page numbers (e.g.,
    # "State Reaction and Illicit-Network Resilience  21/27/33/...")
    for norm_nonum, indices in _prescan_nonum_candidates.items():
        if len(indices) >= 3:
            _prescan_fragments.add(norm_nonum)
    # Running headers with leading page numbers (e.g.,
    # "4 the brother of jesus", "66 the brother of jesus")
    for norm_leadnum, indices in _prescan_leading_candidates.items():
        if len(indices) >= 3:
            _prescan_fragments.add(norm_leadnum)

    # Pre-scan strip: immediately remove detected repeated fragments before any
    # other phase can mangle them (e.g., Phase 0g partial-stripping bookmark titles
    # from within running headers, creating orphaned "C.E. Rolt...On and the" remnants).
    if _prescan_fragments:
        prescan_standalone = 0
        prescan_embedded = 0
        sorted_frags = sorted(_prescan_fragments, key=len, reverse=True)
        for frag in sorted_frags:
            frag_words = frag.split()
            if not frag_words:
                continue
            frag_pattern = r'\s*'.join(re.escape(w) for w in frag_words)
            frag_re = re.compile(frag_pattern)
            for i, p in enumerate(paragraphs):
                if not p or not p.strip():
                    continue
                if heading_indices and i in heading_indices:
                    continue
                m = frag_re.search(p)
                if m:
                    before = p[:m.start()]
                    after = p[m.end():]
                    new_p = (before.rstrip() + ' ' + after.lstrip()).strip() if before.strip() and after.strip() else (before + after).strip()
                    if not new_p:
                        paragraphs[i] = ''
                        prescan_standalone += 1
                    elif new_p != p.strip():
                        paragraphs[i] = new_p
                        prescan_embedded += 1
        if prescan_standalone or prescan_embedded:
            log(f"  Pre-scan: stripped {prescan_standalone} standalone + {prescan_embedded} embedded repeated headers")

    # Phase 0: Detect and remove running headers/footers
    # These are short lines that repeat chapter titles with page numbers,
    # e.g., "134 EXPLORING THE CONTEMPORARY RELEVANCE" or "GENESIS 1-3 AND MODERN SCIENCE 131"
    # Strategy: find short lines that appear multiple times (with varying page numbers)

    # Page numbers may have OCR artifacts: 1->I, 0->O
    page_num = r'[IO\d!]{1,4}'  # matches "101", "IOI", "1O3", etc.
    header_pattern = re.compile(
        r'^\s*'
        r'(?:'
        r'(' + page_num + r')\s+([A-Z][A-Z\s\-:,\d\.]+)'   # "134 EXPLORING THE..."
        r'|'
        r'([A-Z][A-Z\s\-:,\d\.]+?)\s+(' + page_num + r')'   # "EXPLORING THE... 134"
        r')'
        r'\s*$'
    )

    # First pass: collect candidate header texts (strip page numbers, normalize)
    header_candidates = {}  # normalized text -> list of (index, full_line)
    for i, p in enumerate(paragraphs):
        line = p.strip()
        # Must be relatively short (headers are typically < 80 chars)
        if len(line) > 80 or len(line) < 5:
            continue

        m = header_pattern.match(line)
        if m:
            if m.group(1):  # "134 TITLE TEXT"
                text = m.group(2).strip()
            else:           # "TITLE TEXT 134"
                text = m.group(3).strip()

            # Normalize for grouping (remove minor variations)
            normalized = re.sub(r'\s+', ' ', text.upper()).strip()
            if len(normalized) < 5:
                continue

            if normalized not in header_candidates:
                header_candidates[normalized] = []
            header_candidates[normalized].append(i)

    # A real running header appears at least 3 times across the book
    headers_to_remove = set()
    removed_headers = {}
    for text, indices in header_candidates.items():
        if len(indices) >= 3:
            for idx in indices:
                headers_to_remove.add(idx)
            removed_headers[text] = len(indices)

    if headers_to_remove:
        for idx in headers_to_remove:
            paragraphs[idx] = ''  # blank out, will be skipped in final join
        log(f"  Removed {len(headers_to_remove)} running headers/footers:")
        for text, count in sorted(removed_headers.items(), key=lambda x: -x[1]):
            log(f"    '{text}' (x{count})")

    # Save known header texts for use in later phases (to override quote protection)
    known_headers = set()
    for text, count in removed_headers.items():
        if count >= 3:
            known_headers.add(text.strip().upper())

    # Phase 0b: Strip running headers that got merged into paragraph text
    # e.g., "80 UNDERSTANDING THE HISTORY times, the natures of animals..."
    # These happen when clean_and_join merges a short header line with the next paragraph.
    # Use the header texts we already identified (appeared 3+ times standalone)
    # plus detect the pattern directly in paragraph starts.

    # Also detect common pattern: "PAGE_NUM ALL_CAPS_WORDS" or "ALL_CAPS_WORDS PAGE_NUM"
    # at the start of a paragraph, followed by lowercase text
    ocr_page = r'[IO\d!]{1,4}'
    merged_pattern_front = re.compile(
        r'^(' + ocr_page + r')\s+([A-Z][A-Z\s\-:,\d\.?]+?)\s+(?=[a-z])'
    )
    merged_pattern_back = re.compile(
        r'^([A-Z][A-Z\s\-:,\d\.?]+?)\s+(' + ocr_page + r')\s+(?=[A-Z][a-z]|[a-z])'
    )

    merged_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue

        line = paragraphs[i]

        # Check for "NUMBER CAPS_TEXT lowercase..." pattern
        m = merged_pattern_front.match(line)
        if m:
            caps_text = m.group(2).strip()
            # Only strip if it looks like a header (mostly uppercase, >= 2 words)
            word_count = len(caps_text.split())
            if word_count >= 2 and caps_text == caps_text.upper():
                paragraphs[i] = line[m.end():].strip()
                # Also strip any leading orphaned page number
                paragraphs[i] = re.sub(r'^[IO\d!]{1,4}\s+(?=[a-z])', '', paragraphs[i])
                merged_fixes += 1
                continue

        # Check for "CAPS_TEXT NUMBER Sentence..." pattern
        m = merged_pattern_back.match(line)
        if m:
            caps_text = m.group(1).strip()
            word_count = len(caps_text.split())
            if word_count >= 2 and caps_text == caps_text.upper():
                paragraphs[i] = line[m.end():].strip()
                # Also strip any leading orphaned page number
                paragraphs[i] = re.sub(r'^[IO\d!]{1,4}\s+(?=[a-z])', '', paragraphs[i])
                merged_fixes += 1
                continue

    if merged_fixes:
        log(f"  Stripped {merged_fixes} merged running headers from paragraph starts")

    # Phase 0c: Strip headers embedded in the MIDDLE of paragraphs
    # Pattern: "...sentence end. NUMBER CAPS_HEADER_TEXT NUMBER/lowercase continuation..."
    # or "...sentence end. CAPS_HEADER_TEXT NUMBER lowercase continuation..."
    mid_header_pattern = re.compile(
        r'(\.\s*(?:\d{1,3}\s*)?)'                          # sentence end, optional footnote num
        r'(?:[IO\d!]{1,4}\s+)?'                              # optional page num before header
        r'(?:[A-Z][A-Z\s\-:,\d\.]{5,}?)'                    # the CAPS header text
        r'(?:\s+[IO\d!]{1,4})?'                              # optional page num after header
        r'(\s+[A-Za-z])'                                    # continuation text
    )

    mid_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        new_text = mid_header_pattern.sub(r'\1\2', paragraphs[i])
        if new_text != paragraphs[i]:
            paragraphs[i] = new_text
            mid_fixes += 1

    if mid_fixes:
        log(f"  Stripped {mid_fixes} mid-paragraph running headers")

    # Phase 0d: Rejoin orphaned sentence fragments after header removal
    # When a header was between two parts of a sentence, removing it leaves
    # an orphan paragraph starting with lowercase (e.g., "was a background of...")
    # Rejoin these to the previous non-empty paragraph.
    rejoined = 0
    for i in range(1, len(paragraphs)):
        if not paragraphs[i]:
            continue
        stripped = paragraphs[i].strip()
        if not stripped:
            continue
        # Fragment starts with lowercase letter — it's a continuation
        if stripped[0].islower():
            # Find the previous non-empty paragraph
            for j in range(i - 1, -1, -1):
                if paragraphs[j] and paragraphs[j].strip():
                    # Don't rejoin to heading paragraphs
                    if heading_indices and j in heading_indices:
                        continue
                    paragraphs[j] = paragraphs[j].rstrip() + ' ' + stripped
                    paragraphs[i] = ''
                    rejoined += 1
                    break

    if rejoined:
        log(f"  Rejoined {rejoined} orphaned sentence fragments")

    # Phase 0e: Strip ALL-CAPS sequences embedded in normal prose
    # Running headers are the only reason 3+ ALL-CAPS words appear inline
    # in otherwise lowercase text. This catches all header variations
    # regardless of page numbers or title abbreviations.

    # Pattern: optional OCR page num + 3+ CAPS words (with allowed punct),
    # appearing inside a paragraph (preceded or followed by lowercase text)
    ocr_page_opt = r'(?:[IO\d!]{1,4}\s+)?'  # optional OCR'd page number before (! = OCR'd 1)
    ocr_page_opt_after = r'(?:\s+[IO\d!]{1,4})?'  # optional after

    # Match CAPS words, allowing OCR'd digit-letter combos like "2Q", "I-", "IO3"
    caps_word = r'[A-Z\d][A-Z\d\-\'\u2019\u2018]*'
    caps_header = re.compile(
        r'(' + ocr_page_opt + r'(?:' + caps_word + r'[\s\-]+){2,}' + caps_word + ocr_page_opt_after + r')'
    )

    caps_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        para = paragraphs[i].strip()
        # Skip short paragraphs UNLESS they match a known bookmark title
        # (running headers like "THE SIX DAYS OF CREATION 41" are short but not real headings)
        if len(para) < 60:
            # Check if this is a heading we should protect
            if heading_indices and i in heading_indices:
                continue
            # Check if it looks like a running header: ALL-CAPS + trailing number
            if not re.match(r'^[A-Z][A-Z\s\-:,]{5,}\s*[IO\d!]{1,4}\s*$', para):
                continue
            # Falls through to stripping if it matches the CAPS+number pattern

        matches = list(caps_header.finditer(para))
        if not matches:
            continue

        for m in reversed(matches):  # reverse to preserve indices
            caps_text = m.group(1).strip()
            # Count pure alpha CAPS words (not OCR fragments like "2Q", "I-")
            all_caps_tokens = [w.strip('-') for w in caps_text.split()]
            caps_words = [w for w in all_caps_tokens if w.replace("'", "").replace("\u2019", "").isalpha()]
            # Need at least 1 CAPS word that's 3+ chars (a real word, not just OCR noise)
            real_words = [w for w in caps_words if len(w) >= 3]
            if not real_words:
                continue

            # Also count single CAPS letters attached by hyphens as part of header
            # e.g., "GENESIS I- Q" has OCR'd "1-9" as "I- Q"
            # Count hyphen-adjacent single caps letters as header fragments
            caps_or_ocr = [w for w in caps_text.split() if
                          w.replace("'", "").replace("\u2019", "").isalpha() or
                          re.match(r'^[A-Z][\-]?$', w) or
                          re.match(r'^[\-][A-Z]$', w)]
            if len(caps_or_ocr) >= 3:
                caps_words = caps_or_ocr  # use the broader count

            # Must have at least 3 actual words (not just page numbers)
            if len(caps_words) < 3:
                continue

            # Don't strip if the CAPS text IS the entire paragraph
            if len(caps_text) > len(para) * 0.8:
                continue

            # Don't strip if the CAPS text is inside quotation marks (dialogue/shouting)
            # UNLESS the CAPS text spans most of the paragraph (then it's a quoted header)
            start, end = m.start(), m.end()
            before = para[:start]
            after = para[end:]
            quote_chars = '""\u201c\u201d'
            in_quotes = (any(before.rstrip().endswith(q) for q in quote_chars) or
                any(after.lstrip().startswith(q) for q in quote_chars) or
                before.count('"') % 2 == 1 or
                before.count('\u201c') > before.count('\u201d'))
            if in_quotes and len(caps_text) < len(para) * 0.4:
                # Override: if this CAPS text is a known running header from Phase 0, strip it anyway
                caps_upper = caps_text.strip().upper()
                is_known_header = any(caps_upper in kh or kh in caps_upper for kh in known_headers) if known_headers else False
                if not is_known_header:
                    continue  # small CAPS inside quotes = dialogue, protect it
                # Known header inside quotes -- fall through to stripping
            # If CAPS text is large portion of paragraph, it's a quoted running header -- strip it

            # Don't strip if it looks like an acronym/abbreviation sequence
            # (all words are very short, like "CIA FBI NSA")
            if all(len(w) <= 4 for w in caps_words):
                continue

            # Strip the match AND any adjacent orphaned page numbers
            before = para[:start].rstrip()
            after = para[end:].lstrip()

            # Strip trailing page number from 'before' text
            # e.g., "...creative.33 In short, there I16" -> "...creative.33 In short, there"
            before = re.sub(r'\s+[IO\d!]{1,4}\s*$', '', before)

            # Strip leading page number from 'after' text
            # e.g., "IO3 the landscape itself..." -> "the landscape itself..."
            after = re.sub(r'^[IO\d!]{1,4}\s+', '', after)

            paragraphs[i] = (before + ' ' + after).strip()
            para = paragraphs[i]
            caps_fixes += 1

    if caps_fixes:
        log(f"  Stripped {caps_fixes} embedded ALL-CAPS running headers")

    # Phase 0e-b: Strip orphaned page numbers embedded mid-paragraph
    # Pattern: "...sentence end. 60 on the other--and..." where the number
    # is a leftover page number between two parts of a sentence.
    mid_pagenum = re.compile(
        r'([\.,:;"\u201d\u2019\)]\s*)'          # sentence-ending punct OR closing quote
        r'([IO\d!]{1,4})'                          # orphaned page number
        r'(\s+[a-zA-Z])'                           # followed by continuation text (upper or lowercase)
    )
    mid_num_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        new_text = mid_pagenum.sub(r'\1\3', paragraphs[i])
        if new_text != paragraphs[i]:
            paragraphs[i] = new_text
            mid_num_fixes += 1
    if mid_num_fixes:
        log(f"  Stripped {mid_num_fixes} orphaned mid-paragraph page numbers")

    # Also catch page numbers wedged between words with no punctuation
    # e.g., "...years and 80 times, the natures..." where "80" is a page number
    # Pattern: word boundary + 2-3 digit number + space + common lowercase word
    wedged_pagenum = re.compile(
        r'(\s)(\d{2,3})(\s+(?:times|the|a|an|and|or|but|in|on|at|to|of|for|is|it|as|by|from|that|this|with|was|were|are|has|had|not|be|he|she|we|they|all|its|if|so|no|do|can|may|who|how|one|two|our|his|her|new|own|now|yet|nor|than|over|into|upon|also|each|most|such|some|any|few|more|much|out|up|been|have|will|very|just|only|then|when|them|what|your|here|there|where|after|about|being|under|these|those|other|their|which|would|could|should|might|still|while|often|since|until|every|never|first|last|both|same|between|before|among|during)\b)',
        re.IGNORECASE
    )

    wedged_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        if len(paragraphs[i]) < 60:
            continue
        new_text = wedged_pagenum.sub(r'\1\3', paragraphs[i])
        if new_text != paragraphs[i]:
            paragraphs[i] = new_text
            wedged_fixes += 1
    if wedged_fixes:
        log(f"  Stripped {wedged_fixes} wedged page numbers between words")

    # Diagnostic: check for remaining 2-3 digit numbers at paragraph starts
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        stripped = paragraphs[i].strip()
        m = re.match(r'^(\d{2,3})\s', stripped)
        if m and len(stripped) > 40:
            log(f"  [DIAG] Leading number '{m.group(1)}' at para {i}: {stripped[:80]}")

    # Diagnostic: check for remaining mid-paragraph 2-digit numbers that look like page numbers
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        for num_str in ['60 on', '80 times']:
            if num_str in paragraphs[i]:
                idx = paragraphs[i].find(num_str)
                context = paragraphs[i][max(0,idx-40):idx+60]
                log(f"  [DIAG] Found '{num_str}' mid-para {i}: ...{context}...")

    # Also strip trailing page numbers from short quote paragraphs
    # e.g., '"male and female he created them" 187' -> '"male and female he created them"'
    trailing_pagenum = re.compile(r'^(.+["\u201d\u2019])\s+[IO\d!]{1,4}\s*$')
    trailing_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        para = paragraphs[i].strip()
        if len(para) > 200:  # only short paragraphs
            continue
        m = trailing_pagenum.match(para)
        if m:
            paragraphs[i] = m.group(1)
            trailing_fixes += 1
    if trailing_fixes:
        log(f"  Stripped {trailing_fixes} trailing page numbers from quote lines")

    # Phase 0f: Strip standalone ALL-CAPS paragraphs with trailing page numbers
    # These are running headers that ended up as their own paragraph.
    # e.g., "ALL GOD'S CREATURES 151" or "GENESIS AND THE SCIENTISTS IO3"
    # Unlike Phase 0 (which requires 3+ occurrences), these are caught by structure alone:
    # short paragraph, ALL-CAPS words, trailing number, not a protected heading.
    standalone_header = re.compile(
        r'^["\u201c]?'                                          # optional opening quote
        r'(?:[A-Z][A-Z\'\u2019\-]+\s+){2,}'                    # 2+ ALL-CAPS words
        r'[A-Z][A-Z\'\u2019\-]+'                                # final CAPS word
        r'["\u201d]?'                                           # optional closing quote
        r'\s+[IO\d!]{1,4}'                                      # trailing page number
        r'\s*$'                                                  # end of paragraph
    )
    standalone_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        para = paragraphs[i].strip()
        if len(para) > 80:
            continue
        if heading_indices and i in heading_indices:
            continue
        if standalone_header.match(para):
            paragraphs[i] = ''
            standalone_fixes += 1
    if standalone_fixes:
        log(f"  Stripped {standalone_fixes} standalone ALL-CAPS header paragraphs")

    # Phase 0g: Strip running headers based on bookmark titles (case-insensitive)
    # Some running headers are in small caps, which pypdf extracts as lowercase.
    # e.g., '"male and female he created them"' when the chapter title contains
    # '"Male and Female He Created Them" (Genesis 1:27). Interpreting Gender...'
    if bookmark_titles:
        # Build a set of title fragments to match against
        title_fragments = set()
        for title in bookmark_titles:
            # Clean numbering prefix and author suffix
            t = re.sub(r'^\d{1,3}[\.\)]\s*', '', title).strip()
            t = re.sub(r'\s*\*{3}.*$', '', t).strip()  # remove "*** Author Name"

            if len(t) < 10:
                continue

            # Add the full cleaned title
            title_fragments.add(t.lower())

            # Extract quoted portions -- these are often used as running headers
            # e.g., '"Male and Female He Created Them"' from the full title
            quoted = re.findall(r'["\u201c]([^"\u201d]+)["\u201d]', t)
            for q in quoted:
                if len(q) >= 8:
                    title_fragments.add(q.lower())

            # Split on periods and colons for sub-titles
            for part in re.split(r'[\.\:]', t):
                part = part.strip().strip('""\u201c\u201d')
                if len(part) >= 10:
                    title_fragments.add(part.lower())

            # Split on parentheses
            no_parens = re.sub(r'\([^)]*\)', '.', t)
            for part in re.split(r'[\.\:]', no_parens):
                part = part.strip().strip('""\u201c\u201d')
                if len(part) >= 10:
                    title_fragments.add(part.lower())

            # Generate first-N-word prefixes (headers may be truncated)
            # "Male and Female He Created Them" -> also match "Male and Female He Created"
            title_clean_stripped = t.strip('""\u201c\u201d\'"')
            all_words = title_clean_stripped.split()
            for n in range(4, len(all_words)):
                prefix = ' '.join(all_words[:n]).lower()
                if len(prefix) >= 15:
                    title_fragments.add(prefix)

            # Same for quoted portions
            for q in quoted:
                q_words = q.split()
                for n in range(4, len(q_words)):
                    prefix = ' '.join(q_words[:n]).lower()
                    if len(prefix) >= 15:
                        title_fragments.add(prefix)

        # Sort longest first for greedy matching
        sorted_fragments = sorted(title_fragments, key=len, reverse=True)

        title_header_fixes = 0
        for i in range(len(paragraphs)):
            if not paragraphs[i]:
                continue
            if heading_indices and i in heading_indices:
                continue
            para = paragraphs[i].strip()
            para_lower = para.lower()

            for frag in sorted_fragments:
                if frag not in para_lower:
                    continue

                # Found a title fragment in this paragraph
                idx = para_lower.find(frag)
                frag_end = idx + len(frag)

                # Case 1: Short paragraph that IS the running header (+ optional page number)
                if len(para) < 120:
                    # Strip quotes and page numbers, then check if what remains is mostly the fragment
                    para_stripped = re.sub(r'["\u201c\u201d\'\s]', '', para_lower)
                    para_stripped = re.sub(r'[IO\d!]{1,4}$', '', para_stripped).strip()
                    frag_stripped = re.sub(r'["\u201c\u201d\'\s]', '', frag)
                    if frag_stripped in para_stripped or para_stripped in frag_stripped:
                        # Just remove if it's short enough to be a running header
                        if len(para) < 80:
                            paragraphs[i] = ''
                            title_header_fixes += 1
                            break

                # Case 2: Fragment embedded in a longer paragraph (running header mid-text)
                if len(para) > 80:
                    # Don't strip near actual chapter headings UNLESS paragraph is long
                    # (long paragraphs near headings = header merged into body text)
                    if heading_indices and len(para) < 200 and any(abs(i - h) <= 2 for h in heading_indices):
                        continue

                    before = para[:idx].rstrip()
                    after = para[frag_end:].lstrip()

                    # Strip surrounding quotes from the edges
                    before = re.sub(r'["\u201c\u201d]\s*$', '', before).rstrip()
                    after = re.sub(r'^["\u201c\u201d]\s*', '', after).lstrip()

                    # Strip adjacent page numbers
                    before = re.sub(r'\s*[IO\d!]{1,4}\s*$', '', before).rstrip()
                    after = re.sub(r'^[IO\d!]{1,4}\s*', '', after).lstrip()

                    paragraphs[i] = (before + ' ' + after).strip()
                    # After stripping, log if paragraph now starts lowercase
                    if paragraphs[i] and paragraphs[i].strip() and paragraphs[i].strip()[0].islower():
                        log(f"  [DIAG] Phase 0g left lowercase start at para {i}: {paragraphs[i].strip()[:80]}")
                    title_header_fixes += 1
                    break

        if title_header_fixes:
            log(f"  Stripped {title_header_fixes} title-based running headers (case-insensitive)")

        # Rejoin lowercase-starting fragments left after title stripping
        rejoined_0g = 0
        for i in range(1, len(paragraphs)):
            if not paragraphs[i]:
                continue
            stripped = paragraphs[i].strip()
            if not stripped or not stripped[0].islower():
                continue
            for j in range(i - 1, -1, -1):
                if paragraphs[j] and paragraphs[j].strip():
                    if heading_indices and j in heading_indices:
                        continue
                    paragraphs[j] = paragraphs[j].rstrip() + ' ' + stripped
                    paragraphs[i] = ''
                    rejoined_0g += 1
                    break
        if rejoined_0g:
            log(f"  Rejoined {rejoined_0g} fragments after title-based header removal")

        # Strip leading page numbers from paragraphs left by title stripping
        leading_num_fixes = 0
        for i in range(len(paragraphs)):
            if not paragraphs[i]:
                continue
            stripped = paragraphs[i].strip()
            m = re.match(r'^[IO\d!]{1,4}\s+([a-z])', stripped)
            if m and len(stripped) > 30:
                paragraphs[i] = stripped[m.start(1):]
                leading_num_fixes += 1
                # Try to rejoin to previous
                for j in range(i - 1, -1, -1):
                    if paragraphs[j] and paragraphs[j].strip():
                        if heading_indices and j in heading_indices:
                            continue
                        paragraphs[j] = paragraphs[j].rstrip() + ' ' + paragraphs[i]
                        paragraphs[i] = ''
                        break
        if leading_num_fixes:
            log(f"  Stripped {leading_num_fixes} leading page numbers after title removal")

    # Re-run orphan rejoining after this pass
    rejoined2 = 0
    for i in range(1, len(paragraphs)):
        if not paragraphs[i]:
            continue
        stripped = paragraphs[i].strip()
        if not stripped:
            continue
        if stripped[0].islower():
            for j in range(i - 1, -1, -1):
                if paragraphs[j] and paragraphs[j].strip():
                    # Don't rejoin to heading paragraphs
                    if heading_indices and j in heading_indices:
                        continue
                    paragraphs[j] = paragraphs[j].rstrip() + ' ' + stripped
                    paragraphs[i] = ''
                    rejoined2 += 1
                    break

    if rejoined2:
        log(f"  Rejoined {rejoined2} additional orphaned fragments after CAPS cleanup")

    fixes_made = 0
    words_checked = 0
    fix_log = {}  # track unique corrections for logging

    # Phase 1: Normalize Unicode characters (from substitution table)
    unicode_map = subs.get('unicode_normalization', {})
    normalized = 0
    for i in range(len(paragraphs)):
        original = paragraphs[i]
        text = paragraphs[i]
        for src, tgt in unicode_map.items():
            text = text.replace(src, tgt)
        if text != original:
            paragraphs[i] = text
            normalized += 1

    if normalized:
        log(f"  Normalized Unicode in {normalized} paragraphs")

    # Phase 1b: Fix pypdf backtick corruption
    # Some PDF font encodings cause pypdf to extract certain ligatures/glyphs
    # as backtick characters: "able" -> "a`e", "add" -> "a`", "odd" -> "o`"
    # Strategy: find backtick sequences and try dictionary replacement
    backtick_fixes = 0
    backtick_pattern = re.compile(r'\b([a-zA-Z]*`[a-zA-Z]*)\b')

    for i in range(len(paragraphs)):
        if not paragraphs[i] or '`' not in paragraphs[i]:
            continue

        original = paragraphs[i]

        # Common backtick -> letter substitutions (from substitution table)
        replacements = subs.get('backtick_replacements', ['bl', 'dd', 'ff', 'fi', 'fl', 'tt', 'll', 'ft', 'fb', 'ffi', 'ffl'])

        def fix_backtick(m):
            nonlocal backtick_fixes
            word = m.group(1)
            # Try each substitution
            for repl in replacements:
                candidate = word.replace('`', repl, 1)
                if candidate.lower() in spell:
                    backtick_fixes += 1
                    return candidate
            # If no dictionary match, try double-letter substitution
            # (backtick might replace a doubled letter like 'dd', 'tt', 'ff')
            for letter in 'defglmnoprst':
                candidate = word.replace('`', letter + letter, 1)
                if candidate.lower() in spell:
                    backtick_fixes += 1
                    return candidate
            # Try single-letter substitutions as last resort
            for letter in 'abcdefghijklmnopqrstuvwxyz':
                candidate = word.replace('`', letter, 1)
                if candidate.lower() in spell:
                    backtick_fixes += 1
                    return candidate
            return word  # give up, leave as-is

        paragraphs[i] = backtick_pattern.sub(fix_backtick, paragraphs[i])

    if backtick_fixes:
        log(f"  Fixed {backtick_fixes} backtick-corrupted words")

    # Phase 2: Fix rn/m substitution errors using dictionary validation
    def try_rn_m_fix(word):
        """Check if replacing 'm' with 'rn' or vice versa produces a better word."""
        word_lower = word.lower()

        # Skip very short words and words with numbers
        if len(word_lower) < 4 or any(c.isdigit() for c in word_lower):
            return None

        candidates = []

        # m -> rn: "modem" -> "modern", "govemment" -> "government"
        if 'm' in word_lower:
            positions = [i for i, c in enumerate(word_lower) if c == 'm']
            for pos in positions:
                candidate = word[:pos] + ('RN' if word[pos].isupper() else 'rn') + word[pos+1:]
                cand_lower = candidate.lower()
                if cand_lower in spell:
                    # If original is NOT a valid word, definitely fix it
                    if word_lower not in spell:
                        candidates.append(candidate)
                    else:
                        # Both are valid words -- use frequency to decide
                        # "modern" is far more common than "modem"
                        orig_freq = spell.word_usage_frequency(word_lower)
                        cand_freq = spell.word_usage_frequency(cand_lower)
                        if cand_freq > orig_freq * 5:
                            candidates.append(candidate)

        # rn -> m: less common but can happen
        if 'rn' in word_lower:
            idx = 0
            while True:
                idx = word_lower.find('rn', idx)
                if idx == -1:
                    break
                candidate = word[:idx] + ('M' if word[idx].isupper() else 'm') + word[idx+2:]
                cand_lower = candidate.lower()
                if cand_lower in spell:
                    if word_lower not in spell:
                        candidates.append(candidate)
                    else:
                        orig_freq = spell.word_usage_frequency(word_lower)
                        cand_freq = spell.word_usage_frequency(cand_lower)
                        if cand_freq > orig_freq * 5:
                            candidates.append(candidate)
                idx += 1

        if candidates:
            return candidates[0]
        return None

    for i in range(len(paragraphs)):
        words = re.findall(r'\b[A-Za-z]+\b', paragraphs[i])
        for word in words:
            words_checked += 1
            fix = try_rn_m_fix(word)
            if fix:
                # Replace in the paragraph preserving surrounding context
                paragraphs[i] = re.sub(r'\b' + re.escape(word) + r'\b', fix, paragraphs[i], count=1)
                fixes_made += 1
                key = f"{word} -> {fix}"
                fix_log[key] = fix_log.get(key, 0) + 1

    # Phase 2b: Fix OCR "i" -> "1" in years and numbers

    # Fix standalone "i" -> "1" after book/chapter keywords
    # "Genesis i" -> "Genesis 1", "Chapter i" -> "Chapter 1"
    # Build keyword pattern from substitution table
    chapter_kw = subs.get('chapter_keywords', [])
    if chapter_kw:
        kw_pattern = '|'.join(re.escape(kw) for kw in chapter_kw)
        standalone_i_pattern = re.compile(r'\b(' + kw_pattern + r')\s+i\b')
    else:
        standalone_i_pattern = re.compile(
            r'\b(Genesis|Exodus|Leviticus|Numbers|Deuteronomy|'
            r'Chapter|Chapters|chapter|chapters|'
            r'Samuel|Kings|Chronicles|Corinthians|'
            r'Thessalonians|Timothy|Peter|John|'
            r'Psalm|Isaiah|Jeremiah|Ezekiel|Daniel|'
            r'verse|verses|Verse|Verses)\s+i\b'
        )

    standalone_i_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        new_text = standalone_i_pattern.sub(
            lambda m: m.group(1) + ' 1', paragraphs[i]
        )
        if new_text != paragraphs[i]:
            paragraphs[i] = new_text
            standalone_i_fixes += 1

    if standalone_i_fixes:
        log(f"  Fixed {standalone_i_fixes} standalone OCR 'i' -> '1' after book/chapter names")

    # Common OCR error: "1860" -> "i860", "1920" -> "i920"
    # Pattern: lowercase "i" followed by 3 digits forming a plausible year or number
    ocr_i_pattern = re.compile(r'\bi(\d{3,4})\b')

    i_to_1_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue

        def fix_i_to_1(m):
            nonlocal i_to_1_fixes
            num = '1' + m.group(1)
            # Verify it's a plausible year (1000-2100) or page-range number
            val = int(num)
            if 1000 <= val <= 2100 or val < 500:
                i_to_1_fixes += 1
                return num
            return m.group(0)  # leave as-is

        paragraphs[i] = ocr_i_pattern.sub(fix_i_to_1, paragraphs[i])

    if i_to_1_fixes:
        log(f"  Fixed {i_to_1_fixes} OCR 'i' -> '1' in years/numbers")

    # Phase 2c: Fix OCR lowercase 'o' -> '0' in numbers
    # Common OCR error: "60" -> "6o", "80" -> "8o", "100" -> "1oo" or "10o"
    # Pattern: digit(s) + 'o' or 'o' + digit(s), where the result isn't a real word
    ocr_o_pattern = re.compile(r'\b(\d+[o]+\d*|\d*[o]+\d+)\b')

    o_to_0_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue

        def fix_o_to_0(m):
            nonlocal o_to_0_fixes
            token = m.group(1)
            # Replace all 'o' with '0'
            fixed = token.replace('o', '0')
            # Verify it's now a valid number
            if fixed.isdigit():
                o_to_0_fixes += 1
                return fixed
            return token  # leave as-is

        paragraphs[i] = ocr_o_pattern.sub(fix_o_to_0, paragraphs[i])

    if o_to_0_fixes:
        log(f"  Fixed {o_to_0_fixes} OCR 'o' -> '0' in numbers")

    # Phase 2d: Fix merged word pairs from pypdf line-break artifacts
    # pypdf sometimes drops the space at line boundaries, joining "of the" -> "ofthe".
    # These are NOT OCR errors -- they're text extraction artifacts.
    _merged_word_fixes = subs.get('merged_word_splits', {})
    _merged_word_patterns = [
        (re.compile(r'\b' + pat + r'\b'), repl)
        for pat, repl in _merged_word_fixes.items()
    ]

    merged_word_count = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        for pattern, replacement in _merged_word_patterns:
            new_text, n = pattern.subn(replacement, paragraphs[i])
            if n:
                paragraphs[i] = new_text
                merged_word_count += n

    if merged_word_count:
        log(f"  Fixed {merged_word_count} merged word pairs (pypdf line-break artifacts)")

    # Phase 3: Fix common ligature issues (from substitution table)
    lig_map = subs.get('ligature_map', {})
    ligature_fixes = 0
    for i in range(len(paragraphs)):
        original = paragraphs[i]
        text = paragraphs[i]
        for src, tgt in lig_map.items():
            text = text.replace(src, tgt)
        if text != original:
            paragraphs[i] = text
            ligature_fixes += 1

    if ligature_fixes:
        log(f"  Fixed ligatures in {ligature_fixes} paragraphs")

    # Phase 3b: Rejoin words split by PDF line-break hyphenation
    # pypdf strips the hyphen but leaves a space: "sym-\nbolic" -> "sym bolic"
    # Strategy: find any two adjacent fragments where:
    #   - At least one fragment is NOT a valid word
    #   - The joined result IS a valid word
    #   - At least one fragment is short (< 7 chars) -- hyphen breaks produce short pieces

    dehyphen_count = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue

        # Normalize multi-spaces to single before splitting — pypdf sometimes
        # inserts double spaces at ligature boundaries (fi/fl decomposition)
        paragraphs[i] = re.sub(r'  +', ' ', paragraphs[i])
        words = paragraphs[i].split(' ')
        j = 0
        while j < len(words) - 1:
            left = words[j]
            right = words[j + 1]

            # Strip surrounding punctuation for checking, but preserve it in output
            left_clean = re.sub(r'^[^A-Za-z]*', '', re.sub(r'[^A-Za-z]*$', '', left))
            right_clean = re.sub(r'^[^A-Za-z]*', '', re.sub(r'[^A-Za-z]*$', '', right))

            if not left_clean or not right_clean:
                j += 1
                continue

            # At least one must be short (hyphenation fragment)
            if len(left_clean) > 7 and len(right_clean) > 7:
                j += 1
                continue

            # Skip if both are already valid words
            if left_clean.lower() in spell and right_clean.lower() in spell:
                j += 1
                continue

            # Try joining
            joined = left_clean.lower() + right_clean.lower()
            if joined in spell:
                # Reconstruct with original punctuation
                # Keep leading punct from left, trailing punct from right
                left_prefix = re.match(r'^([^A-Za-z]*)', left).group(1)
                right_suffix = re.search(r'([^A-Za-z]*)$', right).group(1)

                # Preserve capitalization
                if left_clean[0].isupper():
                    rejoined = left_clean + right_clean
                else:
                    rejoined = left_clean + right_clean

                words[j] = left_prefix + rejoined + right_suffix
                words.pop(j + 1)
                dehyphen_count += 1
                continue  # don't increment j, check the new pair

            j += 1

        paragraphs[i] = ' '.join(words)

    if dehyphen_count:
        log(f"  Rejoined {dehyphen_count} hyphen-split words")

    # Phase 3c: Fix "Th e", "Th is", "Th at" etc. — pypdf ligature decomposition
    # artifact where "Th" is extracted as a separate token. Both "th" and "e" are
    # valid words so Phase 3b skips them. Fix by merging when Th+word is a known word.
    th_fix_count = 0
    _th_pat = re.compile(r'\bTh (\w+)')
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue

        def _th_repl(m):
            nonlocal th_fix_count
            suffix = m.group(1)
            merged = 'Th' + suffix
            if merged.lower() in spell:
                th_fix_count += 1
                return merged
            return m.group(0)

        paragraphs[i] = _th_pat.sub(_th_repl, paragraphs[i])

    if th_fix_count:
        log(f"  Fixed {th_fix_count} \"Th e/is/at\" ligature splits")

    # Phase 3d: Fix remaining fi/fl ligature splits in hyphenated compounds
    # and other contexts Phase 3b missed. Targeted regex: find "fi " or "fl "
    # mid-word where merging produces a known dictionary word.
    # Handles: "drug-traffi cking" -> "drug-trafficking", "T raffi cking" -> "Trafficking"
    _fifl_count = 0

    def _fix_fifl(m):
        nonlocal _fifl_count
        prefix = m.group(1)   # e.g., "traffi" or "raffi" or "confl"
        suffix = m.group(2)   # e.g., "cking" or "ict" or "ows"
        merged = prefix + suffix
        # Check if merged form (or its lowercase) is a known word
        if merged.lower() in spell:
            _fifl_count += 1
            return merged
        # Check common suffixes: -ing, -ed, -tion, -ly, -er, -ment, -ness, -ous, -ive, -al
        # Strip suffix and check root
        for suf in ('ing', 'ed', 'tion', 'sion', 'ly', 'er', 'ment', 'ness', 'ous', 'ive', 'al', 'ence', 'ance', 'ity', 'able', 'ible'):
            if merged.lower().endswith(suf):
                root = merged[:len(merged)-len(suf)].lower()
                if root in spell or root + 'e' in spell:
                    _fifl_count += 1
                    return merged
        return m.group(0)

    _fifl_pat = re.compile(r'\b(\w*f[il]) (\w+)')
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        paragraphs[i] = _fifl_pat.sub(_fix_fifl, paragraphs[i])

    # Also handle ffi/ffl triple ligature splits: "ra ffi cking" -> "trafficking"
    # Pattern: optional prefix + space + ffi/ffl + space + suffix
    _ffi_count = 0

    def _fix_ffi(m):
        nonlocal _ffi_count
        prefix = m.group(1) or ''  # e.g., "tra", "ra", "" (may be empty)
        lig = m.group(2)           # "ffi" or "ffl"
        suffix = m.group(3)        # e.g., "cking", "ckers"
        merged = prefix + lig + suffix
        if merged.lower() in spell:
            _ffi_count += 1
            # Preserve original capitalization
            if prefix and prefix[0].isupper():
                return merged[0].upper() + merged[1:]
            return merged
        # Try common suffixes
        for suf in ('ing', 'ed', 'tion', 'ly', 'er', 'ers', 'ment', 'es', 'ence', 'ance', 'al', 'le', 'les'):
            if merged.lower().endswith(suf):
                root = merged[:len(merged)-len(suf)].lower()
                if root in spell or root + 'e' in spell:
                    _ffi_count += 1
                    if prefix and prefix[0].isupper():
                        return merged[0].upper() + merged[1:]
                    return merged
        return m.group(0)

    # Match: optional word chars + space? + ffi/ffl + space + word chars
    _ffi_pat = re.compile(r'\b(\w*?)[\s]?(ff[il]) (\w+)')
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        paragraphs[i] = _ffi_pat.sub(_fix_ffi, paragraphs[i])

    if _ffi_count:
        log(f"  Fixed {_ffi_count} ffi/ffl triple-ligature splits")

    if _fifl_count:
        log(f"  Fixed {_fifl_count} remaining fi/fl ligature splits in compounds")

    # Phase 4: Strip inline footnote/endnote reference numbers
    # pypdf extracts superscript numbers as full-size digits stuck to text,
    # e.g., "landscape art.3" -> "landscape art."
    #        "natural theology.5Not" -> "natural theology. Not"
    # These reset at 1 each chapter and are useless without linked endnotes.

    footnote_pattern = re.compile(
        r'(?<=[a-zA-Z\.\,\"\'\)\?\!\u201d])'  # after letter, punct, or closing smart quote
        r'(\d{1,3})'                            # the footnote number
        r'(?=\s+[A-Z]|\s*$)'                   # before new sentence or end of paragraph
    )

    # Also catch footnotes jammed right against the next word with no space:
    # "theology.5Not" -> "theology. Not"
    footnote_jammed = re.compile(
        r'(?<=[a-zA-Z\.\,\"\'\)\?\!\u201d])'
        r'(\d{1,3})'
        r'(?=[A-Z][a-z])'                       # immediately followed by capitalized word
    )

    footnote_count = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        original = paragraphs[i]
        # First pass: footnotes before whitespace + capital
        paragraphs[i] = footnote_pattern.sub('', paragraphs[i])
        # Second pass: footnotes jammed against next word (add space)
        paragraphs[i] = footnote_jammed.sub(' ', paragraphs[i])
        if paragraphs[i] != original:
            footnote_count += 1

    if footnote_count:
        log(f"  Stripped footnote references from {footnote_count} paragraphs")

    # Phase 5: Clean up orphaned fragments from header/footnote stripping
    # After stripping headers, page numbers and stray characters can be left behind:
    #   - "C its parameters..." (single letter)
    #   - "60 on the other..." (orphaned page number)
    #   - "? against Tom Paine..." (stray punctuation)
    #   - "41" as a standalone short paragraph (just a page number)
    orphan_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        stripped = paragraphs[i].strip()

        # Remove standalone short number-only paragraphs (orphaned page numbers)
        # e.g., "41" or "IO3" left after header text was stripped
        if re.match(r'^[IO\d!]{1,4}$', stripped):
            paragraphs[i] = ''
            orphan_fixes += 1
            continue

        # Remove leading orphaned page number before lowercase continuation
        # e.g., "60 on the other--and it is important..." -> "on the other..."
        # But DON'T match if the number is part of real content like "3 John" or "1 Corinthians"
        m = re.match(r'^[IO\d!]{1,4}\s+([a-z])', stripped)
        if m and len(stripped) > 30:
            paragraphs[i] = stripped[m.start(1):].strip()
            orphan_fixes += 1
            # Rejoin to previous paragraph since this is a continuation
            for j in range(i - 1, -1, -1):
                if paragraphs[j] and paragraphs[j].strip():
                    if heading_indices and j in heading_indices:
                        continue
                    paragraphs[j] = paragraphs[j].rstrip() + ' ' + paragraphs[i]
                    paragraphs[i] = ''
                    break
            continue

        # Catch any leading 2-3 digit number at paragraph start (orphaned page number)
        # Single-digit numbers could be real content ("3 John", "5 reasons"), so skip those
        # but 2-3 digit numbers at paragraph start are virtually always page numbers
        m2 = re.match(r'^(\d{2,3})\s+(\S)', stripped)
        if m2 and len(stripped) > 40:
            paragraphs[i] = stripped[m2.end(1):].strip()
            orphan_fixes += 1
            # Rejoin to previous paragraph if starts with lowercase
            if paragraphs[i] and paragraphs[i][0].islower():
                for j in range(i - 1, -1, -1):
                    if paragraphs[j] and paragraphs[j].strip():
                        if heading_indices and j in heading_indices:
                            continue
                        paragraphs[j] = paragraphs[j].rstrip() + ' ' + paragraphs[i]
                        paragraphs[i] = ''
                        break
            continue

        # Remove leading stray punctuation before text continuation
        # e.g., "? against Tom Paine..." -> "against Tom Paine..."
        m = re.match(r'^[?!;:,\.\-\—]+\s+([A-Za-z])', stripped)
        if m and len(stripped) > 30:
            paragraphs[i] = stripped[m.start(1):].strip()
            orphan_fixes += 1
            # If starts with lowercase, rejoin to previous paragraph
            if paragraphs[i] and paragraphs[i][0].islower():
                for j in range(i - 1, -1, -1):
                    if paragraphs[j] and paragraphs[j].strip():
                        if heading_indices and j in heading_indices:
                            continue
                        paragraphs[j] = paragraphs[j].rstrip() + ' ' + paragraphs[i]
                        paragraphs[i] = ''
                        break
            continue

        # Single non-ASCII character or ASCII letter (not I or A) before lowercase
        # Catches: "C its parameters", etc.
        m = re.match(r'^([^\sa-z\d"\'(]{1,2})\s+([a-z])', stripped)
        if m and len(stripped) > 30:
            fragment = m.group(1)
            # Don't strip if fragment is a valid word
            valid_starts = {'I', 'A', 'In', 'An', 'It', 'Is', 'If', 'Or', 'On', 'At', 'He', 'We', 'So', 'Do', 'No', 'My', 'Up', 'Am', 'As', 'Be', 'By', 'Go', 'Oh'}
            if fragment not in valid_starts:
                paragraphs[i] = stripped[m.end(1):].strip()
                orphan_fixes += 1
                # Rejoin to previous paragraph
                for j in range(i - 1, -1, -1):
                    if paragraphs[j] and paragraphs[j].strip():
                        if heading_indices and j in heading_indices:
                            continue
                        paragraphs[j] = paragraphs[j].rstrip() + ' ' + paragraphs[i]
                        paragraphs[i] = ''
                        break
                continue

        # Remove leading 1-2 random characters before continuation text
        # e.g., "Il the landscape itself" -> "the landscape itself"
        # e.g., "Oj The next sentence" -> "The next sentence"
        m = re.match(r'^([A-Z][a-z]?)\s+(.*)', stripped)
        if m and len(stripped) > 40:
            leading = m.group(1)
            rest = m.group(2)
            if len(leading) <= 2 and leading not in {'I', 'A', 'In', 'An', 'It', 'Is', 'If', 'Or', 'On', 'At', 'He', 'We', 'So', 'Do', 'No', 'My', 'Up', 'Am', 'As', 'Be', 'By', 'Go', 'Oh'}:
                paragraphs[i] = rest.strip()
                orphan_fixes += 1
                # If starts with lowercase, rejoin to previous paragraph
                if paragraphs[i] and paragraphs[i][0].islower():
                    for j in range(i - 1, -1, -1):
                        if paragraphs[j] and paragraphs[j].strip():
                            if heading_indices and j in heading_indices:
                                continue
                            paragraphs[j] = paragraphs[j].rstrip() + ' ' + paragraphs[i]
                            paragraphs[i] = ''
                            break
                continue

    if orphan_fixes:
        log(f"  Cleaned {orphan_fixes} orphaned character/number fragments")

    # Phase 6: Remove duplicate title fragments near chapter headings
    # Only remove short paragraphs that:
    #   - Match a bookmark title fragment
    #   - Don't end with a period (real sentences end with periods)
    #   - Are near other short title-like paragraphs (clustered at chapter starts)
    if bookmark_titles:
        clean_titles = set()
        for title in bookmark_titles:
            t = title.strip().lower()
            clean_titles.add(t)
            t_stripped = re.sub(r'^\d{1,3}[\.\)]\s*', '', t).strip()
            if t_stripped:
                clean_titles.add(t_stripped)
                # Split on periods and colons only (not dashes -- too aggressive)
                for part in re.split(r'[\.\:]', t_stripped):
                    part = part.strip()
                    if len(part) > 10:
                        clean_titles.add(part)

        title_dupes_removed = 0
        for i in range(len(paragraphs)):
            if not paragraphs[i]:
                continue
            para = paragraphs[i].strip()
            if len(para) > 80 or len(para) < 5:
                continue
            # Don't remove if it's a Markdown heading or at a heading index
            if para.startswith('#'):
                continue
            if heading_indices and i in heading_indices:
                continue
            # Don't remove if it ends with sentence-ending punctuation
            # (real content sentences end with periods; title fragments don't)
            if para.endswith(('.', '!', '?', ':')):
                continue

            para_lower = para.lower()

            # Check exact match against title fragments
            matched = para_lower in clean_titles

            # Check if it's a substring of a title AND very short (< 40 chars)
            if not matched and len(para) < 40:
                for title in bookmark_titles:
                    title_clean = re.sub(r'^\d{1,3}[\.\)]\s*', '', title.strip().lower()).strip()
                    if len(para_lower) >= 8 and para_lower in title_clean:
                        matched = True
                        break

            if matched:
                paragraphs[i] = ''
                title_dupes_removed += 1

        if title_dupes_removed:
            log(f"  Removed {title_dupes_removed} duplicate title fragments")

    # Phase 7: Indent dialogue lines
    # Detect patterns like "Koko That me." or "Barbara Is that really you?"
    # where a short line starts with a capitalized name followed by dialogue.
    # These get a leading tab for readability in the final output.
    # Only apply if we detect a cluster of 3+ such lines nearby (confirms dialogue format)

    dialogue_pattern = re.compile(
        r'^([A-Z][a-z]+)\s+((?:[A-Z][a-z]|[A-Z][A-Z]|["\'\(]).+)$'  # "Name Text..."
    )

    # First pass: identify dialogue line candidates
    dialogue_candidates = []
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        para = paragraphs[i].strip()
        # Dialogue lines are short (under 120 chars typically)
        if len(para) > 150:
            continue
        if dialogue_pattern.match(para):
            dialogue_candidates.append(i)

    # Second pass: only indent if there's a cluster (3+ candidates within 10 paragraphs)
    dialogue_indices = set()
    for idx in dialogue_candidates:
        nearby = [c for c in dialogue_candidates if abs(c - idx) <= 10]
        if len(nearby) >= 3:
            dialogue_indices.update(nearby)

    # Apply indentation
    dialogue_indented = 0
    for i in dialogue_indices:
        if paragraphs[i] and not paragraphs[i].startswith('\t'):
            paragraphs[i] = '\t' + paragraphs[i]
            dialogue_indented += 1

    if dialogue_indented:
        log(f"  Indented {dialogue_indented} dialogue lines")

    # Phase 8: Collapse spaced-letter pdfminer artifacts
    # pdfminer sometimes extracts certain fonts with spaces between every character:
    # "e x a c t h a r m o n y o f d o m i n i o n" -> "exact harmony of dominion"
    # Detect runs of (single_char space){3,} single_char, collapse spaces, then
    # re-insert word boundaries using dictionary lookup.

    spaced_pattern = re.compile(
        r'(?:(?<=\s)|(?<=^))'            # preceded by whitespace or start
        r'((?:[\w,.\';:!?\-] ){3,}'      # 3+ single chars (incl punctuation) each followed by space
        r'[\w,.\';:!?\-])'               # final single char
        r'(?=\s|$)'                       # followed by whitespace or end
    )

    _vowels = set('aeiouAEIOU')

    def _split_words_greedy(letters, spell_dict):
        """Split a run of letters into words using greedy longest-match dictionary lookup.
        When no dictionary word is found, consumes up to the next vowel-consonant
        boundary where a known word begins, keeping unknown terms intact."""
        result = []
        i = 0
        n = len(letters)
        while i < n:
            # Try longest possible word first, down to length 1
            best = None
            max_len = min(n - i, 20)  # cap at 20-char words
            for length in range(max_len, 0, -1):
                candidate = letters[i:i + length]
                # Single char: only accept 'a', 'I', 'o' (common single-char words)
                if length == 1:
                    if candidate.lower() in ('a', 'i', 'o'):
                        best = candidate
                    break
                if candidate.lower() in spell_dict:
                    best = candidate
                    break
            if best:
                result.append(best)
                i += len(best)
            else:
                # No dictionary match — consume unknown chunk until we find a
                # position where a known word starts (scan from earliest).
                # This keeps unknown terms like "simi" intact instead of "s i m i".
                chunk_end = i + 1
                for k in range(i + 2, n + 1):
                    # Check if a known word starts at position k
                    remainder = letters[k:k + 20] if k < n else ''
                    found_word_at_k = False
                    for wl in range(min(len(remainder), 20), 1, -1):
                        if remainder[:wl].lower() in spell_dict:
                            found_word_at_k = True
                            break
                    if found_word_at_k:
                        chunk_end = k
                        break
                else:
                    # No known word found in remainder — take everything
                    chunk_end = n
                result.append(letters[i:chunk_end])
                i = chunk_end
        return ' '.join(result)

    def _collapse_spaced_run(run_text, spell_dict):
        """Collapse a spaced-letter run back into normal text with word boundaries."""
        # Strip spaces to get raw character stream
        raw = run_text.replace(' ', '')

        # Split into letter-runs and punctuation tokens
        # e.g. "exactharmonyofdominion'because" -> ["exactharmonyofdominion", "'", "because"]
        # e.g. "Son,graceby" -> ["Son", ",", "graceby"]
        tokens = re.findall(r"[a-zA-Z]+|[^a-zA-Z]+", raw)

        rebuilt_parts = []
        for token in tokens:
            if re.match(r'^[a-zA-Z]+$', token):
                # Letter run — split into dictionary words
                words = _split_words_greedy(token, spell_dict)
                rebuilt_parts.append(words)
            else:
                # Punctuation — keep as-is, attach to previous part (no leading space)
                rebuilt_parts.append(token)

        # Join: add space between consecutive letter-run tokens,
        # but punctuation attaches directly to the preceding token
        result_parts = []
        for part in rebuilt_parts:
            if not result_parts:
                result_parts.append(part)
            elif re.match(r'^[a-zA-Z]', part) and result_parts[-1] and re.search(r'[a-zA-Z]$', result_parts[-1]):
                # Two letter-runs adjacent — add space
                result_parts.append(' ' + part)
            elif re.match(r'^[^a-zA-Z]', part):
                # Punctuation — attach directly, then add space after
                result_parts.append(part + ' ')
            else:
                result_parts.append(part)

        return ''.join(result_parts).strip()

    # Build a set for O(1) dictionary lookup from the spellchecker
    spell_words = set(spell.word_frequency.words())

    # Add theological/patristic terms that pyspellchecker won't know
    _theological_terms = [
        'homoousios', 'homoiousios', 'ousia', 'hypostasis', 'hypostases',
        'theologia', 'economia', 'consubstantial', 'basil', 'nicaea',
        'arian', 'arianism', 'eunomius', 'apollinaris', 'gregory', 'nyssa',
        'cappadocian', 'trinitarian', 'godhead', 'athanasius', 'origen',
        'tertullian', 'hilary', 'ambrose', 'eusebius', 'chrysostom',
        'augustine', 'epiphanius', 'didymus', 'marcellus', 'sabellius',
        'subordinationism', 'modalism', 'monarchian', 'christological',
        'pneumatological', 'soteriological', 'eschatological', 'patristic',
        'anathema', 'creed', 'synod', 'ecclesial', 'catechetical',
        'homoian', 'anomoian', 'heteroousios', 'prosopa', 'prosopon',
        'substantia', 'essentia', 'simi', 'similitude',
    ]
    spell_words.update(_theological_terms)

    spaced_collapsed = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue

        line = paragraphs[i]
        matches = list(spaced_pattern.finditer(line))
        if not matches:
            continue

        new_line = line
        # Process matches in reverse order so replacements don't shift offsets
        for m in reversed(matches):
            original_run = m.group(1)
            # Skip false positives: require 3+ distinct letter characters.
            # This filters out TOC dot leaders ('. . . . .') and digit
            # sequences ('9 8 7 6 5 4 3 2') which aren't spaced-letter artifacts.
            distinct_letters = set(c for c in original_run if c.isalpha())
            if len(distinct_letters) < 3:
                continue
            collapsed = _collapse_spaced_run(original_run, spell_words)
            new_line = new_line[:m.start(1)] + collapsed + new_line[m.end(1):]

        if new_line != line:
            spaced_collapsed += 1
            log(f"  [Phase 8] Collapsed spaced-letter artifact in para {i}:")
            log(f"    BEFORE: {line.strip()[:160]}")
            log(f"    AFTER:  {new_line.strip()[:160]}")
            paragraphs[i] = new_line

    if spaced_collapsed:
        log(f"  Phase 8: collapsed {spaced_collapsed} spaced-letter artifact(s)")

    # Phase 9: Detect and remove repeated-fragment running headers
    # Some PDFs have running headers/footers that survived earlier cleanup because
    # they're mixed-case (not ALL-CAPS) and lack page numbers.
    # Two-pass approach:
    #   Pass A: find short paragraphs that repeat 3+ times (standalone headers)
    #   Pass B: find substrings (20+ chars) that appear in 5+ paragraphs (embedded headers)
    phase9_stripped = 0
    phase9_embedded = 0

    # Pass A: Standalone repeated short paragraphs
    frag_candidates = {}
    for i, p in enumerate(paragraphs):
        s = p.strip()
        if not s or len(s) > 150 or len(s) < 10:
            continue
        if s.startswith('#'):
            continue
        if heading_indices and i in heading_indices:
            continue
        norm = re.sub(r'\s+', ' ', s).strip()
        if norm not in frag_candidates:
            frag_candidates[norm] = []
        frag_candidates[norm].append(i)

    repeated_fragments = {}
    for norm, indices in frag_candidates.items():
        if len(indices) >= 3:
            repeated_fragments[norm] = indices

    if repeated_fragments:
        for norm, indices in repeated_fragments.items():
            for idx in indices:
                paragraphs[idx] = ''
                phase9_stripped += 1
            log(f"  [Phase 9] Stripped repeated fragment (x{len(indices)}): '{norm[:80]}'")

    # Pass B: Detect repeated substrings embedded in longer paragraphs.
    # Strategy: extract candidate substrings from paragraph starts/middles,
    # then count how many distinct paragraphs contain each candidate.
    # A substring appearing in 5+ paragraphs is likely a running header.
    # Use known_headers from Phase 0 AND discover new ones by frequency.
    embedded_headers = set()

    # Add any already-known headers from Phase 0 standalone detection
    for h in known_headers:
        embedded_headers.add(h)

    # Add pre-scan fragments (detected before any phase modified them)
    for frag in _prescan_fragments:
        embedded_headers.add(frag)

    # Also add any Phase 9 standalone fragments we just found
    for norm in repeated_fragments:
        embedded_headers.add(norm)

    # Discover new embedded headers: look for substrings of 20-100 chars
    # that appear as-is in 5+ different paragraphs. Use a sliding window
    # approach on the first occurrence to extract the candidate, then count.
    # Optimization: extract candidate fragments from paragraph prefixes
    # (most running headers appear at paragraph boundaries).
    prefix_candidates = {}
    for i, p in enumerate(paragraphs):
        s = p.strip()
        if not s or len(s) < 30:
            continue
        if s.startswith('#'):
            continue
        if heading_indices and i in heading_indices:
            continue
        # Try the first 40-80 chars as a potential header prefix
        for length in (80, 60, 40):
            if len(s) > length:
                candidate = re.sub(r'\s+', ' ', s[:length]).strip()
                if candidate not in prefix_candidates:
                    prefix_candidates[candidate] = set()
                prefix_candidates[candidate].add(i)

    for candidate, para_set in prefix_candidates.items():
        if len(para_set) >= 5 and len(candidate) >= 20:
            embedded_headers.add(candidate)

    # Now strip all embedded headers from paragraphs
    if embedded_headers:
        # Sort longest first to avoid partial matches
        sorted_headers = sorted(embedded_headers, key=len, reverse=True)
        for frag in sorted_headers:
            frag_words = frag.split()
            if not frag_words:
                continue
            frag_pattern = r'\s*'.join(re.escape(w) for w in frag_words)
            frag_re = re.compile(frag_pattern)
            for i, p in enumerate(paragraphs):
                if not p or not p.strip():
                    continue
                if heading_indices and i in heading_indices:
                    continue
                m = frag_re.search(p)
                if m:
                    before = p[:m.start()]
                    after = p[m.end():]
                    new_p = (before.rstrip() + ' ' + after.lstrip()).strip() if before.strip() and after.strip() else (before + after).strip()
                    if new_p and new_p != p.strip():
                        paragraphs[i] = new_p
                        phase9_embedded += 1
                    elif not new_p:
                        paragraphs[i] = ''
                        phase9_embedded += 1

    if phase9_stripped or phase9_embedded:
        log(f"  Phase 9: stripped {phase9_stripped} standalone + {phase9_embedded} embedded repeated fragments")

    # Log results
    log(f"  OCR cleanup: checked {words_checked:,} words, made {fixes_made} corrections")
    if fix_log:
        # Show top corrections
        sorted_fixes = sorted(fix_log.items(), key=lambda x: -x[1])
        for fix_desc, count in sorted_fixes[:15]:
            log(f"    {fix_desc} (x{count})")
        if len(sorted_fixes) > 15:
            log(f"    ... and {len(sorted_fixes) - 15} more unique corrections")

    # FINAL PASS: Catch any remaining leading page numbers at paragraph starts
    # This runs after ALL phases to catch numbers orphaned by title stripping,
    # header removal, or other late-stage cleanup.
    # Also strips single-digit superscript footnote references that pypdf
    # extracted as full-size digits at paragraph starts (e.g., "5 They compete...")
    final_num_fixes = 0
    for i in range(len(paragraphs)):
        if not paragraphs[i]:
            continue
        stripped = paragraphs[i].strip()
        # 1-3 digit number at paragraph start in a long paragraph
        m = re.match(r'^(\d{1,3})\s+(.*)', stripped, re.DOTALL)
        if m and len(stripped) > 15:
            num = m.group(1)
            rest = m.group(2)
            # Don't strip heading-numbered paragraphs
            if heading_indices and i in heading_indices:
                continue
            # Don't strip if followed by a period (numbered list: "1. Introduction")
            if re.match(r'^(\d{1,3})\.\s', stripped):
                continue
            # Don't strip if followed by a closing paren (numbered list: "1) First item")
            if re.match(r'^(\d{1,3})\)\s', stripped):
                continue
            # Don't strip if it looks like a real address or list item
            next_word = rest.split()[0] if rest.split() else ''
            # Keep if: starts with a capitalized word that could be a name/place
            # AND the number could be a street address (next word capitalized)
            if next_word and next_word[0].isupper() and num in ('198', '200', '100', '300', '400', '500'):
                continue  # likely a street address
            # Don't strip if the remaining text is very short AND starts with
            # a digit (would be stripping part of a number sequence like "1 2 3")
            if len(rest.strip()) < 5:
                continue
            # Don't strip if the next word is a unit/quantity — the number is
            # content, not a footnote (e.g., "90 percent", "25 million barrels")
            next_lower = next_word.lower().rstrip('.,;:')
            _unit_words = {
                'percent', 'per', 'million', 'billion', 'thousand', 'hundred',
                'tons', 'barrels', 'cents', 'years', 'months', 'days', 'hours',
                'minutes', 'miles', 'kilometers', 'feet', 'meters', 'pounds',
                'kilograms', 'gallons', 'liters', 'acres', 'people', 'men',
                'women', 'children', 'soldiers', 'troops', 'ships', 'planes',
            }
            if next_lower in _unit_words:
                continue
            # Don't strip if next word is lowercase — the number is likely
            # part of the sentence (e.g., "10 of the 12 ministers")
            if next_word and next_word[0].islower():
                continue

            paragraphs[i] = rest
            final_num_fixes += 1
            # If starts with lowercase, rejoin to previous
            if rest and rest[0].islower():
                for j in range(i - 1, -1, -1):
                    if paragraphs[j] and paragraphs[j].strip():
                        if heading_indices and j in heading_indices:
                            continue
                        paragraphs[j] = paragraphs[j].rstrip() + ' ' + paragraphs[i]
                        paragraphs[i] = ''
                        break

    if final_num_fixes:
        log(f"  [FINAL] Stripped {final_num_fixes} remaining leading page numbers")

    # Phase 9b: Re-strip embedded headers that may have been reintroduced
    # by the FINAL PASS orphan rejoining (joining lowercase-start fragments
    # back into paragraphs that previously had their headers stripped).
    if embedded_headers:
        phase9b_count = 0
        sorted_headers = sorted(embedded_headers, key=len, reverse=True)
        for frag in sorted_headers:
            frag_words = frag.split()
            if not frag_words:
                continue
            frag_pattern = r'\s*'.join(re.escape(w) for w in frag_words)
            frag_re = re.compile(frag_pattern)
            for i, p in enumerate(paragraphs):
                if not p or not p.strip():
                    continue
                if heading_indices and i in heading_indices:
                    continue
                m = frag_re.search(p)
                if m:
                    before = p[:m.start()]
                    after = p[m.end():]
                    new_p = (before.rstrip() + ' ' + after.lstrip()).strip() if before.strip() and after.strip() else (before + after).strip()
                    if new_p and new_p != p.strip():
                        paragraphs[i] = new_p
                        phase9b_count += 1
                    elif not new_p:
                        paragraphs[i] = ''
                        phase9b_count += 1
        if phase9b_count:
            log(f"  Phase 9b: stripped {phase9b_count} additional embedded headers after FINAL PASS")

    # Phase 10: Rejoin page-boundary sentence splits.
    # pypdf treats each page as a separate text block, so sentences that span
    # page boundaries get split into separate paragraphs. Detect and merge.
    phase10_merged = 0

    # Sentence-ending punctuation (with optional trailing quotes/parens)
    _sent_end_re = re.compile(
        r'[.!?][\u201d\u2019"\')]*\s*$'      # period/excl/question + optional close quotes
        r'|'
        r'[\u201d\u2019"\')]\s*$'             # closing quote/paren at end (implied sentence end)
        r'|'
        r'[:\-\u2014]\s*$'                     # colon/dash at end (quote intro — don't merge)
        r'|'
        r'\]\s*$'                              # closing bracket
    )

    # Patterns that indicate the next paragraph is a new section, not a continuation
    _new_section_re = re.compile(
        r'^(?:'
        r'#'                                   # heading
        r'|<<PAGE:'                            # page marker
        r'|\d+\.\s+[A-Z]'                     # numbered heading like "2. Even the..."
        r'|Chapter\s'                          # chapter heading
        r'|Part\s'                             # part heading
        r'|\[(?:The |Ed)'                      # editorial bracket like "[The writer..."
        r'|"\s*$'                              # lone opening quote
        r')'
    )

    # Orphaned footnote/page numbers at paragraph end (strip before checking)
    _trailing_nums_re = re.compile(r'\s+\d{1,3}(?:\s+\d{1,3})*\s*$')

    i = 0
    while i < len(paragraphs) - 1:
        curr = paragraphs[i].strip()
        if not curr or len(curr) < 20 or curr.startswith('#') or curr.startswith('<<PAGE:'):
            i += 1
            continue
        # Don't merge FROM a heading paragraph
        if heading_indices and i in heading_indices:
            i += 1
            continue

        # Find next non-empty paragraph
        j = i + 1
        while j < len(paragraphs) and not paragraphs[j].strip():
            j += 1
        if j >= len(paragraphs):
            break

        nxt = paragraphs[j].strip()
        if not nxt or len(nxt) < 10 or nxt.startswith('#') or nxt.startswith('<<PAGE:'):
            i = j + 1
            continue
        # Don't merge INTO a heading paragraph
        if heading_indices and j in heading_indices:
            i = j + 1
            continue

        # Skip if next paragraph looks like a new section
        if _new_section_re.match(nxt):
            i = j + 1
            continue

        # Strip trailing orphan footnote/page numbers for end-of-sentence check
        curr_clean = _trailing_nums_re.sub('', curr).rstrip()
        if not curr_clean:
            i = j + 1
            continue

        # Check if current paragraph ends mid-sentence
        if _sent_end_re.search(curr_clean):
            # Ends with sentence-ending punctuation — don't merge
            i = j + 1
            continue

        # Current paragraph ends mid-sentence. Merge with next.
        # Join with a space (the sentence continues)
        paragraphs[i] = curr.rstrip() + ' ' + nxt.lstrip()
        paragraphs[j] = ''
        phase10_merged += 1
        # Don't advance i — the merged paragraph might need another merge
        continue

    if phase10_merged:
        log(f"  Phase 10: merged {phase10_merged} page-boundary sentence splits")

    fix_stats = {
        'unicode_normalized': normalized,
        'backtick_fixes': backtick_fixes,
        'rn_m_fixes': fixes_made,
        'i_to_1_fixes': i_to_1_fixes + standalone_i_fixes,
        'o_to_0_fixes': o_to_0_fixes,
        'merged_word_fixes': merged_word_count,
        'ligature_fixes': ligature_fixes,
        'dehyphenation_fixes': dehyphen_count,
    }
    return paragraphs, fix_stats


def _table_to_html(table):
    """Convert a PyMuPDF Table object to a semantic HTML <table> string.

    The cell text comes from table.extract(), which reads the characters
    find_tables() already collected from the PDF's glyph stream (not OCR) and
    gives a cell the characters whose middle lies inside it.  page.get_textbox()
    took every character whose box touched the cell, so in a table set on tight
    rows each cell also held the row above or below, and it walked the whole
    page once per cell (EB-382 D4: vSphere 1.2 s became 19 s).  Empty and merged
    cells are kept as empty cells so the column structure survives Calibre.

    Args:
        table: A pymupdf.table.Table object (returned by page.find_tables()).

    Returns:
        An HTML string starting with <table> and ending with </table>.
    """
    from html import escape as _esc
    lines = ['<table border="1" cellpadding="4" cellspacing="0" style="border-collapse:collapse;margin:1em 0;">']
    for row_idx, row in enumerate(table.extract()):
        lines.append('  <tr>')
        tag = 'th' if row_idx == 0 else 'td'
        for cell_text in row:
            # None is a merged/spanned cell: an empty cell keeps the column count
            cell_text = ' '.join((cell_text or '').split())
            lines.append(f'    <{tag}>{_esc(cell_text)}</{tag}>')
        lines.append('  </tr>')
    lines.append('</table>')
    return '\n'.join(lines)


# EB-382 D4: the smallest grid find_tables() may report that is taken for a table.
_TABLE_MIN_ROWS = 2
_TABLE_MIN_COLS = 2


def _extract_html_with_pymupdf_columns(pdf_path, log, page_range=None, use_tables=False):
    """Extract HTML-ready paragraph dicts from a two-column PDF using PyMuPDF.

    Uses page.get_text("dict") for font metadata (size, bold, italic, superscript)
    per span. Processes blocks in two-column reading order: top headers, left column
    body, right column body, left column footnotes, right column footnotes, bottom
    footers. Footnote zone = bottom 15% of page (y0 >= page_height * 0.85).

    When use_tables=True (SCRUM-300 pilot, opt-in only), calls page.find_tables()
    on each page before processing text blocks.  Detected tables are emitted as
    is_raw_html para_dicts containing pre-built <table> markup; text blocks whose
    bounding boxes overlap the table region are suppressed to avoid double-emission.

    Returns (para_dicts, body_size) with the same schema as extract_with_pdfminer_html(),
    so all downstream processing (rejoin_html_fragments, format_paragraphs_as_html,
    _link_endnotes) works unchanged.
    """
    import pymupdf
    import re
    from collections import defaultdict, Counter

    doc = pymupdf.open(pdf_path)
    total_pages = len(doc)
    all_paras = []

    # Determine page range (EB-74: chunked extraction)
    if page_range:
        start_pg, end_pg = page_range
        end_pg = min(end_pg, total_pages)
        page_indices = range(start_pg, end_pg)
        log(f"  PyMuPDF HTML extraction: pages {start_pg + 1}-{end_pg} of {total_pages}")
    else:
        page_indices = range(total_pages)

    try:
        for pg_idx in page_indices:
            pg = pg_idx + 1  # 1-indexed
            page = doc[pg_idx]
            page_dict = page.get_text("dict")
            page_w = page.rect.width
            page_h = page.rect.height
            if page_w <= 0 or page_h <= 0:
                continue
            page_mid = page_w / 2.0
            footnote_y_hard = page_h * 0.85   # hard threshold: always footnote
            footnote_y_soft = page_h * 0.60   # soft threshold: footnote if smaller font

            # Insert page marker (same schema as extract_with_pdfminer_html)
            all_paras.append({
                'text': '', 'font_size': 0, 'is_bold': False, 'is_italic': False,
                'is_centered': False, 'is_all_caps': False, 'page_number': pg,
                'line_count': 0, 'char_count': 0, 'is_page_marker': True
            })

            # ── SCRUM-300 table detection (opt-in) ─────────────────────────────
            # Collect table bounding boxes so that text blocks overlapping a
            # detected table region can be suppressed (avoiding double-emission).
            _table_bboxes = []  # list of (x0, y0, x1, y1) for each detected table
            # EB-382 D4: each table becomes a block of its own, placed in reading order with the text blocks
            # (its column, by its top edge) instead of before the page's text.
            _table_blocks = []
            # find_tables() builds cells from the page's vector graphics (its default "lines" strategy), so a
            # page that draws nothing cannot hold a table and is not searched.
            if use_tables and page.get_cdrawings():
                try:
                    _tab_result = page.find_tables()
                    # A table has two rows and two columns at least: a single row is a frame drawn round the
                    # text (a scan's page edge, a box), not a table.
                    _found = [_t for _t in _tab_result.tables
                              if _t.row_count >= _TABLE_MIN_ROWS and _t.col_count >= _TABLE_MIN_COLS]
                    for _t in _found:
                        _table_bboxes.append(_t.bbox)
                        _table_blocks.append({"bbox": tuple(_t.bbox), "lines": [],
                                              "_table_html": _table_to_html(_t)})
                    if _found:
                        log(f"    Page {pg}: {len(_found)} table(s) detected and emitted")
                except Exception as _te:
                    log(f"    [WARN] find_tables() on page {pg} failed: {_te} — skipping table detection for this page")

            def _bbox_overlaps_table(bx0, by0, bx1, by1):
                """Return True if a block bbox overlaps any detected table region."""
                for tx0, ty0, tx1, ty1 in _table_bboxes:
                    # Axis-aligned intersection
                    if bx0 < tx1 and bx1 > tx0 and by0 < ty1 and by1 > ty0:
                        return True
                return False

            # Pre-scan: compute dominant font size per block for footnote detection
            text_blocks = []
            for block in page_dict["blocks"]:
                if block["type"] != 0:
                    continue
                x0, y0, x1, y1 = block["bbox"]
                # Suppress text blocks that overlap a detected table region so that
                # table cell text is not emitted twice (once as <table>, once as <p>).
                if use_tables and _table_bboxes and _bbox_overlaps_table(x0, y0, x1, y1):
                    continue
                has_text = any(
                    span["text"].strip()
                    for line in block["lines"]
                    for span in line["spans"]
                )
                if not has_text:
                    continue
                # Compute dominant font size for this block
                sw = defaultdict(int)
                for line in block["lines"]:
                    for span in line["spans"]:
                        n = len(span["text"].strip())
                        if n > 0:
                            sw[round(span["size"] * 2) / 2] += n
                dom_size = max(sw, key=sw.get, default=0.0) if sw else 0.0
                text_blocks.append((block, dom_size))
            text_blocks.extend((tb, 0.0) for tb in _table_blocks)  # EB-382 D4: no text, so no size

            # Estimate body font size from upper 60% of page (above footnote zone)
            upper_sizes = defaultdict(int)
            for block, dom_size in text_blocks:
                if block["bbox"][1] < footnote_y_soft and dom_size > 0:
                    span_ratio = (block["bbox"][2] - block["bbox"][0]) / page_w
                    if span_ratio <= 0.70:  # column blocks only
                        for line in block["lines"]:
                            for span in line["spans"]:
                                n = len(span["text"].strip())
                                if n > 0:
                                    upper_sizes[round(span["size"] * 2) / 2] += n
            page_body_size = max(upper_sizes, key=upper_sizes.get, default=0.0) if upper_sizes else 0.0

            # Classify blocks into zones
            top_wide       = []
            left_col_body  = []
            right_col_body = []
            left_col_fnotes  = []
            right_col_fnotes = []
            bottom_wide    = []
            col_blocks     = []
            wide_blocks_raw = []

            for block, dom_size in text_blocks:
                x0, y0, x1, y1 = block["bbox"]
                span_ratio = (x1 - x0) / page_w
                x_mid = (x0 + x1) / 2.0

                # Hybrid footnote detection:
                # 1. Hard threshold (y >= 85%): always footnote
                # 2. Soft threshold (y >= 60% AND font < 90% of body): likely footnote
                is_fn = False
                # only classify column blocks as footnotes; a table is never one (EB-382 D4)
                if span_ratio <= 0.70 and "_table_html" not in block:
                    if y0 >= footnote_y_hard:
                        is_fn = True
                    elif (y0 >= footnote_y_soft and page_body_size > 0
                          and dom_size > 0 and dom_size < page_body_size * 0.95):
                        is_fn = True

                if span_ratio > 0.70:
                    wide_blocks_raw.append(block)
                elif is_fn:
                    if x_mid < page_mid:
                        left_col_fnotes.append(block)
                    else:
                        right_col_fnotes.append(block)
                else:
                    col_blocks.append(block)
                    if x_mid < page_mid:
                        left_col_body.append(block)
                    else:
                        right_col_body.append(block)

            # EB-476: a line centred on the page above both columns (a title, a running head) belongs to neither; by
            # its middle it went into one of them, and a title could come out after the left column's text.
            # A short line that starts where the right column starts has its middle near the page's too: the end of a
            # paragraph at the top of that column. It stays there; a line over both columns crosses the page's middle.
            def _centred_on_page(b):
                return abs((b["bbox"][0] + b["bbox"][2]) / 2.0 - page_mid) < page_w * 0.05

            in_columns = [b for b in col_blocks if not _centred_on_page(b)]
            columns_top = min((b["bbox"][1] for b in in_columns), default=float("-inf"))
            right_edges = [b["bbox"][0] for b in in_columns if (b["bbox"][0] + b["bbox"][2]) / 2.0 >= page_mid]

            def _over_both_columns(b):
                x0, y0, x1, _y1 = b["bbox"]
                return ("_table_html" not in b and _centred_on_page(b) and y0 < columns_top and x0 < page_mid < x1
                        and not any(abs(x0 - edge) < 3 for edge in right_edges))

            over_columns = [b for b in col_blocks if _over_both_columns(b)]
            over_ids = {id(b) for b in over_columns}
            col_blocks = [b for b in col_blocks if id(b) not in over_ids]
            left_col_body = [b for b in left_col_body if id(b) not in over_ids]
            right_col_body = [b for b in right_col_body if id(b) not in over_ids]

            # Partition wide blocks relative to first column content
            if col_blocks:
                min_col_y0 = min(b["bbox"][1] for b in col_blocks)
                for b in wide_blocks_raw:
                    if b["bbox"][1] < min_col_y0:
                        top_wide.append(b)
                    else:
                        bottom_wide.append(b)
            else:
                # No column blocks on this page — all wide blocks go to top_wide
                top_wide = wide_blocks_raw[:]
            top_wide.extend(over_columns)

            # Sort each group by y0
            top_wide.sort(key=lambda b: b["bbox"][1])
            left_col_body.sort(key=lambda b: b["bbox"][1])
            right_col_body.sort(key=lambda b: b["bbox"][1])
            left_col_fnotes.sort(key=lambda b: b["bbox"][1])
            right_col_fnotes.sort(key=lambda b: b["bbox"][1])
            bottom_wide.sort(key=lambda b: b["bbox"][1])

            ordered = (top_wide + left_col_body + right_col_body
                       + left_col_fnotes + right_col_fnotes + bottom_wide)
            footnote_blocks = set(id(b) for b in left_col_fnotes + right_col_fnotes)
            # Running header candidates: column blocks in the top 15% of the page
            # (not wide blocks — those are title-page or index content)
            _header_y_threshold = page_h * 0.15
            header_candidate_blocks = set(
                id(b) for b in (over_columns + left_col_body + right_col_body)
                if b["bbox"][1] < _header_y_threshold
            )

            rows = []       # EB-483: the tops of the page's printed rows, those of both columns together
            for top, bottom in sorted((ln["bbox"][1], ln["bbox"][3]) for b in page_dict["blocks"] if b["type"] == 0
                                      for ln in b["lines"] if any(span["text"].strip() for span in ln["spans"])):
                if not rows or top - rows[-1] > 0.4 * (bottom - top):
                    rows.append(top)

            for block in ordered:
                if "_table_html" in block:  # EB-382 D4: passed through format_paragraphs_as_html unchanged
                    all_paras.append({
                        'text': '[TABLE]',
                        'raw_html': block["_table_html"],
                        'is_raw_html': True,
                        'font_size': 0,
                        'is_bold': False,
                        'is_italic': False,
                        'is_centered': False,
                        'is_all_caps': False,
                        'page_number': pg,
                        'line_count': 0,
                        'char_count': len(block["_table_html"]),
                        'is_page_marker': False,
                    })
                    continue
                x0, y0, x1, y1 = block["bbox"]
                _is_footnote_block = id(block) in footnote_blocks
                _is_header_candidate = id(block) in header_candidate_blocks

                # Step 1: compute dominant font properties (weighted by character count)
                size_weight  = defaultdict(int)
                bold_chars   = 0
                italic_chars = 0
                total_chars  = 0
                for line in block["lines"]:
                    for span in line["spans"]:
                        n = len(span["text"].strip())
                        if n == 0:
                            continue
                        size_weight[round(span["size"] * 2) / 2] += n   # round to 0.5pt
                        if span["flags"] & 16:
                            bold_chars += n
                        if span["flags"] & 2:
                            italic_chars += n
                        total_chars += n

                if total_chars == 0:
                    continue

                dominant_size = max(size_weight, key=size_weight.get, default=0.0)
                is_bold   = bold_chars   > total_chars * 0.5
                is_italic = italic_chars > total_chars * 0.5

                # Step 2: build text with <sup>, <em>, <strong> tags
                # Superscript: flags & 1 set AND noticeably smaller than dominant size
                # Bold/italic: per-span flags that DIFFER from block's dominant style
                parts  = []
                in_sup = False
                in_em = False
                in_strong = False
                for line in block["lines"]:
                    line_parts = []
                    for span in line["spans"]:
                        text = span["text"]
                        if not text:
                            continue
                        flags = span["flags"]
                        is_sup = (flags & 1) and (span["size"] < dominant_size * 0.75)
                        span_bold = bool(flags & 16)
                        span_italic = bool(flags & 2)
                        want_strong = span_bold and not is_bold
                        want_em = span_italic and not is_italic

                        # Close tags no longer needed (reverse order)
                        if in_sup and not is_sup:
                            line_parts.append('</sup>')
                            in_sup = False
                        if in_em and not want_em:
                            line_parts.append('</em>')
                            in_em = False
                        if in_strong and not want_strong:
                            line_parts.append('</strong>')
                            in_strong = False

                        # Open tags now needed
                        if want_strong and not in_strong:
                            line_parts.append('<strong>')
                            in_strong = True
                        if want_em and not in_em:
                            line_parts.append('<em>')
                            in_em = True
                        if is_sup and not in_sup:
                            line_parts.append('<sup>')
                            in_sup = True

                        line_parts.append(text)
                    # Close any open tags at end of line
                    if in_sup:
                        line_parts.append('</sup>')
                        in_sup = False
                    if in_em:
                        line_parts.append('</em>')
                        in_em = False
                    if in_strong:
                        line_parts.append('</strong>')
                        in_strong = False
                    line_text = ''.join(line_parts).strip()
                    if not line_text:
                        continue
                    # A word broken by a hyphen at the line end is joined as printed (EB-382 D5)
                    joined = _join_broken_line(parts[-1], line_text) if parts else None
                    if joined is not None:
                        parts[-1] = joined
                    else:
                        parts.append(line_text)

                # Step 3: normalize and finalize
                text = ' '.join(parts)
                text = re.sub(r'[\u00a0\u2000-\u200b\u2028\u2029\u202f\u205f\u3000\t]+', ' ', text)
                text = re.sub(r' +', ' ', text).strip()
                if not text:
                    continue
                if text.strip().isdigit():
                    continue   # bare page number from running header/footer

                is_centered = abs((x0 + x1) / 2 - page_w / 2) < 40
                is_all_caps = (text == text.upper()
                               and len(text) > 3
                               and any(c.isalpha() for c in text))

                all_paras.append({
                    'text':        text,
                    'font_size':   dominant_size,
                    'is_bold':     is_bold,
                    'is_italic':   is_italic,
                    'is_centered': is_centered,
                    'is_all_caps': is_all_caps,
                    'page_number': pg,
                    'line_count':  len(block["lines"]),
                    'char_count':  len(text),
                    '_is_footnote': _is_footnote_block,
                    '_is_running_header_candidate': _is_header_candidate,
                    '_height': 1 - y0 / page_h,
                })
                tops = [ln["bbox"][1] for ln in block["lines"] if any(span["text"].strip() for span in ln["spans"])]
                if (sum(row < min(tops) - 1 for row in rows) >= _HEADER_EDGE
                        and sum(row > max(tops) + 1 for row in rows) >= _HEADER_EDGE):
                    all_paras[-1]['_amid_page'] = True

            if (pg_idx + 1) % 100 == 0:
                log(f"  PyMuPDF HTML extraction: page {pg_idx + 1}/{total_pages}...")
    finally:
        doc.close()

    # Compute body_size: font_size with highest total character count across
    # non-marker, non-footnote-zone paragraphs.
    # Weighted by char_count (not paragraph count) so that many small footnote
    # citation blocks (8pt, 1-2 lines each) cannot outvote fewer but longer body
    # paragraphs (e.g., Hermeneia commentaries where footnotes produce 2-3x more
    # blocks than body text despite carrying far fewer total characters).
    # Footnote-zone blocks (tagged _is_footnote) are excluded so that dense
    # Hermeneia-style footnotes do not skew the mode (e.g., Ezekiel II).
    size_char_counts: Counter = Counter()
    for p in all_paras:
        if (not p.get('is_page_marker') and p['font_size'] > 0
                and not p.get('_is_footnote')):
            size_char_counts[p['font_size']] += p.get('char_count', len(p.get('text', '')))
    body_size = size_char_counts.most_common(1)[0][0] if size_char_counts else 12.0

    for p in all_paras:
        p.pop('_is_footnote', None)
        # Keep _is_running_header_candidate — consumed by format_paragraphs_as_html()

    pages_extracted = len(page_indices) if page_range else total_pages
    log(f"  PyMuPDF HTML extraction: {pages_extracted} pages, {len(all_paras)} paragraphs")
    log(f"  Body font detected: {body_size}pt")

    return all_paras, body_size


def _extract_page_with_timeout(page_layout, timeout_seconds=30):
    """Run pdfminer page layout iteration with a time budget.

    Returns the page_layout elements if completed within budget, or None if timed out.
    Uses a thread to run the layout iteration and joins with timeout.
    """
    result = {'elements': None, 'error': None}

    def _iterate():
        try:
            # Force pdfminer to fully resolve the page layout by iterating elements.
            # extract_pages() is lazy — the actual PDF parsing happens when you
            # iterate the page_layout's children, not when the generator yields.
            elements = []
            for element in page_layout:
                elements.append(element)
            result['elements'] = elements
        except Exception as e:
            result['error'] = e

    thread = threading.Thread(target=_iterate, daemon=True)
    thread.start()
    thread.join(timeout=timeout_seconds)

    if thread.is_alive():
        # Thread is still running — page timed out
        # Daemon thread will be cleaned up when process exits
        return None

    if result['error']:
        raise result['error']

    return result['elements']


def _extract_chunked(pdf_path, log, force_columns=False, chunk_size=200, total_pages=None,
                     use_pymupdf_tables=False):
    """Extract a large PDF in page-range chunks, merging results.

    Used automatically when a PDF exceeds the chunking threshold (default 500 pages).
    Each chunk gets an independent extraction call with its own timeout budget.

    Args:
        chunk_size: Number of pages per chunk (default 200)
        total_pages: Total page count (pre-computed to avoid re-opening PDF)

    Returns:
        (para_dicts, body_size) — same as extract_with_pdfminer_html()
    """
    import time as _chunk_time
    if total_pages is None:
        import pymupdf as _chunk_pymupdf
        _doc = _chunk_pymupdf.open(pdf_path)
        total_pages = len(_doc)
        _doc.close()

    num_chunks = (total_pages + chunk_size - 1) // chunk_size
    log(f"  Large PDF detected ({total_pages} pages) — chunking into "
        f"{num_chunks} segments of {chunk_size} pages")

    all_para_dicts = []
    body_sizes = []
    chunks_succeeded = 0
    chunks_failed = 0

    for chunk_idx in range(num_chunks):
        start_page = chunk_idx * chunk_size
        end_page = min(start_page + chunk_size, total_pages)

        log(f"\n  === Chunk {chunk_idx + 1}/{num_chunks}: pages {start_page + 1}-{end_page} ===")
        chunk_start = _chunk_time.time()

        try:
            chunk_paras, chunk_body_size = extract_with_pdfminer_html(
                pdf_path, log, force_columns=force_columns,
                page_range=(start_page, end_page),
                use_pymupdf_tables=use_pymupdf_tables,
            )

            chunk_elapsed = _chunk_time.time() - chunk_start
            real_paras = [p for p in chunk_paras if not p.get('is_page_marker')]
            log(f"  Chunk {chunk_idx + 1} complete: {len(real_paras)} paragraphs, "
                f"{chunk_elapsed:.1f}s")

            all_para_dicts.extend(chunk_paras)
            body_sizes.append(chunk_body_size)
            chunks_succeeded += 1

        except Exception as e:
            chunks_failed += 1
            log(f"  [WARN] Chunk {chunk_idx + 1} failed: {e}")
            # Insert page markers for the failed chunk so page numbering stays intact
            for pg in range(start_page + 1, end_page + 1):
                all_para_dicts.append({
                    'text': '', 'font_size': 0, 'is_bold': False, 'is_italic': False,
                    'is_centered': False, 'is_all_caps': False, 'page_number': pg,
                    'line_count': 0, 'char_count': 0, 'is_page_marker': True,
                })

    # Use the most common body_size across chunks
    if body_sizes:
        from collections import Counter as _ChunkCounter
        body_size = _ChunkCounter(body_sizes).most_common(1)[0][0]
    else:
        body_size = 12.0

    log(f"\n  Chunked extraction complete: {chunks_succeeded}/{num_chunks} chunks succeeded"
        f" ({chunks_failed} failed), "
        f"{len([p for p in all_para_dicts if not p.get('is_page_marker')])} total paragraphs")

    return all_para_dicts, body_size


# EB-382 D2: pdfminer adds a space wherever two glyphs of a line are more than word_margin (0.05) of the
# glyph's size apart. Gaps below are in that unit.
_LETTER_GAP_MAX = 0.1   # in body type, an added space at a smaller gap is letter spacing ...
_WORD_GAP_MIN = 0.15    # ... unless the line has no word space of its own (a space glyph, or a gap this wide)
_WORD_RUN_MIN = 3.0     # ... and the small gaps cut it into runs this long on average: then they are its word spaces
_LONE_LETTERS_LEFT = 3  # ... and the drop would leave this many single letters in a row: the spacing straddles the line
_LONE_LETTER_RUN = re.compile(r'(?<!\S)[^\W\d_](?:\s+[^\W\d_]){%d,}(?!\S)' % (_LONE_LETTERS_LEFT - 1))
_IN_WORD_MARKS = "'\u2019\u2010\u2011-"     # inside a word, as letters are: apostrophes, hyphens
_CLOSING_MARKS = ",.;:!?)]}\u201d\u2019\u2026"  # set close after a word
_OPENING_MARKS = "\"([{\u201c\u2018"           # set close before a word


def _is_word_glyph(ch):
    """A letter or digit, an Adobe small capital or old-style figure (normalised later), or an in-word mark."""
    return bool(ch) and (ch.isalnum() or ch in _IN_WORD_MARKS
                         or '\uf730' <= ch <= '\uf739' or '\uf761' <= ch <= '\uf77a')


def _page_size_counts(elements):
    """The glyph sizes on a page, rounded to 0.5 pt as the line builder rounds them, with their counts."""
    from collections import Counter
    from pdfminer.layout import LTChar, LTTextBox, LTTextLine
    sizes = Counter()
    for element in elements:
        if not isinstance(element, LTTextBox):
            continue
        for line in element:
            if not isinstance(line, LTTextLine):
                continue
            for ch in line:
                if isinstance(ch, LTChar) and ch.get_text().strip():
                    sizes[round(ch.size * 2) / 2] += 1
    return sizes


def _page_body_size(elements):
    """The commonest glyph size on a page, rounded to 0.5 pt as the line builder rounds it, or None."""
    sizes = _page_size_counts(elements)
    return sizes.most_common(1)[0][0] if sizes else None


_NOTE_SAMPLE_PAGES = 30
# A note's number is followed by its text, which begins with a letter, a quote or a bracket: table rows and the line
# numbers of a listing ("3 1969 2606", "21 } ;") are not notes.
_NOTE_START_RE = re.compile(r'^(\d{1,4})(?:\.\s*|\s+)(?=[^\W\d_]|["\u201c\u2018\'(\[\u00ab])')
_NOTE_ENDED_RE = re.compile(r'[.!?][\W\d]*$')     # the end of a sentence, with what closes it and a raised number


def _book_text_metrics(pdf_path, laparams, sample=_NOTE_SAMPLE_PAGES):
    """EB-428: (body size, right edge of the text) of the whole book, from up to ``sample`` pages spread evenly.

    Notes are told from body text by their type (smaller than the body) and a note "ends short" against the width
    of the text. A chunk of a long book, or a run of notes pages, has neither of its own, so the book is sampled
    once. The body size is the commonest glyph size; the right edge is the 95th percentile of the right ends of the
    lines wider than half their page. Returns (None, None) when the pages cannot be read.
    """
    from collections import Counter
    from pdfminer.high_level import extract_pages
    from pdfminer.pdfpage import PDFPage
    from pdfminer.layout import LTTextBox, LTTextLine
    try:
        with open(pdf_path, 'rb') as fh:
            n_pages = sum(1 for _ in PDFPage.get_pages(fh))
        if n_pages <= 0:
            return None, None
        if n_pages <= sample:
            wanted = set(range(n_pages))
        else:
            wanted = {(i * n_pages) // sample for i in range(sample)}
        sizes = Counter()
        rights = []
        for page_layout in extract_pages(pdf_path, laparams=laparams, page_numbers=wanted):
            elements = list(page_layout)
            sizes.update(_page_size_counts(elements))
            for element in elements:
                if isinstance(element, LTTextBox):
                    for line in element:
                        if isinstance(line, LTTextLine) and line.width > page_layout.width / 2:
                            rights.append(line.x1)
        rights.sort()
        right = rights[int(len(rights) * 0.95)] if rights else None
        return (sizes.most_common(1)[0][0] if sizes else None), right
    except Exception:  # noqa: BLE001 - without them only the footnote zone counts as a note context
        return None, None


def _fitted_layer_type(pdf_path, laparams, sample=_NOTE_SAMPLE_PAGES):
    """EB-434: (line distance, size) of the running text when the book's text is a scan's hidden OCR layer fitted to
    the letter boxes (``fitted_ocr_layer``), else None: all hidden, and set in one font over the sampled pages. Both
    numbers are the book's, from up to ``sample`` pages spread evenly: a chunk of notes pages has neither."""
    from collections import Counter
    import fitted_ocr_layer
    import hidden_text
    import pymupdf
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LTChar, LTTextBox, LTTextLine
    with pymupdf.open(pdf_path) as doc:
        share = hidden_text.hidden_share(doc)['s0']
        n_pages = doc.page_count
    if share is None or share < fitted_ocr_layer.HIDDEN_SHARE:
        return None
    fonts = set()
    pages = []
    for page_layout in extract_pages(pdf_path, laparams=laparams,
                                     page_numbers=set(hidden_text.pick_pages(n_pages, sample))):
        lines = []
        for element in page_layout:
            if not isinstance(element, LTTextBox):
                continue
            for line in element:
                chars = [ch for ch in line if isinstance(ch, LTChar)] if isinstance(line, LTTextLine) else []
                if not chars or not line.get_text().strip():
                    continue
                fonts.update(ch.fontname for ch in chars)
                size = Counter(round(ch.size * 2) / 2 for ch in chars).most_common(1)[0][0]
                lines.append({'x0': line.x0, 'x1': line.x1, 'y0': line.y0, 'size': size,
                              'text': line.get_text().strip()})
        lines.sort(key=lambda l: (-l['y0'], l['x0']))
        pages.append(lines)
    return fitted_ocr_layer.book_type(pages) if len(fonts) == 1 else None


def _note_number_at_start(text):
    """The note number a line begins with ("12. Text", "12 Text", "<em>12.</em> Text"), or None."""
    m = _NOTE_START_RE.match(re.sub(r'<[^>]+>', '', text).lstrip())
    return int(m.group(1)) if m else None


def _notes_called_for(page_lines, note_lines):
    """EB-513: the lines (their places) that begin the footnotes the page's raised numbers call for.

    Wherever the line stands and however the line before it ends: many books set the first line of a note in, and there
    the notes' left edge (EB-428) tells nothing. ``note_lines``: the places of the lines in the type or the zone of notes.
    Raised numbers outside ``note_lines``, or in larger type than the notes (a quotation may be set small too), and the
    numbers that note lines begin with are matched all together, in order. So a line inside a note that happens to begin
    with a figure ("3 Kings") is left out. So is a line at the notes' left edge under one that stops in the middle of a
    sentence, and a piece of a printed row a word space behind the piece before it (notes set side by side in a row stand
    further apart): these go on with what stands before them.
    """
    from ocr_page_layout import _sure_pairs
    from printed_lines import ROW_GAP, SAME_ROW
    left = min((page_lines[place]['x0'] for place in note_lines), default=0)
    starts = []
    for place in sorted(note_lines):
        line, number = page_lines[place], _note_number_at_start(page_lines[place]['text'])
        if not number:
            continue
        if place - 1 in note_lines:
            above, size = page_lines[place - 1], line['size']
            if abs(above['y0'] - line['y0']) < SAME_ROW * size and 0 <= line['x0'] - above['x1'] <= ROW_GAP * size:
                continue
            if (line['x0'] <= left + 0.6 * size
                    and not _NOTE_ENDED_RE.search(re.sub(r'<[^>]+>', '', above['text']))):
                continue
        starts.append((place, number))
    note_size = min((page_lines[place]['size'] for place, _ in starts), default=0)
    marks = [(place, int(mark)) for place, line in enumerate(page_lines)
             if place not in note_lines or line['size'] > note_size + 0.75
             for mark in re.findall(r'<sup>(\d{1,4})\s*</sup>', line['text'])]
    # A number that is raised twice leaves open which of the two is the mark, not which line is the note: so once with the
    # last of each number only. And with all of them, since a page may have several notes 1.
    last = sorted({number: place for place, number in marks}.items(), key=lambda mark: mark[1])
    return {starts[k][0] for found in (marks, [(place, number) for number, place in last])
            for k in _sure_pairs(found, starts).values()}


def _drop_letter_spacing_spaces(char_data, body_size):
    """EB-382 D2: drop the spaces pdfminer added between the letters of a body-type line set with letter spacing.

    char_data is the line builder's list of (text, size, font, x0, y0, x1, y1); a space pdfminer added has no
    coordinates. A line whose letters are spaced out (tracking, or spacing that justifies the line) has gaps just
    over pdfminer's margin, so its words come out split ("W i th"). In body type, an added space between two glyphs
    less than _LETTER_GAP_MAX apart is letter spacing and is dropped. The exception is a line with no word space of
    its own whose small gaps cut it into word-length runs: there the small gaps are the word spaces, as in a book
    that separates words by a narrow gap and no space glyph. Headings and other sizes are left as they are.

    A line is changed whole or not at all. Where the drop would leave single letters standing in a row, the letter
    spacing straddles _LETTER_GAP_MAX (the uneven glyph boxes of an OCR layer: "I NT R O D UCTION"); half a word
    joined is worse than every letter apart, which the heading passes collapse (Phase 3e), so the line is kept.
    """
    if body_size is None:
        return char_data
    placed = [k for k, e in enumerate(char_data) if e[3] is not None]
    small = []                # added spaces at a letter-sized gap between two body-type glyphs
    has_word_space = any(e[0] == ' ' and e[3] is not None for e in char_data)
    for a, b in zip(placed, placed[1:]):
        prev, nxt = char_data[a], char_data[b]
        if prev[0] == ' ' or nxt[0] == ' ':
            continue
        unit = max(nxt[5] - nxt[3], nxt[6] - nxt[4])
        if unit <= 0:
            continue
        gap = (nxt[3] - prev[5]) / unit
        if gap >= _WORD_GAP_MIN:
            has_word_space = True
        added = [k for k in range(a + 1, b) if char_data[k][0] == ' ']
        # Letter spacing is inside a word, with the marks set close to it: never after a bullet or a dash.
        before = prev[0][-1:]
        in_word = ((_is_word_glyph(before) or (before and before in _OPENING_MARKS))
                   and (_is_word_glyph(nxt[0][:1]) or nxt[0][:1] in _CLOSING_MARKS))
        if added and gap < _LETTER_GAP_MAX and nxt[1] == body_size and in_word:
            small.extend(added)
    if not small:
        return char_data
    if not has_word_space:
        letters = sum(1 for k in placed if char_data[k][0].strip())
        if letters / (len(small) + 1) >= _WORD_RUN_MIN:
            return char_data
    drop = set(small)
    kept = [e for k, e in enumerate(char_data) if k not in drop]
    if _LONE_LETTER_RUN.search(''.join(e[0] for e in kept)):
        return char_data
    return kept


def _pdf_page_visible_boxes(pdf_path, page_numbers=None):
    """EB-382 D3: the part of each page a reader sees, in pdfminer's layout coordinates.

    A viewer shows the crop box clipped to the media box. Printers put slugs, download stamps and the
    back of a wraparound cover outside it, and pdfminer, which measures a page by its media box, reads
    them. Both boxes are normalised (a file may give either one upside down), intersected, and mapped by
    the transform ``PDFPageInterpreter.process_page`` applies to the page's content, so the box lines up
    with the page's text even where the media box is inverted or the page is rotated.

    Returns one entry per page, in the order ``extract_pages`` yields them for the same
    ``page_numbers``: a box ``(x0, y0, x1, y1)``, or None where no box can be trusted (nothing is
    filtered on that page).
    """
    from pdfminer.pdfpage import PDFPage
    from pdfminer.utils import apply_matrix_rect

    def _norm(rect):
        x0, y0, x1, y1 = (float(v) for v in rect)
        return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)

    boxes = []
    with open(pdf_path, 'rb') as fh:
        for page in PDFPage.get_pages(fh, pagenos=page_numbers):
            try:
                x0, y0, x1, y1 = page.mediabox
                # Same transform as pdfminer's PDFPageInterpreter.process_page.
                if page.rotate == 90:
                    ctm = (0, -1, 1, 0, -y0, x1)
                elif page.rotate == 180:
                    ctm = (-1, 0, 0, -1, x1, y1)
                elif page.rotate == 270:
                    ctm = (0, 1, -1, 0, y1, -x0)
                else:
                    ctm = (1, 0, 0, 1, -x0, -y0)
                media = _norm(page.mediabox)
                crop = _norm(page.cropbox) if page.cropbox else media
                visible = (max(media[0], crop[0]), max(media[1], crop[1]),
                           min(media[2], crop[2]), min(media[3], crop[3]))
                if visible[2] - visible[0] < 1 or visible[3] - visible[1] < 1:
                    boxes.append(None)
                    continue
                boxes.append(apply_matrix_rect(ctm, visible))
            except Exception:  # noqa: BLE001 - a malformed box filters nothing
                boxes.append(None)
    return boxes


# EB-387: a page set in two columns, in a book read single-column, is read column by column.
_COLUMN_MIN_LINES = 5       # lines each column has, below the head
_COLUMN_MIN_SHARE = 0.5     # of the page's letters that the two columns hold
_COLUMN_MIN_BALANCE = 0.5   # the narrower column's width against the wider one's
_COLUMN_OVERHANG = 0.1      # a line that reaches across the gutter by this share of its width stays on its side
_COLUMN_INNER_GAP = 3.0     # pt: a stretch this wide inside a column that none of its lines covers splits it
_COLUMN_RULE_TOL = 2.0      # pt
_COLUMN_TOP_SPREAD = 4.0    # line heights between the tops of the two columns, below the head
_ENTRY_INDENT = 0.6         # em: a line set in by more than this from its column's edge begins no entry (EB-463)
# Marks a lone number inside a column in the formatter's HTML until FIX 8 has taken the page numbers out; then removed.
_COLUMN_NUMBER_KEPT = '<!--EB-387 number inside a column-->'
# Marks an entry of a list that begins with a number ("1926 Law on ...") until the notes are linked: the linker takes a
# paragraph that begins so for the note of that number. Then removed.
_ENTRY_NUMBER_KEPT = '<!--EB-463 entry that begins with a number-->'
# Stands behind a note number that came with the end of its sentence from a later page (rejoin_html_fragments), so many
# pages on, until the notes are linked: its note is on that page.  Then removed.
_FROM_LATER_PAGE = '<!--EB-482 pages on: %d-->'
_FROM_LATER_PAGE_PAT = r'(?:<!--EB-482 pages on: (\d+)-->)?'
_SIGNS_FOR_THE_LINKER = re.compile(r'<!--EB-(?:463|482) [^<>]*-->')


def _tell_later_pages(text, pages_on):
    """The text of a paragraph with _FROM_LATER_PAGE behind each of its last note numbers; `pages_on` has a number of
    pages for each."""
    marks = list(re.finditer(r'<sup>\d{1,4}</sup>', text))
    for mark, pages in zip(reversed(marks), reversed(pages_on)):
        if pages:
            text = text[:mark.end()] + _FROM_LATER_PAGE % pages + text[mark.end():]
    return text


def _pages_in_two_columns(pdf_path, page_numbers=None):
    """EB-387: the pages (0-based) that the per-page test of detect_column_layout calls two-column.

    ``page_numbers`` limits the search (a chunk of a long book); None searches every page. A page PyMuPDF cannot read
    is not one, and a file it cannot open has none: those pages keep the order by height.
    """
    found = set()
    try:
        import pymupdf
        doc = pymupdf.open(pdf_path)
    except Exception:  # noqa: BLE001 - without the test no page is read column by column
        return found
    with doc:
        count = len(doc)
        for index in (range(count) if page_numbers is None else sorted(page_numbers)):
            if not 0 <= index < count:
                continue
            try:
                if _page_column_bounds(doc[index]):
                    found.add(index)
            except Exception:  # noqa: BLE001 - this page keeps the order by height
                continue
    return found


def _column_gutter(lines, lo, hi):
    """EB-387: the x of the gutter between ``lo`` and ``hi``: the middle of the widest stretch that the fewest lines
    cross, the one nearest the middle of [lo, hi] on a tie. None when lo >= hi."""
    import bisect
    starts = sorted(ln['x0'] for ln in lines)
    ends = sorted(ln['x1'] for ln in lines)
    points = sorted({lo, hi, *(x for ln in lines for x in (ln['x0'], ln['x1']) if lo < x < hi)})
    centre = (lo + hi) / 2
    runs = []  # [lines crossing, start, end]
    for a, b in zip(points, points[1:]):
        middle = (a + b) / 2
        crossing = bisect.bisect_left(starts, middle) - bisect.bisect_right(ends, middle)
        if runs and runs[-1][0] == crossing:
            runs[-1][2] = b
        else:
            runs.append([crossing, a, b])
    if not runs:
        return None
    crossing, a, b = min(runs, key=lambda r: (r[0], -(r[2] - r[1]), abs((r[1] + r[2]) / 2 - centre), r[1]))
    return (a + b) / 2


def _column_letters(lines):
    return sum(len(re.sub(r'<[^>]+>|\s', '', ln['text'])) for ln in lines)


def _column_type_size(lines):
    from collections import Counter
    sizes = Counter()
    for ln in lines:
        sizes[ln['size']] += len(ln['text'])
    return sizes.most_common(1)[0][0]


def _column_split_inside(lines):
    """Whether a stretch of _COLUMN_INNER_GAP or more inside the width of the lines in the column's own type is covered
    by none of them: a table's column beside another, not one column of text. A line in another type is left out: a
    footer or a folio in the margin, or a scan's specks at the edge of the page, lies outside the column (Matthes,
    Kolb, Sileika: every other page of the index had kept the order by height)."""
    size = _column_type_size(lines)
    spans = sorted((ln['x0'], ln['x1']) for ln in lines if abs(ln['size'] - size) <= 0.5)
    reach = spans[0][1]
    for x0, x1 in spans[1:]:
        if x0 - reach >= _COLUMN_INNER_GAP:
            return True
        reach = max(reach, x1)
    return False


def _mark_list_entries(column):
    """EB-463: in a column that is a list (an index, a bibliography), mark the lines an entry begins with.

    ``column`` is the lines of one column in its own type, top to bottom. A list sets the lines an entry turns over to
    in from the column's edge, so a line at the edge begins an entry, also after a line that is full. The column is a
    list when at least half of the lines at its edge follow a line that ended early: the next line's first word would
    still have fitted on it. In running text next to none do, and a column that only goes on one entry (Mexico p.198)
    looks like running text: on the 752 columns of the 50-book kit the share is under 0.2 or, for a list, mostly over
    0.5. A fixed distance from the right edge does not tell: names and numbers break where a comma lets them. The lines
    of a caption beside a picture end early too (Codex p.188). They go on with a sentence: a small letter, after a line
    that ends in a letter, a comma or a hyphen. A column where most lines at the edge do so is no list; in the kit's
    lists it is half of them at most, and under a third in all but one.

    In any column, the line under a lone number at the very top begins anew: the number ends an entry of the column
    before (EB-387).
    """
    if len(column) > 1 and re.fullmatch(r'\d{1,4}', re.sub(r'<[^>]+>', '', column[0]['text']).strip()):
        column[1]['_starts_entry'] = True
    left = min(ln['x0'] for ln in column)
    right = max(ln['x1'] for ln in column)

    def _ended_early(line, following):
        text = re.sub(r'<[^>]+>', '', following['text']).strip()
        letter = (following['x1'] - following['x0']) / max(len(text), 1)
        return right - line['x1'] > (len(text.split(' ')[0]) + 1) * letter

    def _goes_on(line, following):
        before, after = (re.sub(r'<[^>]+>', '', ln['text']).strip() for ln in (line, following))
        return after[:1].islower() and (before[-1:].isalpha() or before[-1:] in (',', '-'))

    at_edge = [ln['x0'] - left <= _ENTRY_INDENT * ln['size'] for ln in column]
    pairs = [(a, b) for a, b, edge in zip(column, column[1:], at_edge[1:]) if edge]
    if not pairs or 2 * sum(_ended_early(*pair) for pair in pairs) < len(pairs):
        return
    if 2 * sum(_goes_on(*pair) for pair in pairs) > len(pairs):
        return
    for ln, edge in zip(column, at_edge):
        if edge:
            ln['_starts_entry'] = True


def _column_reading_order(lines, graphics=()):
    """EB-387: the lines of a page set in two columns, in reading order; None when the page is not set so.

    ``lines`` are the line dicts of one page (``x0``, ``x1``, ``y0``, ``y1`` in pdfminer's coordinates, y up; ``size``;
    ``text``), ``graphics`` the boxes of its lines and rectangles (x0, y0, x1, y1). The gutter is the stretch in the
    middle 40% of the text's width that the fewest lines cross. A line left of it is in the left column, right of it
    in the right column (reaching across it by a tenth of its own width or less, it stays on its side), and a line
    across it is set across the page: a title, an intro, a note, a page number. The head is every line wholly above
    the top of the column that starts lower: a running head and its folio, a title, an intro; and every line of a
    column in other type than the column's own, wholly above both columns' lines in their own type: a head printed
    in two pieces, one above each column (Pegis's index). The foot of the page is every line of a column in other
    type than the column's own, wholly below both columns' lines in their own type: a footer or a folio in the margin
    (Nowlin's index: it had set the foot of the columns at the edge of the page, so a rule beside the folio crossed
    the gutter "between" them). The page is in two columns when
    - each column has _COLUMN_MIN_LINES lines below the head;
    - below the head, the two columns start within _COLUMN_TOP_SPREAD line heights of each other (Monumental
      Christianity p.290: a text runs down the right of a figure and goes on at the foot of the left, under it; a
      folio in the corner had put the head above both);
    - every line across the gutter is in the head or below both columns, none beside a column (ImageNet: prose
      across the page below a narrow text and the figure beside it);
    - both columns are set in one type, by the size most of their letters have (a caption beside a narrow text is
      smaller);
    - the columns hold _COLUMN_MIN_SHARE of the page's letters (a two-column table or list inside prose does not);
    - the narrower column is _COLUMN_MIN_BALANCE as wide as the other (a contents page's page numbers are no column);
    - no stretch inside a column is covered by none of its lines in its type (a table of three columns or more split
      in two; a footer in the margin, in other type, does not count);
    - no rule or box edge crosses the gutter between the top and the foot of the columns (a ruled table's rows).
    The order is the head, the left column, the right column, then the lines across the gutter below them and the
    foot of the page, each top to bottom and, at one height, left to right (EB-429). The first line of the right
    column is marked ``_starts_column``: it starts a paragraph, as a block of the column extractor does. The lines of
    the head are marked ``_column_head``, the lines of each column ``_column_side`` ('left' or 'right'), and those in
    the column's own type ``_column_text``. A line inside a column is not ``centered``: the middle of the page is the
    gutter, and any short line beside it had passed for a centred one (EB-463). In a column that is a list, the lines
    that begin an entry are marked ``_starts_entry`` (``_mark_list_entries``).
    """
    if len(lines) < 2 * _COLUMN_MIN_LINES:
        return None
    left_edge = min(ln['x0'] for ln in lines)
    width = max(ln['x1'] for ln in lines) - left_edge
    if width <= 0:
        return None
    gutter = _column_gutter(lines, left_edge + 0.3 * width, left_edge + 0.7 * width)
    if gutter is None:
        return None
    left, right, across = [], [], []
    for ln in lines:
        into_left, into_right = gutter - ln['x0'], ln['x1'] - gutter
        reach = _COLUMN_OVERHANG * max(ln['x1'] - ln['x0'], 1e-6)
        if into_right <= 0 or (into_left > 0 and into_right <= reach):
            left.append(ln)
        elif into_left <= 0 or into_left <= reach:
            right.append(ln)
        else:
            across.append(ln)
    if len(left) < _COLUMN_MIN_LINES or len(right) < _COLUMN_MIN_LINES:
        return None
    top = min(max(ln['y1'] for ln in left), max(ln['y1'] for ln in right))
    head = [ln for ln in lines if ln['y0'] >= top]
    in_head = {id(ln) for ln in head}
    left = [ln for ln in left if id(ln) not in in_head]
    right = [ln for ln in right if id(ln) not in in_head]
    if len(left) < _COLUMN_MIN_LINES or len(right) < _COLUMN_MIN_LINES:
        return None
    # The foot of the page: a line in other type than its column's, wholly below the lowest line of both columns in
    # their own type (a footer or a folio in the margin), is no part of the columns. Nor is its head: such a line
    # wholly above the highest line of both columns in their own type (a head printed in two pieces, one above each
    # column: Pegis's index had read the right piece after the left column).
    sides = [(side, _column_type_size(side)) for side in (left, right)]
    own = [ln for side, size in sides for ln in side if abs(ln['size'] - size) <= 0.5]
    bottom = min(ln['y0'] for ln in own)
    ceiling = max(ln['y1'] for ln in own)
    below = {id(ln) for side, size in sides for ln in side if ln['y1'] <= bottom and abs(ln['size'] - size) > 0.5}
    above = {id(ln) for side, size in sides for ln in side if ln['y0'] >= ceiling and abs(ln['size'] - size) > 0.5}
    furniture = [ln for ln in left + right if id(ln) in below]
    head += [ln for ln in left + right if id(ln) in above]
    in_head |= above
    left = [ln for ln in left if id(ln) not in below and id(ln) not in above]
    right = [ln for ln in right if id(ln) not in below and id(ln) not in above]
    if len(left) < _COLUMN_MIN_LINES or len(right) < _COLUMN_MIN_LINES:
        return None
    heights = sorted(ln['y1'] - ln['y0'] for ln in left + right)
    line_height = heights[len(heights) // 2]
    if (abs(max(ln['y1'] for ln in left) - max(ln['y1'] for ln in right))
            > _COLUMN_TOP_SPREAD * line_height):
        return None
    floor = min(ln['y0'] for ln in left + right)
    foot = [ln for ln in across if id(ln) not in in_head]
    if any(ln['y1'] > floor for ln in foot):
        return None
    if abs(_column_type_size(left) - _column_type_size(right)) > 0.5:
        return None
    if _column_letters(left) + _column_letters(right) < _COLUMN_MIN_SHARE * _column_letters(lines):
        return None
    widths = [max(ln['x1'] for ln in side) - min(ln['x0'] for ln in side) for side in (left, right)]
    if min(widths) < _COLUMN_MIN_BALANCE * max(widths):
        return None
    if _column_split_inside(left) or _column_split_inside(right):
        return None
    for gx0, gy0, gx1, gy1 in graphics:
        if (gx0 < gutter - _COLUMN_RULE_TOL and gx1 > gutter + _COLUMN_RULE_TOL
                and any(floor + _COLUMN_RULE_TOL < y < top - _COLUMN_RULE_TOL for y in (gy0, gy1))):
            return None

    def _from_the_top(group):
        return sorted(group, key=lambda ln: (-ln['y0'], ln['x0']))

    right = _from_the_top(right)
    right[0]['_starts_column'] = True
    for ln in head:
        ln['_column_head'] = True
    for name, side in (('left', left), ('right', right)):
        size = _column_type_size(side)
        for ln in side:
            ln['_column_side'] = name
            ln['centered'] = False
            if abs(ln['size'] - size) <= 0.5:
                ln['_column_text'] = True
        _mark_list_entries([ln for ln in side if ln.get('_column_text')])
    return _from_the_top(head) + _from_the_top(left) + right + _from_the_top(foot + furniture)


def _page_ranges(pages):
    """'61-100, 103' for [61, ..., 100, 103]."""
    runs = []
    for page in sorted(pages):
        if runs and page == runs[-1][1] + 1:
            runs[-1][1] = page
        else:
            runs.append([page, page])
    return ', '.join(f"{a}-{b}" if a != b else f"{a}" for a, b in runs)


def extract_with_pdfminer_html(pdf_path, log, force_columns=False, page_range=None,
                               use_pymupdf_tables=False):
    """
    Extract PDF content using pdfminer with font metadata preserved.
    Returns list of paragraph dicts with font properties.

    When use_pymupdf_tables=True (SCRUM-300 pilot, opt-in) the function bypasses
    the column-detection gate and routes directly to _extract_html_with_pymupdf_columns
    with use_tables=True so that detected tables are emitted as <table> markup.
    """
    # ── SCRUM-300: explicit PyMuPDF-tables opt-in path ────────────────────────
    if use_pymupdf_tables:
        log("  [EXTRACTION_PATH] pymupdf_tables (SCRUM-300 pilot opt-in)")
        try:
            para_dicts, body_size = _extract_html_with_pymupdf_columns(
                pdf_path, log, page_range=page_range, use_tables=True
            )
            if any(not p.get('is_page_marker') for p in para_dicts):
                return para_dicts, body_size
            log("  [WARN] PyMuPDF tables extraction returned empty — falling back to pdfminer")
        except Exception as e:
            log(f"  [WARN] PyMuPDF tables extraction failed: {e} — falling back to pdfminer")
        # fall through to standard pdfminer path

    # ── PyMuPDF column detection gate ─────────────────────────────────────────
    # detect_column_layout() handles its own ImportError and returns is_multicolumn=False
    # if pymupdf is not installed — no outer ImportError guard needed here.
    _read_single_column = False  # EB-387: only then are a page's two columns read one after the other
    try:
        col_info = detect_column_layout(pdf_path, log)
        if col_info['is_multicolumn'] or force_columns:
            if col_info['is_multicolumn']:
                reason = f"Multi-column layout detected (confidence {col_info['confidence']:.0%})"
            else:
                reason = "Column extraction forced (--force-columns)"
            log(f"  {reason} — using PyMuPDF HTML extraction")
            try:
                # EB-382 D4: a column book's ruled tables come out as tables, not as run-together paragraphs.
                para_dicts, body_size = _extract_html_with_pymupdf_columns(pdf_path, log, page_range=page_range,
                                                                           use_tables=True)
                if any(not p.get('is_page_marker') for p in para_dicts):
                    log("  [EXTRACTION_PATH] pymupdf_columns")
                    return para_dicts, body_size
                log("  [WARN] PyMuPDF HTML extraction returned empty — falling back to pdfminer")
                log("  [EXTRACTION_PATH] html_extraction (pymupdf_fallback: empty_result)")
            except Exception as e:
                log(f"  [WARN] PyMuPDF HTML extraction failed: {e} — falling back to pdfminer")
                log(f"  [EXTRACTION_PATH] html_extraction (pymupdf_fallback: {type(e).__name__})")
        else:
            log(f"  Single-column layout (confidence {col_info['confidence']:.0%}) — using pdfminer")
            log("  [EXTRACTION_PATH] html_extraction")
            _read_single_column = True
    except Exception as e:
        log(f"  [WARN] Column detection error: {e} — using pdfminer")
        log("  [EXTRACTION_PATH] html_extraction (column_detection_error)")
    # ── existing pdfminer extraction (UNCHANGED below) ────────────────────────
    from pdfminer.high_level import extract_pages
    from pdfminer.layout import LAParams, LTTextBox, LTTextLine, LTChar, LTAnno, LTCurve
    from collections import Counter
    from html import escape as _html_escape

    # Extract PDF hyperlinks for <a> tag injection
    pdf_links = extract_pdf_links(pdf_path, log)
    _link_tolerance = 2.0
    _matched_link_keys = set()  # track (page, link_index) for summary

    # Tune LAParams for better word-boundary detection.
    # Default word_margin=0.1 misses real word gaps in many PDFs.
    laparams = LAParams(word_margin=0.05)

    all_paras = []
    fonts_seen = set()
    total_pages = 0
    page_heights = {}  # {page_number: height} for footnote zone detection

    extraction_start = time.time()
    # EB-70 timeout protection — budget is per extraction call
    # When chunked (EB-74), each chunk gets its own 480s budget
    OVERALL_BUDGET_SECONDS = 480  # 8 minutes — generous for a chunk of ≤200 pages
    PER_PAGE_BUDGET_SECONDS = 30
    pages_skipped = 0
    budget_exhausted = False

    # EB-74: page-range filtering for chunked extraction
    _pdfminer_page_numbers = None
    if page_range:
        _pr_start, _pr_end = page_range
        _pdfminer_page_numbers = set(range(_pr_start, min(_pr_end, 99999)))
        log(f"  pdfminer extraction: pages {_pr_start + 1}-{_pr_end}")

    # EB-382 D3: a line wholly outside the visible page (slug, download stamp, back of a wraparound
    # cover) is not part of the book. Per line, so a tight crop box never clips a real line's letters.
    try:
        _visible_boxes = _pdf_page_visible_boxes(pdf_path, _pdfminer_page_numbers)
    except Exception as e:  # noqa: BLE001 - without boxes nothing is filtered
        log(f"  [WARN] Could not read the page boxes ({type(e).__name__}) - off-page text is kept")
        _visible_boxes = []
    import printed_lines
    # EB-434: a scan's OCR layer fitted to the letter boxes has no line sizes of its own worth trusting.
    import fitted_ocr_layer
    try:
        _fitted_type = _fitted_layer_type(pdf_path, laparams)
    except Exception as e:  # noqa: BLE001 - without it the sizes stay as the layer has them
        log(f"  [WARN] Could not look for a fitted OCR layer ({type(e).__name__}) - line sizes kept")
        _fitted_type = None
    _fitted_lines = 0
    _fitted_changed = 0

    _offpage_lines = 0
    _offpage_chars = 0
    _offpage_pages = set()
    _book_metrics = [False, None, None]  # EB-428: [measured, body size, right edge]; sampled once, when needed

    # EB-387: a book read single-column can still have pages set in two columns (an index, endnotes). The pages the
    # per-page test of detect_column_layout calls two-column are read column by column when their lines show it too
    # (_column_reading_order); every other page keeps the order by height.
    _two_column_candidates = (_pages_in_two_columns(pdf_path, _pdfminer_page_numbers)
                              if _read_single_column else set())
    _column_pages = []
    _column_numbers_joined = 0
    _page_lines = {}    # EB-482: {place in all_paras behind the page's marker: its lines, height and note breaks}

    for page_num, page_layout in enumerate(
            extract_pages(pdf_path, laparams=laparams, page_numbers=_pdfminer_page_numbers)):
        total_pages += 1
        # EB-74: real page number (absolute), not chunk-relative
        if page_range:
            pg = page_range[0] + page_num + 1  # 1-indexed absolute page
        else:
            pg = page_num + 1  # 1-indexed

        # ── Overall budget check ──────────────────────────────────────
        elapsed = time.time() - extraction_start
        if elapsed > OVERALL_BUDGET_SECONDS:
            log(f"  [WARN] Overall extraction budget exhausted ({elapsed:.0f}s > {OVERALL_BUDGET_SECONDS}s) "
                f"after {pg - 1} pages — stopping early")
            budget_exhausted = True
            break

        # ── Per-page timeout ──────────────────────────────────────────
        page_start = time.time()
        elements = _extract_page_with_timeout(page_layout, PER_PAGE_BUDGET_SECONDS)
        page_elapsed = time.time() - page_start

        if elements is None:
            pages_skipped += 1
            log(f"  [WARN] Page {pg} timed out after {page_elapsed:.1f}s — skipping")
            # Still insert page marker so page numbering stays correct
            all_paras.append({
                'text': '', 'font_size': 0, 'is_bold': False, 'is_italic': False,
                'is_centered': False, 'is_all_caps': False, 'page_number': pg,
                'line_count': 0, 'char_count': 0, 'is_page_marker': True,
            })
            continue

        page_width = page_layout.width
        page_height = page_layout.height
        page_heights[pg] = page_height
        _visible = _visible_boxes[page_num] if page_num < len(_visible_boxes) else None

        # Insert page marker
        all_paras.append({
            'text': '', 'font_size': 0, 'is_bold': False, 'is_italic': False,
            'is_centered': False, 'is_all_caps': False, 'page_number': pg,
            'line_count': 0, 'char_count': 0, 'is_page_marker': True,
        })

        # Collect all text lines on this page with font metadata
        page_lines = []
        page_body_size = _page_body_size(elements)  # EB-382 D2
        for element in elements:  # iterate pre-resolved elements, NOT page_layout
            if not isinstance(element, LTTextBox):
                continue
            for line in element:
                if not isinstance(line, LTTextLine):
                    continue
                raw_text = line.get_text().strip()
                if not raw_text:
                    continue
                if _visible is not None and (
                        line.x1 <= _visible[0] or line.x0 >= _visible[2]
                        or line.y1 <= _visible[1] or line.y0 >= _visible[3]):
                    _offpage_lines += 1
                    _offpage_chars += len(raw_text)
                    _offpage_pages.add(pg)
                    continue

                # Collect font info from LTChar objects and detect superscripts.
                # Also detect missing word boundaries via character-gap analysis:
                # if the gap between consecutive LTChar x-positions exceeds 30%
                # of the running average character width, inject a space.
                font_counts = Counter()
                size_counts = Counter()
                char_total = 0
                char_data = []  # (char_text, font_size, font_name_or_None)
                prev_x1 = None
                avg_char_width = None
                for char in line:
                    if isinstance(char, LTChar):
                        if hasattr(char, 'fontname'):
                            fonts_seen.add(char.fontname)
                        # Gap-based space injection
                        if prev_x1 is not None and avg_char_width is not None:
                            gap = char.x0 - prev_x1
                            if gap > avg_char_width * 0.3:
                                # Inject space if last char_data entry isn't already a space
                                if char_data and char_data[-1][0] != ' ':
                                    char_data.append((' ', 0, None, None, None, None, None))
                        prev_x1 = char.x1
                        char_width = char.x1 - char.x0
                        if char_width > 0:
                            if avg_char_width is None:
                                avg_char_width = char_width
                            else:
                                avg_char_width = avg_char_width * 0.9 + char_width * 0.1
                        sz = round(char.size * 2) / 2
                        font_counts[char.fontname] += 1
                        size_counts[sz] += 1
                        char_total += 1
                        char_data.append((char.get_text(), sz, char.fontname, char.x0, char.y0, char.x1, char.y1))
                    elif isinstance(char, LTAnno):
                        char_data.append((char.get_text(), 0, None, None, None, None, None))
                _raw_char_data = char_data
                char_data = _drop_letter_spacing_spaces(char_data, page_body_size)

                if char_total == 0:
                    continue

                dominant_font = font_counts.most_common(1)[0][0]
                dominant_size = size_counts.most_common(1)[0][0]
                # EB-435/EB-363: a line set in a monospaced face keeps its inner spacing, read from where its
                # glyphs stand; its indentation is read from the line's left edge (see _flush_line_group).
                # The line's text is built from the code characters, and from the prose characters as well: a
                # scan's hidden OCR layer (EB-430) is found only after the page is read, and its paragraphs go back
                # to the prose text, built exactly as it always was.
                code_x0 = code_cell = None
                _code_chars = None
                if _is_monospace_font(dominant_font):
                    _code = _code_line_chars(_raw_char_data)
                    if _code is not None:
                        _code_chars, code_x0, code_cell = _code

                # Detect dominant style from font name
                dom_bold = 'Bold' in dominant_font or 'bold' in dominant_font
                dom_italic = ('Italic' in dominant_font or 'italic' in dominant_font
                              or 'Oblique' in dominant_font or 'oblique' in dominant_font)

                # Build text with <a>, <sup>, <em>, <strong> tags for inline style changes
                # A digit is superscript when its font size < 80% of line's dominant size
                # Bold/italic tags wrap spans that DIFFER from the line's dominant style
                # <a> tags wrap hyperlinks detected from PDF link annotations (outermost)
                # EB-482: a line in bold or slanted type gets a text with its own type tagged too ('styled'), for a
                # paragraph that it shares with lines in plain type.
                _variants = {}
                for _variant in ((('code',) if _code_chars is not None else ()) + ('prose',)
                                 + (('styled',) if dom_bold or dom_italic else ())):
                    _as_code = _variant == 'code'
                    char_data_v = _code_chars if _as_code else char_data
                    sup_threshold = dominant_size * 0.8
                    page_links = pdf_links.get(pg, [])
                    text_parts = []
                    in_sup = False
                    in_em = False
                    in_strong = False
                    in_link = False
                    current_link_uri = None
                    for ch, sz, fname, cx0, cy0, cx1, cy1 in char_data_v:
                        is_sup = (sz > 0 and sz < sup_threshold and ch.isdigit()
                                  and dominant_size >= 9)  # only on body-sized lines

                        # Detect per-char bold/italic from font name
                        if fname:
                            ch_bold = 'Bold' in fname or 'bold' in fname
                            ch_italic = ('Italic' in fname or 'italic' in fname
                                         or 'Oblique' in fname or 'oblique' in fname)
                        else:
                            # LTAnno (space chars) — inherit dominant style
                            ch_bold = dom_bold
                            ch_italic = dom_italic

                        # Only tag spans that differ from the dominant style
                        want_em = ch_italic and (_variant == 'styled' or not dom_italic)
                        want_strong = ch_bold and (_variant == 'styled' or not dom_bold)

                        # Determine link state for this character
                        want_link = False
                        want_link_uri = None
                        if cx0 is not None and page_links and not _as_code:   # EB-435: code carries no link tags
                            # LTChar with coordinates — check against link rects
                            char_cx = (cx0 + cx1) / 2
                            char_cy = (cy0 + cy1) / 2
                            for li, lnk in enumerate(page_links):
                                lx0, ly0, lx1, ly1 = lnk['rect']
                                if (char_cx >= lx0 - _link_tolerance and
                                        char_cx <= lx1 + _link_tolerance and
                                        char_cy >= ly0 - _link_tolerance and
                                        char_cy <= ly1 + _link_tolerance):
                                    want_link = True
                                    want_link_uri = lnk['uri']
                                    _matched_link_keys.add((pg, li))
                                    break
                        elif cx0 is None and in_link:
                            # LTAnno (space/inferred char) — inherit current link state
                            want_link = True
                            want_link_uri = current_link_uri

                        # If link state is changing, close all inner tags for proper nesting
                        if in_link and (not want_link or current_link_uri != want_link_uri):
                            if in_sup:
                                text_parts.append('</sup>')
                                in_sup = False
                            if in_em:
                                text_parts.append('</em>')
                                in_em = False
                            if in_strong:
                                text_parts.append('</strong>')
                                in_strong = False
                            text_parts.append('</a>')
                            in_link = False
                            current_link_uri = None

                        # Open new link if needed (outermost tag)
                        if want_link and not in_link:
                            text_parts.append(f'<a href="{_html_escape(want_link_uri, quote=True)}">')
                            in_link = True
                            current_link_uri = want_link_uri

                        # Close tags that are no longer needed (reverse order of opening)
                        if in_sup and not is_sup:
                            text_parts.append('</sup>')
                            in_sup = False
                        if in_em and not want_em:
                            text_parts.append('</em>')
                            in_em = False
                        if in_strong and not want_strong:
                            text_parts.append('</strong>')
                            in_strong = False

                        # Open tags that are now needed
                        if want_strong and not in_strong:
                            text_parts.append('<strong>')
                            in_strong = True
                        if want_em and not in_em:
                            text_parts.append('<em>')
                            in_em = True
                        if is_sup and not in_sup:
                            text_parts.append('<sup>')
                            in_sup = True

                        text_parts.append(ch)
                    # Close any remaining open tags (innermost to outermost)
                    if in_sup:
                        text_parts.append('</sup>')
                    if in_em:
                        text_parts.append('</em>')
                    if in_strong:
                        text_parts.append('</strong>')
                    if in_link:
                        text_parts.append('</a>')
                    text = ''.join(text_parts)
                    # Normalize Unicode whitespace to regular spaces
                    if _as_code:
                        text = re.sub(r'[\u00a0\u2000-\u200b\u2028\u2029\u202f\u205f\u3000\t]', ' ', text).strip()
                    else:
                        text = re.sub(r'[\u00a0\u2000-\u200b\u2028\u2029\u202f\u205f\u3000\t]+', ' ', text)
                        text = re.sub(r' +', ' ', text).strip()
                    _variants[_variant] = text
                text = _variants['prose' if code_x0 is None else 'code']
                prose_text = _variants['prose']
                _fonts = [_c[2] for _c in char_data if _c[2] and _c[0].strip()] or ['']
                is_bold = 'Bold' in dominant_font or 'bold' in dominant_font
                is_italic = ('Italic' in dominant_font or 'italic' in dominant_font
                             or 'Oblique' in dominant_font or 'oblique' in dominant_font)
                center = (line.x0 + line.x1) / 2
                is_centered = abs(center - page_width / 2) < 40

                page_lines.append({
                    'text': text,
                    'prose_text': prose_text if code_x0 is not None else None,  # EB-435, see above
                    'styled_text': _variants.get('styled'),                     # EB-482, see above
                    'bold_ends': tuple('Bold' in _f or 'bold' in _f for _f in (_fonts[0], _fonts[-1])),
                    'font': dominant_font,
                    'font_name': dominant_font,  # EB-348: preserved for monospace detection
                    'size': dominant_size,
                    'bold': is_bold,
                    'italic': is_italic,
                    'centered': is_centered,
                    'y0': line.y0,
                    'y1': line.y1,
                    'x0': line.x0,
                    'x1': line.x1,
                    'code_x0': code_x0,      # EB-435: left edge of the first glyph, for code lines only
                    'code_cell': code_cell,  # EB-435: width of one code character
                    'page': pg,
                })

        # Sort lines top-to-bottom (high y0 = top of page). EB-429: pieces of one printed line share a y0, and the
        # order pdfminer gives its text boxes in follows memory addresses (its grouping heap breaks ties by id()),
        # so it changes from run to run: read such pieces from left to right.
        page_lines.sort(key=lambda l: (-l['y0'], l['x0']))
        if pg - 1 in _two_column_candidates:
            _graphics = [(e.x0, e.y0, e.x1, e.y1) for e in elements if isinstance(e, LTCurve)]
            _in_columns = _column_reading_order(page_lines, _graphics)
            if _in_columns is not None:
                page_lines = _in_columns
                _column_pages.append(pg)
                # The column extractor takes a block in the top 15% of the page, no wider than 70% of it, for a
                # running-head candidate (format_paragraphs_as_html drops its repeats): the head of a page read
                # column by column gets the same.
                for ln in page_lines:
                    if (ln.get('_column_head') and page_height - ln['y1'] < page_height * 0.15
                            and ln['x1'] - ln['x0'] <= page_width * 0.70):
                        ln['_head_candidate'] = True

        if _fitted_type:
            page_lines = fitted_ocr_layer.pieces_in_order(page_lines, _fitted_type[0])
            _fitted_lines += len(page_lines)
            _fitted_changed += fitted_ocr_layer.even_out_sizes(page_lines, *_fitted_type)

        # EB-428: where a notes section sets one-line notes in a row, each note number starts a paragraph.
        # Note contexts only: the footnote zone (bottom 15% of the page), or type smaller than the book's body.
        # A line breaks off when it begins with the next note number at the notes' left edge (the number after
        # the previous numbered line at that edge on the page) and the line before it ends short of the notes'
        # width; numbered lines in body type are never split.  EB-513: and at every note that a raised number of the
        # page calls for, wherever its line stands.
        _note_breaks = set()
        _starts = [_note_number_at_start(l['text']) for l in page_lines]
        if any(n is not None for n in _starts):
            if not _book_metrics[0]:
                _book_metrics[0] = True
                _book_metrics[1], _book_metrics[2] = _book_text_metrics(pdf_path, laparams)
            _note_threshold = page_height * 0.15
            _note_lines = [l for l in page_lines
                           if l['y0'] < _note_threshold
                           or (_book_metrics[1] is not None and l['size'] < _book_metrics[1] - 0.75)]
            if _note_lines:
                _note_left = min(l['x0'] for l in _note_lines)
                _note_right = max([l['x1'] for l in _note_lines] + ([_book_metrics[2]] if _book_metrics[2] else []))
                _note_ids = {id(l) for l in _note_lines}
                _prev_entry = None  # (line index, number) of the last numbered line at the left edge
                for li, ln in enumerate(page_lines):
                    if (_starts[li] is None or id(ln) not in _note_ids
                            or ln['x0'] > _note_left + 0.6 * ln['size']):
                        continue
                    if (_prev_entry is not None and _starts[li] == _prev_entry[1] + 1 and li > 0
                            and page_lines[li - 1]['x1'] < _note_right - 2 * ln['size']):
                        _note_breaks.add(li)
                    _prev_entry = (li, _starts[li])
                for li in _notes_called_for(page_lines, {li for li, l in enumerate(page_lines) if id(l) in _note_ids}):
                    _note_breaks.add(li)
                    page_lines[li]['_called_note'] = True

        _note_edge_rows(page_lines, page_height)     # EB-458, EB-483

        _page_lines[len(all_paras)] = (pg, page_lines, page_height, _note_breaks)
        if pg % 50 == 0:
            log(f"  Extracted {pg}/{total_pages}+ pages...")

    # EB-482: how far apart the lines of a paragraph stand is told by the whole book, so its paragraphs are made last.
    _habits = printed_lines.learn(lines for _, lines, _, _ in _page_lines.values())
    _markers, all_paras = all_paras, []
    for _place, _marker in enumerate(_markers, start=1):
        all_paras.append(_marker)
        if _place not in _page_lines:
            continue
        pg, page_lines, page_height, _note_breaks = _page_lines[_place]
        _page_first_para = len(all_paras)
        _group_lines(page_lines, page_height, _note_breaks, _habits, all_paras)
        if pg in _column_pages:
            _column_numbers_joined += _join_lone_column_numbers(all_paras, _page_first_para)

    if pages_skipped > 0:
        log(f"  [WARN] Extraction completed with {pages_skipped} page(s) skipped due to timeout")
    if budget_exhausted:
        log(f"  [WARN] Extracted {total_pages} of unknown total pages before budget exhaustion")
    if _fitted_type:
        log(f"  Hidden OCR layer fitted to the scan: {_fitted_changed} of {_fitted_lines} lines given the size of the "
            f"text they stand in (running text {_fitted_type[1]}pt, lines {_fitted_type[0]:.1f}pt apart; EB-434)")
    if _offpage_lines:
        log(f"  Off-page text: left out {_offpage_lines} lines ({_offpage_chars} characters) on "
            f"{len(_offpage_pages)} pages, outside the visible page (EB-382)")
    if _column_pages:
        log(f"  Two-column pages read column by column (EB-387): {len(_column_pages)} "
            f"page{'s' if len(_column_pages) != 1 else ''}: {_page_ranges(_column_pages)}")
        if _column_numbers_joined:
            log(f"  Lone numbers inside a column joined to the entry above (EB-387): {_column_numbers_joined}")

    # EB-430: monospace text that is all hidden on its page is a scan's OCR layer, not code.
    _mono_pages = {p['page_number'] for p in all_paras if p.get('is_monospace')}
    if _mono_pages:
        _hidden_pages = _hidden_monospace_pages(pdf_path, _mono_pages, log)
        _unmarked = 0
        for p in all_paras:
            if p.get('is_monospace') and p['page_number'] in _hidden_pages:
                p['is_monospace'] = False
                _unmarked += 1
                if p.get('prose_text') is not None:     # EB-435: back to the prose text, as it was before code lines
                    p['text'] = p['prose_text']
                    p['char_count'] = len(p['text'])
                    t = p['text']
                    p['is_all_caps'] = t == t.upper() and len(t) > 3 and any(c.isalpha() for c in t)
        if _unmarked:
            log(f"  Hidden text in a monospace font on {len(_hidden_pages)} pages: {_unmarked} paragraphs are not "
                f"taken for code (EB-430)")
    for p in all_paras:
        p.pop('prose_text', None)

    # ── PyMuPDF fallback on budget exhaustion ─────────────────────────
    content_paras = [p for p in all_paras if not p.get('is_page_marker') and p.get('text', '').strip()]
    if budget_exhausted and len(content_paras) < 50:
        log(f"  [WARN] Only {len(content_paras)} content paragraphs from pdfminer before timeout")
        log(f"  Attempting PyMuPDF HTML fallback...")
        try:
            pymupdf_paras, pymupdf_body_size = _extract_html_with_pymupdf_columns(pdf_path, log, page_range=page_range)
            pymupdf_content = [p for p in pymupdf_paras if not p.get('is_page_marker') and p.get('text', '').strip()]
            if len(pymupdf_content) > len(content_paras):
                log(f"  PyMuPDF fallback recovered {len(pymupdf_content)} paragraphs (vs {len(content_paras)} from pdfminer)")
                return pymupdf_paras, pymupdf_body_size
            else:
                log(f"  PyMuPDF fallback got {len(pymupdf_content)} paragraphs — keeping pdfminer result")
        except Exception as e:
            log(f"  [WARN] PyMuPDF fallback failed: {e} — keeping partial pdfminer result")

    # Log hyperlink matching summary
    if pdf_links:
        total_link_annots = sum(len(v) for v in pdf_links.values())
        matched_count = len(_matched_link_keys)
        skipped = total_link_annots - matched_count
        log(f"  Hyperlinks: matched {matched_count} of {total_link_annots} to text spans"
            f" ({skipped} skipped: no text coverage)" if skipped else
            f"  Hyperlinks: matched all {matched_count} links to text spans")

    # Log font summary
    font_dist = Counter()
    for p in all_paras:
        if p.get('is_page_marker'):
            continue
        key = (p['font_size'], p['is_bold'], p['is_italic'])
        font_dist[key] += 1

    # Detect body font: use character-count weighting (not paragraph count).
    # Running headers / page numbers produce many short paragraphs that can
    # outnumber body text paragraphs despite carrying far fewer total characters.
    # Character weighting ensures the true body font wins.  This mirrors the
    # PyMuPDF path (see _extract_html_with_pymupdf_columns).
    size_char_counts = Counter()
    for p in all_paras:
        if p.get('is_page_marker'):
            continue
        sz = p['font_size']
        if sz > 0:
            size_char_counts[sz] += p.get('char_count', len(p.get('text', '')))
    body_size = size_char_counts.most_common(1)[0][0] if size_char_counts else 12.0

    # Find the most common style at the detected body size for logging
    body_style_dist = Counter()
    for p in all_paras:
        if p.get('is_page_marker'):
            continue
        if abs(p['font_size'] - body_size) <= 0.5:
            key = (p['is_bold'], p['is_italic'])
            body_style_dist[key] += 1
    if body_style_dist:
        (body_bold, body_italic), body_count = body_style_dist.most_common(1)[0]
    else:
        body_bold, body_italic, body_count = False, False, 0

    log(f"  pdfminer extraction: {total_pages} pages, {len(all_paras)} paragraphs")
    log(f"  Body font detected: {body_size}pt {'Bold' if body_bold else ''}{'Italic' if body_italic else 'Regular'} ({body_count} paragraphs, char-weighted)")
    log(f"  Font distribution:")
    for (sz, bld, itl), cnt in font_dist.most_common(10):
        style = 'Bold' if bld else ('Italic' if itl else 'Regular')
        log(f"    {sz}pt {style}: {cnt} paragraphs")

    # Font inventory for data collection
    global _last_font_inventory
    _last_font_inventory = sorted(fonts_seen)
    log(f"  Fonts found: {len(_last_font_inventory)} unique "
        f"({', '.join(_last_font_inventory[:5])}{'...' if len(_last_font_inventory) > 5 else ''})")
    risky_fonts = [f for f in fonts_seen
                   if any(r in f.lower() for r in
                          ['symbol', 'zapfdingbats', 'cid', 'identity-h',
                           'identity-v', 'wingdings'])]
    if risky_fonts:
        log(f"  WARNING: Risky fonts detected: {', '.join(risky_fonts)}")

    # ── Footnote detection: classify small-font paragraphs at page bottoms ──
    # Uses the same dual-threshold approach as the PyMuPDF column path:
    # - Hard threshold: y0 in bottom 15% of page → always footnote (if small font)
    # - Soft threshold: y0 in bottom 40% AND font < 85% of body → likely footnote
    # pdfminer y-axis: y0=0 is page bottom, y0=page_height is page top.
    footnote_count = 0
    note_page = None        # EB-513: the page on which what is read stands under a note that a raised number calls for
    for p in all_paras:
        if p.get('is_page_marker'):
            continue

        pg = p.get('page_number', 0)
        ph = page_heights.get(pg, 0)
        if ph <= 0:
            continue

        y0_min = p.get('y0_min')
        if y0_min is None:
            continue

        font_sz = p.get('font_size', 0)
        if font_sz <= 0 or body_size <= 0:
            continue

        # Relative vertical position (0 = page bottom, 1 = page top)
        y_ratio = y0_min / ph

        # EB-367: mark paragraphs that sit in the top or bottom margin band, where
        # running headers / footers live. Used to gate SHORT all-caps header
        # candidacy in _mark_a2_running_headers so that body-zone labels like
        # "EXERCISE"/"SUMMARY" (which can legitimately repeat on >=10% of pages)
        # are NOT treated as running headers. y0_max = paragraph top edge.
        y0_max = p.get('y0_max')
        if y0_max is not None and (y0_max / ph >= 0.85 or y_ratio <= 0.15):
            p['_margin_zone'] = True

        # EB-387: a column's own text, on a page read column by column, is no note, however low it stands; a note
        # under it is set in other type.
        if p.get('_column_text'):
            continue

        # Font size ratio relative to body
        size_ratio = font_sz / body_size

        is_footnote = False

        # Hard threshold: bottom 15% of page AND font is smaller than body
        if y_ratio <= 0.15 and size_ratio < 0.95:
            is_footnote = True

        # Soft threshold: bottom 40% of page AND font notably smaller (< 85% body)
        elif y_ratio <= 0.40 and size_ratio < 0.85:
            is_footnote = True

        # EB-513: a raised number of the page calls for it, so it is one wherever it stands, and so is what follows it in
        # small type: a paragraph between two notes that is none cuts the page's footnotes in two
        elif size_ratio < 0.95 and (p.get('_called_note') or note_page == pg):
            is_footnote = True
        if p.get('_called_note') or size_ratio >= 0.95:
            note_page = pg if is_footnote else None

        if is_footnote:
            p['is_footnote'] = True
            footnote_count += 1

    if footnote_count:
        log(f"  Footnote detection: {footnote_count} paragraphs classified as footnotes "
            f"(font < {body_size:.1f}pt at page bottom)")

    return all_paras, body_size


# ── Preposition set for camelCase splitting (used by _fix_word_merges_html) ──
_PREPOSITIONS = frozenset({
    'the', 'a', 'an', 'of', 'in', 'to', 'for', 'on', 'at',
    'by', 'is', 'as', 'and', 'but', 'from', 'with', 'that',
    'this', 'was', 'had', 'has', 'not', 'its', 'his', 'her',
    'are', 'were', 'been', 'be', 'or', 'nor', 'so', 'yet',
})

# Known merge patterns
_MERGE_FIXES = {
    'ofthe': 'of the', 'inthe': 'in the', 'tothe': 'to the',
    'forthe': 'for the', 'onthe': 'on the', 'atthe': 'at the',
    'bythe': 'by the', 'isthe': 'is the', 'andthe': 'and the',
    'fromthe': 'from the', 'withthe': 'with the', 'asthe': 'as the',
    'butthe': 'but the', 'ofthis': 'of this', 'inthis': 'in this',
    'oftheir': 'of their', 'inthat': 'in that', 'tothis': 'to this',
    'wasthe': 'was the', 'hasthe': 'has the', 'hadthe': 'had the',
    'notthe': 'not the', 'orthe': 'or the', 'arethe': 'are the',
}

_MERGE_PATTERNS = [
    (re.compile(r'\b' + pat + r'\b', re.IGNORECASE), repl)
    for pat, repl in _MERGE_FIXES.items()
]

_CAMEL_RE = re.compile(r'(?<=[a-z])(?=[A-Z][a-z])')


def _fix_word_merges_html(para_dicts, log):
    """Fix common word-merge artifacts in HTML extraction output."""
    total_fixes = 0
    for p in para_dicts:
        if p.get('is_page_marker') or not p.get('text'):
            continue
        if p.get('is_monospace'):       # EB-435: code is not prose, and keeps its text as printed
            continue
        text = p['text']

        # Apply known merge patterns
        for pattern, replacement in _MERGE_PATTERNS:
            text, n = pattern.subn(replacement, text)
            total_fixes += n

        # CamelCase splitting: only when lowercase prefix is a common word
        segments = re.split(r'(<[^>]+>)', text)
        for si, seg in enumerate(segments):
            if seg.startswith('<'):
                continue

            def _split_camel(m):
                nonlocal total_fixes
                start = m.start()
                # Walk back to find word start in this segment
                word_start = start
                while word_start > 0 and segments[si][word_start - 1].isalpha():
                    word_start -= 1
                prefix = segments[si][word_start:start + 1].lower()
                if prefix in _PREPOSITIONS:
                    total_fixes += 1
                    return ' '
                return m.group()

            segments[si] = _CAMEL_RE.sub(_split_camel, seg)
        text = ''.join(segments)

        p['text'] = text

    if total_fixes:
        log(f"  Fixed {total_fixes} word merges in HTML extraction output")
    return total_fixes


_BROKEN_WORD_DICTIONARY = None  # pyspellchecker's word list, loaded on first use (False: not installed)


def _broken_word_dictionary():
    global _BROKEN_WORD_DICTIONARY
    if _BROKEN_WORD_DICTIONARY is None:
        try:
            from spellchecker import SpellChecker
            _BROKEN_WORD_DICTIONARY = SpellChecker()
        except Exception:  # noqa: BLE001 - without it a soft hyphen is assumed, as before EB-382
            _BROKEN_WORD_DICTIONARY = False
    return _BROKEN_WORD_DICTIONARY or None


def _join_broken_line(left, right):
    """EB-382 D5: join a line that ends in a hyphen to the next, as the book prints the word.

    Returns the joined text, or None when ``left`` does not end in a word broken by a hyphen (no
    hyphen, a spaced or doubled hyphen used as a dash, nothing word-like after it); the caller then
    joins the lines as it always has.

    Before a lower-case letter, the hyphen goes when the halves make a dictionary word ("chal-" +
    "lenge"), stays when they do not but each half is a word ("self-" + "made", "twenty-" +
    "first"), and goes otherwise (a word the dictionary does not know). It always stays before a
    capital or a digit ("anti-Semitism", "1914-1918", "COVID-19"), after a number ("19th-century")
    and after an abbreviation in capitals ("NATO-led"), except inside a run of capitals, where a word
    breaks like any other ("CHAL-" + "LENGE"). Nothing is ever put between the halves.
    """
    if not left.endswith('-'):
        return None
    head_m = re.search(r'([^\W_]+)-$', left)        # letters or digits right up to the hyphen ("--" fails)
    tail_m = re.match(r'[^\W_]+', right)
    if not head_m or not tail_m:
        return None
    head, tail = head_m.group(1), tail_m.group(0)
    keep, drop = left + right, left[:-1] + right
    if tail[0].isdigit() or any(c.isdigit() for c in head):
        return keep
    if tail[0].isupper():
        if not (len(head) > 1 and head.isupper() and len(tail) > 1 and tail.isupper()):
            return keep
    elif len(head) > 1 and head.isupper():
        return keep
    words = _broken_word_dictionary()
    if words is None:
        return drop
    head_word = re.search(r'[^\W\d_]+$', head).group(0).lower()
    tail_word = re.match(r'[^\W\d_]+', tail).group(0).lower()
    if head_word + tail_word in words:
        return drop
    if head_word in words and tail_word in words:
        return keep
    return drop


# EB-348: monospace fonts, for code-block preservation. No bare 'mono' (it matched "Monotype" foundry fonts) and
# no 'anon' (too short); 'monotype' is excluded outright (MonotypeCorsiva).
_MONO_FONTS = (
    'courier', 'consolas', 'inconsolata', 'menlo', 'monaco',
    'anonymous', 'dejavusansmono', 'dejavumono', 'ubuntumono',
    'cascadia', 'firacode', 'fira mono', 'jetbrains',
    'liberationmono', 'liberation mono', 'andale', 'ptmono', 'pt mono',
    'ibmplexmono', 'ibm plex mono', 'sourcecodepro', 'source code pro',
    'robotomono', 'roboto mono', 'spacemono', 'lucidaconsole',
    'lucida console', 'nimbusmono',
)


# EB-435: "mono" in a face name (TheSansMono, FreeMono, SansMono...) names a monospaced face. These names have
# "mono" in them and are not monospaced: Monotype is a foundry, and Monoton and Monofett are display faces. The fixed-
# pitch flag of the font is not used: a scan's hidden OCR layer (GlyphLessFont) declares it, and the names decide
# for _hidden_monospace_pages as well. A census of the 164 PDFs in the library found no other "mono" name.
_NOT_MONO_NAMES = ('monotype', 'monoton', 'monofett')


def _is_monospace_font(font_name):
    """EB-348, EB-435: whether a font name is one of a monospace family."""
    lower = font_name.lower() if font_name else ''
    if any(bad in lower for bad in _NOT_MONO_NAMES):
        return False
    return 'mono' in lower or any(kw in lower for kw in _MONO_FONTS)


def _hidden_monospace_pages(pdf_path, pages, log):
    """EB-430: of ``pages`` (1-based), those whose monospace text is all hidden: drawn in PDF text render mode 3,
    or at opacity 0, as the invisible OCR layer of a scan is. Some scanners (LuraDocument) set that layer in
    Courier, which says nothing about how the page is printed. A page with any visible monospace text is not
    returned, nor is a page PyMuPDF cannot read: its marks stay as they were."""
    import pymupdf
    found = set()
    try:
        doc = pymupdf.open(pdf_path)
    except Exception as e:  # noqa: BLE001 - without the trace nothing changes
        log(f"  [WARN] Could not open the PDF to look for hidden text ({type(e).__name__}) - code marks kept")
        return found
    with doc:
        for pg in sorted(pages):
            try:
                spans = doc[pg - 1].get_texttrace()
            except Exception:  # noqa: BLE001 - this page keeps its marks
                continue
            hidden = visible = 0
            for span in spans:
                if not _is_monospace_font(span.get('font')):
                    continue
                if span.get('type') == 3 or span.get('opacity', 1) == 0:
                    hidden += len(span.get('chars', ()))
                else:
                    visible += len(span.get('chars', ()))
            if hidden and not visible:
                found.add(pg)
    return found


def _code_line_chars(char_data):
    """EB-435/EB-363: the characters of one line set in a monospaced face, with the spaces its glyphs stand for.

    ``char_data`` is the line builder's list of (text, size, font, x0, y0, x1, y1). The spaces pdfminer inferred (no
    coordinates) are dropped, and each gap between two glyphs becomes as many spaces as whole code characters fit in
    it, so a run of spaces the book leaves as a gap keeps its width, and so does a run it prints as space glyphs.
    Blanks before the first glyph are dropped: the indentation comes from the line's left edge. Returns
    ``(char_data, x0 of the first glyph, width of one code character)``, or None when the line has no glyph that
    gives a width."""
    from collections import Counter
    placed = [e for e in char_data if e[3] is not None]
    widths = Counter(round(e[5] - e[3], 1) for e in placed if e[5] - e[3] > 0 and e[0].strip())
    if not widths:
        return None
    cell = widths.most_common(1)[0][0]
    out = []
    first_x0 = None
    prev_x1 = None
    for e in placed:
        if first_x0 is None:
            if not e[0].strip():
                continue
            first_x0 = e[3]
        if prev_x1 is not None:
            out.extend([(' ', 0, None, None, None, None, None)] * max(0, round((e[3] - prev_x1) / cell)))
        out.append(e)
        prev_x1 = e[5]
    return out, first_x0, cell


def _note_edge_rows(page_lines, page_height):
    """EB-458: give each line of the page's first two and last two printed rows its row, a dict the lines of one row
    share: where it stands ('top' or 'bottom', and how many rows from the edge), its height, type size and words. The
    size is that of its longest line: a scan reads a mark beside the head as a letter of any size. Every line gets its
    height on the page as a share of the page's (EB-483)."""
    rows = []
    for ln in page_lines:
        ln['_height'] = ln['y0'] / page_height
    for ln in sorted((l for l in page_lines if l['text'].strip()), key=lambda l: (-l['y0'], l['x0'])):
        if rows and rows[-1][0]['y0'] - ln['y0'] <= 0.4 * max(ln['size'], rows[-1][0]['size']):
            rows[-1].append(ln)
        else:
            rows.append([ln])
    for place, some in (('top', rows[:_HEADER_EDGE]), ('bottom', rows[::-1][:_HEADER_EDGE])):
        for n, row in enumerate(some):
            if any('_edge_row' in ln for ln in row):
                continue            # a page of a few rows: the row is counted from the top
            row.sort(key=lambda l: l['x0'])
            longest = max(row, key=lambda l: len(re.sub(r'<[^>]+>|\W', '', l['text'])))
            facts = {'place': place, 'n': n, 'y': row[0]['y0'], 'size': longest['size'], 'page': row[0]['page'],
                     'text': re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', ' '.join(l['text'] for l in row))).strip()}
            for ln in row:
                ln['_edge_row'] = facts


def _group_lines(page_lines, page_height, note_breaks, habits, all_paras):
    """Make paragraphs of the lines of a page: lines of one type, and lines that the printer set as one paragraph
    (EB-482, tools/printed_lines.py). ``note_breaks``: the lines that begin the next note (EB-428)."""
    import fitted_ocr_layer
    import printed_lines
    printed_lines.mark_rows(page_lines, habits)
    current_group = []
    for li, ln in enumerate(page_lines):
        if not current_group:
            current_group.append(ln)
            continue

        prev = current_group[-1]

        # Check if font properties match (same paragraph)
        same_size = abs(ln['size'] - prev['size']) <= 0.5
        same_bold = ln['bold'] == prev['bold']
        same_italic = ln['italic'] == prev['italic']
        same_align = ln['centered'] == prev['centered']

        # Check vertical gap (paragraph break if gap > 1.5× font size)
        vert_gap = prev['y0'] - ln['y0']  # positive = ln is below prev
        line_height = max(prev['size'], ln['size'])
        big_gap = vert_gap > line_height * 1.8
        if big_gap and prev.get('_pitch') and ln.get('_pitch'):   # EB-434: the size says nothing about the gap
            big_gap = vert_gap > fitted_ocr_layer.RUN_GAP * max(prev['_pitch'], ln['_pitch'])

        # For heading-sized bold text, ignore centering differences
        # (decorative chapter titles often mix centered/left-aligned lines)
        is_heading_line = ln['bold'] and ln['size'] > 15
        align_ok = same_align or is_heading_line

        # Force paragraph break at footnote zone boundary
        # pdfminer y-axis: y0=0 is bottom, page_height is top
        # If previous line is in body zone and current crosses into footnote zone,
        # break even if font properties match
        footnote_threshold = page_height * 0.15
        crossing_into_footnotes = (
            prev['y0'] >= footnote_threshold and
            ln['y0'] < footnote_threshold
            and not (prev.get('_column_text') and ln.get('_column_text'))  # EB-387: a column goes on
        )

        if prev.get('_pitch') and ln.get('_pitch'):   # EB-434: running text; its edges say where a paragraph begins
            align_ok = True
            crossing_into_footnotes = False
        if ln.get('_starts_paragraph'):
            align_ok = False

        if ((same_size and same_bold and same_italic and align_ok and not big_gap and not crossing_into_footnotes
                or printed_lines.goes_on(prev, ln, page_lines, habits))
                and li not in note_breaks
                and not ln.get('_starts_entry')     # EB-463: so does each entry of a list
                and not ln.get('_starts_column')):  # EB-387: the right column starts a paragraph
            current_group.append(ln)
        else:
            # Flush current group as a paragraph
            _flush_line_group(current_group, all_paras)
            current_group = [ln]

    if current_group:
        _flush_line_group(current_group, all_paras)


def _flush_line_group(lines, all_paras):
    """Helper: convert the lines of a paragraph into a paragraph dict."""
    if not lines:
        return
    import printed_lines
    printed = lines
    lines, ends = printed_lines.one_paragraph(lines)
    # Join lines; a word broken by a hyphen is joined as printed (EB-382 D5): "chal-" + "lenge" ->
    # "challenge", "self-" + "made" -> "self-made". A code line carries its prose text too (EB-435), and this is
    # the text a paragraph has unless it is code.
    parts = []
    for ln in lines:
        t = ln['text'] if ln.get('prose_text') is None else ln['prose_text']
        joined = _join_broken_line(parts[-1], t) if parts and t else None
        if joined is not None:
            parts[-1] = joined
        else:
            parts.append(t)
    text = re.sub(r'[\u00a0\u2000-\u200b\u2028\u2029\u202f\u205f\u3000\t]+', ' ',
                  ' '.join(parts))
    text = re.sub(r' +', ' ', text).strip()
    first = lines[0]
    _fnt = first.get('font_name', first.get('font', ''))
    # EB-435: a paragraph is code only when every one of its lines is set in a monospaced face. Its lines stay
    # lines, each with its indentation (the left edge against the block's, in code characters) and inner spacing.
    is_code = all(_is_monospace_font(ln.get('font_name', ln.get('font', ''))) for ln in lines)
    extra = {}
    if is_code and all(ln.get('code_x0') is not None for ln in lines):
        _left = min(ln['code_x0'] for ln in lines)
        extra = {
            'prose_text': text,       # what the paragraph reads as if its page turns out to be a hidden OCR layer
            'code_left': _left,       # EB-363: where the block's left edge stands on the page, and the width of one
            'code_cell': first['code_cell'],   # code character, so blocks printed apart share one left margin
        }
        # Pieces of one printed line (a title and a folio, a comment set apart) share a height: they are one row,
        # spaced by where they stand, not two lines.
        rows = []          # [y0, right edge of the last piece, text]
        for ln in lines:
            cell = ln['code_cell']
            if rows and abs(rows[-1][0] - ln['y0']) <= 0.3 * ln['size']:
                gap = max(1, round((ln['code_x0'] - rows[-1][1]) / cell))
                rows[-1][2] += ' ' * gap + ln['text'].rstrip()
            else:
                rows.append([ln['y0'], 0, ' ' * max(0, round((ln['code_x0'] - _left) / cell)) + ln['text'].rstrip()])
            rows[-1][1] = ln['x1']
        text = '\n'.join(r[2] for r in rows)
    # EB-387: a paragraph of a page read column by column, made of its head's lines only, or of a column's text.
    if all(ln.get('_column_head') for ln in lines):
        extra['_column_head'] = True
        if all(ln.get('_head_candidate') for ln in lines):
            extra['_is_running_header_candidate'] = True
    if all(ln.get('_column_text') for ln in lines):
        extra['_column_text'] = True
    if first.get('_starts_entry'):   # EB-463
        extra['_starts_entry'] = True
    if first.get('_called_note'):    # EB-513
        extra['_called_note'] = True
    if printed_lines.no_heading(printed):    # EB-482
        extra['_no_heading'] = True
    if ends != (first['size'], first['size']):     # EB-482: the sizes of its first and last line, for the line they meet
        extra['_first_size'], extra['_last_size'] = ends
    if all(ln.get('_set_apart') for ln in lines):   # EB-434
        extra['_set_apart'] = True
    elif any(ln.get('_pitch') for ln in lines):
        extra['_running_text'] = True
    if '_height' in first:      # EB-483: where running heads stand, or amid the page
        extra['_height'] = first['_height']
        if not any(ln.get('_edge_row') for ln in lines):
            extra['_amid_page'] = True
    if any(ln.get('_edge_row') for ln in lines):    # EB-458: _take_off_running_heads builds the paragraph again
        extra['_edge_lines'] = printed
    _sides = {ln.get('_column_side') for ln in lines}
    if len(_sides) == 1 and None not in _sides:
        extra['_column_side'] = _sides.pop()
    all_paras.append({
        'text': text,
        'font_size': first['size'],
        'font_name': _fnt,  # EB-348: preserved for code-block grouping
        'is_bold': first['bold'],
        'is_italic': first['italic'],
        'is_centered': first['centered'],
        'is_monospace': is_code,  # EB-348: True for courier/mono/consolas/etc.
        'is_all_caps': text == text.upper() and len(text) > 3 and any(c.isalpha() for c in text),
        'page_number': first['page'],
        'line_count': len(lines),
        'char_count': len(text),
        'y0_min': min(ln['y0'] for ln in lines),   # lowest y0 in group (closest to page bottom)
        'y0_max': max(ln['y0'] for ln in lines),   # highest y0 in group
        **extra,
    })


def _join_lone_column_numbers(paras, start):
    """EB-387: join each paragraph that is only a number, in a column's own type, to the paragraph above it in the same
    column, on the same page: the entry it belongs to (a year under the title of a work, a locator turned over). Its
    own style breaks it off that entry; alone, it would pass for a page number. The entry above may be set in another
    size (an index whose entries begin a point larger). A number with nothing above it in its column (the first line of
    a column) stays a paragraph of its own. Works on ``paras[start:]``, the paragraphs of one page; returns how many
    numbers were joined.

    A code paragraph (EB-435) holds its lines in ``text`` and its prose in ``prose_text``, which a scan's hidden OCR
    layer in a monospace face turns back to (EB-430): the number goes into both, as a line of its own in the code."""
    def _joined(left, right):
        return _join_broken_line(left, right) or f'{left} {right}'

    joined = 0
    i = max(start + 1, 1)
    while i < len(paras):
        p, prev = paras[i], paras[i - 1]
        number = re.sub(r'<[^>]+>', '', p['text']).strip()
        if (p.get('_column_text') and p.get('_column_side') and re.fullmatch(r'\d{1,4}', number)
                and prev.get('_column_side') == p['_column_side']
                and prev.get('page_number') == p.get('page_number')):
            if prev.get('prose_text') is not None:
                prev['prose_text'] = _joined(prev['prose_text'], p.get('prose_text') or number)
                prev['text'] = f"{prev['text']}\n{p['text']}"
            else:
                prev['text'] = _joined(prev['text'], p.get('prose_text') or p['text'])
            prev['line_count'] += p['line_count']
            prev['char_count'] = len(prev['text'])
            prev['y0_min'] = min(prev['y0_min'], p['y0_min'])
            del paras[i]
            joined += 1
            continue
        i += 1
    return joined


_NUMBER_WORDS = (r'one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|'
                 r'fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|'
                 r'first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last|final')
# A font's old-style figures may have codes for private use, U+E000 to U+F8FF (EB-482).
_STRUCTURAL_LABEL_RE = re.compile(
    r'^(?i:chapter|part|book|volume)\s+'
    r'(?:[IVXLCDM]+|[\d\ue000-\uf8ff]{1,3}|(?i:(?:' + _NUMBER_WORDS + r')(?:-(?:' + _NUMBER_WORDS + r'))?))'
    r'\s*[.:]?$'
)


def _is_structural_label(text):
    """True for a chapter label standing alone: "Chapter II", "PART 2", "Book Three" (EB-383).

    Only the label and its number: a sentence that mentions a chapter ("Chapter 3 of the
    report...") is not one. The keyword must start with a capital, and a Roman numeral must be
    written in capitals, so a continuation such as "part of the old palace" never matches.
    """
    text = text.strip()
    return bool(text) and text[0].isupper() and bool(_STRUCTURAL_LABEL_RE.match(text))


_STOPS_IN_MID_SENTENCE = re.compile(r'[\w,;\-\u2013\u2014]\s*$')
_PAGE_NUMBER_ALONE = re.compile(r'\W*\d{1,4}\W*')
_TITLE_LETTERS = 200        # a page with fewer letters than this in a title's type is no page of text in that type


def _without_tags(text):
    return re.sub(r'<[^>]+>', '', text)


def _is_note_below(para, below, body_size):
    """Whether `below` is a note at the foot of the page on which the text `para` stops in mid-sentence (EB-482).  Notes
    of 80 letters and more had kept the sentence from its end on the next page."""
    text, size = _without_tags(para['text']), para.get('font_size', 0)
    first_size = below.get('_first_size', below.get('font_size', 0))
    if (_without_tags(below['text']).strip()[:1].islower()
            and abs(first_size - para.get('_last_size', size)) <= 0.5):
        return False            # its own sentence, in letters that a scan's text layer made smaller
    return (below.get('page_number') == para.get('page_number')
            and max(below.get('font_size', 0), first_size) < size - 0.7
            and abs(size - body_size) <= 0.5
            and not below.get('_starts_entry')
            and not para.get('is_bold')
            and bool(_STOPS_IN_MID_SENTENCE.search(text)))


def _is_text_below(para_dicts, i, first, end):
    """Whether what stands between the paragraph `i` and the next page is the page's text and no notes (EB-482): it stops
    in mid-sentence as well, and the page has only a title's letters in the type of `i`.  A chapter's title over a text in
    slightly smaller type had been joined to the next page's text."""
    para, page = para_dicts[i], para_dicts[i].get('page_number')
    below = [p['text'] for p in para_dicts[first:end] if p.get('text', '').strip() and p.get('page_number') == page]
    if not below or not _STOPS_IN_MID_SENTENCE.search(_without_tags(below[-1])):
        return False
    above = 0
    while i >= 0 and para_dicts[i].get('page_number') in (None, page):
        if abs(para_dicts[i].get('font_size', 0) - para.get('font_size', 0)) <= 0.5:
            above += len(para_dicts[i].get('text', ''))
        i -= 1
    return above < min(_TITLE_LETTERS, sum(map(len, below)))


def rejoin_html_fragments(para_dicts, body_size, log):
    """
    Rejoin page-boundary sentence fragments in pdfminer output.

    pdfminer splits text at LTTextBox boundaries, which often fall at page
    edges.  This produces orphaned sentence tails like:
        'two destroyers "assigned an area from Malaysia to South Africa."'
    that belong to the preceding paragraph.

    Merges paragraph B into paragraph A when both share the same font
    properties, are at body size, and the text continuity signals a split.
    """
    joins = 0
    i = 0
    while i < len(para_dicts) - 1:
        a = para_dicts[i]

        # Skip non-text paragraphs
        if a.get('is_page_marker') or not a.get('text', '').strip():
            i += 1
            continue

        # EB-367: never merge FROM an A2-marked running header. The candidate
        # search below already skips marked headers as the *next* paragraph, but
        # a marked header reached as the *current* paragraph would otherwise be
        # welded onto the following body text. Leaving it standalone lets HTML
        # emission drop it.
        if a.get('_is_a2_running_header'):
            i += 1
            continue

        # Find next non-page-marker, non-empty paragraph
        # Skip non-body-sized fragments (footnotes, running headers) between
        # body paragraphs. These small-font interruptions at page boundaries
        # should not prevent merging of split body text.
        j = i + 1
        crossed = False
        notes = None        # EB-482: the first of the notes looked past, which are looked at in their turn
        short_note = False  # EB-513: whether a short one that a raised number calls for was passed over
        while j < len(para_dicts):
            cand = para_dicts[j]
            if cand.get('is_page_marker') or not cand.get('text', '').strip():
                j += 1
                continue
            # EB-434: a running head or a page number at the turn of the page
            if cand.get('_set_apart') and a.get('_running_text'):
                crossed = True
                j += 1
                continue
            cand_size = cand.get('font_size', 0)
            cand_len = len(cand.get('text', '').strip())
            if (abs(cand_size - body_size) > 1.0
                    and cand_len < 80
                    and not cand.get('_starts_entry')     # EB-463: over an index, its head had met its folio
                    and abs(a.get('font_size', 0) - body_size) <= 1.0):
                # Non-body-sized short text between body paragraphs — likely a
                # footnote number or running header at a page boundary
                short_note = short_note or bool(cand.get('_called_note'))
                j += 1
                continue
            # Skip A2-marked running headers regardless of font size (EB-212).
            # _mark_a2_running_headers() must run before rejoin for this to fire.
            if cand.get('_is_a2_running_header'):
                j += 1
                continue
            if (_is_note_below(a, cand, body_size) or (notes or short_note)
                    and cand.get('page_number') == a.get('page_number')
                    and _PAGE_NUMBER_ALONE.fullmatch(cand['text'])):         # or a page number below them
                notes = notes or j
                crossed = True
                j += 1
                continue
            break
        if j >= len(para_dicts):
            break

        b = para_dicts[j]

        a_text = a['text'].rstrip()
        b_text = b['text'].strip()
        a_plain, b_plain = (_without_tags(text).strip() or text for text in (a_text, b_text))

        if not a_text or not b_text:
            i = notes or j
            continue

        # ── A chapter label on a line of its own is never merged (EB-383) ──
        # "Chapter I" after a verse ending in "DCLXVI" looks like a sentence cut
        # at a numeral, and "Chapter II" before a short verse looks like a page
        # fragment; either weld hides the label from the "Chapter X" heading rule.
        if _is_structural_label(a_text) or _is_structural_label(b_text):
            i = notes or j
            continue

        # ── A page number at the foot of its page begins no paragraph (EB-482) ──
        if (_PAGE_NUMBER_ALONE.fullmatch(a_plain) and a.get('page_number') != b.get('page_number')
                and not a.get('_column_text')):
            i = notes or j
            continue

        # ── Code is never joined to what is around it (EB-435): its lines are its own ──
        if a.get('is_monospace') or b.get('is_monospace'):
            i = notes or j
            continue

        # ── An entry of a list begins here (EB-463) ──
        # The entry before it ends in a number, which looks like a sentence cut in the middle.
        if b.get('_starts_entry'):
            i = notes or j
            continue

        # ── Must be same font properties ──
        # EB-482: of a paragraph in several sizes, the line that meets the other paragraph counts too
        same_size = (abs(a.get('font_size', 0) - b.get('font_size', 0)) <= 0.5
                     or abs(a.get('_last_size', a.get('font_size', 0))
                            - b.get('_first_size', b.get('font_size', 0))) <= 0.5)
        same_bold = a.get('is_bold') == b.get('is_bold')
        same_italic = a.get('is_italic') == b.get('is_italic')
        # Allow italic mismatch for short page-boundary fragments where A
        # ends mid-sentence — italic emphasis can span page breaks, causing
        # pdfminer to classify the fragment differently from the parent.
        italic_mismatch_ok = (
            not same_italic
            and same_size and same_bold
            and len(b_text) < 150
            and a.get('page_number') != b.get('page_number')
        )
        same_font = same_size and same_bold and (same_italic or italic_mismatch_ok)
        if not same_font:
            i = notes or j
            continue

        # ── Must be body-sized text (not headings) ──
        if abs(a.get('font_size', 0) - body_size) > 1.0:
            i = notes or j
            continue

        # ── Skip if B looks like a heading ──
        if (b.get('is_all_caps') and len(b_text) < 100
                and not b_text.endswith('.')):
            i = notes or j
            continue

        # ── Detect whether A ends mid-sentence ──
        terminal = {'.', '!', '?', '\u201d', '\u2019', '"', "'", '\u2018', ')'}
        a_last = a_plain[-1]
        a_ends_mid = a_last not in terminal

        # Also treat trailing prepositions/articles as mid-sentence
        trailing_words = {'and', 'or', 'the', 'a', 'an', 'of', 'in', 'to',
                          'for', 'with', 'at', 'by', 'from', 'on', 'as', 'but',
                          'that', 'this', 'its', 'his', 'her', 'their', 'was',
                          'were', 'had', 'has', 'not', 'be', 'is', 'are'}
        a_last_word = a_text.split()[-1].lower().rstrip('.,;:') if a_text.split() else ''
        if a_last_word in trailing_words:
            a_ends_mid = True

        # ── Detect whether B looks like a continuation ──
        b_starts_lower = b_plain[0].islower()
        b_starts_continuation = b_plain[0] in '.,;:)\u201d\u2019"\']\u2014\u2013'
        b_is_short = len(b_text) < 150

        should_merge = False

        # Case 1: A ends mid-sentence, B continues
        if a_ends_mid and (b_starts_lower or b_starts_continuation):
            should_merge = True

        # Case 2: A ends mid-sentence and B is short (orphaned tail)
        if a_ends_mid and b_is_short:
            should_merge = True

        # Case 3: B is very short (< 80 chars) and starts lowercase or
        # with continuation punctuation — almost certainly a fragment
        if len(b_text) < 80 and (b_starts_lower or b_starts_continuation):
            should_merge = True

        # ── Safety checks ──
        # EB-434: a short line with white space round it (a title, a chapter number) begins no sentence of the text.
        # In a fitted OCR layer its size may be near the body's, so the size test above does not tell.
        if a.get('_set_apart') and b.get('_running_text'):
            should_merge = False
        # Over such a line, only a sentence that goes on on another page is joined.
        if crossed and not (b_starts_lower and a.get('page_number') != b.get('page_number')):
            should_merge = False
        if should_merge and notes and _is_text_below(para_dicts, i, notes, j):
            should_merge = False

        # Don't merge if result would be absurdly long; a sentence that plainly goes on is joined all the same (EB-482)
        if len(a_text) + len(b_text) > 5000 and not (a_ends_mid and b_starts_lower):
            should_merge = False

        # Don't merge if B starts uppercase, is > 200 chars, and there's a
        # page boundary between A and B — that's a real new paragraph
        if (not b_starts_lower and not b_starts_continuation
                and len(b_text) > 200
                and a.get('page_number') != b.get('page_number')):
            should_merge = False

        if should_merge:
            # A word broken by a hyphen is joined as printed (EB-382 D5)
            joined = _join_broken_line(a_text, b_text)
            a['text'] = joined if joined is not None else a_text + ' ' + b_text
            a['char_count'] = len(a['text'])
            a['line_count'] = a.get('line_count', 1) + b.get('line_count', 1)
            a['_last_size'] = b.get('_last_size', b.get('font_size', 0))
            pages_on = (b.get('page_number') or 0) - (a.get('page_number') or 0)
            a['_notes_pages_on'] = (a.get('_notes_pages_on', [])
                                    + [pages_on] * len(re.findall(r'<sup>\d{1,4}</sup>', b_text)))
            if a.get('_column_head') and not b.get('_column_head'):
                # EB-387: a head welded to the text below it is no longer only a head, and a repeat of it must not
                # take that text with it.
                a.pop('_column_head')
                a.pop('_is_running_header_candidate', None)
            # Clear B so it's skipped later
            b['text'] = ''
            b['char_count'] = 0
            joins += 1
            # Don't advance i — check if more fragments follow
        else:
            i = notes or j

    log(f"  Fragment rejoin: {joins} paragraphs merged")
    return para_dicts


def _is_short_allcaps_header(text):
    """True if text's alphabetic core is ALL-CAPS with >=5 letters (EB-367).

    Used to admit short running headers like "PILGRIM PEOPLE" (14 chars),
    "ISRAELOLOGY" (11), or "INTRODUCTION" (12) into the A2 frequency filter
    below its normal 15-char floor. Digits (page numbers) and punctuation are
    ignored. The guard is intentionally strict — every letter uppercase and at
    least 5 letters — so ordinary short content and short acronyms do not
    qualify. The >=5-distinct-pages and >=10%-density thresholds in
    _mark_a2_running_headers still apply on top of this, so a transient
    all-caps heading (appearing on one page) is never marked.
    """
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 5:
        return False
    return all(c.isupper() for c in letters)


def _mark_adobe_folio_headers(para_dicts: list[dict], log: Callable[[str], None]) -> int:
    """Identify repeated encoded-smallcap margin titles with a stable folio offset.

    Adobe expert-font headers can vary their letter spacing on every page.
    Their encoded folios are not digits until normalization, so ordinary A2
    frequency grouping cannot recognize them before cross-page rejoining.
    """
    groups = {}
    allowed = re.compile(r"[\uf761-\uf77a\uf730-\uf739\d\s.,:;&'’\-‒–—]+")
    for index, para in enumerate(para_dicts):
        text = para.get('text', '').strip()
        if (not para.get('_margin_zone') or para.get('is_page_marker')
                or para.get('heading_level') or len(text) > 150
                or len(re.findall(r'[\uf761-\uf77a]', text)) < 10
                or not allowed.fullmatch(text)):
            continue
        normalized, _ = normalize_encoding(text)
        candidates = []
        # Notes headers contain both the current folio and a referenced page
        # range. Evaluate each end; the stable physical-page offset identifies
        # the folio instead of mistaking the last range number for it.
        trailing = re.fullmatch(r'(.+?)\s+(\d{1,4})', normalized)
        if trailing:
            candidates.append((trailing.group(1), int(trailing.group(2)), None))
        leading = re.fullmatch(r'(\d{1,4})\s+(.+)', normalized)
        if leading:
            candidates.append((leading.group(2), int(leading.group(1)), None))
        if not candidates:
            # Some books split the folio and title into adjacent margin
            # paragraphs. Require the same physical source page.
            for neighbor_index in (index - 1, index + 1):
                if not 0 <= neighbor_index < len(para_dicts):
                    continue
                neighbor = para_dicts[neighbor_index]
                if (not neighbor.get('_margin_zone')
                        or neighbor.get('page_number') != para.get('page_number')):
                    continue
                number, _ = normalize_encoding(neighbor.get('text', '').strip())
                if re.fullmatch(r'\d{1,4}', number):
                    candidates.append((normalized, int(number), neighbor_index))
                    break
        if not para.get('page_number'):
            continue
        for title, folio, folio_index in candidates:
            title_key = re.sub(r'\s+', '', title)
            # Normalize only numeric ranges. Other fixed numbers remain part
            # of the identity, so numbered content is not broadly grouped.
            title_key = re.sub(r'\d+[‒–—-]\d+', '#-#', title_key)
            offset = para['page_number'] - folio
            groups.setdefault((title_key, offset), []).append((index, folio_index))

    marked = 0
    for occurrences in groups.values():
        if len({para_dicts[index]['page_number'] for index, _ in occurrences}) < 5:
            continue
        for index, folio_index in occurrences:
            for target in (index, folio_index):
                if target is not None and not para_dicts[target].get('_is_a2_running_header'):
                    para_dicts[target]['_is_a2_running_header'] = True
                    marked += 1
    if marked:
        log(f"  Adobe folio filter: marked {marked} encoded running-header paragraphs before rejoin")
    return marked


_TITLE_OVER_HEADER = 1.2      # a title's type is this many times the body's, and the header's

# EB-504: words that a number belongs to. "Chapter 3" without its number says nothing.
_NUMBERED_LABELS = frozenset({'chapter', 'part', 'book', 'volume', 'section', 'lecture', 'article', 'lesson', 'unit',
                              'appendix'})
# EB-504: a note that says only where the note before it was from, with or without its own number
_SAYS_ONLY_IBID = re.compile(r'(?:\d{1,3}[.\s]\s*)?(?:ibid|idem|loc\. ?cit|op\. ?cit)\b', re.IGNORECASE)


def _without_page_number(line):
    """A line in small letters without the page number at either end, so that "238 index of names" and "242 index of
    names" are one running header; O, o, I and l pass for misread figures.

    A bare label keeps its number (EB-504): "chapter 1" to "chapter 8" are eight chapters, and "92 chapter 2" is the
    head of chapter 2.
    """
    for number in (r'^[\dOoIl]+\s+', r'\s+[\dOoIl]+$'):
        rest = re.sub(number, '', line).strip()
        if rest not in _NUMBERED_LABELS:
            line = rest
    return line


# EB-483: a running head stands at one height on all its pages: within this share of the page's height, for a scan's
# pages waver.
_HEAD_HEIGHT = 0.03
_ROMAN_NUMBER = re.compile(r'(?=[ivx])(x{0,3})(ix|iv|v?i{0,3})', re.IGNORECASE)


def _text_among_copies(copies, para_dicts):
    """Of the paragraphs that have the same words, those that are text and no running head (EB-483). Takes and gives
    their indices.

    A running head stands in the first two or the last two rows of its page, and at one height throughout the book. The
    title of a section that every chapter has ("Conclusion") and a line of code stand anywhere. So when the words stand
    in the head's place on more than half of their pages, only two kinds of copies elsewhere are text: those amid the
    page, and those that open or close it in clearly larger type, the title that the head repeats. (In the head's own
    type it is the head, printed at the foot of that page.) Otherwise all are, also those that happen to open a page. A
    speck of the scan above a head makes it the third row; it stands in its place all the same. A paragraph whose place
    is not known counts as a head.
    """
    amid = {i for i in copies if para_dicts[i].get('_amid_page')}
    heights = [para_dicts[i]['_height'] for i in copies if i not in amid and '_height' in para_dicts[i]]
    lowest = max(heights, key=lambda h: sum(h <= other <= h + _HEAD_HEIGHT for other in heights), default=None)

    def in_heads_place(i):
        height = para_dicts[i].get('_height')
        if height is None or lowest is None:
            return i not in amid
        return abs(height - (lowest + _HEAD_HEIGHT / 2)) <= _HEAD_HEIGHT

    heads = [i for i in copies if in_heads_place(i)]
    head_pages, pages = ({para_dicts[i].get('page_number') for i in some} for some in (heads, copies))
    if amid and 2 * len(head_pages) <= len(pages):
        return set(copies)
    head_size = statistics.mode(para_dicts[i].get('font_size', 0) for i in heads)
    larger = {i for i in copies if para_dicts[i].get('font_size', 0) >= _TITLE_OVER_HEADER * head_size}
    return (amid | larger) - set(heads)


def _numbers_that_count_on(para_dicts):
    """Indices of the paragraphs that are a number and nothing else, "II" or "2.", and go on with the count of the one
    before or after: the numbers of a chapter's sections (EB-483). A lone "I" is most often a stroke of a scan."""
    numbers = []        # (index, whether it is Roman, value)
    for i, p in enumerate(para_dicts):
        text = p.get('text', '').strip()
        roman = _ROMAN_NUMBER.fullmatch(text)
        if roman:
            tens, ones = (part.lower() for part in roman.groups())
            numbers.append((i, True, 10 * len(tens) + {'ix': 9, 'iv': 4}.get(ones, 5 * ones.count('v') + ones.count('i'))))
        elif re.fullmatch(r'\d{1,3}\.', text):
            numbers.append((i, False, int(text[:-1])))
    found = set()
    for (i, roman, value), (following, also_roman, next_value) in zip(numbers, numbers[1:]):
        if roman == also_roman and next_value == value + 1:
            found |= {i, following}
    return found


def _title_of_running_header(para_dicts, occurrences, body_size):
    """Index of the printed title that a running header repeats, or None (EB-476).

    A chapter's title and the header of its pages are the same words, so the frequency rule marked the title too and
    the chapter lost it. The title is the header's first copy, in type clearly larger than the body's and than every
    other copy's. Both tests are needed: a scan's header copies differ in size (Pegis: 126 larger ones, none of them
    first), and the first copy of a small header can be larger than the rest (Kass) without being a title.
    """
    first, *rest = sorted({idx for idx, _page in occurrences})
    size = para_dicts[first].get('font_size') or 0
    others = max((para_dicts[idx].get('font_size') or 0 for idx in rest), default=0)
    return first if size >= _TITLE_OVER_HEADER * max(body_size, others) else None


def _mark_a2_running_headers(para_dicts, log, body_size=None):
    """Mark para_dicts entries that are A2 running headers.

    With body_size, also the headers the frequency rule below cannot reach (EB-382 D1): see
    _mark_headers_on_few_pages and _take_off_page_numbered_headers. And the title that a header repeats is told from
    its copies and kept, flagged _title_of_header (EB-476): see _title_of_running_header.

    Format-agnostic frequency filter: groups paragraphs by normalized text,
    counts distinct page_number values, and marks all occurrences of any
    pattern that appears on >=5 distinct pages AND on >=10% of total pages.

    The dual threshold (absolute + density) is necessary:
    - Absolute >=5 protects Atomic Habits's 4-page repeating cheat-sheet line.
    - Density >=10% prevents false-positive stripping of tutorial step-instructions
      in short-chapter books (e.g., Python in Easy Steps has steps appearing on
      5-7 of 260 pages, a ~2% density, which is content not a running header).

    Mirrors the column-path filter at line 6574 but covers ALL extraction paths
    (not just _is_running_header_candidate entries).

    Code-literal exclusion: no is_code flag exists on para_dicts; text
    heuristic (word-then-open-paren pattern) guards against stripping code
    literals like window.mainloop() that appear on 6+ distinct pages.
    """
    _mark_adobe_folio_headers(para_dicts, log)
    # EB-382 D1: a run of numbers, for a page number spaced out by letter spacing ("1 02 CODEX MAGICA").
    _TRAILING_NUM = re.compile(r'(?:\s+\d{1,4})+\s*$')
    _LEADING_NUM = re.compile(r'^(?:\d{1,4}\s+)+')
    # EB-374: roman-numeral page numbers (front matter: viii, XXIV, …). Strict
    # roman grammar anchored to a whole token so ordinary words don't match as a
    # whole (e.g. "DID" is not valid roman); "MIX" can, but the >=5-page/>=10%
    # density gate below still governs whether anything is marked.
    _ROMAN = r'(?:m{0,4}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3}))'
    _LEADING_ROMAN = re.compile(r'^(?=[mdclxvi])' + _ROMAN + r'\s+', re.IGNORECASE)
    _TRAILING_ROMAN = re.compile(r'\s+(?=[mdclxvi])' + _ROMAN + r'\s*$', re.IGNORECASE)
    _CODE_LITERAL = re.compile(r'\w\(')  # function-call pattern: word then open-paren

    total_pages = max((p.get('page_number', 0) for p in para_dicts), default=1) or 1
    min_density = 0.10  # Phase 3 discovery: Python in Easy Steps step-instructions repeat 5-7×
    # on ~260 pages (~2% density); Atomic Habits cheat-sheet ~4/300 (~1.3%). Both are content.
    # True running headers (e.g. Dionysius) hit ~99%. 10% is the safe lower bound for headers.

    candidates = {}  # normalized_text -> [(idx, page_number), ...]

    for idx, p in enumerate(para_dicts):
        if p.get('is_page_marker'):
            continue
        text = p.get('text', '').strip()
        if not text or len(text) > 150:
            continue
        # EB-367: admit short ALL-CAPS running headers (e.g. "PILGRIM PEOPLE"=14,
        # "ISRAELOLOGY"=11) that fall below the original 15-char floor. Two extra
        # guards keep this tight: the alpha core must be all-caps, AND the
        # paragraph must sit in the top/bottom margin band (_margin_zone). The
        # latter is what separates a true running header from a body-zone label
        # like "EXERCISE"/"SUMMARY"/"QUESTIONS" that can legitimately repeat on
        # >=10% of pages. The >=5-page / >=10%-density thresholds still apply too.
        if len(text) < 15 and not (
                _is_short_allcaps_header(text) and p.get('_margin_zone')):
            continue
        if len(text) < 7:
            continue
        if p.get('heading_level'):
            continue
        if _CODE_LITERAL.search(text):
            continue

        norm = re.sub(r'\s+', ' ', text).strip()
        if norm not in candidates:
            candidates[norm] = []
        candidates[norm].append((idx, p.get('page_number', 0)))

        _margin = p.get('_margin_zone')
        norm_nonum = _TRAILING_NUM.sub('', norm).strip()
        # EB-367: allow short ALL-CAPS number-stripped forms ("PILGRIM PEOPLE 73"
        # -> "PILGRIM PEOPLE") down to 7 chars, but only for margin-zone paragraphs;
        # otherwise keep the 15-char floor.
        _nonum_ok = len(norm_nonum) >= 15 or (
            len(norm_nonum) >= 7 and _is_short_allcaps_header(norm_nonum) and _margin)
        if _nonum_ok and norm_nonum != norm:
            if norm_nonum not in candidates:
                candidates[norm_nonum] = []
            candidates[norm_nonum].append((idx, p.get('page_number', 0)))

        norm_leadnum = _LEADING_NUM.sub('', norm).strip()
        _leadnum_ok = len(norm_leadnum) >= 15 or (
            len(norm_leadnum) >= 7 and _is_short_allcaps_header(norm_leadnum) and _margin)
        if _leadnum_ok and norm_leadnum != norm:
            if norm_leadnum not in candidates:
                candidates[norm_leadnum] = []
            candidates[norm_leadnum].append((idx, p.get('page_number', 0)))

        # EB-374: same grouping for ROMAN-numeral page numbers, so e.g.
        # "viii ON FIRST PRINCIPLES" / "xii ON FIRST PRINCIPLES" collapse to one
        # candidate and hit the density gate. Same length floor as the arabic
        # variants; the density gate is the false-positive guard (constant text
        # with a varying leading/trailing roman token IS the running-header
        # signature — numbered lists vary their content and so never group).
        norm_leadroman = _LEADING_ROMAN.sub('', norm).strip()
        _leadroman_ok = len(norm_leadroman) >= 15 or (
            len(norm_leadroman) >= 7 and _is_short_allcaps_header(norm_leadroman) and _margin)
        if _leadroman_ok and norm_leadroman != norm:
            if norm_leadroman not in candidates:
                candidates[norm_leadroman] = []
            candidates[norm_leadroman].append((idx, p.get('page_number', 0)))

        norm_trailroman = _TRAILING_ROMAN.sub('', norm).strip()
        _trailroman_ok = len(norm_trailroman) >= 15 or (
            len(norm_trailroman) >= 7 and _is_short_allcaps_header(norm_trailroman) and _margin)
        if _trailroman_ok and norm_trailroman != norm:
            if norm_trailroman not in candidates:
                candidates[norm_trailroman] = []
            candidates[norm_trailroman].append((idx, p.get('page_number', 0)))

    strip_count = 0
    pattern_count = 0
    confirmed_short_headers = []  # EB-367: all-caps header patterns proven by frequency
    frequent = []
    for norm, occurrences in candidates.items():
        distinct_pages = {pg for _, pg in occurrences}
        if len(distinct_pages) >= 5:
            text_lines = _text_among_copies([idx for idx, _ in occurrences], para_dicts)
            occurrences = [(idx, pg) for idx, pg in occurrences if idx not in text_lines]
            distinct_pages = {pg for _, pg in occurrences}
        if (len(distinct_pages) >= 5
                and len(distinct_pages) / total_pages >= min_density):
            frequent.append((norm, occurrences))
    if body_size:
        for _norm, occurrences in frequent:
            title = _title_of_running_header(para_dicts, occurrences, body_size)
            if title is not None:
                para_dicts[title]['_title_of_header'] = True
    for norm, occurrences in frequent:
        pattern_count += 1
        if _is_short_allcaps_header(norm):
            confirmed_short_headers.append(norm)
        for idx, _ in occurrences:
            if para_dicts[idx].get('_title_of_header'):
                continue
            if not para_dicts[idx].get('_is_a2_running_header'):
                para_dicts[idx]['_is_a2_running_header'] = True
                strip_count += 1

    # EB-367: strip a confirmed all-caps running header welded to the START of a
    # body paragraph during per-page line grouping (within-page weld). Marking +
    # rejoin only handle standalone headers; this handles the case where the
    # header and the first body line were merged into one paragraph at extraction
    # time. Only patterns already confirmed as running headers above are used, the
    # match is case-sensitive (all-caps), a page number is REQUIRED on the leading
    # (verso: "82 PILGRIM PEOPLE ...") or trailing (recto: "PILGRIM PEOPLE 82 ...")
    # side, and body text must follow. Requiring the page number is what prevents
    # stripping a legitimate sentence that opens with the title phrase
    # ("PILGRIM PEOPLE should ...", no number) — a real but rare risk.
    prefix_stripped = 0
    if confirmed_short_headers:
        confirmed_short_headers.sort(key=len, reverse=True)  # longest pattern first
        _prefix_res = []
        # EB-374: roman token, case-insensitive, but keep the header (esc)
        # case-sensitive (all-caps) so prose isn't over-stripped.
        _roman_ci = r'(?i:(?=[mdclxvi])' + _ROMAN + r')'
        for pat in confirmed_short_headers:
            esc = re.escape(pat)
            # trailing page number ("PILGRIM PEOPLE 7 clusively ...")
            _prefix_res.append(re.compile(esc + r'\s+\d{1,4}\s+(?=\S)'))
            # leading page number ("82 PILGRIM PEOPLE But ...")
            _prefix_res.append(re.compile(r'\d{1,4}\s+' + esc + r'\s+(?=\S)'))
            # EB-374: roman variants ("ON FIRST PRINCIPLES iv clusively ...",
            # "xl ON FIRST PRINCIPLES but ...")
            _prefix_res.append(re.compile(esc + r'\s+' + _roman_ci + r'\s+(?=\S)'))
            _prefix_res.append(re.compile(_roman_ci + r'\s+' + esc + r'\s+(?=\S)'))
        for p in para_dicts:
            if p.get('is_page_marker') or p.get('_is_a2_running_header'):
                continue
            t = p.get('text', '')
            if not t:
                continue
            for rx in _prefix_res:
                m = rx.match(t)
                if m and len(t) - m.end() >= 10:
                    p['text'] = t[m.end():]
                    prefix_stripped += 1
                    break

    if strip_count or prefix_stripped:
        log(f"  A2 filter: marked {strip_count} running-header paragraphs "
            f"across {pattern_count} normalized patterns"
            + (f"; stripped {prefix_stripped} welded header prefixes (EB-367)"
               if prefix_stripped else ""))

    if body_size:
        edge = _page_edge_paragraphs(para_dicts)
        few = _mark_headers_on_few_pages(para_dicts, body_size, edge)
        numbered, taken_off = _take_off_page_numbered_headers(para_dicts, body_size, edge)
        if few or numbered or taken_off:
            log(f"  Running headers (EB-382 D1): marked {few} on a few pages in small type, "
                f"{numbered} numbered with their page; took {taken_off} off the start of a paragraph")


# ── EB-382 D1: running headers that the frequency rule above misses ─────────────────────────────────────────
# A copy these rules mark also gets '_header_copy_fix3_saw': before them, FIX 3 in format_paragraphs_as_html saw it
# and counted it as the copy of its header to keep, and it still counts there (see the A2 skip in that loop).
_HEADER_RUN_PAGES = 3       # a header is on this many pages or more ...
_HEADER_RUN_GAP = 2         # ... each within this many pages of the last (2: on the left-hand pages only)
_HEADER_MAX_CHARS = 60
_HEADER_EDGE = 2            # a header is among the first or the last this many paragraphs of its page
_HEADER_ROMAN = r'(?:m{0,4}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3}))'
_HEADER_NUMBER = r'(?:\d{1,4}|(?=[mdclxvi])' + _HEADER_ROMAN + r')'
_HEADER_LEAD_NUMBERS = re.compile(r'^(?:' + _HEADER_NUMBER + r'\s+)+', re.IGNORECASE)
_HEADER_TRAIL_NUMBERS = re.compile(r'(?:\s+' + _HEADER_NUMBER + r')+\s*$', re.IGNORECASE)
_HEADER_TITLE = r"[A-Z][A-Z’'&.,:\-]*(?:\s+[A-Z][A-Z’'&.,:\-]*)*"
_TITLE_THEN_FOLIO = re.compile(r'^(?P<title>' + _HEADER_TITLE + r')\s+(?P<folio>\d{1,4})(?=\s|$)')
_FOLIO_THEN_TITLE = re.compile(r'^(?P<folio>\d{1,4})\s+(?P<title>' + _HEADER_TITLE + r')(?=\s|$)')
# EB-461: the same two, a paragraph of its own, read without its spaces: a scan spaces a header out and may set a
# stroke before the number ("I N D E X / 2 2 9").
_HEADER_LETTERS = r"[A-Z][A-Z’'&.,:\-]*"
_WHOLE_HEADERS = (re.compile(r'(?P<title>' + _HEADER_LETTERS + r')[/|]?(?P<folio>\d{1,4})'),
                  re.compile(r'(?P<folio>\d{1,4})[/|]?(?P<title>' + _HEADER_LETTERS + r')'))
# A label numbered in its own sequence can step with the page by chance (Atomic Habits: the notes of each chapter
# fill one page, so "CHAPTER 3" stands at the top of page 198): it is never taken for a header's title.
_HEADER_LABELS = frozenset({'CHAPTER', 'PART', 'BOOK', 'VOLUME', 'SECTION', 'ARTICLE', 'ART', 'STEP', 'LESSON',
                            'QUESTION', 'Q', 'FIGURE', 'FIG', 'TABLE', 'PLATE', 'EXERCISE', 'UNIT', 'ACT',
                            'SCENE', 'PSALM', 'NOTE', 'NO', 'PAGE', 'LETTER', 'APPENDIX', 'DAY', 'WEEK'})
# The first A2 call (STEP 1a2) comes before normalize_encoding, so a header set in an Adobe expert font is still
# old-style figures (U+F730-F739) and small capitals (U+F761-F77A): Versluis's "MELVILLE 93". The rules read the
# text through the same mapping; it is one character for one, so a match's positions hold in the text itself.
_ADOBE_VIEW = str.maketrans({**{0xF730 + i: str(i) for i in range(10)},
                             **{0xF761 + i: chr(ord('A') + i) for i in range(26)}})


def _page_edge_paragraphs(para_dicts):
    """Indices of the first and last _HEADER_EDGE text paragraphs of each page: where a running header stands.

    Two, not one: a page number can come out as a line of its own beside the header. A figure's labels, which
    can repeat page after page in the margin band (CSAPP), stand further in.
    """
    by_page = {}
    for idx, p in enumerate(para_dicts):
        if p.get('is_page_marker') or not p.get('text', '').strip():
            continue
        by_page.setdefault(p.get('page_number', 0), []).append(idx)
    edge = set()
    for indices in by_page.values():
        edge.update(indices[:_HEADER_EDGE])
        edge.update(indices[-_HEADER_EDGE:])
    return edge


def _header_page_runs(pages):
    """Split sorted page numbers where two are more than _HEADER_RUN_GAP apart; keep the runs long enough."""
    runs, run = [], []
    for page in sorted(pages):
        if run and page - run[-1] > _HEADER_RUN_GAP:
            runs.append(run)
            run = []
        run.append(page)
    runs.append(run)
    return [set(r) for r in runs if len(r) >= _HEADER_RUN_PAGES]


def _mark_headers_on_few_pages(para_dicts, body_size, edge):
    """EB-382 D1 (1): a header in small type over a short chapter ("STEP NINE" on pages 84-87 of Twelve Steps).

    A line in the margin band at the edge of its page, smaller than body type and not a footnote, printed the same
    (numbers and spaces aside) on _HEADER_RUN_PAGES pages close together. Body type is left to the other filters:
    a chapter title can be set in it at the top of the page, above its own running headers.
    """
    groups = {}
    for idx in edge:
        p = para_dicts[idx]
        size = p.get('font_size') or 0
        if (not p.get('_margin_zone') or p.get('heading_level') or p.get('is_footnote')
                or p.get('_is_a2_running_header') or not size or size > body_size - 0.5):
            continue
        core = re.sub(r'\s+', ' ', p.get('text', '').translate(_ADOBE_VIEW)).strip()
        core = _HEADER_LEAD_NUMBERS.sub('', _HEADER_TRAIL_NUMBERS.sub('', core)).strip()
        if len(core) > _HEADER_MAX_CHARS or sum(c.isalpha() for c in core) < 3:
            continue
        groups.setdefault(re.sub(r'\s+', '', core), []).append(idx)
    marked = 0
    for indices in groups.values():
        for run in _header_page_runs({para_dicts[i].get('page_number', 0) for i in indices}):
            for idx in indices:
                if para_dicts[idx].get('page_number', 0) in run:
                    para_dicts[idx]['_is_a2_running_header'] = True
                    para_dicts[idx]['_header_copy_fix3_saw'] = True
                    marked += 1
    return marked


def _take_off_page_numbered_headers(para_dicts, body_size, edge):
    """EB-382 D1 (2): a header numbered with its own page, standalone or welded to the first line of the page.

    A header in body type just above the text is joined to its first line by the line builder ("MELVILLE 93 known
    preference", Versluis), and later to the last word of the page before ("The wellMELVILLE 93 known"). It is a
    title in capitals and a number at the start of a paragraph in the margin band, where the number is the PDF
    page less the same offset on _HEADER_RUN_PAGES pages or more: that is what a page number does, at any
    distance apart. A copy that another rule has marked counts as one of those pages (EB-461: Wilsonianism's scan gives
    one head of its index in body type, the others in small type). The header is taken off the paragraph, or the
    paragraph is marked when it is all of it. Returns (marked, taken off).
    """
    found = {}  # (title key, offset) -> [(idx, end of the header in the text)]
    for idx in edge:
        p = para_dicts[idx]
        text = p.get('text', '').translate(_ADOBE_VIEW)
        if (not p.get('_margin_zone') or p.get('heading_level')
                or (p.get('font_size') or 0) > body_size + 0.5 or not p.get('page_number')):
            continue
        closed = re.sub(r'\s+', '', text)
        whole = next((m for m in (rx.fullmatch(closed) for rx in _WHOLE_HEADERS) if m), None)
        m = whole or _TITLE_THEN_FOLIO.match(text) or _FOLIO_THEN_TITLE.match(text)
        if not m:
            continue
        title = re.sub(r'\s+', '', m.group('title'))
        if (len(title) > _HEADER_MAX_CHARS or sum(c.isalpha() for c in title) < 3
                or title.strip('.,:') in _HEADER_LABELS):
            continue
        key = (title, p['page_number'] - int(m.group('folio')))
        found.setdefault(key, []).append((idx, len(p['text']) if whole else m.end()))
    marked = taken_off = 0
    for occurrences in found.values():
        if len({para_dicts[idx]['page_number'] for idx, _ in occurrences}) < _HEADER_RUN_PAGES:
            continue
        for idx, end in occurrences:
            p = para_dicts[idx]
            if p.get('_is_a2_running_header'):
                continue
            rest = p['text'][end:].strip()
            if not rest:
                p['_is_a2_running_header'] = True
                p['_header_copy_fix3_saw'] = True
                marked += 1
            elif len(rest) >= 10:
                # What is left is the first line of the page's text. The joined line was measured with the header
                # in it, so its look (Pegis: centred, in capitals) is the header's: dressed so, the rest was set as
                # a heading, and the page rejoin left it apart from the sentence it goes on with.
                p['text'] = rest
                p['is_centered'] = p['is_all_caps'] = p['is_bold'] = False
                taken_off += 1
    return marked, taken_off


# ── EB-458: running heads told by their printed row ─────────────────────────────────────────────────────────
_HEAD_ROW_CHARS = 100       # a head is no longer than this
_HEAD_ROW_PAGES = 5         # heads stand at one height, in one type size, on this many pages or more
_HEAD_ROW_HEIGHT = 3.0      # ... give or take this many points
_HEAD_ROW_SIZE = 1.0
_HEAD_ROW_ASKEW = 15.0      # a page scanned askew has its head, page number and all, this far off at most
_HEAD_ROW_LINE = 10.0       # ... and a head whose number cannot be read, this far
_HEAD_ROW_REPEATED = 0.2    # the share of heads whose words are on a second page; in a book of numbered items, none
_HEAD_ROW_SCRAP = 4         # a page number misread as letters ("lO7", "1 Q$") has this many characters at most


def _numbers_at_the_ends(text):
    """{number: the text without it} for the numbers a row starts or ends with. A scan sets the figures of a page number
    apart ("2 0 Chapter 1"), so each run of figures is read piece by piece: 2 and 20."""
    found = {}
    for run, at_start in ((re.match(r'\d(?:\s?\d){0,5}', text), True), (re.search(r'(?:\d\s?){0,5}\d$', text), False)):
        pieces = run[0].split() if run else []
        for n in range(1, len(pieces) + 1):
            figures = ''.join(pieces[:n] if at_start else pieces[-n:])
            if len(figures) <= 4:
                rest = text.split(None, n)[n:] if at_start else text.rsplit(None, n)[:1]
                found.setdefault(int(figures), rest[0] if rest and text != run[0] else '')
    return found


def _row_words(text):
    """The letters of a row, without case, spaces, marks and figures."""
    return re.sub(r'[\W\d_]+', '', text).casefold()


def _row_words_without_scrap(text):
    """The words a row can have: all of them, and those without a misread page number, one piece or two, at an end."""
    pieces = text.split()
    found = {_row_words(text)}
    for n in (1, 2):
        for scrap, rest in ((pieces[:n], pieces[n:]), (pieces[-n:], pieces[:-n])):
            if len(''.join(scrap)) <= _HEAD_ROW_SCRAP:
                found.add(_row_words(' '.join(rest)))
    return {words for words in found if len(words) >= 4 and words.upper() not in _HEADER_LABELS}


def _running_head_rows(rows):
    """The ids of the rows that are running heads or feet, out of the rows _note_edge_rows gave the whole book's pages.

    A head starts or ends with its page's own number: the PDF page less the same offset, on _HEAD_ROW_PAGES pages or
    more that have it in the same place, at the same height and in the same type size. Its words need not repeat: a
    scan misreads them, and a short chapter has its title on one page only. A row without that number, or with a
    misread one, is a head when it stands where a numbered head with the same words stands, in type of the same size: a
    title is larger. A label ("Chapter 2") is none: it can open the chapter.
    """
    def alike(a, b, height):
        return (a['place'] == b['place'] and abs(a['y'] - b['y']) <= height
                and abs(a['size'] - b['size']) <= _HEAD_ROW_SIZE)

    # (place, offset, has words) -> rows. Apart, because a note can have its page's number among bare page numbers.
    by_offset = {}
    for row in rows:
        text = row['text'].translate(_ADOBE_VIEW)
        if len(text) > _HEAD_ROW_CHARS:
            continue
        for number, rest in _numbers_at_the_ends(text).items():
            # "Chapter 12" on page 12 of its own sequence is a label; "12 Chapter 1" is a head
            if re.sub(r'[\W_]+', '', rest).upper() not in _HEADER_LABELS:
                by_offset.setdefault((row['place'], row['page'] - number, bool(_row_words(text))), []).append(row)
    heads = {}
    for group in by_offset.values():
        sure = []
        for row in group:
            pages = set()
            for other in group:
                if alike(row, other, _HEAD_ROW_HEIGHT):
                    pages.add(other['page'])
                    if len(pages) >= _HEAD_ROW_PAGES:
                        sure.append(row)
                        break
        for row in group:
            if any(abs(row['y'] - head['y']) <= _HEAD_ROW_ASKEW for head in sure):
                heads[id(row)] = row

    by_words = {}
    for row in heads.values():
        if _row_words(row['text']):
            by_words.setdefault(_row_words(row['text']), []).append(row)
    named = sum(len(same) for same in by_words.values())
    if sum(len(same) for same in by_words.values() if len(same) > 1) < _HEAD_ROW_REPEATED * named:
        # One numbered item a page ("12 Drink Water"): its number runs with the pages as well.
        heads = {key: row for key, row in heads.items() if not _row_words(row['text'])}
        by_words = {}
    for row in rows:
        if id(row) not in heads and len(row['text']) <= _HEAD_ROW_CHARS and any(
                alike(row, head, _HEAD_ROW_LINE)
                for words in _row_words_without_scrap(row['text']) for head in by_words.get(words, ())):
            heads[id(row)] = row
    return set(heads)


def _take_off_running_heads(para_dicts, log):
    """EB-458: take the running heads and feet off the paragraphs they were set together with.

    A head in the type of the text, close above it, is in one paragraph with it, and the rules below see it only in
    capitals or on many pages. Such a paragraph is built again from its other lines. One that is a head and nothing else
    is marked, as _mark_a2_running_headers marks its own, and so is its number when it stands apart; a page number alone
    on its row is left to _strip_page_number_debris. Works on the paragraphs of the whole book, as they come from the line builder.
    """
    rows = {}
    for p in para_dicts:
        for ln in p.get('_edge_lines') or ():
            if ln.get('_edge_row'):
                rows[id(ln['_edge_row'])] = ln['_edge_row']
    heads = _running_head_rows(list(rows.values()))
    marked = taken_off = 0
    for p in para_dicts:
        lines = p.pop('_edge_lines', None)
        text_lines = [ln for ln in lines or () if id(ln.get('_edge_row')) not in heads]
        if not lines or len(text_lines) == len(lines):
            continue
        if not text_lines:
            if any(_row_words(ln['_edge_row']['text']) for ln in lines):
                p['_is_a2_running_header'] = True
                p['_header_copy_fix3_saw'] = True
                marked += 1
            continue
        rebuilt = []
        _flush_line_group(text_lines, rebuilt)
        new = rebuilt[0]
        new.pop('_edge_lines', None)
        prose = new.pop('prose_text', None)
        if new['is_monospace'] and not p.get('is_monospace'):       # EB-430: a scan's hidden layer, no code
            new['is_monospace'] = False
            new['text'] = prose if prose is not None else new['text']
            new['char_count'] = len(new['text'])
        new.update({key: p[key] for key in ('is_footnote', '_margin_zone') if key in p})
        p.clear()
        p.update(new)
        taken_off += 1
    if marked or taken_off:
        log(f"  Running heads by their printed row (EB-458): marked {marked}, took {taken_off} off a paragraph")


def _strip_page_number_debris(para_dicts, log):
    """Strip orphaned page-number paragraphs and page-number prefixes (EB-212).

    Addresses two patterns from running-header bleed:

    Pattern 1 — standalone numeric paragraph:
        A paragraph that is purely digits (possibly space-separated from wide-tracking,
        e.g. '2 5 6') is an orphaned page number and is cleared.

    Pattern 2 — leading digit prefix before structural chapter keyword:
        '256 Chapter 3 Machine-Level...' → 'Chapter 3 Machine-Level...'
        Matches collapsed digits (\\d{3,4}) OR spaced digits ('2 5 6') before
        Chapter / Book / Part / Section.  Restricted to 3-4-digit sequences to
        avoid stripping genuine section numbers like '3 Chapter 1'.
    """
    # 3-4 collapsed digits OR 3-4 spaced single-digits before a structural word
    _LEADING_PAGENUM = re.compile(
        r'^\s*(?:\d{3,4}|\d(?:\s+\d){2,3})\s+'
        r'(?=(?:Chapter|Book|Part|Section)\b)',
        re.IGNORECASE,
    )

    stripped = 0
    prefixed = 0
    for p in para_dicts:
        if p.get('is_page_marker') or p.get('is_footnote') or p.get('_is_a2_running_header'):
            continue
        text = p.get('text', '').strip()
        if not text:
            continue

        # Pattern 1: pure-digit paragraph (collapsed length 1-6, total text ≤ 8 chars). A lone number inside a column
        # of a page read column by column is no page number (EB-387: a year under a title, in Monumental Christianity's
        # catalogue).
        collapsed = re.sub(r'\s', '', text)
        if re.match(r'^\d{1,6}$', collapsed) and len(text) <= 8 and not p.get('_column_text'):
            log(f"  [EB-212] Page-num para stripped: '{text}'")
            p['text'] = ''
            stripped += 1
            continue

        # Pattern 2: digit prefix before chapter keyword
        cleaned = _LEADING_PAGENUM.sub('', text).strip()
        if cleaned != text:
            log(f"  [EB-212] Page-num prefix stripped: '{text[:70]}' → '{cleaned[:70]}'")
            p['text'] = cleaned
            prefixed += 1

    if stripped or prefixed:
        log(f"  Page-number debris (EB-212): {stripped} standalone, {prefixed} prefix-stripped")


def _kindle_html_head(title):
    """Document head and styles of a Kindle HTML book, up to and including ``<body>``."""
    return f'''<!DOCTYPE html>
<html><head>
<meta charset="utf-8">
<title>{title}</title>
<style>
body {{ font-family: serif; line-height: 1.6; }}
p {{ text-indent: 1.5em; margin: 0; padding: 0; }}
h1 {{ font-size: 1.8em; text-align: center; page-break-before: always; margin-top: 2em; }}
h2 {{ font-size: 1.4em; text-align: center; margin-top: 1.5em; }}
h3 {{ font-size: 1.2em; margin-top: 2em; }}
blockquote {{ margin: 1em 2em; }}
blockquote p {{ text-indent: 0; }}
.attribution {{ font-style: italic; text-align: right; margin-bottom: 1.5em; }}
.section-break {{ font-weight: bold; font-size: 1.1em; margin-top: 2em; }}
hr.footnote-separator {{ border: none; border-top: 1px solid #999; width: 30%; margin: 1.5em 0 0.5em 0; }}
.footnotes {{ font-size: 0.85em; line-height: 1.4; color: #555; }}
.footnotes p {{ text-indent: 0; margin: 0.3em 0; }}
figure {{ margin: 1.5em auto; text-align: center; page-break-inside: avoid; }}
figure img {{ max-width: 100%; height: auto; }}
figcaption {{ font-size: 0.85em; font-style: italic; color: #555; margin-top: 0.5em; }}
table {{ border-collapse: collapse; margin: 1em 0; width: auto; }}
th, td {{ border: 1px solid #999; padding: 4px 8px; vertical-align: top; }}
th {{ background-color: #f0f0f0; font-weight: bold; }}
pre {{ font-family: monospace; white-space: pre-wrap; background: #f8f8f8; padding: 0.8em 1em; margin: 1em 0; border-left: 3px solid #ccc; font-size: 0.9em; }}
code {{ font-family: monospace; font-size: 0.9em; }}
</style>
</head><body>
'''

# EB-382 D2: a contents entry has a chapter number before its title and a page number after it.
_CONTENTS_ENTRY_NUMBERS = re.compile(r'^\d{1,3}\s.*\s\d{1,4}$')


# EB-499: a bookmark that names a part of the book: "PART I: ...", "Section 2 ...", "Book Three"
_PART_BOOKMARK = re.compile(r'(part|section|book|volume)\s+([ivxlc]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b',
                            re.IGNORECASE)


def _sections_over_chapters(bookmarks):
    """The places in the outline of the numbered sections that are the book's parts, else an empty set.

    extract_bookmarks takes "Part I" for a part, but "Section I" for a chapter like any other: most sections stand
    inside a chapter. They are parts when there are two or more, no number comes twice, each has an entry under it,
    and no numbered chapter stands before the first (genesis6: 8 sections over 98 chapters).
    """
    entries = [(n, bm['title'].strip()) for n, bm in enumerate(bookmarks)
               if not bm.get('front_matter') and not bm.get('back_matter')]
    found = []           # (place among the entries, place in the outline, number as printed)
    for k, (n, title) in enumerate(entries):
        part = _PART_BOOKMARK.match(title)
        if part and part[1].lower() == 'section' and bookmarks[n]['level'] == 2:
            found.append((k, n, part[2].lower()))
    if len(found) < 2 or len({number for _, _, number in found}) < len(found):
        return set()
    if any(re.match(r'chapter\b|\d+\b', title, re.IGNORECASE) for _, title in entries[:found[0][0]]):
        return set()
    if any(k + 1 == len(entries) or _PART_BOOKMARK.match(entries[k + 1][1]) for k, _, _ in found):
        return set()
    return {n for _, n, _ in found}


def format_paragraphs_as_html(para_dicts, body_size, bookmarks, log, title='Untitled',
                              skip_footnotes=False, page_images=None):
    """
    Convert paragraph dicts with font metadata into semantic HTML.
    Uses font size clusters + bookmark cross-reference for heading levels.
    Skips TOC page content (Calibre builds its own TOC from headings).
    Detects and excludes running headers (repeated bold text across pages).
    """
    from collections import Counter

    import unicodedata
    def _strip_accents(text):
        """Remove accents and normalize quotes for matching: Félix → Felix, ' → '."""
        text = ''.join(c for c in unicodedata.normalize('NFD', text)
                       if unicodedata.category(c) != 'Mn')
        # Normalize smart quotes/dashes to ASCII
        text = text.replace('\u2019', "'").replace('\u2018', "'")
        text = text.replace('\u201c', '"').replace('\u201d', '"')
        text = text.replace('\u2014', '--').replace('\u2013', '-')
        return text

    # EB-499: an outline that numbers its chapters on through "Section I", "Section II" has the sections as parts
    _sections = _sections_over_chapters(bookmarks or [])
    if _sections:
        bookmarks = [dict(bm, level=1) if n in _sections else bm for n, bm in enumerate(bookmarks)]
        log(f"  {len(_sections)} numbered sections stand over the chapters of the outline")

    # Build bookmark title → level mapping for cross-reference
    bm_map = {}
    bm_page_level = {}  # page_number → (level, title) for page-based fallback
    bm_page_title = {}  # page_number → corrected title (for OCR-fixed headings)
    bm_front_matter = set()  # normalized titles of front-matter bookmarks
    bm_back_matter = set()   # normalized titles of back-matter bookmarks
    if bookmarks:
        for bm in bookmarks:
            # Strip trailing asterisks, bullets, and other non-word chars from bookmark titles
            bm_title_clean = re.sub(r'[\*\u2022\u2023]+$', '', bm['title'].strip())
            norm = re.sub(r'\s+', ' ', _strip_accents(bm_title_clean.strip().lower()))
            bm_map[norm] = bm['level']
            if bm.get('front_matter', False):
                bm_front_matter.add(norm)
            if bm.get('back_matter', False):
                bm_back_matter.add(norm)
            if 'page' in bm:
                bm_page_level[bm['page']] = (bm['level'], bm['title'])
                bm_page_title[bm['page']] = bm['title']

    # Build page → coordinate-resolved text mapping for fallback
    bm_coord_text = {}  # page_number → (dest_text, level)
    if bookmarks:
        for bm in bookmarks:
            if 'dest_text' in bm and bm.get('page'):
                bm_coord_text[bm['page']] = (bm['dest_text'], bm['level'])

    # Map word-form chapter numbers to digits for bookmark matching
    _word_to_num = {
        'one': '1', 'two': '2', 'three': '3', 'four': '4', 'five': '5',
        'six': '6', 'seven': '7', 'eight': '8', 'nine': '9', 'ten': '10',
        'eleven': '11', 'twelve': '12', 'thirteen': '13', 'fourteen': '14',
        'fifteen': '15', 'sixteen': '16', 'seventeen': '17', 'eighteen': '18',
        'nineteen': '19', 'twenty': '20',
    }

    # Roman numeral → arabic mapping
    _roman_to_num = {
        'i': '1', 'ii': '2', 'iii': '3', 'iv': '4', 'v': '5',
        'vi': '6', 'vii': '7', 'viii': '8', 'ix': '9', 'x': '10',
        'xi': '11', 'xii': '12', 'xiii': '13', 'xiv': '14', 'xv': '15',
        'xvi': '16', 'xvii': '17', 'xviii': '18', 'xix': '19', 'xx': '20',
    }

    def _normalize_chapter_ref(text):
        """Normalize 'Chapter Three MARITAL VOWS' → '3. marital vows' style."""
        norm = text.strip().lower()
        m = re.match(r'^chapter\s+(\w+)\s*[:\s]\s*(.+)$', norm, re.IGNORECASE)
        if m:
            word, subtitle = m.group(1), m.group(2)
            num = _word_to_num.get(word, word)
            return f"{num}. {subtitle.strip()}"
        return None

    def _normalize_part_ref(text):
        """Normalize 'Part I' → 'part one', 'Part 1' → 'part one' for matching."""
        norm = text.strip().lower()
        m = re.match(r'^part\s+(\w+)$', norm)
        if m:
            val = m.group(1)
            # Roman → word: "Part I" → "part one"
            if val in _roman_to_num:
                arabic = _roman_to_num[val]
                for word, num in _word_to_num.items():
                    if num == arabic:
                        return f"part {word}"
            # Arabic → word: "Part 1" → "part one"
            for word, num in _word_to_num.items():
                if num == val:
                    return f"part {word}"
            # Word → try as-is
        return None

    # Pre-compute reverse map: bookmark titles with leading numbers stripped
    bm_map_stripped = {}  # "the state reaction" → level (from "3 the state reaction")
    for bm_norm, level in bm_map.items():
        bm_stripped = re.sub(r'^\d+[\.\):]?\s*', '', bm_norm).strip()
        if bm_stripped and bm_stripped != bm_norm:
            bm_map_stripped[bm_stripped] = level

    def _collapse_spaced(s):
        """Collapse fully-spaced text: 'G e t t i n G' → 'Getting'."""
        # Detect pattern: single chars separated by spaces (at least 3 chars)
        tokens = s.split()
        if len(tokens) >= 3 and all(len(t) <= 2 for t in tokens):
            return ''.join(tokens)
        # Mixed: collapse runs of single-char tokens within the string
        parts = re.split(r'(\s{2,})', s)  # split on double+ spaces
        result = []
        for part in parts:
            sub_tokens = part.split()
            if len(sub_tokens) >= 3 and all(len(t) <= 2 for t in sub_tokens):
                result.append(''.join(sub_tokens))
            else:
                result.append(part)
        return ' '.join(result) if result else s

    def _match_bookmark(text):
        """Check if paragraph text matches a bookmark title. Returns level or None."""
        text = re.sub(r'\s+', ' ', text).strip()
        norm = re.sub(r'\s+', ' ', _strip_accents(text.strip().lower()))
        if norm in bm_map:
            return bm_map[norm]
        # Try with spaced-text collapsed: "G e t t i n G" → "getting"
        collapsed = _collapse_spaced(norm)
        if collapsed != norm and collapsed in bm_map:
            return bm_map[collapsed]
        # Try without leading numbers on text: "1. A Kind of Super Man" → "a kind of super man"
        stripped = re.sub(r'^\d+[\.\):]?\s*', '', norm).strip()
        if stripped and stripped in bm_map:
            return bm_map[stripped]
        # Try matching text against bookmarks with their leading numbers stripped:
        # text "The State Reaction" → matches bookmark "3 The State Reaction"
        if norm in bm_map_stripped:
            return bm_map_stripped[norm]
        # Try "Part I" → "part one" normalization
        part_norm = _normalize_part_ref(text)
        if part_norm and part_norm in bm_map:
            return bm_map[part_norm]
        # Try "Chapter Three SUBTITLE" → "3. subtitle" matching
        chapter_norm = _normalize_chapter_ref(text)
        if chapter_norm:
            # Normalize smart quotes/accents to match bm_map keys
            chapter_norm = _strip_accents(chapter_norm)
            if chapter_norm in bm_map:
                return bm_map[chapter_norm]
            # Also try just the subtitle portion against bookmark subtitles
            # Use space-collapsed comparison to handle "superman" vs "super man"
            ch_stripped = re.sub(r'^\d+[\.\):]?\s*', '', chapter_norm).strip()
            ch_collapsed = re.sub(r'\s+', '', ch_stripped)
            for bm_norm, level in bm_map.items():
                bm_stripped = re.sub(r'^\d+[\.\):]?\s*', '', bm_norm).strip()
                if ch_stripped and bm_stripped:
                    if ch_stripped == bm_stripped:
                        return level
                    # Space-collapsed match: "superman" == "super man"
                    if ch_collapsed == re.sub(r'\s+', '', bm_stripped):
                        return level
        # Try "Chapter II" / "Chapter 2" / "Chapter Two" matching by normalizing
        # to a common number form and checking if any bookmark starts with the same.
        _ch_match = re.match(r'^chapter\s+(\w+)', norm, re.IGNORECASE)
        if _ch_match:
            ch_val = _ch_match.group(1)
            # Normalize to Arabic digit
            ch_num = _word_to_num.get(ch_val, _roman_to_num.get(ch_val, ch_val))
            if ch_num.isdigit():
                for bm_norm, level in bm_map.items():
                    _bm_ch = re.match(r'^chapter\s+(\w+)', bm_norm)
                    if _bm_ch:
                        bm_val = _bm_ch.group(1)
                        bm_num = _word_to_num.get(bm_val, _roman_to_num.get(bm_val, bm_val))
                        if bm_num == ch_num:
                            return level
        # Try word overlap — only for SHORT text (headings, not body paragraphs)
        # Require high overlap in BOTH directions to prevent sub-section headings
        # like "How Civil Society Galvanizes the State Reaction" from matching
        # the chapter bookmark "3 The State Reaction" via shared stopwords.
        _stopwords = {'the', 'a', 'an', 'and', 'or', 'of', 'in', 'on', 'to',
                      'for', 'with', 'at', 'by', 'from', 'as', 'is', 'its'}
        def _clean_words(s):
            """Split into words and strip trailing punctuation for matching."""
            return set(re.sub(r'[^\w\s]', '', w) for w in s.split() if re.sub(r'[^\w\s]', '', w))
        if len(text.strip()) < 120:
            text_words = _clean_words(norm)
            for bm_norm, level in bm_map.items():
                bm_words = _clean_words(bm_norm)
                if len(bm_words) < 3:
                    continue
                overlap = text_words & bm_words
                # Must match 80%+ of bookmark words
                if len(overlap) < len(bm_words) * 0.8:
                    continue
                # The non-stopword (content) words of the bookmark must mostly
                # appear in the text — prevents matching on shared stopwords alone
                bm_content = bm_words - _stopwords
                if bm_content and len(overlap & bm_content) < len(bm_content) * 0.8:
                    continue
                # Text shouldn't be much longer than bookmark (sub-sections add words)
                if len(text_words) > len(bm_words) * 1.8:
                    continue
                return level
        return None

    # ── Back-matter detection ──────────────────────────────────
    # Identify back-matter start page (Notes, Bibliography, etc.) so that
    # chapter headings repeated inside Notes don't create duplicate TOC entries.
    back_matter_labels = {'notes', 'bibliography', 'index', 'endnotes', 'references',
                          'works cited', 'further reading', 'glossary', 'appendix'}
    back_matter_start_page = None
    back_matter_bm_pages = set()  # pages where back-matter L1 bookmarks land
    if bookmarks:
        # EB-61: Count how many bookmarks match each back-matter label.
        # Labels that appear > 2 times are structural (e.g. per-chapter glossaries
        # in textbooks) and should NOT trigger back-matter detection.
        _bm_label_counts = Counter()
        for bm in bookmarks:
            _title_lower = bm['title'].strip().lower()
            if _title_lower in back_matter_labels:
                _bm_label_counts[_title_lower] += 1
        _structural_labels = {l for l, c in _bm_label_counts.items() if c > 2}
        if _structural_labels:
            log(f"  Back-matter labels excluded (structural, >2 occurrences): "
                f"{', '.join(sorted(_structural_labels))}")
        _effective_bm_labels = back_matter_labels - _structural_labels

        for bm in bookmarks:
            if bm['title'].strip().lower() in _effective_bm_labels and bm.get('page'):
                if back_matter_start_page is None or bm['page'] < back_matter_start_page:
                    back_matter_start_page = bm['page']
                back_matter_bm_pages.add(bm['page'])
    if back_matter_start_page:
        log(f"  Back matter detected starting at page {back_matter_start_page}")

    # ── Content-based back-matter detection (no bookmarks) ─────
    # When bookmarks don't provide a back_matter_start_page, scan paragraphs
    # for back-matter section headings (bold/larger text matching keywords)
    # in the last 40% of the book.
    if back_matter_start_page is None:
        total_pages_est = max(
            (p.get('page_number', 0) for p in para_dicts if p.get('is_page_marker')),
            default=100
        )
        for p in para_dicts:
            if p.get('is_page_marker'):
                continue
            text_check = re.sub(r'<[^>]+>', '', p.get('text', '')).strip().lower()
            sz_check = p.get('font_size', 0)
            if (text_check in back_matter_labels
                    and (p.get('is_bold') or sz_check > body_size)
                    and p.get('page_number', 0) > 0):
                page_pct = p['page_number'] / max(total_pages_est, 1)
                if page_pct > 0.6:
                    back_matter_start_page = p['page_number']
                    log(f"  Back matter detected from content at page "
                        f"{back_matter_start_page} ('{text_check}', "
                        f"{page_pct:.0%} through book)")
                    break

    # ── FIX 1: Font-cluster heading detection ──────────────────
    # Find distinct heading sizes from paragraphs that look like headings:
    # larger than body, AND either bold or (centered + short text).
    # This handles both bold-heading publishers and italic/centered-heading publishers.
    heading_sizes = Counter()
    heading_size_pages = {}  # size -> distinct pages it appears on
    for p in para_dicts:
        if p.get('is_page_marker'):
            continue
        sz = p.get('font_size', 0)
        bold = p.get('is_bold', False)
        centered = p.get('is_centered', False)
        char_count = p.get('char_count', len(p.get('text', '')))
        if sz > body_size + 0.5:
            if bold or (centered and char_count < 120):
                heading_sizes[sz] += 1
                heading_size_pages.setdefault(sz, set()).add(p.get('page_number', 0))

    # Sort heading sizes largest → smallest
    distinct_sizes = sorted(heading_sizes.keys(), reverse=True)

    # Assign: largest → h1 candidates, smaller sizes → h3 candidates.
    # EB-383: the chapter level is something a book has several of. A size seen
    # on only one or two pages (a half-title ornament, a title page and a display
    # numeral) does not set it: the largest size on three or more pages does.
    # With no such size, the largest still does.
    recurring = [sz for sz in distinct_sizes if len(heading_size_pages[sz]) >= 3]
    h1_size = (recurring[0] if recurring
               else distinct_sizes[0] if distinct_sizes else None)
    # Every other size gets h3
    mid_sizes = {sz for sz in distinct_sizes if sz != h1_size}

    if distinct_sizes:
        log(f"  Heading font clusters (> body {body_size}pt, bold or centered+short):")
        for sz in distinct_sizes:
            role = "→ h1 candidates" if sz == h1_size else "→ h3 candidates"
            pages = len(heading_size_pages[sz])
            log(f"    {sz}pt: {heading_sizes[sz]} paragraphs on {pages} page(s) {role}")

    # ── FIX 3: Running header detection ────────────────────────
    # Count frequency of short text strings across pages to detect running headers.
    # Running headers can be bold OR non-bold (e.g. "Introduction" repeated on every
    # page of a chapter). Count by distinct pages to avoid false positives from
    # paragraphs that just happen to repeat on the same page.
    header_page_counts = {}  # text_lower → set of page numbers
    for p in para_dicts:
        if p.get('is_page_marker'):
            continue
        # Skip raw-HTML dicts (table markup) — their placeholder text is not a heading
        if p.get('is_raw_html'):
            continue
        text = p.get('text', '').strip()
        if text and len(text) < 80 and not _SAYS_ONLY_IBID.match(text):
            key = text.lower()
            page_num = p.get('page_number', 0)
            if key not in header_page_counts:
                header_page_counts[key] = set()
            header_page_counts[key].add(page_num)
            # Also count a page-number-stripped version so that
            # "238 INDEX OF MODERN AUTHORS" and "242 INDEX OF MODERN AUTHORS"
            # both contribute to a single "index of modern authors" bucket.
            stripped = _without_page_number(key)
            if stripped and stripped != key and len(stripped) > 3:
                if stripped not in header_page_counts:
                    header_page_counts[stripped] = set()
                header_page_counts[stripped].add(page_num)

    running_headers = set()
    for text_lower, pages in header_page_counts.items():
        if len(pages) >= 5:
            running_headers.add(text_lower)

    # Track which running headers have been seen (first occurrence kept as heading)
    running_header_seen = set()
    # EB-382 D1: the page of the first copy of each running header that the D1 rules marked (see the A2 skip below)
    marked_header_first_page = {}

    def _running_header_key(text):
        """The running header text is a copy of, or None: as printed, without a page number at either end
        ("238 INDEX OF MODERN AUTHORS"), or without a chapter number before it ("5. The Turning Point")."""
        text_lower = text.lower()
        text_stripped = _without_page_number(text_lower)
        text_no_chapnum = re.sub(r'^\d+[\.\):]?\s*', '', text_lower).strip()
        if text_lower in running_headers:
            return text_lower
        if text_stripped in running_headers and text_stripped != text_lower:
            return text_stripped
        if text_no_chapnum in running_headers and text_no_chapnum != text_lower:
            return text_no_chapnum
        return None

    # EB-483: the copies that are text by the place where they stand. A lone sign or letter is left to the rule above:
    # most often it is a speck of a scan or belongs to a figure. A line of code and a section's number are text.
    copies_of = {}      # words of the running header → indices
    section_numbers = _numbers_that_count_on(para_dicts)
    for i, p in enumerate(para_dicts):
        if p.get('is_page_marker') or p.get('is_raw_html'):
            continue
        key = _running_header_key(p.get('text', '').strip())
        if key and (sum(c.isalpha() for c in key) >= 3 or p.get('is_monospace') or i in section_numbers):
            copies_of.setdefault(key, []).append(i)
    repeated_text = set().union(*(_text_among_copies(copies, para_dicts) for copies in copies_of.values()))

    if running_headers:
        log(f"  Running headers detected ({len(running_headers)} patterns, first kept, rest skipped):")
        for rh in sorted(running_headers):
            log(f"    '{rh[:60]}' (appears on {len(header_page_counts[rh])} pages)")

    # ── FIX 2: Detect TOC page region ─────────────────────────
    # Find the TOC heading and mark the page range to skip
    toc_start_page = None
    toc_end_page = None
    toc_heading_pattern = re.compile(
        r'^(contents|table of contents)$', re.IGNORECASE
    )

    for i, p in enumerate(para_dicts):
        if p.get('is_page_marker'):
            continue
        text = p.get('text', '').strip()
        if toc_heading_pattern.match(text):
            toc_start_page = p.get('page_number')
            # Find end: next heading on a DIFFERENT page that matches a bookmark
            for j in range(i + 1, len(para_dicts)):
                pj = para_dicts[j]
                if pj.get('is_page_marker'):
                    continue
                pj_text = pj.get('text', '').strip()
                pj_page = pj.get('page_number', toc_start_page)
                if pj_page != toc_start_page and _match_bookmark(pj_text) is not None:
                    toc_end_page = pj_page
                    break
                # Also stop at a large bold heading on a different page
                if (pj_page != toc_start_page and pj.get('is_bold')
                        and pj.get('font_size', 0) > body_size + 2):
                    toc_end_page = pj_page
                    break
            break  # Only process the first TOC heading

    toc_skip_pages = set()
    if toc_start_page:
        # Always scan pages after the TOC heading for TOC-like content.
        # The bookmark-based toc_end_page can fire too early when TOC entries
        # themselves match bookmark titles (they ARE the same titles with page numbers).
        # Limit TOC scan to the first 15% of document pages (safety guard —
        # a Contents page is always near the front of a book).
        _page_marker_pages = [p.get('page_number', 0) for p in para_dicts if p.get('is_page_marker')]
        total_pages = max(_page_marker_pages) if _page_marker_pages else 100
        max_toc_page = max(toc_start_page + 8, int(total_pages * 0.15))
        end = toc_start_page + 1  # at minimum include the heading page
        for scan_page in range(toc_start_page + 1, min(toc_start_page + 8, max_toc_page + 1)):
            page_paras = [p for p in para_dicts
                          if p.get('page_number') == scan_page
                          and not p.get('is_page_marker')
                          and p.get('text', '').strip()]
            if not page_paras:
                break  # empty page = end of TOC
            # Count paragraphs that look like TOC entries:
            # short text ending with digits (page numbers), or short title-case lines
            toc_like = sum(1 for p in page_paras
                           if len(p['text'].strip()) < 120
                           and re.search(r'\d+\s*$', p['text'].strip()))
            # Also count entries matching bookmark titles (TOC without page numbers)
            bm_matches = (sum(1 for p in page_paras
                              if _match_bookmark(p['text'].strip()) is not None)
                          if bookmarks else 0)
            # EB-499: the list's last page may hold one entry. It is one when the page has nothing else, the entries
            # before it have the same type, and no bookmark leads to the page: a chapter's title may open there.
            entry_sizes = {p.get('font_size') for p in para_dicts
                           if toc_start_page <= p.get('page_number', 0) < scan_page and not p.get('is_page_marker')
                           and p.get('text', '').strip() and not toc_heading_pattern.match(p['text'].strip())}
            only_entries = (bm_matches == len(page_paras) and scan_page not in bm_page_level
                            and all(p.get('font_size') in entry_sizes for p in page_paras))
            if (toc_like >= len(page_paras) * 0.3 and toc_like >= 2) or bm_matches >= 2 or only_entries:
                end = scan_page + 1  # include this page
            else:
                break  # no longer TOC-like
        # Use bookmark-based end as a fallback floor (don't shrink below it), but
        # only within the scan's own reach: a contents list is near the front of
        # a book. EB-426: a second "Table of Contents" at the back of a book with
        # no bookmarks set the floor at page 203 and skipped the whole body.
        if toc_end_page and toc_end_page > end:
            if toc_end_page <= max_toc_page + 1:
                end = toc_end_page
            else:
                log(f"  TOC end at page {toc_end_page} not used: beyond the first "
                    f"{max_toc_page} pages, where a contents list ends (EB-426)")
        toc_skip_pages = set(range(toc_start_page, end))
        log(f"  TOC page(s) detected: pages {toc_start_page}-{end - 1} (content skipped)")

    # ── Classify and emit HTML ─────────────────────────────────
    h1_count = 0
    h2_count = 0
    h3_count = 0
    bq_count = 0
    p_count = 0
    attr_count = 0
    toc_skipped = 0
    running_header_skipped = 0

    # Pre-scan: detect running headers from column extractor's top_wide candidates.
    # Normalize text (strip verse ranges, leading numbers), group by normalized form,
    # and mark as running headers if the same form appears on 3+ distinct pages.
    _rh_strip_indices = set()  # indices of para_dicts to skip as running headers
    _rh_candidates = {}  # normalized → [(index, page_number), ...]
    for idx, p in enumerate(para_dicts):
        if not p.get('_is_running_header_candidate'):
            continue
        text = p.get('text', '').strip()
        if not text:
            continue
        # Normalize: strip leading "5. " etc, trailing verse refs "25:1-32:32"
        norm = re.sub(r'^\d+[.\s]+', '', text)
        norm = re.sub(r'[\d:,\-\u2013]+\s*$', '', norm)
        norm = norm.strip().lower()
        if len(norm) < 3:
            continue
        if norm not in _rh_candidates:
            _rh_candidates[norm] = []
        _rh_candidates[norm].append((idx, p.get('page_number', 0)))
    # Mark repeated candidates for stripping (keep first occurrence)
    for norm, occurrences in _rh_candidates.items():
        distinct_pages = set(pg for _, pg in occurrences)
        if len(distinct_pages) >= 3:
            # Skip all after the first occurrence
            for idx, _ in occurrences[1:]:
                _rh_strip_indices.add(idx)

    if _rh_strip_indices:
        log(f"  Column-path running headers: {len(_rh_strip_indices)} repeats to strip "
            f"({len(_rh_candidates)} normalized patterns)")

    # Clean up _is_running_header_candidate flags
    for p in para_dicts:
        p.pop('_is_running_header_candidate', None)

    # A2 filter: format-agnostic frequency filter for long mixed-case running headers
    # that slip Phase 0's ALL-CAPS envelope and the column-path's candidate gate.
    _mark_a2_running_headers(para_dicts, log, body_size)

    # EB-348: Pre-pass — group consecutive monospace paragraphs for <pre> emission.
    # Assigns a 'pre_group_id' to each para in a monospace run (same id per group).
    # Monospace paragraphs that are isolated (no adjacent mono) still get wrapped in <pre>.
    _pre_group_id = 0
    _in_mono_run = False
    for _pi, _pp in enumerate(para_dicts):
        if _pp.get('is_page_marker'):
            _in_mono_run = False
            continue
        if _pp.get('is_monospace'):
            if not _in_mono_run:
                _pre_group_id += 1
                _in_mono_run = True
            _pp['_pre_group_id'] = _pre_group_id
        else:
            _in_mono_run = False
            _pp.pop('_pre_group_id', None)
    # EB-363: a code listing broken in paragraphs by a blank line is one <pre>. Each piece was indented against its
    # own left edge, so give every piece of a block the margin of the block's leftmost one, and mark where a
    # blank line stood between two pieces (the gap that broke the paragraph is more than 1.8 lines).
    _pre_runs = {}
    for _pp in para_dicts:
        if _pp.get('_pre_group_id') is not None:
            _pre_runs.setdefault(_pp['_pre_group_id'], []).append(_pp)
    for _run in _pre_runs.values():
        _lefts = [q['code_left'] for q in _run if q.get('code_left') is not None]
        _block_left = min(_lefts) if _lefts else None
        for _qi, _q in enumerate(_run):
            _q.pop('_blank_before', None)
            if _block_left is not None and _q.get('code_left') is not None and _q.get('code_cell'):
                _extra = round((_q['code_left'] - _block_left) / _q['code_cell'])
                if _extra > 0:
                    _q['text'] = '\n'.join((' ' * _extra + ln) if ln else ln for ln in _q['text'].split('\n'))
                    _q['code_left'] = _block_left
            if _qi and _run[_qi - 1].get('page_number') == _q.get('page_number'):
                _pitch = _run[_qi - 1].get('y0_min', 0) - _q.get('y0_max', 0)
                if _pitch > 1.8 * max(_run[_qi - 1].get('font_size', 0), _q.get('font_size', 0)):
                    _q['_blank_before'] = True

    html_parts = [_kindle_html_head(title)]

    # Pre-pass: for each bookmark page, find the paragraph with the largest
    # heading-like font. This allows page-based bookmark matching to tag the
    # right paragraph (e.g. the chapter subtitle, not the chapter number).
    bm_page_best_para = {}  # page → index of best heading candidate
    for idx, p in enumerate(para_dicts):
        if p.get('is_page_marker'):
            continue
        pg = p.get('page_number', 0)
        if pg not in bm_page_level:
            continue
        sz = p.get('font_size', 0)
        bl = p.get('is_bold', False)
        ct = p.get('is_centered', False)
        cc = p.get('char_count', len(p.get('text', '')))
        is_heading_like = bl or (ct and cc < 120)
        if sz >= body_size - 0.5 and is_heading_like:
            prev_best = bm_page_best_para.get(pg)
            if prev_best is None:
                bm_page_best_para[pg] = idx
            else:
                # Prefer larger font; if tied, prefer the one with more text
                prev_sz = para_dicts[prev_best].get('font_size', 0)
                if sz > prev_sz or (sz == prev_sz and cc > para_dicts[prev_best].get('char_count', 0)):
                    bm_page_best_para[pg] = idx

    # EB-383 F3: a chapter whose title is printed as a picture has no text for its
    # bookmark to match. Unless a paragraph on that page matches a bookmark by its
    # text, the bookmark's title is written as the page's heading, before the page's
    # first paragraph. The page fallback above does not apply there: on such a page
    # its "best" paragraph is the centred epigraph under the picture, or an empty
    # centred line (Genesis 6: 59 of 99 chapters), not the title.
    picture_title_pages = {}  # page → bookmark title
    for bm in bookmarks or []:
        pg = bm.get('page')
        if bm.get('title_is_picture') and pg:
            picture_title_pages.setdefault(pg, bm['title'])

    # EB-499: a part's page may be nothing but a picture of its title, which no text can match
    _pages_with_text = {p.get('page_number') for p in para_dicts
                        if not p.get('is_page_marker') and p.get('text', '').strip()}
    for bm in bookmarks or []:
        pg = bm.get('page')
        if (page_images or {}).get(pg) and pg not in _pages_with_text and _PART_BOOKMARK.match(bm['title'].strip()):
            picture_title_pages.setdefault(pg, bm['title'])

    def _title_letters(s):
        """The letters of a title without its chapter label: "16: How to Stick ... Every Day"
        and "How to Stick ... EveryDay" (two words merged) give the same string."""
        s = _strip_accents(re.sub(r'<[^>]+>', '', s).lower())
        s = re.sub(r'^\s*(?:chapter\s+)?(?:\d+|[ivxlc]+)\s*[.:)\-]\s*', '', s)
        return re.sub(r'[^a-z]', '', s)

    if picture_title_pages:
        for p in para_dicts:
            pg = p.get('page_number')
            if (pg in picture_title_pages and not p.get('is_page_marker')
                    and p.get('font_size', 0) >= body_size - 0.5):
                letters = _title_letters(p.get('text', ''))
                if (_match_bookmark(p.get('text', '')) is not None
                        or (len(letters) >= 4
                            and letters == _title_letters(picture_title_pages[pg]))):
                    picture_title_pages.pop(pg, None)
        for pg in picture_title_pages:
            bm_page_best_para.pop(pg, None)
    picture_titles_added = 0

    # EB-495: from the notes on, a paragraph that matches a bookmark is a heading only under one of a few words
    # ("Notes", "Index"), because the notes repeat the chapter titles. A title that stands on its own bookmark's page
    # is one as well ("Acknowledgments"), also when it is set letter by letter or links back to the contents. Not
    # when an earlier bookmark has the same title: that is the chapter's name over its notes.
    back_matter_titles = {}  # index of the paragraph → the bookmark's title
    if back_matter_start_page is not None:
        _own_page = {}       # (page, letters) → title
        _seen_before = set()
        for bm in sorted((b for b in bookmarks or [] if b.get('page')), key=lambda b: b['page']):
            letters = _title_letters(bm['title'])
            if bm['page'] >= back_matter_start_page and len(letters) >= 3 and letters not in _seen_before:
                _own_page[bm['page'], letters] = bm['title'].strip()
            _seen_before.add(letters)
        _largest = {}        # (page, letters) → index of the paragraph; a page head in the same words is smaller
        for idx, p in enumerate(para_dicts):
            if (p.get('is_page_marker') or p.get('is_raw_html') or p.get('is_footnote')
                    or p.get('_is_a2_running_header') or p.get('_pre_group_id') is not None
                    or idx in _rh_strip_indices or p.get('font_size', 0) < body_size - 0.5):
                continue
            key = (p.get('page_number', 0), _title_letters(p.get('text', '')))
            if key in _own_page and (key not in _largest
                                     or p['font_size'] > para_dicts[_largest[key]]['font_size']):
                _largest[key] = idx
        back_matter_titles = {idx: _own_page[key] for key, idx in _largest.items()}

    # EB-504: a chapter can be named like the book, or like its part. Then the title page holds the first copy of the
    # words, the page heads repeat them, and the chapter's own title was dropped as one more copy. A copy in type
    # clearly larger than the text's and the header's is the title when it stands on the page of the bookmark with its
    # words, or, as the only such copy, directly under a chapter's number. Larger type alone is no sign: a scan's page
    # heads differ in size, and Pegis has a hundred large ones under their page numbers. The copies on the pages of
    # their own bookmarks do not say how large the header is (EB-483): a section title that always opens its page
    # ("Summary") has no other copies.
    own_titles = set()       # indices of such paragraphs
    if running_headers:
        _bookmark_titles = {(bm.get('page'), _title_letters(bm['title'])) for bm in bookmarks or []}
        _header_of = {}      # index of the paragraph → the running header it is a copy of
        _header_sizes = {}   # running header → how often each type size
        for idx, p in enumerate(para_dicts):
            text = p.get('text', '').strip()
            if text and not p.get('is_page_marker') and not p.get('is_raw_html'):
                key = _running_header_key(text)
                if key is not None:
                    _header_of[idx] = key
                    if (p.get('page_number'), _title_letters(text)) not in _bookmark_titles:
                        _header_sizes.setdefault(key, Counter())[p.get('font_size', 0)] += 1
        _numbered = {}       # running header → its large copies directly under a number
        _under_number = False
        for idx, p in enumerate(para_dicts):
            text = p.get('text', '').strip()
            if p.get('is_page_marker'):
                _under_number = False
            if p.get('is_page_marker') or not text or p.get('is_raw_html'):
                continue
            size = p.get('font_size', 0)
            if idx in _header_of:
                key, letters = _header_of[idx], _title_letters(text)
                header_size = _header_sizes[key].most_common(1)[0][0] if key in _header_sizes else 0
                if len(letters) >= 3 and size >= _TITLE_OVER_HEADER * max(body_size, header_size):
                    if (p.get('page_number'), letters) in _bookmark_titles:
                        own_titles.add(idx)
                    elif _under_number and p.get('is_centered') and not p.get('_is_a2_running_header'):
                        _numbered.setdefault(key, []).append(idx)
            number = re.sub(r'^chapter|[\s.-]', '', text.lower())
            _under_number = size > body_size + 0.5 and (
                number in _word_to_num or number in _roman_to_num or bool(re.fullmatch(r'\d{1,3}', number)))
        own_titles.update(copies[0] for copies in _numbered.values() if len(copies) == 1)
        for idx in sorted(own_titles):
            log(f"  Title that a running header repeats, kept: p.{para_dicts[idx].get('page_number')} "
                f"'{para_dicts[idx]['text'].strip()[:60]}'")

    in_blockquote = False
    in_footnotes = False  # tracks whether we're inside a <div class="footnotes"> block
    footnote_rendered = 0  # count of footnote paragraphs rendered
    in_pre_block = False         # EB-348: currently inside an open <pre> block
    _cur_pre_group = None        # EB-348: pre_group_id of the open <pre> block
    pre_count = 0                # EB-348: number of <pre> blocks emitted
    prev_was_heading = False
    after_heading = False
    current_page = 0
    in_toc_region = False
    last_heading_text = ''  # for duplicate consecutive heading detection
    _images_emitted = 0
    if page_images is None:
        page_images = {}
    heading_seen_pages = {}  # text_lower → first page where it was tagged as heading
    header_title_headings = []  # EB-476: (page, heading) of the titles that running headers repeat; FIX 7 keeps them
    heading_dedup_skipped = 0

    for i, p in enumerate(para_dicts):
        text = p.get('text', '').strip()

        # Track current page
        if p.get('is_page_marker'):
            # Emit any remaining images from the previous page
            if page_images and current_page in page_images:
                for img in page_images[current_page]:
                    _cap = img.get('caption', '')
                    if _cap:
                        _cap_esc = re.sub(r'<[^>]+>', '', _cap)
                        html_parts.append(f'<figure><img src="{img["path"]}" alt="{_cap_esc}"/><figcaption>{_cap_esc}</figcaption></figure>\n')
                    else:
                        html_parts.append(f'<figure><img src="{img["path"]}" alt=""/></figure>\n')
                    _images_emitted += 1
                del page_images[current_page]
            # Close footnotes block at page boundary
            if in_footnotes:
                html_parts.append('</div>\n')
                in_footnotes = False
            current_page = p['page_number']
            # Still emit page anchors even in TOC pages
            html_parts.append(f'<a id="page_{current_page}"></a>\n')
            # Check if we're entering/leaving TOC region
            in_toc_region = current_page in toc_skip_pages
            _picture_title = picture_title_pages.get(current_page)
            if _picture_title and not in_toc_region:
                if in_blockquote:
                    html_parts.append('</blockquote>\n')
                    in_blockquote = False
                html_parts.append(f'<h1>{_html_escape(_picture_title)}</h1>\n')
                h1_count += 1
                picture_titles_added += 1
                heading_seen_pages[_picture_title.strip().lower()] = current_page
                last_heading_text = _picture_title
                after_heading = True
            continue
        if not text:
            continue

        # ── SCRUM-300: pass-through raw HTML (table markup) ─────────────────
        if p.get('is_raw_html'):
            raw = p.get('raw_html', '')
            if raw and not in_toc_region:
                # Close any open blockquote or footnote section before the table
                if in_blockquote:
                    html_parts.append('</blockquote>\n')
                    in_blockquote = False
                if in_footnotes:
                    html_parts.append('</div>\n')
                    in_footnotes = False
                html_parts.append(raw + '\n')
            after_heading = False
            continue

        # Handle footnote paragraphs
        if p.get('is_footnote'):
            if skip_footnotes:
                continue  # Drop footnote paragraphs entirely
            # Close blockquote if transitioning into footnotes
            if in_blockquote:
                html_parts.append('</blockquote>\n')
                in_blockquote = False
            if not in_footnotes:
                html_parts.append('<hr class="footnote-separator">\n')
                html_parts.append('<div class="footnotes">\n')
                in_footnotes = True
            escaped_text = _html_escape(text)
            html_parts.append(f'<p>{escaped_text}</p>\n')
            footnote_rendered += 1
            after_heading = False
            continue

        # Close footnotes block when transitioning back to body text
        if in_footnotes:
            html_parts.append('</div>\n')
            in_footnotes = False

        own_title = i in back_matter_titles     # EB-495
        linked_title = own_title and '<a ' in text
        if own_title:
            # as printed, without its link; the bookmark's words only where the title is set letter by letter
            printed = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', text)).strip()
            same_words = printed.lower().split() == back_matter_titles[i].lower().split()
            text = printed if same_words else back_matter_titles[i]

        # Skip running header candidates identified by pre-scan
        header_title = p.get('_title_of_header', False) or i in own_titles   # a title that a running header repeats
        if i in _rh_strip_indices and not header_title:
            running_header_skipped += 1
            continue

        # Skip A2 running headers (long mixed-case headers that slip Phase 0 envelope)
        if p.get('_is_a2_running_header') and i not in own_titles:
            running_header_skipped += 1
            # FIX 3 below keeps only the first copy of a running header as a heading. A copy marked by the EB-382 D1
            # rules was that first copy before they marked it, and still stands in for the copies on later pages:
            # Pegis prints a header numbered on some pages and, centred and larger, unnumbered on others, and once
            # the numbered ones were marked the first unnumbered one became an h3. Not for its own page: a section
            # that opens there has its title in the same words under the header (Deadsea, "The Essene Year"). A copy
            # the frequency rule marks stands in for nothing: a section title in the same words after it
            # ("ISRAELOLOGY", then "2. Israelology") is the copy FIX 3 keeps.
            if p.get('_header_copy_fix3_saw'):
                rh_key = _running_header_key(text)
                if rh_key is not None:
                    marked_header_first_page.setdefault(rh_key, p.get('page_number', 0))
            continue

        size = p.get('font_size', body_size)

        # Strip standalone page numbers (1-3 digit paragraphs at body/small font size)
        # Don't strip decorative chapter numbers (large heading fonts like 42pt), nor a lone number inside a column
        # (EB-387)
        if re.match(r'^\d{1,3}$', text) and size <= body_size + 1 and not p.get('_column_text'):
            continue
        column_number = bool(p.get('_column_text') and re.fullmatch(r'\d{1,4}', text))

        # Skip TOC page content (but keep the "Contents" heading itself as h1)
        if in_toc_region:
            # Allow the "CONTENTS" heading itself through
            if not toc_heading_pattern.match(text):
                toc_skipped += 1
                continue

        bold = p.get('is_bold', False)
        italic = p.get('is_italic', False)
        centered = p.get('is_centered', False)
        all_caps = p.get('is_all_caps', False)
        char_count = p.get('char_count', len(text))

        # FIX 3: Skip running headers (text appearing on 5+ distinct pages)
        # Keep the FIRST occurrence as the actual heading; skip all repeats.
        # Also check a page-number-stripped version for headers like "238 INDEX...".
        text_lower = text.lower()
        text_stripped = _without_page_number(text_lower)
        rh_key = _running_header_key(text)
        if (rh_key is not None and rh_key != text_lower and p.get('_column_text')
                and not any(c.isalpha() for c in text)):
            # EB-387: a number inside a column ("1829-") is no chapter number before a running header ("-"); a copy of
            # the header itself is still one
            rh_key = None
        if rh_key is not None:
            if not header_title and not own_title and i not in repeated_text and (
                    rh_key in running_header_seen
                    or marked_header_first_page.get(rh_key, float('inf')) < p.get('page_number', 0)):
                running_header_skipped += 1
                continue
            # EB-382 D2: a contents entry ("15 Title 295", a number at both ends) is kept but is not the copy
            # kept for the header; otherwise the chapter title it lists is skipped as a repeat.
            if rh_key == text_lower or not _CONTENTS_ENTRY_NUMBERS.match(text_lower):
                running_header_seen.add(rh_key)

        # A paragraph looks like a heading if it's bold, or centered+short
        looks_like_heading = bold or (centered and char_count < 120)
        # EB-482: a piece of a table or of the text, by where its line stands, unless its type is larger than the text's
        amid_text = p.get('_no_heading') and size <= body_size + 0.5
        if amid_text:
            looks_like_heading = False
        display_override_em = False  # set by dedication guard

        # Check bookmark match first (authoritative for heading LEVEL)
        # Only apply bookmark matching to text at or above body size — small text
        # (headers/footers at 7pt etc.) that happens to word-overlap with a
        # bookmark title should not be promoted to a heading.
        bm_level = None
        if size >= body_size - 0.5:
            bm_level = _match_bookmark(text)

        # Page-based bookmark fallback: if text match failed but this paragraph
        # is the best heading candidate on a bookmark page (largest heading font),
        # inherit the bookmark's level. This handles cases where bookmark titles
        # don't match the visible text (e.g. bookmark says "Chapter One" but the
        # PDF shows "1" + "OH, NO!" as separate paragraphs).
        if bm_level is None and current_page in bm_page_best_para:
            if bm_page_best_para[current_page] == i:
                bm_level = bm_page_level[current_page][0]

        # Coordinate-text bookmark fallback: if both text matching and page-based
        # font fallback failed, check if pdfplumber resolved text at the bookmark's
        # destination coordinates matches this paragraph's text.
        if bm_level is None and current_page in bm_coord_text:
            coord_text, coord_level = bm_coord_text[current_page]
            # Normalize both texts for comparison
            para_norm = re.sub(r'\s+', ' ', text.strip().lower())
            coord_norm = re.sub(r'\s+', ' ', coord_text.strip().lower())
            # Check if paragraph text matches the coordinate text.
            # Coordinate text often spans multiple lines (e.g. "Chapter One\n
            # A KIND OF SUPER MAN"), so check containment in both directions.
            if (para_norm == coord_norm
                    or para_norm.startswith(coord_norm)
                    or coord_norm.startswith(para_norm)
                    or (len(para_norm) >= 4 and para_norm in coord_norm)):
                bm_level = coord_level
                log(f"  [COORD] Heading promoted via coordinate resolution p.{current_page}: "
                    f"'{text[:50]}'")

        # In back matter, demote re-used chapter headings (e.g. "CHAPTER ONE: ..."
        # inside the Notes section) to h3 to avoid duplicate TOC entries.
        # Only the back-matter section's own L1 headings (Notes, Bibliography, Index)
        # keep their bookmark level.
        in_back_matter = (back_matter_start_page is not None
                         and current_page >= back_matter_start_page)
        if in_back_matter and bm_level is not None:
            # Check if this paragraph IS a back-matter section heading (on its bookmark page)
            # Match exact labels AND multi-word variants like "Index of Modern Authors"
            text_norm = text.strip().lower()
            is_section_heading = (
                own_title
                or text_norm in back_matter_labels
                or any(text_norm.startswith(bml + ' ') or text_norm.startswith(bml + ':')
                       for bml in back_matter_labels)
            )
            if not is_section_heading:
                # It's a repeated chapter heading inside Notes/etc — demote to h3
                bm_level = None

        # EB-348: Handle monospace / code-block paragraphs.
        # If this para belongs to a pre_group, open/close <pre> blocks and
        # emit the text verbatim (preserving indentation). Skip normal tag logic.
        _this_pre_group = p.get('_pre_group_id')
        if _this_pre_group is not None:
            # Close any open blockquote first
            if in_blockquote:
                html_parts.append('</blockquote>\n')
                in_blockquote = False
            if _this_pre_group != _cur_pre_group:
                # Close previous pre block if open
                if in_pre_block:
                    html_parts.append('</pre>\n')
                    in_pre_block = False
                # Open new pre block
                html_parts.append('<pre>')
                in_pre_block = True
                _cur_pre_group = _this_pre_group
                pre_count += 1
            else:
                # Continuation of same pre block — add a newline separator (two where a blank line stood: EB-363)
                html_parts.append('\n\n' if p.get('_blank_before') else '\n')
            # Emit the raw text (HTML-escaped, indentation preserved: EB-363 keeps the leading spaces that
            # the strip at the top of the loop took off the first line)
            html_parts.append(_html_escape(p.get('text', '').strip('\n').rstrip()))
            after_heading = False
            prev_was_heading = False
            continue
        else:
            # Not a monospace para — close any open pre block
            if in_pre_block:
                html_parts.append('</pre>\n')
                in_pre_block = False
                _cur_pre_group = None

        # Determine tag using bookmark level > font cluster > fallback
        tag = 'p'

        if bm_level is not None:
            # Bookmark is authoritative for heading level.
            # All bookmark-matched headings → h1 (flat TOC, no nesting).
            # Front-matter bookmarks stay h2 (grouped under synthetic Front Matter h1).
            bm_norm_check = re.sub(r'\s+', ' ', _strip_accents(text.strip().lower()))
            if bm_norm_check in bm_front_matter:
                tag = 'h2'
            else:
                tag = 'h1'
        elif h1_size is not None and abs(size - h1_size) <= 0.5 and looks_like_heading:
            # Largest heading cluster → h1
            tag = 'h1'
        elif mid_sizes and any(abs(size - ms) <= 0.5 for ms in mid_sizes) and looks_like_heading:
            # Smaller heading clusters → h3
            tag = 'h3'
        elif size > body_size and looks_like_heading:
            # Any other heading-like text larger than body → h3
            tag = 'h3'
        elif bold and char_count < 100 and not text.endswith('.') and not amid_text:
            # Bold short text at body size → h3
            tag = 'h3'

        # ── Pattern-based heading promotion ────────────────────────
        # If font-cluster detection left this as 'p' or 'h3', check
        # if the text matches specific chapter keyword patterns.
        # Only "Chapter X", "Part X", etc. are promoted here — they're
        # unambiguous. Numbered headings ("1. Title") are left to FIX 9
        # and FIX 6 which have better context for disambiguation.
        # An entry of an index ("Book of hours, 7") is none of them (EB-463).
        if (tag in ('p', 'h3') and char_count < 120 and not text.endswith('.')
                and not p.get('_starts_entry')):
            text_stripped_tags = re.sub(r'<[^>]+>', '', text).strip()

            # "Chapter X", "Part II", "Book Three", "Volume 1" — specific keywords
            _ch_pat = re.match(
                r'^(chapter|part|book|volume)\s+(\w+)',
                text_stripped_tags, re.IGNORECASE
            )
            # Standalone structural keywords — only if bold or centered
            _kw_pat = (re.match(
                r'^(prologue|epilogue|foreword|afterword|'
                r'conclusion|preface|postscript)\s*$',
                text_stripped_tags, re.IGNORECASE
            ) if (bold or centered) else None)

            is_chapter_pattern = _ch_pat or _kw_pat

            if is_chapter_pattern:
                if not in_back_matter:
                    tag = 'h2'
                else:
                    tag = 'h3'

        # ── Guard: dedication lines misclassified as headings ───
        # Dedications ("To my family...", "For my mother...") appear in the
        # first 10% of a book and should be <p><em>, not headings.
        if tag in ('h1', 'h2') and i < len(para_dicts) * 0.10:
            _dedication_re = re.compile(
                r'^(To my |For my |In memory of |Dedicated to )',
                re.IGNORECASE
            )
            if _dedication_re.match(text):
                tag = 'p'
                display_override_em = True  # will wrap in <em> below

        # ── Guard: prose fragments misclassified as headings ───
        # Real headings don't start with lowercase, don't contain mid-sentence
        # punctuation (commas, semicolons), and are typically short titles.
        if tag in ('h1', 'h2', 'h3'):
            _starts_lower = text and text[0].islower()
            _ends_sentence = bool(re.search(r'[.,;:!?]$', text))
            _has_mid_comma = bool(re.search(r',\s', text[:-10] if len(text) > 10 else ''))
            _has_verb_pattern = bool(re.search(
                r'\b(is|are|was|were|has|have|had|do|does|did|will|would|could|should|may|might|can|shall|that|which|who|use|uses|used|buy|sell|make|take|give)\b',
                text, re.IGNORECASE
            ))
            # EB-499: a chapter's number in words, alone in a heading's type and often letter by letter ("o n e"), is
            # no piece of a sentence
            if size > body_size + 0.5 and re.sub(r'\s', '', text) in _word_to_num:
                text = re.sub(r'\s', '', text)
            # Lowercase-start is never a real heading
            elif _starts_lower:
                tag = 'p'
            # Long text (>80 chars) with sentence markers → prose
            elif len(text) > 80 and (_ends_sentence or _has_verb_pattern):
                tag = 'p'
            # Medium text (>40 chars) with mid-sentence commas + verbs → prose
            elif len(text) > 40 and _has_mid_comma and _has_verb_pattern:
                tag = 'p'
            # EB-387: a lone number inside a column is the column's text (a locator turned over, a year). As a heading
            # it would also take the page's bookmark title below, a bare number leaving nothing to compare.
            elif column_number:
                tag = 'p'

        # FIX 1+2: Detect epigraphs: italic paragraphs after a heading until
        # the first non-italic paragraph.  Attribution lines start with em-dash.
        # EB-499: not the chapter's own title in italics under its label ("Chapter 3"), unless a bookmark names the
        # label too: then the label stands for the chapter, and the italics give its subject (Dionysius).
        is_attribution = False
        is_page_title = (tag in ('h1', 'h2') and current_page in bm_page_title and len(_title_letters(text)) >= 3
                         and _title_letters(text) == _title_letters(bm_page_title[current_page])
                         and _match_bookmark(last_heading_text) is None)
        if italic and (after_heading or in_blockquote) and not is_page_title:
            if text.startswith('\u2014') or text.startswith('--') or text.startswith('\u2013'):
                tag = 'attribution'
                is_attribution = True
            else:
                tag = 'blockquote'

        # Deduplicate headings: if the same heading text (or its page-number-
        # stripped form) was already tagged as h1/h2 within the last 50 pages,
        # skip it. This catches running headers and repeated section titles.
        is_heading = tag in ('h1', 'h2', 'h3')
        if is_heading and tag in ('h1', 'h2'):
            # Check both exact text and stripped form for dedup
            dedup_key = text_lower
            if dedup_key not in heading_seen_pages and text_stripped != text_lower:
                if text_stripped in heading_seen_pages:
                    dedup_key = text_stripped
            if dedup_key in heading_seen_pages:
                if abs(current_page - heading_seen_pages[dedup_key]) < 50 and not header_title:
                    tag = 'p'
                    is_heading = False
                    heading_dedup_skipped += 1
                else:
                    # Far enough away — allow (e.g. front-matter vs back-matter); or a title that a header repeats,
                    # which the title page may name too (EB-476)
                    heading_seen_pages[dedup_key] = current_page
            else:
                heading_seen_pages[text_lower] = current_page
                if text_stripped != text_lower and len(text_stripped) > 3:
                    heading_seen_pages[text_stripped] = current_page

        # Duplicate consecutive heading detection: if this heading is nearly
        # identical to the previous heading (decorative title page + body title),
        # demote the second one. Require very high overlap to avoid false positives
        # on headings that just share some common words, and the shared words in the same order: a section's title
        # may turn its chapter's round ("A in the Light of B", "B in the Light of A"; EB-458). Not a chapter named like
        # the book (EB-504): there FIX 7 makes the title page's copy text and keeps this one.
        if is_heading and tag in ('h1', 'h2') and last_heading_text and i not in own_titles:
            cur_words = dict.fromkeys(text_lower.split())
            prev_words = dict.fromkeys(last_heading_text.lower().split())
            if cur_words and prev_words and len(cur_words) >= 2:
                shared = [w for w in cur_words if w in prev_words]
                overlap = len(shared) / max(len(cur_words), len(prev_words))
                if overlap >= 0.9 and shared == [w for w in prev_words if w in cur_words]:
                    tag = 'p'
                    is_heading = False
                    heading_dedup_skipped += 1

        # Close blockquote if transitioning out
        if in_blockquote and tag not in ('blockquote', 'attribution'):
            html_parts.append('</blockquote>\n')
            in_blockquote = False

        # Use corrected bookmark title for headings (fixes OCR artifacts like "Modem" → "Modern")
        if is_heading and not linked_title and current_page in bm_page_title:
            bm_title = bm_page_title[current_page]
            # Strip leading number prefix from bookmark for comparison
            bm_stripped = re.sub(r'^\d+[\.\):]?\s*', '', bm_title)
            text_stripped_num = re.sub(r'^\d+[\.\):]?\s*', '', text)
            # Match if stripped versions are similar (allowing m↔rn substitution)
            t_norm = text_stripped_num.lower().replace('m', '')
            b_norm = bm_stripped.lower().replace('rn', '').replace('m', '')
            if t_norm == b_norm or bm_stripped.lower().startswith(text_stripped_num.lower()[:20]):
                text = bm_title

        # FIX 3: Wrap italic text in <em> tags
        escaped_text = _html_escape(text)
        # Strip inline <em>/<strong> from heading text — headings are styled separately
        if tag in ('h1', 'h2', 'h3'):
            escaped_text = (escaped_text.replace('<em>', '').replace('</em>', '')
                            .replace('<strong>', '').replace('</strong>', ''))
        display_text = f'<em>{escaped_text}</em>' if (italic or display_override_em) else escaped_text

        # Wrap bold non-heading body paragraphs in <strong>
        if bold and tag == 'p' and not italic and not display_override_em:
            display_text = f'<strong>{escaped_text}</strong>'
        elif bold and italic and tag == 'p':
            display_text = f'<strong><em>{escaped_text}</em></strong>'

        # FIX 6: Suppress h3 in back matter — use styled paragraph instead
        if in_back_matter and tag == 'h3':
            tag = 'p'
            is_heading = False
            display_text = f'<strong>{escaped_text}</strong>'

        # EB-387: a lone number inside a column is no page number, and FIX 8 below must not take it for one
        if column_number:
            display_text = _COLUMN_NUMBER_KEPT + display_text
        elif tag == 'p' and p.get('_starts_entry') and re.match(r'(?:<[^>]+>)*\d', display_text):   # EB-463
            display_text = _ENTRY_NUMBER_KEPT + display_text
        display_text = _tell_later_pages(display_text, p.get('_notes_pages_on', []))

        if tag == 'blockquote':
            # FIX: Split embedded attribution from blockquote text.
            # Pattern: '"...end of quote." —Attribution text' or similar
            attr_split = re.split(r'(?<=[.?!"\u201d\u2019])\s*(\u2014.+|—.+|--\s.+)$', text)
            if len(attr_split) >= 2 and attr_split[1]:
                # Quote portion stays in blockquote
                quote_text = _html_escape(attr_split[0].strip())
                attr_text = _html_escape(attr_split[1].strip())
                if not in_blockquote:
                    html_parts.append('<blockquote>\n')
                    in_blockquote = True
                    bq_count += 1
                html_parts.append(f'<p><em>{quote_text}</em></p>\n')
                html_parts.append('</blockquote>\n')
                in_blockquote = False
                html_parts.append(f'<p class="attribution"><em>{attr_text}</em></p>\n')
                attr_count += 1
                after_heading = False
            else:
                if not in_blockquote:
                    html_parts.append('<blockquote>\n')
                    in_blockquote = True
                    bq_count += 1
                html_parts.append(f'<p>{display_text}</p>\n')
                after_heading = False
        elif tag == 'attribution':
            if in_blockquote:
                html_parts.append('</blockquote>\n')
                in_blockquote = False
            html_parts.append(f'<p class="attribution">{display_text}</p>\n')
            attr_count += 1
            after_heading = False
        elif is_heading:
            html_parts.append(f'<{tag}>{escaped_text}</{tag}>\n')
            if header_title:
                header_title_headings.append((current_page, escaped_text))
            if tag == 'h1':
                h1_count += 1
            elif tag == 'h2':
                h2_count += 1
            else:
                h3_count += 1
            after_heading = True
            last_heading_text = text
        else:
            html_parts.append(f'<p>{display_text}</p>\n')
            p_count += 1
            after_heading = False

        prev_was_heading = is_heading

    # Close any open blockquote
    if in_blockquote:
        html_parts.append('</blockquote>\n')
    # EB-348: Close any open pre block
    if in_pre_block:
        html_parts.append('</pre>\n')
    # Close any open footnotes block
    if in_footnotes:
        html_parts.append('</div>\n')

    html_parts.append('</body></html>\n')

    if picture_titles_added:
        log(f"  Picture-titled chapters: {picture_titles_added} heading(s) taken from their bookmarks")
    log(f"  HTML formatting: {h1_count} h1, {h2_count} h2, {h3_count} h3, "
        f"{bq_count} blockquote, {attr_count} attribution, {p_count} p"
        + (f", {pre_count} pre" if pre_count else "")
        + (f", {footnote_rendered} footnotes" if footnote_rendered else ""))
    if toc_skipped:
        log(f"  TOC entries skipped: {toc_skipped}")
    if running_header_skipped:
        log(f"  Running headers skipped: {running_header_skipped}")
    if heading_dedup_skipped:
        log(f"  Duplicate headings demoted to <p>: {heading_dedup_skipped}")
    # Emit any remaining images from the last page
    if page_images and current_page in page_images:
        for img in page_images[current_page]:
            html_parts.append(f'<div class="book-image"><img src="{img["path"]}" alt="" /></div>\n')
            _images_emitted += 1
    if _images_emitted > 0:
        log(f"  Images embedded: {_images_emitted}")

    html = ''.join(html_parts)

    # ── Heading explosion guard ─────────────────────────────────────
    # Commentary-format books (Ezekiel II, etc.) can have hundreds of bold
    # sub-section headings at a font size above body. If h1 count far exceeds
    # what's reasonable for the page count, demote all font-cluster h1s to h3.
    # Bookmark-matched headings (already handled above) are never demoted.
    # Threshold: more than 1 h1 per 3 pages, with a floor of 50.
    _max_page = max((p.get('page_number', 0) for p in para_dicts), default=0)
    _h1_cap = max(50, _max_page // 3)
    if h1_count > _h1_cap:
        log(f"  [WARN] Heading explosion: {h1_count} h1 tags for {_max_page} pages "
            f"(cap {_h1_cap}) — demoting font-cluster h1 → h3")
        # Demote all h1 to h3, EXCEPT 'Front Matter' synthetic heading
        def _demote_h1(m):
            content = m.group(1)
            text = re.sub(r'<[^>]+>', '', content).strip()
            if text.lower() == 'front matter':
                return m.group(0)
            return f'<h3>{content}</h3>'
        html = re.sub(r'<h1>(.*?)</h1>', _demote_h1, html)
        _new_h1 = len(re.findall(r'<h1>', html))
        _new_h3 = len(re.findall(r'<h3>', html))
        h1_count = _new_h1
        h3_count = _new_h3
        log(f"  After demotion: {_new_h1} h1, {h2_count} h2, {_new_h3} h3")

    # ── Zero-heading fallback: bookmark-driven heading promotion ──────
    # If the main detection produced zero h1/h2 headings but we have bookmarks
    # with page numbers, do a post-pass to inject headings from bookmarks.
    # This catches books where text matching fails due to font-size gating,
    # spaced text, ALL-CAPS mismatches, or other normalization gaps.
    if h1_count == 0 and h2_count == 0 and bm_page_level:
        log(f"  Zero headings detected with {len(bm_page_level)} bookmark pages — running fallback promotion")
        _fallback_h1 = 0
        _fallback_h2 = 0
        for pg in sorted(bm_page_level):
            bm_lvl, bm_title = bm_page_level[pg]
            anchor = f'<a id="page_{pg}"></a>'
            if anchor not in html:
                continue
            # Find the first <p> tag after this page anchor
            anchor_pos = html.find(anchor)
            if anchor_pos < 0:
                continue
            # EB-448: a title that stands on the page is the heading, and nothing is overwritten.
            _page_end = html.find('<a id="page_', anchor_pos + len(anchor))
            _page_end = _page_end if _page_end > 0 else len(html)
            _printed_title = next((m for m in re.finditer(r'<h3>(.*?)</h3>', html[anchor_pos:_page_end], re.DOTALL)
                                   if _title_letters(m.group(1)) == _title_letters(bm_title) != ''), None)
            if _printed_title:
                htag = 'h1' if bm_lvl == 1 else 'h2'
                html = (html[:anchor_pos + _printed_title.start()] + f'<{htag}>{_printed_title.group(1)}</{htag}>'
                        + html[anchor_pos + _printed_title.end():])
                if bm_lvl == 1:
                    _fallback_h1 += 1
                else:
                    _fallback_h2 += 1
                continue
            # Search for the first <p> or <p class="..."> after the anchor
            p_match = re.search(r'<p(?:\s[^>]*)?>(.+?)</p>', html[anchor_pos:anchor_pos + 2000])
            if not p_match:
                continue
            p_text = re.sub(r'<[^>]+>', '', p_match.group(1)).strip()
            # Skip if it looks like body text (too long) or a page number
            if len(p_text) > 150 or len(p_text) < 2:
                continue
            if re.match(r'^\d{1,4}$', p_text):
                continue
            # Determine heading tag from bookmark level
            htag = 'h1' if bm_lvl == 1 else 'h2'
            # Use the bookmark title (often cleaner than the extracted text)
            heading_text = bm_title
            heading_html = f'<{htag}>{heading_text}</{htag}>'
            # Replace the <p> with the heading
            old_p = p_match.group(0)
            # EB-435: a sentence is never replaced by a title. The first <p> after the anchor is only a guess at the
            # title's place, and with code in <pre> (it was <p> before) the guess can be the prose that follows a
            # listing: the heading then goes in front of it and the sentence stays.
            _is_sentence = len(p_text.split()) > 6 and p_text[-1:] in '.!?;:,'
            _new_html = (heading_html + '\n' + old_p) if _is_sentence else heading_html
            html = html.replace(anchor + '\n' + old_p, anchor + '\n' + _new_html, 1)
            if not html.count(heading_html):
                # If the anchor and <p> aren't on adjacent lines, try without newline
                html = html.replace(old_p, _new_html, 1)
            if bm_lvl == 1:
                _fallback_h1 += 1
            else:
                _fallback_h2 += 1
        h1_count += _fallback_h1
        h2_count += _fallback_h2
        log(f"  Fallback promotion: {_fallback_h1} h1, {_fallback_h2} h2 from bookmarks")

    # ── Heading hierarchy normalization ────────────────────────────
    # Safety net: if ALL h1/h2 headings are backmatter labels and h3 headings
    # contain chapter patterns, the hierarchy is inverted. Swap them.
    h1_texts = re.findall(r'<h1>(.*?)</h1>', html)
    h2_texts = re.findall(r'<h2>(.*?)</h2>', html)
    h3_texts = re.findall(r'<h3>(.*?)</h3>', html)

    _h1h2_plain = [re.sub(r'<[^>]+>', '', t).strip().lower()
                   for t in h1_texts + h2_texts]
    _h3_plain = [re.sub(r'<[^>]+>', '', t).strip() for t in h3_texts]

    _h1h2_all_backmatter = (
        bool(_h1h2_plain)
        and all(t in back_matter_labels for t in _h1h2_plain)
    )
    _h3_chapter_pattern = re.compile(
        r'^(chapter|part|\d+[\.\)])\s', re.IGNORECASE
    )
    _h3_has_chapters = any(_h3_chapter_pattern.match(t) for t in _h3_plain)

    if _h1h2_all_backmatter and _h3_has_chapters and len(_h3_plain) >= 3:
        log(f"  Heading hierarchy inversion detected: "
            f"{len(h1_texts)} h1 + {len(h2_texts)} h2 are all backmatter, "
            f"but {len(_h3_plain)} h3 headings contain chapter patterns")
        log(f"  Promoting chapter h3 -> h2, demoting backmatter h1/h2 -> h3")

        # Step 1: temporarily mark backmatter h1/h2 as h4 (placeholder)
        for bm_label in back_matter_labels:
            html = re.sub(
                rf'<h1>([^<]*(?:{re.escape(bm_label)})[^<]*)</h1>',
                r'<h4>\1</h4>', html, flags=re.IGNORECASE
            )
            html = re.sub(
                rf'<h2>([^<]*(?:{re.escape(bm_label)})[^<]*)</h2>',
                r'<h4>\1</h4>', html, flags=re.IGNORECASE
            )
        # Step 2: promote h3 chapters -> h2
        html = re.sub(
            r'<h3>((?:Chapter|Part|\d+[\.\)])\s[^<]*)</h3>',
            r'<h2>\1</h2>', html, flags=re.IGNORECASE
        )
        # Step 3: convert placeholder h4 -> h3
        html = html.replace('<h4>', '<h3>').replace('</h4>', '</h3>')

        _h2_after = len(re.findall(r'<h2>', html))
        log(f"  Hierarchy fix complete: now {_h2_after} h2 chapter headings")

    # ── FIX 6: Bookmark whitelist reconciliation ────────────────────
    # When a book has 5+ descriptive bookmarks, they define the authoritative TOC.
    # WHITELIST: only bookmark-matched text can be h1. Everything else → h3.
    # This prevents page numbers, footnote refs, running headers, and other
    # font-size-classified garbage from appearing in the Kindle TOC.
    _generic_bm = re.compile(
        r'^(chapter|part|section)\s+'
        r'([\dIVXLCivxlc]+|one|two|three|four|five|six|seven|eight|nine|ten|'
        r'eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|'
        r'nineteen|twenty)\s*$', re.IGNORECASE)
    _generic_count = sum(1 for bm in bookmarks if _generic_bm.match(bm['title'].strip()))
    _content_bms = [bm for bm in bookmarks
                    if not bm.get('front_matter') and not bm.get('back_matter')]
    _has_descriptive_bms = _generic_count < len(_content_bms) * 0.5 if _content_bms else True
    # Determine if book has a real Part hierarchy: 2+ L1 content bookmarks
    # that aren't single items like "Conclusion" or "About this book".
    _l1_content_bms = [bm for bm in bookmarks
                       if bm.get('level') == 1
                       and not bm.get('front_matter')
                       and not bm.get('back_matter')]
    _has_part_hierarchy = len(_l1_content_bms) >= 2

    if len(bookmarks) >= 5 and _has_descriptive_bms:
        # WHITELIST PASS: every h1/h2 must match a bookmark to stay.
        # Non-bookmark matches → h3 (visible but not in TOC).
        # Heading level respects bookmark structure:
        #   - Part hierarchy: L1 bookmarks → h1, L2 bookmarks → h2
        #   - No Part hierarchy: back-matter L1 → h1, everything else → h2
        wl_demoted = 0
        wl_kept = 0
        def _whitelist_h1h2(m):
            nonlocal wl_demoted, wl_kept
            tag = m.group(1)   # 'h1' or 'h2'
            content = m.group(2)
            text = re.sub(r'<[^>]+>', '', content).strip()
            # Always keep synthetic "Front Matter" heading
            if text.lower() == 'front matter':
                return m.group(0)
            bm_level = _match_bookmark(text)
            if bm_level is not None:
                bm_norm_check = re.sub(r'\s+', ' ', _strip_accents(text.strip().lower()))
                wl_kept += 1
                # Front-matter bookmarks → h2 (grouped under synthetic Front Matter)
                if bm_norm_check in bm_front_matter:
                    return f'<h2>{content}</h2>'
                # Back-matter bookmarks (Notes, Bibliography, Index) → h1
                if bm_norm_check in bm_back_matter:
                    return f'<h1>{content}</h1>'
                # Content bookmarks: respect hierarchy
                if _has_part_hierarchy and bm_level == 1:
                    return f'<h1>{content}</h1>'
                else:
                    return f'<h2>{content}</h2>'
            else:
                wl_demoted += 1
                return f'<h3>{content}</h3>'

        html = re.sub(r'<(h[12])>(.*?)</\1>', _whitelist_h1h2, html)
        if wl_demoted:
            log(f"  FIX 6: Whitelist demoted {wl_demoted} non-bookmark h1/h2 → h3")
        if wl_kept:
            log(f"  FIX 6: Whitelist kept {wl_kept} bookmark-matched headings"
                f" ({'h1+h2 (Part hierarchy)' if _has_part_hierarchy else 'h2 (flat)'})")

        # RESCUE PASS: promote any h3 that matches a non-front-matter bookmark.
        # This catches bookmark-matched headings that font-size classified as h3.
        rescued = 0
        def _rescue_h3(m_h3):
            nonlocal rescued
            h3_text = re.sub(r'<[^>]+>', '', m_h3.group(1)).strip()
            bm_level = _match_bookmark(h3_text)
            if bm_level is not None:
                bm_norm_check = re.sub(r'\s+', ' ', _strip_accents(h3_text.strip().lower()))
                if bm_norm_check in bm_front_matter:
                    return m_h3.group(0)  # front matter stays h3 (FIX 5 handles it)
                # Back-matter → h1
                if bm_norm_check in bm_back_matter:
                    rescued += 1
                    log(f"  FIX 6: Rescued h3→h1 (back-matter bookmark): '{h3_text[:70]}'")
                    return f'<h1>{m_h3.group(1)}</h1>'
                # Content: h1 only if Part hierarchy + L1, else h2
                if _has_part_hierarchy and bm_level == 1:
                    rescued += 1
                    log(f"  FIX 6: Rescued h3→h1 (L1 bookmark): '{h3_text[:70]}'")
                    return f'<h1>{m_h3.group(1)}</h1>'
                else:
                    rescued += 1
                    log(f"  FIX 6: Rescued h3→h2 (bookmark): '{h3_text[:70]}'")
                    return f'<h2>{m_h3.group(1)}</h2>'
            return m_h3.group(0)

        html = re.sub(r'<h3>(.*?)</h3>', _rescue_h3, html)
        if rescued:
            log(f"  FIX 6: Rescued {rescued} h3(s) (unmatched bookmarks)")

    # ── FIX 9: Chapter heading promotion for bookmark-less PDFs ─────────
    # When a book has no bookmarks (or < 5), the pipeline can't distinguish
    # chapter headings from sub-section headings — everything is h3.
    # Promote "CHAPTER X" / "APPENDIX X" h3 tags to h2, and also promote the
    # ALL-CAPS short title that immediately follows as a chapter heading group.
    if len(bookmarks) < 5:
        _chapter_pattern = re.compile(
            r'(?i)^(CHAPTER|APPENDIX)\s+([IVXLCDM\d]+)\s*$')
        # Find all h3 tags and their positions
        _h3_matches = list(re.finditer(r'<h3>(.*?)</h3>', html))
        _promote_positions = set()  # positions of h3 tags to promote to h2
        for idx, m in enumerate(_h3_matches):
            h3_text = re.sub(r'<[^>]+>', '', m.group(1)).strip()
            if _chapter_pattern.match(h3_text):
                _promote_positions.add(m.start())
                # Check if the next h3 is an ALL-CAPS short title (chapter title)
                if idx + 1 < len(_h3_matches):
                    next_m = _h3_matches[idx + 1]
                    next_text = re.sub(r'<[^>]+>', '', next_m.group(1)).strip()
                    # Must be short, ALL-CAPS (or mostly), and immediately follow
                    # (no body <p> paragraphs between them)
                    between = html[m.end():next_m.start()]
                    has_body_between = bool(re.search(r'<p>[^<]{20,}</p>', between))
                    if (len(next_text) < 80
                            and next_text == next_text.upper()
                            and not has_body_between):
                        _promote_positions.add(next_m.start())

        if _promote_positions:
            def _promote_chapter_h3(m):
                if m.start() in _promote_positions:
                    return f'<h2>{m.group(1)}</h2>'
                return m.group(0)
            html = re.sub(r'<h3>(.*?)</h3>', _promote_chapter_h3, html)
            log(f"  FIX 9: Promoted {len(_promote_positions)} chapter-level h3(s) to h2")

    # ── FIX 7: Post-reconciliation heading deduplication ────────────────
    # After all whitelist/rescue passes, scan h1/h2 tags for duplicates.
    # Same normalized text within 50 pages → running header duplicate → demote to <p>.
    # Same text > 50 pages apart → legitimate (e.g., "Interlude" between parts) → keep both.
    # Normalize: lowercase, strip leading chapter numbers, normalize all quotes to straight.
    def _normalize_heading_for_dedup(text):
        """Normalize heading text for deduplication comparison."""
        t = re.sub(r'<[^>]+>', '', text).strip().lower()
        # Normalize all quote characters to straight double
        t = t.replace('\u201c', '"').replace('\u201d', '"')
        t = t.replace('\u2018', '"').replace('\u2019', '"')
        t = t.replace("'", '"')
        # Strip leading chapter number: "5. The Turning Point" → "the turning point"
        t = re.sub(r'^\d+[\.\):]?\s*', '', t).strip()
        # Strip leading/trailing quote characters (catches OCR missing open/close quote)
        t = t.strip('"')
        # Collapse whitespace
        t = re.sub(r'\s+', ' ', t)
        return t

    # Build list of (position, page_num, tag, content, match_obj) for all h1/h2
    _dedup_entries = []
    _current_dedup_page = 1
    for m in re.finditer(r'<a id="page_(\d+)"></a>|<(h[12])>(.*?)</\2>', html):
        if m.group(1):  # page anchor
            _current_dedup_page = int(m.group(1))
        elif m.group(2):  # heading
            _dedup_entries.append({
                'pos': m.start(), 'page': _current_dedup_page,
                'tag': m.group(2), 'content': m.group(3),
                'norm': _normalize_heading_for_dedup(m.group(3)),
                'full': m.group(0)
            })

    # Find duplicates: for each normalized text, keep first occurrence,
    # demote subsequent ones within 50 pages to <p>
    _dedup_seen = {}  # norm_text → page of first occurrence
    _dedup_remove = set()  # positions to demote
    # EB-476: the title that a running header repeats is the copy to keep, not the first one: Fate of Empires names
    # its essays on the title page too, and their own titles were demoted.
    _titles = ({(page, _normalize_heading_for_dedup(text)) for page, text in header_title_headings}
               & {(entry['page'], entry['norm']) for entry in _dedup_entries})
    for entry in _dedup_entries:
        norm = entry['norm']
        if not norm or (entry['page'], norm) in _titles:
            continue
        if any(norm == title and abs(entry['page'] - page) <= 50 for page, title in _titles):
            _dedup_remove.add(entry['pos'])
        elif norm in _dedup_seen:
            first_page = _dedup_seen[norm]
            if abs(entry['page'] - first_page) <= 50:
                _dedup_remove.add(entry['pos'])
            # else: > 50 pages apart, legitimate — don't update first_page
            # so future duplicates are compared against the original
        else:
            _dedup_seen[norm] = entry['page']

    if _dedup_remove:
        def _dedup_heading(m):
            if m.start() in _dedup_remove:
                content = m.group(2)
                return f'<p>{content}</p>'
            return m.group(0)
        html = re.sub(r'<(h[12])>(.*?)</\1>', _dedup_heading, html)
        log(f"  FIX 7: Deduplicated {len(_dedup_remove)} heading(s) (same text within 50 pages)")

    # ── FIX 8: Strip standalone page numbers ────────────────────────
    # Remove <p> elements that contain only a bare number (1-4 digits),
    # optionally with whitespace. These are extracted printed page numbers.
    # Don't touch numbers inside headings, footnotes, or longer paragraphs.
    _page_num_pattern = re.compile(r'<p>\s*\d{1,4}\s*</p>\n?')
    _page_num_count = len(_page_num_pattern.findall(html))
    if _page_num_count > 0:
        html = _page_num_pattern.sub('', html)
        log(f"  FIX 8: Stripped {_page_num_count} standalone page number paragraph(s)")
    _column_numbers = html.count(_COLUMN_NUMBER_KEPT)
    if _column_numbers:
        html = html.replace(_COLUMN_NUMBER_KEPT, '')
        log(f"  Lone numbers inside a column kept (EB-387): {_column_numbers}")

    # FIX 5: Insert synthetic Front Matter h1 for pre-Part h2s.
    # A title of the back matter is no part of the book either (EB-495: "Subject Index").
    _back_titles = {_title_letters(t) for t in back_matter_titles.values()}
    has_part_h1 = any(_title_letters(m.group(1)) not in _back_titles for m in re.finditer(
        r'<h1>(?!(?:CONTENTS|Contents|Front Matter|NOTES|Notes|BIBLIOGRAPHY'
        r'|Bibliography|INDEX|Index|Epilogue|Further reading|Further Reading'
        r'|FURTHER READING|References|REFERENCES|Glossary|GLOSSARY'
        r'|Appendix|APPENDIX|Abbreviation|ABBREVIATION|Table of Contents))(.*?)</h1>', html, re.DOTALL))
    if has_part_h1:
        # Check if an h2 appears before the first real h1
        first_h1 = re.search(r'<h1>', html)
        first_h2 = re.search(r'<h2>(.*?)</h2>', html)
        if first_h1 and first_h2 and first_h2.start() < first_h1.start():
            # Don't insert Front Matter if the first h2 is just the book subtitle
            # (appears very close before the title h1 and is in ALL CAPS)
            gap = first_h1.start() - first_h2.end()
            h2_text = first_h2.group(1).strip()
            if gap < 300 and h2_text == h2_text.upper() and len(h2_text) < 80:
                log(f"  FIX 5: Skipped — first h2 '{h2_text[:50]}' appears to be subtitle (gap={gap})")
            else:
                # Demote the CONTENTS h1 to styled paragraph if present
                html = re.sub(
                    r'<h1>(CONTENTS|Contents)</h1>',
                    r'<p style="font-size:1.4em;text-align:center;margin:2em 0;"><b>\1</b></p>',
                    html)
                # Insert Front Matter h1 before the first h2
                html = html.replace(first_h2.group(), '<h1>Front Matter</h1>\n' + first_h2.group(), 1)
                h1_count += 1
                log(f"  FIX 5: Inserted Front Matter h1 (pre-Part h2s need parent)")

    # Capitalize first letter of first paragraph after chapter headings
    # (drop-cap extraction artifact: pdfminer loses the large initial letter)
    html = re.sub(
        r'(</h[12]>\s*\n<p>)([a-z])',
        lambda m: m.group(1) + m.group(2).upper(),
        html)

    # Add heading anchor IDs (final pass — after all heading level adjustments)
    html, heading_registry = _inject_heading_ids(html, log)

    return html, heading_registry


def clean_and_join(raw_text, log):
    """Fix hyphens, rejoin wrapped lines into flowing paragraphs."""
    log("  Fixing hyphenated line breaks...")

    text = raw_text.replace("\xa0", " ")  # non-breaking spaces

    # Soft hyphen line break -- common in scanned books
    text = re.sub(r"\u00ac\s*\n\s*", "", text)

    # Regular hyphenated line breaks: "word-\nword" -> "wordword"
    text = re.sub(r"(\w)-\s*\n(\w)", r"\1\2", text)

    lines = text.split("\n")

    # Measure typical body-line length for paragraph detection
    body_lens = [len(l) for l in lines if 30 < len(l.strip()) < 130]
    median_len = statistics.median(body_lens) if body_lens else 65
    short_threshold = median_len * 0.72
    log(f"  Median line length: {median_len:.0f} chars  |  Short threshold: {short_threshold:.0f}")

    # Words that signal mid-sentence continuation when they end a line
    _CONTINUATION_WORDS = {
        'a', 'an', 'the', 'of', 'in', 'to', 'for', 'and', 'or', 'but',
        'by', 'with', 'at', 'on', 'as', 'that', 'which', 'from', 'into',
        'is', 'was', 'are', 'were', 'be', 'been', 'being', 'has', 'had',
        'have', 'not', 'no', 'this', 'these', 'those', 'than', 'who',
        'whom', 'whose', 'its', 'their', 'his', 'her', 'our', 'your',
        'about', 'between', 'through', 'during', 'before', 'after',
        'above', 'below', 'under', 'over', 'against', 'among', 'upon',
    }

    output_lines = []
    heading_count = 0
    for line in lines:
        stripped = line.strip()

        # Blank lines in the source text are explicit paragraph breaks
        if not stripped:
            output_lines.append("")
            continue

        # Preserve page markers for bookmark mapping — always standalone
        if re.match(r'^<<PAGE:\d+>>$', stripped):
            output_lines.append("")    # break before marker
            output_lines.append(stripped)
            output_lines.append("")    # break after marker
            continue

        # Strip lone page numbers (2-3 digits only).
        # Single-digit numbers are too ambiguous (chapter refs, list items)
        # and get caught by the short-fragment filter later anyway.
        if re.match(r"^\d{2,3}$", stripped):
            continue

        # Preserve structural headings as standalone paragraphs
        if _looks_like_heading(stripped):
            output_lines.append(stripped)
            output_lines.append("")  # paragraph break
            heading_count += 1
            continue

        ends_sentence = bool(re.search(r"[.!?][\"'\u201d\u2019)}\]]*\s*$", stripped))
        is_short = len(stripped) < short_threshold

        # Check for continuation signals — line clearly continues on next line
        last_word = stripped.split()[-1].lower().rstrip('.,;:') if stripped.split() else ''
        ends_with_continuation = (
            last_word in _CONTINUATION_WORDS
            or stripped.endswith(',')
            or stripped.endswith(';')
            or stripped.endswith(':')
            or stripped.endswith('(')
            or stripped.endswith('\u2014')  # em-dash
            or stripped.endswith('\u2013')  # en-dash
        )

        # Paragraph break logic:
        # 1. Lines ending with continuation words/punctuation are NEVER breaks
        # 2. Short lines are breaks ONLY if they end with terminal punctuation
        #    (short lines without terminal punct are style fragments from pypdf)
        # 3. Medium lines (< 92% of median) that end a sentence are breaks
        # 4. Everything else is a continuation (join to next line)
        if ends_with_continuation:
            output_lines.append(stripped + " ")
        elif is_short and ends_sentence:
            output_lines.append(stripped)
            output_lines.append("")          # paragraph break
        elif is_short and not ends_sentence:
            # Short line without terminal punctuation — likely a style fragment
            # or the last short word before a font change. Join it.
            output_lines.append(stripped + " ")
        elif ends_sentence and len(stripped) < median_len * 0.92:
            output_lines.append(stripped)
            output_lines.append("")          # paragraph break
        else:
            output_lines.append(stripped + " ")

    if heading_count:
        log(f"  Preserved {heading_count} heading-like lines")

    # Merge into paragraphs
    paragraphs = []
    current = []
    for ol in output_lines:
        if ol == "":
            if current:
                paragraphs.append("".join(current).strip())
                current = []
        else:
            current.append(ol)
    if current:
        paragraphs.append("".join(current).strip())

    # Drop very short artifact fragments (< 4 words), but protect:
    # - <<PAGE:N>> markers
    # - Short lines immediately AFTER a page marker (chapter title fragments)
    filtered = []
    for i, p in enumerate(paragraphs):
        if re.match(r'^<<PAGE:\d+>>$', p.strip()):
            filtered.append(p)
            continue
        if len(p.split()) >= 4:
            filtered.append(p)
            continue
        # Protect short lines that follow a page marker — these are chapter titles
        # (e.g., "Genesis before Darwin", "Why Scripture Needed Liberating")
        if i > 0 and re.match(r'^<<PAGE:\d+>>$', paragraphs[i - 1].strip()):
            filtered.append(p)
            continue
        # Also protect short lines within 8 paragraphs of a page marker.
        # Chapter title pages have: marker → number → title1 → title2 → subtitle → author → body
        # That's 6-7 short fragments. Window of 8 covers the full pattern.
        if any(re.match(r'^<<PAGE:\d+>>$', paragraphs[j].strip())
               for j in range(max(0, i - 8), i)):
            filtered.append(p)
            continue
        # Drop the artifact
    paragraphs = filtered

    # Post-processing: merge false paragraph breaks
    # If a paragraph starts with a lowercase letter or closing punctuation,
    # it's almost certainly a continuation of the previous paragraph.
    # But NEVER merge into or across <<PAGE:N>> markers or title fragments after them.
    merged = []
    for p in paragraphs:
        # Continuation signals: starts with lowercase, closing paren/bracket,
        # or a comma/semicolon (styled text fragments)
        is_continuation = (
            merged and p and (
                p[0].islower()
                or p[0] in ')]\u201d\u2019'  # closing parens, brackets, quotes
                or (p[0] == ',' or p[0] == ';')  # comma/semicolon fragments
            )
        )
        if not is_continuation:
            merged.append(p)
            continue

        # Find the actual previous content paragraph (skip past page markers)
        prev_idx = len(merged) - 1
        while prev_idx >= 0 and re.match(r'^<<PAGE:\d+>>$', merged[prev_idx].strip()):
            prev_idx -= 1

        if prev_idx < 0:
            merged.append(p)
            continue

        # Don't merge short fragments near page markers — these are likely
        # title/subtitle elements on chapter title pages.
        # But longer paragraphs (40+ chars) starting lowercase are body text
        # continuations that should ALWAYS be merged, even near page markers.
        if len(p) < 40:
            near_marker = any(re.match(r'^<<PAGE:\d+>>$', merged[j].strip())
                              for j in range(max(0, len(merged) - 8), len(merged)))
            if near_marker:
                merged.append(p)
                continue

        merged[prev_idx] = merged[prev_idx].rstrip() + " " + p

    before = len(paragraphs)
    paragraphs = merged
    if before != len(paragraphs):
        log(f"  Merged {before - len(paragraphs)} false paragraph breaks")

    log(f"  Built {len(paragraphs):,} paragraphs")
    return paragraphs


# Back-matter keywords
BACK_MATTER_PATTERNS = re.compile(
    r"^(notes?|endnotes?|footnotes?|bibliography|references?|index|"
    r"works\s+cited|further\s+reading|selected\s+bibliography|"
    r"acknowledgements?|appendix|abbreviations?)$",
    re.IGNORECASE,
)

# Front-matter skip patterns (title page, TOC, copyright)
FRONT_MATTER_PATTERNS = re.compile(
    r"(all rights reserved|printed in|library of congress|"
    r"isbn|copyright|published by|digitized by|"
    r"table of contents|contents\b|translator'?s? note)",
    re.IGNORECASE,
)

# Scholarly/footnote indicator words used to reject numbered footnotes
# that would otherwise match the "1. Title" chapter heading pattern.
# E.g. "8. LXX reads 'to all the house of Israel.'" is a footnote, not a chapter.
_FOOTNOTE_INDICATORS = (
    'LXX', 'MT', 'BHS', 'Cf.', 'cf.', 'See ', 'see ', 'Note ', 'note ',
    'Thus ', 'Read ', 'reads ', 'Greenberg', 'Zimmerli', 'NRSV', 'HALOT',
    'BDB', 'GKC', 'RSV', 'NIV', 'NASB', 'ESV', 'TDOT', 'ANET', 'ABD',
    'AHW', 'CAD', 'DNWSI',
)


def is_heading_candidate(para):
    """Return True if a paragraph looks like a chapter/section heading."""
    stripped = para.strip()
    words = stripped.split()
    n = len(words)

    if n < 1 or n > 20:
        return False
    # Must start with a capital letter or digit (numbered chapters)
    if not (stripped[0].isupper() or stripped[0].isdigit()):
        return False
    # Reject if it ends with a weak trailing word (mid-sentence fragment)
    if words[-1].lower() in {"a","an","the","of","in","to","for","and","or","but","by","with","at","was","is","are","were","has","had"}:
        return False
    # Reject page-number suffixed headings like "A Hundred Years After 293"
    # but allow them if preceded by a comma (TOC-style "Title, 293")
    if re.search(r"[^,]\s\d{1,4}$", stripped):
        return False
    # Title-case ratio check (relax for numbered headings)
    alpha_words = [w for w in words if w[0].isalpha()]
    if alpha_words:
        upper_ratio = sum(1 for w in alpha_words if w[0].isupper()) / len(alpha_words)
        if upper_ratio < 0.40:
            return False
    return True


def is_strong_chapter_heading(para):
    """
    Stronger signal: paragraph IS a standalone chapter/section label.
    Matches:
      - "Chapter 1", "Part II: Title", "Prologue", "Appendix A"
      - Numbered entries: "1. Title", "12. Title"
      - Roman numerals: "I. Title", "XIV. Title"
    """
    stripped = para.strip()
    if len(stripped.split()) > 20:
        return False
    # Traditional chapter/part/section keywords
    if re.match(
        r"^(chapter|part|section|prologue|epilogue|preface|introduction|"
        r"foreword|afterword|conclusion|appendix|excursus)\b",
        stripped, re.IGNORECASE
    ):
        return True
    # Numbered heading: "1. Title" or "12. Title"
    # Require: max 2 digits (no book has 100+ chapters), period after number,
    # and at least 3 words total (to exclude footnote refs like "246 C. Ar. 1. 3.")
    m = re.match(r"^(\d{1,2})\.\s*[A-Z]", stripped)
    if m and len(stripped.split()) >= 3:
        # Reject if it looks like a citation: contains dots/numbers after the title start
        # e.g., "95 Alexander, Ep. Alex. 47." vs "1. Points of Departure"
        rest = stripped[m.end()-1:]  # text after the number
        # Real chapter titles don't have multiple periods in them
        if rest.count('.') <= 2:
            # Reject numbered footnotes containing scholarly indicator words.
            # E.g. "8. LXX reads..." or "19. Note the cynicism..." are footnotes;
            # "2. Yahweh's Design for Israel (28:24-26)" is a real chapter heading.
            if any(ind in rest for ind in _FOOTNOTE_INDICATORS):
                return False
            return True
    # Roman numeral heading: "I. Title", "XIV. Title"
    # Require period and at least 3 words to avoid running header fragments
    # like "I.  A CONTROVERSY" or "II.  OF PRO-NICENE THEOLOGY"
    if re.match(r"^[IVXLC]+\.\s+[A-Z]", stripped) and len(stripped.split()) >= 4:
        return True
    return False


def is_part_heading(para):
    """Detect Part-level (top-level) headings like 'Part I: Title'."""
    stripped = para.strip()
    if len(stripped.split()) > 15:
        return False
    return bool(re.match(
        r"^part\s+[IVXLC\d]+",
        stripped, re.IGNORECASE
    ))


def detect_front_matter_end(paragraphs, log):
    """
    Find the index where real prose begins.
    Strategy: skip until we find the first long paragraph (> 60 words)
    that does NOT look like front-matter boilerplate.
    We also require we're past any obvious TOC / copyright block.
    """
    for i, p in enumerate(paragraphs):
        words = p.split()
        if len(words) < 50:
            continue
        # Check the surrounding context (last few paras) for TOC/copyright signals
        context = " ".join(paragraphs[max(0, i-5):i])
        if FRONT_MATTER_PATTERNS.search(context):
            continue
        # If we're > para 5 and hit a long paragraph without TOC context -> body start
        if i > 3:
            log(f"  Body text starts at paragraph {i}")
            return i
    log("  Could not auto-detect front matter end -- using paragraph 0")
    return 0


def detect_back_matter_start(paragraphs, log):
    """
    Find the index where back matter (Notes, Bibliography, Index) begins.
    Look for standalone short paragraphs matching known back-matter keywords,
    followed by content that looks like footnotes/references (short, numbered).
    """
    n = len(paragraphs)
    # Only search the final 40% of the book
    search_start = int(n * 0.60)

    for i in range(search_start, n):
        p = paragraphs[i].strip()
        if BACK_MATTER_PATTERNS.match(p):
            # Confirm: check that the next several paragraphs are short/reference-like
            lookahead = paragraphs[i+1:i+8]
            short_count = sum(1 for x in lookahead if len(x.split()) < 25)
            if short_count >= 4:
                log(f"  Back matter starts at paragraph {i} -- '{p}'")
                return i

    # Fallback: look for dense footnote-like content (many short paras with digits)
    for i in range(search_start, n - 10):
        window = paragraphs[i:i+10]
        short = sum(1 for p in window if len(p.split()) < 20)
        numbered = sum(1 for p in window if re.match(r"^\d{1,3}[\.\s]", p.strip()))
        if short >= 8 and numbered >= 3:
            log(f"  Back matter (footnote block) detected at paragraph {i}")
            return i

    log("  No back matter detected -- keeping full text")
    return n


def detect_toc_section(paragraphs, log):
    """Detect the printed Table of Contents section and return the index range.

    Returns a set of paragraph indices that belong to the printed TOC.
    These should be skipped by chapter detection to avoid false headings.

    Detection: find a "Contents" heading, then mark all subsequent short
    paragraphs until the first long prose paragraph (50+ words).
    """
    toc_indices = set()
    toc_start = None

    # Find the "Contents" heading
    for i, p in enumerate(paragraphs[:100]):  # only check first 100 paragraphs
        stripped = p.strip()
        stripped_lower = stripped.lower()
        # Exact matches
        if stripped_lower in ('contents', 'table of contents', 'detailed contents',
                       'brief contents', 'contents in detail'):
            toc_start = i
            break
        # Starts with "Contents" (e.g., "Contents xv", "Contents Abbreviations xv")
        if re.match(r'^(table of )?contents\b', stripped_lower):
            toc_start = i
            break
        # Also detect TOC by structure: a cluster of short paragraphs with trailing
        # page numbers, preceded by a heading-like paragraph
        # Look for 5+ consecutive short paragraphs with trailing numbers
        if i < 50 and len(stripped.split()) < 15 and re.search(r'\d{1,3}\s*$', stripped):
            # Check if next 5 paragraphs also look like TOC entries
            lookahead = paragraphs[i:i+8]
            toc_like = sum(1 for p2 in lookahead
                          if len(p2.split()) < 15 and re.search(r'\d{1,3}\s*$', p2.strip()))
            if toc_like >= 5:
                toc_start = i
                log(f"  Printed TOC detected by structure at paragraph {i}")
                break

    if toc_start is None:
        return set()

    log(f"  Printed TOC detected starting at paragraph {toc_start}")
    toc_indices.add(toc_start)

    # Walk forward from Contents heading -- mark short paragraphs as TOC entries
    # Stop when we hit a long prose paragraph (body text)
    consecutive_short = 0
    for i in range(toc_start + 1, min(len(paragraphs), toc_start + 300)):
        p = paragraphs[i].strip()
        words = p.split()
        word_count = len(words)

        # Long paragraph = body text, stop
        if word_count >= 50:
            break

        # "This page intentionally left blank" -- skip but don't break
        if 'intentionally left blank' in p.lower():
            toc_indices.add(i)
            continue

        # Short paragraph -- likely a TOC entry
        if word_count < 20:
            toc_indices.add(i)
            consecutive_short += 1
            continue

        # Medium paragraph (20-50 words) -- could be a subtitle cluster in the TOC
        # or could be the start of a preface/introduction
        # If we've seen many short paras already, keep going
        if consecutive_short >= 5 and word_count < 40:
            toc_indices.add(i)
            continue

        # Otherwise, this might be the start of body text
        break

    log(f"  Marked {len(toc_indices)} paragraphs as printed TOC (paras {toc_start}-{max(toc_indices)})")
    return toc_indices


def detect_chapters(paragraphs, log, toc_indices=None):
    """
    Identify chapter heading paragraphs.
    Returns a dict with two keys:
      'parts'    -- indices of Part-level (top) headings
      'chapters' -- indices of chapter-level headings
    For backward compatibility, also works as a flat list via detect_chapters_flat().

    Args:
        toc_indices: Set of paragraph indices that belong to the printed TOC.
                     These are skipped to avoid detecting TOC entries as chapter headings.
    """
    n = len(paragraphs)
    parts    = []
    chapters = []
    skip = toc_indices or set()

    for i, p in enumerate(paragraphs):
        if i in skip:
            continue
        stripped = p.strip()

        # Part-level headings (highest priority)
        if is_part_heading(stripped):
            parts.append(i)
            continue

        # Strong chapter markers (numbered, keyword-prefixed)
        if is_strong_chapter_heading(stripped):
            chapters.append(i)
            continue

    # If we found chapters via strong detection, validate the count
    if len(chapters) >= 2:
        # Sanity check: most books have < 40 chapters. If we found way more,
        # footnotes/citations are probably matching. Keep only numbered headings
        # with numbers that form a reasonable sequence.
        if len(chapters) > 50:
            log(f"  {len(chapters)} chapter headings detected -- likely false positives, filtering...")
            filtered = []
            seen_titles = set()

            for idx in chapters:
                p = paragraphs[idx].strip()

                # Skip long paragraphs -- real chapter titles are short
                if len(p) > 100:
                    continue

                # Skip duplicates (running headers appear many times)
                # Normalize: lowercase, collapse whitespace
                norm = re.sub(r'\s+', ' ', p.lower().strip())
                if norm in seen_titles:
                    continue
                seen_titles.add(norm)

                # Skip citation-style entries: "C. Ar. 1. 9", "C. Th. 16. 5"
                if re.match(r'^[A-Z]\.\s', p):
                    continue

                # Skip running header fragments: all caps with incomplete text
                # e.g., "1.  A CONTROVERSY", "II.  OF PRO-NICENE THEOLOGY"
                if re.match(r'^[\dIVXLC]+\.\s{2,}', p):
                    continue

                # For numbered entries (1., 2., etc.), require they look like real titles
                m = re.match(r'^(\d{1,2})\.\s', p)
                if m:
                    # Real chapter title: short, title-case, not a full sentence
                    if len(p) > 80 or p.rstrip().endswith(('.', ',', ';')):
                        continue  # too long or ends like a sentence -- not a heading
                    if int(m.group(1)) > 20:
                        continue  # chapter number too high
                    filtered.append(idx)
                    continue

                # For Roman numeral entries, require proper title
                if re.match(r'^[IVXLC]+\.\s+[A-Z]', p):
                    if len(p) > 80 or p.rstrip().endswith(('.', ',', ';')):
                        continue
                    filtered.append(idx)
                    continue

                # Keyword-based headings (Introduction, Conclusion, Epilogue, etc.)
                if re.match(r'^(chapter|part|section|prologue|epilogue|preface|introduction|foreword|afterword|conclusion|appendix|excursus)\b', p, re.IGNORECASE):
                    if len(p) > 80 or p.rstrip().endswith(('.', ',', ';')):
                        continue
                    filtered.append(idx)
                    continue

            log(f"  Filtered to {len(filtered)} likely real chapters")
            chapters = filtered

        # Content-based validation: separate TOC entries from real body headings.
        # TOC entries cluster together with almost no body text between them.
        # Real chapters have substantial prose after them.
        all_headings_sorted = sorted(parts + chapters)
        thin_headings = []     # headings with < 50 words after them (likely TOC)
        content_validated = [] # headings with real body text after them

        for idx in chapters:
            # Find the next heading after this one
            next_heading = None
            for h in all_headings_sorted:
                if h > idx:
                    next_heading = h
                    break
            if next_heading is None:
                next_heading = len(paragraphs)

            # Count words between this heading and the next
            body_words = 0
            for k in range(idx + 1, next_heading):
                if paragraphs[k] and paragraphs[k].strip():
                    body_words += len(paragraphs[k].split())

            if body_words >= 50:
                content_validated.append(idx)
            else:
                thin_headings.append(idx)

        # For thin headings in the first 300 paragraphs (TOC area), try to find
        # where that same title appears later in the body text as a paragraph.
        # This turns the printed TOC into a chapter-finding tool.
        toc_rescued = 0
        if thin_headings:
            for idx in thin_headings:
                title = paragraphs[idx].strip()
                # Normalize the title for matching
                title_norm = re.sub(r'\s+', ' ', title.lower()).strip()
                # Remove trailing page numbers that might be in the TOC entry
                title_norm = re.sub(r'\s+\d{1,3}\s*$', '', title_norm).strip()
                # Normalize numbering: "1. Title" -> "1 title", "I. Title" -> "i title"
                title_norm = re.sub(r'^(\d{1,2})\.\s*', r'\1 ', title_norm)
                title_norm = re.sub(r'^([ivxlc]+)\.\s*', r'\1 ', title_norm)

                if len(title_norm) < 5:
                    continue

                # Search for this title in body paragraphs (after the TOC area)
                search_start = max(idx + 20, 120)  # skip past front matter
                for j in range(search_start, len(paragraphs)):
                    if j in content_validated or j in parts:
                        continue
                    candidate = paragraphs[j].strip()
                    candidate_norm = re.sub(r'\s+', ' ', candidate.lower()).strip()
                    # Normalize numbering the same way
                    candidate_norm = re.sub(r'^(\d{1,2})\.\s*', r'\1 ', candidate_norm)
                    candidate_norm = re.sub(r'^([ivxlc]+)\.\s*', r'\1 ', candidate_norm)

                    # Exact or close match (also try first 80% of title for truncated headings)
                    title_prefix = title_norm[:int(len(title_norm) * 0.8)] if len(title_norm) > 10 else title_norm
                    if (candidate_norm == title_norm or
                        candidate_norm.startswith(title_norm) or
                        (len(title_prefix) > 10 and candidate_norm.startswith(title_prefix))):
                        # Verify this body occurrence has real content after it
                        next_h = None
                        for h in all_headings_sorted:
                            if h > j:
                                next_h = h
                                break
                        if next_h is None:
                            next_h = len(paragraphs)
                        bw = sum(len(paragraphs[k].split()) for k in range(j+1, min(j+20, next_h))
                                 if paragraphs[k] and paragraphs[k].strip())

                        if bw >= 30:
                            content_validated.append(j)
                            toc_rescued += 1
                            log(f"  TOC rescue: '{title[:50]}' -> body para {j}")
                            break

            log(f"  Dropped {len(thin_headings)} thin headings, rescued {toc_rescued} from body text")

        chapters = sorted(content_validated)

        if len(chapters) != len(content_validated):
            log(f"  Content validation: {len(chapters)} chapters after TOC rescue")

        log(f"  Found {len(parts)} part headings + {len(chapters)} chapter headings")
        return {'parts': parts, 'chapters': chapters}

    # Fallback: heuristic -- short title-case paras surrounded by prose
    for i in range(1, n - 1):
        p = paragraphs[i]
        if i in parts or i in skip:
            continue
        if not is_heading_candidate(p):
            continue

        prev_words = len(paragraphs[i-1].split())
        next_words = len(paragraphs[i+1].split()) if i+1 < n else 0

        if prev_words > 25 and next_words > 25:
            chapters.append(i)

    chapters = sorted(set(chapters))
    log(f"  Detected {len(parts)} part headings + {len(chapters)} chapter/section headings")
    return {'parts': parts, 'chapters': chapters}


def detect_chapters_flat(paragraphs, log, toc_indices=None):
    """Return a flat list of all heading indices (for Balabolka mode)."""
    result = detect_chapters(paragraphs, log, toc_indices=toc_indices)
    return sorted(result['parts'] + result['chapters'])


# Common heading keywords for single-word validation (lowercase)
_HEADING_KEYWORDS = {
    'chapter', 'part', 'epilogue', 'prologue', 'introduction',
    'conclusion', 'appendix', 'bibliography', 'notes', 'index',
    'preface', 'foreword', 'acknowledgments',
}
_ROMAN_NUMERAL_RE = re.compile(r'^[IVXLC]+$', re.IGNORECASE)


def validate_heading_indices(paragraphs, heading_indices, log, bookmark_indices=None):
    """
    Post-processing validation: demote false-positive headings.

    Rules:
    1. < 4 words AND ends with period/comma -> demote
    2. Starts with lowercase letter -> demote
    3. Single word not a number, Roman numeral, or common keyword -> demote
    4. Previous paragraph ends without sentence-ending punctuation -> likely continuation -> demote
       (skipped for bookmark-sourced headings — bookmarks are authoritative for position)

    Returns a new list with false positives removed.
    """
    if bookmark_indices is None:
        bookmark_indices = set()
    demoted = []
    validated = []

    for idx in heading_indices:
        if idx >= len(paragraphs):
            continue
        text = paragraphs[idx].strip()
        # Strip Markdown heading markers for analysis
        clean = re.sub(r'^#{1,3}\s*', '', text).strip()
        if not clean:
            demoted.append((idx, text, "empty"))
            continue

        words = clean.split()
        word_count = len(words)

        # Rule 2: starts with lowercase letter
        if clean[0].islower():
            demoted.append((idx, text, "starts with lowercase"))
            continue

        # Rule 1: < 4 words AND ends with period or comma
        if word_count < 4 and clean[-1] in '.,':
            demoted.append((idx, text, "short heading ends with period/comma"))
            continue

        # Rule 3: single word not a number, Roman numeral, or common keyword
        if word_count == 1:
            word_lower = clean.lower().rstrip(':.')
            if (not clean.isdigit()
                    and not _ROMAN_NUMERAL_RE.match(clean)
                    and word_lower not in _HEADING_KEYWORDS):
                demoted.append((idx, text, "single non-keyword word"))
                continue

        # Rule 4: previous paragraph ends without sentence-ending punctuation
        # Skip for bookmark-sourced headings — PDF bookmarks are authoritative
        if idx > 0 and idx not in bookmark_indices:
            prev = paragraphs[idx - 1].strip() if (idx - 1) < len(paragraphs) else ''
            if prev and not re.search(r'[.!?]["\u201d\u2019)]*\s*$', prev):
                demoted.append((idx, text, "previous para lacks sentence-ending punctuation"))
                continue

        validated.append(idx)

    if demoted:
        log(f"  Heading validation: demoted {len(demoted)} false-positive heading(s)")
        for idx, text, reason in demoted:
            log(f"    - [{reason}] \"{text[:60]}\"")

    return validated


def validate_heading_dict(paragraphs, heading_dict, log, bookmark_indices=None):
    """Validate heading_dict (parts + chapters), demoting false positives."""
    all_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])
    validated = set(validate_heading_indices(paragraphs, all_indices, log,
                                            bookmark_indices=bookmark_indices))
    return {
        'parts': [i for i in heading_dict['parts'] if i in validated],
        'chapters': [i for i in heading_dict['chapters'] if i in validated],
    }


def apply_chapter_hints(paragraphs, hints, log):
    """
    Locate chapter headings using pre-detected hints (from Claude API).

    Uses quality-scored matching with monotonic ordering enforcement:
      - Q4: Exact normalized match, proper casing
      - Q3: Exact normalized match, ALL-CAPS (or near-exact prefix >= 75%)
      - Q2: Near-exact prefix match, ALL-CAPS
      - Q1: Substring match in short paragraph (<= 150 chars)
      - Q0: Substring match embedded in long paragraph (> 150 chars)

    Each hint must match at a paragraph index strictly after the previous
    hint's match, ensuring chapter order mirrors reading order.

    Matched paragraphs are replaced with the Claude hint title text to
    preserve proper casing and numbering.

    Returns (new_paragraphs, heading_dict) where heading_dict has the same
    format as detect_chapters(): {'parts': [indices], 'chapters': [indices]}.
    """
    paras    = list(paragraphs)   # mutable copy
    parts    = []
    chapters = []
    matched  = 0
    min_idx  = 0                  # monotonic ordering constraint

    # -- Normalisation helpers ------------------------------------
    def _norm(text):
        """Normalise for comparison: strip numbering, normalise chars, lowercase."""
        t = text.strip()
        # Strip markdown heading markers from earlier processing
        t = re.sub(r'^#{1,3}\s*', '', t)
        # Unicode dashes to ASCII hyphen
        t = t.replace('\u2013', '-').replace('\u2014', '-')
        # Unicode quotes to ASCII
        t = t.replace('\u2018', "'").replace('\u2019', "'")
        t = t.replace('\u201c', '"').replace('\u201d', '"')
        # Strip leading digit number: "1. " or "1) " or "1 "
        t = re.sub(r'^\d{1,2}[\.\)]\s*', '', t)
        t = re.sub(r'^\d{1,2}\s+(?=[A-Za-z])', '', t)
        # Strip leading roman numeral: "I. ", "III) ", "IV "
        t = re.sub(r'^[IVXLC]+[\.\)]\s*', '', t)
        t = re.sub(r'^[ivxlc]+[\.\)]\s*', '', t)
        t = re.sub(r'^[IVXLC]+\s+(?=[A-Za-z])', '', t)
        # Strip "Chapter X:" prefix
        t = re.sub(r'^(?:chapter|chap\.?)\s+\w+[:\.\s]+', '', t, flags=re.IGNORECASE)
        # Collapse whitespace
        t = re.sub(r'\s+', ' ', t).strip()
        return t.lower()

    def _body_words(idx, limit=120):
        """Count words in the paragraphs following *idx*, up to *limit*."""
        total = 0
        for k in range(idx + 1, min(idx + 60, len(paras))):
            p = paras[k].strip()
            if p:
                total += len(p.split())
            if total >= limit:
                return total
        return total

    # -- Main loop: one hint at a time, in reading order ----------
    for hint in hints:
        title = hint.get('title', '').strip()
        level = hint.get('level', 2)
        if not title:
            continue

        title_norm = _norm(title)
        if not title_norm:
            log(f"  [hint] empty after normalisation: {title[:70]}")
            continue

        # Gather every candidate paragraph from min_idx onward
        candidates = []          # (para_idx, quality, body_words)

        for i in range(min_idx, len(paras)):
            p = paras[i].strip()
            if not p:
                continue

            p_norm = _norm(p)
            if not p_norm:
                continue
            p_len  = len(p)
            is_caps = p.isupper()

            quality = -1

            # -- Q4 / Q3: exact normalised match -----------------
            if p_norm == title_norm:
                quality = 4 if not is_caps else 3

            # -- Q3 / Q2: near-exact (prefix >= 75 %) -----------
            if quality < 0 and p_len <= 200:
                shorter = p_norm if len(p_norm) <= len(title_norm) else title_norm
                longer  = title_norm if shorter == p_norm else p_norm
                if longer.startswith(shorter) and len(shorter) >= len(longer) * 0.60:
                    quality = 3 if not is_caps else 2

            # -- Q1: substring in short paragraph ----------------
            if quality < 0 and p_len <= 150:
                if title_norm in p_norm:
                    quality = 1

            # -- Q0: embedded in long paragraph ------------------
            if quality < 0 and p_len > 150:
                if title_norm in p_norm:
                    quality = 0

            if quality >= 0:
                bw = _body_words(i)
                candidates.append((i, quality, bw))

        if not candidates:
            log(f"  [hint] not found: {title[:70]}")
            continue

        # Sort: best quality first, then prefer has body text, then earliest
        def _score(c):
            pi, q, bw = c
            has_body = 1 if bw >= 50 else 0
            return (q, has_body, -pi)

        candidates.sort(key=_score, reverse=True)
        best_pi, best_q, best_bw = candidates[0]

        matched += 1
        log(f"  [hint] matched (q={best_q}, body={best_bw}, para={best_pi}): {title[:60]}")

        # -- Apply the match --------------------------------------
        if best_q >= 1:
            # Exact, near-exact, or substring in short para:
            # replace paragraph text with properly formatted hint title
            paras[best_pi] = title
            target_idx = best_pi
        else:
            # Embedded (Q0): insert hint title as a new paragraph
            # before the matching paragraph, preserving original text
            paras.insert(best_pi, title)
            target_idx = best_pi
            # Shift all previously recorded indices at or above best_pi
            parts    = [x + 1 if x >= best_pi else x for x in parts]
            chapters = [x + 1 if x >= best_pi else x for x in chapters]

        if level == 1:
            parts.append(target_idx)
        else:
            chapters.append(target_idx)

        # Enforce monotonic ordering: next hint must be after this one
        min_idx = target_idx + 1

    log(f"  Chapter hints: matched {matched}/{len(hints)} titles")
    return paras, {'parts': sorted(parts), 'chapters': sorted(chapters)}


def detect_scene_breaks(paragraphs, heading_indices_set, log):
    """Identify scene-break paragraphs (***, ---, ###, etc.)."""
    scene_break_pattern = re.compile(
        r'^\s*'
        r'(?:'
        r'[\*]{3,}'            # ***
        r'|[\*]\s[\*]\s[\*]'   # * * *
        r'|\u2042'             # asterism ⁂
        r'|[#]{3,}'            # ###
        r'|[#]\s[#]\s[#]'      # # # #
        r'|[-]{3,}'            # ---
        r'|[\u2013]\s[\u2013]\s[\u2013]'   # en-dash spaced
        r'|[\u2014]{1,3}'      # em-dashes
        r'|[\u2014]\s[\u2014]\s[\u2014]'   # em-dash spaced
        r')'
        r'\s*$'
    )
    breaks = set()
    for i, p in enumerate(paragraphs):
        if i in heading_indices_set:
            continue
        stripped = p.strip()
        if not stripped:
            continue
        if scene_break_pattern.match(stripped):
            breaks.add(i)
        elif len(stripped) <= 5 and all(c in ' \t*#\u2014\u2013-~\u2022\u00b7' for c in stripped):
            breaks.add(i)
    if breaks:
        log(f"  Found {len(breaks)} scene breaks")
    return breaks


def detect_emphatic_closers(paragraphs, heading_indices_set, scene_breaks, log):
    """Find short declarative sentences at paragraph ends for rate adjustment."""
    closers = []
    for i, p in enumerate(paragraphs):
        if i in heading_indices_set or i in scene_breaks:
            continue
        stripped = p.strip()
        if not stripped:
            continue

        # Must end with . or !
        if not (stripped.endswith('.') or stripped.endswith('!')):
            continue

        # Find the last sentence boundary
        last_break = -1
        for match in re.finditer(r'[.!?]\s+(?=[A-Z"\u201c])', stripped):
            last_break = match.end()

        if last_break == -1:
            # Single-sentence paragraph — skip
            continue

        final_sentence = stripped[last_break:].strip()

        word_count = len(final_sentence.split())
        if word_count < EMPHATIC_MIN_WORDS or word_count > EMPHATIC_MAX_WORDS:
            continue

        # No quotation marks (skip dialogue)
        if any(c in final_sentence for c in '"""\u201c\u201d'):
            continue

        # Not ALL CAPS
        alpha_chars = [c for c in final_sentence if c.isalpha()]
        if alpha_chars and all(c.isupper() for c in alpha_chars):
            continue

        closers.append({'para_index': i, 'sentence_start': last_break})

    if closers:
        log(f"  Found {len(closers)} emphatic closers")
    return closers


def _silence_tag(ms, syntax):
    if syntax == 'universal':
        return f'{{{{Pause={ms}}}}}'
    return f'<silence msec="{ms}"/>'


def _rate_wrap(text, speed, syntax):
    if syntax == 'universal':
        return text  # Universal syntax has no rate tag
    return f'<rate speed="{speed}">{text}</rate>'


def _voice_wrap(text, voice_name, syntax):
    """Wrap text in a voice tag for Balabolka/SAPI TTS."""
    if syntax == 'universal':
        return text  # Universal syntax doesn't support voice switching
    return f'<voice required="Name={voice_name}">{text}</voice>'


def detect_dialogue_spans(paragraph):
    """Detect quoted speech spans in a paragraph.

    Returns a list of (start, end, quote_text) tuples for each dialogue span.
    Handles double-quoted, smart-quoted dialogue. Filters out short quotes
    (< 3 words), number-only quotes, and citations in parentheses.
    """
    spans = []

    patterns = [
        re.compile(r'"([^"]{10,})"'),
        re.compile(r'\u201c([^\u201d]{10,})\u201d'),
    ]

    for pattern in patterns:
        for m in pattern.finditer(paragraph):
            quote_text = m.group(1).strip()
            if len(quote_text.split()) < 3:
                continue
            if re.match(r'^[\d\s.,]+$', quote_text):
                continue
            spans.append((m.start(), m.end(), quote_text))

    if len(spans) > 1:
        spans.sort(key=lambda s: s[0])
        deduped = [spans[0]]
        for s in spans[1:]:
            if s[0] >= deduped[-1][1]:
                deduped.append(s)
            elif (s[1] - s[0]) > (deduped[-1][1] - deduped[-1][0]):
                deduped[-1] = s
        spans = deduped

    return spans


def _build_voiced_paragraph(paragraph, spans, voice_name, silence_before, silence_after, tag_syntax):
    """Reconstruct a paragraph with voice tags wrapped around dialogue spans."""
    parts = []
    last_end = 0

    for start, end, _ in spans:
        if start > last_end:
            parts.append(paragraph[last_end:start])

        quote_with_marks = paragraph[start:end]
        parts.append(_silence_tag(silence_before, tag_syntax))
        parts.append(_voice_wrap(quote_with_marks, voice_name, tag_syntax))
        parts.append(_silence_tag(silence_after, tag_syntax))

        last_end = end

    if last_end < len(paragraph):
        parts.append(paragraph[last_end:])

    return ''.join(parts)


def _apply_dialogue_voices(paragraphs, tag_syntax, options, log):
    """Apply voice tags to detected dialogue and blockquote paragraphs.

    Narrator text (Steffan) is untagged. Dialogue gets Guy Online.
    Blockquotes (lines starting with >) get Aria Online.
    """
    try:
        _cfg_path = Path(__file__).resolve().parent.parent / 'config' / 'settings.json'
        if _cfg_path.exists():
            with open(_cfg_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f).get('voice_tags', {})
        else:
            cfg = {}
    except Exception:
        cfg = {}

    dialogue_voice = cfg.get('dialogue_voice', 'Microsoft Guy Online')
    blockquote_voice = cfg.get('blockquote_voice', 'Microsoft Aria Online')
    dlg_silence_before = cfg.get('dialogue_silence_before_ms', 150)
    dlg_silence_after = cfg.get('dialogue_silence_after_ms', 200)
    bq_silence_before = cfg.get('blockquote_silence_before_ms', 200)
    bq_silence_after = cfg.get('blockquote_silence_after_ms', 300)

    tagged_count = 0
    blockquote_count = 0
    result = []

    for p in paragraphs:
        if not p or p.startswith('<silence') or p.startswith('{{Pause'):
            result.append(p)
            continue

        stripped = p.strip()
        if stripped.startswith('>') or stripped.startswith('\t>'):
            bq_text = re.sub(r'^>\s*', '', stripped)
            tagged = (_silence_tag(bq_silence_before, tag_syntax) +
                      _voice_wrap(bq_text, blockquote_voice, tag_syntax) +
                      _silence_tag(bq_silence_after, tag_syntax))
            result.append(tagged)
            blockquote_count += 1
            continue

        spans = detect_dialogue_spans(p)
        if not spans:
            result.append(p)
            continue

        tagged_para = _build_voiced_paragraph(
            p, spans, dialogue_voice, dlg_silence_before, dlg_silence_after,
            tag_syntax
        )
        result.append(tagged_para)
        tagged_count += len(spans)

    if tagged_count or blockquote_count:
        log(f"  Voice tags: {tagged_count} dialogue spans, {blockquote_count} blockquotes")

    return result


# ── Per-character voice assignment (Tier 2b) ──────────────────────────────
# Voices assigned greedily in first-appearance order across the book.
_DIALOGUE_VOICES_ORDERED = [
    'Microsoft Guy Online',
    'Microsoft Jenny Online',
    'Microsoft Aria Online',
]


def _build_character_voice_map(speakers_in_order):
    """Assign voices to named speakers in order of first appearance.

    Returns {speaker_name: voice_name}. Cycles Guy→Jenny→Aria→Guy→...
    """
    voice_map = {}
    idx = 0
    for name in speakers_in_order:
        if name and name not in voice_map:
            voice_map[name] = _DIALOGUE_VOICES_ORDERED[idx % len(_DIALOGUE_VOICES_ORDERED)]
            idx += 1
    return voice_map


# EB-418 (EB-403 R5): the attribution call in the counts-only call log. Every helper here is best effort:
# nothing it does can change what _attribute_chapter_speakers returns, and nothing it raises escapes.
def _record_attribution_call(llm_url, outcome, seconds, prompt_tokens=None, completion_tokens=None,
                             status=None):
    """One ``dialogue_attribution`` line: endpoint, outcome, seconds, token counts, an HTTP code or class name.

    One line per call, not per HTTP attempt: the openai client retries inside ``create()`` and does not show
    its attempts, so a retried 503 appears only as the call's final outcome and its total time."""
    try:
        try:
            from llm_calllog import record
        except ImportError:
            from tools.llm_calllog import record
        record('dialogue_attribution', llm_url, outcome, seconds, prompt_tokens, completion_tokens, status)
    except Exception:  # noqa: BLE001 - the log must never break attribution
        pass


def _attribution_failure_status(exc):
    """The server's HTTP code when it answered with one, otherwise the exception's class name."""
    code = getattr(exc, 'status_code', None)
    if not isinstance(code, int):
        code = getattr(getattr(exc, 'response', None), 'status_code', None)
    return str(code) if isinstance(code, int) and 100 <= code <= 599 else type(exc).__name__


def _record_attribution_response(llm_url, resp, seconds):
    """An answered call is ``ok`` (status 200), or ``failed`` with ``OutputTruncatedError`` when the answer was
    cut off at its token budget, as for chapter structure (EB-410). An unparseable answer is still ``ok``: the
    log says the server answered, not that the answer was usable."""
    try:
        usage = getattr(resp, 'usage', None)
        prompt_tokens = getattr(usage, 'prompt_tokens', None)
        completion_tokens = getattr(usage, 'completion_tokens', None)
        choices = getattr(resp, 'choices', None) or []
        truncated = bool(choices) and getattr(choices[0], 'finish_reason', None) == 'length'
    except Exception:  # noqa: BLE001
        prompt_tokens = completion_tokens = None
        truncated = False
    if truncated:
        _record_attribution_call(llm_url, 'failed', seconds, prompt_tokens, completion_tokens,
                                 'OutputTruncatedError')
    else:
        _record_attribution_call(llm_url, 'ok', seconds, prompt_tokens, completion_tokens, 200)


def _attribute_chapter_speakers(chapter_paragraphs, span_texts, llm_url, model, log):
    """Call a local OpenAI-compatible LLM to identify the speaker of each dialogue span.

    Inserts [SPAN_N] markers into a chapter excerpt and parses the JSON response.
    Returns [(speaker | None, confidence)] parallel to span_texts.
    Never raises — returns [(None, 0.0)] * n on any failure.
    """
    fallback = [(None, 0.0)] * len(span_texts)
    if not span_texts:
        return fallback

    try:
        import openai  # VQA already requires this package
    except ImportError:
        log('  Per-character voices: openai package not installed — skipping attribution')
        return fallback

    chapter_text = '\n\n'.join(chapter_paragraphs)
    excerpt = chapter_text[:4000]

    # Insert [SPAN_N] marker before the opening quote of each span
    for i, span_text in enumerate(span_texts):
        marker = f'[SPAN_{i}] '
        for q in ('"', '“'):
            candidate = f'{q}{span_text}'
            if candidate in excerpt:
                excerpt = excerpt.replace(candidate, f'{marker}{q}{span_text}', 1)
                break

    span_list = '\n'.join(f'  SPAN_{i}: {t[:80]}' for i, t in enumerate(span_texts))
    user_msg = (
        f'Chapter excerpt (spans marked [SPAN_N]):\n"""\n{excerpt}\n"""\n\n'
        f'Spans to attribute:\n{span_list}\n\n'
        "For each span identify the speaker using nearby tags ('said X', 'X asked', "
        "alternating-turn context, etc.). Return ONLY a JSON array — no fences:\n"
        '[{"span_index": 0, "speaker": "Name", "confidence": 0.9}, ...]\n'
        'Use null for speaker when attribution is uncertain.'
    )

    try:
        client = openai.OpenAI(base_url=llm_url, api_key='not-needed')
        started = time.monotonic()
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {'role': 'system', 'content': 'You are a fiction dialogue analyst. Return only JSON arrays, no explanation.'},
                    {'role': 'user', 'content': user_msg},
                ],
                max_tokens=512,
                temperature=0.1,
            )
        except Exception as exc:
            _record_attribution_call(llm_url, 'failed', time.monotonic() - started,
                                     status=_attribution_failure_status(exc))
            raise
        _record_attribution_response(llm_url, resp, time.monotonic() - started)
        raw = (resp.choices[0].message.content or '').strip()
        raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw, flags=re.MULTILINE).strip()
        items = json.loads(raw)
        result = [(None, 0.0)] * len(span_texts)
        for item in items:
            idx = item.get('span_index')
            if not isinstance(idx, int) or idx < 0 or idx >= len(span_texts):
                continue
            speaker = item.get('speaker') or None
            result[idx] = (speaker, float(item.get('confidence', 0.0)))
        return result
    except Exception as exc:
        log(f'  Per-character voices: attribution failed ({exc.__class__.__name__}) — using fallback')
        return fallback


def _build_book_attribution(paragraphs, chapter_structure, llm_cfg, confidence_threshold, log):
    """Attribute dialogue spans across all chapters and build character→voice map.

    Returns (span_voice_map, char_voice_map):
        span_voice_map: {span_text: voice_name}
        char_voice_map: {speaker_name: voice_name}
    """
    llm_url = llm_cfg.get('attribution_url', 'http://localhost:11434/v1')
    model = llm_cfg.get('attribution_model', 'qwen3.5:122b-a10b')

    chapter_indices = sorted(
        set(chapter_structure.get('chapters', [])) | set(chapter_structure.get('parts', []))
    )
    boundaries = chapter_indices + [len(paragraphs)]
    chapter_slices = [(boundaries[i], boundaries[i + 1]) for i in range(len(boundaries) - 1)]
    if not chapter_slices:
        chapter_slices = [(0, len(paragraphs))]

    span_speaker_map = {}   # span_text → speaker_name
    speakers_in_order = []  # first-seen order for voice assignment

    for start, end in chapter_slices:
        chapter_paras = paragraphs[start:end]
        span_texts = [
            qt for para in chapter_paras
            for _, _, qt in detect_dialogue_spans(para)
            if qt not in span_speaker_map
        ]
        if not span_texts:
            continue

        for span_text, (speaker, confidence) in zip(
            span_texts,
            _attribute_chapter_speakers(chapter_paras, span_texts, llm_url, model, log),
        ):
            if speaker and confidence >= confidence_threshold:
                span_speaker_map[span_text] = speaker
                if speaker not in speakers_in_order:
                    speakers_in_order.append(speaker)

    char_voice_map = _build_character_voice_map(speakers_in_order)
    span_voice_map = {
        text: char_voice_map[spk]
        for text, spk in span_speaker_map.items()
        if spk in char_voice_map
    }

    total_spans = sum(len(detect_dialogue_spans(p)) for p in paragraphs)
    log(f'  Per-character voices: {len(span_voice_map)}/{total_spans} spans attributed, '
        f'{len(char_voice_map)} character(s) mapped')
    return span_voice_map, char_voice_map


def _build_voiced_paragraph_attributed(paragraph, spans, span_voice_map, fallback_voice,
                                        silence_before, silence_after, tag_syntax):
    """Reconstruct a paragraph with per-character voice tags (Tier 2b).

    Returns (tagged_paragraph_str, fallback_count).
    """
    parts = []
    last_end = 0
    fallback_count = 0

    for start, end, quote_text in spans:
        if start > last_end:
            parts.append(paragraph[last_end:start])
        voice = span_voice_map.get(quote_text.strip())
        if voice is None:
            voice = fallback_voice
            fallback_count += 1
        parts.append(_silence_tag(silence_before, tag_syntax))
        parts.append(_voice_wrap(paragraph[start:end], voice, tag_syntax))
        parts.append(_silence_tag(silence_after, tag_syntax))
        last_end = end

    if last_end < len(paragraph):
        parts.append(paragraph[last_end:])

    return ''.join(parts), fallback_count


def _apply_per_character_voices(paragraphs, span_voice_map, tag_syntax, options, log):
    """Tier 2b: apply per-character voice tags using a pre-built span→voice map.

    Replaces _apply_dialogue_voices when per_character_voices is enabled.
    Blockquotes still get blockquote_voice; narrator text stays untagged.
    """
    try:
        _cfg_path = Path(__file__).resolve().parent.parent / 'config' / 'settings.json'
        with open(_cfg_path, 'r', encoding='utf-8') as f:
            cfg = json.load(f).get('voice_tags', {})
    except Exception:
        cfg = {}

    fallback_voice = cfg.get('dialogue_voice', 'Microsoft Guy Online')
    blockquote_voice = cfg.get('blockquote_voice', 'Microsoft Aria Online')
    dlg_before = cfg.get('dialogue_silence_before_ms', 150)
    dlg_after = cfg.get('dialogue_silence_after_ms', 200)
    bq_before = cfg.get('blockquote_silence_before_ms', 200)
    bq_after = cfg.get('blockquote_silence_after_ms', 300)

    tagged_count = fallback_count = blockquote_count = 0
    result = []

    for p in paragraphs:
        if not p or p.startswith('<silence') or p.startswith('{{Pause'):
            result.append(p)
            continue

        stripped = p.strip()
        if stripped.startswith('>') or stripped.startswith('\t>'):
            bq_text = re.sub(r'^>\s*', '', stripped)
            result.append(
                _silence_tag(bq_before, tag_syntax) +
                _voice_wrap(bq_text, blockquote_voice, tag_syntax) +
                _silence_tag(bq_after, tag_syntax)
            )
            blockquote_count += 1
            continue

        spans = detect_dialogue_spans(p)
        if not spans:
            result.append(p)
            continue

        tagged_para, n_fb = _build_voiced_paragraph_attributed(
            p, spans, span_voice_map, fallback_voice, dlg_before, dlg_after, tag_syntax
        )
        if n_fb:
            log(f'  Per-character: {n_fb} unattributed span(s), using fallback voice')
            fallback_count += n_fb
        result.append(tagged_para)
        tagged_count += len(spans)

    if tagged_count or blockquote_count:
        log(f'  Voice tags (per-character): {tagged_count} spans '
            f'({fallback_count} fallback), {blockquote_count} blockquotes')
    return result


def _replace_em_dashes_with_pause(paragraphs, tag_syntax, log):
    """Replace em dashes with a brief silence for natural TTS pausing.

    Em dashes (U+2014, or -- from unicode normalization) create unnatural
    run-on reading in TTS. Replace with a short inline silence tag.
    En dashes (U+2013) between words also get a shorter pause; digit ranges
    like '10\u201320' are preserved.

    Only called from apply_voice_tags (TTS mode), not Kindle mode.
    """
    try:
        _cfg_path = Path(__file__).resolve().parent.parent / 'config' / 'settings.json'
        if _cfg_path.exists():
            with open(_cfg_path, 'r', encoding='utf-8') as f:
                cfg = json.load(f).get('voice_tags', {})
        else:
            cfg = {}
    except Exception:
        cfg = {}

    em_dash_ms = cfg.get('em_dash_pause_ms', 250)
    en_dash_ms = cfg.get('en_dash_pause_ms', 150)

    em_pause = _silence_tag(em_dash_ms, tag_syntax)
    en_pause = _silence_tag(en_dash_ms, tag_syntax)

    count = 0
    result = []
    for p in paragraphs:
        if not p or p.startswith('<silence') or p.startswith('{{Pause'):
            result.append(p)
            continue

        original = p

        # Em dash (Unicode U+2014) — may survive if normalization didn't run
        p = re.sub(r'\s*\u2014\s*', f' {em_pause} ', p)

        # Double hyphen used as em dash (from unicode normalization: \u2014 -> --)
        # Negative lookbehind/ahead prevents matching triple+ hyphens or XML tags
        p = re.sub(r'(?<![<\-])--(?![>\-])', f' {em_pause} ', p)

        # En dash (Unicode U+2013) between characters — skip digit-digit ranges
        def _en_dash_repl(m):
            before, after = m.group(1), m.group(2)
            if before.isdigit() and after.isdigit():
                return m.group(0)  # Preserve number ranges (e.g. pages 10-20)
            return f'{before} {en_pause} {after}'

        p = re.sub(r'(.)\s*\u2013\s*(.)', _en_dash_repl, p)

        if p != original:
            count += 1
        result.append(p)

    if count:
        log(f"  Em dash pauses: replaced in {count} paragraphs ({em_dash_ms}ms em, {en_dash_ms}ms en)")
    return result


def apply_voice_tags(paragraphs, chapter_structure, tag_syntax='sapi', options=None, log=lambda m: None):
    """Apply structural (Tier 1) and dialogue (Tier 2) voice tags to paragraphs."""
    if options is None:
        options = {'chapter_silence': True, 'scene_break_silence': True, 'emphatic_closers': True,
                   'dialogue_voices': False}

    part_set = set(chapter_structure.get('parts', []))
    chapter_set = set(chapter_structure.get('chapters', []))
    heading_set = part_set | chapter_set

    scene_breaks = set()
    if options.get('scene_break_silence', True):
        scene_breaks = detect_scene_breaks(paragraphs, heading_set, log)

    closer_map = {}
    if options.get('emphatic_closers', True):
        closers = detect_emphatic_closers(paragraphs, heading_set, scene_breaks, log)
        closer_map = {c['para_index']: c for c in closers}

    output = []
    for i, p in enumerate(paragraphs):
        if i in part_set:
            heading = p.upper()
            if options.get('chapter_silence', True):
                heading += _silence_tag(PART_SILENCE_MS, tag_syntax)
            output.append(heading)

        elif i in chapter_set:
            heading = p.upper()
            if options.get('chapter_silence', True):
                heading += _silence_tag(CHAPTER_SILENCE_MS, tag_syntax)
            output.append(heading)

        elif i in scene_breaks:
            # Inline with preceding paragraph — standalone silence produces zero audio in balcon
            silence = _silence_tag(SCENE_BREAK_SILENCE_MS, tag_syntax)
            if output:
                output[-1] += silence
            else:
                output.append(silence)

        elif i in closer_map:
            info = closer_map[i]
            before = p[:info['sentence_start']]
            final = p[info['sentence_start']:].strip()
            tagged_final = _rate_wrap(final, EMPHATIC_RATE, tag_syntax)
            para = before + tagged_final
            next_is_break = (i + 1 in scene_breaks) or (i + 1 in heading_set)
            if not next_is_break:
                para += _silence_tag(EMPHATIC_SILENCE_MS, tag_syntax)
            output.append(para)

        else:
            output.append(p)

    # ── Tier 2 / 2b: Dialogue voice tags ─────────────────────────────
    if options.get('per_character_voices', False):
        # Tier 2b — attribution pre-pass then per-character voices
        try:
            _cfg_path = Path(__file__).resolve().parent.parent / 'config' / 'settings.json'
            with open(_cfg_path, 'r', encoding='utf-8') as _f:
                _pc_cfg = json.load(_f).get('voice_tags', {}).get('per_character', {})
        except Exception:
            _pc_cfg = {}
        _threshold = float(_pc_cfg.get('confidence_threshold', 0.7))
        span_voice_map, _ = _build_book_attribution(
            paragraphs, chapter_structure, _pc_cfg, _threshold, log
        )
        output = _apply_per_character_voices(output, span_voice_map, tag_syntax, options, log)
    elif options.get('dialogue_voices', False):
        # Tier 2 — uniform dialogue voice (existing behaviour)
        output = _apply_dialogue_voices(output, tag_syntax, options, log)

    # ── Tier 3: Em dash pause insertion ───────────────────────────────
    # Runs AFTER dialogue tagging so that silence tags (which contain ")
    # don't create false-positive quote spans in dialogue detection.
    if options.get('em_dash_pause', True):
        output = _replace_em_dashes_with_pause(output, tag_syntax, log)

    return output


def format_output(paragraphs, chapter_structure, log, tts_enhance=False, tag_syntax='sapi',
                  dialogue_voices=False, per_character_voices=False):
    """Build the final text with ALL-CAPS headings and optional TTS voice tags."""
    if tts_enhance:
        options = {
            'chapter_silence': True,
            'scene_break_silence': True,
            'emphatic_closers': True,
            'dialogue_voices': dialogue_voices,
            'per_character_voices': per_character_voices,
        }
        tagged = apply_voice_tags(paragraphs, chapter_structure, tag_syntax=tag_syntax,
                                  options=options, log=log)
        return "\n\n".join(tagged)

    heading_set = set(chapter_structure.get('parts', []) + chapter_structure.get('chapters', []))
    parts = []
    for i, p in enumerate(paragraphs):
        parts.append(p.upper() if i in heading_set else p)
    return "\n\n".join(parts)


def format_kindle_html(paragraphs, headings, log, theme='classic', book_title='', book_author=''):
    """
    Build styled HTML output for Kindle/EPUB conversion via Calibre.

    Unlike format_output() which produces plain text with Markdown headings,
    this produces a full HTML document with embedded CSS theming, proper
    semantic markup (h1/h2/h3, blockquote, p), and professional typography.

    Args:
        paragraphs: List of paragraph strings (cleaned text)
        headings: Dict with 'parts' and 'chapters' index lists
        log: Logging function
        theme: Theme name ('classic', 'modern', 'minimal') or path to custom CSS
        book_title: Book title for the half-title page
        book_author: Author name for the half-title page

    Returns:
        Complete HTML string ready for Calibre conversion
    """
    part_set = set(headings.get('parts', []))
    chapter_set = set(headings.get('chapters', []))
    all_headings = part_set | chapter_set

    # -- Theme CSS ------------------------------------------------
    themes = {
        'classic': """
            body {
                font-family: Georgia, 'Times New Roman', serif;
                font-size: 1em;
                line-height: 1.6;
                color: #1a1a1a;
                margin: 0;
                padding: 0;
            }
            h1 {
                font-family: Georgia, 'Times New Roman', serif;
                font-size: 1.8em;
                font-weight: bold;
                text-align: center;
                margin-top: 2em;
                margin-bottom: 0.5em;
                page-break-before: always;
                letter-spacing: 0.02em;
            }
            h2 {
                font-family: Georgia, 'Times New Roman', serif;
                font-size: 1.4em;
                font-weight: bold;
                margin-top: 2em;
                margin-bottom: 0.3em;
                page-break-before: always;
            }
            h3 {
                font-family: Georgia, 'Times New Roman', serif;
                font-size: 1.1em;
                font-weight: normal;
                font-style: italic;
                margin-top: 1.5em;
                margin-bottom: 0.3em;
            }
            p {
                text-indent: 1.5em;
                margin: 0;
                padding: 0;
            }
            p.first-para {
                text-indent: 0;
            }
            p.first-para::first-letter {
                font-size: 2.8em;
                float: left;
                line-height: 0.8;
                margin-right: 0.08em;
                margin-top: 0.05em;
                font-weight: bold;
            }
            blockquote {
                margin: 1em 2em;
                padding: 0;
                font-style: italic;
                font-size: 0.95em;
            }
            blockquote p {
                text-indent: 0;
            }
            .dialogue {
                margin-left: 2em;
                margin-top: 0.3em;
                margin-bottom: 0.3em;
            }
            .half-title {
                text-align: center;
                page-break-after: always;
                padding-top: 30%;
            }
            .half-title h1 {
                page-break-before: auto;
                margin-top: 0;
            }
            .half-title .author {
                font-size: 1.1em;
                font-style: italic;
                margin-top: 1em;
                color: #444;
            }
            .subtitle {
                font-size: 1em;
                font-weight: normal;
                font-style: italic;
                display: block;
                margin-top: 0.3em;
            }
            hr.footnote-separator {
                border: none;
                border-top: 1px solid #999;
                width: 30%;
                margin: 1.5em 0 0.5em 0;
            }
            .footnotes {
                font-size: 0.85em;
                line-height: 1.4;
                color: #555;
            }
            .footnotes p {
                text-indent: 0;
                margin: 0.3em 0;
            }
            figure {
                margin: 1.5em auto;
                text-align: center;
                page-break-inside: avoid;
            }
            figure img {
                max-width: 100%;
                height: auto;
            }
            figcaption {
                font-size: 0.85em;
                font-style: italic;
                color: #555;
                margin-top: 0.5em;
            }
        """,
        'modern': """
            body {
                font-family: Georgia, 'Times New Roman', serif;
                font-size: 1em;
                line-height: 1.7;
                color: #222;
                margin: 0;
                padding: 0;
            }
            h1 {
                font-family: Helvetica, Arial, sans-serif;
                font-size: 2em;
                font-weight: 300;
                text-align: left;
                margin-top: 2em;
                margin-bottom: 0.8em;
                page-break-before: always;
                border-bottom: 1px solid #ccc;
                padding-bottom: 0.3em;
            }
            h2 {
                font-family: Helvetica, Arial, sans-serif;
                font-size: 1.5em;
                font-weight: 400;
                margin-top: 2em;
                margin-bottom: 0.5em;
                page-break-before: always;
            }
            h3 {
                font-family: Helvetica, Arial, sans-serif;
                font-size: 1.1em;
                font-weight: 400;
                color: #555;
                margin-top: 1.5em;
                margin-bottom: 0.3em;
            }
            p {
                text-indent: 0;
                margin-top: 0.6em;
                margin-bottom: 0;
            }
            p.first-para::first-letter {
                font-size: 2.5em;
                float: left;
                line-height: 0.8;
                margin-right: 0.08em;
                margin-top: 0.05em;
                font-weight: 300;
                font-family: Helvetica, Arial, sans-serif;
            }
            blockquote {
                margin: 1em 1.5em;
                padding-left: 1em;
                border-left: 3px solid #ddd;
                font-style: italic;
                color: #444;
            }
            blockquote p { text-indent: 0; margin-top: 0.4em; }
            .dialogue { margin-left: 2em; margin-top: 0.3em; margin-bottom: 0.3em; }
            .half-title { text-align: center; page-break-after: always; padding-top: 30%; }
            .half-title h1 { page-break-before: auto; margin-top: 0; border: none; }
            .half-title .author { font-size: 1.1em; font-style: italic; margin-top: 1em; color: #666; }
            hr.footnote-separator { border: none; border-top: 1px solid #ddd; width: 30%; margin: 1.5em 0 0.5em 0; }
            .footnotes { font-size: 0.85em; line-height: 1.4; color: #666; }
            .footnotes p { text-indent: 0; margin: 0.3em 0; }
        """,
        'minimal': """
            body {
                font-family: Georgia, 'Times New Roman', serif;
                font-size: 1em;
                line-height: 1.6;
                color: #1a1a1a;
                margin: 0;
                padding: 0;
            }
            h1 { font-size: 1.6em; font-weight: bold; margin-top: 2em; margin-bottom: 0.5em; page-break-before: always; }
            h2 { font-size: 1.3em; font-weight: bold; margin-top: 2em; margin-bottom: 0.3em; page-break-before: always; }
            h3 { font-size: 1.05em; font-weight: bold; margin-top: 1.2em; margin-bottom: 0.3em; }
            p { text-indent: 1.5em; margin: 0; }
            p.first-para { text-indent: 0; }
            blockquote { margin: 0.8em 2em; font-style: italic; }
            blockquote p { text-indent: 0; }
            .dialogue { margin-left: 2em; }
            .half-title { text-align: center; page-break-after: always; padding-top: 30%; }
            .half-title h1 { page-break-before: auto; margin-top: 0; }
            .half-title .author { font-style: italic; margin-top: 1em; }
            hr.footnote-separator { border: none; border-top: 1px solid #999; width: 30%; margin: 1.5em 0 0.5em 0; }
            .footnotes { font-size: 0.85em; line-height: 1.4; color: #555; }
            .footnotes p { text-indent: 0; margin: 0.3em 0; }
        """,
    }

    # Load theme CSS
    if theme in themes:
        css = themes[theme]
    elif os.path.isfile(theme):
        with open(theme, 'r', encoding='utf-8') as f:
            css = f.read()
    else:
        log(f"  [WARN] Unknown theme '{theme}', falling back to 'classic'")
        css = themes['classic']

    # -- Build HTML -----------------------------------------------
    html_parts = []
    html_parts.append('<!DOCTYPE html>')
    html_parts.append('<html lang="en">')
    html_parts.append('<head>')
    html_parts.append('<meta charset="utf-8">')
    html_parts.append(f'<title>{_html_escape(book_title or "Untitled")}</title>')
    html_parts.append(f'<style>{css}</style>')
    html_parts.append('</head>')
    html_parts.append('<body>')

    # Half-title page
    if book_title:
        html_parts.append('<div class="half-title">')
        html_parts.append(f'<h1>{_html_escape(book_title)}</h1>')
        if book_author:
            html_parts.append(f'<div class="author">{_html_escape(book_author)}</div>')
        html_parts.append('</div>')

    # Body content
    after_heading = False
    for i, p in enumerate(paragraphs):
        if not p or not p.strip():
            continue

        stripped = p.strip()

        # Part heading (h1)
        if i in part_set:
            html_parts.append(f'<h1>{_html_escape(stripped)}</h1>')
            after_heading = True
            continue

        # Chapter heading (h2)
        if i in chapter_set:
            html_parts.append(f'<h2>{_html_escape(stripped)}</h2>')
            after_heading = True
            continue

        # Dialogue lines (tabbed)
        if stripped.startswith('\t'):
            html_parts.append(f'<p class="dialogue">{_html_escape(stripped.strip())}</p>')
            after_heading = False
            continue

        # Section subtitle detection (short, title-case, not a sentence)
        if (len(stripped) < 80 and
            not stripped.endswith(('.', '!', '?', ':', ',')) and
            not stripped[0].islower() and
            len(stripped.split()) <= 10 and
            i not in all_headings and
            not stripped.startswith('"')):
            # Check if it looks title-case-ish
            words = stripped.split()
            alpha_words = [w for w in words if w[0:1].isalpha()]
            if alpha_words:
                cap_ratio = sum(1 for w in alpha_words if w[0].isupper()) / len(alpha_words)
                if cap_ratio >= 0.5 and len(words) >= 2:
                    html_parts.append(f'<h3>{_html_escape(stripped)}</h3>')
                    after_heading = True
                    continue

        # Block quote detection (starts and ends with quotes, or preceded by attribution)
        is_block_quote = False
        if ((stripped.startswith('"') and stripped.endswith('"')) or
            (stripped.startswith('\u201c') and stripped.endswith('\u201d'))):
            if len(stripped) > 100:
                is_block_quote = True

        if is_block_quote:
            html_parts.append(f'<blockquote><p>{_html_escape(stripped)}</p></blockquote>')
            after_heading = False
            continue

        # Regular paragraph
        css_class = ' class="first-para"' if after_heading else ''
        html_parts.append(f'<p{css_class}>{_html_escape(stripped)}</p>')
        after_heading = False

    html_parts.append('</body>')
    html_parts.append('</html>')

    result = '\n'.join(html_parts)

    # Add heading anchor IDs
    result, _ = _inject_heading_ids(result, log)

    log(f"  Generated HTML output ({len(result):,} chars, theme: {theme})")
    return result


_PRE_BLOCK_RE = re.compile(r'<pre\b[^>]*>.*?</pre>', re.DOTALL)


def _apply_outside_code(html, fn):
    """``fn`` applied to the HTML between <pre> blocks; the blocks stay as they are: code keeps its indentation
    and inner spacing (EB-363)."""
    out = []
    last = 0
    for m in _PRE_BLOCK_RE.finditer(html):
        out.append(fn(html[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(fn(html[last:]))
    return ''.join(out)


def _collapse_double_spaces_outside_code(html):
    """Collapse runs of spaces in the text between tags, except inside <pre> (EB-363)."""
    return _apply_outside_code(
        html, lambda chunk: re.sub(r'(?<=>)([^<]*)', lambda m: re.sub(r'  +', ' ', m.group(0)), chunk))


def _html_escape(text):
    """Escape HTML special characters, preserving <sup>/<em>/<strong> tags."""
    # Temporarily replace allowed tags with placeholders
    preserved = {
        '<sup>': '\x00SUP_OPEN\x00', '</sup>': '\x00SUP_CLOSE\x00',
        '<em>': '\x00EM_OPEN\x00', '</em>': '\x00EM_CLOSE\x00',
        '<strong>': '\x00STRONG_OPEN\x00', '</strong>': '\x00STRONG_CLOSE\x00',
    }
    for tag, placeholder in preserved.items():
        text = text.replace(tag, placeholder)
    text = (text
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;'))
    for tag, placeholder in preserved.items():
        text = text.replace(placeholder, tag)
    return text


def inject_missing_hints(paras, missing_hints, raw_text, heading_dict, log):
    """
    Insert missing chapter headings at evenly distributed positions.

    Since Claude returns chapters in reading order and apply_chapter_hints
    already placed some correctly, we distribute the remaining ones evenly
    across the full paragraph range.
    """
    total_paras = len(paras)
    if total_paras == 0 or not missing_hints:
        return paras, heading_dict

    _ = raw_text  # unused in this implementation; kept for call-site compatibility

    # We need to figure out where in the FULL chapter sequence each missing hint belongs.
    # missing_hints is a subset — we need to know the total chapter count and each hint's
    # ordinal position. Use a simple even spread across the paragraph range.
    # Reserve first 2% for front matter, last 5% for epilogue-area content.
    start_para = int(total_paras * 0.02)
    end_para = int(total_paras * 0.95)
    usable_range = end_para - start_para

    # Spread missing hints evenly across the usable range
    count = len(missing_hints)
    injections = []

    for i, hint in enumerate(missing_hints):
        title = hint.get('title', '').strip()
        level = hint.get('level', 2)
        if not title:
            continue

        # Check if this is an epilogue/conclusion (place near the end)
        is_epilogue = bool(re.match(r'(?i)^(epilogue|conclusion|afterword)', title))

        if is_epilogue:
            target_idx = int(total_paras * 0.93)
        else:
            # Distribute evenly across the usable range
            position_fraction = i / count if count > 1 else 0.5
            target_idx = start_para + int(position_fraction * usable_range)

        target_idx = max(0, min(target_idx, total_paras))
        injections.append((target_idx, title, level))
        log(f"  [inject] placing at para {target_idx} ({target_idx*100//total_paras}%): {title[:60]}")

    # Sort descending to insert bottom-up (avoids index shifting)
    injections.sort(key=lambda x: x[0], reverse=True)

    injected = 0
    for target_idx, title, level in injections:
        paras.insert(target_idx, title)
        heading_dict['parts'] = [x + 1 if x >= target_idx else x for x in heading_dict['parts']]
        heading_dict['chapters'] = [x + 1 if x >= target_idx else x for x in heading_dict['chapters']]
        if level == 1:
            heading_dict['parts'].append(target_idx)
        else:
            heading_dict['chapters'].append(target_idx)
        injected += 1

    heading_dict['parts'] = sorted(heading_dict['parts'])
    heading_dict['chapters'] = sorted(heading_dict['chapters'])
    log(f"  Injected {injected}/{len(missing_hints)} chapter headings via even distribution")
    return paras, heading_dict


def format_output_with_levels(paragraphs, heading_dict):
    """Build text with ALL-CAPS headings and extra whitespace for parts."""
    part_set    = set(heading_dict.get('parts', []))
    chapter_set = set(heading_dict.get('chapters', []))
    parts = []

    for i, p in enumerate(paragraphs):
        if i in part_set:
            # Extra blank lines around part headings for TTS pauses
            parts.append("\n\n" + p.upper() + "\n")
        elif i in chapter_set:
            parts.append(p.upper())
        else:
            parts.append(p)

    return "\n\n".join(parts)


def map_bookmarks_to_paragraphs(paragraphs, bookmarks, log):
    """Map PDF bookmarks to paragraph positions using page markers."""
    if not bookmarks:
        return paragraphs, {'parts': [], 'chapters': []}

    # Build page -> paragraph index mapping from markers
    page_to_para = {}
    marker_indices = []
    for i, p in enumerate(paragraphs):
        m = re.match(r'^<<PAGE:(\d+)>>$', p.strip())
        if m:
            page_num = int(m.group(1))
            page_to_para[page_num] = i
            marker_indices.append(i)

    log(f"  Page markers found: {len(page_to_para)} (pages {min(page_to_para.keys()) if page_to_para else '?'}-{max(page_to_para.keys()) if page_to_para else '?'})")

    # Remove page markers from paragraph list (work backwards to preserve indices)
    for i in sorted(marker_indices, reverse=True):
        paragraphs.pop(i)

    # Adjust page_to_para indices after marker removal
    # Each removed marker before a given index shifts it down by 1
    sorted_markers = sorted(marker_indices)
    adjusted_page_to_para = {}
    for page, para_idx in page_to_para.items():
        offset = sum(1 for m_idx in sorted_markers if m_idx < para_idx)
        adjusted_page_to_para[page] = para_idx - offset
    page_to_para = adjusted_page_to_para

    # Also strip any page markers that got merged into paragraph text
    for i in range(len(paragraphs)):
        if '<<PAGE:' in paragraphs[i]:
            paragraphs[i] = re.sub(r'\s*<<PAGE:\d+>>\s*', ' ', paragraphs[i]).strip()

    # Place bookmarks at their page positions
    heading_dict = {'parts': [], 'chapters': []}
    insertions = []  # (para_index, title, level)

    sorted_pages = sorted(page_to_para.keys())

    for bm in bookmarks:
        page = bm['page']
        title = bm['title']
        level = bm['level']

        # Find the closest page marker at or before this page
        target_para = None
        for p in sorted(sorted_pages, reverse=True):
            if p <= page:
                target_para = page_to_para[p]
                break

        # If the bookmark's exact page has no marker, it may be an image-only
        # title page (decorative chapter opener). Check the NEXT page(s) for
        # a marker — the actual chapter text starts on the following page.
        if page not in page_to_para:
            for next_p in sorted_pages:
                if next_p > page:
                    next_para = page_to_para[next_p]
                    if target_para is None or next_para > target_para:
                        target_para = next_para
                        log(f"    (page {page} has no marker — using next page {next_p} -> para {target_para})")
                    break

        if target_para is None:
            target_para = 0

        insertions.append((target_para, title, level, bm['page']))
        log(f"  [bookmark] page {page} -> para {target_para}: {title[:60]}")

    # Content-alignment pass: adjust insertion positions by searching forward
    # from the page-start paragraph to find where the actual section begins.
    # PDF bookmarks point to pages, not paragraphs. When a chapter starts
    # mid-page, the page-start position is still in the previous chapter's text.

    def _norm_bm(text):
        """Normalize bookmark/paragraph text for fuzzy comparison."""
        t = text.strip()
        # Strip markdown heading markers
        t = re.sub(r'^#+\s*', '', t)
        # Strip leading roman numerals with separators: "I.—", "IV. ", "III--"
        t = re.sub(r'^[IVXLC]+[\.\-\—\–:]+\s*', '', t)
        # Strip leading arabic numbers: "1. ", "10) ", "33. "
        t = re.sub(r'^\d+[\.\)\-:]+\s*', '', t)
        # Strip "Chapter " prefix
        t = re.sub(r'^Chapter\s+\d*[\.\s]*', '', t, flags=re.IGNORECASE)
        # Normalize unicode dashes/quotes to ASCII
        t = t.replace('\u2014', '-').replace('\u2013', '-')
        t = t.replace('\u2018', "'").replace('\u2019', "'")
        t = t.replace('\u201c', '"').replace('\u201d', '"')
        # Unify all quote types to a single form for comparison
        t = t.replace('"', "'").replace('`', "'")
        return t.lower().strip()

    # Build sorted page list for search window calculation
    sorted_pages = sorted(page_to_para.keys())

    aligned = []
    for orig_para, title, level, page in insertions:
        # Calculate search window: from page start to next page start
        page_idx = sorted_pages.index(page) if page in sorted_pages else -1
        if page_idx >= 0 and page_idx + 1 < len(sorted_pages):
            next_page = sorted_pages[page_idx + 1]
            window_end = page_to_para[next_page]
        else:
            window_end = min(orig_para + 40, len(paragraphs))

        # Extend window one more page for bookmarks near page boundaries
        if page_idx >= 0 and page_idx + 2 < len(sorted_pages):
            next_next_page = sorted_pages[page_idx + 2]
            window_end = max(window_end, page_to_para[next_next_page])

        norm_title = _norm_bm(title)
        best_idx = None
        best_quality = -1

        if len(norm_title) >= 3:
            for k in range(orig_para, min(window_end, len(paragraphs))):
                para_text = paragraphs[k].strip()
                if not para_text or len(para_text) > 200:
                    continue

                norm_para = _norm_bm(para_text)
                if len(norm_para) < 3:
                    continue

                # Exact match after normalization
                if norm_para == norm_title:
                    best_idx = k
                    best_quality = 4
                    break

                # ALL-CAPS version: normalize the CAPS paragraph and compare
                if para_text.upper() == para_text and len(para_text) > 5:
                    norm_caps = _norm_bm(para_text)
                    if norm_caps == norm_title:
                        best_idx = k
                        best_quality = 3
                        break

                # Prefix match: paragraph starts with 60%+ of normalized title
                min_prefix = max(3, int(len(norm_title) * 0.6))
                if len(norm_title) >= 5 and norm_para.startswith(norm_title[:min_prefix]):
                    if best_quality < 2:
                        best_idx = k
                        best_quality = 2

                # Title starts with paragraph (short heading in body)
                if len(norm_para) >= 5 and norm_title.startswith(norm_para[:min_prefix]):
                    if best_quality < 1:
                        best_idx = k
                        best_quality = 1

                # Containment: title's key words found in a short paragraph
                # Handles "its relation to creation" in "the relation of the godhead to creation"
                if len(norm_title) >= 8 and len(norm_para) < 120:
                    title_words = set(norm_title.split())
                    para_words = set(norm_para.split())
                    # At least 60% of title words must appear in the paragraph
                    overlap = len(title_words & para_words)
                    if len(title_words) >= 3 and overlap >= len(title_words) * 0.6:
                        if best_quality < 1:
                            best_idx = k
                            best_quality = 1

        if best_idx is not None and best_idx != orig_para:
            log(f"    -> aligned to para {best_idx} (was {orig_para}, Q{best_quality})")
            # Replace matched paragraph with the bookmark title (proper casing)
            paragraphs[best_idx] = title
            aligned.append((best_idx, title, level))
        else:
            aligned.append((orig_para, title, level))

    # Separate aligned (in-place replacement) from unaligned (need insertion)
    aligned_in_place = []   # (para_idx, title, level) — body para already replaced
    need_insert = []        # (para_idx, title, level, orig_order) — need insertion
    align_count = 0

    for i, ((orig_para, title, level, page), (final_para, _, _)) in enumerate(zip(insertions, aligned)):
        if final_para != orig_para:
            # Aligned: body paragraph at final_para already has the title text
            aligned_in_place.append((final_para, title, level))
            align_count += 1
        else:
            need_insert.append((orig_para, title, level, i))

    if align_count:
        log(f"  Content-aligned {align_count} bookmarks to body paragraph positions")

    # Record aligned headings directly (no insertion needed)
    for para_idx, title, level in aligned_in_place:
        if level == 1:
            heading_dict['parts'].append(para_idx)
        else:
            heading_dict['chapters'].append(para_idx)

    # --- Collision resolution ---
    # When page markers are sparse, multiple bookmarks map to the same paragraph.
    # Resolve by searching forward from the collision point to find each bookmark's
    # actual chapter start in the body text.
    if need_insert:
        # Sort by target para then original PDF order for collision detection
        need_insert.sort(key=lambda x: (x[0], x[3]))
        collision_resolved = 0

        # Group by target paragraph to find collisions
        i = 0
        while i < len(need_insert):
            group = [need_insert[i]]
            while i + 1 < len(need_insert) and abs(need_insert[i + 1][0] - need_insert[i][0]) <= 2:
                i += 1
                group.append(need_insert[i])
            i += 1

            if len(group) < 2:
                continue

            # First bookmark in the group keeps its position
            search_from = group[0][0] + 1
            for g_idx in range(1, len(group)):
                target, title, level, orig_order = group[g_idx]
                best_match = None

                # Search forward for a paragraph matching this bookmark's title.
                # Use BOTH full title and normalized title (some PDFs strip "Chapter").
                full_title_lower = title.strip().lower()
                norm_title = _norm_bm(title)
                search_limit = min(search_from + 500, len(paragraphs))

                for k in range(search_from, search_limit):
                    para_text = paragraphs[k].strip()
                    if not para_text or len(para_text) > 200:
                        continue

                    para_lower = para_text.lower()

                    # Full title match (case-insensitive) — catches "Chapter Two"
                    if para_lower == full_title_lower:
                        best_match = k
                        break

                    # Full title contained in short paragraph
                    if len(para_text) < 80 and full_title_lower in para_lower:
                        best_match = k
                        break

                    # Normalized match
                    norm_para = _norm_bm(para_text)
                    if len(norm_para) >= 3 and len(norm_title) >= 3:
                        if norm_para == norm_title:
                            best_match = k
                            break
                        min_prefix = max(3, int(len(norm_title) * 0.6))
                        if len(norm_title) >= 5 and norm_para.startswith(norm_title[:min_prefix]):
                            best_match = k
                            break
                        # Word overlap
                        if len(norm_title) >= 8 and len(norm_para) < 120:
                            title_words = set(norm_title.split())
                            para_words = set(norm_para.split())
                            if len(title_words) >= 3 and len(title_words & para_words) >= len(title_words) * 0.6:
                                best_match = k
                                break

                if best_match is not None and best_match != target:
                    # Replace the matched paragraph with the title
                    paragraphs[best_match] = title
                    # Move from need_insert to aligned_in_place
                    if level == 1:
                        heading_dict['parts'].append(best_match)
                    else:
                        heading_dict['chapters'].append(best_match)
                    need_insert[need_insert.index(group[g_idx])] = None  # mark for removal
                    search_from = best_match + 1
                    collision_resolved += 1
                    log(f"    [collision fix] '{title[:50]}' relocated to para {best_match} (was {target})")
                else:
                    # No title match found — keep original position, log warning
                    log(f"    [collision warn] '{title[:50]}' — no body match found, keeping at {target}")
                    search_from = target + 1

        # Remove resolved entries (marked as None)
        need_insert = [x for x in need_insert if x is not None]

        if collision_resolved:
            log(f"  Resolved {collision_resolved} bookmark collision(s)")

    # Sort unaligned insertions descending by para index for bottom-up insertion.
    # For same-index bookmarks: include original PDF outline order (i) in the sort
    # key so that higher-i items are inserted first, and subsequent lower-i items
    # push them down, restoring the correct PDF outline sequence.
    need_insert.sort(key=lambda x: (x[0], x[3]), reverse=True)

    for target_para, title, level, _ in need_insert:
        paragraphs.insert(target_para, title)
        # Shift ALL existing heading indices (both aligned and inserted)
        heading_dict['parts'] = [x + 1 if x >= target_para else x for x in heading_dict['parts']]
        heading_dict['chapters'] = [x + 1 if x >= target_para else x for x in heading_dict['chapters']]
        if level == 1:
            heading_dict['parts'].append(target_para)
        else:
            heading_dict['chapters'].append(target_para)

    heading_dict['parts'] = sorted(heading_dict['parts'])
    heading_dict['chapters'] = sorted(heading_dict['chapters'])

    # Enforce original bookmark page-order: if content alignment caused two
    # bookmarks to swap order (earlier-page bookmark got a later paragraph index),
    # swap their paragraph contents to restore the original sequence.
    all_heading_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])
    # Build page-order list of (bookmark_title, bookmark_page) from the original bookmarks
    bm_by_title = {}
    for bm in bookmarks:
        bm_by_title[bm['title'].strip()] = bm['page']
    # Check each consecutive pair of headings for order violations
    for h in range(len(all_heading_indices) - 1):
        idx_a = all_heading_indices[h]
        idx_b = all_heading_indices[h + 1]
        if idx_a >= len(paragraphs) or idx_b >= len(paragraphs):
            continue
        title_a = paragraphs[idx_a].strip()
        title_b = paragraphs[idx_b].strip()
        page_a = bm_by_title.get(title_a)
        page_b = bm_by_title.get(title_b)
        if page_a is not None and page_b is not None and page_a > page_b:
            # title_a has a later page but earlier paragraph — swap content
            paragraphs[idx_a], paragraphs[idx_b] = paragraphs[idx_b], paragraphs[idx_a]
            log(f"  [order fix] swapped '{title_a[:40]}' and '{title_b[:40]}' to match page order")

    # Heuristic L2 -> L1 promotion for major work divisions.
    # In some PDFs (e.g., CCEL digitizations), major sections like
    # "Introduction", "The Divine Names" are L2 alongside their sub-chapters.
    # Promote an L2 bookmark to L1 when ALL conditions are met:
    #   - 20+ total bookmarks (complex book with likely nested structure)
    #   - title doesn't start with a number or "Chapter"
    #   - title doesn't match front/back matter patterns
    #   - followed by 3+ consecutive L2 bookmarks before the next candidate
    total_bookmarks = len(bookmarks)
    if total_bookmarks > 20:
        _fm_bm_patterns = re.compile(
            r'^(Cover|Contents|Table of Contents|Index|Bibliography|Preface|'
            r'Acknowledgm|Title Page|About|Copyright|Dedication|Appendix|'
            r'Glossar|Abbreviat|Foreword|List of|Notes|Endnotes)',
            re.IGNORECASE
        )
        _numbered_start = re.compile(r'^(\d+[\.\):]?\s|Chapter\s)', re.IGNORECASE)

        # Work on ordered bookmark list to check "followed by 3+ L2" condition
        l2_indices_in_bm = []  # indices into bookmarks[] that are L2
        for bi, bm in enumerate(bookmarks):
            if bm['level'] != 1:
                l2_indices_in_bm.append(bi)

        # Build set of L1 "Part" bookmark indices for the guard below
        _part_bm_indices = set()
        _first_part_bi = None
        for bi2, bm2 in enumerate(bookmarks):
            if bm2['level'] == 1 and re.match(r'^Part\b', bm2['title'].strip(), re.IGNORECASE):
                _part_bm_indices.add(bi2)
                if _first_part_bi is None:
                    _first_part_bi = bi2

        promoted = []
        for pos, bi in enumerate(l2_indices_in_bm):
            title = bookmarks[bi]['title'].strip()
            # Skip numbered/chapter headings
            if _numbered_start.match(title):
                continue
            # Skip front/back matter
            if _fm_bm_patterns.match(title):
                continue
            # Guard: NEVER promote an L2 that appears BEFORE the first Part heading.
            # Bookmarks before the first Part are introductory material, not Part-level.
            if _first_part_bi is not None and bi < _first_part_bi:
                continue
            # Guard: NEVER promote an L2 that follows a Part heading.
            # An L2 after a Part is correctly nested as a chapter within that part.
            preceding_l1 = None
            for check_bi in range(bi - 1, -1, -1):
                if bookmarks[check_bi]['level'] == 1:
                    preceding_l1 = check_bi
                    break
            if preceding_l1 is not None and preceding_l1 in _part_bm_indices:
                continue
            # Count consecutive L2 bookmarks following this one
            followers = 0
            for next_pos in range(pos + 1, len(l2_indices_in_bm)):
                next_bi = l2_indices_in_bm[next_pos]
                next_title = bookmarks[next_bi]['title'].strip()
                # Stop counting if we hit another promotion candidate
                if (not _numbered_start.match(next_title) and
                    not _fm_bm_patterns.match(next_title) and
                    next_bi == l2_indices_in_bm[next_pos]):
                    # Check if this next item also qualifies as a section head
                    # by having 3+ followers itself — if so, it's the next group
                    remaining = len(l2_indices_in_bm) - next_pos - 1
                    if remaining >= 3:
                        break
                followers += 1
            if followers >= 3:
                promoted.append((bi, title))

        # Apply promotions
        if promoted:
            for bi, title in promoted:
                # Find the heading index in paragraphs for this bookmark
                for idx in heading_dict['chapters'][:]:
                    if idx < len(paragraphs) and paragraphs[idx].strip() == title.strip():
                        heading_dict['chapters'].remove(idx)
                        heading_dict['parts'].append(idx)
                        log(f"  [promote L2->L1] '{title[:60]}' (followed by 3+ sub-items)")
                        break
            heading_dict['parts'] = sorted(heading_dict['parts'])

    # Heuristic L1 -> L2 demotion for numbered bookmarks that belong in a sequence.
    # Some PDFs (e.g., CCEL) wrongly mark one numbered item as L1 when siblings
    # are L2. E.g., "10. Bibliography" at L1 while "1. The Author" through
    # "9. Conclusion" are all L2. Demote if:
    #   - Title starts with a number (like "10." or "10)")
    #   - Other numbered titles in the sequence exist at L2
    if heading_dict['parts']:
        _num_prefix = re.compile(r'^(\d+)[\.\):\s]')
        # Collect numbered parts and numbered chapters
        numbered_parts = []  # (paragraph_index, number, title)
        for idx in heading_dict['parts']:
            if idx < len(paragraphs):
                title = paragraphs[idx].strip()
                m = _num_prefix.match(title)
                if m:
                    numbered_parts.append((idx, int(m.group(1)), title))

        numbered_chapters = set()
        for idx in heading_dict['chapters']:
            if idx < len(paragraphs):
                title = paragraphs[idx].strip()
                m = _num_prefix.match(title)
                if m:
                    numbered_chapters.add(int(m.group(1)))

        demoted = []
        for idx, num, title in numbered_parts:
            # Check if other numbers in the sequence exist as L2 chapters
            nearby_in_chapters = sum(1 for n in numbered_chapters if abs(n - num) <= num)
            if nearby_in_chapters >= 2:
                demoted.append((idx, title))

        for idx, title in demoted:
            heading_dict['parts'].remove(idx)
            heading_dict['chapters'].append(idx)
            log(f"  [demote L1->L2] '{title[:60]}' (other numbered items in sequence are L2)")
        if demoted:
            heading_dict['chapters'] = sorted(heading_dict['chapters'])

    total = len(heading_dict['parts']) + len(heading_dict['chapters'])
    log(f"  Placed {total} bookmarks as chapter headings")
    return paragraphs, heading_dict


def ai_detect_subheadings(paragraphs, log, api_key=None, bookmark_titles=None, heading_indices=None, has_bookmarks=True):
    """
    AI Quality Pass Phase 3 — Sub-heading Detection.

    Identifies section sub-headings extracted as plain paragraphs and
    promotes them to ### (h3) format for Kindle TOC third-level nesting.
    Only activates for books WITHOUT PDF bookmarks.
    """
    _empty_stats = {}
    if has_bookmarks:
        log("  AI Sub-headings: skipped (book has PDF bookmarks — using bookmark TOC structure)")
        return paragraphs, _empty_stats

    _h_indices = heading_indices or set()
    _bm_titles = set()
    if bookmark_titles:
        for t in bookmark_titles:
            _bm_titles.add(t.strip().lower())

    # Citation/bibliography pattern to exclude
    _cite_pattern = re.compile(
        r'\b(pp?\.\s*\d|vol\.\s*\d|\d{4}[a-z]?\)|eds?\.\s|trans\.\s|'
        r'University Press|Cambridge:|Oxford:|New York:)', re.IGNORECASE
    )

    # --- Step 1: Heuristic pre-filter ---
    candidates = []
    for i, p in enumerate(paragraphs):
        text = p.strip()
        if not text or len(text) < 10 or len(text) > 100:
            continue
        if text.startswith('#'):
            continue
        if i in _h_indices:
            continue
        # Skip if it's a known bookmark title
        if text.lower() in _bm_titles:
            continue
        # Skip if ends with sentence-ending punctuation
        if text[-1] in '.!?;':
            continue
        # Skip bibliography/citation patterns
        if _cite_pattern.search(text):
            continue

        # Must be followed by a body paragraph (100+ chars)
        has_body_after = False
        for j in range(i + 1, min(i + 3, len(paragraphs))):
            nxt = paragraphs[j].strip()
            if nxt and not nxt.startswith('#') and len(nxt) > 100:
                has_body_after = True
                break
        if not has_body_after:
            continue

        # Priority signals
        is_all_caps = text == text.upper() and any(c.isalpha() for c in text)
        is_title_case = text == text.title() or (text[0].isupper() and sum(1 for w in text.split() if w[0].isupper()) > len(text.split()) * 0.6)
        has_colon = ':' in text and len(text.split(':')[0]) < 40
        # Preceded by sentence-ending punctuation (natural break)
        preceded_by_break = False
        if i > 0:
            prev = paragraphs[i - 1].strip()
            if prev and prev[-1] in '.!?"\u201d':
                preceded_by_break = True

        priority = sum([is_all_caps, is_title_case, has_colon, preceded_by_break])

        candidates.append({
            'index': i,
            'text': text,
            'priority': priority,
            'context_before': paragraphs[i - 1].strip()[-100:] if i > 0 else '',
            'context_after': paragraphs[i + 1].strip()[:100] if i + 1 < len(paragraphs) else '',
        })

    if not candidates:
        log("  AI Sub-headings: no candidates detected")
        return paragraphs, _empty_stats

    # Sort by priority descending, cap at 100 candidates (5 API calls × 20)
    candidates.sort(key=lambda c: c['priority'], reverse=True)
    total_candidates = len(candidates)
    max_candidates = 100
    if len(candidates) > max_candidates:
        candidates = candidates[:max_candidates]

    _model = _load_api_model("haiku")
    log(f"  AI Sub-headings: {total_candidates} candidates detected"
        + (f" (processing top {len(candidates)})" if total_candidates > max_candidates else ""))

    # --- Step 2: Send to the configured text LLM for verification ---
    batch_size = 20
    confirmed_headings = []

    for batch_start in range(0, len(candidates), batch_size):
        batch = candidates[batch_start:batch_start + batch_size]
        batch_text = "\n\n".join(
            f"[Candidate {j}] (paragraph {c['index']})\n"
            f"PRECEDING: ...{c['context_before']}\n"
            f">>> {c['text']}\n"
            f"FOLLOWING: {c['context_after']}..."
            for j, c in enumerate(batch)
        )

        prompt = f"""Analyze these {len(batch)} candidate paragraphs from a book. For each, determine if it is a section sub-heading (introducing a new topic or section) or regular body text.

{batch_text}

A section heading is typically:
- Short and descriptive (like a title)
- ALL CAPS or Title Case
- Followed by body text on a new topic
- NOT a sentence fragment, quote, or citation

Return a JSON object with:
- "headings": array of objects, each with:
  - "index": candidate index (0-based in this batch)
  - "is_heading": boolean
  - "confidence": "high", "medium", or "low"
  - "heading_text": the cleaned heading text (only if is_heading is true)"""

        try:
            content_text = request_text(
                system_prompt="You are analyzing paragraphs from a book to identify section "
                        "sub-headings extracted as plain text. Return ONLY valid JSON, "
                        "no markdown or explanation.",
                user_message=prompt,
                max_tokens=1500, cloud_model=_model, api_key=api_key, log=log,
            )
            if content_text.startswith('```'):
                content_text = content_text.split('\n', 1)[1] if '\n' in content_text else content_text[3:]
                if content_text.endswith('```'):
                    content_text = content_text[:-3]
                content_text = content_text.strip()
            result = json.loads(content_text)

            for h in result.get('headings', []):
                idx = h.get('index', -1)
                if 0 <= idx < len(batch) and h.get('is_heading') and h.get('confidence') in ('high', 'medium'):
                    candidate = batch[idx]
                    heading_text = h.get('heading_text', candidate['text'])
                    confirmed_headings.append({
                        'para_index': candidate['index'],
                        'heading_text': heading_text,
                        'confidence': h['confidence'],
                    })

        except Exception as e:
            log(f"  AI Sub-headings: API call failed ({e}) — skipping batch")
            continue

    # --- Step 3: Apply heading promotion ---
    subheadings_detected = 0
    for h in confirmed_headings:
        idx = h['para_index']
        if idx < len(paragraphs):
            paragraphs[idx] = f"### {h['heading_text']}"
            subheadings_detected += 1
            log(f"  [subheading] para {idx}: '{h['heading_text']}'")

    subheadings_skipped = total_candidates - subheadings_detected
    log(f"  AI Sub-headings: {subheadings_detected}/{total_candidates} headings promoted to h3 "
        f"({subheadings_skipped} skipped)")

    subheading_stats = {
        'subheading_candidates': total_candidates,
        'subheadings_detected': subheadings_detected,
        'subheadings_skipped': subheadings_skipped,
    }

    return paragraphs, subheading_stats


def ai_rejoin_fragments(paragraphs, log, api_key=None, heading_indices=None):
    """
    AI-powered paragraph rejoining for page-boundary truncation.

    Detects candidate fragment pairs (truncated paragraph + continuation),
    sends to the configured text LLM for verification, and joins confirmed pairs.
    Runs AFTER fix_ocr_artifacts() but BEFORE chapter heading detection.
    """
    import statistics

    _empty_stats = {}

    _h_indices = heading_indices or set()

    # --- Step 1: Detect candidate fragment pairs ---
    # Calculate median paragraph length for relative-length check
    para_lengths = [len(p.strip()) for p in paragraphs if p.strip() and not p.strip().startswith('#') and len(p.strip()) > 30]
    if len(para_lengths) < 10:
        log("  AI Rejoin: skipped (too few paragraphs)")
        return paragraphs, _empty_stats
    median_len = statistics.median(para_lengths)

    # Continuation-start words
    _cont_words = {
        'and', 'or', 'but', 'which', 'that', 'who', 'whom', 'where', 'when',
        'because', 'however', 'therefore', 'moreover', 'furthermore', 'thus',
        'nevertheless', 'although', 'though', 'while', 'since', 'unless',
        'yet', 'so', 'nor', 'for', 'as', 'than', 'whether', 'after',
        'before', 'until', 'once', 'whereas', 'whereby', 'therein',
    }

    candidates = []
    for i in range(len(paragraphs) - 1):
        para_a = paragraphs[i].strip()
        para_b = paragraphs[i + 1].strip()

        # Skip headings, empty, very short
        if not para_a or not para_b or len(para_a) < 10 or len(para_b) < 10:
            continue
        if para_a.startswith('#') or para_b.startswith('#'):
            continue
        if i in _h_indices or (i + 1) in _h_indices:
            continue

        # Check if para_a looks truncated
        is_truncated = False
        reason = ''

        # Ends mid-word (letter with no punctuation)
        if para_a[-1].isalpha() and not para_a.endswith(('etc', 'Jr', 'Sr', 'Dr', 'Mr', 'Mrs', 'Ms', 'St', 'vs')):
            last_word = para_a.split()[-1] if para_a.split() else ''
            if len(last_word) < 12:  # short last word = likely truncated
                is_truncated = True
                reason = 'ends mid-word'

        # Ends with opening quote never closed
        if not is_truncated and para_a.count('"') % 2 == 1 and para_a.rstrip()[-1] == '"':
            is_truncated = True
            reason = 'unclosed quote'

        # Ends with conjunction/comma/semicolon
        if not is_truncated:
            last_token = para_a.rstrip().rstrip('"\'').rstrip()
            if last_token and last_token[-1] in (',', ';'):
                is_truncated = True
                reason = f'ends with {last_token[-1]}'
            last_word_lower = para_a.split()[-1].lower().rstrip('.,;:') if para_a.split() else ''
            if last_word_lower in ('and', 'or', 'but', 'that', 'which', 'the', 'a', 'an', 'of', 'in', 'to', 'for'):
                is_truncated = True
                reason = f'ends with "{last_word_lower}"'

        # Short paragraph without terminal punctuation
        if not is_truncated and len(para_a) < median_len * 0.4:
            if para_a[-1] not in '.!?:"\u201d':
                is_truncated = True
                reason = 'short + no terminal punct'

        # Ends with hyphen
        if not is_truncated and para_a.rstrip()[-1] == '-':
            is_truncated = True
            reason = 'ends with hyphen'

        if not is_truncated:
            continue

        # Check if para_b looks like a continuation
        is_continuation = False
        first_char = para_b[0] if para_b else ''
        first_word = para_b.split()[0].lower().rstrip('.,;:') if para_b.split() else ''

        if first_char.islower():
            is_continuation = True
        elif first_word in _cont_words:
            is_continuation = True
        elif first_char in (')', ']', '\u201d', '"'):
            is_continuation = True
        # If para_a ends mid-word, any continuation is valid
        elif reason == 'ends mid-word':
            is_continuation = True

        if is_continuation:
            candidates.append({
                'index_a': i,
                'index_b': i + 1,
                'end_a': para_a[-200:],
                'start_b': para_b[:200],
                'reason': reason,
            })

    if not candidates:
        log("  AI Rejoin: no candidate fragment pairs detected")
        return paragraphs, _empty_stats

    # Cap at 150 candidates (10 API calls × 15 pairs)
    total_candidates = len(candidates)
    max_candidates = 150
    remaining_beyond_cap = max(0, total_candidates - max_candidates)
    if len(candidates) > max_candidates:
        candidates = candidates[:max_candidates]

    _model = _load_api_model("haiku")
    log(f"  AI Rejoin: {total_candidates} candidate pairs detected"
        + (f" (processing first {len(candidates)}, {remaining_beyond_cap} beyond cap)" if remaining_beyond_cap else ""))

    # --- Step 2: Send candidates to the configured text LLM for verification ---
    batch_size = 15
    all_joins = []

    for batch_start in range(0, len(candidates), batch_size):
        batch = candidates[batch_start:batch_start + batch_size]
        batch_text = "\n\n".join(
            f"[Pair {j}] (reason: {c['reason']})\n"
            f"END OF PARAGRAPH {c['index_a']}:\n...{c['end_a']}\n"
            f"START OF PARAGRAPH {c['index_b']}:\n{c['start_b']}..."
            for j, c in enumerate(batch)
        )

        prompt = f"""These {len(batch)} paragraph pairs were split at PDF page boundaries during text extraction. For each pair, determine if Paragraph B is a continuation of Paragraph A (they should be joined) or if they are intentionally separate paragraphs.

{batch_text}

Return a JSON object with:
- "joins": array of objects, each with:
  - "pair_index": integer (0-based index in this batch)
  - "should_join": boolean
  - "confidence": "high", "medium", or "low"

Only mark should_join as true when you are confident the paragraphs were split mid-sentence or mid-thought by a page break. Separate paragraphs that happen to have related content should NOT be joined."""

        try:
            content_text = request_text(
                system_prompt="You are a text extraction repair tool. Determine if paragraph "
                        "pairs were split at page boundaries and should be rejoined. "
                        "Return ONLY valid JSON, no markdown or explanation.",
                user_message=prompt,
                max_tokens=1500, cloud_model=_model, api_key=api_key, log=log,
            )
            if content_text.startswith('```'):
                content_text = content_text.split('\n', 1)[1] if '\n' in content_text else content_text[3:]
                if content_text.endswith('```'):
                    content_text = content_text[:-3]
                content_text = content_text.strip()
            result = json.loads(content_text)
            joins = result.get('joins', [])

            for join_info in joins:
                pair_idx = join_info.get('pair_index', -1)
                if 0 <= pair_idx < len(batch):
                    candidate = batch[pair_idx]
                    candidate['should_join'] = join_info.get('should_join', False)
                    candidate['confidence'] = join_info.get('confidence', 'low')
                    all_joins.append(candidate)

        except Exception as e:
            log(f"  AI Rejoin: API call failed ({e}) — skipping batch")
            continue

    # --- Step 3: Apply joins (bottom to top) ---
    joins_to_apply = [
        c for c in all_joins
        if c.get('should_join') and c.get('confidence') in ('high', 'medium')
    ]
    # Sort by index_b descending so joining doesn't shift remaining indices
    joins_to_apply.sort(key=lambda c: c['index_b'], reverse=True)

    # Prevent overlapping joins (if para X is in two pairs, only join the first)
    used_indices = set()
    filtered_joins = []
    for c in joins_to_apply:
        if c['index_a'] not in used_indices and c['index_b'] not in used_indices:
            filtered_joins.append(c)
            used_indices.add(c['index_a'])
            used_indices.add(c['index_b'])
    joins_to_apply = filtered_joins

    rejoin_applied = 0
    for c in joins_to_apply:
        idx_a = c['index_a']
        idx_b = c['index_b']
        para_a = paragraphs[idx_a].rstrip()
        para_b = paragraphs[idx_b].lstrip()

        # Join: strip hyphen if para_a ends with one, otherwise space-join
        if para_a.endswith('-'):
            joined = para_a[:-1] + para_b
        else:
            joined = para_a + ' ' + para_b

        paragraphs[idx_a] = joined
        paragraphs[idx_b] = ''  # empty the continuation paragraph
        rejoin_applied += 1
        end_preview = para_a[-40:].replace('\n', ' ')
        start_preview = para_b[:40].replace('\n', ' ')
        log(f"  [rejoin] para {idx_a}+{idx_b}: '...{end_preview}' + '{start_preview}...'")

    rejoin_skipped = len(all_joins) - rejoin_applied
    log(f"  AI Rejoin: {rejoin_applied}/{total_candidates} fragments rejoined "
        f"({rejoin_skipped} skipped"
        + (f", {remaining_beyond_cap} beyond cap)" if remaining_beyond_cap else ")"))

    rejoin_stats = {
        'rejoin_candidates': total_candidates,
        'rejoin_applied': rejoin_applied,
        'rejoin_skipped': rejoin_skipped,
        'rejoin_beyond_cap': remaining_beyond_cap,
    }

    return paragraphs, rejoin_stats


def ai_quality_pass(paragraphs, log, api_key=None, apply_fixes=False):
    """
    AI Quality Pass — detection and optional fix application.

    Samples paragraphs and uses the configured text LLM for quality analysis.
    Returns (paragraphs, quality_report_dict).

    When apply_fixes=False (default): detection only — scores and reports
    issues but does NOT modify paragraphs.
    When apply_fixes=True: applies fixes with guardrails (length check,
    word-overlap check) to prevent content substitution.
    """

    # --- Sampling ---
    # Collect non-empty, non-heading paragraphs with original indices
    candidates = []
    for i, p in enumerate(paragraphs):
        s = p.strip()
        if s and not s.startswith('#') and len(s) > 30:
            candidates.append((i, s))

    if len(candidates) < 5:
        log("  AI Quality Pass: skipped (fewer than 5 eligible paragraphs)")
        return paragraphs, {}

    sample_size = min(20, max(5, int(len(candidates) * 0.10)))

    # Must-include indices within candidates list
    sampled_set = set()
    # First and last
    sampled_set.add(0)
    sampled_set.add(len(candidates) - 1)
    # Longest paragraph
    longest_idx = max(range(len(candidates)), key=lambda x: len(candidates[x][1]))
    sampled_set.add(longest_idx)
    # Shortest over 50 chars
    short_candidates = [x for x in range(len(candidates)) if len(candidates[x][1]) > 50]
    if short_candidates:
        shortest_idx = min(short_candidates, key=lambda x: len(candidates[x][1]))
        sampled_set.add(shortest_idx)

    # 3 from first 5%
    first_5pct = max(1, len(candidates) // 20)
    for j in range(0, min(first_5pct, len(candidates)), max(1, first_5pct // 3)):
        sampled_set.add(j)
        if len(sampled_set) >= 4:
            break

    # 3 from last 5%
    last_start = len(candidates) - first_5pct
    for j in range(max(0, last_start), len(candidates), max(1, first_5pct // 3)):
        sampled_set.add(j)

    # Fill remaining from evenly spaced middle
    remaining = sample_size - len(sampled_set)
    if remaining > 0:
        middle_start = first_5pct
        middle_end = len(candidates) - first_5pct
        if middle_end > middle_start:
            step = max(1, (middle_end - middle_start) // remaining)
            for j in range(middle_start, middle_end, step):
                sampled_set.add(j)
                if len(sampled_set) >= sample_size:
                    break

    # Build sample list with original paragraph indices
    samples = []
    for ci in sorted(sampled_set):
        if ci < len(candidates):
            para_idx, text = candidates[ci]
            samples.append({'paragraph_index': para_idx, 'text': text[:500]})

    _model = _load_api_model("haiku")
    log(f"  AI Quality Pass: sampling {len(samples)} of {len(candidates)} paragraphs")

    # --- Rules-based quality gate ---
    # Check sampled paragraphs for known extraction artifacts.
    # If zero regex issues detected, skip the AI call entirely.
    _artifact_patterns = [
        (re.compile(r'(?<=[a-z])(?=[A-Z][a-z])'), 'missing_space'),       # camelCase mid-word splits
        (re.compile(r'\b\w+\s-\s\n?\s*\w+\b'), 'hyphen_split'),           # hyphenated line breaks kept
        (re.compile(r'[\ufb01\ufb02\ufb00\ufb03\ufb04]'), 'ligature_chars'),  # unresolved ligatures
        (re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]'), 'control_chars'),  # control characters
        (re.compile(r'[^\x00-\x7f]{3,}'), 'encoding_garble'),             # 3+ consecutive non-ASCII (potential garble)
        (re.compile(r'\b(\w)\s(\w)\s(\w)\s(\w)\b'), 'spaced_letters'),    # s p a c e d out letters
        (re.compile(r'(\w)\1{4,}'), 'repeated_chars'),                     # 5+ repeated characters
    ]

    _gate_issues = 0
    for s in samples:
        for _pat, _name in _artifact_patterns:
            if _pat.search(s['text']):
                _gate_issues += 1
                break  # one issue per paragraph is enough to count

    if _gate_issues == 0 and not apply_fixes:
        log(f"  AI Quality Pass: rules-based gate passed (0/{len(samples)} sampled paragraphs "
            f"had regex artifacts) — skipping API call")
        return paragraphs, {"gate_skipped": True, "gate_checked": len(samples), "gate_issues": 0}
    elif _gate_issues > 0:
        log(f"  AI Quality Pass: rules-based gate found {_gate_issues}/{len(samples)} paragraphs "
            f"with potential artifacts — proceeding to AI analysis")

    # --- Build API request ---
    sample_text = "\n\n".join(
        f"[Paragraph {s['paragraph_index']}]\n{s['text']}"
        for s in samples
    )

    system_prompt = (
        "You are a PDF text extraction quality checker. Analyze sampled paragraphs "
        "from a book and identify extraction artifacts. Return ONLY valid JSON, "
        "no markdown formatting, code fences, or explanation. "
        "When scoring, focus on body text paragraphs only. Index entries, "
        "bibliographic citations, and footnote references are expected to have "
        "irregular formatting — do not count these as extraction issues. "
        "For orphaned_fragment issues, only suggest fixes that complete a clearly "
        "truncated word (e.g., 'the r' → 'the rock'). NEVER add words or phrases "
        "that aren't clearly implied by the truncation. If you cannot determine "
        "the exact missing characters with high confidence, set fix to null and "
        "flag for manual review."
    )

    user_prompt = f"""Analyze these {len(samples)} paragraphs sampled from a PDF-extracted book. Identify any text extraction artifacts.

{sample_text}

For each issue found in the samples, estimate how many total occurrences likely exist in the full text (the book has {len(candidates)} body paragraphs total, you are seeing {len(samples)} samples). A pattern appearing in multiple samples is likely systematic — estimate higher total occurrences proportionally.

Classify each issue severity:
- "critical": makes text unreadable (garbled text, major content loss, sentences that make no sense)
- "moderate": readable but noticeable (split words like "aft er", orphaned headers, running headers bleeding into text, truncated words)
- "minor": cosmetic only (extra whitespace, minor formatting inconsistencies)

Note: split_word and running_header issues are ALWAYS at least "moderate" severity.

Return a JSON object with:
- "issues": array of objects, each with:
  - "type": one of "split_word", "orphaned_fragment", "footnote_number", "running_header", "garbled_text", "encoding_artifact"
  - "severity": one of "critical", "moderate", "minor"
  - "text": the problematic text (short excerpt)
  - "fix": suggested correction (or null if unclear)
  - "paragraph_index": the paragraph number from the sample
  - "estimated_total_occurrences": integer estimate for the full text
- "recommendations": array of strings with overall suggestions

Do NOT include a "quality_score" field — the score will be calculated separately.
Remember: index entries, bibliographic citations, and footnote references have inherently irregular formatting — do NOT flag these as issues.
Only flag clear extraction artifacts in body text, not the author's original formatting choices."""

    # --- Send API request ---
    try:
        content_text = request_text(
            system_prompt=system_prompt,
            user_message=user_prompt,
            max_tokens=2000, cloud_model=_model, api_key=api_key, log=log,
        )
    except Exception as e:
        log(f"  AI Quality Pass: API request failed ({e}) — skipping")
        return paragraphs, {}

    # --- Parse response ---
    try:
        # Strip markdown code fences if present
        content_text = content_text.strip()
        if content_text.startswith('```'):
            content_text = content_text.split('\n', 1)[1] if '\n' in content_text else content_text[3:]
            if content_text.endswith('```'):
                content_text = content_text[:-3]
            content_text = content_text.strip()
        report = json.loads(content_text)
    except (KeyError, IndexError, json.JSONDecodeError) as e:
        log(f"  AI Quality Pass: failed to parse API response ({e}) — skipping")
        return paragraphs, {}

    # --- Calculate original score deterministically ---
    import math
    issues = report.get('issues', [])
    recommendations = report.get('recommendations', [])

    def _calc_score(issue_list):
        """Deterministic quality score from issue list."""
        severity_penalty = {'critical': 10, 'moderate': 3, 'minor': 1}
        s = 100.0
        for iss in issue_list:
            sev = iss.get('severity', 'moderate')
            base = severity_penalty.get(sev, 3)
            est = iss.get('estimated_total_occurrences', 1)
            mult = 1.0 + min(0.5, math.log10(max(est, 1)) * 0.25)
            s -= base * mult
        return max(0, min(100, int(round(s))))

    original_score = _calc_score(issues)
    log(f"  AI Quality Pass: original score {original_score}/100, {len(issues)} issue(s)")

    # --- Log scan results ---
    for issue in issues[:20]:
        itype = issue.get('type', '?')
        isev = issue.get('severity', '?')
        itext = issue.get('text', '')[:60]
        ifix = issue.get('fix', '')
        ipara = issue.get('paragraph_index', '?')
        iest = issue.get('estimated_total_occurrences', '?')
        fix_str = f" -> {ifix}" if ifix else ""
        log(f"    [{isev}/{itype}] para {ipara}: \"{itext}\"{fix_str} (est. {iest} total)")
    if len(issues) > 20:
        log(f"    ... and {len(issues) - 20} more issues")
    for rec in recommendations:
        log(f"    [rec] {rec}")

    # --- Detection-only mode: return score and report without modifying text ---
    if not apply_fixes:
        log("  AI Quality Pass: detection only (use --apply-ai-fixes to enable fix application)")
        report['original_score'] = original_score
        report['quality_score'] = original_score
        report['final_score'] = original_score
        report['total_fixes'] = 0
        report['fixes_applied'] = 0
        report['fixes_flagged'] = 0
        return paragraphs, report

    # --- Fix validation guardrails ---
    def _validate_fix(issue_text, fix_text, paragraph_text, log_prefix=""):
        """
        Validate a proposed fix against guardrails to prevent content substitution.

        Returns (is_valid, rejection_reason).
        Guardrails:
        - Length difference: fix must be within 20% of original length
        - Word overlap: at least 60% of fix words must appear in original text
          or surrounding paragraph context
        """
        # Length guardrail: reject if fix length differs by more than 20%
        orig_len = len(issue_text)
        fix_len = len(fix_text)
        if orig_len > 0:
            length_ratio = abs(fix_len - orig_len) / orig_len
            if length_ratio > 0.20:
                return False, f"length change {length_ratio:.0%} exceeds 20% limit ({orig_len} -> {fix_len} chars)"

        # Word-overlap guardrail: at least 60% of fix words must appear
        # in the original issue text or the surrounding paragraph
        fix_words = set(fix_text.lower().split())
        context_words = set(issue_text.lower().split()) | set(paragraph_text.lower().split())
        if fix_words:
            overlap = len(fix_words & context_words) / len(fix_words)
            if overlap < 0.60:
                return False, f"word overlap {overlap:.0%} below 60% threshold"

        return True, ""

    # --- Phase 2: Apply fixes ---
    log("  Phase 2: applying fixes with guardrails (20% length, 60% word overlap)...")
    fixes_applied = 0
    fixes_flagged = 0

    for issue in issues:
        fix_text = issue.get('fix')
        issue_text = issue.get('text', '')
        para_idx = issue.get('paragraph_index')

        if not fix_text or para_idx is None:
            # No fix available — flag for manual review
            issue['applied'] = False
            issue['needs_review'] = True
            fixes_flagged += 1
            itype = issue.get('type', '?')
            log(f"  [AI flag] para {para_idx}: {itype} — needs manual review")
            continue

        # BUG 1 guard: prevent AI hallucination on orphaned_fragment fixes.
        # If the fix adds more than 3 characters beyond the original text,
        # the AI is likely guessing/inventing content rather than completing
        # a clearly truncated word.
        if issue.get('type') == 'orphaned_fragment':
            added_chars = len(fix_text) - len(issue_text)
            if added_chars > 3:
                issue['applied'] = False
                issue['needs_review'] = True
                fixes_flagged += 1
                log(f"  [AI skip] para {para_idx}: orphaned_fragment fix adds {added_chars} chars "
                    f"(>{3} limit) — likely hallucinated, flagging for review")
                continue

        # Safety check: verify the issue text exists in the paragraph
        if para_idx < 0 or para_idx >= len(paragraphs):
            issue['applied'] = False
            issue['needs_review'] = True
            fixes_flagged += 1
            log(f"  [AI flag] para {para_idx}: out of range — skipped")
            continue

        para = paragraphs[para_idx]

        # Guardrail: validate fix before applying (length + word overlap)
        is_valid, rejection_reason = _validate_fix(issue_text, fix_text, para)
        if not is_valid:
            issue['applied'] = False
            issue['needs_review'] = True
            issue['rejection_reason'] = rejection_reason
            fixes_flagged += 1
            log(f"  [AI reject] para {para_idx}: {rejection_reason} "
                f"— '{issue_text[:40]}' → '{fix_text[:40]}'")
            continue

        if issue_text not in para:
            # Try case-insensitive match as fallback
            lower_para = para.lower()
            lower_issue = issue_text.lower()
            if lower_issue in lower_para:
                # Find the actual-case version in the paragraph
                start = lower_para.index(lower_issue)
                actual_text = para[start:start + len(issue_text)]
                paragraphs[para_idx] = para[:start] + fix_text + para[start + len(issue_text):]
                issue['applied'] = True
                issue['needs_review'] = False
                fixes_applied += 1
                log(f"  [AI fix] para {para_idx}: '{actual_text}' → '{fix_text}'")
            else:
                issue['applied'] = False
                issue['needs_review'] = True
                fixes_flagged += 1
                log(f"  [AI flag] para {para_idx}: text '{issue_text[:40]}' not found — skipped")
        else:
            paragraphs[para_idx] = para.replace(issue_text, fix_text, 1)
            issue['applied'] = True
            issue['needs_review'] = False
            fixes_applied += 1
            log(f"  [AI fix] para {para_idx}: '{issue_text}' → '{fix_text}'")

    sample_fixes = fixes_applied
    log(f"  Phase 2 sample fixes: {sample_fixes} applied, {fixes_flagged} flagged for review")

    # --- Phase 2a: Global pattern propagation ---
    # Collect successful split_word / encoding_artifact fixes as patterns
    global_patterns = {}
    for issue in issues:
        if issue.get('applied') and issue.get('type') in ('split_word', 'encoding_artifact'):
            issue_text = issue.get('text', '')
            fix_text = issue.get('fix', '')
            if issue_text and fix_text and issue_text != fix_text:
                global_patterns[issue_text] = fix_text

    global_fixes = 0
    if global_patterns:
        log(f"  Global fix: propagating {len(global_patterns)} pattern(s) across all {len(paragraphs)} paragraphs")
        # Track which paragraphs were already fixed by the sample pass
        sample_fixed_paras = {}
        for issue in issues:
            if issue.get('applied'):
                idx = issue.get('paragraph_index')
                txt = issue.get('text', '')
                sample_fixed_paras.setdefault(idx, set()).add(txt)

        for pattern, replacement in global_patterns.items():
            for i in range(len(paragraphs)):
                # Re-read current paragraph text (may have been modified by
                # a previous pattern — BUG 2 fix: prevents double-application)
                para = paragraphs[i]
                if pattern not in para:
                    continue
                # Skip if this exact paragraph+pattern was already fixed
                if i in sample_fixed_paras and pattern in sample_fixed_paras[i]:
                    continue
                # BUG 2 guard: verify the replacement won't create a stutter
                # by checking if replacement text already exists at the match site.
                # e.g., "Ultimate" → "Ultimately" on text that already has "Ultimately"
                # would produce "Ultimatelyly".
                if replacement in para and pattern in replacement:
                    # The replacement text is already present AND the pattern
                    # is a substring of the replacement — skip to prevent stutter
                    continue
                count = para.count(pattern)
                paragraphs[i] = para.replace(pattern, replacement)
                global_fixes += count
                # Track this paragraph as modified to prevent re-application
                sample_fixed_paras.setdefault(i, set()).add(pattern)
                log(f"  [AI global fix] para {i}: '{pattern}' → '{replacement}'"
                    + (f" ({count}x)" if count > 1 else ""))

        log(f"  Global fix complete: {global_fixes} additional replacement(s)")
    else:
        log("  Global fix: no propagatable patterns found")

    # --- Phase 2b: Targeted verification pass (Call 3) ---
    if fixes_applied > 0:
        log("  AI Quality Pass: verifying fixes (Call 3)...")
        # Collect fixed paragraphs with surrounding context
        fixed_indices = set()
        for issue in issues:
            if issue.get('applied'):
                fixed_indices.add(issue['paragraph_index'])

        verify_samples = []
        for idx in sorted(fixed_indices):
            context_before = paragraphs[idx - 1][:200] if idx > 0 else ""
            context_after = paragraphs[idx + 1][:200] if idx < len(paragraphs) - 1 else ""
            verify_samples.append({
                'paragraph_index': idx,
                'context_before': context_before,
                'text': paragraphs[idx][:600],
                'context_after': context_after,
            })

        verify_text = "\n\n".join(
            f"[Paragraph {s['paragraph_index']}]\n"
            f"BEFORE: {s['context_before']}\n"
            f">>> {s['text']}\n"
            f"AFTER: {s['context_after']}"
            for s in verify_samples
        )

        verify_prompt = f"""These {len(verify_samples)} paragraphs had text extraction fixes applied. Verify the fixes look correct and flag any remaining issues in these specific paragraphs.

{verify_text}

Return a JSON object with:
- "verification": "pass" or "fail"
- "remaining_issues": array of objects (same format as before: type, severity, text, fix, paragraph_index, estimated_total_occurrences), only for NEW issues not already reported
- "notes": array of strings with any observations"""

        try:
            vcontent = request_text(
                system_prompt="You are a PDF text extraction quality checker verifying "
                        "that automated fixes were applied correctly. Return ONLY "
                        "valid JSON, no markdown formatting, code fences, or explanation. "
                        "Focus on body text only — ignore index entries, bibliographic "
                        "citations, and footnote references.",
                user_message=verify_prompt,
                max_tokens=2000, cloud_model=_model, api_key=api_key, log=log,
            )
            if vcontent.startswith('```'):
                vcontent = vcontent.split('\n', 1)[1] if '\n' in vcontent else vcontent[3:]
                if vcontent.endswith('```'):
                    vcontent = vcontent[:-3]
                vcontent = vcontent.strip()
            verify_report = json.loads(vcontent)

            verification = verify_report.get('verification', '?')
            remaining = verify_report.get('remaining_issues', [])
            notes = verify_report.get('notes', [])
            log(f"  Verification: {verification}, {len(remaining)} remaining issue(s)")
            for note in notes:
                log(f"    [verify] {note}")

            # Apply any additional fixes from verification
            for issue in remaining:
                fix_text = issue.get('fix')
                issue_text = issue.get('text', '')
                para_idx = issue.get('paragraph_index')
                if fix_text and para_idx is not None and 0 <= para_idx < len(paragraphs):
                    para = paragraphs[para_idx]
                    if issue_text in para:
                        paragraphs[para_idx] = para.replace(issue_text, fix_text, 1)
                        issue['applied'] = True
                        issue['needs_review'] = False
                        fixes_applied += 1
                        log(f"  [AI fix] para {para_idx}: '{issue_text}' → '{fix_text}'")
                    else:
                        issue['applied'] = False
                        issue['needs_review'] = True
                        fixes_flagged += 1
                else:
                    issue['applied'] = False
                    issue['needs_review'] = True
                    fixes_flagged += 1
                issues.append(issue)

            report['verification'] = verify_report

        except Exception as e:
            log(f"  Verification pass failed ({e}) — continuing with fixes already applied")

    # --- Calculate final score (only counting unfixed issues) ---
    unfixed_issues = [i for i in issues if not i.get('applied', False)]
    final_score = _calc_score(unfixed_issues)

    # --- Build final report ---
    total_fixes = sample_fixes + global_fixes
    report['original_score'] = original_score
    report['quality_score'] = final_score
    report['final_score'] = final_score
    report['sample_fixes'] = sample_fixes
    report['global_fixes'] = global_fixes
    report['total_fixes'] = total_fixes
    report['fixes_applied'] = total_fixes
    report['fixes_flagged'] = fixes_flagged

    log(f"  AI Quality Pass complete: {original_score} → {final_score}/100 "
        f"({sample_fixes} sample + {global_fixes} global = {total_fixes} fixed, "
        f"{fixes_flagged} flagged)")

    return paragraphs, report


def strip_footnotes_from_paragraphs(paragraphs, log):
    """
    Remove trailing footnote text from body paragraphs.

    Academic PDFs place page-bottom footnotes after the last body paragraph
    extracted from each page, producing paragraphs where body text ends with
    a sentence, then one or more footnote entries are appended.

    Conservative rules:
    - Only strips footnotes at paragraph END (after sentence-ending punct)
    - Skips paragraphs that START with a number (could be list items)
    - Skips Markdown heading paragraphs (start with '#')
    - Logs stripped count and approximate word count removed
    """
    _FN_TAIL_RE = re.compile(
        r'([.!?])\s*'
        r'(\d{1,3}\s+'
        r'(?:See\s|Cf\.\s|On\s+this\s|For\s+[A-Z]|According\s+to\s|Ibid[.\s]|[A-Z][a-z]+[,.])\s*'
        r'.*)$',
        re.DOTALL
    )

    stripped_count = 0
    stripped_words = 0

    for i, para in enumerate(paragraphs):
        text = para.strip()
        if not text:
            continue
        if text.startswith('#'):
            continue
        # Skip paragraphs that start with a number — could be numbered list items
        if re.match(r'^\d', text):
            continue

        m = _FN_TAIL_RE.search(text)
        if m:
            # Keep everything up through the sentence-ending punctuation; drop the rest
            kept = text[:m.start(2)].rstrip()
            removed = m.group(2)
            stripped_words += len(removed.split())
            paragraphs[i] = kept
            stripped_count += 1

    if stripped_count:
        log(f"  Stripped trailing footnotes from {stripped_count} paragraph(s) "
            f"(~{stripped_words} words removed)")

    return paragraphs


def process_pdf(input_path, output_path, log, chapter_hints_path=None,
                use_ocr=None, tesseract_path=None, poppler_path=None, ocr_dpi=300,
                calibre_path=None, force_columns=False,
                tts_enhance=False, tag_syntax='sapi', dialogue_voices=False,
                per_character_voices=False):
    """Full pipeline: ebook -> clean text -> chapter-formatted Balabolka file.

    use_ocr: True = force OCR, False = force standard, None = auto-detect (PDF only)
    """
    ext_upper = Path(input_path).suffix.lstrip('.').upper()
    is_pdf = ext_upper == 'PDF'

    bookmarks = []
    epub_headings = []
    if is_pdf:
        log("\n-- STEP 0: Checking for PDF bookmarks -----------------")
        bookmarks = extract_bookmarks(input_path, log)
        resolve_bookmarks_by_coordinates(input_path, bookmarks, log)
    elif ext_upper == 'EPUB':
        log("\n-- STEP 0: Extracting EPUB chapter headings -----------")
        epub_headings = extract_epub_headings(input_path, log)

    log(f"\n-- STEP 1: Extracting text from {ext_upper} --")

    # --- PDF type detection and extraction routing ---
    do_ocr = False

    if is_pdf:
        if use_ocr is True:
            do_ocr = True
            log("  OCR: Forced by --ocr flag")
        elif use_ocr is False:
            do_ocr = False
            log("  OCR: Disabled by --no-ocr flag")
        else:
            # Auto-detect: check if PDF is image-only
            detection = detect_pdf_type(input_path, log)
            if detection['pdf_type'] == 'image':
                do_ocr = True
                log(f"  OCR: Auto-detected image-only PDF "
                    f"(avg {detection['avg_chars_per_page']:.0f} chars/page)")

    if do_ocr:
        raw = extract_text_ocr(input_path, log,
                               tesseract_path=tesseract_path,
                               poppler_path=poppler_path,
                               dpi=ocr_dpi)
        if not raw or not raw.strip():
            log("  OCR extraction returned no text -- aborting")
            return
    else:
        raw = extract_text_auto(input_path, log, calibre_path=calibre_path,
                                force_columns=force_columns)

        # ── Zero-text OCR escalation for large PDFs (SCRUM-148) ──────
        if is_pdf and raw:
            raw_word_count = len(raw.split())
            file_size_mb = os.path.getsize(input_path) / (1024 * 1024)
            if file_size_mb > 5 and raw_word_count < 200:
                log(f"  Zero-text escalation: {file_size_mb:.1f}MB PDF, only {raw_word_count} words")
                log(f"  Trying OCR...")
                try:
                    ocr_raw = extract_text_ocr(
                        input_path, log,
                        tesseract_path=tesseract_path,
                        poppler_path=poppler_path,
                        dpi=ocr_dpi
                    )
                    if ocr_raw and len(ocr_raw.split()) > raw_word_count * 2:
                        log(f"  OCR wins ({len(ocr_raw.split())} words vs {raw_word_count})")
                        raw = ocr_raw
                    else:
                        log(f"  OCR didn't improve — keeping original")
                except Exception as e:
                    log(f"  OCR escalation failed (non-blocking): {e}")

    # Encoding normalization
    log("  Encoding normalization...")
    raw, enc_stats = normalize_encoding(raw, log=log)

    log("\n-- STEP 2: Cleaning and joining paragraphs --")
    paragraphs = clean_and_join(raw, log)

    if bookmarks:
        log("\n-- STEP 2b: Mapping bookmarks to paragraphs ----------")
        paragraphs, heading_dict = map_bookmarks_to_paragraphs(paragraphs, bookmarks, log)

        # Check if bookmarks include any Part-level headings
        has_parts = len(heading_dict['parts']) > 0
        if not has_parts and len(heading_dict['chapters']) >= 4:
            log("  No Part-level bookmarks found — checking if chapter titles suggest Parts...")
            for bm in bookmarks:
                title = bm.get('title', '')
                if re.match(r'^(?:Part|PART)\s+[IVXLC\d]+', title, re.IGNORECASE):
                    for ch_idx in list(heading_dict['chapters']):
                        if ch_idx < len(paragraphs) and paragraphs[ch_idx].strip() == title:
                            heading_dict['chapters'].remove(ch_idx)
                            heading_dict['parts'].append(ch_idx)
                            log(f"  Promoted to Part: {title[:60]}")
                            break
            heading_dict['parts'] = sorted(heading_dict['parts'])

        heading_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])

        log("\n-- STEP 2c: Fixing OCR artifacts ---------------------")
        bm_titles = [bm['title'] for bm in bookmarks] if bookmarks else []
        h_indices = set(heading_dict.get('parts', []) + heading_dict.get('chapters', []))
        paragraphs, _fix_stats = fix_ocr_artifacts(paragraphs, log, bookmark_titles=bm_titles, heading_indices=h_indices)

        log("\n-- STEP 2d: Stripping trailing footnotes ---------------")
        paragraphs = strip_footnotes_from_paragraphs(paragraphs, log)

        # Skip front/back matter detection and regex chapter detection
        # -- bookmarks already tell us the full structure
        log("\n-- STEP 3: Skipping front/back matter detection (bookmarks provide structure) --")

        # For TTS mode, skip front matter entirely
        content_heading_indices = [heading_indices[j] for j, bm in enumerate(bookmarks)
                                   if not bm.get('front_matter', False) and j < len(heading_indices)]
        if content_heading_indices:
            body_start = content_heading_indices[0]
        elif heading_indices:
            body_start = heading_indices[0]
        else:
            body_start = 0

        # For TTS mode, trim back matter (Notes, Bibliography, Index are not useful for audio)
        back_matter_indices = [heading_indices[j] for j, bm in enumerate(bookmarks)
                              if bm.get('back_matter', False) and j < len(heading_indices)]
        if back_matter_indices:
            body_end = back_matter_indices[0]  # Cut at first back matter heading
            body = paragraphs[body_start:body_end]
            # Remove back matter headings from the heading indices
            heading_indices = [h - body_start for h in heading_indices
                             if h >= body_start and h < body_end]
            log(f"  Trimmed back matter at paragraph {body_end} (TTS mode)")
        else:
            body = paragraphs[body_start:]
            heading_indices = [h - body_start for h in heading_indices if h >= body_start]

        log(f"  Body: {len(body):,} paragraphs (starting from bookmark-based position {body_start})")

        log("\n-- STEP 2e: Validating heading indices ----------------")
        heading_indices = validate_heading_indices(body, heading_indices, log,
                                                   bookmark_indices=set(heading_indices))

        if tts_enhance:
            log("\n-- STEP 6: Applying TTS voice tags -------------------")
        else:
            log("\n-- STEP 6: Formatting and saving ---------------------")
        _cs = {'parts': [], 'chapters': heading_indices}
        final_text = format_output(body, _cs, log, tts_enhance=tts_enhance, tag_syntax=tag_syntax, dialogue_voices=dialogue_voices, per_character_voices=per_character_voices)

        with open(output_path, "w", encoding="utf-8") as f:
            f.write(final_text)

        word_count = len(final_text.split())
        log(f"\nDone! Saved to: {output_path}")
        log(f"  Words: {word_count:,}")
        log(f"  Sections/chapters: {len(heading_indices)}")
        if tts_enhance:
            log(f"  Tag syntax: {tag_syntax}")
            log(f"  TTS enhancements applied (chapter silence, scene breaks, emphatic closers)")
        if heading_indices:
            log("\n  Detected headings:")
            for idx in heading_indices:
                log(f"    - {body[idx][:70]}")
        return  # Skip the rest of process_pdf

    log("\n-- STEP 2c: Fixing OCR artifacts ---------------------")
    paragraphs, _fix_stats = fix_ocr_artifacts(paragraphs, log)

    log("\n-- STEP 2d: Stripping trailing footnotes ---------------")
    paragraphs = strip_footnotes_from_paragraphs(paragraphs, log)

    log("\n-- STEP 3: Detecting front matter --")
    body_start = detect_front_matter_end(paragraphs, log)

    log("\n-- STEP 4: Detecting back matter --")
    body_end = detect_back_matter_start(paragraphs, log)

    body = paragraphs[body_start:body_end]
    log(f"  Body: {len(body):,} paragraphs  ({body_start}-{body_end})")

    # Strip page markers — bookmark path uses them in map_bookmarks_to_paragraphs,
    # but the non-bookmark path (hints or heuristic) doesn't need them.
    marker_count = 0
    for i in range(len(body)):
        if body[i].strip().startswith('<<PAGE:'):
            # Standalone marker — replace with empty string (will be filtered)
            if re.match(r'^<<PAGE:\d+>>$', body[i].strip()):
                body[i] = ''
                marker_count += 1
            else:
                # Marker embedded in text — strip it
                body[i] = re.sub(r'<<PAGE:\d+>>\s*', '', body[i]).strip()
                marker_count += 1
        elif '<<PAGE:' in body[i]:
            body[i] = re.sub(r'\s*<<PAGE:\d+>>\s*', ' ', body[i]).strip()
            marker_count += 1
    # Remove empty paragraphs left by marker removal
    body = [p for p in body if p.strip()]
    if marker_count:
        log(f"  Stripped {marker_count} page markers from text")

    log("\n-- STEP 5: Detecting chapter headings --")
    toc_indices = detect_toc_section(body, log)

    # If chapter hints are provided (from Claude API), use them
    if chapter_hints_path:
        try:
            with open(chapter_hints_path, "r", encoding="utf-8") as hf:
                hints = json.load(hf)
            log(f"  Using {len(hints)} chapter hint(s) from: {chapter_hints_path}")
            body, heading_dict = apply_chapter_hints(body, hints, log)
            # Collect hints that weren't found in cleaned text
            matched_titles = set()
            for idx in heading_dict['parts'] + heading_dict['chapters']:
                if idx < len(body):
                    matched_titles.add(body[idx].lower().strip())
            missing = [h for h in hints
                       if h.get('title', '').strip().lower() not in matched_titles
                       and h.get('title', '').strip().upper() not in
                           {body[i].upper().strip() for i in heading_dict['parts'] + heading_dict['chapters'] if i < len(body)}]
            if missing:
                log(f"  {len(missing)} chapter hints could not be located in cleaned text (skipped)")
                for m in missing:
                    log(f"    - {m.get('title', '')[:70]}")
            heading_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])
        except (json.JSONDecodeError, OSError) as e:
            log(f"  [warn] Failed to load chapter hints: {e} -- falling back to regex")
            heading_indices = detect_chapters_flat(body, log, toc_indices=toc_indices)
            heading_dict = None
    elif epub_headings:
        log("\n-- STEP 5: Using EPUB heading structure ---------------")
        heading_dict = match_epub_headings_to_paragraphs(body, epub_headings, log)
        heading_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])
        if not heading_indices:
            log("  EPUB heading match found nothing — falling back to regex")
            heading_indices = detect_chapters_flat(body, log, toc_indices=toc_indices)
            heading_dict = None
    else:
        heading_indices = detect_chapters_flat(body, log, toc_indices=toc_indices)
        heading_dict = None

    log("\n-- STEP 5b: Validating heading indices -----------------")
    if heading_dict:
        heading_dict = validate_heading_dict(body, heading_dict, log,
                                             bookmark_indices=set())
        heading_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])
    else:
        heading_indices = validate_heading_indices(body, heading_indices, log,
                                                   bookmark_indices=set())

    if tts_enhance:
        log("\n-- STEP 6: Applying TTS voice tags --")
    else:
        log("\n-- STEP 6: Formatting and saving --")
    if heading_dict and not tts_enhance:
        final_text = format_output_with_levels(body, heading_dict)
    else:
        _cs = heading_dict if heading_dict else {'parts': [], 'chapters': heading_indices}
        final_text = format_output(body, _cs, log, tts_enhance=tts_enhance, tag_syntax=tag_syntax, dialogue_voices=dialogue_voices, per_character_voices=per_character_voices)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(final_text)

    word_count = len(final_text.split())
    log(f"\nDone! Saved to: {output_path}")
    log(f"  Words: {word_count:,}")
    log(f"  Sections/chapters: {len(heading_indices)}")
    if tts_enhance:
        log(f"  Tag syntax: {tag_syntax}")
        log(f"  TTS enhancements applied (chapter silence, scene breaks, emphatic closers)")
    if heading_indices:
        log("\n  Detected headings:")
        for idx in heading_indices:
            log(f"    - {body[idx][:70]}")


def _link_endnotes(html, log, note_links=()):
    """
    Link <sup> footnote references in body text to endnotes/footnotes.
    The routes, in the order they are tried; the first that links over 20% of the references wins, else the best one:
      0. What the PDF says of its marks and notes, by links or by their type (note_links, from _read_note_marks; EB-503)
      1. Collected endnotes: single "Notes" heading at the back
      4. Footnote-div footnotes: entries inside <div class="footnotes"> blocks
      5. Notes "12. text" anywhere: footnotes, after each chapter or at the back
         (both are tried, and the one that links more is taken: EB-482)
      3. Per-page footnotes: a raised number before the note, near its reference
      2. Notes after each chapter that the others do not know: "12 Text", or few of them
    Creates bidirectional links: body → endnote and endnote → body.
    A numbered paragraph that no reference points to stays as printed (EB-457): it may be no note at all (a year or a
    page number at the start of an index entry), and its link back would lead nowhere.
    Marks told by their ink (EB-508) are nearly all of a book's, so they come first, and of the links that the routes
    give without them only those stay that fit in.
    """
    html = re.sub(r'<sup>(\d{1,4})(\s+)</sup>', r'<sup>\1</sup>\2', html)     # a raised "6 " (EB-508)
    if any(mark.get('by_ink') for mark in note_links):
        others = _linked_places(_link_endnotes(html, lambda _: None, [m for m in note_links if not m.get('by_ink')]))
        return _link_notes_by_the_pdf(_raise_linked_marks(html, note_links, log), note_links, log, others)
    if note_links:
        html = _raise_linked_marks(html, note_links, log)
    if '<sup>' not in html:
        log("  No <sup> tags found — skipping endnote linking")
        return html

    total_sups = len(re.findall(r'<sup>\d{1,4}</sup>', html))

    routes = [_link_endnotes_collected, _link_blocks_or_numbered_notes, _link_per_page_footnotes, _link_notes_by_chapter]
    if note_links:
        routes.insert(0, lambda html, _, log: _link_notes_by_the_pdf(html, note_links, log))
    best_result, best_linked = html, 0
    for route in routes:
        result = route(html, total_sups, log)
        linked_count = total_sups - len(re.findall(r'<sup>\d{1,4}</sup>', result))
        if linked_count > best_linked:
            best_result, best_linked = result, linked_count
        if total_sups == 0 or best_linked / total_sups > 0.2:
            break
        log(f"  Best so far: {best_linked}/{total_sups} references linked (<20%)")
    return best_result


# ── EB-503: a PDF's own links from the numbers in its text to its notes ──────────────────────
_NOTE_LINK_WORDS = 60        # so many letters and figures next to a number tell its place on the page ...
_NOTE_LINK_AGREE = 4         # ... and fewer than this in common are no sign (all, at the top of a page with fewer)
_PLAIN_MARK_AGREE = 12       # a plain figure is a note's mark only behind so many of the letters before the link (EB-506)


def _letters_and_figures(text):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFKD', text).casefold() if c.isalnum())


def _page_characters(page):
    """The text of a PyMuPDF page, a line break behind each line, and the box of every character and of its line."""
    import pymupdf
    chars, boxes, rows = [], [], []
    for block in page.get_text('rawdict', flags=pymupdf.TEXTFLAGS_TEXT)['blocks']:
        for line in block.get('lines', ()):
            for char in (c for span in line['spans'] for c in span['chars']):
                chars.append(char['c'])
                boxes.append(char['bbox'])
                rows.append(line['bbox'])
            chars.append('\n')
            boxes.append(None)
            rows.append(None)
    return ''.join(chars), boxes, rows


def _on_one_spot(boxes, i, k):
    """Whether the signs i and k begin on one spot.  Only the last such sign counts: a scan's text layer had a stray "1 "
    or "* " under the mark 2 (EB-506)."""
    return bool(boxes[i] and boxes[k]) and abs(boxes[k][0] - boxes[i][0]) < (boxes[k][2] - boxes[k][0]) / 4


def _stands_behind_a_word(text, boxes, first):
    """Whether the number that begins at `first` stands right behind a word or a sign, as a note's mark does.
    "chapter 7" and "[7]" do not."""
    end = first
    while end and _on_one_spot(boxes, end - 1, first):
        end -= 1
    return bool(re.match(r'[^\s(\[{]', text[max(0, end - 1):end]))


def _read_note_links(pdf_path, log):
    """The links of a PDF that lead from a number in its text to the note with that number (EB-503).

    Dicts in the order of the pages: 'page' and 'num' of the reference, 'before' (the letters and figures before it on
    its page), 'attached' (_stands_behind_a_word), 'note_page', and 'behind' (those behind the number at the link's
    target).  A link from words, back to the text, or to a place where no line begins with its number is none.  The
    number is read by the characters under the link: a raised 21 behind the figure 3000 is one word "300021" to PyMuPDF.
    Of the signs that begin on one spot only the last one counts (_on_one_spot).
    """
    if not str(pdf_path).lower().endswith('.pdf'):
        return []
    try:
        import pymupdf
    except ImportError:
        return []
    from functools import lru_cache
    found = []
    try:
        with pymupdf.open(pdf_path) as doc:
            page_chars = lru_cache(maxsize=16)(lambda index: _page_characters(doc[index]))
            for page in doc:
                for link in page.get_links():
                    to, rect = link.get('to'), link['from']
                    if link['kind'] != pymupdf.LINK_GOTO or to is None or not page.number <= link['page'] < len(doc):
                        continue
                    if link['page'] == page.number and to.y < rect.y1:
                        continue        # up the page: from a footnote back to the text
                    text, boxes, _ = page_chars(page.number)
                    under = [i for i, box in enumerate(boxes) if box and not text[i].isspace()
                             and rect.x0 <= (box[0] + box[2]) / 2 <= rect.x1
                             and rect.y0 <= (box[1] + box[3]) / 2 <= rect.y1]
                    number = re.fullmatch(r'\W*(\d{1,4})\W*', ''.join(text[i] for i in under), re.ASCII)
                    if not number:
                        continue
                    figures = under[number.start(1):number.end(1)]
                    own = [i for i, after in zip(figures, figures[1:]) if not _on_one_spot(boxes, i, after)] + figures[-1:]
                    num, first = ''.join(text[i] for i in own), own[0]
                    note_text, note_boxes, note_rows = page_chars(link['page'])
                    at_target = [m for m in re.finditer(r'(?m)^[^\w\n]*(\d{1,4})(?!\d)', note_text)
                                 if m[1] == num and _stands_at(note_rows[m.start(1)], to.y)]
                    if not at_target:
                        continue
                    note = min(at_target, key=lambda m: abs(note_boxes[m.start(1)][1] - to.y))
                    found.append({
                        'page': page.number + 1, 'num': int(num),
                        'before': _letters_and_figures(text[max(0, first - 200):first])[-_NOTE_LINK_WORDS:],
                        'attached': _stands_behind_a_word(text, boxes, first),
                        'note_page': link['page'] + 1,
                        'behind': _letters_and_figures(note_text[note.end():note.end() + 200])[:_NOTE_LINK_WORDS]})
    except Exception as e:
        log(f"  [WARN] The PDF's links to its notes could not be read: {e}")
        return []
    return [link for link in found if len(link['behind']) >= _NOTE_LINK_AGREE]


def _stands_at(row, target_y):
    """Whether a link to target_y can open the line with this box: the target is in the line or up to two lines above."""
    return row[3] > target_y - 1 and row[1] < target_y + 2 * (row[3] - row[1])


# ── EB-507: the marks of a scan whose text layer gives every letter one height ───────────────
_NARROW_FIGURE = 0.86        # a mark is at most so wide against the usual figure (marks up to 0.85, others from 0.87)
_NARROW_MARKS_LEAST = 20     # fewer than this in a book are no sign ...
_NARROW_MARKS_SHARE = 0.9    # ... nor are they when fewer than so many of its narrow figures have a footnote


def _read_narrow_note_marks(pdf_path, log):
    """The note marks that a scan's text layer sets as high as the text but narrow, each with the footnote on its page.

    A scanner's software put down its text in one height and fitted the width to the print, so a raised mark looks like
    any figure ("river.1") but is narrower than the usual one.  Such a figure right behind a word is a mark when a line
    lower on the page begins with its number; the lowest such line is the footnote, the others belong to a list in the
    text.  A book writes its footnotes one way, "1 Text" or "1. Text": where the lowest line is written another way, it is
    a list or a subheading too, and the footnote's own number was lost.  The marks of a page count up: of two that do not,
    neither is taken ("chapter 16, I will" read as "16,1 will").

    Dicts as _read_note_links gives them.  None for a book in which narrow figures mostly mean something else.
    """
    if not str(pdf_path).lower().endswith('.pdf'):
        return []
    from collections import Counter, defaultdict
    from statistics import median
    usual, pages = defaultdict(list), []
    try:
        import pymupdf
        with pymupdf.open(pdf_path) as doc:
            for page in doc:
                text, boxes, _ = _page_characters(page)
                width = {m.start(): (boxes[m.start()][2] - boxes[m.start()][0])
                         / max(0.01, boxes[m.start()][3] - boxes[m.start()][1]) for m in re.finditer('[0-9]', text)}
                for i, share in width.items():
                    usual[text[i]].append(share)
                notes = [(m[1], boxes[m.start(1)][1], m[2], text[m.end():m.end() + 200])
                         for m in re.finditer(r'(?m)^[^\w\n]*([0-9]{1,3})(?![0-9])([.)]?)(?=.*[^\W\d_])', text)]
                figures = []
                for m in re.finditer(r'(?<![0-9])[0-9]{1,3}(?![0-9])', text):
                    printed_next = re.compile(r'\S|$').search(text, m.end()).start()    # a wide space tells nothing
                    if (_stands_behind_a_word(text, boxes, m.start())
                            and not _on_one_spot(boxes, m.end() - 1, printed_next)):
                        below = [(top, way, behind) for num, top, way, behind in notes
                                 if num == m[0] and top > boxes[m.start()][3]]
                        _, way, behind = max(below, default=(0, '', ''))
                        figures.append(([(text[i], width[i]) for i in range(*m.span())], way, {
                            'page': page.number + 1, 'num': int(m[0]),
                            'before': _letters_and_figures(text[max(0, m.start() - 200):m.start()])[-_NOTE_LINK_WORDS:],
                            'attached': True, 'note_page': page.number + 1,
                            'behind': _letters_and_figures(behind)[:_NOTE_LINK_WORDS]}))
                pages.append(figures)
    except ImportError:
        return []
    except Exception as e:
        log(f"  [WARN] The type of the PDF's note marks could not be read: {e}")
        return []

    usual = {figure: median(shares) for figure, shares in usual.items()}
    narrow = [[(way, mark) for signs, way, mark in figures
               if all(share <= _NARROW_FIGURE * usual[sign] for sign, share in signs)] for figures in pages]
    ways = Counter(way for page in narrow for way, mark in page if len(mark['behind']) >= _NOTE_LINK_AGREE)
    found = [[mark for way, mark in page if len(mark['behind']) >= _NOTE_LINK_AGREE and ways[way] == max(ways.values())]
             for page in narrow]
    with_note = sum(map(len, found))
    if with_note < _NARROW_MARKS_LEAST or with_note < _NARROW_MARKS_SHARE * sum(map(len, narrow)):
        return []
    marks = [mark for page in found for k, mark in enumerate(page)
             if all(other['num'] < mark['num'] for other in page[:k])
             and all(other['num'] > mark['num'] for other in page[k + 1:])]
    log(f"  {len(marks)} footnote marks told by their narrow type, each with the footnote on its page (EB-507)")
    return marks


# ── EB-508: the marks of a scan by their ink on the page picture ─────────────────────────────
_SCAN_HIDDEN_SHARE = 0.9     # a scan: so much of its text is hidden behind the page pictures (the kit has 0 or 0.99 up)


def _read_ink_note_marks(pdf_path, log):
    """The note marks of a scan that its page pictures show raised, each with the footnote on its page (EB-508).

    Dicts as _read_note_links gives them.  A figure in question ends its word and has a line lower on the page that
    begins with its number; tools/ink_note_marks.py looks at its ink and pairs the raised ones with the footnotes.  A
    space before it does not matter here ('attached' is always true): the ink has told that it is a mark ('by_ink').
    """
    if not str(pdf_path).lower().endswith('.pdf'):
        return []
    try:
        import pymupdf
    except ImportError:
        return []
    import hidden_text
    import ink_note_marks
    pages = []
    try:
        with pymupdf.open(pdf_path) as doc:
            if (hidden_text.hidden_share(doc)['s0'] or 0) < _SCAN_HIDDEN_SHARE or not ink_note_marks.available(log):
                return []
            for page in doc:
                text, boxes, rows = _page_characters(page)
                notes, figures, picture = _footnote_rows(text, boxes), [], None
                for m in re.finditer(r'(?<![0-9])[1-9][0-9]{0,2}(?![0-9])(?=[\s.,;:)\]!?\u2013\u2014-])', text):
                    first, end = m.span()
                    if not any(note['num'] == int(m[0]) and note['top'] > boxes[first][3] for note in notes):
                        continue
                    if picture is None:
                        picture = _page_ink(page, ink_note_marks.DOTS_PER_INCH)
                    if ink_note_marks.is_raised(picture, text, boxes, first, end):
                        figures.append({'num': int(m[0]), 'left': boxes[first][0], 'foot': boxes[first][3], 'before':
                                        _letters_and_figures(text[max(0, first - 200):first])[-_NOTE_LINK_WORDS:]})
                pages.append({'figures': figures, 'notes': notes, 'middle': _second_column(rows, page.rect.width)})
        marks = [{'page': index + 1, 'num': figure['num'], 'before': figure['before'], 'attached': True,
                  'note_page': index + 1, 'behind': note['behind'][:_NOTE_LINK_WORDS], 'by_ink': True}
                 for index, figure, note in ink_note_marks.pair_with_footnotes(pages)]
    except Exception as e:
        log(f"  [WARN] The ink of the PDF's note marks could not be read: {e}")
        return []
    if marks:
        log(f"  {len(marks)} footnote marks told by their ink on the page pictures (EB-508)")
    return marks


def _page_ink(page, dots_per_inch):
    """The picture of a PyMuPDF page as an array, true where it is dark."""
    import numpy as np
    import pymupdf
    pixels = page.get_pixmap(dpi=dots_per_inch, colorspace=pymupdf.csGRAY)
    return np.frombuffer(pixels.samples, np.uint8).reshape(pixels.height, pixels.stride)[:, :pixels.width] < 128


def _footnote_rows(text, boxes):
    """The printed rows of a page (_page_characters) that begin with a number and go on with words: dicts with 'num',
    'way' (the full stop or bracket behind the number), 'behind' (the letters and figures of the row and what follows),
    'left', 'top' and 'size', the height of its letters.  A text layer can hold the number and its note as two lines
    side by side."""
    from statistics import median
    lines = [(m.start(), m.end(), next(k for k in range(*m.span()) if boxes[k]))
             for m in re.finditer(r'[^\n]+', text) if m[0].strip()]
    found = []
    for start, end, _ in lines:
        m = re.compile(r'[^\w\n]*([1-9][0-9]{0,2})(?![0-9])([.)]?)').match(text, start, end)
        if not m:
            continue
        left, top, right, foot = boxes[m.start(1)]
        words = m.end()
        if not text[words:end].strip():
            beside = [(boxes[k][0], at) for at, _, k in lines if boxes[k][0] > right
                      and min(foot, boxes[k][3]) - max(top, boxes[k][1]) > 0.5 * min(foot - top, boxes[k][3] - boxes[k][1])]
            if not beside or min(beside)[0] - right > 4 * (foot - top):
                continue
            words = min(beside)[1]
        letters = [boxes[k][3] - boxes[k][1] for k in range(words, text.index('\n', words)) if text[k].isalpha()]
        if letters:
            found.append({'num': int(m[1]), 'way': m[2], 'behind': _letters_and_figures(text[words:words + 200]),
                          'left': left, 'top': top, 'size': median(letters)})
    return found


def _second_column(rows, width):
    """Where the second column of a page begins, by the boxes of its lines (_page_characters); None in one column."""
    lines = {row for row in rows if row and row[2] - row[0] > 0.2 * width}
    left = sum(row[2] < 0.53 * width for row in lines)
    right = sum(row[0] > 0.47 * width for row in lines)
    across = len(lines) - left - right
    return 0.48 * width if left >= 8 and right >= 8 and across < 0.2 * len(lines) else None


def _read_note_marks(pdf_path, log):
    """The note marks of a PDF and where their notes are: by its own links (EB-503), by narrow type (EB-507) where no
    link names that number on the page, and by the ink of a scan's pictures (EB-508) where neither does."""
    marks = []
    for read in (_read_note_links, _read_narrow_note_marks, _read_ink_note_marks):
        known = {(mark['page'], mark['num']) for mark in marks}
        marks += [mark for mark in read(pdf_path, log) if (mark['page'], mark['num']) not in known]
    return marks


def _pages_and_words(html):
    """Two functions of a place in the converted book: pages_of(pos), the first and the last page that the paragraph
    around it can stand on, and words(start, end), the letters and figures of the text between two places.

    A paragraph over page turns stands under the page it begins on, and the anchors of the other pages stand behind it.
    """
    import bisect
    anchors = [(m.start(), int(m[1])) for m in re.finditer(r'<a id="page_(\d+)"></a>', html)]
    starts = [pos for pos, _ in anchors]
    turned = re.compile(r'</p>(?:\s*</(?:div|blockquote)>)?((?:\s*<a id="page_\d+"></a>)*)')

    def pages_of(pos):
        k = bisect.bisect_right(starts, pos) - 1
        first = anchors[k][1] if k >= 0 else 0
        end = turned.search(html, pos)
        behind = re.findall(r'\d+', end[1]) if end else []
        return first, (int(behind[-1]) if behind else first) + 1

    def words(start, end):
        """A tag cut off at either end is no text."""
        text = re.sub(r'^[^<>]*>|<[^<>]*>|<[^<>]*$', '', html[start:end])
        return _letters_and_figures(unescape(text))

    return pages_of, words


def _best_place(places, page, near, least):
    """Of places (match, its pages, the words next to it) the match on this page whose words agree best with those next
    to the number in the PDF; None when fewer than `least` letters agree, or two places agree equally well."""
    agree = [(len(os.path.commonprefix([text, near])), m) for m, (first, last), text in places if first <= page <= last]
    best = max((length for length, _ in agree), default=-1)
    if best < least or sum(length == best for length, _ in agree) > 1:
        return None
    return next(m for length, m in agree if length == best)


def _raise_linked_marks(html, note_links, log):
    """Raise the note numbers that a PDF links to a note and that stand in the text as plain figures (EB-506).

    The size of the type does not tell them: a scan's text layer gives every letter one height, or the raised number is as
    large as the small type before it.  The link does, or the narrow type (EB-507), by the words before the number.
    Nothing is raised where they do not agree or fit two places.
    """
    from collections import defaultdict
    links = [link for link in note_links if link['attached'] and len(link['before']) >= _PLAIN_MARK_AGREE]
    wanted = {str(link['num']) for link in links}
    pages_of, words = _pages_and_words(html)
    figures = defaultdict(list)     # also the end of a longer number: "300021" can be 3000 with the mark 21
    for m in re.finditer(r'<[^<>]*>|&#?\w+;|(?=(\d{1,4})(?!\d))', html):
        if m[1] in wanted:
            figures[m[1]].append((m, pages_of(m.start()), words(max(0, m.start() - 900), m.start())[::-1]))
    marks = set()
    for link in links:
        mark = _best_place(figures[str(link['num'])], link['page'], link['before'][::-1], _PLAIN_MARK_AGREE)
        if mark and not html.endswith('<sup>', 0, mark.start()):
            marks.add(mark.span(1))
    if marks:
        log(f"  {len(marks)} note numbers stood in the text as plain figures; raised (EB-506)")
    parts, done = [], 0
    for start, end in sorted(marks):
        if start >= done:       # not the 1 of a 21 that is raised already
            parts += [html[done:start], '<sup>', html[start:end], '</sup>']
            done = end
    return ''.join(parts) + html[done:]


def _link_notes_by_the_pdf(html, note_links, log, others=()):
    """
    Strategy 0: link each reference to the note that the PDF's own link names (EB-503), or its narrow or raised mark
    (EB-507, EB-508).

    A reference is the raised number of the link on its page, a note the number on the link's target page, raised or
    not, at the start of a paragraph or inside one.  Which one it is, the words tell: those before the reference, those
    behind the note's number.  No link where they do not agree, or fit two places equally well.

    A note read into the paragraph of the one before it begins a line in the PDF; it gets a paragraph of its own.
    others: links of the other routes (_linked_places), kept where they fit in (_links_that_fit).
    """
    from collections import defaultdict
    pages_of, words = _pages_and_words(html)
    refs, numbers = defaultdict(list), defaultdict(list)
    wanted = {link['num'] for link in note_links}
    for m in re.finditer(r'<sup>(\d{1,4})</sup>', html):
        if int(m[1]) in wanted:
            refs[int(m[1])].append((m, pages_of(m.start()), words(max(0, m.start() - 900), m.start())[::-1]))
    for m in re.finditer(r'(?s)<h[1-6]\b.*?</h[1-6]>|\b(\d{1,4})(?=[\s.<)\]])', html):     # no heading is a note (EB-507)
        if m[1] and int(m[1]) in wanted:
            numbers[int(m[1])].append((m, pages_of(m.start()), words(m.end(), m.end() + 900)))

    pairs = {}
    for link in note_links:
        ref = _best_place(refs[link['num']], link['page'], link['before'][::-1],
                          min(_NOTE_LINK_AGREE, len(link['before'])))
        note = _best_place(numbers[link['num']], link['note_page'], link['behind'], _NOTE_LINK_AGREE)
        if ref and note:
            pairs[ref.start()] = (ref, note)
    marks = {ref.start(1) for ref, _ in pairs.values()}
    pairs = {pos: (ref, note) for pos, (ref, note) in pairs.items() if note.start() not in marks}
    more = _links_that_fit(html, others, pairs, pages_of)
    if others:
        log(f"  {len(more)} links by the numbers alone fit in between the marks and stay (EB-508)")
    by_marks = len(pairs)
    pairs.update(more)
    breaks = {_paragraph_break(html, note.start()) for _, note in pairs.values()} - {None}
    log(f"  By the PDF's links and marks: {by_marks} of {len(note_links)} numbers are linked to their notes, "
        f"{len(breaks)} notes begin a paragraph of their own (EB-503)")
    return _mark_entry_pairs(
        html, [(ref, {'pos': note.start(), 'end': note.end() + html.startswith('.', note.end()), 'num': int(note[1])})
               for _, (ref, note) in sorted(pairs.items())], sorted(breaks))


def _letter_places(html):
    """Where the letters and figures of the text stand.  A place counted in them outlasts any change of the markup."""
    from array import array
    return array('Q', (m.start() for m in re.finditer(r'<[^<>]*>|([^\W_])', html) if m[1]))


def _linked_places(html):
    """The note links of a converted book: (reference, note), each the count of letters and figures before its number."""
    from bisect import bisect_left
    letters = _letter_places(html)
    notes = {m[1]: m.end() for m in re.finditer(r'<a id="((?:end|foot)note_[^"]*)"></a>', html)}
    return [(bisect_left(letters, m.end()), bisect_left(letters, notes[m[1]]))
            for m in re.finditer(r'<a id="noteref_[^"]*" href="#([^"]*)">', html) if m[1] in notes]


def _links_that_fit(html, others, pairs, pages_of):
    """Of the links other routes gave (_linked_places), those the marks told by ink leave room for (EB-508): like
    `pairs` in _link_notes_by_the_pdf, for more references.

    The ink misses a mark now and then, but the routes that go by the numbers alone also take a verse for a mark.  Such
    a number seldom fits the count: a mark's is between those of the marks before and behind it, or beyond one of them
    where the count begins again.  Its note stands on its page or the next, half of a longer number and a verse with its
    chapter ("6:1") are no marks, and a note has one reference.
    """
    from bisect import bisect_left
    letters, known = _letter_places(html), sorted(pairs)
    taken = {note.start() for _, note in pairs.values()}
    fit = {}
    for ref_place, note_place in others:
        ref = re.compile(r'<sup>(\d{1,4})</sup>').match(html, letters[ref_place] - len('<sup>'))
        note = re.compile(r'(\d{1,4})').match(html, letters[note_place])
        if not ref or not note or note.start() in taken:
            continue
        k, num, (page, last) = bisect_left(known, ref.start()), int(ref[1]), pages_of(ref.start())
        before = [int(pairs[pos][0][1]) for pos in known[max(0, k - 1):k]]
        behind = [int(pairs[pos][0][1]) for pos in known[k:k + 1]]
        above, below = all(num > other for other in before), all(num < other for other in behind)
        new_start = before and behind and before[0] >= behind[0]
        if (page <= pages_of(note.start())[0] <= last
                and (above or below if new_start else above and below)
                and not re.search(r'\d:?$', re.sub(r'<[^<>]*>', '', html[max(0, ref.start() - 40):ref.start()]))
                and not re.match(r':?\d', re.sub(r'<[^<>]*>', '', html[ref.end():ref.end() + 40]))):
            fit[ref.start()] = (ref, note)
    return fit


def _paragraph_break(html, pos):
    """(start, end) of the white space before the note number at pos, where its paragraph can be cut in two; None when
    the number opens the paragraph or stands inside italics, bold or a link."""
    start = html.rfind('<p>', 0, pos) + len('<p>')
    note = re.search(r'(\s*)(?:<(?:sup|em|strong)>)*$', html[start:pos])
    before = html[start:start + note.start()]
    if not re.sub(r'<[^>]*>', '', before).strip():
        return None
    if len(re.findall(r'<[a-z][^>]*(?<!/)>', before)) != before.count('</'):
        return None
    return start + note.start(), start + note.end(1)


# ── EB-439: notes under one "Notes" heading, numbered again from 1 for each chapter ──────────
# An entry begins a paragraph ("12. Text" or "12 Text", also in bold or italics) or stands inside one that several
# notes were read into ("... 12. Text").
_NOTE_OPENS = r'<p>(?:<strong>)?(?:<em>)?'      # what may stand before the number of a note; bold: EB-501
# What the text of a note begins with when no full stop stands behind its number (EB-511): a letter, also one with an accent,
# a quotation mark, a tag, or a numbered book of the Bible ("9 2 Peter 1.4.").  No bracket: "3 (1027a 8)." is the end of a
# sentence that was cut in two.  No single quotation mark alone: that is a speck of the scan.
_NOTE_TEXT = r'(?:[^\W\d_]|["\u201c<]|[\'\u2018](?!\s|</)|[1-4]\s[A-Z][a-z])'
_COLLECTED_NOTE_PAT = re.compile(r'(\d{1,4})(?:\.(?=\s)|(?=\s+' + _NOTE_TEXT + '))')


def _collected_note_entries(html, start, end):
    """The note entries between two places, in order: dicts with 'pos' and 'end' (of the number and its full stop),
    'num', and 'opens' (it begins its paragraph).

    A number inside a paragraph is no entry when the nearest one that opens a paragraph, before or after it, has the
    same number and no note 1 stands between: the date "29. November" in note 28, before note 29.  A 1 is always kept:
    it may be the next chapter's first note."""
    entries = []
    for para in re.compile(_NOTE_OPENS + r'(.*?)</p>', re.DOTALL).finditer(html, start, end):
        rest = para.start(1)
        first = _COLLECTED_NOTE_PAT.match(html, rest, para.end(1))
        if first:
            entries.append({'pos': first.start(), 'end': first.end(), 'num': int(first.group(1)), 'opens': True})
            rest = first.end()
        for m in _NOTE_INLINE_PAT.finditer(html, rest, para.end(1)):
            entries.append({'pos': m.start(1), 'end': m.end(1) + 1, 'num': int(m.group(1)), 'opens': False})

    def _has_rival(k, step):
        j = k + step
        while 0 <= j < len(entries) and not entries[j]['opens'] and entries[j]['num'] != 1:
            j += step
        return 0 <= j < len(entries) and entries[j]['opens'] and entries[j]['num'] == entries[k]['num']
    return [e for k, e in enumerate(entries)
            if e['opens'] or e['num'] == 1 or not (_has_rival(k, -1) or _has_rival(k, 1))]


def _mark_entry_pairs(html, pairs, breaks=()):
    """Link each (reference, entry) both ways: a match of <sup>N</sup> and a dict with 'pos', 'end' and 'num'.  The text
    stays as printed.  Every pair has an id of its own (EB-502); an entry cited again leads back to its first reference.
    breaks: (start, end) of the white space where a new paragraph begins."""
    changes = [(start, end, '</p>\n<p>') for start, end in breaks]
    note_ids = {}
    for count, (ref, entry) in enumerate(pairs, start=1):
        uid = f"{count}_{entry['num']}"
        note = note_ids.setdefault(entry['pos'], uid)
        changes.append((ref.start(), ref.end(),
                        f'<sup><a id="noteref_{uid}" href="#endnote_{note}">{ref.group(1)}</a></sup>'))
        if note == uid:
            changes.append((entry['pos'], entry['end'],
                            f'<a id="endnote_{uid}"></a><a href="#noteref_{uid}">{html[entry["pos"]:entry["end"]]}</a>'))
    parts, done = [], 0
    for start, end, text in sorted(changes):
        parts += [html[done:start], text]
        done = end
    return ''.join(parts) + html[done:]


def _pair_collected_notes(html, notes_heading, notes_end, log):
    """Link the references before the "Notes" heading to notes that are numbered again for each chapter.

    One anchor for each number, as for notes numbered once, led the reference 3 of every chapter to the first
    chapter's note 3.  Here references and entries are matched all at once and in order (as in a book read by OCR,
    EB-468), and only a pair that every best match has is linked: no link is better than a wrong one.  The text stays
    as printed.  Returns None when the notes are numbered once.
    """
    entries = _collected_note_entries(html, notes_heading.end(), notes_end)
    if sum(run[0]['opens'] for run in _note_entry_runs(entries)) < _NOTE_RUN_MIN_RUNS:
        return None
    from ocr_page_layout import _sure_pairs
    refs = list(re.compile(r'<sup>(\d{1,4})</sup>').finditer(html, 0, notes_heading.start()))
    pairs = _sure_pairs([(m.start(), int(m.group(1))) for m in refs], [(e['pos'], e['num']) for e in entries])
    log(f"  Notes numbered again for each chapter: {len(pairs)} of {len(refs)} references linked, each to its own "
        f"chapter's note (EB-439)")
    return _mark_entry_pairs(html, [(refs[i], entries[k]) for i, k in pairs.items()])


def _link_endnotes_collected(html, total_sups, log):
    """
    Strategy 1: collected endnotes under a "Notes" heading.
    Returns the (possibly modified) HTML.
    """
    # Search h1-h6 headings for notes-related keywords (case-insensitive).
    # Use [^>]* to match heading tags with id/class attributes.
    # Only match headings whose primary purpose is a notes section, not
    # tangentially-related sections like "Index of Scripture References".
    notes_match = re.search(
        r'<h([1-6])[^>]*>([^<]*\b(?:Notes|Endnotes|Footnotes)\b[^<]*)</h\1>',
        html, re.IGNORECASE)
    # Fallback: standalone <p> containing only a notes keyword
    if not notes_match:
        notes_match = re.search(
            r'<p>(Notes|Endnotes|Footnotes)</p>',
            html)
    if notes_match:
        notes_start = notes_match.end()
        # Extract heading text from whichever pattern matched
        heading_text = (notes_match.group(2) if notes_match.lastindex >= 2
                        else notes_match.group(1))
        log(f"  Notes section found: '{heading_text.strip()}'")
        notes_end_match = re.search(r'<h[1-6][^>]*>', html[notes_start:])
        notes_end = notes_start + notes_end_match.start() if notes_end_match else len(html)

        by_chapter = _pair_collected_notes(html, notes_match, notes_end, log)
        if by_chapter is not None:
            return by_chapter

        body_html = html[:notes_match.start()]
        notes_section = html[notes_start:notes_end]
        after_notes = html[notes_end:]

        endnote_numbers = set()
        referenced = set(re.findall(r'<sup>(\d{1,4})</sup>', body_html))
        def _add_anchor(m):
            num = m.group(1)
            again = num in endnote_numbers      # the first one is the note: a link opens the first place with its id
            endnote_numbers.add(num)
            if again or num not in referenced:
                return m.group(0)
            full = m.group(0)
            num_idx = full.index(num)
            prefix = full[:num_idx]
            return (f'{prefix}<a id="endnote_{num}"></a>'
                    f'<a href="#noteref_{num}">{num}.</a>{m.group(2)}')

        notes_linked = re.sub(
            _NOTE_OPENS + r'(\d{1,4})\.(\s*.)', _add_anchor, notes_section)

        def _add_anchor2(m):
            num = m.group(1)
            if num in endnote_numbers:
                return m.group(0)
            endnote_numbers.add(num)
            if num not in referenced:
                return m.group(0)
            # Preserve the tags before the number
            full = m.group(0)
            num_idx = full.index(num)
            prefix = full[:num_idx]
            return (f'{prefix}<a id="endnote_{num}"></a>'
                    f'<a href="#noteref_{num}">{num}.</a> ')
        # N + space + text (handles <p>N Text and <p><em>N Text)
        notes_linked = re.sub(
            _NOTE_OPENS + r'(\d{1,4})\s+(?=' + _NOTE_TEXT + ')',
            _add_anchor2, notes_linked)

        if endnote_numbers:
            linked = [0]
            cited = {}      # how often each number was linked: a note cited again gets a second id (EB-502)
            def _link_sup(m):
                num = m.group(1)
                if num in endnote_numbers:
                    linked[0] += 1
                    cited[num] = cited.get(num, 0) + 1
                    own = num if cited[num] == 1 else f"{num}_{cited[num]}"
                    return f'<sup><a id="noteref_{own}" href="#endnote_{num}">{num}</a></sup>'
                return m.group(0)

            body_linked = re.sub(r'<sup>(\d{1,4})</sup>', _link_sup, body_html)
            log(f"  Endnotes parsed: {len(endnote_numbers)}, linked: {linked[0]}")
            return body_linked + html[notes_match.start():notes_start] + notes_linked + after_notes
        else:
            log("  No endnote entries parsed in Notes section")
    return html


# ── EB-502: notes after each chapter ─────────────────────────────────────────────────────────
# Numbered chapters ("1 The State...", "Chapter 2...") and the parts beside them, not a heading inside a chapter.
_CHAPTER_HEADING_PAT = re.compile(
    r'<h([1-6])[^>]*>([^<]*(?:\d+\s|Chapter|Introduction|Conclusion|Epilogue|'
    r'Appendix|Bibliography|Index|Abbreviation|Acknowledgment|CONTENTS|'
    r'Contents|Preface|Foreword|Prologue)[^<]*)</h\1>',
    re.IGNORECASE)
# No small letter behind the number: "4 men went home." is the text of the chapter.
_CHAPTER_NOTE_PAT = re.compile(
    _NOTE_OPENS + r'(\d{1,4})(?:\.(?=\s)|(?=\s+(?![a-z\u00df-\u00ff])' + _NOTE_TEXT + '))')


def _link_notes_by_chapter(html, total_sups, log):
    """
    Strategy 2: notes after each chapter, also without a full stop ("12 Text").

    A chapter's notes begin at three numbered paragraphs in a row; its references stand before them.  Both are matched
    all at once and in order, as in the other routes, and only a sure pair is linked.  Before EB-502 every raised figure
    of the chapter got the one note with its number: dates, and the numbers printed before other notes, among them.
    """
    log("  Trying notes after each chapter (Strategy 2)")
    refs = list(re.finditer(r'<sup>(\d{1,4})</sup>', html))
    starts = [m.start() for m in _CHAPTER_HEADING_PAT.finditer(html)]
    pairs = []
    for start, end in zip(starts, starts[1:] + [len(html)]):
        notes = [{'pos': m.start(1), 'end': m.end(), 'num': int(m.group(1))}
                 for m in _CHAPTER_NOTE_PAT.finditer(html, start, end)]
        steps = [after['num'] - note['num'] for note, after in zip(notes, notes[1:])]
        first = next((k for k, two in enumerate(zip(steps, steps[1:]))
                      if all(1 <= step <= _NOTE_RUN_MAX_GAP for step in two)), None)
        if first is None:
            continue
        notes = notes[first:]
        own = [ref for ref in refs if start <= ref.start() < notes[0]['pos']]
        found = _pairs_in_order([(ref.start(), int(ref.group(1))) for ref in own],
                                [(note['pos'], note['num']) for note in notes])
        pairs += [(own[i], notes[k]) for i, k in sorted(found.items())]
    if not _enough_note_pairs(pairs, refs):
        log(f"  No notes after the chapters: only {len(pairs)} of {len(refs)} raised figures fit a numbered paragraph")
        return html
    log(f"  Notes after each chapter: {len(pairs)} of {len(refs)} references linked")
    return _mark_entry_pairs(html, pairs)


def _link_blocks_or_numbered_notes(html, total_sups, log):
    """Strategy 4 or 5, whichever links more references (EB-482).  Blocks of footnotes on a third of the pages had been
    enough to stop there, and the notes of the other pages stayed open."""
    results = [route(html, total_sups, log) for route in (_link_footnote_divs, _link_inline_note_paragraphs)]
    return min(results, key=lambda result: len(re.findall(r'<sup>\d{1,4}</sup>', result)))


def _link_footnote_divs(html, total_sups, log):
    """
    Strategy 4: Link footnotes using <div class="footnotes"> structural markers.

    The pipeline's extraction marks per-page footnote regions with
    <hr class="footnote-separator"><div class="footnotes">...</div>.
    This strategy:
      1. Finds each separator + div block
      2. Validates that the div contains numbered entries (filters out DRM/metadata)
      3. Extracts footnote numbers from entries
      4. Links <sup>N</sup> in the body section preceding each separator
    A number that came from a later page with the end of its sentence has its note on that page (EB-482).
    """
    log("  Trying footnote-div linking (Strategy 4)")

    # Find all footnote-separator + footnotes-div blocks
    block_pat = re.compile(
        r'<hr class="footnote-separator">\s*<div class="footnotes">(.*?)</div>',
        re.DOTALL)
    blocks = list(block_pat.finditer(html))

    if not blocks:
        log("  No footnote-separator/div blocks found")
        return html

    # Parse each block to find numbered entries.
    # Accept: <p>N. text, <p>N text (as _NOTE_TEXT says), also in bold or italics
    entry_pat = re.compile(r'(<p>(?:<strong>)?)(<em>)?(\d{1,4})(?:\.\s*|\s+(?=' + _NOTE_TEXT + '))')

    # Build a list of (block_index, block, {entry number: its match}) tuples
    # Also track which blocks are "valid" (have at least one numbered entry)
    valid_blocks = []
    for bi, block in enumerate(blocks):
        entries = {}
        for entry in entry_pat.finditer(html, block.start(1), block.end(1)):
            entries.setdefault(entry.group(3), entry)
        if entries:
            valid_blocks.append((bi, block, entries))

    if not valid_blocks:
        log("  No footnote divs contain numbered entries")
        return html

    log(f"  Found {len(valid_blocks)}/{len(blocks)} valid footnote-div blocks")

    # Build replacement list: for each valid block, match body <sup>N</sup>
    # to footnote entries in the div.
    counter = [0]
    replacements = []

    pages_of, _ = _pages_and_words(html)
    entries_of = {bi: entries for bi, _, entries in valid_blocks}
    entries_on = {}     # page: the entries of its blocks
    for _, block, entries in valid_blocks:
        entries_on.setdefault(pages_of(block.start())[0], []).append(entries)

    for bi, block in enumerate(blocks):
        # Body section: from end of previous block (or start of file) to this separator
        body_start = blocks[bi - 1].end() if bi > 0 else 0

        for sup in re.compile(r'<sup>(\d{1,4})</sup>' + _FROM_LATER_PAGE_PAT).finditer(html, body_start, block.start()):
            num, pages_on = sup.groups()
            if pages_on:
                own = entries_on.get(pages_of(sup.start())[0] + int(pages_on), [])
            else:
                own = [entries_of.get(bi, {})]
            entry = next((entries.pop(num) for entries in own if num in entries), None)     # not matched again
            if entry:
                counter[0] += 1
                uid = f"fndiv_{counter[0]}"
                # Body ref replacement
                replacements.append((sup.start(), sup.end(),
                    f'<sup><a id="noteref_{uid}" href="#footnote_{uid}">'
                    f'{num}</a></sup>'))
                # Footnote entry replacement: add anchor at the <p>N entry.
                # An entry that opens in italics had got none, and its reference led nowhere (EB-502).
                replacements.append((entry.start(), entry.end(),
                    f'{entry.group(1)}<a id="footnote_{uid}"></a>'
                    f'<a href="#noteref_{uid}">{num}.</a> {entry.group(2) or ""}'))

    if counter[0] == 0:
        log("  No footnote pairs matched via div strategy")
        return html

    # Apply replacements in a single forward pass
    replacements.sort(key=lambda x: x[0])
    parts = []
    prev_end = 0
    for start, end, new_text in replacements:
        parts.append(html[prev_end:start])
        parts.append(new_text)
        prev_end = end
    parts.append(html[prev_end:])
    result = ''.join(parts)

    log(f"  Footnote-div linking: {counter[0]} pairs linked")
    return result


# ── Notes that begin with their number and a full stop, "12. text" ──────────────────────────
# Footnotes, notes after each chapter, or notes at the back, numbered through the book or again from 1 for each
# chapter.  _link_inline_note_paragraphs (EB-440, EB-450) links them by the order of all the numbers together, and
# _pair_collected_notes (EB-439) those under one "Notes" heading.  A run is a stretch of numbering that goes up.
_NOTE_RUN_MAX_GAP = 3        # a note may follow the one before it by up to this many numbers (some are lost)
_NOTE_RUN_RESTART_MAX = 3    # a run of notes starts at a number this small or smaller
_NOTE_RUN_MIN_RUNS = 2       # a block "numbered again for each chapter" has at least two runs
_NOTE_PARAS_MIN = 20         # fewer numbered paragraphs than this are no notes
_NOTE_PAIRS_MIN = 10         # so many pairs (or half of a short text's references), ...
_NOTE_PAIRS_SHARE = 0.1      # ... and this share of the references, tell a book's notes from figures that happen to fit
_FOOTNOTE_BOOK_SHARE = 0.75  # footnotes: the pages give at least this share of the pairs that the order gives

_NOTE_PARA_START_PAT = re.compile(r'(<p>(?:<strong>)?)(<em>)?(\d{1,4})\.(?=\s)')
_NOTE_INLINE_PAT = re.compile(r'(?<!\d)\s(\d{1,4})\.(?=\s)')
_NUMBER_NOT_TEXT_PAT = re.compile(r'\s*\d+[.,\-\u2013]')     # behind "N. ": the "10." of "9. 10. text"


def _note_entry_runs(tokens):
    """Runs of note entries from the "N." tokens of a block, in order.

    tokens: dicts with 'pos' and 'num', in document order, para-start entries and entries joined inside a
    longer paragraph alike.  Everything else in a block of notes ("p. 12.", a year, a page number) is not an
    entry: an entry follows the one before it by 1 to _NOTE_RUN_MAX_GAP; a number that goes down starts a new
    run only when it is small and the entries after it carry on from it ("1." then "2.").
    """
    runs, cur = [], None
    for i, tok in enumerate(tokens):
        n = tok['num']
        if cur is not None and cur[-1]['num'] < n <= cur[-1]['num'] + _NOTE_RUN_MAX_GAP:
            cur.append(tok)
        elif n <= _NOTE_RUN_RESTART_MAX and (cur is None or n < cur[-1]['num']):
            ahead = [t['num'] for t in tokens[i + 1:i + 3]]
            if any(n < m <= n + _NOTE_RUN_MAX_GAP for m in ahead):
                if cur:
                    runs.append(cur)
                cur = [tok]
    if cur:
        runs.append(cur)
    return runs


def _numbered_notes(html):
    """Every "N." that may begin a note, in order: dicts with 'pos', 'num', 'opens' (the "<p>" or "<p><strong>" of the
    paragraph it begins, else empty), and 'printed', 'start', 'end' and 'em' of what _mark_note_pairs replaces.  Several
    notes are often read into one paragraph, also behind the end of a note that began on the page before.  A note has a
    text: no other number with its own stop follows, as in an index ("3. 5. 7, 9."), a date ("Aug. 5. 1919, ...") or a
    note that was left empty.  None is 0."""
    found = []
    for para in re.compile(r'<p>.*?</p>', re.DOTALL).finditer(html):
        first = _NOTE_PARA_START_PAT.match(html, para.start())
        if first:
            found.append({'pos': first.start(), 'num': int(first.group(3)), 'opens': first.group(1),
                          'em': first.group(2) or '', 'printed': first.group(3), 'start': first.start(),
                          'end': first.end() + 1})
        for m in _NOTE_INLINE_PAT.finditer(html, first.end() if first else para.start(), para.end()):
            found.append({'pos': m.start(1), 'num': int(m.group(1)), 'opens': '', 'em': '',
                          'printed': m.group(1), 'start': m.start(1), 'end': m.end(1) + 2})
    return [note for note in found if note['num'] and not _NUMBER_NOT_TEXT_PAT.match(html, note['end'])]


def _mark_note_pairs(html, pairs):
    """Link each (reference, note) both ways: a match of <sup>N</sup> and a dict of _numbered_notes."""
    changes = []
    for count, (ref, note) in enumerate(pairs, start=1):
        uid = f"fn5_{count}"
        changes.append((ref.start(), ref.end(),
                        f'<sup><a id="noteref_{uid}" href="#footnote_{uid}">{ref.group(1)}</a></sup>'))
        # A note that opens in italics keeps them, after its number (EB-497)
        changes.append((note['start'], note['end'],
                        f'{note["opens"]}<a id="footnote_{uid}"></a>'
                        f'<a href="#noteref_{uid}">{note["printed"]}.</a> {note["em"]}'))
    parts, done = [], 0
    for start, end, text in sorted(changes):
        parts += [html[done:start], text]
        done = end
    return ''.join(parts) + html[done:]


def _enough_note_pairs(pairs, refs):
    return bool(pairs) and len(pairs) >= max(_NOTE_PAIRS_SHARE * len(refs), min(_NOTE_PAIRS_MIN, len(refs) / 2))


def _pairs_in_order(refs, notes):
    """{index of a reference: index of its note} for references and notes, (position, number), matched all at once and
    in order; only a pair that every best match has (ocr_page_layout._sure_pairs, EB-468).

    That gives a point for "the count begins again in both", which decides between two chapters when the notes of one
    are missing: the first would get the second one's notes.  A mark that no note answers, before each reference 1,
    takes the point away, and neither chapter is linked."""
    from ocr_page_layout import _sure_pairs
    marks, index = [], []
    for i, (pos, num) in enumerate(refs):
        if num == 1:
            marks.append((pos, -1))
            index.append(None)
        marks.append((pos, num))
        index.append(i)
    return {index[m]: k for m, k in _sure_pairs(marks, notes).items()}


def _pair_footnotes_by_page(refs, notes, page_of):
    """Pair references with the notes of their own page; those behind the last one that has its note there, with the
    notes that the next page prints before its own (EB-440).  Arguments and result as in _pairs_in_order."""
    from collections import defaultdict
    refs_on, notes_on = defaultdict(list), defaultdict(list)
    for i, (pos, _) in enumerate(refs):
        refs_on[page_of(pos)].append(i)
    for k, (pos, _) in enumerate(notes):
        notes_on[page_of(pos)].append(k)
    pairs = {}

    def _pair(some_refs, some_notes):
        found = _pairs_in_order([refs[i] for i in some_refs], [notes[k] for k in some_notes])
        pairs.update((some_refs[i], some_notes[k]) for i, k in found.items())
    pages = [page for page in sorted(refs_on) if page]      # 0: before the first page anchor
    for page in pages:
        _pair(refs_on[page], notes_on[page])
    own = dict(pairs)
    for page in pages:
        last = max((i for i in refs_on[page] if i in own), default=-1)
        first = min((own[i] for i in refs_on.get(page + 1, ()) if i in own), default=len(notes))
        _pair([i for i in refs_on[page] if i > last], [k for k in notes_on[page + 1] if k < first])
    return pairs


def _pairs_by_next_reference(refs, notes, pairs):
    """Pairs for references that _pairs_in_order left open because the numbers fit two places equally well: a numbered
    bibliography behind the last notes lets every chapter's references go one block of notes further on.  Where exactly
    one note with the number stands before the next reference with it, and between the notes already paired, it is that
    one.  The last reference with a number has no such sign and stays as it is: its notes may be missing."""
    from collections import defaultdict
    numbered = defaultdict(list)
    for k, (_, num) in enumerate(notes):
        numbered[num].append(k)
    before = [len(notes)] * len(refs)       # the note of the next paired reference
    until = [0] * len(refs)                 # the next reference with the same number, 0 for none
    following, seen = len(notes), {}
    for i in range(len(refs) - 1, -1, -1):
        pos, num = refs[i]
        before[i], until[i] = following, seen.get(num, 0)
        following, seen[num] = pairs.get(i, following), pos
    last, only = -1, {}
    for i, (pos, num) in enumerate(refs):
        if i in pairs:
            last = pairs[i]
            continue
        fit = [k for k in numbered[num] if last < k < before[i] and pos < notes[k][0] < until[i]]
        if len(fit) == 1:
            only[i] = fit[0]
    # In order among themselves as well
    some_refs, some_notes = sorted(only), sorted(set(only.values()))
    found = _pairs_in_order([refs[i] for i in some_refs], [notes[k] for k in some_notes])
    return {some_refs[i]: some_notes[k] for i, k in found.items() if only[some_refs[i]] == some_notes[k]}


def _pair_notes_in_order(refs, notes, page_of):
    """Pair references and notes whatever pages and chapters lie between (EB-450).  A note stands among others: one
    with no other paired note on its page or the pages beside it is a numbered paragraph of the text."""
    from collections import Counter
    pairs = _pairs_in_order(refs, notes)
    pairs.update(_pairs_by_next_reference(refs, notes, pairs))
    on_page = Counter(page_of(notes[k][0]) for k in pairs.values())
    return {i: k for i, k in pairs.items()
            if sum(on_page[page_of(notes[k][0]) + step] for step in (-1, 0, 1)) > 1}


def _link_inline_note_paragraphs(html, total_sups, log):
    """
    Strategy 5: notes that begin with their number and a full stop, "<p>N. text" or "... N. text" inside a paragraph.

    References and notes are paired page by page (_pair_footnotes_by_page) and all at once in order
    (_pair_notes_in_order).  A book with footnotes is one where the pages give nearly as many pairs as the order, or
    more; only these are linked then: a figure without a note on its page or the next is a verse number, or its note
    could not be read.  Any other book, with its notes after each chapter or at the back, is linked in order.

    Both look at all numbers together.  Giving each reference the next free note with its number does not: one note
    that could not be read shifts all that follow, into the next chapter or back into the one before (EB-440, EB-450).
    """
    import bisect
    from ocr_page_layout import _MOST_MATCHES
    log("  Trying inline-note-paragraph linking (Strategy 5)")
    sups = list(re.finditer(r'<sup>(\d{1,4})</sup>', html))
    if not sups:
        log("  No unlinked superscripts found")
        return html
    notes = _numbered_notes(html)
    paragraphs = sum(bool(note['opens']) for note in notes)
    if paragraphs < _NOTE_PARAS_MIN:
        log(f"  Only {paragraphs} <p>N. entries — too few for inline linking")
        return html

    refs = [(m.start(), int(m.group(1))) for m in sups]
    listed = [(note['pos'], note['num']) for note in notes]
    page_starts = [m.start() for m in re.finditer(r'<a id="page_\d+"', html)]
    if (len(refs) + sum(num == 1 for _, num in refs)) * len(listed) > _MOST_MATCHES:    # as in _pairs_in_order
        log(f"  [WARN] {len(refs)} references and {len(listed)} numbered notes are too many to pair in order: only "
            "footnotes can be linked")

    def page_of(pos):
        return bisect.bisect_right(page_starts, pos)
    pairs, where = _pair_notes_in_order(refs, listed, page_of), "in order (EB-450)"
    by_page = _pair_footnotes_by_page(refs, listed, page_of)
    if len(by_page) >= _FOOTNOTE_BOOK_SHARE * len(pairs):
        pairs, where = by_page, "on their own page or the next (EB-440)"
    if not _enough_note_pairs(pairs, refs):
        log(f"  No notes: only {len(pairs)} of {len(refs)} raised figures belong together with a numbered paragraph")
        return html
    log(f"  Inline note paragraphs: {len(pairs)} of {len(refs)} references linked, {where}")
    return _mark_note_pairs(html, [(sups[i], notes[k]) for i, k in sorted(pairs.items())])


def _link_per_page_footnotes(html, total_sups, log):
    """
    Strategy 3: Link per-page footnotes where note text appears inline near
    the body reference, formatted as <p><sup>N</sup> or <p><em><sup>N</sup>.

    Each footnote number typically appears twice: once as a body reference
    (inline <sup>N</sup>) and once as the footnote text paragraph
    (<p><sup>N</sup> note text).  Numbers restart per page.  A note on the page of its number is found however much
    text lies between, also when the number came from a later page with the end of its sentence (EB-482).
    """
    log("  Trying per-page footnote linking (Strategy 3)")

    # Find all unlinked <sup>N</sup>
    sup_pat = re.compile(r'<sup>(\d{1,4})</sup>' + _FROM_LATER_PAGE_PAT)
    all_sups = list(sup_pat.finditer(html))
    if not all_sups:
        log("  No unlinked superscripts found")
        return html

    # Classify each <sup> as body-ref or footnote-text.
    # A footnote paragraph starts with <p><sup> or <p><em><sup>.
    # Multiple footnotes can be crammed into one paragraph:
    #   <p><sup>9</sup> ref text <sup>10</sup> ref text</p>
    # All <sup> inside such paragraphs are footnote texts.
    fn_para_starts = re.compile(r'<p>(?:<em>)?\s*<sup>\d{1,4}</sup>')
    fn_para_ranges = []
    for pm in fn_para_starts.finditer(html):
        p_end = html.find('</p>', pm.end())
        if p_end >= 0:
            fn_para_ranges.append((pm.start(), p_end + 4))

    body_refs = []
    footnote_texts = []
    for m in all_sups:
        in_fn_para = any(s <= m.start() < e for s, e in fn_para_ranges)
        if in_fn_para:
            footnote_texts.append(m)
        else:
            body_refs.append(m)

    log(f"  Found {len(body_refs)} body references, {len(footnote_texts)} footnote texts")

    if not footnote_texts:
        log("  No footnote text paragraphs found — skipping")
        return html

    # Match each body ref to nearest forward footnote text with same number
    counter = 0
    replacements = []
    used_footnotes = set()
    pages_of, _ = _pages_and_words(html)

    for br in body_refs:
        num = br.group(1)
        br_pos = br.start()
        page = pages_of(br_pos)[0] + int(br.group(2) or 0)
        best = None
        for ft in footnote_texts:
            if ft.start() in used_footnotes:
                continue
            if ft.group(1) == num and ft.start() > br_pos \
                    and (pages_of(ft.start())[0] == page or not br.group(2) and ft.start() - br_pos <= 5000):
                best = ft
                break
        if best is None:
            continue

        counter += 1
        used_footnotes.add(best.start())
        uid = f"fn_{counter}"

        # Body ref: <sup>N</sup> → <sup><a id=... href=...>N</a></sup>
        replacements.append((br.start(), br.end(),
            f'<sup><a id="noteref_{uid}" href="#footnote_{uid}">'
            f'{num}</a></sup>'))

        # Footnote text: <sup>N</sup> → <sup><a id=...></a><a href=...>N</a></sup>
        replacements.append((best.start(), best.end(),
            f'<sup><a id="footnote_{uid}"></a>'
            f'<a href="#noteref_{uid}">{num}</a></sup>'))

    if counter == 0:
        log("  No footnote pairs matched — skipping")
        return html

    # Apply replacements in a single forward pass
    replacements.sort(key=lambda x: x[0])
    parts = []
    prev_end = 0
    for start, end, new_text in replacements:
        parts.append(html[prev_end:start])
        parts.append(new_text)
        prev_end = end
    parts.append(html[prev_end:])
    result = ''.join(parts)

    log(f"  Per-page footnotes: {counter} pairs linked")
    return result


# EB-462: a piece of a split word that another piece follows: letters, then at most a mark that stands where the word was
# broken (a line-end hyphen, or what a scan or a font makes of one or of an accent), but no letter outside A-Z, figure,
# apostrophe, quote or bracket.
_SPLIT_WORD_PIECE = re.compile(r'''[^A-Za-z]*[A-Za-z]+[^\w'\u2018\u2019"\u201c\u201d()\[\]{}]*''')

# EB-467: marks the space STEP 1c puts after a dash, so that it can be taken out again. A Unicode noncharacter: no text
# holds one.
_DASH_GAP = '\ufdd0'

# EB-474: words with this count or more in pyspellchecker's word list, and 3 letters or more, are common: a run of them
# stays apart even when it makes a dictionary word ("cut off", "every day"). Measured on 49 books: at 200,000 about 1,000
# wrong joins go and at most 100 right ones ("some thing"); at 50,000 real repairs go too ("under standing").
_COMMON_WORD_COUNT = 200_000


def _fix_ligature_splits(para_dicts, log):
    """
    Fix ligature decomposition splits in paragraph text.
    Reusable by both pdfminer HTML path and legacy pypdf path.
    Handles: fi/fl splits, ffi/ffl triple splits, Th+word splits, hyphen-splits,
    and spaced-character wide-tracking artifacts (EB-213, EB-214).
    """
    try:
        from spellchecker import SpellChecker
        spell = SpellChecker()
    except ImportError:
        log("  pyspellchecker not installed — skipping ligature fixes")
        return

    total_fixes = 0

    # Phase 3e helpers: spaced-character collapse for HTML/pdfminer path (EB-213, EB-214)
    # Wide-tracked fonts produce per-glyph spaces: "W I L L I A M" instead of "WILLIAM".
    # Pattern extended to include brackets for code artifacts like "A [ 1 2 ]" (EB-214).
    _sp3e_pat = re.compile(
        r'(?<!\S)'                                      # preceded by whitespace or string start
        r'((?:[\w,.\';:!?\-\[\]\{\}] ){3,}'            # 3+ single-char tokens each followed by space
        r'[\w,.\';:!?\-\[\]\{\}])'                     # final single char (no trailing space)
        r'(?!\S)'                                       # followed by whitespace or string end
    )
    _sp3e_words = set(spell.word_frequency.words())

    def _sp3e_greedy(letters):
        """Greedy longest-match dictionary split of a letter run."""
        result, i, n = [], 0, len(letters)
        while i < n:
            best = None
            for length in range(min(n - i, 20), 0, -1):
                cand = letters[i:i + length]
                if length == 1:
                    if cand.lower() in ('a', 'i', 'o'):
                        best = cand
                    break
                if cand.lower() in _sp3e_words:
                    best = cand
                    break
            if best:
                result.append(best)
                i += len(best)
            else:
                end = i + 1
                for k in range(i + 2, n + 1):
                    rem = letters[k:k + 20]
                    if any(rem[:wl].lower() in _sp3e_words
                           for wl in range(min(len(rem), 20), 1, -1)):
                        end = k
                        break
                else:
                    end = n
                result.append(letters[i:end])
                i = end
        return ' '.join(result)

    def _sp3e_collapse(run_text):
        """Collapse a spaced single-char run into normal text.

        ALL-CAPS/mostly-caps runs (publisher names, acronyms): collapse directly with
        l→I correction and punctuation-based spacing.  Mixed/lowercase runs: use
        spell-dict word-boundary recovery identical to Phase 8 of fix_ocr_artifacts().
        """
        raw = run_text.replace(' ', '')
        alpha_chars = [c for c in raw if c.isalpha()]
        upper_ratio = (sum(c.isupper() for c in alpha_chars) / len(alpha_chars)
                       ) if alpha_chars else 0

        if upper_ratio >= 0.5:
            # Fix OCR confusion: lowercase 'l' between uppercase/digit chars is 'I'
            fixed = re.sub(r'(?<=[A-Z\d])l(?=[A-Z\d])', 'I', raw)
            fixed = re.sub(r'^l(?=[A-Z])', 'I', fixed)
            fixed = re.sub(r'(?<=[A-Z])l$', 'I', fixed)
            # Tokenise by punctuation so "WILLIAMB.EERDMANS" → "WILLIAM B. EERDMANS"
            parts = re.findall(r'[A-Za-z]+|[^A-Za-z]+', fixed)
            joined = ' '.join(p.strip() for p in parts)
            # Tighten punctuation: "B . E" → "B. E", "[" / "]" attach to content
            joined = re.sub(r'\s+([.,;:!?\-\[\]\{\}])(\s*)', r'\1\2', joined)
            joined = re.sub(r'([\[\{])\s+', r'\1', joined)
            return joined.strip()
        else:
            # Mixed/lowercase — spell-dict word-boundary recovery (mirrors Phase 8)
            tokens = re.findall(r'[a-zA-Z]+|[^a-zA-Z]+', raw)
            parts = []
            for tok in tokens:
                if re.match(r'^[a-zA-Z]+$', tok):
                    parts.append(_sp3e_greedy(tok))
                else:
                    parts.append(tok)
            result = []
            for part in parts:
                if not result:
                    result.append(part)
                elif (re.match(r'^[a-zA-Z]', part)
                      and result and re.search(r'[a-zA-Z]$', result[-1])):
                    result.append(' ' + part)
                elif re.match(r'^[^a-zA-Z]', part):
                    result.append(part + ' ')
                else:
                    result.append(part)
            return ''.join(result).strip()

    for p in para_dicts:
        if p.get('is_page_marker') or not p.get('text', '').strip():
            continue
        if p.get('is_monospace'):       # EB-435: code keeps its spacing and its spelling
            continue
        text = p['text']
        original = text

        # Multi-space normalization
        text = re.sub(r'  +', ' ', text)

        # Phase 3c: "Th e"→"The", "th at"→"that", "Th is"→"This"
        def _th_repl(m):
            prefix = m.group(0)[:2]  # "Th" or "th"
            merged = prefix + m.group(1)
            return merged if merged.lower() in spell else m.group(0)
        text = re.sub(r'\b[Tt]h (\w+)', _th_repl, text)

        # Phase 3d: fi/fl ligature splits — "fi gures" → "figures"
        def _fifl_repl(m):
            prefix, suffix = m.group(1), m.group(2)
            merged = prefix + suffix
            if merged.lower() in spell:
                return merged
            for suf in ('ing', 'ed', 'tion', 'sion', 'ly', 'er', 'ment', 'ness', 'ous',
                        'ive', 'al', 'ence', 'ance', 'ity', 'able', 'ible'):
                if merged.lower().endswith(suf):
                    root = merged[:len(merged)-len(suf)].lower()
                    if root in spell or root + 'e' in spell:
                        return merged
            return m.group(0)
        text = re.sub(r'\b(\w*f[il]) (\w+)', _fifl_repl, text)

        # Phase 3d permissive: fi/fl merges the spellchecker couldn't validate
        # (Latin/Greek/Hebrew terms absent from English dictionary).
        # Safe because "fi" and "fl" are never standalone words.
        def _fifl_permissive(m):
            prefix, suffix = m.group(1), m.group(2)
            merged = prefix + suffix
            if len(merged) < 5 or suffix[0].isupper():
                return m.group(0)
            return merged
        text = re.sub(r'\b(\w*f[il]) ([a-z]\w+)', _fifl_permissive, text)

        # Phase 3d extended: ffi/ffl triple ligature — "tra ffi cking" → "trafficking"
        def _ffi_repl(m):
            prefix = m.group(1) or ''
            lig, suffix = m.group(2), m.group(3)
            merged = prefix + lig + suffix
            if merged.lower() in spell:
                return merged[0].upper() + merged[1:] if prefix and prefix[0].isupper() else merged
            for suf in ('ing', 'ed', 'tion', 'ly', 'er', 'ers', 'ment', 'es',
                        'ence', 'ance', 'al', 'le', 'les'):
                if merged.lower().endswith(suf):
                    root = merged[:len(merged)-len(suf)].lower()
                    if root in spell or root + 'e' in spell:
                        return merged[0].upper() + merged[1:] if prefix and prefix[0].isupper() else merged
            return m.group(0)
        text = re.sub(r'\b(\w*?)[\s]?(ff[il]) (\w+)', _ffi_repl, text)

        # Phase 3b: Hyphen-split rejoining — "sym bolic" → "symbolic"
        # Also handles multi-fragment splits: "att en tion" → "attention"
        # Pre-split: detach ligature fragments glued to em dashes/hyphens
        # e.g., "death—fi tt ing" → "death— fi tt ing" so "fi tt ing" merges
        text = re.sub(r'(\u2014|\u2013)([a-z]{1,4})\b', rf'\1{_DASH_GAP} \2', text)
        words = text.split(' ')
        j = 0
        while j < len(words) - 1:
            left = words[j]
            # Skip words containing HTML tags entirely as merge starters
            if '<' in left or '>' in left:
                j += 1
                continue
            lc = re.sub(r'^[^A-Za-z]*', '', re.sub(r'[^A-Za-z]*$', '', left))
            if not lc:
                j += 1
                continue
            # Try merging 2 to 8 consecutive fragments (EB-464: a letter-spaced scan cuts a word into more than 4)
            merged_match = None
            for span in range(2, min(9, len(words) - j + 1)):
                fragments = []
                all_ok = True
                trailing_remainder = ''
                # EB-474: a mark at the break, such as a line-end hyphen, says that the pieces are one word
                marked = any(not words[k][-1:].isalpha() for k in range(j, j + span - 1))
                for k in range(j, j + span):
                    # Punctuation ends a word boundary. It must not disappear
                    # when combining extraction fragments ("Rite, es tablished"
                    # otherwise becomes "Ritees tablished").
                    if k < j + span - 1 and re.search(r'[.,;:!?][^A-Za-z]*$', words[k]):
                        all_ok = False
                        break
                    # EB-462: a join must not lose text. Only each piece's first run of A-Z goes into the joined
                    # word, so a piece that holds more is no piece of a split word ("non-Jewish readers" came out
                    # "nonreaders", and a year before an "s" as the "s" alone), nor is one that starts with a mark
                    # ("farmer 's", "Miller (ed.)"). A mark where the word was broken still goes ("ex- ample").
                    # EB-464: that run must be the piece's whole first word: "du décret" was looked up as "dud".
                    if (k > j and not re.match(r'[A-Za-z]+(?![^\W\d_])', words[k])) or (
                            k < j + span - 1 and not _SPLIT_WORD_PIECE.fullmatch(words[k])):
                        all_ok = False
                        break
                    # Skip words containing HTML tags — merging tag fragments
                    # with text produces false positives (e.g. <em>+End→"emend")
                    # and destroys the tag structure, causing unclosed <em>/<strong>.
                    if '<' in words[k] or '>' in words[k]:
                        all_ok = False
                        break
                    frag = re.sub(r'^[^A-Za-z]*', '', re.sub(r'[^A-Za-z]*$', '', words[k]))
                    if not frag:
                        all_ok = False
                        break
                    # Use only the first alpha run if the fragment contains
                    # internal punctuation (e.g., "y-three" → "y", remainder="-three")
                    alpha_m = re.match(r'^([A-Za-z]+)', frag)
                    if alpha_m and alpha_m.group(1) != frag:
                        trailing_remainder = frag[len(alpha_m.group(1)):]
                        frag = alpha_m.group(1)
                    else:
                        trailing_remainder = ''
                    # EB-464: a capital after a small letter starts a new word ("Grand Master", "Arthur S.").
                    if fragments and frag[0].isupper() and fragments[-1][-1].islower():
                        all_ok = False
                        break
                    # EB-474: so does a common word in small letters after two capitals or more ("VI and"). Any other
                    # piece there is one of a split word ("T hermal", "CHA rter" in a scan's small capitals).
                    before = ''.join(fragments)
                    if (not marked and len(before) > 1 and before.isupper() and frag.islower()
                            and spell.word_frequency[frag] >= _COMMON_WORD_COUNT):
                        all_ok = False
                        break
                    fragments.append(frag)
                if not all_ok:
                    break
                # Skip all-uppercase fragment pairs — these are headings
                # where word spacing is intentional (e.g., "SUPER MAN"
                # should NOT become "SUPERMAN" since bookmark matching
                # depends on exact text).
                if all(f.isupper() for f in fragments):
                    continue
                # Skip if all fragments are valid words — these are separate
                # words, not ligature-split fragments.
                # Exception: allow merge when the last fragment looks like a
                # suffix (e.g., "kidnap" + "ping" → "kidnapping" via -ing)
                # AND no fragment is a common function word (articles,
                # prepositions, pronouns, auxiliaries).  Without the function-
                # word guard, "as"+"a"→"asa", "in"+"a"→"ina",
                # "to"+"live"→"tolive" all become false positives.
                _suffix_patterns = ('ing', 'tion', 'sion', 'ment', 'ness', 'ous',
                                    'ive', 'ence', 'ance', 'ity', 'ible', 'able',
                                    'ful', 'less', 'ings', 'ments', 'ly', 'ed',
                                    'er', 'ers', 'est', 'ies', 'es', 'ised', 'ized')
                _func_words = {
                    'a', 'an', 'as', 'at', 'be', 'by', 'do', 'go',
                    'he', 'i', 'if', 'in', 'is', 'it', 'me', 'my',
                    'no', 'of', 'on', 'or', 'so', 'to', 'up', 'us',
                    'we', 'am', 'has', 'had', 'the', 'and', 'but',
                    'for', 'not', 'was', 'are', 'his', 'her', 'its',
                    'can', 'did', 'get', 'let', 'our', 'own', 'per',
                    'she', 'too', 'two', 'use', 'who', 'why', 'yet',
                    'you', 'may', 'all', 'any', 'few', 'how', 'new',
                    'now', 'old', 'one', 'out', 'say', 'see', 'way',
                }
                if all(f.lower() in spell for f in fragments):
                    if any(f.lower() in _func_words for f in fragments):
                        continue  # function word — never merge
                    last_is_suffix = any(fragments[-1].lower().endswith(s)
                                         for s in _suffix_patterns)
                    if all(len(f) > 3 for f in fragments) and not last_is_suffix:
                        continue
                # Skip if total merged length would be unreasonably long
                joined = ''.join(f.lower() for f in fragments)
                if len(joined) > 20:
                    break
                if not marked and all(len(f) > 2 and spell.word_frequency[f.lower()] >= _COMMON_WORD_COUNT
                                      for f in fragments):
                    continue        # EB-474: common words, not the pieces of one
                # Keep looking after a match: a longer merge might also work (prefer longest).
                # EB-464: only a dictionary word counts. A word plus a suffix also let whole words
                # through ("were able" as "wereable", "Roman city" as "Romancity").
                if joined in spell:
                    merged_match = (span, fragments, joined, trailing_remainder)

            if merged_match:
                span, fragments, joined, trailing_remainder = merged_match
                # Preserve leading punctuation from first word and trailing from last
                lp = re.match(r'^([^A-Za-z]*)', words[j]).group(1)
                rs = re.search(r'([^A-Za-z]*)$', words[j + span - 1]).group(1)
                # Preserve original case of first letter
                merged_word = ''.join(fragments)
                # Append any trailing remainder from truncated last fragment
                # (e.g., "y-three" truncated to "y" → remainder "-three")
                words[j] = lp + merged_word + trailing_remainder + rs
                for _ in range(span - 1):
                    words.pop(j + 1)
                continue
            j += 1
        text = ' '.join(words).replace(_DASH_GAP + ' ', '')     # EB-467: "one\u2014and" had no space after its dash

        # Phase 3e: Spaced-character collapse (EB-213, EB-214)
        sp3e_matches = list(_sp3e_pat.finditer(text))
        if sp3e_matches:
            new_text = text
            for m in reversed(sp3e_matches):
                run = m.group(1)
                distinct = set(c for c in run if c.isalpha())
                has_brackets = any(c in '[]{}' for c in run)
                if len(distinct) < 3 and not has_brackets:
                    continue
                collapsed = _sp3e_collapse(run)
                if collapsed != run:
                    new_text = new_text[:m.start(1)] + collapsed + new_text[m.end(1):]
                    log(f"  [Phase 3e] {run!r:.60} → {collapsed!r:.40}")
            text = new_text

        if text != original:
            p['text'] = text
            total_fixes += 1

    if total_fixes:
        log(f"  Ligature fixes applied to {total_fixes} paragraphs")


# EB-386: the joint between two italic runs, and the two pieces of a word split at a ligature around it.
_ITALIC_RUN_JOINT = re.compile(r'\s*</em>\s*<em>\s*')
# Before the joint, a ligature as STEP 1c reads one: a "Th" standing alone (its Phase 3c), or a word
# that ends in fi or fl, ffi and ffl included (its Phase 3d).
_LIGATURE_PIECE_BEFORE = re.compile(r'(?<![^\W\d_])(?:[Tt]h|[^\W\d_]*f[il])$')
# After the joint, the rest of the word, starting in lower case.
_LIGATURE_PIECE_AFTER = re.compile(r'[a-z][^\W\d_]*')


def _merge_italic_runs(html):
    """Merge adjacent italic runs into one, each joint a single space (STEP 2, and STEP 3 again).

    EB-386: pdfminer gives a ligature ("Th", "fi") and the rest of its word as two pieces. When the
    space between them is not set in the italic font, each piece is its own run:
    ``<em>Th </em> <em>e Foo</em>``. STEP 1c mends "Th e" in plain text but skips a word that holds a
    tag, so the merge used to print "Th e". Such a joint is now closed up when the piece before it is
    a ligature as STEP 1c reads one and the two pieces make a dictionary word ("The", "Theory",
    "figures"). A word that only ends in "th" ("Macbeth"), an abbreviation with its point ("S. Th."),
    pieces that make no word ("Th and U") and every other joint keep the space, as before; so does
    every joint when the dictionary is not installed.
    """
    def _joint(m):
        after = _LIGATURE_PIECE_AFTER.match(html, m.end())
        if after:
            before = _LIGATURE_PIECE_BEFORE.search(html, max(0, m.start() - 40), m.start())
            if before:
                words = _broken_word_dictionary()
                if words is not None and (before.group(0) + after.group(0)).lower() in words:
                    return ''
        return ' '

    return _ITALIC_RUN_JOINT.sub(_joint, html)


def process_kindle_html(pdf_path, output_path, log, api_key=None, force_columns=False,
                        skip_footnotes=False, apply_ai_fixes=False,
                        tesseract_path=None, poppler_path=None, ocr_dpi=300,
                        no_cache=False, use_vision=False, vision_cost_limit=15.0,
                        use_gemini=False, gemini_remediate=False,
                        gemini_cost_limit=5.0, gemini_model=None,
                        compare_extractors_enabled=False,
                        extract_images=True,
                        _pending_corrections=None, export_corrections=False,
                        chunk_size=200, chunk_threshold=500,
                        use_pymupdf_tables=False,
                        ocr_pages=None,
                        reuse_ocr_pages=True):
    """
    HTML-based Kindle extraction using pdfminer font metadata.
    Produces semantic HTML with heading levels, blockquotes, and attributions
    derived from font size/bold/italic properties in the source PDF.

    If Tier 1 text quality is poor (score <= 70), auto-escalates to Tesseract 5
    OCR (Tier 2) and keeps whichever result scores higher.

    If use_vision=True or use_gemini=True, transcribes with the configured OCR
    provider (local by default). ocr_pages selects exact source pages to repair.
    It never starts a whole-book vision OCR by itself: Convert-ToKindle decides
    the route and names the machine (EB-394).
    reuse_ocr_pages=False reads every page again instead of using saved ones (EB-413).
    """
    import time as _time_mod
    _extraction_start = _time_mod.time()
    # Resolve gemini_model from config if not explicitly provided
    if gemini_model is None:
        gemini_model = _load_api_model("gemini_flash")
    tier_used = 1
    extraction_method = 'pdfminer_html'
    if force_columns:
        extraction_method = 'column_aware'
    vision_cost = 0
    quality = None
    _ocr_remediation = None
    _ocr_book = None   # EB-413: set when whole-book OCR produced the text
    _ocr_layout = None   # EB-412: its decided page layout
    _pdf_producer = None
    _pdf_creator = None

    # Capture PDF producer metadata for pattern recognition
    try:
        from pypdf import PdfReader as _PdfReader
        _meta_reader = _PdfReader(pdf_path)
        _meta = _meta_reader.metadata
        if _meta:
            _pdf_producer = str(_meta.producer)[:200] if _meta.producer else None
            _pdf_creator = str(_meta.creator)[:200] if _meta.creator else None
            if _pdf_producer:
                log(f"  PDF producer: {_pdf_producer}")
            if _pdf_creator:
                log(f"  PDF creator: {_pdf_creator}")
    except Exception:
        pass

    # ── Vision extraction (Tier 3) — explicit opt-in only ──────────
    if use_vision:
        log("\n-- STEP 0: Checking for PDF bookmarks -----------------")
        bookmarks = extract_bookmarks(pdf_path, log)
        resolve_bookmarks_by_coordinates(pdf_path, bookmarks, log)

        log("\n-- STEP 1 (VISION): Configured vision transcription -------")
        log("  Tier 3 extraction — configured OCR provider (local by default)")

        vision_result = extract_text_vision(
            pdf_path, log,
            api_key=api_key,
            poppler_path=poppler_path,
            dpi=200,
            batch_size=3,
            cost_limit=vision_cost_limit,
            reuse_pages=reuse_ocr_pages,
        )

        if vision_result and vision_result.get('text'):
            vision_text, _ = normalize_encoding(vision_result['text'], log=log)
            para_dicts, body_size, _ocr_layout = _layout_ocr_book(vision_text, log)
            _ocr_layout.report['blank_pages'] = vision_result.get('blank_pages', [])
            tier_used = 3
            _ocr_book = _ocr_book_facts(vision_result)
            extraction_method = vision_result.get('extraction_method', 'local_vision')
            vision_cost = vision_result.get('cost_usd', 0)

            vision_text_flat = '\n'.join(d.get('text', '') for d in para_dicts)
            try:
                quality = score_text_layer_quality(vision_text_flat, log=log)
                log(f"  Vision text quality: {quality.get('score', 0)}/100")
            except Exception:
                quality = {'score': 85, 'recommendation': 'accept',
                           'tier_suggestion': 1, 'details': {}}
            log(f"  Vision cost: ${vision_cost:.4f}")
        else:
            log("  Vision extraction failed or returned no text — "
                "falling back to standard extraction")
            use_vision = False

    # ── Configured OCR extraction (Tier 2.5) — explicit opt-in only ──────
    gemini_cost = 0
    if use_gemini and not use_vision:
        log("\n-- STEP 0: Checking for PDF bookmarks -----------------")
        bookmarks = extract_bookmarks(pdf_path, log)
        resolve_bookmarks_by_coordinates(pdf_path, bookmarks, log)

        log("\n-- STEP 1 (OCR): Configured OCR transcription ---------")
        log("  Tier 2.5 extraction — configured OCR provider (local by default)")

        try:
            from local_vlm_ocr import extract_text_ocr as extract_text_vlm_ocr

            gemini_result = extract_text_vlm_ocr(
                pdf_path, log,
                poppler_path=poppler_path,
                dpi=200,
                batch_size=5,
                cost_limit=gemini_cost_limit,
                model=gemini_model,
                reuse_pages=reuse_ocr_pages,
            )

            if gemini_result and gemini_result.get('text'):
                gemini_text, _ = normalize_encoding(gemini_result['text'], log=log)
                para_dicts, body_size, _ocr_layout = _layout_ocr_book(gemini_text, log)
                _ocr_layout.report['blank_pages'] = gemini_result.get('blank_pages', [])
                tier_used = 2
                _ocr_book = _ocr_book_facts(gemini_result)
                extraction_method = gemini_result.get('extraction_method', 'local_vision')
                gemini_cost = gemini_result.get('cost_usd', 0)

                gemini_text_flat = '\n'.join(
                    d.get('text', '') for d in para_dicts)
                try:
                    quality = score_text_layer_quality(gemini_text_flat, log=log)
                    log(f"  OCR text quality: {quality.get('score', 0)}/100")
                except Exception:
                    quality = {'score': 85, 'recommendation': 'accept',
                               'tier_suggestion': 1, 'details': {}}
                log(f"  OCR cost: ${gemini_cost:.4f}")
            else:
                log("  OCR extraction failed — falling back to standard extraction")
                use_gemini = False

        except RuntimeError as e:
            _stop_if_directed(e)
            log(f"  OCR not available: {e}")
            log(f"  Falling back to standard extraction")
            use_gemini = False
        except Exception as e:
            _stop_if_directed(e)
            log(f"  OCR error (non-blocking): {e}")
            use_gemini = False

    _timing = {}  # FU-3: duration breakdown

    if not use_vision and not use_gemini:
        # ── Standard Tier 1/2 extraction ──────────────────────────
        log("\n-- STEP 0: Checking for PDF bookmarks -----------------")
        bookmarks = extract_bookmarks(pdf_path, log)
        resolve_bookmarks_by_coordinates(pdf_path, bookmarks, log)

        _t_extract = _time_mod.time()
        log("\n-- STEP 1: Extracting text with font metadata --")

        # ── Page count check for chunking (EB-74) ────────────────────
        import pymupdf as _pymupdf_count
        _doc_count = _pymupdf_count.open(pdf_path)
        _total_pages = len(_doc_count)
        _doc_count.close()

        _CHUNK_THRESHOLD = chunk_threshold
        _CHUNK_SIZE = chunk_size
        _use_chunking = _CHUNK_THRESHOLD > 0 and _total_pages >= _CHUNK_THRESHOLD

        if _use_chunking:
            _num_chunks = (_total_pages + _CHUNK_SIZE - 1) // _CHUNK_SIZE
            log(f"  Large PDF: {_total_pages} pages (threshold: {_CHUNK_THRESHOLD}) "
                f"— using chunked extraction ({_num_chunks} chunks of {_CHUNK_SIZE})")

        # ── Timeout-protected extraction (EB-65, EB-74) ──────────────
        # pdfminer can hang indefinitely on certain PDFs (complex academic
        # texts, corrupted font tables).  Wrap in a thread with a timeout.
        # EB-74: scale timeout for large PDFs using chunked extraction.
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as _FuturesTimeout
        if _use_chunking:
            _num_chunks = (_total_pages + _CHUNK_SIZE - 1) // _CHUNK_SIZE
            _EXTRACTION_TIMEOUT = 300 + (_num_chunks - 1) * 120
            log(f"  Timeout scaled to {_EXTRACTION_TIMEOUT}s for {_num_chunks} chunks")
        else:
            _EXTRACTION_TIMEOUT = 300  # 5 minutes — generous; normal books < 30s

        with ThreadPoolExecutor(max_workers=1) as _pool:
            if _use_chunking:
                _future = _pool.submit(_extract_chunked, pdf_path, log,
                                       force_columns=force_columns,
                                       chunk_size=_CHUNK_SIZE,
                                       total_pages=_total_pages,
                                       use_pymupdf_tables=use_pymupdf_tables)
            else:
                _future = _pool.submit(extract_with_pdfminer_html, pdf_path, log,
                                       force_columns=force_columns,
                                       use_pymupdf_tables=use_pymupdf_tables)
            try:
                para_dicts, body_size = _future.result(timeout=_EXTRACTION_TIMEOUT)
            except _FuturesTimeout:
                _future.cancel()
                log(f"  [WARN] extraction timed out after {_EXTRACTION_TIMEOUT}s"
                    f" — falling through to fallback")
                para_dicts = []
                body_size = 12.0

        # Repair explicitly selected source pages before cross-page joins can
        # move their text into neighboring page records. Preserve failures in
        # their original form and report exactly which pages were replaced.
        if ocr_pages:
            pages_to_fix = list(ocr_pages)
            _ocr_remediation = {
                'requested_pages': pages_to_fix, 'applied_pages': [],
                'failed_pages': list(pages_to_fix), 'cost_usd': 0,
            }
            try:
                from local_vlm_ocr import remediate_pages_ocr

                _rem_result = remediate_pages_ocr(
                    pdf_path, pages_to_fix, log, poppler_path=poppler_path,
                    dpi=200, model=gemini_model,
                )
                if _rem_result and _rem_result.get('pages'):
                    _applied_pages = _replace_ocr_pages(
                        para_dicts, _rem_result['pages'], body_size, log)
                    _ocr_remediation.update({
                        'provider': _rem_result.get('provider'),
                        'provider_resolved': _rem_result.get('provider_resolved'),
                        'applied_pages': _applied_pages,
                        'failed_pages': sorted(set(pages_to_fix) - set(_applied_pages)),
                        'cost_usd': _rem_result.get('cost_usd', 0),
                    })
                    gemini_cost += _rem_result.get('cost_usd', 0)
                    log(f"  Targeted OCR: repaired {len(_applied_pages)}/{len(pages_to_fix)} source pages before formatting")
            except Exception as exc:
                _stop_if_directed(exc)
                log(f"  Targeted OCR failed; preserving original page text: {exc}")

        # ── Text layer quality scoring ──────────────────────────────────
        all_text_for_scoring = ' '.join(
            p['text'] for p in para_dicts
            if p.get('text') and not p.get('is_page_marker')
        )
        quality = score_text_layer_quality(all_text_for_scoring, log)
        log(f"  Text layer quality score: {quality['score']}/100 — "
            f"{quality['recommendation']}")
        if quality['score'] < 75:
            log(f"  Warning: Quality below threshold. Details:")
            for check, detail in quality['details'].items():
                if isinstance(detail, dict) and 'score' in detail:
                    log(f"    {check}: {detail['score']}/100")

        # ── EB-215: OCR debris density, a warning only (EB-394) ────────
        # A book with a text layer keeps it, however much debris it carries. Whether reading such a book whole
        # with the vision model does better is not measured yet (EB-420), so the extractor never starts that
        # itself: whole-book OCR runs only when use_gemini or use_vision asks for it.
        _debris_density = compute_ocr_debris_density(all_text_for_scoring)
        log(f"  OCR debris density: {_debris_density:.1%}")
        try:
            import json as _json
            _cfg_path = Path(__file__).resolve().parent.parent / "config" / "settings.json"
            _debris_threshold = float(
                _json.loads(_cfg_path.read_text(encoding='utf-8'))
                .get('ocr_escalation', {})
                .get('threshold', 0.15)
            ) if _cfg_path.exists() else 0.15
        except Exception:
            _debris_threshold = 0.15
        if _debris_density >= _debris_threshold and not ocr_pages:
            _book_label = getattr(pdf_path, 'name', str(pdf_path))
            log(f"  [WARN] OCR debris density {_debris_density:.1%} on '{_book_label}'"
                f" (threshold: {_debris_threshold:.0%}). The text layer is kept: reading a book that has"
                f" one whole with the vision model is not measured yet (EB-420). -UseOCR reads it whole;"
                f" -OcrPages repairs named pages.")

        _take_off_running_heads(para_dicts, log)    # EB-458: before anything changes the paragraphs' text

        log("\n-- STEP 1a: Fixing word merges in extraction output ----")
        _fix_word_merges_html(para_dicts, log)

        log("\n-- STEP 1a2: Early running-header marking (EB-212) ----")
        # Mark A2 running headers BEFORE rejoin so the fragment-merge pass
        # can skip them and prevent running-header text from being absorbed
        # into adjacent body paragraphs across page boundaries.
        _mark_a2_running_headers(para_dicts, log, body_size)

        log("\n-- STEP 1b: Rejoining page-boundary fragments ----------")
        para_dicts = rejoin_html_fragments(para_dicts, body_size, log)

        log("\n-- STEP 1c: Fixing ligature splits --------------------")
        _fix_ligature_splits(para_dicts, log)

        # ── STEP 1c2: Encoding normalization (SCRUM-165) ────────────
        log("\n-- STEP 1c2: Encoding normalization --------------------")
        total_encoding_fixes = 0
        for pd in para_dicts:
            if pd.get('text'):
                cleaned, enc_stats = normalize_encoding(pd['text'], log=None)  # Silent per-para
                if enc_stats['replacements_made'] > 0:
                    pd['text'] = cleaned
                    total_encoding_fixes += enc_stats['replacements_made']
        if total_encoding_fixes > 0:
            log(f"  Fixed {total_encoding_fixes} encoding issues across {len(para_dicts)} paragraphs")
        else:
            log(f"  No encoding issues found")

        # ── STEP 1d: Page-number debris removal (EB-212) ─────────────
        # Must run AFTER Phase 3e (ligature/spaced-char fixes) so that
        # wide-tracked "2 5 6" has been collapsed to "256" before matching.
        log("\n-- STEP 1d: Page-number debris removal (EB-212) -------")
        _strip_page_number_debris(para_dicts, log)

        # ── STEP 1c3: PyMuPDF text fallback (EB-65) ──────────────────
        # pdfminer sometimes returns zero text from PDFs that have a
        # valid text layer (CIDFont encoding issues, etc.).  PyMuPDF uses
        # a different extraction engine and often succeeds where pdfminer
        # fails.  Try it BEFORE OCR since it's faster and preserves the
        # original text rather than re-recognising from images.
        tier1_text = '\n'.join(d.get('text', '') for d in para_dicts)
        tier1_word_count = len(tier1_text.split()) if tier1_text else 0

        if tier1_word_count < 200 and not ocr_pages:
            log(f"\n-- STEP 1c3: PyMuPDF text fallback ---------------------")
            log(f"  Trigger: pdfminer produced only {tier1_word_count} words")
            try:
                import pymupdf as _fitz
                _fb_doc = _fitz.open(pdf_path)
                _fb_pages = []
                for _fb_page in _fb_doc:
                    _fb_pages.append(_fb_page.get_text())
                _fb_doc.close()
                _fb_text = '\n'.join(_fb_pages)
                _fb_word_count = len(_fb_text.split())

                if _fb_word_count > max(tier1_word_count * 2, 200):
                    log(f"  PyMuPDF extracted {_fb_word_count} words"
                        f" (pdfminer got {tier1_word_count}) — switching")
                    _fb_text, _ = normalize_encoding(_fb_text, log=log)
                    para_dicts, body_size = _plain_text_to_para_dicts(_fb_text, log)
                    extraction_method = 'pymupdf_fallback'
                    # Re-score with PyMuPDF text
                    tier1_text = _fb_text
                    tier1_word_count = _fb_word_count
                    quality = score_text_layer_quality(_fb_text, log=log)
                    log(f"  Quality score after PyMuPDF fallback: "
                        f"{quality.get('score', 0)}/100")
                else:
                    log(f"  PyMuPDF got {_fb_word_count} words — not enough improvement")

            except ImportError:
                log(f"  pymupdf not installed — skipping PyMuPDF fallback")
            except Exception as e:
                log(f"  PyMuPDF fallback error (non-blocking): {e}")

        # ── STEP 1d: Zero-text OCR escalation (SCRUM-148) ──────────
        # If Tier 1 extraction produced very little text from a large PDF,
        # the text layer is probably empty/corrupted. Try OCR on page images.
        tier1_text = '\n'.join(d.get('text', '') for d in para_dicts)
        tier1_word_count = len(tier1_text.split()) if tier1_text else 0
        file_size_mb = os.path.getsize(pdf_path) / (1024 * 1024)
        _escalation_info = None  # FU-2: capture escalation comparison

        if tier1_word_count < 200 and not ocr_pages:
            log(f"\n-- STEP 1d: Zero-text OCR escalation -------------------")
            log(f"  Trigger: {file_size_mb:.1f}MB PDF produced only {tier1_word_count} words")
            log(f"  Attempting Tesseract OCR on page images...")

            try:
                ocr_text = extract_text_ocr(
                    pdf_path, log,
                    tesseract_path=tesseract_path,
                    poppler_path=poppler_path,
                    dpi=ocr_dpi
                )

                if ocr_text and len(ocr_text.strip()) > len(tier1_text.strip()):
                    ocr_word_count = len(ocr_text.split())
                    log(f"  OCR produced {ocr_word_count} words (was {tier1_word_count})")

                    if ocr_word_count > tier1_word_count * 2 or (tier1_word_count < 50 and ocr_word_count > 100):
                        log(f"  OCR wins — switching to Tier 2 output")
                        ocr_text, _ = normalize_encoding(ocr_text, log=log)
                        para_dicts, body_size = ocr_text_to_para_dicts(ocr_text, log)
                        tier_used = 2
                        extraction_method = 'tesseract5'
                        # Re-score with OCR text
                        quality = score_text_layer_quality(ocr_text, log=log)
                        ocr_score = quality.get('score', 0) if quality else 0
                        _escalation_info = json.dumps({
                            'trigger': 'zero_text',
                            'tier1_score': 0,
                            'tier2_score': ocr_score,
                            'tier1_words': tier1_word_count,
                            'tier2_words': ocr_word_count,
                            'improvement_pct': 100,
                        })
                    else:
                        log(f"  OCR didn't produce enough improvement — keeping Tier 1")
                else:
                    log(f"  OCR produced no usable text — this PDF likely needs Vision (Tier 3)")

            except RuntimeError as e:
                log(f"  OCR escalation failed: {e}")
                log(f"  Continuing with Tier 1 output (may be empty)")
            except Exception as e:
                log(f"  OCR escalation error (non-blocking): {e}")

        # ── STEP 1d2: Multi-extractor comparison for borderline quality ──
        _extractor_comparison = None
        if (tier_used == 1 and compare_extractors_enabled and not ocr_pages
                and quality and 60 <= quality.get('score', 0) <= 80):
            _tier1_pre = quality.get('score', 0)
            log(f"\n-- STEP 1d2: Multi-extractor comparison ----------------")
            log(f"  Borderline score ({_tier1_pre}/100) — comparing extractors")

            current_plain = '\n'.join(d.get('text', '') for d in para_dicts)

            _cmp = compare_extractors(
                pdf_path, log,
                current_text=current_plain,
                current_score=_tier1_pre,
                current_extractor='pdfminer',
            )
            _extractor_comparison = _cmp.get('comparison')

            if _cmp['improved'] and _cmp['score'] > _tier1_pre:
                _winner = _cmp['winner']
                log(f"  Switching to {_winner} (score: {_tier1_pre} -> {_cmp['score']})")

                if _winner in ('pypdf', 'pymupdf'):
                    plain_text = _cmp['text']
                    plain_text, _ = normalize_encoding(plain_text, log=log)
                    para_dicts, body_size = _plain_text_to_para_dicts(plain_text, log)
                    extraction_method = f'{_winner}_comparison_winner'

                quality = score_text_layer_quality(_cmp['text'], log=log)
            else:
                log(f"  Original pdfminer extraction wins — no change")

        # ── STEP 1e: Auto-escalation to Tier 2 (Re-OCR) if quality is poor ──
        tier1_score = quality.get('score', 0) if quality else 0
        tier_suggestion = quality.get('tier_suggestion', 1) if quality else 1

        if tier_used == 1 and tier1_score <= 70 and tier_suggestion >= 2 and not ocr_pages:
            log(f"\n-- STEP 1e: Auto-escalating to Tier 2 (Re-OCR) --------")
            log(f"  Reason: Tier 1 quality score {tier1_score} <= 70")

            try:
                ocr_text = extract_text_ocr(
                    pdf_path, log,
                    tesseract_path=tesseract_path,
                    poppler_path=poppler_path,
                    dpi=ocr_dpi
                )

                if ocr_text and len(ocr_text.strip()) >= 100:
                    ocr_quality = score_text_layer_quality(ocr_text, log=log)
                    ocr_score = ocr_quality.get('score', 0)
                    log(f"  OCR quality score: {ocr_score}/100 "
                        f"(Tier 1 was: {tier1_score}/100)")

                    if ocr_score > tier1_score:
                        log(f"  OCR wins: {ocr_score} > {tier1_score} — "
                            f"switching to Tier 2 output")
                        ocr_text, _ = normalize_encoding(ocr_text, log=log)
                        ocr_word_count = len(ocr_text.split())
                        _escalation_info = json.dumps({
                            'trigger': 'quality_score',
                            'tier1_score': tier1_score,
                            'tier2_score': ocr_score,
                            'tier1_words': tier1_word_count,
                            'tier2_words': ocr_word_count,
                            'improvement_pct': round(
                                (ocr_score - tier1_score) / max(tier1_score, 1) * 100, 1),
                        })
                        para_dicts, body_size = ocr_text_to_para_dicts(ocr_text, log)
                        tier_used = 2
                        extraction_method = 'tesseract5'
                        tier1_score = ocr_score
                        quality = ocr_quality
                    else:
                        log(f"  Tier 1 wins: {tier1_score} >= {ocr_score} — "
                            f"keeping pdfminer output")
                else:
                    log(f"  OCR produced insufficient text — keeping Tier 1")

            except RuntimeError as e:
                log(f"  OCR escalation failed (non-blocking): {e}")
                log(f"  Continuing with Tier 1 output")
            except Exception as e:
                log(f"  OCR escalation error (non-blocking): {e}")
                log(f"  Continuing with Tier 1 output")

        # ── Garbled text bail-out (EB-86) ──────────────────────────────
        # If extraction quality is very poor (garbled encoding) and OCR
        # escalation failed or wasn't available, bail out early instead of
        # processing garbled text through heading classification etc.
        _cwr = (quality.get('details', {}).get('common_word_rate', {})
                .get('hit_rate', 1.0) if quality else 1.0)
        if (tier_used == 1 and not ocr_pages
                and quality and quality.get('score', 100) < 60
                and _cwr < 0.05):
            log(f"\n[FATAL] Text extraction produced garbled output "
                f"(common word rate: {_cwr:.0%}, quality: "
                f"{quality['score']}/100).")
            log(f"  This PDF likely has custom font encoding that "
                f"prevents text extraction.")
            log(f"  Resolution: install Tesseract OCR, or re-run "
                f"with --use-local-ocr for local vision OCR.")
            sys.exit(78)  # EX_CONFIG — system not configured for this input

    _timing['extraction_s'] = round(_time_mod.time() - _t_extract, 1) if '_t_extract' in dir() else 0
    _t_format = _time_mod.time()
    log("\n-- STEP 2: Formatting as semantic HTML ----------------")
    # Extract title from bookmarks or filename
    title = 'Untitled'
    stem = os.path.splitext(os.path.basename(pdf_path))[0]
    if bookmarks:
        # Use first non-front-matter bookmark as title hint
        for bm in bookmarks:
            if not bm.get('front_matter'):
                title = stem[:80]
                break
    else:
        title = stem[:80]

    # ── Image extraction ──────────────────────────────────────────
    page_images = {}
    if extract_images:
        try:
            html_dir = os.path.dirname(output_path) or '.'
            page_images = extract_pdf_images(pdf_path, html_dir, log,
                                             max_page_share=0.6 if _ocr_layout else None,
                                             skip_page_text=not _ocr_layout)
        except Exception as e:
            log(f"  Image extraction failed (non-blocking): {e}")
            page_images = {}
        if _ocr_layout is not None:
            # A scanned book's pictures are inside its page scans: cut them out (EB-414).
            try:
                from ocr_page_layout import first_text_page
                from scan_pictures import cut_scan_pictures, whole_page_pictures
                _cut = cut_scan_pictures(pdf_path, os.path.dirname(output_path) or '.', log,
                                         first_text_page=first_text_page(_ocr_layout),
                                         skip_pages=set(page_images))
                page_images.update(_cut)
                _ocr_layout.report['pictures_cut'] = sum(map(len, _cut.values()))
                _ocr_layout.report['whole_page_pictures'] = whole_page_pictures(_cut, _ocr_layout.report.get('pages', 0))
            except Exception as e:
                log(f"  Cutting pictures from the page scans failed (non-blocking): {e}")

    if _ocr_layout is not None:
        # Decided page by page for the whole book; none of the guesses below apply to it (EB-412).
        from ocr_page_layout import BOOK_CSS, render_book_body
        html = (_kindle_html_head(title).replace('</style>', f'{BOOK_CSS}</style>', 1)
                + render_book_body(_ocr_layout, page_images, with_notes=not skip_footnotes)
                + '</body></html>\n')
    else:
        html, _ = format_paragraphs_as_html(para_dicts, body_size, bookmarks, log, title=title,
                                            skip_footnotes=skip_footnotes, page_images=page_images)

    # ── Fix double spaces from inline tag boundaries ──────────────
    # pdfminer wraps individual italic/bold words in separate <em>/<strong>
    # tags: <em>The </em> <em>New </em> <em>York</em>.  When tags are stripped,
    # trailing space + inter-tag space = double space.  Merge consecutive
    # same-type tags and collapse any remaining text-content double spaces.
    # EB-386: an italic word split at a ligature across two runs is closed up here.
    html = _merge_italic_runs(html)
    html = re.sub(r'\s*</strong>\s*<strong>\s*', ' ', html)
    # Normalize trailing whitespace inside closing inline tags to prevent
    # double spaces at tag boundaries: "word </em> next" → "word</em> next"
    html = re.sub(r'\s+(</em>)\s*', r'\1 ', html)
    html = re.sub(r'\s+(</strong>)\s*', r'\1 ', html)
    # Belt-and-suspenders: collapse double spaces in text content between tags
    html = _collapse_double_spaces_outside_code(html)
    web_links = []
    html = _take_out_escaped_links(html, log, web_links)    # before the notes are linked (EB-497)

    if _ocr_layout is not None:     # also with no note linked (EB-468): the linker below would only guess
        log("\n-- STEP 2b: Notes are linked by the OCR page layout -")
    elif not skip_footnotes:
        log("\n-- STEP 2b: Linking footnote references to endnotes ---")
        html = _link_endnotes(html, log, _read_note_marks(pdf_path, log))
    else:
        log("\n-- STEP 2b: Skipping endnote linking (--skip-footnotes) ---")
    html = _SIGNS_FOR_THE_LINKER.sub('', html)

    html = _put_in_web_links(html, web_links, log)          # EB-498

    # Detect scripts for routing intelligence
    _detected_scripts = {}
    try:
        _plain = re.sub(r'<[^>]+>', '', html)
        _detected_scripts = detect_scripts(_plain)
        _non_latin = {k: v for k, v in _detected_scripts.items()
                      if k not in ('latin', 'other')}
        if _non_latin:
            log(f"  Scripts detected: {_detected_scripts}")
            log(f"  Non-Latin content: {_non_latin} — consider -UseVision for best results")
        else:
            log(f"  Scripts: Latin only")
    except Exception:
        pass

    _timing['formatting_s'] = round(_time_mod.time() - _t_format, 1) if '_t_format' in dir() else 0
    if _timing.get('extraction_s') or _timing.get('formatting_s'):
        log(f"  Timing: extraction={_timing.get('extraction_s', 0)}s, "
            f"formatting={_timing.get('formatting_s', 0)}s")

    # ── Apply per-book corrections (opt-in only) — EB-73 ───────
    if _pending_corrections:
        log(f"\n-- CORRECTIONS: Applying {len(_pending_corrections)} rules --------")
        html = apply_corrections(html, _pending_corrections, log)

    # Write HTML output
    html_path = re.sub(r'\.(txt|html?)$', '.html', output_path)
    if not html_path.endswith('.html'):
        html_path = output_path + '.html'

    with open(html_path, 'w', encoding='utf-8') as f:
        f.write(html)

    word_count = len(re.sub(r'<[^>]+>', '', html).split())
    log(f"\nDone! Saved to: {html_path}")
    log(f"  Words: {word_count:,}")
    log(f"  HTML size: {len(html):,} chars")

    # ── Export corrections sidecar if requested — EB-73 ──────
    if export_corrections:
        try:
            _script_dir = Path(__file__).resolve().parent
            if str(_script_dir) not in sys.path:
                sys.path.insert(0, str(_script_dir))
            from pattern_db import get_book_override as _get_bo
            _filename = Path(pdf_path).name
            _override = _get_bo(filename=_filename)
            if _override and _override.get("corrections"):
                _sidecar = Path(pdf_path).with_suffix('.corrections.json')
                with open(_sidecar, 'w', encoding='utf-8') as f:
                    json.dump(_override["corrections"], f, indent=2, ensure_ascii=False)
                log(f"  Exported corrections to: {_sidecar}")
            else:
                _sidecar = Path(pdf_path).with_suffix('.corrections.json')
                _template = [
                    {
                        "action": "strip_heading",
                        "pattern": "EXAMPLE: Replace this with the heading text to remove",
                        "match": "exact",
                        "note": "Remove running headers that appear as headings"
                    }
                ]
                with open(_sidecar, 'w', encoding='utf-8') as f:
                    json.dump(_template, f, indent=2, ensure_ascii=False)
                log(f"  Exported correction template to: {_sidecar}")
                log(f"  Edit the file, then re-run with --apply-corrections")
        except ImportError:
            log("  [WARN] pattern_db not available — cannot export corrections")

    # ── OCR page remediation (Mode B) — post-extraction ──────────
    if gemini_remediate and not ocr_pages and not use_gemini and not use_vision:
        log("\n-- STEP 3: OCR page remediation -----------------------")

        pages_to_fix = list(ocr_pages or [])

        # Check multi-sample quality variance for problem regions
        if quality and not ocr_pages:
            try:
                _plain_for_var = re.sub(r'<[^>]+>', '', html)
                _var_result = score_text_layer_quality(
                    _plain_for_var, log=log, multi_sample=True)
                _multi = _var_result.get('details', {}).get('multi_sample', {})
                _problems = _multi.get('problem_regions', [])

                if _problems:
                    _total_pg = 0
                    try:
                        from pypdf import PdfReader as _RemPdfReader
                        _total_pg = len(_RemPdfReader(pdf_path).pages)
                    except Exception:
                        pass
                    if _total_pg > 0:
                        for region in _problems:
                            pos = region.get('position', 0.5)
                            page_est = max(1, int(pos * _total_pg))
                            for p in range(max(1, page_est - 1),
                                           min(_total_pg + 1, page_est + 2)):
                                if p not in pages_to_fix:
                                    pages_to_fix.append(p)
                        log(f"  Quality variance identified {len(pages_to_fix)} "
                            f"candidate pages: {pages_to_fix}")
            except Exception:
                pass

        if pages_to_fix:
            _ocr_remediation = {
                'requested_pages': pages_to_fix, 'applied_pages': [],
                'failed_pages': list(pages_to_fix), 'cost_usd': 0,
            }
            try:
                from local_vlm_ocr import remediate_pages_ocr

                _rem_result = remediate_pages_ocr(
                    pdf_path, pages_to_fix, log,
                    poppler_path=poppler_path,
                    dpi=200,
                    model=gemini_model,
                )

                if _rem_result and _rem_result.get('pages'):
                    _applied_pages = _replace_ocr_pages(
                        para_dicts, _rem_result['pages'], body_size, log)
                    _rem_count = len(_applied_pages)
                    _ocr_remediation = {
                        'provider': _rem_result.get('provider'),
                        'provider_resolved': _rem_result.get('provider_resolved'),
                        'requested_pages': pages_to_fix,
                        'applied_pages': _applied_pages,
                        'failed_pages': sorted(set(pages_to_fix) - set(_applied_pages)),
                        'cost_usd': _rem_result.get('cost_usd', 0),
                    }

                    if _rem_count > 0:
                        _rem_cost = _rem_result.get('cost_usd', 0)
                        gemini_cost += _rem_cost
                        _ocr_label = 'Gemini' if _rem_result.get('provider') == 'gemini' else 'Local OCR'
                        log(f"  {_ocr_label} remediated {_rem_count} pages, "
                            f"cost: ${_rem_cost:.4f}")

                        # Re-format HTML with remediated content
                        html, _ = format_paragraphs_as_html(
                            para_dicts, body_size, bookmarks, log, title=title,
                            skip_footnotes=skip_footnotes, page_images=page_images)
                        html = _merge_italic_runs(html)  # EB-386, as in STEP 2
                        html = re.sub(r'\s*</strong>\s*<strong>\s*', ' ', html)
                        html = re.sub(r'\s+(</em>)\s*', r'\1 ', html)
                        html = re.sub(r'\s+(</strong>)\s*', r'\1 ', html)
                        html = _collapse_double_spaces_outside_code(html)
                        web_links = []
                        html = _take_out_escaped_links(html, log, web_links)    # EB-497, as in STEP 2
                        if not skip_footnotes:
                            html = _link_endnotes(html, log, _read_note_marks(pdf_path, log))
                        html = _SIGNS_FOR_THE_LINKER.sub('', html)
                        html = _put_in_web_links(html, web_links, log)

                        # Apply per-book corrections to remediated HTML (EB-73)
                        if _pending_corrections:
                            html = apply_corrections(html, _pending_corrections, log)

                        with open(html_path, 'w', encoding='utf-8') as f:
                            f.write(html)
                        word_count = len(re.sub(r'<[^>]+>', '', html).split())
                        log(f"  Remediated HTML written: {word_count:,} words")

            except RuntimeError as e:
                _stop_if_directed(e)
                log(f"  OCR remediation not available: {e}")
            except Exception as e:
                _stop_if_directed(e)
                log(f"  OCR remediation error (non-blocking): {e}")
        else:
            log("  No pages identified for remediation — quality is uniform")

    # --- Store extraction in cache ---
    if not no_cache:
        try:
            _tools_dir = os.path.dirname(os.path.abspath(__file__))
            if _tools_dir not in sys.path:
                sys.path.insert(0, _tools_dir)
            from pattern_db import (store_extraction, compute_file_hash,
                                    get_or_create_book)

            _src_hash = compute_file_hash(pdf_path)
            _extraction_duration = _time_mod.time() - _extraction_start
            _chapter_count = len(re.findall(r'<h[12]>', html))

            _book_id = get_or_create_book(
                filename=os.path.basename(pdf_path),
                format=os.path.splitext(pdf_path)[1].lstrip('.'),
                source_file_path=pdf_path,
                source_file_hash=_src_hash,
                pdf_producer=_pdf_producer,
                pdf_creator=_pdf_creator,
                detected_scripts=_detected_scripts if _detected_scripts else None,
            )

            _quality_score = quality.get('score') if quality else None

            _image_count = len(re.findall(r'<figure>', html))
            store_extraction(
                book_id=_book_id,
                source_file_hash=_src_hash,
                tier=tier_used,
                method=extraction_method,
                extracted_html=html,
                quality_score=_quality_score,
                word_count=word_count,
                chapter_count=_chapter_count,
                cost_usd=vision_cost + gemini_cost,
                duration_seconds=round(_extraction_duration, 1),
                escalation_details=_escalation_info if '_escalation_info' in dir() else None,
                pipeline_version=_PIPELINE_HASH,
                image_count=_image_count,
            )
            log(f"Extraction cached: hash={_src_hash[:12]}..., tier={tier_used}, "
                f"method={extraction_method}, score={_quality_score}")
        except Exception as _ce:
            log(f"Extraction cache write failed (non-blocking): {_ce}")

    # Build result dict with extraction metadata for CLI JSON output
    _result = {"html_path": html_path}
    if _ocr_book is not None:
        _result['ocr_book'] = _ocr_book
    if _ocr_layout is not None:
        _result['ocr_layout'] = {key: value for key, value in _ocr_layout.report.items() if isinstance(value, int)}
        _result['ocr_layout']['unaccounted_pages'] = _unaccounted_pages(_ocr_layout)
        _result['ocr_layout']['broken_off_pages'] = _ocr_layout.report['broken_off_pages']
        _result['ocr_layout']['picture_pages'] = [n for n in _ocr_layout.report['picture_pages'] if n not in page_images]
        _result['ocr_layout']['whole_page_pictures'] = _ocr_layout.report.get('whole_page_pictures', [])  # EB-424
        _result['ocr_layout']['blank_pages'] = _ocr_layout.report['blank_pages']  # EB-465
    if _ocr_remediation is not None:
        _result['ocr_remediation'] = _ocr_remediation
    if '_escalation_info' in dir() and _escalation_info:
        try:
            _result["escalation_details"] = json.loads(_escalation_info)
        except (json.JSONDecodeError, TypeError):
            _result["escalation_details"] = _escalation_info
    if '_extractor_comparison' in dir() and _extractor_comparison:
        _result["extractor_comparison"] = _extractor_comparison
    return _result


def process_kindle(input_path, output_path, log, chapter_hints_path=None, api_key=None,
                   calibre_path=None, force_columns=False, apply_ai_fixes=False):
    """
    Kindle-optimised extraction: ebook -> clean text with FULL content preserved.

    Unlike process_pdf() (Balabolka mode), this keeps:
      - Front matter (title page, TOC, copyright)
      - Back matter (notes, bibliography, index)
      - Chapter headings in original case (not ALL CAPS)

    The text is still cleaned (hyphen fixes, paragraph joining, page number
    removal) so Calibre can produce a readable KFX/AZW3 from it.
    """
    ext_upper = Path(input_path).suffix.lstrip('.').upper()
    is_pdf = ext_upper == 'PDF'

    bookmarks = []
    epub_headings = []
    if is_pdf:
        log("\n-- STEP 0: Checking for PDF bookmarks -----------------")
        bookmarks = extract_bookmarks(input_path, log)
        resolve_bookmarks_by_coordinates(input_path, bookmarks, log)
    elif ext_upper == 'EPUB':
        log("\n-- STEP 0: Extracting EPUB chapter headings -----------")
        epub_headings = extract_epub_headings(input_path, log)

    log(f"\n-- STEP 1: Extracting text from {ext_upper} --")
    raw = extract_text_auto(input_path, log, calibre_path=calibre_path,
                            force_columns=force_columns)

    # Encoding normalization
    log("  Encoding normalization...")
    raw, enc_stats = normalize_encoding(raw, log=log)

    log("\n-- STEP 2: Cleaning and joining paragraphs --")
    paragraphs = clean_and_join(raw, log)
    log(f"  Keeping ALL {len(paragraphs):,} paragraphs (Kindle mode -- no stripping)")

    if bookmarks:
        # NEW PIPELINE ORDER: cleanup and rejoin BEFORE bookmark mapping,
        # so heading indices are calculated on the final paragraph state.

        log("\n-- STEP 2b: Fixing OCR artifacts ---------------------")
        bm_titles = [bm['title'] for bm in bookmarks]
        # No heading_indices yet — bookmarks haven't been placed
        paragraphs, _fix_stats = fix_ocr_artifacts(paragraphs, log, bookmark_titles=bm_titles)

        log("\n-- STEP 2b2: Stripping trailing footnotes ------------")
        paragraphs = strip_footnotes_from_paragraphs(paragraphs, log)

        # AI Paragraph Rejoin (page-boundary fragment repair)
        # Runs BEFORE bookmark mapping — no heading_indices needed,
        # uses startswith('#') guard for any pre-existing markdown headings.
        _rejoin_stats = {}
        _subheading_stats = {}
        if text_llm_enabled():
            log("\n-- STEP 2c: AI Paragraph Rejoin ----------------------")
            paragraphs, _rejoin_stats = ai_rejoin_fragments(paragraphs, log, api_key=api_key)

            log("\n-- STEP 2c2: AI Sub-heading Detection ----------------")
            paragraphs, _subheading_stats = ai_detect_subheadings(
                paragraphs, log, api_key=api_key,
                bookmark_titles=bm_titles,
                has_bookmarks=bool(bookmarks))

        log("\n-- STEP 2d: Mapping bookmarks to paragraphs ----------")
        paragraphs, heading_dict = map_bookmarks_to_paragraphs(paragraphs, bookmarks, log)

        # Check if bookmarks include any Part-level headings
        has_parts = len(heading_dict['parts']) > 0
        if not has_parts and len(heading_dict['chapters']) >= 4:
            log("  No Part-level bookmarks found — checking if chapter titles suggest Parts...")
            for bm in bookmarks:
                title = bm.get('title', '')
                if re.match(r'^(?:Part|PART)\s+[IVXLC\d]+', title, re.IGNORECASE):
                    for ch_idx in list(heading_dict['chapters']):
                        if ch_idx < len(paragraphs) and paragraphs[ch_idx].strip() == title:
                            heading_dict['chapters'].remove(ch_idx)
                            heading_dict['parts'].append(ch_idx)
                            log(f"  Promoted to Part: {title[:60]}")
                            break
            heading_dict['parts'] = sorted(heading_dict['parts'])

        # Synthetic Front Matter — only for books with sparse bookmarks (<5)
        has_front_matter = any(bm.get('front_matter', False) for bm in bookmarks)
        if has_front_matter and len(bookmarks) < 5:
            first_fm_idx = None
            for bm in bookmarks:
                if bm.get('front_matter', False):
                    for idx in sorted(heading_dict['parts'] + heading_dict['chapters']):
                        if idx < len(paragraphs) and paragraphs[idx].strip() == bm['title'].strip():
                            first_fm_idx = idx
                            break
                    if first_fm_idx is not None:
                        break
            if first_fm_idx is not None:
                paragraphs.insert(first_fm_idx, "Front Matter")
                heading_dict['parts'] = [x + 1 if x >= first_fm_idx else x for x in heading_dict['parts']]
                heading_dict['chapters'] = [x + 1 if x >= first_fm_idx else x for x in heading_dict['chapters']]
                heading_dict['parts'].append(first_fm_idx)
                heading_dict['parts'] = sorted(heading_dict['parts'])
                log(f"  Inserted 'Front Matter' heading at paragraph {first_fm_idx}")

        # AI Quality Pass (detection only by default; fixes require apply_ai_fixes=True)
        if text_llm_enabled():
            log("\n-- STEP 2e: AI Quality Pass --------------------------")
            h_indices = set(heading_dict.get('parts', []) + heading_dict.get('chapters', []))
            paragraphs, _quality_report = ai_quality_pass(paragraphs, log, api_key=api_key, apply_fixes=apply_ai_fixes)
            _quality_report.update(_rejoin_stats)
            _quality_report.update(_subheading_stats)
        else:
            _quality_report = {}
            _quality_report.update(_rejoin_stats)
            _quality_report.update(_subheading_stats)

        # Strip printed TOC content: dot-leader paragraphs with page numbers
        # that duplicate the sidebar TOC and clutter the body text.
        # Scan the first 15% of the document (TOC is always near the start).
        # Only strip non-heading paragraphs that match dot-leader / page-number patterns.
        toc_dot_pattern = re.compile(r'\.\s*\.\s*\.\s*\.|p\.\s*\d+|\.{4,}')
        # Also match numbered TOC entries: "1. Oh, No! 3" or "12. James the Legend 177"
        # Pattern: starts with digit(s)+period, has title text, ends with digit(s) (page number)
        toc_numbered_pattern = re.compile(r'^\d{1,3}[\.\)]\s+.+\s+\d{1,4}\s*$')
        all_headings = set(heading_dict['parts'] + heading_dict['chapters'])
        toc_strip_count = 0

        # Find TOC region: between a "Contents" heading and the first content chapter
        toc_region_start = 0
        toc_region_end = 0
        for k in sorted(all_headings):
            if k < len(paragraphs):
                title = paragraphs[k].strip().lstrip('#').strip()
                if re.match(r'^(Contents|Table of Contents)$', title, re.IGNORECASE):
                    toc_region_start = k + 1
                elif toc_region_start > 0 and toc_region_end == 0:
                    toc_region_end = k  # first heading after Contents
                    break
        if toc_region_start and not toc_region_end:
            toc_region_end = min(toc_region_start + 80, len(paragraphs))

        toc_scan_limit = max(80, len(paragraphs) // 7)  # ~15% of doc
        for k in range(min(toc_scan_limit, len(paragraphs))):
            if k in all_headings:
                continue  # don't strip heading paragraphs
            para = paragraphs[k].strip()
            if not para:
                continue
            if toc_dot_pattern.search(para):
                paragraphs[k] = ''
                toc_strip_count += 1
            # Strip numbered TOC entries only within the detected TOC region
            elif (toc_region_start and toc_region_start <= k < toc_region_end
                  and toc_numbered_pattern.match(para)):
                paragraphs[k] = ''
                toc_strip_count += 1
        if toc_strip_count:
            log(f"  Stripped {toc_strip_count} printed TOC paragraphs (dot leaders/numbered entries)")

        # If book has front matter but no Part bookmarks, promote content chapters
        # to h1 so they sit alongside Front Matter, not nested under it.
        # Build exclusion set from actual paragraph text at heading positions
        # (not bookmark titles, which may differ after OCR correction)
        fm_bm_indices = set()
        for j, bm in enumerate(bookmarks):
            if bm.get('front_matter', False) or bm.get('back_matter', False):
                fm_bm_indices.add(j)

        fm_bm_titles = {'Front Matter'}  # synthetic heading
        all_heading_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])
        for j, idx in enumerate(all_heading_indices):
            if idx < len(paragraphs):
                # Check if this heading corresponds to a front/back matter bookmark
                title = paragraphs[idx].strip()
                for bm in bookmarks:
                    if bm.get('front_matter', False) or bm.get('back_matter', False):
                        # Match by position: bookmark titles may have been OCR-corrected
                        if title.lower().startswith(bm['title'][:10].lower()) or bm['title'].lower().startswith(title[:10].lower()):
                            fm_bm_titles.add(title)
                            break

        content_parts = [idx for idx in heading_dict['parts']
                         if idx < len(paragraphs) and paragraphs[idx].strip() not in fm_bm_titles]
        has_real_parts = len(content_parts) > 0

        if not has_real_parts and has_front_matter:
            # Promote all content chapters (not front matter, not back matter) to h1
            front_matter_titles = set()
            back_matter_titles = set()
            for bm in bookmarks:
                if bm.get('front_matter', False):
                    front_matter_titles.add(bm['title'].strip())
                if bm.get('back_matter', False):
                    back_matter_titles.add(bm['title'].strip())

            promote_indices = []
            for idx in heading_dict['chapters'][:]:
                if idx < len(paragraphs):
                    title = paragraphs[idx].strip()
                    if title not in front_matter_titles and title not in back_matter_titles:
                        promote_indices.append(idx)

            for idx in promote_indices:
                heading_dict['chapters'].remove(idx)
                heading_dict['parts'].append(idx)

            heading_dict['parts'] = sorted(heading_dict['parts'])
            if promote_indices:
                log(f"  Promoted {len(promote_indices)} content chapters to h1 (no Parts in book)")

        log("\n-- STEP 2f: Validating heading indices ----------------")
        bm_idx_set = set(heading_dict['parts'] + heading_dict['chapters'])
        heading_dict = validate_heading_dict(paragraphs, heading_dict, log,
                                             bookmark_indices=bm_idx_set)

        part_set = set(heading_dict['parts'])
        chapter_set = set(heading_dict['chapters'])

        log("\n-- STEP 3: Formatting with Markdown headings ---------")
        # Detect ALL CAPS section breaks: short, ALL CAPS paragraphs between
        # chapter headings. Add blank line before them for visual separation
        # without adding them to the Kindle TOC.
        all_heading_set = part_set | chapter_set
        caps_breaks = 0
        for i, p in enumerate(paragraphs):
            s = p.strip()
            if (s and 10 < len(s) < 60
                    and s == s.upper()
                    and any(c.isalpha() for c in s)
                    and i not in all_heading_set
                    and not s.startswith('#')
                    and not s.endswith('.')
                    and not re.match(r'^\d', s)):
                # Verify followed by body text (not another heading or short line)
                if i + 1 < len(paragraphs):
                    nxt = paragraphs[i + 1].strip()
                    if nxt and len(nxt) > 80 and not nxt.startswith('#'):
                        paragraphs[i] = f"\n{s}"  # extra blank line before
                        caps_breaks += 1
        if caps_breaks:
            log(f"  Visual separation added for {caps_breaks} ALL-CAPS section breaks")

        # Detect epigraph attributions near chapter headings and add visual separation.
        # Pattern: short paragraph starting with em-dash/dash within 10 paragraphs of
        # a heading, or a short paragraph containing "—Author" attribution pattern.
        epigraph_seps = 0
        _attrib_re = re.compile(
            r'^[\u2014\u2013\-\u2015]\s*[A-Z]'  # starts with dash + capital letter
            r'|^[A-Z][a-z]+\s+[A-Z][a-z]+'       # "FirstName LastName" pattern
        )
        for i, p in enumerate(paragraphs):
            s = p.strip()
            if not s or len(s) > 80 or i in all_heading_set or s.startswith('#'):
                continue
            # Check if this is an attribution line near a heading
            is_attrib = bool(_attrib_re.match(s))
            if not is_attrib:
                continue
            # Must be within 10 paragraphs of a heading
            near_heading = any(
                j in all_heading_set
                for j in range(max(0, i - 10), i)
            )
            if not near_heading:
                continue
            # Must be followed by a longer body paragraph
            if i + 1 < len(paragraphs):
                nxt = paragraphs[i + 1].strip()
                if nxt and len(nxt) > 100 and not nxt.startswith('#'):
                    paragraphs[i] = f"{s}\n"  # extra blank line after
                    epigraph_seps += 1
        if epigraph_seps:
            log(f"  Visual separation added after {epigraph_seps} epigraph attributions")

        parts = []
        for i, p in enumerate(paragraphs):
            if i in part_set:
                parts.append(f"# {p}")
            elif i in chapter_set:
                parts.append(f"## {p}")
            else:
                parts.append(p)

        final_text = "\n\n".join(parts)

        with open(output_path, "w", encoding="utf-8") as f:
            f.write(final_text)

        total_headings = len(heading_dict['parts']) + len(heading_dict['chapters'])
        word_count = len(final_text.split())
        log(f"\nDone! Saved to: {output_path}")
        log(f"  Words: {word_count:,}")
        log(f"  Parts: {len(heading_dict['parts'])}  |  Chapters: {len(heading_dict['chapters'])}")
        if heading_dict['parts']:
            log("\n  Part headings:")
            for idx in heading_dict['parts']:
                log(f"    -> {paragraphs[idx][:70]}")
        if heading_dict['chapters']:
            log("\n  Chapter headings:")
            for idx in heading_dict['chapters']:
                log(f"    - {paragraphs[idx][:70]}")

        # Save quality report alongside output
        if _quality_report:
            _report_dir = os.path.dirname(output_path)
            _report_stem = os.path.basename(output_path).replace('.txt', '')[:80]
            report_path = os.path.join(_report_dir, _report_stem + '_quality_report.json')
            try:
                with open(report_path, 'w', encoding='utf-8') as rf:
                    json.dump(_quality_report, rf, indent=2, ensure_ascii=False)
                log(f"  Quality report saved to: {report_path}")
            except Exception as e:
                log(f"  [warn] Failed to save quality report: {e}")

        return  # Skip regex/hints path

    log("\n-- STEP 2c: Fixing OCR artifacts ---------------------")
    paragraphs, _fix_stats = fix_ocr_artifacts(paragraphs, log)

    log("\n-- STEP 2c2: Stripping trailing footnotes ------------")
    paragraphs = strip_footnotes_from_paragraphs(paragraphs, log)

    # AI Paragraph Rejoin (page-boundary fragment repair)
    _rejoin_stats = {}
    _subheading_stats = {}
    if text_llm_enabled():
        log("\n-- STEP 2d: AI Paragraph Rejoin ----------------------")
        paragraphs, _rejoin_stats = ai_rejoin_fragments(paragraphs, log, api_key=api_key)

        log("\n-- STEP 2d2: AI Sub-heading Detection ----------------")
        paragraphs, _subheading_stats = ai_detect_subheadings(
            paragraphs, log, api_key=api_key, has_bookmarks=False)

    # AI Quality Pass (detection only by default; fixes require apply_ai_fixes=True)
    _quality_report = {}
    if text_llm_enabled():
        log("\n-- STEP 2e: AI Quality Pass --------------------------")
        paragraphs, _quality_report = ai_quality_pass(paragraphs, log, api_key=api_key, apply_fixes=apply_ai_fixes)
        _quality_report.update(_rejoin_stats)
        _quality_report.update(_subheading_stats)
    else:
        _quality_report.update(_rejoin_stats)
        _quality_report.update(_subheading_stats)

    # Strip page markers — bookmark path uses them in map_bookmarks_to_paragraphs,
    # but the non-bookmark path (hints or heuristic) doesn't need them.
    marker_count = 0
    for i in range(len(paragraphs)):
        if paragraphs[i].strip().startswith('<<PAGE:'):
            # Standalone marker — replace with empty string (will be filtered)
            if re.match(r'^<<PAGE:\d+>>$', paragraphs[i].strip()):
                paragraphs[i] = ''
                marker_count += 1
            else:
                # Marker embedded in text — strip it
                paragraphs[i] = re.sub(r'<<PAGE:\d+>>\s*', '', paragraphs[i]).strip()
                marker_count += 1
        elif '<<PAGE:' in paragraphs[i]:
            paragraphs[i] = re.sub(r'\s*<<PAGE:\d+>>\s*', ' ', paragraphs[i]).strip()
            marker_count += 1
    # Remove empty paragraphs left by marker removal
    paragraphs = [p for p in paragraphs if p.strip()]
    if marker_count:
        log(f"  Stripped {marker_count} page markers from text")

    log("\n-- STEP 3: Detecting chapter headings --")
    # Detect printed TOC section so chapter detection skips it
    toc_indices = detect_toc_section(paragraphs, log)
    if chapter_hints_path:
        try:
            with open(chapter_hints_path, 'r', encoding='utf-8') as f:
                hints = json.load(f)
            log(f"  Using {len(hints)} chapter hint(s) from: {chapter_hints_path}")
            paragraphs, heading_dict = apply_chapter_hints(paragraphs, hints, log)
            # Collect hints that weren't found
            matched_titles = set()
            for idx in heading_dict['parts'] + heading_dict['chapters']:
                if idx < len(paragraphs):
                    matched_titles.add(paragraphs[idx].lower().strip())
            missing = [h for h in hints if h.get('title', '').strip().lower() not in matched_titles
                       and h.get('title', '').strip().upper() not in
                           {paragraphs[i].upper().strip() for i in heading_dict['parts'] + heading_dict['chapters'] if i < len(paragraphs)}]
            if missing:
                log(f"  {len(missing)} chapter hints could not be located in cleaned text (skipped)")
                for m in missing:
                    log(f"    - {m.get('title', '')[:70]}")
            headings = heading_dict

            # -- Front matter detection for non-bookmark books --------
            # If there are paragraphs before the first chapter heading,
            # insert a synthetic "Front Matter" h1 and detect sub-sections.
            all_heading_indices = sorted(heading_dict['parts'] + heading_dict['chapters'])
            first_heading = all_heading_indices[0] if all_heading_indices else len(paragraphs)

            if first_heading > 5:
                log(f"  Detecting front matter before first heading (para {first_heading})...")
                fm_sub_headings = []

                # Scan paragraphs before the first chapter heading for front matter sections
                fm_patterns = {
                    'title': re.compile(r'^.{3,80}$'),  # short paragraph near start = likely title
                    'copyright': re.compile(r'copyright|©|all rights reserved|published by|press|isbn', re.IGNORECASE),
                    'dedication': re.compile(r'^(for |to |in memory|dedicated)', re.IGNORECASE),
                    'acknowledgements': re.compile(r'acknowledg|acknowledgment', re.IGNORECASE),
                    'preface': re.compile(r'^preface', re.IGNORECASE),
                    'foreword': re.compile(r'^foreword', re.IGNORECASE),
                }

                # Detect title: first non-empty short paragraph
                title_idx = None
                for fi in range(min(first_heading, 10)):
                    p = paragraphs[fi].strip()
                    if p and 3 < len(p) < 100 and not fm_patterns['copyright'].search(p):
                        title_idx = fi
                        fm_sub_headings.append((fi, 'Title'))
                        break

                # Detect copyright block
                for fi in range(min(first_heading, 30)):
                    p = paragraphs[fi].strip()
                    if fm_patterns['copyright'].search(p):
                        fm_sub_headings.append((fi, 'Copyright'))
                        break

                # Detect dedication, acknowledgements, preface, foreword
                for label, pattern in [('Dedication', fm_patterns['dedication']),
                                       ('Acknowledgements', fm_patterns['acknowledgements']),
                                       ('Preface', fm_patterns['preface']),
                                       ('Foreword', fm_patterns['foreword'])]:
                    for fi in range(min(first_heading, 80)):
                        p = paragraphs[fi].strip()
                        if pattern.search(p):
                            fm_sub_headings.append((fi, label))
                            break

                if fm_sub_headings:
                    # Sort by paragraph index
                    fm_sub_headings.sort(key=lambda x: x[0])

                    # Insert "Front Matter" h1 at the very beginning
                    paragraphs.insert(0, "Front Matter")
                    # Shift everything by 1
                    heading_dict['parts'] = [x + 1 for x in heading_dict['parts']]
                    heading_dict['chapters'] = [x + 1 for x in heading_dict['chapters']]
                    fm_sub_headings = [(idx + 1, label) for idx, label in fm_sub_headings]

                    # Add Front Matter as h1
                    heading_dict['parts'].append(0)

                    # Add sub-sections as h2
                    for idx, label in fm_sub_headings:
                        # Insert label as a heading paragraph before the content
                        paragraphs.insert(idx, label)
                        # Shift indices above this insertion
                        heading_dict['parts'] = [x + 1 if x >= idx else x for x in heading_dict['parts']]
                        heading_dict['chapters'] = [x + 1 if x >= idx else x for x in heading_dict['chapters']]
                        # Shift remaining fm_sub_headings
                        fm_sub_headings = [(i + 1 if i >= idx else i, l) for i, l in fm_sub_headings]
                        heading_dict['chapters'].append(idx)

                    heading_dict['parts'] = sorted(heading_dict['parts'])
                    heading_dict['chapters'] = sorted(heading_dict['chapters'])

                    log(f"  Inserted Front Matter with {len(fm_sub_headings)} sub-sections: {', '.join(l for _, l in fm_sub_headings)}")

                    # Update headings reference
                    headings = heading_dict

        except (json.JSONDecodeError, OSError) as e:
            log(f"  [warn] Failed to load chapter hints: {e} -- falling back to regex")
            headings = detect_chapters(paragraphs, log, toc_indices=toc_indices)
    elif epub_headings:
        log("\n-- STEP 3: Using EPUB heading structure ---------------")
        headings = match_epub_headings_to_paragraphs(paragraphs, epub_headings, log)
        if not headings['parts'] and not headings['chapters']:
            log("  EPUB heading match found nothing — falling back to regex")
            headings = detect_chapters(paragraphs, log, toc_indices=toc_indices)
    else:
        headings = detect_chapters(paragraphs, log, toc_indices=toc_indices)

    log("\n-- STEP 3b: Validating heading indices -----------------")
    headings = validate_heading_dict(paragraphs, headings, log,
                                     bookmark_indices=set())

    part_set    = set(headings['parts'])
    chapter_set = set(headings['chapters'])

    log("\n-- STEP 4: Formatting and saving --")
    # Mark headings with Markdown-style markers so Calibre can build a TOC.
    #   # Part Title      -> level 1 (Calibre h1)
    #   ## Chapter Title  -> level 2 (Calibre h2)
    parts = []
    for i, p in enumerate(paragraphs):
        if i in part_set:
            parts.append(f"# {p}")
        elif i in chapter_set:
            parts.append(f"## {p}")
        else:
            parts.append(p)

    final_text = "\n\n".join(parts)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(final_text)

    word_count = len(final_text.split())
    log(f"\nDone! Saved to: {output_path}")
    log(f"  Words: {word_count:,}")
    log(f"  Parts: {len(headings['parts'])}  |  Chapters: {len(headings['chapters'])}")
    if headings['parts']:
        log("\n  Part headings:")
        for idx in headings['parts']:
            log(f"    -> {paragraphs[idx][:70]}")
    if headings['chapters']:
        log("\n  Chapter headings:")
        for idx in headings['chapters']:
            log(f"    - {paragraphs[idx][:70]}")

    # Save quality report alongside output
    if _quality_report:
        report_path = re.sub(r'\.txt$', '_quality_report.json', output_path)
        try:
            with open(report_path, 'w', encoding='utf-8') as rf:
                json.dump(_quality_report, rf, indent=2, ensure_ascii=False)
            log(f"  Quality report saved to: {report_path}")
        except Exception as e:
            log(f"  [warn] Failed to save quality report: {e}")


# ───────────────────────────────────────────────────────────
#  PER-BOOK CORRECTIONS (EB-73)
# ───────────────────────────────────────────────────────────

def apply_corrections(html, corrections, log):
    """Apply per-book corrections to generated HTML.

    Corrections is a list of correction rule dicts. Each rule has:
    - action: str — one of 'strip_heading', 'strip_text', 'demote_heading',
                    'force_heading', 'replace_text'
    - pattern: str — text or regex pattern to match
    - match: str — 'exact' (default) or 'regex'
    - Plus action-specific fields (see below)

    Returns the corrected HTML string.
    """
    if not corrections:
        return html

    import re as _re

    total_applied = 0

    for rule in corrections:
        action = rule.get("action", "")
        pattern = rule.get("pattern", "")
        match_type = rule.get("match", "exact")
        note = rule.get("note", "")

        if not action or not pattern:
            log(f"  [CORRECTION] Skipping invalid rule: {rule}")
            continue

        if action == "strip_heading":
            # Remove heading tags containing the pattern
            if match_type == "regex":
                pat = _re.compile(
                    r'<(h[1-6])([^>]*)>' + pattern + r'</\1>',
                    _re.IGNORECASE
                )
                html, n = pat.subn('', html)
            else:
                escaped = _re.escape(pattern)
                escaped = _re.sub(r'\\ ', r'\\s+', escaped)
                pat = _re.compile(
                    r'<(h[1-6])([^>]*)>\s*' + escaped + r'\s*</\1>',
                    _re.IGNORECASE
                )
                html, n = pat.subn('', html)
            if n:
                log(f"  [CORRECTION] strip_heading: removed {n} headings matching "
                    f"'{pattern[:50]}'{f' — {note}' if note else ''}")
                total_applied += n

        elif action == "strip_text":
            # Remove <p> tags containing the pattern
            if match_type == "regex":
                pat = _re.compile(
                    r'<p[^>]*>' + pattern + r'</p>',
                    _re.IGNORECASE
                )
                html, n = pat.subn('', html)
            else:
                escaped = _re.escape(pattern)
                escaped = _re.sub(r'\\ ', r'\\s+', escaped)
                pat = _re.compile(
                    r'<p[^>]*>\s*' + escaped + r'\s*</p>',
                    _re.IGNORECASE
                )
                html, n = pat.subn('', html)
            if n:
                log(f"  [CORRECTION] strip_text: removed {n} paragraphs matching "
                    f"'{pattern[:50]}'{f' — {note}' if note else ''}")
                total_applied += n

        elif action == "demote_heading":
            # Change heading level: e.g., h1 -> h3
            target_from = rule.get("from", "h1")
            target_to = rule.get("to", "h3")
            if match_type == "regex":
                pat = _re.compile(
                    r'<' + target_from + r'([^>]*)>(' + pattern + r')</' + target_from + r'>',
                    _re.IGNORECASE
                )
            else:
                escaped = _re.escape(pattern)
                escaped = _re.sub(r'\\ ', r'\\s+', escaped)
                pat = _re.compile(
                    r'<' + target_from + r'([^>]*)>\s*(' + escaped + r')\s*</' + target_from + r'>',
                    _re.IGNORECASE
                )
            def _demote_repl(m):
                return f'<{target_to}{m.group(1)}>{m.group(2)}</{target_to}>'
            html, n = pat.subn(_demote_repl, html)
            if n:
                log(f"  [CORRECTION] demote_heading: changed {n} '{target_from}' -> '{target_to}' "
                    f"for '{pattern[:50]}'{f' — {note}' if note else ''}")
                total_applied += n

        elif action == "force_heading":
            # Promote a <p> to a heading
            text = rule.get("text", pattern)
            level = rule.get("level", "h1")
            escaped = _re.escape(text)
            escaped = _re.sub(r'\\ ', r'\\s+', escaped)
            pat = _re.compile(
                r'<p([^>]*)>\s*(' + escaped + r')\s*</p>',
                _re.IGNORECASE
            )
            def _promote_repl(m):
                return f'<{level}{m.group(1)}>{m.group(2)}</{level}>'
            html, n = pat.subn(_promote_repl, html)
            if n:
                log(f"  [CORRECTION] force_heading: promoted {n} paragraphs to '{level}' "
                    f"for '{text[:50]}'{f' — {note}' if note else ''}")
                total_applied += n

        elif action == "replace_text":
            # Find/replace within text content
            replacement = rule.get("replacement", "")
            if match_type == "regex":
                pat = _re.compile(pattern, _re.IGNORECASE)
                html, n = pat.subn(replacement, html)
            else:
                n = html.count(pattern)
                html = html.replace(pattern, replacement)
            if n:
                log(f"  [CORRECTION] replace_text: {n} replacements "
                    f"'{pattern[:30]}' -> '{replacement[:30]}'{f' — {note}' if note else ''}")
                total_applied += n

        else:
            log(f"  [CORRECTION] Unknown action '{action}' — skipping")

    if total_applied:
        log(f"  [CORRECTION] Total: {total_applied} corrections applied")
    else:
        log(f"  [CORRECTION] {len(corrections)} rules loaded but 0 matched — "
            f"corrections may need updating for this book version")

    return html


def _collect_corrections(args, input_path, log):
    """Collect corrections from CLI flags, sidecar file, and pattern_db.

    Returns (corrections_list, should_save_to_db).
    Only called when --apply-corrections is set (or implied by --strip-heading etc.)
    """
    corrections = []
    should_save = False

    # 1. CLI flags -> correction rules
    for text in (args.strip_heading or []):
        corrections.append({
            "action": "strip_heading",
            "pattern": text,
            "match": "exact",
            "note": "Added via --strip-heading CLI flag"
        })
        should_save = True

    for text in (args.strip_text or []):
        corrections.append({
            "action": "strip_text",
            "pattern": text,
            "match": "exact",
            "note": "Added via --strip-text CLI flag"
        })
        should_save = True

    for spec in (args.force_heading or []):
        # Parse "Chapter One:h1" format
        if ':' in spec:
            text, level = spec.rsplit(':', 1)
            level = level.strip().lower()
            if level not in ('h1', 'h2', 'h3'):
                log(f"  [WARN] Invalid heading level '{level}' in --force-heading, using h1")
                level = 'h1'
        else:
            text = spec
            level = 'h1'
        corrections.append({
            "action": "force_heading",
            "text": text.strip(),
            "pattern": text.strip(),
            "level": level,
            "match": "exact",
            "note": "Added via --force-heading CLI flag"
        })
        should_save = True

    # 2. Sidecar file: BookName.corrections.json next to the input PDF
    sidecar_path = Path(input_path).with_suffix('.corrections.json')
    if sidecar_path.exists():
        try:
            with open(sidecar_path, 'r', encoding='utf-8') as f:
                sidecar_rules = json.load(f)
            if isinstance(sidecar_rules, list):
                log(f"  [CORRECTION] Loaded {len(sidecar_rules)} rules from sidecar: {sidecar_path.name}")
                corrections.extend(sidecar_rules)
        except Exception as e:
            log(f"  [WARN] Failed to load sidecar corrections: {e}")

    # 3. pattern_db cached corrections
    try:
        _script_dir = Path(__file__).resolve().parent
        if str(_script_dir) not in sys.path:
            sys.path.insert(0, str(_script_dir))
        from pattern_db import get_book_override
        filename = Path(input_path).name
        override = get_book_override(filename=filename)
        if override and override.get("corrections"):
            db_corrections = override["corrections"]
            if isinstance(db_corrections, list):
                log(f"  [CORRECTION] Loaded {len(db_corrections)} cached corrections from pattern_db")
                # Deduplicate by (action, pattern) tuple
                existing = {(c.get("action"), c.get("pattern", c.get("text", "")))
                            for c in corrections}
                for rule in db_corrections:
                    key = (rule.get("action"), rule.get("pattern", rule.get("text", "")))
                    if key not in existing:
                        corrections.append(rule)
    except ImportError:
        pass  # pattern_db not available

    return corrections, should_save


# ───────────────────────────────────────────────────────────
#  CLI MODE
# ───────────────────────────────────────────────────────────

def run_cli():
    """Headless CLI for pipeline / PowerShell automation."""
    # Force UTF-8 output on Windows to avoid 'charmap' codec errors
    # when stdout/stderr is captured by PowerShell (cp1252 can't handle
    # Unicode box-drawing chars and symbols in progress output)
    if sys.platform == 'win32':
        sys.stdout.reconfigure(encoding='utf-8', errors='replace') # type: ignore
        sys.stderr.reconfigure(encoding='utf-8', errors='replace') # type: ignore

    ap = argparse.ArgumentParser(
        description="TTS Text Extraction Engine -- extract and format ebook text for TTS or Kindle",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Modes:
  balabolka  Strip front/back matter, ALL-CAPS chapter headings (default)
  kindle     Keep full content, Markdown chapter headings for Calibre TOC

Examples:
  python extract_tts_text.py --input book.pdf --output-dir output/balabolka-txt
  python extract_tts_text.py --input book.epub --output-dir output/balabolka-txt
  python extract_tts_text.py --input book.mobi --mode kindle --calibre-path "C:\\Program Files\\Calibre2\\ebook-convert.exe"
  python extract_tts_text.py --input book.pdf --mode kindle --output-dir output/kindle
  python extract_tts_text.py --input book.pdf --mode kindle --suffix _kindle.txt
  python extract_tts_text.py          (no args -- launches GUI)
        """,
    )
    ap.add_argument("--input", required=True,
                    help="Path to the input ebook file (supported: pdf, epub, mobi, azw, azw3, djvu)")
    ap.add_argument("--output-dir", default=None,
                    help="Folder for the output .txt file (default: same folder as input)")
    ap.add_argument("--mode", choices=["balabolka", "kindle"], default="balabolka",
                    help="Extraction mode: 'balabolka' strips front/back matter; "
                         "'kindle' keeps full content for Calibre (default: balabolka)")
    ap.add_argument("--suffix", default=None,
                    help="Suffix for output filename (default: _balabolka.txt or _kindle.txt)")
    ap.add_argument("--quiet", action="store_true",
                    help="Suppress progress output (only errors)")
    ap.add_argument("--api-key", default=None,
                    help="Key for the explicitly selected Claude text provider. "
                         "Local text QA is the default and needs no API key.")
    ap.add_argument("--apply-ai-fixes", action="store_true",
                    help="Enable AI Quality Pass fix application. Without this flag, "
                         "the quality pass only detects and scores issues without "
                         "modifying text. Use with caution — AI fixes can alter content.")
    ap.add_argument("--chapter-hints", default=None,
                    help="Path to a JSON file with pre-detected chapter titles and levels "
                         "(from Claude API).  Format: [{\"level\":1,\"title\":\"Part One\"}, "
                         "{\"level\":2,\"title\":\"Chapter 1: Name\"}].  "
                         "When provided, overrides the built-in regex chapter detection.")
    ap.add_argument("--html-extraction", action="store_true",
                    help="Use pdfminer HTML-aware extraction with font metadata. "
                         "Produces semantic HTML instead of plain text.")
    ap.add_argument("--ocr", action="store_true",
                    help="Force Tesseract OCR extraction in tts mode (for scanned PDFs). "
                         "Kindle mode does not read it; whole-book OCR there is --use-local-ocr (EB-394).")
    ap.add_argument("--no-ocr", action="store_true",
                    help="Disable OCR auto-detection, force standard text extraction")
    ap.add_argument("--skip-footnotes", action="store_true",
                    help="Skip footnote/endnote linking (used when profile strips footnotes)")
    ap.add_argument("--tesseract-path", default=None,
                    help="Path to tesseract.exe (auto-detected from PATH if not set)")
    ap.add_argument("--poppler-path", default=None,
                    help="Path to poppler bin directory (for pdf2image page rendering)")
    ap.add_argument("--ocr-dpi", type=int, default=300,
                    help="DPI for OCR page rendering (default: 300)")
    ap.add_argument("--calibre-path", default=None,
                    help="Path to Calibre's ebook-convert.exe (auto-detected if not specified)")
    ap.add_argument("--epub-html", action="store_true",
                    help="For EPUB input: extract and merge chapter HTML instead of plain text. "
                         "Preserves formatting (bold, italic, headings, links).")
    ap.add_argument("--force-columns", action="store_true",
                    help="Force PyMuPDF column-aware extraction even if detection confidence is low")
    ap.add_argument("--pymupdf-tables", action="store_true", default=False,
                    help="[SCRUM-300 pilot] Route extraction through PyMuPDF with table detection "
                         "(find_tables). Emits <table>/<tr>/<td> markup for detected tables. "
                         "Opt-in only — does not affect other books or the default pdfminer path.")
    ap.add_argument("--no-cache", action="store_true", default=False,
                    help="Skip extraction cache lookup, force fresh extraction")
    ap.add_argument("--use-local-ocr", action="store_true",
                    help="Transcribe the full book with local vision OCR ($0).")
    ap.add_argument("--use-gemini", action="store_true",
                    help="Legacy flag for full-book OCR using the configured provider "
                         "(local by default; EBOOK_OCR_PROVIDER=gemini selects paid Gemini).")
    ap.add_argument("--reuse-ocr-pages", action="store_true",
                    help="With --no-cache: still start from the pages this OCR build already "
                         "transcribed for this file (EB-413). Without --no-cache this is the default.")
    ap.add_argument("--ocr-remediate", "--gemini-remediate", dest="gemini_remediate", action="store_true",
                    help="Repair low-quality pages with the configured OCR provider (local by default).")
    ap.add_argument("--ocr-pages", type=_parse_ocr_pages, default=None,
                    help="Repair exact one-based source PDF pages, e.g. 2,5,9. "
                         "Implies OCR remediation and bypasses the extraction cache.")
    ap.add_argument("--gemini-cost-limit", type=float, default=5.0,
                    help="Maximum allowed cost for Gemini extraction in USD (default: $5.00)")
    ap.add_argument("--gemini-model", default=None,
                    help="Gemini model to use (default: from settings.json or gemini-2.5-flash)")
    ap.add_argument("--use-vision", action="store_true",
                    help="Legacy flag for full-book vision OCR using the configured provider (local by default).")
    ap.add_argument("--vision-cost-limit", type=float, default=15.0,
                    help="Maximum allowed cost for Vision extraction in USD (default: $15.00). "
                         "Aborts if estimated cost exceeds this limit.")
    ap.add_argument("--tts-enhance", action="store_true",
                    help="Apply TTS voice tags (silence, pacing, emphatic closers)")
    ap.add_argument("--tag-syntax", choices=["sapi", "universal"], default="sapi",
                    help="Tag format: 'sapi' for <voice>/<silence> XML tags, "
                         "'universal' for {{Voice=}}/{{Pause=}} tags (default: sapi)")
    ap.add_argument("--dialogue-voices", action="store_true", default=False,
                    help="Tag detected dialogue with alternate TTS voice (Guy Online)")
    ap.add_argument("--per-character-voices", action="store_true", default=False,
                    help="Tag dialogue with per-character voices via LLM attribution (Tier 2b; "
                         "implies --dialogue-voices and --tts-enhance)")
    ap.add_argument("--compare-extractors", action="store_true", default=False,
                    help="For borderline PDFs (score 60-80), try all 3 extractors and pick the best")
    ap.add_argument("--ocr-table", default=None,
                    help="Path to custom OCR substitution JSON (merged on top of config/ocr_substitutions.json)")
    ap.add_argument("--dump-ocr-table", action="store_true",
                    help="Print the effective OCR substitution table and exit")
    ap.add_argument("--no-images", action="store_true", default=False,
                    help="Skip image extraction from PDF (Kindle mode)")

    # Large PDF chunking (EB-74)
    ap.add_argument("--chunk-size", type=int, default=200,
                    help="Pages per chunk for large PDF extraction (default: 200)")
    ap.add_argument("--chunk-threshold", type=int, default=500,
                    help="Auto-chunk PDFs above this page count (default: 500). "
                         "Set to 0 to disable chunking.")

    # Per-book corrections (EB-73)
    ap.add_argument("--apply-corrections", action="store_true",
                    help="Apply cached per-book corrections from pattern_db "
                         "(and/or sidecar .corrections.json file)")
    ap.add_argument("--strip-heading", action="append", default=[],
                    metavar="TEXT",
                    help="Strip all headings matching TEXT (exact match). "
                         "Can be used multiple times. Implies --apply-corrections. "
                         "Corrections are saved to pattern_db for future conversions.")
    ap.add_argument("--strip-text", action="append", default=[],
                    metavar="TEXT",
                    help="Remove all paragraphs matching TEXT (exact match). "
                         "Can be used multiple times. Implies --apply-corrections.")
    ap.add_argument("--force-heading", action="append", default=[],
                    metavar="TEXT:LEVEL",
                    help="Promote paragraph TEXT to heading LEVEL (e.g., 'Chapter One:h1'). "
                         "Can be used multiple times. Implies --apply-corrections.")
    ap.add_argument("--export-corrections", action="store_true",
                    help="Export current book corrections as a .corrections.json sidecar file")

    args = ap.parse_args()
    if args.use_local_ocr:
        os.environ['EBOOK_OCR_PROVIDER'] = 'local'
        args.use_gemini = True
    if args.ocr_pages and (args.use_gemini or args.use_vision):
        ap.error('--ocr-pages targets individual pages; omit full-book OCR flags')
    if args.ocr_pages and not (args.html_extraction and args.mode == 'kindle'):
        ap.error('--ocr-pages requires --mode kindle --html-extraction')
    # Before OCR flags force no_cache below: only an explicit --no-cache asks for a fresh transcription.
    reuse_ocr_pages = args.reuse_ocr_pages or not args.no_cache
    if args.ocr_pages or args.gemini_remediate or args.use_gemini or args.use_vision:
        args.no_cache = True

    # --dialogue-voices and --per-character-voices both imply --tts-enhance
    if args.dialogue_voices and not args.tts_enhance:
        args.tts_enhance = True
    if args.per_character_voices and not args.tts_enhance:
        args.tts_enhance = True

    # --pymupdf-tables implies --html-extraction (requires the HTML pipeline)
    if args.pymupdf_tables and not args.html_extraction:
        args.html_extraction = True

    # Handle --dump-ocr-table diagnostic flag
    if args.dump_ocr_table:
        _subs = load_ocr_substitutions(custom_path=args.ocr_table if args.ocr_table else None)
        print(json.dumps(_subs, indent=2, ensure_ascii=False))
        sys.exit(0)

    # Fallback to settings.json for tool paths if not provided via CLI
    if not args.tesseract_path or not args.poppler_path:
        _cfg_path = Path(__file__).resolve().parent.parent / "config" / "settings.json"
        if _cfg_path.exists():
            try:
                with open(_cfg_path, 'r', encoding='utf-8') as _cf:
                    _cfg_paths = json.load(_cf).get("paths", {})
                if not args.tesseract_path and _cfg_paths.get("tesseract"):
                    _tpath = _cfg_paths["tesseract"]
                    if os.path.isfile(_tpath):
                        args.tesseract_path = _tpath
                if not args.poppler_path and _cfg_paths.get("poppler"):
                    _ppath = _cfg_paths["poppler"]
                    if not os.path.isabs(_ppath):
                        _ppath = str(Path(__file__).resolve().parent.parent / _ppath)
                    if os.path.isdir(_ppath):
                        # Check if pdftoppm.exe is directly in this dir
                        if os.path.isfile(os.path.join(_ppath, "pdftoppm.exe")):
                            args.poppler_path = _ppath
                        else:
                            # Walk into nested release dirs (e.g. Release-X/poppler-X/Library/bin)
                            for root, dirs, files in os.walk(_ppath):
                                if "pdftoppm.exe" in files:
                                    args.poppler_path = root
                                    break
            except Exception:
                pass

    # Validate input
    input_path = os.path.abspath(args.input)
    if not os.path.isfile(input_path):
        print(f"[error] Input file not found: {input_path}", file=sys.stderr)
        sys.exit(1)

    ext = Path(input_path).suffix.lstrip('.').lower()
    if ext not in SUPPORTED_FORMATS:
        print(f"[error] Unsupported format: .{ext} (supported: {', '.join(SUPPORTED_FORMATS)})", file=sys.stderr)
        sys.exit(1)

    # Resolve output directory
    if args.output_dir:
        out_dir = os.path.abspath(args.output_dir)
    else:
        out_dir = str(Path(input_path).parent)

    if not os.path.isdir(out_dir):
        try:
            os.makedirs(out_dir, exist_ok=True)
        except OSError as e:
            print(f"[error] Cannot create output directory: {out_dir} -- {e}", file=sys.stderr)
            sys.exit(1)

    # Build output filename
    stem = Path(input_path).stem
    safe_stem = re.sub(r"[^\w\s\-]", "", stem).strip().replace(" ", "_")
    # Legacy suffix kept to avoid breaking existing artifacts; renaming this would
    # invalidate scripts that grep outputs by name (e.g. kokoro_synth.py stem logic).
    default_suffix = "_kindle.txt" if args.mode == "kindle" else "_balabolka.txt"
    suffix = args.suffix if args.suffix else default_suffix
    output_path = os.path.join(out_dir, safe_stem + suffix)

    # Set up logging
    if args.quiet:
        log_fn = lambda msg: None
    else:
        def log_fn(msg):
            print(msg)

    # Run
    log_fn(f"[cli] Mode:   {args.mode}")
    log_fn(f"[cli] Input:  {input_path}")
    log_fn(f"[cli] Output: {output_path}")

    # Pre-collect corrections (evaluated once, applied at each HTML write point) — EB-73
    _pending_corrections = None
    _corrections_should_save = False
    if args.apply_corrections or args.strip_heading or args.strip_text or args.force_heading:
        _pending_corrections, _corrections_should_save = _collect_corrections(args, input_path, log_fn)
        if _pending_corrections:
            log_fn(f"[cli] Corrections: {len(_pending_corrections)} rules loaded")

    try:
        hints_path = None
        if args.chapter_hints:
            hints_path = os.path.abspath(args.chapter_hints)
            if not os.path.isfile(hints_path):
                print(f"[error] Chapter hints file not found: {hints_path}", file=sys.stderr)
                sys.exit(1)
            log_fn(f"[cli] Hints: {hints_path}")

        if args.epub_html and ext == 'epub':
            html_output = os.path.join(out_dir, safe_stem + '_kindle.html')
            log_fn(f"[cli] EPUB HTML extraction -> {html_output}")
            result = extract_html_from_epub(input_path, log_fn, output_dir=out_dir)
            raw_html = result['html']
            with open(html_output, 'w', encoding='utf-8') as f:
                f.write(raw_html)
            log_fn(f"Done! Saved EPUB HTML to: {html_output}")
            log_fn(f"  Size: {len(raw_html):,} chars")
            # Emit JSON result with paths for the PowerShell caller
            cli_result = {"html_path": html_output, "size": len(raw_html)}
            if result.get('cover_image') and os.path.isfile(result['cover_image']):
                cli_result["cover_image"] = result['cover_image']
            print(json.dumps(cli_result))
        elif args.html_extraction and args.mode == "kindle":
            html_output = re.sub(r'\.(txt|html?)$', '.html', output_path)
            if not html_output.endswith('.html'):
                html_output = output_path + '.html'

            # --- Extraction cache check ---
            _cache_hit = False
            if not args.no_cache:
                try:
                    _tools_dir = os.path.dirname(os.path.abspath(__file__))
                    if _tools_dir not in sys.path:
                        sys.path.insert(0, _tools_dir)
                    from pattern_db import get_cached_extraction, compute_file_hash
                    _src_hash = compute_file_hash(input_path)
                    _cached = get_cached_extraction(source_file_hash=_src_hash, min_score=60, pipeline_version=_PIPELINE_HASH)
                    if _cached and _cached.get('extracted_html'):
                        _cached_html = _cached['extracted_html']
                        # Check heading count vs bookmark count — if the cached HTML has
                        # far fewer headings than bookmarks, reject stale cache and re-extract
                        # with improved matching. Back-matter labels (Glossary, Index) don't count.
                        _bm_labels = {'glossary', 'index', 'bibliography', 'references', 'notes',
                                      'endnotes', 'appendix', 'works cited', 'further reading'}
                        _h12_matches = re.findall(r'<h[12][^>]*>(.*?)</h[12]>', _cached_html)
                        _content_headings = [h for h in _h12_matches
                                             if re.sub(r'<[^>]+>', '', h).strip().lower() not in _bm_labels]
                        _bookmarks_check = extract_bookmarks(input_path, lambda m: None)
                        _chapter_bms = [b for b in _bookmarks_check if not b.get('front_matter') and not b.get('back_matter')]
                        if _chapter_bms and len(_content_headings) < max(3, len(_chapter_bms) * 0.2):
                            log_fn(f"Extraction cache rejected: {len(_content_headings)} content headings "
                                   f"vs {len(_chapter_bms)} chapter bookmarks — re-extracting")
                            _cached_html = None
                            _cached = None
                    if _cached and _cached.get('extracted_html'):
                        log_fn(f"EXTRACTION CACHE HIT: tier {_cached['extraction_tier']}, "
                               f"method {_cached['extraction_method']}, "
                               f"quality {_cached['quality_score']}, "
                               f"served {_cached['times_served']} times")
                        _cached_html = _cached['extracted_html']
                        # Extract and inject images even on cache hit
                        _page_images = {}
                        if not args.no_images:
                            try:
                                _html_dir = os.path.dirname(html_output) or '.'
                                _read_by_ocr = str(_cached['extraction_method']).startswith(
                                    ('local_vision', 'gemini'))
                                _page_images = extract_pdf_images(
                                    input_path, _html_dir, log_fn,
                                    max_page_share=0.6 if _read_by_ocr else None,
                                    skip_page_text=not _read_by_ocr)
                                if _page_images:
                                    _cached_html = _inject_images_into_html(_cached_html, _page_images, log_fn)
                            except Exception as _img_err:
                                log_fn(f"  Image extraction on cache hit failed (non-blocking): {_img_err}")

                        # EB-79: Validate image injection — if images were extracted
                        # from PDF but none made it into HTML, the cached HTML lacks
                        # page anchors for injection. Invalidate and re-extract.
                        _cache_invalidated = False
                        if not args.no_images and _page_images:
                            _total_extracted = sum(len(imgs) for imgs in _page_images.values())
                            _figures_in_html = len(re.findall(r'<figure>', _cached_html))
                            if _figures_in_html == 0 and _total_extracted > 0:
                                log_fn(f"Cache image check: PDF has {_total_extracted} images but "
                                       f"cached HTML has 0 <figure> tags \u2014 cache lacks page anchors")
                                log_fn(f"Invalidating stale cache entry and re-extracting...")
                                try:
                                    from pattern_db import invalidate_extraction_cache
                                    invalidate_extraction_cache(source_file_hash=_src_hash)
                                except Exception as _inv_err:
                                    log_fn(f"  Cache invalidation failed (non-blocking): {_inv_err}")
                                _cache_invalidated = True
                            elif _figures_in_html > 0:
                                log_fn(f"Cache image check: {_figures_in_html} images in HTML "
                                       f"({_total_extracted} extracted from PDF)")

                        if not _cache_invalidated:
                            with open(html_output, 'w', encoding='utf-8') as _cf:
                                _cf.write(_cached_html)
                            _word_count = len(re.sub(r'<[^>]+>', '', _cached_html).split())
                            log_fn(f"Done! Served from cache: {html_output}")
                            log_fn(f"  Words: {_word_count:,}")
                            log_fn(f"  HTML size: {len(_cached_html):,} chars")
                            _cache_hit = True
                    else:
                        # Check if miss was due to version mismatch
                        _stale = get_cached_extraction(source_file_hash=_src_hash, min_score=60)
                        if _stale:
                            log_fn(f"Extraction cache STALE: cached version {(_stale.get('pipeline_version') or 'None')[:12]} "
                                   f"\u2260 current {_PIPELINE_HASH[:12]} \u2014 re-extracting")
                        else:
                            log_fn(f"Extraction cache miss for {_src_hash[:12]}... \u2014 running fresh extraction")
                except Exception as _ce:
                    log_fn(f"Extraction cache check failed (continuing normally): {_ce}")
            elif args.no_cache:
                log_fn("Extraction cache bypassed (--no-cache)")

            if not _cache_hit:
                _html_result = process_kindle_html(input_path, html_output, log_fn, api_key=args.api_key,
                                    force_columns=args.force_columns,
                                    skip_footnotes=args.skip_footnotes,
                                    apply_ai_fixes=args.apply_ai_fixes,
                                    tesseract_path=args.tesseract_path,
                                    poppler_path=args.poppler_path,
                                    ocr_dpi=args.ocr_dpi,
                                    no_cache=args.no_cache,
                                    use_vision=args.use_vision,
                                    vision_cost_limit=args.vision_cost_limit,
                                    use_gemini=args.use_gemini,
                                    gemini_remediate=args.gemini_remediate,
                                    gemini_cost_limit=args.gemini_cost_limit,
                                    gemini_model=args.gemini_model,
                                    compare_extractors_enabled=args.compare_extractors,
                                    extract_images=not args.no_images,
                                    _pending_corrections=_pending_corrections,
                                    export_corrections=args.export_corrections,
                                    chunk_size=args.chunk_size,
                                    chunk_threshold=args.chunk_threshold,
                                    use_pymupdf_tables=args.pymupdf_tables,
                                    ocr_pages=args.ocr_pages,
                                    reuse_ocr_pages=reuse_ocr_pages)
                # Emit JSON result for PSM1 caller (FU-2: includes escalation_details)
                if isinstance(_html_result, dict):
                    _cli_json = {"html_path": _html_result.get("html_path", html_output)}
                    if _html_result.get("escalation_details"):
                        _cli_json["escalation_details"] = _html_result["escalation_details"]
                    if _html_result.get("ocr_book"):
                        _cli_json["ocr_book"] = _html_result["ocr_book"]
                    if _html_result.get("ocr_layout"):
                        _cli_json["ocr_layout"] = _html_result["ocr_layout"]
                    if _html_result.get("ocr_remediation"):
                        _cli_json["ocr_remediation"] = _html_result["ocr_remediation"]
                    _html_size = 0
                    _hp = _cli_json["html_path"]
                    if _hp and os.path.isfile(_hp):
                        _html_size = os.path.getsize(_hp)
                    _cli_json["size"] = _html_size
                    print(json.dumps(_cli_json))
        elif args.mode == "kindle":
            if args.ocr:
                log_fn("[cli] --ocr: kindle mode without --html-extraction runs the legacy pypdf extractor;"
                       " this is not OCR. Whole-book OCR is --html-extraction --use-local-ocr (EB-394).")
            process_kindle(input_path, output_path, log_fn, chapter_hints_path=hints_path,
                           api_key=args.api_key, calibre_path=args.calibre_path,
                           force_columns=args.force_columns,
                           apply_ai_fixes=args.apply_ai_fixes)
        else:
            # Determine OCR mode from CLI flags
            if args.ocr:
                use_ocr = True
            elif args.no_ocr:
                use_ocr = False
            else:
                use_ocr = None  # auto-detect

            process_pdf(input_path, output_path, log_fn,
                        chapter_hints_path=hints_path,
                        use_ocr=use_ocr,
                        tesseract_path=args.tesseract_path,
                        poppler_path=args.poppler_path,
                        ocr_dpi=args.ocr_dpi,
                        calibre_path=args.calibre_path,
                        force_columns=args.force_columns,
                        tts_enhance=args.tts_enhance,
                        tag_syntax=args.tag_syntax,
                        dialogue_voices=args.dialogue_voices,
                        per_character_voices=args.per_character_voices)
        # ── Save CLI corrections to pattern_db for future conversions (EB-73) ──
        if _corrections_should_save and _pending_corrections:
            try:
                _script_dir = Path(__file__).resolve().parent
                if str(_script_dir) not in sys.path:
                    sys.path.insert(0, str(_script_dir))
                from pattern_db import get_book_override, add_book_override, \
                    update_book_override, get_or_create_book
                _filename = Path(input_path).name
                _book_id = get_or_create_book(_filename)
                _existing = get_book_override(filename=_filename)
                _corrections_json = json.dumps(_pending_corrections)
                if _existing:
                    update_book_override(_existing['id'],
                                         corrections_json=_corrections_json)
                    log_fn(f"  [CORRECTION] Updated cached corrections in pattern_db "
                           f"(override #{_existing['id']})")
                else:
                    _override_id = add_book_override(
                        book_id=_book_id,
                        corrections=_pending_corrections
                    )
                    log_fn(f"  [CORRECTION] Saved corrections to pattern_db "
                           f"(new override #{_override_id})")
            except ImportError:
                log_fn("  [CORRECTION] pattern_db not available — corrections not cached")
            except Exception as e:
                log_fn(f"  [CORRECTION] Failed to save corrections: {e}")

        sys.exit(0)
    except Exception as exc:
        print(f"[error] Conversion failed: {exc}", file=sys.stderr)
        sys.exit(1)


# ───────────────────────────────────────────────────────────
#  GUI
# ───────────────────────────────────────────────────────────

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Ebook to Balabolka Converter")
        self.resizable(True, True)
        self.minsize(620, 520)
        self._build_ui()
        self._center_window(660, 580)

    def _center_window(self, w, h):
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _build_ui(self):
        BG      = "#1e1e2e"
        PANEL   = "#2a2a3e"
        ACCENT  = "#7c6af7"
        ACCENT2 = "#56cfb2"
        TEXT    = "#e0e0f0"
        MUTED   = "#888aaa"
        BTN_FG  = "#ffffff"

        self.configure(bg=BG)
        self.option_add("*Font", "Segoe\\ UI 10")

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TFrame",         background=BG)
        style.configure("Card.TFrame",    background=PANEL, relief="flat")
        style.configure("TLabel",         background=BG,    foreground=TEXT,  font=("Segoe UI", 10))
        style.configure("Title.TLabel",   background=BG,    foreground=ACCENT, font=("Segoe UI", 14, "bold"))
        style.configure("Sub.TLabel",     background=BG,    foreground=MUTED,  font=("Segoe UI", 9))
        style.configure("Card.TLabel",    background=PANEL, foreground=TEXT,   font=("Segoe UI", 10))
        style.configure("CardSub.TLabel", background=PANEL, foreground=MUTED,  font=("Segoe UI", 9))
        style.configure("TEntry",         fieldbackground=PANEL, foreground=TEXT,
                         insertcolor=TEXT, borderwidth=0)
        style.configure("Convert.TButton",
                         background=ACCENT, foreground=BTN_FG,
                         font=("Segoe UI", 11, "bold"),
                         borderwidth=0, focusthickness=0, padding=(20, 10))
        style.map("Convert.TButton",
                  background=[("active", "#6a58e8"), ("disabled", "#444466")],
                  foreground=[("disabled", "#888")])
        style.configure("Browse.TButton",
                         background=PANEL, foreground=TEXT,
                         font=("Segoe UI", 9),
                         borderwidth=1, padding=(8, 4))
        style.map("Browse.TButton",
                  background=[("active", "#3a3a54")])

        # Header
        hdr = ttk.Frame(self)
        hdr.pack(fill="x", padx=20, pady=(18, 4))
        ttk.Label(hdr, text="Ebook \u2192 Balabolka Converter", style="Title.TLabel").pack(anchor="w")
        ttk.Label(hdr, text="Extracts, cleans, and chapter-formats ebooks for Balabolka TTS",
                  style="Sub.TLabel").pack(anchor="w")

        sep = tk.Frame(self, height=1, bg=ACCENT)
        sep.pack(fill="x", padx=20, pady=(6, 14))

        # Input file card
        card1 = ttk.Frame(self, style="Card.TFrame", padding=14)
        card1.pack(fill="x", padx=20, pady=(0, 10))

        ttk.Label(card1, text="INPUT FILE", style="CardSub.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))

        self.input_var = tk.StringVar()
        input_entry = tk.Entry(card1, textvariable=self.input_var,
                              bg=PANEL, fg=TEXT, insertbackground=TEXT,
                              relief="flat", font=("Segoe UI", 10),
                              highlightthickness=1, highlightbackground="#444466",
                              highlightcolor=ACCENT)
        input_entry.grid(row=1, column=0, columnspan=2, sticky="ew", padx=(0, 8), ipady=5)

        ttk.Button(card1, text="Browse...", style="Browse.TButton",
                   command=self._browse_input).grid(row=1, column=2)
        card1.columnconfigure(0, weight=1)

        # Output folder card
        card2 = ttk.Frame(self, style="Card.TFrame", padding=14)
        card2.pack(fill="x", padx=20, pady=(0, 10))

        ttk.Label(card2, text="OUTPUT FOLDER", style="CardSub.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))

        self.out_var = tk.StringVar()
        out_entry = tk.Entry(card2, textvariable=self.out_var,
                              bg=PANEL, fg=TEXT, insertbackground=TEXT,
                              relief="flat", font=("Segoe UI", 10),
                              highlightthickness=1, highlightbackground="#444466",
                              highlightcolor=ACCENT)
        out_entry.grid(row=1, column=0, columnspan=2, sticky="ew", padx=(0, 8), ipady=5)

        ttk.Button(card2, text="Browse...", style="Browse.TButton",
                   command=self._browse_output).grid(row=1, column=2)
        card2.columnconfigure(0, weight=1)

        # TTS Enhancements card
        card3 = ttk.Frame(self, style="Card.TFrame", padding=14)
        card3.pack(fill="x", padx=20, pady=(0, 10))

        ttk.Label(card3, text="TTS ENHANCEMENTS", style="CardSub.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))

        self.tts_enhance_var = tk.BooleanVar(value=True)
        tts_cb = tk.Checkbutton(card3, text="Apply voice tags (silence, pacing, emphatic closers)",
                                variable=self.tts_enhance_var,
                                bg=PANEL, fg=TEXT, selectcolor="#1e1e2e",
                                activebackground=PANEL, activeforeground=TEXT,
                                font=("Segoe UI", 10))
        tts_cb.grid(row=1, column=0, sticky="w")

        self.tag_syntax_var = tk.StringVar(value="sapi")
        syntax_frame = ttk.Frame(card3, style="Card.TFrame")
        syntax_frame.grid(row=2, column=0, sticky="w", pady=(4, 0))

        ttk.Label(syntax_frame, text="Tag syntax:", style="Card.TLabel").pack(side="left")
        for val, label in [("sapi", "SAPI XML"), ("universal", "Universal")]:
            rb = tk.Radiobutton(syntax_frame, text=label, variable=self.tag_syntax_var,
                                value=val, bg=PANEL, fg=TEXT, selectcolor="#1e1e2e",
                                activebackground=PANEL, activeforeground=TEXT,
                                font=("Segoe UI", 9))
            rb.pack(side="left", padx=(8, 0))

        # Log area
        log_frame = ttk.Frame(self, style="Card.TFrame", padding=12)
        log_frame.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        ttk.Label(log_frame, text="PROCESSING LOG", style="CardSub.TLabel").pack(anchor="w", pady=(0, 6))

        self.log_text = tk.Text(
            log_frame, height=10,
            bg="#12121e", fg=ACCENT2,
            font=("Consolas", 9),
            relief="flat", wrap="word",
            state="disabled",
            highlightthickness=1, highlightbackground="#333355",
        )
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # Bottom bar
        bot = ttk.Frame(self)
        bot.pack(fill="x", padx=20, pady=(0, 16))

        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(bot, textvariable=self.status_var, style="Sub.TLabel").pack(side="left")

        self.convert_btn = ttk.Button(
            bot, text="Convert",
            style="Convert.TButton",
            command=self._start_conversion,
        )
        self.convert_btn.pack(side="right")

    # File dialogs
    def _browse_input(self):
        path = filedialog.askopenfilename(
            title="Select Ebook",
            filetypes=[
                ("Ebook files", "*.pdf *.epub *.mobi *.azw *.azw3 *.djvu"),
                ("PDF files", "*.pdf"),
                ("EPUB files", "*.epub"),
                ("MOBI files", "*.mobi"),
                ("AZW files", "*.azw *.azw3"),
                ("DJVU files", "*.djvu"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self.input_var.set(path)
            # Auto-set output to same folder if not yet set
            if not self.out_var.get():
                self.out_var.set(str(Path(path).parent))

    def _browse_output(self):
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.out_var.set(folder)

    # Logging helpers
    def _append_log(self, msg):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _clear_log(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    # Conversion
    def _start_conversion(self):
        input_path = self.input_var.get().strip()
        out_dir    = self.out_var.get().strip()

        if not input_path:
            messagebox.showerror("Missing input", "Please select an ebook file.")
            return
        if not os.path.isfile(input_path):
            messagebox.showerror("File not found", f"Cannot find:\n{input_path}")
            return
        ext = Path(input_path).suffix.lstrip('.').lower()
        if ext not in SUPPORTED_FORMATS:
            messagebox.showerror("Unsupported format",
                f"Format .{ext} is not supported.\n\nSupported: {', '.join(SUPPORTED_FORMATS)}")
            return
        if not out_dir:
            messagebox.showerror("Missing output", "Please select an output folder.")
            return
        if not os.path.isdir(out_dir):
            messagebox.showerror("Invalid folder", f"Output folder does not exist:\n{out_dir}")
            return

        stem = Path(input_path).stem
        # Sanitise filename
        safe_stem = re.sub(r"[^\w\s\-]", "", stem).strip().replace(" ", "_")
        # Legacy suffix kept to avoid breaking existing artifacts; renaming this would
        # invalidate scripts that grep outputs by name (e.g. kokoro_synth.py stem logic).
        output_path = os.path.join(out_dir, safe_stem + "_balabolka.txt")

        self._clear_log()
        self._append_log(f"Converting: {Path(input_path).name}")
        self._append_log(f"Output:     {output_path}\n")
        self.status_var.set("Processing...")
        self.convert_btn.state(["disabled"])

        def worker():
            try:
                process_pdf(input_path, output_path, self._append_log,
                            tts_enhance=self.tts_enhance_var.get(),
                            tag_syntax=self.tag_syntax_var.get())
                self.after(0, lambda: self.status_var.set("Conversion complete"))
                self.after(0, lambda: messagebox.showinfo(
                    "Done",
                    f"File saved:\n{output_path}\n\n"
                    "In Balabolka: Tools -> Split and Convert to Audio Files\n"
                    "Split method: 'by lines where all letters are capital'"
                ))
            except Exception as exc:
                self.after(0, lambda: self._append_log(f"\nERROR: {exc}"))
                self.after(0, lambda: self.status_var.set("Error -- see log"))
                self.after(0, lambda: messagebox.showerror("Error", str(exc)))
            finally:
                self.after(0, lambda: self.convert_btn.state(["!disabled"]))

        threading.Thread(target=worker, daemon=True).start()


# ───────────────────────────────────────────────────────────
#  ENTRY POINT
# ───────────────────────────────────────────────────────────

if __name__ == "__main__":
    # If --input is present on the command line, run in headless CLI mode.
    # Otherwise, launch the Tkinter GUI.
    if "--input" in sys.argv:
        run_cli()
    else:
        app = App()
        app.mainloop()
