---
title: "A pronunciation lexicon for Kokoro that is right in one series does harm in an ordinary book"
date: 2026-12-24
category: docs/solutions/logic-errors
module: kokoro-tts-engine
problem_type: logic_error
component: tooling
severity: medium
symptoms:
  - Kokoro says a name or an ordinary word wrongly, and no respelling mends it
  - A rule that mends "Kant" makes the voice say "can't" as "Kant"
  - A rule that is right in 277 scripts changes good readings in other books
root_cause: logic_error
resolution_type: code_fix
tags:
  - kokoro-onnx
  - tts
  - audiobook
  - pronunciation
  - espeak-ng
  - lexicon
  - measurement
---

# A pronunciation lexicon for Kokoro that is right in one series does harm in an ordinary book

Ticket: EB-509. The lexicon was made for the Summa audio series (EB-409).

## Problem

kokoro-onnx asks espeak-ng how a text sounds, and espeak says some words wrongly. The Summa series mends them by
rewriting the sounds after espeak: 206 rules, each a pattern for the word, a pattern for its sound and the sound to put
there. All 277 modules pass its check. The same rules were to serve every Kokoro audiobook.

## What did not work

- **Moving the rules over as they were.** Run over 23 ordinary books, they mended about 3,400 words and spoiled 629:
  - 156 places where the word is not in the text at all, only its sound. Most are "can't", which espeak says like "Kant".
    The series had kept "can't" out of its scripts; a book cannot.
  - 473 places with a word that has two readings. The scripts always use "proceeds" as a verb, so its rule always gives the
    verb. In "the proceeds of the sale" that is wrong.
- **Counting matches as a measure.** The first count said "2,512 put right, 108 changed wrongly". It counted how often a
  pattern matched, not what each change did. Only pairing each change with its word in the text gave the figures above.
- **Dropping the phrase rules.** "Gilson" has a look-behind for "Etienne Gilson". Without the longer entry the counts
  disagree and every "Gilson" in the piece stays wrong.

## Solution

1. **A guard.** An entry acts on a piece of text only when its sound is found there no more often than its word.
   Otherwise the piece keeps espeak's reading, and the place is logged and named by `--check`.
2. **Two files.** The shared file holds the 163 rules that are right in any book. The rest stay in the series.
3. **Patterns that see the word.** The guard counts, so a word that its sound pattern misses can cancel out a sound-alike:
   in "Kant—a man who can't rest" the dash hid "Kant", one word stood against one sound, and "can't" was changed. The
   patterns now allow quotation marks, brackets and dashes. That also mended 209 more words in the 23 books.
4. **A second look at the shared rules.** A reviewer who had to find a sentence that each rule makes worse found ten in
   167. They were names that another person says differently (John Barth, President Aquino, Birmingham in England), a noun
   beside its verb ("an interrupt"), "a book of job interviews", and names beside a sound-alike ("Kant-Laplace ... can't",
   "Judas ... Judah's"). Four rules went, six were narrowed or corrected, and some 30 learned the possessive or the "r" before a vowel
   ("Boethius's", "Sartre is").
5. **A changed lexicon renders again.** The progress file holds a digest of the rules. Before, a rerun skipped the finished
   chapters and ended with exit code 0 and the old readings. For the same reason a chapter with a fault is not kept as done:
   the second run would skip it, end with 0 and say nothing.

## Why this works

espeak's output carries no capitals and no word marks, so a rule on sounds alone cannot know which word it hit. The text
can say how many there should be. When the numbers disagree, leaving espeak's reading is never worse than today.

## Prevention

- Before a rule set moves from the place it was made for, run it over text it was not made for, and read what each kind of
  change does. A check that passes on the old texts says nothing: they were written to pass it.
- Test a sound pattern in the middle and at the end of a sentence, in quotation marks and in brackets. espeak says "used to
  be" in two ways, and the rule knew one.
- Prove a move of code with the old output: 19,650 pieces compared by sound, and one module of six chapters byte for byte.
- To find a rule's harm, ask for a sentence that it makes worse, one rule at a time. Tests that try each rule on its own word
  passed all along.
- `kokoro_onnx` adds a space after every punctuation mark when it counts, so neither 510 nor 509 is the limit: count the way
  the library does (`library_cuts`), and compare the two in a test.

## Related

- `docs/solutions/logic-errors/kokoro-audiobook-pauses-lost-at-joins-2026-12-19.md`
- `tools/kokoro_lexicon.py`, `tests/test_kokoro_lexicon.py`
