---
title: "feat: Route a scan with no text layer to whole-book local OCR (EB-394)"
type: feat
status: completed
date: 2026-12-19
origin: docs/brainstorms/2026-09-05-local-llm-scanned-pdf-conversion-requirements.md
---

# feat: Route a scan with no text layer to whole-book local OCR (EB-394)

**Ticket:** EB-394 (Phase 2 of Epic EB-391), re-scoped 2026-12-19 with Joe's approval. EB-362 folds in.

## Overview

A PDF with no text layer is converted today by whatever the HTML extractor falls back to. When the text it finds is
under 200 words, it OCRs the page images with Tesseract (SCRUM-148); without Tesseract the book comes out empty. That
book has page text only: no layout decided from the whole book, no linked notes, no pictures cut from the scans. The
whole-book local vision OCR built in EB-412 to EB-416 does all three. On one scan the Spark linked 740 of 769 notes. It
runs only when the caller passes `-UseGemini`.

This plan adds one routing step to `Convert-ToKindle`, run before anything that depends on how the book will be read.
The classifier counts the text on every page. When the book has no text layer by the rule in Unit 1, the conversion
takes the whole-book local OCR route:

- the Spark by default, failing closed;
- saved pages, the book-wide layout, cut pictures and the advisory text check;
- never a paid provider, and never an OCR run without a named machine.

Every other book converts exactly as before, Tesseract fallback included.

The plan also removes or repairs the routes that look as if they OCR a book and do not:

- the EB-349 classifier blocks, which never receive a verdict;
- `-UseOCR` on the Kindle path, which reaches no OCR engine;
- the duplicate classifier gates in `Invoke-EbookPipeline` and `tools/scan_bench.py`, which pass `-UseOCR` for any
  `scan_with_text` verdict;
- the debris-density escalation, which OCRs the book on whatever endpoint is configured instead of the machine EB-416
  chose.

Scans that already carry an OCR text layer (Tier 2) are measured, not routed. That is a separate ticket, decided by a
pre-registered comparison.

## Problem Frame

The origin document (§2.2) found the scanned-PDF path broken by wiring. Since then, EB-412 to EB-416 built a whole-book
OCR that works, but nothing sends a scan to it unless the caller asks. Checked against source on 2026-12-19:

- **`Invoke-EbookPipeline`** classifies the book itself and passes `-UseOCR` for `scan_no_text`, `scan_with_text` and
  `image_only`. The classifier never returns `image_only`. `tools/scan_bench.py` copies that gate.
- **`-UseOCR` on the Kindle path** does three things, none of them OCR:
  - it runs the Tesseract pre-check, which fails the conversion when Tesseract is missing;
  - it stops `Convert-ToKindle` from turning on HTML extraction, so the child runs the legacy pypdf extractor;
  - it passes `--ocr`, which the Kindle-mode child ignores.
- **Tesseract inside the HTML extractor.** `process_kindle_html` already runs Tesseract twice: in step 1d when the text
  is under 200 words, and in step 1e when the text-layer score is 70 or below (SCRUM-148). It reads the Tesseract path
  from config. This is what a no-text scan gets today, as the running row-0 capture shows for A3.
- **`process_kindle_html`'s `classifier_verdict`** is never passed, so both EB-349 blocks in
  `tools/extract_tts_text.py` are dead (EB-362).
- **The debris-density escalation (EB-215, threshold 0.15)** calls `local_vlm_ocr.extract_text_ocr` from inside the
  child. It runs without the EB-416 default target or the end check. It never fires on the corpus: the highest debris
  density across 63 PDFs is 0.029.
- **The converge loop's `'ocr'` strategy** sets `-UseOCR`, so it is a legacy extraction under another name.
- **`batch_qa.py`** passes `--ocr` without `--html-extraction` for scans, which lands on `process_kindle` and does no
  OCR.

`classify_source.py` samples 3 pages. Its `scan_with_text` class covers 32 of the 63 PDFs, and 8 of those are digital:
Python in Easy Steps and Codex Magica among them. A route keyed to that class would OCR digital books whole.

## Requirements Trace

**Routing**

- R1. A PDF with no text layer reaches whole-book local OCR with no OCR switch. On the Spark default, with no flags at
  all, the gate is the two no-text archive scans: The Geographical Pivot (read fresh) and Döllinger (from its saved
  pages). A3, A5 and A7 are under the intake root `F:\Books\_Needs_Review`. A no-flag conversion of A3 must route `ocr`
  and then be refused `intake_source:under_root`, because R13 keeps the intake pile off the Spark. Its content on
  `-OcrTarget r9700` is recorded, not gated. (Re-scope; origin §6 Phase 2 acceptance.)
- R4. Routing is decided by text yield per page, not by OCR debris density. (Re-scope.)

**Safety**

