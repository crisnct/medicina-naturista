"""The PubMed evidence of the microbes level's pairs (plan 2026-12-19-dovada-pubmed-pentru-l9.md):
how many articles name both a substance and a microorganism in their title or abstract. Pure logic, no I/O;
the requests go through `integrations.ncbi`.

A pair the model named counts only when at least one article names both. That is a gate, never a
confirmation: the article may test an essential oil that merely holds the substance. Only the names
of the published substances and of catalog microorganisms leave the machine.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

# What the chat links to: the most relevant article of a pair, on PubMed's own page.
PUBLIC_URL = "https://pubmed.ncbi.nlm.nih.gov/"
# A pair counts from this many articles (plan A4). The count is stored, so the gate can move
# without a new search.
MIN_ARTICLES = 1
# The article identifiers kept for a pair, the most relevant first.
KEPT_ARTICLES = 3
# A stored answer older than this is asked again: PubMed grows slowly.
RECHECK = timedelta(days=180)
# NCBI allows three requests a second without a key.
KEYLESS_REQUESTS_PER_SECOND = 3


@dataclass(frozen=True)
class PairEvidence:
    """What PubMed answered for one pair: the articles that name both, the first identifiers, the
    search it was asked with and when."""

    articles: int
    pmids: tuple[int, ...]
    query: str
    checked: datetime


def _phrase(name: str) -> str:
    return '"' + " ".join(name.replace('"', " ").split()) + '"[Title/Abstract]'


# The search of one pair: the substance's English name and the microorganism by its catalog name or
# any of its aliases, each as a phrase of the title or the abstract.
def search_term(substance: str, microbe: str, aliases: Sequence[str] = ()) -> str:
    names = list(dict.fromkeys(" ".join(name.split()) for name in (microbe, *sorted(aliases))))
    microbes = " OR ".join(_phrase(name) for name in names if name)
    return f"{_phrase(substance)} AND ({microbes})"


# Whether a pair must be asked: never asked, asked with another search (a new alias), or too old.
def due(stored: PairEvidence | None, term: str, now: datetime) -> bool:
    return stored is None or stored.query != term or now - stored.checked > RECHECK


def supported(articles: int | None) -> bool:
    return articles is not None and articles >= MIN_ARTICLES


# PubMed's page of an article, in the one form the chat renders as a link.
def article_url(pmid: int) -> str:
    return f"{PUBLIC_URL}{pmid}/"
