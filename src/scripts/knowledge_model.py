"""The local model the learning levels ask (KnowledgeModel): strict-JSON requests to vLLM or Ollama
and the vLLM server's life cycle through the llm-orchestrator."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import httpx

from backend.ai.knowledge_facts import MAX_OUTPUT_TOKENS
from backend.ai.knowledge_links import Sampling
from backend.config import Settings
from backend.core.report_models import REPORT_MODELS, ReportModel
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

# Parallel requests to a vLLM server: the --max-num-seqs of vllm-qwen35 (E0 measured 467 tok/s
# aggregate at 16); Ollama serves one at a time.
VLLM_PARALLEL = 24
OLLAMA_CONTEXT = 16_384
REQUEST_TIMEOUT_SECONDS = 900.0
REQUEST_ATTEMPTS = 3
RETRY_SECONDS = 5.0
# The answers the server gives to the request itself (too long, invalid): the same request gets the
# same answer, so it is not retried (plan P12).
REJECTED_STATUSES = frozenset({400, 413, 422})
_ORCHESTRATOR_TIMEOUT = httpx.Timeout(240.0, connect=5.0)
_PROBE_TIMEOUT = httpx.Timeout(3.0, connect=2.0)
_RUNNING_STATES = frozenset({"running", "restarting"})
_POLL_SECONDS = 3.0


class RequestRejected(RuntimeError):
    """The model's server refused the request itself (REJECTED_STATUSES): asking again would not
    help, a smaller one might."""


@dataclass(frozen=True)
class Answer:
    content: str
    truncated: bool


class KnowledgeModel:
    """The level's local model: requests with a strict JSON schema, by default thinking off and
    temperature 0 (the links' generation samples freely: a temperature, min_p and a thinking budget),
    and the vLLM server's life cycle through the llm-orchestrator (Ollama loads on the first
    request)."""

    def __init__(self, settings: Settings, choice: ReportModel) -> None:
        self.choice = choice
        self.spec = REPORT_MODELS[choice]
        self.parallel = VLLM_PARALLEL if self.spec.provider == "vllm" else 1
        self._settings = settings
        self._client = httpx.Client(
            timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS, connect=10.0),
            limits=httpx.Limits(max_connections=self.parallel),
            trust_env=False,
        )
        self._lock = threading.Lock()
        self.usage = {"requests": 0, "prompt_tokens": 0, "output_tokens": 0, "truncated": 0}
        self._abandoned = False

    def close(self) -> None:
        self._client.close()

    # The build stops without waiting for the requests in flight (the dreams): they fail when the
    # model's server stops, and are not retried.
    def abandon(self) -> None:
        self._abandoned = True

    def complete(
        self,
        system: str,
        message: str,
        schema: dict[str, Any],
        max_tokens: int = MAX_OUTPUT_TOKENS,
        sampling: Sampling | None = None,
    ) -> Answer:
        return self.complete_many(system, message, schema, max_tokens, sampling, 1)[0]

    # `count` independent answers to one message: one vLLM request (the prompt is read once), or
    # one Ollama request each. Transport errors are retried a few times; then the run stops
    # (resumable), nothing is cached. A request the server refuses raises RequestRejected at once.
    def complete_many(
        self,
        system: str,
        message: str,
        schema: dict[str, Any],
        max_tokens: int,
        sampling: Sampling | None,
        count: int,
    ) -> list[Answer]:
        chosen = sampling or Sampling()
        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            try:
                if self.spec.provider == "vllm":
                    return self._vllm(system, message, schema, max_tokens, chosen, count)
                return [
                    self._ollama(system, message, schema, max_tokens, chosen) for _ in range(count)
                ]
            except (httpx.HTTPError, KeyError, IndexError, ValueError, TypeError) as exc:
                if (
                    isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in REJECTED_STATUSES
                ):
                    raise RequestRejected(
                        f"KNOWLEDGE_MODEL_REQUEST_REJECTED: {exc.response.status_code} from "
                        f"{self.choice}: {exc.response.text[:500]}"
                    ) from exc
                if attempt == REQUEST_ATTEMPTS or self._abandoned:
                    raise RuntimeError(
                        f"KNOWLEDGE_MODEL_REQUEST_FAILED: {type(exc).__name__} from {self.choice}"
                    ) from exc
                time.sleep(RETRY_SECONDS * attempt)
        raise AssertionError("unreachable")

    def _count(self, prompt_tokens: int, output_tokens: int, truncated: bool) -> None:
        with self._lock:
            self.usage["requests"] += 1
            self.usage["prompt_tokens"] += prompt_tokens
            self.usage["output_tokens"] += output_tokens
            self.usage["truncated"] += int(truncated)

    def _vllm(
        self,
        system: str,
        message: str,
        schema: dict[str, Any],
        max_tokens: int,
        sampling: Sampling,
        count: int = 1,
    ) -> list[Answer]:
        thinking = sampling.thinking_tokens > 0 and self.spec.effort_control != "none"
        payload: dict[str, Any] = {
            "model": self.spec.model,
            "n": count,
            "temperature": sampling.temperature,
            # The thinking budget comes on top of the answer's tokens.
            "max_tokens": max_tokens + (sampling.thinking_tokens if thinking else 0),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": message},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "knowledge", "schema": schema, "strict": True},
            },
        }
        if sampling.min_p > 0:
            payload["min_p"] = sampling.min_p
        if self.spec.effort_control != "none":
            payload["chat_template_kwargs"] = {"enable_thinking": thinking}
            if thinking:
                payload["thinking_token_budget"] = sampling.thinking_tokens
        response = self._client.post(
            f"{self._settings.vllm_api_base}/chat/completions", json=payload
        )
        response.raise_for_status()
        body = response.json()
        choices = sorted(body["choices"], key=lambda choice: int(choice.get("index", 0)))
        answers = [
            Answer(choice["message"].get("content") or "", choice.get("finish_reason") == "length")
            for choice in choices[:count]
        ]
        if len(answers) != count:
            raise ValueError("fewer choices than asked")
        usage = body.get("usage") or {}
        self._count(
            usage.get("prompt_tokens", 0),
            usage.get("completion_tokens", 0),
            any(answer.truncated for answer in answers),
        )
        return answers

    def _ollama(
        self,
        system: str,
        message: str,
        schema: dict[str, Any],
        max_tokens: int,
        sampling: Sampling,
    ) -> Answer:
        thinking = sampling.thinking_tokens > 0 and self.spec.effort_control == "ollama_think"
        options: dict[str, Any] = {
            "temperature": sampling.temperature,
            "num_ctx": OLLAMA_CONTEXT,
            "num_predict": max_tokens + (sampling.thinking_tokens if thinking else 0),
        }
        if sampling.min_p > 0:
            options["min_p"] = sampling.min_p
        payload: dict[str, Any] = {
            "model": self.spec.model,
            "stream": False,
            "format": schema,
            "keep_alive": self._settings.ollama_keep_alive_seconds,
            "options": options,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": message},
            ],
        }
        if self.spec.effort_control == "ollama_think":
            payload["think"] = thinking
        base = self._settings.ollama_api_base.removesuffix("/v1")
        response = self._client.post(f"{base}/api/chat", json=payload)
        response.raise_for_status()
        body = response.json()
        truncated = body.get("done_reason") == "length"
        self._count(body.get("prompt_eval_count", 0), body.get("eval_count", 0), truncated)
        return Answer(body["message"].get("content") or "", truncated)

    def _orchestrator(self, method: str, path: str) -> dict[str, Any]:
        url = f"http://127.0.0.1:{self._settings.llm_orchestrator_host_port}{path}"
        try:
            response = httpx.request(method, url, timeout=_ORCHESTRATOR_TIMEOUT)
        except httpx.HTTPError:
            raise RuntimeError(
                f"KNOWLEDGE_ORCHESTRATOR_UNAVAILABLE: the llm-orchestrator does not answer on {url}"
            ) from None
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code != 200:
            code = body.get("error") if isinstance(body, dict) else None
            raise RuntimeError(f"KNOWLEDGE_ORCHESTRATOR_ERROR: {code or response.status_code}")
        return body if isinstance(body, dict) else {}

    # The LLM host agent, through the orchestrator's relay (its fixed list of endpoints).
    def host_agent(self, method: str, path: str) -> dict[str, Any]:
        return self._orchestrator(method, f"/host-agent{path}")

    def _service_state(self, service: str) -> str:
        status = self._orchestrator("GET", "/status")
        groups = [group for group in status.values() if isinstance(group, dict)]
        for group in groups:
            if isinstance(group.get(service), dict):
                return str(group[service].get("state"))
        return "missing"

    def _serves_model(self) -> bool:
        try:
            response = self._client.get(
                f"{self._settings.vllm_api_base}/models", timeout=_PROBE_TIMEOUT
            )
            response.raise_for_status()
            return any(
                item.get("id") == self.spec.model for item in response.json().get("data", [])
            )
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    # A stop during the server's start (one to three minutes) is honoured at once.
    def _wait_until_served(self, service: str, stop: StopSignal | None) -> None:
        deadline = time.monotonic() + self._settings.vllm_warmup_timeout_seconds
        while time.monotonic() < deadline:
            if self._serves_model():
                return
            if stop is not None and stop.requested():
                raise BuildStopped()
            state = self._service_state(service)
            if state not in _RUNNING_STATES:
                raise RuntimeError(
                    f"KNOWLEDGE_VLLM_EXITED: {service} stopped while starting (state {state}); "
                    f"see `docker logs medicina-{service}`"
                )
            time.sleep(_POLL_SECONDS)
        raise RuntimeError(
            f"KNOWLEDGE_VLLM_TIMEOUT: {service} served no model after "
            f"{self._settings.vllm_warmup_timeout_seconds} s"
        )

    @contextmanager
    def set_aside(self, stop: StopSignal | None = None) -> Iterator[None]:
        """A vLLM server left running leaves the GPU for another model and comes back."""
        service = self.spec.vllm_service if self.spec.provider == "vllm" else None
        if service is None or self._service_state(service) not in _RUNNING_STATES:
            yield
            return
        self._orchestrator("POST", f"/stop/{service}")
        try:
            yield
        finally:
            if stop is None or not stop.requested():
                self._orchestrator("POST", f"/start/{service}")
                self._wait_until_served(service, stop)

    @contextmanager
    def serving(self, stop: StopSignal | None = None) -> Iterator[None]:
        """A vLLM model's server is started for the extraction and stopped after it, so vllm-embed
        can take the GPU; a server that was already running is used and left running."""
        service = self.spec.vllm_service if self.spec.provider == "vllm" else None
        if service is None:
            yield
            return
        state = self._service_state(service)
        if state == "missing":
            raise RuntimeError(
                f"KNOWLEDGE_VLLM_CONTAINER_MISSING: create it once with "
                f"`docker compose --profile {service} create`"
            )
        if state in _RUNNING_STATES:
            self._wait_until_served(service, stop)
            yield
            return
        logger.info("knowledge_model_server_start service=%s", service)
        self._orchestrator("POST", f"/start/{service}")
        try:
            self._wait_until_served(service, stop)
            yield
        finally:
            logger.info("knowledge_model_server_stop service=%s", service)
            self._orchestrator("POST", f"/stop/{service}")
