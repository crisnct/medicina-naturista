"""The scientific studies of the hypotheses of the links and of the dreams (plan
2026-12-26-studii-stiintifice-in-ipoteze): each product - condition pair of a hypothesis is checked
like a report's (study_validation, without EMA) into the same cache, behind the level's writing, and
read back from it when the hypothesis is shown. The hypothesis itself never changes, and only
catalog names leave the machine.

A study counts only after a second check with a larger local model (`CONFIRM_MODEL`), run apart
because both models do not fit on the GPU: the report's model alone counted wrong articles (rice
pollen causing rhinitis, tomato packaging for stretch marks; measured 2026-12-26). Its verdicts sit
in the same cache under its own name; a change of its prompt leaves the earlier ones standing until
the cache is cleared."""

from __future__ import annotations

import json
import logging
import queue
import threading
import time
from collections.abc import Callable, Hashable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

import httpx
import psycopg
from psycopg_pool import PoolTimeout

from backend.ai import study_terms
from backend.ai.db import get_pool
from backend.ai.herb_repository import HerbCatalogUnavailable, read_herbs
from backend.ai.herbs import Herb
from backend.ai.local_models import REPORT_MODELS
from backend.ai.study_validation import (
    MAX_ARTICLE_CHARS,
    MAX_OUTPUT_TOKENS,
    PROMPT_PATH,
    TRIAL_PROMPT_PATH,
    VERDICT_SCHEMA,
    StudyValidator,
    parse_verdict,
    result_articles,
)
from backend.config import Settings
from backend.core.contracts import (
    HypothesisPairStudies,
    HypothesisStudies,
    HypothesisStudy,
    StudyArticle,
    StudyHooks,
    StudySource,
)
from backend.core.language import Language, language_scope, read_prompt
from backend.integrations.clinical_trials import ClinicalTrial
from backend.integrations.ncbi import PubMedArticle
from backend.persistence.study_cache import (
    CachedArticle,
    CachedVerdict,
    PostgresStudyCache,
    StudyKey,
)

logger = logging.getLogger("naturist.studies")

# The kinds of the dreams' items that state something about a product and a condition; of the links'
# items only the hypotheses are checked (the user's decision 2026-12-26: not the connections).
DREAM_KINDS = frozenset({"hypothesis", "combination", "transfer", "population"})
# Pairs checked at once; each source keeps its own rate, whatever the number.
PAIR_WORKERS = 4
# A run waits for its checks while they advance, and gives up after this long without a pair
# finished (the user's reading of the plan's A9, 2026-12-26).
STALL_SECONDS = 600.0
# A source that failed this many pairs in a row is left alone for a while: its pairs stay unchecked.
SOURCE_FAILURES = 3
SOURCE_PAUSE_SECONDS = 300.0
# The second check: llama-server's model, its two slots, and a prompt answering on three axes.
CONFIRM_MODEL: Literal["llamacpp-qwen3.6:35b-a3b"] = "llamacpp-qwen3.6:35b-a3b"
CONFIRM_SLOTS = 2
CONFIRM_TIMEOUT_SECONDS = 600.0
CONFIRM_TOKENS = 400
CONFIRM_PROMPT_PATH = PROMPT_PATH.with_name("study_confirmation_system.md")
CONFIRM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "finding": {"type": "string", "maxLength": 300},
        "subject": {"type": "string", "enum": ["product", "mixture", "other"]},
        "target": {"type": "string", "enum": ["condition", "other"]},
        "effect": {"type": "string", "enum": ["benefit", "harm", "none"]},
    },
    "required": ["finding", "subject", "target", "effect"],
    "additionalProperties": False,
}


class LlamaServer(Protocol):
    def serve_llamacpp(self, served_model: str, checkpoint: Callable[[], None]) -> None: ...

    def stop_llamacpp(self) -> None: ...


# Whether an item is a hypothesis to check: a links' hypothesis, or a dreams' one (those carry the
# tribunal's label).
def checked_item(kind: str, attributes: Mapping[str, Any]) -> bool:
    if isinstance(attributes.get("tribunal"), str):
        return kind in DREAM_KINDS
    return kind == "hypothesis"


