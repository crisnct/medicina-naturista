"""Pure rules of the multilevel learning control (plan 2026-11-27, 5.4b): level states, the order the
levels start in and the time left.

No I/O: the database snapshot and the LLM host agent's jobs come in as values. A level builds on a
published lower level, one level runs at a time, and the time left is the units left times a moving
average of the seconds per unit that the build keeps itself, so pauses never enter it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal, NotRequired, TypedDict, TypeGuard

from backend.core.errors import ApplicationError
from backend.core.ingestion import PendingSource
from backend.core.language import LANGUAGES, RANKING_LANGUAGE, Language
from backend.core.texts import tr

# A level is its name, everywhere: in the code, the database, the commands and the API (plan
# 2026-12-20, renumbering). A name never changes; the number shown is only the level's place in
# LEVEL_ORDER (level_number) and is never stored. The index, the positive rankings, the safety
# lists, the substances and the microbes keep their data in their own tables; their runs in
# knowledge_runs are the control rows of the administration page (status, progress).
Level = Literal[
    "index",
    "rankings",
    "safety",
    "substances",
    "microbes",
    "facts",
    "dossiers",
    "themes",
    "links",
    "dreams",
]
# What the pool runs: a level, the search formula's evaluation (FORMULA_LEVEL) or the safety
# lists' product warnings (WARNINGS_JOB).
Job = Literal[Level, "formula", "warnings"]
INDEX_LEVEL: Level = "index"
POSITIVE_LEVEL: Level = "rankings"
SAFETY_LEVEL: Level = "safety"
# The bioactive substances of the catalog products (plan 2026-12-15).
SUBSTANCES_LEVEL: Level = "substances"
# The microorganisms each of those substances acts against (plan 2026-12-18).
MICROBES_LEVEL: Level = "microbes"
FACTS_LEVEL: Level = "facts"
DOSSIERS_LEVEL: Level = "dossiers"
THEMES_LEVEL: Level = "themes"
LINKS_LEVEL: Level = "links"
# The free hypotheses ("visare si tribunal", plan 2026-12-08): a loop that runs until the admin stops
# it. It always waits last in the pool and gives its place to any other level that joins while it
# runs (D5; the host agent does it).
DREAMS_LEVEL: Level = "dreams"
# The levels that ask the paid cloud model, so the only ones with a cost to show.
CLOUD_LEVELS = (SUBSTANCES_LEVEL, MICROBES_LEVEL)
LOOP_LEVEL = DREAMS_LEVEL
# The order the levels are shown and run in, each after every level it reads (DEPENDENCIES). The
# host agent, which imports nothing of the application, keeps a copy
# (scripts.llm_host_agent.LEVEL_ORDER): change both together.
LEVEL_ORDER: tuple[Level, ...] = (
    INDEX_LEVEL,
    POSITIVE_LEVEL,
    SAFETY_LEVEL,
    SUBSTANCES_LEVEL,
    MICROBES_LEVEL,
    FACTS_LEVEL,
    DOSSIERS_LEVEL,
    THEMES_LEVEL,
    LINKS_LEVEL,
    DREAMS_LEVEL,
)
# The levels that count requests in their units, not their data (the rankings and the safety lists).
REQUEST_LEVELS = (POSITIVE_LEVEL, SAFETY_LEVEL)
# The search formula's evaluation (plan 8.5, stage E13) is a job of the same queue after the levels,
# `build_knowledge --level` with this name; it builds no knowledge, so it needs no lower level and
# has no run in knowledge_runs (migration 059 has its own table).
FORMULA_LEVEL: Literal["formula"] = "formula"
# The product warnings of the published rankings, `build_knowledge --level safety --caution`: a job
# of the pool that is no level. It has no row, no number and no run in knowledge_runs, so it
# outdates nothing; no model, a few seconds.
WARNINGS_JOB: Literal["warnings"] = "warnings"
JOB_LEVELS: tuple[Job, ...] = (*LEVEL_ORDER, FORMULA_LEVEL, WARNINGS_JOB)


# The number a level is shown with, from its place: the only place it is computed.
def level_number(level: Level) -> int:
    return LEVEL_ORDER.index(level)


def is_level(value: object) -> TypeGuard[Level]:
    return value in LEVEL_ORDER


def is_job(value: object) -> TypeGuard[Job]:
    return value in JOB_LEVELS


# A level as a database column holds it. The columns check only that it looks like a name, so a new
# level needs no migration there; a name the code does not know is an error, not a level to skip.
def stored_level(value: object) -> Level:
    if not is_level(value):
        raise ValueError(f"unknown learning level {value!r}")
    return value


# Statuses of an unfinished full run, which the next start of its level continues.
UNFINISHED_STATUSES = frozenset({"queued", "running", "paused", "stopping", "failed"})
# How long an epoch of the dreams lasts (ai.knowledge_dream_population.EPOCH_HOURS), to tell the
# time of an epoch published before its run counted it.
_EPOCH_SECONDS = 4 * 3600
# Weight of the newest sample in the moving average of the seconds per unit: the estimate follows a
# change of speed within a few samples and does not jump on one slow batch.
SPEED_SMOOTHING = 0.3
# Units per speed sample (about a minute of the facts on vLLM); before the first one the time left
# is unknown, unless an earlier run with the same model gave a speed to start from.
SPEED_SAMPLE_UNITS = 20
# Units the time left looks back on to tell how many of the next ones the cache (or a skip) will
# answer at once. A resumed run's first units come from the cache in milliseconds; averaged over
# the whole process they carried into hours of model work after them (2026-11-30, run 29: 0.43 s
# per fragment shown for 2.6 s measured, 56 min shown for about 5 h).
RECENT_UNITS = 200
# Share of the published facts' fragments that may leave the index before the facts remove their
# sources only on the admin's confirmation (plan 5.4c): an interrupted or empty reindex must not
# empty the knowledge's sources.
REMOVAL_CONFIRM_SHARE = 0.2


# The dataset sizes the card offers per level below "all of it" (plan 2026-12-08, section 3), in
# the level's units: fragments, dossiers, themes, candidates, labelled queries. A size that is not
# below the level's current total is not offered.
DATASET_SIZES: Mapping[Job, tuple[int, ...]] = {
    # The index's sizes are documents written: the first N of those that changed (the others stay
    # as they were and the next run finds them again).
    INDEX_LEVEL: (10, 100),
    # The rankings and the safety lists count plants and products: a size classifies those of that
    # many that still have unanswered pairs or products, keeps the answers in the cache and
    # publishes nothing.
    POSITIVE_LEVEL: (10, 100, 500),
    SAFETY_LEVEL: (10, 100, 500),
    FACTS_LEVEL: (100, 500, 2_000, 6_000),
    DOSSIERS_LEVEL: (30, 150, 600),
    THEMES_LEVEL: (5, 15),
    LINKS_LEVEL: (50, 300, 1_000, 2_500),
    # The dreams' sizes are iterations of their loop (plan 2026-12-08, 6: "Proba"); "all" runs until
    # stopped.
    DREAMS_LEVEL: (3, 10, 30),
    # The substances count products; one request holds 40 of them.
    SUBSTANCES_LEVEL: (25, 100, 500),
    # The microbes count substances; one request holds 40 of them.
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
# consolidation (the facts), a level it reads that changed after it (DEPENDENCIES), or, for the
# rankings, a changed product or condition catalog (rankings_drift).
OutdatedReason = Literal["model", "prompt", "index", "consolidation", "lower_level", "catalog"]


@dataclass(frozen=True)
class IndexChanges:
    """A language's distinct fragments in the index against those its published facts processed:
    new ones (to extract), removed ones (whose sources the facts withdraw) and all processed."""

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
    level: Level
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
    # level counts (the facts: extraction, vectors, consolidation; the dossiers: preparation and
    # writing; the themes: preparation, names, rules; the links: preparation and generation) or the
    # one figure of the index, the rankings, the safety lists and the dreams. None for a run that
    # recorded none of them.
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
            # The rankings and the safety lists count requests in their units, not plants or
            # products.
            if value is None and self.level not in REQUEST_LEVELS:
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
    # Distinct fragment texts per language: the units of a new facts run.
    fragments: Mapping[str, int]
    index_generation: str | None
    # An index sync holds the index lock: a build would be refused.
    index_maintenance: bool
    # Some process holds the knowledge build lock (the agent's build, or one started by hand).
    build_lock_held: bool
    # Seconds per unit of the newest finished run of each level with its configured model.
    previous_speed: Mapping[Level, float]
    # Per language, the index changes since its published facts (none without them).
    index_changes: Mapping[str, IndexChanges] = field(default_factory=dict)
    # The search formula's evaluation; None without migration 059.
    formula: FormulaSnapshot | None = None
    # A publication of the index did not finish (its marker exists, plan 2026-11-30, 3.1): readers
    # refuse the index, no level but the index can start, and the index goes on from where it
    # stopped.
    index_incomplete: bool = False
    # The hash of the catalog products the substances cover (ai.herb_substances.catalog_hash),
    # part of their prompt hash; None when the catalog cannot be read.
    substances_catalog: str | None = None
    # The hash of the microbe catalog the facts read (ai.knowledge_microbes.catalog_hash), part of
    # the consolidation version of a language with node kinds and of the microbes' prompt hash;
    # None leaves it out.
    microbe_catalog: str | None = None
    # Euro paid to the cloud model per level (the substances and the microbes), all runs together
    # (plan 2026-12-18); a level without a row has paid nothing.
    cloud_costs: Mapping[Level, Decimal] = field(default_factory=dict)
    # The same, per run (by run id), for the newest run of each of those levels; a resumed run
    # keeps its id, so its earlier requests are in the sum.
    cloud_run_costs: Mapping[int, Decimal] = field(default_factory=dict)
    # The manifest fields of the published rankings that no longer match the database
    # (ai.herb_positive_repository.published_drift): the chat's reader refuses that run.
    rankings_drift: frozenset[str] = frozenset()


@dataclass(frozen=True)
class BuildJobs:
    """The LLM host agent's knowledge jobs: the level whose process runs (`active`) or waits for a
    local report to end (`paused`), and the levels that run by themselves after it. `pool` is what
    the admin put together, the level at work first; while it is off (`pool_on` false) its levels
    only wait there: none is in `queue`, so nothing counts them as learning."""

    level: Job | None
    active: bool
    stopping: bool
    paused: bool
    queue: tuple[Job, ...]
    last: Mapping[str, Any] | None
    # The dataset size of the pool's levels that run on part of their data.
    sizes: Mapping[Job, int] = field(default_factory=dict)
    # The admin's "shut the computer down when the pool ends", and the seconds left of the
    # countdown the agent started after the pool's last level ended (None: not counting down).
    shutdown: bool = False
    shutdown_seconds: int | None = None
    pool: tuple[Job, ...] = ()
    pool_on: bool = False

    # The agent's reply is checked field by field; anything malformed counts as no job.
    @classmethod
    def from_agent(cls, reply: Mapping[str, Any]) -> BuildJobs:
        def levels(value: Any) -> tuple[Job, ...]:
            if not isinstance(value, list):
                return ()
            return tuple(item for item in value if is_job(item))

        level = reply.get("level")
        last = reply.get("last")
        sizes = reply.get("sizes")
        seconds = reply.get("shutdownSeconds")
        return cls(
            level if is_job(level) else None,
            reply.get("active") is True,
            reply.get("stopping") is True,
            reply.get("paused") is True,
            levels(reply.get("queue")),
            last if isinstance(last, dict) else None,
            {
                key: size
                for key, size in sizes.items()
                if is_job(key) and isinstance(size, int) and not isinstance(size, bool) and size > 0
            }
            if isinstance(sizes, dict)
            else {},
            reply.get("shutdown") is True,
            seconds if isinstance(seconds, int) and not isinstance(seconds, bool) else None,
            levels(reply.get("pool")),
            reply.get("poolOn") is True,
        )

    # The size a level of the pool runs on; None for all its data, or when it is not in the pool.
    def size_of(self, level: Job) -> int | None:
        return self.sizes.get(level) if level in self.pool else None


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


# The figures running rankings found while analysing the plant-condition pairs (what the card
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


# The step of a run that prepares its units (the dossiers: facts, conditions, products, grouping;
# the themes: dossiers, names, themes, fragments), with what it has done of the step when it counts
# (None when it does not).
class PreparationState(TypedDict):
    step: str
    done: int | None
    total: int | None


# A links run waiting for GPU memory before its KGE training (the host agent stopped the GPU's
# llama-server and the free VRAM is still short): the card asks the admin to free it and retry, or to give up.
class PairEvidenceState(TypedDict):
    checked: int
    withArticles: int
    # The pairs of the microorganisms each source (pubmed, europe_pmc, clinicaltrials) found a result
    # for; empty for a run from before the sources were added.
    bySource: dict[str, int]


class KgeMemoryState(TypedDict):
    vramFreeGb: float
    vramNeededGb: float
    ramAvailableGb: float | None


# The studies of a run's hypotheses: those checked whole out of all, and, once the second check
# started, the articles confirmed out of those to confirm.
class StudiesState(TypedDict):
    checked: int
    total: int
    confirmed: int
    toConfirm: int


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
    level: Level
    # The number it is shown with (level_number).
    number: int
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
    # Only on running or stopping rankings whose run has analysed its pairs; None otherwise.
    details: dict[str, int] | None
    # Only on a running or stopping level that embeds (the index, or a facts run's embedding step).
    embedRequests: EmbedLoadState | None
    # Only while a dossiers or themes run prepares and has written its step; None otherwise.
    preparation: PreparationState | None
    # Only while a links run waits for GPU memory for its KGE training; None otherwise.
    kgeMemory: KgeMemoryState | None
    # Of the newest run that checked the studies of its hypotheses (the links, the dreams): how
    # many of those hypotheses are checked; None when it did not.
    studies: StudiesState | None
    dataset: DatasetState
    # Only for the dreams' loop that has a run: its figures in place of a time left; None otherwise.
    loop: LoopState | None
    # The failure of the level's newest run, for the admin's error window; None when it did not fail.
    error: Mapping[str, Any] | None
    # Euro paid to the cloud model by the substances and the microbes, all their runs together; None
    # on the other levels, which run on local models. Only the admin's state carries it, never the
    # public notice.
    costEur: float | None
    # Euro the newest run of the substances or the microbes cost, requests of every resume included
    # (0 before its first paid request); None on the other levels and before the level has any run.
    lastRunCostEur: float | None
    # The microbes, once a run finished its evidence phase: the pairs asked of PubMed and those at
    # least one article names; None on the other levels and before such a run.
    pairEvidence: PairEvidenceState | None


# The dreams' loop (plan 2026-12-08, 6): no time left, its figures instead.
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


# A language's index changes since its published facts (plan 5.4c), shown above the levels.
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


# A job of the pool placed before levels of the pool it reads (job_requires): it runs on what
# those have published.
class OrderWarning(TypedDict):
    level: Job
    lower: list[Level]


# The warnings' job, which has no level's row: what the host agent does with it, and the error code
# of a run that failed.
class WarningsState(TypedDict):
    status: LevelStatus
    error: str | None


class LearningState(TypedDict):
    agentAvailable: bool
    indexMaintenance: bool
    externalBuild: bool
    pausedForReport: bool
    queue: list[Level]
    # The admin's pool in the order it runs, the level at work first (the formula's job included),
    # and whether it is on. While it is off `queue` is empty and the levels keep their own states.
    pool: list[Job]
    poolOn: bool
    # The order's conflicts, which only an order the admin arranged (or a level added under the one
    # at work) has.
    orderWarnings: list[OrderWarning]
    lastExit: dict[str, Any] | None
    # The "shut the computer down when the pool ends" box, and the seconds left of the countdown
    # that follows the end of the pool (None while it does not count down).
    shutdown: bool
    shutdownSeconds: int | None
    levels: list[LevelState]
    indexChanges: list[IndexChangesState]
    formula: FormulaState
    warnings: WarningsState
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
# on the same dataset size (None: all the data) and, for the facts, consolidated by the
# consolidation of its language (`consolidation_versions`, by language; None skips that check).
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


# The languages a level is built in: both index languages for the index and the safety lists
# (they are not knowledge), Romanian alone for the rankings, which English reads (plan 2026-12-11,
# P2), and for the substances and their microbes, which do not depend on the language (plan
# 2026-12-15, A8), and the knowledge languages for the others.
def level_languages(level: Level, languages: Sequence[Language]) -> Sequence[Language]:
    if level in (POSITIVE_LEVEL, SUBSTANCES_LEVEL, MICROBES_LEVEL):
        return (RANKING_LANGUAGE,)
    return LANGUAGES if level in (INDEX_LEVEL, SAFETY_LEVEL) else languages


# A level is published when every language it is built in has a published run.
def published_levels(snapshot: LearningSnapshot, languages: Sequence[Language]) -> frozenset[Level]:
    keys = {(run.level, run.language) for run in snapshot.active}
    return frozenset(
        level
        for level in LEVEL_ORDER
        if all((level, language) in keys for language in level_languages(level, languages))
        and not (level == INDEX_LEVEL and snapshot.index_incomplete)
    )


# The levels a level needs published before it starts: those it reads (DEPENDENCIES) and, for every
# level but the index itself, a complete index.
def required_levels(level: Level) -> frozenset[Level]:
    if level == INDEX_LEVEL:
        return frozenset()
    needs = DEPENDENCIES.get(level, Dependencies())
    return frozenset((INDEX_LEVEL, *needs.published, *(lower for _, lower in needs.runs)))


def job_requires(job: Job) -> frozenset[Level]:
    # The warnings are made from the published rankings; the formula builds on no level.
    if job == WARNINGS_JOB:
        return required_levels(POSITIVE_LEVEL) | {POSITIVE_LEVEL}
    return required_levels(job) if is_level(job) else frozenset()


def lower_level_required(level: Level, lower: Level) -> ApplicationError:
    return ApplicationError(
        "KNOWLEDGE_LOWER_LEVEL_REQUIRED",
        tr(
            "errors.knowledge_lower_level_required",
            level=level_number(level),
            lower=level_number(lower),
        ),
        409,
    )


# The levels that join the pool for the ones the admin added, in LEVEL_ORDER. A level that reads one
# neither published nor in the pool needs the admin's consent to add that one too (include_lower),
# with what it reads in turn; a level it does not read is never asked for.
def plan_pool(
    levels: Collection[Job],
    include_lower: bool,
    published: frozenset[Level],
    pool: Collection[Job],
) -> tuple[Job, ...]:
    plan: set[Level] = set()

    def require(reader: Level, needed: frozenset[Level]) -> None:
        # The closest one first, so the question names it.
        for lower in reversed(LEVEL_ORDER):
            if lower not in needed or lower in published or lower in pool or lower in plan:
                continue
            if not include_lower:
                raise lower_level_required(reader, lower)
            join(lower)

    def join(level: Level) -> None:
        plan.add(level)
        require(level, required_levels(level))

    for level in LEVEL_ORDER:
        if level in levels:
            join(level)
    # The warnings carry the safety lists' number, so the question names it.
    if WARNINGS_JOB in levels:
        require(SAFETY_LEVEL, job_requires(WARNINGS_JOB))
    return (
        *(level for level in LEVEL_ORDER if level in plan),
        *((FORMULA_LEVEL,) if FORMULA_LEVEL in levels else ()),
        *((WARNINGS_JOB,) if WARNINGS_JOB in levels else ()),
    )


# The pool's levels that run before a level of the pool they read.
def order_warnings(pool: Sequence[Job]) -> list[OrderWarning]:
    warnings: list[OrderWarning] = []
    for place, job in enumerate(pool):
        needed, later = job_requires(job), pool[place + 1 :]
        lower = [item for item in LEVEL_ORDER if item in needed and item in later]
        if lower:
            warnings.append({"level": job, "lower": lower})
    return warnings


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


# The counters a dreams epoch names its lower levels by, and the levels they stand for.
LOOP_LOWER_RUNS = (
    ("facts_run_id", FACTS_LEVEL),
    ("dossiers_run_id", DOSSIERS_LEVEL),
    ("themes_run_id", THEMES_LEVEL),
    ("links_run_id", LINKS_LEVEL),
)


@dataclass(frozen=True)
class Dependencies:
    # The run's counters name the index generation it was built from.
    index: bool = False
    # (counter, level): the levels whose run the counters name, compared by id. A run built on
    # another run than the active one is outdated, as is one whose run is no longer published.
    runs: tuple[tuple[str, Level], ...] = ()
    # The levels read without their run in the counters, compared by publication time.
    published: tuple[Level, ...] = ()


# What each level reads, in one place (review 2026-12-15, P35). Not a chain: the safety lists read
# only the catalog, the facts only the index, the dossiers the rankings and the facts. A level read
# through another one is not listed (the dossiers read the index through the facts): that one shows
# as outdated first. A start asks for the same levels (required_levels).
DEPENDENCIES: dict[Level, Dependencies] = {
    POSITIVE_LEVEL: Dependencies(index=True),
    FACTS_LEVEL: Dependencies(index=True),
    # The rankings (knowledge_dossiers_build); no warning since plan N5.
    DOSSIERS_LEVEL: Dependencies(
        runs=(("facts_run_id", FACTS_LEVEL),), published=(POSITIVE_LEVEL,)
    ),
    # The graph of the facts the dossiers were built on, and those dossiers.
    THEMES_LEVEL: Dependencies(
        runs=(("facts_run_id", FACTS_LEVEL), ("dossiers_run_id", DOSSIERS_LEVEL))
    ),
    # The safety messages are read by knowledge_links_build.product_warnings.
    LINKS_LEVEL: Dependencies(
        runs=(
            ("facts_run_id", FACTS_LEVEL),
            ("dossiers_run_id", DOSSIERS_LEVEL),
            ("themes_run_id", THEMES_LEVEL),
        ),
        # The substances' model edges join its graph (plan 2026-12-18); the facts, dossiers and
        # themes do not read them.
        published=(SAFETY_LEVEL, SUBSTANCES_LEVEL),
    ),
    LOOP_LEVEL: Dependencies(runs=LOOP_LOWER_RUNS, published=(SAFETY_LEVEL, SUBSTANCES_LEVEL)),
    # The published substances it was asked about; its other input, the microorganism catalog, is
    # part of its prompt hash (plan 2026-12-18, A4). No level reads the microbes, so they outdate
    # none.
    MICROBES_LEVEL: Dependencies(runs=(("substances_run_id", SUBSTANCES_LEVEL),)),
}


# The reasons a published run is outdated by what it reads (DEPENDENCIES).
def _dependencies_outdated(
    run: KnowledgeRun,
    index_generation: str | None,
    active: Mapping[tuple[Level, str], KnowledgeRun],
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
        # The substances have one Romanian run that English reads too (plan 2026-12-18, E4).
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
    active: Mapping[tuple[Level, str], KnowledgeRun],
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


# The rankings' reader refuses a run whose manifest no longer matches the database. A changed
# product or condition catalog says "catalog"; the other fields it compares (the index
# generation and metadata, the ranking version) change with the index, so they say "index".
_CATALOG_FIELDS = frozenset({"catalog", "herbs", "conditions"})


def _rankings_drift(drift: frozenset[str], reasons: list[OutdatedReason]) -> list[OutdatedReason]:
    found: list[OutdatedReason] = []
    if drift & _CATALOG_FIELDS:
        found.append("catalog")
    if drift - _CATALOG_FIELDS and "index" not in reasons:
        found.append("index")
    return found


def _status(
    level: Level,
    jobs: BuildJobs | None,
    latest: Sequence[KnowledgeRun | None],
    active: Sequence[KnowledgeRun | None],
) -> LevelStatus:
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
    # The dreams' loop ends only when stopped: its ready, unpublished run is a stopped one.
    if level == LOOP_LEVEL and not published and any(run is not None for run in latest):
        return "stopped"
    if published == len(active):
        return "published"
    return "partial" if published else "not_built"


# Units done and in all of the facts for the languages a start would process: an unfinished run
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


def _speed(level: Level, runs: Sequence[KnowledgeRun], snapshot: LearningSnapshot) -> float | None:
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
# (the dossiers preparing their inputs, the themes grouping the dossiers, the links validating the
# graph and choosing their candidates).
PREPARING_PHASES = frozenset({"preparing", "grouping", "discovering"})
# The phases that wait for the studies of the hypotheses (scripts.knowledge_studies), each with the
# counters of its progress.
STUDY_PHASES = {
    "studies": ("studies_checked", "studies_total"),
    "confirming": ("studies_confirmed", "studies_to_confirm"),
}


# A higher level counts its units (the dossiers count dossiers) only once its run has read its
# inputs, so the progress is that of the working run: unknown while it prepares, then the units of every
# unfinished language, the vectors while it embeds. The time left uses the run's own speed.
def _upper_level_work(
    level: Level, runs: Sequence[KnowledgeRun], snapshot: LearningSnapshot, status: LevelStatus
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
    # The waits for the studies count the hypotheses checked, then the articles confirmed.
    if phase in STUDY_PHASES:
        done_key, total_key = STUDY_PHASES[phase]
        done, total = working.counters.get(done_key), working.counters.get(total_key)
        if isinstance(done, int) and isinstance(total, int):
            return done, total, None, phase, None
        return None, None, None, phase, None
    if phase in PREPARING_PHASES or not working.units_total:
        return None, None, None, phase, _preparation(working) if phase in PREPARING_PHASES else None
    done = sum(run.units_done for run in unfinished if run.units_total)
    total = sum(run.units_total or 0 for run in unfinished)
    eta = (
        round(max(0, total - done) * speed) if speed is not None and status != "stopping" else None
    )
    # While the index computes vectors, its run tells the time left from them, not from the files.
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


# The newest run of each language, summed; the running ones are the newest.
def _studies(runs: Sequence[KnowledgeRun | None]) -> StudiesState | None:
    figures = [
        run.counters
        for run in runs
        if run is not None and isinstance(run.counters.get("studies_total"), int)
    ]
    if not figures:
        return None

    def total(name: str) -> int:
        return sum(int(counters.get(name) or 0) for counters in figures)

    return {
        "checked": total("studies_checked"),
        "total": total("studies_total"),
        "confirmed": total("studies_confirmed"),
        "toConfirm": total("studies_to_confirm"),
    }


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


# The warnings' job, from the host agent alone: they have no run of their own to read. A run that
# failed keeps the item in the pool, which went off.
def warnings_state(jobs: BuildJobs | None) -> WarningsState:
    state: WarningsState = {"status": "not_built", "error": None}
    if jobs is None:
        return state
    if jobs.level == WARNINGS_JOB and jobs.active:
        state["status"] = "stopping" if jobs.stopping else "running"
    elif jobs.level == WARNINGS_JOB and jobs.paused:
        state["status"] = "paused_for_report"
    elif WARNINGS_JOB in jobs.queue:
        state["status"] = "queued"
    elif (
        jobs.last is not None
        and jobs.last.get("level") == WARNINGS_JOB
        and jobs.last.get("outcome") == "failed"
        and WARNINGS_JOB in jobs.pool
        and not jobs.pool_on
    ):
        state["status"] = "failed"
        error = jobs.last.get("error")
        state["error"] = str(error) if error else None
    return state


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


# The units of a level on all its data: the distinct fragments (the facts), else what its newest run
# recorded (dataset_total, or the units of a run on all the data); None before the level ran.
def level_total(
    level: Level,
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
def dataset_totals(snapshot: LearningSnapshot, languages: Sequence[Language]) -> dict[Job, int]:
    totals: dict[Job, int] = {}
    for level in LEVEL_ORDER:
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
    level: Job, total: int | None, seconds_per_unit: float | None, preparing: float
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
# preparation (the dossiers, themes and links) that of its newest run.
def _level_dataset(
    level: Level,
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
    if not changed and sized is not None and level not in (INDEX_LEVEL, LOOP_LEVEL):
        work, units = sized.work_seconds, sized.data_units
        own = sized.counters.get("preparing_seconds")
        counted = float(own) if isinstance(own, (int, float)) else 0.0
        if work is not None and units is not None and work > counted:
            speed = (work - counted) / units
    # The index and the safety lists do both languages in one pass and measure their speed over all
    # of it; the other levels measure it per language.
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
# The figures of the microbes' evidence phase, from its newest run that finished it (the newest run
# first, then the published one: a run in work has none yet).
def _pair_evidence(level: Level, runs: Sequence[KnowledgeRun | None]) -> PairEvidenceState | None:
    if level != MICROBES_LEVEL:
        return None
    for run in runs:
        if run is None:
            continue
        checked, kept = run.counters.get("pairs_checked"), run.counters.get("pairs_with_articles")
        if isinstance(checked, int) and isinstance(kept, int):
            by_source = {
                source: count
                for source in ("pubmed", "europe_pmc", "clinicaltrials")
                if isinstance(count := run.counters.get(f"pairs_{source}"), int)
            }
            return {"checked": checked, "withArticles": kept, "bySource": by_source}
    return None


def _last_run_cost(
    level: Level, run: KnowledgeRun | None, snapshot: LearningSnapshot
) -> float | None:
    if level not in CLOUD_LEVELS or run is None:
        return None
    return float(snapshot.cloud_run_costs.get(run.run_id, Decimal(0)))


def learning_state(
    snapshot: LearningSnapshot,
    jobs: BuildJobs | None,
    models: Mapping[Level, str],
    prompts: Mapping[tuple[Level, str], str],
    languages: Sequence[Language],
    consolidation_versions: Mapping[str, str] | None = None,
) -> LearningState:
    """The card's state for the languages the knowledge is built in (Romanian, plus English when
    enabled); runs of another language are left out. `consolidation_versions` is the facts'
    consolidation the build applies now, by language: published facts with another one are
    outdated."""
    latest = {(run.level, run.language): run for run in snapshot.latest}
    active = {(run.level, run.language): run for run in snapshot.active}
    levels: list[LevelState] = []
    for level in LEVEL_ORDER:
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
            # The dreams' loop never finishes: another prompt or constant only starts its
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
                if level == POSITIVE_LEVEL and language == RANKING_LANGUAGE:
                    outdated.extend(_rankings_drift(snapshot.rankings_drift, outdated))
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
                "number": level_number(level),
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
                "studies": _studies(level_latest),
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
            }
        )
    return {
        "agentAvailable": jobs is not None,
        # An index run of the host agent holds the index lock itself: that is not maintenance.
        "indexMaintenance": snapshot.index_maintenance and not (jobs is not None and jobs.active),
        "externalBuild": snapshot.build_lock_held and not (jobs is not None and jobs.active),
        "pausedForReport": jobs is not None and jobs.paused,
        "queue": [level for level in jobs.queue if is_level(level)] if jobs is not None else [],
        "pool": list(jobs.pool) if jobs is not None else [],
        "poolOn": jobs is not None and jobs.pool_on,
        "orderWarnings": order_warnings(jobs.pool) if jobs is not None else [],
        "lastExit": dict(jobs.last) if jobs is not None and jobs.last is not None else None,
        "shutdown": jobs is not None and jobs.shutdown,
        "shutdownSeconds": jobs.shutdown_seconds if jobs is not None else None,
        "levels": levels,
        "formula": formula_state(snapshot.formula, jobs),
        "warnings": warnings_state(jobs),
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

    level: Job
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
    # The numbers the levels that follow are shown with (level_number): only shown.
    queue: list[int]
    # What closed the chat: the learning, or the ingestion of new sources (plan 2026-12-14, D4).
    kind: Literal["learning", "ingestion"]


def notice_activity(snapshot: LearningSnapshot, state: LearningState) -> NoticeActivity | None:
    for level in state["levels"]:
        status = level["status"]
        if status not in _WORKING_STATUSES:
            continue
        phase, done, total = level["phase"], level["unitsDone"], level["unitsTotal"]
        # The index keeps the files' phase while it computes vectors; only its counters tell.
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
    warnings = state["warnings"]["status"]
    if warnings in _WORKING_STATUSES:
        return {
            "level": WARNINGS_JOB,
            "status": warnings,
            "phase": None,
            "preparation": None,
            "unitsDone": None,
            "unitsTotal": None,
            "loop": None,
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
# or waits its turn in a pool that is on (between two of its levels included), while an index
# publication is unfinished, and while a build the app did not start holds the knowledge lock or
# the index's exclusive lock (an index build started by hand). A pool that is off leaves the chat
# open.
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


# The confirmation a start of the facts needs: the first language whose published facts would lose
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
