# A misread word

Kokoro gets its sounds from espeak-ng, so you can read what it will say without listening. Respelling the word in the
script does not work: about fifteen spellings of "Aquinas" were tried. The sounds are rewritten by a lexicon.

## Find it

```powershell
py -3.12 tools\kokoro_synth.py --say "the uses of adversity" "Boethius's book" --lexicon <file>
```

prints the sounds of each word or sentence before the lexicon, and after it where it changes something. Always try the
word **in its own sentence**: "conduct" alone is the noun, and after "to" it becomes the verb, also in "objected to
conduct of that kind".

**When the sounds are right**, write no entry. Ask Joe for the sentence and the file: the audiobook may be older than the
entry, or another voice made it (Balabolka reads by other rules).

For a whole script:

`py -3.12 tools\kokoro_synth.py --check --input <script> --lexicon <file>` takes seconds.

- `ok  Plato  6 / 6`: found six times, mended six times.
- `MISMATCH`: a lexicon word was not mended everywhere it stands. The place is printed.
- `CAPITALISED WORDS`: how each name will sound. A wrong name **without** an entry shows only here: read the list.
- Ordinary words go wrong too (failure, immanent, deism), and words with two readings (use, live, read, close,
  records) depend on the sentence. Neither is listed: read the script for them.
- The line "words count mismatch" comes from the sound library and means nothing here.

## Mend it

Take the first that works:

1. **Reword**, when the text is yours and one place is concerned ("likeness" for "similitude"). A quotation stays as it is.
2. **An entry for the word**, when the voice says it wrongly everywhere.
3. **An entry for a phrase**, when only this place is wrong: a two-reading word, or a name that sounds like a word
   ("Book of Job").

An entry, with what each part is for:

```json
{"word": "Plato", "say": "PLAY-toh, also Plato's: only the stem is rewritten",
 "text_pattern": "\\bPlato\\b",
 "phoneme_pattern": "(?<![^\\s\"“”(—])pl[ˈˌ]?ɑːɾoʊ(?=z?(?:[\\s,.;:!?)\"“”—…]|$))",
 "ipa": "plˈeɪɾoʊ"}
```

- `ipa` is what the voice should say, in espeak's own letters: take them from words that are said right (`--say`), with
  `ˈ` just before the vowel that carries the stress. Check the reading in a dictionary when you are not sure of it.
- `phoneme_pattern` is what espeak says: take it from `--say`. The ends let a quotation mark, a bracket and a dash
  stand beside the word. `[ˈˌ]?` allows either stress. The look-ahead takes the possessive: `z?`, `s?` after p, t, k or
  f, and `(?:ᵻz)?` after an s, z, sh or ch sound ("Boethius's"). It also takes the `ɹ` that a final "r" gains before a
  vowel (`[zɹ]?`).
- Test it with `--say` at the start, in the middle and **at the end** of a sentence, and in the possessive: espeak says
  "used to be" in two ways.
- New entries go **at the end** of the file. Entries work one after the other, and an old one may count on its place.
  A surname alone comes after the full name, with a look-behind in `text_pattern` ("Gilson" in the Summa's
  `pronunciation_lexicon.json`).

**The guard.** An entry acts on a piece of text only when its sound stands there no more often than its word. "Can't"
sounds like "Kant", so a piece with both is left alone and reported. Reword one of them.

## Which file

| File | Holds | Who reads it |
|---|---|---|
| `config\kokoro_lexicon.json` | Words right in **any** book. Never a word with two readings (uses, permit), nor a surname that others say differently: "Karl Barth", not "Barth" | `Invoke-KokoroTTS`; the start of a new series |
| The series' own lexicon | Everything the series needs, also rules that hold only because its scripts keep to one reading | That series |

A word that is wrong everywhere belongs in both; in a book of no series, in the shared file alone. A change to the shared
file is a pull request with a ticket, made in a worktree:
`tests\test_kokoro_lexicon.py` tries each of its entries in several sentences against the real tokenizer.
It works in the main tree once it is merged and pulled: render after that.
An audiobook that is finished keeps its old reading until it is rendered again: run the same command as the first time.
With another lexicon every chapter is made anew, not only the one with the word. Ask Joe before a whole book.
