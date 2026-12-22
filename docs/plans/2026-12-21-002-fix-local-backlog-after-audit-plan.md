---
title: "fix: Local backlog after the 2026-12-21 audit"
type: fix
status: active
date: 2026-12-21
---

# fix: Local backlog after the 2026-12-21 audit

**Tickets in this plan:** EB-346, EB-357, EB-376, EB-389, EB-399 (a missing test), EB-144, EB-435 with EB-363,
EB-428, EB-427, EB-184, EB-386, EB-387, EB-388, EB-402 (Units 6 and 7 of its own plan).
**Later waves:** EB-384, EB-385, EB-396, EB-417, EB-381, EB-379, EB-434.

## Overview

On 2026-12-21 Joe asked for an audit of the open EB tickets: close what is done or superseded, defer the web
service (he has stopped paying for the Hetzner VM), and plan the local bug fixes and improvements that are left.

The audit read all 99 open tickets and the code and history behind them. It changed Jira as follows:

- **Deferred 40:** the web service, leafbind, market research and cloud tickets. Each has the labels `deferred`
  and `web-service-paused` and a comment; `labels = web-service-paused` finds them all.
- **Closed 17 as Done:** 10 shipped (EB-399, EB-351, EB-355, EB-380, EB-390, EB-364, EB-6, EB-34, EB-200,
  EB-377) and 7 superseded (EB-244, EB-46, EB-3, EB-31, EB-32, EB-33, EB-8; label `superseded`). Each
  comment gives the evidence.
- **Parked 4:** EB-344 and EB-352 (Joe parked VQA on 2026-12-19), EB-404 and EB-44.
- **Re-scoped EB-379:** it is now blocked by EB-402, because the files it would copy must first pass the
  EB-402 review and mover.
- **Filed EB-435:** code set in TheSansMono is not found as code.

This plan covers the local work that is left:
- five small tooling fixes;
- four extraction fixes (five tickets) that change books;
- four questions to answer by measuring;
- the next part of the book intake (EB-402 Units 6–7).

The work runs in parallel worktrees. Every change to a book is measured against one snapshot of master, after a
no-op run has shown that the snapshot can be compared with a changed extractor.

## Problem Frame

The remaining tickets are of three kinds, and each kind carries a different risk.

1. **Tooling bugs that change no book.**
   - EB-346: batch QA reads a VQA cost field that does not exist, so its cost is always 0.
   - EB-389: the header-bleed detector counts a repeated body phrase as a running header: on BERT, "AI GPT"
     found inside "OpenAI GPT", 13 times.
   - EB-357: a BookFinder dry run writes to its queue, `state.db`.
   - EB-376: placeholder metadata ("someAuthor", "someTitle") wins over a good file name.
   - EB-399 follow-up: no test checks that the module manifest exports what the module exports, so that bug can
     come back.
2. **Extraction bugs that change books.**
   - EB-144: a cover placed upside down on the page is saved upside down.
   - EB-435: code set in a face that the font list does not know is not found as code.
   - EB-363: code that is found loses its indentation.
   - EB-428: one-line notes in a row run into one paragraph.
   - EB-427: the chapter level is taken from a size used once.
3. **Questions to answer before any fix.**
   - EB-184: why two KFX files are 10 and 50 times the size of their source.
   - EB-386, EB-387 and EB-388: three findings left over from the EB-377 sweep.

The second kind is where this project loses the most time: "A fix for one book has broken 4 others multiple
times" (CLAUDE.md). So each such change is measured on 45 books before and after (35 chosen for the faults, 10
drawn at random), and Joe says yes before it merges.

## Requirements Trace

- R1. Every local ticket that is still valid has a unit, a batch and a named gate: who may merge it, and on
  what evidence.
- R2. No change that alters a book's output merges without Joe's yes. Each such pull request shows, for every
  snapshot book, the counts before and after, the headings lost and gained, and the note links lost, gained or
  moved.
