---
title: "feat: EB-496 stage 1, a contact sheet of the converted books' covers"
type: feat
status: active
date: 2026-12-23
origin: docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md
ticket: EB-496
---

# feat: EB-496 stage 1, a contact sheet of the converted books' covers

> **Revised by the document review (2026-12-23).** Six reviewers read the first version against the code.
> It was cut: the record of answers across sheets is gone, and with it carried answers, stale rows, a
> `status` command and the ISBN check. Three faults were mended: a file Calibre cannot read would have
> shown as "no cover" and been ticked; a page opened again after saving would have lost Joe's answers;
> and the plan said no cover leaves this machine while its own first guess sends them to a hosted model.
> One decision was Joe's, and he made it the same day: the session looks at the covers, and the books he
> compiled himself are left off the pages it reads.

## Overview

Nobody knows how many of the 92 converted books have a poor cover, or what kind of books they are. This
plan builds the sheet that answers it: one local page with every Kindle file's own cover, title and
author, a first guess already ticked, and a way for Joe's answers to come back as a file a later stage
can read. The tool changes no book, asks no site and asks no model. The first guess is made by the
session, which is a hosted model: by Joe's decision it looks at every cover but those of the books he
compiled himself. The later stages of EB-496
(lookup, generation, applying, undo) are planned after Joe has ticked the sheet (see origin:
`docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md`).

## Problem Frame

`Convert-ToKindle` takes page 1 of a PDF as the cover, and on some scans page 1 is a library slip or a
blank page. Joe chose to judge the covers himself on a sheet with a first guess ticked, and to size the
rest of the work by what he ticks. Two questions of the origin document (2 and 3) wait for those counts.
Its question 1, whether a mailed cover shows on the Kindle, is a test of its own after this stage.

What the sheet has to get right, from the origin document and from this project's earlier sheets:

- It shows the cover the Kindle file itself carries. `data/covers/` is not a list of the books: it holds
  pictures of bench runs too, and 11 Kindle files have no picture there.
- It shows the title and author the file itself holds, because those are what a lookup and a cover's
  type would use, and many are wrong or missing.
- Joe's answers must belong to the rows he saw, and a second save must not lose the first. An earlier
  sheet in this project accepted a verdict made on other rows; another could not be filled in at all
  (`docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`, section 7).
- The files the tool writes stay on this machine and out of the repository.

## Requirements Trace

- **R1** (a sheet for every Kindle file in `output/kindle`, with its own cover and stored details, a
  first guess ticked, Joe corrects, only ticked books change): Units 1 to 5.
- **R21** (the first guess is made once, by eye, in the session that makes the sheet; no judging
  software): Unit 2 gives the session proof pages to look at, Unit 3 a command to record what it saw;
  Unit 5 is the look itself.
- **R22** (title and author exactly as later stages will use them; Joe can correct them on the sheet; a
  missing or placeholder one is marked): Unit 1 reads and marks them, Unit 3 shows them as fields, Unit 4
  records the corrections and says for each ticked book whether its details are usable.
- **R26** (the sheet can be made again for the books converted since the last one): `build --new`, by
  the time each file was last written. No record across sheets is kept.
- **R27, the sheet's half only** ("can be marked as his own, on the sheet"): one more tick on the page,
  recorded with the answers. The origin's stage-1 line names R1, R21, R22 and R26; this half of R27 is
  added there when the origin is next revised.
- **Limits kept by the tool:** it sends no request and asks no model (R18, R19), and what it writes
  stays out of the repository (R19). No software judges a cover.
- **A limit the stage does not keep as the origin words it:** R19 names Calibre's lookup as the only
  request that leaves the home network. The by-eye guess of R21 is made by a hosted model, so the proof
  pages it reads leave this machine. Joe decided it (2026-12-23): the session looks, and the books he
  compiled himself are left off those pages. The origin's R19 and R21 now say so.
- **What the stage is for:** the counts that decide the origin's questions 2 and 3 and how much of the
  later stages is built. Unit 4 prints them, and Unit 5 adds the kind of each ticked book.

## Scope Boundaries

- No book is changed. Nothing in `output/kindle` is written, renamed or removed.
- No lookup, no image model, no R9700, no mail, no Kindle.
- No software judges a cover. One fact is ticked by the tool: a file that holds no cover at all.
- Only Kindle files directly in `output/kindle` are rows. Bench runs elsewhere, `data/covers/`, the saved
  HTML and the wider library are not read.
- No record of answers across sheets. Each sheet stands alone, and a later stage takes Joe's answers
  from the sheet's own folder.
- `tools/junk_metadata.py` is not changed. It also steers the pipeline and the filer, and a change to
  what the filer derives needs Joe's sign-off.
- No ISBN is read or checked. The origin found one usable ISBN in the pattern database, and the lookup
  is a later stage.
- The sheet does not offer a book's own first pages. That is the origin's question 3, decided on this
  sheet's counts.

### Deferred to Separate Tasks

- The later stages of EB-496 (R2 to R20, R23 to R25): planned after Unit 5, on the counts.
- The two defects the review found (the ISBN pattern that reads 12 of 13 digits, the pooled pictures
  folder beside the saved HTML): tickets of their own, not filed yet.