# The (product, condition) names of a hypothesis, from the catalog keys the chat filters by.
def item_pairs(attributes: Mapping[str, Any]) -> list[tuple[str, str]]:
    keys = [str(key) for key in attributes.get("keys") or []]
    products = [key.partition(":")[2] for key in keys if key.startswith("herb:")]
    conditions = [key.partition(":")[2] for key in keys if key.startswith("condition:")]
    return list(dict.fromkeys((product, name) for product in products for name in conditions))


def study_sources(settings: Settings) -> tuple[StudySource, ...]:
    enabled: tuple[tuple[StudySource, bool], ...] = (
        ("europe_pmc", settings.europe_pmc_enabled),
        ("pubmed", bool(settings.ncbi_api_key)),
        ("clinicaltrials", settings.clinicaltrials_enabled),
    )
    return tuple(source for source, on in enabled if on)


# One Romanian name can be several catalog products ("aloe" is three species): all are searched.
def _products_by_name(herbs: Sequence[Herb]) -> dict[str, list[Herb]]:
    found: dict[str, list[Herb]] = {}
    for herb in herbs:
        if study_terms.product_search_terms(herb):
            found.setdefault(herb.ro, []).append(herb)
    return found


@dataclass
class _Pair:
    """One product name and condition as the cache holds them: the catalog products of the name, the
    condition's ID and names."""

    products: list[Herb]
    condition_id: int
    english: str
    synonyms: list[str]


@dataclass
class _Cached:
    """What the cache holds for the pairs of one page: the searches of each (condition, product),
    the articles they list, the verdicts given and the second check's."""

    searches: dict[tuple[int, int], dict[StudySource, list[str]]]
    trials: dict[str, ClinicalTrial]
    records: dict[str, PubMedArticle]
    europe: dict[str, CachedArticle]
    findings: dict[tuple[int, int], dict[str, CachedVerdict]]
    confirmations: dict[tuple[int, int], dict[str, CachedVerdict]]


def _read_cache(
    settings: Settings,
    cache: PostgresStudyCache,
    keys: Sequence[tuple[int, int]],
    language: Language,
) -> _Cached:
    limit = settings.study_validation_max_articles_per_pair or None
    searches = cache.searches(settings.study_validation_model, keys)
    listed = {
        source: sorted({i for lists in searches.values() for i in lists.get(source, [])[:limit]})
        for source in study_sources(settings)
    }
    trial_ids = listed.get("clinicaltrials", [])
    trials = cache.trials(trial_ids) if trial_ids else {}
    pmids = set(listed.get("pubmed", []))
    if settings.ncbi_api_key:
        for lists in searches.values():
            pmids.update(_trial_pmids(lists, trials, settings))
    records = cache.pubmed_articles(sorted(pmids)) if pmids else {}
    pmcids = set(listed.get("europe_pmc", [])) | {r.pmcid for r in records.values() if r.pmcid}
    europe = cache.articles(sorted(pmcids)) if pmcids else {}
    findings = cache.findings_of(settings.study_validation_model, keys, language)
    confirmations = cache.findings_of(CONFIRM_MODEL, keys, language)
    return _Cached(searches, trials, records, europe, findings, confirmations)


# The PubMed IDs of the articles with the results of a pair's listed trials.
def _trial_pmids(
    lists: Mapping[StudySource, list[str]],
    trials: Mapping[str, ClinicalTrial],
    settings: Settings,
) -> dict[str, int]:
    limit = settings.study_validation_max_articles_per_pair
    found = [trials[i] for i in lists.get("clinicaltrials", [])[: limit or None] if i in trials]
    return result_articles(found, limit)


