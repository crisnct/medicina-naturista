"""The page of all the articles of a pair (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md, D5): the
three sources are asked at the click, each for its most relevant results with their titles, and nothing is
cached or stored. The administrator's alone, like the chat lines that link to it.

Only the substance's English name and the microorganism's or condition's names leave the machine, as in
the evidence phase.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Literal, TypedDict

from backend.ai.knowledge_microbes import GERM_KINDS
from backend.ai.pair_evidence import LABELS, LISTED_RESULTS, SOURCES, Search, article_url, searches
from backend.ai.pair_evidence_search import EvidenceSources, SourceError
from backend.ai.substance_microbe_repository import active_run
from backend.ai.substance_microbe_view import read_transaction
from backend.config import Settings
from backend.core.errors import ApplicationError
from backend.core.texts import tr


class PairArticle(TypedDict):
    id: str
    title: str
    url: str


class PairSourceArticles(TypedDict):
    source: str
    label: str
    # How many results the source finds in all, and how many of them are listed.
    total: int
    listed: int
    # ok, unavailable (the source did not answer) or disabled (the settings leave it off).
    status: Literal["ok", "unavailable", "disabled"]
    articles: list[PairArticle]


class PairArticles(TypedDict):
    substance: str
    subject: str
    sources: list[PairSourceArticles]


def _unknown() -> ApplicationError:
    return ApplicationError("INVALID_REQUEST", tr("errors.request_invalid"), 404)


# The substance's names and the subject's (names, aliases) of one pair of the published microbes run;
# not found when the run, the substance or the subject is none.
def _names(
    kind: str, target_id: int, substance_key: str, language: str
) -> tuple[str, str, str, str, list[str]]:
    with read_transaction() as connection:
        run_id = active_run(connection)
        row = (
            connection.execute(
                "SELECT name_en, name_ro FROM substance_microbe_subjects "
                "WHERE run_id = %s AND substance_key = %s",
                (run_id, substance_key),
            ).fetchone()
            if run_id is not None
            else None
        )
        if row is None:
            raise _unknown()
        if kind == "microorganism":
            found = connection.execute(
                "SELECT name FROM microorganisms WHERE id = %s AND kind = ANY(%s)",
                (target_id, list(GERM_KINDS)),
            ).fetchone()
            aliases = connection.execute(
                "SELECT name FROM microorganism_aliases WHERE microorganism_id = %s", (target_id,)
            ).fetchall()
            if found is None:
                raise _unknown()
            subject = search_subject = str(found[0])
            alias_names = [str(alias) for (alias,) in aliases]
        else:
            found = connection.execute(
                "SELECT c.name, c.en FROM medical_conditions c "
                "JOIN condition_formula_targets t ON t.condition_id = c.id WHERE c.id = %s",
                (target_id,),
            ).fetchone()
            if found is None:
                raise _unknown()
            # The searches go by the English name, as in the evidence phase.
            subject, search_subject, alias_names = (
                str(found[0 if language == "ro" else 1]),
                str(found[1]),
                [],
            )
    name_en, name_ro = str(row[0]), str(row[1])
    return name_en, name_ro or name_en, subject, search_subject, alias_names


def _list(sources: EvidenceSources, search: Search) -> PairSourceArticles:
    label = LABELS[search.source]
    try:
        total, items = sources.find(search, LISTED_RESULTS, lambda: None, titles=True)
    except SourceError:
        return {
            "source": search.source,
            "label": label,
            "total": 0,
            "listed": 0,
            "status": "unavailable",
            "articles": [],
        }
    articles: list[PairArticle] = []
    for identifier, title in items:
        url = article_url(search.source, identifier)
        if url is not None:
            articles.append({"id": identifier, "title": title or identifier, "url": url})
    return {
        "source": search.source,
        "label": label,
        "total": total,
        "listed": len(articles),
        "status": "ok",
        "articles": articles,
    }


# All the articles the sources find for a pair of a published substance and a catalog microorganism
# (`kind` "microorganism") or target condition (`kind` "condition"), each source's first
# `LISTED_RESULTS`, most relevant first.
def pair_articles(
    settings: Settings,
    kind: Literal["microorganism", "condition"],
    target_id: int,
    substance_key: str,
    language: str,
) -> PairArticles:
    name_en, substance, subject, search_subject, aliases = _names(
        kind, target_id, substance_key, language
    )
    sources = EvidenceSources(settings)
    try:
        wanted = searches(name_en, search_subject, aliases, sources=sources.available)
        with ThreadPoolExecutor(max(1, len(wanted))) as pool:
            found = {item["source"]: item for item in pool.map(lambda s: _list(sources, s), wanted)}
    finally:
        sources.close()
    return {
        "substance": substance,
        "subject": subject,
        "sources": [
            found[source]
            if source in found
            else {
                "source": source,
                "label": LABELS[source],
                "total": 0,
                "listed": 0,
                "status": "disabled",
                "articles": [],
            }
            for source in SOURCES
        ],
    }
