# [EB-402] Stage 1, Phase 1 (read-only): rows, cards and the review sheet for the library's unsorted files
# Model: SONNET
# Justification: The plan fixes every decision. The work is five test-first units that follow patterns already in tools/book_filer.

## Tickets

- **Primary:** EB-402 — review sheet, approval and mover for the library's unsorted files (Stage 1 of EB-366).
- **Relates to:** EB-366 (the pilot, In Progress), EB-354 (epic), EB-380 (this work replaces the confirm step of its Phase 2).

## Plan

Read `docs/plans/2026-12-11-001-feat-eb366-stage1-review-approve-move-plan.md` in full before any code. The plan is the source of truth. This file says which part to do and in what order.

This session does **Units 1 to 5 only**. They are read-only: nothing in the library moves, and no command that records a decision exists yet. Units 6 to 13 get their own prompts after this part has merged.

## Before any code

1. **Joe's go.** The plan was written on 2026-12-11 and Joe had not read it when this file was written. It makes several calls on his behalf (they are listed under "Key Technical Decisions"). Look for a note of his go in the plan or on EB-402. If there is none, ask him and wait. If he changed a decision, change the plan first and commit that.
2. **State check.** Read EB-402's latest comments. Search the git log for `EB-402`. Fetch and compare with `origin/master`.
3. **Worktree.** Branch `feat/EB-402-intake-phase1`, in `.worktrees/feat-EB-402-intake-phase1`, made from `origin/master`. Check first that local `master` is not ahead of the remote. No junctions.
4. **Baseline.** Run `python -m pytest tests/` in the worktree and write down what fails. Two unrelated tests fail on `master` (EB-400).

## Work

Units 1 to 5 in order, test-first, one commit a unit. Run the whole suite after each unit, not only the new file.

What to watch for:

- **Unit 1.** The console test asks the operating system for a console mode. `isatty` is wrong on Windows: it is true for the null device. Commands receive the test as an argument; nothing turns it off.
- **Unit 2.** The frozen pilot design must not change. The test that its digest is byte-identical before and after the shared function comes first. The first registry entry is made by `register-build`, run from the worktree with the paths of the frozen design and the scored run folder given as arguments; both are in the main tree's working root. It reads digests and decisions only. Do not open the run folder's `report.md`: it holds file names.
- **Unit 4.** The engine's new argument is optional, and with it left out the output on the existing fixtures is byte-identical. Stage 1 never writes into the pilot's card store.
- **Unit 5.** The destination function is used by the sheet now and by the mover later. Its tests for names that cannot exist on Windows, and for a path that leaves its root, are part of this unit.
- **Every unit.** Tests use made-up trees only (`tests/pilot_fixtures.py`). A sentinel in every made-up name and text must never reach the console, also when an exception is forced.

## Stop here

- When Unit 5 is done and the suite is as green as the baseline: push the branch, open a pull request against `master`, run `ce:review` on it, fix what it finds, and report to Joe. Do not merge without his word.
- Do not run `assess` or `sheet` against the real library in this session. The first real run is Unit 13 of the plan, after the merge, from the main working tree.

## Do not

- Open, list or read anything under the library root or the Downloads folder. Phase 1's tests need neither.
- Open or print anything under `data/book_intake/` except the frozen design file and the digests `register-build` reads.
- Open the tracked report files that hold real file names: `data/batch_reports/book_filer_whatif/`, `data/batch_reports/EB-377-provenance.json`, `data/batch_reports/batch_20260406_*.json`.
- Change the prompt, the card format, the grounding rule, the reader's limits or `config/books-taxonomy.json`. Any of these makes every later card "not measured".
- Change `inbox.py`, `actuate.py`, `journal.py` or the default behaviour of `move.py` and `process_rows`.
- Start any tool, provider or subagent that makes a call with an API key. Joe's rule: no automation may make Claude API calls that add charges. Every model request in the tests goes to the scripted model.
- Put a real file name, title or passage of text in a commit, the plan, a report or the chat.
- Stage, stash, revert or reformat files in the main working tree that are not this session's work.
- Edit anything in the SecondBrain or ClaudeInfra repositories.
- Create a junction inside a worktree.
- Give subagents less than this list. A subagent's prompt carries the same limits.

## Invocation

```
claude --model sonnet "[EB-402] Stage 1 Phase 1: rows, cards and the review sheet, read-only -- Read prompts/EB-402-stage1-phase1-readonly.md and follow the instructions"
```
