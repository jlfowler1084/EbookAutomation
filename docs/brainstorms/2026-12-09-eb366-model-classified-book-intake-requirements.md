---
date: 2026-12-09
topic: eb366-model-classified-book-intake
---

# EB-366 — Model-Assisted Book Intake: a Pilot, Then an Approval-First Mover for the Review Pile and Downloads

**Ticket:** EB-366 (the deferred "Qwen classification" story under epic EB-354). Jira status was not
confirmed when this was written (the Atlassian connector needed a sign-in); git shows no commits against it.
**Builds on:** `docs/brainstorms/2026-06-07-eb354-steady-state-autofiling-requirements.md` (EB-380, propose-only
auto-filer) and `docs/superpowers/specs/2026-06-01-fbooks-organization-and-hermes-enforcement-design.md`.
**Sequence:** first of three threads agreed on 2026-12-09 — organizing (this doc), then trustworthy
conversion QA, then the remaining scanned-PDF fixes.
**Review:** revised on 2026-12-09 after a six-reviewer document review. The first draft's nightly model
job, its "confident" tier and its calibration gate were replaced; see Key Decisions.

## Problem Frame

The library reorganization shipped in June, and its nightly propose-only sweep is live, but the library is
still not organized and new books still do not file themselves. Verified on 2026-12-09:

- **Nothing can move a file.** The mover was planned as the second phase of EB-380 and never built. This
  gap blocks every outcome: with no mover, no proposal, however good, changes the library.
- **Most of the library is unshelved.** The June migration shelved 225 files into the 12 sections and
  sent 409 to `F:\Books\_Needs_Review`. Another 36 files sit in legacy top-level folders that predate the
  taxonomy; 21 of them are the parts of one unpacked EPUB. (`Audio_Books`, which also holds 36 files, is
  a separate format folder and is not a source.)
- **The keyword classifier cannot place most files.** `tools/book_filer/classify.py` matches taxonomy
  keywords against the file name and the embedded title. It never reads the book. This gap decides how
  much of the sorting has to be done by hand.
- **The review pile is not all books.** In a sample of 80 of its 339 PDFs, 30 had 20 pages or fewer, 10
  had no readable text in their first five pages, and 15 had very little. The pile also holds manuals,
  court records, personal documents and split fragments of single works.
- **Nothing feeds the sweep.** `F:\Books\_Inbox` and its four subfolders are empty. The 03:00 sweep ran
  today and wrote an empty proposals file. No scheduled job looks at the Windows Downloads folder. A
  manual stager exists (`scripts/Invoke-BookSourceMigration.ps1`, EB-379), but it has only ever been run
  as a dry run. Downloads holds 77 files in formats the filer recognises (45 PDF, 32 EPUB), all at the
  top level, plus one KFX and one LIT that are out of scope. Only 2 arrived in the last 30 days, and 25
  of the PDFs are under 1 MB.

A local text model with a 131K context is now available at no cost per call. It may be able to read the
opening pages of a file and suggest what it is and where it belongs. **That has not been tested on a
single one of these files.** So the work starts with a read-only pilot, and the build that follows treats
the model's output as a suggestion on a review sheet, never as a verdict.

```mermaid
flowchart TB
    P[Stage 0: read-only pilot on a sample] --> Q{Model good enough to suggest?}
    Q -->|yes| S[Review sheet shows model suggestions]
    Q -->|no| T[Review sheet shows file facts only]
    S --> A[You approve rows with one command]
    T --> A
    A --> M[Mover: re-verify, move, journal]
    M --> F[Shelf in one of the 12 sections]
    M --> G[F:\Documents or a holding folder]
    M --> R[After-the-fact audit sample gives the misfile rate]
    N[Nightly sweep, no model: counts new files] --> D[Counts-only morning nudge]
    D --> A
```

## Delivery Order

