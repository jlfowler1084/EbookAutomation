---
date: 2026-12-23
topic: eb496-cover-replacement
ticket: EB-496
---

# EB-496: Replace poor covers on converted books

> **Revised by the document review (2026-12-23).** Six reviewers read the first version and checked it
> against the code and the files. Several of its facts were wrong and are corrected below. Joe then
> answered three of the six questions it raised: he sends by mail, the contact sheet comes first as a
> stage of its own, and the rest is sized by his ticks. Three questions wait for those counts.

> **Stage 1 is done (2026-12-23).** The sheet was made, and Joe answered it with a rule in place of
> ticks: everything that is not an actual cover image is replaced. 40 of the 86 books the session could
> look at fall under it. The counts are under *Stage 1 result*. Questions 2 and 3 can now be answered.

> **Joe's answers (2026-12-24).** The three whole jackets are replaced too, which makes 43. A published
> match by title and author is used only when the year agrees as well, and is then applied without a
> look; otherwise the cover is generated. The sheet does not offer a book's own first pages. Later
> sheets are answered by his rule. The test book of question 1 was mailed twice, and he sees both
> copies in the Kindle library, each once: a mailed cover shows, and a book mailed again arrives as a
> second copy beside the first. Nothing is left to answer before the later stages are planned.

> **Planned (2026-12-24).** The next stage is planned in
> `docs/plans/2026-12-24-001-feat-eb496-cover-change-stage-2-plan.md`: everything that needs no image
> model. That is the change to a Kindle file and its mail copy, the undo, the result sheet, Joe's own
> picture, the front cut out of a jacket picture, and the published lookup. Generated covers are a
> stage of their own after it. Planning read Calibre's source and found three things here that do not
> hold as written: the lookup command (Problem Frame, R3, R19), the ISBN route (R3) and a page of the
> source (R6). Each is marked "Planning (2026-12-24)" where it stands.

> **Joe's answers on the plan (2026-12-24, his words: "proceed with recommendations and then the
> rehearsal").** The plan's six recommendations stand. (1) After a lookup pass the session reads the
> fetched covers on a new sheet by his rule, and a picture that is no actual cover is put back.
> (2) "The year agrees" is the same year. (3) The rehearsal has his go; the first real pass and the
> real lookup are asked for when they are due. (4) Old copies on the Kindle are his to delete, and
> nothing is mailed for him. (5) The lookup asks Google Books and Open Library directly, not through
> Calibre (R19 is changed below). (6) The invented test book is mailed twice more, with smaller
> covers, to find the smallest cover that still looks right.

