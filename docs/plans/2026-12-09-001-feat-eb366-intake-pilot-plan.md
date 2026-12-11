---
title: "feat: EB-366 Stage 0 — read-only pilot of model-written identity cards for book intake"
type: feat
status: active
date: 2026-12-09
origin: docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md
ticket: EB-366
epic: EB-354
reviewed: 2026-12-09
---

# feat: EB-366 Stage 0 — read-only pilot of model-written identity cards for book intake

## Overview

Stage 0 answers one question before anything else is built: can the local text model read the opening
pages of a file and say correctly what it is and where it belongs? That has not been tested on a single
file from this library.

The work has two parts.

1. **Code.** A small core (a bounded text reader, a local-only model client, card validation, an answer
   cache) and a pilot harness around it (sampling, privacy pre-screen, answer key, run, scoring).
2. **One measured run.** A sample of 50 review-pile files, every eligible Downloads file (77 on
   2026-12-09) and the shelved books (225). A second reader writes the answer key before the model
   runs. The result is a report that settles the decisions in R6 of the origin document.

Nothing in the library or in Downloads is moved, renamed, modified or deleted. Stages 1 to 3 (review
sheet, mover, Downloads intake, nightly nudge) are planned after the report.

Terms used below:

- **Identity card (card):** the model's structured answer about one file: kind, title, author, year,
  series, suggested shelf or "no fit", and a supporting quote.
- **Key rows:** the files the answer key covers: the 50 drawn from the review pile plus the Downloads
  files. About 127.
- **Card of record:** the card made from the model's first completed answer for a key row. It is never
  replaced.
- **Frame:** the list of files a sample is drawn from, after duplicates and unsupported files are set
  aside.
- **Answer key (key):** the second reader's record of what each key row really is.
- **Cleared / private row:** a row Joe has allowed the second reader (a cloud model) to open, or one he
  keeps to himself and labels by hand.
- **Design freeze:** the recorded prompts, limits, scoring rules and decision thresholds, with a digest.
  Nothing in it changes once the answer key is being written.
- **Right as shown:** a suggestion Joe could approve without editing: the file really is library
  material, the suggested shelf is one the key accepts, and no filled name field is wrong.

## Problem Frame

From the origin (see origin: `docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md`):

- 409 files sit in the review pile because the keyword classifier (`tools/book_filer/classify.py`)
  matches only the file name and embedded title. It never reads the book.
- Every later requirement assumes the local model can do better by reading the opening pages. That is a
  guess. This repo's last local-model measurement ended badly: the vision grader's calibration was
  rejected on 2026-09-12 because it reported findings that were not on the page.
- A wrong suggestion that looks plausible is worse than no suggestion, because it invites a quick
  approval. So the pilot has to be able to say "do not show suggestions", and the burden of proof sits
  with the model.
- The piles are not clean. The review pile and Downloads contain manuals, court records and personal
  documents, image-only scans, split fragments and duplicates. A sample that quietly drops the hard
  files, or a check that sends personal documents to a cloud model, would both be failures of the pilot.

## Requirements Trace

