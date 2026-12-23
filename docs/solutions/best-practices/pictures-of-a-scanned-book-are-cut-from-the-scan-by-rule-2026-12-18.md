---
title: Cut the pictures of a scanned book out of its page scans by fixed rules, and break every rule on purpose
date: 2026-12-18
last_updated: 2026-12-23
category: best-practices
module: scan-pictures
problem_type: best_practice
component: tooling
severity: medium
applies_when:
  - A book read by OCR converts well but its engravings, plates or figures are missing
  - You are tempted to use the OCR model's own image boxes to place or crop pictures
  - A picture rule passes its test on the first run
  - A test of the pipeline uses a synthetic "scan" and starts finding pictures in it
tags: [ocr, scan, pictures, images, otsu, numpy, scipy, kindle, mutation-testing, regression]
related_decisions:
  - EB-414 (pictures of a scan), EB-470 and EB-490 (two book pages on one scan), EB-412 (layout of books read by OCR), EB-413 (saved pages)
  - docs/solutions/best-practices/layout-of-a-scanned-book-is-decided-from-the-whole-book-2026-12-17.md
---

# Cut the pictures of a scanned book out of its page scans by rule

## What was missing

A scanned PDF stores each page as one image. After EB-412 the text of such a book was laid out well,
but its pictures were left out: the page scans were (rightly) kept out of the book's images, and nothing
cut the engravings out of them. Monumental Christianity (1876) has about 200 engravings, each with a
caption, and the Kindle file had none of them.

## Do not use the OCR model's image boxes

The vision model writes `<!-- Image (x0,y0,x1,y1) -->` where it sees a picture. Drawn on the scans, those
boxes were wrong on most pages: shifted, too small, or around the text beside the picture. The model is
good at reading words; it is not a measuring tool. `tools/scan_pictures.py` finds the pictures itself,
with numpy and scipy only, and the same scan always gives the same crops.

## Measure everything in letters, not pixels

Scans differ in dpi and type size (one book at 150 dpi, another at 400). Every size in the finder is a
multiple of the page's median letter height: a large mark is 3.5 letters both ways, a picture is at
least 8 letters long and 4 across (so a drop capital is not one), marks are grouped by dilating one
letter. A rule written in pixels would have held for one book.

## Every rule came from one real page, and went in as an invented page first

The first version was cut from both books and every crop was put on contact sheets and looked at. Each
fault became an invented page in `tests/test_scan_pictures.py` before the rule that fixes it:

| Fault seen on a real page | Rule |
|---|---|
| A caption whose letters touch was taken into the picture | a picture is made of large marks and long, fine strokes; a word whose letters touch is long but a full letter high, so it stays out |
| A plate of seven small pictures came out in seven pieces | on a page of under 300 letters, several pictures are one plate |
| A full-bleed plate was clipped at the page edge | a mark is the scan's edge only if 90% of its ink lies within 8% of the border |
| A text column next to a picture was swallowed | a group holding many letters of open text is split into its large marks |
| A picture with a sky of small strokes was split in pieces | small marks count as text only as densely as type would set them |
| The dark binding of the book was cut as a picture | a page whose median grey is under 128 has none |
| A thumb at the margin was cut as a picture | on a page of text, a box wholly outside the text columns is dropped |
| A library stamp before the text was cut as a picture | before the first chapter only a plate (a quarter of the page) counts |

After a rule changed, only the crops it could touch were looked at again. The other crops were compared
byte for byte with the last run, which is cheaper than looking at 199 crops again and catches anything
that moved.

## Break every rule on purpose, the wiring too

A rule whose test passes the first time may be untested. Here it happened four times:

- The ink test was `gray < threshold`. On a pure black and white invented page the threshold is 0, so
  nothing was ink and five "no picture here" tests passed without looking at anything. It is `<=` now.
- One test passed because a different rule (the plate rule) answered first; another could not fail,
  because its page had a single large mark and so nothing to split.
- The call in `extract_tts_text.py` passes `first_text_page` and `skip_pages` to the cutter. Both rules
  had unit tests, but switching either argument off at the call left every conversion test green: a test
  of a rule does not show that the caller passes the rule its input. Each argument now has a conversion
  test that fails without it.

The practice: after a test passes, switch the rule off (or replace the argument) in the file, run the
tests, see one fail, restore the file and compare it byte for byte with the saved copy.

## A scan of two book pages is two pages (EB-470, EB-490)

A scan can show two book pages side by side. The dark fold between them runs from top to bottom, and it was cut as a
picture on 223 of the 290 pages of one book. In another, a black strip of the scanner's bed beside the book was cut on
half of 653 pages.

No new rule for "a fold" was needed inside the search. A fold is the dark edge of two pages, and the edge rule already
handles that once each page is searched alone. So a scan wider than high is taken apart first: dark columns at the sides
go, the fold in the middle fifth goes, and each page is searched with the rules above.

- **The limit sits in a measured gap.** The darkest column of a cut fold was ink on 81% of the rows or more, of wide plates
  and tables on 51% or less. The limit is 70%.
- **The rule stops where it did harm.** Tried on single pages too, it trimmed plates whose own side is dark: 29 pages in
  four books. It is for wide scans only.
- **An invented page must be dark where the scan is.** The first invented fold was drawn in grey. Beside pure black letters
  the threshold falls below that grey, so the page had no fold, and the test passed without testing anything.
- **Breaking the rules showed dead code.** Two guards for a page that is dark all over could be removed without a test
  failing. They can never act: ink is darker than the median grey, so some column is always paper.

## Ink is darker than the paper

Otsu's threshold splits a page's greys where the two halves differ most. On a nearly empty page of
yellowed paper (a half-title), scanned with a white border, the biggest difference is between the white
border and the yellow paper, not between paper and ink, and the whole scan became one picture. A
synthetic scan in an older conversion test (tinted paper, a white strip beside it) found this before any
real book did. The threshold is now only looked for below the page's median grey: most of a page is
paper, and ink is darker than paper. The real books gave the same 199 crops, byte for byte.

## Put each picture before its own caption

A picture goes just before its caption block on the same page; if the page has as many captions as
pictures they pair in order, otherwise all go before the first caption. A page with no caption keeps the
old placement, before the first block of a later page, so a picture never cuts a paragraph in two.

## One answer to "is this a caption?"

The placement asked "is this a caption?" with a length limit (40 words); the older `picture_pages` report
asked it without one, and excused only "Fig. 3 shows ..." style sentences, by a verb of three letters or
more. "Fig. 32 is from a Greek miniature ..." began a long paragraph of text and was flagged as a picture
that was missing. Both now use `_is_caption_block`: a caption is a short label, and a sentence that talks
about a figure runs on. A list of verbs to excuse will always miss one.

## Result

Monumental Christianity, converted again from its 498 saved pages (no new OCR, two minutes): 199
pictures on 169 pages, each just before its caption, and none of the pages where the OCR saw a picture
is missing one (152 before). The Kindle file grew from 1.8 MB to 16.4 MB. The Pope and the Council has
no pictures, and none were cut from it.

## What is left

- A ruled table could be taken for a picture (not seen in the two books).
- A crop can carry the top of its caption, or a few pixels of the next hatching.
- A reader's pencil lines tie lines of print into one large mark, which is cut as a picture (EB-489).
- An empty page of unevenly lit grey paper can be cut as a picture (EB-491).
- numpy and scipy are optional: without them the conversion runs, cuts nothing and the log says so.
