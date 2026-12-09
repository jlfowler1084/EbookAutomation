# EB-366 — Stage 0 intake pilot: build the card core and the pilot harness (Units 1–8)
# Model: SONNET
# Justification: Multi-file, test-first implementation following a reviewed plan. The design decisions are settled in the plan and were confirmed by Joe on 2026-12-09; what remains is careful, structured building.

## Tickets

- **Primary:** EB-366 — Model-assisted book intake. This session builds Stage 0 (the read-only pilot), Units 1 to 8 of the plan.
- **Blocks:** Unit 9 of the same plan (the measured run on the real library, operated with Joe) and the planning of Stages 1 to 3.
- **Relates to:** EB-354 (epic), EB-380 (the nightly propose-only sweep; not touched here), EB-365. Origin: `docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md`

## Estimated Scope

Deep. Seven new modules under `tools/book_filer/` (`textprobe.py`, `local_model.py`, `card.py`, `cardstore.py`, `pilot_frame.py`, `pilot_key.py`, `pilot_score.py`), one new CLI (`tools/book_intake_pilot.py`), eight new test files, and small edits to `tools/book_filer/config.py`, `config/settings.json`, `.gitignore` and `tests/test_book_filer_config.py`. One tracked document: `data/batch_reports/eb366-intake-pilot/labelling-guide.md`.

**Unit 9 is out of scope.** It reads Joe's real library and needs two explicit go-aheads from him.

---

## What this work is for

The pilot answers one question before anything else is built: can the local text model read the opening pages of a file and say correctly what it is and where it belongs? Nobody has tested that on a single file from this library.

You are building the instrument that makes that measurement, not the measurement itself. Two things follow from that, and they should guide your judgment wherever the plan is silent:

- **The instrument must be able to report that the model fails.** A harness that can only say "yes" is worthless. The plan's tests require each decision to come out both ways on fixtures. Treat those scenarios as the point of the work.
- **The instrument handles private files.** The real piles contain personal documents. That is why the harness prints counts and row ids only, why the model client accepts loopback addresses only, and why you must never run it against real folders in this session.

---

## Phase 0 -- Branch Setup

**Branch:** `worktree/EB-366-intake-pilot`
**Base:** `origin/master`
**Worktree Mode:** create

