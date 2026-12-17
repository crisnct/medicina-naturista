"""Level 6's research in the sources (plan 2026-12-15-revizuire-l0-l7-constatari.md, D6).

The model of a new hypothesis saw only the first passage each fact cites. Here the level-0 texts
already in memory are searched for the passages that name two ends of one of its chains: the product
and the link term, the link term and the condition. A name is found as the validation finds it (its
words' first letters: "bronsitei" for "bronsita"); the names of only very short words ("mar") must
stand whole, or they would be found in other words ("marea"). Both ends in one sentence come first,
then in two sentences that follow each other, then one end in the section path and the other in a
sentence; a fragment that a fact of the chain already cites comes after the others.

Pure functions; no file or database is read.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from backend.ai.knowledge_facts import split_windows
from backend.ai.knowledge_l4_validation import MIN_SHORT_FORM, Names, TokenIndex, normalized
from backend.ai.knowledge_repository import Fragment
from backend.ai.knowledge_text import MIN_WORD_LETTERS

Pair = tuple[str, str]

# The passages kept per pair of ends, and per hypothesis in all.
PER_LINK = 2
PER_HYPOTHESIS = 6
# A passage longer than this (a table, a list without full stops) is not offered.
PASSAGE_CHARS = 600
# The passages a pair keeps before the best are picked (common terms name thousands of windows).
_HELD = 16

_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+")


@dataclass(frozen=True)
class Found:
    """A passage of level 0 that names both ends of a link: the fragment, the span in its text, the
    text, the section path and how it names them (0: one sentence, 1: two sentences, 2: one end in
    the section path)."""

    first: str
    second: str
    fragment: str
    start: int
    end: int
    text: str
    heading: str
    how: int

    def attributes(self) -> dict[str, object]:
        return {
            "pair": [self.first, self.second],
            "text_sha256": self.fragment,
            "span": [self.start, self.end],
            "how": self.how,
        }


class _Finder:
    """The wanted keys a normalized text names."""

    def __init__(self, keys: Iterable[str], names: Names) -> None:
        self._by_start: dict[str, list[tuple[str, tuple[str, ...], tuple[str, ...], bool]]] = (
            defaultdict(list)
        )
        for key in keys:
            for words in names.of(key):
                significant = tuple(w for w in words if len(w) >= MIN_WORD_LETTERS) or words
                if not significant:
                    continue
                whole = all(len(word) < MIN_SHORT_FORM for word in significant)
                starts = tuple(word[:MIN_SHORT_FORM] for word in significant)
                self._by_start[starts[0]].append((key, words, starts, whole))

    def found(self, text: str) -> set[str]:
        tokens = text.split()
        if not tokens:
            return set()
        present = set(tokens)
        starts = {token[:size] for token in tokens for size in (MIN_WORD_LETTERS, MIN_SHORT_FORM)}
        keys: set[str] = set()
        # The text's words, read once for all the names tried (mentions() reads it per name).
        index: TokenIndex | None = None
        for start in starts:
            for key, words, wanted, whole in self._by_start.get(start, ()):
                if key in keys or not starts.issuperset(wanted):
                    continue
                if whole:
                    significant = [w for w in words if len(w) >= MIN_WORD_LETTERS] or list(words)
                    if all(word in present for word in significant):
                        keys.add(key)
                    continue
                if index is None:
                    index = TokenIndex(text)
                if index.mentions(words):
                    keys.add(key)
        return keys


def _sentences(text: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    cursor = start
    for match in _SENTENCES.finditer(text, start, end):
        if match.start() > cursor:
            spans.append((cursor, match.start()))
        cursor = match.end()
    if end > cursor:
        spans.append((cursor, end))
    return spans


def research(
    fragments: Collection[Fragment],
    wanted: Iterable[Pair],
    names: Names,
    cited: Mapping[Pair, frozenset[str]] | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> dict[Pair, list[Found]]:
    """The best passages (at most PER_LINK) of every wanted pair of ends; `cited` holds, per pair,
    the fragments its chain's facts already cite. `progress` gets the fragments read and their
    number (never called when there is nothing to look for)."""
    pairs = set(wanted)
    partners: dict[str, set[str]] = defaultdict(set)
    for first, second in pairs:
        partners[first].add(second)
        partners[second].add(first)
    if not partners:
        return {}
    finder = _Finder(partners, names)
    cited = cited or {}
    held: dict[Pair, list[tuple[tuple[int, int, int], Found]]] = defaultdict(list)

    def keep(pair: Pair, found: Found) -> None:
        rank = (
            found.how,
            int(found.fragment in cited.get(pair, frozenset())),
            found.end - found.start,
        )
        bucket = held[pair]
        bucket.append((rank, found))
        if len(bucket) > _HELD:
            bucket.sort(key=lambda entry: entry[0])
            del bucket[PER_LINK:]

    # Many fragments share a section path: each distinct one is read once.
    titles: dict[str, set[str]] = {}
    for done, fragment in enumerate(fragments, start=1):
        if progress is not None:
            progress(done, len(fragments))
        text = fragment.text
        titled: set[str] = set()
        if fragment.heading:
            known_title = titles.get(fragment.heading)
            if known_title is None:
                known_title = titles[fragment.heading] = finder.found(normalized(fragment.heading))
            titled = known_title
        for window in split_windows(text):
            here = finder.found(normalized(text[window.start : window.end]))
            if not here:
                continue
            useful = {key for key in here if partners[key] & here or partners[key] & titled}
            if not useful:
                continue
            spans = _sentences(text, window.start, window.end)
            named = [finder.found(normalized(text[a:b])) & useful for a, b in spans]
            for index, (a, b) in enumerate(spans):
                for key in named[index]:
                    for other in partners[key]:
                        pair = (key, other) if (key, other) in pairs else (other, key)
                        if pair not in pairs:
                            continue
                        if other in named[index]:
                            how, start, end = 0, a, b
                        elif index + 1 < len(spans) and other in named[index + 1]:
                            how, start, end = 1, a, spans[index + 1][1]
                        elif other in titled:
                            how, start, end = 2, a, b
                        else:
                            continue
                        if end - start > PASSAGE_CHARS:
                            continue
                        keep(
                            pair,
                            Found(
                                pair[0],
                                pair[1],
                                fragment.text_sha256,
                                start,
                                end,
                                text[start:end].strip(),
                                fragment.heading,
                                how,
                            ),
                        )
    found: dict[Pair, list[Found]] = {}
    for pair, bucket in held.items():
        bucket.sort(key=lambda entry: entry[0])
        unique: list[Found] = []
        for _, item in bucket:
            if all((item.fragment, item.start) != (o.fragment, o.start) for o in unique):
                unique.append(item)
            if len(unique) >= PER_LINK:
                break
        found[pair] = unique
    return found


def picked(pairs: Sequence[Pair], found: Mapping[Pair, Sequence[Found]]) -> tuple[Found, ...]:
    """A hypothesis's passages: its pairs in the order of its chains, at most PER_HYPOTHESIS, one
    span once."""
    chosen: list[Found] = []
    seen: set[tuple[str, int]] = set()
    for pair in dict.fromkeys(pairs):
        for item in found.get(pair, ()):
            if (item.fragment, item.start) in seen:
                continue
            seen.add((item.fragment, item.start))
            chosen.append(item)
            if len(chosen) >= PER_HYPOTHESIS:
                return tuple(chosen)
    return tuple(chosen)
