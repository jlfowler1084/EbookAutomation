---
title: "Decide whether a book is read by OCR once, in the parent, from the text on every page"
date: 2026-12-19
category: best-practices
module: Convert-ToKindle routing, classify_source, extract_tts_text (EB-394)
problem_type: best_practice
component: tooling
severity: medium
related_components: [testing_framework, development_workflow]
applies_when:
  - adding or changing a step that decides how a book is read (text layer, Tesseract, whole-book vision OCR)
  - a switch, class or config key looks as if it turns OCR on and nobody has traced what it reaches
  - a child process could start a model call that the parent did not name a machine for
  - a conversion fails only sometimes, at the Kindle Previewer step
  - a harness passes book file names through Git Bash variables
tags: [ocr, routing, classifier, fail-closed, spark, kindle-previewer, git-bash-encoding, eb-394]
---

# Decide whether a book is read by OCR once, in the parent, from the text on every page

## Context

Until EB-394, a PDF with no text layer was converted by whatever the HTML extractor fell back to (Tesseract below 200
words). The whole-book vision OCR built in EB-412 to EB-416 (book-wide layout, linked notes, pictures cut from the
scans) ran only when the caller passed `-UseGemini`. Tracing every route against the source found that most of what
looked like OCR wiring reached no OCR engine, or reached one without the machine checks:

- `Invoke-EbookPipeline` ran its own classifier and passed `-UseOCR` for `scan_no_text`, `scan_with_text` and
  `image_only`. The classifier never returns `image_only`. `scan_with_text`, from a 3-page sample, covered 32 of 63
  PDFs, and 8 of those were digital books (Python in Easy Steps among them). `scan_bench.py` copied the gate.
- `-UseOCR` on the Kindle path ran a Tesseract pre-check that failed the book when Tesseract was missing. It also turned
  HTML extraction off and passed `--ocr`, which the Kindle-mode child ignores. None of the three is OCR.
- `process_kindle_html(classifier_verdict=None)` was never given a verdict, so both EB-349 escalation blocks were dead
  (EB-362).
- The EB-215 debris escalation called the vision OCR from inside the child, on whatever endpoint was configured, with
  no default target and no end check. It never fired: the highest debris density on 63 PDFs was 0.029 against 0.15.

## Guidance

1. **Count every page, not a sample.** The route is `ocr` when at least 90% of pages give under 50 characters
   (PyMuPDF), else `text` (`tools/classify_source.py`, `route`/`route_reason`/`low_text_pages`). On 63 bench and
   archive PDFs and 435 library PDFs this gave no false positive, and no book fell between a share of 0.70 and 0.96, so
   the threshold sits in an empty gap. A file that cannot be counted gives `text` with `classifier_failed` and a WARN,
   never an exception and never OCR.
2. **Decide once, in the process that resolves the machine.** `Convert-ToKindle` calls the classifier through one
   helper (`Get-EbookSourceRoute`), so Pester can mock that seam. It then passes the child an explicit
   `--use-local-ocr`. The child never escalates by itself: debris on a text book is now a WARN naming EB-420, and the
   text layer is kept.
3. **Fail closed, with a code and a hint.** A routed book goes to the default OCR machine (the Spark) with every
   `-OcrTarget spark` check. Refusals are fixed codes (`conflict:NoAutoOcr`, `route:not_pdf`, `route:paid_provider`,
   `route:no_target`, plus the EB-407/EB-416 codes, `intake_source:under_root` among them). They stop the conversion
   with hints (`-OcrTarget r9700`, `-NoAutoOcr`) and never fall back to Tesseract, another machine or a paid provider.
4. **Delete what only looks like wiring.** Remove the dead parameter, the duplicate gates and the switch that reached
   nothing, then make the remaining switch mean what it says: `-UseOCR` on `Convert-ToKindle` now forces the OCR route.
   A grep test keeps `classifier_verdict` out of `tools/`, `tests/` and `module/`.
5. **Callers stop deciding.** The pipeline, the converge loop and scan-bench leave the route to `Convert-ToKindle`.
   `batch_qa.py` opts out with `-NoAutoOcr`. scan-bench must name its machine (`--ocr-target`).

## Why This Matters

A route that is decided in three places drifts. Here a sampled class sent digital books to a switch that did no OCR,
and the one block that could OCR ran outside the machine checks Joe had approved. With one decision point, the log
line `Kindle: route=<ocr|text> reason=<code> low_text_pages=N/M` explains every book. The tests can then prove the
decision with the real classifier on synthetic PDFs instead of re-implementing the gate.

