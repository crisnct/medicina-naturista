"""The requests of the levels that ask a cloud model (levels 8 and 9): the client of DeepSeek's
Responses API, the parallel sending with its retries and stop, and the progress of the run.

Both levels send only catalog names, never the corpus. A level builds its own jobs and takes each
answer on the build's thread, which alone uses the database.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any

import httpx

from backend.ai.herb_substance_repository import SubstanceRepository
from backend.ai.herb_substances import MAX_OUTPUT_TOKENS
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.config import Settings
from backend.core.errors import ApplicationError
from backend.core.report_models import REPORT_MODELS, ReportModel
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

# Requests in flight at once.
WORKERS = 4
# Seconds between two writes of the progress.
PROGRESS_SECONDS = 5.0
# A request of 25 products or 40 substances answers in under 20 s; one that takes minutes is lost.
REQUEST_TIMEOUT = httpx.Timeout(180.0, connect=10.0)
# A refused or failed request (the provider's limit, a server error, the network) is sent again
# after these seconds; then the run fails and the next start continues it from the cache.
RETRY_SECONDS = (5.0, 20.0)
RETRY_STATUSES = frozenset({408, 409, 429, 500, 502, 503, 504})


@dataclass
class CloudClient:
    """The model's Responses API: one JSON object per request, no reasoning (the user's decision
    D12 of level 8). Only the key's presence is ever logged."""

    settings: Settings
    model: ReportModel

    def ask(self, system: str, user: str) -> tuple[str, dict[str, Any]]:
        payload = {
            "model": REPORT_MODELS[self.model].model,
            "reasoning": {"effort": "none"},
            "input": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "text": {"format": {"type": "json_object"}},
            "max_output_tokens": MAX_OUTPUT_TOKENS,
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.settings.deepseek_api_key()}",
        }
        url = f"{self.settings.deepseek_api_base}/responses"
        failure = ""
        for delay in (*RETRY_SECONDS, None):
            try:
                response = httpx.post(url, headers=headers, json=payload, timeout=REQUEST_TIMEOUT)
            except httpx.HTTPError as exc:
                failure, again = type(exc).__name__, True
            else:
                if response.status_code < 400:
                    return _output(response)
                failure = f"HTTP {response.status_code}"
                again = response.status_code in RETRY_STATUSES
            if delay is None or not again:
                break
            logger.warning("knowledge_cloud_retry failure=%s seconds=%s", failure, delay)
            time.sleep(delay)
        raise ApplicationError(
            "KNOWLEDGE_MODEL_UNAVAILABLE", f"{self.model} did not answer: {failure}"
        )


# The text of the answer and its token usage. A body that is not the API's is an empty answer,
# which the validation then rejects like any other.
def _output(response: httpx.Response) -> tuple[str, dict[str, Any]]:
    try:
        body = response.json()
    except ValueError:
        return "", {}
    if not isinstance(body, dict):
        return "", {}
    text = "".join(
        str(block.get("text", ""))
        for item in body.get("output") or ()
        if isinstance(item, dict) and item.get("type") == "message"
        for block in item.get("content") or ()
        if isinstance(block, dict) and block.get("type") == "output_text"
    )
    usage = body.get("usage")
    return text, usage if isinstance(usage, dict) else {}


@dataclass(frozen=True)
class CloudJob:
    sample: int
    # The products, or the substance keys, of the request.
    units: tuple[Any, ...]
    system: str
    user: str


@dataclass
class CloudBuild:
    repository: KnowledgeRepository
    store: SubstanceRepository
    client: CloudClient
    run_id: int
    counters: dict[str, Any]
    stop: StopSignal | None
    units_done: int = 0
    units_total: int = 0
    _written: float = 0.0

    def write(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._written < PROGRESS_SECONDS:
            return
        self._written = now
        self.repository.start_run(self.run_id, self.units_total, self.units_done)
        self.repository.progress(self.run_id, self.units_done, self.counters)

    # Sends the jobs, WORKERS at a time; `handle` takes each answer on this thread, which alone
    # uses the database. On a stop no new request starts and those in flight are still taken.
    def send(self, jobs: Sequence[CloudJob], handle: Callable[[CloudJob, str], None]) -> None:
        if not jobs:
            return
        stopping = False
        with ThreadPoolExecutor(WORKERS) as pool:
            waiting: dict[Future[tuple[str, dict[str, Any]]], CloudJob] = {
                pool.submit(self.client.ask, job.system, job.user): job for job in jobs
            }
            try:
                while waiting:
                    finished, _ = wait(waiting, timeout=1.0, return_when=FIRST_COMPLETED)
                    for future in finished:
                        job = waiting.pop(future)
                        text, usage = future.result()
                        self.counters["requests"] = int(self.counters.get("requests", 0)) + 1
                        for name in ("input_tokens", "output_tokens"):
                            if isinstance(usage.get(name), int):
                                self.counters[name] = int(self.counters.get(name, 0)) + usage[name]
                        handle(job, text)
                        self.write()
                    if not stopping and self.stop is not None and self.stop.requested():
                        stopping = True
                        for future in [future for future in waiting if future.cancel()]:
                            del waiting[future]
            finally:
                for future in waiting:
                    future.cancel()
        if stopping:
            raise BuildStopped()

    def invalid(self) -> None:
        self.counters["invalid_requests"] = int(self.counters.get("invalid_requests", 0)) + 1


def chunks(items: Sequence[Any], size: int) -> list[tuple[Any, ...]]:
    return [tuple(items[start : start + size]) for start in range(0, len(items), size)]