- What identifies a book from one conversion to the next (the origin's deferred question on R14). This
  stage needs no answer to it: see *Key Technical Decisions*.

## Context & Research

### Relevant Code and Patterns

- `module/EbookAutomation.psm1`, `Get-EbookOwnDetails` and `Export-EbookOpf` (EB-475): how a file's own
  title and author are read. Calibre gets a copy under a neutral name, because it fills a missing title
  from the file name. The details are read from the OPF it writes, not from the lines it prints, which
  come in the console's code page. "Unknown" (Calibre's word), "Untitled" (the extractor's) and the
  copy's own name count as none, whatever their case, and each author is tested before the authors are
  joined with " & ". With no title left the function returns nothing at all, the author included.
- `tests/Send-ToKindle.Email.Tests.ps1`: a test that mocks `Export-EbookOpf`, and one that makes a tiny
  book with the installed Calibre and is skipped without it. Both shapes are reused here.
- `tools/junk_metadata.py`: `is_junk_title`, `is_junk_author`. It does not call "Unknown" junk, and it
  passes a two-word account name such as "Dads Computer".
- `tools/text_check_book.py`: the pattern for a tool whose output holds book content. Reports go to
  `%LOCALAPPDATA%\EbookAutomation\<name>\` (found through `llm_calllog.default_path().parent`), an
  environment variable or an option moves them, stdout is one JSON line of counts and codes, exit codes
  are 0/1/2/3, and the book is copied to a short name before Calibre sees it.
- `tools/book_filer/cli_common.py`: `ExitCodeParser` (a usage error exits 3, not 2) and `run_guarded`
  (no text from a file reaches the console through a failure).
- `tools/book_filer/intake_sheet.py`: the EB-402 sheet. It refuses to overwrite cells Joe typed that are
  not yet recorded, and escapes every cell.
- `tools/proc_tree.py`: the job object that stops a child process and everything under it. It has no
  "run with a time limit" call; `run_with_tree_kill` in `tools/scan_bench.py` and `run_captured` in
  `tools/test_pipeline.py` are the two runners built on it.
- `config/settings.json`: `paths.kindle` (`output\kindle`) and `paths.calibre` (`ebook-convert.exe`;
  `ebook-meta.exe` stands beside it). `requirements.txt` already has Pillow.
- `tools/extract_tts_text.py`, `_compute_pipeline_hash`: the hash EB-494's report compares covers seven
  named files. This plan touches none of them.
- `tools/text_layer_bench.py` gives `Convert-ToKindle` its own `-OutputDir`, so EB-494's runs do not
  write into `output/kindle`. `tools/test_pipeline.py` (`run_kfx_conversion`) gives none, so a full
  regression run from the main tree writes its corpus books there again.
- `module/EbookAutomation.psm1` passes `--pubdate` to Calibre when it knows the year, so a Kindle file
  may hold one.

### What the review checked on this machine (2026-12-23)

- The real folder holds 92 `.kfx` files and no `.azw3`, 1.9 GB together; six are over 50 MB and the
  largest is about 750 MB. Six names begin with `SB_`. 14 files were written in December.
- Calibre's `ebook-meta`, given a file that is not a book (tried on two invented files, one named
  `.kfx` and one `.epub`): it ends with exit 0, writes an OPF whose title is the copy's own name and
  whose author is "Unknown", and writes no cover. It took `--to-opf` and `--get-cover` in one call.
- For an EPUB with no cover picture, `ebook-meta --get-cover` saves a rendering of the first page unless
  `--disallow-rendered-cover` is given (from its own help text).
- Not checked: any real Kindle file. Unit 1 begins with that.

### Institutional Learnings

- Fill in one row of a sheet by hand before the real run; give a command that counts the answers
  (`docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`, section 7).
- Assume the person's check will not happen: count the minutes it takes and keep it where he already
  looks (same document, section 6). A choice made by a session has a known accuracy only with hidden
  controls (section 4).
- The words a sheet writes and the words its reader accepts must be one definition
  (`docs/solutions/eb355-book-filer-classification-metadata-accuracy-2026-06-02.md`, lesson 6).
- An answer is usable only when it carries the digest of what it was given on
  (`docs/solutions/eb375-book-filer-actuator-first-apply-2026-06-07.md`).
- No console line and no id may be built from a title or a file name: a canary run found a tool printing
  them where its unit tests had not (`eb366`, section 2).
- Do not glob the output folder: `output/kindle` also holds `*_visual_qa_report.json` files, and
  `.intermediates` holds stale files (`docs/solutions/eb377-phase3-50book-regression-sweep-2026-06-07.md`,
  lesson 6; `docs/solutions/scrum-282-vqa-baseline-methodology.md`, lesson 4).
- Calibre can end with exit 0 and an empty file: judge the file, not the exit code
  (`docs/solutions/scrum-290-a2-pilot-findings.md`, lesson 3).
- A missing answer is "could not read", never a value
  (`docs/solutions/best-practices/measurement-harness-null-equals-null-false-agreement-2026-12-12.md`).
- Escape every value put into a page built from strings
  (`docs/solutions/security-issues/xss-unescaped-session-id-fastapi-fstring-templates-2026-05-15.md`).
- Switch each rule off once and see its test fail; test across the seam, from the sheet written to the
  answers read back
  (`docs/solutions/best-practices/pictures-of-a-scanned-book-are-cut-from-the-scan-by-rule-2026-12-18.md`,
  `docs/solutions/best-practices/layout-of-a-scanned-book-is-decided-from-the-whole-book-2026-12-17.md`).
- Book names with a curly apostrophe did not survive Git Bash: read paths inside the program and pass
  only ids through a shell
  (`docs/solutions/best-practices/decide-the-ocr-route-once-from-text-on-every-page-2026-12-19.md`).

### External References

None. The work uses Calibre's `ebook-meta` as the module already does, Pillow and the standard library.

## Key Technical Decisions

- **The sheet is one local page; the answers come back as a file the page saves.** A page shows 92
  covers, and Joe can open it whenever he likes, with nothing running. A local page cannot write to disk
  by itself, so "Save my answers" hands the browser a file to save, and `take` reads that file. Not
  chosen: a small local server or a `tkinter` window that saves each tick (a program has to be started
  and kept running while Joe ticks, and the answers still need `take`), and a spreadsheet as for EB-402
  (no pictures).
- **The answers file names every row and carries the digest of the rows.** `take` refuses a file made
  on other rows. An unticked row is not proof that Joe judged its cover good, so the page also asks one
  thing at saving, "I looked at every cover", and `take` reports the answer.
- **A later save replaces an earlier one only when it started from it.** A page opened again starts from
  what it was written with, not from what Joe saved. So: after `take`, the page is written again with
  the taken answers as its start; the page can load an earlier saved file and go on from it; and each
  save names what it started from and which open page made it. `take` refuses a save that would replace
  earlier answers it did not start from, unless it came from the same open page.
- **The script that builds the answers file is defined once.** The page embeds it, and the tests run the
  same text under Node and give its output to `take`. That tests the seam without a browser. What the
  page's own code does (gathering the ticks and fields of each row) is checked once by hand, in Unit 5.
- **Python reads the file's own details by the rule `Get-EbookOwnDetails` uses.** The later stages (the
  lookup, the cover's type) are Python and need the details and the cover of one file at a time, and
  `Get-EbookOwnDetails` does not read covers. So there are two readers of one rule, and one set of OPF
  files that both test suites read keeps them equal. They differ in one place on purpose: with no title,
  PowerShell returns nothing, and Python still gives the author.
- **"Missing" on the sheet is: empty, "Unknown", "Untitled", the copy's own name (whatever the case), or
  junk by `tools/junk_metadata.py`.** The first four are `Get-EbookOwnDetails`'s rule; the last is R22's.
  The rule passes "Dads Computer", so a title or author without a mark is not thereby right.
- **A file is "not read" when Calibre gave back nothing of its own:** no title but the copy's name, no
  author, no cover. That is what Calibre returns for a file it cannot read, with exit 0. A real book
  with none of the three looks the same, and is better shown as not read than ticked. A file with a
  title or an author and no cover is `no_cover`.
- **A file with no cover is ticked by the tool.** There is nothing to judge. Every other tick on a fresh
  sheet comes from the by-eye guess or from Joe.
- **No record is kept across sheets, and R26 goes by time.** The first version identified a file by its
  bytes and kept a ledger of answers. But bytes change without a new book: a full regression run writes
  its corpus books into `output/kindle` again, so answered books would have come back on every later
  sheet. What identifies a book across conversions is the later stages' question (R14). `build` takes
  every Kindle file; `build --new` takes those written since the newest sheet was built. A book written
  again by a regression run comes on that small sheet once more, and Joe leaves it.
- **Each row still records the SHA-256 of its file and of its cover.** They bind an answer to what Joe
  saw, so a later stage can refuse a file that was converted again in between.
- **The session looks at proof pages.** `build` lays the covers out about twenty to a page with each
  row's id under it. The session reads those pictures and records with `guess` what each shows: a tick
  with a reason from a fixed list, or a mark "look at this one" without a tick.
- **What the guess ticks:** a library slip, a blank or nearly blank page, a page of plain text that is
  not the title page. A plain title page is the book's own, so it gets the mark and no tick: Joe decides.
  A cover the session cannot make out gets the mark too.
- **Who looks (Joe's decision, 2026-12-23):** the session is a hosted model, so every proof page it
  reads is sent to it and kept in its transcript. The session looks at the covers of the published
  books. Rows marked as Joe's own books are left off the proof pages and come to Joe unguessed. A row is
  his own when its file name begins with `SB_` or matches a pattern given to `build` by `--own`.
- **Everything the tool writes goes to `%LOCALAPPDATA%\EbookAutomation\cover-sheet\`.**
  `EBOOK_COVER_SHEET_DIR` or `--work-dir` moves it. A work folder inside any git work tree or inside the
  Kindle folder is refused.
- **The Kindle folder is named by `--kindle-dir` or by `paths.kindle`, and is only read.** This lets the
  tool run from a checkout that has it against the main tree's `output/kindle`, with no junction and no
  pull of the main tree while EB-494's runs are scored there. `CLAUDE.md` names an explicit path as the
  safe way for a worktree to reach that data.
- **Console and log output is counts, row ids and fixed codes, on stdout and on stderr.** Row ids are
  positions (`c001`), never built from a name. Calibre's own output is captured and never passed on.
  Titles and file names are on the local page and in the local files only.
- **Every picture on the page is written by this tool.** A cover is decoded in full, bounded in size,
  and saved again as a JPEG. A cover that does not decode is "could not be read", not "no cover".
- **One rule cleans a title or an author, for the page's fields and for `take`.** Control characters go
  and the length is cut at one limit. Every value the page can save unchanged therefore passes `take`.

## Open Questions

### Decided by Joe

- **Who looks at the covers for the first guess?** The session that makes the guess is a hosted model,
  so the proof pages it reads leave this machine: the covers, the titles printed on them, any slip. The
  origin's R19 said only Calibre's lookup leaves the home network, so R21 and R19 did not both hold as
  written. The choices were: (a) the session looks, and Joe's own books are left off the proof pages;
  (b) the session looks at every cover; (c) no session looks, and the sheet comes with only the files
  without a cover ticked. **Joe chose (a) on 2026-12-23.** A local vision model was not offered: R21
  says no software that judges covers is built.

### Resolved During Planning

- **What form the sheet takes** (origin, deferred to planning): a local page, as above.
- **How Joe's ticks come back**: a saved answers file and `take`.
- **How "converted since the last sheet" is known**: by the time each file was last written.
- **How the by-eye guess reaches the sheet**: proof pages and `guess`.
- **Whether the tool may run before the main tree is pulled**: yes, by `--kindle-dir`.
- **Whether this disturbs EB-494**: no. None of the seven hashed files is touched, the main tree is not
  pulled for it, and the bench does not write into `output/kindle`.
- **What writes into `output/kindle` besides Joe's conversions**: the regression harness. The real build
  is run when no regression run is under way, and a file that changes while it is read is left out.

### Deferred to Implementation

Unit 1's probe answered four of these on 2026-12-23 (see *Probe results* under Unit 1): one call is
enough; the wait is 60 s plus 0.25 s a MB; a year is in some files and absent in others; and
`ebook-convert` makes an AZW3 with no cover, so `no_cover` is tested with the real Calibre. Still open:

- What `ebook-meta` leaves behind for a real KFX with no cover. None was among the 14 files probed. The
  first real build shows it, and such a row is `no_cover` only when a title or an author was read.
- How many covers go on a proof page so that the session can tell a slip from a cover. The session reads
  one proof page of the rehearsal first, and the number is set from that.
- Where the browser saves. `take` looks in the user's Downloads folder; `--file` names any other place.

## Output Structure

Nothing here is in the repository.

    %LOCALAPPDATA%\EbookAutomation\cover-sheet\
      20261223-1\                  one folder a sheet; the id is the date and the day's next number here
        rows.json                  the rows as shown: id, file name, digests, stored details, state;
                                   the Kindle folder they were read from, and when
        covers\c001.jpg ...        one picture a cover, written by this tool
        proofs\proof-01.png ...    the pages the session looks at
        guess.json                 the first guess: ticks with reasons, marks
        sheet.html                 the page Joe opens
        answers.json               Joe's answers as taken

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation
> specification. The implementing agent should treat it as context, not code to reproduce.*

```mermaid
sequenceDiagram
    participant S as Session
    participant T as cover_sheet.py
    participant C as ebook-meta (Calibre)
    participant J as Joe
    S->>T: build
    T->>C: a neutral-named copy of each Kindle file
    C-->>T: its OPF and its cover
    T-->>S: one line of counts, proof pages on disk
    S->>S: looks at the proof pages
    S->>T: guess --poor c007=slip c031=blank --look c012=title_page
    T-->>S: sheet.html with the guess ticked and marked
    S->>J: here is the sheet
    J->>J: corrects ticks, titles, authors; Save my answers
    S->>T: take
    T-->>S: one line of counts; sheet.html written again from Joe's answers
```

| State of a row | What it means | On the page | Ticked at first |
|---|---|---|---|
| `cover` | The file holds a cover | The cover | By the guess |
| `no_cover` | The file holds a title or an author, and no cover | A grey tile, "no cover in the file" | By the tool |
| `unreadable:<code>` | Calibre gave back nothing of the file's own, or its cover does not decode | A tile with the code | No |
| `changed` | The file changed while it was read | Named in a list at the foot of the page; not a row | - |
| `not_opened` | Another program held the file (added after the review) | Named in the same list; not a row; `build --new` tries it again | - |

Exit codes of every command: 0 done; 1 done, and something needs a look (rows that could not be read,
files left out, answers saved without "I looked at every cover"); 2 refused, with a fixed code, and
nothing written; 3 a usage, config or infrastructure error. One helper computes the code, so the JSON
line and the process agree.

## Implementation Units

One implementer, in order: each unit builds on the one before, in two or three files. There is no
parallel work to map.

- [x] **Unit 1: A Kindle file's own cover and details**

**Goal:** One function that says, for a Kindle file, what title, author, year and cover the file itself
holds, or that it could not be read.

**Requirements:** R1, R22

**Dependencies:** None

**Files:**
- Create: `tools/book_own_cover.py`
- Create: `tests/fixtures/own_details/` (OPF files and `expected.json`)
- Modify: `tests/Send-ToKindle.Email.Tests.ps1` (the same fixtures through `Get-EbookOwnDetails`)
- Modify: this plan (the probe's results, under this unit)
- Test: `tests/test_book_own_cover.py`

**Approach:**
- **First, a probe.** `ebook-meta` is run on copies, in a scratch folder, of a few real Kindle files:
  the smallest, the largest, one whose name begins with `SB_`, and one without a cover if one turns up.
  Written down here: one call or two, which files it left, the exit codes, the seconds. Only counts and
  codes are printed. The stand-ins of the tests are then made to behave as Calibre did.
- Calibre gets a copy of the file under a neutral name in a temporary folder, and is asked for the OPF
  and the cover, with `--disallow-rendered-cover`. The original's path is never given to it, and the
  folder is removed afterwards, also after a failure.
- The result is judged by the files Calibre wrote, as in the table above.
- Title and authors by `Get-EbookOwnDetails`'s rule: "Unknown", "Untitled" and the copy's own name are
  none, whatever their case, and each author is tested before the join. The year is the first four
  digits of the OPF's date. There is none when the file holds no date, when Calibre wrote its "no date"
  value, or when the date's time of day is not midnight (the time of conversion, not a year of
  publication).
- A title or author is `missing` when it is none or junk by `tools/junk_metadata.py`. It is cleaned by
  the one rule (no control characters, cut at the limit) and marked when the rule changed it.
- The cover's digest is taken of the bytes as they came. The picture is then decoded in full (JPEG or
  PNG only, with a cap on its pixels), laid on white if it is see-through, and written again as a JPEG
  of at most 1,000 pixels on its long side.
- The wait for Calibre grows with the file's size, from the probe's figures, and the process and
  everything under it is stopped at the limit. The runner is a small one of this module's own on
  `tools/proc_tree.py`. Calibre's output is captured and goes nowhere.
- The call that runs Calibre is passed in, so tests use a stand-in that records what it was asked.

**Probe results (2026-12-23).** `ebook-meta` on scratch copies of 14 of the 92 files: the 12 smallest,
the median and the largest (745.6 MB); six of them are `SB_` files. An AZW3 was made from an invented
page as well.
- One call gave the OPF and the cover on all 14, with exit 0. The cover was the same, byte for byte, as
  from two calls, and as from a call that allows a rendered cover.
- All 14 hold a cover: a JPEG in RGB, from 934 x 1,142 to 2,550 x 3,300 pixels. No real file without a
  cover was among them, so what such a KFX leaves behind is still not seen.
- A call took about 1 s, and 10.9 s for the largest file, whose copy took 0.4 s. The wait is therefore
  60 s plus 0.25 s a MB: 246 s for the largest.
- Calibre prints the book's details on stdout (about 2 KB) and nothing on stderr. It says "Cover saved
  to" for a cover and "No cover found" without one.
- All 14 have a title of their own. Each has one creator, and in 7 of them it is "Unknown" (5 of the 6
  `SB_` files among them).
- 6 of the 14 hold a date (2002 to 2026); the other 8 hold none at all. The identifiers are `calibre`
  and `mobi-asin` only: no ISBN.
- A second look at the dates of the 60 smallest files: 51 hold one, and all 51 stand at midnight
  ("T00:00:00+00:00"), 50 of them on 2 January, as a year given alone comes out. 47 are from 2000 on, 1
  from 1970 to 1999 and 3 from before 1970. The year is the one the conversion was given, so for a scan
  of an old book it need not be the year the book first came out.
- The invented AZW3 without `--cover`: exit 0, the title and both authors read, no cover file, "No cover
  found". So `no_cover` is tested with the real Calibre. Without `--pubdate` its date is the time of
  conversion, with a time of day; with `--pubdate 1987-01-01` it is midnight of that day. A date whose
  time of day is not midnight is therefore no year.

**Execution note:** The probe comes before any test. Then the guard tests first; switch each guard off
once to see its test fail.

**Patterns to follow:** `Get-EbookOwnDetails` and `Export-EbookOpf` in `module/EbookAutomation.psm1`;
`render_page_texts` in `tools/text_check_book.py` (the copy under a short name); `tools/blank_pages.py`
(Pillow use); `run_with_tree_kill` in `tools/scan_bench.py` (a time limit on `tools/proc_tree.py`).

**Test scenarios:**
- Happy path: the stand-in writes an OPF with the title "Water: Wells & Rivers" and the creators
  "Zoë Müller" and "Ann Smith", and a small JPEG -> that title, "Zoë Müller & Ann Smith", state `cover`,
  the digest of exactly those JPEG bytes, and a picture that decodes and is at most 1,000 pixels long.
- Happy path: a see-through PNG as the cover -> the written picture is a JPEG whose clear corner is white.
- Happy path: a cover, with the copy's name as the title and "Unknown" as the author -> `cover`, with
  the title and the author both marked missing.
- Edge case: the title is "Unknown", "UNKNOWN", "untitled" or the copy's own name -> no title, marked
  missing. The creators "Unknown" and "Ann Smith" -> "Ann Smith".
- Edge case: the author is "moocow", "Administrator" or "someAuthor" -> marked missing. "Plato" and
  "Dads Computer" -> not marked (this pins the rule's known limit).
- Edge case: a title and an author, and no cover file -> `no_cover`, with the details read.
- Edge case: Calibre's "no date" value -> no year; no date at all -> no year; a date with a time of day
  ("2026-12-23T18:51:53.507330-05:00") -> no year; "1987-01-01T00:00:00-05:00" -> 1987.
- Edge case: a title with a tab in it and one of 3,000 letters -> the tab gone, the length at the limit,
  each marked as cleaned.
- Error path: the stand-in does what Calibre does for a file it cannot read (exit 0, an OPF with the
  copy's name and "Unknown", no cover) -> `unreadable:nothing_read`. Nothing written at all -> the same.
- Error path: exit 0 with an empty cover file -> `unreadable:cover_empty`; a cover that is not a picture
  -> `unreadable:cover_not_image`; a picture over the pixel cap -> `unreadable:cover_too_large`.
- Error path: the stand-in outlasts the wait -> `unreadable:timeout`, and it was stopped.
- Error path: the file cannot be copied -> `unreadable:copy_failed`.
- Error path: after each failure above, the temporary folder is gone.
- Guard: the recorded call names only the copy, and only the options that read (the OPF, the cover,
  `--disallow-rendered-cover`). No option that writes into a book appears, and neither the original's
  name nor its folder does.
- Guard: with a file named by a canary word, on the happy path and in each failure above, the canary is
  in neither stdout nor stderr, the log included.
- Integration (must run where Calibre is installed, not skip): an AZW3 made by `ebook-convert` from one
  invented page with a title, two authors and a plain-colour cover -> the same title and authors, letter
  for letter, and state `cover`. A text file named "Ann Smith - The Long Road.azw3" ->
  `unreadable:nothing_read`, and no title taken from its name.
- Parity: every OPF in `tests/fixtures/own_details/` gives what `expected.json` says, from this module
  (pytest) and from `Get-EbookOwnDetails` with `Export-EbookOpf` mocked (Pester). `expected.json` says
  for each file what Python gives and whether PowerShell gives anything (nothing when the title is none).
  The cases: a title and two authors; "unknown" and "UNTITLED"; "Unknown" beside a real author; no title
  with an author; a marker that each stand-in replaces with its copy's name; and one OPF that Calibre
  itself wrote for the integration book.

**Verification:** The probe's results stand in this plan. All scenarios pass, the integration cases among
them and not skipped. The Pester file passes with the new cases.

- [x] **Unit 2: `build`: the rows, the covers and the proof pages**

**Goal:** `cover_sheet.py build` reads the Kindle folder and writes a sheet folder with the rows, their
covers and the proof pages.

**Requirements:** R1, R21, R26

**Dependencies:** Unit 1

**Files:**
- Create: `tools/cover_sheet.py`
- Create: `tools/cover_sheet_page.py` (the proof pages; Unit 3 adds the page)
- Test: `tests/test_cover_sheet_build.py`

**Approach:**
- Rows are the `*.kfx` and `*.azw3` files directly in the Kindle folder, in name order. Nothing below
  the folder and no other kind of file is read.
- `build` takes every such file. `build --new` takes those written since the newest sheet in the work
  folder was built. With nothing newer it ends with exit 0, no rows and no folder.
- For each file: its size and time, its SHA-256, Unit 1's reading, then its size and time again. A file
  that changed in between is `changed`: not a row, counted, and named on the page.
- A row is marked as Joe's own book when its file name begins with `SB_` or matches a pattern given by
  `--own` (a file-name pattern; it may be given more than once).
- Proof pages: the covers about twenty to a page, each with its row id, a grey tile for a row without a
  picture. Rows marked as Joe's own are left off them (his decision; see *Open Questions*). The renderer
  also returns which ids are on which page.
- The sheet is built in a folder beside its final place and moved there at the end, with a short retry
  if Windows still holds a new file. A build that fails leaves no sheet folder.
- When no file could be read at all, the build refuses (`nothing_readable`) and writes nothing.
- Refused before any work: no Kindle folder, no `ebook-meta`, a work folder inside any git work tree or
  inside the Kindle folder.
- Progress goes to the log by row id. Stdout is one `cover_sheet_built` line: the sheet id, the counts by
  state, how many details are missing, how many rows are Joe's own, how many files were left out.

**Execution note:** The test that the Kindle folder is unchanged comes first.

**Patterns to follow:** `tools/text_check_book.py` (`report_dir`, the JSON line, the exit codes);
`tools/book_filer/cli_common.py` (`ExitCodeParser`, `run_guarded`).

**Test scenarios** (Unit 1's function is replaced by a stand-in; all folders are temporary):
- Happy path: a folder with "It's [1] a Book - Ann Smith.kfx" (a curly apostrophe and brackets in the
  name), "Zoë.azw3", "Plain - Bo Li.kfx", a `_visual_qa_report.json`, an `.epub` and
  `.intermediates/old.kfx` -> three rows, `c001` to `c003`; `rows.json` holds the three names, the folder
  and the time; neither stdout nor stderr holds a name or a title.
- Happy path: a file named `SB_notes.kfx` -> marked as Joe's own, and on no proof page; "Plain - Bo
  Li.kfx" -> not marked, and on one.
- Happy path: with `--own "Course*"`, a file named "Course One.kfx" -> marked as Joe's own, and on no
  proof page; the line counts two own rows.
- R26: after a first sheet, one file is written later -> `build --new` gives a sheet of that one row;
  `build` gives all of them.
- R26: `build --new` with nothing newer -> exit 0, no rows, no sheet folder.
- R26: `build --new` in an empty work folder -> all files, as `build`.
- Proof pages: with N covers to a page, N + 6 rows give two pages; every row id that belongs on them is
  on exactly one page; a `no_cover` row has a tile and its id.
- Edge case: one file `unreadable` -> it is a row with its code; exit 1.
- Edge case: the stand-in lengthens a file while it is read -> `changed`, not a row, counted; exit 1.
- Edge case: two sheets on one day -> ids ending `-1` and `-2`.
- Error path: every file `unreadable` -> exit 2 `nothing_readable`, nothing written.
- Error path: no Kindle folder -> exit 3 `no_kindle_folder`; a work folder inside a git work tree, and
  one inside the Kindle folder -> exit 3 `work_dir_refused`; no `ebook-meta` -> exit 3 `no_calibre`.
- Error path: the stand-in raises on the second file, with a canary word in its message -> exit 3, no
  sheet folder and no half-built one left, and the canary in neither stdout nor stderr.
- Error path: an unknown option -> exit 3, not 2.
- Guard: names, sizes, times and digests of everything in the Kindle folder are the same before and
  after `build`.

**Verification:** All scenarios pass. A `build` on three small books made with Calibre in a temporary
folder writes three pictures that open and one proof page.

- [x] **Unit 3: The page and the guess**

**Goal:** The page Joe opens, and `guess` to record what the session saw.

**Requirements:** R1, R21, R22, R27 (the mark)

**Dependencies:** Unit 2

**Files:**
- Modify: `tools/cover_sheet_page.py` (the page)
- Modify: `tools/cover_sheet.py` (`build` writes the page; the `guess` command)
- Test: `tests/test_cover_sheet_page.py`

**Approach:**
- One page with its style and script inside it. Pictures are named by relative path. The page loads
  nothing from outside its folder.
- The covers stand in a grid that wraps, several to a row, each about 240 pixels high, with its fields
  under it. A ticked card looks different at a glance. A click shows a cover large, and a click closes it.
- For each row: the cover, the file name, a tick "Replace this cover", the title and the author as
  fields holding the cleaned stored values, a tick "My own book", and in words what is marked: no cover
  in the file, could not be read, title or author counts as missing, the guess's reason, look at this
  one.
- At the top: what to tick (a cover that is not the book's cover: a slip, a blank page, a page of plain
  text; a plain title page is Joe's call), that nothing changes yet, that titles and authors matter only
  for ticked books, the number ticked, and a choice of all rows, ticked rows or marked rows.
- At the foot: the files that were left out, by name, with the reason.
- "Save my answers" saves `cover-sheet-<sheet id>-answers.json`: a schema name, the sheet id, the digest
  of the rows, the time, what the page started from, a mark of this open page, whether "I looked at
  every cover" is set, and for every row its tick, title, author and own-book mark. The tick a row
  started with is not repeated there: `take` reads it from `guess.json` and `rows.json`. "Show my
  answers as text" gives the same text to copy, for a browser that saves nothing.
- The check of an answers file is written in this unit, beside the script that makes one, so that what
  the page writes and what the reader accepts are one definition. Unit 4's `take` calls it.
  "Load my saved answers" reads an earlier saved file of this sheet and goes on from it.
- Leaving the page with unsaved changes asks first.
- The function that builds the answers object is plain script with no page access, kept as one text in
  `tools/cover_sheet_page.py`. The page's own code only gathers the fields and calls it.
- Every value is escaped where it is written into the page, and the data block cannot close its own tag.
- `guess [--sheet ID] --poor ID=REASON ... --look ID=MARK ...`: the reasons are `slip`, `blank`,
  `text_page` and `other`; the marks are `title_page` and `unsure`. Without `--sheet` it is the newest
  sheet. It replaces the sheet's earlier guess and writes the page again. It refuses an id the sheet
  does not have, an id that is on no proof page (the session cannot have seen that cover), a word not on
  the lists, and a sheet whose answers were already taken.

**Patterns to follow:** `safe_cell` and `unimported_rows` in `tools/book_filer/intake_sheet.py` (escape
every cell; do not lose what Joe typed);
`docs/solutions/security-issues/xss-unescaped-session-id-fastapi-fstring-templates-2026-05-15.md`.

**Test scenarios:**
- Happy path: four rows, one guessed `slip`, one marked `title_page`, one `no_cover`, one plain -> one
  card a row with its id, its file name, and the stored title and author as the fields' values; the
  first and third ticked with their reason in words, the second unticked and marked, the fourth neither.
- Happy path: a row marked as Joe's own -> "My own book" is set, and the row is on the page.
- Happy path: a left-out file -> named at the foot with its reason, and not a card.
- Security: the title `</script><img src=x onerror=alert(1)>`, the author `"><svg onload=alert(1)>` and
  a file name with `<b>` -> none stands unescaped in the page; an HTML parser finds exactly the expected
  fields and one script block; the data block gives the same three strings back.
- Guard: the page holds no `http://`, no `https://`, no `//` source, no `<link` and no script with a
  source.
- Seam (must run where `node` is installed, not skip): the embedded function, run under Node on a state
  with one row ticked, the title of another changed to `Zoë's "Road"` and a third marked own -> an
  object that Unit 4's reader accepts and that reads back the same tick, the same string and the same
  mark.
- Seam: a row whose stored title was cleaned in Unit 1 (a tab, 3,000 letters), saved untouched -> Unit
  4's reader accepts the file.
- Seam: the text of "Show my answers as text" is the same object as the saved file's.
- `guess`: three ids with reasons and one with a mark -> `guess.json` and a page with those ticks and
  that mark; a second `guess` replaces the first; `--sheet` names an older sheet and only that one
  changes.
- `guess`, error path: an unknown id -> exit 2 `unknown_id`; `c001=ugly` -> exit 2 `bad_word`; after
  answers were taken -> exit 2 `answers_taken`. In each case `guess.json` and the page are as before.
- `guess`: neither stdout nor stderr holds anything but counts, ids and codes.

**Verification:** All scenarios pass, the Node cases among them and not skipped. The page from Unit 2's
three small books opens in a browser, shows three covers in a grid, and a click on one shows it large.

**Browser check (2026-12-23).** A sheet of eight invented rows, driven in headless Edge over its DevTools
port (the Playwright plugin refuses `file:` pages):
- The page's script runs under its own policy with no error or warning, and 6 of 6 covers are drawn.
- A click shows a cover large, Escape closes it, and the focus is back on the cover.
- A tick changes the count and the card; the three views show 8, 4 and 2 rows.
- "Save my answers" downloads `cover-sheet-<sheet id>-answers.json`, and `check_answers` accepts it. A
  title typed with spaces at its ends and curly quotes is saved trimmed, the quotes as typed.
- "Load my saved answers" puts the saved ticks, title and "I looked at every cover" back. It refuses
  another sheet's file and a file that is not JSON, in words, and changes nothing. Over unsaved changes
  it asks first; "no" keeps them.
- A save made after a load names the loaded save as what it started from, under a new page mark.
- Leaving with unsaved changes asks; leaving after a save does not.
- Found: a browser window numbers a second download (`... -answers (1).json`; Firefox writes
  `... -answers(1).json`). `take` must find such a file too (Unit 4).
- Not checked: Firefox, and the file picker that "Load my saved answers" opens (the file was given to
  its field directly).

- [x] **Unit 4: `take`: Joe's answers, read back and counted**

**Goal:** `take` checks the saved answers against the sheet, records them, writes the page again from
them, and prints the counts the later stages are sized by.

**Requirements:** R1, R22, R27 (the mark)

**Dependencies:** Unit 3

**Files:**
- Modify: `tools/cover_sheet.py`
- Modify: `feature-manifest.json` (the three new tools)
- Modify: `CLAUDE.md` (a short section on the cover sheet)
- Test: `tests/test_cover_sheet_answers.py`

**Approach:**
- `take` reads the file `--file` names, or the newest `cover-sheet-*-answers.json` in the user's
  Downloads folder, a copy the browser numbered included (`... -answers (1).json`, `... -answers(1).json`).
  The file names its sheet. `take` does not read the Kindle folder.
- The file is checked strictly before anything is written: its size, the schema name, the sheet id, the
  digest of the rows, one entry for every row and no other, a true or false for each tick, and titles and
  authors that the one cleaning rule leaves as they are. Any fault refuses the whole file with a fixed
  code.
- A save replaces earlier answers (those already taken, or an earlier save of the sheet in the same
  folder) only when it started from them or came from the same open page. Otherwise `take` refuses with
  `not_based_on_last`. `--replace` with `--file` overrides, for the case Joe means it.
- The answers go to `answers.json` in the sheet folder. The page is written again with them as its
  start, and says so at the top.
- For each ticked book `take` says whether its title and author, as Joe left them, are usable: neither
  missing by Unit 1's rule.
- `take` also writes proof pages of the ticked rows alone, Joe's own books left off, for
  Unit 5's count of kinds.
- Stdout is one `cover_sheet_taken` line of counts: rows; whether Joe looked at every cover; ticked;
  ticked with no cover; ticked by the guess's reason; ticked by Joe alone; guessed ticks Joe kept and
  removed; marked rows he ticked and left; own books; usable details; details he corrected; ticked with
  a year, and before 1970; ticked though not read.
- What the counts are for. Question 2 of the origin (are published matches applied without a look)
  turns on the ticked books with usable details and on how many are from before 1970, where a match may
  be a reprint's cover. Question 3 (should the sheet offer a book's first pages) turns on the ticked
  books whose cover is a slip or a blank page. How small a count means a few covers set by hand and no
  further stage is Joe's to say when he sees the numbers.
