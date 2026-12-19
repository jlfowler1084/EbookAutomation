# Scan-Bench Benchmark Harness (EB-392)

Operator runbook for the 13-book scan-quality benchmark. Ticket EB-392, epic EB-391.
The CLI (`tools/scan_bench.py`) is implemented alongside this data; the subcommands and
flags below are the names the plan (`docs/plans/2026-09-05-001-feat-eb392-phase0-scan-bench-plan.md`)
fixes for it — treat this file as the contract, not as proof the tool already exists.

## What this is

September 2026 local-stack check: the vision server now reports context 32,768 and one slot.
The current grader still failed the clean-canary and strict repeatability checks, including
unsupported split-word claims. Keep the trust gate enabled and corroborate exploratory findings
against page renders. The manifest now pins one page per request; historical batch-8 scores
cannot be compared with this regime. The Row 0 migration recipe below describes the original
Phase 0 capture; cloud comparison now also requires explicit paid provider configuration.

A fixed 13-book corpus (`manifest.json`) that mirrors the production PDF-to-KFX conversion
path plus local-only VQA, so every later EB-391 phase is measured against the same books the
same way. No extraction, heading, OCR, or Calibre logic is exercised differently than
production — the harness calls `Convert-ToKindle` the way `Invoke-EbookPipeline`'s PDF branch
does (`-UseHtmlExtraction -NoCache`, plus `-OcrTarget <machine>`), never
`Invoke-EbookPipeline` itself (that entry point archives sources, runs TTS, and has no
timeout or output-dir control).

**Scan routing (EB-394).** `Convert-ToKindle` decides the route itself. It sends a PDF with no
text layer (90% or more of its pages under 50 characters) to whole-book local OCR, and converts
every other PDF from its text layer. The bench no longer passes `-UseOCR` from a classifier
verdict. Instead every run that converts names its OCR machine with `run --ocr-target
r9700|spark`, passed as `-OcrTarget`. The harness pins `EBOOK_OCR_DEFAULT_TARGET=none`, so the
named machine is the only one, and a run without a target is refused (exit 3). `--dry-run` and
`--vqa-only` need no target.

- **The Spark** needs `--quiet-attested-by NAME`, which is recorded in `run-meta.json`. The
  operator attests to it; an agent never attests for Joe.
- **Refused rows.** By R13, a Spark run refuses the rows whose source is under an intake root
  (A3, A5, A7 and B5 under `F:\Books\_Needs_Review`). They are recorded as `convert_refused`,
  with the fixed code in `refusal`, and the run goes on. `preflight --ocr-target spark` lists them.
- **No text check.** The bench always passes `-NoTextCheck` (`BENCH_ONLY_SWITCHES`): the advisory
  text check is not a bench metric.
- **What each row records:**
  - the route its own classify call predicted (`route_predicted`, `page_yield`: counts only);
  - the route `Convert-ToKindle` logged (`route`, `route_reason`);
  - any `refusal`;
  - the `ocr-target end` result (`ocr_result`, `ocr_pages`, `ocr_reused`).
- **Earlier runs.** A run-meta with no `ocr_target` key predates routing. Its conversions are not
  resumed (start a new run with a new label), but `--vqa-only` can still grade it. `row0-convert`
  is that record of conversions before routing.

## manifest.json schema

**Run-wide fields:**

| Field | Meaning |
|---|---|
| `schema_version` | Manifest format version (currently `1`). |
| `ticket` | `EB-392`. |
| `created` | Date the manifest (or its sha256 values) was last captured. |
| `provider.base_url` / `.model` | The resolved local VQA target (`sb-vision` alias). |
| `provider.expected_min_n_ctx` / `.expected_total_slots` | Row-0 label gates: preflight fails a `row0*` VQA run below these. |
| `vqa.dpi` / `.max_pages` / `.batch_size` / `.fallback_enabled` | Pinned VQA invocation flags — batch size 1 isolates pages after the September 2026 poor-OCR sweep demonstrated cross-page contamination at size 8. Earlier batch-8 scores are not comparable. |
| `cloud_policy` | `off` for cloud-off runs; the harness overrides this per-run via `--cloud-as-configured`. |
| `timeouts.*` | Size-scaled defaults: `convert_base_s + size_mb * convert_per_mb_s` once size exceeds `convert_mb_threshold` MB, floored at `convert_scan_floor_s` for scan-classed books; `vqa_base_s + pages * vqa_per_page_s` for VQA. A row the classifier routes to whole-book OCR (EB-394) gets `convert_ocr_base_s + pages * convert_ocr_per_page_s` (900 s + 20 s a page), never less than its text-path timeout. |

**Per-book fields (array `books`, in run order A1-A7 then B1-B6):**

