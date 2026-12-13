---
title: "A side-by-side model harness counted failed calls as agreement; read the call log on the smoke run"
date: 2026-12-12
category: best-practices
module: conversion_side_by_side, ocr_bench, book_intake_pilot (EB-403 Stage B measurement harnesses)
problem_type: best_practice
component: tooling
severity: high
related_components: [testing_framework, development_workflow]
applies_when:
  - comparing two models or machines by running the same job on each and diffing the outputs
  - a harness treats "no answer" from a model as a comparable value
  - about to start a long measurement run whose record will gate a decision
  - a known-good condition (clean pages, a canary book) shows a surprising score
  - writing a spot-check script that recounts a tool's own totals
tags: [measurement-harness, side-by-side, false-agreement, call-log, smoke-run, calibration, eb-403, spark]
---

# A side-by-side model harness counted failed calls as agreement; read the call log on the smoke run

## Context

EB-406 (Stage B of EB-403) measured whether the DGX Spark (FP8 Qwen Flash, SGLang) is no worse than
the Blackwell and the R9700 at EA's model jobs. There were 3 harnesses: R2 (book intake on the
EB-366 key), R3 (OCR on a frozen 32-page set) and R4 (`tools/conversion_side_by_side.py`, the same
conversions run on each machine in the order blackwell, spark, blackwell, spark).

The R4 one-book smoke run (stamp `20261213T005805Z`, Python in Easy Steps) reported exit 2 (a
subset), 1 book assessed, 0 flagged. That looked like a clean pass. The call log for the run window
(`%LOCALAPPDATA%\EbookAutomation\llm-calls.jsonl`) told a different story:

- The run made only 4 model calls, all `chapter_structure`: 2 to `localhost:8000` and 2 to
  `127.0.0.1:13000`.
- All 4 failed with "Local text response was truncated" after 52-78 s. `Send-ToTextLLM` defaults
  to `MaxTokens = 4096`, and a long chapter list overruns it on both machines (EB-410).
- Every arm therefore got `chapters: null`, and the harness compares chapter lists like this
  (`tools/conversion_side_by_side.py`, `feature_value`):

  ```python
  if feature == CHAPTER_FEATURE:
      chapters = signals.get("chapters") or {}
      # A skipped or null answer is "no list"; it equals another "no list".
      return [list(c) for c in chapters.get("items", [])] if chapters.get("status") == "returned" else None
  ```

  `None == None`, so the 4 arms "agreed". The noise rule (flag only when a Spark run differs from
  *both* Blackwell runs) can never fire when every run is null.
- The other compared features (headings, TOC, AI-pass counts) never called a model. On the
  `--html-extraction` (Kindle) path the AI rejoin, subheading and quality passes do not run, so
  `Get-ChapterStructure` is the only text-model call, and `Convert-ToKindle` makes it on a PDF only
  with `-UseClaudeChapters` or `-ChapterHintsFile`. Those features were deterministic pipeline
  output, guaranteed to agree.

So "assessed, not flagged" meant "no model answered on either machine". A full 10-book run would
probably have reported "clearing: open" without one real comparison. The full run was not started
(record: `data/batch_reports/eb403-spark/r4-not-run-20261213.md`). Local todo 008 was raised to p1,
and EB-410 was filed for the production truncation.

