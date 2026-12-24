#!/usr/bin/env python3
"""
A pronunciation lexicon for Kokoro (EB-509): words the voice says wrongly, and how to say them.

kokoro-onnx asks espeak-ng how a text sounds. espeak says "Aquinas" as ACK-win-uz and "failure"
as FAIL-eer, and no spelling mends that. So the sounds are rewritten after espeak has made them.

A lexicon is a JSON file, {"entries": [...]}, and each entry has five fields:
  word             the name of the entry, in reports
  say              how it should sound, for a reader
  text_pattern     a regular expression that finds the word in the text (case is ignored)
  phoneme_pattern  one that finds the word in the sounds, as espeak says it
  ipa              the sounds to put there
The entries apply in the order of the file, each to the result of the one before.

The guard. A sound pattern hits every word that sounds the same: to espeak "can't" is "Kant".
An entry therefore acts on a piece of text only when its sound is found there no more often than
its word. Otherwise the piece keeps espeak's reading of it, and the place is counted as held back.
Known limit: when a piece has the word in a form the sound pattern misses ("Kants") and also a
sound-alike, the counts agree and the sound-alike is changed. --check prints both counts.

config/kokoro_lexicon.json is the shared lexicon. It holds only entries that are right in any
book. A word with two readings ("uses", "presents", "permit") does not belong there: a series can
agree to use one of them and keep the entry in its own file.
"""
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

FIELDS = ("word", "say", "text_pattern", "phoneme_pattern", "ipa")


class LexiconError(ValueError):
    """The lexicon file cannot be used; the message says why."""


@dataclass(frozen=True)
class Entry:
    word: str
    say: str
    text_re: re.Pattern
    sound_re: re.Pattern
    ipa: str


@dataclass
class Rewrite:
    """The sounds of one piece of text after the lexicon, and what each entry did."""
    phonemes: str
    applied: dict[str, int] = field(default_factory=dict)   # word -> sounds rewritten
    held: dict[str, int] = field(default_factory=dict)      # word -> sounds left alone by the guard


@dataclass
class Tally:
    """What a lexicon did over every piece of a render."""
    applied: Counter = field(default_factory=Counter)
    held: Counter = field(default_factory=Counter)
    grown: list[tuple[str, int, int]] = field(default_factory=list)   # (text, sounds before, sounds after)


def _compile(pattern: str, flags: int, where: str) -> re.Pattern:
    try:
        return re.compile(pattern, flags)
    except re.error as exc:
        raise LexiconError(f"{where} is not a regular expression: {exc}") from exc


def load_lexicon(path: Path | str) -> list[Entry]:
    """The entries of a lexicon file, in its order. LexiconError when the file cannot be used."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise LexiconError(f"lexicon not found: {path}") from exc
    except (OSError, ValueError) as exc:
        raise LexiconError(f"{path.name}: cannot be read as JSON: {exc}") from exc
    raw = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise LexiconError(f'{path.name}: expected an object with a list named "entries"')

    entries: list[Entry] = []
    seen: set[str] = set()
    for number, item in enumerate(raw, 1):
        where = f"{path.name}: entry {number}"
        if not isinstance(item, dict):
            raise LexiconError(f"{where} is not an object")
        for name in FIELDS:
            if not isinstance(item.get(name), str) or not item[name]:
                raise LexiconError(f"{where} ({item.get('word', '?')}): {name} is missing or empty")
        word = item["word"]
        if word in seen:
            raise LexiconError(f"{where}: {word} is there twice")
        seen.add(word)
        entries.append(Entry(
            word, item["say"],
            _compile(item["text_pattern"], re.IGNORECASE, f"{where} ({word}): text_pattern"),   # titles are ALL CAPS
            _compile(item["phoneme_pattern"], 0, f"{where} ({word}): phoneme_pattern"),
            item["ipa"]))
    return entries


def require_known_sounds(entries: Sequence[Entry], vocab: Mapping) -> None:
    """LexiconError when an entry uses a symbol the model has no sound for: it would be dropped in silence."""
    faults = [f"{e.word} ({' '.join(sorted(set(e.ipa) - set(vocab)))})" for e in entries if set(e.ipa) - set(vocab)]
    if faults:
        raise LexiconError("symbols the model does not know: " + ", ".join(faults))


def digest(entries: Sequence[Entry]) -> str:
    """The same text for lexicons that give the same sounds; empty without entries. Remarks (say) do not count."""
    if not entries:
        return ""
    rules = [[e.text_re.pattern, e.sound_re.pattern, e.ipa] for e in entries]
    return hashlib.sha256(json.dumps(rules).encode("utf-8")).hexdigest()


def rewrite(text: str, phonemes: str, entries: Sequence[Entry]) -> Rewrite:
    """Apply the entries to the sounds of one piece of text, under the guard."""
    done = Rewrite(phonemes)
    for entry in entries:
        sounds = len(entry.sound_re.findall(done.phonemes))
        if not sounds:
            continue
        if sounds > sum(1 for _ in entry.text_re.finditer(text)):
            done.held[entry.word] = sounds
            continue
        done.phonemes = entry.sound_re.sub(entry.ipa, done.phonemes)
        done.applied[entry.word] = sounds
    return done


@contextmanager
def applied(tokenizer, entries: Sequence[Entry]) -> Iterator[Tally]:
    """While open, tokenizer.phonemize gives the lexicon's sounds. Kokoro.create asks it for every piece."""
    original = tokenizer.phonemize
    tally = Tally()

    def phonemize(text, *args, **kwargs):
        before = original(text, *args, **kwargs)
        done = rewrite(text, before, entries)
        tally.applied.update(done.applied)
        tally.held.update(done.held)
        if len(done.phonemes) > len(before):
            tally.grown.append((text, len(before), len(done.phonemes)))
        return done.phonemes

    tokenizer.phonemize = phonemize
    try:
        yield tally
    finally:
        tokenizer.phonemize = original
