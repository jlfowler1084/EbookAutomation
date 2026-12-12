# EB-366 intake pilot: departures from the preregistered design

`preregistration.md` is rendered by the harness and says what was planned. This file says where the
pilot, as run, differs. Read it with any number in `summary.md`. Counts and dates only; no file is named.

## 1. The blind labels are not Joe's (2026-12-11)

**Planned:** Joe labels 15 cleared key rows from the opened file without seeing the reader's label. At
least 13 of 15 must agree with the reader, or the key is not used for decisions.

**As run:** on Joe's instruction ("fill the sheets with your recommendations and then proceed") the 15
blind labels were written by a second reader, a separate Claude session on the same model as the first,
and settled by the working session where the two reads differed. The harness stores them as Joe's.

**What the number means now:** the seal's "blind agree" count is the agreement between two reads by the
same model. It shows the reader is repeatable. It does not show that a person agrees with the reader,
and it says nothing on whether Joe would accept the shelves the key lists. Three of the 15 picks are
rows the first reader had referred; on those the two labels compared are the same record.

**Other checks on the reader that do stand:** two readers on one batch of 3 rows agreed on every field;
two works that sit in the sample twice came back the same from different readers; of the 75 firm records
whose packet has text, the title is in the packet word for word in 66, and all or all but one of its
words in 7 more.

## 2. Rows whose kind was the session's recommendation, not Joe's own call (2026-12-11)

The guide makes "library material or not" Joe's call on every row a reader refers. On the same
instruction the session decided 23 referred rows and the 2 personal documents a reader had flagged:

- 15 numbered study guides of one online course, 1 to 12 pages each: non-library documents.
- 2 one-page forms, 1 saved chat transcript, 1 provider leaflet, 2 personal documents: non-library.
- 1 official report, 1 single chapter, 1 long scholarly work, 1 documentation set for server software:
  library material, each a book.

The 15 study guides are 12% of the 121 key rows. If Joe would shelve them, every number that counts
non-library rows moves.

## 3. Rows returned to private after packets were written (2026-12-11)

The harness has no command for this. Two cleared rows that a reader found to be personal documents were
returned to private with the harness's own function, and the 15 blind picks were then drawn again by
seed, as the harness does whenever the cleared pool changes. No blind label had been given.

## 4. The 16 private rows no reader saw were labelled by the session, not by Joe (2026-12-11)

**Planned:** Joe labels every private row himself.

**As run:** Joe first chose to label them, then asked the session to fill them in "based on the data".
No Claude session read these files. A script on Joe's machine read each one with the harness's own
reader and printed counts and yes/no markers only: pages, words, how many of a fixed list of marker
phrases occur (a book's front matter, a paper's apparatus, forms, money, medical, legal, work, manuals,
letters), and which pattern-check codes hit. For four rows it also printed a filtered list of the row's
frequent words: lower case only, letters only, and found in at least 5 cleared packets, so it can hold
no name, no number and no word peculiar to one document.