- R5. An automatically routed or forced book:
  - never makes a paid call, including when only `.env` names a paid provider;
  - never runs OCR without a named machine;
  - never moves to another machine or a cloud provider by itself.

  A refusal stops the conversion with a fixed reason code and a hint. (Joe's no-paid rule, 2026-12-11; EB-416.)

**Wiring**

- R3. One classifier makes the decision, where the OCR machine is resolved. The dead `classifier_verdict` parameter
  goes. (EB-362; origin §6 Phase 2.)
- R6. `-UseOCR` on `Convert-ToKindle` forces the OCR route and reaches the OCR. The Tesseract pre-check hard fail goes.
  (Origin §2.2 item 9.)

**Verification**

- R2. Books with a text layer route as before:
  - zero false positives, shown by the Unit 1 live classifier check over the baseline PDFs, the bench, the archive and
    the library;
  - `tools/test_pipeline.py` passes in full;
  - `tests/validate_against_baseline.py` passes 10/10;
  - scan-bench Track B is unchanged against `row0-convert`.
- R7. Integration tests run the real classifier on small synthetic scanned PDFs, and the real helper output reaches
  the decision. They replace the EB-349 tests that re-implement the gate. (Origin §2.2 item 11; re-scope.)

**Harness**

- R8. scan-bench measures the production route. A run names its OCR machine, and a Spark run needs Joe's quiet
  attestation. (Re-scope.)

## Scope Boundaries

- Scans with an OCR text layer (Tier 2) are not routed. In the corpus that is 25 PDFs, including A1, A4, A6, B5 and the
  Genesis baseline book. See Deferred.
- The OCR itself does not change: prompt, batch size, page store, layout, pictures and text check stay as they are. A
  new OCR prompt would make every saved page unusable (EB-412).
- The Tesseract steps 1d and 1e in `process_kindle_html` stay. They are the fallback for books that route to text:
  `classifier_failed`, `-NoAutoOcr`, direct Python runs. A routed book never reaches them, because they sit on the
  standard extraction path.
- The TTS path (`Convert-ToTTS`, `process_pdf`, Tesseract) is unchanged. `-UseOCR` keeps its Tesseract meaning there.
- `detect_pdf_type` (TTS) and `Invoke-TesseractKindleBatch.ps1` (an unintegrated one-off) stay. The origin's "three
  detectors" item is met for the Kindle path only.
- Garbled-font digital books (`(cid:N)`, EB-86) have plenty of characters and route to text. They are out of scope.
- The OCR-artifact phases (`fix_ocr_artifacts`) are not applied to routed books. They target Tesseract's errors;
  whole-book VLM text goes through the EB-412 layout instead. This supersedes origin §6 Phase 2 item 4.
- `classification`, the 3-page signals, `recommended_strategies` and the `Send-ToKindle` scan warning keep their
  meaning. Only the impossible `image_only` entry goes from the warning.
- The converge loop's explicit `'gemini'` and `'vision'` strategies are unchanged. On the local provider they already
  OCR whatever book they are given.
- `batch_qa.py` sweeps keep today's behaviour (`-NoAutoOcr`), so a sweep stays inside its timeouts.
- No booksmith split: the fix is made in place (origin §9 decision 5).

### Deferred to Separate Tasks

- **Tier 2: scans that carry an OCR text layer.** File a new ticket under EB-391 when this plan lands:
  - Compare text-layer conversion with whole-book OCR on A6 (Zeitgeist), A4 (Israelology), A1 or Monumental (its Spark
    pages are already saved) and B5.
  - Measures: text-check claims per page, `ocr_layout` counts, chapters against the printed contents, and an eye check
    of rendered pages.
  - Candidate rules use text-layer signals that can tell a bad layer from a good one: `(cid:N)` density,
    repeated-character runs (A6's `KKKKK`), and the classifier's common-word hit rate. Each is checked first on A1
    (render-verified bad) and the Track B books (good). `score_text_layer_quality` is not one of them: it scores both
    A1's corrupt layer and A5's near-empty one at 100.
  - The pass marks are written down before any run (the EB-366 discipline). A failed arm is `could_not_assess`, never a
    value.
- **A guard against publishing a near-empty book.** Many pages with almost no words would give a fixed-code failure
  instead of a published book, on every path, including direct runs and `-NoAutoOcr`. It needs its own calibration on
  picture books. A separate small ticket.
- **The `scan_producers` case bug in `classify_source.py`.** The configured names are capitalised and the producer
  string is lowercased, so producer matching never works. Fixing it changes the `classification` other readers see,
  though not the route.
- **Harness command strings and timeouts.** Separate fixes:
  - `tools/test_pipeline.py` and `tools/batch_qa.py` build double-quoted `-Command` strings, open to `“ ”`, `$` and
    backtick (the EB-392 class);
  - `batch_qa.py`'s KFX call times out without killing the process tree.

## Context & Research

### Relevant Code and Patterns

- **`module/EbookAutomation.psm1`**
  - `Convert-ToKindle`, in order:
    1. the OCR-switch block that sets `$NoCache`;
    2. the HTML auto-enable (`-not $UseOCR`);
    3. `$extractionPath`;
    4. the Tesseract pre-check;
    5. the EB-416 default target (`Get-EbookOcrDefaultTarget`);
    6. the EB-407 start check, including the R13 `check-input` for the Spark;
    7. the end check before Calibre;
    8. `$failResult`.
  - `Get-EbookOCRProvider`: reads the process environment and config only, never `.env`.
  - `Invoke-EbookPipeline`:
    - the Kindle step's classifier gate;
    - TTS runs before Kindle;
    - the archive rule `$anySuccess = $ttsOk -or $kindleOk`;
    - `Test-FullChainSucceeded`;
    - `failed-books.json` with its 3-strike skip.
  - `Send-ToKindle`: the warning for a raw scan sent by email.
  - `Invoke-ConvergeLoop`:
    - `$classification` is a subset from `preflight_analysis.py` and carries no route;
    - the preflight profile and structural flags (the `scan_no_text` recipe adds `--skip-footnotes`);
    - the strategy table (`'ocr'` = `UseOCR`);
    - the EB-349 Gemini auto-enable branch;
    - `NoCache = $true` on every iteration, which makes `$ocrFresh` true.
- **`tools/classify_source.py`**
  - `classify_pdf`;
  - `_load_config`, which reads the `classify` block of `config/settings.json`. That block's `enabled` key is never
    read;
  - `_signal_image_vs_text`, which already opens the PDF with PyMuPDF;
  - the CLI prints indented JSON.
- **`tools/extract_tts_text.py`**
  - `process_kindle_html`:
    - the `classifier_verdict` parameter and the two EB-349 blocks;
    - the EB-215 debris escalation;
    - SCRUM-148 steps 1d and 1e.
  - The kindle-mode dispatch: `--ocr` without `--html-extraction` runs `process_kindle`.
  - `--use-local-ocr`: sets `EBOOK_OCR_PROVIDER=local` after `.env` is loaded, and sets `use_gemini`.
  - `load_dotenv(override=False)` at import.
- **`tools/scan_bench.py`**
  - `MIRROR_SWITCHES`, `OCR_GATE_CLASSES`, `CONVERT_TOKINDLE_CALL_PARAMS`;
  - `build_convert_command`, `classify_source`;
  - `scaled_convert_timeout` and the manifest's `timeout_overrides`;
  - the contract tests in `tests/test_scan_bench.py`, which compare these with the psm1 text.
- **`tools/llm_targets/pins.py`:** `pinned_env` sets `EBOOK_OCR_DEFAULT_TARGET=none` for harnesses.
- **Patterns to mirror:**
  - EB-416's default target: a config key, a fixed reason code, a hint, no fallback.
  - EB-407's refusal codes (`conflict:<switch>`, `unavailable:<reason>`).
  - The pipeline gate, which joins all stdout lines before `ConvertFrom-Json`.
  - `tests/Convert-ToKindle.Targets.Tests.ps1`, which mocks `Invoke-LlmTargetCli` and `Start-Process` and records each
    child's arguments and environment.

### Measurements (2026-12-19, counts only)

`data/batch_reports/eb394-routing/signals-20261219.json` covers 63 PDFs: the 13 bench books and the 50 archive books,
with no book text. Ten of the 63 are duplicates by sha, so about 53 books are distinct.

A page counts as low-text when `len(page.get_text().strip()) < 50`, using PyMuPDF's default text mode.

- **The rule separates them.** Exactly A3, A5 and A7 from the bench, and Döllinger and The Geographical Pivot from the
  archive, have 96–100% of their pages low-text. Every other PDF is at or below 18.7% (Bain), and the 10 baseline books
  are at or below 8.3%. There is no false positive and a wide margin.
- **The library.** Every PDF under `F:\Books`, de-duplicated by size and page count: 435 distinct, 7 unreadable or
  password-protected, measured in 207 s, counts only.
  - The rule routes 21, all at 0.96 or above. 14 of them are under the intake root.
  - Nothing lies between 0.70 and 0.96. 404 are below 0.20.
  - 10 are between 0.20 and 0.90. The highest are workbooks and filled-in forms, not scanned books.
  - An alternative rule, "text on at most max(1, 10%) of pages", routes one more: a 2-page form.
- **Scans with an OCR layer.** 25 PDFs have a full-page image under invisible text on at least 85% of their sampled
  pages, and none of them routes. `score_text_layer_quality` cannot help decide them: it gives 100 to A1, whose layer
  the manifest records as render-verified corrupt, and 100 to A5, which is 99.8% empty. Tier 2 needs other signals
  (see Deferred).
- **Cost of a full per-page pass with PyMuPDF.** 1.5 s on A2 (968 pages), 1.3 s on A4 (1,102), 0.2 s on A3. No
  sampling is needed.
- **Debris density.** The highest on any of the 63 is 0.029, against the EB-215 threshold of 0.15.
- **Locations.** A3, A5, A7 and B5 are under the intake root `F:\Books\_Needs_Review`, and `intake_input_check`
  refuses them for the Spark. The two archive scans are not under an intake root.

### Institutional Learnings

- `docs/solutions/best-practices/ocr-success-is-not-book-success-check-who-read-it-and-what-was-built-2026-12-16.md`:
  `result=ok` is not book quality. Acceptance counts the call-log lines per page and per endpoint, greps for "falling
  back", and compares the heading list with the printed contents.
- `docs/solutions/best-practices/pictures-of-a-scanned-book-are-cut-from-the-scan-by-rule-2026-12-18.md`: a test of a
  rule does not show that the caller passes the rule its input. Every value wired into `Convert-ToKindle` gets a test
  that fails when the wiring is removed, and each rule is made to fail on purpose.
- `docs/solutions/best-practices/layout-of-a-scanned-book-is-decided-from-the-whole-book-2026-12-17.md`: read the
  `ocr_layout` counts first. One warning was lost between the Python and PowerShell sides while both sides' tests
  passed, so test across that boundary.
- `docs/solutions/eb370-header-bleed-batch-guard.md`: "Borrow the gate, not the blind spot." Check a gate for zero
  false positives on artifacts already on disk before trusting it.
- `docs/solutions/eb392-phase0-provenance-adaptive-ctx-scan-bench-2026-09-06.md`: harness pins use `""`, never
  deletion. scan-bench's OCR machine belongs in its run metadata.
- `docs/solutions/best-practices/measurement-harness-null-equals-null-false-agreement-2026-12-12.md`: for Tier 2, a
  failed arm is `could_not_assess`.
- `docs/solutions/eb340-full-vqa-batch-findings-2026-05-29.md` (F4, Zeitgeist) and
  `docs/solutions/eb340-vqa-sweep2-findings-2026-06-01.md` (Monumental's text layer scored 12) are the motivating
  cases. Both books carry a text layer, which puts them in Tier 2.

## Key Technical Decisions

- **The route is decided in `Convert-ToKindle`, not in the child.** That is where the OCR machine is resolved: the
  EB-416 default, the EB-407 start check, the R13 intake check, and the end check before Calibre. A decision made in the
  child would come too late to direct the OCR. A direct Python run therefore gets no route, the same as it gets no
  default target today.
- **EB-362 closes by removing the dead parameter, not by plumbing it.** The verdict is acted on where the machine is
  resolved, so the extractor never needs it. This departs from the EB-362 comment of 2026-12-19, which said the verdict
  would reach the extractor. Correct that comment when this lands.
- **The rule is text yield over every page.** Route `ocr` when at least 90% of pages are low-text (`low_text_share >= 0.90`).
  - Nothing measured lies between 0.70 and 0.96, so any threshold in that gap separates the books seen.
  - 0.90 leans toward not OCR'ing. A false positive costs hours of machine time; a miss falls back to
    today's Tesseract result.
  - A book at 0.20 or above that routes to text gets its route line at WARN, with its counts, since some of its
    pages may be scans that are not read. That is 10 of 435 library PDFs.
  - The thresholds live in the `classify` block of `config/settings.json`, beside the classifier's other
    thresholds. `classification` and the 3-page signals are unchanged for their other readers.
- **A routed book is read by `--use-local-ocr`, with HTML extraction.** The flag pins `EBOOK_OCR_PROVIDER=local` in the
  child after `.env` is loaded, so a paid provider named only in `.env` cannot reach a routed book. Everything else
  already keys off `use_gemini`:
  - the default target;
  - fail closed;
  - the extraction-cache bypass and saved-page reuse;
  - layout, pictures and the text check.

  The book's `extraction_path` is recorded as `ocr`.
- **`-UseOCR` forces the OCR route.** The routing step turns it into the OCR route and clears `$UseOCR` before HTML
  extraction is decided, so the child gets `--html-extraction --use-local-ocr`. Because it is forced, the classifier is
  not called. The Tesseract pre-check, and the `--ocr`/`--tesseract-path`/`--poppler-path` arguments, leave the Kindle
  child.
- **Refusals stop the conversion; nothing moves.** Each is a fixed code with a hint:
  - `route:paid_provider`: the OCR provider in the process environment or config is not local. Hint: pass `-UseGemini`
    to choose the paid provider explicitly.
  - `route:no_target`: no OCR machine resolves, either because the default is `none` or because the harness pin sets
    it. Hint: `-OcrTarget r9700|spark`.
  - The EB-416 default refused (`unavailable:...`, `not_cleared`, `intake_source:...`): it stops exactly as EB-416 does.
    The hints are `-OcrTarget r9700`, and `-NoAutoOcr` for today's Tesseract result.
  - A no-flag conversion of a no-text scan now either OCRs the book or stops with a reason. It no longer quietly
    publishes Tesseract text.
- **One off-switch: `-NoAutoOcr`.**
  - It skips the classifier, routes to text, and gives today's result, Tesseract fallback included.
  - On a PDF it also sets `$NoCache`, so neither the pattern-db result cache nor the child's extraction cache can
    return an earlier OCR'd book.
  - There is no config key or environment variable: no harness needs routing off, and a global off would only bring
    back the result this plan replaces.
- **Explicit OCR switches skip routing:** `-UseGemini`, `-UseVision`, `-GeminiRemediate`, `-OcrPages`,
  `-DirectConversion`. The caller has decided, and EB-416 behaviour is unchanged for them. A text-strategy switch
  (`-ForceColumns`, `-UseHtmlExtraction`) does not skip routing, because no text strategy can read a page with no text.
  The route line says so when one was given.
- **A classifier failure routes to `text` with reason `classifier_failed`, logged at WARN.** Failures include a crash,
  a timeout of about 60 s, unparseable output, 0 pages, a missing interpreter, or a PDF that needs a password.
  Encryption is tested with `needs_pass`, so a PDF with only an owner password is classified normally. A broken
  classifier must never block a digital book, and the Tesseract fallback still applies.
- **The EB-215 debris escalation becomes a warning.** It logs the density, keeps the text output, and names the Tier 2
  ticket, since whole-book OCR of a text-layer book is unmeasured. Making it directed would need the child to exit and
  PowerShell to start the book again, for a trigger that never fires on the corpus.
- **Converge loop.**
  - It calls the route helper once at start. Its preflight `$classification` carries no route, and preflight can be
    skipped.
  - Route `ocr`: one OCR iteration. It binds no `NoCache`, so saved pages are reused. It applies no preflight profile
    or structural flags, because the `scan_no_text` recipe's `--skip-footnotes` would drop the notes EB-412 links.
  - Route `text`: the `'ocr'` strategy is dropped with a log line naming Tier 2.
  - The EB-349 paid-Gemini auto-enable branch and `classifier_escalation.auto_gemini_on_scan` go.
- **Pipeline.**
  - It forwards `-UseOCR` to `Convert-ToKindle` only for PDFs, so an EPUB is never refused for it, and keeps
    `-UseOCR:$UseOCR` for TTS.
  - A Kindle result with `Route = 'ocr'` that did not succeed (refused, or OCR failed) keeps the original in the inbox
    and takes one strike in `failed-books.json`. The existing 3-strike skip bounds the retries, and the summary gives
    the reason.
  - `Route` is set on `$failResult` as soon as the route is decided, so every later refusal or failure site carries it
    with no change at that site.
- **scan-bench.**
  - It passes no OCR switch, `-OcrTarget <target>` and `-NoTextCheck` (the text check is measured on its own, under
    EB-411).
  - `--ocr-target r9700|spark` is required for real runs and recorded in `run-meta.json`. A Spark run needs
    `--quiet-attested-by`.
  - Routed rows get a timeout scaled by page count.
  - Each row records its route.
  - `compare` prints each run's OCR target. A baseline with no target (`row0-convert`) compares on its text-routed
    rows.

## Open Questions

### Resolved During Planning

- *Is Tesseract still a route on the Kindle path?* Only as the SCRUM-148 fallback inside the extractor, for books that
  route to text. It is never chosen as the OCR route, and the pre-check hard fail goes. Tesseract stays for TTS.
- *Sampling or a full pass?* A full pass. It takes at most 1.5 s on the largest bench book.
- *Should harnesses pin routing off?* No. `pins.pinned_env` sets the default target to `none`, so a routed book in a
  harness is refused `route:no_target`. It is never OCR'd unasked.
  - `test_pipeline`'s KFX step goes through `Convert-ToKindle`, and its corpus books never route.
  - `batch_qa` passes `-NoAutoOcr`.
  - scan-bench names its target.
  - The false-positive guard is the Unit 1 live classifier check, not a harness side effect.
- *The inbox after a refusal.* `Invoke-EbookPipeline` archives the original whenever TTS or Kindle succeeded, so a
  refused routed book would leave the inbox for good. It now stays, bounded by the 3-strike skip.
- *The intake pile.* R13 keeps `F:\Books\_Needs_Review` off the Spark, and this plan does not change that. The Spark
  gate uses archive scans. Copying a book out of the intake pile to get around R13 is not done. Whether A3 should be
  filed out of `_Needs_Review` is Joe's library decision.

### Deferred to Implementation

- Where exactly the routing step sits in `Convert-ToKindle`. It must come after the input path and extension are
  resolved, and before the OCR-switch `$NoCache` block, the HTML auto-enable, `$extractionPath`, the removed pre-check
  and the EB-416 default. The existing order puts the OCR-switch block before glob resolution, so some lines may need
  reordering.
- How the helper runs the classifier with a hard timeout: a small helper, or `Invoke-LlmTargetCli`'s pattern. Either
  way, the classifier prints indented JSON, so the helper joins every stdout line before parsing. The alternative is a
  compact single-line output mode in `classify_source.py`.
- The page-scaled timeout for routed bench rows. Measured: the Spark read 498 pages in a little over two hours.

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation specification.
> The implementing agent should treat it as context, not code to reproduce.*

The routing step in `Convert-ToKindle` runs in this order:

| Input | Route | Classifier called | Result |
|---|---|---|---|
| Not a PDF, no `-UseOCR` | none | no | converts as today |
| Not a PDF, `-UseOCR` | — | no | refused `route:not_pdf` |
| `-UseOCR` and `-NoAutoOcr` | — | no | refused `conflict:NoAutoOcr` |
| `-UseGemini`, `-UseVision`, `-GeminiRemediate`, `-OcrPages` or `-DirectConversion` | `caller` | no | converts as today (EB-416 rules) |
| `-UseOCR` | `ocr`, reason `forced` | no | continues as an OCR route (rows below) |
| `-NoAutoOcr` | `text`, reason `off` | no | converts as today; `$NoCache` set |
| Classifier fails (any cause above) | `text`, reason `classifier_failed` (WARN) | yes | converts as today |
| Text layer by the rule | `text`, reason `text_layer` | yes | converts as today |
| No text layer by the rule | `ocr`, reason `no_text_layer` | yes | continues as an OCR route (rows below) |
| OCR route, process or config provider not local | — | — | refused `route:paid_provider` |
| OCR route, no `-OcrTarget` and no default target | — | — | refused `route:no_target` |
| OCR route, target resolves | `ocr` | — | `--html-extraction --use-local-ocr`; EB-407 checks; fail closed |

One log line per conversion, for example: `Kindle: route=ocr reason=no_text_layer low_text_pages=765/765`. The result
object carries `Route` and `RouteReason`, and `$failResult` carries `Route` from the moment the route is decided.

## Implementation Units

```mermaid
graph TD
  U1[Unit 1: classifier route] --> U2[Unit 2: Convert-ToKindle routing step]
  U2 --> U4[Unit 4: callers]
  U2 --> U5[Unit 5: scan-bench]
  U2 --> U3[Unit 3: extractor dead paths]
  U4 --> U6[Unit 6: docs and acceptance]
  U5 --> U6
  U3 --> U6
```

**PR grouping.**

- Unit 1 lands first, on its own.
- **Units 2, 4 and 5 land in one PR.** Unit 2 changes what `-UseOCR` means. `Invoke-EbookPipeline`'s gate (Unit 4) and
  scan-bench's copy of it (Unit 5) pass `-UseOCR` for every `scan_with_text` verdict. Either one left in place would OCR
  digital books whole, and the scan-bench contract tests compare its constants with the pipeline's call site.
- Unit 3 follows as its own PR. It needs the full regression.
- Before the PR with Units 2, 4 and 5 merges, `row0-convert` is promoted: the before-routing record, landed by PR from
  a worktree.

- [x] **Unit 1: The classifier decides the route from text yield per page**

**Goal:** `classify_pdf` returns `route` (`ocr` or `text`) and `route_reason`, plus `pages_total`, `low_text_pages` and
`low_text_share`, counted over every page with PyMuPDF.

**Requirements:** R1, R2, R3, R4

**Dependencies:** None

**Files:**
- Modify: `tools/classify_source.py`
- Modify: `config/settings.json` (the `classify` block: `route_low_text_chars` 50, `route_min_low_text_share`
  0.90, `route_warn_low_text_share` 0.20)
- Create: `tests/test_classify_source_route.py`

**Approach:**
- Add a full-document per-page signal beside the existing ones. `classification`, `confidence`, `flags` and
  `recommended_strategies` stay as they are.
- These give `route: text` with reason `classifier_failed`, and never divide by zero:
  - 0 pages;
  - a file that fails to open;
  - `needs_pass`.
- The CLI's JSON output gains the same fields, and every existing key stays.

**Execution note:** Write the synthetic-PDF tests first. Then break the rule on purpose, with an off-by-one or an
inverted share, and confirm that a test fails.

**Patterns to follow:** the existing `_signal_*` functions and the PyMuPDF handling in `_signal_image_vs_text`.

**Test scenarios:**
- Happy path: a 4-page PDF of rendered page images with no text layer gives `route=ocr`, `no_text_layer`,
  `low_text_pages=4`.
- Happy path: a 4-page PDF with real text on every page gives `route=text`, `low_text_share=0.0`.
- Edge case: the boundary cases of the rule. 9 image pages and 1 text page (0.90) gives `ocr`. 8 and 2 (0.80) gives `text`
  with the mixed-pages flag. A text cover with 4 image pages (0.80) gives `text`, recorded so that a later
  change to the rule shows up.
- Edge case: a page with 49 characters counts as low-text; a page with 50 does not.
- Edge case: a 1-page image PDF gives `ocr`, and a 1-page text PDF gives `text`.
- Edge case: a scan with an invisible OCR text layer (an image under invisible text) gives `text`. Tier 2 is not
  routed.
- Error path: a corrupt file, an empty file and a PDF that needs a password each give `route=text`,
  `classifier_failed`, with no exception. A PDF with only an owner password is classified normally.
- Integration: the CLI on a synthetic no-text PDF prints JSON with `route`, and every pre-existing key is still
  present.
- Live (skipped unless `EB394_LIVE=1`):
  - over the bench manifest and `archive/*.pdf`, exactly A3, A5, A7 and the two archive scans give `ocr`;
  - every PDF in `tests/expected_baselines.json` gives `text`;
  - counts match `data/batch_reports/eb394-routing/signals-20261219.json`.

**Verification:** the synthetic tests pass, and fail when the rule is broken on purpose. The live check returns
exactly 5 `ocr` routes over the 63 PDFs.

**Result (PR #264, 2026-12-19):** merged. The live check gave exactly 5 `ocr` routes over the 63 PDFs, and every
baseline PDF routes `text`.

- [x] **Unit 2: One routing step in `Convert-ToKindle`**

**Goal:** `Convert-ToKindle` decides the route once, before anything that depends on it, and acts as the decision
table says.

**Requirements:** R1, R3, R5, R6, R7

**Dependencies:** Unit 1

**Files:**
- Modify: `module/EbookAutomation.psm1`:
  - `Convert-ToKindle`;
  - a new helper that runs the classifier with a timeout and returns the route object;
  - the `-NoAutoOcr` parameter and its help;
  - the `.EXAMPLE` and `.PARAMETER UseOCR` text.
- Modify: `feature-manifest.json` (the new helper)
- Modify: `tests/Convert-ToKindle.Targets.Tests.ps1`, `tests/Convert-ToKindle.BookDetails.Tests.ps1` (mock the helper,
  because their stub interpreter would otherwise give `classifier_failed` and an extra WARN)
- Create: `tests/Convert-ToKindle.Route.Tests.ps1`

**Approach:**
- The helper is the only caller of the classifier on the Kindle path, so Pester can mock it.
- Route `ocr`:
  - clears `$UseOCR` and sets `$UseGemini` before the OCR-switch block;
  - passes `--use-local-ocr` instead of `--use-gemini` to the child;
  - lets HTML extraction turn on as it does for `-UseGemini`.
- Remove the Tesseract pre-check. Remove the `--ocr`, `--tesseract-path` and `--poppler-path` arguments from the Kindle
  child. The extractor's SCRUM-148 steps read Tesseract from config, as they do today.
- Add the route line, `Route` and `RouteReason` on the result, and `Route` on `$failResult`.
- Explicit `-OcrTarget` combines with routing: the route decides whether OCR happens, and the target names the machine.
  On a book that routes to text, `-OcrTarget` is logged as unused.

**Execution note:** Test-first, against the existing harness shape. For every wired value (route, provider check,
target check, switch), remove the wiring once and watch the test fail.

**Patterns to follow:**
- the EB-416 default-target block: its log line, its refusal and `$ocrDefaultHint`;
- the EB-407 refusal codes;
- `tests/Convert-ToKindle.Targets.Tests.ps1`.

**Test scenarios:**
- Happy path: the route helper returns `ocr`:
  - the child gets `--html-extraction --use-local-ocr` and no `--use-gemini`;
  - the EB-416 resolve call is made;
  - the log carries `route=ocr reason=no_text_layer`.
- Happy path: the route helper returns `text`. The child gets `--html-extraction`, with no OCR argument and no resolve
  call.
- Happy path: `-UseOCR` alone, with no `-UseHtmlExtraction`. The child gets `--html-extraction --use-local-ocr`, and
  the helper is not called.
- Edge case: `-NoAutoOcr` gives `route=text reason=off`. The helper is not called, and `--no-cache` reaches the child.
- Edge case: `-UseGemini`, `-UseVision`, `-GeminiRemediate`, `-OcrPages` and `-DirectConversion` each give
  `route=caller`, and the helper is not called.
- Edge case: an EPUB with no switches gets no route step. An EPUB with `-UseOCR` is refused `route:not_pdf`.
- Edge case: `-ForceColumns` on a book that routes `ocr` still goes to OCR, and the route line names the ignored
  switch.
- Edge case: `-OcrTarget r9700` on a book that routes `text` converts as text and logs the target as unused.
- Edge case: a book that routes `text` with `low_text_share` 0.35 logs its route line at WARN with the counts.
- Error path: the helper reports `classifier_failed`. The book converts as text and a WARN is logged.
- Error path: route `ocr` with `EBOOK_OCR_PROVIDER=gemini` in the process environment is refused
  `route:paid_provider`. No child starts and no resolve call is made.
- Error path: route `ocr` with `EBOOK_OCR_DEFAULT_TARGET=none` and no `-OcrTarget` is refused `route:no_target`. No
  child starts.
- Error path: route `ocr` with the default target refused (`unavailable:...`). The conversion stops before any child
  starts, the hints name `-OcrTarget r9700` and `-NoAutoOcr`, and nothing falls back.
- Error path: route `ocr` on an input the R13 check refuses gives `intake_source:...`, with the same hints.
- Error path: `-UseOCR -NoAutoOcr` is refused `conflict:NoAutoOcr`.
- Error path: every refusal after the route is decided returns a result whose `Route` is `ocr`.
- Integration (seam): the real Python classifier (no mock) on synthetic 2-page PDFs, with the child mocked:
  - a no-text PDF gives child arguments carrying `--use-local-ocr`;
  - a text PDF gives arguments that do not.

  This proves the real helper output reaches the decision, including the multi-line JSON.
- Integration: with Tesseract absent from config and PATH, `-UseOCR` no longer fails the conversion.

**Verification:** the Pester route tests pass, the updated `Targets` and `BookDetails` tests pass, and
`tools/verify-manifest.ps1` is clean.

**Result (PR #266, with Units 4 and 5, 2026-12-19):** merged after `row0-convert` was promoted (PR #265). The quick
regression gave 56 of 56 (8 books and 48 unit checks).

- [x] **Unit 3: The extractor loses its dead and undirected OCR paths**

**Goal:** `process_kindle_html` no longer starts a vision OCR by itself, and its dead parameter goes.

**Requirements:** R3, R4, R5, R7

**Dependencies:** Unit 2

**Files:**
- Modify: `tools/extract_tts_text.py`:
  - remove the `classifier_verdict` parameter and both EB-349 blocks;
  - turn the EB-215 escalation into a warning naming the Tier 2 ticket;
  - make kindle-mode `--ocr` without `--html-extraction` log that it runs the legacy pypdf extractor and is not OCR.
- Modify: `config/settings.json` (remove `classifier_escalation`; `ocr_escalation.threshold` stays as the warning's
  threshold)
- Modify: `tests/test_directed_ocr_conversion.py`, `tests/test_local_vlm_ocr.py` (the debris-escalation tests)
- Modify: `tools/test_gemini_ocr.py` (remove `TestEB349ClassifierDrivenEscalation`)
- Modify: `tools/test_preflight.py` (remove `TestEB349ClassifierEscalation`)
- Create: `tests/test_kindle_scan_no_route_in_child.py`

**Approach:**
- After the change, every whole-book vision OCR call in `process_kindle_html` comes from an explicit `use_gemini` or
  `use_vision`, which `Convert-ToKindle` sets and directs.
- The SCRUM-148 Tesseract steps 1d and 1e are untouched.

**Execution note:** any change to `extract_tts_text.py` requires the full `tools/test_pipeline.py` run (Unit 6).

**Patterns to follow:** `_stop_if_directed` and the EB-413 directed-failure tests in
`tests/test_directed_ocr_conversion.py`.

**Test scenarios:**
- Happy path: `process_kindle_html` on a synthetic 2-page no-text PDF with no OCR switch:
  - makes no call to `local_vlm_ocr.extract_text_ocr` (a stand-in raises if called);
  - reaches the SCRUM-148 step (Tesseract stubbed).
- Happy path: with `use_gemini` and a stand-in OCR that returns two pages of text:
  - the EB-412 layout runs;
  - the result carries `ocr_layout` and `ocr_book`.

  This covers a 2-page book.
- Edge case: debris density forced to 0.9 on a text book. The warning is logged and names the Tier 2 ticket, no vision
  OCR call is made, and the text output is kept.
- Edge case: kindle mode with `--ocr` and no `--html-extraction` logs that it runs the legacy extractor.
- Regression: `process_kindle_html` no longer accepts `classifier_verdict`. A grep test asserts the name is gone from
  the module and from every caller.

**Verification:** the new and updated tests pass. The full pytest suite passes with only the two known deselections:
`tests/test_fingerprint_detector.py::test_integration_mapreduce_a2_report_flagged` and
`tests/test_vision_provider_phase1.py::test_build_report_uses_provider_cost`. Both also fail on master.

**Result (PR #267, 2026-12-19):** merged.
- Tests: 10 new tests; deliberate breaks of the rule (mutations) caught 6 of 6; full pytest gave 3774 passed and 9
  skipped, with the 2 known deselections (EB-400); full `test_pipeline.py` passed.
- Departure: `tools/test_preflight.py` keeps its class, renamed `TestScanNoTextRecipeNamesPaidPass` with corrected
  docstrings, because `_generate_recipe` is live code; the paid recipe is only recommended, never run.
- `classifier_escalation` left `config/settings.json` with Unit 4. `tests/test_local_vlm_ocr.py` needed no change.
- Genesis failed its KFX step twice on this branch, then passed (8 of 8). The cause was not this change. The HTML
  given to Calibre was byte-identical to master's. The failure came from Kindle Previewer's "Enhanced Typesetting
  not supported" retry, which sometimes hangs, and `Convert-ToKindle` waits on Calibre with no time limit (EB-423).

- [x] **Unit 4: The callers stop deciding the route themselves**

**Goal:** `Invoke-EbookPipeline`, `Invoke-ConvergeLoop`, `Send-ToKindle` and `batch_qa.py` leave the decision to
`Convert-ToKindle`.

**Requirements:** R2, R3, R5, R6

**Dependencies:** Unit 2 (same PR)

**Files:**
- Modify: `module/EbookAutomation.psm1`:
  - `Invoke-EbookPipeline`:
    - remove its classifier gate;
    - forward `-UseOCR` only for PDFs;
    - add the `-OcrTarget` and `-NoAutoOcr` pass-throughs;
    - keep a failed routed original in the inbox, with one strike.
  - `Invoke-ConvergeLoop`: the route decision described under Key Technical Decisions, and removal of the EB-349
    branch.
  - `Send-ToKindle`: drop `image_only` from the warning's class list.
- Modify: `config/settings.json` (remove `classifier_escalation`, if Unit 3 has not already)
- Modify: `tools/batch_qa.py`:
  - stop passing `--ocr` to its extraction step, and always pass `--html-extraction`;
  - pass `-NoAutoOcr` on its `Convert-ToKindle` call.
- Modify: `tests/Invoke-EbookPipeline.ProfileForwarding.Tests.ps1`
- Create: `tests/Invoke-EbookPipeline.Route.Tests.ps1`, `tests/Invoke-ConvergeLoop.Route.Tests.ps1`,
  `tests/test_batch_qa_route.py`

**Approach:** removing the pipeline gate is what keeps the 8 digital `scan_with_text` books off the OCR route.

**Patterns to follow:**
- the SCRUM-317 `Test-FullChainSucceeded` gate;
- the existing `failed-books.json` strike logic;
- the existing forwarding tests.

**Test scenarios:**
- Happy path (pipeline):
  - a PDF reaches `Convert-ToKindle` (mocked) with no `-UseOCR`;
  - the pipeline makes no classifier call.
- Happy path (pipeline): with `-UseOCR`:
  - a PDF gets `-UseOCR`;
  - an EPUB in the same run does not;
  - TTS still gets `-UseOCR`.
- Happy path (pipeline): `-OcrTarget r9700` and `-NoAutoOcr` are forwarded.
- Error path (pipeline): TTS succeeds and the Kindle result has `Route='ocr'` and is not successful (refused or
  failed):
  - the original stays in the inbox;
  - it is not marked processed;
  - one strike is recorded;
  - the third strike skips it as today.
- Happy path (converge): the route helper is mocked to return `ocr`:
  - the loop runs one OCR iteration;
  - it runs no text-strategy iteration;
  - that iteration binds no `NoCache` and carries no `NoFootnotes` or `--skip-footnotes`.
- Happy path (converge): the route is `text` and the recommended strategies include `ocr`. The `ocr` strategy is not
  run, and a log line names Tier 2.
- Edge case (converge): the paid provider is configured and `classifier_escalation` is absent from config. The loop
  still only recommends, and never auto-enables.
- `batch_qa`:
  - a scan row runs the extractor with `--html-extraction`, never `--ocr`;
  - its KFX call carries `-NoAutoOcr`.

**Verification:**
- The Pester and pytest suites pass.
- A grep finds no `image_only` and no `auto_gemini_on_scan` in `module/` or `tools/`.

**Result (PR #266, 2026-12-19):** merged with Unit 2. The scheduled pipeline task's 1-hour limit cannot hold a
whole-book OCR (EB-422; the pipeline task is not registered on this machine today).

- [x] **Unit 5: scan-bench measures the production route**

**Goal:** the harness's conversion call matches the pipeline's call, every run names its OCR machine, and routed rows
can finish.

**Requirements:** R2, R8

**Dependencies:** Unit 2 (same PR as Units 2 and 4)

**Files:**
- Modify: `tools/scan_bench.py`:
  - remove `OCR_GATE_CLASSES` and the `-UseOCR` mirror;
  - update `MIRROR_SWITCHES` and `CONVERT_TOKINDLE_CALL_PARAMS`;
  - add `--ocr-target` on `run` and `preflight`;
  - add `-NoTextCheck` to the conversion call;
  - give routed rows a page-scaled timeout;
  - record the route per row;
  - show the OCR target in `compare`.
- Modify: `tests/test_scan_bench.py` (the contract tests and the new behaviour)
- Modify: `data/scan_bench/README.md`

**Approach:**
- The bench passes `-OcrTarget <target>`. `pins.pinned_env` still sets `EBOOK_OCR_DEFAULT_TARGET=none`, so the named
  target is the only machine.
- `--ocr-target spark` requires `--quiet-attested-by NAME` and records it.
- A Spark run refuses the intake-root rows (A3, A5, A7, B5) by R13. They are recorded as refused rows with the code,
  not as crashes.
- A dry run needs no target.
- The first run after this change uses a new label. `row0-convert` stays the before-routing record.

**Patterns to follow:**
- the EB-406 tools' `--quiet-attested-by` handling;
- the existing contract tests, which compare the constants with the psm1 text;
- `scaled_convert_timeout` and the manifest's `timeout_overrides`.

**Test scenarios:**
- Contract: the bench's call-site parameter list equals the pipeline's `Convert-ToKindle` call-site parameters, and
  the bench passes no `-UseOCR`.
- Happy path: `run --ocr-target r9700` builds commands carrying `-OcrTarget r9700 -NoTextCheck`, and `run-meta.json`
  records the target.
- Error path: a real `run` without `--ocr-target` exits 3. `--ocr-target spark` without `--quiet-attested-by` exits 3.
- Happy path: a row whose result carries `Route='ocr'` records the route and reason, and gets the page-scaled timeout.
- Happy path: a row refused `intake_source:under_root` is recorded with that code, and the run continues.
- Happy path: `compare` shows each run's OCR target. Against a baseline with no target, it compares the text-routed
  rows and names the gap.

**Verification:** `tests/test_scan_bench.py` passes, with `SCAN_BENCH_LIVE=1` as well.

**Result (PR #266, 2026-12-19):** merged with Unit 2. `preflight --ocr-target r9700` passed its 30 checks.

- [x] **Unit 6: Docs, the full regression, and the acceptance runs**

**Goal:** the change is documented and proven on real books.

**Requirements:** R1, R2, R8

**Dependencies:** Units 1–5 merged to master; `row0-convert` promoted

**Files:**
- Modify: `CLAUDE.md` (a short "Scan routing (EB-394)" section; the LLM targets and Scan-Bench sections)
- Modify: `docs/plans/2026-12-19-001-feat-eb394-route-scans-to-whole-book-ocr-plan.md` (tick units; record results)
- Create: a `docs/solutions/` entry (ce:compound)

**Approach:** run from the main working tree, never a worktree. Allow an afternoon; the A3 run on the R9700 is
optional.

1. Full `tools/test_pipeline.py`. Its KFX step goes through `Convert-ToKindle`, so its log shows `route=text` for every
   corpus book.
2. `tests/validate_against_baseline.py`: 10/10.
3. The `EB394_LIVE=1` classifier check over the 63 PDFs.
4. The Geographical Pivot with no flags, on the Spark default. Check:
   - `route=ocr`;
   - the call-log lines show one Spark endpoint, and pages equal the page count;
   - no "falling back";
   - the `ocr_layout` counts: `contents_entries` against `contents_matched`, `unaccounted_lines` 0, and
     `broken_off_pages` looked at on the rendered pages.
5. Döllinger with no flags, on the Spark default: `route=ocr`, with `ocr-target end ... result=ok reused=` equal to its
   pages.
6. A3 with no flags: `route=ocr`, then refused `intake_source:under_root`, with the hints.
7. Optional, recorded and not gated: A3 with `-OcrTarget r9700` (about 2–3 hours). Record chapters and the
   `ocr_layout` counts.
8. A scan-bench run of Track B with `--ocr-target r9700` against `row0-convert`: no row changes.

**Test expectation:** none here beyond the runs. This unit verifies the units above.

**Verification:**
- Every run is recorded in an EB-394 Jira comment, with counts only.
- The Tier 2 ticket is filed with its pre-registered measures.
- The EB-362 comment is corrected and EB-362 is closed.

**Result (2026-12-19, from the main tree on `09e14d1`; outputs in a scratch folder, never `output/kindle`):**
1. Full `test_pipeline.py`: 59 of 59. Every corpus conversion logged `route=text`.
2. `validate_against_baseline.py`: 10 of 10, no deviations.
3. `EB394_LIVE=1`: 2 passed. Exactly 5 no-text scans route `ocr`, and every baseline PDF routes `text`.
4. Geographical Pivot, no flags:
   - `route=ocr` (24 of 25 low-text pages); Spark build `2edc6cd4`, `result=ok pages=25 reused=0`;
   - the call log shows 25 vision calls to the Spark, all ok, plus 58 text-check calls to the Blackwell;
   - no fallback to another extractor;
   - layout: 6 headings, contents 0 of 0, notes 3 of 5, 0 unaccounted lines, no picture pages, broken off on pages
     5, 6 and 9;
   - the direct KFX step failed in Kindle Previewer (the EB-423 pattern, failing fast), and the AZW3 then
     AZW3-to-KFX fallback produced the book.

   Looking at the rendered pages found two layout faults outside this plan, filed as EB-424 (the ruled frame round each
   reprinted page is cut as a picture, so 23 whole pages went into the book and it is 19.7 MB) and EB-425 (a sentence
   broken by a mid-page map is not joined, and the map's lettering is printed as lines; blocked by EB-424). Page-turn
   joins are right.
5. Döllinger, no flags:
   - `route=ocr` (458 of 458), `result=ok pages=458 reused=458`;
   - the call log shows no vision call, only the text check's 261 calls to the Blackwell;
   - layout: contents 39 of 39 matched, notes 527 of 532 linked;
   - the KFX converted directly in 21 s;
   - the text check made 9 claims on 258 pages, the same count EB-411 recorded on this book.
6. A3, no flags: `route=ocr` (765 of 765), then `ocr-target refused target=spark reason=intake_source:under_root`, with
   nothing started. Both hints were logged (`-OcrTarget r9700`, `-NoAutoOcr`).
7. Not run (optional). A3 on the R9700 takes about 2 to 3 hours; it is recorded here as not run.
8. Track B, `u6-trackb` (`--ocr-target r9700`): run `20261219-172107-09e14d1-u6-trackb`, exit 0, 6 of 6 converted.
   - Against `row0-convert` the compare names no route gap, and every metric is unchanged on all six rows.
   - B1 to B5 have byte-identical KFX sizes. B2 and B5 lost the old gate's `-UseOCR`, which proves it read nothing.
   - B6 is 1.06% larger because Kindle Previewer's direct step failed this time and the AZW3 fallback made the KFX
     (EB-423). Its Calibre input differs from row 0 only in the order of three pairs of unmapped `(cid:N)` glyphs in
     two formulas, a tie in extraction order that routing does not touch.
   - All rows: cost zero, no cloud markers, cloud policy off.

The Tier 2 ticket is EB-420. EB-362 was corrected and closed on 2026-12-19. Lessons:
`docs/solutions/best-practices/decide-the-ocr-route-once-from-text-on-every-page-2026-12-19.md`.

## System-Wide Impact

- **Interaction graph.** `Convert-ToKindle` is called by `Invoke-EbookPipeline`, `Invoke-ConvergeLoop`,
  `tools/test_pipeline.py`, `tools/batch_qa.py`, `tools/scan_bench.py`, and Joe directly.
  - The pipeline, the converge loop and direct calls now get routing.
  - batch_qa opts out.
  - The harnesses that keep routing on are refused `route:no_target` unless they name a target.
- **Error propagation.** A route refusal is a fixed code in the log, with `Route` on the result. It is never an
  exception and never a fallback.
- **State lifecycle risks.**
  - The pipeline's archive move is covered: a failed routed book stays in the inbox, bounded by 3 strikes.
  - Both caches are covered: `-NoAutoOcr` sets `$NoCache`.
  - Saved OCR pages are unchanged: a rerun reads only missing pages.
  - Retries rerun TTS before the Kindle step, which the strike cap bounds.
  - A scheduled pipeline run cannot finish a whole-book OCR inside the task's 1-hour limit. Pipeline OCR is for manual
    runs until that changes.
- **API surface parity.** `-UseOCR` keeps its Tesseract meaning on `Convert-ToTTS`, and means the OCR route on
  `Convert-ToKindle`. The help text of both says so.
- **Integration coverage.** Two checks cannot be replaced by mocks: the Unit 2 seam test (the real classifier and the
  child's arguments) and the Unit 6 runs on the Spark.
- **Unchanged invariants.**
  - `classification` and the 3-page signals;
  - the SCRUM-148 Tesseract steps;
  - the TTS path;
  - EB-416's default target, failure rules and hints;
  - EB-407's start and end checks;
  - the R13 intake check;
  - `pins.pinned_env`;
  - every explicit OCR switch;
  - the text check's trigger (`ocr_book` pages above 0).

## Risks & Dependencies

| Risk | Mitigation |
|------|------------|
| A text book is judged to have no text layer and is OCR'd whole (for example a picture book with few captions) | No false positive across 63 bench and archive PDFs or 435 library PDFs. Nothing lies between 0.70 and 0.96. The route line logs the counts on every conversion. `-NoAutoOcr` turns routing off for one book. |
| The Spark is down, so every no-text scan stops | This is intended: it fails closed, as EB-416 does. The hints name `-OcrTarget r9700` and `-NoAutoOcr`. The pipeline keeps the book in the inbox, bounded by 3 strikes. |
| Unit 2 lands without Units 4 and 5, so a copied `scan_with_text` gate forces OCR on digital books | Units 2, 4 and 5 are one PR. Their tests assert that no `-UseOCR` is passed by the pipeline or the bench. |
| A paid provider named only in `.env` reaches a routed book | `--use-local-ocr` pins local in the child after `.env` is loaded. The parent refuses a process or config paid provider. |
| Removing the EB-215 escalation changes a text book's output | No corpus book crosses the threshold (maximum 0.029). The full regression runs before Unit 3 merges. |
| A routed book converts but reads badly | Acceptance checks the `ocr_layout` counts and the call log, not only `result=ok` (the OCR-success-is-not-book-success learning). |
| scan-bench history becomes incomparable | `row0-convert` is promoted before routing merges and is compared on text-routed rows. New runs record their target. |

## Documentation / Operational Notes

- `CLAUDE.md` gains a short "Scan routing (EB-394)" section covering:
  - the rule and the switch;
  - the refusal codes;
  - what `-UseOCR` now means on each path;
  - that a harness is refused `route:no_target` unless it names a target.
- The A6 acceptance in the re-scoped EB-394 description moves to the Tier 2 ticket. A6 has a text layer on every page,
  so a no-text rule cannot route it, and deciding scans with a text layer needs the Tier 2 measurement. Joe is asked to
  confirm the move; the recommendation is pre-filled.

## Sources & References

- **Origin document:**
  [docs/brainstorms/2026-09-05-local-llm-scanned-pdf-conversion-requirements.md](../brainstorms/2026-09-05-local-llm-scanned-pdf-conversion-requirements.md),
  with the re-scope of 2026-12-19 in the EB-394 description.
- Measurements: `data/batch_reports/eb394-routing/signals-20261219.json`
- Related plans:
  - `docs/plans/2026-12-12-001-feat-eb403-spark-measure-then-offload-plan.md` (the EB-416 default target, the EB-407
    checks, R13);
  - `docs/plans/2026-09-05-001-feat-eb392-phase0-scan-bench-plan.md`.
- Related tickets: EB-391 (Epic), EB-362, EB-395 (closed, superseded), EB-419 (the facsimile split), EB-416, EB-413,
  EB-412, EB-411.
