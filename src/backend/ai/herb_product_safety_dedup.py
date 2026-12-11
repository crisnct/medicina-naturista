"""Merge bilingual stage answers into one list per product, once, without exact duplicates."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from backend.ai.herb_product_safety import SEVERITY, BilingualMessage, BilingualResult


@dataclass(frozen=True)
class Candidate:
    rank: int  # source priority: earlier stages win between sources
    position: int
    message: BilingualMessage


# The deterministic merge. Messages that only say the same thing in other words all stay: a local
# model that grouped them also removed different risks (plan 2026-12-11, calitate 4).
@dataclass(frozen=True)
class ExactMerge:
    candidates: tuple[Candidate, ...]
    removed: int
    complete: bool

    def result(self, herb_id: int) -> BilingualResult:
        return BilingualResult(
            herb_id,
            "complete" if self.complete else "uncertain",
            tuple(
                item.message
                for item in sorted(self.candidates, key=lambda item: (item.rank, item.position))
            ),
        )


# Lower case, no diacritics, punctuation as single spaces.
def normalize(text: str) -> str:
    stripped = "".join(
        char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char)
    )
    return " ".join(re.sub(r"[^0-9a-z]+", " ", stripped.casefold()).split())


# Within one source the more severe type survives; between sources the higher-priority one does,
# without changing its type.
def _replaces(new: Candidate, old: Candidate) -> bool:
    return (
        new.rank == old.rank
        and SEVERITY[new.message.message_type] < SEVERITY[old.message.message_type]
    )


# An exact pair, or either text alone, counts as the same message so that the Romanian and the
# English lists stay injective after projection.
def _exact_match(kept: Sequence[Candidate], new: Candidate) -> int | None:
    ro, en = normalize(new.message.problem_ro), normalize(new.message.problem_en)
    for index, old in enumerate(kept):
        if normalize(old.message.problem_ro) == ro or normalize(old.message.problem_en) == en:
            return index
    return None


# Answers arrive in source priority order, best first; the status is complete only if every stage
# said complete.
def exact_merge(answers: Sequence[BilingualResult]) -> ExactMerge:
    kept: list[Candidate] = []
    removed = 0
    for rank, answer in enumerate(answers):
        for position, message in enumerate(answer.messages):
            candidate = Candidate(rank, position, message)
            index = _exact_match(kept, candidate)
            if index is None:
                kept.append(candidate)
                continue
            removed += 1
            if _replaces(candidate, kept[index]):
                kept[index] = candidate
    return ExactMerge(tuple(kept), removed, all(answer.status == "complete" for answer in answers))