> **What the first build and the rehearsal showed (2026-12-24).** The picture rule, the lookup and
> its rehearsal are built (the plan's Units 1 and 9).
> - **Google Books lists nothing without a key.** Its Books API answers every request without one
>   with 429 and a quota of 0. That is Google's own limit and is not worked around. Open Library
>   lists the editions instead; Google's site still gives the cover for an ISBN. So a title goes to
>   Open Library only, and Google sees the ISBN of an edition that matched (R19, as built).
> - **The rehearsal passed.** With 21 invented queries (214 requests), 6 of the 10 recent titles
>   were found with the right book's actual cover (the mark was 3), no query was given another
>   book's cover, and a title made of nonsense matched nothing. Its tables are in the plan, Unit 9.
> - **The smallest cover taken is 500 px on its long side.** Joe saw the two test mails (covers 500
>   and 700 px high) and said "the covers look fine"; the answer came through his roadmap session.
>   He named no size, so "both pass" is a reading, and his to overrule. With the first floor of
>   1,000 px, 3 of the 10 would have been found.
> - **A quarter of the pictures found are no actual cover** (3 of 12: title pages and a bare
>   binding, all of scanned old books). The reading after a lookup pass puts such a book back.

## Problem Frame

`Convert-ToKindle` takes page 1 of a PDF as the book's cover, and an EPUB's own cover (EB-180). It never
looks at what page 1 shows. On some scans page 1 is a library slip or a blank page, and that page becomes
the book's cover.

Since SB-301 the R9700 serves an image model (`sb-image`, Ming-Image-0.2-Design) at no cost per picture.
Joe wants to use it for two things: covers for books that lack a good one, and later pictures inside
books he compiles from several sources (the Monte Cristo Spanish course was the first such book). He
chose covers as the first target. This document is about covers only.

**What the brainstorm and its review checked (2026-12-23):**
- **The converted books are the 92 Kindle files in `output/kindle`.** `data/covers/` is not a list of
  them. It holds 114 pictures, one from every conversion wherever its output went, bench and test runs
  included. 81 share a name with a Kindle file, 33 have no Kindle file, and 11 Kindle files have no
  saved picture.
- **The fault is real, but its example is a bench run.** The saved cover of The Hindu Pantheon is a
  Delhi library's accession slip. That book exists only as a scan-bench run, so it shows the kind of
  fault and is not one of the 92.
- **How many of the 92 have a poor cover was not known.** Nobody had looked at them all. File size does
  not tell: the smallest saved picture (31 KB) is a good publisher's cover. The sheet has since answered
  it: 43 of the 86 that were looked at (*Stage 1 result*).
- **Stored titles and authors are often not the book's.** Of the 92 file names, 14 have no
  "Title - Author" form, and about a dozen end in a placeholder or an account name (Unknown, moocow,
  Dads Computer).
- **Almost no book carries a usable ISBN.** The pattern database has one on 25 of 163 metadata rows,
  and 1 of the 25 passes the checksum. 20 are 12 digits long, because the file-name pattern reads only
  12 digits of a 13-digit ISBN.
- **Calibre can find published covers.** Its `fetch-ebook-metadata` is installed and saves a cover by
  ISBN or by title and author. No new service or key is needed. By default it asks Google, Google
  Images, Amazon, Edelweiss and Open Library. Google Images returns any picture that fits the words.
  **Planning (2026-12-24):** on the installed Calibre 9.9 this command cannot be held to book sites
  for the cover, it ends the same way for "none found" and "could not ask", and it merges editions
  into one answer, so its year says nothing about its cover. The plan asks Calibre's Google Books and
  Open Library plugins instead, one edition at a time.
- **Mail does not carry a replaced cover.** A conversion with `-EmailToKindle` makes an EPUB with the
  cover of that moment. `Send-ToKindle -Email` on a Kindle file with no EPUB beside it builds one from
  the saved HTML, with no cover at all.
- **A book cannot be converted again from its saved HTML.** The pictures of all books are pooled in one
  folder there, and the HTML's links to them lead nowhere. 46 of the 85 saved HTML files link pictures.
- **The image model cannot letter.** It prints a nonsense caption under most engravings and puts labels
  in the wrong place. Its PNGs are slightly see-through. A new seed changes little, so the prompt
  decides the picture. A cover-sized picture takes about 28 s.
- **The R9700 holds one model at a time, and rests with one loaded.** Taking it for pictures stops the
  model that is there at once. The node's status names that model. It does not say whether a job is
  using it.
- **Saved covers are not tracked.** `data/covers/` is in `.gitignore`.

```mermaid
flowchart TB
    A[Joe ticks the books with a poor cover] --> B{Joe named a look, a page or a picture?}
    B -- yes --> F[Use Joe's choice]
    B -- no --> C{Calibre's lookup}
    C -- found --> D[Use the published cover]
    C -- answered, none found --> N{R9700 free, or Joe says take it?}
    C -- could not ask --> X[Leave the book unchanged, with the reason]
    N -- yes --> E[Generate a cover]
    N -- no --> X
    D --> K[Check the picture file]
    E --> K
    F --> K
    K --> G[Apply at once and keep the old files]
    G --> H[Result sheet: old, new, where it came from]
    X --> H
    H --> I[Joe puts a book back where he wants to]
```

## Requirements

**Stage 1 is the contact sheet alone: R1, R21, R22, R26, and of R27 the mark on the sheet.** It changes
no book and needs no lookup and
no image model. The other requirements stand as written, but how much of them is built is decided on the
sheet's counts: how many books Joe ticks, and of what kind. Stage 1 was done on 2026-12-23; the counts
are under *Stage 1 result*.

**Choosing the books**
- R1. One pass over the converted books starts from a contact sheet: for every Kindle file in
  `output/kindle`, the cover the file itself carries, with the title and author as they are stored. A
  first guess at the poor covers is already ticked. Joe corrects the ticks. Only ticked books change.
  Since 2026-12-24 (Joe): a sheet is answered by his rule (R21) unless he asks to look at it. The
  session's reading is recorded as the answer, he changes a tick by saying so, and no browser is needed.
- R21. The first guess is made once, by eye, in the session that makes the sheet. It is a suggestion on
  a sheet Joe corrects. No software that judges covers is built. The session is a hosted model, so the
  covers it looks at leave this machine. Joe's decision (2026-12-23): it looks at every cover but those
  of the books he compiled himself (R27), which come to him without a guess.
  Joe's rule (2026-12-23), given on the first sheet in place of his own ticks: everything that is not an
  actual cover image is replaced. That is a page of text, a title page, a bare binding, and a
  placeholder cover that a tool made. The session applies the rule to the covers it sees, and the result
  is recorded as the sheet's answers, marked as not looked at by Joe. He can still correct it on the
  sheet. On 2026-12-24 he added the whole jacket, back and front in one picture: it is replaced too. A
  document's own front page stays.
- R22. The sheet shows the title and author exactly as the lookup and the cover's type will use them.
  Joe can correct them on the sheet, and the command takes a title and author as `Convert-ToKindle`
  does. A placeholder or missing title or author (the rule of `tools/junk_metadata.py`) is never looked
  up and never set in type: the book is left unchanged with that reason.
- R26. The sheet can be made again at any time for the books converted since the last one, so that a
  new poor cover is caught before the book is mailed.
- R2. After the pass, a command replaces the cover of one named book, or of several. Conversion itself
  does not judge covers.
- R27. A book Joe compiled himself (the SecondBrain books, the Monte Cristo course) can be marked as his
  own, on the sheet or on the command. It gets no lookup: its cover is generated, or is Joe's own choice.

**Finding a cover**
- R3. For a marked book the published cover is looked for first, through Calibre's lookup: by ISBN when
  the book has one that passes its checksum, otherwise by title and author. An ISBN that finds nothing
  falls through to title and author. A match by title and author counts only when its year agrees with
  the book's own (Joe, 2026-12-24). One that does not agree is treated as none found (R5), so the
  cover is generated.
  **Planning (2026-12-24):** no Kindle file carries an ISBN (only `calibre` and `mobi-asin`
  identifiers), so the ISBN route is not built in stage 2. It is added when a converted book has one.
- R4. The way the match was made (ISBN, or title and author only) is recorded with the cover.
- R5. A cover is generated only when the lookup answered and found none. A lookup that could not be
  made (no connection, a refusal, a timeout) leaves the book unchanged with that reason.
- R6. The command also takes Joe's own choice in place of the search: a look by name, a page of the
  book's own source, or a picture file of his.
  **Planning (2026-12-24):** stage 2 takes a picture file. A page of the source is given as a picture
  file for now: no Kindle file names its source, and the pattern database, which records each
  conversion's output with its source, does not name one for every file, nor surely the right one.
  The plan's probe counts how many of the files it names. A look by name comes with generated covers.
- R23. Any cover is checked before it is applied, whether fetched, generated or Joe's own file. It
  decodes fully as a JPEG or PNG, it is neither too small to serve as a cover nor beyond a stated size,
  and it is written out again by this project's code. A fetched file that fails is treated as a lookup
  that could not be made (R5).

**Generated covers**
- R7. The look fits the book's subject and era. It comes from a small named set of looks (an engraving
  or a woodcut for an old book, something modern for a recent one). A rule picks the look, and Joe can
  name another.
