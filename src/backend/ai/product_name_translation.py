"""Product names are written in the target language before a model translates a text (plan
2026-12-11, section 3.1): the model never translates a product name.

Each catalog name of the source language is replaced by the product's name in the target language
and its Latin name (`sunatoare` -> `St John's wort (Hypericum perforatum)`); after the translation
the code checks that every product written is still there. A lost name is retried on a ladder:
substitution, then the lost names hidden as `[[n]]`, then every name hidden. A name shared by several
products and a name of three letters or fewer are left to the model, unless the catalog says which
product such a name means (`herb_translation_chosen_products`). Only products are replaced, never
medical conditions.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from backend.ai.conditions import _normalize
from backend.ai.herbs import Herb, HerbCatalog
from backend.core.language import language_scope

Language = Literal["ro", "en"]
Step = Literal["substitute", "mask_lost", "mask_all"]
STEPS: tuple[Step, ...] = ("substitute", "mask_lost", "mask_all")

_WORD = re.compile(r"[^\W_]+", re.UNICODE)
# Romanian case endings of an inflected name (`sunatoarei`): the name is written as "de <name>".
_GENITIVE = re.compile(r"(?:ului|lui|ei|ii|lor)$")
# A parenthesis that already holds a binomial right after the name.
_LATIN_AFTER = re.compile(r"\s*\(\s*[A-Z][a-z]+ [a-z]")
# How far from the name its own Latin name counts as "next to it".
_NEAR_CHARS = 12
_SHORT_NAME_CHARS = 3


@dataclass(frozen=True)
class Replacement:
    start: int
    end: int
    name: str  # the catalog key matched in the source
    owners: frozenset[int]
    written: str
    # The target-language name inside `written`; empty when only the Latin name is written.
    local: str
    genitive: bool


# What a translation attempt gave: the translation and the step that was accepted, or None when
# every step lost a name or the model refused the text.
@dataclass(frozen=True)
class Outcome:
    text: str | None
    step: Step | None
    replaced: int


class ProductNames:
    # `skip`: normalized names that are never replaced, because the same word means another thing in
    # the text ("clove", "lime"); the model is left to translate them.
    # `chosen`: for a name several products share, or a short one, the product that is written, by
    # its Latin name (its Romanian main name when it has none); a name that is not in it is left
    # to the model.
    def __init__(
        self,
        herbs: Sequence[Herb],
        source: Language,
        skip: frozenset[str] = frozenset(),
        chosen: Mapping[str, str] | None = None,
    ) -> None:
        self.source: Language = source
        self.target: Language = "en" if source == "ro" else "ro"
        items = list(herbs)
        with language_scope(source):
            self._source = HerbCatalog(items)
        with language_scope(self.target):
            self._target = HerbCatalog(items)
        # The names that may be replaced: in the source language, plus Latin when translating
        # into Romanian (an English text names species in Latin too).
        romanian: set[str] = set()
        english: set[str] = set()
        self._latin: set[str] = set()
        for herb in items:
            romanian.update(_normalize(name) for name in (herb.ro, *herb.ro_regional) if name)
            english.update(_normalize(name) for name in (herb.en, *herb.en_alt) if name)
            self._latin.update(
                _normalize(name) for name in (herb.latin, *herb.latin_synonyms) if name
            )
        self._names = (romanian - self._latin if source == "ro" else english | self._latin) - skip
        self._chosen = {
            _normalize(name): _normalize(product) for name, product in (chosen or {}).items()
        }
        # What proves a product in a translation: never a name of the source language alone (an
        # untouched link or code span may still hold it).
        self._proof = (english if source == "ro" else romanian) | self._latin
        self._lock = threading.Lock()
        self.replaced = 0
        self.lost = 0
        self.steps: Counter[str] = Counter()
        self.left: Counter[tuple[str, str]] = Counter()

    # The target form of a product: its target-language name and its Latin name, each only when
    # the catalog has it. Returns ("", False) when the catalog has neither.
    def _written(self, herb: Herb, with_latin: bool) -> tuple[str, str]:
        local = herb.en if self.target == "en" else herb.ro
        latin = herb.latin[:1].upper() + herb.latin[1:] if herb.latin else ""
        if local and latin and _normalize(local) == _normalize(latin):
            local = ""
        if local and latin and with_latin:
            return f"{local} ({latin})", local
        if local:
            return local, local
        return latin, ""

    @staticmethod
    def _latin_near(text: str, start: int, end: int, herb: Herb) -> bool:
        if _LATIN_AFTER.match(text, end):
            return True
        latin = _normalize(herb.latin)
        if not latin:
            return False
        size = len(herb.latin) + _NEAR_CHARS
        before = _normalize(text[max(0, start - size) : start])
        after = _normalize(text[end : end + size])
        return before.endswith(latin) or after.startswith(latin)

    # Every replaceable product name of `text`, in order. `[[n]]` placeholders of the caller's
    # protected spans hold digits only, so no name is ever found inside one.
    def find(self, text: str) -> tuple[list[Replacement], list[tuple[str, str]]]:
        tokens = list(_WORD.finditer(text))
        words = ["".join(_WORD.findall(_normalize(token.group()))) for token in tokens]
        found: list[Replacement] = []
        left: list[tuple[str, str]] = []
        for position, length, matched in self._source.name_matches(words):
            keys = [name for name in matched if name in self._names]
            if not keys:
                continue
            name = keys[0]
            start, end = tokens[position].start(), tokens[position + length - 1].end()
            owners = {herb.id: herb for key in keys for herb in self._source.carriers(key)}
            product = self._chosen.get(name)
            if product is not None:
                owners = {
                    herb_id: herb
                    for herb_id, herb in owners.items()
                    if _normalize(herb.latin or herb.ro) == product
                }
            elif " " not in name and len(name) <= _SHORT_NAME_CHARS:
                left.append((name, "short_name"))
                continue
            if len(owners) != 1:
                left.append((name, "several_products"))
                continue
            herb = next(iter(owners.values()))
            # A Latin name that is already the translation of the name before it stays.
            if name in self._latin and found and herb.id in found[-1].owners:
                if not text[found[-1].end : start].strip(" ("):
                    continue
            near = self._latin_near(text, start, end, herb)
            written, local = self._written(herb, with_latin=not near)
            if not written or (near and not local):
                left.append((name, "no_target_name"))
                continue
            last = words[position + length - 1]
            genitive = (
                self.source == "ro"
                and bool(_GENITIVE.search(last))
                and last != name.split()[-1]
                and not _normalize(text[:start]).endswith(" de")
            )
            found.append(Replacement(start, end, name, frozenset(owners), written, local, genitive))
        return found, left

    # The text with every name written in the target language; the names in `hidden` (None: all)
    # become `[[n]]`, numbered after the caller's own placeholders, with their value returned.
    @staticmethod
    def apply(
        text: str,
        replacements: Sequence[Replacement],
        hidden: frozenset[str] | None = frozenset(),
        offset: int = 0,
    ) -> tuple[str, list[str]]:
        pieces: list[str] = []
        values: list[str] = []
        cursor = 0
        for item in replacements:
            written = item.written
            if hidden is None or item.name in hidden:
                written = f"[[{offset + len(values)}]]"
                values.append(item.written)
            if item.genitive:
                written = f"de {written}"
            pieces.append(text[cursor : item.start] + written)
            cursor = item.end
        return "".join(pieces) + text[cursor:], values

    # A Romanian name is written without diacritics, as in the catalog; the model may add them
    # back, so every such occurrence is returned to the catalog's form.
    @staticmethod
    def _catalog_form(answer: str, replacements: Sequence[Replacement]) -> str:
        for name in sorted({item.local for item in replacements if item.local}, key=len)[::-1]:
            wanted = _normalize(name).split()
            tokens = list(_WORD.finditer(answer))
            words = ["".join(_WORD.findall(_normalize(token.group()))) for token in tokens]
            for position in range(len(tokens) - len(wanted), -1, -1):
                if words[position : position + len(wanted)] != wanted:
                    continue
                start = tokens[position].start()
                end = tokens[position + len(wanted) - 1].end()
                written = name[:1].upper() + name[1:] if answer[start].isupper() else name
                answer = answer[:start] + written + answer[end:]
        return answer

    # The names whose product the translation no longer names.
    def missing(self, answer: str, replacements: Sequence[Replacement]) -> frozenset[str]:
        words = _normalize(answer).split()
        anywhere: set[int] = set()
        local: set[int] = set()
        for _position, _length, matched in self._target.name_matches(words):
            for name in matched:
                if name not in self._proof:
                    continue
                ids = {herb.id for herb in self._target.carriers(name)}
                anywhere |= ids
                if name not in self._latin:
                    local |= ids
        # A Latin name alone proves a species in English; in Romanian the Romanian name written
        # must still be there.
        required = local if self.target == "ro" else anywhere
        return frozenset(
            item.name
            for item in replacements
            if not item.owners & (required if item.local else anywhere)
        )

    # Translate one text with the ladder. `send` gets the text to translate and the values of the
    # names hidden in it (placeholders from `offset` on) and returns the translation with every
    # placeholder put back, or None when the model refused it.
    def translate(
        self,
        text: str,
        send: Callable[[str, list[str]], str | None],
        *,
        offset: int = 0,
    ) -> Outcome:
        replacements, left = self.find(text)
        with self._lock:
            self.left.update(left)
            self.replaced += len(replacements)
        if not replacements:
            answer = send(text, [])
            return Outcome(answer, None, 0)
        hidden: frozenset[str] | None = frozenset()
        for step in STEPS:
            if step == "mask_all":
                hidden = None
            sent, values = self.apply(text, replacements, hidden, offset)
            answer = send(sent, values)
            lost = (
                frozenset(item.name for item in replacements)
                if answer is None
                else self.missing(answer, replacements)
            )
            if not lost:
                assert answer is not None
                if self.target == "ro":
                    answer = self._catalog_form(answer, replacements)
                with self._lock:
                    self.steps[step] += 1
                return Outcome(answer, step, len(replacements))
            hidden = lost if hidden is None else hidden | lost
        with self._lock:
            self.steps["failed"] += 1
            self.lost += len(replacements)
        return Outcome(None, None, len(replacements))

    # What a run left to the model and which step each text needed; catalog names only, never
    # text of the translated document.
    def report(self) -> dict[str, object]:
        with self._lock:
            return {
                "names_replaced": self.replaced,
                "names_lost": self.lost,
                "texts_by_step": dict(self.steps),
                "names_left_to_the_model": sorted(
                    ((name, reason, count) for (name, reason), count in self.left.items()),
                    key=lambda item: (-item[2], item[0]),
                ),
            }
