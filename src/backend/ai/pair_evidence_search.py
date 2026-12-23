"""The requests of the pairs' evidence (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md): one
object over the three sources' clients, each with its own limiter, for the microbes level's evidence phase
and for the page of all the articles.

Only the names the searches hold leave the machine, through the clients that never log them.
"""

from __future__ import annotations

from backend.ai.pair_evidence import (
    CLINICALTRIALS,
    EUROPE_PMC,
    KEYLESS_REQUESTS_PER_SECOND,
    PUBMED,
    SOURCES,
    Search,
)
from backend.config import Settings
from backend.integrations.clinical_trials import ClinicalTrialsClient, ClinicalTrialsError
from backend.integrations.europe_pmc import EuropePMCClient, EuropePMCError
from backend.integrations.ncbi import NCBIClient, NCBIError
from backend.integrations.rate_limit import Checkpoint


class SourceError(Exception):
    """A source did not answer, after the client's retries."""

    def __init__(self, source: str, reason: str) -> None:
        super().__init__(f"{source}: {reason}")
        self.source = source


class EvidenceSources:
    def __init__(self, settings: Settings) -> None:
        # PubMed answers without a key, at three requests a second.
        self._ncbi = NCBIClient(
            settings.ncbi_api_key,
            timeout_seconds=settings.ncbi_timeout_seconds,
            requests_per_second=settings.ncbi_max_requests_per_second
            if settings.ncbi_api_key
            else KEYLESS_REQUESTS_PER_SECOND,
        )
        self._europe = (
            EuropePMCClient(
                settings.europe_pmc_base_url,
                timeout_seconds=settings.europe_pmc_timeout_seconds,
                requests_per_second=settings.europe_pmc_max_requests_per_second,
            )
            if settings.europe_pmc_enabled
            else None
        )
        self._trials = ClinicalTrialsClient() if settings.clinicaltrials_enabled else None

    # The sources the settings leave on, in the chat's order.
    @property
    def available(self) -> tuple[str, ...]:
        on = {
            PUBMED,
            *([EUROPE_PMC] if self._europe else []),
            *([CLINICALTRIALS] if self._trials else []),
        }
        return tuple(source for source in SOURCES if source in on)

    def close(self) -> None:
        self._ncbi.close()
        if self._europe is not None:
            self._europe.close()
        if self._trials is not None:
            self._trials.close()

    # How many results a search finds and the identifiers and titles of the first `limit`, most
    # relevant first. The titles of PubMed cost one more request for the whole page.
    def find(
        self, search: Search, limit: int, checkpoint: Checkpoint, *, titles: bool = False
    ) -> tuple[int, list[tuple[str, str]]]:
        try:
            if search.source == PUBMED:
                total, ids = self._ncbi.count(search.args[0], limit, checkpoint)
                names = {}
                if titles and ids:
                    names = {a.pmid: a.title for a in self._ncbi.fetch(ids, checkpoint)}
                return total, [(pmid, names.get(pmid, "")) for pmid in ids]
            if search.source == EUROPE_PMC and self._europe is not None:
                return self._europe.lookup(search.args[0], limit, checkpoint)
            if search.source == CLINICALTRIALS and self._trials is not None:
                return self._trials.lookup(search.args[0], search.args[1], limit, checkpoint)
        except (NCBIError, EuropePMCError, ClinicalTrialsError) as exc:
            raise SourceError(search.source, str(exc)) from None
        raise SourceError(search.source, "disabled")
