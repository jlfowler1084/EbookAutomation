---
title: "feat: EB-403 measure the DGX Spark tier, then offload EA jobs by hand"
type: feat
status: active
date: 2026-12-12
origin: docs/brainstorms/2026-12-12-eb403-spark-offload-requirements.md
ticket: EB-403
---

# feat: EB-403 measure the DGX Spark tier, then offload EA jobs by hand

## Overview

EbookAutomation (EA) will start using the DGX Spark pair. The pair is a second local Qwen3.8-Flash-Next
tier (FP8, SGLang) that SecondBrain runs. The order Joe chose (see origin):

1. **Measure** on harnesses that have ground truth.
2. **Offload by hand**: Joe names the machine for a job.
3. **Automate** only if the call log shows EA work actually waiting.

This plan covers steps 1 and 2. Step 3 is a separate ticket with a trigger condition.

The approach, as revised by the plan review of 2026-12-12:
- **Measure first, through today's code paths.** The measurement tools send requests to the Spark
  through the overrides that already exist:
  - `LOCAL_LLM_TEXT_*` for text;
  - `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_VISION_MODEL` and `LOCAL_LLM_N_CTX` for OCR;
  - a measurement-only client for EB-366 intake.

  They set these only in the environments of processes they start, never in Joe's shell or in
  `.env`. Each tool reads the Spark's served identity before every run and after every request. A
  change of identity makes the run "could not assess".
- **Build job-level targets only where the evidence passed.** Joe gets `-TextTarget spark` on
  conversions only if the text evidence passes, and `-OcrTarget spark` only if the OCR test passes.
  If nothing passes, Stage C is not built. VQA stays closed and unwired.
- **Production jobs check twice.** A job sent to the Spark checks availability and clearance at the
  start, and the served identity again at the end. A mismatch fails the job and nothing is published.

## Problem Frame

Summarised from the origin document:
- **Load and contention.** EA sends all local text-model work to the Blackwell (`sb-chat`,
  `localhost:8000`) and all vision work to the R9700 (`sb-vision`, 8K context). EA's text load is
  small: an intake backlog of about an hour of model time, then about two files a month, plus a few
  calls per converted book. No record shows EA waiting on the Blackwell. SB's log shows nightly 503s
  between 00:00 and 02:30, when EA is idle.
- **What the Spark offers.** It adds capacity, not speed per request (about 44 tok/s per stream versus
  85-95 on the Blackwell). It has 131K context, and on 2026-12-12 it accepted an image and read it
  correctly.
- **What any comparison can and cannot show.** It compares served models: weights plus serving stack
  plus, for OCR, each machine's production DPI. It cannot separate FP8 from the abliteration method.
  SB-277 recorded that `sb-flash-unc` is weaker with thinking off, and EA sends every request with
  thinking off.

## Requirements Trace

Phase 1, measure:
- **R1. Request-shape probe:** each EA request shape, synthetic content, both repeats recorded. Unit 2.
- **R2. EB-366 Spark measurement:** revised by the plan review.
  - It is the ground-truth gate for conversion text on the Spark: Spark against Blackwell on identical
    rows, with a margin frozen before the run.
  - It is opportunistic. It does not hold EB-402, and it writes no intake-registry entry.
  - Unit 4.
- **R3. Objective OCR test:** character error rate (CER) against born-digital text layers, decided on
  scan-simulated renders of the same pages. Unit 5.
- **R4. Conversion side-by-side:** 10 baseline books, all text analysis on each machine, with a flag
  criterion frozen in advance. Unit 7.
- **R5. EA call log:** every model call, counts only (revised from waits only). Unit 3.
- **R6. How results are stated:** served identity, margin stated before the run, confounds named, a
  plain verdict, and noise beside it. Units 2, 4, 5 and 7.

Phase 2, offload by hand:
- **R7. Named targets per job:**
  - text: `blackwell|spark` through `-TextTarget` (Unit 9);
  - vision: OCR only, `r9700|spark` through `-OcrTarget` (Unit 9). VQA stays unwired (plan review).
  - Defaults are unchanged. Each parameter is built only if its task type passed.
- **R8. Availability:** verified tunnel, serving, status under 30 s old, provenance verified, accepted
  checkpoint. An unavailable target fails with a reason and never falls back. Units 1 and 8.
- **R9. Hands off machine state:** no tunnel start or stop, no park or unpark. Unit 1.
- **R10. Identity in every record:**
  - Spark: the eight SB fields plus the generation run id. The run id is not part of build identity.
  - Blackwell: weights file, quantisation, build and context.
  - R9700: the existing `provider_resolved` fields.
  - Units 1, 2, 4, 5, 7 and 9.
- **R11. Opening the Spark per task:** per-task evidence gates, through `cleared_for`; regression
  harnesses and scan-bench stay pinned. Units 6 and 8.

Data handling:
- **R12. Intake never reaches the Spark,** and tests prove it. The only exception is R2's measurement,
  which withholds every private row. Unit 4.
- **R13. Local only.** No new cloud path, and the paid switches are unchanged. Units 5, 6, 7 and 9.

Phase 3:
- **R14. Automatic placement:** only on call-log evidence. Not built here; see Deferred to Separate
  Tasks.

Origin success criteria: each maps to a unit's verification and to the Operational Notes runbook. The
origin document carries a "Revised by the plan review" note listing the changes above.

## Scope Boundaries

- No automatic placement and no splitting one batch across machines (R14 is a separate,
  trigger-gated ticket).
- No intake text or page images from private files to the Spark (R12).
- **No VQA on the Spark.** It stays closed and unwired until a hand-checked VQA test exists. The R3 OCR
  verdict does not open it.
- No changes to SB's gateway (SB-227), Spark serving, `qwen-spark-direct`, llm-routing or INFRA-603.
  EA never starts, stops or repairs the tunnel, parks a machine, or switches the Spark's checkpoint.
- No change to the EB-366 frozen design, its sealed key, scorer v4 or the preregistered rule's
  thresholds. No Spark build enters `config/book-intake-measured.json`.
- No change to `tools/extract_tts_text.py`.
- No cloud or paid path, and no new Python dependency.

### Deferred to Separate Tasks

- **R14, automatic placement:** a sub-ticket under EB-403 whose description carries the trigger
  condition. It is picked up only if the call report, after a period Joe chooses, shows EA production
  work waiting or skipped often enough for him to want it.
- **Qwen coding sessions on the Sparks:** EB-404, a pilot with a pass rate stated in advance.
- **SB-258 note:** record the 2026-12-12 vision probe as the first answer to SB-258 R13. Ask whether
  image input is a supported capability of the Spark tier or an accident of the current image. This is
  a Jira comment, not code.
- **A VQA test on the Spark:** only if Joe later wants VQA there; it needs hand-checked ground truth.

## Context & Research

### Relevant Code and Patterns

- **Where targets are chosen today** (repo research, 2026-12-12):
  - `tools/llm_providers/text_provider.py` (`resolve_text_target`: `EBOOK_TEXT_PROVIDER` >
    `llm.text.provider` > local; `LOCAL_LLM_TEXT_*` > config > default). The timeout comes from
    `llm.text.timeout_seconds` (120). Its identity probe is only logged, and requests carry no seed.
  - `module/EbookAutomation.psm1` `Send-ToTextLLM`, which reads the same `LOCAL_LLM_TEXT_BASE_URL` and
    `LOCAL_LLM_TEXT_MODEL`, takes the same config timeout, and returns `$null` on any error. Its one
    caller is `Get-ChapterStructure -TextContent -InputFile`.
  - `tools/book_filer/local_model.py`: intake and the pilot. Config only (`library.intake`),
    loopback-only, `trust_env=False`.
    - `__init__` takes an `IntakeConfig` and validates its URLs.
    - `probe_identity` requires the gateway's `flash` tier and llama.cpp `/props`.
    - `complete` refuses an unknown identity, and `_headers_match` compares only the `X-SB-*` fields
      the expected identity sets.
    - A 503 honours `Retry-After`.
  - `tools/visual_qa.py` `resolve_local_vqa_target` (cli > env > config, no default), shared by
    `tools/local_vlm_ocr.py`. Transport is in `tools/llm_providers/local_provider.py`
    (`LocalVisionProvider`; `describe()` produces `provider_resolved`).
    - OCR DPI is capped at 150 when `n_ctx` is below 16384, otherwise the requested 200.
    - `_local_pages` catches each page's exception into `failed_pages`, without a class.
- **Conversion path:**
  - `Convert-ToKindle` starts `extract_tts_text.py` with `Start-Process`, and the child inherits the
    PowerShell process environment. It falls back to converting the raw PDF when the child exits
    non-zero.
  - Text-model calls: `ai_rejoin_fragments`, `ai_detect_subheadings` and `ai_quality_pass` in
    `tools/extract_tts_text.py` (at most about 17 per book), plus `Get-ChapterStructure`, one call of
    about 9,000 words. The later stages make no model calls.
