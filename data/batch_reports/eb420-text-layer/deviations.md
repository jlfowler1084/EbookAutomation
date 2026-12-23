# EB-420 deviations

Departures from the plan (`docs/plans/2026-12-21-001-feat-eb420-text-layer-vs-whole-book-ocr-plan.md`), newest last.
Book ids are the set file's. Page numbers are PDF pages, counted from 1. No book text is quoted here.

## 2026-12-22: the reference contents, passages and transcriptions

Set file `set.json` written on 2026-12-22, sha256 `47022069eac44c3a6393acc2e7075e71335ab034d71ea45d4e7a4a08b8f9fb2d`.

1. **Who transcribed (D5).** D5 names the agent running the plan as the judge. Nine subagents of the same model did
   it instead, one a book, under one written brief: images of the scan only (PyMuPDF renders), never the text
   layer, any extraction or any route's output. The running agent then compared four passages with their page
   renders (Wilson 67, ARC31 213, Origen 180, B5 245): all four were exact. Joe checked each book's check page on a
   sheet that showed the page render beside the numbered passage (A1 208, A4 293, A6 102, B5 385, Wilson 141,
   Origen 112, Genesis 133, ARC14 36, ARC31 74) and found no difference. Effect: none expected. The subagents had
   never seen a converted copy of any of these books; the running agent had, for A1, B5 and Wilson, under EB-394
   and EB-430.

2. **Genesis: two pages skipped that were not drawn.** The first draw included page 174, a page of notes, which the
   brief skips. The judge marked it, and also marked pages 51 and 84, which have the same notes layout but were not
   drawn. The draw was then made again from the full skip list. First draw: 41, 67, 131, 145, 151, 174, 200, 211.
   The draw in the set file: 41, 68, 133, 147, 153, 180, 203, 220. The pages were skipped for their layout, not for
   how well they are printed, so the draw stays blind to how either route reads them.

3. **Where a passage starts.** The brief says a passage begins at the first full sentence that begins on the page.
   Two passages (ARC31 335, A4 619) begin at an unindented first line that follows a full stop at the foot of the
   page before. Six others pass over such a line (B5 71 and 385, A6 248, Wilson 232, ARC14 197). Effect on the
   score: none. The aligner finds a passage anywhere in a route's text, and both routes are scored against the same
   words.