- R8. Title and author are set in real type by code, never drawn by the model. They read at the size of
  a Kindle library thumbnail, also in grey.
- R9. A generated picture is cleaned before use: flattened onto white, and any caption or lettering the
  model drew is removed.
- R10. Each look in the set is tried on real books before the pass. Joe sees one sample sheet and may
  strike a look. Nothing else about the looks needs his approval.
- R11. Each generated picture gets one provenance record, as SecondBrain's `image-manifest` v1 schema
  defines. The record describes the picture as the server returned it, before R9's cleanup.

**Applying and undoing**
- R12. A new cover is applied to the book's Kindle file at once, with no approval step.
- R25. A book mailed after its cover was changed arrives with the new cover. Joe sends by mail, and the
  mailed copy is an EPUB made apart from the Kindle file, so the cover has to reach that copy too.
  Seen on the test book (2026-12-24): the mailed cover shows, and a book that is mailed again arrives
  as a second copy. A copy already on the Kindle therefore keeps its old cover. The new cover shows
  only on a copy mailed after the change, and the old copy stays until Joe deletes it there. The
  result sheet (R15) says so, and names the changed books that were sent before, as far as the send
  log knows them.
- R13. Before the first change to a book, its Kindle file and its cover picture are kept as they were,
  in a place no conversion writes to. One command puts them back, byte for byte.
- R14. A chosen cover stays when the book is converted again. Page 1 does not come back.
- R15. After the pass a result sheet shows, for every ticked book, the old cover, the new one and where
  it came from: published by ISBN, published by title and author, generated (with its look), or Joe's
  own choice. Matches by title and author only are marked. A book that was not changed is listed with
  the reason.