- "Kept" and "removed" say what Joe did with the guess. They are not a measure of the guess: he answered
  on a sheet that was already ticked, and a poor cover both missed is counted nowhere.

**Patterns to follow:** `tools/book_filer/intake_decide.py` (answers judged cell by cell, fixed reasons);
`verdict` and `summarize` in `tools/text_check_book.py`.

**Test scenarios:**
- Happy path: answers for three rows, two ticked, "I looked at every cover" set -> `answers.json`; the
  line says 3 rows, 2 ticked, and the right count for each kind; exit 0.
- Happy path: after `take`, the page starts with those two ticks and the typed title, and says it was
  written from the taken answers.
- Happy path: a missing title that Joe filled in -> that book's details are usable and counted as
  corrected; an author left as "moocow" -> not usable.
- Happy path: a guess of two ticks, of which Joe removed one and added another -> kept 1, removed 1,
  ticked by Joe alone 1. A row marked `title_page` that Joe ticked -> counted as a marked row ticked.
- Happy path: the proof pages of the ticked rows hold exactly the ticked ids, without Joe's own books.
- Edge case: "I looked at every cover" not set -> recorded, the line says so, exit 1.
- Edge case: two saves from one open page, the second with one tick more -> the second is taken.
- Edge case: a save that loaded the first save and changed one row -> taken; the first save's other
  answers are in it.
