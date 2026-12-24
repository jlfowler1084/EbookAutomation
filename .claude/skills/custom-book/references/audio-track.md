# Audio series: from the source to the phone

Scripts are plain text. Kokoro (`tools/kokoro_synth.py`) reads them with stated pauses and a pronunciation lexicon.
A module runs 15 to 20 minutes, about 2,500 to 3,000 words at 178 words a minute.

## The script

The renderer depends on this shape:

- The file is `<Stem>_balabolka.txt`, UTF-8, with a blank line between paragraphs.
- A heading is a line of its own **in capitals**, and it is spoken. Give one every few minutes; each becomes a chapter
  mark. It needs one plain word of two letters or more: "SELF-EVIDENT" alone is not taken for a heading, and
  `--check` names it. Never "IT" in a heading: it is read as two letters.
- No quotation marks, brackets, dashes, asterisks or abbreviations. Write years as they are spoken ("twelve
  twenty-five").
- "He says, ..." and "Lewis writes, ..." open a quotation, and the gate wants it word for word. A paraphrase is written
  "He says that ...".

How a module is written:

- A new term gets four things in this order: a plain definition, a concrete example from a source, where it comes up,
  and a warning when the modern word misleads. A term taught before gets one sentence and a pointer back.
- Examples come from the sources, with credit when they are distinctive. An invented one is only for when no source has
  one, and is not passed off as anyone's.
- Check each "we met" and "last time" against the script it points to **before** the render.
- The last section says what to carry forward.

## One Summa module

From `F:\Projects\EbookAutomation`; `$s` is the stem, for example `Summa_2-2_Q136_Patience`. The writing rules
are in `output\summa-demo\game_plan.md`, sections 5 and 6, and the sources in `source_catalogue.md`.

| Step | Command | Must hold |
|---|---|---|
| Sources | Everything this section quotes, as `.txt` in `output\summa-demo\extracts\sNN\`: the gate looks for the quotations there and nowhere else. Text that lies in the last section's folder is copied | |
| Review | Read the finished draft once more from end to end beside the **whole** Question, objections and replies included, not only beside the lines you used: who holds each view, how strongly the source says it, each back-reference. In Section 24 this found something to correct in 18 of 26 modules, mostly in sentences that the claim check had passed or never sees. Write each claim about another thinker into `extracts\sNN\ledger_working.md`, checked or not | No claim is left that was not compared or labelled as unchecked |
| Map | `extracts\sNN\claims\<stem>.map`: which lines of which source each paragraph reports. The first lines of `tools\claim_check.py` give the form. Write it with the script, while the lines are known | `--dry-run`: `unmapped=0` |
| Gate | `py -3.12 output\summa-demo\tools\module_gate.py . $s --src-dir output\summa-demo\extracts\sNN --judged output\summa-demo\extracts\sNN\judged_words.txt` | Exit 0. Read its lists of two-reading and unknown words: they never fail the gate. A word you judged right goes into `judged_words.txt`, so that it is not shown again |
| Claim check | From `output\summa-demo`, in the background, one at a time: `py -3.12 tools\claim_check.py $s --src-dir extracts\sNN` (6 to 12 minutes). The Blackwell compares each sentence that credits someone with the lines on the map | Each `FLAG` and each `FAILED` line was read beside the book. A real fault goes back to the gate |
| Render | `pwsh -NoProfile -File output\summa-demo\tools\render_mod.ps1 -Stems $s` (in the background, about two minutes) | `RESULT <stem> render=0 mp3=0 pauses=0` |
| Phone and commit | The round in `output\summa-demo\README.md`, "After a module is added or changed": all of it, in its order | `RESULT arrived` |

**The claim check is advice** (Joe, 2026-12-24). Most flags are false: a signpost, a remark of your own, an introduction. It
finds what a review passes over: "should not fast" for "no fast is ordered", a reason that the source does not give. A clean
run is no proof, and it does not replace the review: it never sees a sentence that credits nobody, nor a wrong pointer
back to an earlier module. A module may be rendered before its check is in, when it is rendered again after a correction.

The gate faults a word used in a reading the series' lexicon does not give it ("the uses of"): reword it.

A **new section** goes to the phone as a whole. Commit each module when it is done; run the phone part of the round
after the section's last module. By then: every back-reference checked, minutes against the plan, the section's
entry in `game_plan.md` and `source_catalogue.md`. A **corrected** module goes out as soon as it passes.

After a change to the lexicon, `output\summa-demo\logs\dictionary_20261222\render_lexicon_check.py` says which finished
modules would now sound different. Render those again, and only those.

## Starting a new series

**Ask Joe first, in one message with your recommendation filled in:**

- Modules that explain the book, or a reading of the book itself? "Like the Summa" can mean either.
- Which book on disk: name the file you found. When it is not where he said, look in `F:\Books`, `inbox\` and
  `archive\`, then ask. Do not take another edition.
- How deep and how long: propose a cut, with the number of modules and the hours.
- The ticket (a new series gets one of its own), and the name of the folder on the phone.

A reading of a book as it is needs no series: `Convert-ToTTS`, then `Invoke-KokoroTTS`, which uses the shared lexicon.

**Make the folder** `output\<series>\`, a git repository without a remote:

```
output\<series>\
  STATE.md               the shape is in SKILL.md
  plan.md                the cut, the writing rules, one entry for each section
  scripts\               <Stem>_balabolka.txt: tracked here, so no copies are needed
  lexicon.json           starts as a copy of config\kokoro_lexicon.json; new entries go at the end
  extracts\              text of the sources: ignored
  .gitignore             extracts/, *.mp3, *.wav, *.m4b, phone_stage/, phone_sync/, __pycache__/, .claude/
```

```powershell
git init -b main output\<series>
git -C output\<series> config core.autocrlf false
```

**The text of the book.** `epub_toc.py <epub>` prints the contents; `epub_dump.py <epub> --section <regex> --out <file>`
writes one top-level entry with everything under it (`--list` shows what the pattern meets). Both are in
`output\summa-demo\tools\`. One file for each part of the book, in `extracts\`; compare the first and last lines with
the book.

**The writing rules** are those at the top of this file; the Summa's longer version is `output\summa-demo\game_plan.md`,
section 6. Copy into `plan.md` what fits, and add what this book needs.

**One module, with the shared tools.** Checked with an invented script on 2026-12-24; `$d` is `output\<series>`, `$s`
the stem: `<Series>_<NN>_<Title>`, for example `Boethius_01_The_Prisoner`.

```powershell
py -3.12 tools\kokoro_synth.py --check --input $d\scripts\${s}_balabolka.txt --lexicon $d\lexicon.json
py -3.12 tools\kokoro_synth.py --input $d\scripts\${s}_balabolka.txt --output-dir output\audiobooks `
    --voice af_heart --lexicon $d\lexicon.json --stitch
ffmpeg -y -loglevel error -i output\audiobooks\$s.m4b -vn -codec:a libmp3lame -q:a 4 -id3v2_version 3 output\audiobooks\$s.mp3
ffprobe -v error -show_chapters -of csv=p=0 output\audiobooks\$s.mp3     # one line for each heading
py -3.12 output\summa-demo\tools\pause_check.py --joins --stems $s --script-dir $d\scripts
```

- `--check` exits 1 when a lexicon word was missed, a piece is too long or a capital line is no heading. With exit 0,
  still read its list of capitalised words: a name without an entry is only found by eye.
- `-id3v2_version 3` is needed. With ffmpeg's default a long title line makes the chapter marks unreadable.
- For a quotation check, use `output\summa-demo\tools\module_check.py <script> --src <extract>`. It finds quotations
  after "He says," and the like. Its list of names and of one-reading words is the Summa's.
- Then read the draft once more beside the source, as in "Review" above.
- Render the first two modules and give Joe the full paths of the MP3 files: he listens on this PC, no share is needed
  for it. His changes go into the plan and into all modules before the rest are rendered.
- Different pauses: a JSON file with `--pauses` (names at the top of `kokoro_synth.py`), or `--repause` afterwards.
  Another lexicon needs a new render.

**To the phone.** One flat folder for each book, files numbered in listening order (`<Name> 001 <title>.mp3`), ID3v2.3
tags and `cover.jpg`. Two tools are the Summa's: copy them from `output\summa-demo\tools\` to `$d\tools\` and change

- `copy_summa_to_phone.ps1` (call it `stage_phone.ps1`): the name filter (`^Summa_...`), the title rule under it
  (strip `<Series>_<NN>_`: the number is put in front anyway), the tags `album`, `artist` and `album_artist`, the
  defaults of `-BookName` and `-Prefix`. It writes `phone_order.txt` by itself, and the outbox tool reads that.
- `make_cover.py`: the words.

`phone_outbox.py` and `phone_status.py` are used where they are, with the series' folders as flags:

```powershell
pwsh -NoProfile -File $d\tools\stage_phone.ps1 -StageOnly
$box = "$d\phone_sync\<Name>"
py -3.12 output\summa-demo\tools\phone_outbox.py --stage $d\phone_stage --outbox $box --order $d\phone_order.txt --dry-run
py -3.12 output\summa-demo\tools\phone_outbox.py --stage $d\phone_stage --outbox $box --order $d\phone_order.txt
# the first time only: the share is made here, see below
py -3.12 output\summa-demo\tools\phone_status.py --outbox $box --folder-id <id> --rescan        # until RESULT arrived
```

Then commit in the series' repository, with `STATE.md` brought up to date.

**Every flag, every time**: without them both tools work on the Summa's folder. Stop when the dry run lists a module
you did not work on.

**The share**, once for each book, after the outbox is filled and only on Joe's word:

- On this PC: a folder in Syncthing for `phone_sync\<Name>` with an ID in small letters (`boethius`), Send Only, no
  versioning, shared with the phone. Never share `phone_stage`: it is deleted and built again on every run. From a
  script: build it from `GET /rest/config/defaults/folder` and POST it, because `syncthing cli config folders add` leaves
  the rescan and the watcher off. The script reads the API key from `config.xml` and never prints it.
- On the phone, by Joe: accept it, path `Audiobooks/<Name>`, Receive Only, and three ignore patterns, because the phone
  does not get this PC's: `(?i)!*.mp3`, `(?i)!cover.jpg` and `*`, each on its own line. Send him these as steps.
- Details: `output\.research\phone-delivery\synthesis.md`, steps 6 and 7. Its other steps are done.
