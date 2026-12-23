---
title: "One rare book is too little to test a rule on: make more of its kind from ordinary books"
date: 2026-12-23
category: best-practices
module: ocr_double_pages, ocr_page_layout (whole-book OCR layout)
problem_type: best_practice
component: testing_framework
severity: medium
related_components: [tooling]
applies_when:
  - a rule is needed for a kind of book of which there is only one example
  - a detector must know when it applies, and stay out of every other book
  - tests pass, but nobody knows which of the rules they really test
tags: [ocr, page-layout, double-pages, synthetic-data, mutation-testing, detector, eb-487]
---

# One rare book is too little to test a rule on: make more of its kind from ordinary books

## Context

Origen is a scan with two book pages on every PDF page. The layout rules know a page by its number, its running head and its
foot. On this scan the right page has all three in the middle of the text, and the printed numbers grow by two from one scan
to the next. So no number fitted: some 380 running heads stood in the text, 220 lines were chapter headings, and the printed
contents was not found.

The fix (EB-487) takes every scan p apart into the book pages 2p and 2p + 1 before the layout. The ordinary rules then hold
again, and the numbers are turned back into PDF pages at the end. That was the easy part. Origen was the only such book among
the ten that are saved, and rules that fit one book prove little.

## Guidance

### 1. Make the rare kind from the common kind

Join pages 2k and 2k + 1 of an ordinary saved book into one scan, lay that out, and compare it with the layout of the same book
page by page. The right answer is known, for every block, without reading a line. Join them both ways, with even and with odd
pages on the left. This took 22 seconds for nine books, and found five faults that Origen does not show:

| Fault | Why Origen hides it |
|---|---|
| The text of the right page became part of a footnote: 18,700 words in one book | Its notes stand at the back |
| A running head that ends in a full stop was taken for the last words of the left page | Its heads have none |
| A right page without its number kept its head, though the same head stood on top of the scan | Rare in it |
| The title on the first page was dropped as a running head | Its first page is a cover |
| "Table of Contents" as a running head was taken for the beginning of the contents | Its contents has one page |

After the fixes the two longest books that the detector knows came out as they do page by page: the same chapters, all contents
entries, and all but 3 of 1,949 notes. The test also shows a limit. Six of the nine joined books are not recognised, because
the OCR left out most of their page numbers. They come out as they did before the change.

### 2. Judge by something the code does not read

The PDF of Origen has a text layer with coordinates, which the layout never uses. A script asked for every cut whether the
words before it stand on the left half of the paper and the words after it on the right half. It named 2 wrong cuts of 187:
endnotes whose lines end in page numbers, and so look like a printed contents. Now all 181 are right. A look at some pages
would hardly have found them.

### 3. A detector needs a guard for each kind of book that looks similar

"The numbers n and n + 1 on a page, in step with the pages" is also true of numbered verses, hymns, letters and notes. One
test was not enough: a book of verses is refused because its own page numbers fit better, a book of hymns because only a few
of its pages fit. The first version took a large invented book of notes for a double-page book and lost 56 of its notes. A
test for speed, not for layout, found that.

### 4. Break every rule once, then ask the real pages whether it is needed

Of 93 rules broken on purpose, 47 broke no test. Each was then broken on real pages, which takes 10 seconds for all:

- No effect on real pages either, and no plain reason for it: the rule went. The module lost a tenth of its rules.
- An effect: it got a test, mostly one that asks where the scan is cut, and not only what the finished text looks like. The
  finished text often comes out right by another rule, and hides the fault.

Two rules came back after they had been removed. One was needed by two pages of Origen (titles in capitals). The other had no
effect on the real pages, but a new test for a neighbouring rule needed it (a title known only by its heading mark).

## Why This Matters

Tuned on Origen alone, the module had passed all of its tests, and the next double-page book with footnotes would have lost
thousands of words of its text into the notes, with no warning.

## When to Apply

When a kind of input is rare and its difference can be made by a script: two pages on a scan, a turned page, a missing page
number, a cut margin. It does not replace a real second example: joined pages have no shadow of the fold and no page that the
OCR read in the wrong order.

## Related

- `docs/solutions/best-practices/layout-of-a-scanned-book-is-decided-from-the-whole-book-2026-12-17.md`
- `docs/solutions/best-practices/a-frozen-measurement-still-needs-eyes-on-what-it-does-not-count-2026-12-23.md`
- `docs/solutions/best-practices/pictures-of-a-scanned-book-are-cut-from-the-scan-by-rule-2026-12-18.md` (EB-470: the pictures
  of double-page scans)
- `tools/ocr_double_pages.py`, `tests/test_ocr_double_pages.py`
