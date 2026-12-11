---
title: EB-366 pilot — measuring a local model on a private file pile with the rules fixed in advance
date: 2026-12-11
category: best-practices
module: book_filer
problem_type: best_practice
component: tooling
severity: high
related_components: [development_workflow, testing_framework]
applies_when:
  - deciding from a sample whether a model's output is good enough to show or act on
  - measuring a model on files that may hold personal documents
  - a working session has to label or judge rows that no cloud model may read
  - a person's check is part of the design and may not get done
  - writing a sheet that a person is meant to fill in
tags: [book-filer, intake-pilot, preregistration, answer-key, privacy, local-model, blind-check, calibration]
---

# EB-366 pilot — measuring a local model on a private file pile with the rules fixed in advance

## Context

EB-366 Stage 0 asked one question before anything was built: can the local text model (`sb-chat`) read
the opening pages of a file in Downloads or the review pile and say what it is and where it belongs,
well enough for its answer to be shown as a suggestion? The piles hold personal documents next to
books, so no file's text could go to a cloud model unless Joe had cleared that row.

The pilot ran on 2026-12-11 over 338 rows: 121 key rows from Downloads and the review pile, and 217
books already on shelves. Both sources came out "show": 40 of 42 suggestions right as shown in
Downloads and 31 of 33 in the review pile, no non-library file shown as library material, and a
shelved-book miss rate of 7.0%. The plan and its dated log are
`docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md` (Unit 9). The numbers are in
`data/batch_reports/eb366-intake-pilot/summary.md` and the departures in `deviations.md` beside it.

This entry records the practices that held up, the ones that did not, and what the harness lacked.

## Guidance

### 1. Fix the order of events, and make each step leave a digest

The order was: freeze the design, build and seal the answer key, run, score. Each step wrote a digest
into a tracked file that was pushed before the next step began.

- The decision rules and their thresholds are read from the frozen design, never from code defaults.
- The scorer refuses a run whose code, taxonomy or scoring version differs from the freeze.
- The rule must be able to fail. Its tests show "show" and "do not show" both occurring.
- A change after results are seen is not applied to the first sample. It is judged on a further draw.

The scorer changed once, before the key was sealed, when a control book showed that a translator was
being scored as an author. The change got a new scoring version, Joe's word and a fresh freeze. A
prompt line meant to fix the same card was tried on the control and development rows, gave no gain and
some drift, and was not kept.

### 2. Prove the leak paths with the real tool before the real files

A canary check ran before any library file was read: two made-up documents, one sent down the cleared
path and one down the private path, each carrying a random token. A later session searched transcripts,
memory, hook logs, the notes vault and the model server's logs for the tokens.

The first real run of the check found a leak in the tool itself: `trial` printed every token, and each
canary's row id was built from its token, so the session running the check would have held the private
token in its own transcript. It was fixed in pull request #239. The unit tests had not caught it; the
real run did.

### 3. A session can label a private row from counts and filtered words

Sixteen private key rows had to be labelled, and Joe asked the session to do it. No Claude session read
them. A script on Joe's machine read each file with the harness's own reader and printed only:

- counts: pages, words, share of digits, share of short lines, chapter headings;
- how many of a fixed list of marker phrases occur, by group (a book's front matter, a paper's
  apparatus, forms, money, medical, legal, work, manuals, letters);
- for a few rows, the file's most distinctive common words.

The word list has three filters, and together they keep out names, numbers and anything peculiar to
one document:

```python
WORD = re.compile(r"[A-Za-z]{4,}")          # letters only, so no number

def bag(text, df, n_docs):
    # lower case wherever the word is counted, so no name
    tf = Counter(w for w in WORD.findall(text) if w.islower() and w not in STOP)
    # found in at least MIN_DF OTHER documents, so no word peculiar to this one
    scored = [(n * math.log(n_docs / df[w]), w) for w, n in tf.items() if df[w] >= MIN_DF + 1 and n >= 2]
    return [w for _, w in sorted(scored, reverse=True)[:45]]
```

The rule that turns counts into "library" or "not library" was written before it was tried, then tried
on the rows whose label was already known. It gave a verdict on 81 and was right on all 81, and gave
none on 12. A shelf picked from a word list alone was a shelf the key accepts on 10 of 12 known books.
Those two figures went into `deviations.md` with the labels.

### 4. Hide controls among the real items when a session makes a blind choice

Joe also asked the session to decide the 20 shelved disagreements (the model's shelf against the
present shelf). The same word lists were used, with ten control items mixed in under the same aliases:

- a control is a shelved book where the model's shelf is the present shelf, so the answer is known;
- its decoy is a shelf the run really confused with that shelf on another book;
- the alias map is written to disk and not printed, so the session cannot tell a control from a real
  item, or the model's shelf from the present one, until every choice is entered;
- near things are marked before the key is read.

The session was right on 10 of 10 controls and chose the model's shelf on 15 of the 20 (10 to 5 without
the five near things). Without the controls that count would have had no known accuracy.

### 5. Write departures next to the numbers, and say what each can change

`deviations.md` sits in the tracked report folder. Each item states what was planned, what was done,
what the affected number means now, and whether it can change a decision. The last part needs a
worked answer. Here the session had decided the kind of 41 of the 121 key rows, including all 35
non-library rows. The model showed none of those 35, so none is among the rows "right as shown" is
measured on, and neither decision can move. One figure does move (right over all true library rows,
40 of 47 to 40 of 62) and the file says so.

### 6. Assume the person's check will not happen

