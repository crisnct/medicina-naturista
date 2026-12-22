"""Injectable boundaries; constructing these objects performs no infrastructure I/O."""

from __future__ import annotations

from dataclasses import dataclass

from backend.ai.ingestion_control import IngestionControl
from backend.config import Settings
from backend.core.access_codes import AccessCodes
from backend.core.consent import ConsentRecords
from backend.core.contracts import (
    AIProtocol,
    ClassifyMessage,
    ControlLearning,
    EmailProtocol,
    EstimateReportDuration,
    IdentifyCondition,
    ListActiveSubstancesTop,
    ListMicrobeTop,
    ListSubstanceContentTop,
    ListSubstanceTop,
    ListTopHerbs,
    ListTopHerbsForCondition,
    LoadReportHerbSafety,
    LoadReportKnowledge,
    LoadReportRanking,
    LookupHerb,
    LookupHerbEvidence,
    LookupHerbImage,
    LookupHerbSafety,
    LookupKnowledgeLevel,
    LookupMicrobeDetails,
    LookupProductComposition,
    LookupProductIndications,
    LookupSubstanceDetails,
    LookupSubstanceKnowledge,
    LookupSubstanceMicrobes,
    ManageChembl,
    ManageStudyCache,
    ReadLocalModels,
    RecommendReportOutput,
    RecordReportBatchUsage,
    RecordReportMetrics,
    RenderPDF,
    ReportModel,
    ReportModelRuntime,
    ResearchMicrobeFormula,
    RetrievalProtocol,
    ValidateStudies,
)
from backend.core.owner_auth import OwnerAuth
from backend.core.rate_limits import RateLimiter
from backend.core.sessions import SessionStore
from backend.persistence.admin_notices import PostgresAdminNotices


@dataclass
class Dependencies:
    settings: Settings
    store: SessionStore
    retriever: RetrievalProtocol
    ai: AIProtocol
    owner_auth: OwnerAuth
    request_limiter: RateLimiter
    login_limiter: RateLimiter
    csrf_secret: bytes
    identify: IdentifyCondition | None = None
    email: EmailProtocol | None = None
    pdf: RenderPDF | None = None
    classify: ClassifyMessage | None = None
    herb_lookup: LookupHerb | None = None
    herb_image: LookupHerbImage | None = None
    top_herbs: ListTopHerbs | None = None
    report_clients: dict[ReportModel, AIProtocol] | None = None
    record_report_metrics: RecordReportMetrics | None = None
    estimate_report_duration: EstimateReportDuration | None = None
    recommend_report_output: RecommendReportOutput | None = None
    record_report_batch_usage: RecordReportBatchUsage | None = None
    recommend_report_thinking: RecommendReportOutput | None = None
    herb_evidence: LookupHerbEvidence | None = None
    top_herbs_for_condition: ListTopHerbsForCondition | None = None
    # The top by bioactive substances (the substances level); None reads the published run.
    top_substances: ListSubstanceTop | None = None
    top_substance_content: ListSubstanceContentTop | None = None
    top_active_substances: ListActiveSubstancesTop | None = None
    substance_knowledge: LookupSubstanceKnowledge | None = None
    # The microbes level (administrator only): the chat's panel and the top against one microorganism.
    substance_microbes: LookupSubstanceMicrobes | None = None
    top_microbe_substances: ListMicrobeTop | None = None
    # "Cerceteaza formula antibacteriana / antifungica / antivirala" (administrator only).
    research_microbe_formula: ResearchMicrobeFormula | None = None
    # "Detalii despre <microorganism>" (administrator only): what the database holds about one.
    microbe_details: LookupMicrobeDetails | None = None
    # "Detalii despre <substanta>" (administrator only): what the database holds about one substance.
    substance_details: LookupSubstanceDetails | None = None
    # ChEMBL's indications shown for a catalog product that is no substance (administrator only).
    product_indications: LookupProductIndications | None = None
    product_composition: LookupProductComposition | None = None
    herb_safety: LookupHerbSafety | None = None
    model_runtime: ReportModelRuntime | None = None
    report_herb_safety: LoadReportHerbSafety | None = None
    local_models: ReadLocalModels | None = None
    learning: ControlLearning | None = None
    admin_notices: PostgresAdminNotices | None = None
    knowledge_lookup: LookupKnowledgeLevel | None = None
    # The knowledge levels at answer time (ai/knowledge_report.py); None uses the published ones.
    route_conditions: IdentifyCondition | None = None
    report_knowledge: LoadReportKnowledge | None = None
    # The report's study check; None (tests, no study source enabled) publishes without it.
    validate_studies: ValidateStudies | None = None
    study_cache: ManageStudyCache | None = None
    # The ChEMBL download of the Administration page; None (tests) has none.
    chembl: ManageChembl | None = None
    # None (tests) orders the chat by relevance alone; the PDF then reads its own ranking.
    report_ranking: LoadReportRanking | None = None
    # The named users' access codes; None refuses everyone but the administrator.
    access_codes: AccessCodes | None = None
    # The proof of the consents given; None (tests) keeps no proof and returns no identifier.
    consent_records: ConsentRecords | None = None
    # The admin's new sources; None (tests, native runs without an orchestrator) has none to add.
    ingestion: IngestionControl | None = None