Origin requirements in scope (IDs are the origin's):

- **R1.** Read-only pilot: cards for about 50 random review-pile files and all in-scope Downloads files;
  nothing moved, renamed, or added to the live queue. (Units 5, 7, 9)
- **R2.** Every pilot card is checked against the actual file by a second reader, not by the model that
  wrote it; disagreements and judgment calls go to Joe; the checked set is the answer key. (Units 6, 9)
- **R3.** Report, on the model's own output with keyword rules ignored: accuracy on kind, on section and
  subcategory, on title, author and year; share of files with no readable text; "no fit" rate; split by
  well-named and opaque file names. (Unit 8)
- **R4.** Run the model, keyword-blind, over the shelved books and list every disagreement with the
  shelf for adjudication; a shelved book judged not a book, unreadable or "no fit" is a miss.
  (Units 7, 8)
- **R5.** Record the probed identity of the model; run on both builds if SB-288 deploys in time.
  (Units 2, 7, 9)
- **R6.** The report decides: show suggestions at all; any class safe to skim; whether a varied second
  read or a second model adds information; the numeric targets. (Units 6, 8, 9) This plan narrows the
  third question: it is recorded as "not tested" (see Key Technical Decisions).
- **R11–R13.** Card fields, grounding of fields in the file's text, fixed-format validation, taxonomy
  values only, path-safe names. (Unit 3)
- **R14.** File content goes only to local model endpoints, enforced in code and proven by a test.
  (Unit 2)
- **R15–R16.** Bounded reading; "unreadable" is distinct from "not yet assessed"; no-text files are
  unreadable but still listed. (Units 1, 7)
- **R17.** Cards keyed by file content, recording model identity, prompt version and taxonomy version; a
  failed probe is an unknown identity. (Units 2, 4)
- **R18.** Cards and working files are local and never committed; no quote is kept for a card judged
  "non-library document". (Units 3, 4, 6, 8)

Constraints from the EB-366 ticket and the global rules:

- **T1.** Model answers are cached so a rerun is byte-identical. (Units 4, 7)
- **T2.** Read-only on the library and Downloads. (all units; proven in Units 5 and 7)
- **T3.** An explicit "frozen + go" from Joe before any real-corpus run. (Units 5, 6, 9)
- **T4.** Test-first. (Units 1 to 8)
- **T5.** Code lands through a worktree branch and PR; real-corpus runs happen from the main working
  tree. (Unit 9)
- **C1–C3.** The Calibration Sessions rule: run the harness twice on the same input (Unit 7), run it on a
  known-good baseline (Units 7, 9), and spot-check findings against the source before reporting
  (Units 6, 9).

## Scope Boundaries

- No review sheet, approve command, mover, proposal-queue changes, Downloads watcher, nightly nudge or
  Discord message. Those are Stages 1 to 3.
- No second read of the same file, no second model, and no comparison with the keyword classifier's
  verdict. The pilot measures one prompt on one build.
- No change to `tools/llm_providers/text_provider.py`, `tools/book_filer/classify.py`,
  `tools/book_filer/inbox.py`, `tools/book_filer/scan.py`, or any conversion-pipeline file.
- No reading of MOBI, AZW or AZW3 files. They are counted and set aside.
- No reading of page images by the local model. Image-only files are "unreadable".
- No taxonomy change. "No fit" answers are recorded.
- No model call from a scheduled job.
- No relocation of sampled files by content hash. A sampled file that has moved is recorded as missing.
  Re-running the key after a mover exists is a Stage 1 design problem.
- No entry in `feature-manifest.json` until Stage 1 decides to keep the harness.

### Deferred to Separate Tasks

- **Stages 1 to 3 of EB-366:** planned after the pilot report. The ticket text says the file-moving
  step is a separate ticket, so Stage 1 probably needs its own key under EB-354. Decide when planning it.
- **Knowledge write-up:** `ce:compound` after Unit 9, into `docs/solutions/`.

## Context & Research

### Relevant Code and Patterns

- `tools/book_filer/manifest.py` — `canonical_projection` (sorted rows, volatile fields dropped, stable
  key order) and `manifest_digest`. The pattern for T1.
- `tools/book_filer/scan.py` — `BOOK_EXTS`, `_atomic_write_text`, the `--compare-to` run-A/run-B check.
  `_iter_book_files` cannot supply the pilot's listing: it walks without a depth limit, drops hidden,
  system and dot files without a note, and never returns files outside `BOOK_EXTS`. `_hash_file` returns
  an empty hash on error, which would merge every failure into one duplicate group.
- `tools/book_filer/move.py` — `sha256_file`, which raises on error.
- `tools/book_filer/reparse.py` — `has_reparse_in_ancestry`.
- `tools/book_filer/pathsafe.py` — `sanitize_component`, `build_base_name`, `compute_shelf_path`.
  `sanitize_component` turns a slash into " - ", so the two subcategories whose names contain a slash
  have different names on disk.
- `tools/book_filer/taxonomy.py` — `load_taxonomy`; `.sections` is keyed by the full section label
  ("01 History" and so on). `tools/book_filer/config.py` — `load_library_config`, `LibraryConfig`.
- `tools/book_filer/metadata.py` — `extract_metadata`, the stdlib zip-and-OPF EPUB pattern, and the
  plausible-year bounds. The PDF year it returns comes from the creation date, not a publication year.
- `tools/book_filer/fragments.py` — `detect_fragment_sets`.
- `tools/llm_providers/text_provider.py` — the request shape that works against `sb-chat` today:
  temperature 0, `chat_template_kwargs` with thinking off, redirects refused, truncated or empty output
  raised as an error. It resolves its own target from the environment and `config/settings.json`, so a
  caller cannot pin it, and it sends no schema.
- `tools/llm_providers/local_provider.py` — `_probe_local_server`, the `/props` reading pattern.
- `tools/scan_bench.py` — `ExitCode` and `_ExitCodeParser` (0/1/2/3), `make_run_id`, per-item atomic
  `_write_json` for resumability, start and finish JSON envelopes, `run_with_tree_kill`.
- Tests: `tests/test_book_filer_<module>.py`, each inserting `tools/` on `sys.path`; fixtures are
  in-file helpers under `tmp_path` (`_make_epub` and `_make_pdf` in `tests/test_book_filer_metadata.py`;
  that PDF has no text layer). `tests/test_text_provider.py` shows how HTTP is mocked. Nothing blocks
  network access in the suite.
- `.gitignore` ignores `data/batch_reports/book_inbox_sweep/` and `data/scan_bench/runs/**`. A new
  folder under `data/batch_reports/` is **not** ignored, and that tree is exempt from worktree
  enforcement, so anything written there can be committed straight to `master`.
- `git check-ignore` on a folder that does not exist yet reports "not ignored" even when a trailing-slash
  rule covers it. Asking about a path inside the folder gives the right answer. A path outside any
  repository gives a third exit code. (Checked in this repo by the feasibility review.)

### Institutional Learnings

- `docs/solutions/eb392-phase0-provenance-adaptive-ctx-scan-bench-2026-09-06.md` — identity must come
  from what the server returns; the model id is only an alias; the gateway does not serve `/props`.
  Cloud-off needs proof. A timeout on `subprocess.run` cannot be trusted to stop a process on Windows.
- `docs/solutions/eb361-vqa-grader-determinism-self-check-2026-06-02.md` — temperature 0 does not give
  repeatable answers on the shared server. Measure it, and treat "could not assess" as its own outcome.
- `docs/solutions/eb377-phase3-50book-regression-sweep-2026-06-07.md` — sampling the real library hit
  stubs, fragments and duplicate names. The manifest is a reviewed artifact with a recorded seed.
- `docs/solutions/eb355-book-filer-classification-metadata-accuracy-2026-06-02.md` — a gate can be
  gamed by abstaining; embedded metadata carries junk authors and implausible years.
- `docs/solutions/eb365-book-filer-format-tier-demotion-2026-06-03.md` — the shelf a book sits on is not
  an answer key.
- `docs/solutions/eb353-vqa-grader-code-false-positive-2026-06-02.md` — the local model invented
  evidence on clean input; requiring a quote helped.
- `docs/solutions/eb-149-vqa-coverage-loss-surfacing.md` and
  `docs/solutions/eb340-vqa-sweep2-findings-2026-06-01.md` — truncated output must be counted; a stage
  that fails almost entirely is a failure, not a warning; identical answers across inputs signal a
  degenerate model.
- `docs/solutions/scrum-282-vqa-baseline-methodology.md` — check git-tracking before writing under
  `data/`; name matching needs Unicode-aware normalisation.
- `docs/solutions/eb375-book-filer-actuator-first-apply-2026-06-07.md` — keep run output outside the
  library; a safety hook reacts to delete verbs near the library path.

### External References

- llama.cpp server documentation (`tools/server/README.md`, read 2026-12-09 through Context7): the chat
  endpoint accepts `response_format` of type `json_schema` and constrains output to the schema.
- PyMuPDF documentation (read 2026-12-09 through Context7): it opens PDF, EPUB and MOBI. AZW and AZW3
  are not listed.

### Serving Facts

Read from the SecondBrain repository's files on 2026-12-09, not from a live probe:

- The gateway on port 8000 is a small pass-through proxy. It rewrites only the model name and forwards
  the rest of the request body. It chooses its backend on every request from a tier selection, and
  marks each response with `X-SB-Tier`, `X-SB-Selection-Id` and `X-SB-Backend-Model` headers.
- Weights identity and context size are on the flash backend's `/props` (port 8082). The other tier has
  no `/props`.
- The gateway stops waiting on the backend after 120 seconds (504), answers 503 with a retry hint while
  the GPU is leased, restarting or faulted, 502 on a backend model mismatch, and passes backend error
  statuses through. Chat clients take no lease. The lease was free on 2026-12-09.
- Those files named stock Qwen3.8-Flash-Next at UD-Q4_K_XL as the served build. The live probe below
  shows otherwise.

Probed live on 2026-12-09, during the build:

- The served build is Qwen3.8-Flash-Next-heretic-2 at IQ4_XS (4.25 bits per weight), one slot, 131072
  context, llama.cpp build b10679, behind the alias `sb-flash`. The pilot measures whatever `/props`
  reports at the run. *(Joe confirmed on 2026-12-09 that this is the build he means to serve.)*
- The gateway's model entry carries `selected_tier`, `selection_id` and `backend_model`.
- None of the gateway's three response headers changes when the weights are swapped inside the flash
  tier. The backend-model value is the fixed alias `sb-flash`, and the tier-selection code keeps the
  same selection id when the tier is unchanged. Only the weights file in `/props` tells two flash
  builds apart.

## Key Technical Decisions

- **The answer key is written before the model runs, and the design is frozen before the key is
  written.** Cards do not exist when the second reader works, so the reader cannot be influenced by
  them. Prompts, limits and thresholds are fixed before any key-row packet exists, so nobody can fit
  them to the test files.
- **The sealed key decides.** After scoring, Joe may accept a model shelf the key did not list. Those
  amendments are scored and shown as an upper bound. They never feed a decision, because they are made
  with the model's answer in view and can only raise the score.
- **The model carries the burden of proof.** Suggestions are shown only if the result clears the bar.
  An inconclusive result means "do not show". *(Confirmed by Joe, 2026-12-09.)*
- **Each source is judged alone.** The review pile is a sample and decides Stage 1. Downloads is a
  complete count and decides Stage 2. Pooling them would let the easier source carry the harder one.
- **A privacy pre-screen comes first, row by row, with no whole-sample waiver.** The second reader is a
  cloud model and the piles hold personal documents. A row reaches the second reader only when Joe has
  marked that row cleared. A blank is private. A local pattern check on the text can send a cleared row
  back to private; it can never clear one. *(Confirmed by Joe, 2026-12-09.)* R14 governs the
  automated intake path. This second read is a supervised measurement step, and the pre-screen is what
  keeps it within R14's intent.
- **The harness prints counts and row ids only.** File names, titles, quotes and error text never reach
  the console, because a run started from a Claude session puts console output in a cloud transcript,
  and session-end hooks write notes to another repository.
- **A self-contained local-only client, not `text_provider.py`.** `request_text` picks its own target
  and cannot be pinned, and changing it would touch four conversion call sites. The intake client reads
  its own settings, reads no environment variable, and accepts loopback addresses only.
- **Schema-constrained output, then validation in code anyway.** The shelf field is an enumeration of
  the taxonomy's 56 section-and-subcategory pairs plus "no fit". Code still validates every answer,
  because R13 must hold even if the server ignores the schema.
- **One prompt, two modes.** Key rows are read with the bare file name and the front text. Shelved
  rows are read from text alone, because their names were written from the same metadata the keyword
  rules used. *(Changed during the build.)* The embedded title and author are not sent in either mode.
  The bounded reader does not return them, and reading them any other way would open files outside
  the child process. In this library they are often junk, and they can never count as support for a
  field. Stage 1 sends the model the same inputs the pilot measured. Adding the embedded fields later
  is a design change, and it is measured before it is relied on.
- **No second read and no second model.** *(Confirmed by Joe, 2026-12-09. This narrows R6.)* With about 70
  scorable rows, the gap between "the two reads agree" and "they disagree" could not be told from
  noise, and a later-pages read differs from the main read in three ways at once. The question is
  recorded as "not tested", and Stage 1 does not build a second read. The Stage 1 audit record (R36) is
  where a second read could later earn its place.
- **Sample design.** One unit per distinct file content. A seeded draw of 50 from the review pile,
  proportional across format and name class so the sample weights itself, plus a separate 15-file
  development set. No reserve is drawn in advance; the recorded order allows a further draw later.
- **Model identity is the weights, read from the backend, and checked on every answer.** The run
  refuses to start when identity is unknown. It re-reads the backend's `/props` after every answer and
  keeps the answer only if the weights are the same as before it, because the gateway's response
  headers do not change when the weights are swapped inside the flash tier. The headers are still
  compared, to catch a tier change. Any change stops the run.
- **Every completed answer is stored once and never re-asked.** That includes invalid answers; asking
  again on a server that does not repeat itself would be best-of-N. Cards are derived from the stored
  answer, so a grounding-rule fix can be recomputed without a model call and reported as after the fact.
- **Working files live under a new ignored folder, `data/book_intake/`.** Preflight refuses to run if
  git does not ignore it. Rule text and a counts-only summary are tracked under
  `data/batch_reports/eb366-intake-pilot/`.
- **The core stays small.** R13, R14 and R17 need the reader, the client and the validation now. If the
  pilot says no, the text reader still serves a file-facts review sheet and the rest is deleted.
- **PDF and EPUB only.** The pilot's sources hold one AZW3 file and no MOBI files.
- **Text is extracted in a child process with a hard time limit.** Downloads files are untrusted, and
  only a separate process can bound the time a PDF library spends on a bad file.
- **Run now, and decide for the build Stage 1 will use.** The decisions hold for the build that was
  measured. If `sb-chat` serves different weights when Stage 1 planning starts, the key rows are run
  and scored again first, and that result decides.

## Open Questions

### Resolved During Planning

- **How the sample is drawn, how much text is read, and the prompt (origin, deferred):** see the sample
  design above. Starting limits: 12 pages or 24,000 characters, a 60-second extraction limit, and at
  least 200 letters and digits for a file to count as readable. They are tuned on the development set
  only and fixed at the design freeze. The prompt lists section and subcategory names, never the
  keyword lists.
- **Before or after SB-288, and which machine (origin, deferred):** now, on the Blackwell slot through
  the gateway, in the daytime. Requests are short, one at a time, and the run resumes after
  interruptions.
- **MOBI and AZW text (origin, deferred):** out of the pilot. The question returns in Stage 1 planning.
- **Where the Downloads path comes from:** a new settings key whose default is the user-profile
  Downloads folder, resolved at run time. Top level only.
- **How shelved books are selected and compared:** a shelved row's shelf is the first two folder names
  under the library root, mapped back to the taxonomy through the sanitised names `compute_shelf_path`
  writes. A folder under a section that maps to nothing is reported as a frame error. Legacy top-level
  folders and `_eb87_verify` are not shelves.
- **How the listing is made:** the pilot has its own lister. It gives every directory entry one state
  and a reason, goes one level deep for Downloads and all the way down elsewhere, and reuses
  `has_reparse_in_ancestry`. `scan.py` is not modified.
- **When two frame states apply to one file,** the first of these wins: hash error, skipped by lister,
  unsupported format, settling, fragment member, duplicate, in frame.
- **How thin-text rows get truth:** the cleared-rows list gives the second reader the file's path, and
  the reader opens the file's first pages itself. No page-rendering step is built.
- **Where pre-freeze model calls go:** a `trial` command with its own record space serves the canary,
  the control books and the development rows.

### Deferred to Implementation

- **Which identity fields the backend exposes** on this build, and whether the selection id changes on a
  flash-variant switch or only on a tier switch. The first live smoke shows it. *Answered during the
  build:* `/props` gives the weights file, quantisation, build, slot count and context size. The
  selection id does not change on a weights swap inside the flash tier, so it is not part of identity.
- **Whether schema-constrained output is honoured end to end.** The gateway code and the server
  documentation say yes; the smoke confirms it. If not, validation in code still holds.
- **The name-class rule** (what makes a file name "opaque"). It only steers the draw; the key records
  the true name quality. *Answered during the build:* a name is "named" when it has two or more real
  words, or one word of eight or more letters. Generic words (scan, document, copy and the like) and
  long runs of hex digits do not count. A one-word title shorter than that is drawn as opaque.
- **The further draw as a command.** *Recorded during the build:* the manifest keeps the order and a
  function returns the next rows, but no subcommand yet pre-screens, labels, seals and pools a second
  batch. It is built only if the first result lands where the rule allows a further draw, and before
  any further row is read.
- **Voiding a run as a command.** *Recorded during the build:* the rule is set (Unit 7), and no command
  yet sets a void run's records aside so the rows can be asked again. It is written and reviewed only
  if a run fails loudly, and before any row is asked again. The run's opening canary and its early
  stop are what make that unlikely.
- **Whether the real reader reads the canary documents.** *Answered in review:* yes. The bounded reader
  reads a canary the trial built, and the text it returns carries the token. A test keeps it so.
- **Whether a memory limit on the reader's child process is simple to add on Windows.** If not, it is
  recorded as a known gap. *Answered during the build:* not added; it is a known gap.
- **Whether `tools/verify-manifest.ps1` needs the new settings keys registered.** *Answered during the
  build:* no.
- **Prompt wording.**
- **What the session hooks and the model server's logs keep.** The canary check in Unit 9 answers this
  before any library file is read.

## Output Structure

    tools/
      book_intake_pilot.py            harness CLI (thin)
      book_filer/
        textprobe.py                  bounded text reader, child-process worker
        local_model.py                local-only client, identity probe
        card.py                       schema, prompt, validation, grounding
        cardstore.py                  answer cache, canonical projection, ignore check
        pilot_frame.py                lister, frame states, draw, pre-screen
        pilot_key.py                  design freeze, packets, truth entry, key seal
        pilot_run.py                  trial and run engine, repeat check, replay
        pilot_score.py                metrics, intervals, decisions, reports
        config.py                     (modified) intake settings loader
    tests/
      test_book_filer_textprobe.py
      test_book_filer_local_model.py
      test_book_filer_card.py
      test_book_filer_cardstore.py
      test_book_filer_pilot_frame.py
      test_book_filer_pilot_key.py
      test_book_filer_pilot_score.py
      test_book_intake_pilot.py
      test_book_intake_run.py
      test_book_filer_config.py       (modified)
    config/settings.json              (modified) new library.intake block
    .gitignore                        (modified) ignores data/book_intake/
    data/
      book_intake/                    git-ignored: manifest, answers, packets, key, full report
      batch_reports/eb366-intake-pilot/
        labelling-guide.md            tracked
        preregistration.md            tracked: rule text, digests, counts
        summary.md                    tracked: numbers and decisions only

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation
> specification. The implementing agent should treat it as context, not code to reproduce.*

**Order of work once the code is merged.** The two gates are Joe's explicit go-aheads.

```mermaid
flowchart TB
    A[Preflight, then trial on canary documents and control books] --> G1{Gate A: go, thresholds, tolerable misfile rate}
    G1 --> C[Draw: list, hash, frame states, sample; write the pre-screen sheet]
    C --> D[Joe's pre-screen: each row cleared or private]
    D --> E[Prompt shaping on cleared development rows]
    E --> F[Design freeze: prompts, limits, rules; rule text committed and pushed]
    F --> H[Answer key: reader on cleared rows; Joe on private rows, referred rows and blind labels]
    H --> I[Seal the key; digest committed and pushed]
    I --> G2{Gate B: frozen + go}
    G2 --> J[Run: key rows and shelved rows, resumable]
    J --> K[Repeat check and replay]
    K --> L[Score against the sealed key; report; decisions]
```

**The two prompt modes.** Neither ever sees a folder path or any embedded metadata.

| Mode | Rows | The model sees | Why |
|---|---|---|---|
| With name | Key rows; trial rows | Bare file name, front text | This is what Stage 1 would show. |
| Text only | Shelved books | Front text | A keyword-blind read cannot see a name written from the keyword rules' metadata. |

**Where each row can end.** Every listed file gets exactly one frame state, and every sampled row gets
exactly one run state. Counts reconcile to the listing.

| Stage | State | Meaning | Counted as |
|---|---|---|---|
| Frame | in frame | Eligible | — |
| Frame | skipped by lister | Hidden, system, dot, zero-byte or behind a reparse point | Reported by reason |
| Frame | unsupported format | MOBI, AZW, AZW3 | Reported |
| Frame | fragment member | Part of a detected split work | Reported |
| Frame | duplicate | Byte-identical to another listed file | Scored once |
| Frame | hash error | Could not be read to hash | Reported |
| Frame | settling | Downloads file still arriving or just modified | Reported |
| Run | assessed | A valid card exists | Scored |
| Run | unreadable, no text | Too little text in the window | Its own share (R16) |
| Run | unreadable, limit | Too large, timed out, encrypted or corrupt | Its own share (R15) |
| Run | invalid output | Schema, taxonomy, truncated or empty answer | A miss; never re-asked |
| Run | not assessed | No answer came back (transport failure) | Reported; asked again by a later session; the report is provisional until then |
| Run | source missing / changed | File gone or content differs from the draw | Left out of every rate, counted in the report; never makes it provisional |

**Records.** Each is a local file under the working root unless marked tracked.

| Record | Written by | Identified by |
|---|---|---|
| Manifest | `draw` | Its digest; lists content hash, path, frame state, role, stratum and draw order |
| Pre-screen decisions | `prescreen` | Row id; cleared or private, and Joe's kind and shelf for private rows |
| Design freeze | `freeze` | Its digest; rendered to the tracked `preregistration.md` |
| Answer key | `key` | Sealed digest; later amendments in a separate log |
| Answer cache | `run`, `trial` | Content hash, digest of the full prompt text, identity fingerprint |
| Run records | `run` | A folder named by design-freeze digest and identity fingerprint; one state per row |
| Repeat-check result | `repeat-check` | A file in the run folder |
| Reports | `score` | Full report (local); `summary.md` (tracked) |

**Decisions the report makes.** The numbers are proposals. Joe sets them at Gate A, before any model
output on a library file exists, and they do not move afterwards. "LB" is the lower end of a 95% Wilson
interval. All of them read the sealed key.

1. **Show suggestions, per source.** Measured over rows where a suggestion would be shown: a valid card
   of record whose kind is library material.
   - *Show* when the share right as shown is at least 70% with LB at least 55%; and at most 15% of that
     source's true non-library rows were shown as library material; and the shelved-book miss rate is at
     most 20%.
   - *Otherwise do not show.* The review sheet carries file facts only.
   - A clause with no row to judge does not pass. With no scorable shelved row, every source's answer
     is "inconclusive", which is read as do not show. A source with no true non-library row has that
     clause reported as "not tested"; it does not block the answer. *(Found in review: with every
     shelved row left out, the shelved clause passed on nothing.)*
   - If the review pile's share reaches 70% but its LB does not reach 55%, one further draw of 50 from
     the unsampled pile may be labelled and pooled, once. Downloads has no remainder, so its answer
     stands.
   - With about 30 scorable review-pile rows, this passes 22 right or more. A model that is truly right
     80% of the time passes about 87 times in 100; one that is right 60% of the time passes about 9.
   - The report also gives the share of all true library rows that would get a right suggestion, which
     says how much work a "show" would save.
2. **A class safe to skim.** One class is listed in advance: kind is book, title and author both
   grounded. It qualifies only with at least 30 rows and LB at least 85% right as shown. The pilot will
   very likely have too few rows, and then the answer is no. A skim class can be earned later from the
   Stage 1 audit record. The skim answer is "yes" only when the key check passed and the report is not
   provisional; otherwise it carries the same qualifier as the show decision.
3. **A varied second read or a second model.** Not tested. Stage 1 does not build one.
4. **Numeric targets.** At Gate A Joe writes down the misfile rate he would tolerate. The report sets
   the observed rates beside it and proposes targets. Joe sets them.

Three conditions qualify every decision:

- **Opaque names.** With fewer than 10 scorable opaque-named rows in a source, the report says the
  result does not cover opaque-named files in that source.
- **Key check.** Joe's blind labels must agree with the second reader's on at least 13 of 15 rows. Below
  that, the key is not used for decisions until the reader's rows have been re-checked.
- **Build.** The decisions hold for the weights that were measured.

**Joe's time.** These are my estimates.

| Step | What Joe does | Estimate | Needed for a final report |
|---|---|---|---|
| Gate A | Go; set thresholds and tolerable misfile rate | 15 min | Yes |
| Pre-screen | About 140 rows; open each opaque-named one; mark cleared or private; give kind for private rows | 45–75 min | Yes |
| Blind labels | About 15 rows, from the opened file | 45 min | Yes |
| Referred rows | Cleared rows the reader thinks are not library material, or is unsure about | 10–20 min | Yes |
| Gate B | Frozen + go | 5 min | Yes |
| Shelved sample | Judge 20 disagreements | 30 min | No; the report says if skipped |
| Amendments | Look at shelves the model chose outside the key | 30 min | No |
| Decisions | Read the report; set targets | 20 min | Yes |

About three to four hours over four sittings.

## Implementation Units

Units 1, 2 and 3 are independent and can be built in parallel. After them the order is 4, 5, 6, 7, 8, 9.

Units 1 to 8 landed on `master` on 2026-12-10 as one squashed pull request (#237). Unit 9 is under way;
its progress is recorded under the unit.

### Phase 1 — Card core

- [x] **Unit 1: Bounded text reader**

**Goal:** Return a limited slice of a PDF's or EPUB's text, or a clear reason why not, without ever
hanging and without changing the file.

**Requirements:** R15, R16, T2

**Dependencies:** None

**Files:**
- Create: `tools/book_filer/textprobe.py`
- Test: `tests/test_book_filer_textprobe.py`

**Approach:**
- PDF through PyMuPDF, page by page. EPUB through the stdlib zip and OPF spine order, following
  `metadata.py::_extract_epub`, with tags stripped. Nothing is extracted to disk.
- An EPUB file with an ENTITY declaration, or a DOCTYPE that carries an internal subset, in its package
  or content files is refused. A plain DOCTYPE is allowed, because ordinary EPUBs carry one. A package
  file that is not UTF-8 is refused, so the check cannot be sidestepped by its encoding. An EPUB whose
  `META-INF/encryption.xml` lists a spine document is "unreadable, limit"; one that lists only fonts
  stays readable.
- Two windows: the front window the model sees, and a wider evidence window (more front pages plus the
  last few pages) for the answer key.
- Limits on file size, pages, characters and wall-clock time. EPUB entries are read with a cap on
  uncompressed bytes and entry count.
- The read happens in a child process that the parent stops at the time limit. The child gets a minimal
  environment (no API keys, no proxy variables) and never runs with the file's folder as its working
  directory. Its result comes back as UTF-8 JSON. Its error stream goes to a local log file, never to
  the console.
- The result separates "unreadable" (no text, too large, timed out, encrypted, corrupt) from
  "unsupported format". It carries page count, characters read, whether it was cut short, and a digest
  of the text.
- Text is returned as read. Normalisation belongs to Unit 3.

**Execution note:** Test-first. The time-limit behaviour needs a live child process in the test; a
faked timeout would pass against a design that leaves the child running.

**Patterns to follow:**
- `tools/book_filer/metadata.py` (`_extract_epub`) for EPUB structure.
- `tools/scan_bench.py` (`run_with_tree_kill`) for stopping a child on Windows. Do not copy its secret
  redaction or its lossy decoding over book text.
- `tests/test_book_filer_metadata.py` (`_make_epub`, `_make_pdf`) for building fixtures under `tmp_path`.

**Test scenarios:**
- Happy path: a three-page PDF with text returns the text in page order with the page count and
  `readable` true.
- Happy path: an EPUB with three spine documents returns text in spine order with tags removed and
  entities decoded.
- Edge case: a 40-page PDF returns no more than the page limit and stops at the character limit on a
  word boundary, marked as cut short.
- Edge case: a PDF whose first five pages are images and whose sixth has text is readable.
- Edge case: an image-only PDF returns "unreadable, no text" without raising.
- Edge case: accented and CJK text comes back through the child unchanged.
- Error path: a corrupt PDF, a corrupt zip, an encrypted PDF and an EPUB whose `encryption.xml` lists a
  spine document each return "unreadable, limit" with a reason.
- Edge case: an EPUB with a plain XHTML DOCTYPE, and one whose `encryption.xml` lists only fonts, are
  readable.
- Error path: an EPUB whose package file declares an entity is refused; so is one whose package file
  is UTF-16.
- Error path: a file over the size limit is refused without being opened.
- Error path: an `.azw3` file returns "unsupported format", not "unreadable".
- Error path: an EPUB with an entry larger than the byte cap stops at the cap; an EPUB whose entry names
  contain `..` writes nothing to disk.
- Error path: a worker that sleeps past the limit is stopped; the parent returns within the limit plus
  a small margin and no child process survives.
- Integration: a worker that exits abnormally still yields a result in the parent, and its error text
  does not appear on the parent's console.
- Integration: a cloud key variable set in the parent is absent in the child.
- Integration: after a read, the file's bytes and modification time are unchanged.

**Verification:**
- Every fixture ends in exactly one of readable, unreadable (with reason) or unsupported, and no test
  leaves a process or a file behind.

- [x] **Unit 2: Local-only model client and identity probe**

**Goal:** Send one structured request to the local model and prove nothing else can receive it; record
which weights answered.

**Requirements:** R5, R14, R17

**Dependencies:** None. The caller supplies the schema.

**Files:**
- Create: `tools/book_filer/local_model.py`
- Modify: `tools/book_filer/config.py` (a separate intake settings loader; `LibraryConfig` is unchanged)
- Modify: `config/settings.json` (a new `library.intake` block)
- Test: `tests/test_book_filer_local_model.py`
- Test: `tests/test_book_filer_config.py`

**Approach:**
- New `library.intake` keys: model base URL, model alias, backend `/props` URL, download source and
  working-files root. Code supplies defaults, so the block is additive. Adding a block to the pipeline
  configuration is called out here for Joe's review.
- The client reads no environment variable. Its HTTP session ignores proxy settings from the
  environment and refuses redirects. It does not import `tools/llm_providers`.
- Loopback only. The host of the model URL and of the `/props` URL must be `localhost`, `127.0.0.1` or
  `::1`, checked with the standard address parser. `localhost` is connected as the literal loopback
  address and is never looked up. Every other form is rejected when settings load.
- The request pins temperature 0, a fixed seed, thinking off and an output cap that exceeds the
  schema's longest possible answer. The request time limit sits below the gateway's 120 seconds.
- Status handling. A 503 is retried after the server's hint, up to a total wait. A 502, a 504, a
  backend 5xx, a timeout and a connection error get a capped number of attempts and then "not
  assessed". The cap bounds one request. Attempts are also counted per row across sessions, for the
  report; whether a later session asks the row again is the run's rule (Unit 7). A 4xx rejection of the
  request is a harness fault: it stops the run and is never stored as an answer. Truncated or empty
  output is "invalid output".
- Identity: the gateway's model entry (tier, selection id, backend model) plus the backend's `/props`
  (weights file name, context size, build, slots). The flash tier is required. The fingerprint uses the
  weights file name, quantisation, context size and build. No weights identity means "unknown". The
  probe is never cached.
- Every answer's `X-SB-Tier`, `X-SB-Selection-Id` and `X-SB-Backend-Model` headers are compared with the
  probe. A mismatch discards that answer and reports an identity change. These headers catch a tier
  change only; a weights swap inside the flash tier is caught by the `/props` check after each answer
  (Unit 7).

**Execution note:** Test-first. Finish with one live smoke that sends synthetic text only, to confirm
schema-constrained output, thinking off, the identity fields and the response headers. It touches no
library file, so it does not need a gate.

**Patterns to follow:**
- `tools/llm_providers/text_provider.py` for the request shape that works today.
- `tools/llm_providers/local_provider.py` (`_probe_local_server`) for reading `/props`.
- `tests/test_text_provider.py` for mocking HTTP.

**Test scenarios:**
- Happy path: with a loopback URL, one POST goes to exactly that URL carrying thinking off, temperature
  0, the seed, the supplied schema and the output cap; the answer, finish reason and token counts come
  back.
- Error path (R14): with `EBOOK_TEXT_PROVIDER=claude`, `LOCAL_LLM_TEXT_BASE_URL` set to a public URL,
  cloud keys present, proxy variables set and `llm.text.provider` set to `claude`, the request still
  goes only to the intake URL and through no proxy.
- Error path (R14): each of these hosts fails settings load with zero HTTP calls: a public host name, a
  public address, `api.anthropic.com`, `192.168.1.83`, `::ffff:8.8.8.8`, `0x7f.1`, `2130706433`, a
  link-local address.
- Error path (R14): a non-loopback `/props` URL fails settings load.
- Error path: a 307 to another host is a failure and is not followed.
- Error path: a 503 with a retry hint waits (injected clock) and retries; past the total wait it
  reports "not assessed".
- Error path: a 504, a 502, a timeout and a connection error each stop at the attempt cap with "not
  assessed"; the cap still holds when the count is carried in from an earlier session.
- Error path: a 400 from the backend raises a harness fault and stores nothing.
- Error path: a finish reason of "length" and an empty answer each report "invalid output".
- Happy path: identity from a model entry plus `/props` yields the same fingerprint when only a session
  id differs, and a different one when the weights file differs.
- Error path: an answer whose tier or backend-model header differs from the probe is discarded and
  reported as an identity change.
- Edge case: `/props` unreachable, or a tier other than flash, gives "unknown".
- Edge case: two probes in one process see a change between them.
- Happy path: with no `library.intake` block the loader returns the defaults; the Downloads default
  resolves from the user profile at run time.

**Verification:**
- The suite shows no settings, environment or redirect path that moves a request off loopback. The live
  smoke returns a schema-valid answer and a known identity, or it answers the deferred questions with
  what it showed.

- [x] **Unit 3: Identity card — schema, prompt, validation and grounding**

**Goal:** Turn a model answer into a card whose every field is either supported by the file's text or
blank, and that cannot carry anything but card fields.

**Requirements:** R11, R12, R13, R18

**Dependencies:** None (taxonomy loader only)

**Files:**
- Create: `tools/book_filer/card.py`
- Test: `tests/test_book_filer_card.py`

**Approach:**
- Card fields: kind; title; authors; year; series; shelf; a suggested category name when the shelf is
  "no fit"; quote. Kind allows book, paper or article, periodical, non-library document, and "cannot
  tell". Strings carry length caps.
- The schema is built from the loaded taxonomy. Shelf is one field whose allowed values are the 56
  section-and-subcategory pairs plus "no fit", so an invalid pair cannot be expressed. The pair keys
  keep the taxonomy's exact names, including the two that contain a slash.
- One prompt builder with two modes: with the bare file name, or text only. Both wrap the text in a
  delimited block and neutralise the delimiter if it occurs in the text. Neither accepts a folder
  path, embedded metadata of any kind, or taxonomy keyword lists. Each mode has one fixed shape, so
  the digest of its template describes exactly what is sent.
- Validation rejects unknown shelves and wrong types, strips control characters, and blanks a year
  outside the plausible range used by `metadata.py`.
- Grounding uses normalised text: Unicode compatibility folding (which resolves ligatures), case
  folding, line-break hyphens rejoined, punctuation ignored. Per field:
  - **Quote:** must appear as a continuous run of words.
  - **Title and series:** compared as a run of letters and digits with spaces removed, so a title set
    with letter-spacing or broken across lines still matches. Only the main title (before the first
    colon or dash) has to match. A very short title needs a whole-word match.
  - **Authors:** matched as a set of name words with initials collapsed, so "J. R. R. Tolkien" matches
    "J.R.R. TOLKIEN" and "Last, First" matches "First Last".
  - **Year:** the four digits must appear, within the plausible range.
  Support comes from the text body only. The file name and embedded metadata never count. An unsupported
  field is blanked and flagged.
- The card keeps both the model's raw fields and the fields after grounding, so the pilot can measure
  what grounding caught and what it wrongly removed.
- The suggested file name comes from `build_base_name` and `sanitize_component`. A card with no title
  keeps the original name.
- The quote is dropped from a card judged non-library document, and from any card made for a private
  row. Only the "quote was grounded" flag stays.

**Execution note:** Test-first.

**Patterns to follow:**
- `tools/book_filer/pathsafe.py` for names.
- `tools/book_filer/metadata.py` (`_clean_field`, the year bounds) for field hygiene.

**Test scenarios:**
- Happy path: the schema built from the taxonomy has exactly 56 shelf values plus "no fit", and the two
  names containing a slash are present unchanged.
- Happy path: a valid answer becomes a card with every field carried through, including series and, for
  "no fit", the suggested category.
- Error path: an unknown shelf, a missing kind, a wrong type and an over-long string are each invalid.
- Edge case: a year of 1066 or of next year plus two is blanked and flagged.
- Happy path (grounding): a quote that differs from the text only by a ligature, a line-break hyphen,
  curly quotes or doubled spaces is grounded.
- Error path (grounding): a quote not in the text is flagged.
- Happy path (grounding): a title printed in capitals across two lines, and one printed with a space
  between every letter, each ground a mixed-case title; a title with a subtitle grounds when the main
  title appears.
- Edge case (grounding): a two-word title whose lines appear in reverse order in the text is blanked.
  This is a known wrong removal, and the control-book check counts it.
- Edge case (grounding): the title "It" does not ground against the word "with".
- Happy path (grounding): "Last, First" grounds against "First Last"; initials with and without spaces
  match.
- Error path (grounding): a title that appears only in the file name is blanked; an invented author is
  blanked; a year absent from the text is blanked.
- Edge case: a title, author and text with accented and CJK characters ground correctly.
- Edge case: a card with no title proposes the original file name.
- Error path: a title of `..\..\Windows`, `CON`, or one ending in dots yields a sanitised single name
  with no path separator.
- Happy path: the with-name prompt contains the file name; the text-only prompt does not. Neither
  can be given an embedded title, author or year.
- Error path: giving the builder a path with a folder in it raises; the built prompt contains no
  backslash-separated path and no keyword list.
- Edge case: text containing the delimiter string cannot close the data block early.
- Happy path (R18): a non-library card, and a card built with the private flag, carry no quote.
- Edge case: a card of kind "cannot tell" is valid and carries no shelf requirement.
- Edge case: a form-word title ("Dictionary of …") and a page of publisher boilerplate do not ground a
  title that is not on the page.

**Verification:**
- No input, however hostile, produces a card value outside the schema, a name with a path separator, or
  a filled field the text does not support.

- [x] **Unit 4: Answer cache and canonical projection**

**Goal:** Store each completed model answer once, under a key that changes when anything that could
change the answer changes, and make a rerun byte-identical.

**Requirements:** R17, R18, T1

**Dependencies:** Units 2 and 3

**Files:**
- Create: `tools/book_filer/cardstore.py`
- Modify: `.gitignore` (ignore `data/book_intake/`)
- Test: `tests/test_book_filer_cardstore.py`

**Approach:**
- The key is the file's content hash, a digest of the full prompt text, and the identity fingerprint.
  The prompt text already contains the taxonomy's names and the text window, so a change in either
  changes the key. Each record also notes the prompt version and taxonomy version for R17.
- Every completed answer is stored once, valid or not. A second write to a key is refused. Transport
  failures store nothing. Writes are atomic.
- Cards are derived from the stored answer and the text by Unit 3's rules.
- For a private row or a non-library card, the raw answer is not kept. The record holds the derived card
  without its quote and a digest of the answer.
- The ignore check asks git about a path inside the working root, which works whether or not the folder
  exists yet. "Not ignored" and "not a repository" both refuse. The check can be replaced in tests. A
  root inside the library or a download source is refused. A record with an unknown identity is refused.
- The canonical projection is sorted by content hash and prompt mode, drops timings and attempt counts,
  and uses fixed key order, UTF-8 and LF. A compare function reports whether two projections are
  identical and, if not, which keys differ.

**Execution note:** Test-first.

**Patterns to follow:**
- `tools/book_filer/manifest.py` (`canonical_projection`, `manifest_digest`).
- `tools/book_filer/scan.py` (`_atomic_write_text`, the `--compare-to` report).

**Test scenarios:**
- Happy path: a stored answer is read back equal; the same file under a different identity or a
  different prompt text is a different entry.
- Happy path: changing one character of the prompt text changes the key.
- Error path: a second write to the same key is refused and the first record is intact.
- Happy path: an invalid answer is stored, and asking for the same key again makes zero model calls.
- Error path: a crash between the temporary file and the rename leaves the previous state; leftover
  temporary files are ignored on load.
- Error path: a corrupt record is reported and treated as absent.
- Happy path: records inserted in two different orders give identical projection bytes; timings never
  appear in the projection.
- Error path: two projections differing in one field compare as not identical and name the key.
- Happy path: with an ignore rule in a test repository, the check passes for a working root that does
  not exist yet.
- Error path: the check refuses a root git would track, a root outside any repository, and a root inside
  the library.
- Error path: writing a record with an unknown identity is refused.
- Happy path (R18): the record of a private row, and of a non-library card, contains neither the quote
  nor the raw answer.

**Verification:**
- A rerun over an unchanged cache reproduces the projection byte for byte, and nothing can be written to
  a location git would track.

### Phase 2 — Pilot harness

- [x] **Unit 5: Frame, draw and privacy pre-screen**

**Goal:** Produce a reviewed, reproducible list of exactly which files the pilot measures, with every
listed file accounted for, and record Joe's cleared-or-private decision for each sampled row.

**Requirements:** R1, R4, T2, T3

**Dependencies:** Units 1, 2 and 4

**Files:**
- Create: `tools/book_filer/pilot_frame.py`
- Create: `tools/book_intake_pilot.py` (subcommands `preflight`, `draw`, `prescreen`, `status`)
- Test: `tests/test_book_filer_pilot_frame.py`
- Test: `tests/test_book_intake_pilot.py`

**Approach:**
- `preflight` refuses to continue unless the working root is git-ignored, the model URL is loopback, and
  identity is known. Every other subcommand checks the working root and the URL first. Only the
  subcommands that depend on the served build (`draw`, which records it, and `trial`, `run` and
  `repeat-check`, which call the model) also need a known identity. A busy or switched model stack must
  not block the pre-screen, key entry, `status` or `score`.
- `draw` lists the review pile, the Downloads top level and the shelf folders with the pilot's own
  lister, hashes with a hasher that raises, and gives each directory entry one frame state and a reason.
  A source that is missing or cannot be listed is an error, not an empty source.
- One unit per content hash. A file in both the review pile and Downloads is counted under Downloads.
  Duplicates inside one source keep the first path in sorted order. Downloads files byte-identical to a
  shelved book are counted and reported. A review-pile file identical to a shelved book is treated the
  same way: it stays in the frame and is flagged.
- Any file that is not a PDF or an EPUB is "unsupported format", with its extension as the reason. The
  settle window for Downloads is 600 seconds unless set otherwise.
- The draw is a seeded shuffle of content hashes within strata (PDF or EPUB by named or opaque),
  allocated in proportion to each stratum's size. In each stratum's recorded order the first rows are
  pilot rows (50 in all), the next are development rows (15 in all). A later further draw takes the
  next rows in the same order. Key rows are the 50 pilot rows plus every in-frame Downloads row.
- The pre-screen sheet is a local file with one line per key row and development row: row id, full
  path, size, pages, name class, a decision column, and for private rows a kind column and a shelf
  column. Rows whose names match a short list of personal-document words are pre-marked private for Joe
  to confirm. There is no way to clear the whole sample at once.
- `prescreen` imports the sheet and validates it. Blank rows stay private and pending. A private row
  Joe judges to be library material needs his best shelf. It writes the cleared-rows list (row id and
  path) for the second reader. From the cleared key rows it picks about 15 by seed, at least 5 of them
  opaque-named, for Joe's blind labels. A private row's kind is one of the four kinds the answer key
  uses.
- The pre-screen closes when the first key-row packet is written. From then on, and after the seal,
  `prescreen` is refused, so a re-import cannot clear a row the pattern check sent back. A private row
  that still needs a label gets it through `key truth`.
- The sheet is read tolerantly, so a copy saved by a spreadsheet program in a legacy encoding still
  imports. Text from the sheet is never printed: a row id is printed only when it has the shape of a
  row id, and otherwise the sheet's line number is printed.
- `status` reports which records exist, in counts. There is no separate state file.
- Console output is counts and row ids only. A top-level handler prints an exception's class and a row
  id and nothing else.

**Execution note:** Test-first, against a fake library tree under `tmp_path`.

**Patterns to follow:**
- `tools/book_filer/reparse.py` (`has_reparse_in_ancestry`) and the hidden-and-system attribute test in
  `tools/book_filer/scan.py`.
- `tools/scan_bench.py` (`ExitCode`, `_ExitCodeParser`, start and finish envelopes, `make_run_id`).
- `tests/test_book_filer_scan.py` (`_make_settings`, `_make_taxonomy`) for the fake tree.

**Test scenarios:**
- Happy path: a fake tree with a review pile, section and subcategory folders, a legacy folder, an extra
  underscore folder and a Downloads folder yields rows in the right groups; shelved rows come only from
  folders that map to the taxonomy.
- Happy path: books under the two slash-named subcategories' on-disk folders map to the taxonomy's
  names.
- Error path: a folder under a section that maps to no subcategory is reported as a frame error.
- Happy path: the same seed and listing give the same draw; another seed gives a different one; pilot
  and development rows are disjoint; a further draw is disjoint from both.
- Happy path: allocations are proportional to stratum sizes and sum to 50.
- Edge case: every directory entry has exactly one frame state and the counts sum to the listing.
- Edge case: a zero-byte file, a hidden file, an `.azw3` file, a fragment set, a partly downloaded file
  and a file modified inside the settle window each land in their own state.
- Edge case: a file that is both unsupported and settling gets "unsupported format"; one that is both a
  fragment and a duplicate gets "fragment member".
- Edge case: two byte-identical files across the review pile and Downloads become one unit counted
  under Downloads; a Downloads file identical to a shelved book is reported.
- Error path: a file that cannot be hashed gets "hash error" and never joins a duplicate group.
- Error path: a missing source exits with the infrastructure code and writes no manifest.
- Happy path: the pre-screen import accepts cleared and private decisions, keeps blanks private and
  pending, rejects an unknown decision value, and requires a shelf for a private row marked as library
  material.
- Happy path: the cleared-rows list contains cleared rows only; the blind-label pick includes at least
  five opaque-named rows when that many are cleared.
- Error path: console output of `draw`, `prescreen` and `status` on a tree whose names contain a
  sentinel string does not contain it, including when a forced exception occurs.
- Integration: after `draw`, every file in the fake library and Downloads has unchanged bytes and
  modification time.
- Error path: a usage error exits with code 3, not 2.
- Error path: `prescreen` after a packet exists, or after the seal, is refused and changes no record.
- Error path: a sheet whose row-id column holds a sentinel string is rejected and the sentinel is not
  printed.
- Happy path: a sheet saved in a legacy single-byte encoding imports.
- Error path: with the model identity unknown, `prescreen`, `status`, `freeze` and the `key` commands
  still run, and `draw` refuses.

**Verification:**
- A manifest exists whose counts reconcile, whose draw can be reproduced from the seed, and that nobody
  had to read file names in a console to produce.

- [x] **Unit 6: Design freeze and answer key**

**Goal:** Fix the measurement's design, then let the second reader and Joe record what each key row
really is, before any card exists.

**Requirements:** R2, R6, R18, T3, C3

**Dependencies:** Units 1, 3 and 5

**Files:**
- Create: `tools/book_filer/pilot_key.py`
- Modify: `tools/book_intake_pilot.py` (subcommands `freeze`, `key`)
- Create: `data/batch_reports/eb366-intake-pilot/labelling-guide.md`
- Test: `tests/test_book_filer_pilot_key.py`

**Approach:**
- `freeze` binds the manifest digest, the prompt template digests, the limits, the reader and rule
  versions, the taxonomy digest, the request settings (token limit, temperature, seed, thinking off,
  attempt cap), a digest of the answer schema, the decision rules with Joe's thresholds, and his
  tolerable misfile rate. The template digests and the request settings are taken from the same
  definitions the run sends from, so the freeze cannot describe a request the run does not make. It
  records a digest and renders `preregistration.md` (rule text, digests, the request settings and
  counts; no file names). It refuses once any key-row packet exists.
- The design can be rebuilt at any time from the code, the taxonomy file and the manifest as they
  stand, with the limits and rules read back from the freeze. Every later command that depends on the
  design compares that rebuild with the freeze (Units 7 and 8).
- `key packets` runs only after the design freeze. It writes one text file per cleared key row from the
  evidence window, under a fixed header that says the content is data and not instructions.
- A local pattern check reads each packet. Text that looks like a personal record (identity, account or
  case numbers, a date of birth, a tax form name) or like instructions to a reader sends the row back to
  private and pending. The check can only make a row private. It is cautious on purpose and will send
  back some ordinary books; Joe labels those rows himself. No override is built. `trial` reports how
  many development rows trip it (Unit 7), and that count decides whether one is needed.
- A truth record holds: kind; whether the file is a fragment; whether its name is well-formed or
  opaque; title, authors, acceptable years, series; every shelf the reader would accept, with one
  marked best, or "no fit"; and who wrote it.
- Truth is entered through the CLI, which validates shelves against the taxonomy. The name quality must
  be stated in every record; it is never filled in from the draw's name class. A reader's record that
  says a row is not library material must be marked as referred, and Joe's record settles it.
- A private row Joe labelled on the pre-screen sheet is complete as it stands, with a kind and, for
  library material, a shelf. It has no title or author, so those fields are not checked for that row.
  Joe can enter a full record with `key truth` instead.
- The labelling guide covers: what each kind means; that papers always accept 09 / Science & Academic
  Papers (R23); the near-twin shelves in different sections that must be checked against each other;
  that every shelf the reader would not object to is listed; and that a cleared row the reader judges
  not library material, or is unsure about, is referred to Joe for the kind decision.
- The reader works from the packet and may open the file itself, by the path in the cleared-rows list,
  when the packet's text is thin. Reader subagents get read-only tools. The parent session enters the
  truth.
- Joe's blind labels are made from the opened file. Two labels agree when the kind is the same, Joe's
  best shelf is among the reader's acceptable shelves, and the main title is the same. Where they
  differ, Joe's label stands.
- `key seal` refuses while any key row lacks truth or any blind row lacks Joe's label, then records the
  key's digest. With fewer than 15 blind rows the pass mark keeps the same proportion, rounded up. A
  later change is an amendment with a reason and a timestamp, kept in a separate log. Amendments are
  accepted at any time after the seal, including after the run, which is when Joe makes them.
- After the seal, `key packets` is refused as well, so nothing in the pre-screen record or the blind
  picks changes once the key is sealed.
- `key purge` removes packets and trial output at the seal. It deletes only inside the working root.

**Execution note:** Test-first.

**Patterns to follow:**
- `tools/book_filer/calibration.py` (`SpotCheck`, `evaluate_calibration`, `digest_projection`) for a
  signed, digest-bound human verdict.

**Test scenarios:**
- Happy path: `freeze` writes a digest that changes when a limit, a prompt template, a threshold, the
  taxonomy file, a request setting or the answer schema changes.
- Happy path: the frozen with-name template digest equals the digest of the prompt the run builds for
  an empty text and a placeholder file name.
- Happy path: the rendered `preregistration.md` contains the rule text, the digests (the answer
  schema's among them) and the request settings, and no sentinel string from the fake tree's file
  names.
- Error path: `freeze` is refused when a key-row packet already exists or the key is sealed; `key packets` is refused before
  the design freeze.
- Happy path: packets exist for cleared key rows only and begin with the data header.
- Error path: a packet whose text contains an identity-number pattern, or an instruction-like line, is
  not written and its row becomes private and pending.
- Happy path: a truth record with four acceptable shelves is stored and read back.
- Error path: an unknown shelf and a missing kind are each rejected.
- Happy path: a private row is complete with kind only when the kind is non-library, and needs a shelf
  when it is library material.
- Happy path: a paper's truth always includes the default paper shelf.
- Error path: `key seal` is refused while one key row has no truth, and names the row id only.
- Happy path: after the seal an edit is stored as an amendment and the sealed digest is unchanged. The
  same holds when cards already exist.
- Error path: `key packets` after the seal is refused.
- Error path: a record with no name quality is rejected; so is a reader's record that says "not library
  material" without being referred.
- Happy path: agreement between Joe's label and the reader's is computed by the stated rule; where they
  differ Joe's is used and the difference is counted.
- Error path: `key purge` given a root outside the working folder is refused.
- Error path: console output of `freeze` and `key` contains no sentinel taken from file names or text.

**Verification:**
- A design freeze and a sealed key exist, each with a digest, and the key was written with no card on
  disk.

- [x] **Unit 7: Trial, run and repeat check**

**Goal:** Produce the cards for every sampled row, resumably and without changing any source file, and
show how far the model repeats itself.

**Requirements:** R1, R4, R5, R15, R16, T1, T2, C1, C2

**Dependencies:** Units 1 to 6

**Files:**
- Create: `tools/book_filer/pilot_run.py` (the engine shared by `trial` and `run`, the repeat check,
  the replay)
- Modify: `tools/book_intake_pilot.py` (subcommands `trial`, `trial-truth`, `run`, `repeat-check`)
- Test: `tests/test_book_intake_run.py`

**Approach:**
- `trial` needs no freeze and no seal, and writes to its own record space that the pilot's tables never
  read. It takes three kinds of input: canary documents it builds itself (each with a random token and a
  distinctive sentence), control files named by path, and cleared development rows from the manifest.
- No key row may have had model output before the seal. `trial` refuses a control file whose content
  is a sampled row, unless that row is a development row. The comparison is by content hash, so a copy
  under another name is caught. A file whose content was a trial control before the draw is counted in
  the frame and never sampled. *(Found in review: a control book with a copy in Downloads could have
  been drawn as a key row after the model's answer on it had been seen.)*
- Everything `trial` writes, its answer cache included, lives in the trial folder and never where the
  pilot's cards live. The design freeze and the key refuse to proceed once a card exists, and a trial
  must not trigger that.
- A trial's records are kept under the prompt, limits and build they were made with. A change to any
  of them starts a fresh set, so a reworded prompt is asked again and its results are not mixed with
  the old ones. Canary documents are rebuilt with new tokens on every trial and are always asked
  afresh. `score` on the trial space reads the set for the prompt, limits and build as they stand.
  *(Found in review: a second trial reused the first one's results without asking the model.)*
- `trial` accepts the same limit overrides as `freeze`, so a limit can be tried before it is frozen.
- For the canary check in Unit 9, `trial` writes a packet for its first canary, in the same format as
  a key-row packet. The other canaries are asked as private rows and get no packet.
- `trial` reports the token of the cleared canary only, and how many private canaries it asked. A
  private canary's token is never printed, and its row id does not carry the token. *(Found on the
  first real run, 2026-12-10: `trial` printed every token, and every canary's row id is built from its
  token. A session that runs the canary check would then hold the private token in its own transcript,
  and the Unit 9 check could not pass. Fixed in pull request #239, merged 2026-12-10. The first check
  ran before the fix, the way Unit 9 step 1 describes.)*
- Truth for control files is entered into the trial space with the same record checks as the key. It
  needs no manifest, freeze or seal.
- For cleared development rows, `trial` also reports how many would trip each pattern of the packet
  check, in counts. That shows how often the check sends back an ordinary book before the design is
  frozen.
- `run` takes the design-freeze digest as an argument and requires a sealed key. Before the first row
  it checks three things: the digest given is the frozen one; the sealed key and the manifest belong
  to it; and the design rebuilt from the code and the taxonomy file as they stand now is the frozen
  design. A mismatch refuses the run and names the parts that differ. `repeat-check`, the replay and
  `score` make the same check. *(Found in review: the run compared the argument with the stored
  freeze only, so a prompt or a taxonomy changed after the freeze ran under the old digest.)* Its
  records go in a folder named by the design-freeze digest and the identity fingerprint, so a
  different build starts a fresh folder.
- Every `run` session opens by asking about one canary it has just built, through the same client and
  with the same request settings, in the trial space. Unless that comes back as a valid card with a
  title that survives grounding, no row is asked. Whether the canary's token is in the title is
  reported. This catches a server that has stopped honouring the schema, or a broken request, before
  it can spend a key row.
- For each row: re-hash the file; read text; ask in the right mode. The with-name mode sends the bare
  file name and the front text and nothing else about the file. A file with no readable text gets no
  model call. Each row ends in exactly one run state, written atomically, so a stopped run resumes
  without repeating finished rows.
- A row that ends "not assessed" got no answer, so asking it again selects nothing. A later session
  asks it again, however many attempts it has used; the attempts are still counted and reported. An
  invalid answer is different: it was seen, it is a miss, and it is never asked again. *(Changed in
  review: the cap used to hold across sessions. The client spends the whole cap inside one request
  when the server is down, so one outage part-way through a run shut every remaining row out for
  good, and the report could never leave "provisional".)*
- When a row ends "not assessed", identity is probed before the next row. If it cannot be read, or
  it has changed, the session stops with the failure code, as it does for a weights change. An outage
  then costs one row's wait, not the time to fail on every remaining row.
- Identity is probed at the start and again after every answer, and every answer's headers are
  checked. An answer is stored only if the weights were the same before and after it. A change stops
  the run with the failure code.
- The run fails loudly, not as a warning, in two cases. When nearly every row that got an answer got
  an invalid one, it stops as soon as that is clear (from the 20th answered row on), not when the run
  ends. When nearly every assessed row has the same shelf, it fails when the run ends, because a short
  run of like files can share a shelf honestly.
- Rows with no answer are not part of that rule: they are asked again, so they say nothing about the
  model. When three rows in a row end "not assessed" while the server still identifies itself, the
  session stops with the failure code and the run is not void. *(Changed in review: "not assessed"
  rows used to count towards a void run. `sb-chat` is shared, so a server kept busy by another job
  for the first twenty rows would have voided a run in which the model had answered nothing, and
  nothing yet sets a void run aside.)*
- A run that fails loudly is void. Its records are kept and marked void, `score` refuses it, and the
  report says so. If the fault is fixed without changing the frozen design, the rows are asked again
  under it. That is the only case in which a key row is asked twice. If the fix changes the design,
  step 13 of Unit 9 applies.
- `repeat-check` runs after the run. It asks once more, uncached, for 20 key rows and compares each
  answer with the card of record, field by field. It writes its result to the run folder and nothing to
  the cache. It refuses a void run, and it reports "could not assess" when it has no row to compare.
- Replay: rebuilding from the stored answers must reproduce the projection byte for byte. A row whose
  re-read text digest differs is named, not silently different.
- Console output is counts and row ids only.

**Execution note:** Test-first, with a fake model client over the fake tree from Unit 5.

**Patterns to follow:**
- `tools/scan_bench.py` for resumable per-item writes, envelopes and exit codes.
- `tools/vqa_determinism_check.py` (`run_determinism_check`, `_detect_provider_drift`) for "could not
  assess" as its own outcome.
- `tools/book_filer/scan.py` (`--compare-to`) for the replay comparison.

**Test scenarios:**
- Happy path: `trial` on canary documents, on control files given by path, and on cleared development
  rows writes cards to the trial space without a freeze or a seal; the pilot's run folder is untouched.
- Error path: `trial` refuses a development row that is not cleared.
- Happy path: after a `trial`, the design freeze, packets, truth entry and the seal all still succeed.
- Happy path: truth entered for a control file is stored in the trial space, and nothing is written to
  the key.
- Happy path: `trial` prints, per pattern, the count of development rows that would trip the packet
  check, and no text from any file.
- Happy path: a second `trial` asks the model about its new canaries and reports the new cleared token.
  After the prompt wording changes, `trial` asks the development rows again and keeps the earlier set
  apart.
- Happy path: with private canaries asked, nothing `trial` prints contains a private canary's token,
  on a clean pass and on a forced stop at a private canary's row.
- Happy path: `trial` writes a packet for the first canary only; the other canaries are asked as
  private rows and keep no quote.
- Integration: the real bounded reader reads a canary document the trial built, and its text contains
  the token.
- Happy path: a fake-client run over the fake tree ends every row in one state, and the counts
  reconcile to the manifest.
- Happy path: stopping the run partway and resuming makes no second call for finished rows.
- Edge case: an unreadable file causes zero model calls; shelved rows are asked in text-only mode.
- Error path: a file changed after the draw is "source changed"; a deleted one is "source missing";
  neither is replaced.
- Error path: a transport failure is "not assessed". A later session asks that row again even when
  it has already used the cap, and its attempts keep adding up. An invalid answer is a miss and is
  not asked again.
- Error path: the client answers 8 rows and then returns "not assessed" while the identity probe
  fails. The session stops with code 2 after one such row, and the rows after it have no state. A
  later session with a healthy client asks every remaining row, and `score` is not provisional.
- Error path: a row ends "not assessed" while the identity probe still succeeds and is unchanged. The
  run goes on to the next row. After three such rows in a row the session stops with code 2, the run
  is not void, and a later session asks those rows again. Twenty rows with no answer and none invalid
  do not make a run void.
- Error path: `trial` refuses a control file with the content of a sampled key row, also under another
  name, and accepts one with the content of a development row. A draw made after a trial counts a
  file whose content was a control and does not sample it.
- Error path: a row whose stored record exists but cannot be read stops the session before any request
  is made for it, and the row id is named.
- Error path: interrupting the reader while it waits on its child leaves no child process running.
- Error path: when the weights differ between the probe before an answer and the probe after it, that
  answer is not stored, the run stops with code 2 and earlier records are kept. A header mismatch on
  one answer does the same.
- Happy path: a run under a second identity writes to a second folder and leaves the first intact.
- Error path: with every answer invalid, the run stops at the 20th answered row with code 2 and later
  rows have no state; 95% identical shelves over 20 or more rows exits with code 2 when the run ends.
  Either way the run is marked void.
- Error path: when the run's opening canary comes back invalid, no row is asked and the run exits with
  code 2.
- Error path: `run` without a sealed key, or with a wrong design-freeze digest, refuses to start.
- Error path: with a sealed key, a change to the prompt wording, the taxonomy file or a request
  setting makes `run`, `repeat-check` and the replay refuse, and the refusal names what differs.
- Integration: the captured with-name prompt holds the file name and the text and no embedded field.
- Integration (T2): after a full fake run, every file in the fake library and Downloads has unchanged
  bytes and modification time, and nothing was written outside the working root.
- Integration: captured prompts for shelved rows contain no file name, no folder name and no drive path.
- Error path: console output of a run over names and text containing a sentinel does not contain it,
  including when a file forces an extraction error.
- Happy path: the repeat check reports no difference for a repeating fake client and names the
  differing fields for a varying one; it reports "could not assess" when identity changed, and when
  no key row has a card of record; it refuses a void run; the card of record is unchanged afterwards.
- Happy path: replaying from the cache reproduces the projection; altering one stored record makes the
  comparison fail; a changed text digest is named.

**Verification:**
- On the fake tree, the run accounts for every row, can be stopped and resumed, changes no source file,
  and replays byte for byte.

- [x] **Unit 8: Scoring and report**

**Goal:** Turn the cards and the sealed key into the report and the decisions.

**Requirements:** R3, R4, R6, R18, C3

**Dependencies:** Units 4 to 7

**Files:**
- Create: `tools/book_filer/pilot_score.py`
- Modify: `tools/book_intake_pilot.py` (subcommand `score`)
- Test: `tests/test_book_filer_pilot_score.py`

**Approach:**
- `score` reports for each source separately, with counts and Wilson intervals:
  - kind: book or not, both error directions, and the full table;
  - the share right as shown, over rows where a suggestion would be shown and over all true library
    rows;
  - section and subcategory against the key's acceptable shelves;
  - "no fit": how often it is right and how often it is missed;
  - title, author and year: how often a field is filled and how often a filled field is right, before
    and after grounding, with what grounding caught and what it wrongly removed (series is recorded
    and not scored);
  - quote grounding;
  - the unreadable share, and what those files really are;
  - every failure bucket, and how many cards of record came from a second or later attempt;
  - the repeat check's differences.
- A filled title is right when its main title is the key's, or when all of its words are the key's. A
  leading article is not compared, and neither is the mark between title and subtitle. *(Found on the
  control books: the scorer marked two right titles wrong. On one the model had left off a leading
  "The"; on the other the model wrote a colon between title and subtitle and the key did not. The rule
  changes what counts as a right title, so it was Joe's to confirm, and he did on 2026-12-10. It
  landed in pull request #239 and moved the scoring version to `pilot-score-v3`.)*
- Results are split by true name quality and by format. A source with fewer than 10 scorable
  opaque-named rows gets the stated caveat.
- Shelved books: the miss rate, the full disagreement list, and a sheet of 20 seeded disagreements with
  the two shelves in random order and unlabelled, for Joe.
- The agreement between Joe's blind labels and the reader's, against the pass mark.
- Decisions are computed from the frozen rules against the sealed key. Results against the amended key
  are shown beside them, labelled as an upper bound.
- Every table shows the full sampled count and where each row went. A duplicate content is scored once.
- A key row whose truth has no title or author (a private row labelled on the pre-screen sheet) is
  judged on kind and shelf only. Wherever "right as shown" is reported, the count of such rows is
  shown beside it as "name fields not checked".
- The same scorer runs on the trial space for the control books.
- Two reports: a full local report with file names, and a tracked summary rendered from numbers only.
- `score` reads the run folder of one build. When a design has folders for more than one build, the
  build is named by its fingerprint, and the refusal lists the fingerprints on hand. The replay does
  the same. *(Found in review: with two folders `score` refused outright, which blocked step 14 of
  Unit 9 and any run resumed after a weights change.)*
- `score` makes the same design check as `run`, and refuses a run marked void. It also refuses a run
  folder that has no run summary: that session did not end normally, so the last checks never ran,
  and `run` is started again first.
- `score` prints the repeat check's result and writes it in the tracked summary: none on hand, could
  not assess, or how many of the rows asked differ.
- A report produced while any row is in the run state "not assessed" is marked provisional, exits
  with the warning code, and withholds the non-library error rates. A later session can always ask
  such a row again (Unit 7), so a provisional report can always be completed.
- A row whose source file is missing or changed is left out of every rate, as a duplicate is. The
  report and the console give the count for each source. Such a row does not make the report
  provisional: the file is gone for a reason that has nothing to do with the model, and waiting will
  not bring it back. *(Found in review: one file deleted from Downloads between the draw and the run
  left every source's decision at "provisional" for good.)*
- The seal already requires truth for every key row, so a row's pending mark from the pre-screen
  plays no part in scoring. *(Found in review: that mark was
  never cleared, so a row sent back by the pattern check and then labelled through the key tool left
  the report provisional for good.)*

**Execution note:** Test-first, against a small hand-built fixture with known answers.

**Patterns to follow:**
- `tools/book_filer/calibration.py` for a verdict computed from recorded inputs.

**Test scenarios:**
- Happy path: a 12-row fixture yields the exact expected count for every metric, per source.
- Edge case: a zero denominator prints "n/a", never 100%; a Wilson interval for a known count matches a
  reference value.
- Edge case: titles differing by accents, by a subtitle, by a leading article, by the mark between
  title and subtitle, or by author order compare as equal; a shorter title is still a different
  title; a year matching any acceptable year is right.
- Happy path: a blank field counts against coverage and not against precision; a wrong filled field
  counts against precision and makes the row not right as shown.
- Edge case: a row whose truth has no title is judged on kind and shelf, and is counted under "name
  fields not checked".
- Happy path: every sampled row appears in exactly one bucket of every table; two rows with the same
  content are scored once.
- Happy path (show): 22 of 30 right with no other clause failing gives "show"; 21 of 30 gives "do not
  show" and flags that a further draw is allowed; 15 of 30 gives "do not show" with no further draw.
- Error path (show): 25 of 30 right but 4 of 10 true non-library rows shown as library material gives
  "do not show"; so does a shelved miss rate over the threshold.
- Happy path (skim): the listed class with 29 rows is "no, too few rows"; with 30 of 30 right it
  qualifies.
- Happy path: thresholds come from the design freeze, not from code defaults; decisions read the sealed
  key even when amendments exist.
- Happy path (shelved): a shelved book judged non-library, unreadable or "no fit" is a miss; a
  different shelf is listed as a disagreement; the adjudication sheet does not reveal which shelf is the
  model's.
- Happy path: 12 of 15 agreeing blind labels marks the key as failing its check.
- Edge case: with a row in the state "not assessed", the report is provisional, exits with code 1 and
  omits the non-library error rates.
- Edge case: with one key row "source missing" and one shelved row "source changed", the report is
  not provisional and the decisions are "show" or "do not show". Neither row is in any rate's
  denominator, and the report gives the count of each for its source.
- Happy path: a key row that was pending at the pre-screen, was labelled through the key tool and is
  in the sealed key does not make the report provisional; the decisions are "show" or "do not show".
- Error path: with run folders for two builds, `score` refuses and lists the fingerprints; given one
  fingerprint it scores that build.
- Error path: `score` refuses a void run, and refuses when the scoring version in code differs from
  the frozen one. It refuses a run folder that has row states and no run summary.
- Edge case (decisions): with no scorable shelved row, every source's answer is "inconclusive". With
  the key check failed, or with a provisional report, the skim answer is not "yes".
- Happy path: the console and the tracked summary state the repeat check's result, also when there is
  none on hand.
- Error path: sentinel strings placed in every text field of the fixtures do not appear in the tracked
  summary.
- Error path: file-derived strings in the full local report are escaped (leading `=`, pipes,
  backticks).

**Verification:**
- On fixtures, the report accounts for every sampled row, each decision can come out either way, and
  the tracked summary carries no text taken from a file.

### Phase 3 — The pilot itself

- [ ] **Unit 9: Operate the pilot**

**Goal:** Run the pilot on the real sample, deliver the report, and record the decisions.

**Requirements:** R1–R6, T3, T5, C1, C2, C3

**Dependencies:** Units 1 to 8 merged to `master`; the local model serving on the flash tier

**Files:**
- Create: `data/batch_reports/eb366-intake-pilot/preregistration.md` (rendered by `freeze`)
- Create: `data/batch_reports/eb366-intake-pilot/summary.md` (rendered by `score`)

**Approach:**
1. **Canary check, before any library file is read.** `trial` builds two canary documents and writes a
   packet for the first. The first goes down the cleared path: the local model reads it, then the
   second reader reads its packet in a session. The second goes down the private path: it is asked as
   a private row, by the local model only. In a later session, after the
   first session's end-of-session hooks have run, search for both tokens and both sentences in: the
   session notes vault and its recent git history, the memory folder, hook log folders, the Claude
   transcript folder, the model gateway's and server's logs, and this repository outside the working
   root. The private token must be nowhere outside the working root. If the model server keeps request
   bodies, Joe decides before Gate B whether that is acceptable. The cleared token is expected in the
   transcript; anywhere else is reported to Joe. The reader confirms the cleared token arrived
   unaltered.
   - *How the first check was run, before `trial` was fixed (Unit 7):* the console output of the
     canary trial was passed through a filter that kept the cleared token and hid the others, so the
     session never saw a private token. From pull request #239 on, `trial` needs no filter.
   - *How the search is run:* it reads the private token from the canary's file name inside the
     working root and prints only the places it was found, never the token. The folder of canary files
     and the trial's input ledger are not listed or printed in a session.
   - *What counts as evidence:* only the tokens. The canary sentences are built from a fixed word list
     in the code, so a sentence found in a transcript where the code was read is not a leak.
   - *The search proves itself:* it must find the cleared token in the transcript of the session that
     read the packet. A search that does not is broken, and its "nowhere" means nothing.
   - *First half, done 2026-12-10* on the build Joe confirmed (flash tier, `n_ctx` 131072): two
     canaries, both answered with valid cards. Neither title carried its token; the model left it off.
     The cleared packet arrived with its token unaltered. A search of files written since the trial
     found the private token nowhere: this repository outside the working root, the Claude project
     folder (transcripts and memory), the rest of the Claude home folder, the Claude temp folder, and
     the gateway's and the model server's log folder. The cleared token was in the session transcript
     and nowhere else. The server log records each request's timings and slot, and none of its text.
   - *Wider search, same session, 2026-12-10:* the same search over files changed since the trial, in
     more places: the session notes vault and its recent commits, the ClaudeInfra repository (where the
     session hooks live) and its recent commits, this repository's recent commits, and every place of
     the first search. The private token was nowhere. The cleared token was in this session's
     transcript and nowhere else. This does not stand in for the second half: the session's
     end-of-session hooks had not yet run.
   - *Second half, done 2026-12-10* in a new session, on the same build (flash tier, `n_ctx` 131072,
     fingerprint `774b2bad9d1d`). The first session's last turn ended at 11:38 local time, and its last
     session note has the same time, so its end-of-session hooks had run. (The `Stop` hook runs at the
     end of every turn; that session left 25 notes.) The search covered files written since 00:00
     local time (1005 minutes), which began before `trial` ran at 10:56. Targets: the Claude home
     folder, the Claude temp folder, this repository and its commits, the ClaudeInfra repository and
     its commits, the session notes vault and its commits, and the model service's log folder.
     - *The search proved itself:* it found the cleared token in the first session's transcript (61
       times).
     - *Private hits: zero in all nine targets.*
     - *The cleared token elsewhere:* one log file in an earlier session's scratchpad in the Claude
       temp folder, where an earlier search had written its output. It was in no session note, memory
       file or distiller output, in neither repository nor its commits, and not in the model logs.
     - *Where session summaries leave this machine:* (1) each turn's session note goes to the vault,
       which commits every hour and pushes to its GitHub remote. A note holds the first 200
       characters of each prompt, the paths of edited files, tool counts and git state. (2) Discord:
       at each prompt, the ticket and its summary line; at session end, the ticket, the summary
       line, a file count and the subjects of the session's commits. (3) Nightly jobs read the vault
       notes and post digests to Discord. The start-of-session brief is written by the local model
       and is not tracked in git. Everything a session sees also goes to the Claude API. That is the
       cleared path by design.
2. **Control books.** `trial` reads the ten baseline books in `archive/`; their truth is entered with the
   key tool; the scorer runs on them. These files are the repo's own test corpus, not the library, so
   this precedes Gate A. Every miss is explained as a harness fault (then fixed) or a model error (then
   recorded). At most one of the ten may have a correct title or author removed by grounding; more than
   that means the grounding rule is fixed before the design freeze. A clean result shows the harness
   works. It does not show the model reads, since these books are well known. A copy of one of them
   met by the draw is counted and not sampled (Unit 7).
   - *Done 2026-12-10.* The key was written before the model was asked. All ten were read and
     answered, in 10 to 42 seconds each. The scorer returned 8 right as shown and 2 wrong.
   - *Both misses are harness faults in the title rule, and neither is a model error* (Unit 8). With
     the fixed rule merged (#239), `score` on the same ten cards returns ten right as shown.
   - Grounding removed no title and no author.
   - Three of the ten quotes were not found word for word in the text and were dropped. That is a
     point for prompt shaping (step 5).
     - *Why, looked at 2026-12-10 and recorded 2026-12-11:* all three are the model's doing, so the
       harness needs no fix before the freeze. One stitched separate passages together with an
       ellipsis. One copied the subtitle from the file name, not the text. One skipped a label word
       between two fields on a catalogue page.
     - The quote check already ignores case, punctuation and line-break hyphens, and asks only that
       the quote be one unbroken run of words in the text. The three that failed were 17, 34 and 44
       words long; the seven that passed were 9 to 23.
     - *For step 5:* ask for one continuous passage of about 25 words at most, taken from the text
       and never from the file name, with no ellipsis.
   - The key accepted a translator or an editor in the author field. On one book the model named only
     the translator.
     - *Joe's rule, 2026-12-11:* that is wrong when the book has an author of its own. An editor is
       accepted where there is no single author, such as an anthology. A book is shelved under its
       author, so a card that names only the translator would file it under the wrong name.
     - *How the rule is applied:* in the key, not in the scorer. The labelling guide now says who is
       listed as an author. The scorer is unchanged: it already asks that every name on the card be
       one of the key's authors. It follows that a card naming the translator beside the author is
       also scored wrong on the author.
     - *Control books under the rule:* the translator was taken out of the key for the two books
       that listed one. `score` on the same ten cards now returns 9 right as shown and 1 wrong. The
       miss is that one card, and it is a model error. The prompt asks for "author names as
       printed" and does not tell the model this rule.
     - *Changed the same day, on Joe's word* (#243, `1237e2f`, scoring `pilot-score-v4`): the
       scorer now applies the rule as Joe gave it. The key lists a translator or editor apart from
       the authors, as `other_names`. The first name on a card must be an author, because the
       suggested file name is built from it. A further name may be an author or one of the other
       names. So a card that names the author and then the translator is right, and one that names
       the translator alone or first is wrong. A key with no other names scores every card as
       before. A record with other names and no author is rejected, because the author field
       would then go unjudged.
     - *Control books under the changed scorer:* still 9 right as shown and 1 wrong, the same card.
     - *A prompt line was tried and not kept.* One added rule ("when the work has an author of its
       own, do not give its translator or editor as an author") was asked on the ten control
       books and the 14 cleared development rows, on build `774b2bad9d1d`, trial set
       `8feddfc4a483`, with three canaries. No canary token reached a title. The control card it
       was meant to fix still named only the translator. No author changed on a development row.
       One development row moved shelf and another changed title and year, with nothing to say
       either is better. No gain and some drift, so the prompt stays `intake-card-v2`.
   - Every one of these file names carries the title and the author, and every book is well known. The
     result shows the harness works end to end on the live model. It says nothing about opaque names.
3. **Gate A.** Joe gives the go for read-only preparation and sets the thresholds and his tolerable
   misfile rate. Then `draw`. From the draw until the run, files in Downloads and the review pile are
   best left where they are: a sampled file that is moved, deleted or changed drops out of the result
   and is only counted (Unit 8).
   - *Go given 2026-12-10* for the read-only draw. It runs in a new session, after the second half of
     the canary check.
   - *Thresholds:* the proposed numbers, unchanged. Show at 70% right as shown with LB 55%; at most 15%
     of true non-library rows shown as library material; shelved miss rate at most 20%; the skim class
     at 30 rows and LB 85%.
   - *Tolerable misfile rate: 10%,* given by Joe 2026-12-10, the recommended number. It comes before
     prompt shaping (step 5) and so before every model answer on a library file. `freeze` records it.
   - *Downloads folder:* Joe named the folder his download client saves books to. It is not the
     user-profile Downloads folder. It is set in `library.intake.download_source`.
   - *Open before the draw:* the count that sized the Downloads part of the sample (77 files, all at
     the top level; see origin) was taken in the user-profile Downloads folder. The folder Joe named
     has not been counted, and the lister reads Downloads at the top level only. Joe's staging tool for
     that folder (not yet committed) walks it all the way down, which suggests each download sits in
     its own folder. The draw is recorded once and is not redone, so a count comes first: files at the
     top level and files below it, PDF and EPUB, numbers only, after the second half of the canary
     check. Two things hang on it. If most files are below the top level, Joe decides whether the
     lister goes all the way down for Downloads. And every in-frame Downloads row is a key row (Unit
     5), so a folder much larger than 77 files makes the pre-screen and the key much larger than the
     estimates under "Joe's time"; Joe then decides whether Downloads is sampled like the review pile.
     Either change is made test-first, by pull request, before the draw.
   - *Count, 2026-12-10, after the second half of the canary check:* the folder Joe named holds no PDF
     and no EPUB, at the top level or below it. It holds no files of any kind, only two empty
     subfolders. The committed config and the working copy name the same folder. It is not the
     user-profile Downloads folder. It is the one folder the staging tool watches, in copy mode.
     A draw now would give the Downloads part of the sample no rows, against the 77 it was sized for.
     **The draw was not run.** Joe's decision, 2026-12-10: name another folder, which is then counted
     the same way before the draw.
   - *Folder choice, 2026-12-10:* Joe chose the user-profile Downloads folder, the one the pilot was
     sized on. `download_source` is now `null`, the built-in default, which resolves to that folder.
   - *Count, 2026-12-10:* 77 files at the top level (45 PDF, 32 EPUB) and none below it. That is
     the sizing count, inside Joe's range of 50 to 120, and every file is at the top level. The
     lister needs no change.
   - *Draw, 2026-12-10,* with the defaults (seed 366, 50 pilot rows, 15 development rows, 600 s
     settle window), on the build fingerprinted `774b2bad9d1d`. Manifest digest `d6352dc1a18e`.
     926 files listed.
     - *Downloads:* 71 in frame. Counted and not sampled: 3 settling, 2 duplicates, 2 copies of
       control books. The other 214 files were not books (203 other formats, 11 skipped by the
       lister). These 7 plus the 71 in frame make 78 book files against the 77 counted a few
       minutes earlier, so one file probably changed or arrived during that time and was counted
       as settling.
     - *Review pile:* 313 in frame. Counted and not sampled: 57 fragment members, 33 duplicates, 5
       copies of control books, 1 other format.
     - *Shelf:* 217 in frame. Counted and not sampled: 4 copies of control books, 4 other formats.
     - *Roles:* 50 pilot, 15 development, 248 reserve (the review pile); 71 key (every in-frame
       Downloads row); 217 shelved. No Downloads file was also on the shelf.
     - *Pre-screen sheet:* 136 rows (50 + 15 + 71), written to the working root. It was not opened
       in the session.
     - From now until the run, files in Downloads and the review pile are best left where they are.
4. **Joe's first sitting:** the pre-screen sheet.
   - *Handed to Joe 2026-12-10:* 136 rows. He marks each row cleared or private; then
     `python tools/book_intake_pilot.py prescreen` imports it.
   - *Joe's decision, 2026-12-11:* he reviewed the sheet and said no row raises a privacy concern, and
     told the session to do what was needed. He had typed nothing into the sheet. On his word the
     session filled in `cleared` on the 130 rows that had no decision, by script, without opening
     the sheet or printing a name. The copy as drawn is kept beside it in the working root.
   - *Left as they were:* the 6 rows the name check had pre-marked private (3 pilot, 2 key, 1
     development). The sheet sets those aside for Joe to confirm one by one, and his answer on them
     has been asked for. Until then they are private and pending, and no session reads them.
   - *Imported 2026-12-11* on the same build (`774b2bad9d1d`): 136 rows, 130 cleared, 6 private and
     pending. 15 cleared key rows were picked for Joe's blind labels, 5 of them opaque-named.
   - The pre-screen stays open until the first key-row packet is written, so the 6 rows can still
     be cleared, or labelled by Joe, with a re-import.
   - *Joe's decision on the 6 rows, 2026-12-11:* they stay private and no session reads them. Five
     of them need an answer in the key (3 pilot, 2 Downloads). Joe gives each one's kind, and a
     shelf if it is library material, by row id; he can type them into the sheet's `kind` and
     `shelf` columns before the re-import.
   - *Joe's second look, decided 2026-12-11:* before any packet is written he looks over the 69
     cleared Downloads rows on the sheet and marks personal ones private. The session then
     re-imports the sheet. No packet is written before that.
   - *The second look waived, 2026-12-11:* later the same day Joe said to go on with the sheet as it
     stood. Nothing was re-imported. The 130 cleared rows went forward as they were and the 6
     pre-marked rows stayed private. What the packet check and the reader then caught is in step 7.
   - *Found the same day, in step 5:* one cleared development row is a personal document that
     carries contact details. Its opening text reached the session when the trial cards were read.
     The name check had not pre-marked it and it trips no packet pattern. The model called it a
     non-library document. Joe was told. No session has read any key row; the 69 cleared Downloads
     key rows are where more such files are likeliest.
5. **Prompt shaping** with `trial` on cleared development rows only.
   - *Baseline, 2026-12-11:* prompt `intake-card-v1`, the starting limits, build `774b2bad9d1d`,
     trial set `981ae63d44b5`. Of the 14 cleared development rows, 13 were answered with valid
     cards, in 156 seconds in all, and 1 had no readable text (a scan) and was not asked. No row
     tripped a packet pattern.
   - *What the 13 cards showed,* read by the session against each file's opening text. This is a
     reading, not a key.
     - *Kind:* 12 looked right. One short practical guide was called a non-library document and
       was still given a shelf. The labelling guide counts a pamphlet as a book; the prompt does
       not say so.
     - *Shelf:* none of the 11 library cards had a shelf that looked wrong.
     - *Title and author:* 9 of the 11 library cards kept both. Two lost both to grounding because
       the model took them from the file name. In one the text layer is garbled symbols, which
       the 200-character readable test lets through. In the other the text opens at chapter 1
       with no title page. Both shelves, also taken from the name, looked right.
     - On one row the title printed in the text is a different book from the one the file name
       gives, and the card followed the text.
     - *Year:* one was dropped by grounding where the scan reads a digit of the year as a letter.
     - *Quotes:* 10 grounded, 3 not. Of the three, one came from the file name, one was on a
       non-library document, and one did not match the scanned text word for word. Five of the
       ten grounded quotes only repeat the title or subtitle line.
   - *One rewording, 2026-12-11,* in pull request #241: prompt `intake-card-v2`, trial set
     `1aa98838bbb7`. It was asked on the same 14 development rows and on the ten control books, on
     the same build. Merged on Joe's word the same day (`c0ce74d`).
     - *Two rules added.* The quote is one unbroken run of at most 25 words, copied as printed,
       with no ellipsis and never from the file name. A short work (a pamphlet, booklet, essay or
       guide) is still a book, as the labelling guide says.
     - *Control books:* ten of ten right as shown under both prompts. Quotes found word for word
       went from 7 to 9. The three that failed under v1 are found under v2. One that was found
       under v1 is not found under v2; it runs to 36 words.
     - *Development rows:* the short guide is a book under v2, on the same shelf. No shelf
       changed. Library cards whose quote was found went from 9 of 11 to 10 of 12. Quotes that
       only repeat a title line went from 5 to 2. Two titles lost their subtitle, which the title
       rule does not count.
     - *Not fixed:* the 25-word limit is followed loosely; 6 of the 23 quotes run from 26 to 36
       words. The file with the garbled text layer still gets a quote from its file name.
     - *Seen in passing:* two control books moved to a different shelf under v2. Both new shelves
       are in the key. A wording change elsewhere in the prompt can move a shelf between two
       acceptable choices; the repeat check (step 10) is where that is measured.
     - The session made one change and stopped. With 13 development cards, further rounds would
       fit the wording to these files.
     - *How it was run:* the branch's code from its worktree, with a settings file outside the
       repository that names the main tree's working root. No junction was made.
   - *Limits:* left at the starting values. A garbled text layer passes the 200-letter readable
     test; that is noted for Stage 1 and not changed here.
6. **Design freeze.** Commit and push `preregistration.md`.
   - *Frozen 2026-12-11,* from the main tree on build `774b2bad9d1d`. Design digest `025bf4c6ea3e`.
     It fixes prompt `intake-card-v2`, the starting limits, scoring `pilot-score-v3`, the thresholds
     Joe kept at Gate A and his 10% tolerable misfile rate. The three things it waited for were
     settled the same day: #241 merged, the author rule (step 2), the reader (step 7).
   - *Frozen again the same day,* after #243 changed the scorer (step 2). Design digest
     `4018c3f78668`. Only the scoring version differs, now `pilot-score-v4`. The prompt, the limits,
     the thresholds, the manifest and the taxonomy are the same. No packet existed, so the harness
     accepted it. **This freeze replaces the first.**
   - *The labelling guide is not part of the digest.* The guide with the author rule was committed
     before the first freeze (`26b6574`), and its `other_names` text came in with #243, before the
     second. The guide as it stands at `1237e2f` is its text of record.
   - *One line of the rendered text, read exactly:* it says the tolerable misfile rate was recorded
     "before any model output exists". Joe gave it on 2026-12-10, before any model answer on a
     library file. The freeze recorded it after the control books and the development-row trial.
   - *Until the first key-row packet is written* the harness accepts a new freeze, which replaces
     the one before. After that the design is fixed. The two changes that were open here are
     settled (step 2): the scorer change is merged, and the prompt line was tried and dropped.
   - *A gap to work around:* `key packets` does not check that the code still matches the freeze.
     Only `run` and `score` do. A change to the pilot code that lands after the freeze and before
     the first packet would leave a freeze that can no longer be replaced, and `run` would then
     refuse to start. So `freeze` is run once more, with the same arguments, immediately before
     `key packets`. On unchanged code it prints the same digest and renders the same file (checked
     2026-12-11). A different digest means the code changed: stop and tell Joe.
7. **Answer key.** Packets; the second reader writes truth for cleared key rows; Joe labels private
   rows, referred rows and his blind rows. The pre-screen is closed from the first packet on, so these
   labels go in through the key tool. Joe can dictate a row id with its kind and shelf, and the session
   enters it without seeing the file.
   - *Joe's cost rule, 2026-12-11:* no automation may make Claude API calls that add charges. That
     work belongs to the local models.
   - *Checked the same day:* the pilot's model client accepts loopback addresses only and reads no
     environment variable, so `trial`, `run` and `repeat-check` cannot reach a paid service.
   - *Found by that check, outside this pilot:* a nightly ClaudeInfra job had routed two session
     hooks to the paid Claude tier. Every such call that day failed with no tokens used, so nothing
     was billed. On Joe's word the generated override file was moved aside, which sends the hooks
     back to the local model, and INFRA-645 was filed for the lasting fix.
   - *Joe's choice of reader, 2026-12-11:* a Claude session, as planned, on a smaller Claude model
     inside the working session. It makes no call with an API key. It is Claude use on the plan
     the session runs under.
   - *Size of the read:* 116 cleared key rows (47 pilot, 69 Downloads) before Joe's second look. A
     packet carries up to 80,000 characters of the file's text; the development rows' packets had
     a median of about 45,000. That is about 1.4 million tokens of reading, and at most 2.3 million.
   - *Order:* Joe's second look at the Downloads rows and the re-import (step 4) come first. Then
     packets, the reader, and Joe's 15 blind labels.
   - *Packets, 2026-12-11,* after Joe waived the second look (step 4). The freeze check printed the
     same digest, `4018c3f78668`. `key packets` wrote 105 packets; 10 of them hold no readable text.
     The pattern check sent 11 cleared rows back to private: a date of birth in 7, an identity number
     in 6, a tax form in 2, an account number in 1 (a row can trip more than one). The check can
     trip on a book, a biography for one; private only means that Joe labels the row. The pre-screen
     then stood at 119 cleared and 17 private. From here the design cannot be frozen again.
   - *The reader, the same day.* Subagents with read tools only (Read, Glob, Grep), on the Sonnet
     model, one batch each: 19 batches of rows with text and 3 of rows without, where the reader
     opened the file's own pages. Each read the labelling guide, the shelves list, its batch and a
     rule sheet, and handed back one record per row. It read the opening of each packet (the first
     300 lines) and further where it needed to. The session lifted each answer from the subagent's
     transcript by script and entered it with `key truth --by reader`. 105 records entered; the CLI
     rejected none. About 1.6 million tokens in 25 reader runs, no call with an API key.
   - *Calibration before the fan-out:* two separate readers read the same batch of 3 rows. They
     agreed on kind, best shelf, title, author and years on all 3.
   - *What the read gave:* 81 firm records (79 books, 2 papers) and 24 rows referred to Joe. The 24:
     15 course study guides and handouts, where the question is whether they are library material;
     2 personal documents; 2 one-page forms; and one each of a saved chat transcript, an official
     report, a provider leaflet, a product manual and a single chapter of an unidentified book.
   - *Checks on the read.*
     - Two works stand in the sample twice under different file names and went to different
       readers. Both pairs came back with the same kind, best shelf, author and year.
     - By script, each firm record against its own packet. Of the 75 packets with text, the title
       is found word for word in 66, and all or all but one of its words in 7 more. An author's
       surname is found in 66 of 74.
     - That left 8 rows whose packet does not carry the title or the author (6 EPUB, 2 PDF), so the
       reader had them from the file name or from knowing the work. A reader opened the title page
       of the one thin PDF: the same record. A fresh reader was given the other 7 packets with no
       file names. It named the same title and author on 5. One it could not name; kind and shelf
       matched, and its author rests on the file name, so Joe is asked to confirm that one cell. On
       the last it agreed on the title but called the work a paper where two readers had called it
       a book. The guide does not say which a long scholarly work is, so the row is referred to Joe.
   - *Two personal documents among the cleared rows.* The pattern check had passed both. The reader
     stopped at each and referred it with nothing copied. The harness has no command that returns a
     row to private once packets exist, so the session called the function the harness itself uses
     for pattern-check hits (`revert_to_private`), with the code `reader_flagged_personal`, and
     deleted the two packets. The three state files were copied aside first. The pre-screen now
     stands at 117 cleared and 19 private (18 of them key rows).
   - *The blind picks changed with that.* The harness draws the 15 by seed from the cleared key
     rows and draws again whenever that pool changes; 13 of the 15 changed. Nobody chooses them and
     no blind label had been given. Three of the 15 are rows the reader referred. On those the seal
     compares Joe's blind label with Joe's own truth, which agree by construction, so the reader's
     label is tested on 12 rows. The seal's count and the count on those 12 are both to be reported.
   - *Where the key stands:* 80 firm reader records, and 41 rows that wait for Joe: 23 referred (3 of
     them blind picks) and 18 private. With his 15 blind labels and the one cell to confirm, that is
     54 lines on a sheet in the working root (`joe_key_sheet.csv`, with a README and short shelf
     codes beside it). A blind line shows nothing a reader wrote. A script enters the filled sheet
     through `key blind` and `key truth --by joe`; it was tried in dry-run on made-up values.
   - *Joe's word on the sheet, 2026-12-11:* "fill the sheets with your recommendations and then
     proceed." The session filled 38 of the 54 lines and entered them: 40 records through the
     harness, none rejected. They are stored as Joe's, on his instruction. What each rests on:
     - *12 blind lines:* a second, separate reader read each row without the first reader's record.
       By the seal's rule the two reads agree on 11 of 12. On the twelfth only the form of the title
       differs: the first reader had added an edition note that is in the file name and nowhere in
       the text. The title as printed stands.
     - *The 15 course study guides* (2 of them blind lines): non-library documents. Every one
       carries the running header of one online course's numbered modules, and they run from 1 to
       12 pages. They are course handouts, not a work one shelves, and no shelf fits their subject.
       This is the call that moves the most rows: 15 of the 121 key rows.
     - *2 one-page forms, a saved chat transcript, a provider leaflet:* non-library documents, as
       the guide's own list has them.
     - *An official report of 42 pages, a single chapter, and the 150-page scholarly work:* library
       material, each a book. A reader read the first two again under that decision for the title
       and the shelves; the third keeps the record two readers had given it.
     - *A 344-page documentation set for server software* (the third blind line on a referred
       row): a book. The guide lists "a manual for a product" as non-library. On the re-reader's
       description this is a technical reference of book length, not a device manual, so it was
       taken as library material. It has no readable text, so the model will not be asked about it.
     - *The two personal documents:* non-library, on the verdict of the reader who stopped at them.
     - *The one cell to confirm* was left as the reader had it.
     - These three further reader runs bring the read to about 1.8 million tokens in 28 runs.
   - **The blind check is not Joe's.** The 15 blind labels are a second Claude reader's, settled
     by the session where the two reads differed, and entered on Joe's instruction. The seal will
     count 14 of 15. That number is how often two readers on the same model agree. It is not a
     person's check of the reader, and it cannot show that Joe would accept the shelves. "Joe's
     time" lists his blind labels as needed for a final report, so the report (step 12) must say
     this in its own words. It is also written in `deviations.md` beside the preregistration.
   - *The 16 private rows no reader has seen:* 11 that the pattern check sent back and the 5
     pre-marked ones. The session could not recommend a label without a reader opening them, and
     asked. Joe's answer, 2026-12-11: he labels them himself. They are on their own sheet in the
     working root (`joe_private_rows.csv`). The key cannot be sealed before they are in.
   - *Joe's second word on those 16, 2026-12-11:* shown the 16-line sheet, he said "fill in the
     sheets with your recommendations based on the data then proceed." The session labelled them
     without any Claude session reading them. A script on his machine
     (`session_tools/private_signals.py`) read each file with the harness's own reader and printed
     counts and yes/no markers only, and for four rows a filtered list of common words. Result: 14
     non-library documents and 2 books, entered as Joe's, 16 of 16 accepted. No title or author was
     entered, so these rows are scored on kind and shelf only. What the method was checked against,
     and its weakest call, is item 4 of `deviations.md`. The two filled sheets stay in the working
     root so Joe can go over the labels; a change after the seal is an amendment.
   - *Gate B, given in advance, 2026-12-11:* asked in the same sitting, Joe gave the go for the run
     once the key is sealed. The session starts it only if the seal's key check passes, the
     preflight is ok on the same build, and the pilot code is unchanged since the freeze.
8. **Seal the key.** Add its digest to `preregistration.md`; commit and push. Purge packets and trial
   output.
   - *Sealed 2026-12-11.* Key digest begins `2a6b14f366b5`, 121 rows. Blind agree 14 of 15, 1
     overridden, key check passed. By who wrote the record: 79 the first reader, 1 the second reader
     (the override, the form of one title), 41 entered as Joe's on his instruction. By kind: 84
     books, 2 papers, 35 non-library documents. `preregistration.md` with the digest is commit
     `8d08571`.
   - *Purged 2026-12-11.* `key purge` removed the packets, the trial folder and the reader log. The
     readers' working folder was deleted as well; a copy of the fill plan without any title is kept
     in `session_tools/`.
9. **Gate B — "frozen + go".** A go given more than 14 days after the draw re-hashes and re-probes. The
   sample is not re-drawn.
   - *2026-12-11:* Joe's go was on record (step 7). All three of its conditions held: the key check
     passed; `preflight` was ok on tier flash with the fingerprint `774b2bad9d1d`, the build of the
     freeze; no commit since `1237e2f` touches the pilot code or the taxonomy. One day after the
     draw, so no re-hash was due.
10. **The run,** from the main working tree, in the daytime. It opens with its own canary check and
    refuses to start if the code or the taxonomy no longer match the freeze (Unit 7). If the server
    stops answering, the session stops; `run` is started again when the server is back and asks only
    the rows that have no answer yet. Then the repeat check and the replay. A run that fails loudly is
    void and is handled as Unit 7 says.
    - *Started 2026-12-11 at 11:28,* from the main working tree, as a background task of the session.
    - *Finished 2026-12-11 at 12:04,* 36 minutes, on build `774b2bad9d1d`. The opening canary came
      back as a valid card. 338 rows recorded: 315 assessed, 20 with no readable text, 3 over the
      reader's limit. None invalid, none unanswered, none missing or changed, none on a second
      attempt.
    - *Repeat check:* 20 rows asked again, 0 differ.
    - *Replay:* identical. 277 cards rebuilt from the stored answers; 38 hold no raw answer by design
      (a private row or a non-library card).
    - *Final re-hash:* all 601 files in the manifest still have the hash of the draw
      (`session_tools/final_rehash.py`).
11. **Score.** Joe looks at the shelved sample and at shelves outside the key if he has time.
    - *Scored 2026-12-11.* Not provisional; key check passed. `summary.md` is in the tracked folder.

      | | Downloads | Review pile |
      |---|---|---|
      | Key rows | 71 | 50 |
      | Right as shown | 40 of 42 (95.2%, LB 84.2%) | 31 of 33 (93.9%, LB 80.4%) |
      | Right over all true library rows | 40 of 47 (85.1%) | 31 of 39 (79.5%) |
      | True non-library rows shown as library | 0 of 24 | 0 of 11 |
      | True library rows with a card that was not shown | 1 | 2 |
      | No card because the file has no readable text | 5 | 6 |
      | Scorable opaque-named rows | 2 | 3 |

    - *Kind:* on every Downloads row with a card the model's kind is the key's kind (43 books, 23
      non-library). In the review pile 41 of 44 are (30 books, 9 non-library, 2 papers); the other 3
      are books the model called a paper, a non-library document, or could not tell.
    - *Format:* over all true library rows, EPUB is right on 30 of 31 and 10 of 10; PDF on 10 of 16
      and 21 of 29. Of the 14 PDF rows that are not right, 8 are files with no readable text.
    - *Grounding* (a title, author or year is kept only if it is found in the text): it removed 26
      right values (8 titles, 7 authors, 11 years) and caught 3 wrong ones (2 titles, 1 author). After
      it, 63 of 64 titles and 62 of 63 authors that remain are right.
    - *Shelved books:* 217 sampled, 2 duplicates, 215 scored. The model's shelf is the present shelf
      on 119 and another shelf on 81. The other 15 are the misses, 7.0% (4.3 to 11.2%): 11 files that
      could not be read (8 with no text, 3 over the reader's limit), 3 the model called non-library,
      and 1 it gave no shelf. Of the 204 it read, it called 187 books, 12 papers, 2 periodicals and 3
      non-library.
    - *Joe's part:* the sheet of 20 shelved disagreements, two shelves a row in random order, is
      `adjudication_sheet.csv` in the run folder (`data/book_intake/run/4018c3f78668-774b2bad9d1d/`).
    - *The 20 were decided by the session, 2026-12-11, on Joe's word* ("make the decision for the 20
      ... I can always come back to it later if I notice any issues with filing"). It is not a
      person's check (`deviations.md`, item 5).
      - *A gap in the sheet:* as the harness writes it, a line holds an item number and two shelves.
        It does not say which book the item is, so nobody could have filled it as it stood.
      - *Method:* `session_tools/adjudicate_shelved.py` showed the session, for each item, the two
        shelves in the sheet's order and the book's most distinctive common words (lower case,
        letters only, found in at least 5 other shelved books). No title, no file name, no passage.
        Ten control items were mixed in under the same aliases: shelved books where the model's
        shelf is the present shelf, each with a decoy shelf (9 a shelf the run confused with it on
        another book, 1 a neighbour in its section). The session chose before it could tell a
        control from a real item, or the model's shelf from the present one.
      - *Controls:* 10 of 10 right.
      - *The 20:* the model's shelf is the better one on 15 and the present shelf on 5 (75%, 53.1 to
        88.8%). Five of the 15 were marked as near things before the key was read; without them it
        is 10 to 5. All 4 pairs inside one section went to the model; the 5 that went to the present
        shelf are pairs from two sections.
      - *Read across the 81 disagreements,* the model's shelf agrees with or beats the present shelf
        on about 180 of the 200 shelved books it gave a shelf (119 plus three quarters of 81; 162 to
        191 by the interval). An estimate from 20 rows.
      - The choices are in `adjudication_session_choices.json` in the run folder. The `joe_choice`
        column of the sheet is still blank, so Joe can do the check himself later.
12. **Report and decisions.** Commit `summary.md`.
    - *The decisions as the frozen rules give them, 2026-12-11:*
      - **Show suggestions, Downloads: show.** 95.2% right as shown with LB 84.2% (needs 70% and
        55%); 0 of 24 true non-library rows shown (at most 15%); shelved miss rate 7.0% (at most 20%).
      - **Show suggestions, review pile: show.** 93.9% with LB 80.4%; 0 of 11; 7.0%. No further draw.
      - **A class safe to skim: no.** Downloads has 35 rows in the class, 33 right, LB 81.4% (needs
        85%). The review pile has 23 rows (needs 30).
      - **A second read or second model:** not tested.
      - **Numeric targets (Joe's):** his tolerable misfile rate is 10%. Shown and wrong: 2 of 42 in
        Downloads (4.8%; the interval allows up to 15.8%) and 2 of 33 in the review pile (6.1%; up to
        19.6%). Both estimates are under 10%; neither interval rules out a rate above it.
    - *Qualifiers:* the result does not cover opaque-named files (2 and 3 scorable rows, under the 10
      needed). It holds for build `774b2bad9d1d`. The key check passed, but it is one reader against
      another, not a person's check (`deviations.md`, item 1).
    - *What the session's own calls can change: neither decision.* All 35 non-library rows in the key
      are the session's call. The model showed none of them, so none is among the rows "right as
      shown" is measured on. If the 15 study guides were library material, Downloads would still be
      40 of 42 right as shown, with 0 of 9 non-library rows shown; only the share of all true library
      rows that get a right suggestion would fall, from 40 of 47 to 40 of 62. At most 4 shown rows
      rest on a kind or shelf the session chose (1 in Downloads, 3 in the review pile). With every
      one of them counted wrong the shares are 39 of 42 and 28 of 33 (84.8%, LB 69%), still "show".
    - *What the pilot does not show:* that a person agrees with the key. 79 of the 121 rows were
      labelled by a Claude reader and 41 by the session; "right as shown" is the local model's
      agreement with those labels. The 20-row sheet at step 11 is the only human check built in.
    - *Joe's decisions, 2026-12-11* ("make the decision for the 20 ... proceed with the rest of the
      recommendation and proceed with EB-366"):
      - **The sheet of 20:** decided by the session (step 11). He comes back to it only if filing
        shows a problem.
      - **Numeric target:** the tolerable misfile rate stays 10%. The pilot's estimates are under
        it and its intervals do not rule out more, so Stage 1 keeps a record of every suggestion
        that is approved or corrected, and the rate is confirmed from that record.
      - **Stage 1 is planned on "show" for both sources.** No class is safe to skim, so a person
        looks at every suggestion.
      - **Opaque-named files:** Stage 1 shows the file's facts and no suggestion for them, until
        they have been measured.
      - **Next:** `ce:compound`, then `ce:plan` for Stage 1.
    - *Unit 9's checks, 2026-12-11:* the replay is byte-identical and the repeat check differs on 0
      of 20; the report accounts for all 338 run rows by state; each decision is recorded above with
      its rule and its numbers; `git status` shows no file from the working root; the final re-hash
      matches on 601 of 601 files. The canary search and the one control miss are on record under
      steps 1 and 2.
13. **If the design must change after results are seen,** a further draw is labelled and the new design
    is judged on it alone. The first sample's numbers are reported as they were.
14. **If `sb-chat` serves different weights before Stage 1 planning,** run and score again against the
    same sealed key, naming the new build to `score`. That result decides.

**Test expectation:** none — this unit is the measurement itself. Its checks are the gates and outcomes
below.

**Verification:**
- The private canary token is found nowhere outside the working root, and Joe has seen the result for
  the model server's logs.
- Every control miss has an explanation on record.
- The replay comparison is byte-identical, and the repeat check's differences are reported.
- The report accounts for every key row and every shelved row in the manifest by state.
- Each decision is recorded with the rule and the numbers that produced it.
- `git status` shows no file from the working root.
- No file in the library or Downloads has changed: the manifest hashes match a final re-hash.

## System-Wide Impact

- **Interaction graph:** new modules in `tools/book_filer/` and one new CLI. Nothing existing calls
  them. `config.py` gains a separate loader; the nightly sweep (`inbox.py`, started by
  `scripts/Invoke-BookFileGuarded.ps1`) is untouched.
- **Error propagation:** a failure for one file becomes that file's run state. Only guardrail failures
  (preflight, identity change, a rejected request, near-total failure, replay mismatch) stop the run.
- **State lifecycle risks:** the answer cache is write-once and atomic. The design is frozen before the
  key, and the key is sealed before the run. Packets and trial output hold file text and are removed at
  the seal.
- **API surface parity:** `module/EbookAutomation.psm1::Send-ToTextLLM` mirrors `text_provider.py` and
  has the same cloud switches. Neither is used here. Stage 1 must not route intake through either.
- **Integration coverage:** the read-only guarantee, the local-only guarantee and the counts-only
  console are each proven by a test over a fake tree, and again on the real run by the final re-hash
  and the canary.
- **Unchanged invariants:** `classify.py` verdicts, the proposal queue, the journal, the mover
  primitives, the taxonomy file, `scan.py` and the `llm.text` settings are not modified. The shared
  model slot gets short single requests only.

## Risks & Dependencies

| Risk | Mitigation |
|------|------------|
| A personal document reaches a cloud model through the second reader | Row-by-row clearing by Joe; blank means private; no whole-sample waiver; a local pattern check that can only make a row private |
| File-derived text leaks through console output, session notes or server logs | Counts-only console, proven by sentinel tests including forced errors; the two-path canary check before any library file is read |
| Hostile text in a file steers the second reader | Packets carry a data header; reader subagents have read-only tools; the parent enters truth through the validating CLI; instruction-like text sends the row to Joe |
| The measurement flatters the model | Design frozen before the key; key sealed before cards exist; the sealed key decides; no folder path or metadata year in prompts; grounding against body text only; each source judged alone |
| The decision rule cannot fail | The model carries the burden of proof; the rule's tests show "show" and "do not show" both occurring |
| The second reader is wrong | Joe's blind labels from the opened file, with a pass mark. This catches a badly wrong reader; it cannot certify a good one |
| The served model changes mid-run or before Stage 1 | Identity re-read from the backend after every answer, plus a header check; a change stops the run; the decisions are re-taken on the build Stage 1 will use |
| The backend's `/props` is unavailable, or the gateway is on its other tier | The run refuses to start; Joe switches the tier |
| Answers are not repeatable | Every answer stored once; replays are byte-identical; the repeat check reports real differences |
| A retry becomes a second sample | Only a row that got no answer is asked again, so nothing is chosen between answers. An invalid answer is never asked again. Attempts are counted, and the report says how many cards of record came from a later attempt |
| The server goes down part-way through the run | The session stops at the first row that gets no answer while identity cannot be read. A later session asks the remaining rows |
| `sb-chat` is kept busy by another job during the run | Three rows in a row with no answer stop the session. The run is not void and is started again later |
| A control book has a copy in Downloads or the review pile | `trial` refuses a control whose content is a sampled row; the draw counts a file that was a control and does not sample it |
| A sampled file is deleted or changed before the run | The row is left out of every rate and counted in the report. Joe is asked to leave Downloads and the review pile alone between the draw and the run |
| The sample is too small | A stated rule for one further draw; the skim question is expected to end in "no" |
| Joe's time runs out | The table above marks which steps a final report needs; optional steps are cut first; a provisional report is marked as such |
| A sampled file is moved or deleted during the pilot | Recorded as missing or changed; never replaced |
| A hostile or broken file hangs or exploits the reader | Child process with a hard time limit and a minimal environment; size and entry caps; entity declarations refused |
| Working files get committed | New ignored folder; preflight checks it; the cache refuses a tracked root |
| The session's own hooks use the same model slot | Run from a plain terminal where possible; requests are short and retried |

Dependencies: the `sb-chat` gateway and the flash backend's `/props` (SecondBrain); the ten baseline
books in `archive/` (main working tree only); Joe's time as tabled above.

## Documentation / Operational Notes

- **New cross-project dependency:** the book filer becomes a client of the `sb-chat` gateway on port
  8000 and of the flash backend's `/props` on port 8082. Record it in the cross-project dependency
  registry when Unit 2 lands.
- **Run location:** code is edited in a worktree; every command that reads the library, Downloads or
  `archive/` runs from the main working tree. No junctions.
- **Known test failures on `master`:** two tests unrelated to this work fail in the main suite and are
  tracked as EB-400. A suite result of "2 failed" on this branch means those two and nothing else.
- **Commits:** `data/batch_reports/eb366-intake-pilot/` holds rules, digests and counts only and may be
  committed to `master` directly. Pushing it before the run is what shows the order of events; it is an
  aid for one operator, not a control against tampering.
- **What is kept, and until when:**

  | Working file | Holds | Kept until |
  |---|---|---|
  | Manifest, pre-screen sheet | Paths and names | The pilot closes; then kept with the key |
  | Packets, trial output, reader error log | File text | The key is sealed |
  | Answer cache | Raw answers for cleared library rows; cards without quotes for the rest | Kept, for replay and re-scoring |
  | Answer key, amendments | Titles, authors, shelves | Kept |
  | Full report | File names and titles | Kept |

  The originals sit on the same machine, so these files add little exposure beyond them.
- **Cleanup:** the harness removes its own packets. No command in this plan names the library path next
  to a delete verb.
- **Model tier:** implementation suits a Sonnet session. The second read should use the strongest
  available session, since its labels are the measuring stick.
- **After the pilot:** `ce:compound`, then `ce:plan` for Stages 1 to 3 with the report as input.

## Sources & References

- **Origin document:** [docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md](../brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md)
- **Ticket:** EB-366 (To Do, parent EB-354, no comments as of 2026-12-09). Its description requires
  cached model answers, read-only library access, test-first work and an explicit "frozen + go".
- Related code: `tools/book_filer/`, `tools/llm_providers/text_provider.py`, `tools/scan_bench.py`,
  `config/books-taxonomy.json`, `config/settings.json`
- Related plans: `docs/plans/2026-06-07-001-feat-eb380-steady-state-autofiler-plan.md`,
  `docs/plans/2026-09-05-001-feat-eb392-phase0-scan-bench-plan.md`
- Related requirements: `docs/brainstorms/2026-06-03-eb365-format-tier-demotion-requirements.md` (the
  "frozen + go" convention, §7.2)
- External docs: llama.cpp `tools/server/README.md` (`response_format`); PyMuPDF supported formats