Tests that stand in for a model call must record the call, not just raise. The old escalations caught every
`Exception`, so a stand-in that only raised was swallowed and the test passed. The new tests assert that the list of
recorded calls is empty. Breaking the rule on purpose (6 mutations) showed this catches each one. One mutation was
missed at first because Tesseract returned text. Adding the case where Tesseract reads nothing, or is missing, closed it.

## When to Apply

- Any new way a book can be read: add it to the one routing step, not to a caller or the child.
- Before trusting a switch named for OCR: trace it to the engine it reaches.
- When a child process can start a model call: make the parent name the machine, or the child must not call.

## Examples

**Acceptance on real books (Unit 6, from the main tree).**
- Full `test_pipeline.py`: 59/59, every corpus book `route=text`.
- `validate_against_baseline.py`: 10/10.
- The live classifier check: exactly 5 `ocr` routes.
- The Geographical Pivot with no flags:
  - `route=ocr` 24/25 pages, read on the Spark (25 vision calls, all ok);
  - no fallback; 3 of 5 notes linked; 0 unaccounted lines;
  - broken-off pages 5, 6 and 9.

  Looking at those pages found two layout faults that the counts alone did not name, both outside routing:
  - The 19.7 MB KFX for a 25-page paper was the clue. Each page of this reprint sits in a ruled frame. The picture cutter
    took the frame (one thin mark, 0.9% of its box inked) for a framed picture, so 23 whole pages went into the book
    as pictures (EB-424). `picture_pages` stayed empty because every page had a "picture".
  - Each broken-off page is a sentence interrupted by a mid-page map. The words inside the map are printed between the
    two halves as text lines (EB-425, blocked by EB-424).

  Page-turn joins were right. Check file size against page count, and look at the flagged pages, before calling a
  routed book good.
- Döllinger with no flags:
  - `route=ocr` 458/458 pages, `reused=458`;
  - the call log shows no vision call at all, only the text check's 261 calls to the Blackwell;
  - contents 39 of 39 matched, 527 of 532 notes linked;
  - KFX direct in 21 s, and the same 9 text-check claims as EB-411 found.
- A3 with no flags: `route=ocr` 765/765, then refused `intake_source:under_root` with both hints. Nothing started.

**A failure that was not the change: diagnose by comparing what Calibre was given.** On the Unit 3 branch, Genesis
failed its KFX step twice (900 s timeout), then passed (8 of 8).
- Calibre's input HTML was byte-identical between master and the branch (677,686 bytes), with the same flags,
  environment, images and cover. The change could not be the cause.
- The cause was Kindle Previewer 3.103. It reports "Enhanced Typesetting: Not Supported", Calibre's KFX Output plugin
  retries, and the retry sometimes hangs.
- `Convert-ToKindle` waited on Calibre with no time limit, so a hung retry never reached the AZW3 then AZW3-to-KFX
  fallback that works when the retry fails fast. The Pivot run took exactly that fallback and produced a 19.7 MB KFX.
  Since EB-423 each Calibre step has a limit, and reaching it stops the step with Kindle Previewer under it and goes on
  to the fallback (CLAUDE.md, "Calibre time limit").
- A first guess, a 302-character source path, was wrong: Calibre hands Kindle Previewer short temporary names. Compare
  the inputs before blaming the path or the change.

**Book names through Git Bash.** A harness put the A3 path in a bash variable and passed it to pwsh. Git Bash turned the
curly apostrophe U+2019 into byte 0x92. The path then did not exist, the classifier reported `classifier_failed exit_1`,
and the result came back empty. That looked like a routing bug. Read book paths inside pwsh, from the scan-bench
manifest or with `Get-ChildItem -Filter` on a pattern with `*` for the odd letters, and pass only the id or pattern
through the shell.

## Related

- Plan: `docs/plans/2026-12-19-001-feat-eb394-route-scans-to-whole-book-ocr-plan.md`
- `docs/solutions/best-practices/ocr-success-is-not-book-success-check-who-read-it-and-what-was-built-2026-12-16.md`
  (check the call log for who read the pages, and the layout counts for what was built)
- `docs/solutions/best-practices/layout-of-a-scanned-book-is-decided-from-the-whole-book-2026-12-17.md`
- `docs/solutions/eb340-full-vqa-batch-findings-2026-05-29.md` F3 (the Enhanced Typesetting fallback on a large book)
- Jira: EB-394, EB-362 (folded in), EB-420 (scans with an OCR text layer), EB-422 (scheduled task limit),
  EB-423 (time limit on Calibre, done), EB-424 (page frame taken for a picture), EB-425 (sentence broken by a mid-page map)
