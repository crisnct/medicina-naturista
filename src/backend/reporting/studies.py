"""The study check as the PDF and the chat show it: under a validated product only a line naming
the studies that support it, and every detail in the bibliography, beside the study's link."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.core.contracts import (
    RecommendationStudies,
    StudyArticle,
    StudyFinding,
    StudyReport,
)
from backend.core.texts import tr
from backend.reporting.recommendations import SAFETY_SOURCE_SECTIONS, split_recommendation


# One article of the bibliography, with what it says about each product that cites it.
@dataclass(frozen=True)
class StudyReference:
    article: StudyArticle
    verdicts: tuple[tuple[str, StudyFinding], ...]


def item_studies(
    studies: StudyReport | None, section: str, item: Mapping[str, Any]
) -> RecommendationStudies | None:
    return studies.for_item(section, item["text"]) if studies is not None else None


# Only the studies a "validated by" line names are listed, each with the products it supports.
# Articles continue the numbering of the internal sources, in the order the report shows their
# recommendations. An article cited by several is listed once; the same verdict for a product in
# both uses is written once.
def study_reference_index(
    sections: Mapping[str, Sequence[Mapping[str, Any]]],
    studies: StudyReport | None,
    first_number: int,
) -> tuple[dict[str, int], list[StudyReference]]:
    numbers: dict[str, int] = {}
    articles: list[StudyArticle] = []
    verdicts: list[dict[tuple[str, int | None, str], tuple[str, StudyFinding]]] = []
    for section in SAFETY_SOURCE_SECTIONS:
        for item in sections.get(section) or []:
            found = item_studies(studies, section, item)
            # A label the model wrote as a quotation keeps no ">" in the bibliography.
            product = split_recommendation(item["text"])[0].lstrip("> ")
            for finding in supporting_findings(found):
                article_id = finding.article.key
                if article_id not in numbers:
                    numbers[article_id] = first_number + len(articles)
                    articles.append(finding.article)
                    verdicts.append({})
                key = (product, finding.support_percent, finding.summary)
                verdicts[numbers[article_id] - first_number].setdefault(key, (product, finding))
    return numbers, [
        StudyReference(article, tuple(entries.values()))
        for article, entries in zip(articles, verdicts, strict=True)
    ]


# The findings of the studies that validate a recommendation.
def supporting_findings(found: RecommendationStudies | None) -> list[StudyFinding]:
    if not found:
        return []
    return [finding for finding in found.findings if finding.article.key in found.supporting]


# The bibliography numbers of the studies that validate a recommendation.
def supporting_numbers(
    found: RecommendationStudies | None, numbers: Mapping[str, int]
) -> list[int]:
    return sorted(numbers[article_id] for article_id in found.supporting) if found else []


def study_label(article: StudyArticle) -> str:
    """Title, authors, journal and year of a bibliography entry."""
    published = ", ".join(part for part in (article.journal, article.year) if part)
    parts = (article.title, article.authors, published)
    return " ".join(f"{part.rstrip('.')}." for part in parts if part)


# What an EMA document's verdict rests on.
def _ema_mark(finding: StudyFinding) -> str:
    if finding.article.ema_id.startswith("human/"):
        return tr("report.study_ema_medicine")
    if finding.use == "well_established":
        return tr("report.study_ema_well_established")
    return tr("report.study_ema_traditional")


# The report's findings are all relevant ones, each with its percentage.
def study_verdict_label(finding: StudyFinding) -> str:
    label = tr("report.study_support", percent=finding.support_percent)
    if finding.article.ema_id:
        label += f" {_ema_mark(finding)}"
    elif finding.article.from_registry:
        label += f" {tr('report.study_from_registry')}"
    elif finding.from_abstract:
        label += f" {tr('report.study_from_abstract')}"
    return label