- **EB-366 pilot:**
  - Commands: `tools/book_intake_pilot.py` (`preflight`, `trial`, `run`, `repeat-check`,
    `score --fingerprint`).
  - `pilot_run.rows_for_run` includes private rows with `private=True`, so today they reach the model.
  - `cmd_score` writes `report.md`, `report.json` and `adjudication_*` into the build's own run folder.
    It writes `summary.md` to the shared report folder, so a second build's score overwrites the first's
    summary.
  - `pilot_score.score_rows`: any unassessed row makes the result provisional, and a provisional
    result sets the non-library figures to `None` (`withhold_nonlibrary`). `verdict(r)` is a pure
    per-row function.
  - `tools/book_intake.py assess` checks `intake_registry.set_standing`, but `--ask-unmeasured` asks
    anyway. The registry is therefore not a hard gate. The client's identity check is the guard that
    actually stops a non-Blackwell endpoint.
- **Reusable pieces:**
  - The intake card schema and validator: `tools/book_filer/card.py`.
  - JSONL appends: `tools/book_filer/journal.py`, which fsyncs each line and tolerates a torn final
    line.
  - Probe precedent: `tools/debug_guided_json_preflight.py`.
  - Page rendering: `render_pages_to_png` in `tools/visual_qa.py`. Pillow 12.1.1 and PyMuPDF
    1.27.2.2 are installed; numpy is not required.
- **Harness pinning today:**
  - `tools/scan_bench.py` `child_env` pins vision through the `LOCAL_LLM_*` variables and blanks cloud
    keys.
  - These inherit the text target: `tools/test_pipeline.py` `run_extraction`,
    `tests/validate_against_baseline.py`, `tests/recapture_baselines.py`, and `tools/batch_qa.py`
    (several `subprocess.run` calls).
  - Baselines record only `git_head_sha`.
- **SecondBrain contract (consumed, not changed):**
  - `Test-PilotTunnel.ps1` prints one JSON line with `state`; `owned_verified` means verified.
  - `/tier-status` returns `state`, `provenance_verified`, `age_s`, `run_id` (one per launch, format
    `u<date>-<time>-<hex>`), and the eight identity fields: `checkpoint`, `revision`, `precision`,
    `kv_precision`, `context`, `alias`, `image_id` and `source_revision`.
  - SB's identity hash is `sha256` of compact, sorted-key JSON of those eight fields. `launch_direct.py`
    in `qwen-spark-direct` pins
    `2edc6cd49940caf0805ecdbc98fc331ce6ca1f85fe152f7dfbbd29acc45495b0` for `sb-flash-unc` under
    owner override `9257a4b5`.

### Institutional Learnings

- **Record what the server reports, not what was requested** (eb392, eb377). Put a
  `provider_resolved` block or a `/tier-status` snapshot in every artifact. The port behind an SSH
  tunnel can later reach something else.
- **A seed does not make a shared server repeatable** (eb361). Run each measurement twice, and report a
  server change between runs as "could not assess".
- **The EB-366 pilot is preregistered and private** (`docs/solutions/eb366-...-2026-12-11.md`).
  Withholding rows is a departure: record it beside the numbers and change no threshold. A canary run
  through the real tool caught a leak that unit tests missed.
- **Run a 2-page smoke before the full run and read the raw output** (scrum-283, scrum-280). A missing
  `enable_thinking=false` once truncated a whole corpus.
- **Text layers can be broken** (eb353, eb340 F2/F4). Leave out pages with `(cid:N)` or U+FFFD.
  Born-digital pages say nothing about scans.
- **Running out of output tokens is a separate failure from overflowing the context window** (EB-358,
  EB-350). Keep truncated results apart from low scores.
- **Paid paths are blocked by default** (eb392 §4). Unreachable local never means cloud.
- **An empty environment value stops `.env` refilling it** (eb392). `load_dotenv(override=False)`
  leaves an existing key alone even when it is empty. Pinning therefore sets variables to `""`;
  deleting them would let `.env` put them back.

## Key Technical Decisions

- **Measure through existing overrides, with identity bracketing; no measurement bypass.**
  - Each measurement tool builds its child environment from the parent's:
    - every model-routing variable is set explicitly, the arm's values or `""`;
    - every cloud key and paid-provider switch is `""`, using `scan_bench.child_env`'s list;
    - nothing else is changed.
  - The tool reads the Spark's identity (tunnel check plus `/tier-status`) before each run. It reads it
    again after each request where the request is made in-process (probe, R2, OCR bench), and after
    each run where a child makes the requests (side-by-side).
  - A run counts only if the identity hash and the `run_id` are the same at every reading. A new
    `run_id` means a relaunch, and a checkpoint switch needs a relaunch. A run with one `run_id`
    throughout was therefore answered by one serving process.
- **Per-job targets are built only for task types whose evidence passed.**
  - Stage C adds a thin resolver and `cleared_for` lists of identity entries in config. Each entry holds
    the hash, the eight fields, the evidence path, the date and `cleared_by`.
  - `Convert-ToKindle` gains `-TextTarget` and `-OcrTarget`, each built only after its gate passed.
- **Production jobs check at start and end in the parent.**
  - At job start, the parent asks the resolver CLI whether the target is available and whether its
    identity is cleared for the task. Then it sets the existing `LOCAL_LLM_*` variables around only
    the steps that use them, and restores them in `finally`.
  - At job end, before anything is published to `output/`, it checks the identity again. The hash and
    `run_id` must match. Otherwise nothing is published and the log names the reason.
  - `tools/extract_tts_text.py` and the AI passes are not changed.
- **A cheap reopen for image-only changes.** When the served hash is not cleared, the resolver tells
  two cases apart by comparing fields with the cleared entries:
  - Same checkpoint, revision, precision, KV precision, context and alias, with only `image_id` or
    `source_revision` changed: reason `reopen_eligible`. A passing R1 probe on the new hash is enough
    evidence for Joe to add it.
  - Anything else: `not_cleared`, which needs the full measurement again.
- **Use SB's identity hash, and SB's tunnel check.**
  - EA's Spark identity is SB's `model_identity_sha256`, computed the same way. A test reproduces SB's
    pinned hash.
  - EA runs SB's read-only `Test-PilotTunnel.ps1`, accepting only `owned_verified`. It never
    references the start, stop, ensure or park scripts, and a guard test enforces that.
  - The script path comes from config and must be:
    - absolute and under the configured SB root;
    - not a UNC path, with no reparse point on the path;
    - run with an argument list, never a command string.
- **R2: the scorer stays untouched; a paired comparison gates.**
  - `run --machine spark` withholds every row whose pre-screen decision is private. Rows from cleared
    library material, including shelved library books, stay in: they are library material, and the
    data rule allows library material on the Spark (R13).
  - The run summary records `population: private_withheld`, the withheld ids (content-hash ids, safe
    to print) and the Spark identity.
  - `score` on the Spark build runs unchanged. Withheld rows count as unassessed, so the frozen rule
    reports the result as provisional and withholds the non-library figures. That honest status is
    shown, not hidden.
  - A new `compare` command decides the gate, without the scorer:
    - it applies the scorer's own `verdict()` to both builds' rows, limited to rows asked of both and
      left out of neither;
    - it reports counts per source;
    - the margin is frozen before the run.
- **The R2 departure, with the right numbers.**
  - 18 private key rows are withheld: the 16 no reader saw, plus the 2 a reader returned to private.
  - 16 of them are labelled non-library.
  - The compared population keeps 19 of the key's 35 non-library rows, 15 of them one online course's
    study guides, and no personal documents. The non-library comparison is therefore thin and
    skewed toward one kind of document. The departure entry says so, and `preflight` prints these
    counts per source from the data.
- **R2 is opportunistic.** It runs only if it can run before Joe's first EB-402 `move` that touches a
  key row. If that move comes first, R2 is recorded on EB-403 as not run, with the date, and nothing
  waits for it. Without R2, `conversion_text` can still be cleared on R4 alone, but only by Joe's
  explicit, recorded decision that names the missing gate.
- **Intake guards, in order of strength:**
  1. **Identity (primary).** `LocalModelClient.probe_identity` requires the gateway's `flash` tier and
     llama.cpp `/props`. An SGLang endpoint has neither, so its identity is unknown and `complete`
     refuses to ask. A test pins this.
  2. **Address.** `IntakeConfig.__post_init__` refuses any URL on port 13000. `load_intake_config`,
     which can read `llm.targets`, also refuses a URL equal to `llm.targets.spark.base_url`.
  3. **Registry.** `register-build` refuses a run whose summary says `machine: spark`.
  4. **Reachability.** The measurement client is built only by `book_intake_pilot.py --machine spark`,
     and an import scan proves `tools/book_intake.py` never reaches it.
- **OCR verdict from degraded pages, paired.**
  - The same frozen pages are also rendered through one seeded scan simulation (downsample, blur,
    noise, skew, JPEG), with its parameters frozen in the page set.
  - Each simulated page goes through the production OCR path inside a one-page, image-only PDF, so
    each machine renders it at its production DPI, as it would a real scan.
  - The verdict is on paired per-page differences (Spark CER minus R9700 CER), not medians. Clean
    renders are reported for reference only.
