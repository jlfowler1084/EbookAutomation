---
title: "feat: EB-420 measure text-layer conversion against whole-book OCR on scans that carry an OCR layer"
type: feat
status: completed
date: 2026-12-21
ticket: EB-420
---

# feat: EB-420 measure text-layer conversion against whole-book OCR on scans that carry an OCR layer

**Closed on 2026-12-23.** Result: could not assess by the frozen rules, so automatic routing stays as it is
(`data/batch_reports/eb420-text-layer/conclusion.md`). Departures from this plan are in `deviations.md` beside it. Lessons:
`docs/solutions/best-practices/a-frozen-measurement-still-needs-eyes-on-what-it-does-not-count-2026-12-23.md`.

## Overview

EB-394 sends a PDF with no text layer to whole-book OCR on the Spark. A scan that carries someone else's OCR text
layer has plenty of characters, so it routes `text`, even when that layer is bad. This plan measures, on eight such
books, whether reading the book whole on the Spark gives a better Kindle book than converting its text layer. Five
of the books were picked for known faults; three are controls. It also reports what each candidate signal, read from
the PDF before conversion, says about them.

The plan builds one measuring tool, freezes its pass marks before any scored run, runs both routes on every book, and
ends with a recommendation for Joe. It does not change routing. A routing change, if the numbers support one, is a
separate ticket and Joe's decision, because it costs about 12 s of Spark time a page.

## Problem Frame

Two things go wrong on the text route of a scan with an OCR layer:

- **Text.** The layer is only as good as the OCR that made it. A1 (Monumental, 1876) has a render-verified corrupt
  layer (VQA 12). A6 (Zeitgeist) showed letter runs and `(cid:N)` codes in VQA.
- **Structure.** The layer's font and line sizes come from the scan, not the type, so the extractor splits paragraphs
  and makes headings of their first lines (EB-434: csapp 855 false headings, Wilson 294). It also finds no real
  chapters: Wilson, Origen and B5 (Mexican Phoenix) have no `h1` or `h2`.

Whole-book OCR on the Spark builds the book from the page images (`ocr_page_layout`: headings from the printed
contents, notes linked both ways), but it costs about 12 s a page, and it has its own faults (misread words,
`broken_off_pages`, `picture_pages`).

### What was seen while planning (not scored)

These were quick looks on sampled pages, recorded so the census (Unit 2) can confirm or overturn them.

| Books | Invisible share of characters (25 pages) | What they are |
|---|---|---|
| A1, A2, A4, A6, B5, Wilson, Origen | 1.00 | every bench scan with a text layer |
| B1, B2, B3, B4, B6 | 0.00 | books made digitally (B2 too) |

- **The EB-394 signals record** (`data/batch_reports/eb394-routing/signals-20261219.json`):
  - 26 of the 63 bench and archive PDFs carry an invisible layer, and `score_text_layer_quality` gives all of them
    88 to 100.
  - Its sampled-page share is 0.89 for ARC34, the Genesis (Barton) baseline book.
  - ARC27 and ARC42 are fully invisible, but the classifier calls them `digital_native`.

  So "without a miss" holds on the bench books only. The census checks the edges.
- **The ticket's three signals did not separate A1 from the good books on 12 sampled pages read by pdfminer:**
  - `(cid:N)` per 1,000 words: 0 on every scan, 26.4 on B6 and 2.3 on B4 (both good, digital).
  - Runs of four or more of one letter: none on the sampled pages. On whole books, A6 has 3 in 380 pages and A1 has 26
    in 498.
  - Common-word share: 0.43 to 0.55 on the scans, 0.34 to 0.53 on the good books.
- **The two signals answer different questions.** The invisible share tells a scan's OCR layer from a digital book's
  text, but it says nothing about whether that layer is good. The measurement has to say whether that matters, which
  is what the controls are for.

## Requirements Trace

- R1. A verdict for each scored book, judged by marks frozen before any scored run. The scored books are:
  - **five problem books:** A4, A6, B5 (Mexican Phoenix), Wilson and Origen;
  - **three controls:** Genesis (Barton), a known-acceptable scan with an invisible layer, and two drawn by seed.

  A1 is the smoke book. Its verdict is reported apart and counts toward nothing (D10).
- R2. Measures, the same for both routes:
  - wrong words against a transcription of the scan made before either route is seen;
  - chapters found and false headings against the printed contents;
  - linked notes;
  - text-check claims (`tools/text_check_book.py`) and unanswered pages;
  - debris counts;
  - for the OCR route, the `ocr_layout` counts.
- R3. The candidate signals, reported as raw values beside each book's verdict. They are:
  - the invisible share, S0 (added by this plan);
  - `(cid:N)` density, S1;
  - repeated-letter runs, S2;
  - common-word share, S3.

  `score_text_layer_quality` is not a candidate. No threshold is fitted in this ticket (D6).
- R4. Pre-registration (the EB-366 discipline):
  - the set file is committed before any scored run, with the books, their sha256, the pass marks, the reference
    contents, the passages and their sealed transcriptions;
  - the judging code's digest is frozen after the smoke run;
  - a failed route is `could_not_assess`, never a value;
  - departures go in `deviations.md`.
- R5. Local only:
  - no paid provider, and the Spark only through its EB-407 checks;
  - no book text in tracked files or Jira: counts, page numbers and digests only.
- R6. The result is one recommendation class from an ordered list (Pass Marks), with the Spark hours for each
  converted invisible-layer book and over the library.

## Scope Boundaries

- No change to routing (`Get-EbookSourceRoute`, `tools/classify_source.py`), to the OCR prompt, to
  `ocr_page_layout` rules or to the text extractor.
- No EB-434 fix. The text route is measured as it is today, false headings included. The report keeps accuracy and
  the three structure measures apart, so the reader can see what an EB-434 fix could close: false headings, not
  missing chapters.
- No new Spark build is cleared, and nothing is added to `llm.targets.spark.cleared_for`.
- **Not measured,** and any later routing rule must name them as outside its evidence:
  - early type such as A2 (First Folio, 968 pages);
  - non-Latin scripts;
  - books over 600 pages among the controls.

  The census still counts them.

### Deferred to Separate Tasks

- **The Tier 2 routing change,** if the report recommends one: a new ticket, after Joe decides on the Spark-hours
  cost.
