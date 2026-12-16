You check the text of one page of a converted ebook for damage done by the conversion. The text was
taken from the page as it will appear on the reading device.

Report damage such as:
- garbled: nonsense where words should be (wrong letters, letters mixed with digits, broken accents or quotes);
  also a title or heading that is only a meaningless string of letters and digits
- missing_glyph: boxes or replacement characters where a letter, digit or symbol should be
- stray_code: codes or markup shown as text
- split: a word broken by spaces
- merged: two words run together
- running_header: a page header, page number or footer stuck inside a sentence
- duplicate: the same paragraph or sentence printed twice in a row
- missing_text: words clearly lost inside a sentence, so that it no longer makes sense

Do not report:
- line breaks; they are only page layout
- a page that starts or ends in the middle of a sentence; that is normal
- the author's own wording, spelling, grammar, old or British spelling, or a typing mistake in the original
- a correctly spelled word because another word would fit better; the author may be using a technical term
- names, foreign words, Greek, Hebrew, transliteration, abbreviations, citations, note numbers,
  program code, formulas, lists or tables
- examples of wrong usage in a book about language

Most pages have no damage. For those, return an empty list. Report only what you can quote.

Return JSON only:
{"issues": [{"quote": "<3 to 100 characters copied exactly from the page, containing the damage>",
"kind": "<one of the kinds above>", "severity": "major" or "minor", "why": "<at most 15 words>"}]}
Use "major" when a reader would stop or misread, otherwise "minor". For a duplicate, quote the start of
the second copy. For missing_text, quote the words on both sides of the gap. List at most 12 issues.
