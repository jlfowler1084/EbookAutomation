---
title: "Review an extraction change paragraph by paragraph, not by totals: a word count hid lost prose"
date: 2026-12-22
category: best-practices
module: extract_tts_text.py reviews on the 45-book measurement kit (EB-435/EB-363, EB-428, EB-427, EB-386, EB-184, EB-388, EB-387, EB-462, EB-464)
problem_type: best_practice
last_updated: 2026-12-23
component: testing_framework
severity: high
related_components: [tooling, development_workflow]
applies_when:
  - reviewing a change that alters book HTML (tools/extract_tts_text.py and its helpers) before Joe's yes
  - a stream reports per-book totals (words, headings, linked notes) for a before and an after snapshot
  - a change adds text in some places (code kept, notes split out) and may drop it in others
  - writing a quick checker that compares HTML text with a PDF's text layer
  - an agent's numbers are about to be posted to Jira or a PR
tags: [measurement-kit, prose-loss, word-totals, note-links, running-headers, checker-bugs, extraction-review, eb-435, three-way-composition, counters, page-runs, split-words, property-test]
---

# Review an extraction change paragraph by paragraph, not by totals: a word count hid lost prose

## Context

On 2026-12-21/22 three extraction PRs were measured on a 45-book kit. It has 35 books chosen for their faults (the
10 baseline books among them) and 10 drawn at random from the library, each snapshotted before (master, label
`m0784`) and after.

- #296 (EB-435, EB-363): code in any monospaced face becomes a `<pre>` that keeps its indentation.
- #295 (EB-428): one-line notes set in a row become one paragraph each.
- #294 (EB-427): the chapter level is the largest heading size used on 3 pages or more, and back-of-book notes are
  paired run by run.

The streams reported per-book totals (words, h1/h2/h3, linked and unlinked notes), and the totals looked good every
time. Six things that mattered were found only by checks one level below the totals. The kit's tools lived in the
session's scratch folder; what each check counts is described here so it can be rebuilt.

Sections 7 to 9 come from the merges that followed: #301 (EB-386), #302 (EB-184), #304 (EB-388), the final trace of
master against the base, and #305 (EB-387), which the kit held back for Joe.

## Guidance

### 1. Check that every prose paragraph of the before-run is still there, whole

A word total nets gains against losses. The first version of #296 lost 4 sentences of the Python Crash Course book
(kit key `matthes`) while gaining 742 tokens of code, so the book's word count went up. The cause was the
zero-heading bookmark fallback, which replaced the first `<p>` after a page anchor with a heading.

The check that caught it: take every prose paragraph of the before-run (a `<p>` of 12 words or more, with none of
`{}();=<>`), normalise spacing and quotes, and test whether it occurs whole in the after-run's text. It reported 4
missing paragraphs. After the fix (test first, `c066f19`) it reported none in 45 books, apart from two cases
checked against the PDF: one paragraph split around a code block, and three table rows that now follow the page
where master had them wrong.

### 2. Check new prose against the source, and for duplicates

Run the same check the other way: every prose paragraph that the after-run has and the before-run lacks. For each,
ask whether it is in the PDF's text layer (whole, or else by 8-word windows) and how many times it occurs in the
after-run. On #296, matthes had 24 such paragraphs (509 words). 23 share no 8-word stretch with master's text, all
24 are in the PDF, and each occurs once. So master had lost them and the branch brings them back; it neither
invents nor repeats text. In r05, all 7 new paragraphs (4 of them prose by this rule) occur once each.

### 3. Check the checker on a known case

The first run of that check said 6 of the 24 paragraphs were nowhere in the PDF. They were there. The checker's
normaliser stripped `<...>` as HTML tags from the PDF's plain text as well, and in a Python book every `<` in code,
together with the next `>`, cut out everything between them, prose included. Normalising ligatures (NFKC) changed
nothing. What found it was printing two of the six beside their PDF pages (158 and 171) and seeing both there. With
tag stripping kept to the HTML side, 23 of the 24 matched whole or by every window, and the last by 3 of 4.

