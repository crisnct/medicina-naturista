"""The report's study check (plans 2026-12-09, 2026-12-10, 2026-12-22): for each product of
uz_intern and uz_extern and each condition, articles of Europe PMC (open access) and of PubMed
(any with an abstract), the clinical trials of ClinicalTrials.gov that have evidence (posted
results, or an article reporting them, read through PubMed), and the official documents of EMA
about the product: its herbal monographs and the medicines it is the active substance of. Each is
judged by a local vLLM model, and the report shows only those about the product and the condition.
The verdicts are about that pair, not about a report's wording, and are stored under the judging
model, the condition and the product: a known key asks neither source nor the model.

Only product and condition names leave the machine, and EMA is never told the condition: its lists
are matched here, and only a plant's page is asked. The articles and the recommendation go to the
local model. A failure never fails the report, and one source's failure never stops the others: it
is published with what was found.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, TypeVar

import httpx

from backend.ai import study_terms
from backend.ai.condition_ai import resolved_for
from backend.ai.db import get_pool
from backend.ai.herbs import Herb, load_herbs
from backend.config import Settings
from backend.core.contracts import (
    ProfilePayload,
    RecommendationStudies,
    StudyArticle,
    StudyFinding,
    StudyHooks,
    StudyReport,
    StudySource,
)
from backend.core.errors import ApplicationError, OperationCancelled, StudiesSkipped
from backend.core.language import current_language, read_prompt
from backend.core.report_models import REPORT_MODELS
from backend.integrations.clinical_trials import (
    ClinicalTrial,
    ClinicalTrialsClient,
    ClinicalTrialsError,
)
from backend.integrations.ema import USES, EMAClient, EMAEntry, EMAError, monograph_uses
from backend.integrations.europe_pmc import EuropePMCClient, EuropePMCError, extract_sections
from backend.integrations.ncbi import NCBIClient, NCBIError, PubMedArticle
from backend.integrations.rate_limit import Checkpoint
from backend.persistence.study_cache import (
    CachedArticle,
    CachedVerdict,
    PostgresStudyCache,
    StudyKey,
)
from backend.reporting.recommendations import SAFETY_SOURCE_SECTIONS, split_recommendation

logger = logging.getLogger("naturist.studies")

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "study_validation_system.md"
# For a trial judged from the results its registry posts: tables of numbers, not an article.
TRIAL_PROMPT_PATH = PROMPT_PATH.with_name("study_validation_trial_system.md")
# For an EMA document: what a product is accepted for, not a study.
EMA_PROMPT_PATH = PROMPT_PATH.with_name("study_validation_ema_system.md")
# The article's text, so that it fits the server's 32k context beside the prompt.
MAX_ARTICLE_CHARS = 30_000
MAX_SUMMARY_CHARS = 700
MAX_OUTPUT_TOKENS = 600
MODEL_TIMEOUT_SECONDS = 90.0
# The check stops this long before the job's deadline: the requests in flight (at most a model
# timeout) and the PDF still have to fit.
RESERVE_SECONDS = 150.0
# This many failures in a row mean a service is down; its other searches are not tried.
MAX_FAILED_SEARCHES = 3
MAX_FAILED_VERDICTS = 8
# Europe PMC answers in anything from half a second to a minute, so searches and downloads run
# side by side (each client keeps its rate limit); the model takes STUDY_VALIDATION_WORKERS.
REQUEST_THREADS = 8
VERDICT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "relevant": {"type": "boolean"},
        "support_percent": {"type": "integer", "minimum": 0, "maximum": 100},
        "summary": {"type": "string", "maxLength": MAX_SUMMARY_CHARS},
    },
    "required": ["relevant", "support_percent", "summary"],
    "additionalProperties": False,
}


# A monograph's verdict also says which kind of its indications it rests on.
def _monograph_schema(uses: Sequence[str]) -> dict[str, Any]:
    properties = {**VERDICT_SCHEMA["properties"], "use": {"type": "string", "enum": list(uses)}}
    return {**VERDICT_SCHEMA, "properties": properties, "required": list(properties)}


def _ema_article(entry: EMAEntry) -> CachedArticle:
    medicine = entry.kind == "medicine"
    if medicine:
        title, authors, reference = f"{entry.name} ({entry.substance})", "", ""
    else:
        # A monograph not read yet has no title.
        title = entry.title or f"European Union herbal monograph: {entry.name}"
        authors, reference = "Committee on Herbal Medicinal Products (HMPC)", entry.reference
    return CachedArticle(
        "",
        title,
        authors,
        ", ".join(part for part in ("European Medicines Agency", reference) if part),
        "",
        "",
        body=entry.body,
        source_kind="ema_medicine" if medicine else "ema_monograph",
        ema_id=entry.ema_id,
    )


class _OutOfTime(Exception):
    pass


class _Stopped(Exception):
    pass


T = TypeVar("T")
R = TypeVar("R")


@dataclass(frozen=True)
class _Recommendation:
    section: str
    text: str
    herbs: tuple[Herb, ...]


# A condition as the search and the model see it.
@dataclass(frozen=True)
class _Condition:
    english: str
    terms: tuple[str, ...]
    # The catalog's ID; None for a condition outside it, which is not cached.
    id: int | None


# One verdict to give: an article for a product and a condition, shown under every recommendation
# that names the product.
@dataclass(frozen=True)
class _Unit:
    herb: Herb
    condition: _Condition
    # CachedArticle.key
    article_id: str
    # The article's best place among the sources that found it.
    rank: int
    recommendations: tuple[int, ...]


# What the searches found: per (herb ID, condition, source) the IDs in the source's order, the
# metadata read just now (in case the cache cannot be written) and the sources found down.
@dataclass
class _Searches:
    ids: dict[tuple[int, str, StudySource], list[str]]
    europe: dict[str, CachedArticle]
    pubmed: dict[str, PubMedArticle]
    # Every trial listed by `ids`, from the registry or the cache.
    trials: dict[str, ClinicalTrial]
    down: set[StudySource]
    failed: bool = False
    # The sources some search of this run did not get a whole answer from.
    failed_sources: set[StudySource] = field(default_factory=set)
    # Every EMA entry listed by `ids`, and EMA's two lists once a pair needed them.
    ema: dict[str, EMAEntry] = field(default_factory=dict)
    ema_list: list[EMAEntry] | None = None
    ema_lock: threading.Lock = field(default_factory=threading.Lock)


# One source to ask for one pair; `cached` when its search is stored and only the articles with
# the trials' results are missing.
@dataclass(frozen=True)
class _Search:
    herb: Herb
    condition: _Condition
    source: StudySource
    cached: tuple[str, ...] | None = None


@dataclass(frozen=True)
class _Answer:
    # None when nothing is known for the pair.
    ids: list[str] | None
    source_failed: bool = False
    incomplete: bool = False


# PMID -> the place of the first trial that lists it, for at most `limit` (0: all) articles.
def result_articles(trials: Sequence[ClinicalTrial], limit: int) -> dict[str, int]:
    places: dict[str, int] = {}
    for place, trial in enumerate(trials):
        for pmid in trial.result_pmids:
            places.setdefault(pmid, place)
    return dict(list(places.items())[: limit or None])


# Orders two verdicts on one article: relevant first, then support; no verdict is the weakest.
def _strength(finding: StudyFinding) -> tuple[bool, int]:
    percent = -1 if finding.support_percent is None else finding.support_percent
    return finding.relevant, percent


# Only a relevant article needs a summary: the others are listed without one, and the model
# often leaves theirs empty. The error messages are fixed codes, safe to log.
def parse_verdict(content: str) -> CachedVerdict:
    value = json.loads(content)
    percent, relevant, summary = value["support_percent"], value["relevant"], value["summary"]
    if (
        type(relevant) is not bool
        or type(percent) is not int
        or not 0 <= percent <= 100
        or not isinstance(summary, str)
    ):
        raise ValueError("invalid_fields")
    if relevant and not summary.strip():
        raise ValueError("empty_summary")
    # Only a monograph's verdict names a use.
    use = value.get("use", "")
    if use not in ("", *USES):
        raise ValueError("invalid_fields")
    return CachedVerdict(
        percent if relevant else 0,
        relevant,
        " ".join(summary.split())[:MAX_SUMMARY_CHARS],
        use=use if relevant else "",
    )


def build_report(
    recommendations: Sequence[tuple[str, str]],
    found: Sequence[Mapping[str, StudyFinding]],
    threshold: int,
    *,
    incomplete: bool,
) -> StudyReport:
    """Only the articles judged to be about the product and the condition, best supported first."""
    items = []
    for (section, text), findings in zip(recommendations, found, strict=True):
        ordered = tuple(
            sorted(
                (f for f in findings.values() if f.relevant and f.support_percent is not None),
                key=lambda f: -(f.support_percent or 0),
            )
        )
        if not ordered:
            continue
        supporting = tuple(f.article.key for f in ordered if (f.support_percent or 0) >= threshold)
        items.append(RecommendationStudies(section, text, ordered, bool(supporting), supporting))
    return StudyReport(tuple(items), incomplete)


# Runs `job` for each item in a pool, handing `done` each result as it arrives; `done` answering
# False stops the rest. `check` runs twice a second on the caller's thread, and its exception (a
# skip, a cancel, no time left) abandons what has not started. `job` calls `stopped` before every
# request, so that the threads in flight end soon. Each `lane` has its own `threads`, so that the
# items of a slow one never hold up the others.
def _run_pool(
    items: Sequence[T],
    job: Callable[[T, Checkpoint], R],
    done: Callable[[T, R], bool],
    check: Checkpoint,
    threads: int,
    lane: Callable[[T], str] = lambda item: "",
) -> None:
    stop = threading.Event()

    def stopped() -> None:
        if stop.is_set():
            raise _Stopped()

    executors: dict[str, ThreadPoolExecutor] = {}
    try:
        futures = {}
        for item in items:
            name = lane(item)
            if name not in executors:
                executors[name] = ThreadPoolExecutor(
                    max_workers=threads, thread_name_prefix="study-check"
                )
            futures[executors[name].submit(job, item, stopped)] = item
        while futures:
            check()
            finished, _ = wait(futures, timeout=0.5, return_when=FIRST_COMPLETED)
            for future in finished:
                if not done(futures.pop(future), future.result()):
                    return
    finally:
        stop.set()
        # Every lane drops what has not started before any of them is waited for.
        for executor in executors.values():
            executor.shutdown(wait=False, cancel_futures=True)
        # Requests in flight end on their own timeouts; their late answers are discarded.
        for executor in executors.values():
            executor.shutdown(wait=True)


class StudyValidator:
    def __init__(
        self,
        settings: Settings,
        *,
        client: EuropePMCClient | None = None,
        ncbi: NCBIClient | None = None,
        trials: ClinicalTrialsClient | None = None,
        ema: EMAClient | None = None,
        cache: PostgresStudyCache | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self.client = client or EuropePMCClient(
            settings.europe_pmc_base_url,
            timeout_seconds=settings.europe_pmc_timeout_seconds,
            requests_per_second=settings.europe_pmc_max_requests_per_second,
        )
        # PubMed is asked only with an API key.
        if ncbi is None and settings.ncbi_api_key:
            ncbi = NCBIClient(
                settings.ncbi_api_key,
                timeout_seconds=settings.ncbi_timeout_seconds,
                requests_per_second=settings.ncbi_max_requests_per_second,
            )
        elif ncbi is None:
            logger.warning("pubmed_disabled reason=missing_api_key")
        self.ncbi = ncbi
        if trials is None and settings.clinicaltrials_enabled:
            trials = ClinicalTrialsClient()
        self.trials = trials
        if ema is None and settings.ema_enabled:
            ema = EMAClient()
        self.ema = ema
        self.cache = cache or PostgresStudyCache(get_pool)
        self.http = http or httpx.Client()

    @property
    def sources(self) -> tuple[StudySource, ...]:
        sources: list[StudySource] = []
        if self.settings.europe_pmc_enabled:
            sources.append("europe_pmc")
        if self.ncbi is not None:
            sources.append("pubmed")
        if self.trials is not None:
            sources.append("clinicaltrials")
        if self.ema is not None:
            sources.append("ema")
        return tuple(sources)

    def close(self) -> None:
        self.client.close()
        if self.ncbi is not None:
            self.ncbi.close()
        if self.trials is not None:
            self.trials.close()
        if self.ema is not None:
            self.ema.close()
        self.http.close()

    def __call__(
        self,
        profile: ProfilePayload,
        sections: Mapping[str, list[dict[str, Any]]],
        hooks: StudyHooks,
    ) -> StudyReport:
        started = time.monotonic()

        def check() -> None:
            hooks.checkpoint()
            if hooks.time_left() < RESERVE_SECONDS:
                raise _OutOfTime()

        recommendations = self._recommendations(sections)
        if not recommendations:
            return StudyReport()
        keys = [(item.section, item.text) for item in recommendations]
        found: list[dict[str, StudyFinding]] = [{} for _ in recommendations]
        incomplete = False
        try:
            check()
            conditions, incomplete = self._conditions(profile, hooks, check)
            searches = self._search(recommendations, conditions, hooks, check)
            incomplete = incomplete or searches.failed
            units, articles = self._units(recommendations, conditions, searches)
            unjudged = self._judge(units, articles, searches.down, found, hooks, check)
            incomplete = incomplete or unjudged
        except (StudiesSkipped, OperationCancelled):
            raise
        except _OutOfTime:
            logger.warning("study_check_out_of_time")
            incomplete = True
        except ApplicationError as error:
            logger.warning("study_check_failed code=%s", error.code)
            incomplete = True
        report = build_report(
            keys, found, self.settings.study_validation_support_percent, incomplete=incomplete
        )
        logger.info(
            "study_check_finished recommendations=%s with_studies=%s validated=%s incomplete=%s "
            "duration_s=%s",
            len(recommendations),
            len(report.items),
            sum(item.validated for item in report.items),
            report.incomplete,
            round(time.monotonic() - started),
        )
        return report

    # The check of one catalog condition and some products for a hypothesis (plan 2026-12-26): the
    # same searches and verdicts, kept in the cache and read from it later, never a report. For a
    # validator without EMA. `down` holds sources not to ask. Returns the sources that did not
    # answer and whether some article is still without its verdict.
    def check_pairs(
        self,
        condition_id: int,
        english: str,
        synonyms: Sequence[str],
        herbs: Sequence[Herb],
        hooks: StudyHooks,
        down: Collection[StudySource] = (),
    ) -> tuple[set[StudySource], bool]:
        terms = study_terms.condition_search_terms(english, synonyms)
        conditions = [_Condition(english, terms, condition_id)]
        recommendations = [_Recommendation("", "", tuple(herbs))]
        searches = self._search(recommendations, conditions, hooks, hooks.checkpoint, down)
        units, articles = self._units(recommendations, conditions, searches)
        unjudged = self._judge(units, articles, searches.down, [{}], hooks, check=hooks.checkpoint)
        return searches.failed_sources, unjudged

    # The recommendations whose label names catalog products.
    def _recommendations(
        self, sections: Mapping[str, list[dict[str, Any]]]
    ) -> list[_Recommendation]:
        items: dict[tuple[str, str], _Recommendation] = {}
        catalog = None
        for section in SAFETY_SOURCE_SECTIONS:
            for item in sections.get(section) or []:
                label = split_recommendation(item["text"])[0]
                if not label:
                    continue
                catalog = catalog or load_herbs()
                herbs = tuple(
                    herb
                    for herb in catalog.mentions(label)
                    if study_terms.product_search_terms(herb)
                )
                if herbs:
                    items[(section, item["text"])] = _Recommendation(section, item["text"], herbs)
        return list(items.values())

    # Catalog conditions with every non-Romanian synonym; one the AI named outside the catalog is
    # translated by the local identification model, or left out (second value True).
    def _conditions(
        self, profile: ProfilePayload, hooks: StudyHooks, check: Checkpoint
    ) -> tuple[list[_Condition], bool]:
        names = resolved_for(profile).condition_names
        if not names:
            return [], False
        with get_pool().connection() as connection:
            known = study_terms.catalog_conditions(connection, names)
        conditions: list[_Condition] = []
        missing = [name for name in names if name not in known]
        failed = False
        for name in names:
            if name in known:
                condition_id, english, synonyms = known[name]
                terms = study_terms.condition_search_terms(english, synonyms)
                conditions.append(_Condition(english, terms, condition_id))
        if missing:
            hooks.release_report_model()
        for name in missing:
            check()
            translated = study_terms.translate_condition(name)
            terms = study_terms.condition_search_terms(translated, ()) if translated else ()
            if translated and terms:
                conditions.append(_Condition(translated, terms, None))
            else:
                failed = True
        return conditions, failed

    def _search(
        self,
        recommendations: Sequence[_Recommendation],
        conditions: Sequence[_Condition],
        hooks: StudyHooks,
        check: Checkpoint,
        down: Collection[StudySource] = (),
    ) -> _Searches:
        found = _Searches({}, {}, {}, {}, set(down))
        herbs = {herb.id: herb for item in recommendations for herb in item.herbs}
        limit = self.settings.study_validation_max_articles_per_pair
        sources = self.sources
        total = len(herbs) * len(conditions) * len(sources)
        tasks: list[_Search] = []
        for herb in herbs.values():
            for condition in conditions:
                key = self._cache_key(herb, condition)
                for source in sources:
                    check()
                    # A key a source already searched is not asked from it again.
                    known = self.cache.pair(key, source) if key else None
                    if known is None:
                        tasks.append(_Search(herb, condition, source))
                        continue
                    ids = known[:limit] if limit else known
                    if source == "clinicaltrials":
                        stored = self.cache.trials(ids) if ids else {}
                        if len(stored) < len(ids):
                            tasks.append(_Search(herb, condition, source))
                            continue
                        found.trials.update(stored)
                        if self._missing_results([stored[i] for i in ids], limit):
                            tasks.append(_Search(herb, condition, source, tuple(ids)))
                            continue
                    elif source == "ema":
                        entries = self.cache.ema_entries(ids) if ids else []
                        if len(entries) < len(ids):
                            tasks.append(_Search(herb, condition, source))
                            continue
                        found.ema.update((entry.ema_id, entry) for entry in entries)
                    found.ids[(herb.id, condition.english, source)] = ids
        remaining = Counter(task.source for task in tasks)
        failures: Counter[StudySource] = Counter()
        completed = total - len(tasks)

        def announce() -> None:
            active = tuple(s for s in sources if remaining[s] and s not in found.down)
            hooks.progress("searching", completed, total, active)

        def search(task: _Search, stopped: Checkpoint) -> _Answer:
            key = self._cache_key(task.herb, task.condition)
            if task.cached is not None:
                listed = [found.trials[i] for i in task.cached]
                fetched = self._fetch_results(listed, limit, found, stopped)
                return _Answer(list(task.cached), incomplete=not fetched)
            ids: list[str] | None = None
            complete = True
            if task.source not in found.down:
                try:
                    if task.source == "europe_pmc":
                        ids = self._search_europe_pmc(
                            task.herb, task.condition, limit, found, stopped
                        )
                    elif task.source == "pubmed":
                        ids = self._search_pubmed(task.herb, task.condition, limit, found, stopped)
                    elif task.source == "clinicaltrials":
                        trials = self._search_trials(
                            task.herb, task.condition, limit, found, stopped
                        )
                        ids = [trial.nct_id for trial in trials]
                        complete = self._fetch_results(trials, limit, found, stopped)
                    else:
                        ids = self._search_ema(task.herb, found, stopped)
                except (EuropePMCError, NCBIError, ClinicalTrialsError, EMAError):
                    pass
            if ids is None:
                return _Answer(None, source_failed=True, incomplete=True)
            # A registry search whose articles could not be read is asked again next time.
            if key and complete:
                self.cache.save_pair(key, task.source, ids)
            return _Answer(ids, incomplete=not complete)

        def searched(task: _Search, answer: _Answer) -> bool:
            nonlocal completed
            completed += 1
            remaining[task.source] -= 1
            found.failed = found.failed or answer.incomplete
            if answer.incomplete:
                found.failed_sources.add(task.source)
            if answer.source_failed:
                failures[task.source] += 1
                if failures[task.source] >= MAX_FAILED_SEARCHES:
                    found.down.add(task.source)
            elif task.cached is None:
                failures[task.source] = 0
            if answer.ids is not None:
                found.ids[(task.herb.id, task.condition.english, task.source)] = answer.ids
            announce()
            return True

        announce()
        _run_pool(tasks, search, searched, check, REQUEST_THREADS, lambda task: task.source)
        return found

    def _search_europe_pmc(
        self,
        herb: Herb,
        condition: _Condition,
        limit: int,
        found: _Searches,
        stopped: Checkpoint,
    ) -> list[str]:
        query = study_terms.search_query(study_terms.product_search_terms(herb), condition.terms)
        hits = self.client.search(query, limit, stopped)
        self.cache.save_articles(hits)
        for hit in hits:
            found.europe[hit.pmcid] = CachedArticle(
                hit.pmcid, hit.title, hit.authors, hit.journal, hit.year, hit.abstract
            )
        return [hit.pmcid for hit in hits]

    # The records are asked only for the articles not stored yet.
    def _search_pubmed(
        self,
        herb: Herb,
        condition: _Condition,
        limit: int,
        found: _Searches,
        stopped: Checkpoint,
    ) -> list[str]:
        assert self.ncbi is not None
        query = study_terms.pubmed_query(study_terms.product_search_terms(herb), condition.terms)
        pmids = self.ncbi.search(query, limit, stopped)
        records = self._records(pmids, stopped)
        found.pubmed.update(records)
        return [pmid for pmid in pmids if pmid in records]

    # PubMed's records of the IDs given: the stored ones, then those asked now.
    def _records(self, pmids: Sequence[str], stopped: Checkpoint) -> dict[str, PubMedArticle]:
        assert self.ncbi is not None
        records = self.cache.pubmed_articles(pmids) if pmids else {}
        missing = [pmid for pmid in pmids if pmid not in records]
        if missing:
            fetched = self.ncbi.fetch(missing, stopped)
            self.cache.save_pubmed_articles(fetched)
            records.update((record.pmid, record) for record in fetched)
        return records

    def _search_trials(
        self,
        herb: Herb,
        condition: _Condition,
        limit: int,
        found: _Searches,
        stopped: Checkpoint,
    ) -> list[ClinicalTrial]:
        assert self.trials is not None
        intervention, problem = study_terms.clinical_trials_query(
            study_terms.product_search_terms(herb), condition.terms
        )
        trials = self.trials.search(intervention, problem, limit, stopped)
        self.cache.save_trials(trials)
        found.trials.update((trial.nct_id, trial) for trial in trials)
        return trials

    # The product's documents, matched by name in EMA's lists: no request names the product or the
    # condition. The lists are downloaded once, then kept; a failure leaves EMA out of the report.
    def _search_ema(self, herb: Herb, found: _Searches, stopped: Checkpoint) -> list[str]:
        assert self.ema is not None
        with found.ema_lock:
            if found.ema_list is None:
                if "ema" in found.down:
                    raise EMAError("unavailable")
                entries = self.cache.ema_entries()
                if not entries:
                    try:
                        entries = self.ema.herbal_list(stopped) + self.ema.medicines_list(stopped)
                    except EMAError:
                        found.down.add("ema")
                        raise
                    self.cache.save_ema_entries(entries)
                found.ema_list = entries
        matched = study_terms.ema_entries(herb, found.ema_list)
        found.ema.update((entry.ema_id, entry) for entry in matched)
        return [entry.ema_id for entry in matched]

    # Whether some article with a listed trial's results is not stored. Without an API key PubMed
    # is not asked, and only the registry's own results count.
    def _missing_results(self, trials: Sequence[ClinicalTrial], limit: int) -> bool:
        pmids = list(result_articles(trials, limit))
        if self.ncbi is None or not pmids:
            return False
        return len(self.cache.pubmed_articles(pmids)) < len(pmids)

    # Reads the articles with the trials' results; False when PubMed did not answer.
    def _fetch_results(
        self,
        trials: Sequence[ClinicalTrial],
        limit: int,
        found: _Searches,
        stopped: Checkpoint,
    ) -> bool:
        pmids = list(result_articles(trials, limit))
        if self.ncbi is None or not pmids:
            return True
        try:
            found.pubmed.update(self._records(pmids, stopped))
        except NCBIError:
            return False
        return True

    # The verdicts to give, and the articles they are about: an article found by several sources
    # is one, and a trial with posted results is one of its own, as is an EMA document.
    def _units(
        self,
        recommendations: Sequence[_Recommendation],
        conditions: Sequence[_Condition],
        searches: _Searches,
    ) -> tuple[list[_Unit], dict[str, CachedArticle]]:
        limit = self.settings.study_validation_max_articles_per_pair
        pmcids: set[str] = set()
        pmids: set[str] = set()
        # Per pair, the articles with its trials' results, and the trials that list each one.
        results: dict[tuple[int, str], dict[str, int]] = {}
        listed_by: dict[str, set[str]] = {}
        trials: dict[str, ClinicalTrial] = {}
        ema_ids: set[str] = set()
        for (herb_id, english, source), ids in searches.ids.items():
            if source == "europe_pmc":
                pmcids.update(ids)
            elif source == "pubmed":
                pmids.update(ids)
            elif source == "ema":
                ema_ids.update(ids)
            else:
                listed = [searches.trials[i] for i in ids]
                trials.update((trial.nct_id, trial) for trial in listed)
                if self.ncbi is None:
                    continue
                places = result_articles(listed, limit)
                results[(herb_id, english)] = places
                pmids.update(places)
                for trial in listed:
                    for pmid in trial.result_pmids:
                        if pmid in places:
                            listed_by.setdefault(pmid, set()).add(trial.nct_id)
        records = dict(searches.pubmed)
        if pmids:
            records.update(self.cache.pubmed_articles(sorted(pmids)))
        wanted = pmcids | {records[p].pmcid for p in pmids if p in records and records[p].pmcid}
        europe = dict(searches.europe)
        if wanted:
            europe.update(self.cache.articles(sorted(wanted)))
        articles = {pmcid: europe[pmcid] for pmcid in pmcids if pmcid in europe}
        keys: dict[tuple[StudySource, str], str] = {("europe_pmc", p): p for p in articles}
        for pmid in sorted(pmids):
            record = records.get(pmid)
            if record is None:
                continue
            stored = europe.get(record.pmcid) if record.pmcid else None
            if stored is None:
                article = CachedArticle(
                    record.pmcid,
                    record.title,
                    record.authors,
                    record.journal,
                    record.year,
                    record.abstract,
                    pmid=pmid,
                )
            else:
                article = replace(stored, pmid=pmid, abstract=stored.abstract or record.abstract)
            articles[article.key] = article
            keys[("pubmed", pmid)] = article.key
        for pmid, nct_ids in sorted(listed_by.items()):
            article_key = keys.get(("pubmed", pmid))
            if article_key:
                article = articles[article_key]
                merged = tuple(sorted(nct_ids.union(article.nct_ids)))
                articles[article_key] = replace(article, nct_ids=merged)
        for nct_id, trial in trials.items():
            if trial.body:
                articles[nct_id] = CachedArticle(
                    "",
                    trial.title,
                    trial.sponsor,
                    "ClinicalTrials.gov",
                    trial.year,
                    "",
                    body=trial.body,
                    source_kind="registry",
                    nct_ids=(nct_id,),
                )
                keys[("clinicaltrials", nct_id)] = nct_id

        if ema_ids:
            # The stored entry holds what was read of it.
            entries = dict(searches.ema)
            stored_entries = self.cache.ema_entries(sorted(ema_ids))
            entries.update((entry.ema_id, entry) for entry in stored_entries)
            for ema_id in sorted(ema_ids):
                # A plant without a final monograph ("") is not judged or listed.
                if ema_id in entries and entries[ema_id].body != "":
                    article = _ema_article(entries[ema_id])
                    articles[article.key] = article
                    keys[("ema", ema_id)] = article.key

        units: list[_Unit] = []
        herbs = {herb.id: herb for item in recommendations for herb in item.herbs}
        for herb in herbs.values():
            named_in = tuple(
                index
                for index, item in enumerate(recommendations)
                if any(other.id == herb.id for other in item.herbs)
            )
            for condition in conditions:
                listings: list[tuple[StudySource, str, int]] = []
                for source in self.sources:
                    ids = searches.ids.get((herb.id, condition.english, source), [])
                    # EMA's documents are a few per product, in no order of relevance.
                    listings.extend(
                        (source, found_id, 0 if source == "ema" else rank)
                        for rank, found_id in enumerate(ids)
                    )
                # A result article takes its trial's place.
                listings.extend(
                    ("pubmed", pmid, rank)
                    for pmid, rank in results.get((herb.id, condition.english), {}).items()
                )
                ranks: dict[str, int] = {}
                for source, found_id, rank in listings:
                    article_id = keys.get((source, found_id))
                    if article_id:
                        ranks[article_id] = min(rank, ranks.get(article_id, rank))
                units.extend(
                    _Unit(herb, condition, article_id, rank, named_in)
                    for article_id, rank in ranks.items()
                )
        # The best ranked articles of every source first, EMA's ahead of them, in case the time
        # runs out.
        units.sort(key=lambda unit: (unit.rank, not articles[unit.article_id].ema_id))
        return units, articles

    def _cache_key(self, herb: Herb, condition: _Condition) -> StudyKey | None:
        if condition.id is None:
            return None
        return StudyKey(self.settings.study_validation_model, condition.id, herb.id)

    # Fills `found` with a finding per article and recommendation; True when some could not be
    # judged.
    def _judge(
        self,
        units: Sequence[_Unit],
        articles: dict[str, CachedArticle],
        down: Collection[StudySource],
        found: Sequence[dict[str, StudyFinding]],
        hooks: StudyHooks,
        check: Checkpoint,
    ) -> bool:
        if not units:
            return False
        language = current_language()
        system = read_prompt(PROMPT_PATH, language)
        trial_system = read_prompt(TRIAL_PROMPT_PATH, language)
        ema_system = read_prompt(EMA_PROMPT_PATH, language)
        keys = {self._cache_key(unit.herb, unit.condition) for unit in units}
        stored = {key: self.cache.findings(key, language) for key in keys if key}

        def record(unit: _Unit, verdict: CachedVerdict | None) -> None:
            article = articles[unit.article_id]
            finding = StudyFinding(
                StudyArticle(
                    article.pmcid,
                    article.title,
                    article.authors,
                    article.journal,
                    article.year,
                    article.pmid,
                    article.nct_ids,
                    article.ema_id,
                ),
                None if verdict is None else verdict.support_percent,
                False if verdict is None else verdict.relevant,
                "" if verdict is None else verdict.summary,
                False if verdict is None else verdict.from_abstract,
                "" if verdict is None else verdict.use,
            )
            for index in unit.recommendations:
                best = found[index].get(unit.article_id)
                # One article found for several conditions keeps its strongest verdict.
                if best is None or _strength(finding) > _strength(best):
                    found[index][unit.article_id] = finding

        pending = []
        for unit in units:
            key = self._cache_key(unit.herb, unit.condition)
            verdict = stored.get(key, {}).get(unit.article_id) if key else None
            record(unit, verdict)
            # An article already known to have no text at all can never be judged.
            if verdict is None and articles[unit.article_id].body != "":
                pending.append(unit)
        total, done = len(units), len(units) - len(pending)
        # The articles whose full text is still to be asked, per source: Europe PMC first, and
        # PubMed Central for those it gives no text for; EMA's monographs not read yet.
        downloads: dict[StudySource, set[str]] = {
            "europe_pmc": {
                unit.article_id
                for unit in pending
                if self._downloads(articles[unit.article_id]) and "europe_pmc" not in down
            },
            "pubmed": set(),
            "ema": {
                unit.article_id
                for unit in pending
                if articles[unit.article_id].ema_id
                and articles[unit.article_id].body is None
                and "ema" not in down
            },
        }
        shown: tuple[StudySource, ...] = ()

        def active() -> tuple[StudySource, ...]:
            return tuple(source for source, waiting in downloads.items() if waiting)

        def announce() -> None:
            nonlocal shown
            shown = active()
            hooks.progress("analyzing", done, total, shown)

        announce()
        if not pending:
            return False
        check()
        hooks.release_report_model()
        hooks.prepare_study_model(self.settings.study_validation_model, check)
        announce()

        locks: dict[str, threading.Lock] = {unit.article_id: threading.Lock() for unit in pending}
        texts: dict[str, tuple[str, str, bool]] = {}
        model = threading.Semaphore(self.settings.study_validation_workers)
        ema_failures = 0

        # The article with its monograph read; None when EMA did not give it. Three failures in a
        # row leave the other monographs unread.
        def read_monograph(article: CachedArticle, stopped: Checkpoint) -> CachedArticle | None:
            nonlocal ema_failures
            if self.ema is None or "ema" in down or ema_failures >= MAX_FAILED_SEARCHES:
                return None
            try:
                document = self.ema.monograph(article.ema_id, MAX_ARTICLE_CHARS, stopped)
            except EMAError as error:
                ema_failures += 1
                logger.warning("ema_monograph_failed code=%s", error)
                return None
            ema_failures = 0
            self.cache.save_ema_document(article.ema_id, document)
            if document is None:
                return replace(article, body="")
            journal = ", ".join(p for p in (article.journal, document.reference) if p)
            return replace(article, title=document.title, journal=journal, body=document.text)

        def judge(unit: _Unit, stopped: Checkpoint) -> tuple[CachedVerdict | None, str | None]:
            stopped()
            # An article judged for several recommendations is downloaded once.
            with locks[unit.article_id]:
                if unit.article_id not in texts:
                    article = articles[unit.article_id]
                    unread = bool(article.ema_id) and article.body is None
                    if unread and (read := read_monograph(article, stopped)) is not None:
                        articles[unit.article_id] = article = read
                        unread = False
                    texts[unit.article_id] = (
                        ("", "unread", False)
                        if unread
                        else self._text(article, down, downloads, stopped)
                    )
                    downloads["europe_pmc"].discard(unit.article_id)
                    downloads["ema"].discard(unit.article_id)
            text, kind, durable = texts[unit.article_id]
            if not text:
                return None, kind if kind == "unread" else None
            article = articles[unit.article_id]
            product = {"english": unit.herb.en, "latin": unit.herb.latin, "romanian": unit.herb.ro}
            message: dict[str, Any] = {"product": product, "condition": unit.condition.english}
            prompt, schema = system, VERDICT_SCHEMA
            if article.ema_id:
                medicine = kind == "ema_medicine"
                message["document_kind"] = (
                    "authorised medicine indication" if medicine else "herbal monograph"
                )
                message["document_title"] = article.title
                message["document_text"] = text
                prompt = ema_system
                if not medicine:
                    schema = _monograph_schema(monograph_uses(text))
            else:
                field_name = "trial" if kind == "registry" else "article"
                message[f"{field_name}_title"] = article.title
                message[f"{field_name}_text"] = text
                if kind == "registry":
                    prompt = trial_system
            user = json.dumps(message, ensure_ascii=False)
            with model:
                verdict = self._ask(prompt, user, schema, stopped)
            if verdict is not None:
                verdict = replace(verdict, from_abstract=kind == "abstract")
                # An abstract standing in for a download that failed is not kept.
                key = self._cache_key(unit.herb, unit.condition)
                if durable and key:
                    self.cache.save_finding(key, language, unit.article_id, verdict)
            return verdict, kind

        failures = 0
        unjudged = False

        def judged(unit: _Unit, answer: tuple[CachedVerdict | None, str | None]) -> bool:
            nonlocal done, failures, unjudged
            verdict, kind = answer
            done += 1
            record(unit, verdict)
            announce()
            # A monograph EMA did not give is read at the next report.
            if kind == "unread":
                unjudged = True
            # An article without any text (a notice) is not a failure of the check.
            elif kind is not None:
                unjudged = unjudged or verdict is None
                failures = 0 if verdict is not None else failures + 1
            if failures >= MAX_FAILED_VERDICTS:
                logger.warning("study_model_unavailable failures=%s", failures)
                return False
            return True

        # The message names a source only while a download waits for it.
        def watch() -> None:
            check()
            if active() != shown:
                announce()

        threads = max(REQUEST_THREADS, self.settings.study_validation_workers)
        _run_pool(pending, judge, judged, watch, threads)
        return unjudged

    # Whether reading an article asks Europe PMC for its full text.
    def _downloads(self, article: CachedArticle) -> bool:
        return article.body is None and bool(article.pmcid) and self.settings.europe_pmc_enabled

    # (text, kind, durable) of an article: its cached text, its Discussion and Conclusions, or the
    # abstract. Not durable when the full text could not be asked for: the next report tries again.
    # An answer of PubMed Central settles it even when Europe PMC failed, which for some articles
    # it does every time.
    def _text(
        self,
        article: CachedArticle,
        down: Collection[StudySource],
        downloads: Mapping[StudySource, set[str]],
        stopped: Checkpoint,
    ) -> tuple[str, str, bool]:
        if article.body is not None:
            return article.body, article.source_kind or "sections", True
        abstract = article.abstract[:MAX_ARTICLE_CHARS]
        if not self._downloads(article):
            return abstract, "abstract", True
        if "europe_pmc" in down:
            return abstract, "abstract", False
        answered = True
        try:
            xml = self.client.full_text(article.pmcid, stopped)
        except EuropePMCError:
            xml, answered = None, False
        # A PubMed article that Europe PMC gives no XML for is asked from PubMed Central.
        if xml is None and article.pmid and self.ncbi is not None:
            downloads["pubmed"].add(article.key)
            downloads["europe_pmc"].discard(article.key)
            try:
                xml = self.ncbi.full_text(article.pmcid, stopped)
                answered = True
            except NCBIError:
                answered = False
            finally:
                downloads["pubmed"].discard(article.key)
        text = extract_sections(xml, MAX_ARTICLE_CHARS) if xml else ""
        if not text and not answered:
            return abstract, "abstract", False
        kind = "sections" if text else "abstract"
        text = text or abstract
        self.cache.save_text(article, text, kind)
        return text, kind, True

    # One verdict, asked twice at most; None when the model gives no valid one.
    def _ask(
        self, system: str, user: str, schema: Mapping[str, Any], stopped: Checkpoint
    ) -> CachedVerdict | None:
        payload = {
            "model": REPORT_MODELS[self.settings.study_validation_model].model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "study_verdict", "schema": schema, "strict": True},
            },
        }
        for _ in range(2):
            stopped()
            try:
                response = self.http.post(
                    f"{self.settings.vllm_api_base}/chat/completions",
                    json=payload,
                    timeout=httpx.Timeout(MODEL_TIMEOUT_SECONDS, connect=10.0),
                )
                response.raise_for_status()
                return parse_verdict(response.json()["choices"][0]["message"]["content"])
            except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
                logger.warning(
                    "study_verdict_failed type=%s reason=%s",
                    type(error).__name__,
                    # parse_verdict's own codes only; other messages may carry content.
                    error if type(error) is ValueError else "-",
                )
        return None