- R3. Nothing here touches another session's work in progress, or the files of the EB-420 measurement
  (merged as #286; its Spark phases wait on Joe).
- R4. Each fix starts with a failing test on an invented input, plus a negative anchor: an input the fix must
  leave alone.
- R5. No paid model calls. No Spark runs, because scored runs need Joe's attestation. No writes to `F:\Books` or
  `data/book_intake/`: the random draw and the font census only read library PDFs. In `output/kindle/`, only what
  `test_pipeline` already writes there: the quick runs use a scratch `OUTPUT_DIR`, and the one full run in Unit 13
  writes its KFX there, as every full run does. The post-edit hook's quick run writes there as it always has.
- R6. Each diagnosis ends closed or re-scoped on evidence, with counts and page numbers in a Jira comment.

## Scope Boundaries

- The deferred web-service tickets, the tickets parked in the audit (EB-344, EB-352, EB-404, EB-44) and those
  parked before it (EB-433, EB-419).
- No VQA work: Joe parked it on 2026-12-19 (EB-391 comment 20933).
- No real runs of the book intake (`decide`, `approve`, a real move, undo): those are Joe's, at a console.
- No change to the OCR prompt, the Spark clearing list, or anything that starts, stops or repairs a model server.
- The files of the EB-420 bench (`tools/text_layer_bench.py`, `tools/text_layer_judge.py`,
  `tools/llm_calllog.py`, `tools/llm_targets/pins.py`, `tools/conversion_side_by_side.py`) and their tests.

### Deferred to Separate Tasks

- **Wave 2**, after the units below merge:
  - EB-402 Units 8–11 (move, undo, check), following `prompts/EB-402-stage1-phase2b-move-undo-check.md`.
  - EB-184's fix, if Unit 10 finds one and Joe accepts its cost.
  - EB-384 and EB-385, measured again after Units 7–9. EB-384: Woodworker is cleared; Enoch is still 0 of 0.
    EB-385: Versluis has 370 notes linked and 187 unlinked; Mexican Phoenix 517 linked and 1,567 unlinked.
  - Any fix that Unit 11 finds.
  - Whether a real `download --json` should fetch only the file's entries, as EB-356's comment says, rather than
    every pending row (found while planning Unit 3). Joe's decision.
- **Wave 3:**
  - EB-396: full-book candidates, json_schema output, chapter fixtures and the footnote step. Versluis still has
    0 chapters.
  - EB-417: scored Spark runs need Joe's attestation.
  - EB-381: after the EB-402 mover.
  - EB-434: after EB-420.
  - EB-379's copy: Joe's operation.
- **Joe's:**
  - EB-57: needs his Kindle Scribe.
  - EB-433: parked on my recommendation; needs his word.
  - EB-408: waits on its trigger.
  - EB-409: the Summa series.
  - EB-422: re-register the scheduled task with `Install-EbookScheduledTask -Force`, as Administrator.

## Context & Research

### Relevant Code and Patterns

The code each unit changes is listed under that unit.

The shared tools are these:
- `tools/test_pipeline.py`: `harness_env`, `extract_baseline_from_html`.
- `tools/batch_qa.py`: `_analyze_html_structure`.
- `tests/validate_against_baseline.py` and `tests/recapture_baselines.py`.
- `tools/verify-manifest.ps1`.

`tools/extract_tts_text.py` holds four units. Each works in its own place:

| Unit | Function (line on master 112411b) |
|---|---|
| 6 (EB-144) | `extract_pdf_images` (1274) |
| 7 (EB-435, EB-363) | `_MONO_FONTS`, `_is_monospace_font`, `_flush_line_group` (6684–6778); the per-line space collapse in `extract_with_pdfminer_html` (about 6322); the emission `.strip()` (about 8014) and the `<pre>` output (about 8208) in `format_paragraphs_as_html`; the double-space collapse over the finished HTML (about 14097) and its copy in remediation (about 14257) |
| 8 (EB-428) | the paragraph break in `extract_with_pdfminer_html` (6350–6393) |
| 9 (EB-427) | FIX 1 in `format_paragraphs_as_html` (about 7707–7731); `_link_inline_note_paragraphs` (12896), which `_link_endnotes` (12531) tries after Strategies 1–2 and 4 and before Strategy 3 |

One shared statement: the paragraph break at line 6385 tests size, bold, italic, centring and gap, but not the
font. If Unit 7 must break a paragraph where the font changes between code and prose, it edits the same `if`
statement as Unit 8.

Two more files are shared. Unit 7 makes the double-space counters skip text inside `<pre>`, because kept
indentation is two spaces or more: `extract_baseline_from_html` and `validate_html` in `tools/test_pipeline.py`,
and `score_segment_quality` in `tools/batch_qa.py`. Unit 1 changes `run_visual_qa_for_book` in the same
`tools/batch_qa.py`.

### The measurement kit

A snapshot extracts 45 books with a given checkout's extractor, using `--html-extraction --no-cache`
(`--epub-html` for the EPUB). The extractions run under test_pipeline's harness environment.

The books are:
- the 10 baseline books from `archive/`;
- the 8 EB-383 books from `processing/batch-2026-06-07/`;
- 17 more from both folders, chosen for notes, code, columns and odd metadata: Fruchtenbaum's Israelology,
  Hinman's First Folio, Pegis's Basic Writings, the Dead Sea Scroll Calendar, Knock's To End All Wars, Twelve
  Steps, "someAuthor - someTitle", vSphere 7.0 Configuration Maximums, Zimmerli's Ezekiel II, Block's Ezekiel
  (chapters 1–24), Kass's The Beginning of Wisdom, Bryant's Computer Systems, Ambrosius's Wilsonianism, Codex
  Magica, Astrobiology, Sarker, and Matthes's Python Crash Course;
- 10 drawn from the library with a fixed seed (text-layer PDFs, read only). The 35 were chosen for the faults
  being fixed; books unlike them are where a fix breaks something unseen.

The counts are always taken with the main tree's `test_pipeline` and `batch_qa`, so a branch and master are
counted the same way. For each book it records:
- every heading;
- h1/h2/h3 counts;
- linked and unlinked notes;
- words, lone letters, and words of 16 letters or more.

A heads-lost tool lists the headings lost and gained between two snapshots. A validation tool runs
`validate_against_baseline` on a snapshot's HTML. The kit and its HTML (book text) stay outside the repo.

The kit is the coordinator's. Four additions guard it before any branch is compared:
- **Counter hashes.** Each snapshot records the hashes of the counting code it ran with. Two snapshots are
  compared only when the hashes match; otherwise both are recounted from their stored HTML.
- **Where links point.** For each linked reference, its number and a hash of the first words of the note it
  reaches. A diff lists the links lost, gained and moved to another note. Counts alone pass a link that moved.
- **The extraction path.** Each book's `[EXTRACTION_PATH]` line and its warning and fallback lines are compared
  between two snapshots, and free commit memory is sampled during the run. A caught `MemoryError` can leave no
  trace in a log: column detection logs only the exception's text, which is empty. A book whose path or fallback
  lines differ, or that ran short of memory, is "could not assess" until it is run again.
- **A no-op calibration.** A copy of master with one dead function added is snapshotted, and every book must
  come out identical to `m0784`. This tests, on a code change, the claim in the next paragraph.

EB-429 made the extractor give the same output on every run. So one snapshot of master is the "before" for every
branch: `m0784`, taken at 0784247; the 10 random books were added with the same extractor. The commits since
then (EB-420, #286) do not touch the extractor, `test_pipeline` or `batch_qa`, so it is still valid for branches
made from 112411b. A branch made after a commit that changes the extractor needs a new master snapshot.

### Institutional Learnings

- Compare fresh `--no-cache` runs per book. Read the headings lost and the headings gained. After any heading
  change, check note links: the EB-383 F2 change gained 15 chapters and cut Versluis's links from 370 to 13.
- Write tests first, on invented pages. Then break the fix by hand once: the test must fail.
- A missing value gives "could not assess", never a 0 or None that can be compared.
- The tracked sidecars (`tests/expected_baselines.json`, `test-corpus/*.baseline.json`) change only in a pull
  request, with a note in their metadata.
- The project's post-edit hook (`tools/hooks/post-edit-test.ps1`) always tests the main tree. In a worktree its
  verdict is about master: ignore it there, and group edits to core files so it runs less often.
- Worktrees have no junctions (the 2026-04-22 data loss). Point `ARCHIVE_DIR` at the main tree's `archive/`,
  and `OUTPUT_DIR` at a scratch folder that holds an `output/kindle/` folder. Without that, test_pipeline fails
  with "PDF not found".
- Other sessions commit to master during a session: check git state before every commit and merge.
- **New today.** Another project's test run took 86 GB, until no process on the machine could start
  (`STATUS_COMMITMENT_LIMIT`). A snapshot then records "no html". Worse, an extractor that catches a
  `MemoryError` takes a fallback path, so its HTML is wrong, and the log may not say so. The kit's path check
  (above) is the test, not a search for the word `MemoryError`.

## Key Technical Decisions

- **Merge gates follow Joe's merge-autonomy rule.**
  - Units 1, 3 and 5 merge on green: full pytest, verify-manifest and the unit's own checks. Each is a
    correctness fix that changes no book.
  - Units 2, 4, 6, 7, 8, 9 and 12 wait for Joe's yes. Unit 2 changes a heuristic. Unit 4 changes the title and
    author of books with placeholder metadata, and where the filer would shelve them. Units 6 to 9 change books.
    Unit 12's prompt says so.
  - A yes covers the per-book changes Joe saw. If a rebase changes any book's result, that book goes back to him
    before the merge.
- **One pull request per ticket,** except EB-435 with EB-363. Joe can then accept one change without the others,
  and each change's effect is measured on its own.
- **EB-435 and EB-363 are one unit.** Indentation can only be measured on code that is found. The two books that
  show the bug (Python Crash Course, Pro Python) find none today.
- **EB-357: a dry run writes nothing, and lists what a real run would download.** This answers the ticket's
  product question. A real `--json` run queues the file's entries and then downloads every pending row in
  `state.db`, older rows included, up to its limit. So the dry run makes that same selection on a copy of the
  queue held in memory: its list is what a real run would fetch now, and no file under the output root changes.
  The `-Ids` path passes `--dry-run` too. A preview that changes state is a surprise, and EB-356's lesson was that
  a preview must be proved to touch nothing. That a real `--json` run also fetches older rows contradicts
  EB-356's own comment ("downloads exactly those books"); this unit leaves it as it is, and it goes to Joe.
- **EB-376 stays narrow.** Exactly "someauthor" and "sometitle", as a whole field and in any case, are treated as
  missing, in both copies of the cleaning rule (`tools/book_filer/metadata.py`, `tools/pattern_db.py`). A wider
  rule for "generic" values would be a heuristic, which needs Joe. The PR lists the other junk values it saw
  (Administrator, Word-template titles) and whether each is already caught, and every PDF in `archive/` and
  `processing/` whose title or author changes.
- **EB-427 builds the ticket's candidate, with the guard recommended to Joe on 2026-12-20:**
  - F2 (commit 5f6a017 on `fix/EB-383-f2-chapter-size`): the chapter level is the largest size that appears
    on 3 pages or more.
  - A note fallback for books whose notes stand in one block at the back. It runs only when the chapter-bounded
    Strategy 5 pass links under 20% of references and the book has such a block: note entries after the last
    chapter's text, numbered again from 1 for each chapter. Without that block it does not run, so it cannot take
    a book away from Strategy 3, which is tried after Strategy 5.
  - The guard: references are split into runs where their numbering goes down, and so are the note entries.
    The k-th run of references is paired with the k-th run of notes only when both sides have the same number of
    runs and each pair of runs ends on the same number. Otherwise the bounded result stays.

  The guard is part of the design, not an option. The greedy pass gives each reference the next unused note with
  its number (`used_notes`), so one missed reference shifts every later chapter onto the wrong notes. Versluis's
  370 links on master already come from such a pass: its chapters are h3, so no boundary stops it. A check on
  2026-12-20 found 20 restarts among their targets, some out of order: mispairs. So Unit 9's measure is links in
  their own chapter's run, not the count of 370. The first guard put to Joe ("only when the numbers run straight
  through") would refuse Versluis itself; the PR tells him this one replaces it.
- **EB-427 is built beside EB-428 and merges after it.** Both start from master. EB-428 changes the note
  paragraphs that EB-427 pairs, so Unit 9's run alignment is measured again once Unit 8 has landed.
- **Merge order of the extraction units: F when ready, then G, H, I.** F changes only images, and its PR must show
  no text change, so no later stream is measured again because of it (by EB-429, the new master snapshot equals
  `m0784`). G and H each add a clause to the paragraph break; H, landing second, resolves that conflict once. I
  goes last: it pairs the note paragraphs H changes, and its baseline re-capture is the largest.
- **The extraction merges do not split EB-420's scored text arm.** EB-420 scores false headings and linked notes
  on scans converted through the text route, exactly what Units 7–9 change, and the first record of each route is
  the one scored. Its records carry the extractor's `pipeline_hash`, but its report does not compare them. So
  before each merge of Units 7–9 the coordinator reads EB-420's records: with no scored text-arm record yet, the
  merge goes ahead and EB-420 gets a note; with some recorded and some not, the merge waits for Joe.
- **EB-144 corrects orientation only for flips and quarter turns.** The placement transform decides it. An image
  placed with a flip or a quarter turn is turned to match the page before it is saved, in its own format. An
  image placed as is keeps its raw bytes, as now. Any other transform (a skew) is saved as now and counted in
  the log.
- **EB-184 starts with today's path.** It converts Kass with today's pipeline into a scratch folder. The bloat may
  belong to a conversion path that no longer runs. Beale's source is not on disk, so its case rests on old logs,
  and the ticket closes only if both books are shown not to swell today.
- **CLAUDE.md is edited once, after the merges** (Unit 13), not in each pull request: nine branches editing one
  file would conflict.

## Open Questions

### Resolved During Planning

- **What does a dry run promise (EB-357)?** Nothing is written, and the list is what a real run would download.
  See Key Technical Decisions.
- **Does EB-427 need EB-428 first?** It is built beside it and merges after it. See Key Technical Decisions.
- **Does EB-427 need a guard?** Yes: the run pairing. See Key Technical Decisions.
- **Does EB-435 use the font's fixed-pitch flag?** No, names only. EB-430's guard (`_hidden_monospace_pages`)
  decides by name, and Tesseract's GlyphLessFont declares fixed pitch, so a flag test would make a hidden OCR
  layer code again (Phoenix 461 `<pre>`, Wilson 517). One rule serves both places.
- **Does EB-389 merge on green?** No. It changes a heuristic, so it waits for Joe.
- **Which snapshot is the "before"?** `m0784` (master 0784247). All 35 books ran clean: exit 0 and no
  `MemoryError`; the 26 that first ran while memory was exhausted were run again. The no-op calibration must still
  pass before any comparison.

### Deferred to Implementation

- **EB-389:** whether any real weld in the EB-367/370/372/374 reports starts inside a word. All 13 BERT matches
  do, so the candidate rule is a word boundary at the start of a candidate. If a real weld starts inside a word,
  another feature is needed.
- **EB-428:** which note linker serves someAuthor's notes, and how many notes per book have their number inside
  a paragraph rather than at its start. The count is the ticket's first step. Also how "type smaller than the
  body" is known at the paragraph break.
- **EB-363:** how indentation is measured: the line's left edge against the block's, in character widths of the
  code font.
- **EB-144:** what Kass's "black box" and Matthes's broken title page really are. They may be a dropped soft
  mask, the VQA round trip, or the source. Also whether PyMuPDF's transform includes the page's /Rotate.
- **EB-184:** where the size comes from.
- **EB-427:** how runs are split when a reference is missing or out of order, and which strategy gives each of
  the 45 books its links today.

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation
> specification. The implementing agent should treat it as context, not code to reproduce.*

```mermaid
flowchart TB
  S["master snapshot m0784<br/>(45 books, before)"]
  C["no-op calibration<br/>(must equal m0784)"]
  subgraph B1["Batch 1: start now"]
    U1["U1 EB-346 cost"]
    U2["U2 EB-389 detector"]
    U3["U3 EB-357 dry run"]
    U4["U4 EB-376 metadata"]
    U5["U5 export parity test"]
    U12["U12 EB-402 Units 6-7"]
    U7["U7 EB-435 + EB-363 code"]
    U8["U8 EB-428 notes"]
  end
  subgraph B2["Batch 2: when snapshot slots free up"]
    U6["U6 EB-144 images"]
    U9["U9 EB-427 chapters + notes"]
    U11["U11 EB-386/387/388"]
  end
  subgraph B3["Batch 3: when the machine is quiet"]
    U10["U10 EB-184 KFX size"]
  end
  S --> C --> U7 & U8 & U6 & U9
  U1 & U3 & U5 --> G1["merge on green"]
  U2 & U4 & U12 & U7 & U8 & U6 & U9 --> J["Joe's yes"] --> G2["merge one at a time:<br/>rebase, measure again"]
  U10 & U11 --> R["Jira: close or re-scope"]
  G1 & G2 & R --> U13["U13 integration"]
```

| Unit | Ticket | Changes a book? | Gate | Batch |
|---|---|---|---|---|
| 1 | EB-346 | no | green | 1 |
| 2 | EB-389 | no (a measurement tool) | Joe's yes | 1 |
| 3 | EB-357 | no | green | 1 |
| 4 | EB-376 | title and author of files with placeholder metadata | Joe's yes | 1 |
| 5 | EB-399 follow-up | no (a test) | green | 1 |
| 6 | EB-144 | images | Joe's yes | 2 |
| 7 | EB-435, EB-363 | code blocks | Joe's yes | 1 |
| 8 | EB-428 | notes | Joe's yes | 1 |
| 9 | EB-427 | chapters, notes | Joe's yes | 2 |
| 10 | EB-184 | no (diagnosis) | report | 3 |
| 11 | EB-386, EB-387, EB-388 | no (diagnosis) | report | 2 |
| 12 | EB-402 Units 6–7 | no | Joe's yes | 1 |
| 13 | all | n/a | coordinator | last |

Batch 2 waits on capacity, not on any result of batch 1. At most two snapshots run at once, each with two
workers, because Kindle Previewer and the extractor slow badly under load; Units 6 and 9 start when Units 7 and 8
have taken theirs. Unit 10 runs Calibre and Kindle Previewer, which are flaky under load, so it runs alone.

## Implementation Units

### Phase A: tooling fixes (no book changes)

- [x] **Unit 1: EB-346: batch QA reads the VQA cost from `token_usage`**

**Goal:** batch QA's per-book cost and batch total show what the VQA report says it cost. Today they always
show 0.

**Requirements:** R1, R4

**Dependencies:** none

**Files:**
- Modify: `tools/batch_qa.py`
- Test: `tests/test_eb346_vqa_cost.py`

**Approach:**
- One small reader takes the cost from the report's `token_usage` block: `total_estimated_cost_usd`, else the
  older `estimated_cost_usd`, else 0. Every place that reads the VQA cost uses it.
- The places that add up the per-book `api_cost_usd` do not change. They add what the reader returns.

**Execution note:** test first. The test must fail on master, because the cost reads as 0.

**Patterns to follow:**
- `tests/test_eb377_vqa_policy.py`: a fake VQA run writes `<kfx stem>_visual_qa_report.json` beside a temporary
  KFX.
- `tools/visual_qa.py`, where `token_usage` is built (`estimated_cost_usd`, `total_estimated_cost_usd`).

**Test scenarios:**
- Happy path: `token_usage.total_estimated_cost_usd` 0.42 gives a cost of 0.42.
- Happy path: only the older `estimated_cost_usd` 0.10 gives 0.10.
- Edge case: both are present (total 0.42, estimated 0.30); the total wins.
- Edge case: a local-provider report with 0.0 gives 0.0.
- Error path: no `token_usage` block gives 0, with no exception.
- Integration: a batch run whose fake VQA step reports 0.25 for each of two books gives a book cost of 0.25 and
  a batch total of 0.50.

**Verification:** the new tests fail on master and pass on the branch. The full suite and verify-manifest are
green.

---

- [x] **Unit 2: EB-389: a repeated body phrase is not a header weld**

**Goal:** the header-bleed detector stops counting a phrase that repeats in body text as a running header glued
into the text. Its true finds stay.

**Requirements:** R1, R4

**Dependencies:** none

**Files:**
- Modify: `tools/check_header_bleed.py`
- Test: `tests/test_header_bleed_detector.py`

**Approach:**
- All 13 "welds" in the BERT report (`data/batch_reports/header_bleed/BERT_Pre_Training.json`) are "AI GPT",
  matched inside "OpenAI GPT": each match starts inside a word, and `CANDIDATE_RE` has no word boundary at its
  start. The candidate fix is that a candidate must start at a word boundary.
- First check the positive set: no real weld in the EB-367/370/372/374 reports may start inside a word. If one
  does, find another feature (`_classify_glue`, `detect`, `_gate`) and say which.
- Change only that rule. Keep the anchors at zero welds: Pilgrim People, On First Principles, and Atomic Habits'
  legitimate 85-character repeated line.

**Execution note:** test first, with invented pages where "OpenAI GPT" repeats inside sentences.

**Patterns to follow:** `_make_html` and `_weld_html` in `tests/test_header_bleed_detector.py`;
`tests/test_eb374_roman_running_headers.py`.

**Test scenarios:**
- Happy path: "OpenAI GPT" inside sentences on 10 pages gives 0 welds.
- Happy path: a running header glued to the first words of each page (the EB-367/370/372/374 shapes) is still
  counted.
- Edge case: `test_mid_paragraph_is_weld` (a header in capitals in the middle of a paragraph on 8 of 50 pages)
  stays a weld, unchanged.
- Edge case: the Atomic Habits line (85 characters, legitimately repeated) gives 0 welds.
- Integration: BERT's HTML gives 0 welds, or each remaining one is shown to be real. Pilgrim People
  and On First Principles give 0. The EB-367/370/372/374 books keep their counts. If a book cannot be found, the
  result is "could not assess", not a pass.

**Verification:** the PR lists the counts per book, before and after. The tests are green. It waits for Joe.

---

- [x] **Unit 3: EB-357: a BookFinder dry run writes nothing**

**Goal:** `download --dry-run` prints what a real run would download and changes no file under the output root.
This holds on the `--json` path and on the `--ids` path, and through the PowerShell wrapper.

**Requirements:** R1, R4, R5

**Dependencies:** none

**Files:**
- Modify: `tools/book_downloader.py` (`main()`, the `--json` and `--ids` paths)
- Modify: `module/EbookAutomation.psm1` (`Invoke-EbookBookDownload`, the `ById` branch only)
- Test: `tests/test_eb357_dry_run.py`
- Test: `tests/Invoke-EbookBookDownload.Wrapper.Tests.ps1`

**Approach:**
- On `--dry-run`, branch before `BookDownloader` is built: its constructor creates the output root and
  `state.db`. Never create the output root.
- `--json`: make the real selection on a copy of the queue held in memory (the rows in `state.db`, read without
  writing, plus the file's entries queued as a real run queues them), and print it.
- `--ids`: open `state.db` read-only; if it does not exist, say that nothing is queued.
- In the wrapper's `ById` branch, pass `--dry-run` when `-DryRun` is set, as the two `--json` branches already do
  (`module/EbookAutomation.psm1`, about line 8129). The wrapper's temporary JSON lives outside the output root.
- Leave the real run's selection as it is. Count, read-only, the pending rows in the real `state.db` that past
  dry runs may have left, and report the count with the EB-356 question.

**Execution note:** test first. The tests compare every file under a temporary output root before and after the
run.

**Patterns to follow:** `tests/test_book_finder_downloader.py`; the existing Pester wrapper tests.

**Test scenarios:**
- Happy path: `download --json <file> --dry-run` with a temporary output root that does not exist prints every
  entry and exits 0. Afterwards the output root still does not exist.
- Edge case: an output root whose `state.db` holds one older pending row. After the dry run the folder is
  byte-identical, and the printed list equals the list a real run would download: the older row and the file's
  entries (downloader mocked).
- Happy path: `download --ids a,b --dry-run` lists both and writes nothing. With no `state.db`, it says nothing is
  queued and creates nothing.
- Integration (Pester): `Invoke-EbookBookDownload -Ids 'a' -DryRun` passes `--dry-run` to the tool; the call is
  mocked.
- Regression: without `--dry-run`, the `--json` path still starts a session and queues each entry (downloader
  mocked; nothing is fetched).

**Verification:** the tests are green and verify-manifest passes. No test touches `F:\Books` or the network.
The PR states the EB-356 question and the count of stale pending rows for Joe.

---

- [x] **Unit 4: EB-376: placeholder metadata gives way to the file name**

**Goal:** a PDF whose metadata says "someAuthor" / "someTitle" is named and filed from its file name, in both
the book filer and the Kindle conversion.

**Requirements:** R1, R4

**Dependencies:** none

**Files:**
- Modify: `tools/book_filer/metadata.py` (`_GARBAGE_PLACEHOLDERS`, `_clean_field`)
- Modify: `tools/pattern_db.py` (`_GARBAGE_PLACEHOLDERS`, `_GARBAGE_TITLES`, `_clean_meta_field`)
- Test: `tests/test_book_filer_metadata.py`, `tests/test_book_filer_scan.py`
- Test: `tools/test_metadata.py`

**Approach:**
- Add the two placeholders, compared as a whole field in lower case, to both copies of the rule.
- Leave other values alone.
- In the PR, list the other junk values seen in the EB-375 run (Administrator, Word-template titles, handles)
  and say whether the existing rules catch each one. Also list every PDF in `archive/` and `processing/` whose
  title or author changes, from a read-only run of `pattern_db extract-metadata --db-path <temporary db>`.

**Execution note:** test first, in both test files.

**Patterns to follow:** `_make_pdf` in `tests/test_book_filer_metadata.py`; the placeholder cases already in
`tools/test_metadata.py`.

**Test scenarios:**
- Happy path: an invented PDF with `/Author someAuthor`, `/Title someTitle` and the file name
  "Jane Roe - A Made-Up Book.pdf": the filer's `extract_metadata` gives no author or title, and the filer's scan
  (`classify_name`) names it from the file: author "Jane Roe", title "A Made-Up Book".
- Edge case: "SomeAuthor" and "SOMETITLE" are treated as placeholders.
- Edge case: "Some Title" (two words) and the lower-case real name "bell hooks" are kept.
- Integration: `pattern_db extract-metadata --db-path <temporary db>` on that PDF prints the file-name values.

**Verification:** the tests are green, on invented PDFs only. The snapshot book "someAuthor - someTitle.pdf"
cannot show the fix: its own file name carries the placeholders (a run named it from its metadata), and the HTML
title comes from the file name. It waits for Joe.

---

- [x] **Unit 5: EB-399 follow-up: the module manifest exports what the module exports**

**Goal:** a test fails if `FunctionsToExport` in the module manifest and `Export-ModuleMember` in the module
drift apart. That drift is the bug EB-399 fixed.

**Requirements:** R1, R4

**Dependencies:** none

**Files:**
- Create: `tests/test_module_export_parity.py`
- Modify: `feature-manifest.json` (add `Invoke-EbookBookSearch`, `Invoke-EbookBookDownload`,
  `Invoke-EbookBookDownloadFromList` to `exported_functions`, with their key parameters)

**Approach:**
- Read both lists as text, so the test runs without PowerShell, and compare them as sets.
- Read the feature manifest's list and require the three BookFinder functions. EB-399's own fix listed this edit;
  it was not made.
- If other exports are missing from the feature manifest, list them in the PR. Do not add them here.

**Execution note:** after the test passes, remove one name from the psd1 by hand to check that it fails. Do not
commit that change.

**Test scenarios:**
- Happy path: the two lists are equal on master, so the test passes.
- Error path: if either list cannot be found or parsed, the test fails with a clear message. An empty set never
  passes.
- Happy path: the three BookFinder names are in the feature manifest, and `tools/verify-manifest.ps1` passes.

**Verification:** the test is green, and the hand-made break makes it fail. verify-manifest is green.

### Phase B: extraction fixes (they change books; Joe says yes first)

Every pull request in this phase carries the following:
- for each of the 45 snapshot books, the counts before (`m0784`) and after, with the kit's extraction-path check;
- for every book that changed, the headings lost and gained, read in full (`validate_against_baseline` allows
  ±2 headings, so it cannot see a small change);
- for every book, the note links lost, gained and moved to another note;
- `validate_against_baseline` on the 10 baseline books;
- the full suite.

When a baseline count moves, the PR explains every book that moved. The stream re-captures the entries its own
change moves, with a note, as the last commit of its PR, after rebasing onto the previous landing:
`tests/expected_baselines.json` with `tests/recapture_baselines.py`, and a `test-corpus/*.baseline.json` sidecar
with `tools/test_pipeline.py --corpus NAME`. Merges are serial, so no two PRs edit these files at once.

- [x] **Unit 6: EB-144: a picture placed turned or flipped is saved as the page shows it**

**Goal:** an image that the page draws upside down, mirrored or turned is saved the way the page shows it. The
Fate of Empires cover comes out upright.

**Requirements:** R1, R2, R4

**Dependencies:** batch 2 (snapshot capacity)

**Files:**
- Modify: `tools/extract_tts_text.py` (`extract_pdf_images`)
- Test: `tests/test_eb144_image_orientation.py`

**Approach:**
- Look at the three books first.
  - Fate of Empires' cover is placed with a negative vertical scale (d = -584), so the saved JPEG and the KFX
    are upside down.
  - For Kass (The Beginning of Wisdom: a "black box") and Matthes (Python Crash Course: a title page broken into
    letters), find out what the extracted image and the KFX show. The cause may be a dropped soft mask, the VQA
    round trip, or the source.
  - Fix in this unit only what comes from extraction. If Kass's or Matthes's fault does not, record what it is in
    the ticket and stop there.
- On an invented upright placement, confirm the sign convention of the transform PyMuPDF reports.
- For each saved image, take the placement transform from PyMuPDF's image info, which the file already uses.
  - A flip or a quarter turn: turn the pixels to match, and save in the same format at high quality.
  - The identity: keep the raw bytes, as now.
  - Anything else: save as now, and count it in the log.
- When one image is placed several times, it keeps the orientation of its first placement, and the log counts
  the rest.

**Execution note:** test first, on invented pages built with PyMuPDF. Prove from the call site that the
transform reaching the save is the page's.

**Patterns to follow:** `scan`, `picture` and `insert_image` in `tests/test_ocr_layout_conversion.py`;
`_small_image_places` and the existing `get_image_info` use in `tools/extract_tts_text.py`.

**Test scenarios:**
- Happy path: an image with a red top-left corner, placed flipped vertically. The saved image has red in the
  corner where the page shows it.
- Happy path: placements turned 90°, 180° and 270° are each saved as shown.
- Happy path: a placement mirrored left to right is saved as shown.
- Edge case: an identity placement gives the same bytes as master.
- Edge case: a skewed placement is saved as now, and the log counts one.
- Edge case: one image placed twice, upright and flipped, is saved once, upright as first placed, and the log
  counts it.
- Edge case: an upright placement on a page with /Rotate 90. The test pins whether the transform includes the
  page's rotation, and the PR says what the saved image shows.
- Integration: Fate of Empires' cover is upright among the extracted images. On all 45 snapshot books the text
  counts do not change. A hash of every saved image, before and after, lists each image that changed with its
  placement transform: only images placed with a flip or turn differ.

**Verification:** the tests are green. The PR shows the Fate cover before and after, the per-book image
changes, and no text change, so the streams after it need not be measured again. It waits for Joe.

---

- [x] **Unit 7: EB-435 and EB-363: code is found in any monospaced face and keeps its indentation**

**Goal:** lines set in a monospaced face become code (`<pre>`), whatever the face is called, and keep their
leading indentation and inner spacing. A scan's hidden OCR layer (EB-430) is still not code.

**Requirements:** R1, R2, R4

**Dependencies:** none (batch 1)

**Files:**
- Modify: `tools/extract_tts_text.py` (`_MONO_FONTS` / `_is_monospace_font`, `_flush_line_group`; the per-line
  space collapse in `extract_with_pdfminer_html`; the emission strip and the `<pre>` output in
  `format_paragraphs_as_html`; the double-space collapse over the finished HTML and its copy in remediation; the
  paragraph break in `extract_with_pdfminer_html` only if measured)
- Modify: `tools/test_pipeline.py` (`extract_baseline_from_html`, `validate_html`) and `tools/batch_qa.py`
  (`score_segment_quality`): text inside `<pre>` is not counted for double spaces
- Create: `tests/test_eb435_code_blocks.py`
- Test: `tests/test_eb348_monospace_detection.py`, `tests/test_eb430_hidden_monospace.py` (must still pass)

**Approach:**
- **The counters first, as their own commit.** Kept indentation is two spaces or more, and the double-space
  counters would count it as a defect, so they stop counting text inside `<pre>`. Master has no double spaces
  inside `<pre>`, so no count on `m0784` moves.
- **Detection, by name only.** Match "mono" as a part of the face name. Keep the "monotype" exclusion, and add
  any other "mono" word that is not monospaced (display faces such as Monoton and Monofett). EB-348 removed a bare
  "mono" because it matched Monotype foundry fonts. The evidence that overrides it is a census of every font name
  in the library (PyMuPDF, read only), listing each name the new rule adds; each is checked. The fixed-pitch flag
  is not used: EB-430's guard decides by name (see Open Questions).
- **A paragraph is code only when all its lines are.** Today `_flush_line_group` decides from the first line's
  font alone. A line's font is its dominant font, so a code line with one glyph in another face stays code.
- **The break, only if measured.** If code that follows prose without a big gap runs into the prose paragraph,
  add a break where the monospace mark changes between two lines, as its own clause and its own commit. Unit 8
  changes the same `if` statement.
- **Indentation (EB-363).** For a code paragraph, keep each line's leading indentation, measured from its left
  edge against the block's in widths of the code font's characters. Keep the inner runs of spaces through every
  step that collapses spaces today. Prose is cleaned as now.

**Execution note:** test first, on invented pages set in an invented "TheSansMono-like" name and in Courier.

**Patterns to follow:** `tests/test_eb348_monospace_detection.py`; `tests/test_eb430_hidden_monospace.py`;
`_write_pdf` in `tests/test_eb429_line_order.py`.

**Test scenarios:**
- Happy path: a listing set in a font named "ABCDEF+TheSansMono-SemiLight" becomes one `<pre>` block.
- Happy path: lines indented 0, 4 and 8 characters keep 0, 4 and 8 leading spaces in the `<pre>`.
- Happy path: "x  =  1" (two spaces) keeps its spacing in code. The same text set in a proportional font is
  cleaned to "x = 1".
- Edge case: "Monotype Corsiva", "MonotypeSorts" and "Monoton" are not code. "SourceCodePro" and "Courier" still
  are.
- Edge case: a prose line holding one inline code word, in mixed fonts, stays prose.
- Edge case: a code line that follows a prose line with normal line spacing starts its own paragraph.
- Edge case: hidden monospaced text (render mode 3) on a scan page is not code (EB-430).
- Edge case: hidden text in a font that declares fixed pitch but has no "mono" or "courier" in its name is not
  code.
- Edge case: a code line carrying one glyph in another face stays code.
- Edge case: a code line that begins "1." is not linked as a note, and a code block is never a heading.
- Integration (end to end): an invented code PDF run through the extractor with `--html-extraction` keeps its
  indentation in the final HTML, so no later step collapses it.
- Integration: after the change, Python Crash Course has `<pre>` blocks with their indentation (0 `<pre>` on
  master), and so does Pro Python System Administration (in `archive/`). Python in Easy Steps, a baseline book,
  also has 0 on master; if it gains code blocks, its baseline entry is re-captured in this PR. On the 45 books,
  the PR lists every book whose `<pre>` count, paragraph count, headings or note links changed, with the reason.

**Verification:** the tests are green, and the code books show real code. Every other change on the 45 books is
explained. It waits for Joe.

---

- [x] **Unit 8: EB-428: one-line notes in a row are separate paragraphs**

**Goal:** a notes section set with a hanging indent gives one paragraph per note, so every note number starts a
paragraph and can be linked.

**Requirements:** R1, R2, R4

**Dependencies:** none (batch 1)

**Files:**
- Modify: `tools/extract_tts_text.py` (the paragraph break in `extract_with_pdfminer_html`)
- Create: `tests/test_eb428_note_entries.py`

**Approach:**
- **Count first (the ticket's first step).** For each of the 45 books, count the notes whose number sits inside
  a paragraph rather than at its start. Also find which linker serves the notes of "someAuthor - someTitle.pdf".
  It is the known case: under EB-382 D3 its links went from 719 to 710 and its unlinked notes from 0 to 9 (the
  ticket counts four notes run together); master has 710 and 9.
- **The ticket's rule, in note contexts only.** At a note line (in the footnote zone, the bottom 15% of the page,
  or set in type smaller than the body), start a new paragraph when three things hold:
  - it begins at the outdent of a hanging indent, or at the left edge of the notes;
  - it begins with the next note number;
  - the line before it ends short of the text width.

  Numbered lines in body type are never split, so a numbered list in the text is unchanged.
- **The break.** Add the rule as its own clause in the break test. Unit 7 may add a clause to the same statement.

**Execution note:** test first, with invented notes pages.

**Patterns to follow:** `_write_pdf` and `_paragraphs` in `tests/test_eb429_line_order.py`.

**Test scenarios:**
- Happy path: "1. Short note." and "2. Another short note.", set smaller than the body, both at the left edge,
  with normal spacing, give two paragraphs.
- Happy path: "3. A long note …" whose second line is indented, then "4. Next.", gives two paragraphs. The
  indented line stays with note 3.
- Happy path: the same shape in the footnote zone splits the same way.
- Edge case: a body line beginning "1984 was …" at the left edge after a full-width line is not split. 1984 is
  not the next note number.
- Edge case: a run of short numbered steps in body type ("1. Open the file.", "2. Save it.") is unchanged.
- Edge case: an ordinary paragraph with a first-line indent is unchanged.
- Integration: someAuthor links its 9 unlinked notes. Mexico keeps 593 linked notes and Dionysius 468. For all
  45 books, the PR gives linked, unlinked and moved notes, paragraphs, and `<p>N.` paragraphs, before and after.

**Verification:** the tests are green. No link is lost or moved without a reason read in the HTML, and every gain
is explained. It waits for Joe.

---

- [x] **Unit 9: EB-427: the chapter level is a size used on several pages, and back-of-book notes keep their
  links**

**Goal:** Versluis converts with its chapters, and each of its note links lands in its own chapter's run. No
book's notes link across chapters where they did not before.

**Requirements:** R1, R2, R4

**Dependencies:** batch 2 (snapshot capacity). Built beside Unit 8, and measured again after Unit 8 lands; see
Key Technical Decisions.

**Files:**
- Modify: `tools/extract_tts_text.py` (FIX 1 in `format_paragraphs_as_html`; `_link_inline_note_paragraphs`)
- Test: `tests/test_eb383_chapter_detection.py` (F2's four tests, from commit 5f6a017)
- Create: `tests/test_eb427_note_runs.py`
- Modify: `tests/expected_baselines.json` and any `test-corpus/*.baseline.json` that the change moves,
  re-captured as the PR's last commit (see Phase B)

**Approach:**
- Cherry-pick F2 (5f6a017) onto a branch from master. Its test hunk conflicts with the EB-426 tests in the same
  file: keep both blocks. F2 was cut from an older master (a73dfdf), before nine extractor commits, so its
  recorded outcomes (Versluis 15 h1; Return of the Gods gains Notes and About the Author; Genesis gains chapters 11
  and 13) are a guide to re-derive from `m0784`, not targets.
- First record, for each of the 45 books, which strategy gives it its links today and how many `<p>N.`
  paragraphs it has.
- In Strategy 5, add the fallback and the run-pairing guard (see Key Technical Decisions).
- On Versluis, check every link: the chapter of the reference against the run of the note it reaches.

**Execution note:** test first. Write the ticket's two tests and the guard's tests before any code.

**Patterns to follow:** `tests/test_eb383_chapter_detection.py`; the ticket's own measurements (18 books).

**Test scenarios:**
- Happy path: F2's four tests: a one-page ornament, a size on 2 pages only, the largest size on 3 pages, and no
  recurring size.
- Happy path: a book with 3 chapters, notes numbered from 1 in each chapter, and one notes block at the back.
  Every reference links, each to its own chapter's run.
- Edge case: the same book with one chapter's reference "1" missing. The runs still match, so every link lands
  in its own run.
- Edge case: the same book with one chapter's notes missing from the back block. The runs do not match, so the
  bounded result stays and nothing links into another chapter's run.
- Edge case: a book with notes inside each chapter (Mexico's shape) links nothing across chapters. The bounded
  pass links 20% or more, so the fallback does not run.
- Edge case: an invented book with exponent superscripts and numbered steps but no notes. It has no notes block,
  so the fallback does not run and nothing links.
- Edge case: a per-page footnote book that Strategy 3 links today keeps exactly its links.
- Integration:
  - Versluis: its chapters found, and every link in its own chapter's run (0 into another run). The linked count
    is reported beside master's 370, which include mispairs; it need not reach 370.
  - Return of the Gods and Genesis (Barton): their heading changes are read and explained.
  - Mexico keeps 593.
  - For every book, the strategy that links its notes, before and after. Every other change is explained.
  - The baselines that move are re-captured in this PR, last.

**Verification:** the tests are green, the 45-book table is in the PR, the baseline shifts are explained, and the
PR says that this guard replaces the one first put to Joe. It waits for Joe.

### Phase C: diagnoses

- [x] **Unit 10: EB-184: why two KFX files are 10 and 50 times their source**

**Goal:** know where the size comes from. Then close the ticket or re-scope it with a fix to put to Joe.

**Requirements:** R1, R5, R6

**Dependencies:** batch 3, when the machine is quiet

**Files:** none in the repo. Outputs go to a scratch folder, never `output/kindle/`.

**Approach:**
1. Find out how the two big files were made, from their logs if they still exist: Beale, a 101 MB PDF giving a
   1,055 MB KFX; Kass (The Beginning of Wisdom), 15 MB giving 782 MB. Did they go through the HTML path or the
   PDF directly? Beale's source is not on disk, so its case rests on these logs.
2. Check Kass's route with `tools/classify_source.py`. Convert it with today's master into a scratch folder
   (`-OutputDir`), with `-NoAutoOcr` and `-NoTextCheck`, one conversion at a time. Measure what Calibre is given
   (the HTML and its images folder), then the AZW3, then the KFX. If Kass routes to `ocr`, say so: production
   would read it whole on the Spark, which this unit does not run, so this measures the text route.
3. If it still swells, change one thing at a time to find the step that multiplies the size: images (count, size,
   format), embedded fonts (`--embed-all-fonts` on its own, as SCRUM-285 advised), and page images.
4. Report: sizes at each step, the cause, and a candidate fix with its cost to quality.

**Test expectation:** none. This is a diagnosis; any fix is Wave 2.

**Verification:** a Jira comment on EB-184 with the sizes and the verdict. The ticket closes only if both books
are shown not to swell on today's path. Otherwise, Beale's case included, it is re-scoped with the cause and what
is still unknown.

---

- [ ] **Unit 11: EB-386, EB-387, EB-388: the sweep's leftovers, settled by evidence**

**Goal:** a verdict for each finding: a pipeline bug (re-scoped with a failing-test sketch, for Wave 2) or the
source (closed).

**Requirements:** R1, R6

**Dependencies:** batch 2

**Files:** none in the repo. Evidence stays in scratch; Jira gets counts and page numbers.

**Approach:**
- **EB-386 (Mexico, 22 ligature splits; threshold 20).** List each split and check the PDF's own text layer at
  that place. A split that is in the source is source fidelity; a split the pipeline makes is a missed
  normalization. Ligature fixes can break note linking (CLAUDE.md), so any fix waits for Wave 2.
- **EB-387 (mixed layouts at 30–59% column confidence, ImageNet at 0.4).** Read the HTML extraction of 3–5
  two-column pages of each book. Columns that are interleaved make it a routing bug. A clean read makes the
  finding informational.
- **EB-388 (Hinman, 35 double spaces).** Check each double space in Hinman's HTML against the PDF's own text
  layer at that place, as for EB-386: one in the source is source fidelity, one the pipeline makes is a bug. Also
  count runs of two spaces in body text, outside `<pre>`, across the 45 snapshot books. Close it as source
  fidelity only on the text-layer evidence; otherwise re-scope it with the books and counts.

**Test expectation:** none. This is a diagnosis.

**Verification:** each of the three tickets ends closed or re-scoped, with its evidence in a comment.

### Phase D: book intake

- [x] **Unit 12: EB-402 Units 6–7: record Joe's decisions, and a rename that cannot overwrite**

**Goal:** as in `prompts/EB-402-stage1-phase2a-decisions.md`.
- Unit 7 adds a strict mode to `move.py`, which nothing calls yet.
- Unit 6 adds `decide` and `approve`. They record decisions and move nothing.

**Requirements:** R1, R5

**Dependencies:** none (batch 1)

**Files:** as in the prompt:
- `tools/book_filer/move.py`, `tests/test_book_filer_move.py`;
- `tools/book_filer/intake_decide.py` (new);
- `tools/book_filer/intake_state.py`, `tools/book_intake.py`;
- `tests/test_book_filer_intake_decide.py`.

**Approach:** follow the prompt exactly. Unit 7 comes first. Each unit is one commit, with the full suite after
it.
- No real `decide` or `approve` runs.
- Nothing under `data/book_intake/` or the library is opened.
- The defaults of `plan_move` and `execute_move` do not change.

**Test scenarios:** as listed in the prompt and under Unit 6 and Unit 7 of the EB-402 plan.

**Verification:** the suite is as green as its baseline. The PR is reviewed with `ce:review`. It waits for Joe.

### Phase E: integration

- [ ] **Unit 13: merge, check master, record**

**Goal:** the merged changes work together on master, and the record (Jira, CLAUDE.md, docs/solutions) says
what changed.

**Requirements:** R1, R2, R6

**Dependencies:** each merge as it comes; the final checks after the last one

**Files:**
- Modify: `CLAUDE.md` (one note per merged change, in one commit after the merges)
- Create: `docs/solutions/` entry (ce:compound)

**Approach:**
1. Merge the green tooling PRs (Units 1, 3 and 5) as they come. Each is rebased if master moved, and checked
   again.
2. Merge the PRs that wait for Joe after his yes. The extraction PRs go one at a time: Unit 6 when ready, then
   7, 8 and 9 (see Key Technical Decisions). After each landing, the next PR is rebased and measured again
   against a new master snapshot; a book whose result differs from what Joe approved goes back to him first.
   Before each of Units 7–9, read EB-420's scored text-arm records. Run `test_pipeline --quick` on master after
   each merge.
3. After the last merge, run once:
   - a snapshot of the final master against `m0784`, with each change traced to one unit (the EB-382 pattern);
   - the full `test_pipeline` (with KFX);
   - `validate_against_baseline` 10/10;
   - the full suite;
   - verify-manifest.
4. Jira: Done, with the PR and the numbers, for each merged ticket. The diagnoses are closed or re-scoped. A
   comment on EB-420 proposes that its report refuse scored text records made with different extractors
   (`pipeline_hash`).
5. Clean up: remove each merged worktree and delete its branch, from the main tree.

**Test expectation:** none. The checks above are the verification.

**Verification:** master is green on all four checks. Every ticket in this plan is Done, waiting for Joe, or
re-scoped with evidence.

## Parallelization Map

**Stream count:** 12 parallel-eligible streams (A–L), run in three batches. Unit 13 is the coordinator's.

| Stream | Worktree branch | Files touched (proposed) | Depends on | Merge order | Intent summary |
|---|---|---|---|---|---|
| A | fix/EB-346-vqa-cost | tools/batch_qa.py, tests/test_eb346_vqa_cost.py | none | any (green) | Batch QA's book cost and batch total equal the cost in the VQA report's token_usage, not 0 |
| B | fix/EB-389-body-phrase-not-weld | tools/check_header_bleed.py, tests/test_header_bleed_detector.py | none | after Joe's yes | A candidate that starts inside a word (AI GPT in OpenAI GPT) is not a weld; real welds and the zero-weld anchors are unchanged |
| C | fix/EB-357-dry-run-writes-nothing | tools/book_downloader.py, module/EbookAutomation.psm1, tests/test_eb357_dry_run.py, tests/Invoke-EbookBookDownload.Wrapper.Tests.ps1 | none | any (green) | A dry run on the json and ids paths, and through the wrapper, lists what a real run would download and leaves every file under the output root as it was |
| D | fix/EB-376-placeholder-metadata | tools/book_filer/metadata.py, tools/pattern_db.py, tests/test_book_filer_metadata.py, tests/test_book_filer_scan.py, tools/test_metadata.py | none | after Joe's yes | someAuthor/someTitle metadata is treated as missing in both copies, so the file name gives author and title |
| E | test/EB-399-export-parity | tests/test_module_export_parity.py, feature-manifest.json | none | any (green) | A test fails when the psd1 export list and the psm1 export list differ; the feature manifest lists the three BookFinder functions |
| F | fix/EB-144-image-orientation | tools/extract_tts_text.py, tests/test_eb144_image_orientation.py | batch 2 (capacity) | when ready (no text change) | Images placed flipped or turned are saved as the page shows them; Fate's cover is upright; no text count changes |
| G | fix/EB-435-code-blocks | tools/extract_tts_text.py, tools/test_pipeline.py, tools/batch_qa.py, tests/test_eb435_code_blocks.py, tests/test_eb348_monospace_detection.py, tests/expected_baselines.json, test-corpus/*.baseline.json | none | 1st of G, H, I | Monospaced faces of any name give code blocks that keep their indentation; hidden OCR layers stay prose |
| H | fix/EB-428-note-entries | tools/extract_tts_text.py, tests/test_eb428_note_entries.py, tests/expected_baselines.json, test-corpus/*.baseline.json | none | 2nd of G, H, I | One-line notes set with a hanging indent are one paragraph each, so each number can be linked |
| I | fix/EB-427-chapter-size-notes | tools/extract_tts_text.py, tests/test_eb383_chapter_detection.py, tests/test_eb427_note_runs.py, tests/expected_baselines.json, test-corpus/*.baseline.json | batch 2 (capacity); measured again after H lands | 3rd of G, H, I | Versluis keeps its chapters and every note link lands in its own chapter's run; the fallback runs only on a back-of-book notes block whose runs match |
| J | none (diagnosis) | none | batch 3 | n/a | The step that makes Beale and Kass swell is found, or shown to be gone on today's path |
| K | none (diagnosis) | none | batch 2 | n/a | EB-386, EB-387 and EB-388 each get a verdict from evidence |
| L | feat/EB-402-intake-phase2a | tools/book_filer/move.py, tests/test_book_filer_move.py, tools/book_filer/intake_decide.py, tools/book_filer/intake_state.py, tools/book_intake.py, tests/test_book_filer_intake_decide.py | none | after Joe's yes | decide and approve record decisions and move nothing; move.py gains a strict mode that cannot overwrite |

**Shared interfaces (frozen before spawn):**
- The kit, which is the coordinator's: the snapshot `m0784`, the random draw, the no-op calibration, and the
  tools for counter hashes, link targets and extraction paths. Streams keep their own tools in their own scratch
  folders.
- The counting functions (`extract_baseline_from_html`, `validate_html`, `score_segment_quality`,
  `_analyze_html_structure`). Only stream G changes them, in one commit, so that text inside `<pre>` is not
  counted for double spaces; no count on `m0784` moves. Stream A changes `run_visual_qa_for_book`, not a
  counter. Snapshots counted with different counting code are recounted before they are compared.
- The baseline files: each extraction stream re-captures only the entries its own change moves, last in its PR,
  after rebasing onto the previous landing.
- The paragraph dict made by `_flush_line_group` keeps its keys. Stream G may add keys but may not rename or
  remove any.

**Pre-spawn overlap check:**
- F, G, H and I all touch `tools/extract_tts_text.py`, in different functions (see Context & Research). The one
  shared statement is the paragraph break at line 6385. G adds to it only if its measurement shows the need, and
  H adds one clause. H, merged after G, resolves the conflict and is measured again.
- A and G both touch `tools/batch_qa.py`: A in `run_visual_qa_for_book`, G in `score_segment_quality`.
- G, H and I may each re-capture baseline entries; their merges are serial.
- No other file is in two streams.

**Runtime overlap check:**
- After each stream's checkpoint commit, `git diff origin/master...HEAD --name-only` on its branch is compared
  with the row above and with the other streams' committed paths.
- A file outside the row is a drift signal. The coordinator asks why before the stream goes on.

**Return Contract:**
- Streams A–I and L end their last message with the INFRA-216 return contract: a fenced JSON block following
  `configs/global/schemas/return-contract-schema.json` in ClaudeInfra. The coordinator opens or checks the PR,
  and fills in `PR_url` when the stream did not open one.
- Streams J and K end with a findings report instead, because they have no branch.

**Merge gate:**
- Streams A, C and E merge on green, in any order.
- Streams B, D and L merge after Joe's yes.
- Streams F, G, H and I merge after Joe's yes, one at a time: F whenever ready, if its PR shows no text change;
  then G, H and I, in that order. Between landings: rebase the next stream, take a new master snapshot, measure
  the stream again, and run `test_pipeline --quick` on master. A book whose result differs from what Joe
  approved goes back to him before the merge.
- Before G, H or I merges, the coordinator reads EB-420's scored text-arm records (see Key Technical Decisions).

**Checkpoint commit (meaningful first commit) definition:** the first commit that does both of these:
- changes a production file named in the stream's row;
- carries a test that fails without the change and passes with it.

A test alone, or a scaffold, does not count.

## System-Wide Impact

- **Interaction graph:**
  - Units 6–9 change the HTML that every later step reads: the heading levels, the TOC, the note linkers,
    Calibre, and the text check.
  - Unit 4 changes the title and author that `Convert-ToKindle` and the book filer read from `pattern_db`.
  - Unit 3 changes the BookFinder wrapper that the module exports.
  - Units 7–9 change what EB-420's text arm measures: false headings and linked notes.
- **Error propagation:** none of the fixes adds a new failure that stops a conversion. Unit 6 logs the
  placements it cannot turn and saves the image as now.
- **State lifecycle risks:**
  - Unit 3 removes writes from the dry run. The real run's selection does not change.
  - Unit 4 changes where the book filer would file a book with placeholder metadata. Files already shelved are not
    moved: the filer's apply has already run.
- **API surface parity:**
  - The metadata rule has two copies (Unit 4), and both change.
  - The dry-run promise holds on the json, the ids and the PowerShell paths (Unit 3).
  - The monospace rule has two users, `_flush_line_group` and EB-430's `_hidden_monospace_pages`; both keep one
    definition, by name (Unit 7).
- **Integration coverage:**
  - Unit tests on invented pages cannot show how the extraction units interact. The per-book snapshot does, and
    the measurement after each merge does.
- **Unchanged invariants:**
  - The extractor still gives the same output on every run (EB-429).
  - Hidden OCR text is still not code (EB-430).
  - Mexico's notes still do not link across chapters (EB-179, EB-211).
  - `plan_move` and `execute_move` keep their defaults (EB-402).

## Risks & Dependencies

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Another workload exhausts memory again (seen today: 86 GB) and a snapshot runs a fallback path | Medium | High (wrong "before"/"after") | The kit's path check: each book's extraction path and fallback lines against the other snapshot, and free memory sampled during the run; a book that differs or ran short is run again. A caught `MemoryError` can leave no word in the log |
| Two extraction branches conflict in `extract_tts_text.py` | High for G and H | Low | Separate clauses; merge one at a time; rebase and measure again |
| An extraction fix helps one book and breaks others | Medium | High | 45-book before/after (10 drawn at random), headings lost and gained, links lost, gained and moved; Joe's yes |
| The one-snapshot premise fails on a code change | Low | High | The no-op calibration must equal `m0784` before any branch is compared |
| A rebase changes a book's result after Joe's yes | Medium | Medium | Compare the new per-book result with the approved one; any difference goes back to Joe |
| A merge lands between EB-420's scored text-arm runs and splits them across two extractors | Medium | High (EB-420's verdict mixes two pipelines) | Read EB-420's records before each merge of Units 7–9; when its text arm is half recorded, hold and ask Joe |
| Parallel test runs collide on shared temp paths and fail tests unrelated to the change | Low | Medium | Run a failing unrelated test again on its own before investigating; report it, do not "fix" it |
| The post-edit hook runs the main tree's quick test after every core-file edit | Certain | Load only | Group edits; ignore its verdict in a worktree |
| Kindle Previewer hangs under load (EB-423) | Medium | Medium | Unit 10 runs alone, one conversion at a time, with a time limit |
| An anchor book for EB-389 cannot be found | Low | Medium | "Could not assess", never a pass |
| Concurrent committers move master during a merge | Medium | Low | Fetch and check `git status` before every commit and merge |

## Documentation / Operational Notes

- CLAUDE.md gets one short note per merged change, in the project's plain style, in one commit after the merges
  (Unit 13).
- A `docs/solutions/` entry records what this round teaches. Two candidates:
  - one master snapshot as the "before" for parallel extraction branches, checked by a no-op calibration;
  - the memory-starvation trap in snapshots, and why a search of the logs for `MemoryError` does not find it.
- Merge with `gh pr merge` from the main tree, not from inside a worktree, which aborts. If `git push` gives 403,
  clear `GITHUB_TOKEN` for the push.
- Worktrees live under `.worktrees/` and are made from `origin/master`, after checking that local master is not
  ahead.

## Sources & References

- Jira: the tickets named above, and the audit comments of 2026-12-21.
- Prior work:
  - EB-383 F2: branch `fix/EB-383-f2-chapter-size`, commit 5f6a017.
  - EB-348: #168.
  - EB-430: #284.
  - EB-429: #285.
  - EB-420: #286.
- Prompts: `prompts/EB-402-stage1-phase2a-decisions.md`, `prompts/EB-402-stage1-phase2b-move-undo-check.md`.
- Plans: `docs/plans/2026-12-19-001-feat-eb394-route-scans-to-whole-book-ocr-plan.md` (form);
  `docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md` (the work beside this one).