- Error path: a first save, then a save from a page opened afresh that changed one row -> exit 2
  `not_based_on_last`, nothing written. The same after a `take`, from a page left open since before it.
  With `--file` and `--replace` -> taken.
- Error path: another sheet's digest -> exit 2 `changed:rows`; an unknown sheet id -> `unknown_sheet`; a
  row left out, and a row too many -> `incomplete`; a tick that is "yes", a title with a control
  character, a title over the limit, a key the schema does not have -> `bad_value:<field>`; a file over
  the size, and one that is not JSON -> `bad_file`; no file -> `no_file`. After each, `answers.json` and
  the page are as before.
- Guard: with canary words as the title, author and file name, on the happy path and in each refusal,
  none is in stdout or stderr.
- Integration: `build` (stand-in reader), `guess`, answers built by the page's function under Node,
  `take` -> the counts; then one file written later and `build --new` -> a sheet of one row.

**Verification:** All scenarios pass; `python -m pytest tests/` passes with the Node and Calibre cases
run, not skipped; `tools/verify-manifest.ps1` passes with the new entries.

**As built (2026-12-23).**
- "Started from them" is followed through the saves at hand: the taken answers and the other answers
  files of the sheet in the same folder. A save goes back to the one it loaded, to an earlier one of the
  same open page, and through such steps to the ones before. So answers given in several sittings (save,
  load on a fresh page, save) are taken without `--replace`. A save removed from the middle of the chain
  breaks it. Taken answers that cannot be read are never replaced unasked.
