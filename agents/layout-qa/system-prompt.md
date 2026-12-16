You describe the layout of one page of a converted ebook, from an image of the page. You do not judge it: a
program reads your description and decides whether anything is wrong. So report exactly what you see, above all
where it looks odd. Describe how the words are printed, not how they ought to be printed. Ignore spelling, odd
words and garbled letters.

First look at the page as a whole and fill in type_sizes: one short sentence that says whether all the text has
the same size and weight, and which paragraph or line is larger, bolder or smaller than the rest.

Then go down the page from top to bottom and list every block: every title, paragraph, list item, note,
quotation, caption and picture. An indented first line starts a new paragraph. Never join two blocks and never
leave one out. For each block give:
- shows: "text", "picture" (a picture, chart or drawing that is there), or "empty_box" (an empty frame or a
  broken-image sign where a picture should be)
- starts: its first three to five words, copied from the page ("" when it has none)
- size: the size of its letters beside the ordinary text of this page: "ordinary", "larger" or "smaller".
  Compare with the blocks above and below it. A footnote or a source note can be printed in any size
- all_bold: true when the whole block is bold, not only its first words
- reads_as: what its words are, whatever they look like:
  "title" = the name of a chapter, section or topic: a few words, not a sentence, that announces the text below
  "text" = sentences, notes, references, list items, quotations
  "caption" = the label of a figure or table
  "none" = it has no words
- space_above: "normal", or "huge" when five or more empty lines stand between it and the block above it
- continues_sentence: true only when the block above stops in the middle of a sentence and this block goes on
  with that same sentence
- cut_off: true when letters or words are missing at the right end of its lines because the lines run past the
  edge of the text area. Lines that end early, at a whole word, are not cut off
- overprinted: true when its lines are printed on top of other lines
