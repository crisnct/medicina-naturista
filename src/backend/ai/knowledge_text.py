"""Romanian word normalization for the levels built from the corpus, defined once (plan C9):
diacritics, word roots, the forms a catalog name may take in a text, finding a name's words by their first letters, and the
hashes of the model caches."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence


def strip_diacritics(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return unicodedata.normalize(
        "NFC", "".join(char for char in decomposed if not unicodedata.combining(char))
    )


# Text compared regardless of case and spacing; `fold_name` also regardless of diacritics.
def fold_spaces(text: str) -> str:
    return " ".join(text.casefold().split())


def fold_name(text: str) -> str:
    return fold_spaces(strip_diacritics(text))


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# The Merkle key of one request: the exact message (facts and fragments included), the prompt and
# the model. An unchanged input is answered from the cache.
def request_key(message: str, prompt_sha: str, model: str) -> str:
    return sha256_text(json.dumps([message, prompt_sha, model], ensure_ascii=False))


# Romanian gender and number endings, longest first, cut from a word that keeps 4 letters without
# them; the feminine and plural of "-or" and "-os" go back to them ("tonica" = "tonic",
# "antiinflamatoare" = "antiinflamator").
_ROOT_SWAPS = (
    ("oarele", "or"),
    ("oare", "or"),
    ("orie", "or"),
    ("oasele", "os"),
    ("oase", "os"),
    ("oasa", "os"),
)
# The "-ie" nouns lose the whole ending in every form, so "infectie", "infectia", "infectiei",
# "infectii", "infectiile" and "infectiilor" share "infect" (plan P11).
_ROOT_ENDINGS = (
    "iilor",
    "ilor",
    "elor",
    "ului",
    "iile",
    "ile",
    "ele",
    "lor",
    "iei",
    "ul",
    "ii",
    "ie",
    "ia",
    "ei",
    "le",
    "a",
    "e",
    "i",
)
ROOT_LETTERS = 4
# Words that only announce a property: "efect laxativ" is "laxativ".
_ROOT_HEADS = frozenset(
    {"actiune", "actiuni", "activitate", "efect", "efecte", "proprietate", "proprietati"}
)


# The name's words cut to their roots and joined, so spaces, hyphens, gender and number do not
# tell two names apart.
def root_key(name: str) -> str:
    words = name.replace("-", " ").split()
    if len(words) > 1 and words[0] in _ROOT_HEADS:
        words = words[1:]
    roots = []
    for word in words:
        for ending, back in _ROOT_SWAPS:
            if word.endswith(ending) and len(word) - len(ending) >= ROOT_LETTERS - len(back):
                word = word[: -len(ending)] + back
                break
        else:
            for ending in _ROOT_ENDINGS:
                if word.endswith(ending) and len(word) - len(ending) >= ROOT_LETTERS:
                    word = word[: -len(ending)]
                    break
        roots.append(word)
    return "".join(roots)


# Romanian definite-article and plural endings a name may carry and the catalog's does not
# ("ardeiul iute" -> "ardei iute"), each with the shortest stem it may leave.
_RO_ENDINGS: tuple[tuple[str, int], ...] = (
    ("ile", 3),
    ("ul", 3),
    ("le", 3),
    ("ua", 4),
    ("ii", 4),
    ("a", 4),
)


# Words left as written: "parul" is mostly the hair, "par" the pear.
_KEPT_ENDINGS = frozenset({"parul"})


def ro_forms(word: str) -> set[str]:
    forms = {word}
    if word in _KEPT_ENDINGS:
        return forms
    for ending, shortest in _RO_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= shortest:
            forms.add(word[: -len(ending)])
    # "ardeii" is "ardei" with the article, not "arde".
    if word.endswith("ii") and len(word) > 4:
        forms.add(word[:-1])
    return forms


# A name's word is found by its first letters in the text's words (inflection: "gutei" for "guta");
# shorter words of a name ("de", "la") are ignored.
PREFIX_LETTERS = 5
MIN_WORD_LETTERS = 3
# What is left of a name after its direction stands in the genitive ("tensiunii arteriale"), whose
# ending the word roots do not always cut: the first letters of its words.
START_LETTERS = 6


def word_starts(name: str) -> tuple[str, ...]:
    return tuple(word[:START_LETTERS] for word in name.split())


def same_word(word: str, token: str) -> bool:
    return token.startswith(word[:PREFIX_LETTERS])


def mentions(words: Sequence[str], text: str) -> list[int]:
    """Where the name's first word stands in the normalized text, when all its significant words
    are there (a name of only short words: all of them)."""
    wanted = [word for word in words if len(word) >= MIN_WORD_LETTERS] or list(words)
    tokens = [(match.start(), match.group()) for match in re.finditer(r"\S+", text)]
    if not wanted or not all(any(same_word(word, token) for _, token in tokens) for word in wanted):
        return []
    return [start for start, token in tokens if same_word(wanted[0], token)]


# Whether a word of a name stands in the text in some inflection: the same first max(4, length - 3)
# letters ("musetel" in "musetelului", "parodontala" in "parodontoza"); a word of fewer than 4
# letters only as itself.
def inflected_word(name_word: str, text_word: str) -> bool:
    if len(name_word) < 4:
        return name_word == text_word
    size = max(4, len(name_word) - 3)
    return text_word[:size] == name_word[:size] and len(text_word) >= size


# Whether two words are one word and its longer form ("astragal", "astragalus"): equal, or the
# shorter one, of 5 letters or more, starts the longer one with at most 3 letters left.
def longer_form(first: str, second: str) -> bool:
    short, long = sorted((first, second), key=len)
    return short == long or (
        len(short) >= 5 and long.startswith(short) and len(long) - len(short) <= 3
    )