Before any other work, from the main tree (`F:\Projects\EbookAutomation\`):

1. `git fetch origin`
2. Confirm `.worktrees/` is ignored: `git check-ignore -q .worktrees/probe` exits 0.
3. Create the worktree from the remote tip, so that nothing unpushed in the main tree is swept into the branch: `git worktree add .worktrees/worktree-EB-366-intake-pilot -b worktree/EB-366-intake-pilot origin/master`
4. Change to the worktree directory.
5. Confirm branch: `git branch --show-current` outputs `worktree/EB-366-intake-pilot`.
6. Confirm clean state: `git status` shows no modifications.
7. Install dependencies if needed: `py -3.12 -m pip install -r requirements.txt -r dev-requirements.txt`
8. Run the baseline suite once: `python -m pytest tests/`. Record the pass and fail counts. Failures that exist before you change anything are reported, not fixed.

The main tree has unrelated uncommitted work (`.claude/settings.json`, `tools/book_staging.py`, `tools/book_filer/completion.py` and two test files). Leave it alone. It will not appear in your worktree.

**Worktree safety:** never create `mklink /J` junctions inside the worktree to reach `archive/`, `output/`, `inbox/`, `processing/` or the library. A recursive cleanup of the worktree follows junctions and wipes their targets; that has happened in this repo. Nothing in Units 1 to 8 needs those folders, because every test builds its own fake tree under `tmp_path`.

Do not proceed to Phase 1 until all checks pass.

---

## Context

Read the full implementation plan at: `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md`. It is authoritative for each unit's files, approach, test scenarios and verification. Read the origin requirements document for what the R-numbers mean. This section holds what shaped the plan and is easy to miss from the unit list.

**Design decisions made during planning (all confirmed by Joe, 2026-12-09):**
- **The answer key is written before the model runs, and the design is frozen before the key is written.** The CLI enforces the order: `freeze` refuses once any key-row packet exists, `key packets` refuses before the freeze, `run` refuses without a sealed key.
- **The sealed key decides.** Amendments made after scoring are stored separately and reported as an upper bound. They never feed a decision.
- **The model carries the burden of proof.** An unclear result means "do not show suggestions".
- **Each source is judged alone.** The review pile and Downloads are never pooled.
- **Privacy clearing is row by row.** A blank row is private. There is no way to clear the whole sample at once, and the local pattern check can only make a row private.
- **No second read, no second model, no comparison with the keyword classifier.** One prompt, one build.
- **A self-contained local-only client.** It reads no environment variable, ignores proxy settings, refuses redirects, accepts `localhost`, `127.0.0.1` and `::1` only, and does not import `tools/llm_providers`.
- **Every completed answer is stored once and never asked again**, including invalid ones. Asking again on a server that does not repeat itself would be picking the best of several tries.
- **The harness prints counts and row ids only.** File names, titles, quotes and error text never reach the console.

**Options considered and rejected:**
- **Calling `text_provider.request_text`.** It resolves its own target from the environment and cannot be pinned, and it carries switches that send text to cloud models.
- **Using `scan._iter_book_files` for the listing.** It has no depth limit and drops hidden, system and dot files without a note. The pilot needs every directory entry accounted for, so `pilot_frame.py` has its own lister.
- **Using `scan._hash_file`.** It returns an empty hash on error, which would merge every unreadable file into one duplicate group. Use `move.sha256_file`, which raises.
- **A later-pages read, a reserve sample drawn in advance, a whole-sample privacy waiver, LAN addresses in the allowlist, a separate phase-state file, and a `feature-manifest.json` entry.** All were in an earlier draft and were removed in review. Do not reintroduce them.
- **Reading MOBI, AZW or AZW3.** They are counted and set aside.

**Hidden constraints and gotchas:**
- **`git check-ignore` gives the wrong answer for a folder that does not exist yet.** With a trailing-slash rule it reports "not ignored" (exit 1). Ask about a path inside the folder. Outside any repository it exits 128. Treat both 1 and 128 as a refusal, and make the checker replaceable in tests (or run `git init` under `tmp_path`).
- **A timeout on `subprocess.run` cannot be trusted to stop a process tree on Windows.** Follow `run_with_tree_kill` in `tools/scan_bench.py` for the stopping technique. Do not copy its secret redaction or its lossy decoding (`errors="replace"`) over book text.
- **A child process's standard output defaults to cp1252 on this machine**, and CJK text raises `UnicodeEncodeError`. The reader's result must come back as UTF-8 JSON, set explicitly.
- **`sanitize_component` turns a slash into " - ".** Two taxonomy subcategories contain a slash: "Genre Fiction (SF / Fantasy / Mystery)" and "Programming & Software (PowerShell / Python / CS)". The card schema keeps the taxonomy's exact names. The mapping from shelf folders back to the taxonomy goes through the sanitised names.
- **The served model sits behind a gateway.** These facts were read from the SecondBrain repository on 2026-12-09 and were not probed live; the Unit 2 smoke test is where they are confirmed.
  - The gateway on port 8000 serves only `/health`, `/v1/models` and `/v1/chat/completions`. It forwards the request body unchanged apart from the model name.
  - Weights identity and context size are on the backend's `/props` (port 8082), with the context size under `default_generation_settings`.
  - Thinking is turned off with a top-level `"chat_template_kwargs": {"enable_thinking": false}`. A `/no_think` marker in the prompt does not work.
  - Statuses: 503 with `Retry-After: 5` while the GPU is leased, restarting or faulted; 504 when the backend takes over 120 seconds; 502 on a backend model mismatch; 400 for an unknown alias.
  - Each response carries `X-SB-Tier`, `X-SB-Selection-Id` and `X-SB-Backend-Model` headers.
- **llama.cpp turns a `json_schema` response format into a grammar,** but a string `pattern` is enforced only when anchored and `strict` is ignored. So validate every answer in code, whatever the server did.
- **The PDF year from `metadata.extract_metadata` is the file's creation date,** not a publication year. It never goes into a prompt.
- **`_make_pdf` in `tests/test_book_filer_metadata.py` builds a PDF with no text layer.** You need a new fixture helper that writes real text (PyMuPDF can).
- **Nothing in the test suite blocks network access.** Every test of the model client must mock HTTP, so that a mistake fails loudly instead of quietly calling out.
- **`tools/hooks/post-edit-test.ps1` ignores `tools/book_filer/**`.** The automatic post-edit test run will not cover your files. Run `python -m pytest tests/` yourself after each change.
- **The canonical projection must not depend on hash order.** Sort explicitly. `scan.main()` already insists on `PYTHONHASHSEED=0` for the same reason.
- **`config/settings.json` is the pipeline configuration,** not `.claude/settings.json`. Add the `library.intake` block additively, with code-supplied defaults, and leave `LibraryConfig` unchanged.
- **No new dependency is expected.** Pinned versions in use: `PyMuPDF==1.27.2.2`, `requests==2.33.0`, `pytest==9.0.2`. If you find you need a new package, stop and report.
- **`master` receives commits from other sessions.** Before the final report, merge or rebase onto the current `origin/master` and run the suite again.

---

## What NOT To Do

### Standing Rules

- **Do not commit code directly to `master`.** All changes in this session go on the Phase 0 branch and land by PR.
- **Do not use `ALLOW_MAIN_COMMIT` or `ALLOW_MAIN_PUSH`.** They exist for human emergency override only.
- **If any guard or hook fires, stop and report.** Do not retry with bypass flags, do not treat the block as a false positive, and do not look for another command that gets around it. Report the exact message and wait.
- **Ambiguous phrasing is not authorization to bypass.** "Ship it" or "go ahead" never authorizes skipping the worktree or PR workflow. A bypass needs an explicit instruction that names the rule.
- **Never `--no-verify`, never skip signing, never force-push** without an explicit instruction naming that bypass.
- **Run the test suite after every code change.** If a test fails, stop and diagnose before attempting another fix. Never report "no regression" without having run the suite.

### Session-Specific Prohibitions

- **Do not run any harness command against real folders.** That means no `draw`, `trial`, `run` or anything else pointed at the library (`F:\Books`), the Downloads folder or `archive/`. Joe has to give an explicit go-ahead before any real file is read, and he has not. Tests use fake trees under `tmp_path` only.
- **Do not open, list or read anything under the library or Downloads,** not even to check a path or count files. Those folders hold personal documents, and this session's console output goes into a cloud transcript.
- **Do not put real file names, titles or text in tests, fixtures, commit messages or reports.** Use invented names and sentinel strings.
- **The only live network call allowed is the Unit 2 smoke test,** which sends synthetic text to the loopback gateway. If the gateway answers 503 or is down, record "smoke not run" with the status and move on. Do not wait for it and do not start or restart anything in the model stack.
- **Do not build Unit 9.** Do not create `preregistration.md` or `summary.md`; the harness renders those during the real run.
- **Do not modify** `tools/llm_providers/text_provider.py`, `tools/book_filer/classify.py`, `tools/book_filer/inbox.py`, `tools/book_filer/scan.py`, any conversion-pipeline file, `feature-manifest.json` or `.claude/settings.json`.
- **Do not edit anything in the SecondBrain repository.** The new dependency on its gateway is reported, not registered, by this session (see Cross-Project Coordination).
- **Do not weaken or drop a test scenario to get to green.** If a scenario in the plan cannot be met, stop and report it with the reason. A sharp account of what does not work is more useful than a passing test that proves less.

---

## Phase 1 -- Audit (READ-ONLY, STOP FOR REVIEW)

Confirm the plan against the actual code before writing anything.

1. **Ticket state.** Read EB-366's latest comments (try the Atlassian MCP once; if it is unavailable, use the Jira REST API with the `JIRA_EMAIL` and `JIRA_API_TOKEN` environment variables, never printing the token). Run `git log --oneline --all | Select-String EB-366`. Say whether the ticket is still live, has been pivoted, or has already shipped.
2. Read the plan and the origin requirements document in full.
3. Confirm the import surface exists under the names the plan uses:
   - `manifest.canonical_projection`, `manifest.manifest_digest`
   - `scan._atomic_write_text`, `scan.BOOK_EXTS`
   - `move.sha256_file`
   - `reparse.has_reparse_in_ancestry`
   - `pathsafe.sanitize_component`, `pathsafe.build_base_name`, `pathsafe.compute_shelf_path`
   - `taxonomy.load_taxonomy` (with `.sections` and `.version`)
   - `config.load_library_config`, `config.LibraryConfig`
   - `metadata.extract_metadata`, `metadata._extract_epub`, and the plausible-year bounds
   - `fragments.detect_fragment_sets`
   - `calibration.SpotCheck`, `calibration.evaluate_calibration`
   - In `tools/scan_bench.py`: `ExitCode`, `_ExitCodeParser`, `make_run_id`, `_write_json`, `run_with_tree_kill`
   - In `tools/llm_providers/local_provider.py`: `_probe_local_server` (read it as a pattern; do not import it)
4. Count the section-and-subcategory pairs in `config/books-taxonomy.json`. The plan says 56, with two names containing a slash. Report any difference.
5. Confirm `config/settings.json` has a `library` block with no `intake` key, and that `.gitignore` does not already cover `data/book_intake/`.
6. Confirm PyMuPDF at the pinned version can write a PDF with a text layer, for fixtures.
7. Report the baseline suite result from Phase 0.

**Success criteria:**
- Every import target is confirmed or its drift is named.
- The taxonomy count, the settings block and the ignore file are confirmed.
- The ticket is confirmed live.

**STOP.** Report findings and any drift from the plan before proceeding.

---

## Phases 2 to 9 -- one per unit, test-first

For each unit: write the failing tests from the plan's scenario list first, then the code, then run the full suite. Commit each unit separately on the branch once its tests are green. The plan's "Test scenarios" and "Verification" for the unit are the definition of done; the notes below only add emphasis.

### Phase 2 -- Unit 1: Bounded text reader (`textprobe.py`)

The time-limit test needs a real child process that sleeps past the limit. A faked timeout would pass against a design that leaves the child running.

**Success criteria:** every fixture ends as readable, unreadable (with a reason) or unsupported; no test leaves a process or a file behind; CJK text survives the child unchanged.

### Phase 3 -- Unit 2: Local-only model client (`local_model.py`, settings)

Finish with the one live smoke test, using synthetic text only. Report what it showed for each of: schema-constrained output honoured; thinking off; which identity fields the backend exposes; the three response headers.

**Success criteria:** the suite shows no setting, environment variable or redirect that moves a request off loopback; all eight hostile host forms in the plan fail at settings load with zero HTTP calls.

### Phase 4 -- Unit 3: Identity card (`card.py`)

Grounding is the part most likely to be subtly wrong. Implement the per-field matching rules exactly as the plan states them, including the one known wrong removal (a two-word title whose lines appear in reverse order).

**Success criteria:** no input produces a card value outside the schema, a name containing a path separator, or a filled field the text does not support.

### Phase 5 -- Unit 4: Answer cache (`cardstore.py`, `.gitignore`)

**Success criteria:** a rerun over an unchanged cache reproduces the projection byte for byte; a second write to a key is refused; nothing can be written under a root that git would track.

**STOP.** Report on Units 1 to 4, including the smoke test result and the answers it gave to the plan's "Deferred to Implementation" questions.

### Phase 6 -- Unit 5: Frame, draw and privacy pre-screen (`pilot_frame.py`, CLI)

**Success criteria:** on a fake tree, every directory entry has exactly one frame state and the counts sum to the listing; the same seed reproduces the draw; console output contains no sentinel string taken from a file name, including when an exception is forced.

### Phase 7 -- Unit 6: Design freeze and answer key (`pilot_key.py`, labelling guide)

**Success criteria:** the ordering refusals work in both directions (`freeze` after packets, packets before `freeze`); `key seal` refuses while any key row lacks truth; an edit after the seal becomes an amendment and leaves the sealed digest unchanged.

**STOP.** Report on Units 5 and 6.

### Phase 8 -- Unit 7: Trial, run and repeat check (CLI)

Use a fake model client over the Unit 5 fake tree.

**Success criteria:** the run accounts for every row, can be stopped and resumed without repeating finished rows, changes no source file (bytes and modification times), and replays byte for byte.

### Phase 9 -- Unit 8: Scoring and report (`pilot_score.py`)

The decision tests are the heart of the pilot. With thresholds of 70% and a lower bound of 55%: 22 of 30 right gives "show"; 21 of 30 gives "do not show" with a further draw allowed; 15 of 30 gives "do not show" with no further draw. Thresholds are read from the design freeze, never from code defaults.

**Success criteria:** every sampled row appears in exactly one bucket of every table; each decision comes out both ways on fixtures; the tracked summary contains no text taken from a file.

**STOP.** Report on Units 7 and 8.

---

## Pre-Flight Environment Checks

- Python 3.12 (`py -3.12`), PowerShell 7 (`pwsh`), and `tools/book_filer` importable with `tools/` on the path.
- For the Unit 2 smoke test only: the gateway at `http://localhost:8000/v1` answering for the alias `sb-chat` on the flash tier, and the backend's `/props` on port 8082.

## Rollback Procedures

Everything in this session is new files plus additive edits (one settings block, one ignore line, one settings loader). To roll back, close the PR and delete the branch. No library, Downloads or archive data is read or changed.

## Cross-Project Coordination

- **Affected projects:** EbookAutomation (all code). SecondBrain is a read-only upstream.
- **Shared interface touched:** the `sb-chat` gateway (port 8000) and the flash backend's `/props` (port 8082). The book filer becomes a client of both.
- **Coordination needed:** include the line `NEW DEPENDENCY: EbookAutomation book intake → SecondBrain sb-chat gateway and flash backend /props` in the final report. Joe records it in the dependency registry from a SecondBrain session, because the vault's auto-sync can revert edits made from elsewhere.

## Smoke Test

- The Unit 2 live call: one schema-valid answer and a known identity from synthetic text, or a recorded reason why not.
- One end-to-end pass on the fake tree once Unit 8 is in: draw, pre-screen, freeze, key, run, repeat check, replay and score, with every count reconciling.

---

## Phase 10 -- Verification

### Per-file verification
- **Static:**
  - No new module imports `tools/llm_providers`.
  - `local_model.py` reads no environment variable.
  - `git diff --stat origin/master` shows no change to `scan.py`, `classify.py`, `inbox.py`, `text_provider.py` or `feature-manifest.json`.
  - The plan's file list for each unit matches what the branch contains.
- **Runtime:**
  - `python -m pytest tests/` is green, or every failure is shown to be one of the baseline failures from Phase 0.
  - `powershell -File tools\verify-manifest.ps1 -Verbose` passes. If it needs the new settings keys registered, report that instead of editing the manifest.
  - `python tools/test_pipeline.py` is not run: this work touches no conversion-pipeline file, and that suite needs `archive/` data that exists only in the main tree. Say so in the report instead of claiming "no regression" for it.

---

## Phase 11 -- Commit and Push

One commit per unit, made as each unit goes green, using the `safe-commit` skill. Message form: `feat(EB-366): Unit N — <what it adds>`.

At the end:

1. Merge or rebase onto the current `origin/master` and run the suite again.
2. Push: `git push -u origin worktree/EB-366-intake-pilot`. If the push is refused with a 403, the cause in this repo is an active `GITHUB_TOKEN` environment variable holding a token without push rights; clear it for that one process and retry.
3. **STOP before opening the PR.** The main session holds merge authority.

---

## Verification Checklist

- [ ] The branch was created with `git worktree add` from `origin/master`, and all work happened in the worktree
- [ ] No commits were made to `master`; no bypass variables, `--no-verify` or force-push were used
- [ ] The Phase 1 audit was completed before any file was created
- [ ] No harness command was run against the library, Downloads or `archive/`
- [ ] The only live network call was the Unit 2 smoke test with synthetic text
- [ ] Unit 9 was not built; `feature-manifest.json`, `scan.py`, `classify.py`, `inbox.py` and `text_provider.py` are unchanged
- [ ] No test scenario from the plan was dropped or weakened without being reported
- [ ] `python -m pytest tests/` was run after the last change, and the result is in the report
- [ ] The branch is pushed and the PR is NOT yet opened

---

## Report Structure

At each STOP gate, report back with:
1. **Findings** -- What was discovered or changed
2. **Assumptions changed** -- Anything that contradicts the plan or this prompt
3. **Options** -- If a decision point was reached, what the alternatives are
4. **Recommendation** -- Your recommended path, with rationale

At final completion, also include:
5. **Commit hashes** -- For each commit made
6. **Out-of-scope findings** -- Anything that warrants a follow-up ticket
7. **Answers to the plan's "Deferred to Implementation" questions** -- What the smoke test and the build showed for each
8. **What was not verified** -- Anything you could not run or check, stated plainly

---

## Invocation

```
claude --model sonnet "[EB-366] Build Units 1-8 of the Stage 0 intake pilot (card core and pilot harness) -- Read prompts/EB-366-intake-pilot.md and follow the instructions"
```