# The articles listed for one (condition, product), by the key of their verdicts, and whether every
# one of them was read into the cache. An article without any text can never be judged, so it is
# left out.
def _listed(
    lists: Mapping[StudySource, list[str]], cached: _Cached, settings: Settings
) -> tuple[dict[str, StudyArticle], bool]:
    limit = settings.study_validation_max_articles_per_pair or None
    articles: dict[str, StudyArticle] = {}
    complete = True

    def add(article: StudyArticle) -> None:
        known = articles.get(article.key)
        if known is None:
            articles[article.key] = article
        else:
            articles[article.key] = replace(
                known,
                pmid=known.pmid or article.pmid,
                nct_ids=tuple(sorted({*known.nct_ids, *article.nct_ids})),
            )

    for pmcid in lists.get("europe_pmc", [])[:limit]:
        stored = cached.europe.get(pmcid)
        if stored is None:
            complete = False
        elif stored.body != "":
            add(StudyArticle(pmcid, stored.title, stored.authors, stored.journal, stored.year))

    # Each PubMed ID with the trials it reports the results of.
    pmids: dict[str, tuple[str, ...]] = dict.fromkeys(lists.get("pubmed", [])[:limit], ())
    if settings.ncbi_api_key:
        for pmid in _trial_pmids(lists, cached.trials, settings):
            pmids[pmid] = tuple(
                sorted(
                    i
                    for i in lists.get("clinicaltrials", [])
                    if i in cached.trials and pmid in cached.trials[i].result_pmids
                )
            )
    for pmid, nct_ids in pmids.items():
        record = cached.records.get(pmid)
        if record is None:
            complete = False
            continue
        stored = cached.europe.get(record.pmcid) if record.pmcid else None
        if stored is not None and stored.body == "":
            continue
        if not record.pmcid and not record.abstract:
            continue
        add(
            StudyArticle(
                record.pmcid,
                record.title,
                record.authors,
                record.journal,
                record.year,
                pmid,
                nct_ids,
            )
        )

    for nct_id in lists.get("clinicaltrials", [])[:limit]:
        trial = cached.trials.get(nct_id)
        if trial is None:
            complete = False
        elif trial.body:
            add(
                StudyArticle(
                    "",
                    trial.title,
                    trial.sponsor,
                    "ClinicalTrials.gov",
                    trial.year,
                    nct_ids=(nct_id,),
                )
            )
    return articles, complete


def _stronger(new: CachedVerdict, old: CachedVerdict) -> bool:
    return (new.relevant, new.support_percent) > (old.relevant, old.support_percent)


# Whether the first model's verdict says the article supports the pair, as in a report.
def _passes(verdict: CachedVerdict, settings: Settings) -> bool:
    return verdict.relevant and verdict.support_percent >= settings.study_validation_support_percent


# The articles one catalog product's cache lists for a condition, from the enabled sources.
def _product_articles(
    key: tuple[int, int], cached: _Cached, settings: Settings
) -> tuple[dict[str, StudyArticle], bool]:
    sources = study_sources(settings)
    lists = cached.searches.get(key, {})
    searched = bool(sources) and all(source in lists for source in sources)
    lists = {source: ids for source, ids in lists.items() if source in sources}
    articles, complete = _listed(lists, cached, settings)
    return articles, searched and complete


def _pair_studies(
    pair: _Pair, name: str, condition: str, cached: _Cached, settings: Settings
) -> tuple[HypothesisPairStudies, list[str]]:
    checked = True
    best: dict[str, tuple[StudyArticle, CachedVerdict]] = {}
    for herb in pair.products:
        key = (pair.condition_id, herb.id)
        articles, complete = _product_articles(key, cached, settings)
        checked = checked and complete
        findings = cached.findings.get(key, {})
        confirmations = cached.confirmations.get(key, {})
        for article_id, article in articles.items():
            verdict = findings.get(article_id)
            if verdict is None:
                checked = False
            elif _passes(verdict, settings):
                confirmation = confirmations.get(article_id)
                if confirmation is None:
                    checked = False
                elif confirmation.relevant and (
                    article_id not in best or _stronger(verdict, best[article_id][1])
                ):
                    best[article_id] = (article, verdict)
    supporting = sorted(
        ((article_id, *found) for article_id, found in best.items()),
        key=lambda item: (-item[2].support_percent, item[0]),
    )
    studies: list[HypothesisStudy] = [
        {
            "title": article.title,
            "year": article.year,
            "journal": article.journal,
            "links": [{"source": source, "url": url} for source, url in article.links],
            "supportPercent": verdict.support_percent,
            "summary": verdict.summary,
        }
        for _, article, verdict in supporting
    ]
    return (
        {"product": name, "condition": condition, "checked": checked, "studies": studies},
        [article_id for article_id, _, _ in supporting],
    )


