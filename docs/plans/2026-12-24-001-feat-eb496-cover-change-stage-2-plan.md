---
title: "feat: EB-496 stage 2, a new cover goes into a converted book and comes out again"
type: feat
status: active
date: 2026-12-24
deepened: 2026-12-24
origin: docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md
ticket: EB-496
---

# feat: EB-496 stage 2, a new cover goes into a converted book and comes out again

## Overview

Stage 1 made the sheet, and 43 of the 86 books the session looked at are ticked for a new cover. This
plan builds everything that needs no image model: a checked picture goes into a book's Kindle file and
into its mail copy, the old files are kept and one command puts them back byte for byte, a result
sheet says what happened to every ticked book, the chosen cover stays when the book is converted
again, and the published cover is looked for at Open Library and Google Books, with the year check
Joe asked for.
Generated covers (the looks, the type, the R9700 rules, the Bitwarden key) are stage 3, a plan of its
own, sized by what the lookup leaves over (see origin:
`docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md`).

The work has three phases, each useful alone. It lands as five pull requests: Units 1 and 9
together (the picture rule, the lookup's core and its rehearsal), Unit 7 by itself, Units 2 to 6,
Unit 8, and Unit 10 (see *Phased Delivery*):

| Phase | What it gives | Units |
|---|---|---|
| A | A cover goes in and comes out: the picture rule, the file change with its undo, Joe's own picture, the front cut out of a jacket picture, the result sheet. First real pass: the four books whose picture already holds the real front cover. | 1 to 6 |
| B | The cover reaches the Kindle and stays: the mail copy built at send time carries it, and a new conversion keeps it. | 7, 8 |
| C | The published cover: a rehearsal that measures what the lookup returns, then the lookup on the real sheet. Its counts size stage 3. | 9, 10 |

Phase C lands last, but its rehearsal runs first, right after Unit 1 and on Joe's go: it sends
invented queries only, and its numbers decide whether Unit 10 is built, what the smallest usable
cover is, and how many books are left for stage 3.

## Problem Frame

Joe's rule (2026-12-23, extended 2026-12-24) replaces every cover that is not an actual cover image.
The books reach his Kindle by mail, and the mailed copy is an EPUB made apart from the Kindle file, so
a cover has to reach both. He chose "apply all, undo later": no cover is shown to him first, which is
safe only when the undo is exact. He also decided that a published match by title and author counts
only when the year agrees, and (2026-12-24, on the session's recommendation) that a book mailed
again is his to tidy on the Kindle.

What planning found that the origin document did not know (2026-12-24, all read in the source of the
installed Calibre 9.9 or in this repository):

- **The one-shot lookup command cannot do what R3 and R5 ask.** `fetch-ebook-metadata` on Calibre 9.9
  ignores the plugin limit for the cover download, so it cannot be held to book sites. It ends the
  same way for "nothing found" and "could not ask". Its one answer merges editions: the year is the
  earliest of them and the cover may be another edition's, so a year check on it proves nothing.
- **`ebook-meta --cover` does more than set a cover.** It exits 0 whether or not it wrote. It writes
  all of the file's details back, filled from the file name where the file has none. It writes in
  place. A Kindle file with no cover at all gets none, without an error. An AZW3 cover must fit the
  bytes of the old one and is squeezed until it does. A KFX is decoded and written whole.
- **A mail copy built at send time has no cover, and stays.** `Send-ToKindle -Email` on a Kindle file
  with no EPUB beside it builds one from the saved HTML with title and author only, and leaves it
  there for every later send. It also picks an existing EPUB, and the saved HTML, by the start of
  the name, so a book can go out as another book's EPUB.
- **A new conversion takes page 1 again.** The pattern database (`data/ebook_patterns.db`) records
  each conversion's output path with its source's path and SHA-256, so a Kindle file's source may be
  named there. It is not proof: a book's row keeps the first source it was given. Unit 2's probe
  counts how many of the sheet's files it names.
- **Nobody records what was mailed.** Only the daily logs name the files the pipeline mailed.

## Requirements Trace

Requirements are the origin's. "Stage 3" means the plan for generated covers.

- **R2** (a command replaces the cover of one named book, or of several): `offer`, `apply` and `undo`
  take rows or file names. Units 3, 4.
- **R3, R4, R5** (published cover first, by a lookup at book sites; by title and author only when the
  year agrees; the kind of match recorded; generated only when the lookup answered and gave no cover
  that may be used, which by R3 includes a year that does not agree; a lookup that could not be made
  leaves the book unchanged): Units 9, 10. **The ISBN route is not built:** no
  Kindle file carries an ISBN (stage 1's probe found only `calibre` and `mobi-asin` identifiers). It
  is added when a book has one.
- **R6** (Joe's own choice): a picture file of his, Unit 3. A page of the book's own source is served
  the same way for now: the page saved as a picture and given as a file. A command option for it
  needs the source file, which only the pattern database names, and not surely (see *Deferred to
  Separate Tasks*). A look by name is stage 3.
- **R23** (every cover is checked and written out again by this project's code): Unit 1, used by every
  source. A fetched picture that fails leaves the book unchanged with the reason, as R23 asks. A
  broken file is `could_not_ask:picture` and is asked again later. A sound picture that is too small
  is `too_small` and is not asked again by itself: the answer would be the same. What becomes of
  such a book is Joe's call from the first lookup's counts (see the outcome table).
- **R21, R26** (the session looks at every cover but those of Joe's own books; a sheet can be made
  again for the books converted since): stage 1's, and kept. A changed file keeps its time stamp, so
  it does not come back as a new book, and a file that any sheet marks as his own is treated as his
  own by every command here. After a lookup pass a full sheet is built and read by his rule, so a
  fetched picture that is no actual cover is caught (Unit 10).
- **R12** (applied at once, no approval step): Unit 4. `apply` follows `offer` or `find` with nothing
  between.
- **R13** (the old files kept where no conversion writes; one command puts them back byte for byte):
  Units 2, 4. The "cover picture" of R13 is the copy in `data/covers/`. A conversion saves the cover
  it used there (the chosen one too, Unit 8) and no code reads it, so it needs no keeping. The book's
  own old cover is inside the kept file.
- **R14** (a chosen cover stays when the book is converted again): Unit 4's journal is the record,
  with the source that the pattern database names for the file; Unit 8 makes `Convert-ToKindle` read
  it.
- **R15** (a result sheet for every ticked book: old cover, new cover, source, or the reason): Unit 5.
- **R16** (nothing is sent to the Kindle): no unit sends. The result sheet lists what was mailed
  before, as far as the logs know.
- **R19** (what leaves this machine): the lookup of Units 9 and 10 is the only request. It asks Open
  Library and Google Books and nothing else, directly (Joe, 2026-12-24; the origin named Calibre's
  lookup; see *Key Technical Decisions*). Open Library gets the words of the main title and the
  author's family name; Google gets only the ISBN of an edition that matched. The hosts are
  `openlibrary.org`, `covers.openlibrary.org`, `archive.org` and its storage hosts, and
  `books.google.com`. The covers the session looks at are those of R21, by row, and the covers the
  rehearsal fetches for its invented queries.
- **R22** (a missing or placeholder title or author is never looked up): Unit 10, by stage 1's rule.
- **R25** (a book mailed after the change arrives with the new cover; the sheet names old copies):
  Unit 4 changes an EPUB that lies beside the Kindle file, Unit 7 makes an EPUB built at send time
  carry the Kindle file's cover, Unit 5 names the books mailed before. Until Unit 7 is in the tree
  Joe sends from, only a changed book with an EPUB beside it arrives with its new cover; the result
  sheet says which books those are.
- **R27** (Joe's own books get no lookup): Unit 10 skips them; Unit 3 takes his own picture for them.
  Their covers are on no page the session opens.
- **Stage 3, not here:** R7 to R11 (looks, type, cleanup, sample sheet, provenance), R17 and R24 (the
  R9700 rules and the key), R20 (the reusable image-server part), the generated half of R27. R18 (no
  paid service) holds here because nothing here draws.
- **Success criteria served:** one command replaces one book's cover and touches no other; putting a
  book back gives the same file byte for byte; a converted-again book keeps its cover; the sheet
  accounts for every ticked book. "A real changed book, mailed, shows its new cover" is Joe's look
  after Unit 6.

## Scope Boundaries

- No image model, no generated cover, no type set on a picture. A book the lookup cannot serve is
  left unchanged with its reason until stage 3.
- No software judges a cover. The picture rule checks that a file is a sound picture of a usable
  size, not what it shows.
- Nothing is mailed and nothing is copied to a Kindle.
- No Kindle file's title, author or other details are changed. A change that would alter them is
  refused.
- No new conversion of any book. A cover goes into the file that is there.
- No spine is found by a rule. For the three jackets and the small cover on a white page, the session
  names the part to cut, on a proof with a ruled grid.
- Files of bench and test runs are never changed: the tool works only in the Kindle folder it is
  given, on rows of a sheet made from that folder.
- No upgrade of Calibre. Version 9.21 mends the lookup command and brings Amazon's covers back, but an
  upgrade changes the converter under EB-494's runs. It is the first thing to weigh if Unit 9 shows a
  poor yield (see *Alternative Approaches Considered*).
- None of the seven files of `_compute_pipeline_hash` in `tools/extract_tts_text.py` is touched, so
  EB-494's scored runs are not disturbed. `module/EbookAutomation.psm1` is not among them.

### Deferred to Separate Tasks

- **Stage 3, generated covers:** its own `/ce:plan`, after Unit 10's counts. The origin's open
  questions on the looks, the type, how a book's subject and era are read, the stack descriptor for
  the provenance record, where the image-server part lives (Joe's decision) and whether the job hands
  the node back all go with it.
- **The ISBN route of R3** and an ISBN checksum: when a converted book carries an ISBN.
- **A page of the source as a command option** (`--page N` with the source file): when Joe first
  wants it. Until then the page is given as a picture file. The pattern database can name the source
  where the probe finds exactly one for a file.
- **The two older defects** the origin names (the 12-digit ISBN pattern, the pooled pictures folder
  beside the saved HTML): tickets of their own. The second is on the mail route: an EPUB built at send
  time from the saved HTML loses the book's pictures, with or without this work.
- **A record of what was mailed:** today only the logs know. A proper send record is not part of this
  work.
- **`append_record` in `tools/book_filer/journal.py`** adds a line to a journal whose last line was
  cut off by a crash without mending it, which makes the line after it unreadable. The filer's
  journal has the same fault as this stage's would have had. This stage mends its own journal before
  it adds to it; the filer's is a ticket of its own.
- **A direct `Send-ToKindle -Email` still mails an EPUB that is older than its Kindle file.** Only
  the pipeline passes such a file by. It is stale text, not a cover fault, and is not changed here.

## Context & Research

### Relevant Code and Patterns

- `tools/book_own_cover.py`: `read_own` reads a file's own details and cover with `ebook-meta` on a
  copy under a neutral name (`--to-opf --get-cover`; until Unit 2 also `--disallow-rendered-cover`,
  which made the read a write), judged by the files written, never by the exit code. `run_calibre` starts Calibre under a time limit and stops the whole
  process tree. `find_ebook_meta` finds the program. `is_missing_title` and `is_missing_author` are
  R22's rule. `_rewrite_picture` shrinks to 1,000 px for the sheet, so the full-size cover needs a
  reader of its own.
- `tools/cover_sheet.py`: the row (`id`, `file`, `bytes`, `mtime_ns`, `sha256`, `title`, `author`,
  `year`, `own`, `cover_sha256`), `find_sheet`, `Refused`, `_emit`, `_check_work_folder` (a work folder
  inside the Kindle folder or a git tree is refused), `_move` (five tries on a held file). Row ids
  belong to one sheet. `replace_files` holds file contents in memory and is not for Kindle files of
  hundreds of megabytes. The stage-1 plan asks a later stage to "compare each file's SHA-256 with the
  row's before it changes anything".
- `tools/cover_sheet_page.py`: `render_proofs` makes contact pages of 20 tiles by row id and leaves
  own rows out.
- `tools/book_filer/journal.py` (`append_record`, written through to disk; `read_records`, which
  bears a torn last line), `tools/book_filer/actuate.py` (intent written before the act, commit
  after; `undo_apply` restores only when the file's digest is the one the journal names, then hashes
  again), `tools/book_filer/move.py` (`sha256_file`, fixed outcome codes such as `file_in_use`).
- `module/EbookAutomation.psm1`, `Convert-ToKindle`: the cover is page 1 by `pdf2image` to a temp
  file, or an EPUB's own cover; it goes to Calibre as `--cover`; `-ProduceEpub` writes
  `<output name>.epub` with the same cover; the temp cover is removed in `finally`; the output name is
  known long before Calibre runs; the source's SHA-256 is computed after it.
- `module/EbookAutomation.psm1`, `Send-ToKindle -Email` for a `.kfx`: the newest file matching
  `"$stem*.epub"`; else an EPUB built from `.intermediates\<stem>*_kindle.html` with title and author
  only, left beside the Kindle file; else `ebook-convert` from the Kindle file. `Get-EbookOwnDetails`
  already reads a file's own details through `ebook-meta` on a neutral copy.
  `Invoke-EbookPipeline -EmailToKindle` ignores an EPUB older than its Kindle file.
- The mail line in the daily log (`logs/ebook-automation-YYYY-MM-DD.log`):
  `SendToKindle: EMAIL SUCCESS -- '<file name>' sent to <address> (Ns)`.
- `Invoke-CalibreStep`, `Get-CalibreTimeLimit`, `Stop-EbookProcessTree`: Calibre under a time limit in
  PowerShell. `Get-EbookTempPath` names every temp file of the module.
- Tests: `tests/test_cover_sheet_build.py` and its siblings (their own fixture points `LOCALAPPDATA` at
  a temp folder, Calibre is a stand-in passed to `main`), `tests/Send-ToKindle.Email.Tests.ps1`
  (`InModuleScope`, `Mock Start-Process`, `$TestDrive`), `tests/test_module_export_parity.py`,
  `tools/verify-manifest.ps1` with `feature-manifest.json`.

### Institutional Learnings

- `docs/solutions/eb375-book-filer-actuator-first-apply-2026-06-07.md`: the journal first. Intent
  before the act, commit after; undo follows what is on disk and hashes again; fail closed; no hard
  delete; an explicit root, never a default to the real library; the journal outside the library and
  outside any work tree.
- `docs/solutions/best-practices/measurement-harness-null-equals-null-false-agreement-2026-12-12.md`:
  no answer is
  never agreement. A missing year, a failed lookup and an empty lookup are three codes.
- `docs/solutions/eb366-preregistered-local-model-pilot-on-private-files-2026-12-11.md`: ids must not
  come from titles; fill one row of every sheet by hand before the real run.
- `docs/solutions/best-practices/a-page-that-hands-a-file-back-to-a-tool-2026-12-23.md`: prove that
  each guard bites by breaking it once; test the sequences, not only the steps.
- `docs/solutions/best-practices/pictures-of-a-scanned-book-are-cut-from-the-scan-by-rule-2026-12-18.md`
  and `docs/solutions/best-practices/join-ordinary-books-to-test-a-rule-for-one-rare-book-2026-12-23.md`:
  invented
  pictures must be dark where the real ones are; build the rare specimen (a jacket) from common ones
  (two front covers side by side).
- Calibre writes its errors to stdout and exits 0 on failures that matter here. Read the result back.
- `docs/solutions/` has nothing yet on `ebook-meta` as a writer, on Calibre's lookup or on mail
  delivery. This stage's `ce:compound` fills that.

### External References

- Calibre 9.9.0 source (github.com/kovidgoyal/calibre, tag v9.9.0), read for this plan:
  `src/calibre/ebooks/metadata/sources/cli.py` (the plugin limit reaches `identify` only),
  `sources/covers.py`, `sources/google.py` (capabilities: identify; a clean empty answer falls back to
  a web search), `sources/openlibrary.py` (a cover by ISBN from `covers.openlibrary.org`, 404 when
  there is none), `sources/base.py` (`identify` returns nothing, or an error text),
  `src/calibre/ebooks/metadata/cli.py` and `meta.py` (what `ebook-meta` writes, and the title taken
  from the file name), `src/calibre/customize/ui.py` (a failed write is one line on stderr, exit 0).
  Calibre's changelog: the plugin limit for covers is mended in 9.21.0.
- `ebook-polish --help` of the installed Calibre: "Changes the cover specified in the e-book. If no
  cover is present, or the cover is not properly identified, inserts a new cover." It works on EPUB
  and AZW3, not on KFX, and writes a new file.
- `calibre-debug -e script.py -- args` runs a script inside Calibre, with its plugins.
- Open Library covers API: openlibrary.org/dev/docs/api/covers. Its search and editions lists:
  openlibrary.org/dev/docs/api/search and `/works/<id>/editions.json`. Clients that give no contact
  address may ask once a second; covers asked by cover id are not counted against the cover host's
  limit of 100 requests in five minutes, which is for ISBN and other keys.
- Google Books: `books.google.com/books?jscmd=viewapi&bibkeys=ISBN:<isbn>` names a volume for an
  ISBN without a key; the Books API at `www.googleapis.com` gives 429 with a quota of 0 to every
  request without one (seen 2026-12-24).
- Amazon's personal documents: every mailed document is a new entry in the library; there is no
  replace. The thumbnail comes from the cover the EPUB declares. KDP's guidance asks for at least
  1,000 px on a cover's long side and recommends 2,560 by 1,600.

## Key Technical Decisions

- **Calibre sets the cover, on a copy, and the tool believes only what it reads back.** The change is
  made on a working copy under a neutral name in a temp folder (no `.opf` beside it, which
  `ebook-meta` would read). The copy must then pass four checks before it replaces the book: it opens;
  its own details read the same as before, by stage 1's reader (title, author, year, identifiers,
  language, publisher); the cover read back is the offered picture (the same bytes, or the same pixel
  size with a small stated difference); and its content is the same. For an EPUB that is every other
  member, byte for byte. For a Kindle file, Calibre converts the copy and the original to an
  unpacked form, and the text with its markup, the links, the contents list and every picture but
  the cover (by digest) must agree. A copy that fails is thrown away and the book is not touched.
  *Why:* the writer reports success when it wrote nothing, "apply all" has no human look, and a KFX
  is written whole: plain text alone would not show a lost plate, a lost note link or a new ASIN.
  *As built (Unit 2):* the cover read back must be the offered picture byte for byte; no difference
  is allowed. The details are compared twice, as Calibre reads them and as the file stores them,
  because the reading hides a stored change. An EPUB is compared in the same unpacked form as a
  Kindle file: every member byte for byte but the OPF and the page that shows the cover.
- **The writer per format is fixed by a probe, and the checks do not depend on it.** As the probe
  fixed it (Unit 2, 2026-12-24): a KFX takes its cover from `tools/kfx_cover_only.py`, a script run
  under Calibre's own Python that calls the KFX Output plugin's library with the cover alone. The
  EPUB beside a Kindle file takes it by `ebook-polish --cover`. An AZW3 has no writer in this stage
  (`not_a_kfx`); none of the 92 Kindle files is one. `ebook-meta --cover`, which this plan expected
  to use, is used for nothing. On a KFX it stores every detail Calibre read once more: a date on
  the first of a month came back a day later in 7 scratch copies of 7, an author in another form
  in 1. On an EPUB it writes the whole block of details again, adds an identifier, shrinks the
  picture to fit 1650 x 2200 and leaves the cover's page at the old size. The writer is always
  given the picture under a name that ends in `.jpg`. The gate for KFX (see Unit 2) is passed with
  no departure from R12.
- **A book and its mail copy are one change.** When `<stem>.epub` lies beside the Kindle file, both
  working copies are made and checked before either file is swapped, and the journal holds one intent
  and one commit for the pair. When the Kindle file cannot take the cover, the EPUB is not tried.
  When the EPUB's swap fails after the Kindle file's, the Kindle file is put back at once. *Why:* a
  new cover in the Kindle file with the old one in the EPUB would mail the old cover, and two commits
  leave a crash between them that nothing would notice. Whether the mail copy may take a cover that
  the Kindle file refused is left open until the first passes show how many such books there are
  (see *Deferred to Implementation*).
- **A changed file keeps its old time stamp** (its modification time). A cover change is no new
  conversion. The intent line records each file's time stamp, and it is set on the new file before
  the swap, so no crash can leave a changed file with today's time; when a power loss took the time
  stamp and left the bytes, settling sets it again from the intent line. *Why:* stage 1's `build
  --new` lists the files written
  since the last sheet (R26: the books converted since), and a changed book must not come back as a
  new one: a mark "my own book" does not carry to a later sheet, so his book's cover could land on a
  page the session opens. The order in time of a Kindle file and its EPUB, which the pipeline goes
  by, also stays as it was.
- **The original of a chain is kept, and only it.** A chain is a row of changes to one file in which
  each starts from the bytes the one before left, with no undo between. Before a chain's first change
  the file is copied to `kept\<sha256><ext>`, written through to disk before it gets that name,
  written once and never changed. A second replace keeps nothing more: `undo` goes back to the
  chain's original. A book converted again starts a new chain, so `undo` never brings back an older
  conversion's text. Kept files are never deleted by this stage.
- **A journal carries every change, and it is the only record.** After the checks, an intent line
  (both files' digests before and after, their time stamps, the picture) is written through to disk;
  then the swap; then a new hash of what is live; then the commit line. A command that finds an open
  intent settles it first, by the live digests: both files as before means nothing happened; both as
  the intent's "after" means it did; the Kindle file changed and the EPUB not means the Kindle file
  is put back from `kept\`; anything else is `changed:file` and waits for a look. A last line cut off
  by a crash is removed before anything is added. The cover a new conversion takes, and whether a
  candidate was withdrawn, are read from the journal too; no second file can drift from it.
- **A swap never overwrites.** The new file is written through to disk under a temp name in the
  book's folder. The live file is renamed aside, the aside file is hashed and must be the "before",
  and only then is the new file renamed to the book's name; no step may land on an existing name. A
  file that turned out to be something else is renamed back and reported `changed:file`. The aside
  file is removed only after the commit, and only because `kept\` holds the same bytes. `undo` swaps
  the same way. *Why:* Calibre writes straight to a book's name, and an overwrite would destroy a
  conversion that finished between the last hash and the swap.
- **A change is refused unless the file is the one that was looked at.** The live file's SHA-256 must
  equal the sheet row's, or the journal's last committed "after" for that file. Otherwise
  `changed:file`, and the way on is a new sheet. An EPUB has no row: its "before" is its digest when
  it was kept.
- **`undo` withdraws the choice first, then puts the files back exactly where it can.** The
  withdrawal line is written before any file moves, so a conversion that asks in between gets no
  chosen cover, and a later `apply` or `find` without that row named passes the candidate by. When
  the live file is the journal's "after", the kept file is put back and hashed. When it is the chain's
  original already, that is `already_back`. When it is neither (the book was converted again, say),
  the file is left alone and the row is `changed:file` with exit 1. Not covered: a conversion that
  had already taken the cover when the undo began.
- **An EPUB built after the change, with the undone cover, is set aside by `undo`.** Joe mails a
  changed book, the send builds `<stem>.epub` with the new cover and leaves it. `undo` sets such an
  EPUB aside when three things hold: none lay there when the chain began, the Kindle file was put
  back in this undo, and the EPUB's own cover reads back as the picture being undone. The next send
  then builds a fresh one from the put-back Kindle file. Any other EPUB that appeared since is left
  where it is (`epub_left`): one that a new conversion made, one built with no cover, one that Joe
  put there. The work folder is on another drive than the Kindle folder, so setting aside is a copy,
  hashed and written through to disk before the EPUB is removed from the Kindle folder, never a
  rename. A second replace changes such an EPUB like any mail copy. *Why:* left where it is, it
  would be mailed with the cover that was just undone; and `undo` moves no file that this tool
  neither changed nor caused.
- **State belongs to the file; a row is only how a book is named.** Journal, candidates and chosen
  covers are kept by Kindle folder and full file name: `X.kfx` and `X.azw3` are two files. Only the
  question a conversion asks (`chosen`, Unit 8) counts a name without its extension. A book is named
  by `--row` with its sheet, or by `--file NAME`, looked up in the sheets, newest first; every
  command that names a book takes both forms. A file name is a bare name inside the Kindle folder
  given, never a path. Row ids start again on every sheet, so once there are two sheets `--row`
  needs `--sheet`. A candidate remembers the sheet, the row and the file's digest it was made for.
  A file on no sheet is refused (`not_on_a_sheet`): the sheet is made again first (R26). *Why:* the
  row holds the digest and the details a change is checked against, the session never needs a
  title, and the same row id on a later sheet can be another book.
- **A changed file is known by its digest too.** Before a chain starts, the file's digest is looked
  up among the journal's committed "after" digests. A hit under another name or in another folder is
  a file this tool changed that was renamed or moved since: it is refused (`renamed`), and never
  starts a new chain whose "original" would be a changed file. Before `undo` puts a missing book
  back from `kept\`, it looks in the Kindle folder for a file of the "after" size with the "after"
  digest, and refuses the same way, so no book lies there twice.
- **A book that any sheet marks as Joe's own is his own here.** Stage 1 does not carry the mark from
  one sheet to the next, and a newer row for the same file may lack it. So a file is own for the
  lookup and for every page the session opens when any sheet in the work folder marks that folder and
  file name as own (the `SB_` name, `--own`, or his mark). Only Joe's word lifts it.
- **A candidate is checked against the sheet again when it is applied.** A found cover goes in only
  while its row is still ticked (`not_ticked`) and, when it was found by the sheet's own title,
  author and year, while those are still the sheet's (`changed:details`). A cover found by details
  Joe gave on the command, and a cover offered by name, need neither.
- **A cut is made from the book's first cover.** When the book was changed before, the part is cut
  from the kept original's cover, never from a cut already applied.
- **One picture rule for every source (R23).** JPEG or PNG only, one frame, within a stated count of
  pixels and bytes, decoded in full, turned upright by its own orientation mark, flattened onto white,
  written out as a plain 8-bit RGB JPEG with nothing carried over. Refused: a landscape picture, a
  near-uniform one, and one under the floor on its long side. Never enlarged; made smaller above
  2,560 px. The floor is a named constant. It was planned at 1,000 px, which is KDP's minimum for a
  book on sale and no measure of how a cover looks in a Kindle library. It is **500 px** since
  2026-12-24: Joe looked at the invented test book mailed with covers 333 x 500 and 700 px high
  (question 6) and said "the covers look fine". He named no size; the reading is that both pass,
  and nothing smaller was tried. A larger cover is still taken first. Unit 2's probe counts the long
  side of the covers that were kept as good, by size band, and Unit 10 reports how many covers were
  refused as too small.
- **The lookup asks the two services directly, one edition at a time (Joe, 2026-12-24).** One
  module (`tools/cover_lookup_ask.py`) has one job: the works for a title and author, the editions
  of a work, and a cover for one edition. **Open Library lists the works and their editions**; each
  edition comes with its own year, language, ISBNs and cover ids. For an edition that passed the
  match it asks for a cover by three routes, largest first: Google Books by the edition's ISBN, Open
  Library's original by the edition's cover id, and Open Library's large size (500 px). Every
  request goes by `https` to a host on a short list (`openlibrary.org`, its cover host and the
  Internet Archive hosts that one hands on to, and `books.google.com`); an answer that points to
  any other host is not followed (`could_not_ask:host`). No search engine is asked. No key is sent
  and no contact address, and the requests keep to one pace, 1.1 s apart, under the one request a
  second Open Library states for clients that do not name themselves.
  *What changed on the way (2026-12-24):* the plan had Google Books list the editions. Its Books API
  answers no request without a key: every one gets 429 with a daily quota of 0. That is Google's
  own limit and is not worked around. Google's site still names a volume for an ISBN without a key
  and gives its front cover, so Google stays as a cover route; `www.googleapis.com` is neither
  asked nor on the list. A title therefore goes to Open Library only, and Google sees an ISBN. *Why:* it asks book sites only; every request's status is in hand, so "none" and
  "could not ask" cannot be mixed up (R5); year and cover belong to one edition; and nothing breaks
  when Calibre is updated. The first plan went through Calibre's plugins (R19 named Calibre's
  lookup); Joe changed that on 2026-12-24 (see *Alternative Approaches Considered*).
- **Only a whole answer counts as "none".** `none_found`, `year_differs` and `no_cover` are given
  only when every request made for the book was answered: the list of editions with a clean
  answer, and each cover request with a picture or a clean "no such cover" (Open Library's 404,
  Google's answer that it knows no volume or no cover for the ISBN, or Google Books' own "no
  image" picture). A request that timed out, was refused or throttled
  (403, 429), failed on the server's side or gave an answer that cannot be read makes the outcome
  `could_not_ask:<code>` when it was the list, and `could_not_ask:partial` when it was a cover and
  no other cover passed. *Why:* a throttled lookup would otherwise look like "nothing found", the
  book would go to the generated list and never be asked again (R5). Calibre's Google Books plugin
  does exactly that: it drops an edition whose request was throttled and only logs it.
- **The match is ours, and it errs towards "none".** Title: the same words after folding case,
  accents and punctuation; a subtitle may be missing on one side, and where both sides have one,
  the two must agree. Author: every family name of the book's author is among the edition's
  authors. Language: an edition whose language is known and is not the book's is passed by. Year:
  the same year (Joe's rule; the plan's reading of "agrees"). The book's year is the one its Kindle
  file carries. For a scan that can be the scan's year, and then no edition agrees and the cover is
  generated, which is the safe side. Unit 10 reports how many more a year either side would have
  matched, and for the `year_differs` books how far the nearest edition's year lay (1, 2 to 5,
  more), which shows whether the files' years are edition years at all. The rehearsal counts the
  wrong accepts of this rule before it runs on a real book (Unit 9).
- **Every lookup outcome has one consequence.**

  | Outcome | What happens to the book |
  |---|---|
  | `found` | the cover is applied (R3, R12) |
  | `none_found`, `year_differs`, `no_year`, `no_cover` | left for a generated cover, stage 3 (R3, R5) |
  | `published_not_a_cover` (applied, then ticked again by Joe's rule on the next sheet, and undone) | left for a generated cover, stage 3; not asked again unless named |
  | `too_small` (a sound picture under the floor) | left unchanged with the reason and the picture's size; not asked again unless named. Whether such books take the small cover or a generated one is Joe's call from the first lookup's counts (R23) |
  | `could_not_ask:<code>` (a broken picture file is `could_not_ask:picture`; an answer with a failed request in it is `could_not_ask:partial`) | left unchanged with the reason; asked again on a later run (R5, R23) |
  | `not_asked` (the run ended early, `blocked`) | left unchanged; asked on the next run |
  | `details_missing`, `own` | never asked; left unchanged (R22, R27) |

  Outcomes are kept, so a later run asks only what could not be asked. When several editions pass
  the match, they are tried in the order Open Library gave them, those with an ISBN first and then
  those with a cover id; the first whose cover passes the picture rule is taken, and at most three
  editions are tried for a book. They are editions of one title, author and
  year, so any of them is that book's published cover. One thing the picture rule cannot see: what
  a book site holds as the front cover of a scanned volume can be its first page or its binding
  (in the rehearsal 3 of the 12 pictures found, all of old books). The reading after the pass
  catches that (Unit 10).
- **A chosen cover is known by the book's file name in the Kindle folder, and by its source.** The
  journal's commit holds folder, full file name and picture. `apply` adds the source's SHA-256 when
  the pattern database names exactly one for that file's path. It opens the database read-only, by
  a connection of its own: `pattern_db`'s functions create and migrate the file. That source is a
  hint, not proof: a book's row keeps the first source it was given. A conversion asks with its
  output name, its source's digest, and whether the cover it holds is the source's own (an EPUB's)
  or a page of the source:
  - a source on record for a chosen cover gets that cover, under any output name;
  - else a matching name gets it, with either Kindle extension, and a line records the source as a
    conversion saw it. Two exceptions, each a WARN in the log. When the record already holds a
    source that a conversion saw and this is another one, the cover is not used (`other_source`).
    When the source is new to the record and brings a cover of its own, that cover stays
    (`source_has_cover`): a retail EPUB that takes a scan's place keeps its publisher's cover.

  A bench run or a harness run in a work tree writes into another folder and never matches; a
  harness run in the main tree writes real Kindle files, and they keep their chosen cover. **Not
  covered:** a book that the pattern database does not name, or names by an older source, and whose
  first conversion after the change already has a corrected title or author. Neither its name nor
  its source is known then, and page 1 comes back; the cover is given again by name (`offer`,
  `apply`). A book with no source on record whose source is an EPUB with a cover of its own keeps
  that cover too, even where it is the one the rule replaced. Unit 2's probe counts how many of the
  43 books have no source in the pattern database.
- **Everything the tool keeps is outside the repository and outside the Kindle folder:**
  `%LOCALAPPDATA%\EbookAutomation\cover-change\` (`EBOOK_COVER_CHANGE_DIR`, `--work-dir`), refused
  inside a git tree or the Kindle folder, as stage 1's. Stdout is one JSON line of counts, row ids and
  fixed codes. No title, author, file name or path is printed or logged, on either stream: an
  unexpected error becomes the code `error` with the error's type name only, a wrong argument
  becomes `usage` without its value, and what a Calibre child prints is thrown away. Paths in `kept\`
  and `pictures\` are built from 64-digit digests and a fixed extension only.
- **One command at a time, and a killed run blocks nothing.** The lock is held on an open file by
  the operating system, which lets go of it when the process ends. A second command is refused
  (`busy`); a lock file nobody holds is taken over, and open intents are settled first. `chosen`, the
  question a conversion asks, reads without the lock and adds its one line only when it gets the lock
  at once.
- **Serial work, one implementer, five pull requests.** Units 1 to 6 and 8 to 10 each build on the
  one before. Unit 7 depends on none of them and may land at any point; it is worth landing early.
  Unit 9 and its rehearsal need only Unit 1 and Joe's go (given 2026-12-24), so the two land first
  and together: their numbers decide Unit 10, the floor and the size of stage 3 (see *Phased
  Delivery*). Then Unit 7, Units 2 to 6, Unit 8 and Unit 10, each a pull request. There are no
  parallel streams to map.

## Open Questions

### Decided by Joe

- Published cover first, generated otherwise; apply all, undo later; mail is the route (2026-12-23).
- Everything that is not an actual cover image is replaced, the three whole jackets too; a match by
  title and author needs the year and is then applied without a look; no first pages on the sheet;
  later sheets go by the rule (2026-12-23, 2026-12-24).
- The session looks at every cover but those of the books he compiled himself (2026-12-23).
- A mailed cover shows, and a book mailed again is a second copy (his look, 2026-12-24).
- The plan's six questions (2026-12-24, his words: "proceed with recommendations and then the
  rehearsal"; "question N" elsewhere in this plan means these):
  1. **The new covers and the session.** The result sheet is for Joe alone; the session opens no
     page of it and never opens a picture file of his. It opens the cut proofs: a part cut from a
     cover it has seen is the same picture. After a lookup pass a full sheet is built and the
     session reads it by his rule: a fetched picture that is no actual cover (a scan's first page,
     a binding) is undone and goes to the generated list. A book whose cover the session should
     not see is marked as his own.
  2. **"The year agrees" means the same year.** The first lookup reports how far off the nearest
     edition was; he can widen it then.
  3. **His go, three times.** The rehearsal has it (up to three runs). The first real pass
     (Unit 6, four books) and the real lookup (Unit 10) are asked for when they are due.
  4. **Old copies on the Kindle are his to delete.** With every ticked book changed and mailed
     again, that is up to 43 second copies. Nothing is mailed for him.
  5. **The lookup asks Google Books and Open Library directly,** with the title and author and
     nothing else, not through Calibre's plugins. As built, Open Library is asked for the list and
     Google only for a cover by ISBN (see *Key Technical Decisions*); the alternative, a Google key
     of his own, is his to choose and is not recommended.
  6. **The invented test book is mailed twice more,** with a cover 500 px and one 700 px high. His
     look says whether 1,000 px is the right floor.
- The floor is 500 px (2026-12-24). Asked in his roadmap session whether small print and thin lines
  are sharp in the two test books, he answered "the covers look fine"; that session passed the
  answer on. He named no size, so "both pass" is a reading, told to him with this stage's report.

### For Joe, none of which stops the building

- **His go for the first real pass** (Unit 6: four books change), asked with the outcome of
  `apply --rehearse` known.
- **His go for the real lookup** (Unit 10), which sends the title words and the author's family
  name of up to 33 of his books to Open Library, and to Google the ISBN of each edition that
  matched. A lookup on a later sheet needs his go again. Before he gives it he can
  read on the sheet's page what will be sent: each ticked row's title and author, exactly as shown
  there (R22).
- **What becomes of the `too_small` books** (under 500 px now), from the first lookup's counts: the
  small cover, or a generated one.

### Resolved During Planning

- **How a cover gets into an existing Kindle file (origin, deferred):** by Calibre's metadata writer on
  a copy, with the four checks. A new conversion would change the book's text along with its cover
  and take minutes to hours a book; the saved HTML cannot be converted again (pooled pictures).
- **What identifies a book from one conversion to the next (origin, deferred):** the file name in the
  Kindle folder, and the source's SHA-256: the one the pattern database names when the cover is
  applied (a hint), and the one a conversion shows. Bench conversions never match; harness
  conversions into the real folder keep the cover.
- **Which cover wins when a new source brings one of its own:** the source's, when the source is new
  to the record (`source_has_cover`). The chosen cover wins for a source on record, whatever cover
  that source brings: that cover is the one the rule replaced.
- **Which sites the lookup asks (origin, deferred):** Open Library for the works and their editions;
  for the cover of the matched edition, Google Books by its ISBN and Open Library by its cover id.
  Google Images, Amazon and Edelweiss are not asked. The rehearsal writes down every host that was
  contacted, and R19 names them.
- **What a blocked lookup looks like:** a request that times out, is refused or throttled (403,
  429), fails on the server's side, gives an answer that cannot be read, or points to a host off
  the list. Any of them is `could_not_ask` (`partial` when the list itself came back and a cover
  request failed); three in a row end the run (`blocked`).
- **How often a match by title and author is wrong (origin, deferred):** measured by the rehearsal,
  whose titles are invented and public: the session reads them, looks at every cover fetched, and
  counts the wrong accepts, trap queries among them. On Joe's own books the session cannot read a
  title. There the result page shows Joe, for every published cover, the edition's own title,
  author and year beside the book's, so a wrong match shows at a glance, and `undo` takes it back.
  Whether a fetched picture is an actual cover is read by the session on the sheet built after the
  pass.
- **What "the year agrees" means (origin, deferred):** the same year, against the year the Kindle file
  carries.
- **The front cover inside a jacket picture (origin, deferred):** cut by fractions the session names
  on a ruled proof, for four books. No rule finds a spine.
- **Which changed books were sent before (origin, deferred):** the files the daily logs name in a mail
  line. A book that reached the Kindle another way is not known, and the sheet says so.
- **The result sheet's form:** one local page for Joe. Pages of it by row for the session were
  planned and are left out: before a lookup they would show only cut covers, which the session has
  seen on the cut proofs.
- **Does anything read `data/covers/`?** No. Conversion writes it and nothing uses it.
- **May `Send-ToKindle` match the mail copy by the exact name?** Yes. Every writer of these EPUBs
  uses `<stem>.epub`; the prefix match only adds the risk of another book's file.

### Deferred to Implementation

- **Which writer serves AZW3, and an EPUB without a cover:** the probe of Unit 2 tries `ebook-meta` and
  `ebook-polish` on scratch copies and the checks decide. *Answered (Unit 2):* an AZW3 gets no
  writer in this stage. An EPUB that declares no cover gets one from `ebook-polish`, with its page.
- **Whether a file with no title or no author of its own can take a cover without gaining one.**
  `ebook-meta` writes a title from the file name and "Unknown" for a missing author. Stage 1's reader
  takes "Unknown" for "none", so the comparison must not let that hide a change a later reader would
  see. If the probe shows the details change, such a file is refused (`details_changed`) until a
  writer is found that leaves them. *Answered (Unit 2):* the cover-only writer stores no detail at
  all, so such a file gains none; shown on a scratch copy of each kind.
- **How long the content comparison of a large Kindle file takes, and which unpacked form it uses.**
  The probe times the smallest, a middle and the largest file (745.6 MB), and picks the form that
  keeps markup, links, the contents list and the pictures. It runs the comparison twice on an
  unchanged file: two conversions of the same bytes must agree, or the check would refuse every
  book. The default is to compare every file. *Answered (Unit 2):* the form is the EPUB that the KFX
  Input plugin makes of a Kindle file, written out in a normal form. Two unpackings of one file
  differ in one line, the time of the unpacking, which the form leaves out. A write took 1.4 to
  5.2 s (the largest file), so the limit of a Calibre step (300 s and 4 s a MB) is kept.
- **Whether KFX Output is set to write all of a file's details anew** (off by default; on, every
  write would give the book a new ASIN). The probe reads the setting and compares the identifiers
  before and after. *Answered (Unit 2):* the setting acts only in the plugin's writer for Calibre,
  which the cover-only script does not go through. The identifiers were the same before and after
  on every copy.
- **Whether the mail copy may take a cover that the Kindle file refused.** Today the pair has one
  outcome. If any ticked book ends that way in the first passes, the choices are weighed before
  Unit 10's batch: the EPUB takes the cover alone, with a code that says so, or the record carries
  the cover into every EPUB built at send time.
- **How a cover page inside an EPUB takes a picture of another shape.** `ebook-meta` replaces the
  picture and leaves the page that shows it. The probe sets a cover of another shape into the
  invented test EPUB and renders its first page; the session may look at that one. *Answered
  (Unit 2):* `ebook-polish` writes the page again for the new picture's size. `ebook-meta` leaves
  it, which is one reason it is not the writer.
- **What covers the two services return, and how large.** Measured by Unit 9's rehearsal: see its
  table under Unit 9.
- **The stated difference allowed between an offered picture and the one read back** (a KFX writer may
  encode it again): set from the probe's numbers. *Answered (Unit 2):* none. Both writers store the
  offered bytes, so the check is equality.
- **How far back the daily logs reach**, which bounds "mailed before".

## Output Structure

    tools/
      cover_picture.py        # the picture rule: check, write out, cut, compare
      cover_file.py           # one file: keep, change on a copy, check, replace, put back; the journal
      cover_calibre.py        # Calibre as cover_file uses it: reading, the two writers, the unpacked form
      kfx_cover_only.py       # the KFX writer: the cover alone, run under Calibre's own Python
      cover_change.py         # the command: offer, apply, undo, result, chosen, find
      cover_result_page.py    # the result sheet for Joe
      cover_lookup.py         # the match rule, the outcome codes of a lookup, and the rehearsal
      cover_lookup_ask.py     # the requests: works and editions from Open Library, a cover for one edition
    data/batch_reports/eb496-cover-lookup/
      rehearsal-set.json      # the invented queries and the pass marks, committed before the first run
      rehearsal-N.json        # each run's record: codes, counts, sizes, hosts, the tools' digests
      rehearsal-N-judged.json # the session's two answers for each cover found
      rehearsal-N.md          # the verdict and its tables
      .gitattributes          # these JSON files keep their bytes, so a digest of the set holds
    tests/
      test_cover_picture.py
      test_cover_file.py
      cover_file_fakes.py     # invented books and a stand-in for Calibre
      test_cover_calibre.py
      test_cover_change_offer.py
      test_cover_change_apply.py
      test_cover_change_result.py
      test_cover_change_chosen.py
      test_cover_lookup.py
      test_cover_lookup_ask.py
      test_cover_lookup_rehearsal.py
      test_cover_change_find.py
      Send-ToKindle.Email.Tests.ps1          # extended
      Convert-ToKindle.ChosenCover.Tests.ps1

    %LOCALAPPDATA%\EbookAutomation\cover-change\     (never in the repository)
      journal.jsonl      # intent, commit and withdrawal lines; the chosen covers are read from it
      kept\              # each chain's original, named by SHA-256, written once
      set_aside\         # EPUBs built after a change with the undone cover, copied here by undo
      pictures\          # every checked picture, as <sha256>.jpg
      candidates.json    # per Kindle file: the picture offered or found, how, and each lookup's outcome
      cut\               # ruled proofs and cut proofs, by row (the session may open these)
      rehearsal\run-N\   # pictures\ and pages\ of a rehearsal run's invented queries (the session may open these)
      result\<sheet>\    # result.html, for Joe only
      lock

## High-Level Technical Design

> *This illustrates the intended approach and is directional guidance for review, not implementation
> specification. The implementing agent should treat it as context, not code to reproduce.*

```mermaid
flowchart TB
    S[Stage 1 sheet: rows and answers] --> O1[offer --picture: Joe's file]
    S --> O2[offer --cut: part of the book's own cover]
    S --> F[find: Open Library and Google Books, edition by edition]
    O1 --> P{Picture rule}
    O2 --> P
    F -- an edition matches, year too --> P
    F -- none, or year differs, or no year --> G[Left for stage 3]
    F -- could not ask --> U[Unchanged, with the reason]
    P -- passes --> C[Candidate in candidates.json]
    P -- fails --> U
    C --> A[apply]
    A --> K[Keep the chain's original]
    K --> W[Working copy: Calibre sets the cover]
    W --> V{Opens? Details the same? Cover is the picture? Content the same?}
    V -- no --> U
    V -- yes --> J[One journal intent; swap the Kindle file and the EPUB beside it; hash; one commit]
    J --> R[The journal says: this file keeps this cover]
    J --> T[result: old, new, source, mailed before]
    U --> T
    G --> T
    T --> Z[undo: the kept file back, byte for byte]
```

A book's file, as the journal and the folder show it:

| State | How it is known | `apply` | `undo` |
|---|---|---|---|
| As on the sheet | live digest is the row's; no journal line | allowed | nothing to do |
| Changed by this tool | live digest is the last committed "after" | allowed (a second replace) | puts the kept file back |
| Half done | an intent line without its commit | settled first, by the live digest | settled first |
| Changed by something else | live digest is neither | `changed:file` | file left; chosen cover withdrawn; `changed:file` |
| Put back | a withdrawal line after the last commit; live digest is the chain's first "before" | only when the row is named | `already_back` |
| Renamed or moved | live digest is a committed "after" of another name or folder | `renamed` | `renamed`; nothing is put back under the old name |

Exit codes, as in stage 1: 0 done; 1 done, but something needs a look (a row left unchanged with its
code); 2 refused, nothing written; 3 usage, configuration or infrastructure.

## Implementation Units

### Phase A: a cover goes in and comes out

- [x] **Unit 1: The picture rule**

**Goal:** One place decides whether a file may serve as a cover, and writes it out as this project's
own JPEG.

**Requirements:** R23; R6 (the cut of a book's own cover).

**Dependencies:** None.

**Files:**
- Create: `tools/cover_picture.py`
- Test: `tests/test_cover_picture.py`

**Approach:**
- `check` takes bytes and returns the written-out JPEG with its pixel size and SHA-256, or a fixed
  code: `not_a_picture`, `several_frames`, `too_large`, `too_small`, `landscape`, `blank`, `broken`.
- Only JPEG and PNG are opened. The pixel count is read before decoding and capped (stage 1's 40
  million); the input's bytes are capped too. The picture is then decoded in full.
- Written out: upright by its own orientation mark, 8-bit RGB, transparency flattened onto white,
  nothing carried over from the source file, long side at most 2,560 px, never enlarged.
- `cut` takes a picture and four fractions (left, top, right, bottom) and returns the part, which
  then goes through `check` like any other.
- `same_picture` says whether two pictures are the same: equal bytes, or equal pixel size and a mean
  difference under a stated bound. Unit 2's read-back check uses it.
- `ruled` draws a numbered grid of tenths over a picture, for the cut proof.
- As built (2026-12-24): `cut` has a code of its own, `bad_cut`, for fractions that name no part.
  `plain` writes a picture out by the same rule without judging its size or shape; the rehearsal
  saves what it fetched through it, so no file of a book site is kept as it came. A PNG of 16 bits
  of grey is brought to 8 bits before it is written out: Pillow's own conversion turned it nearly
  white, and the picture then counted as blank.

**Patterns to follow:** `_rewrite_picture` and `MAX_COVER_PIXELS` in `tools/book_own_cover.py`.

**Test scenarios:**
- Happy path: a 1,600 x 2,560 JPEG comes back as a JPEG of the same pixels with a digest; a PNG with
  transparency comes back as RGB on white.
- Happy path: `cut` of a picture made of two different covers side by side, right half, gives the
  right cover's pixels.
- Edge case: a long side of exactly 500 px passes and 499 px is `too_small` (1,000 and 999 as
  planned, before Joe's look at the test mails); a picture of 4,000 px is made smaller to 2,560 px;
  one of 1,200 px is not enlarged.
- Edge case: a JPEG with an orientation mark of a quarter turn comes out upright with width and
  height exchanged, and carries no such mark.
- Edge case: a square picture passes; one wider than high is `landscape`.
- Error path: a GIF, a WebP, a text file and an empty file are `not_a_picture`; a JPEG cut off in
  mid-file is `broken`; an animated PNG is `several_frames`; a picture whose header claims more than
  the pixel cap is `too_large` without being decoded; a plain white picture and a plain black one are
  `blank`.
- Edge case: `same_picture` is true for a picture and itself saved again at high quality, false for
  two different covers of the same size, false for the same cover at another size.

**Verification:**
- Every refusal is a fixed code, no input makes the function raise, and the output of `check` passes
  `check` again unchanged in size.

- [x] **Unit 2: One file changed, and put back**

**Goal:** A cover goes into one book, its Kindle file and the EPUB beside it, by way of checked
copies; the chain's original is kept, the change is journaled, and it can be undone byte for byte.

**Requirements:** R12, R13; R25 (the EPUB beside the file).

**Dependencies:** Unit 1.

**Files:**
- Create: `tools/cover_file.py`; as built also `tools/cover_calibre.py` (Calibre as the unit uses
  it) and `tools/kfx_cover_only.py` (the KFX writer, run under Calibre's own Python)
- Modify: `tools/book_own_cover.py` (the file's cover at full size, beside the shrunk one); as built
  also its read made pure, and `Export-EbookOpf` in `module/EbookAutomation.psm1` with it
- Test: `tests/test_cover_file.py`; as built also `tests/test_cover_calibre.py`,
  `tests/cover_file_fakes.py`, `tests/test_book_own_cover.py`, `tests/Send-ToKindle.Email.Tests.ps1`

**Approach:**
- **First, a probe**, on scratch copies of real files from the main tree's Kindle folder (read only;
  it prints counts, sizes, seconds and codes, never a name or a title): the smallest file, a middle
  one, the largest, an AZW3 if there is one, a file with no author of its own, one with no title, and
  an EPUB from beside a Kindle file. For each: set a cover with `ebook-meta` (from a picture named
  `<sha256>.jpg`), and with `ebook-polish` where it applies; read details, identifiers and cover
  back; compare the content; time each step. It reads whether KFX Output is set to write all details
  anew. It also counts, and prints as counts only:
  - how many Kindle files have `<stem>.epub` beside them, how many of those EPUBs hold a cover, and
    how many are older than their Kindle file;
  - of the sheet's files, and of the 43 ticked ones, how many the pattern database names with
    exactly one source digest, with none and with several, and for how many that source file is
    still there with that digest (the database is opened read-only);
  - the long side of the covers kept as good, by size band;
  - by row id, the pixel size of the cover inside each of Unit 6's four books and whether an EPUB
    lies beside it.

  That shows early whether a cut can pass the floor, which of the four can be mailed with its new
  cover, and how far the pattern database serves. The results fix the writer per format, the form
  of the content comparison, the time limits and the stated picture difference, and are written
  into this plan.
- **A gate for KFX.** If the probe shows that a KFX cannot take a cover that passes the four checks,
  or only in a time no pass could bear, Phase A is not built as written. The way on is then the
  alternative this plan rejected for now: the cover goes into the mail copy and the record, and
  from there into every EPUB built at send time and every new conversion. That goes to Joe with
  the probe's numbers, because R12 names the Kindle file.
- The unit works on a book: its Kindle file and, when there is one, the EPUB beside it.
- Whether an EPUB holds a cover is read from its OPF (the picture it declares as its cover), never
  from `ebook-meta --get-cover`: for an EPUB without one, Calibre 9.9 writes a drawing of the first
  page, even with `--disallow-rendered-cover` (found in Unit 7). The probe's count of EPUBs that
  hold a cover goes by the OPF. A comparison with a picture is safe either way: a drawn page is
  not that picture.
- Keep: copy the file in pieces to a temp name in `kept\`, hash the copy, refuse on a mismatch, write
  it through to disk, then rename it to `<sha256><ext>`. A kept file that is already there is hashed
  again before every change and must still have its digest (`kept_changed`). An EPUB's "before" is
  its digest at this moment; when no EPUB lies there, the chain records "none". A file whose digest
  is a committed "after" of another name or folder starts no chain (`renamed`).
- Change: copy to a temp folder under a neutral name, run the writer under a time limit scaled to the
  file's size, with the whole process tree stopped at the limit. The picture is handed over as
  `<sha256>.jpg`.
- Check the copy: it opens; title, author, year, identifiers, language and publisher are as before;
  the cover read back is the picture (`same_picture`); the content is the same (for a Kindle file:
  text with markup, links, contents list, and the other pictures by digest). Codes: `not_opened`,
  `details_changed`, `no_cover_to_replace`, `cover_degraded`, `text_changed`, `pictures_changed`,
  `contents_changed` (links or the contents list), `timeout`.
- Swap, once every copy of the book has passed: one intent line for the book (folder, file names,
  digests before and after, time stamps, picture, kind). Then, per file: the new file under a temp
  name in the book's own folder with an extension no book has, hashed, its time stamp set to the
  original's, written through to disk; the live file renamed aside; the aside file hashed against
  the "before"; the new file renamed to the book's name. Then a new hash of what is live, and one
  commit line. A held file is tried again for about two seconds, then `file_in_use`.
- Put back: the withdrawal line first. Then, only when the live digest is the last committed "after",
  the kept file is swapped in the same way with its old time stamp. A live file that is the chain's
  original already is `already_back`. A Kindle file that is gone is put back from `kept\`, unless a
  file with the "after" size and digest lies in the folder under another name (`renamed`).
- Set aside: an EPUB whose original state is "none" goes to `set_aside\` only when the Kindle file
  was put back in this undo and the EPUB's own cover reads back as the picture being undone;
  otherwise it stays (`epub_left`). The step is a copy across drives: in pieces to a temp name in
  `set_aside\`, hashed against the live file, written through to disk, renamed to `<sha256>.epub`;
  only then is the EPUB removed from the Kindle folder.
- Settle, at the start of every command and under the lock: a last journal line cut off by a crash is
  removed; every open intent is closed by the live digests (see *Key Technical Decisions*); an aside
  file is renamed back when its book's name is free, and removed only when the book is live and
  `kept\` holds the aside file's bytes; a file's time stamp that a crash lost is set again from the
  intent line; a set-aside broken off between the copy and the removal is finished; temp files of
  this tool are cleared.
- The journal: `tools/book_filer/journal.py` is imported the way `tools/cover_sheet.py` imports that
  package. Its `append_record` adds to a file whose last line was cut off without mending it first,
  so the cut is this unit's own step.
- Space: refused (`no_space`) when the work folder or the Kindle folder has less room than the file
  needs twice over.

**Execution note:** Start with the probe. Then write the journal's sequences as failing tests before
the code that makes them pass.

**Patterns to follow:** `tools/book_filer/journal.py`, `tools/book_filer/actuate.py` (`undo_apply`),
`read_own` and `run_calibre` in `tools/book_own_cover.py`.

**Test scenarios:**
- Happy path: an invented EPUB with a cover, a stand-in writer that sets it: after the change the
  live file's digest is the journal's "after", the kept file's digest is the "before", the cover read
  back is the picture, and the file's time stamp is the one it had.
- Error path: a kept file whose bytes were altered since: the next change of that book is refused
  (`kept_changed`) and the live file is untouched.
- Happy path: change, then put back: the live file's bytes and time stamp are those of the start, and
  the kept file is still there.
- Edge case: change twice with two pictures, then put back: the file is the first original, and only
  one file was kept.
- Edge case: two different books with identical bytes share one kept file, and both can be put back.
- Error path: a writer that exits 0 and writes nothing gives `cover_degraded` or
  `no_cover_to_replace`, and the live file is untouched.
- Error path: a writer that changes the title gives `details_changed`, and so does one that changes
  an identifier; one that changes a text member gives `text_changed`; one that drops an inner
  picture gives `pictures_changed`; one that drops a link gives `contents_changed`; one that never
  returns is stopped at the limit and gives `timeout`. In each the live file's digest is unchanged
  and no intent line was written.
- Edge case: the content comparison run twice on an unchanged file agrees with itself.
- Edge case: the writer is called with a picture path that ends in `.jpg`.
- Error path: a file whose digest is the committed "after" of a book under another name: `renamed`,
  nothing kept, no chain started. Put back of that book: `renamed`, and no file appears under the
  old name.
- Error path: the live file differs from the expected digest before the change: `changed:file`,
  nothing kept, nothing written.
- Error path: the live file is held open: `file_in_use` after the tries, and the temp file is gone.
- Error path: another program writes the book's name between the last hash and the swap (a stand-in
  does it at that step): its file is still there afterwards, byte for byte, the row is
  `changed:file`, and nothing was committed.
- Integration: the run is broken off after the intent line and before the swap: the next run finds
  the file as before and closes the intent as not done. Broken off after the swap and before the
  commit: the next run finds the "after" digest and commits, and the file's time stamp is the
  original's. With a third digest: `changed:file`, and nothing is touched.
- Integration: broken off with the live file renamed aside and the book's name free: the next run
  renames it back and closes the intent as not done.
- Integration, a book with an EPUB: broken off after the Kindle file's swap and before the EPUB's:
  the next run puts the Kindle file back from `kept\`, both files are as at the start, and the
  journal names no chosen cover. Broken off during that putting back: the run after it finishes it.
- Integration: a journal whose last line is cut off in mid-line: the next run removes the piece, and
  two more runs each add their lines and read the whole journal.
- Integration: a run killed while it held the lock: the next command takes the lock over and settles.
- Integration: put back when the live file is no longer the "after": refused, file untouched. Put
  back twice: the second is `already_back` and writes nothing. Put back with a kept file whose bytes
  were altered: refused (`kept_changed`), the live file untouched.
- Integration: put back broken off after the withdrawal line: the journal names no chosen cover, and
  the next put back finishes the files.
- Integration: change, a new file with other bytes takes the book's name, change again, put back:
  the file put back is the second file, not the first.
- Integration: change a book with no EPUB, an EPUB with the new cover then appears beside it, put
  back: the EPUB is in `set_aside\` and no longer in the book's folder. Change again in place of
  putting back: the EPUB carries the second picture, and a put back after that sets it aside.
- Edge case: the EPUB that appeared has no cover, or another cover: put back leaves it (`epub_left`).
  The Kindle file was replaced by other bytes and is left (`changed:file`): the EPUB beside it is
  left too.
- Error path: the rename from the Kindle folder into the work folder fails as it does across drives
  (the stand-in refuses it): the EPUB is set aside all the same, by the copy. Broken off between the
  copy and the removal: the next run finishes it, and the EPUB is in one place only.
- Integration: a crash after the swap that lost the new file's time stamp: the next run sets it to
  the intent line's.
- Edge case: a temp file left in the book's folder by a broken run is gone after the next run, and no
  file with a book's extension was removed.
- Edge case: the kept file and the new file are written through to disk before they get their names
  (the stand-in for the disk records the order).
- Integration, with Calibre installed (`EB496_LIVE=1`): an invented EPUB and an AZW3 made from an
  invented page take a cover through the real writer and pass the real checks; the EPUB's other
  members are byte for byte the same.

**Verification:**
- After any sequence of change, change again, put back, and a break at any step, a book's Kindle
  file and its EPUB are both the chain's originals or both copies that passed all four checks, and the
  journal says which. No file that this tool did not write was ever overwritten.
- Each of the four checks is shown to bite by a writer that breaks exactly that one, the content
  check three times over: text, an inner picture, a link.
- "Time stamp" means the modification time throughout; a put-back file's creation time is not
  compared.

**As built (2026-12-24):**
- **The probe** ran on scratch copies of seven Kindle files and of the largest (745.6 MB), and on
  invented books for EPUB and AZW3. It printed counts, ids, codes and seconds, and removed its
  copies. What it counted: all 92 Kindle files are `.kfx`, 6 of them `SB_`; no EPUB lies beside
  any; every one holds a cover. Of the 43 ticked, 30 covers are 2,560 px or more on the long side
  and 13 from 1,600; 7 have no author of their own, 4 no year; the pattern database names one
  source digest for 34 (the source is still there for 19), none for 8, several for 1. Unit 6's
  four: c018 4568 x 2775, c031 4354 x 3244, c047 3300 x 2550, c032 2480 x 3509.
- **A read that wrote.** `ebook-meta` with `--disallow-rendered-cover` is no read. Calibre takes the
  option for a request to set details, writes the file's details back through the format's writer
  and reads the file again: the digest and the time stamp change, the size does not. `--to-opf`
  and `--get-cover` alone change nothing, and the option changes neither the cover that is given
  nor what a file without one gives. Stage 1's reader and the mail step (Unit 7) both passed it,
  each on a copy, so no book was touched: all 92 files have the digest the sheet recorded. What
  the two reported was the form written back. For 3 of the 86 books that are not Joe's own (c018,
  c034, c050, all ticked) the author reads differently without it. Both now make a pure read.
- **The probe's own fault.** Its first run of the writers compared each result with a file that its
  own read had already written back, and so saw no change. It was run again with pure reads, and
  every conclusion below rests on that run.
- **Why not `ebook-meta --cover` for a KFX.** Calibre hands the plugin every detail it read, and the
  plugin stores them all. Calibre reads a date without a time on the first of a month as the
  second, so the stored date moved a day in 7 copies of 7, and one author came back in another
  form. Calibre's reading of the file shows the same date before and after. So the details are
  compared twice: as read, and as stored.
- **The KFX writer** is `tools/kfx_cover_only.py`: the plugin's own three calls, with a set of
  details that holds the cover and nothing else. (Its list of authors is set to "none": an empty
  list takes every author out of the book.) On the eight copies it ended with exit 0 in 1.4 to
  5.2 s. The original was untouched; the details were as before, read and stored; the cover read
  back was the offered bytes; the unpacked form differed in the cover picture and the first page,
  which shows it. It refuses a picture that is no JFIF JPEG, a book without a cover or with one of
  a kind the plugin cannot replace (`no_cover_to_replace`), and a first page the plugin would keep
  (`cover_page_kept`). It never writes over a file. Its one line of output holds codes and counts;
  the library's log may name the book and is counted, not printed.
- **The EPUB's writer** is `ebook-polish --cover`. It stores the offered bytes (not shrunk at 1707 x
  2560) and writes the cover's page for the new size; in the OPF it only moves two manifest
  entries and one attribute. For an EPUB that declares no cover it adds one with its page.
- **No writer for AZW3** (`not_a_kfx`). `ebook-meta` stores the picture encoded again, and changes
  nothing when the file declares no cover. `ebook-polish` gives the book another ASIN and writes
  its text again. The live scenario above is therefore an invented EPUB and an invented KFX.
- **The unpacked form** (`cover_calibre.write_normal_form`). A Kindle file is unpacked by the KFX
  Input plugin to an EPUB; an EPUB is taken as it is. The OPF becomes two members: the stored
  details, without the time of the unpacking (the one line in which two unpackings of a file
  differ), and the list and order of the files. On a page that shows the cover, the cover's own
  width and height are written as names, so that the page of one cover and that of a larger one
  are the same page. Everything else is compared byte for byte, and a picture that differs must
  have been the old cover and be the new one. A form is never written into a folder that already
  holds something: a comparison in the tests had passed on what an earlier one left there.
- **The cover read back must be the offered bytes.** Both writers store them as given, so the
  allowance planned for a writer that encodes again (`same_picture`) is not used.
- **Codes beside the planned ones:** `not_a_kfx`; `cover_page_kept`; `copy_changed` (a file's digest
  changed while it was read or unpacked, so nothing said of it is used); `writer_failed` (the
  writer wrote no file, or answered with something this tool does not know); `no_calibre`,
  `no_kfx_output` and `no_kfx_input` for a Calibre that lacks what a change needs.
- **Not as planned.** The writer does not write in place: it makes a new file, which is read back
  under a name the writer never saw, since a title Calibre makes from a file's name would
  otherwise pass for the book's own. An EPUB that appeared after a book's chain began is kept
  before it is changed, so that nothing is left beside the book. The temp folder must have room
  for four times the file (`no_space`).
- `read_own(..., keep_cover=True)` gives the cover's own bytes (`OwnDetails.cover_data`).
  `run_calibre(..., stdout=FILE)` keeps what a script of this project prints.
- **In the mail step.** With one option left, `Export-EbookOpf` handed `ebook-meta` the option's
  letters one by one: an `if` gives back one string as a string, and `@` on a string splats its
  characters. The list is typed as an array. The live test of Unit 7 caught it.
- **Tidy before the line that closes a change.** The files moved aside are removed first, then the
  line is written. The other way round, a run broken off in between left a closed change with a
  file beside its book, and that file refused every later change of the book.
- **Readers for the command.** `standing` says how a book stands, by the journal and by the file
  under its name. `chosen_cover`, `changed_books`, `withdrawn_since`, `set_aside_files` and
  `kept_bytes` read without the lock and write nothing.
- The review of Units 2 to 5 changed this module once more: see the notes after Unit 5.

- [x] **Unit 3: `offer`: Joe's own picture, and the front cut out of a book's own cover**

**Goal:** A picture that needs no lookup becomes the candidate cover of a named book.

**Requirements:** R2, R6, R23, R27.

**Dependencies:** Units 1, 2 (the full-size cover reader).

**Files:**
- Create: `tools/cover_change.py` (the command frame, `offer`)
- Test: `tests/test_cover_change_offer.py`

**Approach:**
- `offer --row ID [--sheet S] --picture FILE`, or `--file NAME` in place of the row. The picture goes
  through the rule; a pass is stored in `pictures\` and recorded in `candidates.json` with its kind
  (`own_choice`). Any row may be named, ticked or not: naming it is the instruction (R2). Joe's own
  books may be named.
- `offer --row ID --cut-proof` writes `cut\<sheet>-<row>-grid.png`: the book's own cover at full
  size with the ruled grid, and prints the cover's pixel size. `offer --row ID --cut L,T,R,B` cuts
  that cover, checks the part, records it (`cut`), prints the part's pixel size, and writes
  `cut\<sheet>-<row>-cut.png` with the whole and the part side by side. Both are refused for an own
  book (`not_on_proofs`): the session opens these pages. A book is own when any sheet marks its file
  so. Each call writes its row's pages anew and removes the older ones of that row. For a book
  changed before, the cover is the kept original's.
- A cover inside a Kindle file can be much smaller than the page it was made from. A part under the
  floor is refused (`picture:too_small`) and never enlarged; that book then waits for the lookup.
- A new offer for a book replaces the earlier candidate. A candidate remembers the sheet, the row and
  the file's digest, so `apply` can tell that it was made for the file that is there.
- The frame: one JSON line, the exit codes of stage 1, the lock, the work-folder check, the sheet and
  row lookup (`--sheet` is needed once there are two sheets), `--kindle-dir` and `--work-dir`.

**Patterns to follow:** `main`, `_emit`, `Refused`, `find_sheet` and `_check_work_folder` in
`tools/cover_sheet.py`.

**Test scenarios:**
- Happy path: a sound picture for a ticked row: the line names the row and `offered`, a file named by
  its digest is in `pictures\`, and `candidates.json` holds row, kind and both digests.
- Happy path: `--cut 0.5,0,1,1` on a row whose cover is two covers side by side records the right
  half and writes the cut proof.
- Edge case: a second offer for the same row replaces the first; the first picture file stays.
- Edge case: `--file NAME` finds the row on the newest sheet that has it; a name on two sheets takes
  the newer.
- Edge case: two sheets that both have a row `c003`, for two different books: `--row c003` alone is
  refused (`usage`), and with `--sheet` it names that sheet's book.
- Edge case: a cut on a book that was changed before is made from the kept original's cover, and the
  line's pixel size is that cover's part.
- Error path: a picture the rule refuses: exit 2 with `picture:<code>`, nothing recorded.
- Error path: `unknown_sheet`, `unknown_id`, `not_on_a_sheet`, `no_file` (the picture path), fractions
  out of range or the wrong way round (`usage`), a cut that leaves a part under the floor
  (`picture:too_small`).
- Error path: `--cut` or `--cut-proof` on an own row: `not_on_proofs`, no file written in `cut\`. The
  same for a file that only an older sheet marks as own.
- Edge case: a second `--cut-proof` for a row leaves one grid page of that row, the new one.
- Error path: a picture path that cannot be read gives `no_file`, and neither stream holds the path;
  an error nobody foresaw gives `error` with the type's name and nothing of a book.
- Error path: a second command while the lock is held: `busy`, exit 2.
- Edge case: no line printed holds the picture's path, the file's name or a title.

**Verification:**
- A candidate exists only for a picture that passed the rule, and nothing in the Kindle folder was
  read except the one book's cover.

**As built (2026-12-24):**
- The pages in `cut\` are JPEGs, `<sheet>-<row>-grid.jpg` and `<sheet>-<row>-cut.jpg`. A new grid for
  a row removes the row's earlier cut page: a cut read off an earlier grid is no longer what was
  chosen.
- A candidate remembers the file it was made for (the row's digest) and how many lines the journal
  held then (`journal_line`). A withdrawal written later withdraws it; one written before does not.
- A new candidate for a book replaces the earlier one. The picture lies in `pictures\` under its
  digest before a candidate names it.
- `offer` takes the lock and first closes what a broken run left, as every command does.
- Codes of its own: `no_cover_to_cut` (the book holds no cover, or one that cannot be drawn),
  `no_calibre`, `no_kindle_folder`, `candidates_unreadable`; fractions that name no part are `usage`.

- [x] **Unit 4: `apply` and `undo`**

**Goal:** Every candidate is put into its book and its mail copy; any book can be put back.

**Requirements:** R2, R12, R13, R14 (the record), R25, R16.

**Dependencies:** Units 2, 3.

**Files:**
- Modify: `tools/cover_change.py` (`apply`, `undo`)
- Test: `tests/test_cover_change_apply.py`

**Approach:**
- `apply [--row ID ... | --file NAME ...] [--sheet S] [--rehearse]`: every book with a candidate
  that is not withdrawn, or the books named. For each: the candidate was made for the file that is
  there (else `changed:file`); a found cover's row is still ticked, and, when it was found by the
  sheet's own details, still has them (else `not_ticked`, `changed:details`); the Kindle file's
  working copy and, when `<stem>.epub` lies beside it, the EPUB's are both made and checked; then
  the Kindle file is swapped, then the EPUB.
- A book and its mail copy have one outcome. An EPUB whose copy fails its check leaves both untouched
  (`mail_copy:<code>`). An EPUB whose swap fails after the Kindle file's puts the Kindle file back
  at once, and nothing is committed. A Kindle file that cannot take the cover ends the book there;
  its EPUB is not tried.
- `--rehearse` does everything up to the checked copies and swaps nothing. It is the dry run on the
  real folder and gives the same codes. It costs a second run of the writer, and it earns that on a
  real pass: the session can run it without Joe's go, so his go is asked with the outcome known.
- The commit line is the record of the chosen cover: Unit 8 reads it. Nothing else is written for it.
  It carries the source's SHA-256 when the pattern database names exactly one for the file's full
  path (`--pattern-db PATH`; by default `data\ebook_patterns.db` of the project that owns the Kindle
  folder). The database is opened read-only by a connection of this tool's own, and digests are
  compared without regard to case. No database, a database that cannot be read, no row, or rows
  that name two sources: the commit carries no source, the line counts it (`source_unknown`), and
  the cover is applied all the same.
- `undo --row ID ... | --file NAME ... | --all [--not-a-cover]`: per book, the withdrawal line, then
  the Kindle file and the EPUB put back with their old time stamps. A file that is no longer the
  journal's "after" is left (`changed:file`), or is the original already (`already_back`); the
  chosen cover is withdrawn all the same. An EPUB built since with the undone cover is set aside
  (`epub_set_aside`); any other EPUB that appeared is left (`epub_left`). Whether a candidate is
  withdrawn is read from the journal, not from `candidates.json`. `--not-a-cover` puts the reason
  into the withdrawal line: a published cover that the next sheet's reading ticked again. The
  book's lookup outcome is then `published_not_a_cover`.
- The line gives counts by code and the row ids per code. Exit 0 when every book named was changed
  (or put back); 1 when some were left with a code; 2 only when nothing at all was written and
  nothing could start (`no_candidates`, `busy`).

**Patterns to follow:** `take_answers` and `_record_answers` in `tools/cover_sheet.py` for the shape
of a command that records and reports.

**Test scenarios:**
- Happy path: three rows with candidates: three Kindle files changed, three journal commits, each
  naming folder, file and picture, exit 0.
- Happy path: a row with an EPUB beside it: both files carry the picture, and both have the time
  stamps they had.
- Happy path: `--rehearse`: the same codes, no file in the Kindle folder changed in bytes or time, and
  no journal line.
- Edge case: `--row` names one of three candidates: only that book changes.
- Edge case: a row whose candidate is already the file's cover: reported `already_applied`, nothing
  written.
- Error path: the EPUB's copy fails its check: neither file changes, `mail_copy:<code>`, exit 1, and
  the other rows are still done.
- Error path: the EPUB is held open at its swap: the Kindle file is back as it was, byte for byte,
  the row is `mail_copy:file_in_use`, the journal holds no commit, and `chosen` names no cover.
- Error path: the Kindle file's copy fails (`no_cover_to_replace`): the EPUB beside it is not opened.
- Error path: the Kindle file changed since the offer: `changed:file`, the book untouched.
- Error path: a found cover whose row was unticked since is `not_ticked`; one whose title was
  corrected since is `changed:details`; a cover offered by name for an unticked row is applied, and
  so is one found by a title given on the command.
- Edge case: `--file NAME` on `apply` and on `undo` names the same book as its row does.
- Error path: a book named `"<stem> 2.epub"` lies beside `<stem>.kfx`: it is not taken for its mail
  copy.
- Edge case: one row of three is `changed:file` in a plain `apply`: two books change, exit 1, and the
  line does not say that nothing was written.
- Integration: apply, undo: the Kindle file and the EPUB are byte for byte and to the time stamp as
  at the start, and the journal's last word on the book is the withdrawal.
- Integration: apply, undo, a plain `apply`: the withdrawn candidate is passed by. `apply --row`
  with that row applies it again.
- Integration: apply, an undo broken off after its withdrawal line with `candidates.json` not yet
  written, a plain `apply`: the candidate is passed by all the same.
- Integration: apply, the file is then replaced by other bytes (a new conversion), undo: the file is
  left, the chosen cover is withdrawn, the row is `changed:file`, exit 1.
- Integration: apply, undo, undo: the second undo is `already_back` and writes nothing.
- Integration: apply with picture A, offer and apply picture B, undo: the first original is back.
- Integration: apply to a book with no EPUB, an EPUB with the new cover then appears beside it,
  undo: the Kindle file is back, the EPUB is in `set_aside\`, and the row carries `epub_set_aside`.
  With an EPUB that holds no cover: it stays, and the row carries `epub_left`.
- Happy path: a stand-in pattern database with one row for the file's path: the commit line carries
  that source's digest in small letters, whatever case the database holds. With no row, with rows
  that name two sources, with no database and with a file that is no database: no source in the
  commit, `source_unknown` counted, the cover applied.
- Edge case: the stand-in database's bytes and time stamp are the same after `apply` as before.
- Integration: apply a published cover, `undo --not-a-cover`: the withdrawal line holds the reason.
  `--not-a-cover` on a book whose applied cover is not a published one is refused (`usage`).
- Integration: `undo --all` with one of three files held open: two put back, one `file_in_use`,
  exit 1; a second `undo --all` finishes it.

**Verification:**
- One command changes one named book and no other file in the folder differs in bytes or time.
- After `undo`, the folder's files, sizes, digests and time stamps are those of before `apply`.

**As built (2026-12-24):**
- **Whether a cover was withdrawn is in the journal alone.** `candidates.json` holds what is offered.
  A candidate is passed by (`withdrawn`) when a withdrawal of its picture was written after it was
  offered and the picture was not put in again since. Naming the book applies it again.
- **`tried`.** The code that left a book unchanged is kept with its candidate, for the result sheet.
  It only informs: nothing is decided by it, so it may lag behind the journal, and a run that could
  not write it still changed its books.
- **A book and its mail copy have one outcome.** When the EPUB stopped the book, the code is
  `mail_copy:<code>`.
- **The pattern database** is opened `immutable` when it is at rest. An ordinary read-only open of
  a WAL database leaves a `-shm` and a `-wal` file beside it, and a writable one checkpoints a
  leftover log and deletes it. A database whose log holds rows is opened as any reader opens it.
  A file's path is compared in the spelling Windows compares it in.
- **A fault of the tool's own ends that book, not the run.** The line still names every book that
  was changed before it, the fault's class name is in `error_types`, and the exit code is 3. A
  refusal raised half way through a batch had hidden what was already done.
- A found cover carries how it was found (`found_by`: by the sheet's details, or by details given
  on the command); only the first kind is held to the sheet's details as they are now.
- Codes of its own: `already_applied`, `withdrawn`, `no_candidate`, `picture_missing`, `not_ticked`,
  `changed:details`, `no_candidates`, `nothing_to_undo`.

- [x] **Unit 5: `result`: the sheet of what happened**

**Goal:** One page tells Joe, for every ticked book, what its cover was, what it is, where the new
one came from, or why nothing changed, and which changed books can be mailed now.

**Requirements:** R15, R25, R16.

**Dependencies:** Unit 4.

**Files:**
- Create: `tools/cover_result_page.py`
- Modify: `tools/cover_change.py` (`result`)
- Test: `tests/test_cover_change_result.py`

**Approach:**
- `result [--sheet S] [--log-dir DIR]` reads the sheet's rows and answers, `candidates.json` and the
  journal, hashes each live file, and writes `result\<sheet>\result.html`. A book's state is what
  the folder shows now: as applied, put back, changed since, or missing. The session opens no file
  of this folder.
- The page, for Joe: one entry per ticked row and per row changed by name. Old cover, new cover, the
  source (his own picture; cut from the book's own cover; published, with the kind of match), or the
  reason it was not changed, in plain words for each code.
- Every value on the page that this tool's own code did not write is escaped: what comes from a
  book, a file name, a log line, and later what a book site returned. The page holds no script, and
  its policy line allows none and no load from the network.
- Per changed book, the mail copy: an EPUB beside the file carries the new cover and is not older
  than the Kindle file, so the book can be mailed now (`mail_ready`); or the EPUB is older than the
  Kindle file (`mail_copy_older`: it holds an earlier conversion's text, which the pipeline would
  not mail); or none lies there, and the book is mailed only with Unit 7 in the tree the send runs
  from. The page says why: the older send builds a mail copy without any cover and leaves it beside
  the book.
- A book of the journal whose file was renamed or moved since (`renamed`) is listed as such, with
  the changed, the put-back and the missing ones.
- Mailed before: the daily logs under `--log-dir` (default: the `logs` folder of the project that
  owns the Kindle folder) are searched for mail lines that name the book's file. Such a book is
  marked: an old copy is on the Kindle, it keeps its old cover and its reading place, and the new
  cover shows on a copy mailed now. The page says once that a book sent another way is not known.
- A foot: the room the kept files take, how to put a book back, and the EPUBs that `undo` set aside,
  with where they lie.
- The line: counts by source and by reason, the count mailed before, and the row ids that are
  `mail_ready`.

**Patterns to follow:** `tools/cover_sheet_page.py` (the page's escaping, and how it shows a cover
beside a row).

**Test scenarios:**
- Happy path: a sheet with one row per outcome (own picture, cut, not changed for two reasons, put
  back): the page has one entry each with the right words, and the line's counts match.
- Happy path: a log with a mail line for one changed book's file: that entry is marked, the line says
  one, and the address in the log line appears nowhere in the page or the line.
- Edge case: a title, a file name and a log line with `<`, `&` and a quote are on the page as text
  and make no element; the page holds no script element.
- Edge case: a changed book with an EPUB beside it is `mail_ready` in the line and on the page; one
  without is not, and the page says what to wait for. One whose EPUB is older than its Kindle file
  is `mail_copy_older`, not `mail_ready`.
- Edge case: `result` writes nothing but `result.html` into its folder.
- Edge case: a changed book whose live file has other bytes now is shown as changed since, and one
  whose file is gone as missing; neither stops the page.
- Edge case: no log folder, or logs with no mail line: nothing marked, and the page says the logs
  know of none.
- Edge case: a changed book whose file name differs from a mailed file only by a longer name is not
  marked.
- Error path: `unknown_sheet`; a sheet with no answers (`no_answers`).
- Integration: after apply and undo of one row, the page shows it as put back, with its old cover in
  both places.
- Integration: after an undo that set an EPUB aside, the foot names it and the folder it is in.

**Verification:**
- Every ticked row of the sheet is on the page exactly once, and the counts in the line add up to the
  ticked rows.

**As built (2026-12-24):**
- The page is made by `tools/cover_result_page.py` from plain values, one entry a book. The words for
  every code are in that file, and a test asks for words for every code the file module and the
  command can give.
- Whether a changed book can be mailed is read from the EPUB beside it, whoever made it: `mail_ready`,
  `mail_copy_older`, `mail_copy_no_cover`, `mail_copy_other_cover`, `mail_copy_unread`,
  `no_mail_copy`.
- "Mailed before" compares the file's name without its ending, in small letters, with the files that
  the mail lines of the daily logs name. The address in such a line is not kept.
- The sheet's picture is shown as the cover before the change only when the sheet was built from the
  first file (`Standing.original`).
- The page holds no script, and every value on it is escaped.

**The review of Units 2 to 5 (2026-12-24).** Three reviewers read the four units before the commit:
one tried to break the file module, one looked for faults in the command, one for what a file from
outside can do. They named 20 findings. Each was checked against the code and, where it held,
shown by a failing test before it was mended: 17 mended, 2 kept as written below, 1 for Unit 10.
No real book had been touched by then.
- **One rule in place of six patches: a file that another program holds never closes a change.**
  The serious findings were one fault. Windows refuses to rename or remove a file that a scanner,
  an indexer or a reader has open, and the module had read that refusal as "the files are not what
  the swap left". A scanner on the file just written left the book without its name; a held file at
  the taking back closed a half-changed book as changed; one EPUB open in a reader made every
  command fail. Now a held file gives `file_in_use`. A change that had begun stays open in the
  journal, its book takes no other change, the other open changes are closed all the same, and the
  next command goes on from the files as they lie. A file held for a moment is tried again for about
  two seconds.
- **Refused before anything is written:** a name that leaves no room for the names this tool needs
  beside it (`name_too_long`, over 245 UTF-16 units; before, the journal held a change that no run
  could close), and a file marked read-only (`read_only`). The second was found while the first was
  checked, by none of the reviewers: Windows renames a read-only file and will not remove it, so the
  change went in and stuck at the tidying.
- **The EPUB at an undo.** One built again since the change is judged by the cover it holds, not by
  the journal's row of the file it replaced. One that is replaced between the copy into `set_aside\`
  and its removal stays. A read-only one stays.
- **How a book stands.** `put_back` only while the first file lies under the name: a book put back
  and converted again is `changed_since`, one that is gone is `missing`, also when no cover ever
  went in. A sheet built from the file as it lies now shows the book as not changed, so a new offer
  is not hidden by what was done to an earlier file under that name.
- **The command.** `undo --all` with `--sheet` is `usage` (the sheet had been ignored). `undo
  --not-a-cover` can be said again of a cover that was withdrawn and is in the file still. An `apply`
  that cannot write its tries says `tries_noted: false` and exits 3, and its line names the changed
  books.
- **What comes from a file is checked before it makes a path or a label.** A sheet row's file name
  and a candidate's are bare names; a journal's picture and digest are 64 hex digits; `tried` is a
  code. An EPUB that names more than 50,000 files or 4 GB unpacked is not read, and no error of the
  zip (a spoiled, encrypted or oddly packed member) reaches the command. A file name that holds half
  a surrogate pair, which UTF-8 cannot encode, no longer stops `offer` or `result`.
- **A second undo looks again.** An EPUB with the withdrawn cover that an undo had to leave (it was
  read-only, or the run was killed after the Kindle file was back) is set aside when the book is
  undone again: `already_back` with `epub_set_aside`. Before, it stayed for good, and a later send
  would have mailed it. Found while the known limits were written down, by no reviewer.
- **Kept as it is: `result` and `offer` can change files.** Every command first closes what a broken
  run left, and that can finish a change or an undo. It is now said in the command's help and in
  `CLAUDE.md`.
- **Known limits.**
  - A book that carries this tool's cover, whose EPUB was removed and built again since, takes no
    second cover (`changed:file`). Undo it first; the undo judges that EPUB by its cover.
  - A file that another program put under the book's name in the instant of a swap stays there. When
    it was moved aside and its name was taken again meanwhile, it stays beside the book as
    `<name>.cover-old`; this tool removes only bytes that it kept or made.
  - `epub_left` does not say why an EPUB stayed: it carries another cover, or it could not be moved.
    The result sheet does not look at the EPUB of a book that was put back. Undoing the row once
    more is safe.
- **For Unit 10:** a found cover is applied while its row is ticked on the sheet it was found for. An
  untick on a newer sheet of the same book is not seen. `find` settles which sheet's answer counts.
  (Settled in Unit 10: the newest sheet with answers that has the book says whether it is ticked.)
- **Counts.** 427 tests in the five new test files (the file module 162, the Calibre adapter 65 with
  its 6 live ones, `offer` 50, `apply` and `undo` 105, `result` 45), on invented books. After the
  review, each new guard was broken once, 97 single breaks: 89 were noticed at once, 6 needed five
  more tests, and 2 showed guards that were redundant, which were removed. The earlier passes
  on Units 2 to 5 are closed the same way. The six live tests pass on Calibre 9.9 with an invented
  KFX.

- [x] **Unit 6: The first real pass: four books**

**Goal:** The three jackets and the small cover on a white page (`c018`, `c031`, `c047`, `c032`) get
their own front cover, on the real folder, and Joe sees one of them on his Kindle.

**Requirements:** R6, R12, R13, R15; the success criterion of a real changed book.

**Dependencies:** Units 1 to 5 merged; Joe's go.

**Files:**
- Modify: `docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md` (the result)

**Approach:**
- Run from this work tree with `--kindle-dir` on the main tree's folder. The main tree is not pulled.
- The session makes the four ruled proofs, names the fractions, and looks at the four cut proofs.
- A part that comes out under the floor is not applied and not enlarged. That book waits for the
  lookup, and the pass reports how many of the four it could serve.
- `apply --rehearse` on the four, then, on Joe's go, `apply`. Then `result`.
- The folder's other files are compared before and after: names, sizes, digests, time stamps.
- Every book served is put back, compared with its kept original byte for byte, and applied again:
  the undo is shown on each real file, and on a real KFX if one of the four is one.
- The report says what real files have shown so far: whether a KFX was changed, put back and found
  the same, and which writers made a mail copy that Joe has seen on the Kindle. Unit 10's batch
  goes by that report.
- What Joe does: he mails one changed book and looks. Nothing is mailed for him. The book he mails
  is one that `result` names `mail_ready`: an EPUB with the new cover lies beside it and is not
  older than the Kindle file. A changed book
  without one is not mailed from a tree that lacks Unit 7, because the older send would build a mail
  copy with no cover and leave it there. When none of the four is ready, his look waits for Unit 7
  in the tree he sends from, and this unit still shows the change and the undo on real files.

**Test expectation:** none -- an operation on real files, checked by the folder comparison and the
result sheet.

**Verification:**
- The books served are changed and no other file is; the kept files' digests are the sheet's; the
  put-back file equals its kept original; the result sheet lists 43 rows, with the changed ones
  marked.

**Done 2026-12-24, on Joe's go.** All four were served and the changes stand; the numbers are in the
requirements file under *The first real pass*. For Unit 10's batch: a real KFX was changed, put back
byte for byte and changed again, four times of four, about 9 s a book. No real file has shown the
mail copy's writer yet, because none of the 92 has an EPUB beside it. The main tree holds Unit 7 by
now, so a changed book can be mailed from there. Joe's look at one on his Kindle is open.

### Phase B: the cover reaches the Kindle and stays

- [x] **Unit 7: A mail copy built at send time carries the book's cover**

**Goal:** `Send-ToKindle -Email` never mails a changed book without its cover, and never another
book's EPUB.

**Requirements:** R25.

**Dependencies:** None in code. It can land before Phase A, and that is the better order: Joe's
look at a mailed book (Unit 6) needs it for every changed book that has no EPUB beside it. It takes
effect for his sends only once the tree he sends from has it, which waits for EB-494's last run.

**Files:**
- Modify: `module/EbookAutomation.psm1` (`Send-ToKindle`, `Get-EbookOwnDetails` or a sibling)
- Test: `tests/Send-ToKindle.Email.Tests.ps1`

**Approach:**
- The EPUB beside a Kindle file is `<stem>.epub`, and the saved HTML is `<stem>_kindle.html`, each by
  its exact name. Today both are found by the start of the name (the HTML without any order), so a
  book whose name begins with another book's name can be mailed as that one.
- When an EPUB is built at send time (from the saved HTML, or from the Kindle file), the Kindle file's
  own cover is read first and given to Calibre as `--cover`. It goes after `--title` and `--authors`,
  which stay next to each other. Both ways of building get it, so neither depends on what the
  conversion carries over.
- The cover comes out of the run that already reads the file's own details: `Get-EbookOwnDetails` and
  `Export-EbookOpf` take an optional cover path and add `--get-cover` to the same `ebook-meta` run on
  the neutral copy. It is one process a send, as today, and the existing mocks of `Export-EbookOpf`
  stay valid.
- The cover file is a module temp file (`Get-EbookTempPath`) and is removed on every way out.
  `Send-ToKindle` had no `finally`; the reading and the build are inside one now.
- As built (2026-12-24):
  - The `finally` closes round the reading and the build, not round the send. The cover's file is of
    no use once the EPUB is built, so it is gone before the mail step starts.
  - Under `-WhatIf` nothing is read. `-WhatIf` reaches every cmdlet the function calls, and
    `Get-EbookOwnDetails` makes its neutral copy with `Copy-Item`: no copy, no details, no cover.
    The plan had said the cover is read under `-WhatIf` and removed again. The cover's own file is
    moved and deleted by .NET calls, which `-WhatIf` does not skip, so it cannot be left behind
    either way; one test writes a cover under `-WhatIf` to show it.
  - Calibre takes the kind of a `--cover` file from its name. The cover is read into a file named
    `.img`, told by its first bytes (`Get-EbookPictureExtension`: JPEG or PNG) and renamed. Any other
    kind, an empty file included, is left out with a WARN, and the EPUB is built without it.
  - Four log lines tell the cases apart: no cover in the Kindle file (INFO); a cover of another
    kind (WARN); a cover file that cannot be opened or renamed (WARN); no details and no cover (WARN),
    which is a Kindle file that could not be read, or one that names no title. None of them stops the
    mail. Under `-WhatIf` nothing is said about a cover.
  - A Kindle file named without its folder (`Send-ToKindle Book.kfx` from inside the folder) is
    taken by its full path. Both reviewers found that the first version mailed nothing for such a
    name, where the old code had still found the EPUB beside it.
  - A damaged cover does not stop the build: the installed Calibre builds the EPUB, with exit 0,
    from a JPEG cut off after its header and from three bytes of one (tried on an invented page).
  - When an EPUB lies beside the Kindle file no cover is read at all: that EPUB carries its own.
  - The match by exact name also ends a second fault. An earlier send that had to shrink the EPUB
    leaves `<stem>_compressed.epub` beside it (`tools/email_to_kindle.py`), and as the newer file
    that copy was the one mailed the next time, with the cover the book had then.
  - **Found with the installed Calibre (9.9), and it bears on Units 2 and 4:** `ebook-meta
    --get-cover` on an EPUB that declares no cover writes a drawing of the book's first page
    (1240 x 1752), with or without `--disallow-rendered-cover`. A KFX or an AZW3 without a cover
    writes no file. So `Send-ToKindle` asks only a Kindle file for its cover, the live tests use an
    AZW3 as the stand-in for one, and whether an EPUB holds a cover is read from its OPF.
  - **Corrected in Unit 2:** `Export-EbookOpf` passed `--disallow-rendered-cover` with `--get-cover`.
    With it `ebook-meta` writes the file it reads (see Unit 2), so the option is gone; the copy it
    read was thrown away each time, and no book was changed. An AZW3 that declares no cover but
    holds a picture gives that picture; only one without any picture writes no file.
- A Kindle file with no cover of its own builds its EPUB as today, and the log says so.
- Only a `.kfx` gets an EPUB built at send time, as today. An `.azw3` given to `Send-ToKindle -Email`
  is refused as before; its mail copy is the EPUB a conversion with `-EmailToKindle` leaves beside
  it, which Unit 4 changes.
- Nothing else about the send changes: the title and author, the return value, the log lines.

**Patterns to follow:** the EB-475 and EB-481 cases in `tests/Send-ToKindle.Email.Tests.ps1`.

**Test scenarios:**
- Happy path: a `.kfx` with saved HTML and no EPUB: Calibre is called with `--cover` and a path
  under the module's temp folder, after `--title` and `--authors`, and that file is gone after the
  call.
- Happy path: a `.kfx` with no saved HTML and no EPUB: the EPUB built from the Kindle file gets the
  same `--cover`.
- Happy path: a `.kfx` with `<stem>.epub` beside it: that file is mailed and nothing is built.
- Edge case: `<stem> - Part 2.epub` lies beside `<stem>.kfx` and `<stem>.epub` does not: nothing is
  taken from the folder, and an EPUB is built.
- Edge case: only `<stem> - Part 2_kindle.html` is among the saved files: it is not used, and the
  EPUB is built from the Kindle file.
- Edge case: the Kindle file has no cover: the EPUB is built without `--cover`, with one log line.
- Edge case: `-WhatIf`: nothing is mailed and nothing is left in the temp folder. A second case has
  the reader write a cover under `-WhatIf` all the same: it is gone afterwards.
- Added while building: a PNG cover is named `.png`; a name with brackets finds its EPUB, and its
  saved HTML, as a literal name; `<stem>.epub` is mailed and not a newer `<stem>_compressed.epub`;
  a cover that is a GIF, or an empty file, is left out with a WARN; no cover is read when an EPUB
  lies beside the Kindle file, or when the book given is an EPUB; Calibre cannot be started: the
  temp cover is gone.
- Integration, with the installed Calibre: an AZW3 with a cover gives it where it is asked for, and
  an EPUB built with that file as `--cover` declares a cover; an AZW3 without one writes no file.
- Error path: reading the cover fails: the send goes on without `--cover`, with a WARN, and still
  returns as before.
- Error path: Calibre's build fails: the temp cover is gone.
- Integration: no test sends a mail; the mail step is mocked as in the existing file.

**Verification:**
- The existing Pester cases pass unchanged: none relies on the match by the start of a name, and
  none puts an EPUB beside a `.kfx`. `ebook-meta` still runs once a send.
- As built: 56 cases in the file (32 before); all 26 Pester files of the project pass. Each new
  guard in the module was broken once and the file run. The first round caught 24 of 26 and showed
  two that no case held (the saved HTML of a name with brackets; no cover read when an EPUB lies
  beside). With cases for both, and for what the review found, 33 of 33 are caught.
- Reviewed by two readers (correctness, and one that tries to break it). Mended: the name without
  a folder, the wording of the last warning, the warning under `-WhatIf`.
- **Left as it is, and it was so before:** an EPUB that an earlier send built stays beside the
  Kindle file and is mailed the next time, as it is. A cover change (Unit 4) changes that EPUB with
  the Kindle file, so the two agree. A new conversion that writes no EPUB does not: the next send
  mails the old EPUB, old text and all. `Invoke-EbookPipeline` already passes over an EPUB that is
  older than its Kindle file (EB-481); `Send-ToKindle` itself does not. Not this unit's to change
  ("nothing else about the send changes"); told to Joe as a fault found on the way.

- [x] **Unit 8: A chosen cover stays when the book is converted again**

**Goal:** `Convert-ToKindle` uses the cover chosen for a book in place of page 1.

**Requirements:** R14.

**Dependencies:** Unit 4 (the journal's commit and withdrawal lines).

**Files:**
- Modify: `tools/cover_change.py` (`chosen`)
- Modify: `module/EbookAutomation.psm1` (`Convert-ToKindle`, one private helper)
- Modify: `feature-manifest.json`, `CLAUDE.md`
- Test: `tests/test_cover_change_chosen.py`, `tests/Convert-ToKindle.ChosenCover.Tests.ps1`

**Approach:**
- `chosen --kindle-dir DIR --name FILE [--source-sha256 HEX] [--source-brings-cover]` answers with
  one line: use a picture, and which, or use none, with the code. It reads the journal: a book's
  chosen cover is the picture of its last commit, unless an undo came after. A record holds the
  source that `apply` took from the pattern database (a hint) and the sources that conversions
  showed (seen).
- The match, in this order. A source on record, hint or seen, gets the cover under any output
  name. Else the name decides, without its extension: a conversion that falls back to AZW3 writes
  the same name with another one. Two records under one such name with different pictures are no
  match (`ambiguous`). A record with a seen source, asked with another source, is no match
  (`other_source`); a hint alone never refuses. A source that is new to the record and brings a
  cover of its own keeps it (`source_has_cover`). Any other match by name is a "use", and adds a
  line with the source as seen.
- The picture is hashed before it is handed out; one that no longer has its digest is not used
  (`picture_changed`).
- `Convert-ToKindle` asks once it knows its output name and has its cover (page 1 of a PDF, or an
  EPUB's own), before Calibre runs, and only when the output folder is the Kindle folder of the
  settings (`paths.kindle`; without `-OutputDir` it is that folder). The two folders are compared
  as full paths, without regard to case or a backslash at the end. A folder reached through a
  junction or a substituted drive letter does not match, and the log says that the question was
  not asked. A conversion answered from the cache writes no file and asks nothing.
- The source's digest is computed today after Calibre, for the pattern database (`source_file_hash`
  in the script that writes it). It is computed once, before the question, and serves both: the
  database gets it in the form it has today, `chosen` gets it in small letters. When it cannot be
  computed, the question goes by name alone.
- On "use", the picture is copied to a temp file of the module, and the copy takes the cover's place.
  The Kindle file, a `-ProduceEpub` copy and the copy the conversion saves under `data/covers/` all
  get it. The page-1 picture that the module made is removed then. An EPUB source's own cover file
  stays where it is: the HTML may link it. The conversion never holds a path into the work folder,
  so no cleanup of its own can remove a checked picture.
- The log line is `Kindle: chosen cover used` or `Kindle: chosen cover not used reason=<code>`.
- The helper is private and adds no parameter to `Convert-ToKindle`: the text above its `param`
  block is near the limit that `tools/verify-manifest.ps1` checks. It follows `Get-EbookSourceRoute`:
  a process with a time limit, which never throws and answers in fixed codes (`no_interpreter`,
  `timeout`, `exit_N`, `unparseable`), with the tool's path and the time limit open to a test. The
  last line is read as JSON, and a reason counts only in the shape of a code. It does not go through
  `Invoke-LlmTargetCli`: that one has no time limit, and the EB-407 tests count its calls. Unlike
  `Get-EbookSourceRoute`, it hands each value over as an argument of its own (the process's argument
  list, in the `--name=value` form), never inside one built command line: a folder that ends in a
  backslash, or a book name that starts with a dash or holds `$(`, must arrive as it is.
- A failed or slow answer never stops a conversion: the book's own cover is used, with a WARN. The
  existing Pester cases point `paths.kindle` at their output folder and have no Python, so the helper
  answers `no_interpreter` in each of them, with that WARN and nothing else.
- The file such a conversion writes is a new file. The journal does not follow it: `apply` and `undo`
  see `changed:file`, and the way on is a new sheet.
- The regression harnesses that convert into the main tree's Kindle folder (`tools/test_pipeline.py`,
  `tools/batch_qa.py`) get a chosen cover like any other conversion into it. The benches write to
  folders of their own and never ask.
- PowerShell computes no rule: it passes the name and the source's digest and acts on the answer.

**Patterns to follow:** `Get-EbookSourceRoute` (a helper process with a time limit and fixed codes);
`tests/Convert-ToKindle.BookDetails.Tests.ps1` (asserting Calibre's arguments);
`tests/Module.TempFiles.Tests.ps1` (reading a file inside the Calibre mock); `Get-EbookTempPath`.

**Test scenarios:**
- Happy path: a commit for folder and name: `chosen` answers "use" with the picture's path, and the
  journal now holds a line with the source's digest as seen.
- Happy path: the same source under another output name: a match by source. The same for a source
  that the commit holds only as a hint.
- Edge case: a commit followed by an undo: no match. A second commit after it: a match, with the
  second picture.
- Edge case: a record with a seen source, the same name asked with another source's digest:
  `other_source`, no picture. A record with only a hint, the same name asked with another source's
  digest and a page-1 cover: "use", and the source is recorded as seen.
- Edge case: another folder with the same name: no match. No journal at all: no match, exit 0.
- Edge case: a commit for `<name>.kfx` and a question for `<name>.azw3`: a match. Commits for both
  with different pictures: `ambiguous`, no picture.
- Edge case: an EPUB source that brings its own cover and a chosen cover for its output name. The
  source is on record: the chosen one is used, and the EPUB's own cover file is still where it was.
  The source is new to the record: `source_has_cover`, the EPUB's own cover is used, and no line is
  added.
- Error path: a journal that cannot be read: "use none" with `unreadable`, exit 3; a picture whose
  bytes changed: `picture_changed`. The conversion's helper treats both as no chosen cover, with a
  WARN.
- Integration (Pester): with the helper answering "use", Calibre's arguments carry `--cover` with a
  temp path whose bytes are the chosen picture's. At the end that temp file and the page-1 picture
  are gone, and the picture in the work folder is still there.
- Integration (Pester): with `-ProduceEpub`, the EPUB step gets the same cover.
- Integration (Pester): an output folder that is not the Kindle folder: the helper is not called.
- Integration (Pester): the helper running out of time: the conversion goes on with page 1 and one
  WARN line.
- Integration (Pester): a book name with `$(`, a backtick, a curly quote and a leading dash, and a
  Kindle folder given with a backslash at its end: the stand-in tool receives each value exactly.
- Integration (Pester): `Get-FileHash` runs once for the source, and the script that writes the
  pattern database, read through a stand-in for the Python program, carries the same digest as
  before the change.
- Integration (Pester): the Kindle folder of the settings written in another case and with a
  backslash at its end: the helper is called. An EPUB source with a cover of its own: the helper
  gets `--source-brings-cover`; a PDF source does not.

**Verification:**
- A conversion into another folder behaves exactly as before, and `tests/Module.TempFiles.Tests.ps1`
  and `tools/verify-manifest.ps1` still pass.

**As built (2026-12-24):**
- **The command.** `chosen --kindle-dir=DIR --name=FILE --to=FILE [--source-sha256=HEX]
  [--source-brings-cover]` writes the picture to `--to`, a new file the conversion names, in place of
  printing a path: the conversion never holds a path into the work folder. The line carries `by`
  (`source` or `name`) and `source` (`noted`, `known`, `unknown`, `not_noted`). Codes beside the
  planned ones: `no_record`; `journal_unreadable`, `usage`, `work_dir_refused`, `error` (exit 3);
  `picture_changed` is exit 1. It closes nothing that a broken run left open, touches no book, and
  takes the lock only to note a source (8 tries, a quarter of a second apart; `not_noted` after
  that, and the cover goes out all the same). Where nothing was chosen it takes 0.17 s and makes no
  work folder.
- **The match is not the planned one.** The plan let a source on record decide before the name.
  Three review rounds showed where that, and the first rework, went wrong (a cover taken back was
  made up from another record of its source; a newer cover on a renamed file lost to the older
  one; a dead record under the name stood in the way of the book's own cover). As built:
  1. A cover that stands under the asked name stays with that file, unless its record saw another
     source. It is a match by source when the record holds the source, else by name.
  2. Where none stands there, what was done last decides, among the records of this name and those
     that hold the source under any name: a cover put in is used, one taken back gives none.
  3. Otherwise `other_source` when a cover stands under the name for another source, else
     `no_record`.
  A word dates from the journal line that gave it (a change's intent, a withdrawal), not from the
  line that finished it: a change left open is committed by a later command. `ambiguous` is left
  for two records under one name with different pictures, which the tool itself cannot write.
- **The note.** A `seen` line goes only to the change the conversion was answered for (its digest
  is checked under the lock). The seen sources stay with the book's first file, over a new cover
  and an undo, and go over to a new file under the name when the pattern database names one of
  them as that file's source. `source_has_cover` notes nothing.
- **`undo` on a book that was converted again** answers `changed:file` and puts nothing back, but
  it withdraws the cover: the next conversion keeps page 1.
- **The conversion.** The source's digest is taken by the file's literal name: read as a pattern,
  a name with square brackets had given the pattern database no digest, or that of the file beside
  it. An output folder given from the current location is read from PowerShell's location, and the
  tool gets the full path. A source that Calibre converts as it is (an EPUB given directly or after
  a failed extraction, a MOBI, a DOCX) counts as bringing a cover; a PDF and a text file do not.
  `find_book` makes the Kindle folder absolute, so a folder given to `apply` from the current
  folder is the same folder to a conversion. `no_record` is logged at INFO. The existing Pester
  cases log one more line and nothing else; `feature-manifest.json` needed no change (the helper is
  private).
- **Known limits, written down in `CLAUDE.md`.** The journal cannot tell that two records are one
  book: a record under the asked name that saw no source answers for whatever is converted under
  that name, and of two files of one source each keeps its own cover. A source that brings a cover
  never becomes known by being converted, so without the database's word at `apply` its own cover
  comes back with every conversion (the plan's rule; Joe's to change). A conversion the database
  did not record can leave a hint that carries the seen sources to another book's new cover.
- **Tests.** 69 cases in `tests/test_cover_change_chosen.py`, 47 in
  `tests/Convert-ToKindle.ChosenCover.Tests.ps1`. Each guard was broken once and a test failed:
  40 of 40 in the match, 17 of 17 in the command, 43 of 43 in the module. The mutation pass after
  the first version found six guards no test held;
  the reviewers found what it could not: faults in the order of the match, where every line was
  covered and the rule itself was wrong.

### Phase C: the published cover

- [x] **Unit 9: The lookup's core, and a rehearsal that measures it**

**Goal:** One edition-by-edition lookup at Open Library and Google Books, with our match rule and
fixed outcome codes; and numbers on what it returns, before any real title is sent.

**Requirements:** R3, R4, R5, R19, R23.

**Dependencies:** Unit 1. Joe's go for the rehearsal (given 2026-12-24).

**Files:**
- Create: `tools/cover_lookup.py`, `tools/cover_lookup_ask.py`
- Create: `data/batch_reports/eb496-cover-lookup/rehearsal-set.json` (sealed: never changed after its
  commit), `.gitattributes` beside it, and for each run `rehearsal-N.json`; for a judged run also
  `rehearsal-N-judged.json` and `rehearsal-N.md`
- Test: `tests/test_cover_lookup.py`, `tests/test_cover_lookup_ask.py`,
  `tests/test_cover_lookup_rehearsal.py`

**Approach (as built, 2026-12-24; what changed from the first plan is under *Key Technical
Decisions*):**
- `tools/cover_lookup_ask.py` makes the requests and nothing else. `works` asks Open Library's
  search once for the words of the main title and the author's family name (at most six words;
  five works come back). `editions_of` asks for a work's editions (at most 100), each with its
  title, subtitle, authors, year, language, ISBNs and cover ids. `covers` asks for one edition's
  cover by three routes, largest first: Google Books by the edition's ISBN (its site names a
  volume for an ISBN, then gives that volume's front cover), Open Library's original by the
  edition's cover id, and Open Library's large size (500 px). Each request ends in one status:
  answered, a clean "none", or a fixed failure code (`timeout`, `no_connection`, `refused`,
  `throttled`, `server`, `unreadable`, `host`, `too_large`).
- **Only a whole answer is "none".** A list that is there and empty, Open Library's 404 for a
  cover (asked with `default=false`), Google's answer that it knows no volume or no cover for the
  ISBN, and Google's own "no image" picture (known by its digest, as Calibre knows it) are "none".
  An answer without its list, a list of which nothing can be read, a body that stops short of the
  length it announced, and Google's 404 where it should name a volume are failures.
- Every request goes by `https`, to a host on the list (`openlibrary.org`,
  `covers.openlibrary.org`, `archive.org` and its storage hosts, `books.google.com`), with the
  client name `cover-lookup/1.0`, which says nothing of this project or its user, no key and no
  contact address. Redirects are followed by this module itself, one step at a time, at most
  four, and only to a host on the list; every host that was contacted is written down. An answer
  is read up to its byte limit and no further, in pieces as they come, so a body that trickles
  cannot outlast the time limit. The pace: 1.1 s between requests, whatever the host.
- The request function is handed in, so every test runs against a stand-in and none opens a
  connection. The sender itself is tested against a stand-in for the connection.
- `tools/cover_lookup.py` holds everything that is ours: the words of the question, the match rule
  (title, author, language, year), which works are asked (those by the author, at most two), the
  order of editions tried (those with an ISBN first, then those with a cover id; at most three),
  the picture rule on what comes back, and the outcome: `found`, `too_small`, `no_cover`,
  `year_differs` (with how far the nearest edition's year lay), `none_found`,
  `could_not_ask:<code>` (`partial` when the list came back and a cover request failed, `picture`
  for a file that is no picture).
- A deadline for each request (20 s) and one for the book (180 s). A deadline passed is
  `could_not_ask:timeout`. Nothing is asked twice in a run, but for a request that a book's
  deadline cut short: the next book may ask it again.
- **The rehearsal** (`rehearse`, `verdict`), on Joe's go. Twenty-one invented queries, each with a
  year, drawn by the session without a look at the sheet: ten for trade and academic books
  published since 1970, some well known and some not (the kind most of Joe's are: 4 of the 39
  ticked books with a year are older than 1970); four for titles long out of copyright; four
  traps (a title with study guides to it, a name as a title with editions in other languages, a
  work in several volumes, a much-reprinted classic); two variants (a title written without its
  colon); and one title and author made of nonsense that no book site can match. The set and the
  pass marks are a tracked file, committed before the first run and sealed: a run refuses a set
  that differs from its commit (`changed:set`).
- The rehearsal asks every route for every edition it tries, to measure them. Its record gives,
  per query: the code, the works and editions listed and whether the lists were full, the
  editions passed by for each clause of the match, and the pixel size of each cover fetched, by
  route; and once, the hosts that were contacted and the digests of the three tools. The covers go
  to `rehearsal\run-N\pictures\`, written out again by the picture rule, with contact pages in
  `pages\`. A run that breaks off still writes its record, and is never judged.
- The queries are the session's own, so it reads them and looks at every cover, and records two
  answers a query in `rehearsal-N-judged.json`: is it the right book, and is it an actual cover
  image by Joe's rule. `verdict` holds the run against the marks and writes `rehearsal-N.md`. It
  judges a run only with the code that made it (`changed:code` otherwise).
- **A gate, with its pass marks fixed before the run.** Unit 10 is built when both hold. Of the
  ten recent titles, at least three end `found` with a cover that is the right book and an actual
  cover. And no query, the traps among them, ends `found` with another book's cover. The nonsense
  query must end in `none_found`, and every host contacted must be on the list. After a wrong
  accept the match is tightened and the rehearsal is run again (Joe's go covers three runs).
  Under three of ten, Unit 10 is not built as written, and the numbers go to Joe with the
  choices. Joe may set another mark before a run, not after it.

**Execution note:** The match rule is written test-first, on invented titles.

**Patterns to follow:** `main`, `_emit` and `Refused` in `tools/cover_sheet.py`; the three-codes
rule of `docs/solutions/best-practices/measurement-harness-null-equals-null-false-agreement-2026-12-12.md`.

**Test scenarios:**
- Happy path (match): an invented "Main Title: A Long Subtitle" against "Main title" by the same
  author in the same year matches; the same title by another author does not; the same title and
  author a year later is `year_differs`, with the distance 1; six years later, with the distance
  in the band "more".
- Edge case (match): accents, a leading article, an ampersand against "and", "Last, First" against
  "First Last", two authors of whom the edition names one: each with its stated result.
- Edge case (match): a subtitle on one side only matches; two different subtitles do not (a study
  guide to the book); an edition in another language than the book's is passed by, and one with no
  language given is not.
- Error path (stand-in for the services): the list comes back and the matched edition's cover
  request is throttled on one route while the other gives a clean "no such cover":
  `could_not_ask:partial`, not `no_cover`. With a cover that passes on the other route: `found`.
  Both routes cleanly without a cover: `no_cover`.
- Edge case: an edition dated "1997", "1997-03" or "1997-03-01" has the year 1997; one with no date
  has none and cannot agree.
- Edge case: a book with no year is never asked; the caller gives it `no_year`.
- Happy path (stand-in): two editions, the second in the right year with a cover that passes:
  `found`, with that edition's ISBN and year recorded and the kind `title_author_year`.
- Error path: the list request is refused, throttled, times out, fails on the server's side or
  gives no JSON: `could_not_ask:<code>` each; it gives an answer without its list:
  `could_not_ask:unreadable`; it gives an empty list: `none_found`; it names an
  edition in the right year whose cover is missing: `no_cover`; whose cover is 300 px high:
  `too_small`; whose cover is a broken file: `could_not_ask:picture`.
- Edge case: a fourth edition with a cover is not asked for after three were tried.
- Error path (requests): an answer that points to a host off the list is not followed (`host`), and
  that host is not contacted; an address that is not `https` is not asked; a cover larger than the
  byte limit is not read to its end (`too_large`); Google's "no image" picture is a clean "none".
- Edge case (requests): the question for an invented title holds the title's words and the
  author's family name and nothing else; no header names this project or its user.
- Edge case: after a lookup, neither stream of our process holds the title or the author.
- Integration: no test opens a connection; the real services are covered by the rehearsal alone,
  and the test files say so.
- As built: 490 tests in the four cover files. Each guard of the three tools was broken once and
  the tests run: the picture rule 26 of 26, the asking module 82 of 82, the lookup 85 of 85, after
  one case that had passed for the wrong reason was written again.

**Verification:**
- Every path ends in exactly one of the fixed codes, and "none" is reported only when Open
  Library answered every request and no edition matched.
- The rehearsal's tables are in this plan (below): per kind of title, how many queries ended
  `found`, how many of those covers were the right book and how many an actual cover, the sizes by
  route, and the gate's verdict.

**What the rehearsal showed (run 2, 2026-12-24; its record, judgments and tables are in
`data/batch_reports/eb496-cover-lookup/`).** Verdict: **pass**. 21 queries, 214 requests, the floor
at 500 px. No request failed, and no address was refused.

| Kind | Queries | found | too_small | no_cover | year_differs | none_found | found: right book | found: actual cover |
|---|---|---|---|---|---|---|---|---|
| recent | 10 | 6 | 1 | 2 | 1 | 0 | 6 | 6 |
| old | 4 | 2 | 0 | 1 | 1 | 0 | 2 | 0 |
| trap | 4 | 4 | 0 | 0 | 0 | 0 | 4 | 3 |
| variant | 2 | 0 | 0 | 0 | 0 | 2 | 0 | 0 |
| nonsense | 1 | 0 | 0 | 0 | 0 | 1 | 0 | 0 |

| Route | Editions asked | A picture came | Passed the rule | Under the floor | No cover | Median long side | Largest |
|---|---|---|---|---|---|---|---|
| Google by ISBN | 33 | 6 | 3 | 0 | 27 | 1,687 | 3,319 |
| Open Library, original | 33 | 23 | 20 | 2 | 10 | 1,500 | 4,475 |
| Open Library, large | 33 | 23 | 20 | 2 | 10 | 500 | 500 |

The gate: 6 of the 10 recent titles were found with the right book's actual cover (the mark is 3),
no query was given another book's cover, the nonsense query matched nothing, and the hosts
contacted were `openlibrary.org`, `covers.openlibrary.org`, `books.google.com`, `archive.org` and
18 of its storage hosts.

What the marks do not count:
- **A quarter of the pictures found are no actual cover:** 3 of 12, two title pages and a bare
  binding, all Open Library originals of scanned old books. None is among the recent titles. On
  the real sheet the reading after the pass undoes such a cover (question 1).
- **Half of the recent covers found are exactly 500 px.** With the floor at 1,000 px, 3 of the 10
  would have been found, not 6.
- **A title written without its colon found nothing** (both variant queries): the search listed
  no work for the longer run of words.
- **Google gave a usable picture for 3 of 33 editions.** It is asked first because its pictures
  are the largest, and it costs two requests an edition.
- **The first edition that passes is taken, not the best:** one trap query took a cover of 406 x
  675 px where the next edition had one of 1,080 x 1,837. Another got the jacket of the first
  volume of a work in several.
- **Lists were cut** for much-reprinted titles (in one, 138 of 504 editions were seen).

The runs (Joe's go covers three). Run 1 was a trial of two queries; Google's Books API refused
both (429, a quota of 0), and it was never judged. That finding moved the list to Open Library.
Run 2 is the one above. The third was kept for
Unit 10's changes to the match (below). Requests
outside the runs, all with the set's own invented queries: one to read Google's refusal, a probe of
12 while the routes were rebuilt, and two wiring checks of the sender (23 and 27 requests). The
last came after the code review: three queries asked again gave run 2's answers, try for try.

Run 2 was judged with the code of its commit. The review's fixes came after it, so `verdict --run
2` now answers `changed:code`, as it should; the tables it wrote stand.

**What the last run showed (run 3, 2026-12-24, with Unit 10's changes to the match and the choice).**
Verdict: **pass**. The same 21 queries, 295 requests, the floor at 500 px, no address refused. One
of 135 questions for a picture failed and decided nothing.

| Kind | Queries | found | too_small | no_cover | year_differs | none_found | found: right book | found: actual cover |
|---|---|---|---|---|---|---|---|---|
| recent | 10 | 6 | 1 | 2 | 1 | 0 | 6 | 6 |
| old | 4 | 4 | 0 | 0 | 0 | 0 | 4 | 0 |
| trap | 4 | 3 | 0 | 1 | 0 | 0 | 3 | 3 |
| variant | 2 | 2 | 0 | 0 | 0 | 0 | 2 | 2 |
| nonsense | 1 | 0 | 0 | 0 | 0 | 1 | 0 | 0 |

| Route | Editions asked | A picture came | Passed the rule | Under the floor | No cover | Median long side | Largest |
|---|---|---|---|---|---|---|---|
| Google by ISBN | 45 | 10 | 6 | 0 | 35 | 1,666 | 3,319 |
| Open Library, original | 45 | 34 | 30 | 3 | 10 | 1,738 | 5,170 |
| Open Library, large | 45 | 35 | 31 | 3 | 10 | 500 | 500 |

- **Titles without their colon are found now:** both variant queries got the right book's cover.
- **The recent titles are as before:** the same 6 of 10, 3 of them 500 px high.
- **No old title got an actual cover:** three title pages and a cloth binding (4 of the 15 pictures
  found). For one of them an actual cover of 500 px was there, and the title page was larger. So a
  cover found for an old book is most likely one that the reading after the pass takes back.
- **One trap query lost its cover.** Of the 7 editions of the year three are tried, those with an ISBN
  first, and none of the three has a cover. Trying the editions that name a cover first would mend
  it. It is not done: the lookup that was rehearsed is the one that runs, and no run is left.

Joe's go for the rehearsal is used up.

- [x] **Unit 10: `find`, and the first lookup on the real sheet**

**Goal:** Every ticked book that can be looked up is looked up once; the covers found are applied;
the counts say how many books are left for stage 3.

**Requirements:** R3, R4, R5, R22, R27, R12, R15.

**Dependencies:** Units 4, 5, 9 and its gate. A round trip shown on real files, a KFX among them
(apply, undo, compared byte for byte, apply again): by Unit 6, or else by this unit's first step.
Joe's go, asked with Unit 6's report and the rehearsal's tables (those of its third run included).

**Files:**
- Modify: `tools/cover_lookup.py`, `tools/cover_lookup_ask.py` (the changes below)
- Modify: `tools/cover_change.py` (`find`)
- Modify: `tools/cover_result_page.py` (the published source and the lookup's reasons)
- Modify: `CLAUDE.md`, `feature-manifest.json`,
  `docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md` (the counts)
- Test: `tests/test_cover_change_find.py`

**Approach:**
- **First, the changes to the match and to the choice that the rehearsal and the code review
  asked for.** Each gets an invented case in `tests/test_cover_lookup.py` first, and all are
  measured together by the rehearsal's third run before any real title is sent. That run must pass
  the same marks, and its tables go under Unit 9's.
  - The search is asked again with fewer words when it lists no work (the two variant queries).
  - Of the editions tried, the largest cover that passes is taken, and the trying stops at the
    first of 1,000 px or more.
  - A book without a subtitle does not match an edition whose subtitle makes it a guide to the
    book, notes on it or a summary of it.
  - The three-word floor for two subtitles that agree does not count a leading article.
  - An edition that names several languages, none of them the book's, is passed by.
  - A work with more than 100 editions is asked for its further pages, up to a stated number
    (each page is a request; how many is settled when it is built).
  - The verdict holds trap and variant queries to "asked" as well, so a trap that could not be
    asked does not count as "no wrong accept".
- `find [--sheet S] [--row ID ... | --file NAME ...] [--title T --author A --year Y]`: the ticked
  rows without a candidate. Left out with a code and never asked: an own book (`own`, by any sheet's
  mark), a missing or placeholder title or author by stage 1's rule (`details_missing`), no year
  (`no_year`). The title and author are the sheet's answers; the three options override them for
  one named book, on Joe's word, and the candidate records that it was found by details given on
  the command. A book that is not ticked is ticked first, with `take --by-rule --tick`, on his word.
- A pause between books; three `could_not_ask` in a row end the run (`blocked`), and the rows not
  reached are `not_asked`. A row asked in an earlier run with a clean answer is not asked again
  unless named, and neither is a book whose published cover was undone as no cover
  (`published_not_a_cover`, read from the journal's withdrawal line).
- A `found` picture becomes the book's candidate (`published`), with the edition's title, author,
  ISBN and year and the kind of match. The result page shows them beside the book's own, for Joe.
  They come from a book site: each is cut to a stated length, a year and an ISBN count only in their
  digit shapes, and the page escapes them like any value it did not write. `find` changes no book:
  `apply` follows.
- The line: counts by code; of `too_small`, the count by size band; of `year_differs`, the count by
  how far the nearest edition's year lay (1, 2 to 5, more); how many books' lists came back full
  (more works than the five listed, more than two by the author, or more than 100 editions of a
  work: there may be editions that were not seen); and the sum left for stage 3
  (`none_found`, `no_cover`, `year_differs`, `no_year`, `published_not_a_cover`), given with and
  without `too_small`.
- The first real run, on Joe's go: `find`, then `apply --rehearse`, `apply`. Where Unit 6 changed no
  real book, or no KFX, the first `apply` names three books, the largest file and a KFX among them:
  each is applied, put back, compared byte for byte with its kept original and applied again, and
  the rest follow only when all three came through.
- Then the covers are read, by Joe's rule, as on any sheet (question 1). Joe is asked which files
  are his own; a full stage-1 `build` shows the covers the books now carry; `result --sheet` for
  that sheet names, by its row ids, the books that carry a published cover; the session reads the
  proof pages, records its guess and `take --by-rule`. Each such row that is ticked again is no
  actual cover image (a first page or a binding that the book site gives as its cover): `undo
  --not-a-cover` puts the book back, and it is left for stage 3. Then `result`.
- The counts go into the origin document, and stage 3 is planned from them. What becomes of the
  `too_small` books (the small cover, or a generated one) is put to Joe with the counts by band.

**Patterns to follow:** `take_by_rule` in `tools/cover_sheet.py` for a command that works from the
sheet's answers.

**Test scenarios:**
- Happy path: a sheet of six ticked rows and a stand-in lookup with one answer of each kind: one
  candidate recorded, the line's counts are one each, exit 1 (rows left with a code).
- Edge case: an own row, a row with a placeholder author and a row with no year are never passed to
  the lookup, and the stand-in's call count shows it.
- Edge case: a second `find` asks only the row that could not be asked before; `--row` asks a row
  again whatever its last answer.
- Edge case: a book whose published cover was undone with `--not-a-cover` is not passed to the
  lookup and is counted `published_not_a_cover`; `--row` asks it again.
- Happy path: the line gives `year_differs` in its three bands, `too_small` by size band, the count
  of full lists, and the sum for stage 3 with and without `too_small`; the stand-in's answers are
  chosen so that each number differs.
- Edge case: `result --sheet` for a sheet built after an `apply` names the changed books by that
  sheet's row ids, not by the ids of the sheet their candidates were made on.
- Edge case: `--title`, `--author` and `--year` without exactly one `--row`: `usage`.
- Error path: three failures in a row: the run stops with `blocked`, the rows not reached are
  `not_asked`, exit 1, and the next run asks them.
- Edge case: a row that only an older sheet marks as own is `own` and is never passed to the lookup.
- Edge case: an edition whose title and author hold markup: the result page shows them as text, and
  an ISBN or a year that is not digits is left off the page.
- Edge case: a cover found with `--title` given for a named row is applied although the sheet's title
  differs.
- Error path: the lock is held: `busy`. No Calibre: `no_calibre`, exit 3.
- Integration: `find`, `apply`, `result` on the stand-in: the found row's book carries the picture,
  and the result page names its source as published, by title, author and year.
- Edge case: no line holds a title, an author or an ISBN.

**As built (2026-12-24):**
- **Whether a book is ticked** is what the newest sheet with answers that has it says, for `find` and
  for `apply`. A sheet without answers says nothing. The details that must not have changed
  (`changed:details`) are those of the sheet the cover was found on: a later sheet starts from the
  file's own details again, and that corrects nothing. A title or an author that Joe corrects on a
  later sheet does count. A detail given on the command is not compared; the others are.
- **What the sites said is kept** in `lookups.json`, written after every book, with the digest of the
  details it was asked by. A run that was stopped keeps what it had. Corrected details, or a file
  that a new sheet was built from, are asked about anew.
- **The language is read from the file** (its OPF, as Calibre gives it), because the sheet holds none.
  So `find` needs Calibre, and a book Calibre cannot read is `not_opened` and is not asked about. For a
  book this tool changed before, the kept first file is read.
- **More codes than planned:** `not_ticked` and `changed:file` (named rows as well), `has_candidate`,
  `withdrawn`, and the refusals `no_answers`, `nothing_ticked`, `lookups_unreadable` and
  `sheet_unreadable`.
- **Fewer words** means half of them, down to two: six, three, two. A search that did not come is not
  asked again. **Further pages:** five of a hundred editions. **A guide** is told by whole words of the
  subtitle (`_ABOUT_THE_BOOK`).
- Open Library's large size is its original made smaller. It is asked for only where the original did
  not pass; the measuring run asks it all the same, writes it down and never takes it.
- The result page shows why a lookup gave no cover only while the details it went by still stand.
- **Two reviewers read it after the tests passed** (one the match, one the command) and gave 19
  findings, each shown by running it. 16 are mended, 1 is mended in part and 2 are known limits (below);
  each mend began with a failing test. The two that could have done harm:
  - A sheet that cannot be read was passed over, and with it Joe's marks on it. A book of his own was
    then asked about by its title. Now such a sheet stops `find`, an `apply` of a found cover and the
    cut pages of `offer`; `undo` goes on.
  - A solutions manual, a teacher's edition or one volume of several passed for the book itself, and
    "C", "C++" and "C#" were one title.
  - Also: an empty list beside an error or a count above zero passed for "none found"; measuring could
    decide otherwise than the plain lookup when the sites were slow (it now decides first and asks the
    rest afterwards); a book converted again after its cover went in was `found` for ever; a plain undo
    was forgotten without `candidates.json`; a run the sites did not answer wiped out earlier answers.
- **Each guard was broken once** (238 breakages) and the tests notice every one. The first pass left 16:
  tests that were missing or not run for that file, two guards that did nothing (taken out), and one
  fault. A failure to answer about one given year had left the answer to another given year standing.
- **Known limits.** A book that was put back stands on a sheet built from the changed file as
  `changed:file`: name it on the older sheet, with `--sheet`. A Kindle file that is itself a summary
  or a guide, with a title that does not say so, gets the original's cover. "Commentary" and "test
  bank" are not taken for guides. Whether a book is ticked goes by its file name, so two Kindle folders
  with a file of one name would share a tick; there is one folder.

**The real lookup (2026-12-25, on Joe's go):** 27 of the 43 ticked books were asked about, with 84
requests, all to hosts on the list. 4 covers were found and put in, and **1 stands** (`c077`). The
other three were no actual cover and were put back. 38 of the 43 have no new cover. The counts are in
the requirements file, *The first lookup*.
- **Changed from the plan:** no full sheet was built for the reading. A script outside the
  repository read the covers of the four books as they lay in the folder and wrote them to one page in
  `cut\`. A full build would have shown 82 books that had not changed, and needed Joe's word on which
  files are his own.
- **`offer --cut-proof` does not serve for that reading.** For a book that was changed before, it
  shows the first cover, because a cut is made from that one.

**Verification:**
- Each ticked row has exactly one outcome, and the counts add up to the ticked rows.
- On the real sheet: 43 rows accounted for, and the number left for stage 3 is written down, with
  and without `too_small`.
- After the run, every book that carries a published cover was read by Joe's rule, and those whose
  new cover is no actual cover are put back.

## System-Wide Impact

- **Interaction graph:** `Convert-ToKindle` gains one question to a Python command before Calibre
  runs, only for the real Kindle folder. `Send-ToKindle -Email` reads a Kindle file's cover when it
  builds an EPUB, and finds the EPUB beside a file and its saved HTML by their exact names.
  `Invoke-EbookPipeline` and `Invoke-ConvergeLoop` call both and get the same. The scheduled
  pipeline task runs as the same user and so reads the same journal.
- **Stage 1's sheet:** a changed file keeps its time stamp, so `build --new` does not list it and no
  changed book comes back on a later sheet by itself. A full `build` reads every file again and
  shows the covers the books then carry, a fetched cover or a picture file of Joe's among them, as
  R21 says for any book that is not his own; before one, Joe is asked which files are his own, as
  before every build. Unit 10 ends its first run with such a build, so that every fetched cover is
  read by Joe's rule once. A book converted again is a new file and is listed, as any conversion
  is, with its chosen cover (Unit 8). A `build` that runs while a cover is being changed leaves a
  file caught in the swap out and says so, as it does for any file that changes while it is read;
  it is run again afterwards.
- **Other programs that watch the folder:** during a swap the book's name is absent from the folder
  for a moment (the live file is renamed aside before the new one gets the name). A program that
  lists the folder then, the scheduled pipeline or a sync tool, sees one file fewer; no command here
  waits on them, and the settle step leaves no such gap behind. A changed file keeps its old time
  stamp, so a backup that goes by time alone does not copy it again; one that goes by size or
  digest does.
- **Error propagation:** in Python every failure is a fixed code on one line; in PowerShell a failed
  question about a chosen cover, or a failed read of a cover for the mail copy, is a WARN and the old
  behaviour, never a failed conversion or a failed send.
- **State lifecycle risks:** a change broken off at any step is settled from the journal and the
  file's digest. `kept\` and `set_aside\` only grow; the result sheet says how large they are.
  `candidates.json` is written through a temp file and a replace, and nothing is decided from it
  alone. The journal only ever gains lines, each written through to disk; a last line cut off by a
  crash is taken off before the next one is added.
- **API surface parity:** the USB route of `Send-ToKindle` sends the Kindle file itself, which
  carries the new cover. `-CoverImage` there is unchanged.
- **Integration coverage:** the real writers on real formats are covered by the probe (Unit 2), the
  rehearsal on the real folder (Unit 6) and the live tests (`EB496_LIVE=1`). As built, those build an
  invented EPUB and an invented KFX: Calibre makes a KFX with Kindle Previewer in about 20 s, which
  this plan had not counted on. An AZW3 has no writer. No batch runs before a round trip (apply,
  undo, compared byte for byte, apply) was shown on real files, a KFX among them (Unit 6, or the
  first step of Unit 10).
- **Unchanged invariants:** no Kindle file's text, pictures but the cover, links, contents list,
  title, author or identifiers; the pattern database, which is read and never written; what
  `data/covers/` is (a conversion saves the cover it used there, and nothing reads it); the seven
  files of `_compute_pipeline_hash`; what `Send-ToKindle` returns and logs; conversions into any
  folder but the configured Kindle folder.

## Alternative Approaches Considered

- **`fetch-ebook-metadata`, the command the origin had in mind.** Rejected for the three faults under
  *Problem Frame*. It becomes usable for covers with Calibre 9.21.
- **Asking through Calibre's plugins** (a script run inside Calibre with `calibre-debug -e`, calling
  the Google Books plugin's `identify`). This was the first plan, because R19 named Calibre's
  lookup. Set aside on Joe's word (2026-12-24) for asking the two services directly: the plugin
  drops a throttled edition with only a log line, it falls back to a general web search that would
  have had to be stopped by replacing a function inside Calibre, and the script would have been
  tied to one plugin version.
- **A Google API key of Joe's own**, so that Google Books lists the editions as first planned.
  Not taken: every title would then be asked under his Google account, and Open Library lists
  editions without a key. It stays his to choose if Open Library's lists prove too thin.
- **Upgrading Calibre now.** It mends the command and brings Amazon's large covers back through a
  headless browser. Rejected for now: it changes the converter while EB-494 measures it, and it is a
  larger change than this stage needs before the rehearsal has shown that the yield is poor.
- **A new conversion of each book with `--cover`.** It would give a clean file in every format.
  Rejected: it changes the book's text wherever the converter has changed since the book was made,
  which nobody asked for and no undo of a cover should have to carry; it takes minutes to hours a
  book, a scan read by OCR the longest; the saved HTML
  cannot be converted again (pooled pictures); and the pattern database names a source for some
  files only, and not surely.
- **Changing only the mail copy.** Joe sees only what is mailed. Rejected as the first way: the
  Kindle file is what the sheet shows and what a later send builds from, so the two would disagree
  for ever. It is the way on if Unit 2's gate closes for KFX: the KFX then stays as it is, its row
  says so, and whether its mail copy may take the cover alone is decided then (see *Deferred to
  Implementation*).
- **A rule that finds the spine of a jacket.** Rejected for four books; the session names the part.

## Risks & Dependencies

| Risk | Mitigation |
|------|------------|
| The writer reports success and wrote nothing, or wrote something else | The four checks on the copy; nothing replaces a book unchecked |
| A KFX written whole comes back with changed text, a lost picture or link, or new identifiers | Content and details compared before and after (the fourth check); Unit 2's probe is a gate for KFX; the first original kept; undo exact |
| A cover the session misjudged, or a wrong published match, replaces a good cover without a look | The rehearsal counts wrong accepts before any real book is asked; after a lookup pass every fetched cover is read by Joe's rule on a new sheet, and a non-cover is undone; undo per book; the result sheet shows Joe old and new side by side; the year rule |
| A throttled or half-answered lookup reads as "nothing found", and the book is never asked again | Only a whole answer counts as "none": a failed request inside an answer is `could_not_ask:partial`, and the book is asked again |
| The rehearsal passes on famous old titles and the real books get nothing | The rehearsal's titles are mostly recent trade and academic books, with traps; its pass marks are fixed before the run |
| The floor refuses covers that would look fine, or lets through covers that look poor | The floor is one constant, set at 500 px by Joe's look at two test mails with smaller covers (question 6); a larger cover is taken first; the probe counts the sizes of the covers kept as good; a run's record holds every picture's size; `too_small` books are Joe's call from the counts |
| A book of Joe's own reaches a page the session opens, or its title goes out in a lookup | A file that any sheet marks as his own is own for every command here; own rows on no cut proof; the session opens no result page and no picture file of his; a changed file keeps its time stamp and so does not come back as a new book |
| A title goes to a host that is no book site | Every request goes to a host on a short list, redirects are followed one step at a time and only to that list, and a test shows a host off the list is never contacted; the rehearsal writes down every host |
| Text from a book site, or a title, runs as markup in the result page | Every value the tool did not write is escaped; the page holds no script and its policy allows none |
| An EPUB built at a later send carries a cover that was undone | `undo` sets it aside, only when none lay there before, the Kindle file was put back in this undo and the EPUB's cover is the picture being undone; the next send builds a fresh one. Any other EPUB is left (`epub_left`) |
| A changed book is renamed or moved, and a later run takes the changed file for an original | A changed file is known by its digest: `renamed`, no new chain; `result` lists such books |
| The journal is lost, or restored from a backup older than the files | Accepted, and said in `CLAUDE.md`: the tool then undoes nothing and takes a changed file for an original. The kept originals are still whole in `kept\`, and each names its book by its own details. `EBOOK_COVER_CHANGE_DIR` can point to a folder that is backed up |
| A chosen cover replaces the cover a new source brings | `source_has_cover`: a source new to the record keeps its own cover |
| A harness conversion of a baseline book in the main tree comes out with a chosen cover | Accepted: the cover is no part of what the baselines count, and the log says `Kindle: chosen cover used` |
| With the lower floor, a site's "no image" placeholder passes as a cover | Google's is known by its digest and Open Library is asked with `default=false`, which gives 404 in place of a blank; the reading after the pass would tick one that got through; the near-uniform check stays |
| A power loss leaves a renamed file whose bytes never reached the disk | Kept files and new files are written through to disk before they get their names |
| A conversion finishes a book's file in the instant before the swap | The swap never overwrites: the live file is renamed aside and hashed first |
| The lookup returns only small covers | The rehearsal measures first; the gate before Unit 10; the choices go to Joe |
| Google Books or Open Library blocks, throttles or changes its answers | `could_not_ask`, never "none", also for one failed request inside an answer; three in a row end the run; an answer in a shape the tool does not know is `unreadable`, not "none" |
| A conversion or the scheduled task writes a book while `apply` replaces it | The digest check just before the replace, the new hash after it, `file_in_use`; the next run reports `changed:file` |
| Kept originals fill the disk (files up to 745 MB) | A space check before each change; the result sheet shows the total; `EBOOK_COVER_CHANGE_DIR` moves the folder |
| A changed book is mailed before Unit 7 is live in the main tree, and the older send leaves a mail copy without a cover beside it | `result` names the books that are `mail_ready`, and Joe mails one of those; Unit 7 can land first; a mail copy left without a cover is changed by the next `apply` like any EPUB beside the file |
| The module change reaches the main tree only when it is pulled, which waits for EB-494 | Units 1 to 6 need no pull (they run from this work tree with `--kindle-dir`); the sheet states what is not live yet |
| A title or a file name leaks into a line, a log or a proof | One JSON line of counts, ids and codes; nothing of a book on either stream, a Calibre child's output thrown away; tests assert both streams; own books on no proof |

Dependencies: Calibre 9.9 with KFX Input 2.30.0 and KFX Output 2.19.0, as installed; stage 1's sheet
`20261223-1` and its answers; the pattern database, read only, where it is there; Joe's go three
times: for the rehearsal (Unit 9; given 2026-12-24), for the first real pass (Unit 6) and for the
first lookup (Unit 10).

## Phased Delivery

- **Units 1 and 9 land first, together:** the picture rule, the lookup's core and the rehearsal.
  Joe gave his go for the rehearsal on 2026-12-24, and its numbers size everything after it. Done
  2026-12-24: the rehearsal passed (6 of 10 recent titles; see Unit 9), so Unit 10 is built.
- **Phase A** comes before the real lookup because everything else rests on a safe change and an
  exact undo, and because four books can be done with no lookup at all.
- **Phase B** makes the change show on the Kindle for a book with no mail copy yet, and keeps it
  through a new conversion. It is live for Joe once the main tree is pulled. Unit 7 of it stands
  alone and is best landed first, as a small pull request of its own: until the tree Joe sends from
  has it, a changed book without an EPUB beside it cannot be mailed with its new cover.
- **Phase C** is last to land because it is the only part that sends anything out, and its second
  unit is built only if the first shows that covers of a usable size, of the right book, come back.
  Its rehearsal does not wait for Phases A and B: it needs Unit 1 and Joe's go only, and it runs
  first. Its numbers size everything after it: whether Unit 10 is built, what the floor should
  be, and how many books stage 3 will have. A poor yield found after Phases A and B were built
  would have cost nothing that is wasted (four books still change, and the change is still safe),
  but Joe would have waited longer to hear it.

## Documentation / Operational Notes

- `CLAUDE.md`: a section "Cover change (EB-496, stage 2)" beside stage 1's: the commands, the codes,
  the work folder, what the session may open (`cut\` and `rehearsal\` only, never
  `candidates.json`, `journal.jsonl`, `result\`, `kept\`, `set_aside\` or `pictures\`), that real
  runs need Joe's go, and that a lookup pass ends with a full sheet read by his rule. Stage 1's
  section loses "not built".
- `feature-manifest.json`: the new tools as critical files.
- The origin document gets a dated note of what planning settled, and the counts after Units 6 and 10.
- Real runs go from a work tree with `--kindle-dir`, or from the main tree once it is pulled. The
  work folder is never inside either.
- `ce:compound` after the last unit: `ebook-meta` as a writer, Calibre's lookup read from its source,
  and the mail copy. From Unit 2: a read option that writes (check a read by the file's digest), a
  probe whose baseline its own read had changed, a reader that normalises and so hides a stored
  change, a splat of one string in PowerShell, and a comparison that passed on what an earlier one
  left in its folder.

## Sources & References

- **Origin document:**
  [docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md](../brainstorms/2026-12-23-eb496-cover-replacement-requirements.md)
- Stage 1's plan: `docs/plans/2026-12-23-002-feat-eb496-cover-contact-sheet-plan.md`
- Related code: `tools/book_own_cover.py`, `tools/cover_sheet.py`, `tools/cover_sheet_page.py`,
  `tools/book_filer/journal.py`, `tools/book_filer/actuate.py`, `module/EbookAutomation.psm1`
  (`Convert-ToKindle`, `Send-ToKindle`, `Get-EbookOwnDetails`)
- Related PRs: #342 (stage 1), #348 (`take --by-rule`)
- External: Calibre 9.9.0 source and changelog (github.com/kovidgoyal/calibre);
  manual.calibre-ebook.com (`ebook-meta`, `ebook-polish`, `fetch-ebook-metadata`, `calibre-debug`);
  openlibrary.org/dev/docs/api/covers and openlibrary.org/dev/docs/api/search
- The rehearsal's records: `data/batch_reports/eb496-cover-lookup/`
