---
title: "feat: EB-494 ask again whether scans with a hidden text layer go to whole-book OCR by default"
type: feat
status: active
date: 2026-12-23
ticket: EB-494
---

# feat: EB-494 ask again whether scans with a hidden text layer go to whole-book OCR by default

**Joe answered "yes to all" on 2026-12-23:** decisions D1 to D4 below are taken as recommended.

## Overview

A scan that carries someone else's OCR as a hidden text layer converts from that layer today. EB-420 asked whether reading the
book again on the Spark is better, and could not tell. The faults it found on both routes are fixed since. This plan asks again
on six books that no rule was made on, and ends with one answer for each of the two kinds of hidden layer. It does not change
the routing. That is a ticket of its own and Joe's decision.

## Why a new draw, and why a smaller one

The nine old books were measured again on 2026-12-23: master `a32743d`, the saved OCR pages, the frozen judge
(`tools/text_layer_judge.py`), no Spark time. Each figure is OCR / text layer.

| Book | Kind of layer | Wrong words in 1,000 (E) | Contents entries found (F) | Extra headings (P) | Linked notes (N) | EB-420's rules say |
|---|---|---|---|---|---|---|
| A6 | one font | 0.0 / 4.5 | 0.89 / 0.22 | 86 / 64 | 492 / 0 | OCR, structure only |
| ARC14 | one font | 0.0 / 0.0 | 0.83 / 0.48 | 8 / 68 | 0 / 6 | OCR, structure only |
| Wilson | one font | 0.0 / 3.1 | 0.94 / 0.88 | 25 / 171 | 1,422 / 0 | OCR, structure only |
| ARC31 | one font | 9.2 / 32.4 | 0.88 / 0.38 | 109 / 109 | 447 / 16 | OCR |
| B5 | one font | 0.0 / 45.1 | 1.00 / 0.05 | 52 / 17 | 797 / 581 | OCR |
| Genesis | several fonts | 0.0 / 15.5 | 0.75 / 0.75 | 109 / 28 | 584 / 0 | OCR |
| Origen | several fonts | 44.6 / 202.8 | 0.93 / 0.78 | 71 / 191 | 411 / 3 | OCR |
| A1 (never scored) | several fonts | 28.0 / 66.9 | 0.93 / 0.93 | 20 / 385 | 740 / 76 | OCR |
| A4 | several fonts | not read / 0.0 | not read / 0.60 | not read / 161 | not read / 0 | - |

- OCR is ahead in every book that has both routes. EB-420's rules would still give no routing change (class `split`), because in
  three books it is ahead on structure only.
- **This does not count as an answer.** The layout rules of the OCR route and EB-434's rules for the text route were made on
  these books.
- The two kinds of layer now differ. EB-434 mends layers set in one font. A layer in several fonts still has its faults (EB-482).
  So each kind gets its own answer.

## Decisions (Joe, 2026-12-23: yes to all four recommendations)

| # | Decision | Recommendation | Other choices |
|---|---|---|---|
| D1 | What counts as "OCR is ahead" for a book | Fewer wrong words. Or, with the text equally good, more linked notes, more chapters found or fewer false headings, and none of the three worse. Notes are why the Spark became the OCR machine (EB-416) | Only the text counts. Then books with a one-font layer probably stay on the text route |
| D2 | Which books | Six of 150 to 350 pages, three of each kind, drawn by seed from the 12 unused library files outside the intake folders (11 titles). About 1,600 pages, 5.5 to 7.5 hours of Spark time | Four books, about 3.5 to 5 hours, and a weaker answer. Or no draw: decide on the table above |
| D3 | How extra headings (P) count | Only false ones. Twelve a route are compared with the page, blind, and P is taken times the share that is no printed heading. In EB-420 P counted real section headings against the OCR route (B5, Genesis) | As in EB-420: every extra heading counts |
| D4 | Joe's check of one passage a book | Leave it out. In EB-420 Joe checked nine passages and changed nothing. A second agent copies one passage a book instead | Keep it: six passages |

Correction, 2026-12-23: "unused" in D2 is too strong for the books with a one-font layer. EB-434's finished rule was run on each of them
once, as a check. See note 1 of `data/batch_reports/eb494-hidden-layer/deviations.md`.

When the runs are ready, Joe is asked to attest that the Spark is quiet. No agent does that in Joe's name.

## Pass marks

- **E, F and N** as in EB-420: E at most half and at least 10 lower; F at least 0.25 higher; N at least 1.5 times and at least 50
  more.
- **P** as D3 says, then EB-420's margin: at most half and at least 10 fewer.
- **A book** gets its verdict from EB-420's table. "OCR is ahead" is `ocr_better` or `ocr_structure_only`. "The text layer is
  ahead" is `text_better`, `text_structure_only` or `mixed`.
- **The answer for a kind of layer:**
  - **Route it to OCR by default:** OCR is ahead in all three books.
  - **Leave it:** the text layer is ahead in one book or more, or there is no clear difference in two or more.
  - **Open:** anything else, or a book that cannot be judged. The routing then stays as it is.