def read_studies(
    settings: Settings,
    items: Mapping[int, Mapping[str, Any]],
    language: Language,
    cache: PostgresStudyCache | None = None,
) -> dict[int, HypothesisStudies]:
    """The studies of the hypotheses given by their attributes, from the cache alone; an item
    without a product and a condition of the catalog has none. A read that fails leaves the
    hypotheses without them."""
    wanted = {item_id: item_pairs(attributes) for item_id, attributes in items.items()}
    names = {pair for pairs in wanted.values() for pair in pairs}
    if not names:
        return {}
    try:
        with get_pool().connection() as connection:
            products = _products_by_name(read_herbs(connection))
            conditions = study_terms.catalog_conditions(
                connection, sorted({condition for _, condition in names})
            )
    except (psycopg.Error, PoolTimeout, HerbCatalogUnavailable) as error:
        logger.warning("hypothesis_studies_read_failed type=%s", type(error).__name__)
        return {}
    pairs = {
        (name, condition): _Pair(products[name], *conditions[condition])
        for name, condition in names
        if name in products and condition in conditions
    }
    if not pairs:
        return {}
    keys = sorted({(p.condition_id, herb.id) for p in pairs.values() for herb in p.products})
    cached = _read_cache(settings, cache or PostgresStudyCache(get_pool), keys, language)
    result: dict[int, HypothesisStudies] = {}
    for item_id, item_names in wanted.items():
        shown: list[HypothesisPairStudies] = []
        articles: set[str] = set()
        for name, condition in item_names:
            pair = pairs.get((name, condition))
            if pair is None:
                continue
            label = name if language == "ro" else pair.products[0].en or name
            condition_label = condition if language == "ro" else pair.english
            found, article_ids = _pair_studies(pair, label, condition_label, cached, settings)
            shown.append(found)
            articles.update(article_ids)
        if shown:
            state: Literal["supported", "none", "unchecked"] = "unchecked"
            if articles:
                state = "supported"
            elif all(pair["checked"] for pair in shown):
                state = "none"
            result[item_id] = {"state": state, "count": len(articles), "pairs": shown}
    return result


class _Abandoned(Exception):
    pass


@dataclass
class _Candidate:
    """An article the first model counts for a pair, to be confirmed: once for all the catalog
    products of the name it was counted under."""

    condition_id: int
    english: str
    product: str
    article_id: str
    title: str
    text: str
    from_abstract: bool
    registry: bool
    herbs: list[Herb] = field(default_factory=list)


# (title, text, judged from the abstract, registry entry) of a listed article, as the first model
# read it.
def _text_of(article: StudyArticle, cached: _Cached) -> tuple[str, str, bool, bool]:
    if article.from_registry:
        trial = cached.trials[article.nct_ids[0]]
        return article.title, trial.body or "", False, True
    stored = cached.europe.get(article.pmcid) if article.pmcid else None
    if stored is not None and stored.body:
        return article.title, stored.body, stored.source_kind == "abstract", False
    record = cached.records.get(article.pmid) if article.pmid else None
    abstract = (stored.abstract if stored else "") or (record.abstract if record else "")
    return article.title, abstract[:MAX_ARTICLE_CHARS], True, False


@dataclass
class _Item:
    pending: set[tuple[str, str]] = field(default_factory=set)
    failed: bool = False


