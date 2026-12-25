---
title: "A tool that changes a person's files and asks outside sites: what a check really looked at"
date: 2026-12-25
category: best-practices
module: cover_change, cover_file, cover_lookup, the cover change (EB-496, stage 2)
problem_type: best_practice
component: tooling
severity: high
applies_when:
  - A tool changes files that cannot be made again, and promises an undo
  - A tool asks an outside service and keeps "nothing found" as an answer
  - A check, a snapshot or a mutation run is about to be reported as proof
tags: [undo, journal, ebook-meta, calibre, kfx, lookup, mutation-testing, snapshot, false-pass, powershell, eb-496]
---

# A tool that changes a person's files and asks outside sites: what a check really looked at

## Context

Stage 2 of EB-496 puts a better cover into converted books and can put the first file back byte for
byte. It also looks published covers up on public book sites. The code was tested well. Most of what
went wrong was in the checks: they passed, or said something, about another thing than was meant.

## Guidance

### 1. A read is a read only when the file's digest says so

`ebook-meta` was called to read a book's details, with one option too many
(`--disallow-rendered-cover`). With it, the program writes the details back into the file it reads: a
date on the first of a month came out a day later. The file's size stays the same. Compare the digest
before and after a call that should only read.

The same probe had a second trap: its baseline was taken after its own read had already changed the
file, so the comparison showed nothing. Take the baseline from a file that nothing has opened.

### 2. A reader that tidies up hides what is stored

After `ebook-meta --cover` on a KFX, Calibre's reading of the details was as before, and the stored
details were not. Compare what the file stores as well as what a reader says.

### 3. "Could not read it" is never "nothing there"

This was the most frequent fault, in four forms:
- A sheet that could not be read was passed over, and with it the mark that a book is the owner's own.
  The book would have been asked about by its title. Now an unreadable sheet stops the lookup.
- A site's answer with an empty list beside an error, or beside a count above zero, counted as "none
  found", and the book would never have been asked about again. Now it is a failure code.
- A file that another program held was taken for a file that had changed, and a half-made change was
  closed. Now the change stays open in the journal until a later command can finish it.
- A failed answer wiped out an earlier whole one.

Where the missing thing is a refusal or a mark of ownership, stop. Where it is an answer, keep "not
known" apart from "no".

### 4. A comparison must be able to show every difference

The Kindle folder was compared before and after each real run. The script stored files it had no label
for under one key, `OTHER`. Four changed books printed `changed 1`. It read almost like a pass. The
key now holds a part of the digest of the name.

Before trusting such a script, change two files it has no label for and see it count two.

### 5. Ask which file a preview was made from

The found covers were to be judged by eye. The page came from `offer --cut-proof`, which for a book
changed before shows its **first** cover: right for choosing a cut, wrong for judging the new cover.
By those pages the one good find was a title page and would have been undone. Two signs were there: the
pictures' sizes were not the new covers' sizes, and one page looked like the cover seen on the sheet.

### 6. A measuring run decides first and asks the rest afterwards

The rehearsal asked every route in order to measure them. When the sites were slow, the extra requests
used up the time, and the rehearsal decided otherwise than the real lookup would have. Make the
decision by the plain path, write it down, then ask what is only for the record.

### 7. A breakage that no test notices has three causes

Each guard was broken once and the tests run. Of 238 breakages 16 went unnoticed at first. They were a
missing test, a test file that was not run for that module, or a guard that does nothing. Take the last
kind out, do not write a test for it. One of the 16 led to a real fault.

Such a run shows that the tests know the code. It does not show that the rule is right. The rule for
"which book is this" had every breakage caught, and a reviewer who tried cases against it still found
faults in three rounds.

### 8. Rehearse with invented queries, and expect other yields on the real set

The rehearsal found 6 of 10 recent titles. The real sheet gave 1 usable cover for 27 books asked about.
Both are right: the ticked books are mostly scans, old books and small editions. The rehearsal had shown
the risk (all four old titles got a title page or a binding). A rehearsal shows that nothing wrong is
accepted; it does not foretell the yield.

### Smaller ones

- `Get-FileHash -Path` reads `[ ]` in a name as a pattern. `Vol [1].pdf` gave no digest, or that of
  `Vol 1.pdf` beside it. Use `-LiteralPath`.
- `[System.IO.Path]::GetFullPath` goes by the process's folder, not by PowerShell's location.
- In PowerShell an `if` that gives one string gives a string, and `@` on it hands a program its letters
  one by one. Type the variable `[string[]]`.
- An empty `processing` folder left in a worktree made four tests skip: they looked there and not in the
  main tree. Compare the number of skipped tests between runs, not only the failures.

## Why This Matters

The files are a person's library, and the titles are private. A check that looks at the wrong thing is
worse than none, because the report then says "verified".

## When to Apply

- Before a tool writes to files that it did not make.
- Before a lookup's "nothing found" is kept.
- When a check gives the expected answer at the first try: ask what it would have printed otherwise.

## Examples

The comparison of section 4, before and after:

```python
label = ident.get(key, "OTHER")                  # four changed files overwrite each other: "changed 1"
label = ident.get(key, "OTHER " + key[:8])       # four entries
```

## Related

- `docs/solutions/best-practices/a-page-that-hands-a-file-back-to-a-tool-2026-12-23.md` (stage 1; its
  section 6 is the start of section 7 here)
- `docs/plans/2026-12-24-001-feat-eb496-cover-change-stage-2-plan.md`
- `docs/brainstorms/2026-12-23-eb496-cover-replacement-requirements.md` (*The first lookup*)
- `CLAUDE.md`, "Cover change (EB-496, stage 2)"