- **EB-434** (false headings on the text route of an invisible layer): its scope is decided from this report.
- **A layer-quality signal,** if OCR helps only bad layers. A rule fitted after these results is judged on a fresh
  draw of invisible-layer scans (EB-366), in its own ticket.
- **An interim S0 hint, if OCR helps only bad layers:** the route line notes an invisible layer and the Spark hours
  that `-UseOCR -OcrTarget spark` would cost, without routing. Joe chooses per book.
- **Cheaper middle routes,** if OCR's gain sits on a few pages or only on structure:
  - page remediation (`-OcrPages`);
  - OCR of the contents pages only.

## Context & Research

### Relevant Code and Patterns

- `tools/qa_bench.py` (EB-411) is the template for pre-registration:
  - the set file holds `pass_marks` with a prose `text_of_marks`;
  - each run records `set_sha256` and `code_sha256` over `JUDGING_CODE`;
  - `scored_runs()` takes the first complete runs;
  - `_finish()` prints the `*_finished` line;
  - exit codes are 0/1/2/3;
  - shared helpers come from `tools/ocr_bench.py`: `_Parser` (exits 3), `_stamp`, `file_sha256`, `text_sha256`,
    `write_json` and `slugify`.
- `tools/conversion_side_by_side.py` supplies three patterns:
  - a `Deps` dataclass injects every side effect;
  - `worktree_refusal()`;
  - call-log brackets: `call_log_mark`, then `arm_calls(path, start, endpoint)`, which today counts only
    `measurement` lines.
- From `tools/scan_bench.py`, the new tool reuses only the pure functions `parse_route_lines()` and
  `child_env(temp_dir=...)`, so each child gets its own TEMP and TMP. Its `build_convert_command()` always adds
  `-UseHtmlExtraction -NoCache -NoTextCheck`, and its contract tests forbid `-UseOCR`, so it cannot build either route
  (D9). Time limits use `tools/proc_tree.py` (`kill_process_tree`), as `scan_bench` does.
- `module/EbookAutomation.psm1` `Convert-ToKindle`:
  - `-UseOCR` forces the `ocr` route, and the harness pins (`EBOOK_OCR_DEFAULT_TARGET=none`) make `-OcrTarget spark`
    necessary;
  - `-OcrTarget spark` forces a fresh conversion but reuses saved pages, while an explicit `-NoCache` sets
    `$ocrFresh` and reads every page again;
  - without `-NoCache` a text-route conversion can be served by the pattern-db result cache (keyed by file name) or the
    extractor's cache (`store_extraction`, keyed by sha256 and `_PIPELINE_HASH`);
  - after Calibre, the module copies the HTML it gave Calibre to `<OutputDir>\.intermediates\<name>_kindle.html`, with
    `-ErrorAction SilentlyContinue`;
  - the `ocr_layout` counts reach the log only as `Kindle: page layout: N headings, X of Y printed contents entries
    matched, A of B notes linked`, plus WARN lines.
- `tools/ocr_page_store.py` and the job kinds:
  - `open_store()` returns `None` only under job kind `measurement`;
  - `llm_calllog.JOB_KINDS` and `pins.JOB_KINDS` hold `production` and `measurement` only;
  - an unknown kind is folded into `production`, `pinned_env` refuses one, and `llm_call_report.py` drops it.
- `tools/text_check_book.py`:
  - `--input` takes a KFX, AZW3 or EPUB;
  - the `text_check_finished` line carries `pages_checked`, `pages_failed`, `claims`, `claims_by_kind` and
    `claim_pages`;
  - `main()` takes injected `render`, `check`, `resolve` and `probe`.
- Signal code that already exists:
  - `_hidden_monospace_pages` in `tools/extract_tts_text.py` (EB-430: `get_texttrace`, type 3 or opacity 0);
  - the `ocr_bench` page eligibility check (`(cid:`, U+FFFD, invisible text);
  - `_COMMON_ENGLISH_WORDS` and `common_word_rate` in `extract_tts_text.py`.
- `tools/chapter_alignment.py` compares headings with PDF bookmarks, which these books do not have.
  `ocr_page_layout._match_contents` works only on OCR text. So the reference contents are made by eye (Unit 1), and
  one matcher scores both routes (Unit 4).

### Institutional Learnings

- `docs/solutions/best-practices/measurement-harness-null-equals-null-false-agreement-2026-12-12.md`: a failed call
  once read as agreement. Here each route is scored against the scan, not against the other route, so a degraded
  output is measured as what production would ship. It cannot fake agreement. Calls are still counted and reported
  (Unit 3).
- `docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`: freeze, seal, run, score;
  thresholds read from the frozen file; `deviations.md`; a rule changed after seeing results is judged on a further
  draw.
- `docs/solutions/best-practices/ocr-success-is-not-book-success-check-who-read-it-and-what-was-built-2026-12-16.md`:
  check who read the pages, whether the text is complete, and what was built (headings against the printed contents);
  raw heading counts misled before.
- `docs/solutions/best-practices/layout-of-a-scanned-book-is-decided-from-the-whole-book-2026-12-17.md`:
  - the OCR layout and picture rules were finished on A1 (Monumental), which is why A1 counts toward nothing here;
  - test on books not tuned on.
- `docs/solutions/logic-errors/chapter-detection-books-with-no-chapters-eb383-2026-12-19.md`: count headings with
  `re.DOTALL`; measure fresh output.
- `docs/solutions/best-practices/decide-the-ocr-route-once-from-text-on-every-page-2026-12-19.md`: a new rule belongs
  in the one routing step; pass book paths inside pwsh; check where each book lives before planning a Spark run.

## Key Technical Decisions

- **D1. The OCR route runs as a conversion that uses and keeps saved pages.** EB-420 measures the route, not the
  machine. R3's rule that measurement runs never use saved pages exists to read a build afresh, and that is not the
  question here.
  - A production conversion reads each page once and reuses it, so a single reading is what the route gives.
  - A1's 498 saved pages cost no Spark time, and an interrupted run resumes where it stopped.
  - Accepted cost: the vision model's run-to-run variation (EB-361) is not averaged; the score is the reading
    production would ship.
- **D2. A third job kind, `bench`.**
  - It is added to `llm_calllog.JOB_KINDS` and `pins.JOB_KINDS`, so `pinned_env(job_kind="bench")` works.
  - The page store accepts it, because it rejects only `measurement`.
  - `llm_call_report.py` shows it.
  - The tool counts a route's window by job kind and endpoint: a `job_kind` parameter on `arm_calls`, or the same
    count in the tool.

  This keeps the bench's calls apart from the scheduled pipeline's, which `production` would not.
