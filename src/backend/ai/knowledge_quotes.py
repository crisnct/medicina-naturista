"""Finding the model's quote in the fragment's text, exactly or ignoring case, diacritics, spacing
and punctuation (locate_quote)."""

from __future__ import annotations

import unicodedata

# A tolerant quote match needs this many letters and digits, so a short common word never matches
# (the dossiers locate their quotes so; the facts cite numbered sentences instead).
MIN_QUOTE_KEY_CHARS = 8


# Letters and digits only, lower case, without diacritics, each with its position in `text`: OCR line
# breaks, broken words ("galac-tagoge") and spacing then no longer decide whether a quote is found.
def _match_key(text: str) -> tuple[str, list[int]]:
    letters: list[str] = []
    positions: list[int] = []
    for index, character in enumerate(text):
        for part in unicodedata.normalize("NFKD", character):
            if unicodedata.combining(part):
                continue
            for folded in part.casefold():
                if folded.isalnum():
                    letters.append(folded)
                    positions.append(index)
    return "".join(letters), positions


# Where the model's quote is in `text`: (start, end, "exact" | "tolerant"), or None when it is not
# there even after ignoring case, diacritics, spacing and punctuation.
def locate_quote(text: str, quote: str) -> tuple[int, int, str] | None:
    stripped = quote.strip()
    if not stripped:
        return None
    position = text.find(stripped)
    if position >= 0:
        return position, position + len(stripped), "exact"
    wanted, _ = _match_key(stripped)
    if len(wanted) < MIN_QUOTE_KEY_CHARS:
        return None
    haystack, positions = _match_key(text)
    found = haystack.find(wanted)
    if found < 0:
        return None
    return positions[found], positions[found + len(wanted) - 1] + 1, "tolerant"