**The labels:** 14 non-library documents and 2 books, each book with a best shelf and one other. Name
quality is the draw's name class, which the harness itself uses for a private row labelled at the
pre-screen. No title and no author, so the scorer checks kind and shelf only on these rows ("name
fields not checked").

**How far to trust them:**

- *Library or not, from structure.* The rule was written before it was tried, then tried on the 93
  cleared rows that have text and a kind in the key. It gave a verdict on 81 and was right on all 81
  (65 library, 16 not), and gave none on 12. The 16 are nearly all the study guides of item 2, so this
  is thinner than the count suggests.
- *On the 16 private rows* the rule said not library for 12 and library for 2. It gave no verdict on a
  40-page row, whose word list is that of a guide to an employer's benefits, and none on a 2-page scan
  with no text, which was pre-marked private by its name. That scan is the weakest call of the 16.
- *A shelf from a word list alone.* Tried on 12 cleared books drawn by seed, under aliases: 10 of the 12
  picks were a shelf the key accepts, 1 had an acceptable shelf only among the others listed, and 1
  could not be told because its list held no subject words.
- *Name class for name quality.* The two are the same on 78 of the 80 reader records.

**Effect:** with item 2, the kind of 41 of the 121 key rows is the session's call and no person's.

## 5. The 20 shelved disagreements were decided by the session, not by Joe (2026-12-11)

**Planned:** Joe looks at 20 shelved books where the model's shelf is not the present shelf and picks
the better shelf of the two, without knowing which is the model's. It is the one human check in the
design.

**As run:** after the score Joe asked the session to make the 20 choices ("I can always come back to it
later if I notice any issues with filing"). No Claude session saw a title, a file name or a passage. A
script on Joe's machine read each book with the harness's own reader and printed the two shelves and the
book's most distinctive common words: lower case only, letters only, and found in at least 5 other
shelved books. The sheet's `joe_choice` column is still blank.

**How far to trust the choices:** ten control items were mixed in under the same aliases, so the session
could not tell them from the real ones. Each is a shelved book where the model's shelf is the present
shelf, with a decoy shelf beside it (9 a shelf the run confused with it on another book, 1 a neighbour
in its section). The session picked the agreed shelf on 10 of 10.

**The choices:** the model's shelf on 15 of the 20, the present shelf on 5 (75%, 53.1 to 88.8%). Five of
the 15 were marked as near things before the key was read; without them it is 10 to 5.

**Effect:** none on a decision. The shelved rows enter the decisions through the miss rate only, and a
disagreement is not a miss. The pilot now has no check by a person at all.

## 6. A second build, the Spark, run on the frozen design with the private rows withheld (2026-12-12)

**What the design said:** one build, the Blackwell, asked about every sampled row.

**What happened:** EB-403 R2 (EB-406) asks a second build the same frozen design (`4018c3f78668`)
against the same sealed key (`2a6b14f366b5`). That build is the DGX Spark's FP8 Qwen Flash
(`sb-flash-unc`, identity `2edc6cd49940`, run `u20261212-142949-586f7bde`). Private material may
not go to the Spark (R13), so every row whose pre-screen decision is private is withheld before any
request. Joe attested the Spark was otherwise idle (`--quiet-attested-by Joe`).

**Counts, from `preflight --machine spark`:**

- **Total:** 320 rows compared, 18 withheld (the 16 no reader saw, plus the 2 a reader returned to
  private).
- **Downloads (key):** 62 compared, 9 withheld. Non-library: 16 compared, 8 withheld.
- **Review pile (pilot):** 41 compared, 9 withheld. Non-library: 3 compared, 8 withheld.
- **Shelf (shelved):** 217 compared, 0 withheld.

16 of the 18 withheld rows are non-library. The comparison keeps 19 of the key's 35 non-library rows,
15 of them one online course's study guides, and no personal documents. The non-library clause is
therefore thin and skewed toward one kind of document.

**How it is judged:** the scorer is unchanged. Withheld rows count as unassessed, so the Spark's own
score is **provisional by the frozen rule**, with its non-library figures withheld. It goes to
`summary-spark-<fp12>.md`. The R2 gate is a separate paired comparison (`compare`) on the rows asked
of both builds and left out of neither. The margin was frozen before the run:

- **Per source:** the Spark's right-as-shown count is at most 2 below the Blackwell's.
- **In total:** its non-library-shown-as-library count is at most 1 above the Blackwell's.
- **Untested clauses:** a clause that could not be tested gives "could not assess", not a pass.

**Effect:** none on this pilot's decisions. `summary.md` and the Blackwell run folder are not
touched. The result is recorded on EB-403 and written counts-only to
`data/batch_reports/eb403-spark/r2-compare-<stamp>.md`.

## What these departures can change in `summary.md` (added after the score, 2026-12-11)

- **Neither "show" decision.** The decision is taken on the rows where a suggestion is shown. The model
  showed none of the 35 non-library rows, so no call under items 2 and 4 is among them. If the 15 study
  guides were library material, Downloads would still be 40 of 42 right as shown, with 0 of 9
  non-library rows shown. At most 4 shown rows rest on a kind or shelf the session chose (1 in
  Downloads, 3 in the review pile); with all 4 counted wrong the shares are 39 of 42 and 28 of 33, and
  both sources still pass.
- **"Right over all true library rows" does move.** With the study guides as library material it
  falls in Downloads from 40 of 47 to 40 of 62.
- **What no number here shows:** that a person agrees with the key. "Right as shown" is the local
  model's agreement with labels written by a Claude reader (79 rows) and by the session (41 rows). The
  20-row sheet of shelved disagreements was the only human check in the design, and the session filled
  that too (item 5).

## The key as sealed (2026-12-11)

Digest begins `2a6b14f366b5`, 121 rows. Blind agree 14 of 15, 1 overridden, key check passed; read item 1
for what that count is. By who wrote the record: 79 by the first reader, 1 by the second reader where
the blind check put its label in place of the first reader's (the form of a title), and 41 entered as
Joe's on his instruction (items 2 and 4). By kind: 84 books, 2 papers, 35 non-library documents. All 35
non-library rows are the session's call.