- R16. This work sends nothing to the Kindle. The result sheet lists the changed books, and sending them
  stays Joe's.

**Limits**
- R17. The cover job follows the R9700 rules of SB-301. Generation is attended: Joe starts it and is
  there to answer. When another model is loaded on the node, the job asks him before it takes the node.
  Without his yes, and when the node is held or busy, books that need a generated cover are left
  unchanged with the reason. Published covers do not need the node and are applied all the same. The
  job never sends a request again after a timeout.
- R24. The image server's key is read from Bitwarden when the job runs, with Joe there to unlock the
  vault. No vault password, session token or copy of the key is stored for this job.
- R18. No paid service draws a picture or chooses a look, ever. Local models and fixed rules only.
- R19. Calibre's lookup is the only request the tools make that leaves the home network. It sends the
  title, author and ISBN of each marked book to the sites the lookup is set to ask. Generation requests,
  with the key, go only to the R9700 over its cable address. Fetched and generated covers stay on this
  machine and out of the repository. One thing besides the lookup leaves this machine: the covers the
  session looks at for the first guess (R21), and again on the pages of the ticked rows. Joe's own books
  are on neither.
  **Planning (2026-12-24):** the lookup asks Google Books for the editions of a title, and Open Library
  and Google Books for the cover of the edition that matched, through Calibre's own plugins. No ISBN
  is sent, because no book has one. A rehearsal with invented queries writes down every host that was
  contacted before any real title is sent. After a lookup pass a full sheet is built, and the
  fetched covers on it are read by his rule like any cover (R21): what a book site holds as a cover
  can be a first page.
  **Changed by Joe (2026-12-24):** the tool asks the same two services directly, not through
  Calibre. The same titles and authors go to the same sites, with no key and no contact address. A
  throttled answer can then no longer pass for "none found". So the first sentence of R19 now
  reads: the published lookup is the only request the tools make that leaves the home network.
  **As built (2026-12-24):** Google's Books API answers no request without a key, so the two
  services have other parts than first planned. Open Library gets the words of the main title (at
  most six) and the author's family name, and lists the works and their editions. Google gets only
  the ISBN of an edition that passed the match, and gives that edition's cover. Open Library gives
  covers by its own cover ids. The hosts contacted are `openlibrary.org`, `covers.openlibrary.org`,
  `archive.org` and its storage hosts (where Open Library keeps its covers), and
  `books.google.com`; an answer that points anywhere else is not followed. No key and no contact
  address is sent, and the client names itself `cover-lookup/1.0`. A Google key of Joe's own would
  let Google list the editions; then every title would be asked under his account. It is his to
  choose and is not needed.
- R20. The part that talks to the image server (taking the node, the request, the cleanup, the record)
  can be used without the cover logic, so the later work on pictures inside books starts from it. The
  rules on taking the node, on never sending again and on the key live inside that part, so a later
  caller cannot skip them.

## Success Criteria

- Every book Joe ticked ends with the published cover or a generated one whose title reads as a Kindle
  thumbnail, or is listed on the result sheet as not changed, with the reason.
- At least one changed book, mailed again, shows its new cover in the Kindle library (question 1 under
  *Outstanding Questions*). The test book did, as a second copy (2026-12-24). A real changed book is
  still to be seen there, and that look is Joe's.
- One command replaces one book's cover and touches no other book.
- Putting a book back gives the same Kindle file as before, byte for byte.
- A book converted again keeps its chosen cover.
- The result sheet accounts for every ticked book: changed, with its source, or not changed, with the
  reason.
- While the R9700 is held or busy, or Joe says no, books that need a generated cover are left unchanged
  and the sheet says why. Published covers are still applied.

## Scope Boundaries

- No software judges covers, in conversion or anywhere else. The first guess on R1's sheet is made by
  eye, once (R21).
- No pictures inside books. The Monte Cristo course and later compiled books get a brainstorm of their
  own.
- No covers for the leafbind.io web service.
- No sending to the Kindle.
- No visible "generated" mark on a cover. The record beside it says where it came from.
- Only the Kindle files in `output/kindle` are in the pass. A book that has only a saved cover picture
  or a bench run, like The Hindu Pantheon, is out until it is converted for real. The command covers it
  then. The wider book library is not touched.
- Files of bench and test runs are never changed.
- Generation never runs unattended.
- The book's own pages are not searched for a better cover automatically, and the sheet does not
  offer them (Joe, 2026-12-24: question 3). R6 lets Joe name a page.

