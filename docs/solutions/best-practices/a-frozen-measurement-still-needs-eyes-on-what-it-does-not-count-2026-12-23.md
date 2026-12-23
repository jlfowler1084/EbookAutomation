---
title: "A frozen measurement still needs eyes on what it does not count"
date: 2026-12-23
category: best-practices
module: text_layer_bench, text_layer_judge, whole-book OCR against text-layer conversion (EB-420)
problem_type: best_practice
component: testing_framework
severity: medium
related_components: [tooling, development_workflow]
applies_when:
  - comparing two ways to convert the same books, with rules fixed before the first run
  - a frozen count turns out to mean something else than its name says
  - a run is stopped by its own time limit, or one more long run is planned although the result looks settled
  - deciding whether an error belongs to the source or to our own code
  - turning a fault seen in one book into a rule
tags: [preregistration, frozen-rules, could-not-assess, eye-check, time-limits, saved-pages, error-attribution, ocr, eb-420]
---

# A frozen measurement still needs eyes on what it does not count

## Context

EB-420 asked one question. For a scan that already carries a hidden OCR text layer, is it better to convert that layer or
to read the whole book again with the local vision model? Eight books were drawn, and the measures, the pass marks and the
judging code were frozen before the first scored run (the EB-366 method).

The formal answer was "could not assess", because two of the five problem books ran out of time and a third was left out.
The work was still worth it. In all five books measured by both routes, whole-book OCR had fewer wrong words. Reading the
finished books also turned up six faults in the OCR route that no frozen measure was built to show.

EB-366's document says how to fix rules in advance. This one says what to do once the results arrive.

## Guidance

### 1. Keep a frozen count that misleads, and put an eye check beside it

P counted "extra headings": every heading that opens no entry of the printed contents. On an edited volume whose contents
lists no sections, it charged the OCR route for section headings the book really prints. That alone made the book's
verdict `mixed`.

Changing P then would have meant choosing the rule by its outcome. Instead:

- P and its verdicts stayed as frozen.
- Up to 12 of the headings P counts were drawn by hash for each route. A judge saw the line and the page image, not the
  route. The method was committed before anything was judged.
- The report prints both. P was 113 against 28 on that book. The eye check over five books found 50 of 60 real headings on
  the OCR route and 12 of 60 on the text route.

### 2. Set time limits by what a page costs, not by how many pages there are

The limit was 600 s plus 20 s a scan page. Two books hit it although every page had been read. The
others took 12 to 17 s a page:

| Book | Why its pages cost more | Time a page |
|---|---|---|
| B5 | Large pages: 145 square inches against 37 to 92, so 6,055 input tokens against 1,844 | 21 to 22 s or more |
| Origen | Two book pages on each scan page, so about twice the text | 21 to 22 s or more |

Both facts could have been read from the PDFs before the freeze. Measure page area and text per page while drawing the set,
and give each book its own limit.

Also allow for losses. The rules needed three of five problem books, so losing two left no room for anything else.

### 3. Before another long run, write down what it can still decide

With five verdicts in, the last book could give only two classes, and both left the routing as it was. The run would have
taken about five hours. Listing every possible result against every possible decision took minutes. Leaving the run out was
a departure from the frozen plan, so it was put to Joe and recorded as one.

### 4. Split an error into the source's part and our own

Wilson's text route had 24.8 wrong words per 1,000. That looked like a poor text layer. Of its 16 wrong words, 12 were
words our extractor left broken at a line end and 3 came from our own word joining. Without both, the figure is 1.6: the
layer is almost clean.

The frozen figure stays. The split decides what to do next: a poor layer needs new OCR, a poor extractor needs a fix.

Test the counting script on a case with a known answer. Its first version looked for one of two defects, found none and
looked convincing. A control run on correct text showed that it could not see the other.

### 5. Read the output of the route that is winning

| Fault of the OCR route | Why the measures missed it |
|---|---|
| No endnote linked (EB-468) | The note count showed a gap only where the other route links notes |
| Invented text on blank pages (EB-465) | The passages were drawn from pages with text |
| Chapters as sub-headings (EB-466, EB-472) | Finding an entry counted, not its level |
| Running heads kept, real titles dropped (EB-469) | Mixed into P with real headings |
| Whole pages as pictures (EB-470) | No measure looked at pictures; the size of the file gave it away |

### 6. Save the expensive step, so a fix can be measured on every book

Each page's OCR answer is saved. All ten books can be laid out again in about 15 seconds, without the Spark. So every fix
was measured on all of them, and "six books are byte for byte the same" is something a script says. It also gave figures for
the two books that had run out of time, reported beside the result and never scored.

### 7. Look for a second specimen before trusting a rule made from one book

EB-470 was seen in one book: the dark fold of a double page was cut as a picture. A search of the library for wide page
scans took two seconds and found one more book. It had no dark fold at all. Its fault was a black strip of the scanner's
bed (EB-490). Two things came of it:

- The rule for the fold rests on a gap measured on real pages: a fold is dark on 81% or more of the rows, wide plates and
  tables on 51% or less.
- The rule for the strip was tried on all ten saved books. On single pages it cut into real plates (29 pages in four
  books), so it now applies to wide scans only.

## Why This Matters

Frozen rules protect the verdict from the person who wants a result. They do not protect against a question that was too
narrow. If the report had held only its verdict, the finding would have been "could not assess", and a reader would have met
2,703 unlinked note marks in five books.

The two needs do not conflict. The verdict stays frozen, and everything seen beside it is written next to it, marked as not
scored.

## When to Apply

- Any comparison with pass marks fixed in advance, above all when the runs are long or the set is small.
- Less useful for a quick before-and-after check of one change. See
  `review-extraction-changes-by-paragraph-not-by-totals-2026-12-22.md` for that.

## Examples

A departure entry that keeps the verdict and says what it can change (`data/batch_reports/eb420-text-layer/deviations.md`):

```text
17. Origen's OCR route timed out, 18 s into Calibre. [what happened, with times from the record]
    Under the frozen rules: could_not_assess (timeout).
    The limit stays as frozen. Raising it after seeing this result would choose the rule by its outcome.
```

## Related

- `docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`: fixing the rules in advance
- `docs/solutions/best-practices/layout-of-a-scanned-book-is-decided-from-the-whole-book-2026-12-17.md`
- `docs/solutions/best-practices/pictures-of-a-scanned-book-are-cut-from-the-scan-by-rule-2026-12-18.md`
- `docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md`
- `data/batch_reports/eb420-text-layer/conclusion.md`
- Fixes on 2026-12-23: EB-468 (#313), EB-465 (#316), EB-479 (#325), EB-434 (#331), EB-466 with EB-472 (#330),
  EB-469 (#332) and EB-470 with EB-490 (#333), all merged
- `docs/solutions/best-practices/join-ordinary-books-to-test-a-rule-for-one-rare-book-2026-12-23.md`: two book pages on one
  scan (EB-487)
