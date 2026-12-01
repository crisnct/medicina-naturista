"""Whole-fragment batches and lossless exact deduplication for one report worker."""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from backend.ai.report_validation import SECTIONS, Recommendation, ValidatedReport
from backend.core.contracts import Evidence

REPORT_GENERATION_WORKERS: Final = 1


# Best score first, a batch takes fragments while `fits` accepts it. A fragment that does not
# fit alone is still sent whole, in a batch of its own; providers enforce the real context.
def partition_evidence(evidence: Evidence, fits: Callable[[Evidence], bool]) -> list[Evidence]:
    batches: list[Evidence] = []
    current: Evidence = {}
    for token in sorted(
        evidence, key=lambda key: evidence[key].get("score", float("-inf")), reverse=True
    ):
        item = evidence[token]
        candidate = {**current, token: item}
        if current and not fits(candidate):
            batches.append(current)
            candidate = {token: item}
        current = candidate
        if len(current) == 1 and not fits(current):
            batches.append(current)
            current = {}
    if current:
        batches.append(current)
    return batches


# The report's derived knowledge (its dossiers' text, plan 8.1) in parts of at most `limit`
# characters, cut between lines; a line longer than the limit is cut inside. An empty text has no
# part.
def split_text(text: str, limit: int) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.strip().splitlines():
        for start in range(0, max(len(line), 1), limit):
            piece = line[start : start + limit]
            if current and size + 1 + len(piece) > limit:
                parts.append("\n".join(current))
                current, size = [], 0
            size += len(piece) + (1 if current else 0)
            current.append(piece)
    if current:
        parts.append("\n".join(current))
    return [part.strip() for part in parts if part.strip()]


# Like partition_evidence, but every batch also carries one part of the knowledge: the first batch
# the first part, the next the next one, round the parts again when the fragments outlast them.
# `fits` judges a batch together with its part (every limit), `fits_context` only whether its
# request fits the model's context. A fragment that fits no batch goes alone, with its part while
# the context holds both, else without one (""); with fewer batches than parts, the last parts are
# not sent.
def partition_with_knowledge(
    evidence: Evidence,
    parts: list[str],
    fits: Callable[[Evidence, str], bool],
    fits_context: Callable[[Evidence, str], bool],
) -> list[tuple[Evidence, str]]:
    if not parts:
        return [
            (batch, "") for batch in partition_evidence(evidence, lambda batch: fits(batch, ""))
        ]
    batches: list[tuple[Evidence, str]] = []
    current: Evidence = {}
    for token in sorted(
        evidence, key=lambda key: evidence[key].get("score", float("-inf")), reverse=True
    ):
        part = parts[len(batches) % len(parts)]
        candidate = {**current, token: evidence[token]}
        if current and not fits(candidate, part):
            batches.append((current, part))
            part = parts[len(batches) % len(parts)]
            candidate = {token: evidence[token]}
        current = candidate
        if len(current) == 1 and not fits(current, part):
            batches.append((current, part if fits_context(current, part) else ""))
            current = {}
    if current:
        batches.append((current, parts[len(batches) % len(parts)]))
    return batches


# The fragment text one batch carries, as the panel counts it ("charactersCount").
def evidence_chars(evidence: Evidence) -> int:
    return sum(len(item.get("text", "")) for item in evidence.values())


# Text equality is deliberate: differing doses and warnings must never be merged away.
def combine_reports(reports: list[ValidatedReport]) -> ValidatedReport:
    result = ValidatedReport(
        sections={key: [] for key in SECTIONS}, partial=False, validationWarnings=[]
    )
    for section in SECTIONS:
        by_text: dict[str, Recommendation] = {}
        food_lists: dict[str, dict[str, None]] = {}
        for report in reports:
            for item in report.sections[section]:
                key = item.text
                text = item.text
                if section == "nutritie" and item.text.startswith(
                    ("[RECOMANDAT]: ", "[NERECOMANDAT]: ", "[INTERZIS]: ")
                ):
                    prefix, foods = item.text.split(": ", 1)
                    values = food_lists.setdefault(prefix, {})
                    values.update(
                        dict.fromkeys(food.strip() for food in foods.split(",") if food.strip())
                    )
                    key = prefix
                    text = f"{prefix}: {', '.join(values)}"
                previous = by_text.get(key)
                if previous is None:
                    by_text[key] = Recommendation(text=text, evidence_ids=list(item.evidence_ids))
                else:
                    previous.text = text
                    previous.evidence_ids = list(
                        dict.fromkeys([*previous.evidence_ids, *item.evidence_ids])
                    )
        result.sections[section] = list(by_text.values())
    return result
