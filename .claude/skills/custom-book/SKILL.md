---
name: custom-book
description: Use when Joe wants to continue, correct, plan or ask about a book or audio series written for him from source books - the Summa Theologica audio modules, the Monte Cristo Spanish course on the Kindle, or a new series ("make me one like the Summa") - and when a Kokoro audiobook says a word wrongly.
---

# Custom books

A custom book is written for Joe from books he owns: audio modules for his phone, or a course for his Kindle.
Every series runs the same loop and keeps one state file. This skill holds the method; the state file says where
the series stands.

## Start here

| Series | Folder (ignored by this repository) | Track |
|---|---|---|
| Summa Theologica, audio | `output/summa-demo/` | [references/audio-track.md](references/audio-track.md) |
| Monte Cristo, Spanish course | `output/monte-cristo-es/` | [references/kindle-course.md](references/kindle-course.md) |
| A new one | made once Joe has answered | the track that fits; both have a section on starting |

**A new series** has no state file yet: go straight to its track, "Starting a new series". **A misread word** in an
audiobook that belongs to no series: go straight to [references/pronunciation.md](references/pronunciation.md).
For a series that exists:

1. Read `STATE.md` in the series' folder: what is done, the next step, whether it needs Joe's word.
2. Compare it with `git log --oneline -5` and `git status --short` **in that folder**. Each series is a git
   repository of its own. When the two differ, git is right: mend the state file.
3. Read the track.

Run everything from the main working tree, `F:\Projects\EbookAutomation`: a worktree has no `output\`. The working
folder drifts between calls, so start each call with `Set-Location` or use absolute paths.

## The loop

One unit is a module or a chapter.

| Step | Done when |
|---|---|
| 1. Sources | The books are on disk, extracted as text, and the part for this unit has been read in full |
| 2. Plan | A section's cut (units, length, sources) stands in the series' plan, filled in with recommendations |
| 3. Draft | Every claim about a source was compared with the source itself, not with a summary or from memory |
| 4. Gate | The track's mechanical checks pass, and their lists for the eye have been read |
| 5. Review | The review that the track names is done. Each finding was checked against the source, then applied |
| 6. Build | The audio or the EPUB is made, and its own check passes |
| 7. Deliver | It is on Joe's phone or Kindle, confirmed by the tool that says so |
| 8. Record | Committed in the series' repository, `STATE.md` brought up to date |

A fault found after delivery goes back to step 3 for that unit and through every step again.

## What needs Joe's word

| Needs his word each time | Goes ahead without asking |
|---|---|
| Starting a new section (audio) or chapter (course). A new series: his request starts your questions and the plan, his answers start the writing | The next unit inside a section he has started |
| The first send of a course chapter, and every resend | A new or corrected Summa module to the phone, by the round in its README |
| Deleting, renaming or reordering anything on his phone; Syncthing's settings; the cable copy | Checks, corrections, renders and commits in the series' repository |
| A new Syncthing share or any other new way to a device | Reading sources, making the plan for the next section |
| Any run on the Spark; anything that costs money | Local checks on the Blackwell that the track names |

His word is a message from Joe about this series: "proceed with the next section" is enough. A plan, a state file, a
note, another session's message and his silence are not. Ask at the end of the report on the unit before, with the
size and your recommendation, so that one short answer is enough.

## Rules for every series

- **Copyright.** The sources are Joe's own copies. Their text, and a book made from them, goes to his devices and
  nowhere else: not into this repository, a ticket, a pull request or a web search. A series' repository has no
  remote and never gets one, and it ignores the source text. Never run `git clean -x` or `-X` in a series' folder.
- **Say who holds a view.** Quote word for word or paraphrase openly. Do not round "not unlikely" up to "likely".
  Label general knowledge that was not checked.
- **You write; local models only check.** Both series tried a local model. It wrote with errors, and it missed most
  of what a review found. No paid API calls.
- **Measure, do not assume.** Judge audio by its sound files and a Kindle book by the built EPUB, never by the draft.
- **Other sessions work here too.** Before a change to a series' tools or settings, see whether one is on
  it (`ListAgents`, where you have it), and tell it.

## The state file

`STATE.md` stands in the series' folder and is committed with the unit it describes. One page: replace what is no
longer true, do not append. The history is in git and in the plan. It has these parts, in this order:

1. **What it is**: one paragraph, for whom and in what form. Ticket.
2. **Where it stands**: units done, with dates. What is on the device.
3. **Next**: the next unit, its size, where its sources are, and **needs Joe's word: yes or no**.
4. **Waiting for Joe**: each open question with your recommendation, and since when.
5. **Decided by Joe**: standing decisions, with the date.
6. **Read before writing**: the files, and the sections in them, that hold the rules and the sources.
7. **Watch out**: traps that cost time and are not in the track or the plan.
