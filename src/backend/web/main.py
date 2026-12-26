"""FastAPI JSON boundary. Slow stages use independent snapshots and atomic commits."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
from functools import partial
from http.cookies import CookieError, SimpleCookie
from typing import Annotated, Any, Literal, cast
from urllib.parse import quote, urlparse

from fastapi import APIRouter, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import (
    BaseModel,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)
from starlette.requests import ClientDisconnect

from backend.ai import classifier_model
from backend.ai.chembl_download import ChemblDownload
from backend.ai.chembl_indications import product_indications
from backend.ai.client import create_report_clients
from backend.ai.condition_ai import identify_conditions
from backend.ai.db import get_pool
from backend.ai.herb_conditions import lookup_herb_conditions
from backend.ai.herb_evidence import lookup_herb_evidence
from backend.ai.herb_images import lookup_herb_image
from backend.ai.herb_ranking import list_top_herbs, list_top_herbs_for_condition
from backend.ai.herb_ranking import warm_up as warm_up_herbs
from backend.ai.herb_safety import (
    load_report_herb_safety,
    lookup_herb_safety,
)
from backend.ai.herb_substance_view import (
    list_active_substances_top,
    list_substance_content_top,
    list_substance_top,
    product_composition,
    substance_knowledge,
    substance_level_page,
)
from backend.ai.herbs import load_herbs
from backend.ai.index_state import IndexUnavailable, index_reader
from backend.ai.ingestion_control import (
    IngestionControl,
    NewFile,
    NewSource,
    PendingSources,
)
from backend.ai.knowledge_dreams_graph import Show as DreamsShow
from backend.ai.knowledge_dreams_graph import dreams_graph, dreams_graph_subjects
from backend.ai.knowledge_graph_export import facts_graph, graph_subjects
from backend.ai.knowledge_links_graph import Show as LinksShow
from backend.ai.knowledge_links_graph import links_graph, links_graph_subjects
from backend.ai.knowledge_report import (
    load_report_dossiers,
    route_condition_dossiers,
)
from backend.ai.knowledge_view import (
    knowledge_ancestors,
    knowledge_overview,
    knowledge_page,
    knowledge_sources,
)
from backend.ai.learning_control import (
    EmbedMeter,
    GenerationMeter,
    LearningControl,
    knowledge_models,
)
from backend.ai.local_models import LocalModels
from backend.ai.message_classification import MessageClassifier
from backend.ai.microbe_details import microbe_details
from backend.ai.microbe_formula import microbe_formula
from backend.ai.model_runtime import VllmRuntime
from backend.ai.ollama_loading import loads_through_agent, use_loader
from backend.ai.pair_evidence_page import pair_articles
from backend.ai.providers import default_max_output_tokens
from backend.ai.report_validation import ValidationWarning
from backend.ai.retrieval import Retriever
from backend.ai.search import SearchSignals, published_query_model
from backend.ai.search import warm_up as warm_up_search
from backend.ai.study_validation import StudyValidator
from backend.ai.substance_details import substance_details
from backend.ai.substance_microbe_view import (
    list_microbe_top,
    substance_microbes_overview,
    substance_microbes_page,
)
from backend.config import Settings, configure_settings
from backend.core.access_codes import (
    MAX_NAME_CHARS,
    AccessCodes,
    AccessUser,
    Period,
    PostgresAccessUserRepository,
    access_required,
    canonical,
)
from backend.core.admin_notices import render_notice
from backend.core.consent import CONSENT_VERSION
from backend.core.contracts import (
    AIProtocol,
    ControlLearning,
    HerbSafetyPage,
    KnowledgeKind,
    ManageChembl,
    ManageStudyCache,
    ReportEffort,
    ReportModel,
    StudySource,
)
from backend.core.conversation import (
    ConversationService,
    evidence_above,
    welcome,
)
from backend.core.errors import ApplicationError, LocalModelBusy, OperationCancelled
from backend.core.excerpts import limit_fragments
from backend.core.herb_categories import category_labels
from backend.core.ingestion import CHUNK_BYTES, MAX_FILES, MAX_SOURCE_INDEX, MAX_SOURCES
from backend.core.ingestion import MAX_NAME_CHARS as MAX_SOURCE_NAME_CHARS
from backend.core.language import LANGUAGES, current_language, language_scope, validate_language
from backend.core.learning import JOB_LEVELS, Job
from backend.core.models import (
    CommitChange,
    OperationResult,
    SessionData,
)
from backend.core.operation_context import (
    OperationBudget,
    operation_budget,
    report_knowledge_scope,
)
from backend.core.owner_auth import OwnerAuth, PostgresOwnerSessionRepository
from backend.core.rate_limits import RateLimiter
from backend.core.report_generation import ReportGenerationService
from backend.core.report_metrics import MAX_BIGINT
from backend.core.report_models import (
    DEFAULT_REPORT_EFFORT,
    DEFAULT_REPORT_MODELS,
    EFFORT_MODELS,
    LOW_REPORT_OUTPUT_TOKENS,
    MAX_REPORT_BATCH_WORKERS,
    MAX_REPORT_CHARS,
    MAX_REPORT_TOKENS,
    MIN_REPORT_INPUT_CHARS,
    MIN_REPORT_INPUT_TOKENS,
    REPORT_MODELS,
    REPORT_THINKING_CONTEXT_DIVISOR,
    default_batch_workers,
    parallel_context_tokens,
    request_context_tokens,
)
from backend.core.sessions import SessionStore
from backend.core.source_scope import current_scope, restricted, source_scope
from backend.core.texts import catalog, public_catalog, tr
from backend.integrations.gmail import send_report
from backend.persistence.admin_notices import PostgresAdminNotices
from backend.persistence.consent_records import PostgresConsentRecords
from backend.persistence.learning_status import (
    PostgresIndexedSources,
    PostgresLearningSnapshot,
)
from backend.persistence.report_metrics import PostgresReportMetricsRepository
from backend.persistence.study_cache import PostgresStudyCache
from backend.reporting.chat import (
    text as _text,
)
from backend.reporting.service import create_ranked_pdf, load_report_ranking
from backend.web.access_logs import AccessLogFilter
from backend.web.body_limit import ApiBodyLimitMiddleware
from backend.web.dependencies import Dependencies
from backend.web.owner_page import owner_page
from backend.web.texts import TextStaticFiles

logger = logging.getLogger("naturist.web")
COOKIE = "naturist_sid"
# Pauses before each new try of the search warm-up after a failed one.
SEARCH_WARM_UP_RETRY_SECONDS = (10, 30, 60, 120)
COOKIE_RE = re.compile(r"^[A-Za-z0-9_-]{32,64}$")
TAB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
OWNER_COOKIE = "naturist_owner"
CSRF_COOKIE = "naturist_owner_csrf"
OWNER_COOKIE_MAX_AGE = 31536000
ACCESS_COOKIE = "naturist_access"
# Code attempts from every address together, per minute; each address also has the owner login's
# own limit.
ACCESS_ATTEMPTS_PER_MINUTE = 60
# The only API routes a visitor without an access code reaches: what the consent screen needs. They
# tell nothing about the corpus. Every other /api/ path, also one added later, is closed by default.
PUBLIC_API_PATHS = frozenset(
    {
        "/api/texts",
        "/api/language",
        "/api/startup",
        "/api/access",
        "/api/owner",
        "/api/owner/login",
        "/api/owner/logout",
    }
)


# The upload of one piece of a source: its body goes to the disk as it arrives (plan 2026-12-14, 5.4),
# under a limit of its own, and it is not counted by the general request limit for the admin.
UPLOAD_PATH = re.compile(
    r"/api/admin/sources/batches/[0-9a-f-]{1,64}/sources/\d{1,4}/files/\d{1,4}"
)


# Where the app reads the embedding server's metrics: the compose service when the app runs in the
# compose network (the report server is addressed by its service name there), else the host port.
def _embed_base(cfg: Settings) -> str:
    host = urlparse(cfg.vllm_api_base).hostname
    if host in (None, "localhost", "127.0.0.1"):
        return f"http://127.0.0.1:{cfg.vllm_embed_port}"
    return "http://vllm-embed:8000"


def owner_only_message() -> str:
    return tr("common.owner_only_generation")


router = APIRouter()


@router.get("/api/texts")
def application_texts() -> JSONResponse:
    return JSONResponse(public_catalog(), headers={"Cache-Control": "no-store"})


# Serialize one category node (and, recursively, its children) into the plain
# JSON shape the frontend's category tree component consumes.
def localized_source_label(label: str) -> str:
    known = {
        "ro": {"Safe": "Sigure", "Partial Safe": "Parțial sigure", "Unknown": "Necunoscute"},
        "en": {
            "Sigure": "Safe",
            "Parțial sigure": "Partially safe",
            "Necunoscute": "Unknown",
            "Partial Safe": "Partially safe",
        },
    }
    return known[current_language()].get(label, category_labels().get(label, label))


def _category_node_payload(tree, node_id: str) -> dict:
    node = tree.nodes[node_id]
    return {
        "id": node.id,
        "label": localized_source_label(node.label),
        "ownDocuments": node.own_documents,
        "totalDocuments": node.total_documents,
        "isReal": node.own_documents > 0,
        "children": [_category_node_payload(tree, child_id) for child_id in node.children],
    }


class SignalsPayload(BaseModel):
    conditions: bool = True
    lexical: bool = True
    semantic: bool = True
    questions: bool = True
    # E, the dreams' questions (plan 2026-12-08, 8): on by default since 2026-12-09.
    dreamQuestions: bool = True

    @model_validator(mode="after")
    def _at_least_one(self) -> "SignalsPayload":
        if not (
            self.conditions
            or self.lexical
            or self.semantic
            or self.questions
            or self.dreamQuestions
        ):
            raise ValueError(tr("errors.search_signal_required"))
        return self

    def to_signals(self) -> SearchSignals:
        return SearchSignals(
            conditions=self.conditions,
            lexical=self.lexical,
            semantic=self.semantic,
            questions=self.questions,
            dream_questions=self.dreamQuestions,
        )


class MessageRequest(BaseModel):
    message: str = ""
    categories: list[str] = Field(default_factory=list)
    signals: SignalsPayload = Field(default_factory=SignalsPayload)
    messageId: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,64}$")


# One model of the window of loaded local models: its runtime and the id the window shows. The id
# pattern is the agent's own model-name rule; a vLLM id must also be a known service.
class LocalModelUnloadRequest(BaseModel):
    runtime: Literal["ollama", "vllm", "colibri", "llamacpp"]
    id: str = Field(pattern=r"^[\w.:/-]{1,200}$")


# The levels and the formula's job, by name.
PoolLevels = Annotated[list[Job], Field(min_length=1, max_length=len(JOB_LEVELS))]


# The levels the admin adds to the pool. One whose lower level is neither published nor in the pool
# needs include_lower (the admin agreed to build that one first); the facts need confirm_removal
# when they withdraw the sources of over a fifth of their fragments. `sizes` holds the dataset size
# the admin chose for some levels, by level; a level without one runs on all its data.
class LearningPoolRequest(BaseModel):
    levels: PoolLevels
    include_lower: bool = Field(default=False, strict=True)
    confirm_removal: bool = Field(default=False, strict=True)
    # What ranks the links' new hypotheses: the KGE (trained on the GPU) or Adamic-Adar.
    ranking: Literal["kge", "adamic_adar"] = "kge"
    sizes: dict[Job, StrictInt] = Field(default_factory=dict)
    # The levels that check the scientific studies of their hypotheses.
    studies: list[Literal["links", "dreams"]] = Field(default_factory=list, max_length=2)

    @field_validator("sizes")
    @classmethod
    def positive_sizes(cls, sizes: dict[Job, int]) -> dict[Job, int]:
        if any(size < 1 for size in sizes.values()):
            raise ValueError("A dataset size is at least 1")
        return sizes


# The waiting levels in the order the admin arranged them.
class LearningOrderRequest(BaseModel):
    levels: PoolLevels


# Named levels, the one at work included, or every level that waits.
class LearningRemoveRequest(BaseModel):
    levels: PoolLevels | None = None
    waiting: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def one_target(self) -> LearningRemoveRequest:
        if (self.levels is None) == (not self.waiting):
            raise ValueError("Give either levels or waiting")
        return self


# The "Scor minim" chosen next to "Generează raportul": only fragments whose
# relevance_percent is at least this value are sent to the AI (0 = all).
class GenerateRequest(BaseModel):
    minScore: int = Field(default=0, strict=True, ge=0, le=100)
    model: ReportModel | None = None
    # Ignored, and recorded as None, for models that cannot take an effort.
    effort: ReportEffort = DEFAULT_REPORT_EFFORT
    # Admin overrides of the configured values; None keeps what the model is configured with.
    batchMaxChars: int | None = Field(default=None, strict=True, ge=1, le=MAX_REPORT_CHARS)
    batchWorkers: int | None = Field(default=None, strict=True, ge=0, le=MAX_REPORT_BATCH_WORKERS)
    maxOutputTokens: int | None = Field(default=None, strict=True, ge=1, le=MAX_REPORT_TOKENS)
    thinkingTokens: int | None = Field(default=None, strict=True, ge=1, le=MAX_REPORT_TOKENS)
    requestId: str = Field(
        default_factory=lambda: secrets.token_urlsafe(24), pattern=r"^[A-Za-z0-9_-]{8,64}$"
    )


class AIActivityResponse(BaseModel):
    phase: Literal["waiting", "processing", "thinking", "answering"]
    lastActivityAgeMs: int | None = Field(default=None, ge=0)
    firstEventElapsedMs: int | None = Field(default=None, ge=0)
    firstThinkingElapsedMs: int | None = Field(default=None, ge=0)
    firstAnswerElapsedMs: int | None = Field(default=None, ge=0)
    thinkingCharactersReceived: int = Field(default=0, ge=0)


class ReportDurationEstimateResponse(BaseModel):
    model: ReportModel
    effort: ReportEffort | None = None
    characters: int = Field(ge=0, le=MAX_BIGINT)
    estimatedSeconds: int | None = Field(default=None, ge=0)
    sampleCount: int = Field(ge=0)


class ReportOutputRecommendationResponse(BaseModel):
    model: ReportModel
    effort: ReportEffort | None = None
    # The per-batch output limit the measured reports would have fitted; None without enough data.
    recommendedTokens: int | None = Field(default=None, ge=1)
    sampleCount: int = Field(ge=0)


class ReportBatchEstimateResponse(BaseModel):
    searchId: str
    batches: int = Field(ge=0)
    # Lone fragments that exceed the input limit by themselves.
    oversizedBatches: int = Field(ge=0)
    # The fragment characters one batch may carry; the context may close a batch earlier.
    inputChars: int


class ReportBatchPreviewResponse(BaseModel):
    index: int = Field(ge=1)
    state: Literal["pending", "running", "validated", "failed", "cancelled", "timed_out"]
    reportPreview: str | None = None
    streamPreview: str | None = None
    thinkingPreview: str | None = None
    aiActivity: AIActivityResponse | None = None
    streamTokensPerSecond: float | None = Field(default=None, ge=0)
    thinkingTokensPerSecond: float | None = Field(default=None, ge=0)
    averageTokensPerSecond: float | None = Field(default=None, ge=0)


class ResourceCheckResponse(BaseModel):
    level: Literal["ok", "warning", "blocking"]
    ramAvailableGb: float | None = None
    ramMinimumGb: float | None = None
    ramRecommendedGb: float
    vramFreeGb: float | None = None
    vramRecommendedGb: float
    planValid: bool
    planWarnings: list[str] = Field(default_factory=list)
    expertsPerLayer: int | None = None
    expertResidencyPct: int | None = None


class ResourceDecisionPayload(BaseModel):
    decision: Literal["continue", "retry"]


# The study check while it runs; the panel's cancel button then skips only the check.
class StudyProgressResponse(BaseModel):
    phase: Literal["starting", "searching", "analyzing"]
    done: int = Field(ge=0)
    total: int = Field(ge=0)
    # The sources that still have requests to send or in flight.
    sources: list[StudySource] = Field(default_factory=list)


class StudyCacheClearRequest(BaseModel):
    model_config = {"extra": "forbid"}

    conditionId: int | None = Field(default=None, ge=1, le=9223372036854775807)


class GenerateResponse(BaseModel):
    language: Literal["ro", "en"] = "ro"
    jobId: str
    searchId: str
    state: Literal["accepted", "running", "succeeded", "failed", "cancelled", "timed_out"]
    stage: str
    provider: str
    model: str
    modelChoice: str
    effort: ReportEffort | None = None
    batchMaxChars: int | None = None
    batchWorkers: int | None = None
    maxOutputTokens: int | None = None
    thinkingTokens: int | None = None
    createdAt: float
    deadlineAt: float
    startedAt: float | None = None
    finishedAt: float | None = None
    reportId: str | None = None
    partial: bool = False
    validationWarnings: list[ValidationWarning] = Field(default_factory=list)
    workerActive: bool = False
    pollAfterMs: int = 3000
    queuePosition: int | None = None
    streamPreview: str | None = None
    reportPreview: str | None = None
    previewVersion: int = Field(default=0, ge=0)
    batchesCompleted: int = Field(default=0, ge=0)
    batchesTotal: int = Field(default=0, ge=0)
    batchPreviews: list[ReportBatchPreviewResponse] = Field(default_factory=list)
    thinkingPreview: str | None = None
    streamTokensPerSecond: float | None = Field(default=None, ge=0)
    thinkingTokensPerSecond: float | None = Field(default=None, ge=0)
    aiActivity: AIActivityResponse | None = None
    errorCode: str | None = None
    message: str | None = None
    resourceCheck: ResourceCheckResponse | None = None
    studies: StudyProgressResponse | None = None


def _deps(request: Request) -> Dependencies:
    return request.app.state.dependencies


def _identity(request: Request) -> tuple[str, str]:
    cookie = request.cookies.get(COOKIE, "")
    if not COOKIE_RE.fullmatch(cookie):
        cookie = getattr(request.state, "session_cookie", "")
    if not COOKIE_RE.fullmatch(cookie):
        raise HTTPException(401, tr("errors.session_expired"))
    tab = request.headers.get("x-tab-id", "")
    if not TAB_ID_RE.fullmatch(tab):
        raise HTTPException(400, tr("errors.tab_id_invalid"))
    return cookie, tab


def _current(request: Request, create: bool = False, *, consent: bool = False) -> SessionData:
    cookie, tab = _identity(request)
    deps = _deps(request)
    session = deps.store.get(
        cookie, tab, create=create, client_ip=_client_ip(request), scope=current_scope()
    )
    if session is None:
        raise ApplicationError("SESSION_EXPIRED", tr("errors.session_expired"))
    if consent and session.consent_version != CONSENT_VERSION:
        raise ApplicationError("CONSENT_REQUIRED", tr("errors.consent_required"), 403)
    return session


# Endpoints that process what the user writes, call an AI provider or answer with anything from the
# sources need the accepted terms.
def _consented(request: Request) -> SessionData:
    return _current(request, consent=True)


class ConsentRequest(BaseModel):
    termsAccepted: bool = Field(strict=True)
    healthDataAccepted: bool = Field(strict=True)
    adultConfirmed: bool = Field(strict=True)
    version: str = Field(max_length=32)
    # The proof this browser kept from an earlier session; absent when the boxes were just ticked.
    consentId: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")


# The three boxes of the consent screen, ticked, for the terms version this build serves. A consent
# just given is recorded as proof (plan G3) and its identifier returned; one kept by the browser must
# be on record, otherwise the screen has to be shown again.
@router.post("/api/session/consent")
def post_consent(payload: ConsentRequest, request: Request):
    if not (payload.termsAccepted and payload.healthDataAccepted and payload.adultConfirmed):
        raise ApplicationError("CONSENT_REQUIRED", tr("errors.consent_required"), 403)
    if payload.version != CONSENT_VERSION:
        raise ApplicationError("CONSENT_VERSION", tr("errors.consent_version"), 409)
    deps = _deps(request)
    session = _current(request)
    consent_id = payload.consentId
    records = deps.consent_records
    if records is not None:
        if consent_id is None:
            consent_id = records.add(CONSENT_VERSION, current_language())
        elif not records.exists(consent_id, CONSENT_VERSION):
            raise ApplicationError("CONSENT_REQUIRED", tr("errors.consent_required"), 403)
    deps.store.record_consent(session, CONSENT_VERSION)
    return {"consentId": consent_id}


@router.post("/api/language")
def change_language(request: Request):
    session = _current(request)
    _deps(request).store.set_language(session, current_language())
    return {"language": current_language()}


def _client_ip(request: Request) -> str:
    # ASGI's peer is normalized by the server's explicit trusted proxy allowlist.
    # Never interpret a client-supplied X-Forwarded-For header here.
    return request.client.host if request.client else "unknown"


def _application_error_response(error: ApplicationError) -> JSONResponse:
    retry_after = 60 if isinstance(error, IndexUnavailable) else error.retry_after
    return JSONResponse(
        {"detail": {"code": error.code, "message": error.message}},
        status_code=error.status,
        headers={"Retry-After": str(retry_after)} if retry_after is not None else None,
    )


def _revision(request: Request) -> int | None:
    value = request.headers.get("x-context-revision")
    if value is None:
        return None
    try:
        revision = int(value)
        if revision < 0:
            raise ValueError
        return revision
    except ValueError:
        raise HTTPException(400, tr("errors.invalid_revision")) from None


def _cancelled(**extra):
    return {**OperationResult(cancelled=True).as_dict(), **extra}


@router.get("/healthz")
def healthz(request: Request):
    ai = _deps(request).ai
    try:
        configured = ai.is_configured()
    except (OSError, UnicodeError):
        configured = False
    if not configured:
        provider = getattr(ai, "provider", None)
        label = getattr(provider, "label", "AI")
        key_env = getattr(provider, "api_key_env", "AI_API_KEY")
        raise HTTPException(
            503,
            tr("errors.secret_file_missing", label=label, key_env=key_env),
        )
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request):
    _require_initialized(request)
    healthz(request)
    if isinstance(_deps(request).retriever, Retriever):
        with index_reader():
            pass
    return {"status": "ok", "index": "ready"}


@router.get("/api/startup")
def startup_status(request: Request):
    status = dict(request.app.state.startup_status)
    if status.get("message"):
        for key, value in catalog("ro").items():
            if value == status["message"]:
                status["message"] = tr(key)
                break
    return status


# The chat is closed while the learning runs (plan 2026-11-30, 5.1): the models and the GPU are the
# learning's, and while the index is built it is locked; and while new sources are ingested (plan
# 2026-12-14, D4), for the GPU. The administrator's own routes stay open.
def _require_chat_open(request: Request) -> None:
    ingestion = _deps(request).ingestion
    if ingestion is not None and ingestion.in_progress():
        raise ApplicationError(
            "INGESTION_IN_PROGRESS",
            tr("errors.ingestion_in_progress", name=tr("interface.hero_assistant_name")),
            503,
            retry_after=30,
        )
    learning = _deps(request).learning
    if learning is not None and learning.notice()["inProgress"]:
        raise ApplicationError(
            "LEARNING_IN_PROGRESS",
            tr("errors.learning_in_progress", name=tr("interface.hero_assistant_name")),
            503,
            retry_after=30,
        )


# What every visitor reads on its own timer: whether the chat is closed, and for how long.
@router.get("/api/learning-notice")
def get_learning_notice(request: Request):
    learning, ingestion = _deps(request).learning, _deps(request).ingestion
    if ingestion is not None and ingestion.in_progress():
        return ingestion.notice()
    return learning.notice() if learning is not None else {"inProgress": False, "etaSeconds": None}


def _require_initialized(request: Request) -> None:
    if request.app.state.startup_status["status"] == "initializing":
        raise ApplicationError(
            "APP_INITIALIZING",
            tr("errors.startup_initializing"),
            503,
            retry_after=2,
        )


@router.get("/api/reports/{tab_id}/{report_id}")
def download(tab_id: str, report_id: str, request: Request):
    store = _deps(request).store
    # A link carries no tab header, so the session is the one named in its path.
    session = store.get(request.cookies.get(COOKIE, ""), tab_id, scope=current_scope())
    if session is not None and session.consent_version != CONSENT_VERSION:
        raise ApplicationError("CONSENT_REQUIRED", tr("errors.consent_required"), 403)
    report = store.report(session, report_id) if session else None
    if report is None:
        raise HTTPException(404, tr("errors.report_not_authorized"))
    return Response(
        report.data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(report.filename, safe='')}",
            "Content-Language": report.language,
            "Cache-Control": "no-store",
        },
    )


@router.get("/api/session")
def get_session(request: Request):
    deps = _deps(request)
    session = _current(request, create=True)
    page_id = request.headers.get("x-page-id")
    if page_id is not None and not TAB_ID_RE.fullmatch(page_id):
        raise HTTPException(400, tr("errors.page_id_invalid"))
    if not deps.store.conversation_view(session, page_id=page_id)["history"]:
        operation = deps.store.begin_operation(session, "initialize")
        try:
            profile = operation.snapshot.profile
            question = profile.next_question()
            if question:
                profile.add_transcript("assistant", question)
            deps.store.commit_operation(
                operation,
                CommitChange(
                    messages=[
                        _text(
                            "assistant",
                            f"{welcome()} {question}" if question else welcome(),
                        )
                    ],
                    profile=profile,
                ),
            )
        finally:
            deps.store.finish_operation(operation)
    view = deps.store.conversation_view(session)
    # Already-loaded snapshots only: the session response must not wait for the index.
    if isinstance(deps.retriever, Retriever):
        view["documentCounts"] = deps.retriever.cached_document_counts()
    if not getattr(request.state, "owner_authorized", False):
        view["generations"] = [
            job
            for job in view["generations"]
            if job["modelChoice"] in _available_report_models(False)
        ]
    return view


def _warm_categories(retriever: Retriever) -> None:
    for language in LANGUAGES:
        for scope in ("full", "safe"):
            with language_scope(language), source_scope(scope):
                retriever.categories_snapshot()


@router.get("/api/categories")
def get_categories(request: Request):
    _consented(request)
    retriever = _deps(request).retriever
    if isinstance(retriever, Retriever):
        with index_reader() as (connection, metadata):
            return {
                **_categories_payload(retriever.category_tree, metadata.index_generation),
                **_catalog_counts(connection),
            }
    return _categories_payload(retriever.category_tree, None)


# The catalog sizes shown in the "Sources" note; both catalogs serve every language.
def _catalog_counts(connection) -> dict[str, int]:
    conditions, herbs = connection.execute(
        "SELECT (SELECT count(*) FROM medical_conditions), (SELECT count(*) FROM herbs)"
    ).fetchone()
    return {"conditionCount": conditions, "herbCount": herbs}


def _categories_payload(tree, generation):
    return {
        "tree": _category_node_payload(tree, tree.root_id) if tree else None,
        "defaultSelection": sorted(tree.known_ids()) if tree else [],
        "indexGeneration": generation,
    }


@router.get("/api/herb-images/{herb_id}")
def get_herb_image(request: Request, herb_id: int = Path(ge=1, le=2147483647)):
    _require_initialized(request)
    deps = _deps(request)
    deps.request_limiter.check((_client_ip(request), deps.settings.max_requests_per_minute))
    lookup = deps.herb_image or partial(lookup_herb_image, settings=deps.settings)
    image = lookup(herb_id)
    if image is None:
        return Response(status_code=404)
    return FileResponse(image, media_type="image/png")


@router.get("/api/herb-evidence/{group_id}")
def get_herb_evidence(
    request: Request,
    group_id: str = Path(pattern=r"^[A-Za-z0-9_-]{8,64}$"),
    conditionId: int | None = Query(default=None, ge=1, le=2147483647),
    offset: int = Query(default=0, ge=0, le=2147483647),
    evidenceKind: Literal["positive", "contraindication"] = Query(default="positive"),
):
    _require_initialized(request)
    deps = _deps(request)
    deps.request_limiter.check((_client_ip(request), deps.settings.max_requests_per_minute))
    session = _consented(request)
    reference = deps.store.herb_evidence_reference(session, group_id)
    if evidenceKind == "contraindication" and not reference.get("cautionRunId"):
        raise ApplicationError(
            "CAUTION_RANKING_NOT_READY", tr("errors.caution_ranking_not_ready"), 503
        )
    condition_ids = (
        reference.get("contraindicationConditionIds", [])
        if evidenceKind == "contraindication"
        else reference["conditionIds"]
    )
    if conditionId is not None and conditionId not in condition_ids:
        raise ApplicationError("INVALID_REQUEST", tr("errors.request_invalid"), 422)
    operation = deps.store.begin_operation(session, "herb_evidence")
    try:
        with operation_budget(
            OperationBudget(
                operation.deadline,
                deps.store.clock,
                lambda: deps.store.checkpoint(operation),
                language=reference.get("language", "ro"),
            )
        ):
            lookup = deps.herb_evidence or partial(lookup_herb_evidence, settings=deps.settings)
            if "cautionRunId" in reference:
                result = lookup(
                    reference["herbId"],
                    reference["positiveRunId"],
                    condition_id=conditionId,
                    offset=offset,
                    evidence_kind=evidenceKind,
                    caution_run_id=reference["cautionRunId"],
                )
            else:
                result = lookup(
                    reference["herbId"],
                    reference["positiveRunId"],
                    condition_id=conditionId,
                    offset=offset,
                )
            if deps.store.herb_evidence_reference(session, group_id) != reference:
                raise ApplicationError(
                    "HERB_EVIDENCE_UNAVAILABLE", tr("errors.herb_evidence_unavailable"), 404
                )
        return _excerpted(deps, session, result)
    except OperationCancelled:
        raise ApplicationError(
            "HERB_EVIDENCE_UNAVAILABLE", tr("errors.herb_evidence_unavailable"), 409
        ) from None
    finally:
        deps.store.finish_operation(operation)


# Outside the full source scope a page's fragments leave the server only as excerpts, the same ones
# for the whole session.
def _excerpted(deps: Dependencies, session: SessionData, page: Any) -> Any:
    if restricted() and page.get("fragments"):
        limit_fragments(page["fragments"], partial(deps.store.keep_excerpts, session))
    return page


def _herb_safety_response(request: Request, group_id: str, offset: int) -> HerbSafetyPage:
    _require_initialized(request)
    deps = _deps(request)
    deps.request_limiter.check((_client_ip(request), deps.settings.max_requests_per_minute))
    session = _consented(request)
    reference = deps.store.herb_safety_reference(session, group_id)
    operation = deps.store.begin_operation(session, "herb_evidence")
    try:
        with operation_budget(
            OperationBudget(
                operation.deadline,
                deps.store.clock,
                lambda: deps.store.checkpoint(operation),
                language=reference.get("language", "ro"),
            )
        ):
            lookup = deps.herb_safety or partial(lookup_herb_safety, settings=deps.settings)
            result = lookup(reference["herbId"], reference["safetyRunId"], offset=offset)
            if deps.store.herb_safety_reference(session, group_id) != reference:
                raise ApplicationError(
                    "HERB_SAFETY_UNAVAILABLE", tr("errors.herb_safety_unavailable"), 404
                )
        return result
    except OperationCancelled:
        raise ApplicationError(
            "HERB_SAFETY_UNAVAILABLE", tr("errors.herb_safety_unavailable"), 409
        ) from None
    finally:
        deps.store.finish_operation(operation)


@router.get("/api/herb-safety/{group_id}", response_model=None)
def get_herb_safety(
    request: Request,
    group_id: str = Path(pattern=r"^[A-Za-z0-9_-]{8,64}$"),
    offset: int = Query(default=0, ge=0, le=2147483647),
) -> HerbSafetyPage:
    return _herb_safety_response(request, group_id, offset)


def _conversation(
    deps: Dependencies,
    ai: AIProtocol | None = None,
    *,
    model_choice: ReportModel | None = None,
    effort: ReportEffort | None = None,
    batch_max_chars: int | None = None,
    batch_workers: int | None = None,
    max_output_tokens: int | None = None,
    thinking_tokens: int | None = None,
) -> ConversationService:
    selected_ai = ai if ai is not None else deps.ai
    # Bind the effective model now: queued reports must not use a later env default.
    provider = getattr(selected_ai, "provider", None)
    model = getattr(provider, "model", None)
    render_pdf = deps.pdf or partial(create_ranked_pdf, ai_model=model)
    return ConversationService(
        deps.settings,
        deps.store,
        deps.retriever,
        selected_ai,
        deps.identify or identify_conditions,
        deps.email or send_report,
        render_pdf,
        deps.classify,
        deps.herb_lookup or partial(lookup_herb_conditions, settings=deps.settings),
        deps.top_herbs or partial(list_top_herbs, settings=deps.settings),
        report_model=model,
        report_model_choice=model_choice or "",
        report_ai_effort=effort,
        record_report_metrics=deps.record_report_metrics,
        record_report_batch_usage=deps.record_report_batch_usage,
        recommend_report_thinking=deps.recommend_report_thinking,
        top_herbs_for_condition=deps.top_herbs_for_condition
        or partial(list_top_herbs_for_condition, settings=deps.settings),
        top_substances=deps.top_substances or list_substance_top,
        top_substance_content=deps.top_substance_content or list_substance_content_top,
        top_active_substances=deps.top_active_substances or list_active_substances_top,
        substance_knowledge=deps.substance_knowledge or substance_knowledge,
        substance_microbes=deps.substance_microbes or substance_microbes_overview,
        top_microbe_substances=deps.top_microbe_substances or list_microbe_top,
        research_microbe_formula=deps.research_microbe_formula or microbe_formula,
        microbe_details=deps.microbe_details or microbe_details,
        substance_details=deps.substance_details or substance_details,
        product_indications=deps.product_indications or product_indications,
        product_composition=deps.product_composition or product_composition,
        report_herb_safety=deps.report_herb_safety
        or partial(load_report_herb_safety, settings=deps.settings),
        report_batch_max_chars=batch_max_chars,
        report_batch_workers=batch_workers,
        report_max_output_tokens=max_output_tokens,
        report_thinking_tokens=thinking_tokens,
        knowledge_lookup=deps.knowledge_lookup or knowledge_overview,
        route_conditions=deps.route_conditions or route_condition_dossiers,
        report_knowledge=deps.report_knowledge or load_report_dossiers,
        validate_studies=deps.validate_studies,
        report_ranking=deps.report_ranking,
    )


@router.post("/api/messages")
def post_message(payload: MessageRequest, request: Request):
    _require_chat_open(request)
    return _conversation(_deps(request)).message(
        _consented(request),
        payload.message,
        set(payload.categories),
        payload.signals.to_signals(),
        payload.messageId,
    )


# The identification's own request releases the classifier (keep_alive 0); when it never reaches
# the model, the release is asked here, so the classification's keep-alive does not hold it.
@router.post("/api/condition")
def post_condition(request: Request):
    _require_chat_open(request)
    with classifier_model.request_scope(ask_before_load=False) as scope:
        result = _conversation(_deps(request)).condition(_consented(request), _revision(request))
    if not scope.used:
        classifier_model.release()
    return result


# A classification that needs the local classifier while Ollama does not hold it answers
# loadClassifierModel instead, so the chat can say why the message waits; after the chat's own load
# (X-Classifier-Model-Loaded) it goes on whatever the load did. The model leaves Ollama after the
# message's last call: here, when no condition identification follows.
@router.post("/api/classify")
def post_classify(request: Request):
    _require_chat_open(request)
    revision = _revision(request)
    if revision is None:
        raise ApplicationError("REVISION_REQUIRED", tr("errors.message_revision_required"), 422)
    ask = request.headers.get("x-classifier-model-loaded") != "1"
    with classifier_model.request_scope(ask_before_load=ask) as scope:
        result = _conversation(_deps(request)).classify(_consented(request), revision)
    if scope.used and not result.get("identifyCondition"):
        classifier_model.release()
    return result


# Before a condition identification, and when a classification asked for it: whether Ollama holds
# the classifier model. Without the host agent (native runs) Ollama loads it on the request itself.
# `busy`: its load would push a model in use out of VRAM (a running report's, vllm-embed,
# vllm-translate), so the chat waits.
@router.get("/api/classifier-model")
def get_classifier_model(request: Request):
    loaded = classifier_model.loaded() if loads_through_agent() else True
    return {"loaded": loaded, "busy": not loaded and _load_busy(request, on_cpu=False)}


@router.post("/api/classifier-model/load")
def post_classifier_model_load(request: Request):
    result = classifier_model.load()
    return {"loaded": result == "loaded", "busy": result == "busy"}


# The chat asks before a semantic search, so the user sees why the first question after an Ollama
# restart waits. Without the real index (tests, a fake retriever) there is no model to load. An
# Ollama that does not answer holds no model; the load below starts it when it can.
# `busy`: its load would push a model in use out of RAM (a running report's), so the chat waits.
@router.get("/api/embedding-model")
def get_embedding_model(request: Request):
    if not isinstance(_deps(request).retriever, Retriever):
        return {"loaded": True, "busy": False}
    try:
        loaded = published_query_model().is_loaded()
    except ApplicationError as exc:
        if exc.code != "SEMANTIC_MODEL_UNAVAILABLE" or _deps(request).model_runtime is None:
            raise
        loaded = False
    return {"loaded": loaded, "busy": not loaded and _load_busy(request, on_cpu=True)}


# The load goes through the host agent when the app has an orchestrator (backend.ai.ollama_loading):
# Colibri's model leaves first, a stopped Ollama is started, and the models in RAM leave.
@router.post("/api/embedding-model/load")
def post_embedding_model_load(request: Request):
    if isinstance(_deps(request).retriever, Retriever):
        try:
            published_query_model().load()
        except LocalModelBusy:
            return {"loaded": False, "busy": True}
    return {"loaded": True, "busy": False}


def _load_busy(request: Request, *, on_cpu: bool) -> bool:
    runtime = _deps(request).model_runtime
    return isinstance(runtime, VllmRuntime) and runtime.load_busy(on_cpu)


# The chat's window of loaded local models, for every visitor; the host's GPU temperature, RAM and
# VRAM only for the admin, whose flags (can*) also open the administration page. Native runs (no
# orchestrator) have no source to read; the reader caches one answer for every visitor for a few
# seconds.
@router.get("/api/local-models")
def get_local_models(request: Request):
    deps = _deps(request)
    owner = getattr(request.state, "owner_authorized", False)
    # canLearn shows the admin the multilevel learning card of the administration page.
    can_learn = owner and deps.learning is not None
    can_clear_cache = owner and deps.study_cache is not None
    can_load_chembl = owner and deps.chembl is not None
    # The users' access tab does not depend on the learning or on the local models.
    can_manage_access = owner and deps.access_codes is not None
    can_add_sources = owner and deps.ingestion is not None
    reader = deps.local_models
    if reader is None:
        return {
            "available": False,
            "partial": False,
            "models": [],
            "gpuTemperatureC": None,
            "ramUsedGb": None,
            "ramTotalGb": None,
            "vramUsedGb": None,
            "vramTotalGb": None,
            "canUnload": False,
            "canLearn": can_learn,
            "canClearCache": can_clear_cache,
            "canLoadChembl": can_load_chembl,
            "canManageAccess": can_manage_access,
            "canAddSources": can_add_sources,
        }
    state = reader()
    # The host's GPU temperature, RAM and VRAM are the admin's alone.
    host = (
        {}
        if owner
        else {
            "gpuTemperatureC": None,
            "ramUsedGb": None,
            "ramTotalGb": None,
            "vramUsedGb": None,
            "vramTotalGb": None,
        }
    )
    return {
        **state,
        **host,
        "canUnload": owner and isinstance(deps.model_runtime, VllmRuntime),
        "canLearn": can_learn,
        "canClearCache": can_clear_cache,
        "canLoadChembl": can_load_chembl,
        "canManageAccess": can_manage_access,
        "canAddSources": can_add_sources,
    }


# The admin unloads one model from the window, whatever uses it (a running report or index build
# then fails); everyone else gets 403. Answers the window's fresh state.
@router.post("/api/local-models/unload")
def post_local_model_unload(payload: LocalModelUnloadRequest, request: Request):
    deps = _deps(request)
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.local_model_unload_forbidden"), 403)
    runtime = deps.model_runtime
    if not isinstance(runtime, VllmRuntime) or deps.local_models is None:
        raise ApplicationError(
            "LLM_ORCHESTRATOR_UNAVAILABLE", tr("errors.llm_orchestrator_unavailable"), 503
        )
    known = {spec.vllm_service for spec in REPORT_MODELS.values() if spec.vllm_service}
    if payload.runtime == "vllm" and payload.id not in known | {"vllm-embed", "vllm-translate"}:
        raise ApplicationError("INVALID_REQUEST", tr("errors.request_invalid"), 422)
    runtime.unload_local_model(payload.runtime, payload.id)
    if isinstance(deps.local_models, LocalModels):
        deps.local_models.invalidate()
    return get_local_models(request)


# The multilevel learning card of the administration page (plan 2026-11-27, 5.4b): the admin alone sees the levels' state
# and starts or stops them (everyone else gets 403). The build runs on the host, never here.
def _learning(request: Request) -> ControlLearning:
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.learning_forbidden"), 403)
    learning = _deps(request).learning
    if learning is None:
        raise ApplicationError(
            "KNOWLEDGE_STATE_UNAVAILABLE", tr("errors.knowledge_state_unavailable"), 503
        )
    return learning


# The levels whose items have ancestors, and the levels the chat's knowledge panel pages (the
# substances and the microbes have their own endpoints). Another value answers INVALID_REQUEST,
# like any invalid parameter.
AncestorLevel = Literal["facts", "dossiers", "themes", "links"]
PanelLevel = Literal["index", "rankings", "safety", AncestorLevel, "dreams"]


# Every visitor with a chat reads every level (D11), outside the full scope only the items with a
# safe source. The pages carry the language and version of their chat message; a newer publication
# answers KNOWLEDGE_STALE.
def _knowledge_request(request: Request, language: str) -> SessionData:
    validate_language(language)
    _require_initialized(request)
    deps = _deps(request)
    deps.request_limiter.check((_client_ip(request), deps.settings.max_requests_per_minute))
    return _consented(request)


@router.get("/api/knowledge/items/{item_id}/sources")
def get_knowledge_sources(
    request: Request,
    item_id: int = Path(ge=1, le=9223372036854775807),
    language: Literal["ro", "en"] = Query(),
    offset: int = Query(default=0, ge=0, le=2147483647),
):
    session = _knowledge_request(request, language)
    with language_scope(language):
        page = knowledge_sources(item_id, offset=offset)
    return _excerpted(_deps(request), session, page)


@router.get("/api/knowledge/items/{item_id}/ancestors")
def get_knowledge_ancestors(
    request: Request,
    item_id: int = Path(ge=1, le=9223372036854775807),
    language: Literal["ro", "en"] = Query(),
    level: AncestorLevel | None = Query(default=None),
    offset: int = Query(default=0, ge=0, le=2147483647),
):
    _knowledge_request(request, language)
    with language_scope(language):
        return knowledge_ancestors(item_id, level=level, offset=offset)


@router.get("/api/knowledge/{level}")
def get_knowledge_level(
    request: Request,
    level: PanelLevel = Path(),
    language: Literal["ro", "en"] = Query(),
    version: str = Query(pattern=r"^[A-Za-z0-9_.:-]{1,128}$"),
    offset: int = Query(default=0, ge=0, le=2147483647),
    kind: KnowledgeKind | None = Query(default=None),
    subject: str | None = Query(default=None, pattern=r"^(herb|condition):\S.{0,239}$"),
    q: str | None = Query(default=None, min_length=1, max_length=200),
    relevance: Literal["normal", "low"] | None = Query(default=None),
    dossier: Literal["condition", "herb", "free"] | None = Query(default=None),
):
    session = _knowledge_request(request, language)
    with language_scope(language):
        page = knowledge_page(
            level,
            version,
            offset=offset,
            kind=kind,
            subject_key=subject,
            query=q.strip() or None if q else None,
            relevance=relevance,
            dossier_type=dossier,
        )
    return _excerpted(_deps(request), session, page)


# The pages of the microbes' panel (the microorganisms of the bioactive substances): the
# administrator's alone, from the run the chat message named; a newer publication answers
# KNOWLEDGE_STALE.
@router.get("/api/substance-microbes")
def get_substance_microbes(
    request: Request,
    version: str = Query(pattern=r"^[0-9]{1,18}$"),
    offset: int = Query(default=0, ge=0, le=2147483647),
    kind: Literal["bacterium", "fungus", "virus"] | None = Query(default=None),
    subject: str | None = Query(default=None, pattern=r"^(substance|microbe):\S.{0,239}$"),
    q: str | None = Query(default=None, min_length=1, max_length=200),
):
    _knowledge_request(request, "ro")
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.learning_forbidden"), 403)
    return substance_microbes_page(
        version, offset=offset, kind=kind, subject=subject, query=q.strip() or None if q else None
    )


# The pages of the substances' panel (the products' bioactive substances), for everyone;
# the activity filter works only in the full source scope. A newer publication answers
# KNOWLEDGE_STALE.
@router.get("/api/substances")
def get_substance_level(
    request: Request,
    language: Literal["ro", "en"] = Query(),
    version: str = Query(pattern=r"^[0-9]{1,18}$"),
    offset: int = Query(default=0, ge=0, le=2147483647),
    activity: Literal["antibacterial", "anti-inflammatory", "antiviral", "antifungal", "anticancer"]
    | None = Query(default=None),
    q: str | None = Query(default=None, min_length=1, max_length=200),
):
    _knowledge_request(request, language)
    with language_scope(language):
        return substance_level_page(
            version,
            offset=offset,
            activity=activity,
            query=q.strip() or None if q else None,
        )


@router.get("/api/learning")
def get_learning(request: Request):
    return _learning(request).state()


# The pool (the admin's list of levels to run, kept by the host agent): levels join it and leave it at
# any time; they run only while it is on.
@router.post("/api/learning/pool")
def post_learning_pool(payload: LearningPoolRequest, request: Request):
    return _learning(request).add(
        payload.levels,
        payload.include_lower,
        payload.confirm_removal,
        payload.sizes,
        payload.ranking,
        payload.studies,
    )


@router.post("/api/learning/pool/remove")
def post_learning_pool_remove(payload: LearningRemoveRequest, request: Request):
    return _learning(request).remove(payload.levels)


@router.post("/api/learning/pool/order")
def post_learning_pool_order(payload: LearningOrderRequest, request: Request):
    return _learning(request).reorder(payload.levels)


def _require_no_ingestion(request: Request) -> None:
    ingestion = _deps(request).ingestion
    if ingestion is not None and ingestion.in_progress():
        raise ApplicationError("INGESTION_RUNNING", tr("errors.ingestion_running"), 409)


@router.post("/api/learning/start")
def post_learning_start(request: Request):
    learning = _learning(request)
    _require_no_ingestion(request)
    return learning.start()


# The pool goes off and keeps its levels; the one at work stops with its progress saved.
@router.post("/api/learning/stop")
def post_learning_stop(request: Request):
    return _learning(request).stop()


class LearningShutdownRequest(BaseModel):
    shutdown: bool = Field(strict=True)


# The box may change at any time: it matters only when the pool ends by itself (its last level
# finished, or one failed), never at the admin's stop.
@router.post("/api/learning/shutdown")
def post_learning_shutdown(payload: LearningShutdownRequest, request: Request):
    return _learning(request).set_shutdown(payload.shutdown)


# The admin's "retry" in the card's question about the GPU memory of the links' KGE training.
@router.post("/api/learning/retry")
def post_learning_retry(request: Request):
    return _learning(request).retry()


# "Vizualizare graf" of the facts', the links' and the dreams' rows (plans 2026-12-22): the published
# graph of one of them, read only and the administrator's alone. It needs neither the pool nor the
# host agent.
def _require_graph_export(request: Request) -> None:
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.learning_forbidden"), 403)


@router.get("/api/learning/graph/subjects")
def get_learning_graph_subjects(
    request: Request,
    language: Literal["ro", "en"] = Query(),
    level: Literal["facts", "links", "dreams"] = Query(default="facts"),
):
    _require_graph_export(request)
    with language_scope(language):
        if level == "dreams":
            return dreams_graph_subjects(language)
        return links_graph_subjects(language) if level == "links" else graph_subjects(language)


# The whole graph, or a product's or a condition's node with what is around it, or one dream. `show`
# filters the links' graph by its pairs and the dreams' by the tribunal's verdict.
@router.get("/api/learning/graph")
def get_learning_graph(
    request: Request,
    subject: str | None = Query(default=None, pattern=r"^(herb|condition|dream):[0-9]{1,18}$"),
    level: Literal["facts", "links", "dreams"] = Query(default="facts"),
    show: Literal["all", "hypotheses", "connections", "plausible"] = Query(default="all"),
):
    _require_graph_export(request)
    # A filter belongs to one level, and one dream is a subject of the dreams only.
    kept = {"links": {"all", "hypotheses", "connections"}, "dreams": {"all", "plausible"}}
    if (show != "all" and show not in kept.get(level, set())) or (
        level != "dreams" and subject is not None and subject.startswith("dream:")
    ):
        raise ApplicationError("INVALID_REQUEST", tr("errors.request_invalid"), 422)
    if level == "dreams":
        return dreams_graph(subject, cast(DreamsShow, show))
    return links_graph(subject, cast(LinksShow, show)) if level == "links" else facts_graph(subject)


# "Toate articolele" of a pair line (plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md): the three
# sources are asked at the click for the pair's most relevant results with their titles, and nothing
# is stored. The administrator's alone, like the chat lines that link to it.
@router.get("/api/evidence/articles")
def get_evidence_articles(
    request: Request,
    language: Literal["ro", "en"] = Query(),
    kind: Literal["microorganism", "condition"] = Query(),
    id: int = Query(ge=1, le=9223372036854775807),
    substance: str = Query(min_length=1, max_length=240),
):
    _require_graph_export(request)
    with language_scope(language):
        return pair_articles(_deps(request).settings, kind, id, substance, language)


# The Europe PMC cache of the report's study check: the admin alone sees and invalidates it.
def _study_cache(request: Request) -> ManageStudyCache:
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.study_cache_forbidden"), 403)
    cache = _deps(request).study_cache
    if cache is None:
        raise ApplicationError("STUDY_CACHE_UNAVAILABLE", tr("errors.study_cache_unavailable"), 503)
    return cache


@router.get("/api/study-cache")
def get_study_cache(
    request: Request,
    language: Literal["ro", "en"] = Query(),
    source: StudySource = Query(),
):
    return _study_cache(request).state(language, source)


# Invalidates one source's cached studies for one condition, or for all without a conditionId; the
# other source's cache stays.
@router.post("/api/study-cache/clear")
def post_study_cache_clear(
    payload: StudyCacheClearRequest,
    request: Request,
    language: Literal["ro", "en"] = Query(),
    source: StudySource = Query(),
):
    cache = _study_cache(request)
    cache.clear(payload.conditionId, source)
    return cache.state(language, source)


# The indications of ChEMBL (plan 2026-12-22): what is stored, and the button that downloads them;
# the admin's alone.
def _chembl(request: Request) -> ManageChembl:
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.chembl_forbidden"), 403)
    chembl = _deps(request).chembl
    if chembl is None:
        raise ApplicationError("CHEMBL_UNAVAILABLE", tr("errors.chembl_unavailable"), 503)
    return chembl


@router.get("/api/admin/chembl")
def get_chembl(request: Request):
    return _chembl(request).state()


# Answers at once; the download goes on by itself.
@router.post("/api/admin/chembl/download")
def post_chembl_download(request: Request):
    return _chembl(request).start()


# The application's own messages for the admin (plan 2026-11-27, 8.3), in the interface language.
# Each is handed out once (the next request never repeats it); everyone else gets 403.
def _admin_notices(request: Request) -> PostgresAdminNotices:
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.admin_notices_forbidden"), 403)
    notices = _deps(request).admin_notices
    if notices is None:
        raise ApplicationError(
            "ADMIN_NOTICES_UNAVAILABLE", tr("errors.admin_notices_unavailable"), 503
        )
    return notices


@router.get("/api/admin/notices")
def get_admin_notices(request: Request, language: Literal["ro", "en"] = Query()):
    messages = []
    for notice in _admin_notices(request).take():
        try:
            text = render_notice(notice, language)
        except (KeyError, ValueError):
            logger.warning("admin_notice_not_rendered id=%s kind=%s", notice.notice_id, notice.kind)
            continue
        messages.append({"id": notice.notice_id, "text": text, "createdUtc": notice.created_utc})
    return {"notices": messages}


@router.post("/api/admin/notices/{notice_id}/read", status_code=204)
def post_admin_notice_read(request: Request, notice_id: int = Path(ge=1, le=9223372036854775807)):
    _admin_notices(request).mark_read(notice_id)
    return Response(status_code=204)


# The new sources (plan 2026-12-14): the admin alone, who sees the corpus folders and the batch. A
# change also needs the CSRF token of GET /api/owner.
def _ingestion(request: Request, *, change: bool = False) -> IngestionControl:
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.sources_forbidden"), 403)
    if change:
        _require_csrf(request)
    ingestion = _deps(request).ingestion
    if ingestion is None:
        raise ApplicationError("SOURCES_UNAVAILABLE", tr("errors.sources_unavailable"), 503)
    return ingestion


# The GPU is the learning's or a report's model's: the process is refused (decisions D10, M5). The
# host agent refuses it once more beside a learning, for two tabs that start at the same moment.
def _require_gpu_free(request: Request) -> None:
    learning = _deps(request).learning
    if learning is not None and learning.notice()["inProgress"]:
        raise ApplicationError(
            "INGESTION_LEARNING_RUNNING", tr("errors.ingestion_learning_running"), 409
        )
    if request.app.state.report_generation.busy:
        raise ApplicationError(
            "INGESTION_REPORT_RUNNING", tr("errors.ingestion_report_running"), 409
        )


class SourceFileRequest(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(min_length=1, max_length=MAX_SOURCE_NAME_CHARS)
    size: StrictInt = Field(ge=0)


class SourceRequest(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["pdf", "folder"]
    name: str = Field(min_length=1, max_length=MAX_SOURCE_NAME_CHARS)
    location: str = Field(min_length=1, max_length=4000)
    subfolder: str = Field(default="", max_length=MAX_SOURCE_NAME_CHARS)
    language: Literal["auto", "ro", "en"] = "auto"
    replace: bool = Field(default=False, strict=True)
    files: list[SourceFileRequest] = Field(min_length=1, max_length=MAX_FILES)


class SourceBatchRequest(BaseModel):
    model_config = {"extra": "forbid"}

    sources: list[SourceRequest] = Field(min_length=1, max_length=MAX_SOURCES)


# None takes the whole batch: every source not published yet.
class SourceRetryRequest(BaseModel):
    model_config = {"extra": "forbid"}

    source: StrictInt | None = Field(default=None, ge=0, le=MAX_SOURCE_INDEX)


# The sources whose upload the browser has finished.
class SourceStartRequest(BaseModel):
    model_config = {"extra": "forbid"}

    sources: list[StrictInt] = Field(min_length=1, max_length=MAX_SOURCES)


# `places` adds the folders and files of documents/ro, which the sources card reads once, when it opens.
@router.get("/api/admin/sources")
def get_sources(request: Request, places: bool = Query(default=False)):
    return _ingestion(request).state(places=places)


def _new_sources(payload: SourceBatchRequest) -> list[NewSource]:
    return [
        NewSource(
            item.kind,
            item.name,
            item.location,
            item.subfolder,
            item.language,
            item.replace,
            tuple(NewFile(file.name, file.size) for file in item.files),
        )
        for item in payload.sources
    ]


@router.post("/api/admin/sources/batches")
def post_source_batch(payload: SourceBatchRequest, request: Request):
    return _ingestion(request, change=True).create(_new_sources(payload))


# More sources for a batch that exists, also while it is processed.
@router.post("/api/admin/sources/batches/{batch_id}/sources")
def post_batch_sources(batch_id: str, payload: SourceBatchRequest, request: Request):
    return _ingestion(request, change=True).add(batch_id, _new_sources(payload))


@router.put("/api/admin/sources/batches/{batch_id}/sources/{source}/files/{number}")
async def put_source_piece(
    request: Request,
    batch_id: str,
    source: int = Path(ge=0, le=MAX_SOURCE_INDEX),
    number: int = Path(ge=0, lt=MAX_FILES),
    offset: int = Query(ge=0),
):
    control = _ingestion(request, change=True)
    try:
        received = await control.receive(batch_id, source, number, offset, request.stream())
    except ClientDisconnect:
        # The browser sends the piece again from the same offset.
        return Response(status_code=400)
    return {"received": received}


@router.post("/api/admin/sources/batches/{batch_id}/start")
def post_source_start(batch_id: str, payload: SourceStartRequest, request: Request):
    control = _ingestion(request, change=True)
    _require_gpu_free(request)
    return control.process(batch_id, payload.sources)


@router.post("/api/admin/sources/batches/{batch_id}/retry")
def post_source_retry(batch_id: str, payload: SourceRetryRequest, request: Request):
    control = _ingestion(request, change=True)
    _require_gpu_free(request)
    return control.start(batch_id, payload.source)


@router.post("/api/admin/sources/batches/{batch_id}/stop")
def post_source_stop(batch_id: str, request: Request):
    return _ingestion(request, change=True).stop(batch_id)


class SourceShutdownRequest(BaseModel):
    model_config = {"extra": "forbid"}

    shutdown: bool = Field(strict=True)


# The computer itself is shut down by the host process, when everything is finished.
@router.post("/api/admin/sources/batches/{batch_id}/shutdown")
def post_source_shutdown(batch_id: str, payload: SourceShutdownRequest, request: Request):
    return _ingestion(request, change=True).set_shutdown(batch_id, payload.shutdown)


@router.delete("/api/admin/sources/batches/{batch_id}")
def delete_source_batch(
    batch_id: str,
    request: Request,
    source: int | None = Query(default=None, ge=0, le=MAX_SOURCE_INDEX),
):
    return _ingestion(request, change=True).discard(batch_id, source)


# The text the admin copies for an AI agent (plan 5.6): long, so it is read only when asked for.
@router.get("/api/admin/sources/batches/{batch_id}/errors")
def get_source_errors(batch_id: str, request: Request):
    return {"text": _ingestion(request).errors(batch_id)}


# The named users and their access codes (plan 2026-12-13, D1): the admin alone. Every change also
# needs the CSRF token of GET /api/owner and answers the fresh list.
def _access_users(request: Request, *, change: bool = False) -> AccessCodes:
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", tr("errors.access_forbidden"), 403)
    if change:
        _require_csrf(request)
    codes = _deps(request).access_codes
    if codes is None:
        raise ApplicationError("ACCESS_UNAVAILABLE", tr("errors.access_unavailable"), 503)
    return codes


class AccessPeriodRequest(BaseModel):
    model_config = {"extra": "forbid"}

    period: Period


class AccessUserRequest(AccessPeriodRequest):
    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS)


def _access_list(codes: AccessCodes) -> dict[str, list[AccessUser]]:
    return {"users": codes.users()}


@router.get("/api/admin/access-users")
def get_access_users(request: Request):
    return _access_list(_access_users(request))


@router.post("/api/admin/access-users")
def post_access_user(payload: AccessUserRequest, request: Request):
    codes = _access_users(request, change=True)
    codes.add(payload.name, payload.period)
    return _access_list(codes)


@router.post("/api/admin/access-users/{user_id}/revoke")
def post_access_user_revoke(request: Request, user_id: int = Path(ge=1, le=9223372036854775807)):
    codes = _access_users(request, change=True)
    codes.revoke(user_id)
    return _access_list(codes)


@router.post("/api/admin/access-users/{user_id}/renew")
def post_access_user_renew(
    payload: AccessPeriodRequest,
    request: Request,
    user_id: int = Path(ge=1, le=9223372036854775807),
):
    codes = _access_users(request, change=True)
    codes.renew(user_id, payload.period)
    return _access_list(codes)


@router.delete("/api/admin/access-users/{user_id}")
def delete_access_user(request: Request, user_id: int = Path(ge=1, le=9223372036854775807)):
    codes = _access_users(request, change=True)
    codes.delete(user_id)
    return _access_list(codes)


@router.post("/api/search")
def post_search(request: Request):
    _require_chat_open(request)
    deps = _deps(request)
    session = _consented(request)
    if isinstance(deps.retriever, Retriever):
        with index_reader():
            return _conversation(deps).search(session, _revision(request))
    return _conversation(deps).search(session, _revision(request))


def _generate_report(
    deps: Dependencies,
    session: SessionData,
    search_id: str,
    min_score: int = 0,
    model: ReportModel | None = None,
    effort: ReportEffort = DEFAULT_REPORT_EFFORT,
    batch_max_chars: int | None = None,
    batch_workers: int | None = None,
    max_output_tokens: int | None = None,
    thinking_tokens: int | None = None,
) -> OperationResult:
    # Trusted Python-only entry point; HTTP admission supplies its verified session role.
    model = _select_report_model(deps.settings, model, owner_authorized=True)
    _check_report_limits(
        deps.settings, model, batch_max_chars, max_output_tokens, batch_workers, thinking_tokens
    )
    ai = deps.report_clients[model] if deps.report_clients is not None else deps.ai
    return _conversation(
        deps,
        ai,
        model_choice=model,
        effort=_effective_effort(model, effort),
        batch_max_chars=batch_max_chars,
        batch_workers=batch_workers,
        max_output_tokens=max_output_tokens,
        thinking_tokens=thinking_tokens,
    ).generate(session, search_id, min_score)


# Models without an effort control record and send nothing, whatever the client asked.
def _effective_effort(model: ReportModel, effort: ReportEffort) -> ReportEffort | None:
    return effort if model in EFFORT_MODELS else None


# The admin's typed limits must leave a usable input: at least MIN_REPORT_INPUT_CHARS fragment
# characters per batch, and MIN_REPORT_INPUT_TOKENS of the model's context after the requested
# output and thinking. Defaults fill whatever was not typed.
def _check_report_limits(
    settings: Settings,
    model: ReportModel,
    batch_max_chars: int | None,
    max_output_tokens: int | None,
    batch_workers: int | None = None,
    thinking_tokens: int | None = None,
) -> None:
    if batch_max_chars is None and max_output_tokens is None and thinking_tokens is None:
        return
    if batch_max_chars is not None and batch_max_chars < MIN_REPORT_INPUT_CHARS:
        raise ApplicationError(
            "INPUT_CHARS_TOO_SMALL",
            tr("errors.input_chars_too_small", minimum=MIN_REPORT_INPUT_CHARS),
            422,
        )
    context = request_context_tokens(
        model,
        settings.report_generation_context_tokens[model],
        default_batch_workers(model, settings.report_batch_workers)
        if batch_workers is None
        else batch_workers,
    )
    if max_output_tokens is not None and max_output_tokens >= context:
        raise ApplicationError(
            "OUTPUT_TOKENS_TOO_LARGE",
            tr("errors.output_tokens_too_large", limit=context),
            422,
        )
    thinking_limit = context // REPORT_THINKING_CONTEXT_DIVISOR
    if thinking_tokens is not None and thinking_tokens > thinking_limit:
        raise ApplicationError(
            "THINKING_TOKENS_TOO_LARGE",
            tr("errors.thinking_tokens_too_large", limit=thinking_limit),
            422,
        )
    output = max_output_tokens or default_max_output_tokens(settings, model)
    room = context - output - (thinking_tokens or 0)
    if room < MIN_REPORT_INPUT_TOKENS:
        raise ApplicationError(
            "INPUT_TOKENS_NO_ROOM",
            tr(
                "errors.input_tokens_no_room",
                tokens=max(room, 0),
                minimum=MIN_REPORT_INPUT_TOKENS,
            ),
            422,
        )


def _available_report_models(
    owner_authorized: bool, configured: tuple[ReportModel, ...] = DEFAULT_REPORT_MODELS
) -> list[ReportModel]:
    return list(configured) if owner_authorized else []


def _select_report_model(
    settings: Settings, model: ReportModel | None, *, owner_authorized: bool
) -> ReportModel:
    if model is None:
        model = settings.report_generation_model
    if model not in settings.report_generation_models:
        raise ApplicationError(
            "MODEL_NOT_CONFIGURED",
            tr("errors.model_not_configured"),
            422,
        )
    if not owner_authorized:
        raise ApplicationError("MODEL_FORBIDDEN", owner_only_message(), 403)
    return model


@router.get("/api/report-models")
def report_models(request: Request):
    configured = _deps(request).settings.report_generation_models
    settings = _deps(request).settings
    owner = getattr(request.state, "owner_authorized", False)
    allowed = _available_report_models(owner, configured)
    response: dict[str, Any] = {
        "models": list(configured),
        "defaultModel": configured[0],
        "allowedModels": allowed,
        "effortModels": [model for model in configured if model in EFFORT_MODELS],
        # Model facts for the panel: the context window shown under the model, and the
        # effort each model starts with.
        "contextTokens": {
            model: settings.report_generation_context_tokens[model] for model in configured
        },
        # What one request may use while batches run in parallel; the whole context for 0 or 1.
        "parallelContextTokens": {
            model: parallel_context_tokens(model, settings.report_generation_context_tokens[model])
            for model in configured
        },
        "defaultEfforts": {
            model: settings.report_generation_default_effort[model] for model in configured
        },
    }
    # The generation limits and their defaults are the admin's alone.
    if owner:
        response["batchMaxChars"] = {
            model: settings.report_generation_batch_max_chars[model] for model in configured
        }
        # Only the models with their own starting count are listed; the panel starts the others at 0.
        response["batchWorkers"] = {
            "max": MAX_REPORT_BATCH_WORKERS,
            "defaults": {
                model: default_batch_workers(model, 0)
                for model in configured
                if REPORT_MODELS[model].provider == "vllm"
                or REPORT_MODELS[model].batch_workers is not None
            },
        }
        response["maxOutputTokens"] = {
            model: default_max_output_tokens(settings, model) for model in configured
        }
        # The configured thinking budget ("thinking" in REPORT_GENERATION_BATCH_MAX_TOKENS_BY_MODEL).
        response["thinkingTokens"] = {
            model: settings.report_generation_thinking_tokens[model] for model in configured
        }
        response["tokenBounds"] = {
            "minInputChars": MIN_REPORT_INPUT_CHARS,
            "maxChars": MAX_REPORT_CHARS,
            "minInput": MIN_REPORT_INPUT_TOKENS,
            "max": MAX_REPORT_TOKENS,
            "lowOutput": LOW_REPORT_OUTPUT_TOKENS,
            "thinkingContextDivisor": REPORT_THINKING_CONTEXT_DIVISOR,
        }
        service = getattr(request.app.state, "report_generation", None)
        last_report = service.last_report if service is not None else None
        response["lastReportModel"] = last_report.as_dict() if last_report else None
    return response


@router.get("/api/report-duration-estimate", response_model=ReportDurationEstimateResponse)
def report_duration_estimate(
    request: Request,
    model: ReportModel,
    characters: int = Query(..., ge=0, le=MAX_BIGINT),
    effort: ReportEffort | None = None,
):
    deps = _deps(request)
    if model not in deps.settings.report_generation_models:
        raise ApplicationError(
            "MODEL_NOT_CONFIGURED",
            tr("errors.model_not_configured"),
            422,
        )
    deps.request_limiter.check(
        (f"report-estimate:{_client_ip(request)}", deps.settings.max_requests_per_minute)
    )
    if deps.estimate_report_duration is None:
        raise ApplicationError(
            "REPORT_ESTIMATE_UNAVAILABLE",
            tr("errors.estimate_unavailable"),
            503,
        )
    try:
        estimate = deps.estimate_report_duration(
            model, characters, _effective_effort(model, effort) if effort else None
        )
    except Exception as exc:
        logger.warning("report_duration_estimate_unavailable type=%s", type(exc).__name__)
        raise ApplicationError(
            "REPORT_ESTIMATE_UNAVAILABLE",
            tr("errors.estimate_unavailable"),
            503,
        ) from None
    return ReportDurationEstimateResponse(
        model=model,
        effort=_effective_effort(model, effort) if effort else None,
        characters=characters,
        estimatedSeconds=estimate.estimated_seconds,
        sampleCount=estimate.sample_count,
    )


@router.get("/api/report-output-recommendation", response_model=ReportOutputRecommendationResponse)
def report_output_recommendation(
    request: Request, model: ReportModel, effort: ReportEffort | None = None
):
    deps = _deps(request)
    if model not in deps.settings.report_generation_models:
        raise ApplicationError(
            "MODEL_NOT_CONFIGURED",
            tr("errors.model_not_configured"),
            422,
        )
    deps.request_limiter.check(
        (f"report-estimate:{_client_ip(request)}", deps.settings.max_requests_per_minute)
    )
    if deps.recommend_report_output is None:
        raise ApplicationError(
            "REPORT_ESTIMATE_UNAVAILABLE",
            tr("errors.estimate_unavailable"),
            503,
        )
    effective = _effective_effort(model, effort) if effort else None
    try:
        recommendation = deps.recommend_report_output(model, effective)
    except Exception as exc:
        logger.warning("report_output_recommendation_unavailable type=%s", type(exc).__name__)
        raise ApplicationError(
            "REPORT_ESTIMATE_UNAVAILABLE",
            tr("errors.estimate_unavailable"),
            503,
        ) from None
    return ReportOutputRecommendationResponse(
        model=model,
        effort=effective,
        recommendedTokens=recommendation.tokens,
        sampleCount=recommendation.sample_count,
    )


# The batch count generate() would produce for the chosen options, from the same partitioning.
@router.get("/api/searches/{search_id}/report-batches", response_model=ReportBatchEstimateResponse)
def report_batches_estimate(
    search_id: str,
    request: Request,
    model: ReportModel,
    minScore: int = Query(default=0, ge=0, le=100),
    effort: ReportEffort = DEFAULT_REPORT_EFFORT,
    batchMaxChars: int | None = Query(default=None, ge=1, le=MAX_REPORT_CHARS),
    maxOutputTokens: int | None = Query(default=None, ge=1, le=MAX_REPORT_TOKENS),
    batchWorkers: int | None = Query(default=None, ge=0, le=MAX_REPORT_BATCH_WORKERS),
    thinkingTokens: int | None = Query(default=None, ge=1, le=MAX_REPORT_TOKENS),
):
    deps = _deps(request)
    session = _consented(request)
    if model not in deps.settings.report_generation_models:
        raise ApplicationError("MODEL_NOT_CONFIGURED", tr("errors.model_not_configured"), 422)
    _check_report_limits(
        deps.settings, model, batchMaxChars, maxOutputTokens, batchWorkers, thinkingTokens
    )
    deps.request_limiter.check(
        (f"report-batches:{_client_ip(request)}", deps.settings.max_requests_per_minute)
    )
    with session.lock:
        search = session.searches.get(search_id)
        if search is None:
            raise ApplicationError("SEARCH_UNAVAILABLE", tr("errors.search_evidence_missing"))
        profile, evidence = search.profile, evidence_above(search.evidence, minScore)
    ai = deps.report_clients[model] if deps.report_clients is not None else deps.ai
    # The batches carry the dossiers of the report's conditions too, as generate() sends them.
    knowledge = (deps.report_knowledge or load_report_dossiers)(profile) if evidence else ""
    with report_knowledge_scope(knowledge):
        plan = ai.plan_report_batches(
            profile,
            evidence,
            _effective_effort(model, effort),
            batchMaxChars,
            maxOutputTokens,
            batchWorkers,
            thinkingTokens,
        )
    return ReportBatchEstimateResponse(
        searchId=search_id,
        batches=plan.batches,
        oversizedBatches=plan.oversized,
        inputChars=plan.input_chars,
    )


@router.post(
    "/api/searches/{search_id}/generate",
    status_code=202,
    response_model=GenerateResponse,
)
def generate(search_id: str, request: Request, payload: GenerateRequest | None = None):
    _require_chat_open(request)
    deps = _deps(request)
    session = _consented(request)
    options = payload or GenerateRequest()
    model = _select_report_model(
        deps.settings,
        options.model,
        owner_authorized=getattr(request.state, "owner_authorized", False),
    )
    _check_report_limits(
        deps.settings,
        model,
        options.batchMaxChars,
        options.maxOutputTokens,
        options.batchWorkers,
        options.thinkingTokens,
    )
    ai = deps.report_clients[model] if deps.report_clients is not None else deps.ai
    effort = _effective_effort(model, options.effort)
    service: ReportGenerationService = request.app.state.report_generation
    result = service.start(
        _conversation(
            deps,
            ai,
            model_choice=model,
            effort=effort,
            batch_max_chars=options.batchMaxChars,
            batch_workers=options.batchWorkers,
            max_output_tokens=options.maxOutputTokens,
            thinking_tokens=options.thinkingTokens,
        ),
        session,
        search_id,
        options.minScore,
        options.requestId,
        model,
        effort,
        options.batchMaxChars,
        options.batchWorkers,
        options.maxOutputTokens,
        options.thinkingTokens,
    )
    return JSONResponse(
        result,
        status_code=202,
        headers={
            "Location": f"{deps.settings.public_root_path}/api/report-generations/{result['jobId']}",
            "Cache-Control": "no-store",
        },
    )


def _generation_status(request: Request, job_id: str, *, cancel: bool = False):
    deps = _deps(request)
    session = _consented(request)
    deps.request_limiter.check(
        (f"poll:{session.lifetime_id}", 120), (f"poll-ip:{_client_ip(request)}", 240)
    )
    if not getattr(request.state, "owner_authorized", False):
        raise ApplicationError("MODEL_FORBIDDEN", owner_only_message(), 403)
    return request.app.state.report_generation.generation(session, job_id, cancel=cancel)


@router.get("/api/report-generations/{job_id}", response_model=GenerateResponse)
def generation_status(job_id: str, request: Request):
    return _generation_status(request, job_id)


@router.post("/api/report-generations/{job_id}/cancel", response_model=GenerateResponse)
def cancel_generation(job_id: str, request: Request):
    return _generation_status(request, job_id, cancel=True)


# Ends only the study check of a report that is already written; the PDF is still made.
@router.post("/api/report-generations/{job_id}/skip-studies", response_model=GenerateResponse)
def skip_studies(job_id: str, request: Request):
    _generation_status(request, job_id)
    return request.app.state.report_generation.skip_studies(_current(request), job_id)


# The answer to the memory test a Colibri job waits on; "Renunta" is the cancel route above.
@router.post("/api/report-generations/{job_id}/resource-decision", response_model=GenerateResponse)
def resource_decision(job_id: str, payload: ResourceDecisionPayload, request: Request):
    _generation_status(request, job_id)
    return request.app.state.report_generation.resource_decision(
        _current(request), job_id, payload.decision
    )


@router.post("/api/session/end")
def end_session(request: Request):
    cookie, tab = _identity(request)
    return _conversation(_deps(request)).close(cookie, tab)


@router.post("/api/session/unload", status_code=204)
def unload_session(request: Request):
    try:
        cookie, tab = _identity(request)
        _deps(request).store.close_page(cookie, tab, request.headers.get("x-page-id"))
    except HTTPException:
        pass
    return Response(status_code=204)


def _cookie(
    response: Response,
    name: str,
    value: str,
    settings: Settings,
    *,
    max_age: int | None = None,
):
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path=settings.public_root_path or "/",
    )


def _origin_allowed(request: Request, *, required: bool = False) -> bool:
    origin = request.headers.get("origin")
    if not origin and required:
        source = request.headers.get("referer")
        if not source:
            return False
    elif not origin:
        return True
    else:
        source = origin
    # TLS may terminate at ngrok before an HTTP hop through Caddy. The public
    # origin is an operator setting, never inferred from client proxy headers.
    configured = _deps(request).settings.public_origin
    try:
        parsed = urlparse(source)
        expected = urlparse(configured or str(request.url))
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.hostname)
            and parsed.scheme == expected.scheme
            and parsed.hostname == expected.hostname
            and (
                parsed.port
                if parsed.port is not None
                else (443 if parsed.scheme == "https" else 80)
            )
            == (
                expected.port
                if expected.port is not None
                else (443 if expected.scheme == "https" else 80)
            )
            and not parsed.username
            and not parsed.password
            and (not origin or not (parsed.path or parsed.query or parsed.fragment))
        )
    except ValueError:
        return False


def _csrf_token(deps: Dependencies) -> str:
    payload = secrets.token_urlsafe(32)
    return (
        payload
        + "."
        + hmac.new(deps.csrf_secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
    )


def _require_csrf(request: Request):
    supplied = request.headers.get("x-csrf-token", "")
    cookie = request.cookies.get(CSRF_COOKIE, "")
    match = re.fullmatch(r"([A-Za-z0-9_-]{43})\.([0-9a-f]{64})", supplied)
    if (
        not _origin_allowed(request, required=True)
        or not match
        or not hmac.compare_digest(supplied.encode(), cookie.encode())
    ):
        raise ApplicationError("CSRF_FAILED", tr("errors.authorization_invalid"), 403)
    expected = hmac.new(
        _deps(request).csrf_secret, match[1].encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(match[2], expected):
        raise ApplicationError("CSRF_FAILED", tr("errors.authorization_invalid"), 403)


@router.get("/api/owner")
def owner_status(request: Request):
    if request.headers.get("sec-fetch-site") == "cross-site" or not _origin_allowed(request):
        raise ApplicationError("ORIGIN_FORBIDDEN", tr("errors.origin_forbidden"), 403)
    deps = _deps(request)
    token = _csrf_token(deps)
    response = JSONResponse(
        {
            "authorized": getattr(request.state, "owner_authorized", False),
            "csrfToken": token,
        }
    )
    _cookie(response, CSRF_COOKIE, token, deps.settings)
    return response


def _owner_tokens(request: Request) -> list[str]:
    # A legacy Path=/ cookie can coexist with the current scoped cookie. The
    # framework's cookie dict keeps only the last value, losing the valid token.
    tokens = []
    for header in request.headers.getlist("cookie"):
        for part in header.split(";"):
            cookie = SimpleCookie()
            try:
                cookie.load(part.strip())
            except CookieError:
                continue
            if OWNER_COOKIE in cookie:
                token = cookie[OWNER_COOKIE].value
                if token and token not in tokens:
                    tokens.append(token)
    return tokens


def _delete_legacy_owner_cookie(response: Response, settings: Settings):
    if settings.public_root_path:
        response.delete_cookie(
            OWNER_COOKIE,
            path="/",
            httponly=True,
            secure=settings.cookie_secure,
            samesite="strict",
        )


def _authorize_owner(request: Request, key: str) -> str:
    deps = _deps(request)
    token = deps.owner_auth.login(key)
    for previous in _owner_tokens(request):
        deps.owner_auth.logout(previous)
    return token


# Until when the visitor's access code is valid, None without a valid one. Read from the database
# on every request; a database that does not answer refuses (ACCESS_UNAVAILABLE).
def _access_until(request: Request) -> datetime | None:
    codes = _deps(request).access_codes
    code = request.cookies.get(ACCESS_COOKIE, "")
    return codes.valid_until(code) if codes is not None and code else None


class AccessRequest(BaseModel):
    code: str = Field(min_length=1, max_length=128, repr=False)


@router.get("/api/access")
def access_status(request: Request):
    if getattr(request.state, "owner_authorized", False):
        return {"granted": True, "expiresAt": None}
    until = _access_until(request)
    return {"granted": until is not None, "expiresAt": until.isoformat() if until else None}


# The code of the consent screen, kept in a cookie no script can read until the code expires. The
# same answer for every refused code, and the same one the closed routes give.
@router.post("/api/access")
def enter_access(payload: AccessRequest, request: Request):
    if not _origin_allowed(request, required=True):
        raise ApplicationError("ORIGIN_FORBIDDEN", tr("errors.origin_forbidden"), 403)
    deps = _deps(request)
    deps.login_limiter.check(
        (f"access:{_client_ip(request)}", deps.settings.owner_login_per_minute),
        ("access", ACCESS_ATTEMPTS_PER_MINUTE),
    )
    until = deps.access_codes.valid_until(payload.code) if deps.access_codes else None
    if until is None:
        raise access_required()
    response = JSONResponse({"granted": True, "expiresAt": until.isoformat()})
    _cookie(
        response,
        ACCESS_COOKIE,
        canonical(payload.code) or "",
        deps.settings,
        max_age=max(int((until - datetime.now(timezone.utc)).total_seconds()), 0),
    )
    return response


# "Delete my data" also removes the code from this browser; it stays valid elsewhere until it
# expires or is revoked. Only the server can remove a cookie no script can read.
@router.delete("/api/access", status_code=204)
def leave_access(request: Request):
    if not _origin_allowed(request, required=True):
        raise ApplicationError("ORIGIN_FORBIDDEN", tr("errors.origin_forbidden"), 403)
    settings = _deps(request).settings
    response = Response(status_code=204)
    response.delete_cookie(
        ACCESS_COOKIE,
        path=settings.public_root_path or "/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
    )
    return response


@router.get("/owner")
def owner_link(request: Request, key: str = ""):
    if request.headers.get("sec-fetch-site") == "cross-site" or not _origin_allowed(request):
        raise ApplicationError("ORIGIN_FORBIDDEN", tr("errors.origin_forbidden"), 403)
    deps = _deps(request)
    if not key:
        nonce = secrets.token_urlsafe(24)
        return HTMLResponse(
            owner_page(deps.settings.public_root_path, nonce),
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": f"default-src 'none'; script-src 'nonce-{nonce}'; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
            },
        )
    if len(key) > 4096:
        raise HTTPException(404)
    try:
        token = _authorize_owner(request, key)
    except ApplicationError as exc:
        if exc.code == "OWNER_LOGIN_FAILED":
            raise HTTPException(404) from None
        raise
    response = RedirectResponse(deps.settings.public_root_path + "/", status_code=303)
    _delete_legacy_owner_cookie(response, deps.settings)
    _cookie(response, OWNER_COOKIE, token, deps.settings, max_age=OWNER_COOKIE_MAX_AGE)
    return response


class OwnerLoginRequest(BaseModel):
    key: str = Field(min_length=1, max_length=4096, repr=False)


@router.post("/api/owner/login")
def owner_login(payload: OwnerLoginRequest, request: Request):
    deps = _deps(request)
    _require_csrf(request)
    token = _authorize_owner(request, payload.key)
    response = JSONResponse({"authorized": True})
    _delete_legacy_owner_cookie(response, deps.settings)
    _cookie(response, OWNER_COOKIE, token, deps.settings, max_age=OWNER_COOKIE_MAX_AGE)
    return response


@router.post("/api/owner/logout")
def owner_logout(request: Request):
    _require_csrf(request)
    deps = _deps(request)
    for token in _owner_tokens(request):
        deps.owner_auth.logout(token)
    request.state.owner_authorized = False
    response = JSONResponse({"authorized": False})
    _delete_legacy_owner_cookie(response, deps.settings)
    response.delete_cookie(
        OWNER_COOKIE,
        path=deps.settings.public_root_path or "/",
        httponly=True,
        secure=deps.settings.cookie_secure,
        samesite="strict",
    )
    return response


def create_app(config: Settings | None = None, dependencies: Dependencies | None = None) -> FastAPI:
    """Side-effect-free factory; runtime resources belong to lifespan."""

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        owned = dependencies is None
        cleanup_task = None
        warm_task = None
        runtime = dependencies
        session_store = auth = classifier = None
        report_clients: dict[ReportModel, AIProtocol] = {}
        try:
            for language in LANGUAGES:
                catalog(language)
            if owned:
                application.state.startup_status = {
                    "status": "initializing",
                    "message": tr("errors.startup_initializing"),
                }
            if owned:
                cfg = config or Settings.from_env(dotenv=True)
                configure_settings(cfg)
                logging.basicConfig(
                    level=getattr(logging, cfg.log_level, logging.INFO),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s",
                )
                access_logger = logging.getLogger("uvicorn.access")
                if not any(isinstance(f, AccessLogFilter) for f in access_logger.filters):
                    access_logger.addFilter(AccessLogFilter())
                session_store = SessionStore(
                    cfg.temp_dir, cfg.session_idle_seconds, cfg.session_max_seconds, cfg
                )
                report_clients = create_report_clients(cfg)
                ai = report_clients[cfg.report_generation_model]
                classifier = MessageClassifier(cfg, herb_catalog=load_herbs)
                auth = OwnerAuth(cfg.owner_key, PostgresOwnerSessionRepository(cfg.database_url))
                retriever = await asyncio.to_thread(Retriever, cfg.documents_dir)
                metrics_repository = PostgresReportMetricsRepository(get_pool)
                # Empty for native runs, where the operator starts any vLLM server by hand;
                # the Colibri and llama.cpp models also need the orchestrator, which relays to the
                # host agent.
                model_runtime = VllmRuntime(cfg) if cfg.llm_orchestrator_url else None
                ingestion = (
                    IngestionControl(cfg.ingest_dir, model_runtime) if model_runtime else None
                )
                runtime = Dependencies(
                    cfg,
                    session_store,
                    retriever,
                    ai,
                    auth,
                    RateLimiter(),
                    RateLimiter(),
                    secrets.token_bytes(32),
                    classify=classifier,
                    report_clients=report_clients,
                    record_report_metrics=metrics_repository,
                    estimate_report_duration=metrics_repository.estimate_duration,
                    recommend_report_output=metrics_repository.recommend_output_tokens,
                    record_report_batch_usage=metrics_repository.record_batch_usage,
                    recommend_report_thinking=metrics_repository.recommend_thinking_tokens,
                    model_runtime=model_runtime,
                    local_models=LocalModels(cfg) if cfg.llm_orchestrator_url else None,
                    admin_notices=PostgresAdminNotices(get_pool),
                    consent_records=PostgresConsentRecords(get_pool),
                    validate_studies=StudyValidator(cfg)
                    if cfg.europe_pmc_enabled
                    or cfg.ncbi_api_key
                    or cfg.clinicaltrials_enabled
                    or cfg.ema_enabled
                    else None,
                    report_ranking=load_report_ranking,
                    study_cache=PostgresStudyCache(get_pool),
                    chembl=ChemblDownload(cfg.database_url, get_pool),
                    access_codes=AccessCodes(
                        cfg.owner_key, PostgresAccessUserRepository(cfg.database_url)
                    ),
                    learning=LearningControl(
                        cfg,
                        PostgresLearningSnapshot(get_pool, knowledge_models(cfg)),
                        model_runtime,
                        GenerationMeter(cfg.vllm_api_base),
                        EmbedMeter(_embed_base(cfg)),
                        PendingSources(
                            model_runtime.corpus,
                            PostgresIndexedSources(get_pool),
                            ingestion.in_progress,
                        )
                        if model_runtime and ingestion
                        else None,
                    ),
                    ingestion=ingestion,
                )
                application.state.dependencies = runtime
                # Every local Ollama model the app uses is then loaded by the host agent.
                if isinstance(runtime.model_runtime, VllmRuntime):
                    use_loader(
                        runtime.model_runtime.load_ollama_model,
                        runtime.model_runtime.release_ollama_model,
                    )
                application.root_path = cfg.public_root_path
                application.mount(
                    "/",
                    TextStaticFiles(
                        directory=str(cfg.frontend_dist_dir), html=True, check_dir=False
                    ),
                    name="frontend",
                )

                async def warm_search():
                    started = time.perf_counter()
                    logger.info("warm_up_started stage=search")
                    # The session response carries the document count from this snapshot.
                    try:
                        await asyncio.to_thread(_warm_categories, retriever)
                    except Exception as exc:
                        logger.warning(
                            "warm_up_failed stage=categories type=%s", type(exc).__name__
                        )
                    # A failure (the database not ready right after a restart, for one) is retried
                    # with growing pauses, so the notice goes away by itself once the search works.
                    for pause in (0, *SEARCH_WARM_UP_RETRY_SECONDS):
                        await asyncio.sleep(pause)
                        try:
                            await asyncio.to_thread(warm_up_search)
                        except Exception as exc:
                            logger.warning(
                                "warm_up_failed stage=search type=%s code=%s",
                                type(exc).__name__,
                                getattr(exc, "code", None),
                            )
                            application.state.startup_status = {
                                "status": "degraded",
                                "message": tr("errors.warmup_degraded"),
                            }
                        else:
                            application.state.startup_status = {"status": "ready", "message": None}
                            break
                    logger.info(
                        "warm_up_finished stage=search duration_ms=%s",
                        round((time.perf_counter() - started) * 1000),
                    )
                    # After readiness is published: name dictionaries and ranking verification
                    # only speed up the first herb ranking, so they must not delay startup.
                    herb_started = time.perf_counter()
                    try:
                        await asyncio.to_thread(warm_up_herbs, cfg)
                    except Exception as exc:
                        logger.warning("warm_up_failed stage=herbs type=%s", type(exc).__name__)
                    else:
                        logger.info(
                            "warm_up_finished stage=herbs duration_ms=%s",
                            round((time.perf_counter() - herb_started) * 1000),
                        )

                warm_task = asyncio.create_task(warm_search(), name="search-warm-up")
            assert runtime is not None
            if not hasattr(application.state, "report_generation"):
                application.state.report_generation = ReportGenerationService(
                    runtime.store, runtime.model_runtime
                )

            async def cleanup():
                while True:
                    await asyncio.sleep(30)
                    await asyncio.to_thread(runtime.store.sweep)
                    runtime.request_limiter.sweep()
                    runtime.login_limiter.sweep()

            cleanup_task = asyncio.create_task(cleanup())
            yield
        finally:
            drained = True
            if warm_task:
                _done, pending = await asyncio.wait(
                    {warm_task},
                    timeout=(runtime.settings.report_shutdown_timeout_seconds if runtime else 20),
                )
                drained = not pending
                if pending:
                    logger.warning("warm_up_shutdown_pending")
            if cleanup_task:
                cleanup_task.cancel()
                with suppress(asyncio.CancelledError):
                    await cleanup_task
            if runtime:
                runtime.store.shutdown()
                workers_drained = await asyncio.to_thread(
                    runtime.store.wait_workers, runtime.settings.report_shutdown_timeout_seconds
                )
                drained = drained and workers_drained
                if hasattr(application.state, "report_generation"):
                    await asyncio.to_thread(application.state.report_generation.close, wait=drained)
                if not drained:
                    logger.warning(
                        "report_shutdown_pending_workers timeout_seconds=%s",
                        runtime.settings.report_shutdown_timeout_seconds,
                    )
            elif session_store:
                session_store.shutdown()
            if owned and drained:
                for client in report_clients.values():
                    client.close()
                if runtime and runtime.model_runtime:
                    use_loader(None)
                    runtime.model_runtime.close()
                if runtime and isinstance(runtime.local_models, LocalModels):
                    runtime.local_models.close()
                if runtime and isinstance(runtime.validate_studies, StudyValidator):
                    runtime.validate_studies.close()
                if classifier:
                    classifier.close()
                if auth:
                    auth.repository.close()
                from backend.ai import condition_ai, db

                condition_ai.close_clients()
                db.close_pool()

    application = FastAPI(
        title="medicina-naturista",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        root_path=config.public_root_path if config else "",
    )
    application.state.startup_status = {
        "status": "ready" if dependencies else "initializing",
        "message": None,
    }
    if dependencies:
        application.state.dependencies = dependencies
        application.state.report_generation = ReportGenerationService(
            dependencies.store, dependencies.model_runtime
        )

    @application.exception_handler(ApplicationError)
    async def controlled_error(request: Request, exc: ApplicationError):
        return _application_error_response(exc)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # FastAPI's default validation response echoes input, including login keys.
        return JSONResponse(
            {
                "detail": {
                    "code": "INVALID_REQUEST",
                    "message": tr("errors.request_invalid"),
                }
            },
            status_code=422,
        )

    @application.middleware("http")
    async def session_and_limits(request: Request, call_next):
        deps = _deps(request)
        # The path the router matches, not the URL built from it (they differ for an escaped "?").
        path = request.scope["path"].removeprefix(deps.settings.public_root_path)
        sid = request.cookies.get(COOKIE, "")
        fresh = not COOKIE_RE.fullmatch(sid)
        if fresh:
            sid = secrets.token_urlsafe(32)
        request.state.session_cookie = sid
        admitted = False
        upload = request.method == "PUT" and UPLOAD_PATH.fullmatch(path) is not None
        try:
            if (request.method == "POST" and path == "/api/owner/login") or (
                request.method == "GET" and path == "/owner"
            ):
                deps.login_limiter.check(
                    (_client_ip(request), deps.settings.owner_login_per_minute)
                )
            if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                if not _origin_allowed(request):
                    raise ApplicationError("ORIGIN_FORBIDDEN", tr("errors.origin_forbidden"), 403)
                if path.startswith("/api/") and path != "/api/owner/login" and not upload:
                    deps.request_limiter.check(
                        (_client_ip(request), deps.settings.max_requests_per_minute)
                    )
            request.state.owner_authorized = False
            token = ""
            if path not in {
                "/owner",
                "/api/owner/login",
                "/api/owner/logout",
            }:
                for candidate in _owner_tokens(request):
                    if await asyncio.to_thread(deps.owner_auth.authorized, candidate):
                        token = candidate
                        request.state.owner_authorized = True
                        break
            # A book is dozens of pieces: only the admin's go beyond the limit of every request.
            if upload and not request.state.owner_authorized:
                deps.request_limiter.check(
                    (_client_ip(request), deps.settings.max_requests_per_minute)
                )
            # Access first: without it no session is created, no model is loaded and no search runs.
            if (
                (path == "/api" or path.startswith("/api/"))
                and path not in PUBLIC_API_PATHS
                and not request.state.owner_authorized
                and await asyncio.to_thread(_access_until, request) is None
            ):
                raise access_required()
            admitted = True
            if request.method == "POST" and (
                path
                in {
                    "/api/messages",
                    "/api/classify",
                    "/api/condition",
                    "/api/search",
                    "/api/embedding-model/load",
                    "/api/classifier-model/load",
                }
                or (path.startswith("/api/searches/") and path.endswith("/generate"))
            ):
                _require_initialized(request)
            with source_scope("full" if request.state.owner_authorized else "safe"):
                response = await call_next(request)
            if request.state.owner_authorized:
                _delete_legacy_owner_cookie(response, deps.settings)
                _cookie(
                    response,
                    OWNER_COOKIE,
                    token,
                    deps.settings,
                    max_age=OWNER_COOKIE_MAX_AGE,
                )
        except ApplicationError as exc:
            response = _application_error_response(exc)
        if fresh and admitted and path == "/api/session":
            _cookie(response, COOKIE, sid, deps.settings)
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
            }
        )
        return response

    application.add_middleware(
        ApiBodyLimitMiddleware,
        limit=lambda: application.state.dependencies.settings.max_api_body_bytes,
        streamed=lambda scope: (
            scope["method"] == "PUT"
            and UPLOAD_PATH.fullmatch(
                scope["path"].removeprefix(application.state.dependencies.settings.public_root_path)
            )
            is not None
        ),
        streamed_limit=CHUNK_BYTES,
    )

    @application.middleware("http")
    async def request_language(request: Request, call_next):
        raw = request.headers.get("x-app-language") or request.query_params.get("language", "ro")
        try:
            language = validate_language(raw)
        except ValueError:
            return JSONResponse(
                {
                    "detail": {
                        "code": "INVALID_LANGUAGE",
                        "message": tr("errors.request_invalid", language="ro"),
                    }
                },
                status_code=422,
            )
        with language_scope(language):
            response = await call_next(request)
            response.headers.setdefault("Content-Language", language)
            return response

    application.include_router(router)
    return application


app = create_app()
