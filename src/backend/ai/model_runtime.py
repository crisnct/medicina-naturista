"""Brings the GPU to the state a report model needs before the job sends its first request.

The state is always read from Docker and from the LLM host agent, both through the
llm-orchestrator, so it survives app restarts
and manual commands. Called only from the single report worker, outside every lock, so nothing else
uses a model while it changes.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any, cast

import httpx

from backend.ai.ingestion_control import CorpusFiles
from backend.ai.server_loading import LoadResult, use_loader
from backend.config import Settings, safety_vllm_choice
from backend.core.contracts import ConfirmResources, ModelStage, ResourceCheck
from backend.core.errors import ApplicationError
from backend.core.ingestion import IngestJobs
from backend.core.learning import INDEX_LEVEL, POSITIVE_LEVEL, SAFETY_LEVEL, BuildJobs, Job
from backend.core.llama_servers import CLASSIFIER_SERVER, EMBEDDER_SERVER
from backend.core.operation_context import checkpoint as operation_checkpoint
from backend.core.report_models import (
    COLIBRI_RECOMMENDED_RAM_GB,
    COLIBRI_RECOMMENDED_VRAM_GB,
    REPORT_MODELS,
    ReportModel,
)
from backend.core.texts import tr

logger = logging.getLogger("naturist.reports")

_POLL_SECONDS = 2.0
# A small CPU server (the classifier, the question embedder) is up in seconds.
_SERVER_POLL_SECONDS = 0.5
# A start may first stop a loaded Colibri through the host agent (up to 120 s) and a llama-server
# on the GPU (up to 60 s).
_ORCHESTRATOR_TIMEOUT = httpx.Timeout(240.0, connect=5.0)
_PROBE_TIMEOUT = httpx.Timeout(3.0, connect=2.0)
_RUNNING_STATES = frozenset({"running", "restarting"})
# The host agent's calls go through the orchestrator, which gives each up to 330 s (`coli plan`
# reads the model's layout from disk; a stop waits for the engine to exit; a start may stop Colibri
# first) and may first wait for another change to finish.
_AGENT_TIMEOUT = httpx.Timeout(420.0, connect=5.0)
# Colibri or llama-server: loading takes seconds when the files are in the page cache, longer from
# a cold disk.
_HOST_SERVER_WARMUP_SECONDS = 600.0
# The knowledge calls answer at once (the agent never waits for the build) and skip the
# orchestrator's change lock.
_KNOWLEDGE_TIMEOUT = httpx.Timeout(30.0, connect=5.0)
# What the host agent answers when a start would put the ingestion and the learning on the GPU
# together (decision D10 of plan 2026-12-14), by the path that was refused.
_EXCLUDED = {
    ("/knowledge/start", "INGEST_RUNNING"): ("INGESTION_RUNNING", "errors.ingestion_running"),
    ("/ingest/start", "INGEST_RUNNING"): ("INGESTION_BATCH_BUSY", "errors.ingestion_batch_busy"),
    ("/ingest/start", "KNOWLEDGE_RUNNING"): (
        "INGESTION_LEARNING_RUNNING",
        "errors.ingestion_learning_running",
    ),
}
# A paused knowledge build finishes its requests in flight (on vLLM about a minute each) and stops
# the model servers it started; one that is still running after this is ended by force.
_KNOWLEDGE_PAUSE_SECONDS = 300.0


class _OrchestratorUnavailable(Exception):
    pass


# The level of the agent's memory test: the planner's refusal blocks, memory below what the speed
# was measured with only warns.
def resource_check(reply: dict[str, Any]) -> ResourceCheck:
    ram = reply.get("ramAvailableGb")
    vram = reply.get("vramFreeGb")
    valid = bool(reply.get("planValid"))
    comfortable = (
        isinstance(ram, (int, float))
        and ram >= COLIBRI_RECOMMENDED_RAM_GB
        and isinstance(vram, (int, float))
        and vram >= COLIBRI_RECOMMENDED_VRAM_GB
    )
    warnings = reply.get("planWarnings")
    return {
        "level": "blocking" if not valid else "ok" if comfortable else "warning",
        "ramAvailableGb": ram if isinstance(ram, (int, float)) else None,
        "ramMinimumGb": reply.get("ramMinimumGb"),
        "ramRecommendedGb": COLIBRI_RECOMMENDED_RAM_GB,
        "vramFreeGb": vram if isinstance(vram, (int, float)) else None,
        "vramRecommendedGb": COLIBRI_RECOMMENDED_VRAM_GB,
        "planValid": valid,
        "planWarnings": [str(item)[:300] for item in warnings][:8]
        if isinstance(warnings, list)
        else [],
        "expertsPerLayer": reply.get("expertsPerLayer"),
        "expertResidencyPct": reply.get("expertResidencyPct"),
    }


def _error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("error") if isinstance(body, dict) else None


# A script on the host has the app's servers started like the web app does, through the
# orchestrator at its published port (backend.ai.server_loading).
def use_host_servers(settings: Settings) -> None:
    runtime = VllmRuntime(
        replace(
            settings,
            llm_orchestrator_url=f"http://127.0.0.1:{settings.llm_orchestrator_host_port}",
        )
    )
    use_loader(runtime.load_server)


class VllmRuntime:
    def __init__(
        self,
        settings: Settings,
        *,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._orchestrator = settings.llm_orchestrator_url
        self._vllm_base = settings.vllm_api_base
        self._colibri_base = settings.colibri_api_base
        self._llamacpp_base = settings.llamacpp_api_base
        self._warmup_seconds = settings.vllm_warmup_timeout_seconds
        self._http = http or httpx.Client()
        self._clock = clock
        self._sleep = sleep
        # From a Colibri report's prepare() to its finish(): the memory is Colibri's, so no server
        # starts (read by the web threads, written by the report worker).
        self._colibri_report_running = False
        # From a vLLM or llama.cpp report's prepare() to its finish(): its model is in use, so no
        # start takes its memory and the chat's starts wait (read by the web threads).
        self._active_report: ReportModel | None = None
        # The vLLM servers the knowledge levels' models use: the only ones a build may find running.
        self._knowledge_services = frozenset(
            service
            for model in (
                # The safety lists' too, when it is a vLLM model.
                *filter(None, [safety_vllm_choice(settings)]),
                settings.knowledge_facts_model,
                settings.knowledge_dossiers_model,
                settings.knowledge_themes_model,
                settings.knowledge_links_model,
                settings.knowledge_dreams_model,
            )
            if (service := REPORT_MODELS[model].vllm_service) is not None
        )
        # A local report paused the knowledge build, or a start arrived during one: finish() lets
        # it go on. The lock orders that with a start from the web threads.
        self._resume_knowledge = False
        self._knowledge_lock = threading.Lock()

    def close(self) -> None:
        self._http.close()

    # The app's CPU servers (the classifier and the question embedder) are started by the host
    # agent, through the orchestrator (registered in backend.ai.server_loading), and waited for
    # until they serve. Never while a Colibri report runs, whose experts need the memory.
    def load_server(self, base_url: str, alias: str, from_chat: bool = False) -> LoadResult:
        if self._colibri_report_running:
            return "skipped"
        if from_chat and self.load_busy():
            logger.info("server_start_waits model=%s", alias)
            return "busy"
        try:
            self._agent("POST", "/llamacpp/start", {"model": alias})
            started = self._clock()
            while not self._serves(alias, base_url):
                operation_checkpoint()
                servers = self._agent("GET", "/llamacpp/status").get("servers") or {}
                if not servers.get(alias, {}).get("running"):
                    logger.warning("server_exited_during_warmup model=%s", alias)
                    return "skipped"
                if self._clock() - started >= _HOST_SERVER_WARMUP_SECONDS:
                    logger.warning("server_warmup_timeout model=%s", alias)
                    return "skipped"
                self._sleep(_SERVER_POLL_SECONDS)
        except ApplicationError as exc:
            logger.warning("server_start_failed model=%s code=%s", alias, exc.code)
            return "skipped"
        logger.info("server_started_through_agent model=%s", alias)
        return "loaded"

    # The stop of one CPU server before a llama.cpp report; a failure only logs, since the report
    # then runs beside it, only slower.
    def release_server(self, alias: str) -> None:
        try:
            self._agent("POST", "/llamacpp/stop", {"model": alias})
        except ApplicationError as exc:
            logger.warning("server_stop_failed model=%s code=%s", alias, exc.code)
            return
        logger.info("server_stopped_through_agent model=%s", alias)

    # Whether a chat start would take the memory the running report uses: a llama.cpp one's experts
    # are paged from RAM, so nothing else may join them. A Colibri report is not counted: no start
    # runs during it.
    def load_busy(self) -> bool:
        active = self._active_report
        return active is not None and REPORT_MODELS[active].provider == "llamacpp"

    # The LLM host agent's knowledge jobs; None when the agent cannot be asked.
    def knowledge_jobs(self) -> BuildJobs | None:
        try:
            return BuildJobs.from_agent(
                self._agent("GET", "/knowledge", timeout=_KNOWLEDGE_TIMEOUT)
            )
        except ApplicationError as exc:
            logger.warning("knowledge_jobs_unavailable code=%s", exc.code)
            return None

    # Levels that join the admin's pool; a pool that is off only holds them, so nothing is freed.
    # `confirm_removal` is the admin's confirmation that the facts may withdraw the sources of the
    # fragments that left the index. `sizes` are the dataset sizes of the levels that run on part of
    # their data. `ranking` is the links' choice, the KGE or "adamic_adar"; `studies` are the levels
    # that check the scientific studies of their hypotheses.
    def pool_knowledge(
        self,
        levels: Sequence[Job],
        confirm_removal: bool,
        sizes: Mapping[Job, int],
        ranking: str,
        studies: Sequence[Job] = (),
    ) -> None:
        body = {
            "levels": list(levels),
            "run": False,
            "confirm_removal": confirm_removal,
            "sizes": dict(sizes),
            "ranking": ranking,
        }
        if checked := [level for level in levels if level in studies]:
            body["studies"] = checked
        self._agent("POST", "/knowledge/start", body, timeout=_KNOWLEDGE_TIMEOUT)
        logger.info("knowledge_pool levels=%s", list(levels))

    # The admin switches the pool on. During a local report it waits for its end (finish() lets it
    # go); otherwise an idle vLLM report server that is not a knowledge model's is stopped first,
    # since the orchestrator refuses a second server beside it. `free_for` names the levels about to
    # run: none while a build is still at work (its servers stay).
    def start_knowledge(self, free_for: Sequence[Job]) -> None:
        with self._knowledge_lock:
            busy = self._active_report is not None or self._colibri_report_running
            if not busy and free_for:
                self._free_gpu_for_knowledge(free_for)
            body: dict[str, Any] = {"paused": busy}
            self._agent("POST", "/knowledge/start", body, timeout=_KNOWLEDGE_TIMEOUT)
            if busy:
                self._resume_knowledge = True
        logger.info("knowledge_start waits_for_report=%s", busy)

    # The box changed, at any time (unticking during the countdown cancels the shutdown).
    def set_knowledge_shutdown(self, wanted: bool) -> None:
        self._agent("POST", "/knowledge/shutdown", {"shutdown": wanted}, timeout=_KNOWLEDGE_TIMEOUT)
        logger.info("knowledge_shutdown wanted=%s", wanted)

    # The pool goes off and keeps its levels; the one at work stops with its progress saved.
    def stop_knowledge(self) -> None:
        self._agent("POST", "/knowledge/stop", {}, timeout=_KNOWLEDGE_TIMEOUT)
        logger.info("knowledge_stop")

    # Levels taken out of the pool (the one at work stops); None: all that wait.
    def unpool_knowledge(self, levels: Sequence[Job] | None) -> None:
        body: dict[str, Any] = (
            {"waiting": True} if levels is None else {"levels": list(dict.fromkeys(levels))}
        )
        self._agent("POST", "/knowledge/stop", body, timeout=_KNOWLEDGE_TIMEOUT)
        logger.info("knowledge_unpool levels=%s", "waiting" if levels is None else list(levels))

    # The waiting levels of the pool in the order the admin arranged them.
    def order_knowledge(self, levels: Sequence[Job]) -> None:
        body = {"levels": list(dict.fromkeys(levels))}
        self._agent("POST", "/knowledge/order", body, timeout=_KNOWLEDGE_TIMEOUT)
        logger.info("knowledge_order levels=%s", list(levels))

    # The LLM host agent's ingestion process; None when the agent cannot be asked.
    def ingest_jobs(self) -> IngestJobs | None:
        try:
            return IngestJobs.from_agent(self._agent("GET", "/ingest", timeout=_KNOWLEDGE_TIMEOUT))
        except ApplicationError as exc:
            logger.warning("ingest_jobs_unavailable code=%s", exc.code)
            return None

    # The process frees the GPU itself, before its first page.
    def start_ingestion(self, batch: str) -> None:
        self._agent("POST", "/ingest/start", {"batch": batch}, timeout=_KNOWLEDGE_TIMEOUT)

    def stop_ingestion(self) -> None:
        self._agent("POST", "/ingest/stop", timeout=_KNOWLEDGE_TIMEOUT)

    # What a process that died in the middle of a translation left on the GPU.
    def stop_translation_server(self) -> None:
        self._stop_if_running("vllm-translate")

    # The corpus as it is on the host's disk, which the agent reads far faster than this container.
    def corpus(self) -> CorpusFiles:
        reply = self._agent("GET", "/corpus", timeout=_KNOWLEDGE_TIMEOUT)
        folders, files = reply.get("folders"), reply.get("files")
        return CorpusFiles(
            tuple(item for item in folders if isinstance(item, str))
            if isinstance(folders, list)
            else (),
            {
                path: digest
                for path, digest in files.items()
                if isinstance(path, str) and isinstance(digest, str)
            }
            if isinstance(files, dict)
            else {},
        )

    # The admin's "retry" to a links build waiting for GPU memory (its KGE training).
    def retry_knowledge(self) -> None:
        self._agent("POST", "/knowledge/retry", timeout=_KNOWLEDGE_TIMEOUT)
        logger.info("knowledge_retry")

    def _free_gpu_for_knowledge(self, levels: Sequence[Job] = ()) -> None:
        try:
            status = self._status()
        except _OrchestratorUnavailable:
            return
        # The index, the rankings and the safety lists start the embedding server themselves (the
        # index) or a llama-server on the GPU (the rankings): no vLLM server of an earlier level may
        # stay beside them.
        kept = (
            self._knowledge_services
            if not any(level in (INDEX_LEVEL, POSITIVE_LEVEL, SAFETY_LEVEL) for level in levels)
            else frozenset()
        )
        for service, item in status["managed"].items():
            if item.get("state") in _RUNNING_STATES and service not in kept:
                self._stop(service)
        # A report's llama-server, idle by now, holds most of the GPU and no level uses it.
        self._stop_llamacpp(lambda _: None)

    # A local report takes the GPU from a running knowledge build: the build finishes its requests
    # in flight, stops the model servers it started and pauses its run (resumable), and finish()
    # lets it go on. One still running after _KNOWLEDGE_PAUSE_SECONDS is ended by force, and the
    # vllm-embed it may leave running is stopped here (the report's preparation stops the report
    # servers). Without the agent there is no build of the app's to pause.
    def _pause_knowledge(
        self, on_stage: Callable[[ModelStage], None], checkpoint: Callable[[], None]
    ) -> None:
        try:
            reply = self._agent("POST", "/knowledge/pause", timeout=_KNOWLEDGE_TIMEOUT)
        except ApplicationError as exc:
            logger.warning("knowledge_pause_skipped code=%s", exc.code)
            return
        state = reply.get("state")
        if state not in ("pausing", "paused"):
            return
        with self._knowledge_lock:
            self._resume_knowledge = True
        if state == "paused":
            return
        on_stage("stopping_model")
        started = self._clock()
        while True:
            checkpoint()
            jobs = self.knowledge_jobs()
            if jobs is None or not jobs.active:
                break
            if self._clock() - started >= _KNOWLEDGE_PAUSE_SECONDS:
                logger.warning("knowledge_pause_timeout action=force")
                try:
                    self._agent("POST", "/knowledge/pause?force=1", timeout=_KNOWLEDGE_TIMEOUT)
                    self._stop_if_running("vllm-embed")
                except ApplicationError as exc:
                    logger.error("knowledge_force_pause_failed code=%s", exc.code)
                break
            self._sleep(_POLL_SECONDS)
        logger.info(
            "knowledge_paused_for_report duration_ms=%s", round((self._clock() - started) * 1000)
        )

    def _stop_if_running(self, service: str) -> None:
        try:
            status = self._status()
        except _OrchestratorUnavailable:
            return
        items = {**status["managed"], **status["observed"]}
        if items.get(service, {}).get("state") in _RUNNING_STATES:
            self._stop(service)

    # A failure only logs: the build stays paused and the admin starts it again from the window.
    def _resume_knowledge_build(self) -> None:
        with self._knowledge_lock:
            if not self._resume_knowledge:
                return
            self._resume_knowledge = False
            try:
                self._free_gpu_for_knowledge()
                self._agent("POST", "/knowledge/resume", timeout=_KNOWLEDGE_TIMEOUT)
            except ApplicationError as exc:
                logger.error("knowledge_resume_failed code=%s", exc.code)
                return
        logger.info("knowledge_resumed_after_report")

    # The admin's unload from the window of loaded models, whatever uses the model: a vLLM server
    # stops (a report or index build using it fails), Colibri stops gracefully, a llama-server
    # stops. `ident` is the window's id: the Compose service, "colibri" or the server's alias.
    def unload_local_model(self, runtime: str, ident: str) -> None:
        if runtime == "vllm":
            self._stop(ident)
        elif runtime == "colibri":
            self._agent("POST", "/stop")
        elif runtime == "llamacpp":
            self._agent("POST", "/llamacpp/stop", {"model": ident})
        else:
            raise ValueError(f"Unknown runtime {runtime!r}")
        logger.info("local_model_unloaded runtime=%s model=%s", runtime, ident)

    def prepare(
        self,
        model: ReportModel,
        on_stage: Callable[[ModelStage], None],
        checkpoint: Callable[[], None],
        confirm: ConfirmResources | None = None,
    ) -> None:
        spec = REPORT_MODELS[model]
        if spec.provider in ("vllm", "llamacpp"):
            self._active_report = model
        if spec.provider == "colibri":
            self._colibri_report_running = True
        if spec.provider in ("vllm", "colibri", "llamacpp"):
            self._pause_knowledge(on_stage, checkpoint)
        # Colibri stays loaded until a report with any other model, cloud ones included.
        if spec.provider == "colibri":
            # Before the memory is measured: every llama-server holds RAM that Colibri's experts
            # need.
            self._stop_llamacpp(on_stage, every=True)
            self._prepare_colibri(spec.model, on_stage, checkpoint, confirm)
            return
        self._stop_colibri(on_stage)
        if spec.provider == "llamacpp":
            self._prepare_llamacpp(spec.model, on_stage, checkpoint)
        elif spec.provider == "vllm":
            # A cloud report leaves the GPU alone, so returning to a running vLLM or llama.cpp
            # model stays instant.
            if spec.vllm_service is None:
                raise ValueError(f"The vLLM model {model} names no Compose service")
            self._stop_llamacpp(on_stage)
            self._prepare_vllm(spec.vllm_service, spec.model, on_stage, checkpoint)

    def _prepare_vllm(
        self,
        service: str,
        served_model: str,
        on_stage: Callable[[ModelStage], None],
        checkpoint: Callable[[], None],
    ) -> None:
        try:
            status = self._status()
        except _OrchestratorUnavailable:
            raise ApplicationError(
                "LLM_ORCHESTRATOR_UNAVAILABLE", tr("errors.llm_orchestrator_unavailable"), 503
            )
        if any(item["state"] in _RUNNING_STATES for item in status["observed"].values()):
            raise ApplicationError("VLLM_GPU_BUSY", tr("errors.vllm_gpu_busy"), 409)
        state = status["managed"].get(service, {}).get("state")
        if state == "missing" or state is None:
            raise ApplicationError(
                "VLLM_CONTAINER_MISSING", tr("errors.vllm_container_missing"), 503
            )
        self._stop_running(status, service, on_stage)
        if state in _RUNNING_STATES:
            if self._serves(served_model):
                return
            on_stage("warming_model")
        else:
            on_stage("warming_model")
            self._start(service)
        self._wait_ready(service, served_model, checkpoint)

    def _status(self) -> dict[str, dict[str, dict[str, Any]]]:
        try:
            response = self._http.get(f"{self._orchestrator}/status", timeout=_ORCHESTRATOR_TIMEOUT)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("llm_orchestrator_status_failed type=%s", type(exc).__name__)
            raise _OrchestratorUnavailable from None

    def _stop_running(
        self,
        status: dict[str, dict[str, dict[str, Any]]],
        keep: str | None,
        on_stage: Callable[[ModelStage], None],
    ) -> None:
        for service, item in status["managed"].items():
            if service != keep and item["state"] in _RUNNING_STATES:
                on_stage("stopping_model")
                self._stop(service)

    def _stop(self, service: str) -> None:
        started = self._clock()
        try:
            response = self._http.post(
                f"{self._orchestrator}/stop/{service}", timeout=_ORCHESTRATOR_TIMEOUT
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.error("vllm_stop_failed service=%s type=%s", service, type(exc).__name__)
            raise ApplicationError("VLLM_STOP_FAILED", tr("errors.vllm_stop_failed"), 503) from None
        logger.info(
            "vllm_stopped service=%s duration_ms=%s",
            service,
            round((self._clock() - started) * 1000),
        )

    def _start(self, service: str) -> None:
        try:
            response = self._http.post(
                f"{self._orchestrator}/start/{service}", timeout=_ORCHESTRATOR_TIMEOUT
            )
            # The host agent could not stop the llama-server that holds the GPU.
            if response.status_code == 409 and _error_code(response) == "LLAMACPP_GPU_BUSY":
                logger.error("vllm_start_refused service=%s reason=llamacpp_gpu_busy", service)
                raise ApplicationError("VLLM_GPU_BUSY", tr("errors.vllm_gpu_busy"), 409)
            response.raise_for_status()
        except httpx.HTTPError as exc:
            logger.error("vllm_start_failed service=%s type=%s", service, type(exc).__name__)
            raise ApplicationError(
                "VLLM_START_FAILED", tr("errors.vllm_start_failed"), 503
            ) from None
        logger.info("vllm_starting service=%s", service)

    def _wait_ready(self, service: str, served_model: str, checkpoint: Callable[[], None]) -> None:
        started = self._clock()
        while True:
            checkpoint()
            if self._serves(served_model):
                logger.info(
                    "vllm_ready service=%s duration_ms=%s",
                    service,
                    round((self._clock() - started) * 1000),
                )
                return
            try:
                item = self._status()["managed"].get(service, {})
            except _OrchestratorUnavailable:
                raise ApplicationError(
                    "LLM_ORCHESTRATOR_UNAVAILABLE", tr("errors.llm_orchestrator_unavailable"), 503
                )
            if item.get("state") not in _RUNNING_STATES:
                logger.error(
                    "vllm_exited_during_warmup service=%s exit_code=%s oom=%s",
                    service,
                    item.get("exitCode"),
                    item.get("oomKilled"),
                )
                raise ApplicationError("VLLM_START_FAILED", tr("errors.vllm_start_failed"), 503)
            if self._clock() - started >= self._warmup_seconds:
                logger.error("vllm_warmup_timeout service=%s", service)
                raise ApplicationError("VLLM_WARMUP_TIMEOUT", tr("errors.vllm_warmup_timeout"), 504)
            self._sleep(_POLL_SECONDS)

    # A running container is not enough: the weights load after it starts. Naming the model also
    # proves that the right server answered on the address the report servers share. `base` is
    # llama-server's address for its model.
    def _serves(self, served_model: str, base: str | None = None) -> bool:
        try:
            response = self._http.get(f"{base or self._vllm_base}/models", timeout=_PROBE_TIMEOUT)
            response.raise_for_status()
            return any(item.get("id") == served_model for item in response.json().get("data", []))
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    # Every vLLM server leaves first (the llama-servers, the question embedder's too, left before);
    # then the agent measures the memory, and below the thresholds the user decides. A server that
    # already answers keeps running: it holds its memory, so measuring again would only scare the
    # user.
    def _prepare_colibri(
        self,
        served_model: str,
        on_stage: Callable[[ModelStage], None],
        checkpoint: Callable[[], None],
        confirm: ConfirmResources | None,
    ) -> None:
        on_stage("stopping_model")
        if self._colibri_serves(served_model):
            return
        try:
            status = self._status()
        except _OrchestratorUnavailable:
            logger.warning("llm_orchestrator_unavailable target=colibri")
        else:
            if any(item["state"] in _RUNNING_STATES for item in status["observed"].values()):
                raise ApplicationError("VLLM_GPU_BUSY", tr("errors.vllm_gpu_busy"), 409)
            self._stop_running(status, None, on_stage)
        while True:
            checkpoint()
            on_stage("checking_resources")
            check = resource_check(self._agent("POST", "/check"))
            logger.info(
                "colibri_resources_checked level=%s ram_available_gb=%s vram_free_gb=%s",
                check["level"],
                check["ramAvailableGb"],
                check["vramFreeGb"],
            )
            if check["level"] == "ok":
                break
            if confirm is None:
                if check["level"] == "blocking":
                    raise ApplicationError(
                        "COLIBRI_RESOURCES_INSUFFICIENT",
                        tr("errors.colibri_resources_insufficient"),
                        409,
                    )
                break
            # "continue" cannot start a server the planner refuses, so it measures again.
            if confirm(check) == "continue" and check["level"] == "warning":
                break
        checkpoint()
        on_stage("warming_model")
        self._agent("POST", "/start")
        self._wait_colibri(served_model, checkpoint)

    def _wait_colibri(self, served_model: str, checkpoint: Callable[[], None]) -> None:
        started = self._clock()
        while True:
            checkpoint()
            if self._colibri_serves(served_model):
                logger.info("colibri_ready duration_ms=%s", round((self._clock() - started) * 1000))
                return
            if not self._agent("GET", "/status").get("running"):
                logger.error("colibri_exited_during_warmup")
                raise ApplicationError(
                    "COLIBRI_START_FAILED", tr("errors.colibri_start_failed"), 503
                )
            if self._clock() - started >= _HOST_SERVER_WARMUP_SECONDS:
                logger.error("colibri_warmup_timeout")
                raise ApplicationError(
                    "COLIBRI_WARMUP_TIMEOUT", tr("errors.colibri_warmup_timeout"), 504
                )
            self._sleep(_POLL_SECONDS)

    # The CPU servers leave first, the question embedder and the classifier, then the vLLM
    # servers. A server that already answers keeps running.
    def _prepare_llamacpp(
        self,
        served_model: str,
        on_stage: Callable[[ModelStage], None],
        checkpoint: Callable[[], None],
    ) -> None:
        # Even beside a loaded server: a search since the last report may have started the question
        # embedder again, and with it in RAM the experts are paged out (measured 2026-12-22).
        for alias in (EMBEDDER_SERVER, CLASSIFIER_SERVER):
            self.release_server(alias)
        if self._serves(served_model, self._llamacpp_base):
            return
        try:
            status = self._status()
        except _OrchestratorUnavailable:
            raise ApplicationError(
                "LLM_ORCHESTRATOR_UNAVAILABLE", tr("errors.llm_orchestrator_unavailable"), 503
            )
        if any(item["state"] in _RUNNING_STATES for item in status["observed"].values()):
            raise ApplicationError("VLLM_GPU_BUSY", tr("errors.vllm_gpu_busy"), 409)
        self._stop_running(status, None, on_stage)
        checkpoint()
        on_stage("warming_model")
        self._agent("POST", "/llamacpp/start", {"model": served_model})
        started = self._clock()
        while True:
            checkpoint()
            if self._serves(served_model, self._llamacpp_base):
                logger.info(
                    "llamacpp_ready duration_ms=%s", round((self._clock() - started) * 1000)
                )
                return
            if not self._agent("GET", "/llamacpp/status").get("running"):
                logger.error("llamacpp_exited_during_warmup")
                raise ApplicationError(
                    "LLAMACPP_START_FAILED", tr("errors.llamacpp_start_failed"), 503
                )
            if self._clock() - started >= _HOST_SERVER_WARMUP_SECONDS:
                logger.error("llamacpp_warmup_timeout")
                raise ApplicationError(
                    "LLAMACPP_WARMUP_TIMEOUT", tr("errors.llamacpp_warmup_timeout"), 504
                )
            self._sleep(_POLL_SECONDS)

    # A knowledge build's second check of its hypotheses' studies: llama-server as for a report,
    # without prepare()'s pause, which would pause the build asking. A report that pauses the build
    # waits for its process to end, so the build's own stop comes before the report's server.
    def serve_llamacpp(self, served_model: str, checkpoint: Callable[[], None]) -> None:
        self._prepare_llamacpp(served_model, lambda _: None, checkpoint)

    def stop_llamacpp(self) -> None:
        self._stop_llamacpp(lambda _: None)

    def finish(self, model: ReportModel) -> None:
        self.release(model)
        self._resume_knowledge_build()

    # Gives back a report model while its job goes on with another one (the study check).
    def release(self, model: ReportModel) -> None:
        if self._active_report == model:
            self._active_report = None
        if REPORT_MODELS[model].provider == "colibri":
            self._colibri_report_running = False

    # Any other report frees Colibri's memory first. Without an agent there is nothing to stop,
    # and an agent that does not answer must not block a report with another model.
    def _stop_colibri(self, on_stage: Callable[[ModelStage], None]) -> None:
        try:
            if not self._agent("GET", "/status").get("running"):
                return
            on_stage("stopping_model")
            self._agent("POST", "/stop")
            logger.info("colibri_stopped")
        except ApplicationError as exc:
            logger.warning("colibri_stop_skipped code=%s", exc.code)

    # The GPU's llama-server leaves before a report with another local model (with `every`, the CPU
    # ones too, for Colibri); like Colibri's stop, a failure only logs.
    def _stop_llamacpp(
        self, on_stage: Callable[[ModelStage], None], *, every: bool = False
    ) -> None:
        try:
            status = self._agent("GET", "/llamacpp/status")
            running = status.get("running") or (
                every
                and any(item.get("running") for item in (status.get("servers") or {}).values())
            )
            if not running:
                return
            on_stage("stopping_model")
            self._agent("POST", "/llamacpp/stop", {"all": True} if every else None)
            logger.info("llamacpp_stopped every=%s", every)
        except ApplicationError as exc:
            logger.warning("llamacpp_stop_skipped code=%s", exc.code)

    def _colibri_serves(self, served_model: str) -> bool:
        try:
            response = self._http.get(f"{self._colibri_base}/models", timeout=_PROBE_TIMEOUT)
            response.raise_for_status()
            return any(item.get("id") == served_model for item in response.json().get("data", []))
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    # The app never calls the host agent itself: the orchestrator relays these calls, so an
    # orchestrator that does not answer is LLM_ORCHESTRATOR_UNAVAILABLE, and an agent that is not
    # configured or does not answer is LLM_HOST_AGENT_UNAVAILABLE.
    def _agent(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        timeout: httpx.Timeout = _AGENT_TIMEOUT,
    ) -> dict[str, Any]:
        try:
            response = self._http.request(
                method,
                f"{self._orchestrator}/host-agent{path}",
                json=payload,
                timeout=timeout,
            )
        except httpx.HTTPError as exc:
            logger.error("host_agent_relay_failed path=%s type=%s", path, type(exc).__name__)
            raise ApplicationError(
                "LLM_ORCHESTRATOR_UNAVAILABLE", tr("errors.llm_orchestrator_unavailable"), 503
            ) from None
        code = _error_code(response)
        if code == "HOST_AGENT_UNAVAILABLE":
            logger.warning("host_agent_unavailable path=%s", path)
            raise ApplicationError(
                "LLM_HOST_AGENT_UNAVAILABLE", tr("errors.llm_host_agent_unavailable"), 503
            )
        if response.status_code == 409 and code == "INSUFFICIENT_RESOURCES":
            raise ApplicationError(
                "COLIBRI_RESOURCES_INSUFFICIENT", tr("errors.colibri_resources_insufficient"), 409
            )
        if response.status_code >= 400:
            logger.error(
                "host_agent_refused path=%s status=%s code=%s", path, response.status_code, code
            )
            if path == "/start":
                raise ApplicationError(
                    "COLIBRI_START_FAILED", tr("errors.colibri_start_failed"), 503
                )
            if path == "/llamacpp/start":
                raise ApplicationError(
                    "LLAMACPP_START_FAILED", tr("errors.llamacpp_start_failed"), 503
                )
            if (path, code or "") in _EXCLUDED:
                refusal, message = _EXCLUDED[path, code or ""]
                raise ApplicationError(refusal, tr(message), 409)
            if path == "/ingest/start":
                raise ApplicationError(
                    "INGESTION_START_FAILED", tr("errors.ingestion_start_failed"), 503
                )
            # The agent could not launch the build (its interpreter is missing, or the process
            # did not start); the agent's code stays in the log above.
            if path == "/knowledge/start":
                raise ApplicationError(
                    "KNOWLEDGE_START_FAILED", tr("errors.knowledge_start_failed"), 503
                )
            raise ApplicationError(
                "LLM_HOST_AGENT_UNAVAILABLE", tr("errors.llm_host_agent_unavailable"), 503
            )
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise ApplicationError(
                "LLM_HOST_AGENT_UNAVAILABLE", tr("errors.llm_host_agent_unavailable"), 503
            )
        return cast(dict[str, Any], body)