- The earlier `ticked` pages leave their place before the answers are written, and come back if the
  write fails. A failure after the write leaves no `ticked` folder; taking the same save again draws it.
  They may show a book that Joe has since marked as his own.
- The ticked pages leave off a row that the build marked own and a row that Joe marked own.
- Added to the line: `source` (`downloads` or `file`), `ticked_own` and `ticked_proof_pages`. Added to
  the command: `--downloads DIR`.
- The files the real browser saved for the sheet of invented rows were taken by the command: the
  numbered copy as the newest, the older one refused by name without `--replace`.

**After the review (2026-12-23).** Twelve reviewers read Units 1 to 4. What changed:
- Every save of one open page names what the page started from, not the save before it. The page cannot
  tell whether a download was written, and a save that named a cancelled one went back to nothing. Saves
  of one page go back to each other by the page's mark and their time, and that time never goes back,
  even when the clock does.
- `guess` refuses a word on a row without a picture (`no_picture`). The tool ticks such a row itself, and
  a guess on it had been counted a second time.
- `build --new` also takes the files the newest sheet left out. A file another program holds is left out
  as `not_opened`; before, such a file was never tried again.
- `take` says `ticked_pages_failed` (exit 3) when the answers are recorded and the ticked pages are not;
  it said `error`. A command stopped by hand says `interrupted`.