- "Not in the source" from a checker is a claim: open one case on the page before believing it.
- Normalise HTML and PDF text by separate rules. The PDF's text has no tags, and a code book is full of `<` and `>`.

### 4. Judge note links by where they land, not by how many

Count each linked note by the distance from its reference to the note: same page, next page, 2 to 5 pages on,
more than 5, or an earlier page. A footnote's note sits on its reference's page or the next one; a link that goes
back or far ahead is usually wrong.

- block1 under #294 lost links overall (1,582 to 1,530), yet same- or next-page links rose (520 to 548) and
  earlier-or-far links fell (1,039 to 952). It had fewer links, not worse ones.
- Under #295, all 118 links r09 gained and all 37 it lost were on the reference's own page.
- The same look exposed two faults already on master: block1 pairs footnotes along a chain, with 1,039 of 1,582
  links going back or far ahead (EB-440). someAuthor's 719 links reach only 123 anchors, one per note number
  across chapters that restart their numbering (EB-439).

### 5. Read the headings that changed level, and count where running headers sit

- **Headings:** an h1 count that rises looks like better chapter detection. Under #294, reading the list of
  headings newly promoted to h1 showed most of them false on scans with a hidden OCR layer. Kass had about 20 false
  of 28 new h1s, Phoenix 8 of 8, Pegis about 8 of 9 and Wilson 3 of 3: the false h3s that EB-434 describes,
  promoted.
- **Running headers:** #295's PR said r09's header count was unchanged. That held for paragraphs made of a header
  alone. Counting every title-plus-page-number header in the text by position told a different story:

  | r09 running headers | In the text | At a paragraph start | Inside a paragraph | Right after a word, comma or hyphen |
  |---|---|---|---|---|
  | master | 198 | 150 | 48 | 38 |
  | #295 | 204 | 132 | 72 | 60 |

  A header inside a sentence is what a reader, or the TTS voice, stumbles on. The underlying fault (title-case
  headers kept in the text; the EB-370 detector sees only capitals) is EB-441.

### 6. Re-run every number yourself before it is posted

Every stream number posted to Jira or a PR was measured again with the kit first. That caught the masked loss in
(1) and an "18 changed books" that was 17 books plus one book's warning count.

The kit also keeps comparisons honest about its own code. Each snapshot records hashes of the counting code it
used (the main tree's `tools/test_pipeline.py` and `tools/batch_qa.py`), and the per-book diff refuses ("COULD NOT
ASSESS", exit 2) to compare two labels counted by different code. #296 changes those counters (it stops counting
double spaces inside `<pre>`), so every label is recounted after it merges.

### 7. When two changes touch the same book, compose them before merging the second

#294 was merged after #295, and both had changed block1 and deadsea. The question is whether the combined output is
each change's own edit and nothing else. `compose3.py` answers it per book: a three-way `git merge-file` of master's
output (base), master plus the first change (A) and master plus the second (B) must give exactly the output of master
plus both (AB).

- At line level, 43 of 45 books composed exactly.
- Mask counters that renumber before judging the other two (`--norm-ids` turns the digits in `id` and `href="#..."`
  into a mask). Deadsea then composed exactly: the second change had only renumbered `heading_N` ids.
- For note links, compose per reference (`links3.py`): which note each reference reaches under base, A, B and AB. In
  block1, 40 references were re-pointed by both changes: 25 took #294's result, 3 took #295's and 12 took neither. One
  that only #295 re-pointed broke in the combination. In the combined run, 26 of these 41 reach a note with their own
  number and 15 are unlinked, 14 of them as #294 left them. By page distance, the combined run sends one more link to
  an earlier page than the two changes do apart.
