"""Level 9 of the learning: the microorganisms a model says each bioactive substance of level 8 acts
against, with a score from 0 to 10 (plan 2026-12-18). Pure logic, no I/O but the prompt file.

Only substance names are sent, never the corpus and never a list of microorganisms, so like level 8
this level may use a cloud model. Each substance is asked once; the answer is kept raw, and only
the names that the microorganism catalog knows, exactly by name or alias, become links. Nothing
here is evidence: a score is the model's recollection of laboratory results.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from backend.ai.knowledge_text import strip_diacritics

# Bumped when the meaning of the stored output changes: the published level is then outdated.
OUTPUT_VERSION = 1
# The three lists of an answer, with the catalog kind each one holds (A8: the kind of a
# microorganism is the catalog's, the list is only where the model put it) and the label of the
# kind in the substance's row.
KINDS: Mapping[str, str] = {"bacteria": "bacterium", "fungi": "fungus", "viruses": "virus"}
# One request holds this many substances (the user's decision D6): 3-4.5 thousand output tokens.
SUBSTANCES_PER_REQUEST = 40
MIN_SCORE, MAX_SCORE = 0, 10
MAX_NAME_CHARS = 120
# The only sample a level 9 answer has: each substance is asked once (D3). The cache table keeps the
# column of level 8's two samples.
SAMPLE = 1
PROMPT_PATH = Path(__file__).with_name("prompts") / "substance_microbes_system.md"
CACHE_KIND = "microbes"


def _sha256(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


# The prompt is read directly: one file, whatever the application language.
def microbes_prompt() -> str:
    return PROMPT_PATH.read_text(encoding="utf-8").strip()


def cache_key(substance_key: str, model: str) -> str:
    return _sha256([CACHE_KIND, substance_key, _sha256(microbes_prompt()), model, SAMPLE])


# What the level was built with; the learning window compares it with the published run's. The
# catalog hash is that of the microorganism catalog (ai.knowledge_microbes.catalog_hash): a new
# alias changes which names match, so the published level is outdated, but it asks the model
# nothing, since the cached answers hold the names as written.
def prompt_sha256(catalog: str) -> str:
    return _sha256(
        [OUTPUT_VERSION, microbes_prompt(), list(KINDS), SUBSTANCES_PER_REQUEST, catalog]
    )


@dataclass(frozen=True)
class MicrobeAnswer:
    """One substance as the model answered: per list, the (name, score) pairs it gave; an empty
    list is the model's 0, "not antibacterial" (or antifungal, antiviral)."""

    bacteria: tuple[tuple[str, int], ...]
    fungi: tuple[tuple[str, int], ...]
    viruses: tuple[tuple[str, int], ...]
    # The entries of the answer that fell for want of a usable name or score (not stored: it only
    # fills the run's counters, so an answer read back from the cache has none).
    dropped: int = 0

    def named(self, field: str) -> tuple[tuple[str, int], ...]:
        found: tuple[tuple[str, int], ...] = getattr(self, field)
        return found

    def payload(self) -> dict[str, Any]:
        return {
            field: [{"name": name, "score": score} for name, score in self.named(field)] or 0
            for field in KINDS
        }


