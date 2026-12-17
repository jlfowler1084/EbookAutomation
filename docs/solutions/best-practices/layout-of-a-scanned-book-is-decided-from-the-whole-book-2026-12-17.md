---
title: Decide the layout of a scanned book from the whole book, and check it with counts before asking a model
date: 2026-12-17
category: best-practices
module: ocr-layout
problem_type: best_practice
component: tooling
severity: high
applies_when:
  - A scanned book converts without errors, but titles cut through sentences or the contents list is wrong
  - Page headers, page numbers or footnotes turn up inside the text
  - You are about to change an OCR prompt to fix how a book looks
  - You are choosing between a model check and a structural check for converted books
tags: [ocr, layout, toc, footnotes, kindle, visual-qa, false-positives, regression, spark, r9700]
related_decisions:
  - EB-412 (layout of books read by OCR), EB-413 (saved pages), EB-411 (page checks), EB-407 (Spark OCR)
  - docs/solutions/best-practices/ocr-success-is-not-book-success-check-who-read-it-and-what-was-built-2026-12-16.md
  - docs/solutions/eb374-roman-numeral-running-header-bleed.md
---

# Decide the layout of a scanned book from the whole book

## What went wrong

Two conversions of the same scanned book (458 pages, printed 1870), months apart and read by different
models, had the same faults: page headers stood as headings in the middle of sentences, and the contents
list was full of them. Better OCR did not help. The words were read correctly both times. The code that
turned pages into a book looked at one page, or one line, at a time, and a page header looks exactly like
a title when you see it once.

## What works

**1. Decide once, with the whole book in view.** `tools/ocr_page_layout.py` reads all pages first. A line
is a page header because it comes back on the pages around it, a number is a page number because it counts
along with the pages, and a heading is a chapter because the book's own printed contents says so. No
single page can tell you any of that.

**2. Keep the reading and the layout apart.** Pages are saved as they are read (EB-413), so a layout rule
is tried on a whole book in seconds, with no new OCR. Reading a 498-page book took the Spark a little over
two hours; laying it out again takes a second. Do not change the OCR prompt to fix a layout fault: the prompt
was measured, and a new one makes every saved page useless.

**3. Count first.** These figures cost nothing, come with every conversion, and led to most of the real
faults:

| Figure in the log | What it should be |
|---|---|
| `unaccounted_lines` | 0: every line read is in the book or was left out for a named reason |
| `contents_matched` of `contents_entries` | all |
| `broken_off_pages` | empty; look at each page it names |
| `notes_linked` of `notes` | nearly all; the rest are marks the model did not read |

**4. Use the model checks for what they are good at.**

| Check | Result |
|---|---|
| Layout check (Spark, page images), first book, 259 pages | 132 claims, none of them a real fault; 8 pages not answered |
| Text check (Blackwell), first book, 259 pages | 9 claims; 5 compared with the scan, all 5 real (3 misread words, 2 faults of the old print) |
| Text check (Blackwell), first 270 pages of the second book | 53 claims: 4 layout faults that the counts had missed, about 15 misspelt words (misread, or so in the print), 14 about one page whose edge the scanner cut off, the rest harmless or wrong |
| Text check, the whole second book when finished, 502 pages | 104 claims, no layout fault left; single misread words, the two pages with a cut edge, captions of fold-out plates cut in two |
| Layout check, the second book when finished, 63 pages | 4 claims: 2 false, 2 about the labels of one picture |

The one real layout fault left at that point, a footnote split in two, was on one of the 8 pages the
layout check could not answer. **A page that a check cannot answer must be looked at.** It is not a pass.
The text check is worth running on every book. The layout check cannot decide anything on its own yet: how often
it is wrong depends on the book (132 false claims on one, 2 on the other), so a person has to look (see EB-411).

**5. Test on a book you did not tune on.** The rules were finished on the first book and looked complete.
The second one (1876, almost 200 pictures) broke them at once: captions inside sentences, fold-out plates,
text set beside a picture, sub-headings named only in the contents. Compare old and new code on ordinary
books after every rule as well. That comparison, not the unit tests, caught three rules that were wrong:
part titles taken for picture plates (twice), and `>>>` in a programming book taken for a quotation.

**6. Choose the reader by the book.** For a scan with footnotes or pictures use `-OcrTarget spark`. On the
second book the R9700 linked 337 of 747 notes, because it misses the small numbers in the text. The Spark
linked 740 of 769 on the same scan.

## Traps we fell into

- **A warning that never arrived.** The layout code reported broken-off paragraphs, and the PowerShell side
  logged them, and both had passing tests. Between the two, a filter kept only plain numbers and dropped the
  list. Test across the seam: start with pages, end with the log line.
- **A run of dots.** A contents page full of leader dots makes the model repeat dots until it is cut off. On
  the R9700 that shows as an answer that is too long; on the Spark it shows as a *timeout*. Both are now
  asked once more without the dots.
- **Invented bold.** The models set words in bold that the print has in plain type. If less than 2% of the
  paragraphs have bold inside them, it is dropped.
- **A share that two pages can tip.** That rule failed on the second book: the model set the headwords of two
  index pages in bold, 73 of the 96 cases, and the whole book went over the limit. When a rule counts cases,
  check whether they come from all over the book or from one place.
- **The neighbours may be wrong too.** A page header was taken for a title because the model had not read it on
  the pages next to it. The words headed a third of the book. Ask the whole book before the neighbours.
- **Evidence near the edge.** While a book is still being read, the last pages look wrong because a header
  has not come back yet. Judge only a complete reading.

## What is still missing

- The pictures of a scan are not put into the book. Their captions are, and the log names the pages.
- Words misread by the model stay as they are; only the text check finds them.
- Fold-out plates photographed in halves give captions cut in two.

## How to change a rule

1. Find the page: the log names it, or `broken_off_pages` does.
2. Look at the scan and at the saved reading of that page. If the words are wrong, it is not a layout fault.
3. Add an invented page with the same shape to `tests/test_ocr_page_layout_shapes.py`, and watch it fail. Never
   copy text from the book.
4. Change the rule. Lay out every saved book again with the old and the new code and read the differences.
