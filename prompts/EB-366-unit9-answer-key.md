# [EB-366] Unit 9, answer-key session: enter Joe's 16 private labels, seal the key, purge, then the run
# DONE 2026-12-11. The key is sealed and the run is started. Use `prompts/EB-366-unit9-run-and-report.md`.
# What follows is kept as the record of what this session was asked to do; its "where things stand" is out of date.
# Model: SONNET
# Justification: The reader pass is done and checked. What is left is entering Joe's sheet through the harness, sealing, purging and starting the run he has already approved: careful execution with fixed commands, no design.

## Tickets

- **Primary:** EB-366 — Model-assisted book intake. This session finishes Unit 9, steps 7 and 8, then steps 10 and 11 on Joe's go given in advance.
- **Relates to:** EB-354 (epic). INFRA-645 is the paid routing override found on 2026-12-11; it is not this work.

## Plan

Read Unit 9 of `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md` first: steps 2, 4 and 6 to 9, and every note under them. Step 7 records the reader pass in full. The plan is the source of truth. This file says where things stand and what order to work in.

## Where things stand (end of 2026-12-11)

- **Design:** frozen. Digest begins `4018c3f78668`. Prompt `intake-card-v2`, scoring `pilot-score-v4`. Packets exist, so it cannot be frozen again.
- **Draw:** made 2026-12-10, manifest digest `d6352dc1a18e`, 121 key rows. A Gate B go after 2026-12-24 re-hashes and re-probes; the sample is not re-drawn.
- **Pre-screen:** closed. 117 cleared, 19 private (18 of them key rows). Joe waived his second look. The packet pattern check sent 11 rows back to private and a reader flagged 2 more as personal documents.
- **Key:** 103 packets. 105 records in the key, none referred any more. All 15 blind labels are in. Not sealed.
- **Filled on Joe's word** ("fill the sheets with your recommendations and then proceed"): 38 of the 54 lines of `joe_key_sheet.csv`, entered as 40 records. The blind labels are a second reader's, not Joe's. `data/batch_reports/eb366-intake-pilot/deviations.md` says what that means; the final report must carry it.
- **Waiting for Joe:** 16 private rows no reader has seen. He labels them himself (his answer, 2026-12-11).
- **Gate B:** Joe gave the go in advance, for once the key is sealed, on three conditions: the seal's key check passes, the preflight is ok on the same build, and the pilot code is unchanged since the freeze.
- **Build:** flash tier, fingerprint began `774b2bad9d1d` on 2026-12-11.
- **Jira:** EB-366 is still To Do. Nobody has touched it.

## What Joe does first

He fills in `data/book_intake/joe_private_rows.csv` (16 lines) and saves it as CSV under the same name. Each line needs `kind` and `name_quality`, and `best_shelf` when the kind is library material. `joe_key_sheet_README.txt` beside it explains each column; `joe_shelf_codes.txt` gives a short code for every shelf. Do not import before he says the sheet is ready. He may hand it back in parts; blank lines are skipped.

Do not open or print either sheet. They hold file paths of private rows. Do not offer to have a reader open these 16 rows: Joe was asked and chose to label them himself.

## Do, in this order

1. **State check.** Fetch and compare with `origin/master`. Work from the main working tree. Do not stage, stash, revert or reformat anything that is not this session's own work.
2. **Preflight and status.** `python tools/book_intake_pilot.py preflight` must print `ok` on tier `flash`. `status` must show the design frozen with the digest above, `truth rows=105`, `key unsealed`. If `git log` shows a change to `tools/book_filer/`, `tools/book_intake_pilot.py` or `config/books-taxonomy.json` after `1237e2f`, stop and tell Joe.
3. **Import Joe's sheet.** The helper scripts are in `data/book_intake/session_tools/` (not tracked; they print row ids and error codes only).
   - `python data/book_intake/session_tools/import_joe_sheet.py --sheet data/book_intake/joe_private_rows.csv --dry-run` first. It names each line it cannot read by row id and error code. Tell Joe which rows to fix; do not guess a value.
   - Then the same command without `--dry-run`. It enters the lines with `key truth --by joe` and ends with the rows still owed a truth. That list must be empty before the seal.
4. **Before the seal, print the blind check two ways:** `python data/book_intake/session_tools/blind_agreement.py`. On 2026-12-11 it gave 11 of 12 on the rows the first reader had a firm record for, and 14 of 15 as the seal counts.
5. **Seal.** `python tools/book_intake_pilot.py key seal`. It needs at least 13 of 15 blind labels to agree. If fewer agree, the key check has failed: stop and tell Joe; do not relabel anything to pass it. Commit and push the `preregistration.md` it renders with the key digest.
6. **Purge.** `python tools/book_intake_pilot.py key purge`. Then delete `data/book_intake/reader_batches/`, `joe_key_sheet.csv`, its `.before_fill` copy and `joe_private_rows.csv`: they hold titles and paths and nothing needs them after the seal. Look before deleting; delete nothing outside the working root.
7. **Record** each step in the plan as counts and dates, commit to `master`, push.
8. **Gate B and the run.** Joe's go is on record (above). Check its three conditions, then follow Unit 9 steps 10 and 11 of the plan: `run --design-digest <the frozen digest>`, the repeat check, the replay, `score`. If a condition fails, do not run; tell Joe. Stop before any decision the report asks of Joe (step 12), and make sure the report says what `deviations.md` says about the blind labels.

## Do not

- Open, list or read anything under the library root or the Downloads folder, except through the harness commands.
- Open or print `data/book_intake/prescreen_sheet.csv`, its copy as drawn, `joe_key_sheet.csv` or `joe_private_rows.csv`. List or print `data/book_intake/trial/canaries/` or `data/book_intake/trial/inputs.json`.
- Change a label to make the blind check pass, or describe the blind check as Joe's. It is one reader's agreement with another.
- Run `run`, `repeat-check` or `score` on pilot rows before the key is sealed and all three conditions of Joe's go hold.
- Start any tool, provider or subagent that makes a call with an API key. Joe's rule: no automation may make Claude API calls that add charges.
- Let a reader or any other session see a private row, or a card the local model wrote.
- Merge or pull a change to `tools/book_filer/`, `tools/book_intake_pilot.py` or `config/books-taxonomy.json` before the seal without telling Joe.
- Move, rename or delete anything in the library or in Downloads.
- Put a real file name, title or passage of text in a commit, the plan, a report or the chat.
- Edit anything in the SecondBrain or ClaudeInfra repositories.
- Create a junction inside a worktree.
- Transition or edit EB-366 in Jira without Joe's word.

## Invocation

```
claude --model sonnet "[EB-366] Unit 9: enter Joe's 16 private labels, seal the answer key, start the approved run -- Read prompts/EB-366-unit9-answer-key.md and follow the instructions"
```
