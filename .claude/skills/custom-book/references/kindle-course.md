# Kindle course: from two editions to Joe's Kindle

A chapter of a novel becomes one small book: each section in English, a lesson, the same section in Spanish with help
under the lines, today's way to say it, and prompts to answer aloud. The notes open as boxes over the page.

The course is in `output\monte-cristo-es\`. Its rules are in `design.md`: section 6 (what a book and a section
contain), 10.4 (rules R1 to R6), 10.8 (what the local model may do), and the last chapter's record for what its checks
found. Read those before writing. In short:

- **R1** A new word gets help where it is first met, and none after three explanations. The build reports both.
- **R2** A section has 250 to 450 Spanish words and ends where a scene ends.
- **R3** 12 to 15 core phrases a chapter, tested at its end and again at the start of the next.
- **R4** Lessons take the next topics of the queue that this text can show.
- **R5** An independent reviewer reads everything new before the first send.
- Keep a note under 450 characters: the longest one tried on his Kindle.

## One chapter

A chapter starts on Joe's word. From `F:\Projects\EbookAutomation\output\monte-cristo-es`, for Chapter IV:

| Step | Command | Must hold |
|---|---|---|
| Branch | `git switch -c ch04` | `main` was clean |
| Extract | Add chapter 4 to `CHAPTERS` in `tools\extract_texts.py` (the English file, the Spanish pages, the headings where it starts and stops), then `py -3.12 tools\extract_texts.py --chapter 4` | First and last paragraph of both texts are the chapter's own |
| Sections | Read the English, choose the paragraphs where scenes end, then `py -3.12 tools\align_sections.py ch04 --ends 4 11 16` | Every section is inside R2. "Off the pairing" means read again |
| Write | `chapters\ch04.yaml` and `chapters\ch04_corrections.yaml`, shaped like Chapter III's. It opens with the test on the last chapter's core phrases | |
| Build | `py -3.12 tools\build_book.py chapters\ch04.yaml` after each section | It logs `words: every new word has help`. It refuses a gloss that does not quote its sentence |
| Own checks | Every Spanish quotation of four words or more is in the corrected text; every core phrase is in its section; every link in the EPUB leads somewhere | None missing. There is no tool for these: write them in the scratch folder |
| Label pass | `py -3.12 tools\label_pass.py chapters\ch04.yaml`, in the background, about 3 seconds an entry on the Blackwell | Each flag judged against its sentence. Most are false: list those in `chapters\ch04_label_ok.txt` |
| Review | One fresh agent with the chapter, the corrections, both texts and the R5 checklist. It may compare the French original on Wikisource. It reports and changes nothing | Each finding checked against the text, then applied |
| Test | `py -3.12 -m pytest tests -q`, and `ebook-convert build\ch04-v1.epub <scratch>\ch04.azw3` | All pass; exit 0 |
| Merge | Commit, merge `ch04` into `main`, delete the branch | |
| Send, **on Joe's word** | `pwsh -NoProfile -File tools\deliver.ps1 -Epub build\ch04-v1.epub -Email` | It prints `True`. `False` or an error means that nothing was sent |
| Record | The chapter's entry in `design.md`, `STATE.md`, `py -3.12 tools\anki_export.py`, commit | |

- `build_book.py` rewrites the tracked files in `state\`. For a trial build give `--out` and `--state` in the scratch
  folder.
- Raise `version` in the YAML for every send: the title carries it, and the Kindle keeps both copies.
- Write the YAML with `newline="\n"`. A key the loader does not know stops the build.
- In a lesson a table needs a header row with words in it, and a line must not begin `***word**`.
- `Calibre GUI is running` in the log does no harm to a mail.
- When you tell Joe where to look in the book, name an entry of its contents list, then how many pages to turn.

Joe's corrections come in chat. Change the source, build the next version, let a fresh reviewer read what is new, and
send it on his word. A chapter is done when he says so.

## Starting a new course

Ask Joe first, with your recommendation filled in: the book and both editions by file name, his level, whether he wants
to speak or to read, which country's speech, and how much help on the page. His answers for Monte Cristo (`design.md`,
section 5) are a good first proposal, not his answer.

1. Make `output\<course>\` as a git repository without a remote. Ignore `sources/`, `texts/` and `build/`. Copy `tools\`
   and `tests\` from the Monte Cristo course; the titles and languages in them are that course's.
2. Compare the first chapter in both editions: old forms, misprints, passages one of them lacks.
3. **Send one test page before writing a chapter:** one note of each kind, a gloss line and a hidden answer. He says
   whether the notes open and close. `chapters\test_page.yaml` is the pattern.
4. Write the design, then the first chapter.