1. **Stage 0 — Pilot.** Read-only. Decides whether and how the model's suggestions are used.
2. **Stage 1 — Review sheet, approve command and mover** over the library's own sources (the review
   pile, the legacy folders, `_Inbox`). The backlog is cleared on demand.
3. **Stage 2 — Downloads.** In-place assessment and the cross-drive move.
4. **Stage 3 — Nightly nudge.** The existing sweep reports new files waiting, without calling the model.

Each stage is usable when it lands. Planning may merge Stages 1 and 2 if that proves cheaper.

## Requirements

**Pilot (Stage 0)**

- R1. The pilot is read-only. The model writes identity cards for a random sample of about 50 review-pile
  files and for all 77 in-scope Downloads files. Nothing is moved, renamed, or added to the live queue.
- R2. Every pilot card is checked against the actual file by a second reader (Claude, in a working
  session), not by the model that wrote it. Disagreements and judgment calls go to Joe. The main
  judgment call is whether a document is library material or a personal record. The checked set
  becomes the answer key.
- R3. The pilot reports, on the model's raw output with the keyword rules ignored: accuracy on kind (book
  or not), on section and subcategory, and on title, author and year; the share of files with no readable
  text; and the "no fit" rate. Results are split between well-named books and files with opaque names.
- R4. The pilot also runs the model, keyword-blind, over the 225 shelved books and lists every
  disagreement with the shelf a book is on, for adjudication. A shelved book judged not a book, a
  fragment, unreadable or "no fit" counts as a miss. These are the easy books, so the result is a sanity
  check and not the answer key.
- R5. The pilot records the probed identity of the model it ran on. If the abliterated build (SB-288) is
  deployed in time, the pilot runs on both builds and compares them.
- R6. The pilot report decides four things: whether model suggestions are shown at all; whether any class
  of rows may be marked safe to skim; whether a varied second read or a second model adds information;
  and the numeric targets in Success Criteria.

**Sources**

- R7. Library sources are `F:\Books\_Needs_Review`, `F:\Books\_Inbox`, and the legacy top-level folders
  in `F:\Books` that are not a taxonomy section, an operational folder, or a scan-excluded folder
  (`Audio_Books`).
- R8. Download sources are a configurable list whose default is the Windows Downloads folder. Only the
  formats the filer already recognises (EPUB, PDF, MOBI, AZW3, AZW) are considered. Files still
  downloading, and files modified within a settle window, are skipped.
- R9. Files in a download folder are assessed where they are. No file leaves a download folder until its
  row has been approved. A file judged not to be a book is never moved, renamed or modified. Its verdict
  is remembered so it is not re-read, it is shown once on the review sheet, and it can be listed and
  re-opened later.
- R10. A configured source that does not exist or cannot be listed is reported as an error. It is never
  treated as a source with nothing in it.

**Identity card**

- R11. A card records what kind of thing the file is (book, paper or article, periodical, non-library
  document, or unreadable), its title, author, year and series when evident, a suggested section and
  subcategory or "no fit" with a suggested category name, and a short quote that justifies the suggestion.
- R12. Card fields are checked against the file before they are shown. The quote must appear in the
  file's text, compared after normalising whitespace, hyphenation and ligatures. Title, author and year
  must each be found in the file's text; a field that is not found is left blank. A card with no title
  keeps the file's original name. Failed checks are flagged on the review sheet.
- R13. The model's output is validated against a fixed format. The section and subcategory must be values
  the taxonomy defines. Names built from card fields go through the filer's existing path-safety rules.
  Nothing a file says can do more than fill the card's fields.
- R14. File content is sent only to local model endpoints. The intake path fixes the provider to local in
  code, ignores the environment and configuration switches that select a cloud provider, and refuses to
  run against an endpoint that is not on a local allowlist. A test proves it.
- R15. Reading a file is bounded: limits apply to file size, pages read, time and extracted text length.
  A file that cannot be read within them is marked "unreadable". A file whose model call failed, or that
  has not been reached yet, is marked "not yet assessed" and retried; it is not marked unreadable.