Joe cleared rows at the pre-screen himself. The design had four more jobs for a person: the 15 blind
labels, the rows a reader referred, the private rows, and the 20 shelved disagreements. Joe handed all
four to the session. The result is a model agreeing with labels written by a Claude reader and a Claude
session. The departures file says this in plain words.

Plan for it:

- Count the minutes each human step takes, and expect the longest ones to be handed back.
- Keep one human check that costs almost nothing, and put it where the person is already looking. For
  book intake that is the audit sample after each approved batch (requirement R36), not a sheet before
  the build.
- When a step is handed back, do it with a method whose accuracy can be stated, and record it as a
  departure the same day.

### 7. Fill in one line of every sheet before the run

The adjudication sheet the harness wrote has four columns: an item number, two shelves, and a blank
for the choice. It does not say which book the item is. Nobody could have filled it in. The plan's test
for the sheet checks that it hides which shelf is the model's, and nothing about whether a person can
use it.

Other gaps found only by using the output:

- `report.json` holds totals only. Every later question about single rows needed a session script
  that rebuilt the rows from the projection and the manifest.
- No command re-hashes the sampled files after the run, and none counts the choices on the sheet.
- The handoff prompt said the sheet held titles. It did not. The claim came from memory of the full
  report, not from the code.

## Why This Matters

- **The measurement decides a build.** Stage 1 shows the model's suggestions because of these numbers.
  A rule fixed after the results would have passed whatever the model did.
- **The piles hold personal documents.** One earlier slip in this work put a personal document's
  details into a session. Counts and filtered words gave enough signal to label a row and no way for a
  name or a number to come through.
- **A handed-back check is still a number someone will read.** Without the controls and the known-row
  trials, "the session decided" would be an unsupported claim inside a preregistered report.
- **Sheets nobody can fill fail silently.** The gap only shows when the person sits down with it, which
  is the most expensive moment to find it.

## When to Apply

- Before any pilot whose result gates a build: freeze, seal, run, score, with a pushed digest at each
  step.
- Whenever a session must judge rows it may not read: counts, marker phrases and filtered word lists,
  with the rule tried on known rows first.
- Whenever a session stands in for a person on a blind choice: hidden controls with realistic decoys.
- Whenever a plan depends on a person's time: one cheap check in the normal flow, and a stated
  fallback for the rest.
- Whenever a tool writes a sheet for a person: fill one line by hand before the real run.

## Examples

### What the pilot found about the model (inputs for Stage 1)

| Finding | Numbers |
|---|---|
| Kind (book, paper, non-library) is reliable | Right on every Downloads row with a card (66) and on 41 of 44 in the review pile |
| No non-library file was shown as library material | 0 of 24 and 0 of 11 |
| Files with no readable text are the main loss | 22 of 336 scored rows got no card: 19 scans, 3 over the reader's limit |
| EPUB is easier than PDF | Right on 30 of 31 and 10 of 10 true library rows, against 10 of 16 and 21 of 29 |
| Grounding costs more than it catches | It removed 26 right values (8 titles, 7 authors, 11 years) and caught 3 wrong ones |
| The model's shelf often beats the June keyword rules | On shelved books: same shelf on 119, another on 81; of 20 of those, the model's was better on 15 |
| No class of rows is safe to skim | Downloads lower bound 81.4% against 85%; the review pile has 23 rows against 30 |
| Opaque-named files are not covered | 2 and 3 scorable rows, against the 10 needed |

### Hidden controls, in outline

```python
# real items: the two shelves in the sheet's order; the key (which is the model's) stays unread
# controls:   a book where model shelf == present shelf, plus a decoy this run confused with it
decoy = rng.choice([s for s in confused[true_shelf] if s != true_shelf])
items = real + controls
rng.shuffle(items)                      # one alias sequence for both kinds
ALIAS_FILE.write_text(json.dumps(alias_map))   # written, never printed
# ... the session enters every choice, with near things marked ...
# only then: score the controls, and count the real items against the key
```

### Operating notes

- Real runs start from the main working tree. Code lands through a worktree branch and a pull request.
- Python's piped standard output is block-buffered, so a background run's log fills only at exit. Use
  the harness's `status` command for progress.
- `load_design` returns the design wrapped with its digest; the limits are under `["design"]`.
- The session's helper scripts live in `data/book_intake/session_tools/`, which is not in git. The two
  snippets above are the parts worth keeping if that folder is lost.

## Related

- Plan and log: `docs/plans/2026-12-09-001-feat-eb366-intake-pilot-plan.md` (Unit 9).
- Requirements for all four stages: `docs/brainstorms/2026-12-09-eb366-model-classified-book-intake-requirements.md`.
- Tracked report: `data/batch_reports/eb366-intake-pilot/` (`preregistration.md`, `summary.md`, `deviations.md`).
- [eb375-book-filer-actuator-first-apply-2026-06-07.md](eb375-book-filer-actuator-first-apply-2026-06-07.md) — the mover's safety model, which Stage 1 builds on.
- [eb355-book-filer-classification-metadata-accuracy-2026-06-02.md](eb355-book-filer-classification-metadata-accuracy-2026-06-02.md) — the keyword classifier whose limits led to this ticket.
- [eb361-vqa-grader-determinism-self-check-2026-06-02.md](eb361-vqa-grader-determinism-self-check-2026-06-02.md) — the repeat-run check this pilot's repeat check follows.
- Tickets: EB-366 (this work), EB-354 (epic), EB-380 (nightly sweep), INFRA-645 (a nightly job in ClaudeInfra that routed hook tasks to a paid model tier, found during this work).