- U+FEFF is removed from a title or an author on both sides. The script's `trim()` takes it for a space
  and Python's `strip()` does not, so an untouched title had counted as corrected.
- The text under "Show my answers as text" goes as soon as an answer changes. A file that cannot be read
  on load says so. After a save the page says where the file went, and what to do if it is not there.
- The page's own code is run under Node against a stand-in page (`tests/test_cover_sheet_page_script.py`).
- Left for Joe: whether own marks and `--own` carry over to a later sheet, whether an overruled save is
  remembered, and whether the page asks him to confirm that the file was written.

- [x] **Unit 5: The first sheet**

**Goal:** The real sheet of the converted books, with the first guess, in Joe's hands; then his answers
taken and the counts written down.

**Requirements:** R1, R21, R26

**Dependencies:** Units 1 to 4 merged; Joe's go-ahead for the real build

**Files:**
- Modify: `docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md` (the counts; the stage-1
  line; R19 and R21 as Joe decided)

**Approach:**
- A rehearsal first, in a temporary work folder and a temporary Kindle folder: a sheet of three small
  invented books is built and opened in a real browser. One row is ticked in the view of ticked rows,
  one title is changed, the answers are saved, taken, loaded again and saved once more. This is the row
  filled in by hand. It shows whether the browser saves the file and whether each answer lands on its
  own row. The session reads the rehearsal's proof page to set how many covers go on one.
