"""The admin's control of the multilevel learning (plan 2026-11-27, 5.4b): the state and the pool.

The build never runs in the web process: the LLM host agent runs scripts.build_knowledge on the
host, reached through the report runtime's orchestrator relay. The state joins the agent's jobs
with the runs in the database, so it survives app restarts and shows the same in every tab.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from typing import cast

import httpx

from backend.ai.herb_substances import prompt_sha256 as substances_prompt_sha256
from backend.ai.index_state import IndexUnavailable
from backend.ai.knowledge_consolidation import consolidation_version
from backend.ai.knowledge_dossiers import prompt_sha256 as dossier_prompt_sha256
from backend.ai.knowledge_dreams import prompt_sha256 as dream_prompt_sha256
from backend.ai.knowledge_facts import prompt_sha256
from backend.ai.knowledge_index_levels import (
    index_model,
    index_prompt_sha256,
    positive_model,
    positive_prompt_sha256,
    safety_model,
    safety_prompt_sha256,
)
from backend.ai.knowledge_links import prompt_sha256 as discovery_prompt_sha256
from backend.ai.knowledge_theme_names import prompt_sha256 as theme_prompt_sha256
from backend.ai.model_runtime import VllmRuntime
from backend.ai.substance_microbes import prompt_sha256 as microbes_prompt_sha256
from backend.config import Settings, knowledge_languages
from backend.core.errors import ApplicationError
from backend.core.ingestion import PendingSource
from backend.core.language import language_scope, validate_language
from backend.core.learning import (
    DOSSIERS_LEVEL,
    DREAMS_LEVEL,
    FACTS_LEVEL,
    INDEX_LEVEL,
    LINKS_LEVEL,
    MICROBES_LEVEL,
    POSITIVE_LEVEL,
    SAFETY_LEVEL,
    SUBSTANCES_LEVEL,
    THEMES_LEVEL,
    BuildJobs,
    EmbedLoadState,
    GenerationState,
    Job,
    LearningNotice,
    LearningSnapshot,
    LearningState,
    Level,
    dataset_totals,
    learning_eta,
    learning_in_progress,
    learning_state,
    level_number,
    lower_level_required,
    notice_activity,
    plan_pool,
    published_levels,
    removal_confirmation,
)
from backend.core.report_models import REPORT_MODELS, ReportModel
from backend.core.texts import tr

logger = logging.getLogger("naturist.learning")
# How long one reading of the learning notice serves every chat.
_NOTICE_SECONDS = 3.0
# One Prometheus sample line of vLLM's /metrics: name{labels} value.
_METRIC_LINE = re.compile(r"^(vllm:[a-z_]+)\{([^}]*)\}\s+(\S+)$")
# The rate is the growth of the generated-token counter over the samples of the last
# _RATE_WINDOW_SECONDS, once they span at least _RATE_MIN_SECONDS (the page asks every few seconds).
_RATE_WINDOW_SECONDS = 30.0
_RATE_MIN_SECONDS = 2.0
_METRICS_TIMEOUT = httpx.Timeout(1.5)


# What the vLLM server is generating now, from its Prometheus counters: the running requests
# (vllm:num_requests_running) and the generated tokens per second of all of them together (the
# growth of vllm:generation_tokens_total between samples). The counters are the server's own,
# so a report that uses the same server would count too; the page shows them only while a
# level works, and a local report pauses the learning. Nothing is stored beyond the samples of
# the last half minute, and a failed read shows nothing.
class GenerationMeter:
    def __init__(
        self,
        vllm_api_base: str,
        *,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = str(httpx.URL(vllm_api_base).copy_with(path="/metrics"))
        self._http = http or httpx.Client()
        self._rate = _CounterRate(clock)

    def read(self, served_model: str) -> GenerationState | None:
        try:
            response = self._http.get(self._url, timeout=_METRICS_TIMEOUT)
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        running = generated = None
        label = f'model_name="{served_model}"'
        for line in response.text.splitlines():
            match = _METRIC_LINE.match(line)
            if match is None or label not in match.group(2):
                continue
            try:
                value = float(match.group(3))
            except ValueError:
                continue
            if match.group(1) == "vllm:num_requests_running":
                running = (running or 0.0) + value
            elif match.group(1) == "vllm:generation_tokens_total":
                generated = (generated or 0.0) + value
        if running is None or generated is None:
            return None
        return {
            "tokensPerSecond": self._rate.read(served_model, generated),
            "activeRequests": int(running),
        }


# The growth per second of a server's token counter over its latest samples, per served model.
class _CounterRate:
    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._samples: dict[str, deque[tuple[float, float]]] = {}
        self._lock = threading.Lock()

    def read(self, served_model: str, total: float) -> float | None:
        now = self._clock()
        with self._lock:
            samples = self._samples.setdefault(served_model, deque())
            # A smaller counter means the server restarted: its earlier samples no longer count.
            if samples and total < samples[-1][1]:
                samples.clear()
            samples.append((now, total))
            while len(samples) > 2 and now - samples[1][0] >= _RATE_WINDOW_SECONDS:
                samples.popleft()
            first_time, first_value = samples[0]
            if now - first_time < _RATE_MIN_SECONDS:
                return None
            return round((total - first_value) / (now - first_time), 1)


# The requests (one per embedded window) the embedding server (vLLM, pooling runner) has now, from
# its Prometheus metrics. vllm:num_requests_running is read after a step's finished requests have
# left, and an embedding finishes in the step that reads it, so the gauge counts only the one cut by
# the step's token limit (always 1). The active requests are therefore the server's mean per step
# (vllm:request_success_total / vllm:iteration_tokens_total_count, over the server's life, which is
# one build), out of those it holds (running + waiting). The speed is the growth of the prompt
# tokens it has read (vllm:prompt_tokens_total). A failed read shows nothing.
class EmbedMeter:
    def __init__(
        self,
        vllm_embed_base: str,
        *,
        http: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._url = str(httpx.URL(vllm_embed_base).copy_with(path="/metrics"))
        self._http = http or httpx.Client()
        self._rate = _CounterRate(clock)

    def read(self, served_model: str) -> EmbedLoadState | None:
        try:
            response = self._http.get(self._url, timeout=_METRICS_TIMEOUT)
            response.raise_for_status()
        except httpx.HTTPError:
            return None
        totals: dict[str, float] = {}
        label = f'model_name="{served_model}"'
        for line in response.text.splitlines():
            match = _METRIC_LINE.match(line)
            if match is None or label not in match.group(2):
                continue
            try:
                value = float(match.group(3))
            except ValueError:
                continue
            totals[match.group(1)] = totals.get(match.group(1), 0.0) + value
        running = totals.get("vllm:num_requests_running")
        waiting = totals.get("vllm:num_requests_waiting")
        if running is None or waiting is None:
            return None
        steps = totals.get("vllm:iteration_tokens_total_count", 0.0)
        per_step = totals.get("vllm:request_success_total", 0.0) / steps if steps else 0.0
        held = int(running + waiting)
        active = min(held, max(int(running), round(per_step)))
        read = totals.get("vllm:prompt_tokens_total")
        return {
            "running": active,
            "waiting": held - active,
            "tokensPerSecond": None if read is None else self._rate.read(served_model, read),
        }


def knowledge_models(settings: Settings) -> dict[Level, str]:
    return {
        INDEX_LEVEL: index_model(),
        POSITIVE_LEVEL: positive_model(settings),
        SAFETY_LEVEL: safety_model(settings),
        SUBSTANCES_LEVEL: settings.knowledge_substances_model,
        MICROBES_LEVEL: settings.knowledge_microbes_model,
        FACTS_LEVEL: settings.knowledge_facts_model,
        DOSSIERS_LEVEL: settings.knowledge_dossiers_model,
        THEMES_LEVEL: settings.knowledge_themes_model,
        LINKS_LEVEL: settings.knowledge_links_model,
        DREAMS_LEVEL: settings.knowledge_dreams_model,
    }


class LearningControl:
    def __init__(
        self,
        settings: Settings,
        snapshot: Callable[[], LearningSnapshot],
        runtime: VllmRuntime | None,
        meter: GenerationMeter | None = None,
        embed_meter: EmbedMeter | None = None,
        pending: Callable[[str | None], list[PendingSource] | None] | None = None,
    ) -> None:
        self._settings = settings
        # The sources that wait for the index, by the index's generation (ai.ingestion_control).
        self._pending = pending
        self._notice: tuple[float, LearningNotice] | None = None
        self._notice_lock = threading.Lock()
        self._models = knowledge_models(settings)
        self._languages = knowledge_languages(settings)
        self._snapshot = snapshot
        self._runtime = runtime
        self._meter = meter
        self._embed_meter = embed_meter

    # The substances' hash covers the catalog products they ask about, and the microbes' the
    # microorganism catalog they match names to, which only the snapshot knows; with a catalog that
    # cannot be read it stays unknown and is not compared.
    def _prompts(self, snapshot: LearningSnapshot) -> dict[tuple[Level, str], str]:
        catalog = snapshot.substances_catalog
        microbes = snapshot.microbe_catalog
        return {
            **(
                {
                    (MICROBES_LEVEL, language): microbes_prompt_sha256(microbes)
                    for language in self._languages
                }
                if microbes is not None
                else {}
            ),
            **(
                {
                    (SUBSTANCES_LEVEL, language): substances_prompt_sha256(catalog)
                    for language in self._languages
                }
                if catalog is not None
                else {}
            ),
            **{(INDEX_LEVEL, language): index_prompt_sha256() for language in self._languages},
            **{
                (POSITIVE_LEVEL, language): self._positive_prompt(language)
                for language in self._languages
            },
            **{
                (SAFETY_LEVEL, language): safety_prompt_sha256(self._settings)
                for language in self._languages
            },
            **{(FACTS_LEVEL, language): prompt_sha256(language) for language in self._languages},
            **{
                (DOSSIERS_LEVEL, language): dossier_prompt_sha256(language)
                for language in self._languages
            },
            **{
                (THEMES_LEVEL, language): theme_prompt_sha256(language)
                for language in self._languages
            },
            **{
                (LINKS_LEVEL, language): discovery_prompt_sha256(language)
                for language in self._languages
            },
            **{
                (DREAMS_LEVEL, language): dream_prompt_sha256(language)
                for language in self._languages
            },
        }

    # Whether the learning has closed the chat, read by every chat on its own timer: the host
    # agent's jobs and the database are asked at most every few seconds. A state that cannot be read
    # leaves the chat open, since the chat itself would fail on the same database.
    def notice(self) -> LearningNotice:
        with self._notice_lock:
            now = time.monotonic()
            if self._notice is not None and now - self._notice[0] < _NOTICE_SECONDS:
                return self._notice[1]
            try:
                snapshot = self._snapshot()
                jobs = self._runtime.knowledge_jobs() if self._runtime is not None else None
                in_progress = learning_in_progress(snapshot, jobs)
                notice: LearningNotice = {
                    "inProgress": in_progress,
                    "etaSeconds": None,
                    "activity": None,
                    "queue": [],
                    "kind": "learning",
                }
                # Without the agent's jobs nothing tells which level is at work.
                if in_progress and jobs is not None:
                    state = self._state(snapshot, jobs)
                    notice["etaSeconds"] = learning_eta(state)
                    notice["activity"] = notice_activity(snapshot, state)
                    notice["queue"] = [level_number(level) for level in state["queue"]]
            except Exception:
                logger.warning("learning_notice_unavailable", exc_info=True)
                notice = {
                    "inProgress": False,
                    "etaSeconds": None,
                    "activity": None,
                    "queue": [],
                    "kind": "learning",
                }
            self._notice = (now, notice)
            return notice

    def _positive_prompt(self, language: str) -> str:
        with language_scope(validate_language(language)):
            return positive_prompt_sha256(self._settings)

    def _require_runtime(self) -> VllmRuntime:
        if self._runtime is None:
            raise ApplicationError(
                "LLM_ORCHESTRATOR_UNAVAILABLE", tr("errors.llm_orchestrator_unavailable"), 503
            )
        return self._runtime

    def _state(self, snapshot: LearningSnapshot, jobs: BuildJobs | None) -> LearningState:
        return learning_state(
            snapshot,
            jobs,
            self._models,
            self._prompts(snapshot),
            self._languages,
            {
                language: consolidation_version(language, snapshot.microbe_catalog)
                for language in self._languages
            },
        )

    def state(self) -> LearningState:
        jobs = self._runtime.knowledge_jobs() if self._runtime is not None else None
        snapshot = self._snapshot()
        state = self._state(snapshot, jobs)
        if self._pending is not None:
            state["pendingSources"] = self._pending(snapshot.index_generation)
        if self._meter is not None:
            for level in state["levels"]:
                # The levels built from the corpus, the cloud levels and the safety lists on vLLM
                # are catalog names; the other models (the
                # embedder, the host Ollama's tags) have no generation to meter.
                spec = REPORT_MODELS.get(cast(ReportModel, level["model"]))
                if (
                    spec is not None
                    and level["status"] in ("running", "stopping")
                    and spec.provider == "vllm"
                ):
                    level["generation"] = self._meter.read(spec.model)
        if self._embed_meter is not None:
            for level in state["levels"]:
                if level["status"] in ("running", "stopping") and (
                    level["level"] == INDEX_LEVEL or level["phase"] == "embedding"
                ):
                    level["embedRequests"] = self._embed_meter.read(self._models[INDEX_LEVEL])
        return state

    def _agent_jobs(self, runtime: VllmRuntime) -> BuildJobs:
        jobs = runtime.knowledge_jobs()
        if jobs is None:
            raise ApplicationError(
                "LLM_HOST_AGENT_UNAVAILABLE", tr("errors.llm_host_agent_unavailable"), 503
            )
        return jobs

    # Refused during an index sync (the build would be refused too) and beside a build this app
    # did not start.
    @staticmethod
    def _require_no_other_build(snapshot: LearningSnapshot, jobs: BuildJobs) -> None:
        if snapshot.index_maintenance and not jobs.active:
            raise IndexUnavailable()
        if snapshot.build_lock_held and not jobs.active:
            raise ApplicationError(
                "KNOWLEDGE_BUILD_RUNNING", tr("errors.knowledge_build_running"), 409
            )

    # The levels join the admin's pool; they run only while the pool is on. A level that reads one
    # neither published nor in the pool needs include_lower, and the facts need confirm_removal
    # when it would withdraw the sources of over a fifth of its fragments (an interrupted reindex must
    # not empty the knowledge's sources). `sizes` are the dataset sizes the admin chose per level: the
    # levels that join keep theirs (a lower level added by include_lower included), and one not below
    # the level's total means all its data.
    def add(
        self,
        levels: Sequence[Job],
        include_lower: bool,
        confirm_removal: bool,
        sizes: Mapping[Job, int],
        ranking: str,
    ) -> LearningState:
        runtime = self._require_runtime()
        snapshot = self._snapshot()
        jobs = self._agent_jobs(runtime)
        plan = plan_pool(
            levels, include_lower, published_levels(snapshot, self._languages), jobs.pool
        )
        removal = FACTS_LEVEL in plan and FACTS_LEVEL not in jobs.pool
        if removal and not confirm_removal:
            refusal = removal_confirmation(snapshot, self._languages)
            if refusal is not None:
                raise refusal
        totals = dataset_totals(snapshot, self._languages)
        chosen = {
            level: size
            for level, size in sizes.items()
            if level in plan and (level not in totals or size < totals[level])
        }
        runtime.pool_knowledge(plan, removal and confirm_removal, chosen, ranking)
        self._notice = None
        return self.state()

    # The pool goes on: its levels run one after another. While a build of the agent is still
    # stopping, its model servers are left alone.
    def start(self) -> LearningState:
        runtime = self._require_runtime()
        jobs = self._agent_jobs(runtime)
        self._require_no_other_build(self._snapshot(), jobs)
        runtime.start_knowledge(() if jobs.active else jobs.pool)
        self._notice = None
        return self.state()

    # The safety lists' product warnings, from the published positive ranking: a run of a few seconds
    # outside the pool, which stays as it is.
    def warnings(self) -> LearningState:
        runtime = self._require_runtime()
        snapshot = self._snapshot()
        self._require_no_other_build(snapshot, self._agent_jobs(runtime))
        published = published_levels(snapshot, self._languages)
        for lower in (POSITIVE_LEVEL, INDEX_LEVEL):
            if lower not in published:
                raise lower_level_required(SAFETY_LEVEL, lower)
        runtime.start_knowledge((), caution=True)
        self._notice = None
        return self.state()

    # The "shut the computer down when the pool ends" box: it counts only when the pool ends by itself,
    # and unticking it during the countdown cancels the shutdown.
    def set_shutdown(self, wanted: bool) -> LearningState:
        self._require_runtime().set_knowledge_shutdown(wanted)
        return self.state()

    # A links run waiting for GPU memory before its KGE training (LevelState.kgeMemory) measures
    # again; the admin closed what held the GPU. Giving up is taking the level out of the pool.
    def retry(self) -> LearningState:
        self._require_runtime().retry_knowledge()
        return self.state()

    # The pool goes off and keeps its levels; the one at work stops and the next start continues it.
    # With nothing of the agent's at work it stops a build started by hand.
    def stop(self) -> LearningState:
        self._require_runtime().stop_knowledge()
        self._notice = None
        return self.state()

    # Levels taken out of the pool; the one at work, when named, stops and the next one starts. None:
    # every level that waits.
    def remove(self, levels: Sequence[Job] | None) -> LearningState:
        self._require_runtime().unpool_knowledge(levels)
        self._notice = None
        return self.state()

    # The waiting levels in the order the admin arranged them, any order: one placed before a level
    # it reads runs on what that level has published (the state warns about it, orderWarnings).
    def reorder(self, levels: Sequence[Job]) -> LearningState:
        self._require_runtime().order_knowledge(levels)
        self._notice = None
        return self.state()