- Calibrate first. Four identical labels must compose exactly. Dropping one change from AB must fail exactly the books
  that change touches (without #294, Versluis and Return of the Gods fail and Fate of Empires still composes).

### 8. Make sure the kit measures what you think it does

- **Corpus mode is skipped in a worktree.** The test-corpus PDFs are gitignored, so a worktree runs without them and
  says nothing. Copy the PDFs in for the run and delete them afterwards. Never junction them (CLAUDE.md, the
  2026-04-22 data loss).
- **A cache hit changes the output.** `validate_against_baseline.py` and `recapture_baselines.py` do not pass
  `--no-cache`. The extraction cache (`data/ebook_patterns.db`, keyed by `_PIPELINE_HASH`) lives in each worktree,
  and a cached run placed figures differently from a fresh one. Run both in a fresh worktree.
- **Calibrate a checker on controls before its first real run.** `pics_only.py`'s first version read bit depth from
  the saved PNGs, and none of kass's 755 pictures is 1-bit as a file. The bit depth exists only in the PDF. Four
  controls found this before any verdict: an identical pair, a text-only change, one 1-bit page-text picture removed
  and one JPEG removed.
- **The base can move between test and merge.** #303 (one test file) landed after #302's checks, so a squash would
  have landed a tree no one had tested. Read `origin/master` just before merging. If it moved, merge it in, test that
  head, and merge with `--match-head-commit`.
- **Compare a page change over the run of pages, not page by page.** #305 (EB-387) regroups the lines of two-column
  pages, so a paragraph that runs over a page turn moves words between two pages. The page check compares the letters
  (every character but spaces and hyphens) over each run of consecutive changed pages: a run with the same letters is a
  move, and a lost or changed word still shows. A changed page that is not the change's own, nor next to one, is a
  finding. Nine invented controls, before any real book, gave the expected verdict each time.
- **Mask what is numbered through the book.** One heading inserted early renumbers every later `heading_N` id, and
  Codex showed 107 pages changed by ids alone.
- **Take every log line of a book read in chunks.** The extractor reads a long book in chunks and logs one line per
  chunk. A check that read only the first line called the pages of later chunks unexpected (block1, kass, pegis).
- **Match a snapshot to its code by hash, not by ancestry.** Integration branches merged PR branches into master, and
  the PRs were squash-merged, so no snapshot's head is an ancestor of the master commits after it. The extractor hash
  each snapshot recorded, matched against every master commit's file as checked out (CRLF), put the snapshots in one
  chain: base, EB-144, G (EB-435/363), H (EB-428), I (EB-427), EB-386, EB-184. Each of the 29 books that differ from the
  base to the final master was changed by a named step, and none was changed and changed back.
- **A diff's "changed runs" counts places, not paragraphs.** genesis6 under #295 had 530 changed runs and 2,563 more
  paragraphs. A draft note said "530 more paragraphs"; re-checking it against the kit caught it.

### 9. A counter is a model of what a reader sees: check what it counts

EB-388 changed two counters. One tested change measured it: the same 45 HTML files read by the old and the new
counters, with no new extraction. Every changed count was split into named parts. A count that rose, or any other
field that moved, would have stopped it.

- Double spaces went from 322 to 4. 203 pairs, in 10 books, were a space on each side of an inline tag (`sup` 152,
  `em` 94, `strong` 14), which no reader sees. 115 were in Sherlock.
- A diagnosis had called Sherlock's runs "double spaces the source EPUB has". Read one by one, 34 of its 38 runs (115
  pairs) were the indentation of wrapped lines in the HTML source, all in the Project Gutenberg header and licence.
  The 4 left are real.
- Ligature splits went from 78 to 73 on master's HTML. The 5 removed were all `Th<em>e`: an italic title's first
  ligature outside its `<em>`. That is a real fault, but not a split, and it is now EB-454. On the kit before #301 the
  same change read 100 to 95, because #301 had not yet joined most splits in the extractor. Measure a counter change on
  the master it will land on.

### 10. A before-and-after comparison cannot see a fault that is on both sides

