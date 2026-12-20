---
title: Books converted with no chapters - four causes, and a measurement that lied (EB-383, EB-426)
date: 2026-12-19
category: docs/solutions/logic-errors
module: extract_tts_text
problem_type: logic_error
component: tooling
severity: high
symptoms:
  - A converted book has no chapter headings in its TOC although the PDF has chapters
  - A book's chapter labels ("Chapter II") are glued onto the verse before or after them
  - A book whose chapter titles are printed as pictures gets an epigraph, or nothing, as each chapter's heading
  - A converted book holds a few hundred words although its PDF has a full body (the body was taken for a contents list)
  - The heading counter and the HTML disagree on how many headings a book has
root_cause: logic_error
resolution_type: code_fix
tags:
  - chapter-detection
  - heading-classification
  - rejoin-html-fragments
  - bookmarks
  - picture-titles
  - toc-region
  - heading-counter
  - note-linking
  - measurement
---

# Books converted with no chapters - four causes, and a measurement that lied (EB-383, EB-426)

## Problem

Eight library books (`processing/batch-2026-06-07`) converted with no chapters, or with almost no body. Each had its own
cause, and the counter that checks heading counts was itself missing headings. Every fix was measured on the 10
baseline books and those 8 books before and after, with `--no-cache` extractions of master and of each step.

## Symptoms

- Crowley: 0 chapters. The labels "Chapter I/II/III" were on lines of their own, and the page-fragment rejoin joined
  each one to the verse beside it, so the "Chapter X" rule never saw a bare label.
- Genesis 6: 0 of 99 chapter headings. Each chapter page opens with its title as a picture; there is no title text for
  the bookmark to match.
- Woodworker: 536 words. A bold "Table of Contents" near the end of the book set the end of the contents region there,
  so pages 9-202 were skipped as contents.
- Versluis: its chapter number words ("o n e", letter-spaced) are the chapter level, but one 30 pt line on page 1 took
  the h1 size, so they all became h3.
- The counter (`re.findall(r'<(h[123])...>(.+?)</\1>')`, no `re.DOTALL`) did not see a heading written over two lines
  ("Chapter 1.<br/>\nTitle"): Return of the Gods counted 9 h2 where the HTML has 61.

## What Didn't Work

- **Trusting the old conversions in `output/kindle`.** They said only Dionysius would move under the new counter.
  Fresh extractions of master moved five books. Measure fresh output of the code you are comparing.
- **The first picture-title rule stood aside for the page fallback** (`bm_page_best_para`, the largest bold or centred
  paragraph on a bookmark page). It titled 40 of 99 chapters. On the other 59 pages the "best" paragraph was the centred
  epigraph under the picture, or an empty centred line. Counting "books changed" did not show this; counting the
  headings the rule was meant to produce did.
- **Letting the picture title win everywhere.** Atomic Habits p.144 prints its title as text under a picture of the
  number, with two words merged ("EveryDay"), and the bookmark reads "16: ... Every Day". `_match_bookmark` missed it, so
  the title was written twice. The baseline validator caught it (`chapter_openings`).
- **F2, the chapter level as the largest size on 3 or more pages.** Right for headings in all three books it changed,
  but Versluis went from 370 linked notes to 13. Its notes are one block at the back, numbered from 1 for each chapter,
  and Strategy 5 (`_link_inline_note_paragraphs`) only looks for a note before the next h1/h2 (EB-179/EB-211). With no
  chapters found, its window had reached the end of the book. Parked on `fix/EB-383-f2-chapter-size` (EB-427).

## Solution

All in `tools/extract_tts_text.py` unless named.

1. `_is_structural_label` (a capitalised "Chapter|Part|Book|Volume" plus a numeral, a roman numeral or a number word,
   alone on its line): `rejoin_html_fragments` never joins such a line to its neighbour. A sentence that mentions
   "Chapter 3", or a lowercase "part of...", still joins.
2. `_mark_picture_titled_bookmarks`, called at the end of `extract_bookmarks`: a chapter bookmark (not front or back
   matter) is flagged `title_is_picture` when the top picture on its page starts in the top fifth, is at least 30% of
   the page wide, the page has 200+ characters of text, and the text starts below the picture.
   `format_paragraphs_as_html` writes `<h1>bookmark title</h1>` after the page anchor and takes the page out of
   `bm_page_best_para`, unless a paragraph at body size or larger is the title as text: `_match_bookmark` matches, or
   its letters (no spaces, punctuation or leading "16:"/"Chapter 3.") equal the bookmark title's.
3. FIX 2: a `toc_end_page` beyond `max_toc_page + 1` is logged and not used as the end of the contents region.
4. `tools/test_pipeline.py` and `tools/batch_qa.py`: the heading regexes take `re.DOTALL`.
   `tests/expected_baselines.json` was shifted by exactly what the counter adds on master's output, then Decline by F1's
   one new h3; a metadata note records each shift.

Tests: `tests/test_eb383_chapter_detection.py`, `tests/test_eb383_heading_counter.py`,
`tests/test_eb426_contents_region.py`. Each was red first; the double-title guard was also checked by mutation.

## Why This Works

- A label on its own line is a structure marker, not a fragment of a sentence; the rejoin only exists to mend
  sentences broken across lines or pages.
- The picture flag is measured from the page itself, so it is stronger evidence than "the largest centred text on the
  page", which is what the page fallback uses. The letters comparison keeps the fallback where the title is printed as
  text after all.
- A contents list is in the front of a book; a contents heading near the end is a reprinted or appended list.
- A counter that misses two-line headings under-reports exactly the books where heading fixes land.

## Prevention

- Measure each step on fresh `--no-cache` output of the code being compared, and diff headings, words and note links
  per book (scratch tool: `snapshot.py` / `diff_snap.py`), not only "same / changed".
- For a rule that produces something, count what it was meant to produce (here: 99 chapters) before calling it done.
- Check note links on every book after a heading change: linked notes can depend on where chapters begin.
- pdfminer's paragraph count varied by 2 between two runs of the same code (Versluis 3411 / 3413), with the same words;
  do not compare paragraph counts between runs.
- Known defects seen and not fixed here: Python in Easy Steps has 11 contents lists glued into h3 headings; Versluis's
  headings carry escaped link markup and letter-spaced words; the zero-heading fallback replaces a short paragraph's
  text with the bookmark title.
