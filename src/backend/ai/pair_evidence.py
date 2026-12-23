"""The evidence of the microbes level's pairs (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md):
how many results of PubMed, Europe PMC and ClinicalTrials.gov name both a substance and a microorganism
(or a condition). Pure logic, no I/O; the requests go through `ai.pair_evidence_search`.

A pair the model named counts when at least one source finds a result. That is a gate, never a
confirmation: the article may test an essential oil that merely holds the substance, and a trial may be
on another form of it. Only the names of the published substances and of catalog microorganisms and
conditions leave the machine.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

PUBMED, EUROPE_PMC, CLINICALTRIALS = "pubmed", "europe_pmc", "clinicaltrials"
# The sources in the order the chat lists them.
SOURCES = (PUBMED, EUROPE_PMC, CLINICALTRIALS)
# Proper names, written the same in every language.
LABELS = {PUBMED: "PubMed", EUROPE_PMC: "Europe PMC", CLINICALTRIALS: "ClinicalTrials.gov"}
# A pair counts from this many results of any one source. The count is stored, so the gate can move
# without a new search.
MIN_RESULTS = 1
# The identifiers kept for a pair and a source, the most relevant first.
KEPT_RESULTS = 3
# The page of all the articles lists this many results of each source.
LISTED_RESULTS = 200
# A stored answer older than this is asked again: the literature grows slowly.
RECHECK = timedelta(days=180)
# NCBI allows three requests a second without a key.
KEYLESS_REQUESTS_PER_SECOND = 3

_PUBMED_ID = re.compile(r"\d{1,10}")
_EUROPE_PMC_ID = re.compile(r"[A-Z]{3}/[A-Za-z0-9._-]{1,40}")
_NCT_ID = re.compile(r"NCT\d{8}")


@dataclass(frozen=True)
class SourceEvidence:
    """What one source answered for one pair: the results that name both, the first identifiers, the
    search it was asked with and when."""

    source: str
    results: int
    ids: tuple[str, ...]
    query: str
    checked: datetime


@dataclass(frozen=True)
class Search:
    """A source's search of one pair: `args` are what its client takes (one query for the two
    literature indexes, the intervention and the condition for the trial registry)."""

    source: str
    args: tuple[str, ...]

    # What is stored, so that a changed search is asked again.
    @property
    def text(self) -> str:
        return " | ".join(self.args)


def _clean(name: str) -> str:
    return " ".join(name.replace('"', " ").split())


def _names(subject: str, aliases: Sequence[str]) -> list[str]:
    return [name for name in dict.fromkeys(_clean(n) for n in (subject, *sorted(aliases))) if name]


def _phrase(name: str) -> str:
    return f'"{_clean(name)}"[Title/Abstract]'


# PubMed's search of one pair: the substance's English name and the microorganism by its catalog
# name or any of its aliases, each as a phrase of the title or the abstract.
def search_term(substance: str, microbe: str, aliases: Sequence[str] = ()) -> str:
    microbes = " OR ".join(_phrase(name) for name in _names(microbe, aliases))
    return f"{_phrase(substance)} AND ({microbes})"


# Europe PMC's: the same over the title and abstract, in the whole index (not only the articles the
# report can read in full, plan A1).
def europe_pmc_term(substance: str, subject: str, aliases: Sequence[str] = ()) -> str:
    subjects = " OR ".join(f'TITLE_ABS:"{name}"' for name in _names(subject, aliases))
    return f'TITLE_ABS:"{_clean(substance)}" AND ({subjects})'


# The registry's: the substance as the intervention, the microorganism or condition as the condition.
def trial_terms(substance: str, subject: str, aliases: Sequence[str] = ()) -> tuple[str, str]:
    return _clean(substance), " OR ".join(f'"{name}"' for name in _names(subject, aliases))


# The searches of one pair, by source.
def searches(
    substance: str, subject: str, aliases: Sequence[str] = (), sources: Iterable[str] = SOURCES
) -> list[Search]:
    wanted = set(sources)
    found = [
        Search(PUBMED, (search_term(substance, subject, aliases),)),
        Search(EUROPE_PMC, (europe_pmc_term(substance, subject, aliases),)),
        Search(CLINICALTRIALS, trial_terms(substance, subject, aliases)),
    ]
    return [search for search in found if search.source in wanted]


# Whether a pair must be asked of a source: never asked, asked with another search (a new alias), or
# too old.
def due(stored: SourceEvidence | None, search: Search, now: datetime) -> bool:
    return stored is None or stored.query != search.text or now - stored.checked > RECHECK


def supported(results: int | None) -> bool:
    return results is not None and results >= MIN_RESULTS


# The pair passes when any source found a result (the user's decision, 2026-12-23).
def any_supported(evidence: Iterable[SourceEvidence]) -> bool:
    return any(supported(item.results) for item in evidence)


# The sum of the sources' results, duplicates inside; None for a pair no source was asked about.
def total_results(evidence: Sequence[SourceEvidence]) -> int | None:
    return sum(item.results for item in evidence) if evidence else None


# A result's own page, in the one form the chat renders as a link; None for an identifier of an
# unexpected shape.
def article_url(source: str, identifier: str) -> str | None:
    if source == PUBMED and _PUBMED_ID.fullmatch(identifier):
        return f"https://pubmed.ncbi.nlm.nih.gov/{identifier}/"
    if source == EUROPE_PMC and _EUROPE_PMC_ID.fullmatch(identifier):
        return f"https://europepmc.org/article/{identifier}"
    if source == CLINICALTRIALS and _NCT_ID.fullmatch(identifier):
        return f"https://clinicaltrials.gov/study/{identifier}"
    return None
