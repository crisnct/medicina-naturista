"""Which way a Romanian statement says a cause goes (level 3 consolidation), without a model.

The extraction sometimes fills a `causes` claim the wrong way round: "Insuficienta hepatica poate
produce dementa" stored as dementa -> insuficienta hepatica. The statement is right, so it decides.
Only a statement with exactly one cause verb is judged, with one end named on each side of it: the
grammatical subject causes with an active verb ("produce", "a cauzat"), is caused with a passive one
("este cauzata de", "se datoreaza"). Read on run 131: of the 195 claims it found turned around, three
were not; the checks below for a denial, a relative clause and a person with the condition answer
the wrong ones.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from backend.ai.herb_index_catalog import normalize_herb_name

_PARTICIPLE = r"(?:cauzat|provocat|produs|determinat|declansat|generat|agravat|favorizat)"
_VERB = (
    r"(?:produce|produc|provoaca|provoca|cauzeaza|determina|declanseaza|declansa|genereaza|genera"
    r"|agraveaza|agrava|favorizeaza|favoriza)"
)
# "cauza" is the verb after "poate" and the like, and the noun only with what it is the cause of
# ("cauza principala a sinuzitei"), never in "din aceasta cauza" or "are drept cauza".
_ACTIVE = re.compile(
    rf"\b(?:{_VERB}(?: (?:si|sau) {_VERB})?"
    r"|(?:poate|pot|putea|va|vor) cauza"
    r"|(?<!din )(?<!aceasta )(?<!drept )(?<!ca )cauza (?:\w+ )?(?:a|ale|pentru|unei|unui)"
    r"|(?:duce|duc|conduce|conduc|contribuie|contribui) (?:\w+ )?la"
    rf"|(?:a|au) (?:\w+ )?{_PARTICIPLE})\b"
)
# "produse" is a verb only after "sunt" and the like: "produse de lactate" are products.
_PASSIVE = re.compile(
    r"\b(?<!\ba )(?<!\bau )"
    r"(?:(?:cauzat|provocat|determinat|declansat|generat|agravat|favorizat)[aei]?|produs[ai]?"
    r"|(?<=sunt )produse|(?<=fi )produse|(?<=fost )produse|(?<=adesea )produse)"
    r" (?:\w+ ){0,2}?(?:de|din)\b"
    r"|\b(?:se datoreaza|datorita|datorat[aei]?|din cauza)\b"
)
# The verb of "X, care poate fi cauzata de Y, produce Z" speaks of X alone.
_RELATIVE = re.compile(r"\bcare (?:\w+ ){0,3}$")
_DENIED = re.compile(r"\bnu (?:\w+ ){0,2}$")
# "durerile la un copil cu hemofilie": the pain is what the verb speaks of, not the haemophilia.
_HAS_CONDITION = re.compile(r"\b(?:cu|\w*purtator\w*(?: \w+)? (?:de|ai|al))\s$")
# A name's word is found by its first letters in the text's words ("gutei" for "guta").
_PREFIX_LETTERS = 5
_MIN_WORD_LETTERS = 3


def _same_word(word: str, token: str) -> bool:
    return token.startswith(word[:_PREFIX_LETTERS])


# Where the name's first word stands in the normalized text, when all its words are there.
def _positions(name: str, text: str) -> list[int]:
    words = [word for word in normalize_herb_name(name).split() if len(word) >= _MIN_WORD_LETTERS]
    tokens = [(match.start(), match.group()) for match in re.finditer(r"\S+", text)]
    if not words or not all(any(_same_word(word, token) for _, token in tokens) for word in words):
        return []
    return [start for start, token in tokens if _same_word(words[0], token)]


def words_cause(text: str) -> bool:
    """Whether the text words a cause at all ("cataplasma pentru entorse" does not)."""
    normalized = normalize_herb_name(text)
    return _ACTIVE.search(normalized) is not None or _PASSIVE.search(normalized) is not None


def states_opposite(statement: str, subject: Iterable[str], obj: Iterable[str]) -> bool:
    """Whether the statement clearly says that `obj` causes `subject`, each given by its names (the
    claim's own and the catalog's: "senilitate" is stored, the statement says "dementa"); False when
    it says the claim's own direction or when it cannot be told."""
    text = normalize_herb_name(statement)
    found = [(match, True) for match in _ACTIVE.finditer(text)]
    found += [(match, False) for match in _PASSIVE.finditer(text)]
    if len(found) != 1:
        return False
    verb, active = found[0]
    before = text[: verb.start()]
    if _DENIED.search(before) or (not active and _RELATIVE.search(before)):
        return False
    subjects = [at for name in subject for at in _positions(name, text)]
    objects = [at for name in obj for at in _positions(name, text)]
    if not subjects or not objects:
        return False
    subject_first = min(subjects) < verb.start() and max(objects) >= verb.end()
    object_first = min(objects) < verb.start() and max(subjects) >= verb.end()
    if subject_first == object_first:
        return False
    first = min(subjects) if subject_first else min(objects)
    if _HAS_CONDITION.search(text[:first]):
        return False
    return object_first if active else subject_first