- **D3. The text route is today's text route, read fresh: plain `Convert-ToKindle -NoCache -NoTextCheck`.**
  - `-NoCache` stops the pattern-db and extractor caches from serving an old conversion. On a book that routes `text`,
    it changes nothing else, and the classifier still runs, unlike under `-NoAutoOcr`.
  - The run record requires the log's "Extraction cache bypassed" line and no "cache HIT".
  - A book that routes `ocr` today leaves the set with code `routes_ocr`.
  - It runs on master after EB-430. If PR #285 (EB-429) has not merged, the text route runs twice, and the two
    `.intermediates\*_kindle.html` files are compared. Over 1% of paragraphs differing makes the verdict
    `provisional`; the difference is recorded either way. The KFX is never compared, because Calibre writes a new id
    and time into every book.
  - The record carries the extractor's commit and `_PIPELINE_HASH`.
- **D4. The OCR route is `Convert-ToKindle -UseOCR -OcrTarget spark -NoTextCheck`, without `-NoCache`.**
  - It gets every EB-407 check: the identity is pinned before the work and checked again before Calibre, and a changed
    identity publishes nothing.
  - The run record requires `ocr-target end ... result=ok` and no "cache HIT".
  - Failed attempts that a retry recovered are counted and reported, not held against the route. Whole-book OCR asks a
    failed page again.
- **D5. Accuracy is a transcription, aligned by machine.**
  - **The passages:** eight a book, drawn by seed from the body pages. Each is the first 80 printed body words from
    the first full sentence on its page. Body text only: no running header, page number, footnote or caption.
  - **The transcription:** the judge transcribes each passage from the scan render before any route's text for that
    book is opened. The judge is the agent running the plan.
  - **Joe's check:** Joe checks one passage a book, drawn by seed, against the scan before the transcriptions are
    sealed. A correction is made and noted.
  - **The count:** each route's body text is aligned to the transcription word by word. Wrong words are the
    substitutions, deletions and insertions in the aligned window, after a frozen normalisation:
    - case, punctuation, curly quotes and ligatures are ignored;
    - line-end hyphens are joined;
    - an old spelling is right only if it matches the print.
  - **Why this way:** no one counts by eye, so a model's fluent misreads and an old layer's visible garble are found
    equally, and the judge never sees either route's text for the accuracy measure.
- **D6. The signals are reported, not fitted.** S0 to S3 are computed and shown as raw values beside each scored
  book's verdict.
  - Fitting S1 to S3 on A1 (one bad book) against digital books would only find a second marker of "scan or digital",
    which S0 already gives.
  - S0's threshold, if a routing ticket needs one, is 0.90 of characters invisible. The census lists every book
    between 0.50 and 0.90, and every book above it that the classifier calls `digital_native`, so the edge cases are
    seen before any rule.
- **D7. B5 is read from the copy in `processing/batch-2026-06-07`.**
  - Its sha256 (`3cc49ed5...`) matches the bench row.
  - The bench path is under the intake root, which the Spark refuses (R13).
  - R13 keeps private intake material off the Spark, and B5 is a published book. The copy was made for EB-383,
    before this ticket.
  - **Needs Joe's yes.** Without it, B5 leaves the set, and a third control is drawn by seed in its place before the
    freeze.
- **D8. Spark runs follow the project rule: `--quiet-attested-by NAME`.**
  - Each Spark phase takes Joe's attestation that the Spark is otherwise quiet. The agent never gives Joe's name for
    him.
  - Joe may waive it for this ticket. The run would then rely on the identity check before and after and the `bench`
    call-log window, and the waiver goes in `deviations.md`.
- **D9. A new tool, `tools/text_layer_bench.py`.** It reuses `scan_bench.parse_route_lines`,
  `scan_bench.child_env`, `ocr_bench`'s helpers, `conversion_side_by_side`'s call-log bracket and `proc_tree`, rather
  than copying them. None of the existing tools can be extended:
  - `scan_bench` has a fixed 13-book manifest, always passes `-NoCache`, and its contract tests forbid `-UseOCR`;
  - `conversion_side_by_side` calls the extractor and chapter structure directly, for two text machines, under R4's
    frozen criterion;
  - `qa_bench` judges single pages with planted defects.

  The tool builds its own `pwsh` command, quoting every path with `tools/ps_quote.py`, and has its own contract test.
- **D10. A1 is the smoke book, not a scored book.** The OCR layout and picture rules were finished on A1, so its
  result is not out of sample.
  - A1 runs first, before the judging code is frozen.
  - A fault the smoke run finds is fixed before the freeze.
  - A1's verdict is reported separately.
- **D11. The controls.**
  - **Genesis (Barton) is fixed as the known-acceptable control.** It is a regression baseline book whose text route
    passes 12 of 12 checks.
  - **Two more are drawn by seed** from the bench and archive PDFs that:
    - carry an invisible layer;
    - are Latin script, in modern type and 600 pages or fewer;
    - are not among the problem books;
    - are de-duplicated by sha256.

    Under the EB-394 record that pool is ARC14, ARC25, ARC27, ARC31, ARC44 and ARC49, checked again at the draw.
  - Controls are not picked for a fault, so they show whether OCR helps a typical invisible-layer scan or only a bad
    one.

## Open Questions

### Resolved During Planning

- **Which saved A1 store applies?** The one the current pin selects. A1 has two complete stores,
  `eaa7d31b...-e9fc...` and `eaa7d31b...-f9a7...`. `reused=` on the run says which: 498 means no Spark time, 0 means
  another build made them and the run reads anew (about 1.7 h).
- **Are Wilson and Origen the right files?** Yes:
  - Wilson is Link, Woodrow Wilson Vol. II, 532 pages, sha256 `a4ba4967...`.
  - Origen is On First Principles, 290 pages, sha256 `8e5a2d5a...`.

  Both are in `processing/batch-2026-06-07`. Three other Wilson books are in that folder, so the set file names each
  book by its sha256. Origen may also be archive row ARC29 (290 pages); the draw de-duplicates by sha256.
- **Where is the HTML to measure?** `<run>\<book>\<arm>\.intermediates\*_kindle.html`, written by `Convert-ToKindle`.
  If it is missing or there is more than one, the route is `could_not_assess` with code `no_intermediate_html`.
