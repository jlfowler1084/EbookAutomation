# [EB-402] Stage 1, Phase 2a: record Joe's decisions, and a rename that cannot overwrite
# Model: SONNET
# Justification: The plan fixes every decision. The work is two test-first units on modules that Phase 1 already shaped.

## Tickets

- **Primary:** EB-402 — review sheet, approval and mover for the library's unsorted files (Stage 1 of EB-366).
- **Relates to:** EB-366 (the pilot, In Progress), EB-354 (epic), EB-380.

## Plan

Read `docs/plans/2026-12-11-001-feat-eb366-stage1-review-approve-move-plan.md` in full before any code. The plan is the source of truth. Joe's go on it is recorded at its top.

This session does **Units 6 and 7 only**:

- **Unit 6** adds `decide` and `approve`. They record decisions. They move nothing.
- **Unit 7** adds a strict mode to `move.py`. Nothing calls it yet.

Units 1 to 5 are on `master` (pull request #244). Units 8 to 11 have their own prompt, `prompts/EB-402-stage1-phase2b-move-undo-check.md`, for after this part has merged.

## Before any code

1. **State check.** Read EB-402's latest comments. Search the git log for `EB-402`. Fetch and compare with `origin/master`. If `intake_decide.py` exists, this work has started: find out how far it got before you write anything.
2. **Worktree.** Branch `feat/EB-402-intake-phase2a`, in `.worktrees/feat-EB-402-intake-phase2a`, made from `origin/master`. Check first that local `master` is not ahead of the remote. No junctions.
3. **Baseline.** Run `python -m pytest tests/` in the worktree and write down what fails. On `master` at 2cc48b7 the result was 2379 passed, 7 skipped, 2 failed. The two failures are EB-400: `test_integration_mapreduce_a2_report_flagged` and `test_build_report_uses_provider_cost`. `test_capture_pipeline_does_not_affect_existing_fields` compares two timestamps and fails now and then; it passes on its own.
4. **Read what Phase 1 built.** `tools/book_filer/intake_state.py` (its docstring is the format of a decision entry, and `row_states` already reads it), `intake_sheet.py` (`read_sheet`, `unimported_rows`, the group codes, the line tokens), `intake_dest.py` (`destination`, with `typed=True` for a name Joe typed), `cli_common.py` (`has_console`), and `tools/book_intake.py` (how a command gets the console test).

## Work

Unit 7 first: it depends on nothing and is small. Then Unit 6. One commit a unit. Run the whole suite after each unit.

Write each test before the code it tests, and watch it fail for the right reason before you write that code. In Phase 1 the one unit whose code came before its tests was the unit where the review found real faults.

What to watch for:

- **Unit 7.** The defaults of `plan_move` and `execute_move` do not change, and the existing tests of `move.py` pass unchanged, the source-inspection test among them. Strict mode is the plain rename and nothing else: no copy, no fallback, no `(2)` suffix. The outcome must tell "destination exists" from "file in use" from any other failure.
- **Unit 6, the record.** What `decide` and `approve` write is what `row_states` reads. Do not change the entry's format without changing the reader and its tests in the same commit. An entry's `folder` and `name` come from `intake_dest.destination`, the same call the sheet makes, so the name recorded is the name the sheet showed.
- **Unit 6, the console.** Both commands refuse before they read anything when standard input or output is not a console. The test is the one in `cli_common`; nothing turns it off. A session cannot run these commands and must not try to: they are Joe's.
- **Unit 6, the rebuild.** A command that has recorded entries and then cannot rebuild the sheet ends with exit 1 and the fixed reason "sheet out of date". The record is complete at that point. It must not roll anything back.
- **Unit 6, the rules for a line.** They are in the plan under Unit 6. Three matter for the real library: a fragment takes only "skip" (57 rows), a copy of a shelved file takes no shelf (19 rows), and a row with no shown shelf needs one typed (23 opaque rows, and others).
- **Both units.** The console shows counts, group names, row ids and reason codes. A file name, a title, a quote or the text of an exception never reaches it. Tests use made-up trees only, with a sentinel in every made-up name and text, and assert that the sentinel is absent from the console, also when an exception is forced.

When both units pass, do a mutation pass before the pull request: remove each guard in turn (the console test, the token check, the code check, the fragment rule, the copy rule, the strict rename) and confirm that a test fails. Add a test for any guard that can be removed with the suite still green. The Phase 1 review found eleven such guards.

## Stop here

- When both units are done and the suite is as green as the baseline: push the branch, open a pull request against `master`, run `ce:review` on it, fix what it finds, and report to Joe. Do not merge without his word.
- Do not run `decide` or `approve` against the real library, and do not ask Joe to as a test. The first real decisions are his, after the merge.

## Do not

- Open, list or read anything under the library root or the Downloads folder. This part's tests need neither.
- Open or print anything under `data/book_intake/`. The review folder there now holds real file names, text from files and the real review sheet.
- Open the tracked report files that hold real file names: `data/batch_reports/book_filer_whatif/`, `data/batch_reports/EB-377-provenance.json`, `data/batch_reports/batch_20260406_*.json`.
- Change the prompt, the card format, the grounding rule, the reader's limits or `config/books-taxonomy.json`. Any of these makes every later card "not measured".
- Change `inbox.py`, `actuate.py`, `journal.py`, `fragments.py` or the default behaviour of `move.py` and `process_rows`.
- Start any tool, provider or subagent that makes a call with an API key. Joe's rule: no automation may make Claude API calls that add charges.
- Put a real file name, title or passage of text in a commit, the plan, a report or the chat.
- Stage, stash, revert or reformat files in the main working tree that are not this session's work.
- Edit anything in the SecondBrain or ClaudeInfra repositories.
- Create a junction inside a worktree.
- Give subagents less than this list. A subagent's prompt carries the same limits.

## Invocation

```
claude --model sonnet "[EB-402] Stage 1 Phase 2a: record decisions, and a rename that cannot overwrite -- Read prompts/EB-402-stage1-phase2a-decisions.md and follow the instructions"
```
