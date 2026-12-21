"""Bilingual product safety by the local generation model, one product per request, then one
deterministic merge and filter per product and one write per language (plan 2026-12-11)."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import replace
from itertools import islice
from pathlib import Path
from typing import Any, cast
from uuid import uuid4

from backend.ai.client import AIUnavailable
from backend.ai.herb_association_rules import content_hash
from backend.ai.herb_product_safety import (
    BILINGUAL_VERSION,
    FILTER_VERSION,
    THINKING_TOKENS,
    BilingualResult,
    DropReason,
    Stage,
    batch_response_schema,
    bilingual_prompt,
    filter_result,
    project_language,
    run_semantic,
    safety_identity,
    serialize_batch,
    stage_cache_key,
    stage_semantic,
    validate_batch_response,
)
from backend.ai.herb_product_safety_dedup import exact_merge
from backend.ai.herb_product_safety_repository import ProductSafetyRepository
from backend.ai.herbs import Herb
from backend.ai.knowledge_links import Sampling
from backend.config import (
    SafetyScope,
    Settings,
    normalize_latin,
    parse_safety_scope,
    safety_vllm_choice,
)
from backend.core.language import LANGUAGES, language_scope
from backend.core.operation_context import OperationBudget, checkpoint, operation_budget
from backend.core.report_models import ReportModel
from scripts.herb_index_requests import index_batch, make_client, model_digest
from scripts.herb_safety_index import batch_progress

FILTER_REPORT = Path(__file__).resolve().parents[2] / "aiWork" / "herb_safety_filtered.json"
# Tokens are estimated from UTF-8 bytes, as everywhere else in the codebase.
BYTES_PER_TOKEN = 3
INPUT_RESERVE_TOKENS = 512
PRIORITY: tuple[Stage, ...] = ("ministral",)
# Products written to one language's run in one transaction.
WRITE_PRODUCTS = 100
# A request that fails transiently is repeated; the other failures (an invalid answer at
# temperature 0, the output or context limit) would repeat too.
REQUEST_ATTEMPTS = 3
LOCAL_RETRY_SECONDS = 5
# A local request normally lasts seconds, so a stalled server is detected long before the
# global cap: one product still fits at the slowest measured rate.
LOCAL_TIMEOUT_SECONDS = 360
RETRYABLE_REASONS = frozenset({"timeout", "unavailable", "rate_limited", "provider_failed"})
# An answer that breaks the envelope leaves only its own product unanswered.
INVALID_ANSWER_CODES = frozenset(
    {"HERB_PRODUCT_SAFETY_INVALID_RESPONSE", "HERB_PRODUCT_SAFETY_INVALID_MESSAGE"}
)


# A vLLM server has no weights digest; its identity is the catalog name, hashed to the length
# the tables require.
def vllm_digest(choice: str) -> str:
    return content_hash(["vllm", choice])


class _BudgetStop:
    """What a starting vLLM server asks whether to give up: the run's own checkpoint."""

    def requested(self) -> bool:
        checkpoint()
        return False


# Resolve the products to rebuild; a Latin name must match exactly one catalog row.
def resolve_scope(herbs: tuple[Herb, ...], scope: SafetyScope) -> tuple[Herb, ...]:
    if scope.mode == "all":
        return herbs
    if scope.mode == "first":
        return herbs[: scope.count]
    if scope.mode != "latin":
        raise ValueError("HERB_PRODUCT_SAFETY_EXTENSION_DISABLED")
    chosen: list[Herb] = []
    for name in scope.latins:
        matches = [herb for herb in herbs if normalize_latin(herb.latin) == name]
        if not matches:
            raise ValueError(f"HERB_PRODUCT_SAFETY_SCOPE_NOT_FOUND: {name}")
        if len(matches) > 1:
            raise ValueError(f"HERB_PRODUCT_SAFETY_SCOPE_AMBIGUOUS: {name}")
        chosen.append(matches[0])
    return tuple(sorted(chosen, key=lambda herb: herb.id))


