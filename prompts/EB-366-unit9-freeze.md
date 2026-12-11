# EB-366 — Unit 9, freeze session: merge the prompt, freeze the design, start the answer key
# Model: OPUS
# Justification: The freeze fixes the design before any key row is read and cannot be redone on this sample. Three of its inputs are Joe's decisions, and one of them (who writes the key) may change the plan. Judgment matters more than speed.

> **Done 2026-12-11.** #241 is merged and the design is frozen (the freeze that stands begins `4018c3f78668`; an earlier one the same day began `025bf4c6ea3e`). Do not run this prompt again. The next session is `prompts/EB-366-unit9-answer-key.md`. One correction to the line above: the harness accepts a new freeze until the first key-row packet is written.

## Tickets

- **Primary:** EB-366 — Model-assisted book intake. This session runs Unit 9, steps 5 (close), 6 and the start of 7.
- **Relates to:** EB-354 (epic). EB-400 is the two stale tests that fail on `master`; they are not this work.

## Plan

Read Unit 9 of `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md` first: steps 4 to 9 and every note under them. The plan is the source of truth. This file says where things stand and what order to work in.

## Where things stand (2026-12-11)

- **Draw:** made 2026-12-10, manifest digest `d6352dc1a18e`. A Gate B go after 2026-12-24 re-hashes and re-probes; the sample is not re-drawn.
- **Pre-screen:** imported. 130 rows cleared on Joe's word, 6 private and pending (the rows the name check pre-marked: 3 pilot, 2 key, 1 development). The pre-screen is open until the first key-row packet is written.
- **Prompt shaping:** one rewording, in pull request #241 (`intake-card-v2`). Not merged. Results are in the plan under step 5.
- **Build:** flash tier, fingerprint began `774b2bad9d1d` on 2026-12-11.
- **Jira:** EB-366 is still To Do. Nobody has touched it.

## Joe's answers this session needs

Ask for any of these the conversation has not recorded. Do not assume one.

1. **Merge #241?** It changes model output, so it needs his word.
2. **Translator or editor as author.** Recommended: a card is wrong on author when it names only the translator or editor and the book has an author of its own; an editor is accepted where there is no single author.
3. **The 6 pre-marked rows.** Clear them as well, or leave them private. A private key row needs Joe's kind, and a shelf if it is library material.
4. **Who writes the answer key.** Joe's rule (2026-12-11): no automation may make Claude API calls that add charges. The second reader in the plan is a Claude session. The choices are in the plan under step 7. A different local model as reader is a plan change, made and reviewed before the freeze.

One more thing Joe was told on 2026-12-11: a cleared development row turned out to be a personal document with contact details. The 69 cleared Downloads key rows are where more such files are likeliest. If a Claude session is to read packets, ask him whether he wants to mark any of those rows private first.

## Do, in this order

1. **State check.** Fetch and compare with `origin/master`. Work from the main working tree. It holds Joe's own uncommitted work (`.claude/settings.json`, `.gitignore`, `QWEN.md`, `config/settings.json`, `module/EbookAutomation.psd1`, `module/EbookAutomation.psm1`, and untracked staging files). Do not stage, stash, revert or reformat any of it.
2. **Preflight.** `python tools/book_intake_pilot.py preflight` must print `ok` on tier `flash`. A fingerprint that does not begin `774b2bad9d1d` means the served build changed; tell Joe before going on, because the trial results in the plan were made on that build.
3. **Merge #241,** with Joe's word. Then bring the main tree up to date with `git pull --ff-only`, and no `--autostash`: the pull request touches only `tools/book_filer/card.py` and `tests/test_book_filer_card.py`, which Joe's uncommitted work does not, and an autostash on 2026-12-10 rewrote the line endings of `module/EbookAutomation.psm1`.
4. **Re-import the pre-screen** only if Joe changed his answer on a row. He can dictate row ids; do not open or print the sheet.
5. **Record Joe's translator rule** in the plan. If it needs a change to the scoring code, that change is made test-first in a worktree and lands by pull request before the freeze.
6. **Freeze.** `python tools/book_intake_pilot.py freeze --tolerable-misfile-rate 0.10`. The other thresholds default to the numbers Joe kept at Gate A. It renders `data/batch_reports/eb366-intake-pilot/preregistration.md`; commit and push it.
7. **Answer key,** by whichever reader Joe chose. `key` has the subcommands. The pre-screen closes at the first packet.
8. **Record** each step in the plan as counts and dates, commit to `master`, push.

Stop before Gate B. "Frozen + go" is Joe's.

## Do not

- Open, list or read anything under the library root or the Downloads folder, except through the harness commands.
- Open or print `data/book_intake/prescreen_sheet.csv` or its copy as drawn. List or print `data/book_intake/trial/canaries/` or `data/book_intake/trial/inputs.json`.
- Run `run`, `repeat-check` or `score` on pilot rows. They need a sealed key and Gate B.
- Start any tool, provider or subagent fan-out that makes paid model calls. The harness reaches loopback only; keep it that way.
- Move, rename or delete anything in the library or in Downloads.
- Put a real file name, title or passage of text in a commit, the plan, a report or the chat.
- Edit anything in the SecondBrain or ClaudeInfra repositories.
- Create a junction inside a worktree.
- Transition or edit EB-366 in Jira without Joe's word.

## Invocation

```
claude --model opus "[EB-366] Unit 9: merge the prompt, freeze the design, start the answer key -- Read prompts/EB-366-unit9-freeze.md and follow the instructions"
```