- R16. A file with no readable text is marked "unreadable" in this version. It still appears on the
  review sheet under its file name, so a shelf can be picked for it by hand.
- R17. Cards are kept per file, keyed by file content. Each records the probed identity of the model that
  wrote it (model, quantisation, context size), the prompt version and the taxonomy version. A failed
  probe counts as an unknown identity.
- R18. Cards, the review sheet and the journal are stored locally and are never committed. Quotes are not
  kept for cards judged "non-library document".

**Review sheet**

- R19. The review sheet has one row per file, identified by content and path. A row shows the current
  name, the kind, the suggested name and shelf, the quote, and any flags. Rows are grouped by suggested
  section.
- R20. Flags mark what the reader should know: a failed card check, a keyword-rule verdict that disagrees
  with the model, a suggestion the keyword rules had no opinion on, a duplicate, a fragment, "no fit",
  "unreadable", and "not yet assessed". The keyword rules having no opinion is never counted as agreement.
- R21. A suggestion is only a suggestion. No row moves without approval, and no row is marked safe to
  skim unless the pilot evidence (R6) supports that class of row.
- R22. What approval does depends on the row:

  | Row | What approval does |
  |---|---|
  | Book with a suggested shelf | Moves it to the shelf under an `Author - Title (Year)` name, or its original name when card fields are blank |
  | Book marked "no fit" | Nothing, unless you pick a shelf by hand; the suggested category is recorded for EB-381 |
  | Non-library document in a library source | Moves it to `F:\Documents`, approved row by row or as a separately reviewed group, never in the same action as books |
  | Non-library document in a download source | Nothing |
  | Byte-identical copy of a shelved file | Moves it to the duplicates holding folder |
  | Same work as a shelved file, different content or format | Nothing until you decide; it is flagged, not treated as a duplicate |
  | Fragment of a split work | Nothing; fragments are review-only |
  | Unreadable or not yet assessed | Nothing, unless you pick a shelf by hand |

- R23. Academic papers go to the existing default shelf for them (09 / Science & Academic Papers), as the
  June design decided. Other short works, such as pamphlets and essays, are shelved by subject like
  books. Short length alone never makes a file "not a book".
- R24. Rebuilding the sheet over unchanged files gives the same rows. A row that has been approved,
  corrected or rejected is not overwritten by a later run.

**Approval and mover**

- R25. The approve command runs in a local terminal only and cannot be invoked through Hermes. It
  approves a section group or named rows, accepts an exclusion list, and lets you change a row's shelf or
  name, or pick a shelf by hand, before approving it.
- R26. The mover acts only on approved rows. Immediately before each move it re-hashes the file against
  the card's key, re-checks the source for junctions, and recomputes and validates the destination. It
  never overwrites a file. Two different files that would get the same name are told apart with a
  disambiguator, as the migration filer does; only byte-identical files go to the duplicates folder.
- R27. Every move is journaled, and a whole approved batch can be undone. Undo verifies file content
  before it restores.
- R28. A move from a download folder to the library crosses drives. It copies, verifies the copy's hash
  at the destination, and only then removes the source. Its journal records each step so an interrupted
  move resumes safely. The step already written for EB-379 is reused.
- R29. A source must lie inside a configured source folder. A destination must lie inside `F:\Books` or
  the configured documents folder, checked on the resolved path with junctions rejected on both sides.
  Nothing is ever deleted; unwanted files go to the existing holding folders.
- R30. Before the first bulk batch of the backlog is applied, the filer's existing backup check must
  pass: a fresh copy of `F:\Books` on a different drive. This carries over the June rule for bulk moves.

**Nightly nudge (no model)**

- R31. The existing 03:00 sweep counts new in-scope files in every source without calling the model. Its
  morning message carries counts only: new files waiting per source, open rows awaiting approval, and the
  age of the oldest one.