| Field | Meaning |
|---|---|
| `id` | `A1`-`A7` (Track A: scanned/low-quality, the improvement target) or `B1`-`B6` (Track B: general quality, must not regress). |
| `track`, `title` | Human labels. |
| `source_path` | Absolute Windows path, literal — never globbed or `Test-Path`-expanded (one source has brackets in its filename). |
| `sha256`, `size_bytes` | Written by `preflight --write-sha`; used for the sha256-relocation fallback if a path goes missing. |
| `pages` | From pypdf, falling back to PyMuPDF; `null` if both fail. |
| `expected_class` | The `classify_source.py` verdict recorded at manifest-authoring time — a snapshot for interpretation, not a live re-check the harness re-derives per run (it re-runs the classifier itself each conversion). |
| `script` | `latin` or `non-latin`. Gates whether `score_text_layer_quality` (English-common-word based) is comparable (see Guardrails). |
| `known_failure` | One line, from the origin document's book-selection table, naming why this book is in the corpus. |
| `timeout_overrides` | Per-book `{convert_s, vqa_s}` overrides for books whose size/format blows the default formula (A2: 116 MB JBIG2 facsimile; A7: CCITTFax). `convert_s` was sized for the text path and does not apply to a row routed to whole-book OCR; `convert_ocr_s` overrides that row's timeout. |
| `expected_chapters` | Optional, nullable; curated by hand for acceptance books before Phase 4. `null` everywhere in Phase 0. |
| `toc_source` | `bookmarks` if the source PDF has a pypdf outline with >= 1 entry, else `none` (`manual` is reserved for hand-curated cases). |
| `interpretation_flags` | e.g. `code_heavy` on B6 — a real grader false-positive risk on legible code blocks (EB-353). |

## Run recipe (from the main working tree, never a worktree)

```
preflight --write-sha
run --label row0 --skip-vqa
promote --run-label row0 --label row0-convert --dest <worktree-checkout>
# --- after SB-231 raises sb-vision to n_ctx >= 32768 with --parallel 1 ---
preflight --label row0-vqa
run --resume --run-label row0 --vqa-only
promote --run-label row0 --label row0-vqa --dest <worktree-checkout>
report row0-convert
report row0-vqa
```

`row0-convert` and `row0-vqa` are the SAME underlying run (label `row0`), promoted twice under
two different baseline names as it progresses: `--skip-vqa` captures conversion metrics first,
then `--resume --run-label row0 --vqa-only` grades the outputs that run already produced once
the row-0 VQA regime is met. `row0-vqa` is promoted only if the determinism gate passes; when it
fails, every row is `vqa_skipped_untrusted_grader` and that run record is the row-0 VQA result
(`--grade-untrusted` would grade with `vqa_trusted: false`, which `promote` refuses).

Every real (non-`--dry-run`) `run` invocation prints its `run_id`/`run_dir` to stdout as a
one-line JSON envelope at start (`{"event": "run_started", ...}`) and finish
(`{"event": "run_finished", ...}`) — capture the first line to learn the generated run id, or
skip that entirely and pass `--run-label <label>` everywhere instead (`--resume`, `report`,
`compare`, `promote`): it resolves to the newest run dir under `runs/` whose name ends with
`-<label>`, so a bare `--label` from the original `run` invocation is enough to drive every
later step.

After EB-394 a converting run names its OCR machine, and it uses a new label:
`preflight --ocr-target r9700` then `run --label row1 --ocr-target r9700`. For the Spark, add
`--quiet-attested-by NAME`. `compare row0-convert row1` shows each side's OCR target. It
compares only the rows the routed run converted from the text layer, and lists the rest as the
route gap. Long runs (a full 13-book pass, especially with VQA) should be launched in the
background and polled via `<run_dir>/run-summary.json` rather than waited on synchronously.

