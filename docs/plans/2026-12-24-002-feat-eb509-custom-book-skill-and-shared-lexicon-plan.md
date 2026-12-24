---
title: "feat: custom-book skill, and a shared pronunciation lexicon with a check mode"
type: feat
status: completed
date: 2026-12-24
ticket: EB-509 (story under EB-409)
---

# feat: custom-book skill, and a shared pronunciation lexicon with a check mode

## Overview

Two things leave the Summa audio series and become usable for any custom book:

1. The pronunciation lexicon and its check move from the series' own wrapper into the shared Kokoro
   renderer, with a guard that makes them safe for ordinary books.
2. The working method of the Summa series and the Monte Cristo course becomes one project skill,
   `custom-book`, with one state file for each series.

## Problem Frame

Both projects run the same loop: gather sources, agree a plan and standing rules, then for each unit
draft, pass a mechanical gate, review, render or build, deliver, record. The loop is written down only in
long session notes (the Summa's is 101 KB) and in tools in ignored folders. Every session reads them again,
and a new series would start from nothing. Audiobooks made with `Invoke-KokoroTTS` get none of the 206
pronunciation fixes the series has.

Origin: the review of 2026-12-23, recommendations 3 and 4 (`output/.research/custom-books/synthesis.md`,
local). Joe asked for the ticket and the start of the work on 2026-12-24.

## Requirements Trace

- R1. A session that opens only the skill and a series' state file can say what the next step of that
  series is and which commands run it.
- R2. `tools/kokoro_synth.py` applies a lexicon given to it, and `--check` reports what the lexicon
  changes without rendering audio.
- R3. With no lexicon, the renderer gives the same phonemes and pauses as before.
- R4. The Summa series gets the same phonemes through the shared code as through its own wrapper, for all
  277 modules.
- R5. No book text and nothing from the copyrighted sources enters this repository.
- R6. A lexicon does not change a word that only sounds like the one it was written for. (Added in planning; see
  the measurement below, and the known limit under the guard.)
- R7. Kokoro audiobooks get the shared fixes by default.

## Scope Boundaries

- No switch from espeak to misaki (measured on 2026-12-23: no gain).
- No new modules or chapters, and no rendered module is rendered again.
- No change to pauses, piece plans or the text splitter.

### Deferred to Separate Tasks

- The Summa's module gate, two-reading audits, dictionary check and phone tools stay in the series'
  repository. They carry its paths and word lists, and there is one audio series: share them when a second
  one needs them. The skill says where they are.
- A Markdown-to-script converter for SecondBrain's `/autobook` (recommendation 4, second half).
- Pictures inside authored books: a later ticket, after EB-496.

## Context & Research

### Relevant Code and Patterns

- `tools/kokoro_synth.py`: `render_book` already takes a caller's own `measure`. `load_pauses` is the
  pattern for a validated settings file; `--pauses` for its flag.
- `output/summa-demo/render_demo.py` (local): `load_lexicon`, `patch_tokenizer`, `run_check`. It counts
  phonemes before the rewrites, so that a module is cut into the same pieces with or without a lexicon.
- `Invoke-KokoroTTS` in `module/EbookAutomation.psm1`, and the `kokoro` block of `config/settings.json`.
- `tests/test_kokoro_synth_pauses.py`: stand-in tokenizer and synthesizer, no model.
- `.claude/skills/test-pipeline/SKILL.md`: a project skill in this repository.

### Measured While Planning (2026-12-24)

- The Summa lexicon run over 23 ordinary books (5.75 million characters), each change read against its word:
  about 3,400 words put right; 473 changes by rules that suit only the Summa (a word with two readings, of which
  the series uses one: "uses", "proceeds", "permit"); 156 changes where the rule's word is not there at all, most of
  them "can't" read as "Kant". The first kind of fault is kept out of the shared file, the second is what the guard
  stops. (An earlier version of this plan gave 2,512 and 108; those figures counted matches, not changes.)
- The tokenizer loads without the voice model in under a second, so a check needs no model.

### Institutional Learnings

- `docs/solutions/logic-errors/kokoro-audiobook-pauses-lost-at-joins-2026-12-19.md`: judge the audio by
  measuring it, and prove a move of code with a byte-for-byte render.

## Key Technical Decisions

- **The guard (R6).** For each piece of text, an entry applies only when its phoneme pattern matches no more
  often than its word stands in that piece. More matches than words means some other word sounds the same,
  so the piece keeps espeak's reading and the place is reported. Fewer matches: those are mended, and `--check`
  still reports the word that was missed. **Known limit:** the guard counts, it does not look at positions. When a
  piece has the word in a form the sound pattern misses and a sound-alike as well, the counts agree and the
  sound-alike is changed. The shared file's patterns therefore allow quotation marks, brackets and dashes beside a
  word.
- **The lexicon is given, never assumed, by the Python tool** (R3). The PowerShell command passes the shared
  file named in `config/settings.json` (`kokoro.lexicon`), so audiobooks get the fixes by default. An empty
  value turns it off, and a missing file is a warning, not a failed audiobook.
- **One `--lexicon` file.** A new series starts from a copy of the shared file. (Several files with replacement
  rules were planned and dropped in review: more code, for a series that does not exist.)
- **The shared file holds what is right in any book.** Entries for words with two readings, and the phrase
  entries that mend sentences of the Summa, stay in the series. This also serves R5.
- **Another lexicon means a new render.** Finished chapters of a book that was started with another lexicon are
  rendered again, so a book never mixes two readings. `--repause` and `--stitch-only` refuse `--lexicon`.
- **The Summa keeps its own complete file.** Its audio must not change when the shared file does.
- **A new file for the lexicon, `tools/kokoro_lexicon.py`.** `kokoro_synth.py` is near 800 lines, and the
  lexicon needs nothing from it.
- **State files live in each series' own local repository.** They name sources and Joe's decisions.

## Open Questions

### Resolved During Planning

- *Does the guard change any Summa module?* It must not. Unit 3 compares every piece of all 277 before the
  wrapper is switched; a difference stops the switch and is looked at.

### Deferred to Implementation

- Which entries are too particular for the shared file. (Settled: 163 of 206 are in it. The 18 words with two
  readings, "IT" and "US" in headings, the Summa's phrase rules and names that other people say differently
  (Gilson, Davies, Birmingham) are not.)

## Output Structure

    .claude/skills/custom-book/
      SKILL.md                      the loop, the table of series, the state file, what needs Joe's word
      references/audio-track.md     scripts, checks, render, phone
      references/kindle-course.md   chapters, build, review, send
      references/pronunciation.md   how to find and mend a misread word
    tools/kokoro_lexicon.py
    config/kokoro_lexicon.json

## Implementation Units

- [x] **Unit 1: The lexicon in the shared renderer**

**Goal:** `--lexicon FILE` applies pronunciation fixes, with the guard.

**Requirements:** R2, R3, R5, R6

**Dependencies:** None

**Files:**
- Create: `tools/kokoro_lexicon.py`, `config/kokoro_lexicon.json`
- Modify: `tools/kokoro_synth.py`
- Test: `tests/test_kokoro_lexicon.py`

**Approach:** Load and validate the file; wrap the loaded tokenizer's `phonemize`; count what was
applied and what was held back. Pieces are planned on the count taken before the rewrites. The log names the
counts at the end of a render, and an over-long piece is an error, as in the wrapper today.

**Execution note:** Test-first, starting with "can't" beside "Kant".

**Patterns to follow:** `load_pauses` for the validation and its messages.

**Test scenarios:**
- Happy path: an entry whose word is in the piece rewrites the sound once for each time it stands there.
- Edge case: a book started with another lexicon is rendered again; with the same one it is resumed.
- Edge case: "can't" with no "Kant" in the piece: unchanged, and counted as held back.
- Edge case: "Kant" and "can't" in one piece: unchanged, and reported.
- Edge case: a word in capitals, as in a heading, is found.
- Edge case: a word whose possessive espeak reads as one sound: the plain one is mended, the other left.
- Error path: a missing file, broken JSON, no `entries`, a missing field, a broken pattern, a sound the model
  does not know, a word twice in one file: each a clear message and exit 1, before any audio.
- Integration: no `--lexicon`: the text pieces and phonemes given to the synthesizer are the ones of today.
- Integration: with a lexicon, the pieces are cut at the same places as without it.
- Integration: every entry of the shared file loads, and changes its own word when espeak reads it (skipped
  when kokoro-onnx is not installed).

**Verification:** The existing pause tests pass unchanged.

- [x] **Unit 2: `--check`**

**Goal:** One command says what a lexicon does to a script, in seconds and without the model.

**Requirements:** R2

**Dependencies:** Unit 1

**Files:**
- Modify: `tools/kokoro_synth.py`
- Test: `tests/test_kokoro_lexicon.py`

**Approach:** The wrapper's check, moved: piece counts and the longest piece, each entry's count in the script
against its rewrites, capital lines that are not taken for headings, and the sounds of every capitalised
word. Its lines keep the words that the series' gate searches for (`MISMATCH`, `TOO LONG`, `PIECES`). It takes
several scripts, needs no output folder and loads only the tokenizer.

**Test scenarios:**
- Happy path: every word mended: exit 0.
- Error path: a held-back piece: `MISMATCH`, exit 1.
- Error path: a piece over the model's limit: `TOO LONG`, exit 1.
- Edge case: a capital line that is not taken for a heading (`SELF-EVIDENT`): named, exit 1.
- Integration: the check never calls the model loader and writes no file.

**Verification:** For a Summa script it prints the same counts as the wrapper's check.

- [x] **Unit 3: The Summa series uses the shared code**

**Goal:** `render_demo.py` holds only the series' settings.

**Requirements:** R4

**Dependencies:** Units 1 and 2

**Files (in the local Summa repository):**
- Modify: `output/summa-demo/render_demo.py`, `output/summa-demo/README.md`

**Approach:** First compare, for every piece of all 277 modules, the sounds from the old wrapper with those
from the shared code. Then switch, and render one chapter of a finished module into a scratch folder. The
switch waits until the shared code is on master, because the wrapper imports it from the main tree. It is a change
in the Summa's own repository, not in the pull request. The wrapper keeps its flags, and its log keeps the line
`lexicon rewrites applied`, which `render_mod.ps1` reads.

**Test scenarios:**
- Integration: 277 of 277 modules, no piece differs.
- Integration: one chapter rendered again is byte for byte the WAV on disk.
- Integration: one `render_mod.ps1` run and one with `-Repause` on a finished module, both into a RESULT line
  without faults.

**Verification:** Both comparisons pass, and the module gate gives the same result on a finished module.
**Before the switch (2026-12-24):** through the shared code, 277 modules, 19,650 pieces, none differs; all 6 chapters
of `Summa_1_Q033_The_Father` rendered again are byte for byte the WAVs on disk.

- [x] **Unit 4: `Invoke-KokoroTTS` passes the shared lexicon**

**Goal:** Audiobooks get the fixes without a flag.

**Requirements:** R2, R3, R7

**Dependencies:** Unit 1

**Files:**
- Modify: `module/EbookAutomation.psm1`, `config/settings.json`
- Test: `tests/Module.KokoroLexicon.Tests.ps1`

**Test scenarios:**
- Happy path: the configured file is passed as `--lexicon`.
- Edge case: an empty or absent setting passes nothing.
- Error path: a configured file that is missing: WARN, and the audiobook is still made.

**Verification:** The feature manifest check passes.

- [x] **Unit 5: The skill and the two state files**

**Goal:** R1.

**Requirements:** R1, R5

**Dependencies:** Units 1, 2 and 4 (the skill names their commands; it does not depend on what is inside the wrapper)

**Files:**
- Create: the files under `.claude/skills/custom-book/`
- Create (local repositories): `output/summa-demo/STATE.md`, `output/monte-cristo-es/STATE.md`

**Approach:** The skill holds the method, the state file holds where a series stands: what it is, Joe's
decisions with their dates, the standing rules or where they are, what is done, the next step and whether it
needs his word, and what waits for him. What a series already has written down (`game_plan.md`, `design.md`)
is linked, not copied. `references/audio-track.md` gives a new series the whole way from a script to the phone: its
folder, a local repository without a remote, ignore rules for book text, its lexicon and pauses files, the render
command, the MP3 step, and phone delivery on Joe's word.

**Notes to shrink:** `summa-audio-series.md` (101 KB) and `kokoro-pronunciation-lexicon.md` (42 KB) in the assistant's
notes. Their content goes into the Summa's repository and is committed before anything is shortened.

**Test scenarios:**
- A fresh agent given only the skill and the Summa's state file names the next section, that it needs Joe's
  word, and the commands of one module from check to phone.
- The same for the Spanish course and its next chapter.
- A fresh agent, asked to start a new audio series, gives the whole way to the first module on the phone, and what to
  ask Joe on the way.
- Two agents without the skill get the same questions first, for comparison. No tester may open the session notes.
- No text of a source book is in the skill.

**Verification:** The three answers are right without any other file being named by the tester.

- [x] **Unit 6: Documentation and close**

**Goal:** The next session finds all this.

**Requirements:** R1, R2

**Dependencies:** Units 1 to 5

**Files:**
- Modify: `CLAUDE.md`, `feature-manifest.json`
- Create: an entry under `docs/solutions/`

**Test expectation:** none -- documentation only.

## System-Wide Impact

- **Callers of the renderer:** `Invoke-KokoroTTS`, and through it `Invoke-EbookPipeline` when the TTS engine is
  `kokoro`; the Summa's wrapper. Nobody else imports `kokoro_synth`.
- **Changed by default:** new Kokoro audiobooks read the shared file's words differently. Finished audiobooks
  do not change; an unfinished one that is started again is rendered from its beginning.
- **Unchanged:** Balabolka audiobooks, pauses, piece plans, the Kindle route.

## Risks & Dependencies

| Risk | Mitigation |
|---|---|
| The shared code changes a Summa module | All 277 compared before the switch (Unit 3) |
| A shared entry is wrong for some book | The guard, `--check`, and an empty setting to turn it off |
| Another session edits the Summa's files at the same time | Tell that session before Unit 3; the series' repository shows any change |
| Notes are lost when they shrink | Content goes into the series' repository and is committed first |

## Sources & References

- Related: EB-415 (PR #255), EB-409
- Related code: `tools/kokoro_synth.py`, `Invoke-KokoroTTS`