Every check above compares a branch with master. A word that both lose is equal on both sides, so nothing reports it.
That is how EB-462 stayed hidden through every kit review: `_fix_ligature_splits` rebuilt a joined word from each piece's
first run of A-Z and dropped the rest, so a hyphenated word lost its middle and a year before an "s" lost its figures.
Master did it in 43 of 49 text-layer books, at 1,154 places.

- **What exposed it:** #305 moved lines on one page of Schurer, so the word before the fault changed and the same
  loss came out differently on the two sides. The first reading called it "noise", because the word was also missing from
  the branch's earlier snapshot. A difference that has no named cause is a finding, not noise.
- **The check that measures it** compares one side with the source. Run the PDF's own text layer through the function
  under suspicion, and count the places where letters or figures go in and do not come out. Then confirm each place in the
  real HTML of master, because later phases may repair it or never reach it. The first count here was 1,161: seven
  places had a margin number between the two halves in the text layer only.
- **Give a text-cleaning step a property test:** letters and figures in must equal letters and figures out, for every
  recorded phrase, apart from the substitutions the step names. That test needs no expected output, and it finds the next
  loss as well.
- **Measure what the stricter rule stops doing.** The first fix lost nothing, but it also refused joins that only dropped a
  stray mark, and some of those then read worse than on master. Splitting the changed phrases by what was at stake (letters
  and figures, or marks only) showed it, and the rule was narrowed.
- **A replay of single steps does not see steps that build on each other.** For EB-464, every recorded join was replayed
  under the new rule and the result looked complete. The full 50-book run then left "result" in pieces in CSAPP: the old
  suffix rule had joined "re s" to "res", and a later join had finished the word. Use a replay to choose between rules, and
  the full run to accept one.

## Why This Matters

Joe says yes to an extraction PR on the numbers posted with it, and a fix for one book has broken others before
(CLAUDE.md, Regression Prevention). A total is the wrong unit for text loss whenever a change also adds text: code
kept in `<pre>`, notes split out, headers left in. A wrong checker is as costly as no checker. Six restored
paragraphs looked invented, and had the error run the other way, lost text could have looked restored.

## When to Apply

- Before posting a verdict on any change to the Kindle HTML extractor that the kit shows changing a book's HTML.
- When a word count rises on a change meant to add text: check that nothing was dropped elsewhere.
- When note-link counts fall: look at where the links land before calling it a regression.
- When a checker reports text missing from the source: show one case on its page first.
- When a second change touches books the first one changed: compose the two before merging the second.
- When a change moves text between pages: compare letters over each run of changed pages, not page by page.
- When a counter changes: read the same HTML with the old and the new counter, and name every part of the difference.

## Examples

`matthes` under #296, before and after (counts only):

| | master | first version | final (`bc8b574`) |
|---|---|---|---|
| words (kit count) | 186,008 | up | 187,056 |
| `<pre>` blocks (words in them) | 0 | | 1,159 (20,254) |
| words outside `<pre>` | | | 19,206 fewer |
| h3 | 275 | | 155 |
| master's prose paragraphs missing | | 4 | 0 (one split, explained) |
| new prose paragraphs, in the PDF, once each | | | 24 of 24 |

## Related

- `docs/solutions/best-practices/measurement-harness-null-equals-null-false-agreement-2026-12-12.md`: a harness
  that counted failed calls as agreement; read the raw log on the smoke run.
- `docs/solutions/eb367-running-header-bleed-html-path.md`, `docs/solutions/eb370-header-bleed-batch-guard.md`:
  header-bleed detection, which sees capitals only.
- `docs/solutions/logic-errors/chapter-detection-books-with-no-chapters-eb383-2026-12-19.md`: EB-383's F2, which
  #294 completes.
- Plan: `docs/plans/2026-12-21-002-fix-local-backlog-after-audit-plan.md`.
- Tickets EB-435, EB-363, EB-428, EB-427, EB-439, EB-440, EB-441, EB-386, EB-184, EB-388, EB-454, EB-387, EB-462 and EB-464;
  PRs #294, #295, #296, #301, #302, #304, #305, #310 and #312.