- **Which run counts when a route runs more than once?** The first attempted run of each book and route. A resumed run
  continues that record. Any other run is listed in `deviations.md`, and none replaces the first.

### Deferred to Implementation

- **The aligner:** how it finds each passage's window in a route's body text. For example, rare words of the
  transcription as anchors, then word-level alignment over the window. Its code is part of the frozen judging code.
- **The job kind:** whether `Convert-ToKindle` passes `EBOOK_LLM_JOB_KIND` through to its children unchanged. It must,
  or the `bench` kind does not reach the extractor.

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation specification.
> The implementing agent should treat it as context, not code to reproduce.*

```mermaid
flowchart TB
  J["Joe: J1-J6"] --> R["Unit 1: reference contents,<br/>passages, transcriptions (sealed)"]
  R --> S["Unit 6: smoke on A1 (both routes)"]
  S --> F{{"freeze commit: set file +<br/>judging-code digest + census"}}
  C["Unit 2: census"] --> F
  F --> B["Phase B: A6, Origen, Genesis"]
  B --> I{"interim: class<br/>already decided?"}
  I -- no --> Cc["Phase C: Wilson, B5, 2 drawn controls"]
  Cc --> I2{"interim"}
  I2 -- no --> D["Phase D: A4 (1,102 pages)"]
  I -- yes --> Rep["Unit 5: report"]
  I2 -- yes --> Rep
  D --> Rep
  Rep --> Dec["Joe: route rule? EB-434? hint?"]
```

The verdict for one book:

| Accuracy | Structure (F, P, N) | Verdict |
|---|---|---|
| OCR clearly better | not text-better | `ocr_better` |
| text clearly better | not OCR-better | `text_better` |
| clearly better for one route | clearly better for the other | `mixed` |
| no clear difference | OCR clearly better | `ocr_structure_only` (tagged F, P or N) |
| no clear difference | text clearly better | `text_structure_only` |
| no clear difference | no clear difference, or not assessed | `no_clear_difference` |
| not measured for both routes | | `could_not_assess` |

A book is assessable when its accuracy was measured for both routes. Structure that cannot be assessed (no printed
contents, no notes) leaves the accuracy verdict standing, flagged `structure_not_assessed`.

## Pass Marks (pre-filled recommendations; frozen in the set file before any scored run)

- **Accuracy, E:** wrong words per 1,000 transcribed words, over the book's eight passages (about 640 words).
  - One route is clearly better when its E is at most half the other's, and at least 10 lower (about 7 words).
  - A passage a route does not contain counts every one of its words wrong, but only once the judge confirms it is
    absent by searching that route for three of the passage's rarer words. If the aligner missed it, the passage is
    `could_not_assess` for both routes.
- **Structure,** with each sub-measure scored by one matcher for both routes:
  - **F, chapters found:** the share of printed-contents entries that open an `h1` to `h3`. A heading matches an
    entry when the two have the same letters after normalising case, punctuation and a leading chapter label, or a
    similarity of 0.85 or more. Clearly better: at least 0.25 higher. The OCR route builds its headings from the
    printed contents, so F favours it by construction; the report says so.
  - **P, false headings:** `h1` and `h2` headings that match no entry. Clearly better: at most half the other's, and
    at least 10 fewer.
  - **N, linked notes:** note references in the body that link to a note which links back, counted the same way in
    both routes. Clearly better: at least 1.5 times the other's, and at least 50 more.
  - Structure is clearly better for a route when that route is clearly better on at least one sub-measure and clearly
    worse on none. The tag names the sub-measures.
- **A route that failed** gives `could_not_assess`, never a value. That covers:
  - refused;
  - timed out (frozen limits: OCR route 600 s plus 20 s a page; text route 600 s plus 2 s a page);
  - not `result=ok`;
  - a changed identity;
  - a cache hit;
  - no intermediate HTML.
- **Secondary, reported but not in the verdict:**
  - text-check claims per 10,000 words, and unanswered pages (over 2% makes that figure `could_not_assess`);
  - debris per 10,000 words;
  - body words, OCR over text (outside 0.85 to 1.15 marks the verdict `provisional`);
  - the OCR route's `ocr_layout` counts;
  - E for each passage, to show whether a gain sits on a few pages.
- **The recommendation.** The classes are tested in this order, and the first that matches is the answer:
  1. **Could not assess:** fewer than 3 problem books, or fewer than 2 controls, are assessable.
  2. **Keep routing:** 2 or more scored books are `text_better`, `text_structure_only` or `mixed`; or no scored book
     is `ocr_better` or `ocr_structure_only`. EB-420 closes, and EB-434 is the next work for these books.
  3. **Candidate: route invisible-layer scans (S0):**
     - no scored book `text_better`, `text_structure_only` or `mixed`;
     - at least 3 of the 5 problem books `ocr_better`;
     - at least 2 of the 3 controls `ocr_better`.

     Within its evidence (Scope Boundaries), the routing ticket is Joe's decision on the hours.
  4. **OCR helps bad layers only:**
     - at least 3 problem books `ocr_better`;
     - at most 1 control `ocr_better`, and none `text_better`.

     The next steps are the S0 hint (Joe chooses per book) and a layer-quality signal on a fresh draw.
  5. **Fix structure first:** at least half the assessable books `ocr_structure_only`, and fewer `ocr_better` than
     `ocr_structure_only`. The tags say which remedy follows:
     - P: EB-434;
     - F: chapters from the printed contents on the text route (a new ticket);
     - N: note linking on the text route.
  6. **Split:** anything else. No routing change follows. The per-passage E and the tags say whether a cheaper middle
     route is worth measuring.
- **The stopping rule:** after each Spark phase, `report --interim` works out whether the class is already decided
  whatever the books not yet run give. If it is, the remaining phases are optional, Joe decides, and the report names
  the books not run.

## Decisions for Joe before the freeze (pre-filled)

Joe answered "yes to all six" on 2026-12-21: each decision below is taken as recommended. Under J3 Joe himself
attests that the Spark is quiet at the start of each Spark phase; no agent attests for him.