- R32. Messages to Discord are built from fixed templates. They never contain file names, quotes, or
  error text taken from a file or a path.
- R33. A sweep that failed, or a source that could not be read, is stated plainly in the next morning's
  message.
- R34. Cards for new files are made on demand when the review is opened. New arrivals are handled before
  backlog files.
- R35. The nightly entry point has no code path to the mover.

**Quality record**

- R36. After each approved batch, a random sample of the moved book rows is opened against the actual
  files, separately from the approval itself. That audit gives the misfile rate. Corrections made during
  approval are recorded separately, and a wrong author, title or year counts as an error alongside a
  wrong shelf.
- R37. When the probed model identity changes, the answer-key check from the pilot is re-run before the
  new model's suggestions are treated as safe to skim.

## Success Criteria

- The pilot delivers its report (R3, R4) and a decision on each point in R6. The numeric targets below
  are set from that report, not guessed here.
- The backlog's end state is reported by exit route: books shelved, non-library documents moved out,
  duplicates held, and files remaining by reason. A residue of fragments, unreadable files and "no fit"
  books is an accepted end state.
- The misfile rate meets the target set by the pilot, measured by the audit sample (R36).
- After approval, no approved book remains in Downloads, and no file judged not a book there was moved,
  renamed or modified.
- A book saved to Downloads is counted in the next morning's message and appears on the review sheet
  with a suggested shelf when the review is opened.
- No file is lost: source counts reconcile with shelved, documents, holding-folder and remaining counts,
  and an undo of any batch restores the prior state.
- No request on this path reaches a cloud model, and a test demonstrates it.
- A failed sweep is visible in the next morning's message.

## Scope Boundaries

- **No unattended moves.** One-command approval is the end state of this work. At about 2 arrivals a
  month, evidence for unattended moves would take a long time to gather; revisit if volume changes.
- **No model call in the cron.**
- **No reading of title pages from page images.** Files with no text stay "unreadable"; that belongs with
  the scanned-PDF thread.
- **No taxonomy changes.** "No fit" rows record a suggested category and stop there. EB-381 is revisited
  once the backlog shows how many there are.
- **No Calibre adoption.** Cards are an interim cache. The June design's direction for Calibre as the
  metadata authority is unchanged, and card fields stay mappable to it.
- **No deletion and no purge** of the holding folders.
- **No catalog, search, summaries or embeddings.**
- **No conversion triggering.**
- **EB-379's other sources are untouched:** the Calibre library folder and the old-desktop shares.
- **No tidying of non-book files in Downloads**, and no removal of emptied legacy folders.
- **No change to conversion quality or visual QA**; those are the second and third threads.

## Key Decisions

- **Ticket EB-366, and approve batches before any unattended move (Joe, 2026-12-09).**
- **Pilot first (Joe, 2026-12-09).** The model's ability on these files was the untested premise under
  every other requirement.
- **Mover first, on demand; the nightly job stays model-free (Joe, 2026-12-09).** The mover is the gap
  that blocks everything. The workload is a one-time backlog of about 520 files followed by about 2
  arrivals a month, and the Hermes cron kills scripts after 120 to 300 seconds.
- **Assess Downloads in place (Joe, 2026-12-09).** This supersedes EB-379's stage-by-extension rule for
  Downloads. EB-379's verified copy-then-remove step is reused, and its Downloads source is retired.
- **Suggestions, not tiers.** The first draft marked rows "confident" when signals agreed. Review showed
  the signals were not independent: two identical runs at temperature 0 agree by construction, the keyword
  rules are computed from the same file name and title the model sees, and on the review pile the keyword
  rules are silent. Whether any rows can be skimmed is now an outcome of the pilot.
- **The answer key comes from the review pile.** The 225 shelved books were placed by the keyword rules,
  so agreement with them cannot show that the model is right about files those rules could not place.
- **The misfile rate comes from an audit, not from approval.** A fast approval step catches only errors
  visible at a glance.
