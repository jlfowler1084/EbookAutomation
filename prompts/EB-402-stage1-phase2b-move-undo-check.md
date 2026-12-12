# [EB-402] Stage 1, Phase 2b: move approved rows, undo, the mirror gate, and the check after a batch
# Model: SONNET
# Justification: The plan fixes every decision. The work is four test-first units; the hard part is following the plan's order of checks exactly, which the tests pin down.

## Tickets

- **Primary:** EB-402 — review sheet, approval and mover for the library's unsorted files (Stage 1 of EB-366).
- **Relates to:** EB-366 (the pilot, In Progress), EB-354 (epic), EB-380.

## Plan

Read `docs/plans/2026-12-11-001-feat-eb366-stage1-review-approve-move-plan.md` in full before any code. The plan is the source of truth. Joe's go on it is recorded at its top.

This session does **Units 8 to 11 only**: `move`, `undo`, `backup`, `audit` and `report`. This is the code that moves files in Joe's library when he runs it, so the order of checks in the plan is not a suggestion.

It needs Units 6 and 7 on `master` first (`prompts/EB-402-stage1-phase2a-decisions.md`). Units 12 and 13 come after this part has merged.

## Before any code

1. **State check.** Read EB-402's latest comments. Search the git log for `EB-402`. Fetch and compare with `origin/master`. Confirm that `tools/book_filer/intake_decide.py` and the strict mode of `move.py` are on `master`. If they are not, stop and say so.
2. **Worktree.** Branch `feat/EB-402-intake-phase2b`, in `.worktrees/feat-EB-402-intake-phase2b`, made from `origin/master`. Check first that local `master` is not ahead of the remote. No junctions in the worktree.
3. **Baseline.** Run `python -m pytest tests/` in the worktree and write down what fails. Two unrelated tests fail on `master` (EB-400): `test_integration_mapreduce_a2_report_flagged` and `test_build_report_uses_provider_cost`. `test_capture_pipeline_does_not_affect_existing_fields` compares two timestamps and fails now and then; it passes on its own.
4. **Read the patterns the plan names.** `tools/book_filer/actuate.py` (the order of intent, move and commit; the containment check), `inbox.py` (how the sweep makes its lock file), `journal.py`, `backup.py`, `pilot_score.py` (`wilson`), and the junction tests in `tests/test_book_filer_move.py`.

## Work

Units 8, 9, 10, 11 in order, one commit a unit. Run the whole suite after each unit.

Write each test before the code it tests, and watch it fail for the right reason before you write that code.

What to watch for:

- **Unit 8, the order for one row.** The frozen decision is still the row's latest; hash the source and compare; write the intent; rename in strict mode; write the commit. No step moves earlier or later. A resume treats a row as moved only when the destination holds the row's content.
- **Unit 8, nothing is deleted.** `intake_move` has no delete call. `intake_gates` removes one thing: the lock file it wrote itself. `inbox.py` imports no intake module. Each of these has a test that reads the source.
- **Unit 8, the locks.** The mover's own lock is an open file that the operating system holds and drops when the process ends. The sweep's lock file is made with an exclusive create and holds the mover's mark. There is no test of whether a process id is alive, anywhere.
- **Unit 8, kill tests.** The tests that kill a child process between the intent and the rename, and between the rename and the commit, are the proof that a crash loses no file. Do not replace them with mocks.
- **Unit 8, junction tests.** Follow `tests/test_book_filer_move.py`: real junctions only under pytest's temporary folder, pointing only at folders inside it, and the teardown removes the link and nothing else.
- **Unit 9.** Undo checks the content hash at the destination before it moves anything back and again after. A row it cannot put back stays where it is.
- **Unit 10.** The tool copies nothing onto the mirror drive. The gate compares the volume identity the operating system gives, and a per-row hash in the mirror.
- **Unit 11, the check shows text.** `audit` prints the opening of a file's text at Joe's console. It refuses without a console, and a session must never run it against the real library. Its tests use made-up text.
- **Unit 11, the verdict.** The table is in the plan's Key Technical Decisions and the test scenarios give the exact cases (35 with none, 60 with one and 70 with two are "target met").
- **Unit 11, the report.** `report` writes counts only, to `data/batch_reports/eb366-intake-review/`. That folder is tracked. No file name, title, category name or text goes in it.
- **Every unit.** `move`, `undo`, `backup` and `audit` refuse without a console. The console shows counts, row ids and reason codes. Tests use made-up trees only, with a sentinel in every made-up name and text, and assert that the sentinel never reaches the console, also when an exception is forced.

When the four units pass, do a mutation pass before the pull request: remove each gate in turn (the console test, the source hash check, the strict rename, the containment check, the volume check, the mirror check, the lock, the stop on open checks) and confirm that a test fails. Add a test for any gate that can be removed with the suite still green.

## Stop here

- When Unit 11 is done and the suite is as green as the baseline: push the branch, open a pull request against `master`, run `ce:review` on it, fix what it finds, and report to Joe. Do not merge without his word.
- Do not run `move`, `undo`, `backup` or `audit` against the real library. The first real batch is Unit 13 of the plan, run by Joe at a console.

## Do not

- Open, list or read anything under the library root or the Downloads folder. This part's tests need neither.
- Open or print anything under `data/book_intake/`. The review folder there holds real file names, text from files, the real review sheet and Joe's decisions.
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
claude --model sonnet "[EB-402] Stage 1 Phase 2b: move, undo, the mirror gate and the check after a batch -- Read prompts/EB-402-stage1-phase2b-move-undo-check.md and follow the instructions"
```