| # | Decision | Recommendation | Joe, 2026-12-21 |
|---|---|---|---|
| J1 | B5 read from the `processing/` copy (D7) | Yes: same file, published book, copy made before this ticket | Yes |
| J2 | Controls and Spark time, about 13 h in three phases (Unit 6), A4 last and optional under the stopping rule | Yes | Yes |
| J3 | Quiet attestation for each Spark phase (D8), or a waiver for this ticket | Attest per phase | Attest per phase |
| J4 | Notes (N) count toward structure | Yes: notes are why the Spark became the OCR default (EB-416) | Yes |
| J5 | EB-434 waits for this report | Yes: EB-434 can close only P, the report shows how much P matters, and its fix is a heading-detection change that needs every book analysed first | Yes |
| J6 | The pass marks as written | Yes, or amend before the freeze | Yes |

## Implementation Units

```mermaid
flowchart LR
  U1[U1 set file, draw] --> U3[U3 routes]
  U2[U2 census] --> U5[U5 report]
  U0[U0 bench job kind] --> U3
  U3 --> U4[U4 measures, alignment]
  U4 --> U5
  U5 --> U6[U6 runs and decision]
```

- [x] **Unit 0: The `bench` job kind**

**Goal:** A job kind under which saved pages are used and the call log keeps the bench's calls apart.

**Requirements:** R4, R5

**Dependencies:** None.

**Files:**
- Modify: `tools/llm_calllog.py` (`JOB_KINDS`)
- Modify: `tools/llm_targets/pins.py` (`JOB_KINDS`)
- Modify: `tools/llm_call_report.py` (shows the new kind)
- Modify: `tools/conversion_side_by_side.py` (`arm_calls` takes a `job_kind`, default `measurement`)
- Test: `tests/test_llm_calllog.py`, `tests/test_harness_target_pins.py`, `tests/test_llm_call_report.py`,
  `tests/test_conversion_side_by_side.py`

**Approach:** additive only. `production` and `measurement` behave as before. Check that `Convert-ToKindle` passes
`EBOOK_LLM_JOB_KIND` through to the extractor unchanged; if it does not, that is fixed here.

**Execution note:** Test-first.

**Test scenarios:**
- Happy path:
  - `pinned_env(job_kind="bench")` sets `EBOOK_LLM_JOB_KIND=bench`.
  - A call logged under it is written as `bench`.
  - `llm_call_report` counts it on its own row.
- Integration: `open_store()` returns a store under `bench` and `None` under `measurement`.
- Edge case: `arm_calls` with no `job_kind` counts only `measurement` lines, as before.
- Error path: an unknown kind is still refused by `pinned_env`.

**Verification:** The existing call-log, pins, report and side-by-side tests pass unchanged, and the new ones pass.

- [x] **Unit 1: Bench skeleton, set file and draw (`draw`, `clean`)**

**Goal:** Write the set file every later step reads, with the books, marks, reference contents, passages and sealed
transcriptions, and refuse to change it once frozen.

**Requirements:** R1, R4, R5

**Dependencies:** None.

**Files:**
- Create: `tools/text_layer_bench.py`
- Create: `tests/test_text_layer_bench.py`
- Create (at the freeze): `data/batch_reports/eb420-text-layer/set.json`, `data/batch_reports/eb420-text-layer/preregistration.md`, `data/batch_reports/eb420-text-layer/deviations.md`

**Approach:**
- **The books:**
  - id, role (problem, control or smoke), source path, sha256 and page count;
  - `draw` refuses a book whose hash differs (exit 3);
  - it refuses a Spark book under an intake root with that refusal's own code;
  - it draws the two controls by seed from the pool D11 defines, after de-duplicating by sha256.