## Key Decisions

- **Published cover first, generated otherwise (Joe).** The published cover is closest to the real book.
  Generation fills the gap for old and obscure books. The review found that nearly every match will be
  by title and author alone, and that for a book printed before ISBNs such a match may be a modern
  reprint's cover. Open again: question 2.
- **Joe's eye judges, not software (Joe).** An automatic judge would have to be measured before it could
  be trusted. Joe chose a sheet with a first guess already ticked. Known risk: a wrong tick he does not
  catch replaces a good cover without a look. R13 puts it back.
- **A rule in place of the ticks (Joe, 2026-12-23).** Looking at 92 covers one by one was awkward on a
  phone. Joe said: replace everything that is not an actual cover image. The session's reading of the
  covers is therefore the answer on the first sheet, and nobody else has looked. The known risk above
  is larger for it: a cover the session misjudged is replaced without a look, and R13 puts it back. The
  seven close calls are listed under *Stage 1 result*.
- **Apply all, undo later (Joe).** The recommendation was to show each new cover first. Joe chose speed,
  before the review showed how rare a usable ISBN is. R15's mark was meant to single out the risky
  matches, and it will sit on nearly all of them. Open again: question 2.
- **A match needs the year (Joe, 2026-12-24).** Question 2, answered on the recommendation: a match by
  title and author is used only when the year agrees too, and is then applied without a look. Any
  other book gets a generated cover. The check stands in for Joe's eye, so no match is shown first. The
  session's reading, not his words: a book that carries no year (4 of the 43) cannot agree, so its
  cover is generated; and what "agrees" means for a reprint is settled in planning.
- **No first pages on the sheet (Joe, 2026-12-24).** Question 3, answered on the recommendation: by his
  rule a title page is no cover, and no cover was a library slip.
- **Later sheets go by the rule (Joe, 2026-12-24).** He does not tick a later sheet either.
  `take --by-rule` records the session's reading as the answer, so that no script has to press Save on
  the page.
- **The look fits each book (Joe), from a named set (added in the brainstorm; Joe did not object).** Each
  look needs its own cleanup, and a new seed changes little, so a look is a piece of prompt text. A
  named set lets each one be tried and fixed once, and makes "try another look" a real option.
- **The sheet comes first (Joe, after the review).** Nobody knows whether 8 books or 50 need a cover, or
  whether they are old scans or modern books with a plain first page. That mix decides whether the
  lookup or generation is the main path, and how many looks are worth building. The sheet answers it
  for a few minutes of Joe's time. Two choices wait for its counts: whether published matches are
  applied without a look, and whether the sheet offers a book's own first pages.
- **A sheet that can be made again, and Joe's own books (added after the review; Joe may strike
  either).** R26 keeps Joe's eye in the loop for later conversions without any judge. R27 takes the
  books for which generation is the only source, which is the nearest step towards pictures in books he
  compiles.
- **Mail is the route (Joe, after the review).** His converted books reach the Kindle by mail. The copy
  that matters is therefore the mailed EPUB: a cover put into the Kindle file alone would change nothing
  he sees (R25).
- **Old copies on the Kindle are Joe's to delete (Joe, 2026-12-24, on the session's
  recommendation).** A book mailed again is a second copy, so nothing this work does can change a copy
  that is already on the Kindle. The cover job changes the files here and lists the books that were
  sent before. Joe deletes an old copy and mails the book again when he wants its new cover. Nothing
  is mailed for him (R16).
- **The lookup asks the book sites directly (Joe, 2026-12-24).** The first choice was Calibre's
  lookup: it is installed and needs no key. Planning found that its one-shot command cannot do what
  R3 and R5 ask, and that its Google Books plugin drops a throttled edition without saying so. The
  tool therefore asks Google Books and Open Library itself, one edition at a time, still without a
  key (R19). As built, Open Library lists the editions and Google is asked for a cover by ISBN,
  because Google lists nothing without a key.
- **Generation is attended (review).** The node rests with a model loaded, a claim stops it at once, and
  its status cannot tell a resting model from a working one. So R17 can only be kept by asking Joe.
  With Joe there, no secret has to be stored (R24).
- **Undo keeps whole files (review).** A cover written back into a Kindle file does not give the same
  file. Only a kept copy does, and "apply all, undo later" is safe only with an exact undo.

## Dependencies / Assumptions

- The R9700 image server and its rules, as in `CLAUDE.md` under "R9700 node: on demand" and in
  SecondBrain's runbook.