Never run capture from a worktree: `archive/`, `test-corpus/a2-pilot/`, `inbox/`, `processing/`,
and `output/` are gitignored data directories that only exist in the main tree, and junctioning
them into a worktree has previously destroyed the main tree's data on worktree cleanup. Code
lands via PR before the run; the run itself executes from `F:\Projects\EbookAutomation\`.

## Row 0 has three parts, at the same commit — and why

Revised 2026-12-19 (EB-391 triage, Joe's decision): part 3, `row0-cloud`, is dropped. No automation
may make paid Claude calls (Joe, 2026-12-11), and the Phase 1 code (#236) made those call sites
opt-in before any row 0 was taken. Row 0 is `row0-convert` plus the VQA half below. A bench run's
conversions live in a kill-on-close Job Object (`tools/proc_tree.py`): if `scan_bench` dies, they die
with it, so `run --resume` never races a conversion an earlier run left behind.

1. **`row0-convert`** — conversion metrics only, cloud off, capturable under any server regime.
   Captured 2026-12-19 on `dcad3ba`, before EB-394 routing (12 of 13 converted, A3 timed out).
2. **`row0-vqa`** — the VQA half. `sb-vision` currently serves `n_ctx` 8192; the grader assumes
   32768. Grading at 8192 forces batch size 1 and truncates dense pages, producing rows that
   `compare` would refuse against any later baseline. **SB-231** (SecondBrain repo) raising the
   window to >= 32768 with `--parallel 1` (single-slot, for determinism) is a hard prerequisite
   for this label; preflight enforces it for any `row0*` VQA run.
3. **`row0-cloud`** — a cloud-as-configured comparator (Claude quality pass/rejoin/sub-headings,
   Gemini scan fallback, VQA Claude fallback, all as currently wired) captured now because after
   Phase 1 the Anthropic/Gemini call sites become opt-in and this comparator can no longer be
   produced from master. Expected cost: on the order of one dollar for all 13 books.

## Two-stage flow and gate policy

Stage 1 converts all 13 books (manifest order), recording metrics from the intermediate HTML and
conversion log regardless of what happens later. Stage 2 opens with the VQA **determinism gate**
(`vqa_determinism_check.py`, identical flags, `--tolerance 0`) run against this run's B1 (Oil
Kings) output — or the first successfully converted book of any track if B1 failed, recorded in
`run-meta.json`. Gate exit code decides what happens next:

- **0** — server is reproducible; grade every converted book; the gate's own run 1 doubles as
  B1's graded row (it is not re-graded).
- **1** — grading is skipped for every row (`vqa_skipped_untrusted_grader`); the harness prints
  the single-slot remediation and exits 1. `--grade-untrusted` is the explicit opt-in for
  exploratory (non-`row0*`) runs only — it grades anyway and marks `vqa_trusted: false`.
- **2** — two distinct, resumable causes, distinguished by whether the gate produced a parseable
  verdict: a genuinely unreachable provider (no verdict, connection-type stderr) marks every row
  `vqa_skipped_provider_down`; a parseable verdict with `could_not_assess: true` (server/model
  identity drifted between the gate's two internal runs, or a report the check could not
  characterize) marks every row `vqa_skipped_gate_could_not_assess`, naming the reason.

A per-book re-probe (`/v1/models` + `/props`) precedes every VQA call; a mismatch against
`run-meta.json` (served id, `n_ctx`, `total_slots`, `model_path` — compared only when both sides
report a value) marks that row and all later rows `provider_drift` with `vqa_trusted: false`. A
post-run canary re-run and re-probe on the gate subject closes the stage.

## Directory layout

```
data/scan_bench/
  manifest.json          tracked — this file
  README.md              tracked — this file
  baselines/<label>/     tracked — promoted allowlist only (run-meta.json, run-summary.json,
                          report.md, vqa/<id>/*_visual_qa_report.json, determinism/**/*.json,
                          manifest.snapshot.json)
  runs/<run-id>/         GITIGNORED (data/scan_bench/runs/**) — everything a run produces:
                          kfx/, logs/, vqa/, determinism/, run-meta.json, run-summary.json
```

Raw runs stay local so a `git pull` after a baseline-data PR merges never collides with
in-progress run output, and so `Convert-ToKindle`'s `.intermediates/*.html` and `images/*.png`
never reach a PR by accident. `scan_bench promote (--run-id <id> | --run-label <label>) --label
<dest-label> [--dest <dir>]` is the only path from `runs/` into `baselines/`, and it copies the
allowlist above — nothing else, including no `.kfx` or `.intermediates/` files. `--run-label`
resolves to the newest run dir under `runs/` ending with `-<label>`; `--label` is always the
destination baseline name, never the source selector.

## Disk expectations

Facsimile-class outputs (A2 First Folio, A1 Monumental Christianity) can produce ~1 GB of
combined KFX/intermediate-HTML/render-PNG output per run under `runs/<run-id>/`. Budget disk
accordingly before a full 13-book run; `runs/` is never committed, but it is not automatically
pruned either.

## Garble finding — definition

A **garble finding** is a VQA issue whose `category` or `description` falls in the garbled / OCR
/ illegible / extraction-failure family (per the EB-340 canary convention and
`docs/solutions/eb353-vqa-grader-code-false-positive-2026-06-02.md`). The Oil Kings (B1) canary
is expected to produce **zero** garble findings on every trusted graded row; any garble finding
on B1, or a B1 overall score below 85, is a run-level WARN, and a hard failure for `promote` of a
`row0*` label.

## Interpretation guardrails

- **Degenerate grader**: per-book stddev of non-cover-page scores below 2 means the grader is not
  discriminating between pages — treat the run's scores as uninformative, not as a finding.
- **EB-353 lens**: a low score on B6 (code-heavy) is *suspect* — the grader has a known
  false-positive pattern on legible code blocks — while a low score on an old scan (Track A) is
  *likely real*. Do not apply the same prior to both.
- **Non-Latin text quality is not comparable**: `score_text_layer_quality` is English-common-word
  based; A7's score is recorded but flagged `not_comparable_text_quality`, never compared to a
  Latin-script book or used as a pass/fail gate.
- **Single-page deltas are not findings**: only book-level aggregates (mean, stddev, coverage)
  cross the bar for a reported regression; one page moving a few points between runs is noise.
- **Never compare rows with different server regimes**: `n_ctx`, `total_slots`, `model_path`, and
  `batch_size_effective` must match between two rows before any score delta means anything;
  `compare` marks a mismatch `not_comparable` rather than emitting a number.
