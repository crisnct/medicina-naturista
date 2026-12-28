"""Shared data and port contracts; independent of HTTP and the UI."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NotRequired, Protocol, TypedDict

from backend.core.herb_categories import HerbCategory, TopProperty
from backend.core.language import Language
from backend.core.report_models import ReportEffort as ReportEffort
from backend.core.report_models import ReportModel as ReportModel

if TYPE_CHECKING:
    from backend.ai.categories import CategoryTree
    from backend.ai.condition_ai import AIConditionResult
    from backend.ai.conditions import ResolvedQuery
    from backend.ai.message_classification import MessageClassification
    from backend.ai.report_validation import ValidatedReport
    from backend.core.learning import Job, LearningNotice, LearningState, Level
    from backend.core.models import SessionSnapshot
    from backend.core.report_metrics import (
        ReportBatchUsage,
        ReportDurationEstimate,
        ReportMetrics,
        ReportOutputRecommendation,
    )


class TranscriptEntry(TypedDict):
    role: str
    content: str


class IdentifiedCondition(TypedDict):
    index: int
    name: str
    terms: list[str]


class ProfilePayload(TypedDict):
    language: NotRequired[Language]
    health_problem: str
    health_context: list[str]
    transcript: list[TranscriptEntry]
    ai_conditions: list[IdentifiedCondition]


class FragmentHighlight(TypedDict):
    start: int  # Unicode code points of the displayed text
    end: int
    kind: Literal["searched", "lexical"]


class EvidenceItem(TypedDict):
    language: NotRequired[Language]
    source: str
    text: str
    score: NotRequired[float]
    relevance_percent: NotRequired[float | None]
    lexical_rank: NotRequired[int | None]
    lexical_percent: NotRequired[float | None]
    semantic_rank: NotRequired[int | None]
    semantic_similarity: NotRequired[float | None]
    # Q: the rank of the closest question of the facts and its cosine; None without one.
    question_rank: NotRequired[int | None]
    question_similarity: NotRequired[float | None]
    condition_in_title: NotRequired[bool | None]
    condition_in_text: NotRequired[bool | None]
    business_category: NotRequired[str | None]
    primary_medical_conditions: NotRequired[list[str]]
    secondary_medical_conditions: NotRequired[list[str]]
    found_by_lexical: NotRequired[bool]
    # chunks.text_sha256: the fragment across reindexing, for the report citation log.
    text_sha256: NotRequired[str | None]
    # Where the question's conditions ("searched") and words ("lexical") are in the displayed text.
    highlights: NotRequired[list[FragmentHighlight]]


Evidence = dict[str, EvidenceItem]


# No tokenizer is shared by all providers, so tokens are estimated from UTF-8 bytes.
# Three bytes per token fits Romanian text and JSON framing without being wasteful.
BYTES_PER_TOKEN = 3


def estimate_tokens(size_bytes: int) -> int:
    return -(-size_bytes // BYTES_PER_TOKEN)


@dataclass(frozen=True)
class ReportBatchPlan:
    """How a report would be split: batches, lone fragments over the limit, and the fragment
    characters one batch may carry."""

    batches: int
    oversized: int
    input_chars: int


class AIProtocol(Protocol):
    def generate(
        self,
        profile: ProfilePayload,
        evidence: Evidence,
        effort: ReportEffort | None = None,
        batch_max_chars: int | None = None,
        batch_workers: int | None = None,
        max_output_tokens: int | None = None,
        thinking_tokens: int | None = None,
    ) -> ValidatedReport: ...
    def plan_report_batches(
        self,
        profile: ProfilePayload,
        evidence: Evidence,
        effort: ReportEffort | None = None,
        batch_max_chars: int | None = None,
        max_output_tokens: int | None = None,
        batch_workers: int | None = None,
        thinking_tokens: int | None = None,
    ) -> ReportBatchPlan: ...
    def is_configured(self) -> bool: ...
    def close(self) -> None: ...


# What a report job shows while the GPU changes hands, before it starts its own timer.
ModelStage = Literal["stopping_model", "checking_resources", "awaiting_resources", "warming_model"]


# The memory test before a Colibri server starts. `blocking`: the planner refuses (the server would
# not start); `warning`: it starts below the measured comfortable memory, so it runs slower.
class ResourceCheck(TypedDict):
    level: Literal["ok", "warning", "blocking"]
    ramAvailableGb: float | None
    ramMinimumGb: float | None
    ramRecommendedGb: float
    vramFreeGb: float | None
    vramRecommendedGb: float
    planValid: bool
    planWarnings: list[str]
    expertsPerLayer: int | None
    expertResidencyPct: int | None


# The user's answer to a ResourceCheck; cancelling is the job's own cancel.
ResourceDecision = Literal["continue", "retry"]

LocalModelRuntime = Literal["vllm", "colibri", "llamacpp"]
# What the app uses a loaded model for; `unknown` is a model the app does not use.
LocalModelRole = Literal[
    "query_embedding",
    "classifier",
    "rankings",
    "report",
    "index_embedding",
    "translation",
    "unknown",
]


# One local model in memory. The percentages add up to 100, or are both None when the split is
# not known; `approximate` marks an estimate (Colibri, llama.cpp), `loading` a server not
# answering yet.
class LocalModel(TypedDict):
    # What an unload names: the vLLM Compose service, "colibri" or the llama-server's alias.
    id: str
    name: str
    runtime: LocalModelRuntime
    roles: list[LocalModelRole]
    ramPct: int | None
    vramPct: int | None
    approximate: bool
    loading: bool


# `available`: anything could be read; `partial`: one of the two sources (Docker through the
# orchestrator, the host agent through it) did not answer, so models may be missing.
class LocalModelsState(TypedDict):
    available: bool
    partial: bool
    models: list[LocalModel]
    # The host GPU's temperature in degrees Celsius, as the host agent read it; None when unknown.
    gpuTemperatureC: float | None
    # The host's memory in use and in total, in GB (RAM, and the GPU's VRAM); None when unknown.
    ramUsedGb: float | None
    ramTotalGb: float | None
    vramUsedGb: float | None
    vramTotalGb: float | None


class ReadLocalModels(Protocol):
    def __call__(self) -> LocalModelsState: ...


# The admin's multilevel learning control (backend.ai.learning_control): the pool of levels (add,
# remove; None: all that wait), its start and stop.
class ControlLearning(Protocol):
    def state(self) -> LearningState: ...
    def add(
        self,
        levels: Sequence[Job],
        include_lower: bool,
        confirm_removal: bool,
        sizes: Mapping[Job, int],
        ranking: str,
        studies: Sequence[Job] = (),
    ) -> LearningState: ...
    def remove(self, levels: Sequence[Job] | None) -> LearningState: ...
    def reorder(self, levels: Sequence[Job]) -> LearningState: ...
    def start(self) -> LearningState: ...
    def stop(self) -> LearningState: ...
    def set_shutdown(self, wanted: bool) -> LearningState: ...
    def retry(self) -> LearningState: ...
    # The part of the state every visitor may see: the chat is closed while the learning runs.
    def notice(self) -> LearningNotice: ...


KnowledgeKind = Literal[
    "claim",
    "question",
    "fact",
    "dossier",
    "theme",
    "pattern",
    "gap",
    "rule",
    "connection",
    "hypothesis",
    "research_gap",
    "safety_conflict",
    "precaution",
    # The dreams' own kinds (migration 061); their hypotheses and research gaps share the links'
    # kinds.
    "combination",
    "transfer",
    "population",
    "safety_concern",
]
KnowledgeRelevance = Literal["normal", "low"]
# What a dossier is about: a condition, a product (herb) or a free group of facts.
KnowledgeDossierType = Literal["condition", "herb", "free"]


# The catalog entity a knowledge view is filtered by: its key (`herb:<name>`, `condition:<name>`)
# and the name shown in the view's language.
class KnowledgeSubject(TypedDict):
    key: str
    name: str
    type: Literal["herb", "condition"]


# The scientific studies of a hypothesis (plan 2026-12-26): the articles that support each of its
# product - condition pairs, the most convincing first. `checked` is False while some source or some
# article of the pair is still to be asked or judged. The state is "supported" when any article
# supports a pair, else "none" when every pair was checked, else "unchecked"; `count` counts each
# article once.
class HypothesisStudyLink(TypedDict):
    source: str
    url: str


class HypothesisStudy(TypedDict):
    title: str
    year: str
    journal: str
    links: list[HypothesisStudyLink]
    supportPercent: int
    summary: str


class HypothesisPairStudies(TypedDict):
    product: str
    condition: str
    checked: bool
    studies: list[HypothesisStudy]


class HypothesisStudies(TypedDict):
    state: Literal["supported", "none", "unchecked"]
    count: int
    pairs: list[HypothesisPairStudies]


class KnowledgeKindCount(TypedDict):
    kind: KnowledgeKind
    count: int


class KnowledgeDossierTypeCount(TypedDict):
    type: KnowledgeDossierType
    count: int


# One published knowledge level as the chat shows it. `version` is the active run (the levels built
# from the corpus) or the index generation (the index) the pages are read from; a newer publication
# makes the pages stale.
class KnowledgeOverview(TypedDict):
    status: Literal["ready", "not_built", "language_disabled", "not_listed"]
    level: Level
    # The number the panel's title shows (core.learning.level_number).
    number: NotRequired[int]
    version: NotRequired[str]
    itemsCount: NotRequired[int]
    publishedUtc: NotRequired[str | None]
    model: NotRequired[str]
    kinds: NotRequired[list[KnowledgeKindCount]]
    # The dossiers per type (the dossiers level); empty on the levels without dossiers.
    dossierTypes: NotRequired[list[KnowledgeDossierTypeCount]]
    subject: NotRequired[KnowledgeSubject | None]
    query: NotRequired[str | None]


LookupKnowledgeLevel = Callable[["Level", "str | None"], KnowledgeOverview]


# Shows the check to the user and blocks until the answer; raises when the job is cancelled.
class ConfirmResources(Protocol):
    def __call__(self, check: ResourceCheck) -> ResourceDecision: ...


class ReportModelRuntime(Protocol):
    def prepare(
        self,
        model: ReportModel,
        on_stage: Callable[[ModelStage], None],
        checkpoint: Callable[[], None],
        confirm: ConfirmResources | None = None,
    ) -> None: ...

    # After the job ends, however it ends: gives back what prepare took for this model only.
    def finish(self, model: ReportModel) -> None: ...

    # Gives back what prepare took while the job goes on with another model: no paused knowledge
    # build resumes yet.
    def release(self, model: ReportModel) -> None: ...

    def close(self) -> None: ...


class EstimateReportDuration(Protocol):
    def __call__(
        self, model: ReportModel, characters: int, effort: ReportEffort | None = None
    ) -> ReportDurationEstimate: ...


class RecommendReportOutput(Protocol):
    def __call__(
        self, model: ReportModel, effort: ReportEffort | None = None
    ) -> ReportOutputRecommendation: ...


class RetrievalProtocol(Protocol):
    @property
    def document_count(self) -> int: ...
    @property
    def category_tree(self) -> CategoryTree | None: ...
    def collect(self, session: SessionSnapshot, max_chars: int | None = None) -> Evidence: ...


class EmailProtocol(Protocol):
    def __call__(self, problem: str, pdf_bytes: bytes, filename: str, to_address: str) -> str: ...


HerbSafetyKind = Literal["warning", "contraindication", "interaction"]
# Where a product's safety message comes from: the model's knowledge (the published safety lists'
# generation) or a documentary source stored apart from the generations (migration 066).
SafetyOrigin = Literal["model", "source"]
# A report's warning added by the application: a product's published safety message (`source_*`
# when it comes from a documentary source, labelled as such), a fact on which the sources
# disagree ("conflict", plan 8.1) or a precaution or safety conflict of the links deduced from
# the corpus ("precaution", plan 6.3, D18), labelled as not a source.
ReportSafetyKind = Literal[
    "warning",
    "contraindication",
    "interaction",
    "source_warning",
    "source_contraindication",
    "source_interaction",
    "conflict",
    "precaution",
]


# One catalog product's (or condition's) safety messages and the facts' conflicts, read once per
# report so that the chat text and the PDF show the same snapshot.
@dataclass(frozen=True)
class ReportHerbSafety:
    title: str
    messages: tuple[tuple[ReportSafetyKind, str], ...]


# Where the study check searches.
StudySource = Literal["europe_pmc", "pubmed", "clinicaltrials", "ema"]


# One article of the study check, from any of the sources, or one clinical trial judged from the
# results its registry posts, or one EMA document (a herbal monograph or an authorised medicine).
@dataclass(frozen=True)
class StudyArticle:
    # "" for a PubMed article that PubMed Central does not hold, and for a trial or EMA document.
    pmcid: str
    title: str
    # A trial's sponsor.
    authors: str = ""
    journal: str = ""
    year: str = ""
    # Set when PubMed found the article.
    pmid: str = ""
    # The trial itself, or the trials whose results the article reports.
    nct_ids: tuple[str, ...] = ()
    # An EMA document's page under /en/medicines/.
    ema_id: str = ""

    # What names the article in a report; one found by several sources has one key.
    @property
    def key(self) -> str:
        if self.pmcid:
            return self.pmcid
        if self.ema_id:
            return f"EMA:{self.ema_id}"
        return f"PMID{self.pmid}" if self.pmid else self.nct_ids[0]

    @property
    def from_registry(self) -> bool:
        return not self.pmcid and not self.pmid and not self.ema_id

    # (source name, page) of the pages for people, not the XML the check reads.
    @property
    def links(self) -> tuple[tuple[str, str], ...]:
        links = []
        if self.pmcid:
            links.append(("Europe PMC", f"https://europepmc.org/article/PMC/{self.pmcid}"))
        if self.pmid:
            links.append(("PubMed", f"https://pubmed.ncbi.nlm.nih.gov/{self.pmid}/"))
        links.extend(
            ("ClinicalTrials.gov", f"https://clinicaltrials.gov/study/{nct_id}")
            for nct_id in self.nct_ids
        )
        if self.ema_id:
            links.append(("EMA", f"https://www.ema.europa.eu/en/medicines/{self.ema_id}"))
        return tuple(links)


# What one article says about one recommendation. `support_percent` is None without a verdict (the
# model failed or the check ran out of time): the article is still listed.
@dataclass(frozen=True)
class StudyFinding:
    article: StudyArticle
    support_percent: int | None = None
    relevant: bool = False
    summary: str = ""
    # Judged from the abstract: the article has no Discussion or Conclusions section.
    from_abstract: bool = False
    # The indication of an EMA monograph the verdict rests on: "well_established" or
    # "traditional"; "" for anything else.
    use: str = ""


# The articles about one recommendation of the report, identified by its section and text, best
# supported first. `validated`: at least one of them reaches the support threshold; `supporting`
# holds the keys of those that do.
@dataclass(frozen=True)
class RecommendationStudies:
    section: str
    text: str
    findings: tuple[StudyFinding, ...]
    validated: bool = False
    supporting: tuple[str, ...] = ()


@dataclass(frozen=True)
class StudyReport:
    items: tuple[RecommendationStudies, ...] = ()
    # The check could not run or did not finish; the chat says so.
    incomplete: bool = False

    def for_item(self, section: str, text: str) -> RecommendationStudies | None:
        return next(
            (item for item in self.items if item.section == section and item.text == text), None
        )


StudyPhase = Literal["starting", "searching", "analyzing"]


# The report job as the study check sees it. `checkpoint` raises StudiesSkipped when the user
# skips the check, OperationCancelled when the job is gone; `release_report_model` and
# `prepare_study_model` change which model holds the GPU. `progress` also names the sources that
# still have requests to send or in flight.
@dataclass(frozen=True)
class StudyHooks:
    checkpoint: Callable[[], None]
    time_left: Callable[[], float]
    progress: Callable[[StudyPhase, int, int, tuple[StudySource, ...]], None]
    release_report_model: Callable[[], None]
    prepare_study_model: Callable[[ReportModel, Callable[[], None]], None]


# The check of a report's uz_intern and uz_extern recommendations against published studies.
ValidateStudies = Callable[
    [ProfilePayload, Mapping[str, list[dict[str, Any]]], StudyHooks], StudyReport
]


# Changes the model that holds the GPU while a report job runs.
class StudyModelSwitch(Protocol):
    def release(self) -> None: ...
    def prepare(self, model: ReportModel, checkpoint: Callable[[], None]) -> None: ...


# What orders a report's products besides its evidence: in how many conditions each label is
# useful, and which cited fragments name it. Read once, so that the PDF and the chat agree.
@dataclass(frozen=True)
class ReportRanking:
    herb_scores: Mapping[str, int]
    product_fragments: Mapping[str, frozenset[str]]


LoadReportRanking = Callable[[Mapping[str, list[dict[str, Any]]], Evidence], ReportRanking]


# One condition with cached study data: how many products were searched for it and how many
# findings are stored.
class StudyCacheCondition(TypedDict):
    id: int
    name: str
    products: int
    findings: int


class StudyCacheState(TypedDict):
    conditions: list[StudyCacheCondition]
    searches: int
    articles: int


# The admin's view of the studies cache: what it holds, and its invalidation, whole (None) or
# for one condition.
class ManageStudyCache(Protocol):
    def state(self, language: Language, source: StudySource) -> StudyCacheState: ...
    def clear(self, condition_id: int | None, source: StudySource) -> None: ...


IdentifyCondition = Callable[["ResolvedQuery"], "AIConditionResult"]
RenderPDF = Callable[
    [ProfilePayload, "ValidatedReport", Evidence, float, tuple[ReportHerbSafety, ...]], bytes
]
LoadReportHerbSafety = Callable[[list[str]], tuple[ReportHerbSafety, ...]]
# The text of the dossiers of a report's conditions, for its prompt (plan 8.1); "" if none.
LoadReportKnowledge = Callable[[ProfilePayload], str]
ClassifyMessage = Callable[[str, dict[str, object]], "MessageClassification"]
RecordReportMetrics = Callable[["ReportMetrics"], int]
RecordReportBatchUsage = Callable[
    [ReportModel, "ReportEffort | None", "tuple[ReportBatchUsage, ...]"], None
]
ReportBatchCallback = Callable[[int, int, "ValidatedReport | None"], None]


class HerbCondition(TypedDict):
    id: int
    name: str


HerbEvidenceKind = Literal["positive", "contraindication"]
HerbCautionStatus = Literal["ready", "partial", "not_ready", "stale"]


class HerbContraindication(HerbCondition):
    hasRecommendation: bool


class HerbLookupResult(TypedDict):
    status: Literal["found", "not_found", "ambiguous"]
    choices: NotRequired[list[str]]
    herbName: NotRequired[str]
    # The plant of an essential oil in English, without "essential oil"; only in a Romanian answer.
    englishName: NotRequired[str]
    species: NotRequired[list[str]]
    entriesCount: NotRequired[int]
    conditions: NotRequired[list[HerbCondition]]
    herbId: NotRequired[int]
    positiveRunId: NotRequired[str]
    fragmentsCount: NotRequired[int]
    documentsCount: NotRequired[int]
    cautionRunId: NotRequired[str | None]
    contraindicationsStatus: NotRequired[HerbCautionStatus]
    contraindicationsCount: NotRequired[int | None]
    contraindications: NotRequired[list[HerbContraindication]]
    contraindicationFragmentsCount: NotRequired[int]
    contraindicationDocumentsCount: NotRequired[int]
    safetyRunId: NotRequired[str | None]
    warningsStatus: NotRequired[HerbCautionStatus]
    warningsCount: NotRequired[int | None]
    warningFragmentsCount: NotRequired[int]
    warningDocumentsCount: NotRequired[int]
    warningCandidateFragmentsCount: NotRequired[int]


LookupHerb = Callable[[str], HerbLookupResult]
LookupHerbImage = Callable[[int], Path | None]


class HerbEvidenceReference(TypedDict):
    language: NotRequired[Language]
    herbId: int
    positiveRunId: str
    conditionIds: list[int]
    cautionRunId: NotRequired[str]
    contraindicationConditionIds: NotRequired[list[int]]


# Offsets are half-open Unicode code-point positions in the unchanged source field.
class HerbHighlight(TypedDict):
    start: int
    end: int
    kind: Literal["herb", "condition", "warning", "quote"]


class HerbEvidenceFragment(TypedDict):
    chunkId: int
    document: str
    lineStart: int
    lineEnd: int
    heading: str
    text: str
    conditions: list[HerbCondition]
    headingHighlights: list[HerbHighlight]
    textHighlights: list[HerbHighlight]
    # The heading and text are an excerpt (core/excerpts.py), not the whole fragment.
    excerpt: NotRequired[bool]


class HerbEvidencePage(TypedDict):
    herbId: int
    positiveRunId: str
    fragmentsCount: int
    documentsCount: int
    fragments: list[HerbEvidenceFragment]
    nextOffset: int | None
    evidenceKind: NotRequired[HerbEvidenceKind]
    cautionRunId: NotRequired[str]


class LookupHerbEvidence(Protocol):
    def __call__(
        self,
        herb_id: int,
        run_id: str,
        *,
        condition_id: int | None = None,
        offset: int = 0,
        evidence_kind: HerbEvidenceKind = "positive",
        caution_run_id: str | None = None,
    ) -> HerbEvidencePage: ...


class HerbSafetyReference(TypedDict):
    language: NotRequired[Language]
    herbId: int
    safetyRunId: str


class HerbWarning(TypedDict):
    id: str
    text: str
    kind: str
    origin: SafetyOrigin
    partners: list[str]
    sourcesCount: int


class HerbSafetyPage(TypedDict):
    herbId: int
    safetyRunId: str
    warningsStatus: HerbCautionStatus
    warningsCount: int
    warnings: list[HerbWarning]
    nextOffset: int | None


class LookupHerbSafety(Protocol):
    def __call__(self, herb_id: int, run_id: str, *, offset: int = 0) -> HerbSafetyPage: ...


class RankedHerb(TypedDict):
    ro: str
    latin: str
    ro_regional: list[str]
    ranking: int
    # Only per-condition tops: N1 and N2 for the requested condition.
    title_fragments: NotRequired[int]
    text_fragments: NotRequired[int]


ListTopHerbs = Callable[[int, HerbCategory | None], list[RankedHerb]]


class ConditionTopResult(TypedDict):
    status: Literal["found", "not_found", "ambiguous"]
    choices: NotRequired[list[str]]
    condition: NotRequired[HerbCondition]
    positiveRunId: NotRequired[str]
    herbs: NotRequired[list[RankedHerb]]


ListTopHerbsForCondition = Callable[[int, HerbCategory | None, str], ConditionTopResult]


class SubstanceTopSubstance(TypedDict):
    """A substance with the asked activity in a product of the top by bioactive substances (level
    8): its name and plant part in the request's language, its content as text and the laboratory
    concentrations at which it showed the activity."""

    name: str
    part: str
    amount: str
    effects: list[str]


class SubstanceTopProduct(TypedDict):
    name: str
    latin: str
    category: HerbCategory
    score: str
    # The sources themselves give the product this property (the published facts' graph).
    inSources: bool
    substances: list[SubstanceTopSubstance]


# The top of the catalog products by their content of substances with one activity; None when no
# substances are published.
ListSubstanceTop = Callable[[int, TopProperty], list[SubstanceTopProduct] | None]


class ActiveSubstanceCount(TypedDict):
    name: str
    # How many catalog products hold it.
    products: int
    # The activities the database stores for it, in the level's order; empty when it has none.
    activities: list[str]
    # The grade (1-10) of each of those activities that has one: the highest of the substance's
    # spellings. An activity without pairs has none (plan 2026-12-21-note-pe-activitati-substante).
    grades: dict[str, int]


# The top of the active substances, over every category (None) or one; None when no substances are
# published.
ListActiveSubstancesTop = Callable[[int, HerbCategory | None], list[ActiveSubstanceCount] | None]
# The top of the catalog products (every category, or one) by their content of one named substance:
# the substance's display name (None when the run does not know it) and the products; None when no
# substances are published.
ListSubstanceContentTop = Callable[
    [int, str, HerbCategory | None], tuple[str | None, list[SubstanceTopProduct]] | None
]
# The chat's answer to a request for the substances level, optionally about a product; None when no
# substances are published.
LookupSubstanceKnowledge = Callable[[str | None], str | dict[str, Any] | None]


class SubstanceMicrobeKindCount(TypedDict):
    # bacterium, fungus or virus: the catalog's kind.
    kind: str
    # The substances with at least one link to a microorganism of that kind.
    count: int


class SubstanceMicrobeSubject(TypedDict):
    # The substance or the microorganism a request named; `key` is what the page filter sends back
    # ("substance:<key>", "microbe:<id>").
    key: str
    name: str
    type: Literal["substance", "microbe"]


# The published run of the microbes as the chat's panel opens it (the pages follow from the
# endpoint, administrator only). `version` is the run the pages are read from: a newer publication
# makes them stale.
class SubstanceMicrobeOverview(TypedDict):
    status: Literal["ready", "not_built"]
    version: NotRequired[str]
    substancesCount: NotRequired[int]
    linksCount: NotRequired[int]
    microorganismsCount: NotRequired[int]
    publishedUtc: NotRequired[str | None]
    model: NotRequired[str]
    kinds: NotRequired[list[SubstanceMicrobeKindCount]]
    subject: NotRequired[SubstanceMicrobeSubject | None]
    query: NotRequired[str | None]
    # The names the model gave that the microorganism catalog does not know.
    unmatchedNames: NotRequired[int]
    # Only for a run with the evidence phase (plan 2026-12-19): the pairs asked of PubMed and those
    # at least one article names, which are the only ones the panel shows.
    pairsChecked: NotRequired[int]
    pairsWithArticles: NotRequired[int]


# The chat's answer to "nivelul microorganisme", optionally about a substance or a microorganism.
LookupSubstanceMicrobes = Callable[["str | None"], SubstanceMicrobeOverview]


class MicrobeTopEntry(TypedDict):
    name_ro: str
    name_en: str
    score: int
    # The results of PubMed, Europe PMC and ClinicalTrials.gov that name the substance and the
    # microorganism, added up (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md); None for a
    # pair no source was asked about.
    articles: int | None
    # The pair's address for the page of all its articles ("microorganism/<id>/<substance>",
    # "condition/<id>/<substance>"); "" for a pair no source was asked about.
    ref: str
    # What the laboratory says about the pair (plan 2026-12-19-l9-din-pubchem.md): the measured
    # concentration with the number of tests, "tested without effect" or "not tested"; "" for a run
    # without the PubChem phase.
    measure: str


class MicrobeTopPhage(TypedDict):
    name: str
    # How many bacteria of the catalog the phage attacks in all.
    hosts: int
    # The list says the phage is temperate: it can integrate into the bacterium and make it worse.
    temperate: bool
    note: str


class MicrobeTop(TypedDict):
    # not_built: no run of the microbes is published and the bacterium has no phage; unknown: the
    # name is no catalog microorganism nor phage; no_data: the model named it for no substance and
    # it has no phage; phage: the name is a phage and `hosts` holds the bacteria it attacks; ready:
    # `entries` holds the best substances (`total` all with a score) and `phages` the first phages
    # (`phagesTotal` all of them); either may be empty, not both.
    status: Literal["ready", "not_built", "unknown", "no_data", "phage"]
    name: str
    kind: str
    total: int
    entries: list[MicrobeTopEntry]
    phages: list[MicrobeTopPhage]
    phagesTotal: int
    hosts: list[str]
    # The published run went through the evidence phase: every entry has at least one article.
    evidence: bool
    # The published run went through the PubChem phase: the pairs it measured carry a laboratory
    # concentration, the others are the model's and marked untested.
    pubchem: bool


# The substances with the highest score against one named microorganism (the microbes level), best
# first.
ListMicrobeTop = Callable[[int, str], MicrobeTop]


class MicrobeFormulaProduct(TypedDict):
    name: str
    latin: str
    # The percent of the product the substance makes up (the substances level).
    percentMin: float
    percentMax: float


class MicrobeFormulaMicrobe(TypedDict):
    name: str
    # The microbes level's score of the substance against it, from 1 to 10.
    score: int
    # As in MicrobeTopEntry.
    articles: int | None
    ref: str
    measure: str


class MicrobeFormulaSubstance(TypedDict):
    name: str
    # The microorganisms the formula gives the substance (each microorganism goes to one
    # substance), the highest score first, and their mean score, from 0 to 10.
    microbes: list[MicrobeFormulaMicrobe]
    meanScore: float
    # How many of those microorganisms (or conditions) no other substance of the formula acts against.
    exclusive: int
    # The products that hold most of the substance, the richest first, at most three.
    products: list[MicrobeFormulaProduct]


class MicrobeFormula(TypedDict):
    # not_built: the substances or the microbes are not published; no_data: none of the catalog's
    # microorganisms of the kind has a substance; ready: `substances` is the shortest list found.
    status: Literal["ready", "not_built", "no_data"]
    kind: str
    # The catalog's microorganisms of the kind (all are considered), those with data in the microbes
    # level and those the formula covers.
    catalog: int
    withData: int
    covered: int
    # The mean score of the formula and the best a formula could have (every microorganism through
    # its own strongest substance), from 0 to 10.
    meanScore: float
    bestMeanScore: float
    substances: list[MicrobeFormulaSubstance]
    # As in MicrobeTop: the pairs the formula read all have at least one PubMed article.
    evidence: bool
    # As in MicrobeTop: the run went through the PubChem phase.
    pubchem: bool
    # The formula ignores the pairs with this score or less (the antimicrobial formulas); 0 for none.
    minScore: int
    # ... and the substances that act against fewer than this many of the kind.
    minMicrobes: int
    # The microorganisms of the kind with no data, by name, in alphabetical order.
    withoutData: list[str]


# The formula of one kind (bacterium, fungus, virus) for all its catalog.
ResearchMicrobeFormula = Callable[[str], MicrobeFormula]


class FactEdge(TypedDict):
    relation: str
    # in: the other node points at the microorganism ("ghimbir acts_against it"); out: it points at
    # the other node ("it causes Cistita").
    direction: Literal["in", "out"]
    # The other node's name, without its kind prefix.
    other: str
    # The claims for the edge and those against it, summed over the nodes the microorganism has.
    support: int
    against: int


class MicrobeDetails(TypedDict):
    # Everything the database holds about one catalog microorganism except what the top of the
    # substances against it already lists (the microbes level and the phages of a bacterium).
    name: str
    kind: str
    aliases: list[str]
    # Phages only, in English as the reviewed list writes them; lifecycle is "temperate" or
    # "unknown" (which does not mean lytic).
    uses: list[str]
    habitats: list[str]
    note: str
    lifecycle: str
    # A phage's target bacteria, by name.
    hosts: list[str]
    # What the published facts say; empty without a published run or without a node.
    edges: list[FactEdge]
    # The catalog conditions whose name holds the microorganism's name or an alias as whole words.
    conditions: list[str]
    # The links' connections and hypotheses whose chain passes through the node; None without a
    # published run of the links.
    connections: int | None
    hypotheses: int | None


# Everything the database holds about one named microorganism; None when the name is none.
LookupMicrobeDetails = Callable[[str], "MicrobeDetails | None"]


class SubstancePair(TypedDict):
    # A microorganism or a catalog condition, and the score the microbes level gives the pair.
    name: str
    score: int
    # As in MicrobeTopEntry.
    articles: int | None
    ref: str
    measure: str


class SubstancePairGroup(TypedDict):
    # bacterium, fungus, virus, cancer or inflammation.
    kind: str
    # Pairs with a score above 0, the highest first.
    pairs: list[SubstancePair]
    # Targets the laboratory tested without an effect, by name.
    noEffect: list[str]
    # The model answered that the substance has no activity of this kind (microorganisms only).
    modelNone: bool


class SubstancePubchem(TypedDict):
    # The stored spelling the compound was looked up by.
    name: str
    cid: int | None
    weight: float | None
    forms: int


class ChemblEntry(TypedDict):
    chemblId: str
    name: str


class ClinicalDisease(TypedDict):
    name: str
    # False: no catalog condition has this name, which is ChEMBL's English term.
    catalog: bool


class ClinicalGroup(TypedDict):
    # approved, post_approval, phase3, phase2, phase1, early or unknown.
    phase: str
    diseases: list[ClinicalDisease]


class ClinicalIndications(TypedDict):
    # ChEMBL's clinical indications of one substance or product.
    version: str
    # The ChEMBL molecules the names matched.
    entries: list[ChemblEntry]
    # Best group first; each disease is in one group.
    groups: list[ClinicalGroup]


class ProductIndications(TypedDict):
    # The display name of the catalog product, and the name the chat looks its card up by.
    name: str
    product: str
    indications: ClinicalIndications


# The indications of the one catalog product a name is; None when there are none to show.
LookupProductIndications = Callable[[str], "ProductIndications | None"]


class ChemblProgress(TypedDict):
    # indications, molecules or saving.
    phase: str
    done: int
    total: int


class ChemblState(TypedDict):
    # What the database holds of ChEMBL; version None before the first download.
    version: str | None
    released: str | None
    downloadedAt: str | None
    indications: int
    molecules: int
    names: int
    # The code of the last failed download, cleared by a successful one.
    error: str | None
    errorAt: str | None
    running: bool
    progress: ChemblProgress | None
    # downloaded, current or failed: how the last download of this process ended.
    result: str | None


class ManageChembl(Protocol):
    def state(self) -> ChemblState: ...

    def start(self) -> ChemblState: ...


class SubstanceDetails(TypedDict):
    # Everything the database holds about one substance of the substances level, except the products
    # that hold it (the content top lists them, so the sheet and the top never differ).
    name: str
    nameEn: str
    # The name as the request wrote it; the content top is asked with it.
    asked: str
    # More than one stored spelling of the substance (the sheet joins them): each as "ro (en)".
    spellings: list[str]
    # Its reviewed other names (migration 108).
    otherNames: list[str]
    pubchem: list[SubstancePubchem]
    # The activities the model gave, with their grades and laboratory concentrations; "" for none.
    activities: str
    edges: list[FactEdge]
    connections: int | None
    hypotheses: int | None
    # False without a published microbes run: no pair block is read.
    microbesBuilt: bool
    evidence: bool
    pubchemRun: bool
    groups: list[SubstancePairGroup]
    # The one catalog product the name also is (as the chat looks a product up) and its display name.
    product: str | None
    productName: str
    # ChEMBL's clinical indications; None without any. False before the first download.
    indications: ClinicalIndications | None
    indicationsDownloaded: bool


# Everything the database holds about one named substance; None when the name is none.
LookupSubstanceDetails = Callable[[str], "SubstanceDetails | None"]
# The substances' composition of a product, one line per substance; empty when there is none.
LookupProductComposition = Callable[[int], list[str]]
