# EB-420 conclusion

Scans that carry a hidden OCR text layer: is converting that layer better, or reading the whole book again with the local
vision model on the Spark? Written on 2026-12-23. Final report: `report-20261223-134900.md`. What was fixed beforehand:
`preregistration.md`. Departures and notes: `deviations.md`. No book text is quoted here.

## Result

**By the frozen rules: could not assess. Automatic routing stays as it is**, so a scan with a text layer is converted from
that layer. The rules ask for three problem books that can be judged, and there are two. Origen and B5 ran out of time on
the OCR route (notes 17 and 24), and A4's OCR route was not run (note 29).

**In all five books measured by both routes, whole-book OCR has fewer wrong words.** Four are `ocr_better`. Genesis is
`mixed`, because P counts printed section headings that its contents does not list (note 18).

| Book | Role | Verdict | Wrong words per 1,000 (E) | Contents entries found (F) | Extra headings (P) | Linked notes (N) |
|---|---|---|---|---|---|---|
| | | | OCR / text | OCR / text | OCR / text | OCR / text |
| A6 | problem | `ocr_better` | 0.0 / 68.2 | 0.89 / 0.22 | 88 / 85 | 10 / 0 |
| Wilson | problem | `ocr_better` | 0.0 / 24.8 | 0.94 / 0.88 | 29 / 535 | 1,422 / 0 |
| ARC14 | control | `ocr_better` | 0.0 / 100.5 | 0.38 / 0.38 | 35 / 940 | 0 / 1 |
| ARC31 | control | `ocr_better` | 9.2 / 29.3 | 0.83 / 0.29 | 134 / 479 | 3 / 15 |
| Genesis | control | `mixed` | 0.0 / 15.5 | 0.75 / 0.75 | 113 / 28 | 2 / 0 |
| Origen | problem | could not assess | - / 202.8 | - / 0.76 | - / 191 | - / 3 |
| B5 | problem | could not assess | - / 82.4 | - / 0.05 | - / 83 | - / 517 |
| A4 | problem | could not assess | not run | | | |

A1, the smoke book, is not scored: E 28.0 / 66.9, F 0.93 / 0.93, P 20 / 388, N 740 / 76.

## Beside the frozen measures

- **Eye check of the extra headings** (note 18). Of the headings P counts, 12 a route were compared with the page. Real
  headings, OCR / text: A6 12 / 6, Genesis 11 / 4, Wilson 6 / 0, ARC14 12 / 1, ARC31 9 / 1. Together 50 of 60 against 12
  of 60. (A1: 11 / 0.) A heading's page is taken from the last page mark before it, so one near a page turn can be looked
  for on the wrong page. Of the four answers "not on its page", three are invented text (Wilson pages 200 and 496, ARC31
  page 282). The fourth is in A1: a real
  heading with a wrong page mark.
- **Text check, claims per 10,000 words, OCR / text:** A6 4.0 / 98.3, Wilson 2.5 / 136.5, ARC14 2.2 / 97.3, ARC31 3.2 /
  175.1, Genesis 1.1 / 32.4. Origen's text route has 193.8. B5's text route was checked apart, after a sign-out had stopped
  the first check (note 19): 3,318 claims on 708 pages, 7 pages without an answer.
- **Part of the text route's E is the extractor, not the scan** (notes 20 and 21). Without words left broken at a line end
  and words glued together, E would be A6 53.0, Wilson 1.6, ARC14 91.3, ARC31 26.2, Genesis 9.3. Wilson would then be
  `ocr_structure_only` and Genesis `text_structure_only`. EB-462 and EB-464 are fixed since; the broken words belong to
  EB-434.
- **Whole-book OCR invents text on some blank pages** (note 23), and no frozen measure sees it: Wilson 7 pages, A6 4 (one
  more than note 23 says), ARC31 2, and none in the other five books read (Genesis, Origen,
  B5, ARC14, A1).
