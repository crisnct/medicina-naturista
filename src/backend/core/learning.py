"""Pure rules of the multilevel learning control (plan 2026-11-27, 5.4b): level states, the order the
levels start in and the time left.

No I/O: the database snapshot and the LLM host agent's jobs come in as values. A level builds on a
published lower level, one level runs at a time, and the time left is the units left times a moving
average of the seconds per unit that the build keeps itself, so pauses never enter it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, NotRequired, TypedDict

from backend.core.errors import ApplicationError
from backend.core.ingestion import PendingSource
from backend.core.language import LANGUAGES, RANKING_LANGUAGE, Language
from backend.core.texts import tr

# The levels, numbered by what they build (plan 2026-11-30, section 6; the numbers of the knowledge
# levels moved up by two when the index stages became levels 0-2): 0 the index, 1 the positive
# rankings, 2 the safety lists, 3 the facts, 4 the dossiers, 5 the themes and rules, 6 the links
# (hypotheses of the discovery), 7 the free hypotheses, 8 the bioactive substances of the products
# (plan 2026-12-15). Levels 0-2 and 8 keep their data in their own tables; their runs in
# knowledge_runs are the control rows of the learning card (status, progress).
INDEX_LEVEL = 0
POSITIVE_LEVEL = 1
SAFETY_LEVEL = 2
FACTS_LEVEL = 3
DOSSIERS_LEVEL = 4
THEMES_LEVEL = 5
LINKS_LEVEL = 6
DREAMS_LEVEL = 7
SUBSTANCES_LEVEL = 8
# 9 the microorganisms each of those substances acts against (plan 2026-12-18); like level 8 it
# keeps its data in its own tables.
MICROBES_LEVEL = 9
# The levels that ask the paid cloud model, so the only ones with a cost to show.
CLOUD_LEVELS = (SUBSTANCES_LEVEL, MICROBES_LEVEL)
# Level 7 ("visare si tribunal", plan 2026-12-08) is a loop that runs until the admin stops it: it is
# started on its own (never by "start all"), waits last in the queue and gives its place to any
# other level started while it runs (D5; the host agent does it).
LEVELS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)
# The levels scripts/build_knowledge.py can build; another level is shown, but not started.
IMPLEMENTED_LEVELS = (0, 1, 2, 3, 4, 5, 6, 7, 8, 9)
LOOP_LEVEL = 7
# The order the levels start and run in, which is the chain a start follows (each level needs the
# one before it here). Level 8 reads only the catalog and comes after level 2, not after level 7;
# level 9 reads level 8 and follows it; the host agent's queue keeps the same order
# (scripts.llm_host_agent.LEVEL_ORDER).
LEVEL_ORDER = (0, 1, 2, 8, 9, 3, 4, 5, 6, 7)
# The search formula's evaluation (plan 8.5, stage E13) is a job of the same queue after the levels,
# `build_knowledge --level 10`; it builds no knowledge, so it needs no lower level and has no run in
# knowledge_runs (migration 059 has its own table). It kept number 5 until the loop claimed it
# (migration 061) and number 9 until level 9 took it (plan 2026-12-18); the value is an internal
# job id, higher than every level so it stays last in the queue.
FORMULA_LEVEL = 10
JOB_LEVELS = (*LEVELS, FORMULA_LEVEL)
# Statuses of an unfinished full run, which the next start of its level continues.
UNFINISHED_STATUSES = frozenset({"queued", "running", "paused", "stopping", "failed"})
# How long an epoch of level 7 lasts (ai.knowledge_l5_population.EPOCH_HOURS), to tell the time of an epoch
# published before its run counted it.
_EPOCH_SECONDS = 4 * 3600
# Weight of the newest sample in the moving average of the seconds per unit: the estimate follows a
# change of speed within a few samples and does not jump on one slow batch.
SPEED_SMOOTHING = 0.3
# Units per speed sample (about a minute of level 3 on vLLM); before the first one the time left is
# unknown, unless an earlier run with the same model gave a speed to start from.
SPEED_SAMPLE_UNITS = 20
# Units the time left looks back on to tell how many of the next ones the cache (or a skip) will
# answer at once. A resumed run's first units come from the cache in milliseconds; averaged over
# the whole process they carried into hours of model work after them (2026-11-30, run 29: 0.43 s
# per fragment shown for 2.6 s measured, 56 min shown for about 5 h).
RECENT_UNITS = 200
# Share of the published level 3's fragments that may leave the index before level 3 removes their
# sources only on the admin's confirmation (plan 5.4c): an interrupted or empty reindex must not
# empty the knowledge's sources.
REMOVAL_CONFIRM_SHARE = 0.2


# The dataset sizes the card offers per level below "all of it" (plan 2026-12-08, section 3), in
# the level's units: fragments, dossiers, themes, candidates, labelled queries. A size that is not
# below the level's current total is not offered.
DATASET_SIZES: Mapping[int, tuple[int, ...]] = {
    # Level 0's sizes are documents written: the first N of those that changed (the others stay as
    # they were and the next run finds them again).
    0: (10, 100),
    # Levels 1 and 2 count plants and products: a size classifies those of that many that still
    # have unanswered pairs or products, keeps the answers in the cache and publishes nothing.
    1: (10, 100, 500),
    2: (10, 100, 500),
    3: (100, 500, 2_000, 6_000),
    4: (30, 150, 600),
    5: (5, 15),
    6: (50, 300, 1_000, 2_500),
    # Level 7's sizes are iterations of its loop (plan 2026-12-08, 6: "Proba"); "all" runs until
    # stopped.
    7: (3, 10, 30),
    # Level 8 counts products; one request holds 40 of them.
    SUBSTANCES_LEVEL: (25, 100, 500),
    # Level 9 counts substances; one request holds 40 of them.
    MICROBES_LEVEL: (40, 200, 800),
    # The formula's sizes are probes: only an evaluation on all the queries proposes a formula.
    FORMULA_LEVEL: (20, 60),
}


# The dataset size a run was started on (`build_knowledge --size N`), from its counters: None for a
# run on all the data. A run on N units publishes like one on all of them (plan 2026-12-08, D1).
def dataset_size(counters: Mapping[str, Any]) -> int | None:
    size = counters.get("dataset_size")
    return size if isinstance(size, int) and not isinstance(size, bool) else None


# The counters a new run starts with for its dataset size: none for all the data.
def dataset_counters(size: int | None) -> dict[str, Any]:
    return {} if size is None else {"dataset_size": size}


LevelStatus = Literal[
    "not_implemented",
    "running",
    "stopping",
    "paused_for_report",
    "queued",
    "published",
    "partial",
    "stopped",
    "failed",
    "not_built",
]
# Why a published level needs a new run: another model or prompt, a changed index or a newer
# consolidation (level 3), or a level it reads that changed after it (DEPENDENCIES).
OutdatedReason = Literal["model", "prompt", "index", "consolidation", "lower_level"]


@dataclass(frozen=True)
class IndexChanges:
    """A language's distinct fragments in the index against those its published level 3 processed:
    new ones (to extract), removed ones (whose sources level 3 withdraws) and all processed."""

    new: int
    removed: int
    processed: int

    @property
    def removed_percent(self) -> int:
        return round(100 * self.removed / self.processed) if self.processed else 0

    @property
    def needs_confirmation(self) -> bool:
        return self.processed > 0 and self.removed > REMOVAL_CONFIRM_SHARE * self.processed


@dataclass(frozen=True)
class KnowledgeRun:
    run_id: int
    language: str
    level: int
    model: str
    prompt_sha256: str
    status: str
    is_active: bool
    units_total: int | None
    units_done: int
    published_utc: datetime | None
    counters: Mapping[str, Any]
    # The failure of a run in status failed, for the admin's error window (migration 064).
    error: Mapping[str, Any] | None = None

    @property
    def unfinished(self) -> bool:
        return not self.is_active and self.status in UNFINISHED_STATUSES

    @property
    def seconds_per_unit(self) -> float | None:
        value = self.counters.get("seconds_per_unit")
        return float(value) if isinstance(value, (int, float)) and value > 0 else None

    # Seconds per fragment still to do, as the build last measured it: the cache's share of the
    # fragments at the cache's time, the rest at the model's speed; the model's speed until then.
    @property
    def seconds_per_fragment(self) -> float | None:
        value = self.counters.get("seconds_per_fragment")
        if isinstance(value, (int, float)) and value > 0:
            return float(value)
        return self.seconds_per_unit

    # The time the build worked on the run, pauses left out, summed over every resume: the phases a
    # level counts (3: extraction, vectors, consolidation; 4: preparation and writing; 5: preparation,
    # names, rules; 6: preparation and generation) or the one figure of levels 0-2 and 7. None for a
    # run that recorded none of them.
    @property
    def work_seconds(self) -> int | None:
        keys = (
            "extraction_seconds",
            "embedding_seconds",
            "consolidation_seconds",
            "preparing_seconds",
            "writing_seconds",
            "naming_seconds",
            "rules_seconds",
            "generation_seconds",
            "seconds",
        )
        parts = [self.counters.get(key) for key in keys]
        values = [float(part) for part in parts if isinstance(part, (int, float))]
        if values:
            return round(sum(values))
        return self._epoch_seconds() if self.level == LOOP_LEVEL else None

    # The loop's earlier epochs ran their whole time, so what is left since it started is this one.
    def _epoch_seconds(self) -> int | None:
        started, closed = self.counters.get("started_utc"), self.counters.get("closed_utc")
        epoch = self.counters.get("epoch")
        if not (isinstance(started, str) and isinstance(closed, str) and isinstance(epoch, int)):
            return None
        elapsed = datetime.fromisoformat(closed) - datetime.fromisoformat(started)
        seconds = elapsed.total_seconds() - (epoch - 1) * _EPOCH_SECONDS
        return round(seconds) if seconds > 0 else None

    # The data the run was built on, in its level's units (those of the dataset column): the size
    # of a run on part of them, else all it counted.
    @property
    def data_units(self) -> int | None:
        if self.level == LOOP_LEVEL:
            value = self.counters.get("iterations")
        elif self.level == INDEX_LEVEL:
            value = self.units_total
        else:
            value = dataset_size(self.counters) or self.counters.get("dataset_total")
            # Levels 1 and 2 count requests in their units, not plants or products.
            if value is None and self.level >= FACTS_LEVEL:
                value = self.units_total
        return value if isinstance(value, int) and value > 0 else None


@dataclass(frozen=True)
class FormulaSnapshot:
    """The search formula's evaluation as the database shows it: the newest finished one and the run
    in progress (its step and counted units)."""

    evaluated_utc: datetime | None
    outcome: str | None
    duration_seconds: int | None
    phase: str | None = None
    units_done: int = 0
    units_total: int | None = None
    seconds_per_unit: float | None = None
    # The newest finished evaluation's queries, its dataset size (None: all of them) and the
    # labelled queries there were then.
    queries: int | None = None
    dataset_size: int | None = None
    dataset_total: int | None = None
    # The formula and K the newest evaluation on all the queries proposed (None: it found none).
    proposed_formula: str | None = None
    proposed_k: int | None = None
    # The newest run, when the admin stopped it: its dataset size (None: all the queries) and the
    # queries it kept for the next start, of how many.
    stopped: bool = False
    stopped_size: int | None = None
    stopped_done: int | None = None
    # The newest run's failure, when it failed (migration 064).
    error: Mapping[str, Any] | None = None
    stopped_total: int | None = None


@dataclass(frozen=True)
class LearningSnapshot:
    # The newest full run (samples excluded) and the published run of each language and level.
    latest: tuple[KnowledgeRun, ...]
    active: tuple[KnowledgeRun, ...]
    # Distinct fragment texts per language: the units of a new level-3 run.
    fragments: Mapping[str, int]
    index_generation: str | None
    # An index sync holds the index lock: a build would be refused.
    index_maintenance: bool
    # Some process holds the knowledge build lock (the agent's build, or one started by hand).
    build_lock_held: bool
    # Seconds per unit of the newest finished run of each level with its configured model.
    previous_speed: Mapping[int, float]
    # Per language, the index changes since its published level 3 (none without one).
    index_changes: Mapping[str, IndexChanges] = field(default_factory=dict)
    # The search formula's evaluation; None without migration 059.
    formula: FormulaSnapshot | None = None
    # A publication of the index did not finish (its marker exists, plan 2026-11-30, 3.1): readers
    # refuse the index, no level above 0 can start, and level 0 goes on from where it stopped.
    index_incomplete: bool = False
    # The hash of the catalog products level 8 covers (ai.herb_substances.catalog_hash), part of
    # its prompt hash; None when the catalog cannot be read.
    substances_catalog: str | None = None
    # The hash of the microbe catalog level 3 reads (ai.knowledge_microbes.catalog_hash), part of
    # the consolidation version of a language with node kinds and of level 9's prompt hash; None
    # leaves it out.
    microbe_catalog: str | None = None
    # Euro paid to the cloud model per level (8 and 9), all runs together (plan 2026-12-18); a
    # level without a row has paid nothing.
    cloud_costs: Mapping[int, Decimal] = field(default_factory=dict)
    # The same, per run (by run id), for the newest run of each of those levels; a resumed run
    # keeps its id, so its earlier requests are in the sum.
    cloud_run_costs: Mapping[int, Decimal] = field(default_factory=dict)


@dataclass(frozen=True)
class BuildJobs:
    """The LLM host agent's knowledge jobs: the level whose process runs (`active`) or waits for a
    local report to end (`paused`), and the levels queued after it."""

    level: int | None
    active: bool
    stopping: bool
    paused: bool
    queue: tuple[int, ...]
    last: Mapping[str, Any] | None
    # The dataset size of the scheduled levels started on part of their data.
    sizes: Mapping[int, int] = field(default_factory=dict)
    # The admin's "shut the computer down when the learning ends", and the seconds left of the
    # countdown the agent started after the chain's last level ended (None: not counting down).
    shutdown: bool = False
    shutdown_seconds: int | None = None

    # The agent's reply is checked field by field; anything malformed counts as no job.
    @classmethod
    def from_agent(cls, reply: Mapping[str, Any]) -> BuildJobs:
        level = reply.get("level")
        queue = reply.get("queue")
        last = reply.get("last")
        sizes = reply.get("sizes")
        seconds = reply.get("shutdownSeconds")
        return cls(
            level if isinstance(level, int) and level in JOB_LEVELS else None,
            reply.get("active") is True,
            reply.get("stopping") is True,
            reply.get("paused") is True,
            tuple(item for item in queue if isinstance(item, int) and item in JOB_LEVELS)
            if isinstance(queue, list)
            else (),
            last if isinstance(last, dict) else None,
            {
                int(key): size
                for key, size in sizes.items()
                if isinstance(key, str)
                and key.isdigit()
                and int(key) in JOB_LEVELS
                and isinstance(size, int)
                and not isinstance(size, bool)
                and size > 0
            }
            if isinstance(sizes, dict)
            else {},
            reply.get("shutdown") is True,
            seconds if isinstance(seconds, int) and not isinstance(seconds, bool) else None,
        )

    # The size a scheduled level runs on; None for all its data, or when it is not scheduled.
    def size_of(self, level: int) -> int | None:
        return self.sizes.get(level) if level in self.scheduled else None

    @property
    def scheduled(self) -> frozenset[int]:
        return frozenset({*self.queue, *((self.level,) if self.level is not None else ())})


class LanguageState(TypedDict):
    language: str
    runStatus: str | None
    published: str | None
    model: str | None
    unitsDone: int | None
    unitsTotal: int | None
    outdated: list[OutdatedReason]
    # How long the build of the published run worked, pauses left out; None when not published.
    durationSeconds: int | None
    # The data the published run was built on, in the level's units; None when not known.
    datasetUnits: int | None


# What the vLLM server of a working level is generating now: the generated tokens per second of
# all its requests together (None until two samples a few seconds apart exist) and the requests
# it is generating for.
class GenerationState(TypedDict):
    tokensPerSecond: float | None
    activeRequests: int


# The figures a running level 1 found while analysing the plant-condition pairs (what the card
# lists under its progress): the pairs, those the rules left to the model, those answered by the
# cache and the requests the rest needs.
def learning_details(runs: Sequence[KnowledgeRun | None]) -> dict[str, int] | None:
    for run in runs:
        if run is None or not run.unfinished:
            continue
        figures = {
            name: value
            for name in ("pairs", "ambiguous", "cache_hits", "batches")
            if isinstance(value := run.counters.get(name), int)
        }
        if figures:
            return figures
    return None


# The requests the embedding server has now: those it computes and those queued behind them, and
# the tokens it reads per second (None until two samples a few seconds apart exist).
class EmbedLoadState(TypedDict):
    running: int
    waiting: int
    tokensPerSecond: float | None


# The step of a run that prepares its units (level 4: facts, conditions, products, grouping;
# level 5: dossiers, names, themes, fragments), with what it has done of the step when it counts
# (None when it does not).
class PreparationState(TypedDict):
    step: str
    done: int | None
    total: int | None


# A level-6 run waiting for GPU memory before its KGE training (the host agent stopped Ollama and the
# free VRAM is still short): the card asks the admin to free it and retry, or to give up.
class PairEvidenceState(TypedDict):
    checked: int
    withArticles: int


class KgeMemoryState(TypedDict):
    vramFreeGb: float
    vramNeededGb: float
    ramAvailableGb: float | None


# One choice of the dataset column: a size (None: all the data) and the estimated seconds of a run
# on it with the model's measured speed, no answer from the cache (None before a measured run).
class DatasetOption(TypedDict):
    size: int | None
    seconds: int | None


# The dataset column of a level or of the formula (plan 2026-12-08): the sizes offered, the level's
# total units (None before it is known), the size of its scheduled job and of its published run
# (None: all the data, or nothing scheduled or published).
class DatasetState(TypedDict):
    options: list[DatasetOption]
    total: int | None
    running: int | None
    published: int | None
    # A stopped (or failed) run a start continues, and its size (None: all the data): a start on
    # another size begins a new run from 0.
    stopped: bool
    stoppedSize: int | None


class LevelState(TypedDict):
    level: int
    implemented: bool
    model: str
    status: LevelStatus
    phase: str | None
    unitsDone: int | None
    unitsTotal: int | None
    etaSeconds: int | None
    outdated: list[OutdatedReason]
    languages: list[LanguageState]
    # Only on a running or stopping level whose model a vLLM server serves; None otherwise.
    generation: GenerationState | None
    # Only on a running or stopping level 1 whose run has analysed its pairs; None otherwise.
    details: dict[str, int] | None
    # Only on a running or stopping level that embeds (level 0, or a facts run's embedding step).
    embedRequests: EmbedLoadState | None
    # Only while a level-4 or level-5 run prepares and has written its step; None otherwise.
    preparation: PreparationState | None
    # Only while a level-6 run waits for GPU memory for its KGE training; None otherwise.
    kgeMemory: KgeMemoryState | None
    dataset: DatasetState
    # Only for the loop of level 7 that has a run: its figures in place of a time left; None otherwise.
    loop: LoopState | None
    # The failure of the level's newest run, for the admin's error window; None when it did not fail.
    error: Mapping[str, Any] | None
    # Euro paid to the cloud model by levels 8 and 9, all their runs together; None on the other
    # levels, which run on local models. Only the admin's state carries it, never the public notice.
    costEur: float | None
    # Euro the newest run of level 8 or 9 cost, requests of every resume included (0 before its
    # first paid request); None on the other levels and before the level has any run.
    lastRunCostEur: float | None
    # Level 9, once a run finished its evidence phase: the pairs asked of PubMed and those at least
    # one article names; None on the other levels and before such a run.
    pairEvidence: PairEvidenceState | None
    # Level 6, once a run finished: the path of the evaluation report written for the admin to
    # review (counters.evaluation_file); None on the other levels and before such a run.
    evaluationFile: str | None


# The loop of level 7 (plan 2026-12-08, 6): no time left, its figures instead.
class LoopState(TypedDict):
    startedUtc: str | None
    # The epoch (plan 7) and its iterations.
    epoch: int
    iterations: int
    population: int
    written: int
    newPerHour: float | None
    plausibleShare: float | None
    bestStrategy: str | None


# A language's index changes since its published level 3 (plan 5.4c), shown above the levels.
class IndexChangesState(TypedDict):
    language: str
    new: int
    removed: int
    removedPercent: int
    needsConfirmation: bool


FormulaStatus = Literal[
    "running",
    "stopping",
    "paused_for_report",
    "queued",
    "stopped",
    "failed",
    "evaluated",
    "not_evaluated",
]


# The search formula's row of the card (plan 8.5): its job, the step it is at with its counted
# units, and the last evaluation (when, the reports rated then and now, and its result).
class FormulaState(TypedDict):
    status: FormulaStatus
    phase: str | None
    unitsDone: int | None
    unitsTotal: int | None
    etaSeconds: int | None
    evaluatedUtc: str | None
    outcome: str | None
    durationSeconds: int | None
    proposedFormula: str | None
    proposedK: int | None
    # The queries the stopped evaluation kept, of how many.
    stoppedDone: int | None
    stoppedTotal: int | None
    dataset: DatasetState
    error: Mapping[str, Any] | None


class LearningState(TypedDict):
    agentAvailable: bool
    indexMaintenance: bool
    externalBuild: bool
    pausedForReport: bool
    queue: list[int]
    lastExit: dict[str, Any] | None
    # The "shut the computer down when the learning ends" box, and the seconds left of the countdown
    # that follows the end of the chain (None while it does not count down).
    shutdown: bool
    shutdownSeconds: int | None
    levels: list[LevelState]
    indexChanges: list[IndexChangesState]
    formula: FormulaState
    # The documents on disk the index does not hold as they are; None when they cannot be compared.
    pendingSources: NotRequired[list[PendingSource] | None]


def update_speed(previous: float | None, sample: float) -> float:
    if previous is None or previous <= 0:
        return sample
    return SPEED_SMOOTHING * sample + (1 - SPEED_SMOOTHING) * previous


# Seconds per unit still to do: the share of the recent units (True: answered at once, from the
# cache or skipped) at their measured speed, the rest at the model's. None when nothing was done
# yet, or the recent units needed the model and its speed is not measured yet.
def blended_speed(
    recent_fast: Sequence[bool], fast_seconds: float, model_seconds: float | None
) -> float | None:
    if not recent_fast:
        return None
    share = sum(recent_fast) / len(recent_fast)
    if share < 1 and model_seconds is None:
        return None
    return share * fast_seconds + (1 - share) * (model_seconds or 0.0)


# A stopped or failed run with another model or prompt is abandoned: build_knowledge never resumes
# it (it starts a new run), so it shows neither as saved progress nor as a failure. A running run
# stays visible whatever its prompt: the build may run newer code than the web app.
def abandoned(run: KnowledgeRun, model: str, prompt_sha256: str | None) -> bool:
    return (
        run.unfinished
        and run.status in ("paused", "failed", "queued")
        and (
            run.model != model or (prompt_sha256 is not None and run.prompt_sha256 != prompt_sha256)
        )
    )


# A published run that a new run would only repeat: same model and prompt, built from this index
# on the same dataset size (None: all the data) and, at level 3, consolidated by the consolidation
# of its language (`consolidation_versions`, by language; None skips that check).
def up_to_date(
    run: KnowledgeRun,
    model: str,
    prompt_sha256: str | None,
    index_generation: str | None,
    consolidation_versions: Mapping[str, str] | None = None,
    size: int | None = None,
) -> bool:
    return (
        run.model == model
        and run.prompt_sha256 == prompt_sha256
        and run.counters.get("index_generation") == index_generation
        and dataset_size(run.counters) == size
        and not _consolidation_outdated(run, consolidation_versions)
    )


def _consolidation_outdated(run: KnowledgeRun, versions: Mapping[str, str] | None) -> bool:
    return (
        run.level == FACTS_LEVEL
        and versions is not None
        and run.counters.get("consolidation_version") != versions.get(run.language)
    )


# The languages a level is built in: both index languages for levels 0 and 2 (the index and the
# safety lists are not knowledge), Romanian alone for the rankings, which English reads (plan
# 2026-12-11, P2) and for the substances, which do not depend on the language (plan 2026-12-15,
# A8), and the knowledge languages for the others.
def level_languages(level: int, languages: Sequence[Language]) -> Sequence[Language]:
    if level in (POSITIVE_LEVEL, SUBSTANCES_LEVEL, MICROBES_LEVEL):
        return (RANKING_LANGUAGE,)
    return LANGUAGES if level < FACTS_LEVEL else languages


# A level is published when every language it is built in has a published run.
def published_levels(snapshot: LearningSnapshot, languages: Sequence[Language]) -> frozenset[int]:
    keys = {(run.level, run.language) for run in snapshot.active}
    return frozenset(
        level
        for level in LEVELS
        if all((level, language) in keys for language in level_languages(level, languages))
        and not (level == INDEX_LEVEL and snapshot.index_incomplete)
    )


# The levels a start runs, in LEVEL_ORDER. A level whose lower level (the one before it in that
# order) is neither published nor already running or queued needs the admin's consent to build
# that one first (include_lower).
def plan_start(
    level: int | None,
    include_lower: bool,
    published: frozenset[int],
    scheduled: frozenset[int],
) -> tuple[int, ...]:
    if level is None:
        # "Start all" builds what the others need; the loop of level 7 is started on its own.
        return (
            *(lvl for lvl in LEVEL_ORDER if lvl in IMPLEMENTED_LEVELS and lvl != LOOP_LEVEL),
            FORMULA_LEVEL,
        )
    if level == FORMULA_LEVEL:
        return (FORMULA_LEVEL,)
    if level not in IMPLEMENTED_LEVELS:
        raise ApplicationError(
            "KNOWLEDGE_LEVEL_NOT_IMPLEMENTED",
            tr("errors.knowledge_level_not_implemented", level=level),
            409,
        )
    plan = [level]
    position = LEVEL_ORDER.index(level) - 1
    while position >= 0:
        lower = LEVEL_ORDER[position]
        if lower in published or lower in scheduled:
            break
        if not include_lower:
            raise ApplicationError(
                "KNOWLEDGE_LOWER_LEVEL_REQUIRED",
                tr("errors.knowledge_lower_level_required", level=level, lower=lower),
                409,
            )
        if lower not in IMPLEMENTED_LEVELS:
            raise ApplicationError(
                "KNOWLEDGE_LEVEL_NOT_IMPLEMENTED",
                tr("errors.knowledge_level_not_implemented", level=lower),
                409,
            )
        plan.insert(0, lower)
        position -= 1
    # With the consent, a level already running or queued below the plan ("continue with the next
    # levels") brings in every level between it and the plan, published or not, so the levels
    # always run in order and each one builds on the fresh one below it.
    first = LEVEL_ORDER.index(plan[0])
    below = [
        LEVEL_ORDER.index(scheduled_level)
        for scheduled_level in scheduled
        if scheduled_level in LEVEL_ORDER and LEVEL_ORDER.index(scheduled_level) < first
    ]
    if include_lower and below:
        plan[:0] = LEVEL_ORDER[max(below) + 1 : first]
    return tuple(plan)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


# The counters a level-7 epoch names its lower levels by (their stored names keep the old numbers)
# and the levels they stand for.
LOOP_LOWER_RUNS = (
    ("l1_run_id", FACTS_LEVEL),
    ("l2_run_id", DOSSIERS_LEVEL),
    ("l3_run_id", THEMES_LEVEL),
    ("l4_run_id", LINKS_LEVEL),
)


@dataclass(frozen=True)
class Dependencies:
    # The run's counters name the index generation it was built from.
    index: bool = False
    # (counter, level): the levels whose run the counters name, compared by id. A run built on
    # another run than the active one is outdated, as is one whose run is no longer published.
    runs: tuple[tuple[str, int], ...] = ()
    # The levels read without their run in the counters, compared by publication time.
    published: tuple[int, ...] = ()


# What each level reads, in one place (review 2026-12-15, P35). Not a chain: level 2 reads only the
# catalog, level 3 only the index, level 4 reads levels 1 and 3. A level read through another
# one is not listed (level 4 reads the index through level 3): that one shows as outdated first.
DEPENDENCIES: dict[int, Dependencies] = {
    POSITIVE_LEVEL: Dependencies(index=True),
    FACTS_LEVEL: Dependencies(index=True),
    # The rankings (knowledge_dossiers_build); no warning since plan N5.
    DOSSIERS_LEVEL: Dependencies(runs=(("l1_run_id", FACTS_LEVEL),), published=(POSITIVE_LEVEL,)),
    # The graph of the level 3 that level 4 was built on, and that level 4.
    THEMES_LEVEL: Dependencies(runs=(("l1_run_id", FACTS_LEVEL), ("l2_run_id", DOSSIERS_LEVEL))),
    # The safety messages are read by knowledge_level_four.product_warnings.
    LINKS_LEVEL: Dependencies(
        runs=(
            ("l1_run_id", FACTS_LEVEL),
            ("l2_run_id", DOSSIERS_LEVEL),
            ("l3_run_id", THEMES_LEVEL),
        ),
        # Level 8's model edges join its graph (plan 2026-12-18); levels 3-5 do not read them.
        published=(SAFETY_LEVEL, SUBSTANCES_LEVEL),
    ),
    LOOP_LEVEL: Dependencies(runs=LOOP_LOWER_RUNS, published=(SAFETY_LEVEL, SUBSTANCES_LEVEL)),
    # The published level 8 it was asked about; its other input, the microorganism catalog, is
    # part of its prompt hash (plan 2026-12-18, A4). No level reads level 9, so it outdates none.
    MICROBES_LEVEL: Dependencies(runs=(("l8_run_id", SUBSTANCES_LEVEL),)),
}


# The reasons a published run is outdated by what it reads (DEPENDENCIES).
def _dependencies_outdated(
    run: KnowledgeRun,
    index_generation: str | None,
    active: Mapping[tuple[int, str], KnowledgeRun],
    language: str,
) -> list[OutdatedReason]:
    needs = DEPENDENCIES.get(run.level, Dependencies())
    reasons: list[OutdatedReason] = []
    if needs.index and run.counters.get("index_generation") != index_generation:
        reasons.append("index")
    other_run = any(
        lower is None or str(run.counters.get(name)) != str(lower.run_id)
        for name, level in needs.runs
        for lower in (active.get((level, language)),)
    )
    newer = any(
        lower is not None
        and lower.published_utc is not None
        and run.published_utc is not None
        and run.published_utc < lower.published_utc
        for level in needs.published
        # Level 8 has one Romanian run that English reads too (plan 2026-12-18, E4).
        for lower in (
            active.get((level, RANKING_LANGUAGE if level == SUBSTANCES_LEVEL else language)),
        )
    )
    if other_run or newer:
        reasons.append("lower_level")
    return reasons


def _outdated(
    run: KnowledgeRun,
    model: str,
    prompt: str | None,
    index_generation: str | None,
    active: Mapping[tuple[int, str], KnowledgeRun],
    language: str,
    consolidation_versions: Mapping[str, str] | None = None,
) -> list[OutdatedReason]:
    reasons: list[OutdatedReason] = []
    if run.model != model:
        reasons.append("model")
    if prompt is not None and run.prompt_sha256 != prompt:
        reasons.append("prompt")
    if _consolidation_outdated(run, consolidation_versions):
        reasons.append("consolidation")
    reasons.extend(_dependencies_outdated(run, index_generation, active, language))
    return reasons


def _status(
    level: int,
    jobs: BuildJobs | None,
    latest: Sequence[KnowledgeRun | None],
    active: Sequence[KnowledgeRun | None],
) -> LevelStatus:
    if level not in IMPLEMENTED_LEVELS:
        return "not_implemented"
    if jobs is not None and jobs.level == level and jobs.active:
        return "stopping" if jobs.stopping else "running"
    if jobs is not None and jobs.level == level and jobs.paused:
        return "paused_for_report"
    if jobs is not None and level in jobs.queue:
        return "queued"
    unfinished = [run for run in latest if run is not None and run.unfinished]
    if unfinished:
        return "failed" if any(run.status == "failed" for run in unfinished) else "stopped"
    published = sum(run is not None for run in active)
    # The loop of level 7 ends only when stopped: its ready, unpublished run is a stopped one.
    if level == LOOP_LEVEL and not published and any(run is not None for run in latest):
        return "stopped"
    if published == len(active):
        return "published"
    return "partial" if published else "not_built"


# Units done and in all of level 3 for the languages a start would process: an unfinished run
# continues, a published run that is up to date is skipped, any other language starts over with
# every distinct fragment. The higher levels count their units when they are built.
def _facts_work(
    latest: Mapping[str, KnowledgeRun],
    active: Mapping[str, KnowledgeRun],
    snapshot: LearningSnapshot,
    model: str,
    prompts: Mapping[str, str],
    languages: Sequence[Language],
    consolidation_versions: Mapping[str, str] | None = None,
    size: int | None = None,
) -> tuple[int, int]:
    done = total = 0
    for language in languages:
        run = latest.get(language)
        published = active.get(language)
        fragments = snapshot.fragments.get(language, 0)
        # A start on part of the data takes that many fragments; a size of at least every fragment
        # is a start on all of them.
        partial = size if size is not None and size < fragments else None
        if partial is not None:
            fragments = partial
        if run is not None and run.unfinished:
            done += run.units_done
            total += run.units_total or fragments
        elif published is not None and up_to_date(
            published,
            model,
            prompts.get(language),
            snapshot.index_generation,
            consolidation_versions,
            partial,
        ):
            continue
        else:
            total += fragments
    return done, total


def _speed(level: int, runs: Sequence[KnowledgeRun], snapshot: LearningSnapshot) -> float | None:
    unfinished = [run for run in runs if run.unfinished and run.seconds_per_fragment is not None]
    unfinished.sort(key=lambda run: run.status not in ("running", "stopping"))
    if unfinished:
        return unfinished[0].seconds_per_fragment
    return snapshot.previous_speed.get(level)


# While a run computes the vectors of its items, the level's progress counts vectors and the ETA is
# the vectors left at the measured seconds per item plus the fragments still to extract (the other
# languages). Until the build saves its first counts, or before the first page is measured, the
# progress or the ETA is unknown.
def _embedding_work(
    run: KnowledgeRun, fragments_left: int, speed: float | None, status: LevelStatus
) -> tuple[int | None, int | None, int | None]:
    done = run.counters.get("embedding_done")
    total = run.counters.get("embedding_total")
    if not isinstance(done, int) or not isinstance(total, int):
        return None, None, None
    per_item = run.counters.get("embedding_seconds_per_item")
    if status == "stopping" or not isinstance(per_item, (int, float)) or per_item <= 0:
        return done, total, None
    if fragments_left and speed is None:
        return done, total, None
    return done, total, round(max(0, total - done) * per_item + fragments_left * (speed or 0))


# The phases in which a higher level reads its inputs before it counts a unit, with the step it is at
# (level 4 preparing its dossiers, level 5 grouping them into themes, level 6 validating the graph
# and choosing its candidates).
PREPARING_PHASES = frozenset({"preparing", "grouping", "discovering"})


# A higher level counts its units (level 4: dossiers) only once its run has read its inputs, so the
# progress is that of the working run: unknown while it prepares, then the units of every
# unfinished language, the vectors while it embeds. The time left uses the run's own speed.
def _upper_level_work(
    level: int, runs: Sequence[KnowledgeRun], snapshot: LearningSnapshot, status: LevelStatus
) -> tuple[int | None, int | None, int | None, str | None, PreparationState | None]:
    unfinished = [run for run in runs if run.unfinished]
    working = next(
        (run for run in unfinished if run.status in ("running", "stopping")),
        unfinished[0] if unfinished else None,
    )
    if working is None:
        return None, None, None, None, None
    phase = working.counters.get("phase")
    phase = str(phase) if isinstance(phase, str) else None
    speed = _speed(level, unfinished, snapshot)
    index_eta = working.counters.get("eta_seconds")
    if phase == "embedding":
        done, total, eta = _embedding_work(working, 0, speed, status)
        return done, total, eta, phase, None
    if phase in PREPARING_PHASES or not working.units_total:
        return None, None, None, phase, _preparation(working) if phase in PREPARING_PHASES else None
    done = sum(run.units_done for run in unfinished if run.units_total)
    total = sum(run.units_total or 0 for run in unfinished)
    eta = (
        round(max(0, total - done) * speed) if speed is not None and status != "stopping" else None
    )
    # While level 0 computes vectors, its run tells the time left from them, not from the files.
    if level == INDEX_LEVEL and working.counters.get("embedding"):
        eta = index_eta if isinstance(index_eta, int) and status != "stopping" else None
    return done, total, eta, phase, None


# The figures of the newest run of the loop (plan 2026-12-08, 6): iterations, the population, the
# hypotheses written, the new ones per hour over the last hours, the tribunal's plausible share and
# the strategy that gave the most plausible ones.
def _loop_state(runs: Sequence[KnowledgeRun | None]) -> LoopState | None:
    run = next((run for run in runs if run is not None), None)
    if run is None:
        return None
    counters = run.counters

    def count(name: str) -> int:
        value = counters.get(name)
        return value if isinstance(value, int) else 0

    states = counters.get("tribunal_states")
    states = states if isinstance(states, dict) else {}
    judged = sum(value for value in states.values() if isinstance(value, int))
    plausible = states.get("plausible")
    by_strategy = counters.get("plausible_by_strategy")
    by_strategy = by_strategy if isinstance(by_strategy, dict) else {}
    best = max(
        (name for name, value in by_strategy.items() if isinstance(value, int) and value > 0),
        key=lambda name: by_strategy[name],
        default=None,
    )
    saturation = counters.get("saturation")
    rate = saturation.get("new_per_hour") if isinstance(saturation, dict) else None
    return {
        "startedUtc": str(counters["started_utc"]) if counters.get("started_utc") else None,
        "epoch": count("epoch") or 1,
        "iterations": count("iterations"),
        "population": count("population"),
        "written": count("written"),
        "newPerHour": float(rate) if isinstance(rate, (int, float)) else None,
        "plausibleShare": (
            round(plausible / judged, 3) if isinstance(plausible, int) and judged else None
        ),
        "bestStrategy": str(best) if best is not None else None,
    }


def _kge_memory(runs: Sequence[KnowledgeRun | None]) -> KgeMemoryState | None:
    for run in runs:
        if run is None or run.status not in ("running", "stopping"):
            continue
        found = run.counters.get("kge_memory")
        if not isinstance(found, dict):
            continue
        free, needed = found.get("vramFreeGb"), found.get("vramNeededGb")
        ram = found.get("ramAvailableGb")
        if isinstance(free, (int, float)) and isinstance(needed, (int, float)):
            return {
                "vramFreeGb": float(free),
                "vramNeededGb": float(needed),
                "ramAvailableGb": float(ram) if isinstance(ram, (int, float)) else None,
            }
    return None


def _preparation(run: KnowledgeRun) -> PreparationState | None:
    step = run.counters.get("preparing_step")
    if not isinstance(step, str):
        return None
    done, total = run.counters.get("preparing_done"), run.counters.get("preparing_total")
    if not (isinstance(done, int) and isinstance(total, int) and total > 0):
        return {"step": step, "done": None, "total": None}
    return {"step": step, "done": min(done, total), "total": total}


def _formula_status(
    jobs: BuildJobs | None, evaluated: bool, stopped: bool, failed: bool = False
) -> FormulaStatus:
    if jobs is not None and jobs.level == FORMULA_LEVEL and jobs.active:
        return "stopping" if jobs.stopping else "running"
    if jobs is not None and jobs.level == FORMULA_LEVEL and jobs.paused:
        return "paused_for_report"
    if jobs is not None and FORMULA_LEVEL in jobs.queue:
        return "queued"
    if stopped:
        return "stopped"
    if failed:
        return "failed"
    return "evaluated" if evaluated else "not_evaluated"


# The formula's row. While the job works, its step and units come from the run's row; the time left
# is told only for the step that counts queries at a measured speed (the others have no unit).
def formula_state(formula: FormulaSnapshot | None, jobs: BuildJobs | None) -> FormulaState:
    evaluated = formula is not None and formula.evaluated_utc is not None
    status = _formula_status(
        jobs,
        evaluated,
        formula is not None and formula.stopped,
        formula is not None and formula.error is not None,
    )
    working = status in ("running", "stopping", "paused_for_report")
    counted = working and formula is not None and formula.units_total
    eta = None
    if (
        status == "running"
        and formula is not None
        and formula.phase == "collecting"
        and counted
        and formula.seconds_per_unit is not None
    ):
        eta = round(
            max(0, (formula.units_total or 0) - formula.units_done) * formula.seconds_per_unit
        )
    return {
        "status": status,
        "phase": formula.phase if working and formula is not None else None,
        "unitsDone": formula.units_done if counted and formula is not None else None,
        "unitsTotal": formula.units_total if counted and formula is not None else None,
        "etaSeconds": eta,
        "evaluatedUtc": _iso(formula.evaluated_utc) if formula is not None else None,
        "outcome": formula.outcome if formula is not None else None,
        "durationSeconds": formula.duration_seconds if formula is not None else None,
        "proposedFormula": formula.proposed_formula if formula is not None else None,
        "proposedK": formula.proposed_k if formula is not None else None,
        "stoppedDone": formula.stopped_done if formula is not None else None,
        "stoppedTotal": formula.stopped_total if formula is not None else None,
        "dataset": _formula_dataset(formula, jobs),
        "error": formula.error if formula is not None and status == "failed" else None,
    }


# The labelled queries of the newest evaluation on all of them, else the count it recorded.
def _formula_total(formula: FormulaSnapshot | None) -> int | None:
    if formula is None:
        return None
    if formula.dataset_total:
        return formula.dataset_total
    return formula.queries if formula.dataset_size is None else None


def _formula_dataset(formula: FormulaSnapshot | None, jobs: BuildJobs | None) -> DatasetState:
    total = _formula_total(formula)
    per_query = (
        formula.duration_seconds / formula.queries
        if formula is not None and formula.duration_seconds and formula.queries
        else None
    )
    return {
        "options": dataset_options(FORMULA_LEVEL, total, per_query, 0.0),
        "total": total,
        "running": jobs.size_of(FORMULA_LEVEL) if jobs is not None else None,
        "published": formula.dataset_size if formula is not None else None,
        "stopped": formula is not None and formula.stopped and bool(formula.stopped_done),
        "stoppedSize": formula.stopped_size if formula is not None else None,
    }


# The units of a level on all its data: the distinct fragments (level 3), else what its newest run
# recorded (dataset_total, or the units of a run on all the data); None before the level ran.
def level_total(
    level: int,
    runs: Sequence[KnowledgeRun | None],
    snapshot: LearningSnapshot,
    languages: Sequence[Language],
) -> int | None:
    if level == FACTS_LEVEL:
        return (
            max((snapshot.fragments.get(language, 0) for language in languages), default=0) or None
        )
    for run in runs:
        if run is None:
            continue
        total = run.counters.get("dataset_total")
        if isinstance(total, int) and total > 0:
            return total
        if dataset_size(run.counters) is None and run.units_total:
            return run.units_total
    return None


# The totals the start of each level and of the formula compares a chosen size with.
def dataset_totals(snapshot: LearningSnapshot, languages: Sequence[Language]) -> dict[int, int]:
    totals: dict[int, int] = {}
    for level in LEVELS:
        runs = [
            run
            for run in (*snapshot.active, *snapshot.latest)
            if run.level == level and run.language in languages
        ]
        total = level_total(level, runs, snapshot, languages)
        if total is not None:
            totals[level] = total
    formula = _formula_total(snapshot.formula)
    if formula is not None:
        totals[FORMULA_LEVEL] = formula
    return totals


# The choices of the dataset column: the sizes below the total (all of them while it is unknown),
# then all the data; each with N x the seconds per unit plus the level's preparation.
def dataset_options(
    level: int, total: int | None, seconds_per_unit: float | None, preparing: float
) -> list[DatasetOption]:
    def seconds(units: int | None) -> int | None:
        if seconds_per_unit is None or units is None:
            return None
        return round(units * seconds_per_unit + preparing)

    options: list[DatasetOption] = [
        {"size": size, "seconds": seconds(size)}
        for size in DATASET_SIZES.get(level, ())
        if total is None or size < total
    ]
    options.append({"size": None, "seconds": seconds(total)})
    return options


# A level's dataset column; the speed is that of its newest finished run with its model, and the
# preparation (levels 4-6) that of its newest run.
def _level_dataset(
    level: int,
    runs: Sequence[KnowledgeRun | None],
    published: Sequence[KnowledgeRun | None],
    snapshot: LearningSnapshot,
    jobs: BuildJobs | None,
    languages: Sequence[Language],
    changed: bool,
) -> DatasetState:
    ordered = [*published, *runs]
    total = level_total(level, ordered, snapshot, languages)
    preparing = next(
        (
            float(value)
            for run in ordered
            if run is not None
            and isinstance(value := run.counters.get("preparing_seconds"), (int, float))
        ),
        0.0,
    )
    speed = snapshot.previous_speed.get(level)
    sized = next((run for run in published if run is not None), None)
    # What the published run took for each unit, the cache's and the code's answers included, is
    # the best figure for a start with the same model and prompt; the model's speed alone would
    # count a model answer for every unit.
    if (
        not changed
        and sized is not None
        and (POSITIVE_LEVEL <= level <= LINKS_LEVEL or level in (SUBSTANCES_LEVEL, MICROBES_LEVEL))
    ):
        work, units = sized.work_seconds, sized.data_units
        own = sized.counters.get("preparing_seconds")
        counted = float(own) if isinstance(own, (int, float)) else 0.0
        if work is not None and units is not None and work > counted:
            speed = (work - counted) / units
    # Levels 0 and 2 do both languages in one pass and measure their speed over all of it; the
    # other levels measure it per language.
    parts = 1 if level in (INDEX_LEVEL, SAFETY_LEVEL) else len(languages)
    stopped = next((run for run in runs if run is not None and run.unfinished), None)
    return {
        "options": dataset_options(
            level,
            total,
            speed * parts if speed is not None else None,
            preparing * parts,
        ),
        "total": total,
        "running": jobs.size_of(level) if jobs is not None else None,
        "published": dataset_size(sized.counters) if sized is not None else None,
        "stopped": stopped is not None,
        "stoppedSize": dataset_size(stopped.counters) if stopped is not None else None,
    }


# What the newest run of a cloud level cost; its run, not an abandoned one's, whatever its status.
# The figures of level 9's evidence phase, from its newest run that finished it (the newest run
# first, then the published one: a run in work has none yet).
def _pair_evidence(level: int, runs: Sequence[KnowledgeRun | None]) -> PairEvidenceState | None:
    if level != MICROBES_LEVEL:
        return None
    for run in runs:
        if run is None:
            continue
        checked, kept = run.counters.get("pairs_checked"), run.counters.get("pairs_with_articles")
        if isinstance(checked, int) and isinstance(kept, int):
            return {"checked": checked, "withArticles": kept}
    return None


# The evaluation report of level 6's newest run that wrote one (the newest run first, then the
# published one: a run in work has none yet).
def _evaluation_file(level: int, runs: Sequence[KnowledgeRun | None]) -> str | None:
    if level != LINKS_LEVEL:
        return None
    for run in runs:
        found = run.counters.get("evaluation_file") if run is not None else None
        if isinstance(found, str) and found:
            return found
    return None


def _last_run_cost(
    level: int, run: KnowledgeRun | None, snapshot: LearningSnapshot
) -> float | None:
    if level not in CLOUD_LEVELS or run is None:
        return None
    return float(snapshot.cloud_run_costs.get(run.run_id, Decimal(0)))


def learning_state(
    snapshot: LearningSnapshot,
    jobs: BuildJobs | None,
    models: Mapping[int, str],
    prompts: Mapping[tuple[int, str], str],
    languages: Sequence[Language],
    consolidation_versions: Mapping[str, str] | None = None,
) -> LearningState:
    """The card's state for the languages the knowledge is built in (Romanian, plus English when
    enabled); runs of another language are left out. `consolidation_versions` is the level-3
    consolidation the build applies now, by language: a published level 3 with another one is
    outdated."""
    latest = {(run.level, run.language): run for run in snapshot.latest}
    active = {(run.level, run.language): run for run in snapshot.active}
    levels: list[LevelState] = []
    # The rows come by number (L8 last); the order the levels run in is LEVEL_ORDER.
    for level in LEVELS:
        model = models[level]
        built_in = level_languages(level, languages)
        level_latest = [
            run
            if run is None or not abandoned(run, model, prompts.get((level, language)))
            else None
            for language in built_in
            for run in (latest.get((level, language)),)
        ]
        level_active = [active.get((level, language)) for language in built_in]
        status = _status(level, jobs, level_latest, level_active)
        # An index publication that stopped half way is not published, whatever its last run says.
        if (
            level == INDEX_LEVEL
            and snapshot.index_incomplete
            and status in ("published", "partial", "not_built")
        ):
            status = "stopped"
        language_states: list[LanguageState] = []
        reasons: list[OutdatedReason] = []
        for language, run, published in zip(built_in, level_latest, level_active, strict=True):
            # The loop of level 7 never finishes: another prompt or constant only starts its
            # bandit over, and it keeps publishing epochs by itself, so only what it reads can make
            # it outdated (plan 2026-12-12, C7).
            outdated: list[OutdatedReason]
            if published is None:
                outdated = []
            elif level == LOOP_LEVEL:
                outdated = _dependencies_outdated(
                    published, snapshot.index_generation, active, language
                )
            else:
                outdated = _outdated(
                    published,
                    model,
                    prompts.get((level, language)),
                    snapshot.index_generation,
                    active,
                    language,
                    consolidation_versions,
                )
            reasons.extend(reason for reason in outdated if reason not in reasons)
            language_states.append(
                {
                    "language": language,
                    "runStatus": run.status if run is not None else None,
                    "published": _iso(published.published_utc) if published is not None else None,
                    "model": published.model if published is not None else None,
                    "unitsDone": run.units_done if run is not None else None,
                    "unitsTotal": run.units_total if run is not None else None,
                    "outdated": outdated,
                    "durationSeconds": published.work_seconds if published is not None else None,
                    "datasetUnits": published.data_units if published is not None else None,
                }
            )
        units_done = units_total = eta = None
        phase = None
        preparation = None
        if level == FACTS_LEVEL and status in ("running", "stopping", "paused_for_report"):
            units_done, units_total = _facts_work(
                {language: run for language, run in zip(languages, level_latest) if run},
                {language: run for language, run in zip(languages, level_active) if run},
                snapshot,
                model,
                {
                    language: prompts[(FACTS_LEVEL, language)]
                    for language in languages
                    if (FACTS_LEVEL, language) in prompts
                },
                languages,
                consolidation_versions,
                jobs.size_of(FACTS_LEVEL) if jobs is not None else None,
            )
            running = [run for run in level_latest if run is not None and run.unfinished]
            speed = _speed(level, running, snapshot)
            if speed is not None and status != "stopping":
                eta = round(max(0, units_total - units_done) * speed)
            working = next(
                (
                    run
                    for run in running
                    if run.status in ("running", "stopping") and "phase" in run.counters
                ),
                None,
            )
            phase = str(working.counters["phase"]) if working is not None else None
            if working is not None and phase == "embedding":
                units_done, units_total, eta = _embedding_work(
                    working, max(0, units_total - units_done), speed, status
                )
            # The consolidation (facts, conflicts, graph) has no unit count; it takes minutes.
            if phase == "consolidating":
                eta = None
        elif level != FACTS_LEVEL and status in ("running", "stopping", "paused_for_report"):
            units_done, units_total, eta, phase, preparation = _upper_level_work(
                level, [run for run in level_latest if run is not None], snapshot, status
            )
        levels.append(
            {
                "level": level,
                "implemented": level in IMPLEMENTED_LEVELS,
                "model": model,
                "status": status,
                "phase": phase,
                "unitsDone": units_done,
                "unitsTotal": units_total,
                "etaSeconds": eta,
                "outdated": reasons,
                "languages": language_states,
                "generation": None,
                "embedRequests": None,
                "details": learning_details(level_latest)
                if level == POSITIVE_LEVEL and status in ("running", "stopping")
                else None,
                "preparation": preparation,
                "kgeMemory": _kge_memory(level_latest) if status == "running" else None,
                "dataset": _level_dataset(
                    level,
                    level_latest,
                    level_active,
                    snapshot,
                    jobs,
                    built_in,
                    "model" in reasons or "prompt" in reasons,
                ),
                "loop": _loop_state(level_latest) if level == LOOP_LEVEL else None,
                "error": next(
                    (
                        run.error
                        for run in level_latest
                        if run is not None and run.status == "failed" and run.error
                    ),
                    None,
                )
                if status == "failed"
                else None,
                "costEur": float(snapshot.cloud_costs.get(level, Decimal(0)))
                if level in CLOUD_LEVELS
                else None,
                "lastRunCostEur": _last_run_cost(
                    level, latest.get((level, built_in[0])) if built_in else None, snapshot
                ),
                "pairEvidence": _pair_evidence(level, [*level_latest, *level_active]),
                "evaluationFile": _evaluation_file(level, [*level_latest, *level_active]),
            }
        )
    return {
        "agentAvailable": jobs is not None,
        # A level 0 run of the host agent holds the index lock itself: that is not maintenance.
        "indexMaintenance": snapshot.index_maintenance and not (jobs is not None and jobs.active),
        "externalBuild": snapshot.build_lock_held and not (jobs is not None and jobs.active),
        "pausedForReport": jobs is not None and jobs.paused,
        "queue": [level for level in jobs.queue if level in LEVELS] if jobs is not None else [],
        "lastExit": dict(jobs.last) if jobs is not None and jobs.last is not None else None,
        "shutdown": jobs is not None and jobs.shutdown,
        "shutdownSeconds": jobs.shutdown_seconds if jobs is not None else None,
        "levels": levels,
        "formula": formula_state(snapshot.formula, jobs),
        "indexChanges": [
            {
                "language": language,
                "new": changes.new,
                "removed": changes.removed,
                "removedPercent": changes.removed_percent,
                "needsConfirmation": changes.needs_confirmation,
            }
            for language in languages
            if (changes := snapshot.index_changes.get(language)) is not None
        ],
    }


# The statuses under which a level or the formula's job is at work, as the public notice shows it.
NoticeStatus = Literal["running", "stopping", "paused_for_report"]
_WORKING_STATUSES: tuple[NoticeStatus, ...] = ("running", "stopping", "paused_for_report")


class NoticeLoop(TypedDict):
    epoch: int
    written: int
    population: int


class NoticeActivity(TypedDict):
    """The level (or the formula's job) at work, its step and how far it got."""

    level: int
    status: NoticeStatus
    phase: str | None
    preparation: PreparationState | None
    unitsDone: int | None
    unitsTotal: int | None
    loop: NoticeLoop | None


class LearningNotice(TypedDict):
    """What every visitor may know: whether the learning has closed the chat, for how long, what it
    does and which levels follow. No model, speed or error: those are the admin's."""

    inProgress: bool
    etaSeconds: int | None
    activity: NoticeActivity | None
    queue: list[int]
    # What closed the chat: the learning, or the ingestion of new sources (plan 2026-12-14, D4).
    kind: Literal["learning", "ingestion"]


def notice_activity(snapshot: LearningSnapshot, state: LearningState) -> NoticeActivity | None:
    for level in state["levels"]:
        status = level["status"]
        if status not in _WORKING_STATUSES:
            continue
        phase, done, total = level["phase"], level["unitsDone"], level["unitsTotal"]
        # Level 0 keeps the files' phase while it computes vectors; only its counters tell.
        if level["level"] == INDEX_LEVEL and any(
            run.level == INDEX_LEVEL and run.unfinished and run.counters.get("embedding")
            for run in snapshot.latest
        ):
            phase, done, total = "embedding", None, None
        loop = level["loop"]
        return {
            "level": level["level"],
            "status": status,
            "phase": phase,
            "preparation": level["preparation"],
            "unitsDone": done,
            "unitsTotal": total,
            "loop": {
                "epoch": loop["epoch"],
                "written": loop["written"],
                "population": loop["population"],
            }
            if loop is not None
            else None,
        }
    formula = state["formula"]
    formula_status = formula["status"]
    if formula_status not in _WORKING_STATUSES:
        return None
    return {
        "level": FORMULA_LEVEL,
        "status": formula_status,
        "phase": formula["phase"],
        "preparation": None,
        "unitsDone": formula["unitsDone"],
        "unitsTotal": formula["unitsTotal"],
        "loop": None,
    }


# The chat is closed (plan 2026-11-30, 5.1) while any level or the formula's job runs, is stopping
# or waits in the host agent's queue (between two levels of "start all" included), while an index
# publication is unfinished, and while a build the app did not start holds the knowledge lock or
# the index's exclusive lock (a level 0 started by hand).
def learning_in_progress(snapshot: LearningSnapshot, jobs: BuildJobs | None) -> bool:
    if jobs is not None and (jobs.active or jobs.paused or jobs.queue):
        return True
    return snapshot.index_incomplete or snapshot.build_lock_held or snapshot.index_maintenance


# The time left when one level runs alone and its time is known; None otherwise (levels waiting
# have no estimate yet).
def learning_eta(state: LearningState) -> int | None:
    if state["queue"]:
        return None
    running = [
        level for level in state["levels"] if level["status"] in ("running", "paused_for_report")
    ]
    if len(running) != 1:
        return None
    eta = running[0]["etaSeconds"]
    return eta if isinstance(eta, int) else None


# The confirmation a start of level 3 needs: the first language whose published level 3 would lose
# more than REMOVAL_CONFIRM_SHARE of its fragments' sources, as an error the card turns into a
# question; None when nothing needs it.
def removal_confirmation(
    snapshot: LearningSnapshot, languages: Sequence[Language]
) -> ApplicationError | None:
    for language in languages:
        changes = snapshot.index_changes.get(language)
        if changes is not None and changes.needs_confirmation:
            return ApplicationError(
                "KNOWLEDGE_REMOVAL_CONFIRMATION_REQUIRED",
                tr(
                    "errors.knowledge_removal_confirmation_required",
                    count=changes.removed,
                    percent=changes.removed_percent,
                    index=language.upper(),
                ),
                409,
            )
    return None
