"""Finding a part as a student types it: every word must match, in any order, and the start of a word is enough.
"288mm" is "288 mm", and capitals, dashes and brackets don't matter. Pure and in memory: the whole catalogue is about
2500 short names, which Python reads through in a few milliseconds."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from .vendors import VENDORS

_SIGNS = re.compile(r"[^\w.]|_|(?<!\d)\.|\.(?!\d)")     # everything but letters, digits and the point of 0.7
_UNIT = re.compile(r"(?<=\d)\s+(?=(?:mm|cm|in|inch)\b)")
_BY = re.compile(r"(?<=\d)x(?=\d)")
_EDGE = re.compile(r"\.|(?<=\d)(?=[^\W\d])")            # 288mm: 288, mm. Not m4, which is one word
_NUMBER = re.compile(r"\d+")
_SQUASH = 4   # letters a word needs to be looked for inside other words: "rail" in goRAIL


def _spread(text: str) -> str:
    """The words of a name, each after a space: " 1120 series u channel 11 hole 288 mm length "."""
    text = _BY.sub(" x ", _SIGNS.sub(" ", text.casefold()))
    return f" {' '.join(_EDGE.sub(' ', text).split())} "


def _squash(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _in_order(spread: str) -> str:
    """Sorts 3 holes before 11."""
    return _NUMBER.sub(lambda number: number[0].zfill(6), spread)


@dataclass(frozen=True, slots=True)
class Entry:
    key: str
    vendor: str
    name: str
    sku: str | None = None
    fetched: str | None = None   # when its files came, ISO time
    words: str = field(init=False, repr=False)
    solid: str = field(init=False, repr=False)      # the name without spaces, for "uchannel"
    number: str = field(init=False, repr=False)     # the part number without dashes
    order: str = field(init=False, repr=False)

    def __post_init__(self):
        put = object.__setattr__
        put(self, "words", _spread(f"{self.name} {self.sku or ''} {VENDORS[self.vendor].label}"))
        put(self, "solid", _squash(self.name))
        put(self, "number", _squash(self.sku or ""))
        put(self, "order", _in_order(self.words))


@dataclass(frozen=True, slots=True)
class _Word:
    """One word of what was typed. `phrase` is it as `Entry.words` writes it, so 8mm is " 8 mm" there."""
    phrase: str
    solid: str
    digits: bool

    def in_(self, entry: Entry) -> bool:
        if self.phrase in entry.words or (self.phrase.endswith("s") and len(self.phrase) > _SQUASH
                                          and self.phrase[:-1] in entry.words):   # channels
            return True
        if len(self.solid) < _SQUASH:
            return False
        if self.solid.isdecimal():
            return entry.number.removeprefix("rev").startswith(self.solid)
        # Not for 10mm, which is in 110mm.
        return self.solid[0].isalpha() and (self.solid in entry.solid or entry.number.startswith(self.solid))


def _words(q: str) -> list[_Word]:
    text = _BY.sub(" ", _UNIT.sub("", _SIGNS.sub(" ", q.casefold())))
    return [_Word(_spread(word).rstrip(), _squash(word), _NUMBER.search(word) is not None)
            for word in dict.fromkeys(text.split()) if word != "x"]


def search(entries: Iterable[Entry], q: str, vendor: str | None = None) -> list[Entry]:
    """The parts that match, best first: the very part number, then the numbers as typed (3 before 33), then parts
    that are here already, then whole words, then by name."""
    words = _words(q)
    if not words:
        return []
    number = _squash(q)
    wholes = [(f"{word.phrase} ", word.digits) for word in words]
    found = [entry for entry in entries
             if (vendor is None or entry.vendor == vendor) and all(word.in_(entry) for word in words)]

    def place(entry: Entry) -> tuple:
        whole = [digits for phrase, digits in wholes if phrase in entry.words]
        exact = entry.number != "" and number in (entry.number, entry.number.removeprefix("rev"))
        return not exact, -sum(whole), entry.fetched is None, -len(whole), entry.order

    return sorted(found, key=place)