- **What three books can show.** If OCR failed to be ahead in one book of three in general, three drawn books would still all pass
  three times in ten. The report says so, and shows the old books beside the new ones.
- **A route that failed** gives `could_not_assess`, with EB-420's codes. New: after a timeout, or when the Spark went away, one more
  run is allowed and counts, since such a failure says nothing about the book. Its pages are saved, so it costs little.
- **Time limit of the OCR route:** 600 s and 45 s a page, twice the slowest rate measured (22 s, on B5's large pages). Origen and B5
  ran out of time at 20 s a page. The limit only has to stop a run that hangs.

## Scope Boundaries

- No change to routing, to the OCR prompt, to a layout rule or to the text extractor. A fault found on the way gets a ticket.
- `tools/text_layer_judge.py` stays frozen, so EB-420's report can still be checked. New rules go in a file of their own.
- Outside the evidence: books over 350 or under 150 pages, early type, non-Latin scripts, books under an intake folder.
- No book text or title in tracked files or Jira: ids, counts, page numbers and digests only.

### Deferred to Separate Tasks

- **The routing change,** when a kind passes. It also has to settle what happens when the Spark is not available. A scan without text
  has to stop there, but a book with a text layer could convert from it, with a warning.
- **Linking notes on the text route,** when the answer is "leave it" and notes are the main difference.

## Implementation Units

- [x] **Unit 1: The bench takes a second set** (merged as #338)

**Goal:** The same tool runs the new set without touching the old one.

**Files:**
- Create: `tools/hidden_layer_judge.py` (P by the blind sample, the answer for each kind; the rest comes from the frozen judge)
- Modify: `tools/text_layer_bench.py` (a set names its judging files, its kinds of book and its time limits; the draw from a pool
  file; the second run after a timeout)
- Modify: `CLAUDE.md` (the section on EB-420)
- Test: `tests/test_hidden_layer_judge.py`, `tests/test_text_layer_bench.py`

**Approach:** the digest covers both judging files. The blind heading check moves from
`data/batch_reports/eb420-text-layer/heading_eye_check.py` into the tool; the old script stays for its records.

**Execution note:** Test-first.

**Test scenarios:**
- The old set still gives its recorded report: same verdicts, same digests.
- P: 40 extra headings of which 3 of 12 are not printed give 10. A sample of fewer than 12 uses what there is. No extra heading gives
  0. A missing answer leaves P open.
- The answer for a kind: three ahead gives route; one text-side book gives leave; two without a clear difference give leave; one
  without a clear difference gives open; a book that cannot be judged gives open.
- A second run counts after `timeout` and after `unavailable`, and not after any other code.
- The draw: the same seed gives the same books; a book used before, a second scan of a drawn title and a book under an intake folder
  are never drawn.
- Leak test: no path or title from the pool file reaches a tracked file.

**Verification:** the full suite passes, and `report` on the old set gives EB-420's result.

- [x] **Unit 2: The set** (F1, F2, F3, S2, S3, S5: 1,692 pages)

**Goal:** Six books with their printed contents, eight passages each and sealed copies of them.

**Approach:** as in EB-420, by agents that see only the page images. The draw starts from a pool file that stays local. The local
folder is `%LOCALAPPDATA%\EbookAutomation\eb494\`, the tracked one `data/batch_reports/eb494-hidden-layer/`.

**Verification:** the set file is committed before any run, and holds no book text.

- [ ] **Unit 3: Trial, freeze, text routes**

**Goal:** Prove the tool, then seal it.

**Approach:** the trial is Genesis by both routes; its pages are saved, so the OCR route needs almost no Spark time. Then the freeze
is committed, with the digest of the judging files and the commit that all runs use. No change to the extractor or the layout goes
between the first and the last run. EB-461 and EB-463, which another session is working on, go in before the freeze or wait. Then the
six text routes and their text checks.

**Verification:** the freeze commit is older than every scored run record.

- [ ] **Unit 4: The OCR routes, the report and the decision**

**Goal:** Six OCR runs after Joe's attestation, then the answer.

**Approach:** the runs may be split over two evenings, each with its own attestation. Then `measure`, the blind heading check and
`report`. Joe gets the answer for each kind of layer with its cost in Spark hours.

**Verification:** every book has a verdict or a named reason, `CLAUDE.md` holds the result, and `ce:compound` has its document.

## Risks

| Risk | Mitigation |
|---|---|
| Three books of a kind are thin evidence | The report gives the odds, and shows the old books beside the new ones |
| The Spark reads worse when another caller uses it | Joe's attestation, and the identity check before and after each run |
| A drawn book turns out unfit (no printed contents, a second scan of a used title) | The next book of the seeded order takes its place before the freeze, and `deviations.md` names the reason |

## Sources & References

- `docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md`
- `data/batch_reports/eb420-text-layer/conclusion.md`, `deviations.md` (notes 12, 17, 18, 21, 24)
- `docs/solutions/best-practices/a-frozen-measurement-still-needs-eyes-on-what-it-does-not-count-2026-12-23.md`
- `docs/solutions/best-practices/join-ordinary-books-to-test-a-rule-for-one-rare-book-2026-12-23.md`