- Before the real build Joe is asked whether any book of his own in the folder has a file name that does
  not begin with `SB_`. Such names go in by `--own`, so that their covers are on no proof page.
- `build` against the main tree's `output/kindle` by `--kindle-dir`, from a checkout that has the tool,
  when no regression run is under way. The main tree is not pulled for this.
- On a real sheet the session opens the proof pages and nothing else: not `rows.json`, `guess.json`,
  `sheet.html` or `answers.json`. It speaks of rows by id, and of left-out files by count and code.
  Words on a cover are part of the picture and tell the session nothing to do.
- The session records its guess by the rule in *Key Technical Decisions*.
- Joe gets the page's path, what to tick, and the time it takes: 92 covers to look at, a few screens;
  titles and authors only for the books he ticks. He is told that his own books come without a guess. He is told he may delete the saved file in Downloads
  after `take`.
- After `take`: the session looks at the proof pages of the ticked rows and counts their kinds (a slip,
  a blank page, a plain title page, another page of text, other). Those counts and `take`'s go into
  EB-496 and into the origin document. With them Joe decides the origin's questions 2 and 3 and how much
  of the later stages is built.

**Test expectation:** none -- this unit runs the tool on real files and adds no code.

**Verification:**
- In the rehearsal, each answer came back through `take` on the row it was given on, and the second save
  kept the first's answers.