- **Whole-book OCR linked no endnotes** (note 27): 2,703 marks in five books had no note.

## Not scored: the two books that ran out of time

Their saved pages, laid out again and measured with the frozen code, OCR / text:

- B5: E 0.0 / 82.4, F 1.00 / 0.05, P 81 / 83, N 7 / 517.
- Origen: E 44.5 / 202.8, F 0.89 / 0.76, P 219 / 191, N 7 / 3. Its second attempt (note 28, listed only) gave the same.

Both would be `ocr_better`. With them the class would be `split`, because Genesis is `mixed`, and that too leaves the
routing as it is.

## The faults of the OCR route found on the way

| Ticket | Fault | State on 2026-12-23 |
|---|---|---|
| EB-468 | Endnotes not linked | Fixed (PR #313). Notes linked in the five books: 61 before, 2,731 after |
| EB-465 | Invented text on blank pages | Fixed (PR #316). 13 pages found in ten books, all 13 confirmed on the scan |
| EB-466, EB-472 | Chapters come out as sub-headings (ARC14, A6) | open |
| EB-469 | Running heads kept as headings, three real ones dropped (ARC31, B5, Origen) | open |
| EB-470 | The fold of a two-page scan taken for a picture (Origen) | open |

The scored records were made before any of these fixes and stay as they are.

## What each choice costs

- The OCR route took 12 to 17 s a page with Calibre included (A6, Wilson, ARC14, ARC31, Genesis), and 21 to 22 s or more on
  B5's large pages and Origen's spreads. That is about an hour and a half for a book of 400 pages.
- Routing every scan with a hidden layer (S0): 45 library books outside the intake folders, 80 Spark hours. In the bench and
  the archive 22 different books, about 44.5 hours (note 8). The text check comes on top.
- A book routed to OCR stops when the Spark is not available. From its text layer the same book converts today.

## For Joe to decide (recommendations, nothing decided yet)

1. **Routing:** leave it automatic as it is, and have `Convert-ToKindle` say so when a book has a hidden layer: the text is a
   scan's OCR, and `-UseOCR` reads the book again on the Spark. This is the S0 hint of the plan.
2. **EB-434:** do it next for the text route. On a hidden layer the line sizes come from the scan. They turn first lines into
   headings, and 97 of the 106 broken words looked at (note 21) break where the size changes. Mending that needs no Spark.
3. **Routing by default:** ask again when EB-466, EB-469 and EB-472 are done, with a new and smaller draw of books and a time
   limit that counts large pages.

## The records behind the scored figures

`pipeline_hash` covers `extract_tts_text.py` and `ocr_page_layout.py`. It is `27bf4f6fe616` for every run of the scored books,
and none had local code changes. From the first of these runs to the last nothing in `tools/` changed; #308 changed the
module's scheduled-task functions only (note 16).

| Book | OCR record, commit | Text record, commit |
|---|---|---|
| A6 | 20261222-161634, `4735eb0` | 20261222-161015, `4735eb0` |
| Origen | 20261222-180833, `4735eb0` (timeout) | 20261222-180157, `4735eb0` |
| Genesis | 20261222-201904, `54b7f4f` | 20261222-180216, `4735eb0` |
| Wilson | 20261222-233857, `24e198c` | 20261222-214124, `39842e0` (resumed once) |
| B5 | 20261223-022132, `481d6ab` (timeout) | 20261222-214146, `fa3930a` |
| ARC14 | 20261223-050858, `5e3ead1` | 20261222-221451, `39842e0` |
| ARC31 | 20261223-065159, `3663b23` | 20261222-231903, `24e198c` |
| A4 | not run | 20261223-014604, `481d6ab` (unpaired) |
| Origen, attempt 2 (not scored) | 20261223-085922, `e844f72` | |
| A1 (smoke, not scored) | 20261222-131623, `8c353dc`, hash `c0b1e97fd1c1` | 20261222-135920, `5a71be1`, hash `b5dfb4d4f707` |
