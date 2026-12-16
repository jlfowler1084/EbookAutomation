---
title: "A clean OCR run is not a good book: check who read the pages, then check what was built from them"
date: 2026-12-16
category: best-practices
module: Convert-ToKindle -OcrTarget, local_vlm_ocr, vision_text_to_para_dicts (EB-407)
problem_type: best_practice
component: tooling
severity: medium
related_components: [testing_framework, documentation]
applies_when:
  - proving that a new model or machine works by converting one real book
  - a conversion ends with exit 0 and a success line, and a fallback path exists
  - an OCR or extraction quality score is close to 100
  - comparing a new conversion with an older one of the same book
tags: [ocr, spark, call-log, fallback, running-headers, headings, alignment, eb-407, eb-412, eb-413]
---

# A clean OCR run is not a good book

## Context

EB-407 let one conversion send its OCR to the Spark. The proof was one real book: a 458-page
19th-century scan. It ended with exit 0, `ocr-target end result=ok` and `OCR text quality: 100/100`.

The transcription deserved that. The book did not: 25 of the 76 entries in its contents list were page
headers, 4 of 33 numbered sections had no heading, 119 page headers interrupted the text, and the
contents page printed raw table tags.

## Guidance

Check three separate things, because no one of them implies the next.

1. **Who read the pages.** The end check compares the build the machine serves, not who produced the
   text. If one page fails, whole-book OCR is discarded and the conversion goes on with Tesseract, still
   logging `result=ok` (EB-413). Count the calls in `llm-calls.jsonl` for the run: 458 pages, 458 `ok`
   calls, one endpoint. Then look in the extraction log for "falling back".
2. **Whether the text is complete.** Align the new text with an older conversion of the same book on
   word runs that occur once in each, and list every stretch where one side has extra words. Here that
   left only the contents pages, page headers and scraps of misread notes. A word count alone cannot
   tell a lost page from dropped page headers: the new version was about 1,500 words shorter and
   had lost nothing.
3. **What was built from it.** List every heading and compare it with the book's own contents page.
   Then look at a few rendered pages. Counting headings looked like an improvement (3 before, 96 now)
   until the list was read.

Run a short excerpt first. Twelve pages (3 minutes) showed the embedded page scans and the header
problem before the 80-minute run. They did not show the contents-page fault, so take the excerpt from
the front matter as well as the body.

## Why it happens

The OCR step returns text with light markup, and one function turns that into headings. It was used so
rarely that its rules had hardly met a real scanned book: in 47 extraction logs on this PC, only this
book went through it. The regression books never do, so their passing says nothing about it.

## Related

- EB-412: the layout faults, with causes and a proposed fix
- EB-413: the quiet fallback, and keeping finished pages
- `docs/solutions/best-practices/` note of 2026-12-12 on failed model calls counted as agreement: the
  same habit of reading the call log before believing a success line
