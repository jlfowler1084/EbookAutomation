# DONE 2026-12-11. The pilot is scored and Joe's decisions are on record (Unit 9, step 12 of the plan). Next is Stage 1 planning.

# [EB-366] Unit 9, run session: finish the run, the repeat check, the replay, the score and the report
# Model: SONNET
# Justification: The key is sealed and the run is started. What is left is fixed commands, a careful read of the numbers and a plain report: no design.

## Tickets

- **Primary:** EB-366 — Model-assisted book intake. This session finishes Unit 9, steps 10 to 12.
- **Relates to:** EB-354 (epic). INFRA-645 is the paid routing override found on 2026-12-11; it is not this work.

## Plan

Read Unit 9 of `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md` first: steps 7 to 12 and every note under them, then Unit 7 (the run) and Unit 8 (the score). Read `data/batch_reports/eb366-intake-pilot/deviations.md` in full: it says what the answer key is and is not. The plan is the source of truth. This file says where things stand and what order to work in.

## Where things stand (2026-12-11)

- **Design:** frozen. Digest `4018c3f78668e9754467818b780ae45e0bdbba5925f8f573caa23bf5a40c8c65`. Prompt `intake-card-v2`, scoring `pilot-score-v4`.
- **Key:** sealed, digest begins `2a6b14f366b5`, 121 rows, no amendment. Blind agree 14 of 15, key check passed. Packets, the trial folder and the readers' working folder are gone.
- **Who labelled what:** 79 rows a Claude reader, 1 row a second reader, 41 rows the session on Joe's instruction. All 35 non-library rows are the session's call. The blind labels are a second reader's, not Joe's. `deviations.md` has the detail.
- **Gate B:** Joe gave the go in advance; its three conditions were checked and held.
- **Run:** done 2026-12-11 on build `774b2bad9d1d` (flash tier), 338 rows, none invalid. Repeat check 0 of 20 differing, replay identical, final re-hash 601 of 601.
- **Score:** done and committed (`a144b0a`). Both sources "show"; no skim class; opaque-named files not covered. The numbers and the rule behind each decision are under steps 11 and 12 of Unit 9.
- **All eight steps below are done.** Joe gave his decisions on 2026-12-11: plan Stage 1 on "show" for both sources, keep the 10% tolerable misfile rate, and show file facts only for opaque-named files. He asked the session to decide the 20 shelved disagreements. It chose the model's shelf on 15 and the present shelf on 5, from filtered word lists with 10 hidden controls (10 of 10 right). The choices are in `adjudication_session_choices.json` in the run folder; the `joe_choice` column of `adjudication_sheet.csv` is still blank. That sheet holds an item number and two shelves a line, and no title.
- **Joe's sheets:** `data/book_intake/joe_key_sheet.csv` and `joe_private_rows.csv` hold the labels the session filled in. They stay so Joe can go over them. Do not open or print them.
- **Jira:** EB-366 is still To Do. Nobody has touched it.

## Do, in this order

1. **State check.** Fetch and compare with `origin/master`. Work from the main working tree. Do not stage, stash, revert or reformat anything that is not this session's own work.
2. **Is the run finished?** `python tools/book_intake_pilot.py status`. If the run stopped because the server stopped answering, start it again with the same command: it asks only the rows that have no answer yet.
   `python tools/book_intake_pilot.py run --design-digest <the digest above>`
   A run that fails loudly is void: do not score it; tell Joe and follow Unit 7.
3. **Repeat check:** `python tools/book_intake_pilot.py repeat-check --design-digest <digest>`. Report the rows that differ, by row id and field.
4. **Replay:** `python tools/book_intake_pilot.py run --design-digest <digest> --replay`. It must say `identical=yes`.
5. **Final re-hash:** `python data/book_intake/session_tools/final_rehash.py`. Every file must still have the hash of the draw.
6. **Score:** `python tools/book_intake_pilot.py score --design-digest <digest>`. It writes `summary.md` into the tracked report folder and the full report, with file names, into the run folder. Do not paste the full report anywhere.
7. **Report (step 12).** Commit and push `summary.md`. In the plan, record each number the decisions rest on, the rule that produced each decision, and the three things `deviations.md` says a reader of the numbers must know: the blind check is one reader against another, the kind of 41 key rows is the session's call, and 16 rows were labelled without anyone reading them. State how each decision would move if the 15 study guides were library material.
8. **Stop before any decision the report asks of Joe.** Give him the decisions as the report states them, with a recommendation for each.

## Do not

- Open, list or read anything under the library root or the Downloads folder, except through the harness commands and `final_rehash.py`.
- Open or print `data/book_intake/prescreen_sheet.csv`, its copy as drawn, `joe_key_sheet.csv` or `joe_private_rows.csv`.
- Change the key. After the seal an edit is an amendment: it needs Joe's word and a reason, it is reported only as an upper bound, and it never changes a decision.
- Describe the blind check as Joe's, or as a person's check of the reader.
- Start any tool, provider or subagent that makes a call with an API key. Joe's rule: no automation may make Claude API calls that add charges.
- Let a Claude session read a private row's text, or paste a card the local model wrote for a private row.
- Change `tools/book_filer/`, `tools/book_intake_pilot.py` or `config/books-taxonomy.json` before the score is committed. If the design must change after results are seen, step 13 of the plan applies.
- Move, rename or delete anything in the library or in Downloads.
- Put a real file name, title or passage of text in a commit, the plan, a report or the chat.
- Edit anything in the SecondBrain or ClaudeInfra repositories.
- Create a junction inside a worktree.
- Transition or edit EB-366 in Jira without Joe's word.

## Invocation

```
claude --model sonnet "[EB-366] Unit 9: finish the pilot run, score it and report -- Read prompts/EB-366-unit9-run-and-report.md and follow the instructions"
```