- R11's record needs the hash of the server's stack descriptor. Today only SecondBrain's operator
  wrapper reads it. The key that takes the node cannot.
- Two defects found by the review are not part of this work and need tickets of their own: the
  file-name pattern that reads 12 digits of a 13-digit ISBN, and the pooled pictures folder beside the
  saved HTML (a book mailed from its saved HTML loses its pictures). The second one is on Joe's own
  route, mail, and R25 has to work with or after its fix.
- EB-494's report refuses when the converter's code changes between its scored runs. Cover work that
  touches the extractor (for R6's page option, say) waits for its last run.
- Measured with invented queries (2026-12-24), not yet with Joe's books: the lookup found the right
  book's actual cover for 6 of 10 recent trade and academic titles, with pass marks fixed before
  the run. What it finds for his own books is counted by the first real lookup, on his go.
- Seen by Joe (2026-12-24): covers 500 and 700 px high on the invented test book "look fine" in the
  Kindle library, so the floor is 500 px on the long side, not the bookshop's 1,000 px for books on
  sale. He named no size, and nothing smaller was tried.
- Read in Calibre's source (2026-12-24): `ebook-meta --cover` exits 0 whether or not it wrote, writes
  all of a file's details back (filled from the file name where the file has none), and writes in
  place. The plan therefore sets a cover on a copy under a neutral name, and checks the copy before
  it takes the book's place.
- Tried once (2026-12-23): Calibre's `ebook-meta --cover` changed the cover inside a copy of one small
  Kindle file, and the cover read back from the file was the new picture, byte for byte. Not checked: a
  large book, a book that came out by the AZW3 fallback, and the book's text after the change.
- Tried once (2026-12-24): `ebook-meta --cover` changed the cover inside a copy of a small EPUB made as
  the pipeline makes its mail copies. The cover read back was the new picture, byte for byte; the
  book's identifier and its text files were the same as before.
- Seen once (2026-12-24, the test book of question 1): a cover replaced by `ebook-meta --cover` shows
  in the Kindle library once the book is mailed again, on a second copy. Not checked: a real book, a
  cover picture of full size, and whether the second copy starts without the first one's reading
  place and notes (the test book had none).
- Not verified: whether the image model can keep one figure looking the same from picture to picture.
  Covers do not need it. The later work on pictures inside books does.

## Stage 1 result (2026-12-23)

Sheet `20261223-1`, made from the 92 Kindle files in `output/kindle`. Every file was read, and every one
carries a cover of some kind. 2 have no title of their own and 19 no author. The folder held the same
files, with the same sizes and times, before the build and after the answers were taken.

| | Books |
|---|---|
| In the folder | 92 |
| Joe's own (`SB_`): not shown to the session, not judged | 6 |
| Looked at | 86 |
| Replace: 40 by Joe's rule, and the 3 jackets on his word (2026-12-24) | 43 |
| Keep: an actual cover image | 43 |

The 43, by what their cover shows:

| Kind | Books |
|---|---|
| A page of text (the first page of a paper, a blurb, a contents list) | 15 |
| A plain title page or half-title | 11 |
| A placeholder cover that a tool made (title and author on a plain ground) | 6 |
| A bare binding, no words | 5 |
| Other: a publisher's stand-in cover, a dark binding with only an emblem, a small cover picture on a white page | 3 |
| A whole jacket, back and front in one picture | 3 |
| A library slip | 0 |

- Of the 43, 33 have a usable title and author of their own and 10 do not (R22). 39 carry a year, 4 of
  them before 1970.
- About 10 of the 43 are papers, a leaflet, a workbook and a text from the web, which never had a
  published cover. This is the session's estimate from the first pages, not a count by the tool.
- Close calls, by row. Replaced by the session's reading of the rule: `c045` (a dark binding, only an
  emblem to be seen), `c072` (a publisher's stand-in cover), `c032` (a real cover, small on a white
  page). Replaced on Joe's word (2026-12-24, "replace the jacket"): `c018`, `c031`, `c047` (a whole
  jacket, back and front, in one picture). Kept: `c090` (a vendor paper's own front page).
- The three jackets and `c032` hold the book's real front cover inside the picture. Cutting it out is
  a source that needs no lookup (see *Deferred to Planning*).
- `c052` looks like a test conversion of the book of `c051`.
- Joe ticked nothing himself. The answers are the session's guess by his rule, saved from the sheet's
  page by a script with "I looked at every cover" not set, so `take` reported exit 1. The jackets were
  ticked the same way the next day (a second save, loaded from the first). No command made such a
  save then (the script is not in the repository); `take --by-rule` does since.

## The first real pass (2026-12-24)

On Joe's go ("go ahead with the 4 jacket cuts") the four books that hold their real front cover inside
the picture got it as their cover: the three jackets (`c018`, `c031`, `c047`) and `c032`. All 4 could
be served, and all are KFX files. The changes stand.

| | Cut (left, top, right, bottom) | Pixels | Seen on the cut page |
|---|---|---|---|
| `c018` | 0.54, 0, 1, 1 | 1938 x 2560 | the front alone |
| `c031` | 0.5438, 0.0311, 0.9762, 0.9689 | 1584 x 2560 | the source's watermark along the left edge |
| `c047` | 0.51, 0, 1, 0.995 | 1617 x 2537 | a scan, with gloss at the hinge |
| `c032` | 0.3493, 0.0513, 0.6480, 0.3781 | 741 x 1147 | small and a little soft |

- **Only those four files changed.** All 4,564 files under the Kindle folder were compared by name,
  size, digest and time stamp before and after, by a script of its own and not by the tool. The four
  keep their time stamps and are 0.1 to 1.0 MB smaller.
- **The undo was shown on each.** After `undo` the whole folder was as before, time stamps included,
  and each book was byte for byte its kept original, the file the sheet was built from, and a copy
  made outside the tool. Then the covers were put in again; the files came out as the first time.
- Read back from the real files with Calibre, each book gives its own new picture, and its title,
  author and other details are unchanged.
- The four changes took 34 s, the undo 1 s.
- The result sheet lists the 43 ticked books: 4 changed, 39 without a candidate.
- No EPUB lies beside any of the four, so no mail copy was changed; `Send-ToKindle -Email` builds one with
  the new cover. By the logs none of the four was mailed before. **Joe's look at one on his Kindle is
  still to come**, and nothing is mailed for him.

## The first lookup (2026-12-25)

On Joe's go the published covers of the ticked books were looked up. **One book, `c077`, got its real
cover.** With the four cut covers, 5 of the 43 ticked books are done and 38 are not.

| Outcome | Books |
|---|---|
| Cut cover from the first pass, not asked about | 4 |
| Found and kept | 1 |
| Found, but no actual cover: put back | 3 |
| No edition found | 14 |
| Found only with another year | 7 |
| Edition found, but no cover for it | 2 |
| Not asked: the file gives no title or no author | 10 |
| Not asked: the file gives no year | 2 |

- 27 books were asked about, with 84 requests to Open Library, the Internet Archive and Google Books.
  No answer failed.
- The three put back: a title page (`c045`), a bare cloth binding (`c049`), and the same publisher's
  stand-in that the book had before (`c072`).
- All 4,564 files under the Kindle folder were compared before the lookup and after the undo, by a
  script of its own: only `c077` differs.
- None of the found covers was refused for its size, so the floor of 500 px cost nothing here.
- **For generated covers: 38 books**, `c072` among them. 12 of these were never asked about, because a detail is missing.
  With a title, an author or a year from Joe, `find` can ask about them; the 7 with another year
  stay out by his rule of the same year.

## Outstanding Questions

### Resolve Before Planning

For stage 1, the contact sheet: none.

### Resolve After Stage 1, Before the Later Stages Are Planned

1. [Affects R25, Success Criteria][Needs Joe] **Does a mailed cover show on the Kindle?** One small test
   book with a cover, mailed, looked at in the Kindle library. It needs Joe's yes to send and his eye on
   the device. Also to settle: what becomes of the copy already on the Kindle when a changed book is
   mailed again (a second copy, and the old copy's place and notes).
   **Sent (2026-12-24, on Joe's yes):** an invented two-page book, "Cover Test EB-496", mailed twice
   with `Send-ToKindle -Email`, at 08:58 and at 09:07. The first copy has a dark cover with a large 1.
   The second is the same EPUB (same identifier, same text) with its cover alone changed by
   `ebook-meta --cover` to a white one with a large 2.
   **Answered (Joe, 2026-12-24):** "yes, I see cover test 1 and 2 only once each". The session's
   reading: the library shows two entries, one with the cover 1 and one with the cover 2. So a cover
   inside a mailed EPUB shows on the Kindle, and the same book mailed again, with only its cover
   changed, arrives as a second copy while the first keeps its cover. Not settled by this test: the
   old copy's reading place and notes, because the test book had none.
2. [Affects R3, R4, R12, R15][User decision] **Are published matches still applied without a look?**
   Nearly all will be by title and author. The choices: keep "apply all"; show published matches first
   while generated covers apply at once; or use a match by title and author only when a second detail
   (year, author) agrees, and otherwise treat it as none found. Decided on the sheet's counts.
   **What the sheet says:** at most 33 of the 43 can be looked up as they stand, and 39 carry a year
   that a match could be checked against. About 10 have no published cover to find.
   **Answered (Joe, 2026-12-24):** the third choice, with the year as the second detail. A match that
   passes is applied without a look; any other book gets a generated cover (R3).
3. [Affects R6, Scope Boundaries][User decision] **Should the sheet offer each ticked book's own first
   pages?** A scan's real title page is usually within a few pages of the slip, and it is the one source
   sure to be this book. Choosing it would cost one tick. Today R6 makes Joe find the page number.
   Decided on the sheet's counts.
   **What the sheet says:** no cover was a library slip, the case this was meant for. By Joe's rule a
   title page is no cover, so a book's own first pages help only where a real cover picture stands a few
   pages in. The sheet cannot show that. The likeliest are the 6 bindings.
   **Answered (Joe, 2026-12-24):** no. R6 stays as it is.

### Deferred to Planning

**Planning (2026-12-24)** answered these in the stage-2 plan: how a cover gets into a Kindle file,
what identifies a book from one conversion to the next, which sites the lookup asks and what a
blocked lookup looks like, what "the year agrees" means (the same year), the front cover inside a
jacket picture, which changed books were sent before, and the form of the result sheet. How often a
match by title and author is wrong is not measured ahead: the result sheet shows Joe each published
match beside the book's own details. Left for the plan of generated covers: the looks and their
prompts, the type, how a subject and era are read, the stack descriptor, where the image-server part
lives, and whether the job hands the node back.

- [Affects R12, R13][Technical] How a new cover gets into an existing Kindle file: a change to the
  file's cover alone (it worked on one small file), or a full conversion from the source. A new conversion from
  the saved HTML is not possible (see the Problem Frame).
- [Affects R14][Technical] What identifies a book from one conversion to the next. Its output name
  changes when the title or author is corrected: one book has three saved covers under three names. The
  source file's hash does not change. Also: whether bench and test conversions take a chosen cover or
  ignore it.
- [Affects R3, R4][Needs research] Which sites the lookup asks (Google Images is no book-data site), how
  often a match by title and author is wrong on a sample of these books, and what a throttled or blocked
  lookup looks like.
- [Affects R7][Technical] How a book's subject and era are read, and how the rule turns them into a
  look. Only 11 of 163 metadata rows record a subject, and 134 a year. Local only.
- [Affects R7, R9, R10][Needs research] Which looks the image model draws well, and the prompt and
  cleanup for each. A fixed crop removes a caption below an engraving. Lettering inside a picture needs
  another answer.
- [Affects R8][Technical] The type: which fonts, where the title stands on the picture, long titles,
  titles not in Latin script.
- [Affects R1, R15][Technical] What form the two sheets take so that Joe can tick one and read the
  other easily.
- [Affects R11, R20][Technical] How the stack descriptor is read for the record: SecondBrain's wrapper
  under Joe's operator identity, or a SecondBrain change that lets a restricted key read it.
- [Affects R20][User decision] Where the image-server part lives: this project, SecondBrain, or a place
  StoryForge can use too. SecondBrain's runbook names StoryForge as another user of the server.
- [Affects R17][Technical] Whether the job hands the node back to vision when it ends.
- [Affects R3, R4][Technical] What "the year agrees" means: the same year only, or a year either side;
  which of a book's years the Kindle file carries (39 of the 43 have one, and for a scan it can be the
  year of the scan); and a reprint, whose year is not the first edition's.
- [Affects R3, R6][Technical] A cover picture that holds the real front cover (the three jackets, and
  one small cover on a white page): cutting the front out by a fixed rule, before any lookup. For a
  jacket that is the part right of the spine.
- [Affects R15, R25][Technical] Which changed books were sent to the Kindle before, so that the result
  sheet can name the old copies to delete. The pipeline's logs record the mails it sent. They do not
  know a book that reached the Kindle another way.

## Next Steps

Stage 1 is done, questions 1 to 3 are answered, and stage 2 is planned
(`docs/plans/2026-12-24-001-feat-eb496-cover-change-stage-2-plan.md`). -> `/ce:work` on that plan.
The first real pass and the first lookup are done (above), and with them stage 2. Generated covers, for
up to 38 books, are planned on Joe's word. A later sheet is recorded by the rule with `take --by-rule`.