- **A duplicate is a byte-identical file.** Same work with different content is flagged for a decision,
  which is what the migration filer already does.
- **Non-library documents found inside the library go to `F:\Documents`**, approved separately from books.
- **Discord gets counts only**, because the piles contain personal documents.

## Dependencies / Assumptions

- **Model serving (SecondBrain).** `sb-chat` at the local gateway is text-only, 131K context, single slot.
  This is read from the serving config dated 2026-12-09, not from a live probe.
- **The served model is about to change.** SB-288 will make the abliterated heretic-2 build the always-on
  `sb-chat`; it was pushed but not deployed on 2026-12-09. The alias stays the same when the build
  changes, which is why cards record the probed identity (R17).
- **Existing pieces this work reuses (verified in the repo):** the propose-only sweep
  (`tools/book_filer/inbox.py`), the move and journal primitives (`tools/book_filer/move.py`,
  `tools/book_filer/journal.py`), the fragment detector (`tools/book_filer/fragments.py`), the taxonomy of
  12 sections and 56 subcategories (`config/books-taxonomy.json`), and the local text-model client
  (`tools/llm_providers/text_provider.py`).
- **Limits of those pieces (verified):** `move.py` is a same-drive rename only. The text-model client
  honours cloud overrides from the environment, so R14 needs enforcement in code. The filer reads
  embedded metadata only; it has no text extractor of its own.
- **Pieces verified absent:** any scheduled Downloads intake, the approval and mover step (`confirm.py`
  and `Confirm-BookProposals.ps1` were planned and not built), and any model call in the filer.
- **Hermes (ClaudeInfra).** The 03:00 `book-inbox-sweep` cron is live and runs this repo's guarded wrapper
  under a script timeout of 120 seconds by default, 300 after the runbook's change. ClaudeInfra owns the
  cron and its shell script.
- **Folders.** `F:\Documents` exists. `F:\Books\_Duplicates_Pending` does not exist yet; the scaffold
  creates it. The Downloads folder is an ordinary folder, not redirected or a junction.

## Outstanding Questions

### Resolve Before Planning

None for Stage 0. Detailed planning of Stages 1 to 3 waits for the pilot report, because R6 decides how
the review sheet presents suggestions.

### Deferred to Planning

- [Affects R1, R3][Technical] How the pilot sample is drawn (random, and balanced across PDF and EPUB and
  across named and opaque files), how much of each file the model reads, and the prompt.
- [Affects R5][Technical] Whether the pilot runs before or after SB-288 deploys, and whether it uses the
  Blackwell slot or the Spark pair so that it does not block Hermes chat.
- [Affects R15][Technical] How text is read from MOBI and AZW files; the only path in the repo today is a
  whole-book Calibre conversion.
- [Affects R19, R24][Technical] The row key (content plus path, so the same file in two sources is two
  rows) and how the new row kinds map onto the existing proposal queue.
- [Affects R22][Technical] How "same work" is recognised, and that "shelved" means under one of the 12
  section folders.
- [Affects R26, R28][Technical] The journal states for a cross-drive move, and resume and undo for each.
- [Affects R25][Technical] The review sheet's format and location, and the shape of the approve command.
- [Affects R30][Technical] What counts as a bulk batch for the backup check.
- [Affects R8][Technical] Whether download folders are scanned below their top level.
- [Affects R31, R32][Technical] The wrapper currently forwards the driver's last output line to Discord
  and reports ageing by the old tier names; both need changing.
- [Affects R31][Technical] Long on-demand runs share a lock with the nightly sweep; the lock needs
  stale-owner recovery and must not be held during model calls.
- [Affects R33][Cross-repo] Changes needed in ClaudeInfra, and the entry in the cross-project dependency
  registry.

## Next Steps

-> `/ce:plan` for Stage 0 (the pilot). Plan Stages 1 to 3 after the pilot report.
