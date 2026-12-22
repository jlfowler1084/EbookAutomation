# EB-420 preregistration

What was fixed before the first scored run, and when. Plan: `docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md`.
Departures and reading notes: `deviations.md`. No book text is quoted here.

## Frozen on 2026-12-22T15:33:10Z

- **Judging code.** `tools/text_layer_judge.py`, sha256 `05ac2b1088a138288d65d01fcc9bd695b5606e5b12d3c5bc722583370972945c`
  (read as text, so line endings do not change it). Everything that decides a number or a verdict is in that file:
  the word rules, the aligner, the heading and note counts, the margins, the verdicts and the classes. A change to it
  needs a new dated freeze and an entry in `deviations.md` naming both digests.
- **Census.** `census-20261222-112216.json`, sha256
  `67c63a71e0b4c1e7b72ac033a8aaffef686c66720420f849a05a79d318a65596`.
- **Set file.** `set.json` as frozen, sha256 `f060153160303fe5e23bc2835ac21d97155c82d1820429e22963ef25d442c7fc`. It
  was first written on 2026-12-22 (`8c353dc`, sha256 `47022069...`), after Joe's check of one passage a book. Joe's two
  decisions below changed two of its lines before the freeze (sha256 `6ad5fa8b...`; `deviations.md` 12 and 13); the
  freeze added only the two digests above, the census file's name and the time.
- **Bytes.** The bench seals the set and the census by their bytes, so `.gitattributes` in this folder keeps Git from
  changing the line endings of its JSON files.
- **Code the scored runs start on.** `644224b`, the last code change before the freeze (#307). Each run record names
  the commit it ran on, the digest of `extract_tts_text.py`, and whether `tools/` or `module/` had local changes.

## The books

Nine books, 8 passages of 80 words each, drawn with seed 420001.

| Id | Role | Pages |
|---|---|---|
| A1 | smoke: run first, not scored, reported apart | 498 |
| A6 | problem | 380 |
| Origen | problem | 290 |
| B5 | problem (read from the `processing/` copy, J1) | 468 |
| Wilson | problem | 532 |
| A4 | problem (last, optional) | 1,102 |
| Genesis | control (fixed) | 270 |
| ARC14 | control (drawn) | 424 |
| ARC31 | control (drawn) | 448 |

## The measures and the marks

- **E**, wrong words per 1,000 transcribed words over a book's passages. A route is clearly better when its E is at
  most half the other's and at least 10 lower.
- **F**, the share of printed contents entries that open an h1 to h3 heading. Clearly better when at least 0.25
  higher.
- **P**, h1 to h3 headings beyond the one that opens each contents entry (matched as for F, so a running head that
  repeats a title counts). Clearly better when at most half the other's and at least 10 fewer.
- **N**, note references that link to a note which links back. Clearly better when at least 1.5 times the other's
  and at least 50 more.
- **Structure** is clearly better for a route that is clearly better on at least one of F, P and N and clearly worse
  on none.
- A heading matches a contents entry at a similarity of 0.85. A passage with under 0.30 of its words placed is not
  scored until the judge has searched the route for it. A book whose two routes differ in body words by more than
  15% is marked provisional. The text check's claims per 10,000 words are reported beside the verdict, not used in
  it, and not assessed when more than 2% of its pages with text go unanswered.
- A route that failed (refused, timed out, not `result=ok`, a changed Spark identity, a cache hit, no intermediate
  HTML) is "could not assess", never a value.
- The recommendation is the first class that matches: could not assess; keep routing; candidate; bad layers only;
  fix structure first; split.

## How the runs go

- Every run is from the main tree. The first record of each route of each book is the one scored; a run with
  `--again` is listed and never scored.
- The text route runs once a book. The extractor gives the same output on every run since EB-429, so the second
  text run the plan allowed for is not made (`second_text_run: not_needed:eb429_merged`), and the 1% mark for two
  text runs that differ is not used.
- Time limits: the text route 600 s plus 2 s a page, the OCR route 600 s plus 20 s a page, the text check 600 s
  plus 20 s a page.
- Phase B: A6, Origen, Genesis. Phase C: Wilson, B5, ARC14, ARC31. Phase D: A4, only if the class is still open or
  Joe wants it. `report --interim` after each phase.
- Joe attests that the Spark is otherwise quiet at the start of each Spark phase (J3); no agent gives his name for him.
- A text arm may run while an OCR arm runs, but its conversion starts only when no OCR conversion is calling the
  Spark, so neither arm's call count takes in the other's calls.

## Joe's decisions

2026-12-21, "yes to all six":

| # | Decision | Answer |
|---|---|---|
| J1 | B5 read from the `processing/` copy | Yes |
| J2 | Controls and about 13 h of Spark time in three phases, A4 last and optional | Yes |
| J3 | Quiet attestation for each Spark phase | Attest per phase |
| J4 | Notes (N) count toward structure | Yes |
| J5 | EB-434 waits for this report | Yes |
| J6 | The pass marks as written | Yes |

2026-12-22, on the A1 smoke, before the freeze:

| # | Decision | Answer |
|---|---|---|
| J7 | What P counts | Every extra heading, h1 to h3 (`deviations.md` 12) |
| J8 | The text check's time limit | 600 s plus 20 s a page, as the OCR route (`deviations.md` 13) |
