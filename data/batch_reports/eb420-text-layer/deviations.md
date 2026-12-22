# EB-420 deviations

Departures from the plan (`docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md`), newest last.
Book ids are the set file's. Page numbers are PDF pages, counted from 1. No book text is quoted here.

## 2026-12-22: the reference contents, passages and transcriptions

Set file `set.json` written on 2026-12-22, sha256 `47022069eac44c3a6393acc2e7075e71335ab034d71ea45d4e7a4a08b8f9fb2d`.

1. **Who transcribed (D5).** D5 names the agent running the plan as the judge. Nine subagents of the same model did
   it instead, one a book, under one written brief: images of the scan only (PyMuPDF renders), never the text
   layer, any extraction or any route's output. The running agent then compared four passages with their page
   renders (Wilson 67, ARC31 213, Origen 180, B5 245): all four were exact. Joe checked each book's check page on a
   sheet that showed the page render beside the numbered passage (A1 208, A4 293, A6 102, B5 385, Wilson 141,
   Origen 112, Genesis 133, ARC14 36, ARC31 74) and found no difference. Effect: none expected. The subagents had
   never seen a converted copy of any of these books; the running agent had, for A1, B5 and Wilson, under EB-394
   and EB-430.

2. **Genesis: two pages skipped that were not drawn.** The first draw included page 174, a page of notes, which the
   brief skips. The judge marked it, and also marked pages 51 and 84, which have the same notes layout but were not
   drawn. The draw was then made again from the full skip list. First draw: 41, 67, 131, 145, 151, 174, 200, 211.
   The draw in the set file: 41, 68, 133, 147, 153, 180, 203, 220. The pages were skipped for their layout, not for
   how well they are printed, so the draw stays blind to how either route reads them.

3. **Where a passage starts.** The brief says a passage begins at the first full sentence that begins on the page.
   Two passages (ARC31 335, A4 619) begin at an unindented first line that follows a full stop at the foot of the
   page before. Six others pass over such a line (B5 71 and 385, A6 248, Wilson 232, ARC14 197). Effect on the
   score: none. The aligner finds a passage anywhere in a route's text, and both routes are scored against the same
   words.

4. **A4 page 142 is 77 words.** The passage ends in a spaced ellipsis. Counted by spaces it is 80 words (the set
   file's `passage_words`). The judge's word rule leaves out punctuation, so 77 words are scored. Both routes are
   scored on the same 77.

5. **Origen is scanned as spreads.** Each PDF page holds two printed pages. Some chapters print two parallel
   columns, headed "Greek" and "Latin". The judge read the left printed page first, and on a page with columns, the
   Greek column before the Latin. The passage on page 180 runs from the foot of the Greek column to the top of the
   Latin column, in that order. Printed paragraph numbers in a body line are kept as words. The scan has handwritten
   marks over the text throughout; none made a word uncertain.

6. **ARC14's contents lie inside its body range.** The introduction comes before the contents, so the body range
   starts at page 11 and the contents (pages 19 to 21) fall inside it. They are skipped as `table_or_figure`, the
   nearest of the brief's skip reasons; the brief has no reason for a contents page.

7. **A1: one contents entry differs from its heading.** The contents and the body heading give chapter X different
   titles. The reference keeps the entry as printed in the contents. A1 is the smoke book and is not scored.