4. **A4 page 142 is 77 words.** The passage ends in a spaced ellipsis. Counted by spaces it is 80 words (the set
   file's `passage_words`). The judge's word rule leaves out punctuation, so 77 words are scored. Both routes are
   scored on the same 77.

5. **Origen is scanned as spreads.** Each PDF page holds two printed pages. Some chapters print two parallel
   columns, headed "Greek" and "Latin". The judge read the left printed page first, and on a page with columns, the
   Greek column before the Latin. The passage on page 180 runs from the foot of the Greek column to the top of the
   Latin column, in that order. Printed paragraph numbers in a body line are kept as words. The scan has handwritten
   marks over the text throughout; none made a word uncertain.

6. **ARC14's contents lie inside its body range.** The introduction comes before the contents, so the body range
   starts at page 11 and the contents (pages 19 to 21) fall inside it. They are skipped as `table_or_figure`, the
   nearest of the brief's skip reasons; the brief has no reason for a contents page.

7. **A1: one contents entry differs from its heading.** The contents and the body heading give chapter X different
   titles. The reference keeps the entry as printed in the contents. A1 is the smoke book and is not scored.

## 2026-12-22: reading the census (notes, not departures)

Census record `census-20261222-112216.json`, sha256 `67c63a71e0b4c1e7b72ac033a8aaffef686c66720420f849a05a79d318a65596`,
run on `eec97b0` over the configured library root and the bench and archive PDFs. The plan asks for the record as it
is; none of these notes changes it.

8. **The bench_archive row counts files, not books.** Ten books are in the bench and the archive under two names
   each, with the same sha256 (B1 and ARC11, B2 and ARC03, B3 and ARC09, ARC00 and 01, 17 and 18, 19 and 20, 25 and
   26, 35 and 36, 44 and 45, 47 and 48): 63 rows, 53 books. Of the 26 rows with S0 0.90 or more, 22 are distinct
   books, with 13,364 pages, not 15,464. Routing them all would take about 44.5 Spark hours and 7.4 text-check
   hours, not 51.55 and 8.59.

9. **Two invisible-layer scans the classifier calls `digital_native`.** ARC27 (341 pages) and ARC42 (713 pages) have
   S0 1.0, but `classify_source` calls them `digital_native`. Their page images are JBIG2 (ARC42 also JPEG), so they
   are 24.4 and 21.2 KB a page, under the 25 KB a page above which the size check calls a book `scan_with_text`.
   ARC14, a `scan_with_text` book, is 133.9 KB a page. A routing rule should rest on S0, not on the classifier's
   label.

10. **The text check took twice the census's 2 s a page.** On the A1 smoke (OCR route, 498 scan pages), the check
    read 668 pages of Calibre's PDF in 2,104 s: 3.1 s a Calibre page, 4.2 s a scan page. The census counts 2 s a
    scan page, so its text-check hours (8.59 for the bench and archive, 22.73 for the library) may be about half
    the real time. One book; the Spark hours are not affected.

## 2026-12-22: what the A1 smoke showed

11. **E counts a figure inside a passage as wrong words.** A1's passage on page 193 runs from one paragraph into the
    next across Fig. 67, which the judge left out as the brief says. The OCR route sets the figure where the book
    prints it, between the two paragraphs, so the aligner counted its caption (8 words) and the inscription read
    from inside the picture (10 words) as 18 insertions: A1's OCR E was 28.0 per 1,000, all of it that passage; the
    other 7 passages were exact. No scored passage spans a figure: the judges' notes name every figure near a drawn
    passage (A1 193, 345 and 346; A6 40), and on A6 page 40 the passage ends inside the block quotation above the
    picture (checked on the render). So no score is affected and the judging code stays as it is. A1 is not scored.

## 2026-12-22: two changes before the freeze (departures, Joe's decisions)

Both were decided by Joe on the A1 smoke, before any scored run and before the freeze. Code: #307 (`644224b`). The
set file's digest was `47022069eac44c3a6393acc2e7075e71335ab034d71ea45d4e7a4a08b8f9fb2d` before them and
`6ad5fa8b26ef127a5cc3e858d0e58e9c294821907d20294708818870e5e70750` after (the freeze then changes it again).

12. **P counts every extra heading.** The set file had P as the h1 and h2 headings that match no contents entry.
    On A1's text route each page's running head became an h3, the chapter's title again and again, often garbled;
    396 h3s for 14 entries. An h3 never counted, and a clean repeat matches an entry, so the old P was 5 for the text
    route against 7 for the OCR route. P is now every h1 to h3 heading beyond the one that opens each contents entry,
    matched as F matches them. A1, measured again: OCR 20, text 388; E, F and N unchanged. A1's verdict is
    `ocr_better` on E, P and N (it was on E and N). Counting only unmatched h1 to h3 headings would give OCR 20, text
    278; Joe chose every extra heading.

13. **The text check gets 20 s a scan page.** The set file gave it 600 s and 5 s a scan page. On A1's text route
    it timed out at 3,090 s after about 330 of 566 Calibre pages: a call took 7.9 s there (median, 347 completion
    tokens), against 3.2 s (6 tokens) on the OCR route; the text route's pages drew long answers. The limit is
    now 600 s and 20 s a scan page, the OCR route's. The check is reported beside the verdict and does not decide it.

14. **Each record names its own commit.** The OCR and text records of a book may come from different commits of
    master, since docs and other merges land between runs. Each record (kept locally with the run) carries its
    commit and `pipeline_hash` (the digest of `extract_tts_text.py`); the report does not show them, so the final
    notes will list them for every scored record. #306 changed that digest and no output. #305
    (EB-387, two-column pages) is held for Joe's decision; it would change only back pages of the text route on A1,
    Wilson, Genesis, B5 and ARC31. The OCR route never calls the functions it changes.

## 2026-12-22: Phase B, two arms at once

15. **Blackwell calls are counted across arms.** The preregistration says a text arm's conversion starts only when no
    OCR conversion is calling the Spark, "so neither arm's call count takes in the other's calls". That holds for the
    Spark calls, which the bench judges: an OCR arm needs a Spark answer for every page it reads anew, and a text arm
    is flagged when a Spark call falls in its window. It does not hold for the Blackwell calls. Every arm counts the
    bench's Blackwell calls in its conversion window, and the text check of another arm running beside it makes such
    calls. The Blackwell counts are recorded and decide nothing (a failed one only adds a warning), so no outcome
    changes. In Phase B (2026-12-22), A6's OCR conversion ran beside A6's text check (from 16:16Z); Origen's and
    Genesis's text conversions ran beside A6's OCR check (from 18:02Z); and Origen's OCR conversion (from 18:08Z) ran
    beside the text checks of Origen and Genesis. Each of those arms' Blackwell counts includes the other checks'
    calls. Genesis's OCR arm (from 20:19Z) ran alone, and its Blackwell count is 0. No Spark call fell in a text arm's
    window: each text conversion ended before the next OCR arm's first page call.

16. **One pull during a run, and a launcher changed outside the bench.** At 18:45:02Z the main tree was moved
    from `4735eb0` to `30e1c5f` (#308, EB-459: the scheduled task, so Joe could register it) while Origen's OCR arm
    (started 18:08Z on `4735eb0`) was converting. #308 changes no Python, only the module's scheduled-task functions
    and the settings' `scheduler` block; the running conversion had the module in memory and `Convert-ToKindle`
    never imports it again, so its record's commit stays true. No arm started on `30e1c5f`: the next one, Genesis's
    OCR arm, started after a second pull, between runs, to `54b7f4f` (docs only).
    Separately, `module/Run-Pipeline.ps1`, the launcher `Install-EbookScheduledTask` writes, changed in the main
    tree at 18:10:43Z, outside the bench: its byte-order mark was removed, nothing else. Conversions never run it.
    No record shows it: an arm takes `code_dirty` when it starts, every arm running then had started before 18:10:43Z,
    and the file was back to its committed bytes before Genesis's OCR arm started at 20:19Z. Every Phase B record has
    `code_dirty: false`; the flag decides nothing either way.

## 2026-12-22: Origen's OCR route ran out of time (a note, not a departure)

17. **Origen's OCR route timed out, 18 s into Calibre.** Its limit was 600 s plus 20 s for each of its 290 scan pages,
    6,400 s. The OCR read every page: 291 Spark answers, none failed, none reused, and the Spark's identity was the same
    before and after. The last page call was at 19:53:11Z, and the layout finished (its counts are in the record).
    Calibre had run 18 s when the limit stopped the conversion at 19:55:22Z. Under the frozen rules a route that runs
    out of time is `could_not_assess` (`timeout`), so Origen gives no verdict, and its text route stands alone in the
    report. The cause is the spreads (entry 5): each scan page holds two printed pages. The Spark took a median of
    18.7 s a page against A6's 11.8 s and wrote a median of 900 tokens a page against A6's 466. The time between page
    calls was shorter than A6's (about 2.3 s against 3.2 s), so the text arms running beside it did not slow it.
    The limit stays as frozen. Raising it after seeing this result would choose the rule by its outcome.

## 2026-12-22: what P counts on Genesis, and an eye check beside it (Joe's decision)

18. **P counts a printed section heading that the contents does not list.** P is every h1 to h3 beyond the one that opens
    each contents entry. Genesis is an edited volume whose contents lists its chapters and not their sections. The OCR
    route makes the sections headings; the text route mostly leaves them in the body (the words of 101 of the OCR
    route's 128 headings are on the text route, but not in a heading), and it makes headings of running heads. Two of
    the OCR route's headings were looked at on the page images (pages 21 and 40): both are printed section headings. So
    Genesis's P (OCR 113, text 28), the only reason its verdict is `mixed`, charges the OCR route at least in part for
    headings the book prints. On A6 P decided nothing (88 and 85).
    Joe's decision (2026-12-22): P and the verdicts stay as frozen, and an eye check of the headings P counts stands
    beside P in the final report. It is listed only and changes no verdict and no class. `heading_eye_check.py` in this
    folder fixes the method, committed before anything was judged and before any Phase C book was measured:
    - Up to 12 of the headings P counts are drawn from each route by hash, and the two routes' lines are listed together
      in hash order. The judge gets the line and the page image, not the route; the key is kept in another folder.
    - The judge answers `heading` (the page prints the line as a heading of a part, chapter, section or other division,
      misread letters allowed), `running_head` (or a page number), `title_matter` (title page, copyright page, contents
      list), `other` (body text, caption, note, words in a picture) or `not_on_page`.
    - The judges are subagents of the model that runs the plan, one a book. The report gives the counts for each route.
    - Every book with two measured routes is judged, and A1 (the smoke book, never scored) as a check of the method.

## 2026-12-22: Windows was signed out during Phase C's text arms (a note, not a departure)

19. **Two text arms were cut off.** Phase C's text arms began at 21:41Z on `fa3930a`. Windows was signed out and in again
    at 21:49Z, which ended every process of the session.
    - **B5** had finished its conversion (435 s). Its text check was stopped 17 s in, while Calibre was rendering the
      book, so the record says `error:3` for the check. The bench never replaces a first record. The check is a
      secondary figure and decides nothing, so it is run again by hand, with the bench's own function, on the same
      converted book, and the final report names it as run apart.
    - **Wilson** had finished its conversion and was in its text check. Its record was never closed, so the bench
      resumes it: the book is converted again, and the record says `resumed: 1`.
    - **ARC14 and ARC31** had not started.
    The sign-out also ended the Spark's tunnel and the Blackwell's server. No arm was started while a machine it needs was
    down.

## 2026-12-22: a word-joining defect in the text route is inside E (a note, not a departure)

20. **EB-462 and EB-464 are in every text arm.** The step that mends words split at a ligature (`_fix_ligature_splits`)
    also changes text that was right, in two ways. It joins the first part of a hyphenated word to the next word and drops
    what stood between them (EB-462), and it glues two whole words into one (EB-464). Both are on master and in every
    conversion from a text layer; whole-book OCR does not pass through that step. So the text route is measured with
    them, as production has it today.
    How much of E they account for, in the sealed passages of the four books measured so far (every case found is of the
    second kind, EB-464; none is EB-462):

    | Book | Wrong words, text route | From the two defects | E as measured | E without them |
    |---|---|---|---|---|
    | A6 | 45 of 660 | 8 (pages 26 and 338) | 68.2 | 56.1 |
    | Genesis | 10 of 646 | 0 | 15.5 | 15.5 |
    | Origen | 132 of 651 | 0 | 202.8 | 202.8 |
    | A1 (smoke) | 43 of 643 | 0 | 66.9 | 66.9 |

    A wrong word counts here when the converted book has it joined and the PDF's own text layer near that page does not.
    The first version of this count looked only for the first effect and found none anywhere. A control (the step run on
    the true text of the passages) showed that it missed the second, so the count was made again for both.
    The frozen verdicts and E stay as measured. No verdict so far turns on it: Genesis, the closest on
    E, has none, and A6 without them is still far past the mark. F is not touched either: the step changes none of the 179
    contents entries of the eight books of the set that have a reference. The same count for
    Phase C's text arms, made after they closed: Wilson 3 of 16 (page 266, EB-462), B5, ARC14 and ARC31 none.

## 2026-12-23: how much of the text route's E is the scan, and how much is the extractor (a note, not a departure)

21. **Words broken at a line end stay broken in the converted book.** Where the print divides a word at the end of a line,
    the text route often leaves it in two pieces ("Founda-" at the end of one paragraph, "tion" at the start of the
    next). The scan's text layer is right there; the extractor starts a new paragraph inside the word. A reader sees the
    break, so the judge is right to count it, as 2 wrong words. In the sealed passages, with item 20's joins beside it:

    | Book | Wrong words, text route | E as measured | From words left broken | From item 20 | E without both |
    |---|---|---|---|---|---|
    | A1 (smoke) | 43 of 643 | 66.9 | 4 | 0 | 60.7 |
    | A6 | 45 of 660 | 68.2 | 2 | 8 | 53.0 |
    | Genesis | 10 of 646 | 15.5 | 4 | 0 | 9.3 |
    | Origen | 132 of 651 | 202.8 | 0 | 0 | 202.8 |
    | B5 | 53 of 643 | 82.4 | 8 | 0 | 70.0 |
    | Wilson | 16 of 644 | 24.8 | 12 | 3 | 1.6 |
    | ARC14 | 66 of 657 | 100.5 | 6 | 0 | 91.3 |
    | ARC31 | 19 of 649 | 29.3 | 2 | 0 | 26.2 |

    - **Cause, measured on 25 pages of each of five books** (A6, B5, Wilson, ARC14, ARC31): after the step that joins
      paragraph fragments (`rejoin_html_fragments`), 106 words were still broken, and in 97 of them the two pieces have
      different type sizes, which that step does not join. On these layers a line's size follows the scan's letter boxes
      (EB-434). Genesis's two words are another case: a soft hyphen and a space left inside one paragraph.
    - **What it changes:** nothing in the frozen measures, verdicts or class. Two things are to be read with it in the
      final report. Wilson's text layer is almost free of errors, and nearly all of its E is the extractor's. And
      Genesis's E is above the mark of 10 only with these words in it: without them its verdict would be
      `text_structure_only` and not `mixed`. The class rule counts both on the same side.

## 2026-12-23: Wilson, and text the OCR route invents (notes, not departures)

22. **Wilson, both routes measured** (OCR record 20261222-233857, text record 20261222-214124): `ocr_better`, tags P and N.
    E 0.0 against 24.8, F 0.94 against 0.88, P 29 against 535, N 1,422 against 0.
    - **Eye check of its extra headings** (item 18; answers digest `935eee68`): of 12 drawn from each route, the OCR route
      has 6 real headings, 1 line of title matter, 3 other lines and 2 that are not on their page (item 23). The text
      route has 12 lines of ordinary text and no heading.
    - **With item 21's figure for E (1.6) the verdict would be `ocr_structure_only`, not `ocr_better`.** Its text layer
      is nearly right; what whole-book OCR adds is headings and notes. This matters for the class: `bad_layers_only` and
      `candidate` each ask for three problem books that are `ocr_better`. A6 stays `ocr_better` with its own corrected E
      (53.0). The frozen verdicts stay as measured.
23. **Whole-book OCR invents text on some blank pages (EB-465).** Where the other side of the leaf shows through a blank
    page, the model sometimes writes a page of plausible text that is not in the book. All saved pages of Wilson, A6,
    Genesis, Origen and A1, and the first 18 of B5, were compared with the scans, and every page named here was looked at:

    | Book | Blank pages | With invented text | Words | Extra headings from it |
    |---|---|---|---|---|
    | Wilson | 14 | 7 (pages 12, 14, 16, 116, 200, 222, 496) | 1,245 | 5 of 29 |
    | A6 | 9 | 3 (pages 4, 8, 378) | 708 | 2 of 88 |
    | Genesis | 15 | 0 | 0 | 0 |

    Origen and A1 have none.
    - **None of the frozen measures sees it.** E is taken on printed passages, F on printed contents entries, and no linked
      note points to or from such text. P counts its headings, and they change no verdict. The text check made no claim
      that quotes it. So E 0.0 means that no word of the sealed passages is wrong. It does not mean that the book holds
      nothing that is not in the print.
    - The final report is to say this beside the OCR route's figures, and to give the same count for B5, ARC14 and ARC31
      (and A4, if it is read).

## 2026-12-23: B5's OCR route ran out of time, and A4 is now needed (a note, not a departure)

24. **B5's OCR route timed out in the last minutes of its conversion** (record 20261223-022132). Its limit was 600 s plus
    20 s for each of its 468 scan pages, 9,960 s. The OCR read every page: 468 Spark answers, none failed, and the
    Spark's identity was the same before and after. The last page call was at 05:04:01Z and the limit stopped the
    conversion at 05:07:35Z, before the OCR step had handed its result back. Under the frozen rules B5 is
    `could_not_assess` (`timeout`), as Origen is (item 17), and a first record is never replaced. The limit stays as
    frozen.
    - **The cause is the size of its page images, not the Spark.** B5's scan pages average 145 square inches, against 37
      to 92 for the four books read before it, so a page image costs 6,055 input tokens (Wilson: 1,844). That adds a
      fixed 7.8 s to each page (Wilson: 2.3 s). The writing speed was the same as on the other four, 15.6 to 16.0 s for
      1,000 tokens, and it did not change during the run. The last 78 pages (notes, bibliography, index) are dense, and
      took 24.3 s a page against 16 to 18 s before them. No other caller of this workstation used the Spark meanwhile.
    - The limit belongs to the bench. `Convert-ToKindle` has none on its extraction step, so an ordinary conversion of
      B5 would not have been stopped there. The timeout says nothing about how well the OCR route reads the book.
    - **Without A4's OCR route the class can only be `could_not_assess`.** The rules ask for three problem books that can
      be judged. A6 and Wilson can, Origen and B5 cannot, and A4 is the only one left. Whatever ARC14 and ARC31 give,
      the class needs A4; with it, `keep_routing`, `bad_layers_only`, `fix_structure_first` and `split` are all still
      possible.
    - The remaining books should fit their limits. ARC14, ARC31 and A4 have pages of 52 to 56 square inches and less
      text a page than Wilson, so about 12 to 14 s a page is expected against the 20 s allowed.
    - **Invented text (item 23): none in B5.** All 468 saved pages were compared with the scans. The 8 pages with no print
      were read as empty. The 18 pages with words but little dark print were looked at: 17 are printed in faint ink, and
      one is the dark back cover.

## 2026-12-23: ARC14, the first of the last two controls (notes, not departures)

25. **ARC14, both routes measured** (OCR record 20261223-050858, 424 pages, 5,045.7 s of its 9,080 s; text record
    20261222-221451): E 0.0 against 100.5, F 0.38 against 0.38, P 35 against 940, N 0 against 1. By the frozen marks
    accuracy and P are clearly better on the OCR route.
    - **This control's text layer is not a good one.** Of its 66 wrong words, 6 come from words that the extractor left
      split (item 21: 91.3 without them) and the rest are in the layer. The text check makes 1,338 claims on the text
      route and 30 on the OCR route.
    - **Eye check of its extra headings** (item 18; answers digest `91293b9f`): of 12 drawn from each route, all 12 of the
      OCR route's are real headings; the text route has 1 heading and 11 lines of ordinary text.
    - **F is low on the OCR route because of the layout, not the reading (EB-466).** The three contents pages were read
      correctly. The chapters are numbered in words, without the word "Chapter", under numbered sections, and the
      layout takes them for details of the sections: all 25 come out as h3, 15 of them with the number as a second
      heading. F finds 11 of 29 entries. Nothing is changed before the Spark runs end, so that every run is on the same
      code.
    - **Invented text (item 23): none.** All 424 saved pages were compared with the scans. The 12 pages without print were
      left empty, though the other side shows through several of them and 4 carry a printed pattern.

## 2026-12-23: ARC31, the last of the controls (notes, not departures)

26. **ARC31, both routes measured** (OCR record 20261223-065159, 448 pages, 5,850.2 s of its 9,560 s; text record
    20261222-231903): `ocr_better`, tags F and P. E 9.2 against 29.3, F 0.83 against 0.29, P 134 against 479, N 3 against
    15. Two of the three controls are now `ocr_better`; Genesis is `mixed`.
    - **The OCR route's E is one section heading, not a misreading.** Its 6 wrong words are the heading printed between the
      two paragraphs of the passage on page 72. The transcription leaves headings out, as its brief says, so both routes are
      charged 6 words for it. Without them E is 0.0 against 20.0, and the verdict is the same. The sealed files and the
      figures stay as they are.
    - **Eye check of its extra headings** (item 18; answers digest `f9b4bce0`): of 12 drawn from each route, the OCR route
      has 9 real headings, 1 running head, 1 line of title matter and 1 line that is not on its page. The text route has 1
      heading and 11 lines of ordinary text.
    - **Show-through (item 23), in two forms.** Of the 12 pages without print, 10 were read as empty. On pages 176 and 282
      the part title of the other side was read again, so it stands twice in the book (14 words). On page 7, which has
      print, the word "Contents" shows through from the next leaf and was read as a heading. The layout then took that page
      for the contents page and never read the real one: 0 of 1 entries matched. With that line taken out of the saved
      text it finds 24 entries. F did not suffer, because the chapters are headings all the same, one level too low.
    - **Its 3 linked notes are empty.** Each holds only its own number. None of the book's endnotes is linked (item 27).

## 2026-12-23: what A4 can still decide, and what the saved pages show about B5 and Origen (notes, not departures)

27. **A4 can no longer lead to a routing change.** Without A4 the class is `could_not_assess`. With it, the class is `split`
    if A4 is `ocr_better`, `ocr_structure_only` or `no_clear_difference`, and `keep_routing` if it is on the text side.
    `candidate` is out because Genesis is `mixed`, and `bad_layers_only` because two controls are `ocr_better`. Under the
    plan no routing change follows from any of the three. The class is still open, so by the pre-registration A4 is still
    due. To leave it out would be a departure, and that is Joe's decision.
    - **Estimates from the saved pages, never scored.** The pages of all eight books were laid out again without the Spark
      and measured with the frozen code. For the six books with a recorded OCR run this gives the recorded E, F and P
      exactly, and N for five of them (A6: 42 against the recorded 10, see below). For the two books that timed out:

      | Book | E ocr / text | F ocr / text | P ocr / text | N ocr / text | The marks would give |
      |---|---|---|---|---|---|
      | B5 | 0.0 / 82.4 | 1.00 / 0.05 | 81 / 83 | 7 / 517 | `ocr_better`, with a structure conflict (F for OCR, N for text) |
      | Origen | 44.5 / 202.8 | 0.89 / 0.76 | 219 / 191 | 7 / 3 | `ocr_better` |

      Origen's 29 wrong words are all in one passage, where two versions are printed side by side in columns. With both
      books counted, A4 would still give only `split` or `keep_routing`.
    - **The OCR route links no endnotes (EB-468).** Its layout looks for a note on the reference's own page and the next. In
      five of the eight books the notes stand at the end of the book or of each chapter, and 2,703 references have no note:
      B5 797, Genesis 584, ARC31 444, A6 441, Origen 437. In B5 the text route links 517; whether each goes to the right
      note was not checked. N as frozen shows this only where the text route links notes, so in the scored books it is hidden.
    - **N 10 for A6 is not 10 notes.** 33 of the 43 notes the layout counted hold only their own number, and 32 links in the
      finished book lead nowhere (EB-468).
    - **Running heads kept as headings (EB-469)** add to P on the OCR route: 12 pages in ARC31, where the three real headings
      they repeat are dropped, 21 in B5 and up to 64 in Origen.

## 2026-12-23: Origen's second OCR attempt, listed and not scored (a note, not a departure)

28. **Joe approved one more OCR attempt for Origen** (item 17; record 20261223-085922, attempt 2, `scored: false`). It reused
    all 290 saved pages, made no Spark call and finished in 321.9 s. The first record still stands: Origen is
    `could_not_assess` (`timeout`).
    - **Its finished file gives the figures estimated in item 27**: E 44.5, F 0.89, P 219, N 7. The text check answered all 751
      pages with text and made 273 claims.
    - **184 of its 290 pages are also in the book as pictures (EB-470).** Each PDF page of this scan shows two book pages, and the
      dark fold between them is taken for a picture. The Kindle file is 86.6 MB. The other five books with a finished OCR run
      have none.

## 2026-12-23: A4's OCR arm and B5's second attempt are left out (a departure)

29. **A4's OCR arm is not run, and B5 gets no second OCR attempt.** The pre-registration has A4 run in phase D while the class
    is open, and it is open, so this departs from it. I recommended both to Joe for the reasons in item 27: no result of A4
    can lead to a routing change, the run takes about 5 hours, and B5's figures are known from its saved pages. Asked four
    questions, these two among them, Joe answered "merge all of the above and proceed with the next item"; I took that as
    yes to all four.
    - **The class is therefore `could_not_assess`**, and the routing stays as it is: a scan with a text layer goes the text
      route. A4's text arm (run in phase C) stays unpaired.
    - **The main tree has moved on.** #310, #305 and #312 are on master since 2026-12-23 (562597b), and each changes the text
      route's output. An OCR arm for A4 run from now on would not have the `pipeline_hash` of the other records.