- **The reference files,** written by the judge in the work folder (`%LOCALAPPDATA%\EbookAutomation\eb420\reference\`),
  one per book, made from the scan renders before any route's output for that book is opened. Each holds:
  - the contents pages and entries;
  - the first and last body pages;
  - the pages to skip: plates, notes, index, blank pages.
- **The passages:** eight body pages a book by seed. Then the judge's transcriptions, and Joe's check of one passage a
  book (D5). The transcriptions are sealed by digest.
- **What the set file records:** counts, page numbers and digests only. It also holds:
  - the marks as numbers, with `text_of_marks`;
  - the time limits;
  - the normalisation rules;
  - the S0 threshold.
- **The freeze takes two steps.** The set file is written before the smoke run. `draw --freeze` adds `code_sha256`
  over the judging code after the smoke run: the matcher, the aligner, the normalisation, the measures and the
  verdict function.
- `draw` refuses to overwrite without `--force`.
- `clean` removes the local work folder for one run.

**Execution note:** Test-first for the refusals and the freeze.

**Patterns to follow:** `tools/qa_bench.py` `draw` and `data/batch_reports/eb411-qa/qa-set-test.json`;
`tools/ocr_bench.py` `_Parser`, `_stamp`, `write_json`, `file_sha256`; `tools/conversion_side_by_side.py`
`worktree_refusal()`.

**Test scenarios:**
- Happy path: two stand-in books with reference files and transcriptions give a set file with books, marks, passages
  and digests.
- Leak test: a sentinel string planted in a reference file and a transcription never appears in the set file.
- Edge cases:
  - The same seed gives the same passages and controls.
  - A body range shorter than eight pages draws every page once and says so.
  - Skipped pages are never drawn.
  - The control pool leaves out duplicates and books over 600 pages.
- Error paths:
  - A changed file hash exits 3.
  - A missing reference or transcription exits 3 and names the book.
  - A Spark book under an intake root is refused with `intake_source:under_root`.
  - A second `draw` without `--force` exits 3 and leaves the file unchanged.
  - `--freeze` twice is refused.
  - Running from `.worktrees` is refused.

**Verification:** The set file loads, holds no book text, and cannot be changed without `--force`, which is recorded.

- [x] **Unit 2: Signal census (`census`)**

**Goal:** Measure S0 across the bench, archive and library, and S0 to S3 on the scored and Track B books, and work out
what a route-all rule would cost.

**Requirements:** R3, R6

**Dependencies:** Unit 1 (it reads the set file).

**Files:**
- Modify: `tools/text_layer_bench.py`
- Modify: `tests/test_text_layer_bench.py`
- Create (from the run): `data/batch_reports/eb420-text-layer/census-<stamp>.json`, `data/batch_reports/eb420-text-layer/census-<stamp>.md`

**Approach:**
- **S0 on 25 sampled pages** of every bench and archive PDF (the 63 of the EB-394 record) and of every distinct PDF
  under the library root, de-duplicated as `library-20261219.json` was. S0 is the characters drawn invisible
  (`get_texttrace` type 3 or opacity 0) over all characters. It reuses `_hidden_monospace_pages`'s detection without
  the font test. Books under an intake root are counted apart.
- **S1 to S3 on every page** of the scored books, A1 and Track B, with S1 read by pdfminer. These are raw values: no
  threshold.
- **The edge lists:** every book with S0 between 0.50 and 0.90, and every book with S0 at 0.90 or more that the
  classifier calls `digital_native`. Genesis (Barton) is placed by the character-share definition.
- **The hours:** for books with S0 at 0.90 or more,
  - pages per book (median and 90th percentile);
  - Spark hours per book at 12 s a page;
  - Blackwell text-check hours at 2 s a page;
  - the library total.

  The decision concerns future conversions, so the per-book figure leads.
- **The record:** bench ids only; the library as counts with no names, as in the EB-394 record. `report` reads this
  record by path and refuses one whose digest differs from the frozen one.

**Patterns to follow:** `tools/ocr_bench.py` page eligibility check; `_hidden_monospace_pages`;
`data/batch_reports/eb394-routing/library-20261219.json`.

**Test scenarios:**
- Happy path:
  - A synthetic PDF with invisible text (render mode 3) over an image gives S0 1.0.
  - A visible-text PDF gives 0.0.
  - A half-and-half PDF gives about 0.5.
- Happy path:
  - S2 counts "KKKKK" once and "Mississippi" not at all.
  - S3 on a fixed text gives the expected share against the frozen list.
- Edge cases:
  - A PDF with no text gives S0 `null`, not 0.
  - A page whose text trace raises is counted unreadable, not as visible.
- Error paths:
  - An encrypted or unreadable PDF is listed in `errors`, and the census goes on.
  - A missing library root exits 3.
- Leak test: the record holds no file names for library books.

**Verification:** The census reproduces the planning-time look (S0 1.0 on the seven bench scans, 0.0 on B1 to B4 and
B6), or the difference is explained, and it names the edge books.

- [x] **Unit 3: The two routes (`run`)**

**Goal:** Convert each book by both routes with every check of production, record what happened, and run the text check
on each scored output.

**Requirements:** R1, R2, R4, R5

**Dependencies:** Units 0 and 1.

**Files:**
- Modify: `tools/text_layer_bench.py`
- Modify: `tests/test_text_layer_bench.py`

**Approach:**
- `run --arm text|ocr --book ID [--quiet-attested-by NAME]` builds its own `pwsh -NoProfile -Command "Import-Module
  ...; Convert-ToKindle ..."` command:
  - every path is quoted by `ps_quote`;
  - the environment is `pinned_env(job_kind="bench")`, with its own TEMP and TMP (`child_env`-style);
  - output goes to `%LOCALAPPDATA%\EbookAutomation\eb420\runs\<stamp>\<book>\<arm>\`, never `output/kindle`;
  - the text route runs `-NoCache -NoTextCheck`;
  - the OCR route runs `-UseOCR -OcrTarget spark -NoTextCheck`.
- **The record for each route:**
  - the logged route line and any refusal code;
  - the cache lines;
  - `ocr-target end ... result= pages= reused=`;
  - the page-layout line, parsed into counts;
  - the Spark identity before and after;
  - the `bench` call-log window for the route's endpoint, with counts by outcome;
  - the extractor's commit and `_PIPELINE_HASH`;
  - the time, the exit code and the intermediate HTML's path and digest.
- **The time limit** stops the whole process tree (`proc_tree.kill_process_tree`), with the frozen limits.
- **The second text run,** only if PR #285 has not merged, compares the two HTML files (D3).
- `text_check_book.py` runs once on each scored output, one at a time, and its `text_check_finished` line is kept.
- **A Spark run** without `--quiet-attested-by` exits 3, unless the set file records Joe's waiver.
- `run` is resumable. A finished book and route is skipped, and a first record is never replaced.
- `run_started` and `run_finished` lines go to stdout.

**Execution note:** Test-first against a stand-in child (no `pwsh`, no model), as `conversion_side_by_side` does with
`Deps`.

**Patterns to follow:** `tools/scan_bench.py` `parse_route_lines`, `child_env(temp_dir=...)`;
`tools/conversion_side_by_side.py` `Deps`, `call_log_mark`; `tools/proc_tree.py`.

**Test scenarios:**
- Happy path:
  - A stand-in text run logging `route=text` and "Extraction cache bypassed" records the route, the window and the
    HTML digest.
  - A stand-in OCR run logging `result=ok pages=498 reused=498` records both numbers.
  - The page-layout line is parsed into counts.
- Integration, the commands:
  - The OCR command holds `-UseOCR` and `-OcrTarget spark`, and not `-NoCache`.
  - The text command holds `-NoCache`, and neither `-UseOCR` nor `-OcrTarget`.
  - A path with a curly apostrophe and a `$` reaches the command single-quoted.
- Error paths:
  - A text run logging `route=ocr` gives `routes_ocr`.
  - A log with "cache HIT" gives `cache_hit`.
  - `ocr-target refused ... reason=unavailable:tunnel` gives `could_not_assess` with that code.
  - An identity that differs after the run gives `could_not_assess`.
  - A child past its limit is stopped and recorded as `timeout`.
  - A missing intermediate HTML gives `no_intermediate_html`.
- Edge cases:
  - A failed attempt followed by a successful retry and `result=ok` is assessable, and the failed count is reported.
  - Two text runs whose HTML differs in 2% of paragraphs give `provisional` with the size.
  - A text-check exit 2 makes only that secondary figure `could_not_assess`.
- Edge cases, reruns:
  - A second `run` of a finished route is skipped.
  - A rerun after `could_not_assess` writes a new record that is listed and not scored.
- Error paths:
  - A Spark run without attestation or waiver exits 3.
  - A disabled call log refuses to start (exit 3).

**Verification:** In the smoke run, A1 gives two complete records by both routes. The call-log report for each window
shows the route's calls, and the OCR route's `reused=` explains its Spark time.

- [x] **Unit 4: Measures and the alignment (`measure`)**

**Goal:** Compute the same measures for both routes from their HTML, and the wrong words of each passage by aligning
each route's body text with the sealed transcription.

**Requirements:** R2, R4, R5

**Dependencies:** Units 1 and 3.

**Files:**
- Modify: `tools/text_layer_bench.py`
- Modify: `tests/test_text_layer_bench.py`

**Approach:**
- **From each route's intermediate HTML:**
  - body words;
  - the `h1` to `h3` headings (counted with `re.DOTALL`);
  - F, P and N through one matcher and one note counter;
  - debris per 10,000 words;
  - text-check claims per 10,000 words, and unanswered pages.
- **The alignment:** for each passage, find its window in the route's body text, align it word by word after the
  frozen normalisation, and count substitutions, deletions and insertions.
  - A passage with no window above 30% of its words matched is listed as possibly absent, with three rarer words of
    the passage to search for.
  - The judge's answer for each one (absent, or aligner miss) is recorded in a local file and sealed by digest.
- **Local and tracked:** everything holding book text stays in the work folder. The measures are numbers.

**Execution note:** Test-first for the matcher, the note counter and the aligner; they decide the verdicts.

**Patterns to follow:** `tools/test_pipeline.py` `extract_baseline_from_html` (`re.DOTALL`);
`ocr_page_layout._match_contents` for the normalisation ideas, though it is not called (it expects OCR page text).

**Test scenarios:**
- Happy path, the matcher:
  - "CHAPTER III. The Pope's Return" matches the entry "The Pope's Return".
  - Case and curly quotes do not matter.
  - A heading split over two lines matches.
  - A heading that is the first line of a paragraph and matches no entry counts in P.
- Happy path, the aligner:
  - A route text equal to the transcription gives 0 wrong.
  - One substituted word gives 1; one dropped word gives 1; a running header inside the passage gives its words as
    insertions.
  - "con-\nnexion" equals "connexion"; "connection" against a printed "connexion" is wrong.
- Happy path, the notes:
  - A reference linking to a note that links back counts 1.
  - A one-way link counts 0.
  - Two stand-in HTML files with the same notes built differently give the same N.
- Edge cases:
  - Two headings matching one entry count once in F.
  - An empty reference gives structure not assessed.
  - A passage whose window is found only at 25% is listed as possibly absent, not scored.
- Error path: a judgments file edited after sealing is refused.
- Leak test: a sentinel in a stand-in output and transcription appears only in local files.

**Verification:** For A1, the measures match a count by hand on two pages, and its eight passages align or are listed.

- [x] **Unit 5: Report, verdicts and the recommendation (`report`)**

**Goal:** Apply the frozen marks, give each book its verdict and the run its recommendation class, and write the tracked
record.

**Requirements:** R1, R3, R4, R6

**Dependencies:** Units 2 and 4.

**Files:**
- Modify: `tools/text_layer_bench.py`
- Modify: `tests/test_text_layer_bench.py`
- Create (from a run): `data/batch_reports/eb420-text-layer/report-<stamp>.json`, `data/batch_reports/eb420-text-layer/report-<stamp>.md`

**Approach:**
- **Refusals:** `report` refuses any of these that differs from the freeze, giving `could_not_assess` with the field
  named:
  - the set file;
  - a reference, transcription or judgments digest;
  - the judging-code digest;
  - the census digest.

  A later fix to the judging code needs a new dated freeze and a `deviations.md` entry naming both digests. The
  measures are then worked out again from the kept outputs, with no new run.
- **The verdicts:** each book gets one from the verdict table, with its tags and flags. The run then gets the first
  class that matches, in order.
- **Interim mode:** `--interim` also works out whether the class is decided whatever the books not yet run give.
- **The record:** E per passage, F, P, N and the secondary figures per book, the S0 to S3 values beside each verdict,
  the census hours and the class. It holds counts, page numbers, digests and fixed codes only. It also lists the six
  classes the report could have given.
- **Exit codes:**
  - 0: the recommendation is a routing candidate.
  - 1: any other class.
  - 2: could not assess.
  - 3: config or infra error.
- **Stdout:** one `report_finished` line.

**Execution note:** Test-first for the verdict function, the margins and the class order. Include a case for each class
and for each overlap the reviewers named.

**Patterns to follow:** `tools/qa_bench.py` `scored_runs`, `run_problems`, `_finish`;
`tools/conversion_side_by_side.py` report, with tracked `.md` and `.json` holding no text.

**Test scenarios:**
- Happy path, the margins:
  - E 8 against 30 gives OCR clearly better.
  - E 7 against 14 gives no clear difference: exactly half, but only 7 lower.
  - F 0.9 against 0.2 gives OCR clearly better on structure.
  - P 3 against 40 gives OCR clearly better.
  - N 300 against 100 gives OCR clearly better.
- Edge cases: values exactly at a margin (E half and exactly 10 lower; F exactly 0.25 higher; N exactly 1.5 times and
  50 more) count as clearly better.
- Happy path: each row of the verdict table gives its verdict. Structure not assessed keeps the accuracy verdict with
  its flag.
- Happy path, the classes in order:
  - 2 problem books assessable gives could not assess.
  - 2 `text_better` and 3 `ocr_better` gives keep routing, because the order puts it before the candidate.
  - 3 of 5 problem books and 2 of 3 controls `ocr_better` gives the candidate.
  - 4 problem books `ocr_better` and the controls `no_clear_difference` gives bad layers only.
  - 4 `ocr_structure_only` tagged P and 1 `ocr_better` gives fix structure first, pointing to EB-434.
  - Anything else gives split.
- Integration, interim mode: with three books left, a set already holding 2 `text_better` reports keep routing as
  decided.
- Error paths:
  - A changed judging-code digest gives exit 2 naming `code_sha256`.
  - A changed census digest gives exit 2 naming `census_sha256`.
  - A body-words ratio of 0.7 gives `provisional`.
- Leak test: the tracked report holds no planted sentinel.

**Verification:** The report on the scored books is written, exits by its class, and names every `could_not_assess`
with its code.

- [x] **Unit 6: The runs, the judging and the decision (operational)**

**Goal:** Run the measurement in the order that spends the least Spark time before the method is proven, and bring Joe
the result.

**Requirements:** R1 to R6

**Dependencies:** Units 0 to 5 merged, from the main working tree.

**Files:**
- Modify: `CLAUDE.md` (Scan routing (EB-394): the EB-420 result in the "Not covered" bullet)
- Create: `docs/solutions/` entry for the measurement (ce:compound)
- Tracked records under `data/batch_reports/eb420-text-layer/`. This folder is exempt from worktree enforcement, so
  each step is committed to master and the freeze is dated before the scored runs.

**Approach:**
1. **Joe answers J1 to J6.** Done 2026-12-21: yes to all six.
2. **The reference contents, passages and transcriptions** are made, Joe checks one passage a book, and `draw` writes
   the set file. The set file is committed.
3. **The census** runs, and its record is committed.
4. **The smoke run:**
   - A1 by both routes; the OCR route expects `reused=498`;
   - `measure` and `report` on A1 alone;
   - read `llm_call_report.py` for its windows;
   - fix any fault in the tool.

   Then `draw --freeze` records the judging-code digest, and that is committed: the freeze.
5. **Phase B, about 3.1 h of Spark time:** A6 (380 pages), Origen (290) and Genesis (270). Text routes and text
   checks run beside it, one at a time on the Blackwell. Then `report --interim`.
6. **Phase C, about 6.3 h of Spark time:** Wilson (532), B5 (468) and the two drawn controls (about 450 each). Then
   `report --interim`.
7. **Phase D, about 3.7 h:** A4 (1,102 pages). It runs only if the class is still open, or if Joe wants it anyway.
8. **`report`,** committed. A Jira comment on EB-420 gives the numbers: counts only.
9. **Joe decides:** a routing ticket with the census hours, the S0 hint, EB-434 or another structure ticket, or
   nothing. CLAUDE.md and `docs/solutions/` are updated.

**Test expectation:** none: operational. Its checks are the run records, the call-log report and the frozen digests.

**Verification:**
- The set file's first commit is older than every scored run record.
- The freeze commit is older than every Phase B record.
- Every scored book has a verdict or a named `could_not_assess`.
- The tracked files hold no book text: the leak tests, plus a search of the tracked files for each passage's first
  five words.
- Joe has the recommendation and the hours.

## System-Wide Impact

- **Interaction graph:**
  - The tool calls `Convert-ToKindle` (both routes), `text_check_book.py`, the identity check (through
    `Convert-ToKindle`), the page store and the call log.
  - Unit 0 adds the `bench` job kind to the call log and pins, and it changes nothing for the existing kinds.
  - The OCR route saves pages to the shared store, as any conversion would, so a later conversion of these books
    reuses them.
- **Production state the runs touch:** conversions write rows to the pattern db. A text route run with `-NoCache` may
  still store an extractor cache entry. The record lists both. No file is written to `output/kindle`.
- **Error propagation:** every failure becomes a fixed code in the run record and `could_not_assess` in the report.
  Nothing falls back to another machine, Tesseract or a paid provider: EB-407 and EB-416 already refuse that.
- **State lifecycle risks:**
  - Long OCR runs can stop part-way (Spark unavailable, the time limit); the saved pages let `run` resume.
  - Calibre and Kindle Previewer hangs are handled by EB-423's time limits.
- **Shared machines:**
  - The Spark serves other jobs: about 13 h of OCR at most, over three phases, each with Joe's attestation.
  - `sb-chat` on the Blackwell is shared by EbookAutomation, SecondBrain and CareerPilot, so the 16 text checks run
    one at a time.
  - The scheduled pipeline's calls stay `production`, apart from the bench's.
- **Unchanged invariants:**
  - Routing, `classify_source`, the extractor, `ocr_page_layout`, the OCR prompt and the Spark's cleared builds stay
    as they are.
  - `pins.pinned_env` still sets `EBOOK_OCR_DEFAULT_TARGET=none`, which the tool overrides only by passing
    `-OcrTarget spark` explicitly.

## Risks & Dependencies

| Risk | Mitigation |
|------|------------|
| The problem books were picked for faults, which favours OCR | Three controls, one known-acceptable and two drawn by seed. The candidate class needs 2 of 3 controls `ocr_better`, and "bad layers only" is its own class. |
| Eight books are a thin sample for a routing rule | The class order puts "keep routing" before the candidate. The candidate is only a candidate: the routing ticket is Joe's, and it names the populations outside the evidence. |
| The transcription is itself a reading by a model (the agent's vision) | Joe checks one passage a book before the seal. The same transcription scores both routes, so its own errors count against both alike. |
| The structure measures favour OCR by construction (F) | Accuracy decides `ocr_better`. Structure alone gives `ocr_structure_only` with its tag, which leads to a structure remedy, not routing. |
| A1 was tuned on | A1 is the smoke book and counts toward nothing (D10). |
| One OCR reading per page (D1) hides the vision model's variation | The question is what production ships, and production reads once. |
| The text route varies between runs (EB-429 open) | The HTML is compared; over 1% gives `provisional`. If PR #285 merges first, one run is enough. |
| Production caches serve an old conversion | The text route uses `-NoCache` and the OCR route `-OcrTarget spark`, and the record refuses a cache hit. |
| A1's saved pages belong to another build | `reused=` shows it. A fresh read costs about 1.7 h and is noted. |
| B5 depends on the R13 data rule | Joe decides J1. Without a yes, a third drawn control takes B5's place. |
| Spark not available during a phase | The run resumes from saved pages. A route that cannot finish is `could_not_assess`, and the report says so. |

## Documentation / Operational Notes

- `preregistration.md` beside the set file says in plain words what was frozen and when, and lists J1 to J6 as Joe
  answered them.
- After the report, CLAUDE.md's "Scan routing (EB-394)" section gets the EB-420 result and the next step, and the
  EB-434 line gets its scope.
- A `docs/solutions/` entry records the method and anything that went wrong.
- Runs go from the main working tree after the tool's PR merges; the data folders exist only there.

## Sources & References

- Ticket: EB-420 (relates to EB-430, Done; EB-434, To Do). Comment 20961 adds Wilson, Mexican Phoenix (B5) and
  Origen.
- Origin of the split: `docs/plans/2026-12-19-001-feat-eb394-route-scans-to-whole-book-ocr-plan.md` (Deferred to
  Separate Tasks).
- Spark measurement discipline: `docs/plans/2026-12-12-001-feat-eb403-spark-measure-then-offload-plan.md`.
- Signals record: `data/batch_reports/eb394-routing/signals-20261219.json`, `library-20261219.json`.
- Bench rows: `data/scan_bench/manifest.json` (A1, A4, A6, B5; Track B, B1 to B6).
- Related: EB-429 (PR #285, the extractor gives the same output every run).
- Review: five reviewers (coherence, feasibility, product, scope, adversarial), 2026-12-21. Their findings are folded
  in above.