def _score(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and MIN_SCORE <= value <= MAX_SCORE:
        return value
    return None


# One list of an answer. The number 0 (or an empty list) says the substance has no such activity;
# anything else that is not a list is a broken answer. Inside a list an entry without a usable name
# or a whole score from 0 to 10 falls alone, and the rest stays (A10): a score the code invented
# would be worse than none.
def _entries(value: Any) -> tuple[tuple[tuple[str, int], ...], int]:
    if isinstance(value, list):
        found: list[tuple[str, int]] = []
        for item in value:
            name = item.get("name") if isinstance(item, dict) else None
            score = _score(item.get("score")) if isinstance(item, dict) else None
            text = " ".join(name.split()) if isinstance(name, str) else ""
            if text and len(text) <= MAX_NAME_CHARS and score is not None:
                found.append((text, score))
        return tuple(found), len(value) - len(found)
    if type(value) is int and value == 0:
        return (), 0
    raise ValueError("SUBSTANCE_MICROBES_INVALID_LIST")


# One substance of an answer, or of the cache in the same shape.
def validate_answer(raw: Any) -> MicrobeAnswer:
    if not isinstance(raw, dict):
        raise ValueError("SUBSTANCE_MICROBES_INVALID_SUBSTANCE")
    lists = {field: _entries(raw.get(field)) for field in KINDS}
    return MicrobeAnswer(
        lists["bacteria"][0],
        lists["fungi"][0],
        lists["viruses"][0],
        sum(dropped for _, dropped in lists.values()),
    )


# The valid substances of one answer, by their position in the request (from 0). The envelope is
# all-or-nothing (not JSON, or an id that was not asked or comes twice); inside a valid envelope
# only the broken substances are left out, and the caller asks them, with the missing ones, once
# more.
def parse_answers(text: str, count: int) -> dict[int, MicrobeAnswer]:
    try:
        raw = json.loads(text)
    except ValueError:
        raise ValueError("SUBSTANCE_MICROBES_INVALID_JSON") from None
    if not isinstance(raw, dict) or not isinstance(raw.get("substances"), list):
        raise ValueError("SUBSTANCE_MICROBES_INVALID_RESPONSE")
    seen: set[int] = set()
    answers: dict[int, MicrobeAnswer] = {}
    for entry in raw["substances"]:
        position = entry.get("id") if isinstance(entry, dict) else None
        if type(position) is not int or not 1 <= position <= count or position in seen:
            raise ValueError("SUBSTANCE_MICROBES_INVALID_RESPONSE")
        seen.add(position)
        try:
            answers[position - 1] = validate_answer(entry)
        except ValueError:
            continue
    return answers


# The identity of a name for the match: lower case, without diacritics, one space between words.
def normalize_name(name: str) -> str:
    return " ".join(strip_diacritics(name).casefold().split())


@dataclass(frozen=True)
class CatalogMicrobe:
    """A catalog microorganism with the names it answers to (its own and its aliases)."""

    id: int
    kind: str
    name: str
    aliases: tuple[str, ...] = ()


class MicrobeMatcher:
    """The exact match of a name to the catalog (A7): by name or alias after normalization, never
    approximate, since a near name would bind a sister species wrongly. A phage is no germ and is
    not offered; a name that two microorganisms share names none of them."""

    def __init__(self, microbes: Iterable[CatalogMicrobe]) -> None:
        found: dict[str, set[int]] = {}
        self._kinds: dict[int, str] = {}
        for microbe in microbes:
            if microbe.kind not in KINDS.values():
                continue
            self._kinds[microbe.id] = microbe.kind
            for name in (microbe.name, *microbe.aliases):
                key = normalize_name(name)
                if key:
                    found.setdefault(key, set()).add(microbe.id)
        self._ids = {key: next(iter(ids)) for key, ids in found.items() if len(ids) == 1}

    def match(self, name: str) -> int | None:
        return self._ids.get(normalize_name(name))

    def kind(self, microbe_id: int) -> str:
        return self._kinds[microbe_id]


@dataclass(frozen=True)
class SubstanceMicrobes:
    """What an answer becomes against the catalog: the links (microorganism id -> score), which
    lists the model filled, and what did not become a link."""

    effects: Mapping[int, int]
    # The fields of the answer that held at least one name (the model said the substance has that
    # activity).
    listed: frozenset[str]
    # Names the catalog does not know.
    unmatched: tuple[str, ...]
    # Links found in a list of another kind than the catalog's.
    kind_mismatches: int


# Matches an answer. A microorganism named twice (by its name and by an alias) is one link with the
# higher score (A9); its kind is the catalog's (A8), the mismatches are counted.
def resolve(answer: MicrobeAnswer, matcher: MicrobeMatcher) -> SubstanceMicrobes:
    effects: dict[int, int] = {}
    unmatched: list[str] = []
    mismatches = 0
    for field, kind in KINDS.items():
        for name, score in answer.named(field):
            microbe_id = matcher.match(name)
            if microbe_id is None:
                unmatched.append(name)
                continue
            if matcher.kind(microbe_id) != kind:
                mismatches += 1
            effects[microbe_id] = max(effects.get(microbe_id, 0), score)
    return SubstanceMicrobes(
        effects,
        frozenset(field for field in KINDS if answer.named(field)),
        tuple(unmatched),
        mismatches,
    )


# The substance line of a request, as level 8 writes it: the position in the request and the English
# name.
def request_message(names: Sequence[str]) -> str:
    return "Substances:\n" + "\n".join(
        f"id={position} | {name}" for position, name in enumerate(names, 1)
    )
