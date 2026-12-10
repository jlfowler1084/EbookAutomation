# EB-366 — Unit 9, Gate A session: canary re-check, Downloads count, then the read-only draw
# Model: OPUS
# Justification: This session operates the pilot on Joe's real library. The draw is recorded once and cannot be redone, the privacy rules are strict, and one step may end in a design decision for Joe. Judgment matters more than speed.

## Tickets

- **Primary:** EB-366 — Model-assisted book intake. This session runs Unit 9, steps 1 (second half), 3 and 4 of the plan.
- **Relates to:** EB-354 (epic). EB-400 is the two stale tests that fail on `master` (`tests/test_fingerprint_detector.py::test_integration_mapreduce_a2_report_flagged`, `tests/test_vision_provider_phase1.py::test_build_report_uses_provider_cost`); they are not this work.

## Plan

Read Unit 9 of `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md` first: steps 1 to 4 and every note under them. The plan is the source of truth. This file says where things stand and what order to work in.

## Where things stand (2026-12-10)

- Units 1 to 8 are merged (#237), with two fixes from the first Unit 9 steps (#239).
- Canary check: first half done, and a wider search in the same session found the private token nowhere. The second half is yours.
- Control books: ten of ten right as shown.
- Gate A: Joe gave the go for the read-only draw, in a new session, after the canary check's second half. He kept the proposed thresholds. The Downloads folder he named is set in `library.intake.download_source` in `config/settings.json`.
- Not given yet: Joe's tolerable misfile rate (my recommendation was 10%; ask him if the conversation has not recorded his number). Gate B.

## Do, in this order

1. **State check.** Fetch and compare with `origin/master`. Run from the main working tree, not a worktree. The main tree holds Joe's own uncommitted work (`.claude/settings.json`, `.gitignore`, `QWEN.md`, `config/settings.json`, `module/EbookAutomation.psd1`, `module/EbookAutomation.psm1`, and untracked staging files). Do not stage, stash, revert or reformat any of it.
2. **Preflight.** `python tools/book_intake_pilot.py preflight` must print `ok` on tier `flash`. On 2026-12-10 the fingerprint began `774b2bad9d1d`. A different one means the served build changed; tell Joe before going on.
3. **Canary check, second half.** Run `data/book_intake/canary_search.py` (its header gives the usage). Working root: `data/book_intake`. Window: the minutes since 2026-12-10 00:00 local time, rounded up, so that it reaches back before the first trial. Targets: the Claude home folder, the Claude temp folder, this repository and its commits, the ClaudeInfra repository and its commits, the SecondBrain vault and its commits, and the model service's log folder.
   - The search must find the cleared token in the first session's transcript. If it does not, the search is broken; fix that before trusting anything else it says.
   - Private hits must be zero everywhere.
   - Tell Joe every place the cleared token turned up other than session transcripts (session notes, distiller output, memory files), and every place session summaries leave this machine.
   - Any private hit: stop. Do not draw. Report the place to Joe.
4. **Count the Downloads folder, numbers only.** For the folder in `library.intake.download_source`, print how many PDF and EPUB files sit at the top level and how many sit below it. Print no names and no paths.
   - The draw reads Downloads at the top level only, and every in-frame Downloads row becomes a key row. The pilot was sized for 77 top-level files.
   - If most files are below the top level, or the total is far above 77, stop and put the choice to Joe (the plan's Gate A notes name both decisions). A change to the lister is made test-first in a worktree and lands by pull request with Joe's word before the draw.
5. **Draw.** Only when steps 3 and 4 are clean: `python tools/book_intake_pilot.py draw`. The defaults are the plan's (seed 366, 50 pilot rows, 15 development rows, 600 s settle window). The draw is recorded once. Report the counts it prints.
6. **Hand Joe the pre-screen sheet.** `draw` writes `data/book_intake/prescreen_sheet.csv`. Joe opens it himself and marks each row cleared or private. Do not open or print the sheet in the session: it holds real file names. When he is done, `python tools/book_intake_pilot.py prescreen` imports it.
7. **Record.** Write the results under Unit 9 steps 1 and 3 in the plan (counts and dates, no file names), commit the plan to `master`, push, and stop for Joe's sitting.

## Do not

- Open, list or read anything under the library root or the Downloads folder in the session, except through the harness commands (they print counts and row ids only) and the count in step 4.
- List or print `data/book_intake/trial/canaries/` or `data/book_intake/trial/inputs.json`. They carry the first check's private token.
- Run `freeze`, `key`, `run`, `repeat-check` or `score` on pilot rows. `freeze` needs Joe's misfile rate; everything after it needs Gate B.
- Move, rename or delete anything in the library or in Downloads.
- Put a real file name, title or passage of text in a commit, the plan, a report or the chat.
- Edit anything in the SecondBrain repository.
- Create a junction inside a worktree.
- Transition or edit EB-366 in Jira without Joe's word.

## Invocation

```
claude --model opus "[EB-366] Unit 9 Gate A: canary re-check, Downloads count, read-only draw -- Read prompts/EB-366-unit9-gate-a.md and follow the instructions"
```