class StudyQueue:
    """The checks of a run's hypotheses, behind its writing: each product - condition pair once, a
    few pairs at a time, every source at its own rate. The judging model is the level's own, so the
    level keeps its server up until `finish` returns. `stopped` ends every request: what was saved
    stays."""

    def __init__(
        self,
        settings: Settings,
        language: Language,
        stopped: Callable[[], bool],
        validator: StudyValidator | None = None,
    ) -> None:
        self._settings = settings
        self._language: Language = language
        self._stopped = stopped
        self._validator = validator or StudyValidator(replace(settings, ema_enabled=False))
        self._cache = PostgresStudyCache(get_pool)
        # Every pair submitted, for the second check; (confirmed, to confirm) of that check.
        self._pairs: set[tuple[str, str]] = set()
        self._confirmed = 0
        self._candidate_count = 0
        with get_pool().connection() as connection:
            self._products = _products_by_name(read_herbs(connection))
        self._conditions: dict[str, tuple[int, str, list[str]] | None] = {}
        self._lock = threading.Lock()
        self._closed = threading.Event()
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._items: dict[Hashable, _Item] = {}
        # The pairs not finished, with the hypotheses waiting for each; the finished ones with
        # whether they were checked whole.
        self._open: dict[tuple[str, str], list[_Item]] = {}
        self._done: dict[tuple[str, str], bool] = {}
        self._checked = 0
        self._last_finished = time.monotonic()
        self._failures: dict[StudySource, int] = {}
        self._paused: dict[StudySource, float] = {}
        self._workers = [
            threading.Thread(target=self._work, name=f"hypothesis-studies-{n}", daemon=True)
            for n in range(PAIR_WORKERS)
        ]
        for worker in self._workers:
            worker.start()

    # (hypotheses checked, hypotheses to check).
    @property
    def progress(self) -> tuple[int, int]:
        with self._lock:
            return self._checked, len(self._items)

    # One hypothesis, under a name that stays the same: it is counted once.
    def submit(self, name: Hashable, attributes: Mapping[str, Any]) -> None:
        pairs = [pair for pair in item_pairs(attributes) if self._known(pair)]
        if not pairs:
            return
        with self._lock:
            if name in self._items:
                return
            item = self._items[name] = _Item()
            self._pairs.update(pairs)
            for pair in pairs:
                if pair in self._done:
                    item.failed = item.failed or not self._done[pair]
                    continue
                if pair not in self._open:
                    self._open[pair] = []
                    self._queue.put(pair)
                self._open[pair].append(item)
                item.pending.add(pair)
            if not item.pending and not item.failed:
                self._checked += 1

    def _known(self, pair: tuple[str, str]) -> bool:
        product, condition = pair
        if product not in self._products:
            return False
        if condition not in self._conditions:
            with get_pool().connection() as connection:
                found = study_terms.catalog_conditions(connection, [condition])
            self._conditions[condition] = found.get(condition)
        return self._conditions[condition] is not None

    # Waits for the checks submitted, calling `tick` about every second. Returns when they are all
    # done, at a stop, or when none finished for STALL_SECONDS.
    def finish(self, tick: Callable[[], None]) -> None:
        with self._lock:
            self._last_finished = time.monotonic()
        while not self._stopped():
            with self._lock:
                waiting = len(self._open)
                stalled = time.monotonic() - self._last_finished
            if not waiting:
                break
            if stalled > STALL_SECONDS:
                logger.warning("hypothesis_studies_stalled pairs_left=%s", waiting)
                break
            tick()
            time.sleep(1.0)
        checked, total = self.progress
        logger.info("hypothesis_studies_finished checked=%s total=%s", checked, total)

    # (articles confirmed, articles to confirm) of the second check.
    @property
    def confirmations(self) -> tuple[int, int]:
        return self._confirmed, self._candidate_count

    # The second check of everything the first model counts for the pairs submitted and it has not
    # confirmed yet. `aside` takes the caller's own model server off the GPU, entered only when
    # there is something to confirm; llama-server is stopped before it is left. A failure of the
    # check leaves the articles for a later run; one of `aside` is the caller's.
    def confirm(
        self,
        server: LlamaServer,
        aside: Callable[[], AbstractContextManager[None]],
        stopped: Callable[[], bool],
        tick: Callable[[], None],
    ) -> None:
        def checkpoint() -> None:
            if stopped():
                raise _Abandoned()

        try:
            candidates = self._candidates()
        except Exception:
            logger.warning("hypothesis_studies_confirm_failed", exc_info=True)
            return
        if not candidates or stopped():
            return
        with self._lock:
            self._candidate_count += len(candidates)
        tick()
        with aside():
            try:
                server.serve_llamacpp(REPORT_MODELS[CONFIRM_MODEL].model, checkpoint)
                self._confirm_all(candidates, checkpoint, tick)
            except _Abandoned:
                logger.info("hypothesis_studies_confirm_stopped done=%s of=%s", *self.confirmations)
            except Exception:
                logger.warning("hypothesis_studies_confirm_failed", exc_info=True)
            finally:
                server.stop_llamacpp()
        logger.info("hypothesis_studies_confirmed done=%s of=%s", *self.confirmations)

    def _candidates(self) -> list[_Candidate]:
        with self._lock:
            pairs = [(pair, self._conditions[pair[1]]) for pair in sorted(self._pairs)]
        keys = sorted(
            {
                (found[0], herb.id)
                for pair, found in pairs
                if found
                for herb in self._products[pair[0]]
            }
        )
        if not keys:
            return []
        cached = _read_cache(self._settings, self._cache, keys, self._language)
        candidates: dict[tuple[tuple[str, str], str], _Candidate] = {}
        for pair, condition in pairs:
            if condition is None:
                continue
            condition_id, english, _ = condition
            for herb in self._products[pair[0]]:
                key = (condition_id, herb.id)
                articles, _ = _product_articles(key, cached, self._settings)
                for article_id, article in articles.items():
                    verdict = cached.findings.get(key, {}).get(article_id)
                    if (
                        verdict is None
                        or not _passes(verdict, self._settings)
                        or article_id in cached.confirmations.get(key, {})
                    ):
                        continue
                    candidate = candidates.get((pair, article_id))
                    if candidate is None:
                        candidate = candidates[(pair, article_id)] = _Candidate(
                            condition_id,
                            english,
                            pair[0],
                            article_id,
                            *_text_of(article, cached),
                        )
                    candidate.herbs.append(herb)
        return list(candidates.values())

    def _confirm_all(
        self,
        candidates: Sequence[_Candidate],
        checkpoint: Callable[[], None],
        tick: Callable[[], None],
    ) -> None:
        prompts = (
            read_prompt(PROMPT_PATH, self._language),
            read_prompt(TRIAL_PROMPT_PATH, self._language),
            CONFIRM_PROMPT_PATH.read_text(encoding="utf-8"),
        )
        pool = ThreadPoolExecutor(CONFIRM_SLOTS, thread_name_prefix="study-confirm")
        with httpx.Client(timeout=CONFIRM_TIMEOUT_SECONDS) as http:
            try:
                futures = {
                    pool.submit(self._confirm_one, http, prompts, candidate, checkpoint): candidate
                    for candidate in candidates
                }
                for future in as_completed(futures):
                    checkpoint()
                    candidate, verdict = futures[future], future.result()
                    if verdict is not None:
                        for herb in candidate.herbs:
                            key = StudyKey(CONFIRM_MODEL, candidate.condition_id, herb.id)
                            self._cache.save_confirmation(
                                key, self._language, candidate.article_id, verdict
                            )
                    with self._lock:
                        self._confirmed += 1
                    tick()
            finally:
                pool.shutdown(cancel_futures=True)

    # The report's question again, then the one on three axes; the article counts when both accept
    # it. None when the model gives no valid answer.
    def _confirm_one(
        self,
        http: httpx.Client,
        prompts: tuple[str, str, str],
        candidate: _Candidate,
        checkpoint: Callable[[], None],
    ) -> CachedVerdict | None:
        report_prompt, trial_prompt, strict_prompt = prompts
        english = sorted({herb.en for herb in candidate.herbs})
        latin = sorted({herb.latin for herb in candidate.herbs})
        document = "trial" if candidate.registry else "article"
        try:
            checkpoint()
            answer = self._complete(
                http,
                trial_prompt if candidate.registry else report_prompt,
                {
                    "product": {
                        "english": ", ".join(english),
                        "latin": ", ".join(latin),
                        "romanian": candidate.product,
                    },
                    "condition": candidate.english,
                    f"{document}_title": candidate.title,
                    f"{document}_text": candidate.text,
                },
                VERDICT_SCHEMA,
                MAX_OUTPUT_TOKENS,
            )
            verdict = parse_verdict(answer)
            checkpoint()
            axes = json.loads(
                self._complete(
                    http,
                    strict_prompt,
                    {
                        "product": {
                            "english": english,
                            "latin": latin,
                            "romanian": candidate.product,
                        },
                        "condition": candidate.english,
                        "article_title": candidate.title,
                        "article_text": candidate.text,
                    },
                    CONFIRM_SCHEMA,
                    CONFIRM_TOKENS,
                )
            )
            found = (axes["subject"], axes["target"], axes["effect"])
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
            logger.warning("study_confirmation_failed type=%s", type(error).__name__)
            return None
        return replace(
            verdict,
            relevant=verdict.relevant and found == ("product", "condition", "benefit"),
            from_abstract=candidate.from_abstract,
        )

    def _complete(
        self,
        http: httpx.Client,
        system: str,
        message: Mapping[str, Any],
        schema: Mapping[str, Any],
        tokens: int,
    ) -> str:
        response = http.post(
            f"{self._settings.llamacpp_api_base}/chat/completions",
            json={
                "model": REPORT_MODELS[CONFIRM_MODEL].model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": json.dumps(message, ensure_ascii=False)},
                ],
                "temperature": 0,
                "max_tokens": tokens,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "study_check", "schema": schema, "strict": True},
                },
            },
        )
        response.raise_for_status()
        return str(response.json()["choices"][0]["message"]["content"])

    # Abandons what is left; the requests in flight end on their own.
    def close(self) -> None:
        self._closed.set()
        for worker in self._workers:
            worker.join(timeout=5.0)
        self._validator.close()

    def _checkpoint(self) -> None:
        if self._closed.is_set() or self._stopped():
            raise _Abandoned()

    def _work(self) -> None:
        with language_scope(self._language):
            while not self._closed.is_set():
                try:
                    pair = self._queue.get(timeout=0.5)
                except queue.Empty:
                    continue
                checked = False
                try:
                    self._checkpoint()
                    checked = self._check(pair)
                except _Abandoned:
                    return
                except Exception:
                    logger.warning("hypothesis_studies_check_failed", exc_info=True)
                self._finished(pair, checked)

    def _finished(self, pair: tuple[str, str], checked: bool) -> None:
        with self._lock:
            self._done[pair] = checked
            self._last_finished = time.monotonic()
            for item in self._open.pop(pair, []):
                item.pending.discard(pair)
                item.failed = item.failed or not checked
                if not item.pending and not item.failed:
                    self._checked += 1

    # True when every source answered and every article got its verdict.
    def _check(self, pair: tuple[str, str]) -> bool:
        product, condition = pair
        found = self._conditions[condition]
        assert found is not None
        now = time.monotonic()
        with self._lock:
            down = {source for source, until in self._paused.items() if until > now}
        hooks = StudyHooks(
            checkpoint=self._checkpoint,
            time_left=lambda: float("inf"),
            progress=lambda phase, done, total, sources: None,
            release_report_model=lambda: None,
            prepare_study_model=lambda model, check: None,
        )
        failed, unjudged = self._validator.check_pairs(*found, self._products[product], hooks, down)
        with self._lock:
            for source in self._validator.sources:
                if source in down:
                    continue
                if source not in failed:
                    self._failures[source] = 0
                    continue
                self._failures[source] = self._failures.get(source, 0) + 1
                if self._failures[source] >= SOURCE_FAILURES:
                    self._paused[source] = time.monotonic() + SOURCE_PAUSE_SECONDS
                    self._failures[source] = 0
                    logger.warning("hypothesis_studies_source_paused source=%s", source)
        return not failed and not unjudged
