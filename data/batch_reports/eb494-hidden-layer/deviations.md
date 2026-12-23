# EB-494 deviations

Departures from the plan (`docs/plans/2026-12-23-001-feat-eb494-hidden-layer-routing-new-draw-plan.md`), newest last.
Book ids are the set file's. Page numbers are PDF pages, counted from 1. No title and no book text is given here.

## 2026-12-23: the draw

1. **The one-font books are not untouched.** The plan calls the library files unused. That is too strong for the five
   candidates with a one-font layer (F1 to F5): EB-434's rule was run on each of them once, on 2026-12-23 at 16:23 UTC, to
   check it when it was finished. One change to the rule followed at 16:26 UTC. It came from another book, a play, which is
   not a candidate. So none of the five shaped a rule, but their results were seen, and a bad one could have led to a change.
   Any advantage left from this goes to the text layer. An answer "route it to OCR" would hold in spite of it; an answer
   "leave it" would be a little weaker. No record of any session shows a conversion of
   a candidate with a layer in several fonts.
   - The other choice: one-font books outside the intake folders that no session has converted. There are three between 100 and
     700 pages, with 408, 542 and 696 pages. All are over the 350 pages of decision D2, and together they need
     nearly twice the Spark time of F1 to F3 (1,646 pages against 872).
2. **One used book was missing from the list of used books.** The first list was made from this session's books, the scan
   bench, `archive/`, `processing/` and `test-corpus/`. It lacked the library copy of a book on which EB-184 and EB-387 were made.
   It was found in a trial draw and taken out before the real one. The other session that works on the extractor then
   named every library file whose output it had read (13 files). They were compared with the six books by content hash and by
   title, together with every PDF in the four working folders: no match.
3. **Two books gave way to the next of their kind,** as the plan allows. S1 has no printed contents (`no_contents`; looked at as page
   images: the first 16 pages and pages 140 to 171). S4 is a second scan of the title F3 (`second_scan`). The set is F1, F2, F3, S2, S3
   and S5: 1,692 pages.

## 2026-12-23: the reference contents, passages and transcriptions

Set file `set.json`, sha256 `983f05e66bb1c90b2e06460f12e954f0ed4aa0e174b780a86995e8fc4d26038f`.

4. **Who transcribed.** Six agents, one a book, by one written brief, from page images only. A second agent for each book copied the
   passage of the check page without seeing the first copy (D4). All six second copies hold the same words as the first. No
   word in the 48 passages is marked as uncertain.
5. **The brief differs from EB-420's in two places.** A page of the printed contents inside the body has a skip reason of its own
   (`contents`; EB-420 had to call it `table_or_figure`, its note 6). And a passage stops before a figure or table that stands
   inside it. Neither was needed: no body range holds its contents, and all 48 passages have 80 words.
6. **F2: the passages cover a quarter of the book.** The body is the ancient author's own text, pages 35 to 118. The translators' notes,
   pages 119 to 284, are back matter by the brief, as in EB-420. So E says nothing about those notes. F, P and N count the whole book.
7. **S3 is an unusual book.** It is a typed report with a body of 74 pages, of which 34 hold only a figure or a table. A
   website's name is printed over the middle of every page, and passages are marked in yellow. Its printed contents is headed
   "Index". The last appendix it lists is not in the file, and some of its headings are worded differently in the text. So
   neither route can find all 53 entries. Both routes are measured against the same list.
8. **S2 has Hebrew words in the text, but none in its passages.** E says nothing about how either route reads them.
