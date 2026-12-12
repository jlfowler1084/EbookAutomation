---
title: "feat: EB-366 Stage 1 — review sheet, approval and mover for the library's unsorted files"
type: feat
status: active
date: 2026-12-11
deepened: 2026-12-11
origin: docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md
---

# feat: EB-366 Stage 1 — review sheet, approval and mover for the library's unsorted files

**2026-12-12:** Joe gave his go on this plan as written, before Units 1 to 5 were built.

**2026-12-12, later:** Units 1 to 5 are on `master` (pull request #244). The first real `status` run
gave, in counts:

- 409 rows, all in the review pile (339 PDF, 69 EPUB, 1 AZW3). The inbox is empty.
- The 26 legacy folders hold no book file. 21 are empty and 5 hold 31 files of other formats, so
  there are no legacy rows today. Where this plan speaks of legacy rows, none exists yet.
- Flags: fragment 57, copy of a shelved file 19, same bytes as another unsorted file 80, opaque name
  23, format not read 1.
- The 57 fragment rows are seven sets of PDFs, each an unbroken run of numbers in one folder, with
  files of 0.6 MB or less except one set of three at 3.8 MB each. No set mixes formats. The rule that
  a fragment takes only "skip" stays as written.
- The served build is the one the pilot measured, and the set is registered "show".
- `assess` then ran on the pile: 385 rows to ask, 361 with a card, 23 with no readable text, 1 over
  the reader's limit, none invalid. No card is withheld and none is "not measured".
- `sheet` then gave: 237 rows under the sections, 58 non-library documents, 16 duplicates, 57
  fragments, 24 with no suggestion, 17 unreadable.
- 201 rows can be taken by a group code. 208 need their own decision, more than the "roughly 130"
  this plan expected: 110 have a suggestion and a blocking flag, and 98 have no suggestion (the 57
  fragments, 24 with no suggestion, 17 unreadable). The commonest blocking flags on the 110 are "same
  bytes as another unsorted file" (51 rows), "no author" (32), "author not found in the text" (23)
  and "title not found in the text" (22).

Units 6 to 11 have two handoff prompts: `prompts/EB-402-stage1-phase2a-decisions.md` (Units 6 and 7)
and `prompts/EB-402-stage1-phase2b-move-undo-check.md` (Units 8 to 11).

## Overview

Stage 0 measured the local model on these files and the answer was "show its suggestions"
(`docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md`, Unit 9). Stage 1 builds the part that
changes the library: a review sheet with one row per unsorted file, a way for Joe to approve rows, and a
mover that acts on approved rows only. The ticket is EB-402.

The work lands in three parts:

1. **Read-only (Units 1 to 5).** List the files, make a card for each, write the sheet. Nothing moves.
   This part is useful alone: Joe sees what the model makes of the whole backlog.
2. **Decisions and moves (Units 6 to 11).** Decide, move, undo, the backup check, and a check after
   each batch that gives the misfile rate.
3. **Records and first use (Units 12 and 13).**

Who runs what:

| Command | What it does | Who may run it |
|---|---|---|
| `status`, `assess`, `sheet`, `report` | Count, make cards, write the sheet, write the counts-only report | Joe or a working session. The console shows counts and row ids only |
| `register-build` | Writes a proposed registry entry from a scored pilot run | Joe or a working session. Digests and decisions only |
| `decide`, `approve`, `move`, `undo`, `audit`, `backup` | Record decisions, move files, put them back, check a sample, record the mirror | Joe only, at a console |

## Problem Frame

The library has 409 files in the review pile and 36 in folders that predate the taxonomy, and its inbox
will start to fill once the download stager (EB-401) is run for real. Nothing can move any of them: the
approve-and-move step planned for EB-380 was never built (see origin:
`docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md`).

The pilot settled how the model's output may be used:

- Suggestions are shown for both measured sources. 40 of 42 and 31 of 33 were right as shown, and no
  non-library file was shown as library material.
- No class of rows is safe to skim, so a person looks at every suggestion.
- Files with opaque names were not covered. Joe's decision: they get file facts and no suggestion.
- The tolerable misfile rate stays 10%. The pilot could not confirm it, so Stage 1 must measure it.
- No person checked the pilot's answer key. The first check by a person is the one Stage 1 builds in.

The piles hold personal documents. File text goes to the local model only, a working session never sees
a file name or a quote, and working files stay out of git.

## Requirements Trace

Origin requirements in scope (IDs are the origin's):

- **R7, R10.** Sources are the review pile, the inbox and the legacy top-level folders. A source that
  cannot be listed is an error, never an empty source. (Units 1, 3)
- **R11 to R18.** Cards as Stage 0 built them: grounded fields, fixed format, taxonomy values only,
  local model only, bounded reading, keyed by content, stored locally. (Units 2, 4)
- **R19, R20, R21.** One row per file by content and path; flags; a suggestion is only a suggestion.
  (Units 3, 5)
- **R22, R23.** What approval does for each kind of row. (Units 5, 6, 8)
- **R24.** Rebuilding the sheet gives the same rows and never overwrites a decision. (Units 5, 6)
- **R25.** Approval at a local console only; by section group or named rows; exclusions; corrections.
  The "named rows" are the lines Joe types in. (Unit 6)
- **R26, R27, R29.** Re-hash, junction check and destination check before each move; never overwrite;
  journal; undo; nothing deleted. (Units 7, 8, 9)
- **R30.** The backup check before bulk moves. (Unit 10)
- **R35.** The nightly entry point has no code path to the mover. Kept true by a test. (Unit 8)
- **R36.** The misfile rate comes from a check after the move, apart from approval. (Unit 11)
- **R37.** A changed model's suggestions are not treated as safe to skim. A card from a build that was
  not scored is shown with a flag and is never taken by a section approval. (Units 2, 4, 5) The re-run
  of the answer-key check itself is a separate task (see Deferred to Separate Tasks).

Decisions from the pilot (Joe, 2026-12-11):

- **P1.** Show suggestions. (Unit 5)
- **P2.** A person looks at every suggestion; no row is marked safe to skim. (Units 5, 6, 11)
- **P3.** Opaque-named files get file facts only. (Units 4, 5)
- **P4.** Tolerable misfile rate 10%, judged from the record of checks. (Unit 11)

Constraints carried over:

- **T1.** Test-first. Code lands through a worktree branch and a pull request. Real runs start from the
  main working tree. No junctions.
- **T2.** Nothing in the library changes until a row is approved.
- **T3.** No automation makes a paid model call. Every model request goes to the local endpoint.

Origin requirements not in this stage: R8, R9 and R28 (Downloads and the cross-drive move, Stage 2);
R31 to R34 (the nightly nudge, Stage 3).

## Scope Boundaries

- No Downloads source, no cross-drive move. A destination on another volume is refused.
- No change to the nightly sweep, its proposal queue or its Discord message.
- No reading of MOBI, AZW or AZW3 text. Those files are rows with no suggestion.
- No reading of page images. A scan with no text is "unreadable".
- No taxonomy change. A "no fit" row records the model's suggested category and stops.
- No change to the prompt, the card format, the grounding rule or the reader's limits. Those are what
  the pilot measured.
- No command that re-shelves a book already on a shelf. A misfiled row is fixed by undo, then a new
  decision. Where undo can no longer work, Joe moves the file by hand and the record shows it as
  "moved and no longer at its destination".
- No deletion, and no tidying of folders the moves leave empty.
- No unattended approval of any kind.
- Windows only. The strict rename in Unit 7 relies on it.

### Deferred to Separate Tasks

- **Scoring a changed build against the pilot's key (R37's re-run).** Once Stage 1 has moved the key's
  files, the pilot's `run` cannot find them, and its `score` writes to one fixed folder. A resolver by
  content hash and a per-build report folder are needed. Trigger: the served build changes and Joe
  wants its suggestions taken by section approval again. Until then a new build's cards are shown
  flagged and each needs its own decision.
- **Measuring opaque-named files.** They are never sent to the model in this stage. A small drawn
  sample, labelled the way the pilot's key was, would say whether suggestions can be shown for them.
- **A command that corrects a file already on a shelf.** Wanted only if hand moves become common.
- **Stage 2 (Downloads) and Stage 3 (nightly nudge):** planned after Stage 1 has cleared a first
  section.
- **ClaudeInfra ADR-0045.** It covers the signed-manifest actuator only. This plan adds a local
  decision record (Unit 12). Whether ADR-0045 itself is amended is a ClaudeInfra task.
- **Book-filer tests in CI.** They run locally only, so R35's guard holds only when someone runs the
  suite. A CI job for them is its own task.
- **Real file names in tracked reports.** The June apply reports under
  `data/batch_reports/book_filer_whatif/`, `data/batch_reports/EB-377-provenance.json` and two
  `data/batch_reports/batch_20260406_*.json` files hold real file names. Unit 12 tells sessions not to
  open them. Whether they leave the repository is Joe's call.
- **The adjudication sheet that names no book** (`tools/book_intake_pilot.py`): fixed only if the
  pilot is scored again.

## Context & Research

### Relevant Code and Patterns

All in `tools/book_filer/` unless a path is given.

- **Reused as they are:** `journal.py` readers (`read_records`, `intents_by_seq`, `committed_seqs`),
  `reparse.py`, `pathsafe.py`, `taxonomy.py`, `fragments.py`, `scaffold.py`, `backup.py`,
  `classify.py` (`classify_name` needs only a name and a title), `textprobe.py` (bounded reader, PDF
  and EPUB), `local_model.py` (loopback only, identity probe), `card.py` (prompt, schema, grounding;
  a card keeps the model's unverified values in `raw`), `cardstore.py` (write-once, refuses a root
  that git tracks). From `pilot_frame.py`: the tree scan, the source check that raises `SourceError`,
  `classify_name` (named or opaque) and `row_id_for` (ids with a letter prefix).
- **Reused with one optional argument added:** the run engine `pilot_run.process_rows`. It is not
  bound to the pilot's manifest and already drives trial rows. Its stop on a run of invalid answers
  (`invalid_clause`) counts every answered row in the state folder and needs nearly all of them to be
  invalid, so it cannot fire once a folder holds a few hundred good rows.
- **Changed, with the default left as it is:** `move.py`. `execute_move` checks that the destination
  is free and then calls `os.replace`, which on Windows replaces a file that appears in between.
  `plan_move` defaults to a `(2)` suffix on a collision. Its outcome carries free text only. Unit 7
  adds a strict mode and Stage 1 uses only that.
- **A pattern to copy with care, not to call:** `actuate.py`. Its apply, resume and undo are bound to
  the June signed manifest and to one library root. Its undo walks every intent and writes no record,
  which was safe with one batch and a finalize step and is not safe with batches kept forever.
- **Left alone:** `inbox.py` and `scripts/Invoke-BookFileGuarded.ps1`. A test already forbids move
  calls in `inbox.py`. The sweep's lock is `inbox-sweep.lock` in the sweep's run folder, which defaults
  inside the wrapper to `data/batch_reports/book_inbox_sweep` and is in no settings file. The sweep
  writes no owner into it. The sweep's scheduled call passes no run folder today.
- **What does not exist:** any sheet, approve or audit module; a re-hash before a move; a mover that
  can target the documents folder or `_Duplicates_Pending`; a list of source folders in settings; a
  test for a console; a test that a process is alive.
- **Things that bite:**
  - A stored card records its build and only the prompt version, prompt mode and taxonomy version. It
    does not record the schema, the reader's limits, the grounding version or the request settings,
    and a card's key leaves them out. A card cannot be matched to the measured design from the record
    alone. The pilot binds card to design by folder.
  - The pilot's replay compares every record a build wrote in the pilot's store. One Stage 1 card
    written into that store would make the replay fail for good.
  - The model fingerprint includes the context size and the server build, so a restart can make the
    model "new". It uses the weights file's name, not its content.
  - The design's taxonomy digest is over the raw bytes of `config/books-taxonomy.json`. That file also
    holds the keyword lists and the threshold the nightly sweep reads. Any edit to it, even one the
    model never sees, makes the design a different one.
  - The frozen design file and the scored run folder are in the working root, which git ignores. The
    tracked pilot report holds text only. A relative working root resolves against the code's own
    repository root, so a worktree does not see the main tree's working files.
  - `append_record` writes straight after a torn last line, which makes the next record unreadable and
    the journal corrupt once another line follows.
  - `backup.verify_backup_proof` needs equal file counts in the library and the mirror. It does not
    check that the mirror is on another drive.
  - `pathsafe.compute_shelf_path` always builds `author - title (year)`. It never refuses a long name;
    it shortens the title. It cannot build a fallback name, a typed name, a document's own name or a
    duplicate's relative path.
  - `pathsafe.sanitize_component` covers reserved device names, the colon and both slashes, control
    characters and trailing dots and spaces. It does not remove format characters such as direction
    overrides.
  - `card._suggest_name` falls back to the file's own name only when the title is empty. With no
    author it gives an "Unknown" author. `card._author_sort` and `scan._author_sort` differ on names
    with a comma.
  - `sys.stdin.isatty()` is true on Windows when input comes from the null device.
  - Three collision rules exist today and none is the one R26 asks for.
- **Tests:** `tests/test_book_filer_<module>.py`, with `tests/pilot_fixtures.py` (`make_world`,
  `snapshot`, `SENTINEL`). The scripted model is in `tests/test_book_intake_run.py`. The pattern for a
  real junction under a temporary folder is in `tests/test_book_filer_move.py`. The suite is
  `python -m pytest tests/`. Two unrelated tests fail on `master` (EB-400).
- **Process:** `tools/**`, `tests/**`, `scripts/**` and every file under `config/` except
  `config/settings.json` need a worktree branch. `docs/**`, `prompts/**`, `data/batch_reports/**`,
  `config/settings.json` and `feature-manifest.json` do not.

### Institutional Learnings

- `docs/solutions/eb375-book-filer-actuator-first-apply-2026-06-07.md`: journal before the move; skip
  and log, never overwrite; a containment check on both ends of every row; approval must carry a
  digest of the rows; the backup proof is valid before the first move only; undo follows the file
  system; keep delete verbs away from the library path in commands.
- `docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`: fix the rule
  before the result; run a canary through the real commands; assume a person's check will be handed
  back unless it takes minutes; fill in one line of a sheet before the real run; grounding removed 26
  right values and caught 3 wrong ones.
- `docs/solutions/eb355-book-filer-classification-metadata-accuracy-2026-06-02.md`: names built from
  metadata need the same sanitiser and a bounded year. EB-376 (junk embedded author) is still open.
- `docs/solutions/eb392-phase0-provenance-adaptive-ctx-scan-bench-2026-09-06.md`: write state through
  a temporary file and a rename; exit codes 0, 1, 2, 3 with usage errors as 3; pass paths as
  arguments, never inside a command string.
- `docs/decisions/ADR-EB-181-data-exemption-scope.md`: a tracked file that feeds a gate lands by pull
  request. The registry of measured sets is such a file.

### External References

None. The repository has direct examples of every part.

## Key Technical Decisions

**What is shown**

- **A card is measured, withheld or not measured.** A set is one design surface (prompt, card format,
  reader and grounding versions, limits, request settings, taxonomy) on one served build. A tracked
  registry, `config/book-intake-measured.json`, lists each set scored against the sealed key, with its
  decision for each source the pilot sampled. A card from a set registered "show" is shown. A card
  from a set registered "do not show" is withheld. A card from a set that is not in the registry is
  shown with the flag "not measured" and needs its own decision.
- **Why a card that was not measured is shown at all.** R37 bars treating a new model's suggestions as
  safe to skim. It does not bar showing them. Hiding them would leave new arrivals with nothing after
  any restart that changes the fingerprint, until the deferred re-scoring task is done. A flagged card
  that a section approval never takes is stricter than the origin asks.
- **A card's set is known from where it lies.** `assess` writes cards into a folder named for its set.
  The design surface is computed by one function shared with the pilot's `build_design`, from the
  values in use.
- **Stage 1 has its own card store.** It never writes into the pilot's store, so the pilot's replay
  keeps passing. The cost is asking again about some 50 files the pilot already asked about.
- **A row keeps its card.** `assess` asks only rows that have no card outside a "do not show" set. A
  restart of the model server cannot blank the sheet.
- **By source.** Review-pile rows follow the review pile's decision. Inbox rows are fed from Downloads
  by the stager, so they are shown only when both measured sources' decisions are "show". Legacy
  folders were not sampled: their cards are shown, and every legacy row needs its own decision. The
  inbox rule is an assumption, and it is recorded as one.
- **Opaque-named rows are never sent to the model.** They show file facts only.
- **Values the grounding rule removed are shown in their own columns, never in the suggested name.**
  The suggested name is exactly what the pilot scored.

**How decisions are made**

- **The sheet is a CSV file with three columns for Joe** (decision, shelf, name). Everything else is
  rewritten on each build.
- **Joe's decision cells are never filled in for him.** He asked for sheets that arrive filled with
  recommendations. Here the suggestion columns are the recommendation. A pre-typed "approve" would
  make the import approve rows nobody looked at, which P2 and R21 rule out.
- **One way to do each thing.** A row Joe wants to change, or that needs its own decision, is decided
  by typing in its line and running `decide`. Rows with nothing in the blocking list are approved a
  group at a time by `approve`. There is no approval of single rows by typing ids at a console.
- **What ties a decision to the sheet.** Every line carries a token made from the row's id, its
  content hash and what the line shows. `decide` rejects a line whose token is no longer current.
  `approve` asks for the group's code, which is printed in the sheet's legend and not by the command.
  If any row of the group has changed since that sheet was written, the code does not match and
  nothing is approved.
- **What that does not show.** A token or a code shows that nothing changed since the sheet was
  written. It does not show that a row was read. No tool can show that. The claim about quality rests
  on the check after each batch, not on approval.
- **A decision records the destination.** The route (book, document, duplicate), the shelf, the name
  and the folder are fixed in the decision by one destination function, which the sheet uses too. The
  mover never computes a destination and never changes a name.
- **Every command that writes a decision or moves a file needs a console.** A console means the
  operating system reports a console mode for the handles behind standard input and standard output.
  This stops scheduled jobs, pipes and input from the null device. It is not a control against someone
  with access to the files.

**How files move**

- **The mover is a new module beside `actuate.py`.** It reuses the journal readers, the junction check
  and the naming functions. One journal per batch, in a folder outside the library. A batch is one
  kind of route, and a book batch is one section.
- **A rename that cannot overwrite.** The mover uses a strict mode of `execute_move`: the plain
  rename, which on Windows fails when the destination exists. The existing default stays for the June
  actuator.
- **One unfinished batch at a time.** `move` finishes an interrupted batch before it builds another.
  A resume runs every gate again and reads every row's decision again.
- **One collision rule (R26), applied when the sheet is built.** The destination function is given a
  case-folded listing of the destination folders and the names the other rows will take. When two
  unsorted files would get the same name, both get the migration filer's `[sha xxxxxxxx]` mark. When
  an unsorted file would take a different shelved file's name, the unsorted one gets the mark. A
  shelved file is never renamed. A marked name is shown on the sheet, is flagged, and needs its own
  decision. When the batch is built the recorded destination is checked again; one that is no longer
  free makes the row void. Nothing lands under a name the sheet did not show.
- **Identical bytes at the destination** mean the row is a copy of a shelved file. The row is void and
  comes back flagged as a duplicate.
- **Undo is recorded.** Undo writes its own journal records and an "undone" entry in the decision
  record. An undone row is undecided again. A row can be undone only from the batch that last moved
  it. There is no "finalize" step.
- **One function answers "where is this row now and what was decided".** The sheet, `status`, the
  mover and the report all read it. It reads the decision record and the journals.
- **Same volume only.** The library and the documents folder are on one drive today. Anything else is
  refused with a reason that names Stage 2.

**The gates around a batch**

- **The backup check has two parts.** A bulk batch is more than 10 rows. Before the first bulk batch,
  a pass of the filer's existing whole-library check must be on record (R30). Every bulk batch also
  needs the mirror on another volume and, for every row in it, a file in the mirror at the same
  relative path with the row's content hash. Rows without one are left out and counted. The second
  part still holds after earlier batches; the existing check does not.
- **Small batches need no mirror.** That is for routine arrivals. The tool does not stop a person who
  splits a backlog into batches of ten. `status` and the report show how many rows have moved with no
  mirror copy.
- **The mover takes two locks.** Its own is a lock the operating system holds on an open file and
  drops when the process ends, so there is no stale lock and no test that a process is alive. The
  second is the sweep's lock file, at the path the sweep uses. Move, resume and undo take both. They
  are never held during model calls.

**The quality record**

- **The check is a sample of each book batch, in the console, straight after the move.** It draws from
  the rows approved as shown. Until 30 such rows have been checked, a book batch holds at most 20 rows
  and half of its as-shown rows are drawn. After that, one in five is drawn. A draw is never fewer
  than five rows, or all of them when there are fewer.
- **The check shows the file, not only the tidy new name.** For each drawn row the console shows the
  file's first name, the opening of its text read with the bounded reader, and the new shelf and name.
  It asks two things: is the shelf right, and is the name right. A "no" to either is an error, and
  offers to undo that row at once. An answer given when the text could not be shown is recorded as
  such and kept out of the verdict. This is the one place file text and names appear on a console.
- **The misfile rule is fixed now.** It counts every checked row that was approved as shown, by either
  command. Rows Joe corrected are reported apart. Undo does not reduce it.

  | Checked rows | Result | Verdict |
  |---|---|---|
  | Under 30 | Any | Too few to say |
  | 30 or more | Error rate over 10% | Over target. As-shown approval stops |
  | 30 or more | Upper end of the 95% interval at or under 10% | Target met |
  | 30 or more | Anything else | Not over target, not confirmed |

  "Target met" takes no errors in 35 checked rows, one in 60, or two in 70. With about 70 checks in
  all and the error rate the pilot saw, the likeliest end is "not over target, not confirmed". That is
  an accepted end state, and the report gives the interval.
- **"Over target" stops as-shown approval,** by `approve` and by "approve" typed alone in a line. An
  override is given per command and is recorded with the rate at the time.
- **Checks cannot be put off without limit.** `move` builds no book batch while more than five drawn
  rows are unanswered.
- **Documents batches draw five rows and ask one thing:** is this a document and not a book. Those
  answers are reported apart.
- **The pilot harness is kept,** because the deferred re-scoring task is the pilot's own `run` and
  `score`.

**Threats, and what bounds them**

- **Text in a file written to steer the model.** It can cause a wrong kind, shelf or name for that
  file. It cannot cause a move without approval, a path outside the roots, a lost file or a leak: the
  answer is bound to the fixed format, every name goes through the sanitiser and a containment check
  after the path is joined, the rename cannot overwrite, nothing is deleted, and the model is local.
- **A name that escapes its folder or cannot exist on Windows.** The destination function sanitises
  each part (reserved device names, trailing dots and spaces, the colon, control characters), removes
  format characters such as direction overrides, then resolves the joined path and refuses one outside
  its root. This applies to the author folder, the title, the hash mark, a typed name, a document's
  own name and a duplicate's relative path.
- **A name that plays tricks on a screen or in a spreadsheet.** Control and format characters are
  shown in escaped form wherever a name is written to the sheet or printed at the check. A cell that
  starts with `=`, `+`, `-`, `@`, a tab or a line break is made inert.
- **A session reading names.** Counts-only consoles, proven by sentinel tests and a canary. The
  commands that show names are Joe's, in a window of his own. Row ids are hashes and appear on
  consoles only, never in a tracked file.

## If the owner does the minimum

What the tool enforces, whatever is skipped:

- decisions and moves only at a console;
- journal before each move, a rename that cannot overwrite, containment on both ends, no delete;
- one section in a book batch, and at most 20 rows until 30 as-shown rows have been checked;
- no new book batch while more than five drawn rows are unanswered;
- a byte-for-byte mirror copy of every row in a batch of more than 10 rows;
- no as-shown approval while the verdict is "over target", without a recorded override.

What the runbook asks for and the tool does not check: the rehearsal on a made-up library, the undo
drill, a small first batch chosen by typing, closing the sheet before `decide`, and a copy of the
review folder on the mirror drive.

The least work that clears the as-shown rows: one mirror copy and `backup`; one walk through `approve`
(up to 14 codes); about 20 `move` commands; about 70 check answers. Rows that need their own decision
(roughly 130) stay where they are until Joe types in their lines. The report says which of the asked-for
steps left no record: whether any undo has been run, rows moved with no mirror copy, checks answered
without text, and overrides.

## Open Questions

### Resolved During Planning

- **The row key** (origin, R19 and R24): content hash plus path. The nightly proposal queue is not
  read or written.
- **What the keyword rules are and what they need:** `classify.classify_name`, given the file's name
  and the card's grounded title. No file is parsed. "Agree" is a shelf verdict with the model's
  section and subcategory. "Disagree" is a shelf verdict with any other. A "review" verdict is no
  opinion, whatever section it names.
- **How "same work" is recognised** (R22): the row's grounded first author and title against each
  shelved file's author and title, which are parsed from the shelved file's name by `reparse.py`. Both
  sides go through one normalising function (case-folded, punctuation and spacing collapsed, the parts
  of an author's name put in one order, the year ignored). It sets a flag and changes nothing else, so
  a miss costs nothing but the hint. Embedded metadata is not used.
- **The sheet's format and place, and the commands' shape** (R25): as decided above. The sheet lives
  under the working root, in `data/book_intake/review/`.
- **What counts as a bulk batch** (R30): more than 10 rows.
- **MOBI and AZW text** (R15): not read in this stage. The rows are listed with no suggestion and are
  never sent to the engine.
- **A long name:** a book's name is shortened as the filer does it, shown as it will be on disk, and
  flagged. A typed name over the limit is rejected. A document or a duplicate whose path would be over
  the limit cannot take that route and is flagged.
- **The author folder:** from the card's own author rule, the one the pilot scored names with. For a
  name Joe types, the text before the first " - ". A name with no such part goes to the filer's
  "Unknown" author folder, and the legend says so.
- **How the first registry entry is made:** `register-build` is given the paths of the frozen design
  and the scored run folder as arguments. For Unit 2's pull request it is run from the worktree with
  those paths pointing into the main tree's working root. It reads digests and decisions only.
- **Journal states for a cross-drive move** (R26, R28): Stage 2.
- **Whether Stage 1 changes the frozen pilot design:** no. The design gate compares the manifest
  digest, the version constants, the request settings, the scoring version, the rules, and digests of
  the prompt, schema, limits and taxonomy. No unit changes any of them, and Unit 2 has a test that the
  frozen design's digest is the same before and after.
- **Which ticket:** EB-402, a story under EB-354, related to EB-366 and EB-380. It replaces the
  `confirm.py` step that EB-380 Phase 2 planned.

### Deferred to Implementation

- **How the frozen prompt treats papers (R23).** If it does not send them to the default shelf for
  papers, show the model's shelf as measured and leave the prompt alone.
- **Which call gives a volume's identity.** The device number of the resolved root was distinct for
  two drives on this machine. The constraint: an unreadable or zero value is a refusal.
- **Which call holds the mover's own lock.** The constraint: the operating system drops it when the
  process ends; no process id is tested, and `os.kill` is never used as a probe.
- **The shape of a line token, a shelf code and a group code.** The constraint: a fixed letter first,
  and no form a spreadsheet reads as a number, a date or an exponent.
- **Long paths:** whether the mover adds the long-path prefix. The constraint: a destination over the
  configured limit never reaches the rename.
- **How much opening text the check shows.** About 600 characters to start with.
- **Column order and wording on the sheet,** after Joe has seen a first real one.

## Output Structure

    config/
      book-intake-measured.json        # tracked: the measured sets
    tools/
      book_intake.py                   # the CLI
      book_filer/
        cli_common.py                  # parser, exit codes, counts-only error handler, console test
        intake_registry.py             # is this card measured, withheld or not measured?
        intake_sources.py              # the three kinds of source folder
        intake_rows.py                 # one row per file, with its file facts
        intake_assess.py               # cards for rows
        intake_state.py                # decision record, journals: where a row is now
        intake_dest.py                 # the one destination function
        intake_sheet.py                # the review sheet and its reader
        intake_decide.py               # the sheet import and group approval
        intake_move.py                 # batches, moves, resume, undo
        intake_gates.py                # locks, containment, volume, mirror
        intake_audit.py                # the check after a batch
        intake_report.py               # counts-only report
    tests/
      test_book_filer_intake_<module>.py
      test_book_filer_intake_undo.py
      test_book_intake_cli.py
    docs/
      decisions/ADR-EB-366-approved-row-mover.md
      operations/book-intake-review-runbook.md
    data/batch_reports/eb366-intake-review/   # tracked, counts only
    data/book_intake/review/                  # not tracked: sheet, decisions, batches, journals, cards

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation
> specification. The implementing agent should treat it as context, not code to reproduce.*

### The path of a file

```mermaid
flowchart TB
    L[List the sources: one row per file] --> A[assess: text of named files to the local model, card stored under its set]
    A --> G{Is there a card that may be shown?}
    G -->|yes| S1[Sheet line with the suggestion and its flags]
    G -->|no| S2[Sheet line with file facts only]
    S1 --> D[Joe: type into lines and run decide; approve a group with its code]
    S2 --> D
    D --> B[move: build a batch of one kind, recorded destinations checked and frozen]
    B --> C{Locks free, mirror check, every row inside its roots, one volume}
    C -->|no| X[Refused: nothing moves, rows stay decided]
    C -->|yes| M[Each row: decision still current, re-hash, journal intent, strict rename, journal commit]
    M --> Q[A sample checked at the console against the file's text]
    Q --> R[report: counts by exit route, corrections, misfile verdict]
    M -.-> U[undo: recorded, content checked, row undecided again]
```

### What each kind of row gets

| The row is | On the sheet | Taken by a group approval | What a decision can do |
|---|---|---|---|
| Book, paper or periodical; card from a set registered "show"; named file; review pile or inbox; nothing in the blocking list below | Suggestion | Yes, by its section | Moves to the shelf as `Author - Title (Year)` |
| The same, with something in the blocking list | Suggestion, the flag, and the model's unverified value where there is one | No | "approve" typed in its line moves it under the name shown, or under the shelf and name Joe types |
| "No fit" | Kind and the suggested category | No | Nothing, unless Joe types a shelf |
| Non-library document | Kind only, no quote | By the documents group only | Moves to the documents folder under its own name |
| Byte-identical copy of a shelved file | Flag | By the duplicates group only | Moves to `_Duplicates_Pending`. A typed shelf is refused |
| Same bytes as another unsorted file | Suggestion and a flag | No | As a book. Once one is shelved, the other becomes a copy of a shelved file |
| Same work as a shelved file, different bytes | Suggestion and a flag | No | As a book, when typed |
| Fragment of a split work | Flag | No | Nothing. No decision but "skip" is accepted |
| Opaque-named file | File facts. Never sent to the model | No | Nothing, unless Joe types a shelf |
| Unreadable (no text, over the limit, format not read), invalid answer, not yet assessed, or a card from a "do not show" set | File facts | No | The same |

### What blocks section approval

| Flag | Blocks |
|---|---|
| Title not found in the text (the name falls back to the file's own) | Yes |
| An author not found in the text, or no author (the name would start "Unknown") | Yes |
| Quote not found in the text | Yes |
| Year not found, or not plausible (the name has no year) | No |
| Series not found (the name does not use it) | No |
| The keyword rules disagree with the model | Yes |
| The keyword rules have no opinion | No. Shown, and never counted as agreement |
| Same work as a shelved file; same bytes as another unsorted file | Yes |
| Name in use, so a hash mark was added | Yes |
| Name shortened to fit the path limit | Yes |
| Card from a build that was not measured | Yes |
| Source not measured (a legacy folder) | Yes |
| A decision that a move made void (the reason is shown) | Yes |

The sheet's column for this is headed "needs its own decision". The legend says that every row needs a
look and that "no" means only that a section approval will include the row.

### States of a row and of a batch

A row: `listed` → `assessed` | `unreadable` | `invalid answer` | `not assessed` → `decided` (approve,
skip, document) → `in a batch` → `moved` → `checked` (for sampled rows). From `in a batch` a row can
also come out as:

- **retry:** the file was in use. The decision stands and the next batch takes it.
- **void:** the source changed or is gone, the destination is taken, the shelved twin changed, the
  route changed, or the decision changed. The decision is cancelled, and the row is open again with
  the reason as a flag.

`undo` makes a moved row undecided again, with its history kept. A file whose bytes or path change
outside the tool is a new row; a decision left without a row is an orphan, counted in `status`. A moved
file that is no longer at its destination is counted as such.

A batch: `built` → `running` → `complete` | `interrupted` | `refused`. A refused batch moved nothing
and is dropped; its rows stay decided. An interrupted batch is the only one `move` will touch until it
is complete.

### Unit dependencies

```mermaid
flowchart LR
    U1[1 Settings, sources, CLI] --> U2[2 Measured sets]
    U1 --> U3[3 Rows]
    U2 --> U4[4 Assess]
    U3 --> U4
    U4 --> U5[5 Sheet, destinations, decision record]
    U5 --> U6[6 Decisions]
    U6 --> U8[8 Batches, the move, the locks]
    U7[7 Strict rename] --> U8
    U8 --> U9[9 Undo]
    U8 --> U10[10 Mirror gate]
    U9 --> U11[11 Check and report]
    U10 --> U12[12 Records and runbook]
    U11 --> U12
    U12 --> U13[13 First real use]
```

## Implementation Units

### Phase 1 — Read-only: rows, cards, sheet

- [x] **Unit 1: Settings, sources and the CLI's frame**

**Goal:** Know which folders are sources, and have a CLI that prints counts only and can tell a
console from a job.

**Requirements:** R7, R10, R25, T3

**Dependencies:** None

**Files:**
- Create: `tools/book_filer/intake_sources.py`, `tools/book_filer/cli_common.py`,
  `tools/book_intake.py`
- Modify: `tools/book_filer/config.py`, `config/settings.json`, `tools/book_intake_pilot.py` (imports
  the shared parser and error handler; no change in behaviour)
- Test: `tests/test_book_filer_intake_sources.py`, `tests/test_book_intake_cli.py`

**Approach:**
- Sources are the review pile, the inbox with its subfolders, and the legacy folders: every top-level
  folder of the library that is not a taxonomy section, not an operational folder, not excluded from
  scans and does not start with an underscore. An optional settings list of legacy folders, when
  present, replaces the rule.
- `status` prints the number of folders in each role and the number of top-level folders treated as
  nothing, so a wrong guess is seen.
- A source that is missing, cannot be listed or is a junction stops the command. Reuse the pilot
  frame's check.
- Recognised formats are the filer's existing set. Other files are counted, not listed.
- `intake` settings gain the review folder, the documents subfolder, the sweep's lock path, the bulk
  threshold, the misfile target and the two numbers of the check's warm-up.
- The pilot CLI's parser (usage errors exit 3) and its error handler (class of the error and a row
  id, never a path) move to a shared module. Both CLIs import them.
- The console test lives in the shared module. It asks the operating system for a console mode on the
  handles behind standard input and standard output. `isatty` is not used. Each command receives the
  test as an argument, so tests pass their own. No setting, flag or environment variable turns it
  off.
- The CLI refuses a working root that git does not ignore.

**Execution note:** Test-first, here and in every unit below.

**Patterns to follow:** `tools/book_intake_pilot.py` (exit codes, counts-only output, preflight),
`tools/book_filer/pilot_frame.py` (`_check_root`, `_scan_tree`), `tools/book_filer/config.py`
(`load_intake_config`).

**Test scenarios:**
- Happy path: a fake library with the review pile, inbox subfolders, two legacy folders, the twelve
  sections, the operational folders, an excluded folder and an underscore folder gives exactly four
  sources, and `status` counts one folder treated as nothing.
- Happy path: with a settings list naming one legacy folder, only that one is a legacy source.
- Edge case: a legacy folder holding only unrecognised files is a source with no rows and a count of
  other files.
- Error path: a missing review pile stops the command with exit 2 and names the source's role, not a
  file. A source that is a junction is refused.
- Happy path: the configured sweep lock path equals the wrapper script's default run folder joined to
  the lock name `inbox.py` uses.
- Error path: an unknown subcommand exits 3; a working root that git tracks is refused.
- Happy path: `status` on a fixture library prints counts and no file name.
- Error path: a forced exception in a command prints the error's class and no sentinel.
- Error path: in a child process with standard input from the null device, the console test is false;
  with input from a pipe it is false.
- Integration: the pilot CLI's existing tests pass unchanged after the move to the shared module.

**Verification:**
- On fixtures, the sources match the origin's definition and every refusal is a non-zero exit.

- [x] **Unit 2: Measured sets — the registry**

**Goal:** Know, for any card, whether it is measured, withheld or not measured.

**Requirements:** R14, R17, R37

**Dependencies:** Unit 1

**Files:**
- Create: `tools/book_filer/intake_registry.py`, `config/book-intake-measured.json`
- Modify: `tools/book_filer/pilot_key.py` (one shared function for the design surface),
  `tools/book_intake.py` (`register-build`)
- Test: `tests/test_book_filer_intake_registry.py`, `tests/test_book_filer_pilot_key.py`

**Approach:**
- The design surface is the frozen design without the manifest digest, the scoring version and the
  rules. One function computes it for the pilot and for Stage 1.
- A registry entry holds the surface's digest, the build's fingerprint, the date, the decision for
  each source the pilot sampled, and the digests of the full design and of the key it was scored
  against.
- The answer for a card is one of three: "show", "do not show", or "not measured" with the part that
  differs (the build, or a named part of the design such as the taxonomy file or a limit). `status`
  and `assess` print that part.
- By source: a review-pile row uses the review pile's decision. An inbox row needs "show" for both
  sampled sources. A legacy row uses the review pile's decision and carries the flag "source not
  measured".
- `register-build` takes the path of a frozen design and of a scored run folder, and writes a proposed
  entry to the working folder. It copies digests and decisions only. The entry reaches the tracked
  file through a branch and a pull request.
- The first entry, for the pilot's design and build, lands with this unit's pull request.
- There are no entries made on a person's word. Scoring a second build is a separate task.

**Patterns to follow:** `tools/book_filer/pilot_key.py` (`build_design`, `design_differences`),
`tools/book_filer/pilot_run.py` (`trial_config_id`).

**Test scenarios:**
- Happy path: the digest of a frozen fixture design is byte-identical before and after the shared
  function is introduced.
- Happy path: with the pilot's set in the registry, a card from that set is "show" for the review pile
  and the inbox, and "show" with the flag "source not measured" for a legacy folder.
- Edge case: a fingerprint that is not listed gives "not measured" and names the build; a changed
  limit or request setting gives "not measured" and names that part.
- Edge case: a taxonomy file that differs by one byte gives "not measured" and names the taxonomy.
- Edge case: a set whose decision is "do not show" is never shown. With "show" for one sampled source
  and "do not show" for the other, an inbox row is not shown.
- Error path: a malformed registry exits 2. A missing registry makes every card "not measured" and
  does not crash.
- Happy path: `register-build` on pilot fixtures writes no string taken from a file.

**Verification:**
- The frozen pilot design still passes its own gate, and the registry's first entry gives "show" for a
  card made under the pilot's design and build.

- [x] **Unit 3: Rows**

**Goal:** One row per source file, with its file facts, without changing a file.

**Requirements:** R19, R20, R22, T2

**Dependencies:** Unit 1

**Files:**
- Create: `tools/book_filer/intake_rows.py`
- Modify: `tools/book_intake.py` (`status` counts rows)
- Test: `tests/test_book_filer_intake_rows.py`

**Approach:**
- A row holds: id, source, path, content hash, format, size, name class, and file flags.
- The id is a fixed letter and a hash of the content hash and the path. It says nothing about the
  file and no spreadsheet reads it as a number or a date.
- Flags set here: fragment, byte-identical copy of a shelved file, same bytes as another unsorted
  file, format not read, opaque name.
- Hashes are cached by path, size and modified time, for shelved files and for source files. The
  cache is a hint for listing. The mover never trusts it.
- The listing of shelved files (folder and case-folded name) is kept for the destination function.
- The row list is rebuilt from disk each time, in a fixed order.
- A listing ledger under the working root records each row id the first time it is seen, with its
  source and the time. The first build's entries are the report's starting list.

**Patterns to follow:** `tools/book_filer/pilot_frame.py` (hashing, `classify_name`, `row_id_for`),
`fragments.py`.

**Test scenarios:**
- Happy path: the same bytes at two paths give two rows with different ids, each flagged.
- Happy path: a source file identical to a shelved file is flagged as a copy, with the shelved path
  recorded and not printed.
- Happy path: a folder of unpacked EPUB parts and a numbered set of three files are fragments.
- Edge case: a row's id is the same on a rebuild and changes when the file's bytes or name change.
- Edge case: no id in a run of ten thousand generated rows parses as a number, a date or an exponent.
- Edge case: a MOBI file is a row marked "format not read"; a text file is counted and not a row.
- Edge case: an unchanged file is not hashed twice; a changed modified time hashes it again.
- Happy path: a rebuild adds only new ids to the listing ledger, and the first build's entries do not
  change.
- Error path: a file that vanishes between listing and hashing becomes a row in the state "source
  missing", and the build goes on.
- Integration: building rows changes no file in the fixture tree and writes only under the working
  root.
- Error path: a forced failure prints the error's class and the row id, and no name.

**Verification:**
- Every recognised file in a fixture source is exactly one row, and the snapshot of the tree is
  unchanged.

- [x] **Unit 4: Assess**

**Goal:** A card for every named, readable row, made by the local model with the measured prompt.

**Requirements:** R11 to R17, R37, P3, T3

**Dependencies:** Units 2, 3

**Files:**
- Create: `tools/book_filer/intake_assess.py`
- Modify: `tools/book_filer/pilot_run.py` (one optional argument, below; the default is today's
  behaviour), `tools/book_intake_pilot.py` (the opening check and early stop of `run` become a shared
  function; no change in behaviour), `tools/book_intake.py`
- Test: `tests/test_book_filer_intake_assess.py`, `tests/test_book_intake_run.py`

**Approach:**
- `assess` first works out its set: the design surface from the values in use, and the served build.
  The reader's limits are the ones the pilot froze.
  - Registered "show": it goes on.
  - Registered "do not show": it asks nothing and exits 1.
  - Not registered: it asks nothing, exits 1 and names the part that differs, unless it is told in
    so many words to go on. Cards made that way are shown flagged, and each needs its own decision.
- Each set has its own folder under the review folder, with its own card store and row states. Stage 1
  writes nothing into the pilot's store.
- Rows asked: named files of a format the reader takes, with no card outside a "do not show" set.
  Inbox rows first. Opaque-named rows and rows whose format is not read are never sent to the engine.
- The engine is the pilot's `process_rows`, with the file's name in the question as the pilot did for
  unsorted files. Its row states, stop rules and exit codes are kept.
- The opening check on the server, which the pilot's `run` does, runs here too.
- The stop on a run of invalid answers is counted over the rows asked in this session. That is the
  optional argument. Counted over the whole folder it could never fire after the backlog, and a faulty
  server would then store invalid answers that are never asked again.
- Stage 1 never sets the engine's private flag. A non-library card already carries no quote.
- No library lock is held. The nightly sweep never calls this.

**Patterns to follow:** `tools/book_filer/pilot_run.py` (`process_rows`, `invalid_clause`, row
states), `tools/book_intake_pilot.py` (`cmd_run`), `tests/test_book_intake_run.py` (the scripted
model), `tests/test_book_filer_local_model.py` (the socket guard).

**Test scenarios:**
- Happy path: three rows give three stored cards under the set's folder; a second run asks nothing.
- Happy path: nothing is written into a pilot store that sits in the same working root.
- Edge case: a PDF with no text is "unreadable, no text" with no model call; a file over the limit is
  "unreadable, limit"; a MOBI and an opaque-named file are never sent.
- Edge case: inbox rows are asked before review-pile rows.
- Edge case: a row with a card in one set is not asked under another; a row whose only card is in a
  "do not show" set is asked again.
- Error path: under a set that is not registered, nothing is asked and the exit code is 1; told to go
  on, it stores cards under that set's folder.
- Error path: under a set registered "do not show", nothing is asked, whatever it is told.
- Error path: the opening check fails, and no row is asked and nothing is stored.
- Error path: a set folder with 100 assessed rows, then 20 invalid answers in one session, stops the
  run.
- Edge case: with the optional argument left out, the engine's output on the existing fixtures is
  byte-identical to today's.
- Error path: when the server stops answering, the run stops as the engine does today; the next run
  asks only the rows left.
- Error path: when the identity changes mid-run the run stops, and nothing is stored under an unknown
  identity.
- Edge case: a file changed between listing and reading is "source changed" and gets no card.
- Integration: with the socket guard on, no connection leaves the machine, and the module imports no
  cloud provider.
- Integration: the fixture tree is unchanged after a run.
- Error path: with a sentinel in every file name and text, the console shows none of it, also when an
  exception is forced.

**Verification:**
- A run on fixtures can be stopped and started again and ends with every row in one final state.

- [x] **Unit 5: The review sheet, the destination function and the decision record's format**

**Goal:** A sheet Joe can read and act on, the same every time it is built over the same files, with
each name shown exactly as it will be on disk.

**Requirements:** R19 to R24, R26, P1, P2, P3

**Dependencies:** Unit 4

**Files:**
- Create: `tools/book_filer/intake_sheet.py`, `tools/book_filer/intake_state.py`,
  `tools/book_filer/intake_dest.py`
- Modify: `tools/book_intake.py`
- Test: `tests/test_book_filer_intake_sheet.py`, `tests/test_book_filer_intake_state.py`,
  `tests/test_book_filer_intake_dest.py`

**Approach:**
- `intake_state` defines the decision record (append-only, a running number on every entry) and the
  function that says where a row is now. In this phase the record is only read; an empty or missing
  one means no row is decided.
- `intake_dest` is the one destination function. The sheet, `decide`, `approve` and the mover's check
  all use it.
  - Given: the route, and one of the card's fields, a fallback name with the card's author folder, a
    typed name, a document's own name, or a duplicate's path relative to its source. Also the
    case-folded listing of the destination folders and the names other rows will take.
  - Gives: the folder, the file name, and the flags "shortened" and "name in use"; or a refusal.
  - A book goes to section, subcategory and author folder. A document goes to the documents subfolder
    under its own name. A duplicate goes to `_Duplicates_Pending`, keeping its relative path, so two
    copies with one name do not meet.
  - Each part is sanitised, format characters are removed, and the joined path is resolved and must
    lie inside its root.
  - A book's name over the path limit is shortened as the filer does it. A typed name over the limit
    is refused. A document or a duplicate over the limit is refused.
  - A name in use by a different file gets the hash mark, made from the row's content hash. Two rows
    that would share a name both get it.
- One sheet line per row. Columns: row id; token; group; the file's name and folder; format and size;
  kind; suggested shelf; the name as it will be on disk; quote; the model's unverified title, author
  and year; flags; what a decision would do; "needs its own decision"; then Joe's decision, shelf and
  name.
- Flags that need a card are set here: the card checks, the keyword rules' verdict, same work as a
  shelved file, name in use, name shortened, card not measured, source not measured.
- Groups in order: the twelve sections, then no fit, non-library documents, duplicates, fragments, no
  suggestion, unreadable, not yet assessed, skipped.
- A legend beside the sheet lists a code for every shelf, the commands, the rows each would take, and
  the approval code for each section and for the documents and duplicates groups.
- A second file lists moved rows for Joe: row id, batch, the first name and folder, the present
  place, and the check's result. It is how he finds a row to undo later.
- CSV with a byte-order mark. A cell that starts with `=`, `+`, `-`, `@`, a tab or a line break is
  made inert. Control and format characters in a name are written in escaped form.
- A rebuild writes the recorded decisions back into Joe's columns. It refuses when the sheet on disk
  holds a cell of his that has not been imported. At a console, Joe can tell it to discard those
  cells, and it asks him to confirm.
- When the sheet is open in another program, the build stops with exit 2 and a fixed reason.
- The reader takes four columns by their headers: the row id, the token and Joe's three. It accepts
  the two encodings a spreadsheet saves in.
- The console prints counts by group, the number of rows that need their own decision, and the number
  of cards withheld or not measured with the next step.

**Patterns to follow:** `tools/book_filer/pilot_score.py` (`is_shown`; only the lead-character rule
of `md_cell`), `tools/book_filer/pilot_key.py` (`write_json`, atomic writes),
`tools/book_filer/pilot_frame.py` (`read_prescreen_sheet`), `tools/book_filer/pathsafe.py`
(`sanitize_component`, `build_base_name`), `tools/book_filer/scan.py` (`_disambiguate_destinations`,
for the mark's form only).

**Test scenarios:**
- Happy path: a fixture with one row of each kind in the table puts each in its group, with the right
  text for what a decision does and the right value for "needs its own decision".
- Happy path: one fixture row for each flag in the blocking table gives the value the table says.
- Happy path: building twice gives byte-identical files, legend and codes included.
- Happy path: a decided row keeps its decision after a rebuild; a moved row leaves the open groups and
  enters the list of moved rows.
- Edge case: an opaque-named row shows no kind, shelf, name or quote, and is flagged.
- Edge case: a card from a set that is not registered is shown with the flag "not measured" and needs
  its own decision; a card from a "do not show" set is not shown.
- Edge case: a legacy row with a clean card needs its own decision.
- Edge case: a title the grounding rule removed leaves the name as the file's own and puts the model's
  value in the unverified column.
- Edge case: a card with no author shows a name that starts "Unknown" and needs its own decision.
- Destination, happy path: a book's folder and name are the section, subcategory, author folder and
  `Author - Title (Year)`.
- Destination, edge case: two rows that would share a name both get the hash mark and both need their
  own decision; a row whose name a different shelved file holds gets the mark; a name that differs
  only in case from a shelved file's counts as the same name.
- Destination, edge case: a book's name over the limit is shortened and flagged; a mark that pushes a
  name over the limit gives a name both shortened and marked.
- Destination, error path: a typed name over the limit is refused; a document whose path would be over
  the limit is refused.
- Destination, error path: a title made of a reserved device name, one ending in dots and spaces, one
  with a colon, one with a control character and one with a direction override each give a name that
  can exist on Windows and that resolves inside the root; a typed name with `..` parts is refused.
- Edge case: a group's code changes when a row enters the group, leaves it, or shows something else,
  and is the same otherwise.
- Edge case: no token, shelf code or group code parses as a number, a date or an exponent.
- Edge case: a file name starting with `=` or `@` is inert in the sheet; a name with quotes, commas
  and a line break reads back whole through a CSV reader; a name with an escape character shows it in
  escaped form.
- Edge case: a non-library row has no quote even when the stored answer had one.
- Edge case: a sheet saved in the legacy encoding reads back with the row ids and tokens whole.
- Error path: a sheet on disk with an unimported cell of Joe's makes the build stop with exit 2 and
  list the row ids. The discard option, without a console, is refused.
- Error path: a sheet that cannot be replaced because it is open stops the build with exit 2.
- Happy path: every line names the file and its folder, so a person can find it.
- Error path: the console shows counts only, with sentinels in every name.

**Verification:**
- A person given only the sheet and the legend can say, for any row, which file it is, what is
  suggested, where it would go, and what to type to decide it.

### Phase 2 — Decisions and moves

- [ ] **Unit 6: Decisions — the sheet import and group approval**

**Goal:** Joe's decisions are recorded once, by him, at a console, against the sheet as it stands.

**Requirements:** R21, R22, R24, R25, P2

**Dependencies:** Unit 5

**Files:**
- Create: `tools/book_filer/intake_decide.py`
- Modify: `tools/book_filer/intake_state.py` (writing entries), `tools/book_intake.py`
- Test: `tests/test_book_filer_intake_decide.py`

**Approach:**
- An entry holds: its number, the row id, the content hash, the action (approve, skip, document), the
  route, the shelf, the name, the folder, the line's token, the flags the line showed, how it was
  made (typed or by group), whether it is as shown or a correction, and the time.
- Before any entry is appended, a record that does not end in a line break has its torn tail set
  aside in a side file. A gap in the numbers is reported.
- `decide` reads the sheet. For each line where Joe typed something:
  - the token must be the row's current one;
  - a shelf or a name with no decision is rejected;
  - a shelf must be one the taxonomy has, by code or in full;
  - a name goes through the destination function, may not be empty, and may not hold a character the
    encoding lost;
  - a fragment takes only "skip"; a copy of a shelved file takes no shelf; a row with no shown shelf
    needs one typed.
  It shows the counts of good lines and of bad lines by reason code, and asks for a yes. Good lines
  enter; bad lines stay in the sheet with their reason.
- `approve` takes the rows of a group that need no decision of their own and have none. With a group
  named it asks for that group's code from the legend. With none named it walks the groups that have
  such rows, in the legend's order, and asks for each code in turn; an empty answer passes over a
  group. It accepts a list of rows to leave out. It refuses a group while the sheet holds unimported
  cells in it.
- Both commands refuse without a console. Both say what was recorded and then rebuild the sheet. If
  the rebuild is refused, because the sheet is open or holds rejected lines, the command ends with
  exit 1 and a fixed reason: the record is complete and the sheet is out of date.

**Patterns to follow:** `tools/book_filer/journal.py` (append with flush to disk),
`tools/book_filer/calibration.py` (`verify_binding`: a digest binds what was approved).

**Test scenarios:**
- Happy path: approving a section with its code records exactly the rows that need no decision of
  their own, by route "book", each with its folder and name.
- Happy path: `approve` with no group named asks for each group's code in turn, and an empty answer
  leaves that group undecided.
- Happy path: a shelf code and "approve" typed in a line are recorded as a typed approval with a
  correction of shelf; a typed name is a correction of name, and its author folder is the text before
  the first " - ".
- Happy path: "approve" typed alone on a flagged row records the name and shelf shown, as shown.
- Happy path: "document" typed on a row the model called a book records the route "document".
- Edge case: a row added to the section after the sheet was written makes the section's code wrong,
  and nothing is recorded.
- Edge case: a line whose row was assessed again and now shows another shelf is rejected as stale;
  the other lines enter.
- Edge case: a later "skip" replaces an earlier approval; a moved row cannot be decided again.
- Edge case: rows left out by the list stay undecided.
- Error path: a shelf typed with no decision is rejected; an unknown shelf code is rejected; a name of
  dots only is rejected; a name with a lost character is rejected; a typed name over the limit is
  rejected.
- Error path: a typed shelf on a copy of a shelved file is refused; "approve" on a fragment is
  refused; "approve" on an unreadable row with no shelf is refused.
- Error path: `approve` with unimported cells in the section is refused and says to run `decide`.
- Error path: a row id a spreadsheet has rewritten matches no row; the line is rejected and the rest
  enter.
- Error path: with input from a pipe or from the null device each command stops with exit 2 before it
  reads anything; a wrong code writes nothing; a "no" writes nothing.
- Error path: with the sheet open in another program, `decide` records the good lines and ends with
  exit 1 and the reason "sheet out of date".
- Error path: a record with a torn last line gets the tail set aside, and the next entry reads back
  whole.
- Integration: after an approval every file in the fixture tree is unchanged.
- Error path: the console shows counts, group names and reason codes only.

**Verification:**
- No path from a pipe, a scheduled job or the nightly sweep can add an entry, and no entry can be made
  for a row whose line has changed since the sheet was written.

- [ ] **Unit 7: A rename that cannot overwrite**

**Goal:** `move.py` can move a file so that an existing destination always survives.

**Requirements:** R26

**Dependencies:** None

**Files:**
- Modify: `tools/book_filer/move.py`
- Test: `tests/test_book_filer_move.py`

**Approach:**
- A strict mode for `execute_move`: the plain rename, which on Windows fails when the destination
  exists, so the check and the act are one operation. No copy, no fallback.
- A strict mode for `plan_move`: no `(2)` suffix. A taken name is reported, not worked around.
- The outcome gains a field that tells "destination exists" from "file in use" and from any other
  failure. The mover needs it to tell void from retry.
- The defaults are unchanged, so the June actuator behaves as before.

**Patterns to follow:** `tools/book_filer/cardstore.py` (`_write_once` already relies on a rename
that refuses an existing file), `tests/test_book_filer_move.py`.

**Test scenarios:**
- Happy path: in strict mode a file moves and its content is unchanged.
- Error path: a file placed at the destination after the existence check and before the rename
  survives, the source survives, and the outcome says "destination exists".
- Error path: a source held open by another program gives the outcome "file in use", and both paths
  are as they were.
- Edge case: a destination that differs from an existing file only in case is "destination exists".
- Integration: the existing tests of `move.py` pass unchanged, the source-inspection test among them.

**Verification:**
- No test in strict mode ends with a destination file whose content differs from what it held before.

- [ ] **Unit 8: Batches and the move, with the locks**

**Goal:** Move approved rows, one kind of route at a time, so that none overwrites or loses a file,
every move is on record, and no move runs beside the nightly sweep or a second mover.

**Requirements:** R22, R26, R29, R35, T2

**Dependencies:** Units 6, 7

**Files:**
- Create: `tools/book_filer/intake_move.py`, `tools/book_filer/intake_gates.py`
- Modify: `tools/book_intake.py`
- Test: `tests/test_book_filer_intake_move.py`, `tests/test_book_filer_intake_gates.py`

**Approach:**
- `move` takes a kind (books, documents, duplicates), for books a section, and an optional limit. With
  no section it takes the first section in the legend's order that has decided rows. If a batch is
  unfinished it resumes that one and builds nothing new.
- Building a batch: take the decided rows; check each recorded destination against a fresh
  case-folded listing; freeze the list with a digest. A row whose destination is no longer free is
  void and does not enter. The batch folder holds the list and its journal, under the working root
  and outside the library. The command shows the row count and asks for a yes.
- The whole batch is refused, before any folder is made, when any source lies outside the sources,
  any destination lies outside the library or the documents folder, any root has a junction in its
  ancestry, or a destination is on another volume. A refused batch is dropped.
- For each row, in order: the frozen decision must still be the row's latest, and its route must
  still be the row's route; hash the source and compare; for a duplicate, hash the shelved twin now
  and record its path and hash; write the intent; rename in strict mode; write the commit. A row that
  fails comes out as retry ("file in use") or void, and the skip is written to the journal.
- Journal records carry the batch's digest and the row id. The row's place in the frozen list is the
  sequence number, so the existing journal readers work. Before any append, a torn tail is set aside
  as in Unit 6.
- A resume runs every gate again and treats a row as moved only when the destination holds the row's
  content.
- Locks, in `intake_gates`:
  - The mover's own lock is held by the operating system on an open file under the review folder, and
    dropped when the process ends.
  - The sweep's lock file, at the configured path, is made with an exclusive create, as the sweep
    makes it, and holds the mover's mark. It is removed at the end only if the mover wrote it.
  - A sweep lock file found at the start that holds the mover's mark was left by a mover that was
    killed. The mover, already holding its own lock, replaces it. One without the mark is the
    sweep's: nothing moves and the exit code is 3.
- `intake_move` has no call that deletes. `intake_gates` removes one thing only, the lock file it
  wrote. `inbox.py` imports none of the intake modules.

**Patterns to follow:** `tools/book_filer/actuate.py` (the order of intent, move and commit; the
containment check), `tools/book_filer/inbox.py` (the lock file),
`tests/test_book_filer_move.py` (real junctions under a temporary folder; remove only the link).

**Test scenarios:**
- Happy path: a batch of three books ends with each file under its section, subcategory and author
  folder as `Author - Title (Year)`, an intent and a commit for each, and nothing else changed.
- Happy path: a documents batch puts files in the documents subfolder under their own names; a
  duplicates batch puts them in `_Duplicates_Pending` with their relative paths.
- Happy path: a limit of two moves two rows and leaves the rest decided.
- Edge case: a book batch holds rows of one section only; rows of another section stay decided.
- Edge case: a row decided with a marked name moves under exactly that name.
- Edge case: a row whose recorded destination was taken after the decision is void as "destination
  taken", and comes back on the sheet with the mark and the flag.
- Edge case: a row's frozen destination is the same after an interruption and a resume.
- Edge case: identical bytes already at the destination make the row void, overwrite nothing, and
  flag it as a duplicate.
- Edge case: names with an apostrophe, a backtick and `$(` move correctly.
- Error path: a file planted at the destination after the batch is built survives, the source
  survives, and the row is void.
- Error path: a file changed after approval is void as "source changed"; a missing one as "source
  missing"; the batch goes on.
- Error path: a duplicates row whose shelved twin has changed or gone is void and stays where it is.
- Error path: a row whose decision was changed to "skip" after the batch was built is not moved by the
  resume.
- Error path: a source held open by another program comes out as retry and is taken by the next
  batch.
- Error path: a source outside the sources, or a destination that escapes through a junction, refuses
  the whole batch before any move and before any folder is made.
- Error path: a destination on another volume refuses the batch with a reason that names Stage 2.
- Error path: a batch list edited after it was built no longer matches its digest and is refused.
- Error path: `move` run while a batch is interrupted resumes it and builds no second batch.
- Integration: a child process killed between the intent and the rename, then a resume, moves the
  file once; killed after the rename and before the commit, the resume writes the commit and moves
  nothing.
- Integration: a journal with a torn last line, after a resume and a further move, reads back whole.
- Integration (locks): the real `sweep_inbox`, started while the mover holds the lock at the
  configured path, exits as it does for its own lock and proposes nothing.
- Integration (locks): with a lock file holding the sweep's own content at that path, `move` exits 3
  and moves nothing, and the file is still there afterwards.
- Integration (locks): two movers started together leave one running. After a mover's child process
  is killed, the next `move` takes both locks without a person's help.
- Integration (locks): both locks are released after a batch that ends in skips.
- Error path: `move` refuses without a console.
- Integration: the source of `intake_move` has no delete call, and `inbox.py` imports no intake
  module.
- Error path: the console shows counts, row ids and reason codes only.

**Verification:**
- On fixtures, every file is in exactly one place before and after any sequence of move, kill and
  resume, no file's content changes, and the number of files under the library and the documents
  folder together is constant.

- [ ] **Unit 9: Undo**

**Goal:** Put a batch, or named rows of it, back where they were, on record, without touching any
other batch's files.

**Requirements:** R27

**Dependencies:** Unit 8

**Files:**
- Modify: `tools/book_filer/intake_move.py`, `tools/book_filer/intake_state.py`,
  `tools/book_intake.py`
- Test: `tests/test_book_filer_intake_undo.py`

**Approach:**
- `undo` takes a batch or named rows of one. A row can be undone only when its latest record in that
  batch's journal is a commit, or an intent whose destination holds the row's content, and no later
  batch has moved the same row.
- It goes last to first. For each row: the record must have a content hash and must match the frozen
  list and lie inside the roots; the file at the destination must have that hash; write an "undone"
  entry in the decision record and an undo intent in the journal; move back in strict mode; check the
  hash again; write the undo commit.
- Undo records use state names the existing journal readers ignore.
- A row that cannot be put back stays where it is and is reported with its own reason: the
  destination file changed, the destination file is gone, the first path is taken, or the record has
  no hash. A first folder that no longer exists is made again.
- An undone row is undecided and shows its card again. The next `move` does not take it.
- Undo takes the same locks as a move, needs a console, shows the count and asks for a yes.

**Patterns to follow:** `tools/book_filer/actuate.py` (`undo_apply`, for the content check only).

**Test scenarios:**
- Happy path: undo of a batch restores the tree exactly, apart from folders left empty, and each row
  has an undo intent and an undo commit.
- Happy path: undo of named rows restores only those.
- Happy path: undo of a documents batch works, though its destination is outside the library.
- Edge case: undo run twice changes nothing the second time and reports every row as already back.
- Edge case: move, undo, approve again, move, then undo of the first batch: nothing moves, because a
  later batch moved those rows.
- Edge case: after an undo, `move` takes none of the undone rows until they are decided again.
- Edge case: an intent with no commit, whose destination holds the same bytes because another batch
  shelved an identical file there, is not undone.
- Error path: a destination file changed since the move is left and reported as changed; one that is
  gone is reported as gone; a first path now taken by another file leaves both files where they are.
- Error path: a journal record with no hash is refused; a record whose path is not in the frozen list
  is refused.
- Integration: a child process killed between the undo intent and the rename back, then a second
  undo, restores the file once.
- Integration: with the sweep's own lock file at the configured path, `undo` exits 3 and moves
  nothing.
- Error path: `undo` refuses without a console; the console shows counts, row ids and reason codes.

**Verification:**
- On fixtures, after any sequence of move, undo, re-approval and move, every file is in exactly one
  place, and the decision record, the journals and the tree agree about where.

- [ ] **Unit 10: The mirror gate**

**Goal:** A batch of more than 10 rows cannot start without a copy, on another drive, of every file it
moves.

**Requirements:** R30

**Dependencies:** Unit 8

**Files:**
- Modify: `tools/book_filer/intake_gates.py`, `tools/book_filer/intake_move.py`,
  `tools/book_intake.py` (`backup`)
- Test: `tests/test_book_filer_intake_gates.py`

**Approach:**
- `backup` checks that the mirror is on another volume, by comparing the identity the operating
  system gives for each resolved root. Equal, zero or unreadable is a refusal.
- It then runs the filer's existing whole-library check and records the result: the mirror's root and
  volume identity, pass or fail, the counts and the time.
- A bulk batch needs: a whole-library pass on record; the recorded volume identity still that of the
  mirror's root; and, for every row, a file in the mirror at the source's relative path whose hash is
  the row's content hash. Rows with no such copy are left out of the batch and counted. A resume
  checks again.
- A mirror made before any move keeps passing the per-row check for files not yet moved. Files that
  arrive later pass after an additive refresh of the mirror.
- The tool makes no copy of anything onto the mirror drive.

**Patterns to follow:** `tools/book_filer/backup.py`,
`docs/solutions/eb375-book-filer-actuator-first-apply-2026-06-07.md` (the mirror made with robocopy).

**Test scenarios:**
- Happy path: a mirror that equals the library records a pass, and a batch of eleven rows is allowed.
- Happy path: after an earlier batch has moved files, a second bulk batch is allowed on the same
  recorded pass, because each of its rows has its copy.
- Error path: a mirror whose volume identity equals the library's is refused; an unreadable identity
  is refused.
- Error path: a bulk batch with no whole-library pass on record is refused.
- Error path: a mirror root that now sits on a different volume from the one recorded refuses the
  batch.
- Edge case: ten rows need no pass; eleven do.
- Error path: a mirror copy of the same size and different bytes keeps that row out of the batch.
- Edge case: a row that arrived after the mirror was made is left out of a bulk batch and counted; it
  moves in a batch of ten or fewer.
- Edge case: a bulk batch interrupted and resumed checks the mirror again before it moves the rest.
- Edge case: `status` counts the rows that moved with no mirror copy.

**Verification:**
- No sequence of commands moves more than 10 rows at once without a mirror on another volume that
  holds those files, byte for byte.

- [ ] **Unit 11: The check after a batch, and the report**

**Goal:** A misfile verdict from a person's look at real files against their text, a few minutes at a
time, and a report with counts only.

**Requirements:** R36, P2, P4, origin Success Criteria

**Dependencies:** Unit 9

**Files:**
- Create: `tools/book_filer/intake_audit.py`, `tools/book_filer/intake_report.py`
- Modify: `tools/book_filer/intake_move.py` (the draw after a batch, the warm-up limit, the stop on
  open checks), `tools/book_filer/intake_decide.py` (the stop on "over target"),
  `tools/book_intake.py`
- Test: `tests/test_book_filer_intake_audit.py`, `tests/test_book_filer_intake_report.py`

**Approach:**
- The draw is from a book batch's as-shown rows, by a seed taken from the batch digest. Until 30
  as-shown rows have been checked: the batch holds at most 20 rows and half of its as-shown rows are
  drawn. After that: one in five. Never fewer than five, or all when there are fewer.
- For each drawn row the console shows the file's first name, the opening of its text, and the new
  shelf and name, with control and format characters in escaped form. The text is read with the
  bounded reader from the file where it now lies, after its hash is checked. No viewer is started: a
  viewer that saves on close would change the file and end undo for that row.
- Two questions: is the shelf right, is the name right. A "no" to either is an error, and offers to
  undo that row there and then. The repair is undo, a new decision, a new move.
- When the text cannot be shown, the answer is recorded as given without text and stays out of the
  verdict.
- A skipped question stays open. `status` counts open questions and `audit` asks them again. `move`
  builds no book batch while more than five are open.
- The verdict follows the table in Key Technical Decisions. It counts every checked row approved as
  shown, by either command. An undone row's answer still counts.
- "Over target" makes `approve` for a section, and "approve" typed alone in a line, refuse. An
  override is given per command, and is recorded with the rate at the time.
- After a documents batch five rows are drawn and one thing is asked: is this a document and not a
  book. Those answers are reported apart. A duplicates batch draws none.
- `report` writes a counts-only summary to `data/batch_reports/eb366-intake-review/`:
  - files by exit route, and files remaining by reason;
  - arrivals since the first listing, rows gone without a move by this tool, rows moved and no longer
    at their destination, orphaned decisions;
  - corrections made at approval, apart from errors found by the check;
  - the check's totals, interval and verdict; the same split into rows that carried a flag and rows
    that did not, and by source; the documents check;
  - checks answered without text, rows moved with no mirror copy, rows shown under a build that was
    not measured, overrides, and whether any undo has been run.
  Category names the model suggested for "no fit" rows stay in the working root.

**Patterns to follow:** `tools/book_filer/pilot_score.py` (`wilson`, `rate`, the tracked summary with
no text from a file), `tools/book_filer/pilot_run.py` (seeded sampling), `tools/book_filer/textprobe.py`.

**Test scenarios:**
- Happy path (warm-up): with no rows checked yet, a section with 50 decided rows gives a batch of 20,
  and 10 of its as-shown rows are drawn; the same 10 on a second draw.
- Happy path: after 30 as-shown rows have been checked, a batch of 60 as-shown rows draws 12.
- Edge case: a batch with three as-shown rows draws all three; a batch of 20 as-shown rows after the
  warm-up draws five; corrected rows are never drawn.
- Edge case: a duplicates batch draws none; a documents batch draws five with the one question.
- Happy path: the check shows the first name, the opening text and the new place for a moved fixture
  file; a name with an escape character is shown in escaped form.
- Edge case: a drawn file whose text cannot be read is asked with no text, and its answer is not in
  the verdict.
- Edge case: a skipped question stays open and is the only one `audit` asks later.
- Edge case: with six questions open, `move` builds no book batch; with five it does.
- Happy path (rule): 29 checked with 5 errors is "too few"; 30 with 4 is "over target"; 30 with 3 is
  "not over target, not confirmed"; 34 with none is "not confirmed"; 35 with none, 60 with one and 70
  with two are "target met"; 78 with three is "not confirmed".
- Edge case: an error on a row that was then undone still counts.
- Edge case: an error on a row approved by typing "approve" alone counts in the verdict; a row Joe
  corrected is not in it.
- Error path: at "over target", `approve` for a section refuses, and a line with "approve" typed
  alone is rejected; a line with a typed shelf is accepted.
- Happy path: an override lets that command through, is recorded with the rate, and does not let the
  next command through.
- Happy path: a "no" followed by "undo" puts the row back and leaves it undecided.
- Happy path: a row approved with a changed shelf counts as a correction and not as an error.
- Integration: in the report, files listed at the start plus arrivals equal shelved plus documents
  plus duplicates plus remaining plus gone.
- Edge case: a decision whose file was renamed by hand is counted as an orphan; a moved file that was
  then moved by hand is counted as no longer at its destination.
- Error path: no sentinel and no suggested category name appears in the tracked report.
- Error path: the check refuses without a console.

**Verification:**
- The report's totals reconcile on fixtures, and each verdict of the rule occurs in a test.

### Phase 3 — Records and first use

- [ ] **Unit 12: The decision record, the runbook, the manifest and the session rules**

**Goal:** The next operator, and the next session, know what the mover guarantees, how to run it, and
what not to open.

**Requirements:** T1, R18

**Dependencies:** Units 10, 11

**Files:**
- Create: `docs/decisions/ADR-EB-366-approved-row-mover.md`,
  `docs/operations/book-intake-review-runbook.md`
- Modify: `CLAUDE.md`, `feature-manifest.json`, `tools/book_intake_pilot.py` (its stale list of
  subcommands)

**Approach:**
- The decision record says:
  - which of the actuator's rules carry over (journal first, never overwrite, no delete, containment,
    a backup before bulk moves);
  - what replaces the signed verdict: the sheet's tokens and group codes, a frozen batch list, and a
    console;
  - what those do not show: that a row was read. The check carries the claim about quality;
  - the threats and their bounds, as in Key Technical Decisions;
  - that another volume is not another physical disk, that a console is not a control against someone
    with access, and that the mirror drive is as sensitive as the library.
- The runbook gives:
  - the order of commands for a first use and for a routine one;
  - the shell to use. Joe-only commands run in a PowerShell window of their own, with transcription
    off, not in an editor's terminal that a session can read and not in Git Bash's own window, where
    the console test may refuse. The check's output is never pasted into a session;
  - to close the sheet before `decide` and `approve`;
  - how to make the mirror and how to refresh it: additively, or into a new folder, never with an
    option that removes files from the mirror;
  - to copy the review folder to the mirror drive after a day's batches, since all undo depends on
    it, and never to clean ignored files from the repository;
  - how to undo, and how to find a row in the list of moved rows;
  - what each refusal means, among them "lock held". A sweep that was killed leaves its lock behind;
    a person removes it after checking that no sweep is running;
  - what to do when the served model changes, and that the sweep's lock path in settings must follow
    any change to the sweep's run folder;
  - not to leave a batch unfinished overnight, since the sweep would find the lock and post an alert.
- `CLAUDE.md` gets a short section: the commands a session may run; that it must not open the sheet,
  the legend, the list of moved rows, the decision record, the batch folders or the journals; and the
  tracked report files that hold real file names.
- A rule that denies a session's read of the review folder is proposed to Joe as a change to
  `.claude/settings.json`. That file is his, and a session does not make the change.
- The manifest gets the two CLIs and the modules they need.

**Test expectation:** none — documents and a manifest. `tools/verify-manifest.ps1` must pass.

**Verification:**
- The manifest check passes, and a reader of the runbook alone can run a first batch and undo it.

- [ ] **Unit 13: First real use**

**Goal:** The first files move, under Joe's hand, with the checks that show the tool is safe on the
real library.

**Requirements:** R30, R36, T2, origin Success Criteria

**Dependencies:** Units 1 to 12 merged

**Files:**
- Modify: this plan (dated notes under each step), `data/batch_reports/eb366-intake-review/`

**Approach:**
1. **Preflight.** `status` must say the served build's set is registered "show", and the pilot's own
   design gate must still pass on the real frozen design. If the set is not registered, `status` names
   the part that differs. The choices are then: restore that part (the taxonomy file, or the server's
   settings); go on with flagged cards, each needing its own decision; or do the deferred re-scoring
   task first.
2. **Canary.** A session runs `assess`, `sheet`, `status` and `report` against a temporary library
   that holds a made-up document with a random token in its name and text, then searches the
   session's transcript, the hook logs and the model server's logs for the token.
3. **Rehearsal.** Joe runs `decide`, `approve`, `move`, the check and `undo` on that same made-up
   library. The first approval and the first move he ever makes are not on real files.
4. **Mirror.** Joe copies the library to another drive and runs `backup`. As a control, `backup`
   pointed at a folder on the library's own drive must be refused.
5. **Assess,** in the daytime, from the main working tree. About an hour for the backlog.
6. **The sheet.** `sheet` prints how many rows a section approval would take and how many need their
   own decision. Joe opens the sheet and decides one line before anything else. If he cannot, stop
   and fix the sheet.
7. **A first batch of five to ten rows,** chosen by typing "approve" in their lines. Move, answer the
   check, look at the shelves.
8. **An undo drill.** Undo that batch, confirm the files are back, approve them again, move again.
9. **Sections,** one at a time. The first batches hold at most 20 rows. Then the documents group, then
   duplicates.
10. **Report.** Commit the counts-only report.

Rows that need their own decision and that Joe leaves undecided are an accepted end state, as the
origin's Success Criteria allow for fragments, unreadable files and "no fit" books.

**Test expectation:** none — this unit is the operation itself.

**Verification:**
- The canary's token is found nowhere outside the temporary library and the working root.
- The undo drill restored every file.
- The number of files under the library and the documents folder together is the same before and
  after every batch and every undo, apart from counted arrivals.
- The report's counts reconcile with the number of files listed at the start.
- Every moved row's content hash matches at its destination.

## Alternative Approaches Considered

- **Extend `actuate.py`.** Rejected: its gates are a signed verdict over one manifest, its
  containment allows one root, and its undo assumes one batch and a finalize step.
- **Approve single rows by typing ids at a console.** Rejected: ids are hashes, and a typed id is
  tied to nothing on the sheet. The sheet line with its token is.
- **Hide every card from a build that was not scored.** Rejected: it goes beyond R37, it leaves new
  arrivals with nothing after a restart, and it would need the re-scoring machinery now. Showing the
  card flagged, for its own decision, is simpler and no less strict.
- **Settle name collisions when the batch is built.** Rejected: a file could land under a name the
  sheet never showed, and with a limit on the batch the result would depend on which batch a row fell
  in.
- **Keep the whole-library backup check for every bulk batch.** Rejected: it cannot pass once a file
  has moved unless the mirror is refreshed with an option that removes files from it, which would
  destroy the last good copy of a file an earlier batch damaged.
- **Five files checked after each batch, whatever its size.** Rejected: no verdict until most of the
  backlog had moved, and a check that could be answered from the new name alone.
- **A lock file with a process id and a test that the process is alive.** Rejected: the repository
  has no such test, the common one is not a probe on Windows, and process ids are reused. A lock the
  operating system holds needs none.
- **Let a session run `move` on rows Joe has approved.** Not chosen for now: the check that follows a
  move shows file text. It can be revisited once the check is split from the move.
- **A spreadsheet file instead of CSV.** Rejected for now: a new dependency, and Joe has used CSV
  sheets all week. The cost is the care Units 5 and 6 take over what a spreadsheet does to cells.
- **Reuse the pilot's stored cards.** Rejected: it saves about 50 requests and breaks the pilot's
  replay.

## System-Wide Impact

- **Interaction graph:** thirteen new modules and one CLI. They call the existing journal readers,
  naming, reader, card, keyword-rule and engine code. Nothing existing calls them. `move.py` gains a
  strict mode. `pilot_key.py` gains a shared function, `pilot_run.py` one optional argument, and the
  pilot CLI imports shared helpers.
- **Error propagation:** a failure for one file is that row's state, or a retry or void at the move.
  Only a refused gate (source, containment, volume, lock, mirror, digest, code, console) stops a
  command.
- **State lifecycle risks:** the decision record and the journals are append-only and guarded against
  a torn tail; every other working file is rebuilt or written through a rename. A batch list is
  frozen with a digest. The sheet is never the record. The undo state sits in one git-ignored folder
  on the library's drive; the runbook asks for a copy on the mirror drive.
- **API surface parity:** the nightly sweep's proposal queue covers the inbox too. Stage 1 neither
  reads nor writes it, so a file moved by Stage 1 becomes a stale line there, which the sweep already
  handles. Stage 3 brings the two together.
- **Other writers:** the download stager adds files to the inbox and takes no lock. A file it adds is
  a new row on the next build. It can also take a path a moved row came from; undo then leaves that
  row where it is and says so. The sweep hashes every shelved file each night, so its run gets longer
  as the shelves fill; that is for Stage 3 to look at.
- **Integration coverage:** read-only, local-only and counts-only are each proven by a test on a fake
  tree, and again on the real library by the canary, the rehearsal, the undo drill and the report.
- **Unchanged invariants:** `inbox.py`, `actuate.py`, `journal.py`, the default behaviour of
  `move.py` and of `process_rows`, the taxonomy file, the prompt, the card format, the grounding rule,
  the reader's limits, the pilot's store and the pilot's sealed key are not modified. The shared model
  slot gets short single requests.

## Risks & Dependencies

| Risk | Mitigation |
|------|------------|
| A file is overwritten | A rename that fails on an existing destination; destinations checked against a case-folded listing at the decision and again at the batch; a test that plants a file before the rename |
| A file is lost or cannot be put back | Journal before each move; recorded undo that checks content; no delete call in the mover; a byte-for-byte mirror copy of every row in a bulk batch |
| The undo state is lost with the library's drive, or cleaned as an ignored file | One folder holds it. The runbook asks for a copy on the mirror drive and says never to clean ignored files. Accepted beyond that |
| A move lands outside the library | Sanitised parts and a containment check after the join; containment on both ends of every row, on resolved paths; junctions refused; the whole batch refused on one bad row, before any folder is made |
| Rows are approved without being looked at | Cannot be prevented by a tool. Flagged rows need their own decision; the check after each batch reads the file's text; "over target" stops as-shown approval |
| The check is handed back | It comes a few rows at a time, in the console already in use. More than five open questions stop the next book batch |
| The verdict is read as more than it is | The rule says what each count can and cannot show; the likeliest end is stated; the report gives the interval |
| A scheduled job or a script approves or moves | Every writing command needs a console, tested against a pipe and the null device. This stops jobs and scripts, and nothing more |
| Text in a file steers the model | It can cause a misfile of that file and nothing else: fixed answer format, sanitised names, containment, no overwrite, local model. The look at the sheet and the check bound the misfile |
| The served model changes | New cards are shown flagged and each needs its own decision. Section approval for them returns only after the deferred re-scoring task |
| The taxonomy file is edited (EB-381, or tuning of the sweep's keywords) | Every later card is "not measured", and the pilot's own commands refuse. `status` names the taxonomy as the part that differs. The file must stay byte-identical while section approval is wanted |
| The weights file is replaced under the same name | Not detected by the fingerprint. Recorded as a limit |
| The inbox behaves unlike Downloads | Stated as an assumption. The report gives the check's results by source, though a small source cannot show a difference |
| A personal document's name reaches a session | Counts-only consoles, proven by sentinel tests and the canary; Joe-only commands run in their own window; the files a session must not open are named in `CLAUDE.md`; a read-deny rule is proposed to Joe |
| A non-library file is a book the model misjudged | Documents move as their own group, with their own check; nothing is deleted; undo |
| The sweep and the mover run at once | The mover takes the sweep's lock at the sweep's own path, proven against the real sweep; a held lock stops the mover |
| The sweep is started with another run folder | The configured lock path would no longer be the sweep's. A test pins the wrapper's default; the runbook says the setting must follow any change |
| A killed sweep leaves its lock and blocks every move | Fails safe. The runbook says how to clear it |
| A spreadsheet rewrites an id, a token, a code or a typed name | Ids, tokens and codes start with a letter; the import reads four columns by header and rejects a damaged line without stopping the rest |
| Many rows need their own decision (roughly 130) | The sheet prints the count; rows left undecided are an accepted end state |
| A misfile is found long after the move | Undo of that row from the list of moved rows, while the file is unchanged. After that, a hand move, which the report counts |
| R35's guard is not in CI | The suite is run before each pull request; a CI job is a separate task |
| `sb-chat` is busy or down during `assess` | The engine's stop rules; a later run asks the rest |

Dependencies: the `sb-chat` gateway and the backend's identity endpoint (SecondBrain); a second drive
with room for a copy of the library; Joe's time for the sheet, the approvals and the checks.

## Documentation / Operational Notes

- **Run location:** code is edited in a worktree. Every command that reads the library runs from the
  main working tree. No junctions.
- **Pull requests:** one for each phase. Phase 1 can merge and be used before Phase 2 exists. Unit 7
  touches only `move.py` and can land at any time.
- **What is kept, and where:**

  | Working file | Holds | Tracked |
  |---|---|---|
  | Sheet, legend, list of moved rows | Names, titles, quotes | No |
  | Decision record, batch lists, journals | Paths and names | No. A copy on the mirror drive is the runbook's to ask for |
  | Card stores, one per set | Answers and cards | No |
  | Listing ledger, hash cache | Row ids, paths | No |
  | Backup record | A volume identity, counts, a date | No |
  | Report | Counts | Yes |
  | Registry of measured sets | Digests and decisions | Yes, by pull request |

- **Model tier:** implementation suits a Sonnet session. Units 7, 8 and 9 deserve a review by the
  strongest session available before they merge.
- **Cross-project:** no change in ClaudeInfra or SecondBrain. The dependency on the `sb-chat` gateway
  is the one Stage 0 already recorded. The sweep's scheduled call lives in ClaudeInfra; its run folder
  and this plan's lock path must stay the same.
- **After Stage 1:** `ce:compound`, then `ce:plan` for Stage 2.

## Sources & References

- **Origin document:** [docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md](../brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md)
- **Stage 0:** [docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md](2026-12-09-001-feat-eb366-intake-pilot-plan.md), Unit 9; `data/batch_reports/eb366-intake-pilot/summary.md` and `deviations.md`
- **Learnings:** `docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`, `docs/solutions/eb375-book-filer-actuator-first-apply-2026-06-07.md`
- **Related plans:** `docs/plans/2026-06-07-001-feat-eb380-steady-state-autofiler-plan.md` (its Phase 2 is replaced by this plan), `docs/plans/2026-06-04-001-feat-eb354-book-filer-actuator-plan.md`
- **Related code:** `tools/book_filer/`, `tools/book_intake_pilot.py`, `tools/book_staging.py`, `scripts/Invoke-BookFileGuarded.ps1`, `config/books-taxonomy.json`, `config/settings.json`
- **Tickets:** EB-402 (this stage), EB-366 (the pilot, In Progress), EB-354 (epic), EB-380 (nightly sweep), EB-401 (download stager), EB-381 (taxonomy), EB-376 (junk embedded author), EB-400 (two failing tests)