# Every request must fit the stage's context beside its output allowance, before any request.
def check_input_fits(
    prompt: str, users: list[str], context_tokens: int, output_tokens: int
) -> None:
    allowed = context_tokens - output_tokens - INPUT_RESERVE_TOKENS
    for user in users:
        size = len(prompt.encode()) + len(user.encode())
        if -(-size // BYTES_PER_TOKEN) > allowed:
            raise ValueError("HERB_PRODUCT_SAFETY_BATCH_INPUT_TOO_LARGE")


class ExtensionCoordinator:
    def __init__(
        self,
        settings: Settings,
        repository: ProductSafetyRepository,
        *,
        counters: dict[str, Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
        limit: int | None = None,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.clock = clock
        # The popup's dataset size: the first `limit` products that still need the model are read,
        # their answers stay in the cache and nothing is written to a run or published.
        self.limit = limit
        self.counters = counters if counters is not None else {}
        self.scope = parse_safety_scope(settings.herb_safety_extension_products)
        if self.scope.mode == "off":
            raise ValueError("HERB_PRODUCT_SAFETY_EXTENSION_DISABLED")
        self.herbs = repository.read_products()
        self.targets = resolve_scope(self.herbs, self.scope)
        target_ids = {herb.id for herb in self.targets}
        self.outside = [herb for herb in self.herbs if herb.id not in target_ids]
        if not settings.herb_safety_generation_model:
            raise ValueError("HERB_PRODUCT_SAFETY_GENERATION_MODEL_MISSING")
        self.stages: tuple[Stage, ...] = ("ministral",)
        self.generation_settings = replace(
            settings, herb_association_ai_model=settings.herb_safety_generation_model
        )
        self.semantics = {stage: stage_semantic(settings, stage) for stage in self.stages}
        self.started: float | None = None
        self.finished: float | None = None
        self.counters.update(
            safety_source="model_knowledge_bilingual",
            safety_scope=self.scope.mode,
            safety_targets=len(self.targets),
            safety_products_total=len(self.herbs),
            safety_products_completed=0,
            safety_cache_hits=0,
            product_safety_ai_requests=0,
            safety_batches_completed=0,
            safety_context_tokens=settings.herb_safety_ai_context_tokens,
        )

    def progress_metrics(self) -> dict[str, Any] | None:
        if self.started is None:
            return None
        elapsed = (self.finished if self.finished is not None else self.clock()) - self.started
        return batch_progress(
            self.counters["safety_batches_completed"],
            self.counters.get("safety_batches"),
            elapsed,
        )

    def _pending(
        self, stage: Stage, digest: str | None
    ) -> tuple[dict[int, BilingualResult], list[Herb]]:
        cached = self.repository.cached_stage(self.targets, stage, self.semantics[stage], digest)
        return cached, [herb for herb in self.targets if herb.id not in cached]

    # The published answer of a product whose every active stage has answered: the stages merged
    # without exact duplicates, then the deterministic filters.
    def _product(
        self, answers: dict[Stage, dict[int, BilingualResult]], herb: Herb
    ) -> tuple[BilingualResult, int, list[tuple[DropReason, Any]]]:
        merged = exact_merge(
            [answers[stage][herb.id] for stage in PRIORITY if stage in self.stages]
        )
        result, dropped = filter_result(herb, merged.result(herb.id))
        return result, merged.removed, dropped

    def _report(self, dropped: dict[int, list[tuple[DropReason, Any]]]) -> None:
        by_id = {herb.id: herb for herb in self.targets}
        entries = [
            {
                "herb_id": herb_id,
                "latin": by_id[herb_id].latin,
                "ro": by_id[herb_id].ro,
                "dropped": [
                    {
                        "reason": reason,
                        "message_type": message.message_type,
                        "problem_en": message.problem_en,
                        "problem_ro": message.problem_ro,
                    }
                    for reason, message in items
                ],
            }
            for herb_id, items in dropped.items()
            if items
        ]
        FILTER_REPORT.parent.mkdir(parents=True, exist_ok=True)
        FILTER_REPORT.write_text(
            json.dumps(entries, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        reasons: dict[str, int] = {}
        for items in dropped.values():
            for reason, _ in items:
                reasons[reason] = reasons.get(reason, 0) + 1
        self.counters.update(safety_filtered=reasons, safety_filter_report=str(FILTER_REPORT))

    # Inventory only: no request is sent and the model digest is not verified.
    def analyze(self) -> dict[str, Any]:
        total = 0
        for stage in self.stages:
            digest = self.repository.stage_digest(stage, self.semantics[stage])
            cached, pending = self._pending(stage, digest) if digest else ({}, list(self.targets))
            total += len(pending)
            self.counters.update(
                {f"{stage}_cache_hits": len(cached), f"{stage}_batches": len(pending)}
            )
        self.counters.update(
            status="analyzed",
            safety_scope_products=len(self.targets),
            safety_outside_scope=len(self.outside),
            estimated_warning_requests=total,
            model_digest_verified=False,
        )
        return self.counters

    def prepare(
        self,
        *,
        client_factory: Callable[[Settings], Any] = make_client,
        digest_verifier: Callable[[Settings], str] = model_digest,
    ) -> dict[str, Any]:
        parent = copy_context()
        choice = safety_vllm_choice(self.settings)
        if choice is not None:

            def digest_verifier(_: Settings) -> str:
                return vllm_digest(choice)

        with operation_budget(
            OperationBudget(
                self.clock() + self.settings.herb_safety_build_timeout_seconds,
                self.clock,
                lambda: parent.run(checkpoint),
            )
        ):
            return self._prepare(client_factory, digest_verifier)

    # One pass per stage over every product that still needs it, then one merge, filter and
    # write. Each answer is cached as soon as it is valid, so a stop or a failure keeps every
    # answered product and the next run continues from there.
    def _prepare(
        self,
        client_factory: Callable[[Settings], Any],
        digest_verifier: Callable[[Settings], str],
    ) -> dict[str, Any]:
        settings = self.settings
        if not self.repository.extension_schema_available():
            raise ValueError("HERB_PRODUCT_SAFETY_EXTENSION_SCHEMA_MISSING")
        if self.outside:
            for language in LANGUAGES:
                with language_scope(language):
                    if not self.repository.has_active():
                        raise ValueError("HERB_PRODUCT_SAFETY_NO_ACTIVE_RUN")
        self.counters["progress_stage"] = "product_safety_cache"
        digest = digest_verifier(self.generation_settings)
        digests: dict[Stage, str | None] = {"ministral": digest}
        prompt = bilingual_prompt()
        answers: dict[Stage, dict[int, BilingualResult]] = {}
        for stage in self.stages:
            if content_hash(prompt) != self.semantics[stage]["prompt"]:
                raise ValueError("HERB_PRODUCT_SAFETY_CONFIGURATION_CHANGED")
            answers[stage], _ = self._pending(stage, digests[stage])
        self.counters["safety_cache_hits"] = sum(len(found) for found in answers.values())
        todo = [
            herb for herb in self.targets if any(herb.id not in answers[s] for s in self.stages)
        ]
        self.counters["safety_products_pending"] = len(todo)
        # Nothing left for the model: a run on part of the products has nothing to warm, and a run
        # on all of them costs no request, so it goes on and publishes like one.
        if self.limit is not None and not todo:
            self.limit = None
        chosen = todo[: self.limit] if self.limit is not None else list(self.targets)
        plan = {
            stage: [herb for herb in chosen if herb.id not in answers[stage]]
            for stage in self.stages
        }
        total = sum(len(herbs) for herbs in plan.values())
        if total > settings.herb_safety_ai_max_requests:
            raise ValueError("HERB_PRODUCT_SAFETY_REQUEST_LIMIT")
        check_input_fits(
            prompt,
            [serialize_batch([herb]) for herb in plan["ministral"]],
            settings.herb_safety_ai_context_tokens,
            settings.herb_safety_ai_max_output_tokens,
        )
        self.counters["safety_batches"] = total
        # Both runs exist before the first request, so a stopped run is continued by the next one.
        runs = (
            {}
            if self.limit is not None
            else {language: self._open_run(language, digest) for language in LANGUAGES}
        )
        if runs:
            self.counters.update(
                run_ids={language: run for language, (run, _) in runs.items()},
                run_id_ro=runs["ro"][0],
                run_id_en=runs["en"][0],
            )
        self.started = self.clock()
        self.counters["progress_stage"] = "product_safety"
        session = str(uuid4())
        choice = safety_vllm_choice(settings)
        for stage in self.stages:
            if not plan[stage]:
                continue
            if choice is not None:
                self._run_stage_vllm(
                    stage, plan[stage], answers[stage], digests[stage], prompt, choice
                )
            else:
                self._run_stage(
                    stage,
                    plan[stage],
                    answers[stage],
                    digests[stage],
                    prompt,
                    session,
                    client_factory,
                    digest_verifier,
                )
        self.finished = self.clock()
        if self.limit is not None:
            self.counters.update(status="warmed", progress_stage="ready")
            return self.counters
        self.counters["progress_stage"] = "safety_finalization"
        missing = [herb for herb in chosen if any(herb.id not in answers[s] for s in self.stages)]
        if missing:
            # Never published without its warnings (user's choice, review 2026-12-15, P6): the
            # products whose answer was cut or invalid are named, so the one that blocks is known.
            names = [f"{herb.id}:{herb.ro}" for herb in missing]
            self.counters["safety_missing_products"] = len(missing)
            self.counters["safety_missing_names"] = names
            raise ValueError(f"HERB_PRODUCT_SAFETY_PRODUCTS_MISSING:{','.join(names[:20])}")
        if total and digest_verifier(self.generation_settings) != digest:
            raise ValueError("HERB_PRODUCT_SAFETY_MODEL_CHANGED")
        for stage in self.stages:
            if stage_semantic(settings, stage) != self.semantics[stage]:
                raise ValueError("HERB_PRODUCT_SAFETY_CONFIGURATION_CHANGED")
        results: dict[int, BilingualResult] = {}
        dropped: dict[int, list[tuple[DropReason, Any]]] = {}
        duplicates = 0
        for herb in chosen:
            results[herb.id], removed, dropped[herb.id] = self._product(answers, herb)
            duplicates += removed
        self.counters["safety_exact_duplicates"] = duplicates
        self._report(dropped)
        self._write_products(chosen, results, runs, digests, digest)
        self.counters["safety_products_completed"] = len(results)
        for language, (run_id, semantic) in runs.items():
            with language_scope(language):
                self.repository.finish(run_id, self.herbs, semantic)
        self.counters.update(
            safety_products_completed=len(self.herbs),
            safety_complete=sum(r.status == "complete" for r in results.values()),
            safety_partial=sum(r.status != "complete" for r in results.values()),
            safety_warnings=sum(len(r.messages) for r in results.values()),
            progress_stage="ready",
        )
        return self.counters

    # Run one request again after a transient failure; the pause grows with each attempt.
    def _attempts(self, request: Callable[[], int], wait_seconds: int) -> int:
        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            try:
                return request()
            except AIUnavailable as exc:
                if attempt == REQUEST_ATTEMPTS or exc.reason not in RETRYABLE_REASONS:
                    raise
                self.counters["ai_request_retries"] = self.counters.get("ai_request_retries", 0) + 1
                time.sleep(wait_seconds * attempt)
                checkpoint()
        raise AssertionError("unreachable")

    # One product per request (D7). An invalid answer leaves its product uncached and is counted;
    # the run then fails at the end without publishing, and the next run asks only those again.
    def _run_stage(
        self,
        stage: Stage,
        herbs: list[Herb],
        answers: dict[int, BilingualResult],
        digest: str | None,
        prompt: str,
        session: str,
        client_factory: Callable[[Settings], Any],
        digest_verifier: Callable[[Settings], str],
    ) -> None:
        settings = self.settings
        request_settings = replace(
            self.generation_settings,
            herb_association_ai_context_tokens=settings.herb_safety_ai_context_tokens,
            herb_association_ai_timeout_seconds=min(
                LOCAL_TIMEOUT_SECONDS, self.generation_settings.herb_association_ai_timeout_seconds
            ),
        )
        output = settings.herb_safety_ai_max_output_tokens
        client = client_factory(request_settings)
        try:
            for number, herb in enumerate(herbs, 1):
                checkpoint()
                self.counters["product_safety_ai_requests"] += 1
                self.counters[f"{stage}_requests"] = self.counters.get(f"{stage}_requests", 0) + 1
                user = serialize_batch([herb])

                def request() -> int:
                    with index_batch(
                        request_settings,
                        run_id=session,
                        kind="product_safety",
                        batch=number,
                        batches=len(herbs),
                        system=prompt,
                        user=user,
                        max_tokens=output,
                        clock=self.clock,
                    ):
                        raw = client.complete_json(prompt, user, output)
                        checkpoint()
                        valid, invalid = validate_batch_response(raw, [herb.id])
                        # Do not cache a response under weights replaced during its request.
                        if digest_verifier(self.generation_settings) != digest:
                            raise ValueError("HERB_PRODUCT_SAFETY_MODEL_CHANGED")
                        saved = self.repository.save_stage(
                            stage,
                            [(herb, valid[herb.id])] if herb.id in valid else [],
                            self.semantics[stage],
                            digest,
                        )
                        answers.update(saved)
                    return len(invalid)

                try:
                    rejected = self._attempts(request, LOCAL_RETRY_SECONDS)
                except AIUnavailable as exc:
                    if exc.reason != "invalid_response":
                        raise
                    rejected = 1
                except ValueError as exc:
                    if str(exc) not in INVALID_ANSWER_CODES:
                        raise
                    rejected = 1
                self.counters["safety_rejected_products"] = (
                    self.counters.get("safety_rejected_products", 0) + rejected
                )
                self.counters["safety_batches_completed"] += 1
        finally:
            client.http.close()

    # A vLLM model answers `model.parallel` products at a time (plan 2026-12-11, P6). The worker
    # threads only ask and validate; this thread caches every answer as it arrives, so a stop or a
    # failure loses only the requests in flight. A transport failure is retried by the client.
    def _run_stage_vllm(
        self,
        stage: Stage,
        herbs: list[Herb],
        answers: dict[int, BilingualResult],
        digest: str | None,
        prompt: str,
        choice: ReportModel,
    ) -> None:
        from scripts.knowledge_model import KnowledgeModel

        output = self.settings.herb_safety_ai_max_output_tokens
        model = KnowledgeModel(self.settings, choice)

        def ask(herb: Herb) -> BilingualResult | None:
            answer = model.complete(
                prompt,
                serialize_batch([herb]),
                batch_response_schema([herb.id]),
                output,
                Sampling(0.0, 0.0, THINKING_TOKENS),
            )
            if answer.truncated:
                return None
            try:
                valid, _ = validate_batch_response(json.loads(answer.content), [herb.id])
            except json.JSONDecodeError:
                return None
            except ValueError as exc:
                if str(exc) not in INVALID_ANSWER_CODES:
                    raise
                return None
            return valid.get(herb.id)

        waiting = iter(herbs)
        pending: dict[Future[BilingualResult | None], Herb] = {}
        pool = ThreadPoolExecutor(model.parallel)
        try:
            with model.serving(cast(Any, _BudgetStop())):
                try:
                    while True:
                        checkpoint()
                        for herb in islice(waiting, model.parallel - len(pending)):
                            pending[pool.submit(ask, herb)] = herb
                            self.counters["product_safety_ai_requests"] += 1
                            name = f"{stage}_requests"
                            self.counters[name] = self.counters.get(name, 0) + 1
                        if not pending:
                            break
                        done, _ = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
                        for future in done:
                            herb = pending.pop(future)
                            result = future.result()
                            if result is None:
                                self.counters["safety_rejected_products"] = (
                                    self.counters.get("safety_rejected_products", 0) + 1
                                )
                            else:
                                answers.update(
                                    self.repository.save_stage(
                                        stage, [(herb, result)], self.semantics[stage], digest
                                    )
                                )
                            self.counters["safety_batches_completed"] += 1
                finally:
                    # Before the server stops: the requests still in flight are not retried.
                    model.abandon()
                    pool.shutdown(wait=False, cancel_futures=True)
        finally:
            model.close()

    # An unfinished run of the same inputs is continued; otherwise a new one is started.
    def _open_run(self, language: Any, digest: str) -> tuple[str, dict[str, Any]]:
        with language_scope(language):
            semantic = run_semantic(self.settings, language, self.stages)
            existing = self.repository.resumable_run(semantic, digest, self.herbs)
            run_id = existing or str(uuid4())
            self.repository.create_run(run_id, self.herbs, semantic, digest, existing is not None)
            self.repository.copy_active(run_id, [herb.id for herb in self.outside])
        self.counters[f"resumed_{language}"] = existing is not None
        return run_id, semantic

    # Each language's run gets its products in groups of WRITE_PRODUCTS, one transaction each.
    def _write_products(
        self,
        herbs: list[Herb],
        results: dict[int, BilingualResult],
        runs: dict[Any, tuple[str, dict[str, Any]]],
        digests: dict[Stage, str | None],
        digest: str,
    ) -> None:
        for language, (run_id, semantic) in runs.items():
            with language_scope(language):
                for start in range(0, len(herbs), WRITE_PRODUCTS):
                    checkpoint()
                    group = herbs[start : start + WRITE_PRODUCTS]
                    self.repository.save_results(
                        run_id,
                        [
                            (
                                herb,
                                project_language(
                                    herb.id,
                                    results[herb.id].status,
                                    results[herb.id].messages,
                                    language,
                                ),
                                content_hash(
                                    [
                                        safety_identity(herb),
                                        "merged",
                                        BILINGUAL_VERSION,
                                        FILTER_VERSION,
                                        language,
                                        [
                                            stage_cache_key(
                                                herb, self.semantics[stage], digests[stage]
                                            )
                                            for stage in self.stages
                                        ],
                                    ]
                                ),
                            )
                            for herb in group
                        ],
                        semantic,
                        digest,
                    )