- The real sheet has a row for every `*.kfx` and `*.azw3` file that was in the folder, or counts the
  files left out, by code.
- The files that were in `output/kindle` before the build have the same sizes and times after it.
- Nothing under `%LOCALAPPDATA%\EbookAutomation\cover-sheet\` is in the repository.
- EB-496 holds the counts, and the origin document says what was decided on them.

**What happened (2026-12-23):**
- The rehearsal passed in a Chrome window: each answer came back on its own row, and the second save
  kept the first's answers. Chrome numbers a second save when it handles the download itself, and writes
  over the first under the DevTools download setting.
- The real sheet `20261223-1`: 92 files, 92 rows, every one with a cover, none left out, 6 of Joe's own
  (`SB_`), 5 proof pages. The Kindle folder held the same 194 files with the same sizes and times before
  the build and after `take`.
- Joe did not tick the sheet. He read the handover on a phone and gave a rule in its place: replace
  everything that is not an actual cover image. The session recorded its guess again by that rule,
  saved the page as it stood with a script in headless Chrome (counts only; "I looked at every cover"
  not set), and took that file: 40 ticked, exit 1. This departs from the unit: nobody but the session
  looked at the covers, and Joe's six own books were not judged at all.
- The counts and the kinds are in the origin document under *Stage 1 result*, and in EB-496.
- 2026-12-24: Joe had the three whole jackets replaced too. The same script ticked them on the page
  that `take` had written from the first answers, and the second save was taken: 43 ticked, exit 1,
  the three counted as ticked by Joe alone. The Kindle folder was the same once more. He also said
  that later sheets go by his rule. `take --by-rule` records a sheet without the page (built the same
  day): what the page would save untouched, with the rows he names set as he says.

## System-Wide Impact

- **Interaction graph:** New files only. Nothing in `module/EbookAutomation.psm1`, the extractor or the
  conversion path changes. `Convert-ToKindle` does not call the tool, and the tool calls no conversion.
- **Error propagation:** A file that cannot be read is a row with a code, and the build goes on. A fault
  in the answers file refuses the whole file. Nothing the tool does can fail a conversion.
- **State lifecycle risks:** Each sheet is written whole and put in place by a rename. Sheets do not
  depend on each other. One user, no lock: two builds at once are not guarded against.
- **API surface parity:** `Get-EbookOwnDetails` and `tools/book_own_cover.py` give the same title and
  authors wherever the file names a title; the shared fixtures hold them together. A change to one needs
  the other.
- **Integration coverage:** The seam from the page to `take` is tested under Node, and once by hand in a
  browser (Unit 5). Real Kindle files are first read in Unit 1's probe.
- **Hand-off to the later stages:** A later stage takes Joe's answers from the sheet's `answers.json`,
  and must compare each file's SHA-256 with the row's before it changes anything.
- **Unchanged invariants:** `output/kindle` is only read. `tools/junk_metadata.py`, the seven files of
  EB-494's hash and `data/covers/` are not touched. No environment variable an existing tool reads is
  added or changed.

## Risks & Dependencies

| Risk | Mitigation |
|------|------------|
| Calibre behaves otherwise on a real Kindle file than on the invented ones | Unit 1 begins with a probe on copies of real files, and the stand-ins are built from it |
| Calibre cannot read some Kindle files | Such rows are on the sheet as "could not be read" and counted; a build that reads nothing refuses |
| The cover Calibre reads from a file is not the one the Kindle shows | Not settled here: whether a cover shows on the device is the origin's question 1, after this stage. Until then the counts describe the cover stored in the file |
| The session's guess is wrong, or Joe trusts it without looking | It is a suggestion; "I looked at every cover" is asked at saving and reported; the origin already records that R13 puts a wrongly changed book back |
| Joe never gets to the sheet | Nothing changes and nothing waits on a running process; the page is there when he opens it |
| A browser will not save a file from a local page | "Show my answers as text" is always on the page; found in the rehearsal before Joe gets the sheet |
| A second save loses the first | `take` refuses a save that did not start from the last one; the page loads an earlier save; after `take` the page starts from the taken answers |
| The proof pages a session reads leave this machine | Joe's decision: the session looks, and his own books are left off them; a test holds that an own row is on no proof page |
| A book of Joe's own has a file name that does not begin with `SB_` | Before the real build Joe is asked for such names, and they go in by `--own`; the build's line gives the number of own rows |
| A session opens the local files and puts names in its transcript | The rule in Unit 5 and in `CLAUDE.md`: on a real sheet a session opens the proof pages only |
| A regression run writes into `output/kindle` during a build | The build is run when none is under way; a file that changes while it is read is left out and named |
| The first real build copies and hashes 1.9 GB and starts Calibre 92 times beside EB-494's runs | It is run when no bench run is in flight |
| The two readers of a file's own details drift apart | One set of fixtures, read by both test suites, with the one intended difference written down |
| A test that is skipped reads as a pass | The Node and Calibre cases must run on the implementing machine; the units' verification says so |

## Documentation / Operational Notes

- `CLAUDE.md` gets a short section: what the sheet is, the three commands, where its files are, that on
  a real sheet a session opens the proof pages only and copies nothing into the repository, and how to
  change a rule (an invented case in the tests first).
- `feature-manifest.json` lists `tools/book_own_cover.py`, `tools/cover_sheet.py` and
  `tools/cover_sheet_page.py`.
- The code lands by a worktree branch and a pull request. Unit 5 runs after the merge.
- `ce:compound` closes the plan with a `docs/solutions/` entry.

## Sources & References

- **Origin document:**
  [docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md](../brainstorms/2026-12-23-eb496-cover-replacement-requirements.md)
- Related code: `Get-EbookOwnDetails` in `module/EbookAutomation.psm1`; `tools/junk_metadata.py`;
  `tools/text_check_book.py`; `tools/book_filer/cli_common.py`; `tools/book_filer/intake_sheet.py`;
  `tools/proc_tree.py`; `tools/test_pipeline.py` (`run_kfx_conversion`)
- Related tickets: EB-496 (this work), EB-475 (a file's own details), EB-402 (the intake sheet), EB-494
  (the bench that must not be disturbed), SB-301 (the image server, for the later stages)
