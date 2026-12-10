"""The report's study check (plan 2026-12-09): for each product of uz_intern and uz_extern and
each condition, open access articles of Europe PMC, judged one by one by a local vLLM model.
The verdicts are about the product and the condition, not about a report's wording, and are stored
under the judging model, the condition and the product: a known key asks neither Europe PMC nor the
model.

Only product and condition names leave the machine; the articles and the recommendation go to the
local model. A failure never fails the report: it is published with what was found.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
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
)
from backend.core.errors import ApplicationError, OperationCancelled, StudiesSkipped
from backend.core.language import current_language, read_prompt
from backend.core.report_models import REPORT_MODELS
from backend.integrations.europe_pmc import (
    Checkpoint,
    EuropePMCClient,
    EuropePMCError,
    extract_sections,
)
from backend.persistence.study_cache import (
    CachedArticle,
    CachedVerdict,
    PostgresStudyCache,
    StudyKey,
)
from backend.reporting.recommendations import SAFETY_SOURCE_SECTIONS, split_recommendation

logger = logging.getLogger("naturist.studies")

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "study_validation_system.md"
# The article's text, so that it fits the server's 32k context beside the prompt.
MAX_ARTICLE_CHARS = 30_000
MAX_SUMMARY_CHARS = 700
MAX_OUTPUT_TOKENS = 600
MODEL_TIMEOUT_SECONDS = 90.0
# The check stops this long before the job's deadline: the requests in flight (at most a model
# timeout) and the PDF still have to fit.
RESERVE_SECONDS = 150.0
# This many failures in a row mean the service is down; the rest is not tried.
MAX_FAILED_SEARCHES = 3
MAX_FAILED_VERDICTS = 8
# Europe PMC answers in anything from half a second to a minute, so searches and downloads run
# side by side (the client keeps the rate limit); the model takes STUDY_VALIDATION_WORKERS.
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
    pmcid: str
    rank: int
    recommendations: tuple[int, ...]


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
    return CachedVerdict(
        percent if relevant else 0, relevant, " ".join(summary.split())[:MAX_SUMMARY_CHARS]
    )


def build_report(
    recommendations: Sequence[tuple[str, str]],
    found: Sequence[Mapping[str, StudyFinding]],
    threshold: int,
    *,
    incomplete: bool,
) -> StudyReport:
    """Relevant articles by support, then the ones without a verdict, then the irrelevant ones."""

    def order(finding: StudyFinding) -> tuple[int, int]:
        if finding.support_percent is None:
            return 1, 0
        return (0 if finding.relevant else 2), -finding.support_percent

    items = []
    for (section, text), findings in zip(recommendations, found, strict=True):
        if not findings:
            continue
        ordered = tuple(sorted(findings.values(), key=order))
        supporting = tuple(
            f.article.pmcid for f in ordered if f.relevant and (f.support_percent or 0) >= threshold
        )
        items.append(RecommendationStudies(section, text, ordered, bool(supporting), supporting))
    return StudyReport(tuple(items), incomplete)


# Runs `job` for each item in a pool, handing `done` each result as it arrives; `done` answering
# False stops the rest. `check` runs twice a second on the caller's thread, and its exception (a
# skip, a cancel, no time left) abandons what has not started. `job` calls `stopped` before every
# request, so that the threads in flight end soon.
def _run_pool(
    items: Sequence[T],
    job: Callable[[T, Checkpoint], R],
    done: Callable[[T, R], bool],
    check: Checkpoint,
    threads: int,
) -> None:
    stop = threading.Event()

    def stopped() -> None:
        if stop.is_set():
            raise _Stopped()

    executor = ThreadPoolExecutor(max_workers=threads, thread_name_prefix="study-check")
    try:
        futures = {executor.submit(job, item, stopped): item for item in items}
        while futures:
            check()
            finished, _ = wait(futures, timeout=0.5, return_when=FIRST_COMPLETED)
            for future in finished:
                if not done(futures.pop(future), future.result()):
                    return
    finally:
        stop.set()
        # Requests in flight end on their own timeouts; their late answers are discarded.
        executor.shutdown(wait=True, cancel_futures=True)


class StudyValidator:
    def __init__(
        self,
        settings: Settings,
        *,
        client: EuropePMCClient | None = None,
        cache: PostgresStudyCache | None = None,
        http: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self.client = client or EuropePMCClient(
            settings.europe_pmc_base_url,
            timeout_seconds=settings.europe_pmc_timeout_seconds,
            requests_per_second=settings.europe_pmc_max_requests_per_second,
        )
        self.cache = cache or PostgresStudyCache(get_pool)
        self.http = http or httpx.Client()

    def close(self) -> None:
        self.client.close()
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
            units, hits, searches_failed = self._search(recommendations, conditions, hooks, check)
            incomplete = incomplete or searches_failed
            unjudged = self._judge(recommendations, units, hits, found, hooks, check)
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
    ) -> tuple[list[_Unit], dict[str, CachedArticle], bool]:
        # The metadata of what was just found, in case the cache cannot be written.
        found_now: dict[str, CachedArticle] = {}
        herbs = {herb.id: herb for item in recommendations for herb in item.herbs}
        pairs = [(herb, condition) for herb in herbs.values() for condition in conditions]
        limit = self.settings.study_validation_max_articles_per_pair
        results: dict[tuple[int, str], list[str]] = {}
        failures = 0
        failed = False
        completed = 0
        hooks.progress("searching", 0, len(pairs))

        def search(pair: tuple[Herb, _Condition], stopped: Checkpoint) -> list[str] | None:
            herb, condition = pair
            key = self._cache_key(herb, condition)
            # A key already searched is never asked again.
            known = self.cache.pair(key) if key else None
            if known is not None:
                return known[:limit] if limit else known
            query = study_terms.search_query(
                study_terms.product_search_terms(herb), condition.terms
            )
            try:
                hits = self.client.search(query, limit, stopped)
            except EuropePMCError:
                return None
            self.cache.save_articles(hits)
            for hit in hits:
                found_now[hit.pmcid] = CachedArticle(
                    hit.pmcid, hit.title, hit.authors, hit.journal, hit.year, hit.abstract
                )
            pmcids = [hit.pmcid for hit in hits]
            if key:
                self.cache.save_pair(key, pmcids)
            return pmcids

        def searched(pair: tuple[Herb, _Condition], pmcids: list[str] | None) -> bool:
            nonlocal completed, failures, failed
            completed += 1
            hooks.progress("searching", completed, len(pairs))
            if pmcids is None:
                failed = True
                failures += 1
                return failures < MAX_FAILED_SEARCHES
            failures = 0
            results[(pair[0].id, pair[1].english)] = pmcids
            return True

        _run_pool(pairs, search, searched, check, REQUEST_THREADS)
        units: list[_Unit] = []
        for herb, condition in pairs:
            named_in = tuple(
                index
                for index, item in enumerate(recommendations)
                if any(other.id == herb.id for other in item.herbs)
            )
            for rank, pmcid in enumerate(results.get((herb.id, condition.english), [])):
                units.append(_Unit(herb, condition, pmcid, rank, named_in))
        # The best ranked articles of every product first, in case the time runs out.
        units.sort(key=lambda unit: unit.rank)
        return units, found_now, failed

    def _cache_key(self, herb: Herb, condition: _Condition) -> StudyKey | None:
        if condition.id is None:
            return None
        return StudyKey(self.settings.study_validation_model, condition.id, herb.id)

    # Fills `found` with a finding per article and recommendation; True when some could not be
    # judged.
    def _judge(
        self,
        recommendations: Sequence[_Recommendation],
        units: Sequence[_Unit],
        hits: Mapping[str, CachedArticle],
        found: Sequence[dict[str, StudyFinding]],
        hooks: StudyHooks,
        check: Checkpoint,
    ) -> bool:
        if not units:
            return False
        articles = {**hits, **self.cache.articles(sorted({u.pmcid for u in units}))}
        units = [unit for unit in units if unit.pmcid in articles]
        language = current_language()
        system = read_prompt(PROMPT_PATH, language)
        keys = {self._cache_key(unit.herb, unit.condition) for unit in units}
        stored = {key: self.cache.findings(key, language) for key in keys if key}

        def record(unit: _Unit, verdict: CachedVerdict | None) -> None:
            article = articles[unit.pmcid]
            finding = StudyFinding(
                StudyArticle(
                    article.pmcid, article.title, article.authors, article.journal, article.year
                ),
                None if verdict is None else verdict.support_percent,
                False if verdict is None else verdict.relevant,
                "" if verdict is None else verdict.summary,
                False if verdict is None else verdict.from_abstract,
            )
            for index in unit.recommendations:
                best = found[index].get(unit.pmcid)
                # One article found for several conditions keeps its strongest verdict.
                if best is None or _strength(finding) > _strength(best):
                    found[index][unit.pmcid] = finding

        pending = []
        for unit in units:
            key = self._cache_key(unit.herb, unit.condition)
            verdict = stored.get(key, {}).get(unit.pmcid) if key else None
            record(unit, verdict)
            # An article already known to have no text at all can never be judged.
            if verdict is None and articles[unit.pmcid].body != "":
                pending.append(unit)
        total, done = len(units), len(units) - len(pending)
        hooks.progress("analyzing", done, total)
        if not pending:
            return False
        check()
        hooks.release_report_model()
        hooks.prepare_study_model(self.settings.study_validation_model, check)
        hooks.progress("analyzing", done, total)

        locks: dict[str, threading.Lock] = {unit.pmcid: threading.Lock() for unit in pending}
        texts: dict[str, tuple[str, str, bool]] = {}
        model = threading.Semaphore(self.settings.study_validation_workers)

        def judge(unit: _Unit, stopped: Checkpoint) -> tuple[CachedVerdict | None, str | None]:
            stopped()
            # An article judged for several recommendations is downloaded once.
            with locks[unit.pmcid]:
                if unit.pmcid not in texts:
                    texts[unit.pmcid] = self._text(articles[unit.pmcid], stopped)
            text, kind, durable = texts[unit.pmcid]
            if not text:
                return None, None
            user = json.dumps(
                {
                    "product": {
                        "english": unit.herb.en,
                        "latin": unit.herb.latin,
                        "romanian": unit.herb.ro,
                    },
                    "condition": unit.condition.english,
                    "article_title": articles[unit.pmcid].title,
                    "article_text": text,
                },
                ensure_ascii=False,
            )
            with model:
                verdict = self._ask(system, user, stopped)
            if verdict is not None:
                verdict = replace(verdict, from_abstract=kind == "abstract")
                # An abstract standing in for a download that failed is not kept.
                key = self._cache_key(unit.herb, unit.condition)
                if durable and key:
                    self.cache.save_finding(key, language, unit.pmcid, verdict)
            return verdict, kind

        failures = 0
        unjudged = False

        def judged(unit: _Unit, answer: tuple[CachedVerdict | None, str | None]) -> bool:
            nonlocal done, failures, unjudged
            verdict, kind = answer
            done += 1
            record(unit, verdict)
            hooks.progress("analyzing", done, total)
            # An article without any text (a notice) is not a failure of the check.
            if kind is not None:
                unjudged = unjudged or verdict is None
                failures = 0 if verdict is not None else failures + 1
            if failures >= MAX_FAILED_VERDICTS:
                logger.warning("study_model_unavailable failures=%s", failures)
                return False
            return True

        threads = max(REQUEST_THREADS, self.settings.study_validation_workers)
        _run_pool(pending, judge, judged, check, threads)
        return unjudged

    # (text, kind, durable) of an article: its cached text, its Discussion and Conclusions, or the
    # abstract. Not durable when the download failed: the next report asks for the full text again.
    def _text(self, article: CachedArticle, stopped: Checkpoint) -> tuple[str, str, bool]:
        if article.body is not None:
            return article.body, article.source_kind or "sections", True
        try:
            xml = self.client.full_text(article.pmcid, stopped)
        except EuropePMCError:
            return article.abstract[:MAX_ARTICLE_CHARS], "abstract", False
        text = extract_sections(xml, MAX_ARTICLE_CHARS) if xml else ""
        kind = "sections" if text else "abstract"
        text = text or article.abstract[:MAX_ARTICLE_CHARS]
        self.cache.save_text(article.pmcid, text, kind)
        return text, kind, True

    # One verdict, asked twice at most; None when the model gives no valid one.
    def _ask(self, system: str, user: str, stopped: Checkpoint) -> CachedVerdict | None:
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
                "json_schema": {"name": "study_verdict", "schema": VERDICT_SCHEMA, "strict": True},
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
