# [EB-366] Unit 9, answer-key session: enter Joe's labels, seal the key, purge
# Model: SONNET
# Justification: The reader pass is done and checked. What is left is entering Joe's sheet through the harness, sealing and purging: careful execution with fixed commands, no design.

## Tickets

- **Primary:** EB-366 — Model-assisted book intake. This session finishes Unit 9, steps 7 and 8.
- **Relates to:** EB-354 (epic). INFRA-645 is the paid routing override found on 2026-12-11; it is not this work.

## Plan

Read Unit 9 of `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md` first: steps 2, 4 and 6 to 9, and every note under them. Step 7 records the reader pass in full. The plan is the source of truth. This file says where things stand and what order to work in.

## Where things stand (end of 2026-12-11)

- **Design:** frozen. Digest begins `4018c3f78668`. Prompt `intake-card-v2`, scoring `pilot-score-v4`. Packets exist, so it cannot be frozen again.
- **Draw:** made 2026-12-10, manifest digest `d6352dc1a18e`, 121 key rows. A Gate B go after 2026-12-24 re-hashes and re-probes; the sample is not re-drawn.
- **Pre-screen:** closed. 117 cleared, 19 private (18 of them key rows). Joe waived his second look. The packet pattern check sent 11 rows back to private and a reader flagged 2 more as personal documents.
- **Key:** 103 packets. 105 reader records in the key: 80 firm, 25 referred (2 of those are now private). No blind label. Not sealed.
- **Waiting for Joe:** 41 rows need his truth (23 referred, 18 private) and 15 need his blind label (3 of the 15 are among the referred). One more row needs one cell confirmed.
- **Build:** flash tier, fingerprint began `774b2bad9d1d` on 2026-12-11.
- **Jira:** EB-366 is still To Do. Nobody has touched it.

## What Joe does first

He fills in `data/book_intake/joe_key_sheet.csv` (54 lines) and saves it as CSV under the same name. `joe_key_sheet_README.txt` beside it explains each column; `joe_shelf_codes.txt` gives a short code for every shelf. Do not import before he says the sheet is ready. He may hand it back in parts; blank lines are skipped.

Do not open or print the sheet. It holds file paths of private rows.

## Do, in this order

1. **State check.** Fetch and compare with `origin/master`. Work from the main working tree. Do not stage, stash, revert or reformat anything that is not this session's own work.
2. **Preflight and status.** `python tools/book_intake_pilot.py preflight` must print `ok` on tier `flash`. `status` must show the design frozen with the digest above, `truth rows=105`, `key unsealed`. If `git log` shows a change to `tools/book_filer/`, `tools/book_intake_pilot.py` or `config/books-taxonomy.json` after `1237e2f`, stop and tell Joe.
3. **Import Joe's sheet.** The helper scripts are in `data/book_intake/session_tools/` (not tracked; they print row ids and error codes only).
   - `python data/book_intake/session_tools/import_joe_sheet.py --dry-run` first. It names each line it cannot read by row id and error code. Tell Joe which rows to fix; do not guess a value.
   - Then the same command without `--dry-run`. It enters blind lines with `key blind`, and referred and private lines with `key truth --by joe`. It ends with the rows still owed a truth and the blind labels still missing.
4. **Before the seal, report the blind check two ways.** Three blind picks are rows the reader referred; on those the seal compares Joe with Joe. So also count agreement on the 12 picks that have a firm reader record (same kind, Joe's best shelf among the reader's acceptable shelves, same main title). Print counts and row ids only.
5. **Seal.** `python tools/book_intake_pilot.py key seal`. It needs at least 13 of 15 blind labels to agree. If fewer agree, the key check has failed: stop and tell Joe; do not relabel anything to pass it. Commit and push the `preregistration.md` it renders with the key digest.
6. **Purge.** `python tools/book_intake_pilot.py key purge`. Then delete `data/book_intake/reader_batches/` and `joe_key_sheet.csv`: they hold titles and paths and nothing needs them after the seal. Look before deleting; delete nothing outside the working root.
7. **Record** each step in the plan as counts and dates, commit to `master`, push.

Stop before Gate B. "Frozen + go" is Joe's.

## Do not

- Open, list or read anything under the library root or the Downloads folder, except through the harness commands.
- Open or print `data/book_intake/prescreen_sheet.csv`, its copy as drawn, or `joe_key_sheet.csv`. List or print `data/book_intake/trial/canaries/` or `data/book_intake/trial/inputs.json`.
- Tell Joe, or show him, what a reader wrote about a blind row before his blind labels are in.
- Run `run`, `repeat-check` or `score` on pilot rows. They need a sealed key and Gate B.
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
claude --model sonnet "[EB-366] Unit 9: enter Joe's labels and seal the answer key -- Read prompts/EB-366-unit9-answer-key.md and follow the instructions"
```