The ce:review of the harness had already raised this risk (reliability, P2). It rated it P2 because
it assumed a failed arm would show up as a *difference*. The runbook mitigation it wrote ("check
`llm_call_report.py` failures for the run window") is what caught the problem, because it ran on
the smoke run.

## Guidance

### 1. Treat a missing model answer as "could not assess", never as a value

A harness that diffs outputs must not let "no answer" take part in the diff. If any arm's model
call failed, timed out or returned nothing, that book is `could_not_assess`, and the record names
the machine and the count only. The planned fix (todo 008) brackets each arm with call-log byte
offsets:

```python
# Directional sketch, not the shipped code.
start = call_log.stat().st_size if call_log.exists() else 0
run_arm(...)
lines = read_from(call_log, start)            # this arm's attempts only
failed = [l for l in lines if l["outcome"] != "ok"]
if failed or chapters["status"] != "returned":
    return could_not_assess(f"model_call_failed:{machine}")
```

The same rule already holds in R2 (a clause it could not test gives "could not assess", not
"pass") and in R3 (a refusal counts as a failure for that machine). R4 was the harness without it.

### 2. Before the full run, smoke one book and read the call log for that window

Do one book, then check the counts-only call log:

```powershell
python tools/llm_call_report.py --since 2026-12-13 --json
```

Check 3 things:

- **Every arm made calls.** The task types you mean to measure each show up, on each target.
- **Every call is `outcome: ok`.** Note that `ok` means HTTP 200, not a valid answer.
- **The measured stage calls a model on this path at all.** Here the extraction stage made none.

If any of these fail, the harness is measuring the pipeline, not the model. Do not start the full
run.

### 3. A surprising score on the known-good condition is a harness finding

R3's clean pages are the known-good baseline: the R9700 and the Spark should both read them almost
perfectly. Fate of Empires (Glubb) clean pages scored CER 0.71-0.74 on *both* machines, but with
98-100% word overlap against the reference text. High CER with near-total word overlap means the
right words in the wrong order: a reading-order artifact from two-column pages that the draw's
two-column exclusion missed (todo 011). The models had not misread the pages.

The page set was already frozen and committed (`b24e922`), so it was not edited after the fact.
Instead, before any Spark arm ran, a sensitivity check was written down and committed
(`data/batch_reports/eb403-spark/r3-notes-before-spark-arms.md`, `6fc9304`): the same margin
recomputed without Glubb's 4 pages, and if the 2 verdicts differ, R3 is "could not tell". Both gave
"no worse" (-31.2 pp with Glubb and -31.8 pp without, with the upper bounds well below +0.5 pp).

### 4. Check the bytes before blaming the model or the normaliser

The R9700 returned nothing usable on 13 of 32 degraded pages, the same 13 pages in both runs. The
raw transcripts were 0 bytes, or held only the page marker. The production OCR prompt allows that
reply for an unreadable page. A normaliser that wiped real text would leave non-zero raw files with
empty normalised output. A refusal leaves both empty. Being the same in both runs ruled out a flaky
server, so this was model behaviour. It counts as failures under the declared rule.

### 5. Make spot-check scripts apply the tool's own exclusions, and reconcile totals first

To check the R2 result without reading private rows, the spot check compared field-name booleans
only, using the scorer's own functions. My first version forgot that `compare` excludes the 18
withheld private rows (`not_assessed`). It reported a "no card" pattern on 17 rows that came only
from that oversight. Before reading any pattern from a spot check, check that its totals match the
tool's (here: 320 compared, 18 withheld).

## Why This Matters

- **A wrong "pass" costs more than a crash.** Exit 2 with "0 flagged" reads as good news. The
  record would have cleared conversion text for the Spark on evidence that held no model output.
- **"Equal" is not "correct".** Diffing 2 machines can only show that they disagree. When both
  fail the same way, failure looks exactly like success. Every comparison needs its own check that
  each side produced a real answer.
- **The smoke run is cheap, the full run is not.** The R4 smoke run took 6 minutes. A full 10-book
  run with 4 arms each is hours of machine time, and the Spark has to be kept otherwise idle for it.
- **Another gate can make a broken run pointless.** R2 had already failed, which by the plan closes
  conversion text for this Spark build. R4 could not change the outcome, so there was no reason to
  force it through a known-broken harness.

## When to Apply

- Any A-vs-B model comparison where an arm can fail softly: timeouts, truncation, fallback to
  heuristics, an empty JSON field.
- Before the first long run of a new harness, and again after the server, model or prompt changes.
- When a review leaves a "runbook mitigation" for a P2 reliability risk: run that mitigation on the
  smoke run, not only after the full run.

## Examples

**Before (what happened):** one-book smoke run, then "1 assessed, 0 flagged", exit 2 as expected
for a subset, which looks fine.

**After (what caught it):** a call-log window check found 4 calls, all `chapter_structure`, all
`failed`, on both targets. The extraction stage made 0 calls. Verdict: the harness has no model
signal on this path, and the full run is not started.

**Decision record shape** (kept short, counts and fixed codes only):

```text
Status: smoke run done; full run not started; no verdict.
Call log: 4 calls, all chapter_structure, all failed (truncated), both machines.
Why not run: (1) failed calls read as agreement (todo 008); (2) R2 already failed, so R4
cannot change the outcome.
Follow-ups: EB-410 (truncation); rerun after the todo 008 fix, only if text reopens.
```

## Related

- `data/batch_reports/eb403-spark/r4-not-run-20261213.md`: the not-run record.
- `data/batch_reports/eb403-spark/r3-notes-before-spark-arms.md`: the declared Glubb sensitivity
  check and its result.
- `data/batch_reports/eb403-spark/ocr-20261213T005656Z.md`: the R3 report.
- `data/batch_reports/eb403-spark/r2-compare-20261213T000843Z.md`: the R2 gate (fail).
- `docs/plans/2026-12-12-001-feat-eb403-spark-measure-then-offload-plan.md`: Stage B units and margins.
- `docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`: fixing the
  rules before the run and spot-checking private rows without reading them.
- `docs/solutions/eb361-vqa-grader-determinism-self-check-2026-06-02.md`: run-twice discipline for
  the local grader.
- Global `CLAUDE.md` "Calibration Sessions": run twice, run on a known-good baseline, spot-check
  before reporting.
- EB-410 (Bug): `Get-ChapterStructure` truncates on long chapter lists with the local text model.
- Local todos 008 (p1, side-by-side must detect failed calls) and 011 (two-column detection misses
  Glubb).
