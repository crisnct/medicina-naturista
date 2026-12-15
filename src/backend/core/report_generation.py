"""Process-owned execution; session admission bounds the executor's pending work."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import cast

import httpx

from backend.ai.client import AIUnavailable
from backend.ai.report_validation import ReportValidationError
from backend.core.contracts import (
    ReportModel,
    ReportModelRuntime,
    ResourceCheck,
    ResourceDecision,
)
from backend.core.conversation import ConversationService, evidence_above
from backend.core.errors import ApplicationError, OperationCancelled
from backend.core.language import language_scope
from backend.core.models import SessionData, SessionOperation
from backend.core.report_batches import REPORT_GENERATION_WORKERS
from backend.core.report_metrics import validate_min_score
from backend.core.sessions import SessionStore
from backend.core.texts import tr

logger = logging.getLogger("naturist.reports")

# How long a job waits for the user's answer to a memory warning before it fails.
RESOURCE_DECISION_SECONDS = 600.0


# The model of the last published report, kept in memory only: a restart forgets it.
@dataclass(frozen=True)
class LastReportModel:
    model: str
    effort: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"model": self.model, "effort": self.effort}


# The model that holds the GPU for one job: the report's, then the study check's.
class _JobModel:
    def __init__(
        self, service: ReportGenerationService, choice: str, operation: SessionOperation
    ) -> None:
        self.service = service
        self.operation = operation
        self.choice = choice
        self.current = choice

    def release(self) -> None:
        runtime = self.service.model_runtime
        if runtime is not None and self.current:
            runtime.release(cast(ReportModel, self.current))
        self.current = ""

    def prepare(self, model: ReportModel, checkpoint: Callable[[], None]) -> None:
        runtime = self.service.model_runtime
        if runtime is None:
            return
        # Recorded first: a failed or skipped warm-up is still given back by finish().
        self.current = model
        runtime.prepare(
            model,
            lambda stage: self.service.store.generation_model_stage(self.operation, stage),
            checkpoint,
        )


class ReportGenerationService:
    def __init__(
        self, store: SessionStore, model_runtime: ReportModelRuntime | None = None
    ) -> None:
        self.store = store
        self.model_runtime = model_runtime
        self.executor = ThreadPoolExecutor(
            max_workers=REPORT_GENERATION_WORKERS,
            thread_name_prefix="report-generation",
        )
        self._lock = threading.RLock()
        self._pending: deque[tuple[ConversationService, SessionOperation, int]] = deque()
        self._draining = False
        self._closed = False
        self._last_report: LastReportModel | None = None
        # The user's answers to memory warnings, by job; separate from _lock so that the worker
        # waiting for one never holds the lock the HTTP handlers need.
        self._decisions: dict[str, ResourceDecision] = {}
        self._decided = threading.Condition()
        self._clock = time.monotonic

    @property
    def last_report(self) -> LastReportModel | None:
        with self._lock:
            return self._last_report

    # A report is admitted, waits or runs: the GPU may be its model's.
    @property
    def busy(self) -> bool:
        with self._lock:
            return self._draining

    def start(
        self,
        conversation: ConversationService,
        session: SessionData,
        search_id: str,
        min_score: int,
        request_id: str,
        model_choice: str,
        effort: str | None = None,
        batch_max_chars: int | None = None,
        batch_workers: int | None = None,
        max_output_tokens: int | None = None,
        thinking_tokens: int | None = None,
    ) -> dict:
        validate_min_score(min_score)
        with self._lock:
            if self._closed:
                raise ApplicationError("SHUTTING_DOWN", tr("errors.application_shutting_down"), 503)
            self._prune_cancelled()
            # Capture the provider and evidence at admission, before joining the FIFO.
            provider = getattr(conversation.ai, "provider", None)
            job, operation = self.store.admit_generation(
                session,
                search_id,
                request_id,
                min_score,
                model_choice,
                getattr(provider, "name", "configured"),
                getattr(provider, "model", model_choice),
                effort,
                batch_max_chars,
                batch_workers,
                max_output_tokens,
                thinking_tokens,
            )
            if operation is None:
                return self.generation(session, job["jobId"])
            try:
                search = operation.snapshot.search
                assert search is not None
                evidence = evidence_above(search.evidence, min_score)
                if not evidence:
                    raise ApplicationError(
                        "NO_ELIGIBLE_FRAGMENTS",
                        tr("interface.generate_no_eligible_fragments"),
                        422,
                    )
                self._pending.append((conversation, operation, min_score))
                if not self._draining:
                    self.executor.submit(self._drain)
                    self._draining = True
            except Exception as exc:
                self._pending = deque(item for item in self._pending if item[1] is not operation)
                self.store.fail_generation(
                    operation,
                    getattr(exc, "code", "GENERATION_UNAVAILABLE"),
                    tr("errors.generation_start_failed"),
                )
                self.store.finish_operation(operation)
                if isinstance(exc, ApplicationError):
                    raise
                raise ApplicationError(
                    "GENERATION_UNAVAILABLE", tr("errors.generation_start_failed"), 503
                ) from None
            return self.generation(session, job["jobId"])

    def _prune_cancelled(self) -> None:
        pending: deque[tuple[ConversationService, SessionOperation, int]] = deque()
        for item in self._pending:
            try:
                self.store.checkpoint(item[1])
            except OperationCancelled:
                # No AI call exists for a queued job, so its slot can be released now.
                self.store.finish_operation(item[1])
            else:
                pending.append(item)
        self._pending = pending

    def generation(self, session: SessionData, job_id: str, *, cancel: bool = False) -> dict:
        with self._lock:
            self.store.generation(session, job_id, cancel=cancel)
            self._prune_cancelled()
            result = self.store.generation(session, job_id)
            result["queuePosition"] = next(
                (
                    index
                    for index, item in enumerate(self._pending, 1)
                    if item[1].operation_id == job_id
                ),
                None,
            )
            return result

    # Skips only the study check of a job that is running it; the report is still published.
    def skip_studies(self, session: SessionData, job_id: str) -> dict:
        self.store.skip_studies(session, job_id)
        return self.generation(session, job_id)

    # The user's answer to the memory test a job shows; only a job that is waiting for one takes it.
    def resource_decision(
        self, session: SessionData, job_id: str, decision: ResourceDecision
    ) -> dict:
        status = self.store.generation(session, job_id)
        if status.get("state") != "accepted" or status.get("stage") != "awaiting_resources":
            raise ApplicationError(
                "RESOURCE_DECISION_NOT_EXPECTED", tr("errors.resource_decision_not_expected"), 409
            )
        with self._decided:
            self._decisions[job_id] = decision
            self._decided.notify_all()
        logger.info("report_job_resource_decision job_id=%s decision=%s", job_id, decision)
        return self.generation(session, job_id)

    def _confirm_resources(
        self, operation: SessionOperation, check: ResourceCheck
    ) -> ResourceDecision:
        job_id = operation.operation_id
        with self._decided:
            self._decisions.pop(job_id, None)
        self.store.generation_resource_check(operation, check)
        deadline = self._clock() + RESOURCE_DECISION_SECONDS
        try:
            while True:
                # A cancel from the panel ends the wait here (OperationCancelled).
                self.store.checkpoint(operation)
                with self._decided:
                    decision = self._decisions.pop(job_id, None)
                    if decision is None:
                        self._decided.wait(timeout=1.0)
                        decision = self._decisions.pop(job_id, None)
                if decision is not None:
                    return decision
                if self._clock() >= deadline:
                    raise ApplicationError(
                        "COLIBRI_RESOURCES_TIMEOUT", tr("errors.colibri_resources_timeout"), 408
                    )
        finally:
            self.store.generation_resource_check(operation, None)

    def _drain(self) -> None:
        while True:
            with self._lock:
                self._prune_cancelled()
                if not self._pending:
                    self._draining = False
                    return
                conversation, operation, min_score = self._pending.popleft()
            # Run synchronously: the next item cannot start until this worker's finally.
            with language_scope(operation.snapshot.language):
                self._run(conversation, operation, min_score)

    def _run(
        self, conversation: ConversationService, operation: SessionOperation, min_score: int
    ) -> None:
        logger.info("report_job_started job_id=%s", operation.operation_id)
        job_model = _JobModel(self, getattr(conversation, "report_model_choice", ""), operation)
        try:
            self._prepare_model(conversation, operation)
            self.store.generation_stage(operation, "preparing")
            result = conversation.generate(
                operation.session,
                operation.search_id or "",
                min_score,
                admitted=operation,
                study_model=job_model,
            )
            if not result.cancelled:
                logger.info("report_job_finished job_id=%s", operation.operation_id)
                self._remember_published(operation)
        except OperationCancelled:
            pass
        except Exception as exc:
            code = getattr(exc, "code", "REPORT_GENERATION_FAILED")
            if isinstance(exc, AIUnavailable):
                code = {
                    "timeout": "AI_READ_TIMEOUT",
                    "rate_limited": "AI_RATE_LIMITED",
                    "invalid_response": "AI_RESPONSE_INVALID",
                    "output_limit": "AI_OUTPUT_LIMIT_EXCEEDED",
                    "context_limit": "AI_CONTEXT_LIMIT_EXCEEDED",
                    "repetition_limit": "AI_REPETITION_LIMIT_EXCEEDED",
                    "model_not_found": "AI_MODEL_NOT_FOUND",
                }.get(exc.reason, "AI_PROVIDER_UNAVAILABLE")
            elif isinstance(exc, httpx.TimeoutException):
                code = "AI_READ_TIMEOUT"
            elif isinstance(exc, ReportValidationError):
                code = "AI_RESPONSE_INVALID"
            # Stage identifies PDF/commit failures without exposing exception content.
            try:
                status = self.store.generation(operation.session, operation.operation_id)
            except ApplicationError:
                status = {}
            if status.get("stage") == "rendering_pdf":
                code = "PDF_GENERATION_FAILED"
            elif status.get("stage") == "publishing":
                code = "REPORT_COMMIT_FAILED"
            self.store.fail_generation(
                operation,
                code,
                exc.message
                if isinstance(exc, ApplicationError)
                else {
                    "AI_READ_TIMEOUT": tr("errors.ai_read_timeout"),
                    "AI_RATE_LIMITED": tr("errors.ai_rate_limited"),
                    "AI_RESPONSE_INVALID": tr("errors.ai_response_invalid_retry"),
                    "AI_OUTPUT_LIMIT_EXCEEDED": (tr("errors.ai_output_limit_guidance")),
                    "AI_MODEL_NOT_FOUND": (tr("errors.ollama_model_unavailable")),
                    "AI_CONTEXT_LIMIT_EXCEEDED": (tr("errors.ai_context_limit")),
                    "AI_REPETITION_LIMIT_EXCEEDED": tr("errors.ai_repetition_limit"),
                    "PDF_GENERATION_FAILED": tr("errors.pdf_failed"),
                    "REPORT_COMMIT_FAILED": tr("errors.report_commit_failed"),
                }.get(
                    code,
                    tr("errors.ai_generation_failed"),
                ),
            )
        finally:
            self.store.finish_operation(operation)
            logger.info("report_job_worker_finished job_id=%s", operation.operation_id)
            self._finish_model(job_model)

    # A finished generate may also be a "no fragment above the minimum score" reply; only a
    # published report counts.
    def _remember_published(self, operation: SessionOperation) -> None:
        try:
            status = self.store.generation(operation.session, operation.operation_id)
        except ApplicationError:
            return
        if status.get("state") != "succeeded" or not status.get("modelChoice"):
            return
        with self._lock:
            self._last_report = LastReportModel(status["modelChoice"], status.get("effort"))

    # Runs when the job leaves the queue, never at admission: a queued job with another model must
    # not disturb the report that is generating.
    def _prepare_model(
        self, conversation: ConversationService, operation: SessionOperation
    ) -> None:
        choice = getattr(conversation, "report_model_choice", "")
        if self.model_runtime is None or not choice:
            return
        self.model_runtime.prepare(
            cast(ReportModel, choice),
            lambda stage: self.store.generation_model_stage(operation, stage),
            lambda: self.store.checkpoint(operation),
            lambda check: self._confirm_resources(operation, check),
        )

    # After the job's slot is free, so the user sees the result while, for Colibri, Ollama starts
    # again. A failure here is the runtime's to log; it must not reach the finished job.
    def _finish_model(self, job_model: _JobModel) -> None:
        choice = job_model.current or job_model.choice
        if self.model_runtime is None or not choice:
            return
        self.model_runtime.finish(cast(ReportModel, choice))

    def close(self, *, wait: bool = True) -> None:
        with self._lock:
            self._closed = True
            for _, operation, _ in self._pending:
                operation.cancellation.set()
            self._prune_cancelled()
        self.executor.shutdown(wait=wait, cancel_futures=False)