- **Timeouts.**
  - Spark text: 300 s. `Send-ToTextLLM`'s 4,096-token answer takes about 93 s to decode at 44 tok/s,
    before prefill of about 12,000 tokens.
  - A new optional `LOCAL_LLM_TEXT_TIMEOUT_S` (blank = config) is read by `text_provider` and
    `Send-ToTextLLM`, with the same precedence as the URL override.
  - The intake measurement keeps the client's 100 s (1,024-token answers).
  - The R1 probe times prefill and decode, including an 8,192-token budget, and confirms or revises
    these values.
- **The call log lives outside the repo, with a fixed schema.**
  - File: JSONL at `%LOCALAPPDATA%\EbookAutomation\llm-calls.jsonl` (`llm.call_log.path`
    overrides).
  - One line per model call with fixed keys: `ts`, `task`, `endpoint` (`host:port`), `outcome`
    (`ok|waited|skipped|failed`), `seconds`, `prompt_tokens`, `completion_tokens`, `status` (an HTTP
    code or an exception class name), and `job_kind` (`production|measurement`).
  - Enumerations and class names only; no free text from any server or prompt.
  - Python and PowerShell writers share the format. The reporter maps endpoints to target names at
    report time.
- **Raw measurement outputs stay local, and are deleted after the verdict.**
  - Transcriptions and extracted HTML go to `%LOCALAPPDATA%\EbookAutomation\eb403\`.
  - Only metrics, verdicts and identity snapshots go to the tracked, worktree-exempt
    `data/batch_reports/eb403-spark/`, and a leak-scan test guards that folder.
  - Each tool has a `clean` command, run once Joe has recorded the verdict.
  - R2's run folders follow the pilot's existing retention under `data/book_intake/`.
  - This also avoids editing `.gitignore`, which has uncommitted changes from another session.

## Open Questions

### Resolved During Planning

- **Build order:** measure through existing overrides with identity bracketing; build per-job targets
  only on passed evidence (plan review, Joe).
- **R2's role:** gates conversion text by a paired margin, is opportunistic and does not hold EB-402
  (plan review, Joe).
- **OCR test:** degraded renders decide, paired with a bootstrap and a tail cap. VQA stays closed (plan
  review, Joe).
- **Production checks:** at job start and end in the parent. Measurement tools check after every
  request (plan review, Joe).
- **The smallest change that lets the EB-366 client reach the Spark:** a subclass that overrides
  `__init__` (it never builds an `IntakeConfig`) and `probe_identity`. Its `Identity` leaves `tier`,
  `selection_id` and `backend_model` empty, so `_headers_match` has nothing to compare, and sets
  `fingerprint` to SB's hash.
- **OCR page set:**
  - The 9 PDF books of the baseline corpus in `archive/` (the EPUB is excluded), 4 pages per book drawn
    with a fixed seed before any run.
  - A page is eligible only if:
    - its text layer has at least 400 characters, no `(cid:` and no U+FFFD;
    - it is born digital: no image under the text area, no invisible-mode text, and a producer or
      creator that is not an OCR tool;
    - its text blocks fall in a single column band.
  - Exclusions are counted per reason. A book with fewer than 4 eligible pages contributes what it has.
  - Normalisation:
    - NFKC; ligatures expanded; soft hyphens removed;
    - line-end hyphenation joined; whitespace collapsed;
    - curly quotes and dashes folded to ASCII; case kept.
    - *Added before the first run (EB-406, after the 2-page raw sample; a departure from the list above,
      made under Joe's standing instruction):* the markup the production OCR prompt asks for (`[^N]`
      footnote markers, `*`/`**` emphasis, line-leading `#` headings and `>` quotes) is folded out of both
      texts, and the reference leaves out running headers, running footers and page numbers, which the
      same prompt tells the model to omit. Without these, a prompt-compliant transcription was charged up
      to about 4 CER points on a page with a long running header, several times the R3 margin. Other
      markup, such as invented links, still counts as error. The scan recipe was also strengthened (v2:
      150 DPI, more blur, grey paper and faded ink, JPEG 30), because v1 left degraded pages almost clean.
  - CER is the only measure. Word F1 and the DPI-150 control arm are dropped.
- **Call log:** every call, outside the repo, kept until Joe's Phase 3 call. A "wait" is any 503 or
  429, a `Retry-After` sleep, a connection failure or a timeout.
- **The flash-tier rule** stays in EB-366 intake only.
- **Margins, stated here and frozen into each tool's record before it runs.** They are prefilled
  defaults, per Joe's standing preference; Joe may change them before the first run.
  - **R1:** for each shape, both repeats must return HTTP 200, a parseable and valid answer,
    `finish_reason` stop, and no thinking output. Whether the two repeats are identical is recorded,
    not gated.
  - **R2:** per source, the Spark's right-as-shown count is no more than 2 below the Blackwell's. In
    total, its non-library-shown-as-library count is no more than 1 above the Blackwell's. Both are
    counted on the paired rows. The frozen rule's own status for the Spark build ("provisional") is
    reported beside it, unchanged.
  - **R3:** each pair of runs (Spark run 1 against R9700 run 1, and run 2 against run 2) must satisfy
    all of the following on the degraded pages:
    - the mean paired CER difference has a 95% upper bound of at most +0.5 percentage points (cluster
      bootstrap over books, then pages; 10,000 resamples; seed frozen);
    - at most 2 pages where the Spark's CER exceeds the R9700's by more than 5 points;
    - the Spark's refusals, truncations and timeouts are at most the R9700's plus one.

    The verdict is "no worse" if both pairs pass, "worse" if both fail, and "could not tell" otherwise.
  - **R4:**
    - A book is *flagged* when a Spark run differs from both Blackwell runs on something the two
      Blackwell runs agree on. That covers the heading sequence (text or level), the TOC entry count,
      the chapter list from `Get-ChapterStructure`, and an AI pass's applied count off by more than
      max(2, 20%).
    - Clearing `conversion_text` needs every flagged book read by Joe and judged no worse, and at most
      3 flagged books of 10. More than 3 flagged books close conversion text for that build.
  - *Amended before the first run (EB-406 code review; departures from the margins above, made under
    Joe's standing instruction; each makes a gate stricter or more honest, none makes one easier to pass):*
    - **R4:** where the two Blackwell runs disagree on a feature, the Spark is still flagged when it is
      farther from each Blackwell run than the Blackwell runs are from each other (differing items for
      the heading and chapter lists, the absolute difference for counts). As written, one heading that
      wobbled between the Blackwell runs exempted the whole heading sequence, however different the
      Spark's was. Where the Blackwell runs agree, the rule is unchanged.
    - **R4:** every arm extracts with `--no-cache`. The extraction cache is keyed on the source file
      only, so later arms were served the first arm's HTML and their AI passes never reached the arm's
      target; it would also have stored a Spark arm's output in the production cache. A `--book` subset,
      or a book whose served build differs from the run's first reading of that machine, is incomplete,
      never a clearing run.
    - **R2:** a clause that could not be tested is not a pass. A failed clause still fails the gate;
      otherwise a source with key rows of which none was paired, or non-library key rows of which none
      was compared, makes the gate "could not assess". (A source with no key rows is not a gap.)
    - **R3:** with no page paired in a pair, the failures clause is still applied: failing it fails the
      pair (a Spark that fails every degraded page is worse, not unknown).

### Deferred to Implementation

- **Quiet-window check.** Whether `/tier-status`, or any endpoint the tunnel forwards, reports running
  requests. If it does, the tools record it before and after each request and flag requests made
  under load. If not, Spark runs require Joe's attestation flag, which is recorded, and the two-run
  comparison serves as the noise check.
- **Status freshness.** R8 says under 30 s; `qwen-spark-direct` accepts up to 90 s. The R1 probe
  records the observed `age_s`. If healthy tiers routinely reach 30 s, raising the limit is Joe's
  decision, recorded on EB-403.
- **The OCR timeout on the Spark.** Compare `LocalVisionProvider`'s timeout with the probe's
  8,192-token timing. If it is too short, add an optional `LOCAL_LLM_VISION_TIMEOUT_S` with the same
  precedence as `LOCAL_LLM_N_CTX`.
- **Where `Convert-ToKindle` publishes to `output/`.** The end check must run before that step on
  every exit path, including the raw-PDF fallback.
- **How the side-by-side calls `Get-ChapterStructure`.** It needs a pwsh child that imports the module
  under the arm's environment and returns the chapter list as JSON.
- **Whether SGLang's response `model` field equals the alias.** Record it either way.
- **Which conversion signals the side-by-side can read reliably.** Read one book's output by hand
  before choosing the parsers.
- **Headers and footers in the CER reference, and the degradation strength.** Inspect a 2-page raw
  sample from each arm and condition before freezing the page set. The degraded pages must stay
  legible to a person.
- **Exact names of helpers, CLI subcommands and exception classes.**

## Output Structure

    tools/llm_targets/
        __init__.py           # empty; imports nothing from llm_providers
        identity.py           # Unit 1: tunnel check, /tier-status, SB hash; Blackwell and R9700 readers
        resolve.py            # Unit 8: availability + cleared_for, start and end checks
        cli.py                # Unit 8: resolve and check for PowerShell callers (JSON out)
    tools/llm_target_probe.py         # Unit 2
    tools/llm_calllog.py              # Unit 3 (writer)
    tools/llm_call_report.py          # Unit 3 (reporter)
    tools/book_filer/spark_measurement.py   # Unit 4
    tools/ocr_bench.py                # Unit 5
    tools/conversion_side_by_side.py  # Unit 7
    data/batch_reports/eb403-spark/   # tracked metrics, verdicts, identity snapshots, OCR page set

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation
> specification. The implementing agent should treat it as context, not code to reproduce.*

How a measurement reaches the Spark (Stage B):

```mermaid
flowchart TD
    M[Measurement tool] --> I0["Identity before: tunnel owned_verified + /tier-status (hash, run_id)"]
    I0 -- unavailable --> F[Stop: could not assess]
    I0 --> E["Child env: arm's LOCAL_LLM_* set, others blank, cloud keys blank"]
    E --> R[Production code path: text_provider, Send-ToTextLLM, local_vlm_ocr, or SparkMeasurementClient]
    R --> I1{"Identity after each request or run: same hash and run_id?"}
    I1 -- yes --> R
    I1 -- no --> F
    R -. every call .-> L[(Call log, counts only)]
```

How a production job uses the Spark (Stage C, built only for task types that passed):

```mermaid
flowchart TD
    J["Convert-ToKindle -TextTarget spark / -OcrTarget spark"] --> G{"Input under an intake source?"}
    G -- yes --> X[Refuse]
    G -- no --> S["cli.py resolve: available? identity in cleared_for[task]?"]
    S -- no --> X2[Fail with reason: unavailable, not_cleared, reopen_eligible. No fallback, no cloud]
    S -- yes --> V["Set LOCAL_LLM_* around the steps that use them (restored in finally)"]
    V --> W[Extraction child + Get-ChapterStructure]
    W --> C{"cli.py check: same hash and run_id?"}
    C -- yes --> P[Publish to output/, log identity]
    C -- no --> N[Publish nothing, log reason]
```

Intake is in neither diagram on purpose. `tools/book_intake.py` keeps its own client, which cannot
reach the Spark (see Key Technical Decisions).

```mermaid
flowchart LR
    U1[U1 Identity readers] --> U2[U2 Probe]
    U3[U3 Call log]
    U2 --> U4[U4 EB-366 measurement]
    U2 --> U5[U5 OCR bench]
    U6[U6 Harness pins + text timeout] --> U7[U7 Side-by-side]
    U2 --> U7
    U4 -. text evidence .-> U8[U8 Resolver + cleared_for]
    U7 -. text evidence .-> U8
    U5 -. OCR evidence .-> U8
    U8 --> U9[U9 Convert-ToKindle targets]
```

## Implementation Units

### Stage A: Foundation

- [x] **Unit 1: Identity readers and target config**

**Goal:** One neutral module that says whether each machine is available and which build it serves.

**Requirements:** R8, R9, R10.

**Dependencies:** None.

**Files:**
- Create: `tools/llm_targets/__init__.py` (empty), `tools/llm_targets/identity.py`
- Modify:
  - `config/settings.json`: add `llm.targets` with `blackwell`, `spark` and `r9700`, each with a base
    URL, a model or alias, and timeouts per kind. The `spark` entry also carries
    `accepted_checkpoints`, `max_status_age_s` (30), `tunnel_check_script` and `sb_root`. There is no
    `cleared_for` yet.
  - `CLAUDE.md`: a short "LLM targets (EB-403)" section, which later units extend.
- Test: `tests/test_llm_targets_identity.py`, `tests/test_eb403_guards.py`

**Approach:**
- `identity.py` uses only the stdlib and `requests`, and imports nothing from `llm_providers`, so
  `tools/book_filer` may use it.
- Like `local_model.py`, it uses `trust_env=False` and no redirects. Loopback-only validation applies
  to `spark` alone; `r9700` is a LAN address.
- **Spark:**
  - The tunnel check runs the validated script with pwsh `-NoProfile`, an argument list and a short
    timeout, and parses the one JSON line. Only `owned_verified` passes; every other state or reason
    becomes the refusal reason.
  - `/tier-status` must show `state` `serving`, `provenance_verified` as the boolean `true`, a finite
    `age_s` from 0 to under `max_status_age_s`, an accepted checkpoint, and all eight identity fields.
  - The hash is SB's compact, sorted-key sha256 over the eight fields. If the status carries its own
    `model_identity_sha256`, the two must agree.
- **Blackwell:** `/models` plus `/props`. The fingerprint is equal to `local_model._fingerprint` for the
  same answers.
- **R9700:** `/v1/models` plus `/props`, the same fields `LocalVisionProvider.describe()` reports,
  read directly.
- **Result:** availability with a reason code, the identity fields, the hash, the `run_id` and the
  observed age. It never raises on a server answer and never copies server text into reasons.
- **Guard test:** no file under `tools/`, `module/` or `scripts/` names `Start-PilotTunnel`,
  `Stop-PilotTunnel`, `Ensure-SparkOperatorTunnel`, `Invoke-SparkLLMStack`, or any park or unpark
  entry point.

**Patterns to follow:**
- `tools/book_filer/local_model.py`: probe never raises; loopback rewrite; no server text in errors.
- `qwen-spark-direct` `validate_identity`, as the reference semantics.

**Test scenarios:**
- Happy path: a fixture status matching `qwen-spark-direct`'s pinned fields gives the same hash as
  SB's pin, `2edc6cd4...`.
- Happy path: the same identity with a different `run_id` gives the same hash, and the run id is
  recorded separately.
- Happy path: a Blackwell `/props` fixture gives the same fingerprint as `local_model._fingerprint`.
- Edge case: `age_s` 29.9 passes. 30 fails as `stale`, and so do NaN and negative values.
- Error path: `provenance_verified` given as the string `"true"` fails (it must be a boolean).
- Error path: `state` `parked` or `draining`, or a missing identity field, each gives its own reason
  code.
- Error path: a checkpoint not in `accepted_checkpoints` fails as `checkpoint_not_accepted`.
- Error path: a tunnel script that is missing, times out, prints non-JSON, or reports `absent` or
  `unverifiable` each means unavailable, with the reason passed through.
- Error path: the script path in config is a UNC path, lies outside `sb_root`, or crosses a reparse
  point: refused at load.
- Error path: a status body containing a fake secret is never echoed into a reason string.
- Integration: a non-loopback `spark` URL in config is refused at load. The LAN `r9700` URL is
  accepted.
- Integration: the hands-off guard fails when a scratch copy of a module file gains a
  `Start-PilotTunnel` call. This checks that the guard works.

**Verification:**
- No test opens a socket (socket guard, as in `tests/test_book_filer_local_model.py`).
- A read-only check against the live tier reports `available` and SB's pinned hash. Joe runs it, or a
  session with his approval, and the record says which.

- [x] **Unit 2: Request-shape probe (R1)**

**Goal:** Learn whether each EA request shape works on a target before any real content is sent, and
time prefill and decode.

**Requirements:** R1, R6; informs R8 (freshness) and the timeouts.

**Dependencies:** Unit 1.

**Files:**
- Create: `tools/llm_target_probe.py`
- Test: `tests/test_llm_target_probe.py`

**Approach:**
- `--target blackwell|spark|r9700`. Synthetic requests only, generated in code:
  - **`intake_json_schema`:** the exact `LocalModelClient` body (strict `json_schema` from
    `card.build_schema`, seed 366, temperature 0, thinking off, max 1,024) on a fabricated
    front-matter text. Validity is judged by `card.make_card`.
  - **`text_json_object`:** `request_text`'s body on a fabricated paragraph list.
  - **`ocr_page`:** the `local_vlm_ocr` payload on a generated text image with known words, sent once at
    the production budget and once with an 8,192-token budget.
  - There is no VQA shape: VQA stays closed.
- Each shape is sent twice. The text shapes also send one prompt of realistic size (about 24,000
  characters for intake, about 9,000 words for chapter analysis) to time prefill.
- Each request records:
  - HTTP status, whether the answer parsed, whether it was valid, and `finish_reason`;
  - whether thinking leaked (a `<think>` tag or non-empty reasoning content);
  - latency, prompt and completion tokens, and whether the two repeats were identical;
  - the identity before and after, and the observed `age_s` (Spark).
- It writes a JSON and markdown record to `data/batch_reports/eb403-spark/probe-<target>-<stamp>.*`,
  with the margin text frozen in, and a pass or fail line per shape.
- It refuses to run if the target is unavailable, and records `job_kind: measurement`.

**Execution note:** Run against `blackwell` and `r9700` first, as the known-good baseline. Expect zero
failures there before believing a Spark result (Calibration-Sessions discipline).

**Patterns to follow:** `tools/debug_guided_json_preflight.py`; `tests/test_text_provider.py`
monkeypatching.

**Test scenarios:**
- Happy path: a fake transport answering valid JSON gives `pass` on every shape, and the record carries
  both identities and the margin text.
- Error path: a 400 on `json_schema` gives `fail` with status 400 for that shape only; the other shapes
  still run.
- Error path: an answer containing `<think>` fails the shape as `thinking_leak`.
- Error path: `finish_reason: length` fails as `truncated`.
- Edge case: the repeats differ. This is recorded as `repeat_identical: false`, and the shape still
  passes.
- Edge case: the hash or `run_id` changes between readings, which marks the record "could not assess".
- Integration: the request bodies are built from fixed synthetic strings only. A test scans them for
  path separators and file extensions.

**Verification:** Probe records exist for `blackwell` (all pass), `r9700` (OCR passes) and `spark`. Each
Spark shape has a stated pass or fail, and the 8,192-token result and the prefill timings are recorded.

- [x] **Unit 3: EA call log and report (R5)**

**Goal:** Record every EA model call so Joe can decide on Phase 3 from evidence.

**Requirements:** R5.

**Dependencies:** None. It lands early, because it needs elapsed time to be useful.

**Files:**
- Create: `tools/llm_calllog.py`, `tools/llm_call_report.py`
- Modify:
  - `tools/llm_providers/text_provider.py`: one line per call;
  - `module/EbookAutomation.psm1`: `Send-ToTextLLM` writes one line per call, and a new
    `Write-EbookLlmCall` helper is added;
  - `tools/book_filer/local_model.py`: an optional `call_recorder` callback, with no new import;
  - `tools/book_intake.py` and `tools/book_intake_pilot.py`: pass the recorder;
  - `tools/llm_providers/local_provider.py`: one line per vision call;
  - `config/settings.json`: `llm.call_log`;
  - `feature-manifest.json`: the new exported function.
- Test: `tests/test_llm_calllog.py`, `tests/test_llm_call_report.py`, extended
  `tests/Send-ToTextLLM.Tests.ps1`, extended `tests/test_book_filer_local_model.py`.

**Approach:**
- The writer builds each line from the fixed key set only. `status` must match `^[0-9]{3}$` or
  `^[A-Za-z_][A-Za-z0-9_.]*$`. The job kind comes from `EBOOK_LLM_JOB_KIND`, which defaults to
  `production`; the measurement tools set `measurement`.
- Appends are single writes followed by fsync, as in `book_filer/journal.py`. The writer is not
  imported from `book_filer`, which keeps the packages apart.
- A write failure never breaks the job: it is logged at debug level and dropped.
- The reporter checks each line against the schema and skips bad or torn lines, with a count. It
  maps endpoints to target names from `llm.targets`, and prints:
  - calls and outcomes by day, task, target and job kind;
  - total and 95th-percentile seconds;
  - an hour-of-day histogram of waits and skips.

**Test scenarios:**
- Happy path: a 503 with `Retry-After: 5` in `local_model` records one `waited` line of 5 s. Giving up
  records `skipped`, and a successful answer records `ok` with its token counts.
- Happy path: `request_text` raising `ConnectionError` records `failed` with the class name and no
  message text.
- Happy path: `Send-ToTextLLM` with a mocked `Invoke-RestMethod` records one line in the same format,
  for success and for a throw.
- Edge case: an unwritable log path leaves the job's result unchanged.
- Edge case: a torn final line and a line with an unknown key are skipped and counted by the reporter.
- Error path: a recorded line never contains the prompt text. A test injects a sentinel into the
  prompt and greps the log.
- Integration: lines written by Python and PowerShell parse with the same reader and land in the same
  report rows.

**Verification:** A forced 503 against a mock in each language produces lines, and the report shows
them under the right target and job kind.

### Stage B: Measure through today's code paths

- [x] **Unit 4: EB-366 Spark measurement, paired comparison and intake refusal (R2, R12)**

**Status:** Done 2026-12-13: the Spark failed the text gate, so conversion text stays off it.

**Goal:**
- Measure the Spark build on EB-366's ground truth with every private row withheld.
- Compare it with the Blackwell on identical rows by a frozen margin.
- Prove that production intake cannot reach the Spark.

**Requirements:** R2, R6, R12, R13.

**Dependencies:** Unit 1. A passing `intake_json_schema` probe from Unit 2 for the same identity hash,
checked by preflight.

**Files:**
- Create: `tools/book_filer/spark_measurement.py`
- Modify:
  - `tools/book_filer/config.py`: `IntakeConfig.__post_init__` refuses port 13000, and
    `load_intake_config` refuses `llm.targets.spark.base_url`;
  - `tools/book_intake_pilot.py`: `--machine blackwell|spark` on `preflight`, `trial`, `run`,
    `repeat-check` and `score`; a new `compare` command; `score` names its summary by machine and build
    for a Spark run and refuses to overwrite an existing file;
  - `tools/book_filer/pilot_run.py`: the private-row filter plus run-summary `population`, `machine`,
    `withheld_rows` and the Spark identity snapshot;
  - `tools/book_intake.py`: `register-build` refuses a run whose summary says `machine: spark`.
- Modify at run time (operational, Joe at console): `data/batch_reports/eb366-intake-pilot/
  deviations.md`, the departure entry.
- Create at run time: `data/batch_reports/eb403-spark/r2-compare-<stamp>.md` and `.json` (counts
  only).
- Test: `tests/test_book_filer_spark_measurement.py`, plus extensions to
  `tests/test_book_intake_pilot.py`, `tests/test_book_filer_local_model.py`,
  `tests/test_book_filer_config.py` and `tests/test_book_intake_cli.py`.

**Approach:**
- **`SparkMeasurementClient` subclasses `LocalModelClient`.**
  - It overrides `__init__`: it takes the Spark URL and alias from `llm.targets.spark`, builds the same
    locked-down session, and never builds an `IntakeConfig`.
  - It overrides `probe_identity` to map Unit 1's result to an `Identity`:
    - `fingerprint` = SB's hash;
    - `weights_file` = checkpoint@revision;
    - `quantisation` = precision;
    - `n_ctx` = context;
    - `build` = image id;
    - `tier`, `selection_id` and `backend_model` empty, so `_headers_match` has nothing to compare.
  - The request body, seed, schema, thinking-off setting and attempt cap are inherited unchanged, so
    `request_settings()` and the design digest are untouched.
  - The pilot's existing identity check after each answer compares fingerprints, so a checkpoint
    change stops the run. The run summary also records the `run_id` at each probe, and the comparison
    reports a `run_id` change.
- **The Spark path is reachable only through `--machine spark`.**
  - `preflight --machine spark` checks the tunnel, the status, the probe record for this identity, and
    whether any key row has already moved. It prints the withheld and compared counts per source and
    role.
  - `trial --machine spark` includes the private canary from `build_canaries`, and must record it as
    withheld.
  - `run --machine spark` drops every row whose pre-screen decision is private, from the key and pilot
    roles, before `process_rows`. Shelved library books stay. The opening canary stays on the cleared
    path.
  - `repeat-check --machine spark` draws its 20 rows from non-withheld key rows only, and says so.
- **Scoring and comparison.**
  - `score --machine spark` runs the unchanged scorer. Withheld rows count as unassessed, so the result
    is provisional and the non-library figures are withheld, as the frozen rule says. The summary goes
    to `summary-spark-<fp12>.md`, and an existing file is never overwritten. The Blackwell's
    `summary.md` and its run folder are not touched.
  - `compare --blackwell <fp> --spark <fp>` builds `_score_input` for both run folders. It keeps the
    rows asked of both builds and left out of neither, and applies `pilot_score.verdict` to each. Per
    source, it counts right-as-shown and non-library-shown-as-library.
  - The comparison applies the frozen R2 margin and writes counts only, with:
    - both identities and both repeat-check results;
    - the departure line;
    - "provisional by the frozen rule" for the Spark build.
- **Production refusal.** The four guards in Key Technical Decisions, each with its own test.

**Execution note:**
- Write the refusal tests first: production intake refuses the Spark by identity, port, URL and
  registry. Then build the measurement path.
- Run the full existing pilot and intake suites before and after. The Blackwell replay must stay
  byte-identical.

**Patterns to follow:**
- `pilot_run.rows_for_run` and `run_after_opening`.
- `_find_run_folder`'s build-scoped refusal.
- `tests/pilot_fixtures.py` (`FakeClient`, `identity()`).

**Test scenarios:**
- Happy path: `run --machine spark` on fixtures sends no request for a private row. The fake transport
  records bodies, and none contains a private canary's token. The summary lists the withheld ids and
  `population: private_withheld`.
- Happy path: `score --machine spark` reports provisional with the non-library figures withheld. The
  scorer version, rules and design digest are unchanged, the gate passes, and the Blackwell's
  `summary.md` keeps its bytes.
- Happy path: `compare` on fixtures where the Spark gets 2 fewer rows right in one source passes that
  clause. 3 fewer fails it. One extra non-library-shown row passes; two fail.
- Edge case: a row left out (source missing) in the Spark run only is excluded from both sides of the
  comparison.
- Edge case: an old run summary with no `population` is treated as `full` and behaves as before.
- Error path: `score --machine spark` when `summary-spark-<fp12>.md` exists refuses and writes nothing.
- Error path: `IntakeConfig` with `model_base_url` `http://127.0.0.1:13000/v1` raises, and
  `load_intake_config` with a URL equal to the configured Spark URL on another port raises.
- Error path: `LocalModelClient.probe_identity` against an SGLang-shaped fake (no tier, no `/props`)
  returns unknown, and `complete` raises `HarnessFault`.
- Error path: `register-build` on a run summary with `machine: spark` refuses.
- Error path: `preflight --machine spark` with no passing probe record for the served identity fails
  with that reason.
- Error path: the Spark hash changes mid-run, so the run stops with `identity_changed`. A `run_id`
  change with the same hash is recorded and reported by `compare`.
- Integration: an import scan proves `tools/book_intake.py`, and every module it imports, never import
  `book_filer.spark_measurement`.

**Verification:**
- All pilot, intake and Stage 1 tests pass, and the Blackwell replay is byte-identical.
- Operational: R2 runs only if it can finish before Joe's first EB-402 `move` that touches a key row.
  Otherwise it is recorded on EB-403 as not run.

- [x] **Unit 5: OCR bench on degraded pages (R3)**

**Status:** Done 2026-12-13: no worse than the R9700, accepted by Joe.

**Goal:** An objective answer to whether the Spark reads scan-like pages at least as well as the R9700,
through the production OCR path.

**Requirements:** R3, R6, R13.

**Dependencies:** Unit 1. A passing `ocr_page` probe from Unit 2 for the Spark identity.

**Files:**
- Create: `tools/ocr_bench.py`
- Modify: `tools/local_vlm_ocr.py`. `_local_pages` adds a per-page `failure_class` (`refusal`,
  `truncated`, `timeout`, `http_<code>`, `empty`, or the exception class) beside `failed_pages`. This
  is additive; production behaviour is unchanged.
- Create at run time:
  - `data/batch_reports/eb403-spark/ocr-page-set.json`, committed before any arm runs (this is the
    freeze);
  - `data/batch_reports/eb403-spark/ocr-<stamp>.md` and `.json`.
- Test: `tests/test_ocr_bench.py`, extended `tests/test_local_vlm_ocr.py`

**Approach:**
- **`draw`** applies the eligibility rules and the seed to the 9 PDF baseline books in `archive/`. It
  writes the page set:
  - file names, content hashes, pages and reference-text digests;
  - exclusion counts by reason;
  - the normalisation rules, the degradation recipe and its seed, and the R3 margin text.
- **`build`** renders each page at 300 DPI, applies the frozen degradation (a skew of up to 1 degree,
  blur, Gaussian noise, JPEG at fixed quality, all with Pillow), and wraps each page in a one-page,
  image-only PDF under `%LOCALAPPDATA%`. The clean condition uses the original page.
- **`run --arm r9700|spark`** sends every page, clean and degraded, through `local_vlm_ocr`'s production
  page path.
  - Targets are given explicitly from `llm.targets`, with `n_ctx` from the identity reader (131072 on
    the Spark, so the production rule gives 200 DPI). Nothing depends on `.env`.
  - Each arm runs twice, interleaved with the other machine to spread out time-of-day effects.
  - Identity is read before the run and after every page.
  - Per page, it records CER and the failure class. Transcriptions stay under `%LOCALAPPDATA%`.
- **The Spark arm needs the quiet-window check** (see Deferred to Implementation).
- **`report`** applies the frozen margin to the degraded pages and prints:
  - the paired mean difference and its bootstrap interval;
  - the tail count and the failure counts, for each run pair;
  - each arm's own run-to-run difference;
  - the clean-page results, marked "for reference";
  - a plain verdict (`no worse`, `worse` or `could not tell`);
  - the confound line (served model plus its production DPI) and the simulated-scan limit line.
- **`clean`** deletes the raw outputs once Joe has recorded the verdict.
- Edit distance and the bootstrap are small pure-Python routines. No new dependency.
- **SB-231's 32K `sb-vision`** is a later arm with the same page set, told apart by its `n_ctx`.

**Execution note:** Read a 2-page raw sample from each arm and condition before freezing the
degradation and the page set (learning: scrum-283).

**Test scenarios:**
- Happy path: CER of identical strings is 0, and one substitution in 100 characters gives 0.01.
  Normalisation makes `ﬁ` equal `fi` and joins `hyphen-\nated` into `hyphenated`.
- Happy path: the draw and the degraded images are byte-identical for the same seed and files.
- Edge case: pages with `(cid:`, U+FFFD, invisible text, an image under the text, an OCR producer, or
  two column bands are excluded and counted by reason.
- Edge case: an empty transcription is a `refusal` with CER 1.0, counted separately.
  `finish_reason: length` is `truncated` and is kept apart from CER.
- Error path: the page-set hashes do not match the files on disk, so `run` refuses.
- Error path: the Spark identity changes during a run, so that run is "could not assess" and the
  verdict is "could not tell".
- Integration: on synthetic paired differences, a 95% upper bound of +0.5 passes and +0.6 fails.
  3 pages over +5 points fails the tail cap. Pairs that disagree give "could not tell".
- Integration: `_local_pages` with a fake provider raising `Timeout` on one page returns the same text
  and `failed_pages` as before, plus `failure_class: timeout`.

**Verification:**
- The page set is committed before the first arm runs.
- The report states a verdict, the noise and the identities.
- Three degraded pages are checked by eye against their transcriptions before the verdict is recorded
  on EB-403. The record names who checked them.

- [x] **Unit 6: Harness pins and the text timeout knob**

**Status:** Done 2026-12-12.

**Goal:** A regression diff can never come from a model switch, and Spark text calls get a timeout
long enough for their answers.

**Requirements:** R11, R13; a prerequisite for R4.

**Dependencies:** None.

**Files:**
- Modify:
  - `tools/llm_providers/text_provider.py` and `module/EbookAutomation.psm1` (`Send-ToTextLLM`): read an
    optional `LOCAL_LLM_TEXT_TIMEOUT_S`, where blank means the config value;
  - `tools/scan_bench.py`: `child_env` sets the text variables to `""`, and run-meta records the text
    identity;
  - `tools/test_pipeline.py`: `run_extraction` and the full-conversion subprocess;
  - `tools/batch_qa.py`: its `subprocess.run` calls;
  - `tests/recapture_baselines.py`: `__metadata__` gains the text identity;
  - `tests/validate_against_baseline.py`: warns when the text identity differs from the capture.
- Test: `tests/test_harness_target_pins.py`, extended `tests/test_text_provider.py`,
  `tests/Send-ToTextLLM.Tests.ps1` and `tests/test_scan_bench.py`.

**Approach:**
- The pinned variables are `LOCAL_LLM_TEXT_BASE_URL`, `LOCAL_LLM_TEXT_MODEL` and
  `LOCAL_LLM_TEXT_TIMEOUT_S`. The text-side harnesses also pin `LOCAL_LLM_BASE_URL`,
  `LOCAL_LLM_VISION_MODEL` and `LOCAL_LLM_N_CTX`. All are set to `""` in child environments, so each
  harness resolves from config.
- One shared helper builds the pinned environment, reused by every harness.

**Execution note:**
- First record what each harness resolves today: run the resolvers with the current environment and
  `.env`, and print the resolved URL and model, never `.env` itself.
- If pinning would change any harness's resolved target, stop and ask Joe before going on.
- Add characterization tests for the current default resolution of `resolve_text_target`,
  `resolve_local_vqa_target` and `Send-ToTextLLM` first.

**Test scenarios:**
- Happy path: with no `LOCAL_LLM_TEXT_TIMEOUT_S`, the timeout is the config's 120. With `300`, it is
  300. With `""`, it is 120. With `0` or a non-number, it is an error.
- Integration: `scan_bench.child_env`, `test_pipeline`'s subprocess env and `batch_qa`'s env contain
  `""` for every pinned variable, even when the parent sets them to the Spark.
- Integration: `validate_against_baseline` warns, without failing, when the recorded text identity
  differs.

**Verification:**
- The characterization tests pass.
- `python tools/test_pipeline.py --quick` and `tests/validate_against_baseline.py` pass unchanged.

- [ ] **Unit 7: Conversion side-by-side (R4)**

> **Parked 2026-12-19, not run (EB-406 closed).** The tool is built (PR #246). The smoke run showed every
> chapter-structure call cut off on both machines (EB-410, fixed in PR #257) and the tool reading null == null as
> agreement (local todo 008, fixed under EB-418: a failed or skipped call, a null list, or a list with no answered
> call now makes the book "could not assess"). R2 failed, which closes conversion text for Spark build 2edc6cd4,
> so R4 would decide nothing. It runs only if text reopens: when SecondBrain serves a different Spark build, R2 is
> run first, then R4. Record: `data/batch_reports/eb403-spark/r4-not-run-20261213.md`.

**Goal:** A report showing where the Spark's text analysis differs from the Blackwell's on the 10-book
corpus beyond each machine's own noise, with books flagged by the frozen criterion.

**Requirements:** R4, R6, R13.

**Dependencies:** Units 1 and 6. A passing `text_json_object` probe from Unit 2 for the Spark identity.

**Files:**
- Create: `tools/conversion_side_by_side.py`
- Create at run time: `data/batch_reports/eb403-spark/side-by-side-<stamp>.md` and `.json`
- Test: `tests/test_conversion_side_by_side.py`

**Approach:**
- For each book in `tests/expected_baselines.json` (sources in `archive/`), it runs four times, in the
  order Blackwell, Spark, Blackwell, Spark:
  - the extraction stage, with the same arguments as `test_pipeline.run_extraction`;
  - `Get-ChapterStructure` on the extracted text, through a pwsh child.

  Together these are every text-model call a conversion makes.
- Each run has its own output directory under `%LOCALAPPDATA%`. Its child environment comes from Unit
  6's pinned helper, with the arm's `LOCAL_LLM_TEXT_*` values (Spark: timeout 300) and
  `EBOOK_LLM_JOB_KIND=measurement`.
- Identity is read before and after each run. A changed hash or `run_id` makes that book "could not
  assess".
- From each output it extracts:
  - the heading sequence (level plus text) and the TOC entries;
  - the chapter list from `Get-ChapterStructure`;
  - the paragraph count;
  - the AI passes' applied counts from the log.
- The report shows, per book:
  - the noise floor (each machine's run 1 against its run 2);
  - the cross-machine differences beyond it;
  - whether the book is flagged by the frozen R4 criterion;
  - both identities and the confound line.
- It runs from the main working tree, never a worktree, launched in the background with start and
  finish lines. A `clean` command deletes the raw outputs after Joe's reading.

**Test scenarios:**
- Happy path: two identical fixture outputs give zero differences and no flag. A renamed heading shows
  as one difference with both texts, and flags the book.
- Edge case: a difference present in both Blackwell runs is within noise, and is not reported as a
  cross-machine difference.
- Edge case: an AI-pass count off by 2 on a base of 5 does not flag; off by 3 it flags.
- Error path: one run fails or the identity changes. That book is "could not assess", and the others
  continue.
- Integration: each run's child environment has the arm's text target, `""` for every other routing
  variable, and blank cloud keys.

**Verification:** The report covers all 10 books with identities, noise floors and flags. Joe has read
every flagged book before any identity is added to `cleared_for.conversion_text`, and the record names
who read them.

### Stage C: Per-job targets, built only on passed evidence

Stage C starts only when at least one task type has a passing record: R2 plus R4 for text, or R3 for
OCR. Each part is built only for the task type that passed.

- [x] **Unit 8: Resolver, `cleared_for`, and start and end checks**

**Status:** Done 2026-12-15 (EB-407). Joe approved the first OCR entry on 2026-12-16; there is no text list.

**Goal:** One rule, usable from Python and PowerShell, for whether a job may use the Spark for a task,
and whether the build at the end is the build at the start.

**Requirements:** R8, R10, R11.

**Dependencies:** Unit 1, plus a passing record for at least one task type.

**Files:**
- Create: `tools/llm_targets/resolve.py`, `tools/llm_targets/cli.py`
- Modify: `config/settings.json`: `llm.targets.spark.cleared_for` with `conversion_text` and `ocr`
  lists. Each entry holds the hash, the eight fields, `evidence` (report paths), `date` and
  `cleared_by`. Lists start empty; Joe adds entries.
- Test: `tests/test_llm_targets_resolve.py`

**Approach:**
- `resolve(task, name)` returns the URL, model, timeout, identity, hash and `run_id`, or a refusal
  with one of these reasons:
  - `unavailable:<reason>`;
  - `not_cleared`;
  - `reopen_eligible` (the served build differs from a cleared one only in `image_id` or
    `source_revision`);
  - `conflict` (a paid-provider switch is set together with a named Spark target).
- Naming `blackwell` or `r9700` is the same as naming nothing, apart from recording the identity.
- `check(pin)` reads the identity again and requires the same hash and `run_id`.
- The CLI prints one JSON line for `resolve` and `check`, and exits non-zero with a reason code and no
  stack trace. PowerShell uses only this CLI and never computes a hash.

**Test scenarios:**
- Happy path: a Spark identity in `cleared_for.ocr` resolves for `ocr` with its timeout, and is refused
  for `conversion_text`.
- Error path: the same checkpoint and revision with a new `image_id` gives `reopen_eligible`. A new
  revision gives `not_cleared`.
- Error path: `EBOOK_TEXT_PROVIDER=claude` with a named Spark target gives `conflict`, and no request is
  made to any host (the mock asserts it).
- Error path: the Spark is unavailable, so the result is `unavailable` with Unit 1's reason. There is
  no fallback to `blackwell` and no cloud request.
- Error path: `check` with the same hash but a new `run_id` fails.
- Integration: `cli.py resolve` returns valid JSON with exit 0. An unavailable target gives a non-zero
  exit, a reason code, and nothing else on stdout.

**Verification:** The resolver tests pass, and `cleared_for` is empty in the committed config until Joe
adds an entry.

- [x] **Unit 9: `Convert-ToKindle -TextTarget` and `-OcrTarget`**

**Status:** Done 2026-12-16 (EB-407), `-OcrTarget` only; conversion text failed R2, so `-TextTarget` was not
built. Proven on a real 458-page scan: all 458 OCR calls went to the Spark and succeeded (4,880 s), the
identity matched at the start and the end, and the environment was restored. Follow-ups: EB-412 (layout of
any whole-book vision OCR) and EB-413 (one failed page falls back to Tesseract, even with `-OcrTarget`).

**Goal:** Joe can run one conversion's text analysis, or its OCR, on the Spark, checked at start and
end. Each parameter exists only if its task type passed.

**Requirements:** R7, R8, R10, R13.

**Dependencies:** Unit 8.

**Files:**
- Modify: `module/EbookAutomation.psm1` (`Convert-ToKindle`), `feature-manifest.json`, `CLAUDE.md`
- Test: `tests/Convert-ToKindle.Targets.Tests.ps1`

**Approach:**
- **Before any work:**
  - The input's resolved path must not lie under any `library.intake` source root (case-insensitive,
    after resolving links). Otherwise refuse.
  - `cli.py resolve` must pass for the task.
- **Variables.** The parent sets the existing variables only around the steps that use them:
  - text: `LOCAL_LLM_TEXT_*` around the extraction child and `Get-ChapterStructure`;
  - OCR: `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_VISION_MODEL` and `LOCAL_LLM_N_CTX` around the extraction
    child only, so a later VQA step never sees them.

  Prior values are restored in `finally`, keeping "absent" apart from "empty".
- **Before publishing:** `cli.py check` with the start pin, on every exit path including the raw-PDF
  fallback. A mismatch publishes nothing and logs the reason.
- **The log** records the resolved target, identity and hash at the start, and the check result at the
  end, as structured `Write-EbookLog` lines.
- With neither parameter, `Convert-ToKindle` behaves as today: same requests, same outputs, and no new
  log lines.

**Execution note:** Before editing `Convert-ToKindle`, run `python tools/test_pipeline.py` and
`tests/validate_against_baseline.py` to record the current state. After editing, run the full suite.

**Test scenarios:**
- Happy path: with the resolver mocked as cleared, the extraction child sees the Spark values. After
  the call, the parent's variables equal their prior values, including a variable that was absent.
- Happy path: with `-OcrTarget spark` and `-ValidateVisual`, the VQA step's environment carries the
  prior vision values, not the Spark's.
- Error path: the resolver returns `not_cleared`, so the conversion stops before starting the child,
  names the reason, and leaves the variables unchanged.
- Error path: the end check fails, so nothing is published to `output/`, and the variables are still
  restored.
- Error path: the child throws, and the variables are restored (`finally`).
- Error path: an input under an intake source root with `-TextTarget spark` is refused before the
  resolver is called.
- Integration: a default conversion (no target) has the same log lines and output as before.

**Verification:**
- The Pester suite, the full `test_pipeline.py` run and the baseline validation pass.
- The verify-manifest script passes.
- One canary book converted with the cleared target logs both checks.

## System-Wide Impact

- **What it touches:**
  - Stage A and B add measurement tools and the call log;
  - one additive failure class in `local_vlm_ocr`;
  - one optional timeout variable;
  - harness pins;
  - the pilot CLI gains `--machine` and `compare`;
  - intake gains three refusals.

  Production behaviour changes only through the refusals, the pins, and the call-log lines. Stage C
  adds two optional `Convert-ToKindle` parameters.
- **How errors travel:**
  - A Spark job that is unavailable or not cleared fails before work starts.
  - An identity change by the end check publishes nothing.
  - Ordinary request errors keep today's graceful-skip behaviour and appear in the call log.
  - No path turns a local failure into a cloud request.
- **State risks.** Pilot run folders are per build, and the Blackwell's summary is never overwritten.
  Raw outputs and the call log live outside the repo, and raw outputs are deleted after each verdict.
  `cleared_for` changes are Joe's edits, each naming its evidence and who cleared it.
- **Other surfaces that need the same change.** `Send-ToTextLLM` and `text_provider` read the same
  variables, including the new timeout. VQA is untouched. `-ValidateVisual` never sees the Spark's
  vision values.
- **Behaviour that does not change:**
  - default targets and their precedence;
  - the intake client's request settings and identity rules;
  - the EB-366 frozen design, key, scorer and rules, and the measured registry;
  - `tools/extract_tts_text.py`;
  - scan-bench's vision pin;
  - the paid-provider switches;
  - SB's tunnel, gateway and serving.
- **Cross-project.** NEW DEPENDENCY: EbookAutomation → SecondBrain Spark tier. EA reads `/tier-status`
  through the operator tunnel, runs SB's `Test-PilotTunnel.ps1`, and computes SB's identity hash. If SB
  changes the status schema or the script, EA's Spark target becomes unavailable (it fails closed).
  Record this in `F:\Obsidian\SecondBrain\Resources\project-dependencies.json` through a SecondBrain
  session, and recheck it after vault auto-sync.

## Risks & Dependencies

| Risk | Mitigation |
|---|---|
| EB-402 moves a key file before R2 runs | R2 is opportunistic: recorded as not run, and nothing waits. Conversion text can then be cleared only by Joe's recorded decision on R4 alone. |
| SB switches the Spark's checkpoint, or withdraws the override | A different hash is not cleared, so EA fails closed. `reopen_eligible` separates image-only changes, which need only a probe pass. |
| SB's hash omits serving settings (MTP, template, token caps) and image support | The R1 probe is cheap; rerun it at the start of each measurement session and after any SB change Joe hears of. A build that loses image input fails OCR pages loudly (failure class), not quietly. The SB-258 note asks whether image input is supported. |
| Tunnel or status spoofed, or changed between check and use | SB's check verifies the listener is its own `ssh.exe`. Measurement tools re-read identity after every request; production jobs at start and end, and the end check blocks publishing. Residual: a swap and swap-back inside one job with the same `run_id` is impossible, because a relaunch changes `run_id`. |
| A `LOCAL_LLM_*` override left pointing at the Spark reaches it unchecked | This escape hatch exists today. Tools set it only in child environments; harnesses pin it to `""`; the call log shows every production call to the Spark's endpoint. |
| Status age routinely reaches 30 s | The probe records `age_s`. Raising the limit (SB's client accepts 90 s) is Joe's recorded decision. |
| SGLang rejects a request shape (strict `json_schema`, seed, top-level `chat_template_kwargs`, 8,192 tokens) | Unit 2 finds it before any real content is sent. That shape's measurement does not run, and the gap is reported. |
| Shared-tier noise hides real differences | Each arm runs twice with its own noise shown; paired differences with a bootstrap; a quiet-window check or attestation. "Could not tell" is a legitimate verdict. |
| Private-row withholding weakens the non-library comparison | Recorded as a departure with its numbers (19 of 35 non-library rows remain, 15 of one kind). The frozen rule's "provisional" is shown. |
| Pinning harnesses changes what they resolve today | Unit 6 records the current resolution first and stops for Joe on any change. |
| Concurrent master commits (other sessions) | Units land through worktree PRs. Re-check git state before each merge. `config/settings.json` edits are small and additive. |

## Phased Delivery

Each stage is one sub-ticket under EB-403 and one PR (or a small stack), shippable on its own:
1. **Stage A** (Units 1-3). Unit 3 should land first or alongside, so the call log accumulates. Then
   Joe runs the probes.
2. **Stage B** (Units 4-7). Unit 4 first if R2 can still run before EB-402's first key-row move. Then
   the OCR bench and the side-by-side.
3. **Stage C** (Units 8-9), only if a task type passed, and only that task type's parameter.
4. **Phase 3** (R14) is a sub-ticket that carries its trigger condition. It is not started by this
   plan.

## Operational Notes: measurement runbook

All runs start from the main working tree (`F:\Projects\EbookAutomation\`), with Joe's tunnel already
up. EA never starts the tunnel.
1. **Probe:** the known-good targets first (`blackwell`, `r9700`), then `spark`. Commit the probe
   records under `data/batch_reports/eb403-spark/`.
2. **EB-366 Spark measurement**, only if it can finish before the first EB-402 `move` that touches a key
   row:
   1. add the departure entry to `deviations.md`, with the withheld and compared counts;
   2. `preflight --machine spark`;
   3. `trial --machine spark`: the private canary must be withheld;
   4. `run --machine spark`, then `repeat-check --machine spark`;
   5. `score --machine spark` (reports provisional, by design);
   6. `compare`, and commit its counts-only record.

   Joe may ask SB to search the Spark server logs for the private canary token. That check is
   SB-owned and optional. If the move comes first, record R2 on EB-403 as not run, with the date.
3. **OCR test:**
   1. `draw` and `build`, then a 2-page raw sample from each arm and condition;
   2. freeze and commit the page set;
   3. the arms, each twice, interleaved, the Spark in a quiet window;
   4. `report`, three degraded pages checked by eye, then `clean`.
4. **Side-by-side:** in the background. Joe reads every flagged book, then `clean`.
5. **Recording:** each verdict goes on EB-403 as a comment with its identity hash, report path and who
   performed each human check. `cleared_for` entries are Joe's edits in `config/settings.json`.
6. **Call log:** Joe picks the review date. The report's production section is the Phase 3 input.

## Alternative Approaches Considered

- **Build the named-target layer first and measure through it** (rejected in the plan review). It
  builds every production path before knowing whether the Spark helps, and needs a measurement bypass
  that is itself a risk. Today's overrides plus identity bracketing measure the same code paths.
- **Check identity after every answer in production** (rejected in the plan review). It threads a
  fatal error through `extract_tts_text.py`'s AI passes, the project's highest-regression file, and
  through `Send-ToTextLLM`'s catch. Start and end checks in the parent, with publishing blocked on a
  mismatch, give the same guarantee per job.
- **Score cleared rows through the scorer** (rejected). Filtering withheld rows out of the scorer's
  input hides the frozen rule's "provisional" status. A `withheld_private` scorer state would change
  scorer v4 and trip the design gate. A separate paired comparison does neither.
- **Clean born-digital pages for the OCR verdict** (rejected in the plan review). Production OCR runs
  on scans and broken text layers, and both models would likely be near-perfect on clean renders.
- **Give the shared `LocalModelClient` a Spark identity mode** (rejected). `book_intake.py` would gain
  the same capability, the opposite of R12.
- **Duplicate the target rule in PowerShell** (rejected). PowerShell's JSON differs from Python's and
  would compute a different identity hash. One Python resolver behind a small CLI avoids both.
- **Copy SB's tunnel ownership test into EA** (rejected). SB owns that contract. Running its read-only
  script keeps EA in step with SB's changes, and fails closed if they diverge.

## Sources & References

- Origin: [docs/brainstorms/2026-12-12-eb403-spark-offload-requirements.md](../brainstorms/2026-12-12-eb403-spark-offload-requirements.md)
- EB-366 pilot plan (step 14, design gate, pre-screen counts): `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md`
- EB-402 Stage 1 plan (registry, design-gate statement): `docs/plans/2026-12-11-001-feat-eb366-stage1-review-approve-move-plan.md`
- Learnings: `docs/solutions/eb392-phase0-provenance-adaptive-ctx-scan-bench-2026-09-06.md`,
  `docs/solutions/eb377-phase3-50book-regression-sweep-2026-06-07.md`,
  `docs/solutions/eb361-vqa-grader-determinism-self-check-2026-06-02.md`,
  `docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`,
  `docs/solutions/scrum-283-cloud-vlm-evaluation.md`, `docs/solutions/eb353-vqa-grader-code-false-positive-2026-06-02.md`
- SecondBrain (read-only): `.codex/spark-setup/SparkModelControl.lib.ps1` (`Get-SparkTunnelState`),
  `.codex/spark-setup/clients/qwen-spark-direct/launch_direct.py` (`validate_identity`, `IDENTITY_FIELDS`)
- Related tickets: EB-403, EB-404 (coding-session pilot), EB-402, EB-366, SB-258, SB-277, SB-290, SB-231
