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
            for finding in found.findings if found else ():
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


def study_verdict_label(finding: StudyFinding) -> str:
    if finding.support_percent is None:
        label = tr("report.study_unjudged")
    elif not finding.relevant:
        label = tr("report.study_irrelevant")
    else:
        label = tr("report.study_support", percent=finding.support_percent)
        if finding.from_abstract:
            label += f" {tr('report.study_from_abstract')}"
    return label


# What a study found about a product; empty unless the study is about it.
def study_summary(finding: StudyFinding) -> str:
    return finding.summary if finding.relevant and finding.support_percent is not None else ""
