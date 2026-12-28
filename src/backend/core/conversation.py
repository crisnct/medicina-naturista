"""Conversation orchestration, independent of FastAPI and frontend modules."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
import secrets
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from typing import Any, cast
from zoneinfo import ZoneInfo

from backend.ai.categories import category_selection
from backend.ai.client import AIUnavailable
from backend.ai.condition_ai import (
    AIConditionResult,
    catalog_condition_names,
    resolved_for,
    with_ai_conditions,
)
from backend.ai.conditions import ResolvedQuery, _normalize, resolve_query
from backend.ai.herb_substance_view import number_text, range_text
from backend.ai.herb_substances import CATEGORIES as SUBSTANCE_CATEGORIES
from backend.ai.message_classification import (
    KnowledgeRequest,
    MessageClassification,
    explicit_details,
    explicit_herb_top,
    explicit_knowledge_request,
    explicit_microbe_formula,
)
from backend.ai.report_validation import ValidatedReport, validate_report
from backend.ai.search import ALL_SIGNALS, SearchSignals
from backend.config import Settings
from backend.core.contracts import (
    AIProtocol,
    ClassifyMessage,
    ClinicalIndications,
    EmailProtocol,
    Evidence,
    FactEdge,
    IdentifiedCondition,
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
    LookupKnowledgeLevel,
    LookupMicrobeDetails,
    LookupProductComposition,
    LookupProductIndications,
    LookupSubstanceDetails,
    LookupSubstanceKnowledge,
    LookupSubstanceMicrobes,
    MicrobeDetails,
    MicrobeFormula,
    MicrobeTop,
    ProductIndications,
    ProfilePayload,
    RecommendReportOutput,
    RecordReportBatchUsage,
    RecordReportMetrics,
    RenderPDF,
    ReportEffort,
    ResearchMicrobeFormula,
    RetrievalProtocol,
    StudyHooks,
    StudyModelSwitch,
    StudyReport,
    SubstanceDetails,
    SubstanceTopProduct,
    ValidateStudies,
)
from backend.core.errors import (
    ApplicationError,
    ModelLoadRequired,
    OperationCancelled,
    StudiesSkipped,
)
from backend.core.herb_agreement import herb_agreement
from backend.core.herb_categories import (
    HerbCategory,
    TopProperty,
    category_labels,
    global_top_label,
)
from backend.core.language import current_language
from backend.core.learning import MICROBES_LEVEL, SUBSTANCES_LEVEL, level_number
from backend.core.models import (
    CommitChange,
    HealthProfile,
    MessageRouting,
    OperationResult,
    PendingSearch,
    SessionData,
    SessionOperation,
    StoredReport,
)
from backend.core.operation_context import (
    OperationBudget,
    ReportUsage,
    operation_budget,
    report_batch_index,
    report_knowledge_scope,
    report_thinking_scope,
    report_usage_scope,
)
from backend.core.report_metrics import ReportMetrics, report_evidence_log, validate_min_score
from backend.core.report_models import ReportModel
from backend.core.sessions import SessionStore
from backend.core.source_scope import restricted
from backend.core.texts import tr
from backend.integrations.gmail import EMAIL_SKIPPED, GmailAuthorizationError
from backend.reporting.chat import (
    download_message,
    fragments_message,
    generate_message,
    recommendation_text,
    report_filename,
)
from backend.reporting.chat import text as text_message
from backend.reporting.recommendations import safety_labels

logger = logging.getLogger("naturist.conversation")
_ROMANIA = ZoneInfo("Europe/Bucharest")
# The number of products shown when the user picks a substance from a substances top.
SUBSTANCE_SELECTION_TOP = 10
# The details of a microorganism list every substance of the microbes level that has a score (the
# user, 2026-12-18): the most a top accepts.
MAX_MICROBE_TOP = 10000
# The formulas that cover catalog conditions instead of microorganisms (plan
# 2026-12-19-formule-antiinflamatoare-si-anticancerigena.md).
CONDITION_FORMULA_KINDS = frozenset({"cancer", "inflammation"})
# The (relation, direction) pairs of the facts' edges on a microorganism that have their own label.
_MICROBE_EDGE_LABELS = frozenset(
    {
        ("acts_against", "in"),
        ("causes", "out"),
        ("contains", "in"),
        ("contains", "out"),
        ("form_of", "in"),
        ("form_of", "out"),
    }
)
# ... and on a substance (the relations the published facts hold on the `constituent:` nodes).
_SUBSTANCE_EDGE_LABELS = frozenset(
    {
        ("acts_against", "out"),
        ("acts_on", "out"),
        ("contains", "in"),
        ("contains", "out"),
        ("helps", "out"),
        ("inhibits", "out"),
        ("prevents", "out"),
        ("property", "out"),
        ("stimulates", "out"),
    }
)


def no_fragment_above_min_score() -> str:
    return tr("conversation.no_fragment_above_min_score")


# The greeting follows the hour in Romania: morning until 10:00, day until 18:00, then evening.
def welcome(now: datetime | None = None) -> str:
    hour = (now or datetime.now(_ROMANIA)).astimezone(_ROMANIA).hour
    if hour < 10:
        return tr("conversation.welcome_morning")
    if hour < 18:
        return tr("conversation.welcome_day")
    return tr("conversation.welcome_evening")


def no_category_selected_message() -> str:
    return tr("conversation.no_category_selected_message")


def condition_ai_notice() -> str:
    return tr("conversation.condition_ai_notice")


def condition_not_identified_message() -> str:
    return tr("conversation.condition_not_identified_message")


def condition_not_identified_continues() -> str:
    return tr(
        "conversation.condition_not_identified_continues",
        condition_not_identified_message=condition_not_identified_message(),
    )


def condition_not_identified_stops() -> str:
    return tr(
        "conversation.condition_not_identified_stops",
        condition_not_identified_message=condition_not_identified_message(),
    )


def email_offer() -> str:
    return tr("conversation.email_offer")


EMAIL_PATTERN = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def diverse_signals_message() -> str:
    return tr("conversation.diverse_signals_message")


def general_question_notice() -> str:
    return tr("conversation.general_question_notice")


def classification_unavailable() -> str:
    return tr("conversation.classification_unavailable")


def email_candidates(message: str) -> list[str]:
    tokens = re.split(r"[\s<>;,()]+", message)
    result = []
    for token in tokens:
        address = token.strip(".!?:\"'")
        if not EMAIL_PATTERN.fullmatch(address) or len(address) > 254:
            continue
        local, domain = address.rsplit("@", 1)
        if len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local:
            continue
        if any(
            len(label) > 63 or label.startswith("-") or label.endswith("-")
            for label in domain.split(".")
        ):
            continue
        result.append(address)
    return list(dict.fromkeys(result))


def email_request_hint(message: str) -> bool:
    normalized = _normalize(message)
    return bool(EMAIL_PATTERN.fullmatch(message)) or (
        bool(re.search(r"\b(trimite|trimiteti|trimiti|expediaza|send|email|mail)\b", normalized))
        and ("@" in message or any(word in normalized for word in ("raport", "document", "pdf")))
    )


# Documents the given category ids actually cover, for the "Caut rapid în
# cele N documente" notice — the whole corpus (retriever.document_count) when
# the index has no category tree (nothing to restrict by), otherwise the sum
# of each selected category's own_documents (never total_documents, which
# would double-count a folder together with its own subfolders if both ended
# up selected). An id outside the known set (stale, or no tree at all) is
# simply not counted, same as everywhere else category ids are consumed.
def document_count_for_categories(category_ids: set[str], retriever) -> int:
    tree = getattr(retriever, "category_tree", None)
    if tree is None:
        return getattr(retriever, "document_count", 0)
    known = tree.known_ids()
    return sum(
        tree.nodes[category_id].own_documents
        for category_id in category_ids
        if category_id in known
    )


# Whether the message goes to the condition AI: the conditions signal is on, a
# dictionary names no condition in any segment. The local classifier is the only AI provider.
def needs_condition_ai(health_problem: str, signals: SearchSignals) -> bool:
    return bool(signals.conditions and not resolve_query(health_problem).conditions)


# Build the "Caut rapid în cele N documente" notice for the categories
# currently selected on the session.
def report_started_message(session, retriever) -> dict:
    count = document_count_for_categories(session.selected_categories, retriever)
    return text_message(
        "assistant",
        tr("conversation.search_document_count", count=count),
    )


# Chat notice naming the condition(s) the health problem was recognised as in
# the condition dictionary (the same resolution rank() runs, so every
# comma-separated expression counts). With the conditions signal on, every
# recognised condition is named; the part "O caut și după denumirile: …" lists
# its synonyms and is there only with the lexical signal on, and only for a
# condition that is a whole expression of the message (an exact term or a
# near-identical spelling of one) — the only case in which the lexical search
# uses the synonyms (see ai/search.py's lexical_query()). With the lexical
# signal alone, only those conditions are named; with neither, nothing is.
# None when nothing is to be named. `health_problem` is the typed text, or the
# message already resolved (dictionary plus AI conditions, see resolved_for());
# `by_ai` marks the conditions as identified by the AI rather than the dictionary, `by_dossier` as
# found among the dossiers (ai/knowledge_report.py).
def condition_identified_message(
    health_problem: str | ResolvedQuery,
    signals: SearchSignals = ALL_SIGNALS,
    by_ai: bool = False,
    by_dossier: bool = False,
) -> dict | None:
    resolved = (
        health_problem
        if isinstance(health_problem, ResolvedQuery)
        else resolve_query(health_problem)
    )
    whole = {
        condition.name
        for segment in resolved.segments
        if segment.whole_condition
        for condition in segment.conditions
    }
    if signals.conditions:
        conditions = resolved.conditions
    elif signals.lexical:
        conditions = tuple(
            condition for condition in resolved.conditions if condition.name in whole
        )
    else:
        return None
    if not conditions:
        return None
    lines = []
    for condition in conditions:
        label = (
            tr("conversation.condition_identified_by_dossier")
            if by_dossier
            else tr("conversation.condition_identified_by_ai")
            if by_ai
            else tr("conversation.condition_identified")
        )
        line = f"✅ {label}: **{condition.display_name}**."
        if signals.lexical and condition.name in whole and len(condition.terms) > 1:
            line += tr(
                "conversation.condition_aliases",
                aliases=", ".join(condition.terms[1:]),
            )
        lines.append(line)
    return text_message("assistant", "\n".join(lines))


def evidence_above(evidence: Evidence, min_score: float) -> Evidence:
    return {
        eid: item
        for eid, item in evidence.items()
        if min_score <= 0 or (item.get("relevance_percent") or 0) >= min_score
    }


def evidence_within_budget(evidence: Evidence, max_chars: int | None) -> Evidence:
    if max_chars is None:
        return evidence
    selected: Evidence = {}
    used = 0
    for eid, item in sorted(
        evidence.items(), key=lambda entry: entry[1].get("score", float("-inf")), reverse=True
    ):
        size = len(item["text"])
        if used + size > max_chars:
            break
        selected[eid] = item
        used += size
    return selected


def cancelled(**extra: Any) -> dict[str, Any]:
    return {**OperationResult(cancelled=True).as_dict(), **extra}


@dataclass
class ConversationService:
    settings: Settings
    store: SessionStore
    retriever: RetrievalProtocol
    ai: AIProtocol
    identify: IdentifyCondition
    email: EmailProtocol
    pdf: RenderPDF
    classify_message: ClassifyMessage | None = None
    herb_lookup: LookupHerb | None = None
    top_herbs: ListTopHerbs | None = None
    report_model: str | None = None
    report_model_choice: str = ""
    report_ai_effort: ReportEffort | None = None
    record_report_metrics: RecordReportMetrics | None = None
    # Token usage of every batch request, published or failed, and the thinking budget it teaches.
    record_report_batch_usage: RecordReportBatchUsage | None = None
    recommend_report_thinking: RecommendReportOutput | None = None
    top_herbs_for_condition: ListTopHerbsForCondition | None = None
    # The top by bioactive substances (the substances level); None answers that the catalog is
    # unavailable.
    top_substances: ListSubstanceTop | None = None
    # The top by one named substance's content (the substances level), for everyone.
    top_substance_content: ListSubstanceContentTop | None = None
    # The substances held by the most products (the substances level), for everyone.
    top_active_substances: ListActiveSubstancesTop | None = None
    substance_knowledge: LookupSubstanceKnowledge | None = None
    # The microbes level, the microorganisms of the substances, for the administrator alone: the
    # panel the chat opens and the top of the substances against one microorganism.
    substance_microbes: LookupSubstanceMicrobes | None = None
    top_microbe_substances: ListMicrobeTop | None = None
    # "Cerceteaza formula antibacteriana / antifungica / antivirala", the administrator's: the
    # shortest list of active substances for the catalog's microorganisms of one kind.
    research_microbe_formula: ResearchMicrobeFormula | None = None
    # "Detalii despre <microorganism>", the administrator's: what the database holds about one.
    microbe_details: LookupMicrobeDetails | None = None
    # "Detalii despre <substanta>", the administrator's: what the database holds about one substance.
    substance_details: LookupSubstanceDetails | None = None
    # ChEMBL's indications of a vitamin, amino acid, supplement or mineral that is no substance.
    product_indications: LookupProductIndications | None = None
    product_composition: LookupProductComposition | None = None
    # Database safety messages of the recommended products; None leaves them out.
    report_herb_safety: LoadReportHerbSafety | None = None
    # Admin overrides for this report; None keeps the configured values.
    report_batch_max_chars: int | None = None
    report_batch_workers: int | None = None
    report_max_output_tokens: int | None = None
    report_thinking_tokens: int | None = None
    # A published knowledge level for the chat (plan 9b); None answers that it is unavailable.
    knowledge_lookup: LookupKnowledgeLevel | None = None
    # The dossiers at answer time (plan 8.1, ai/knowledge_report.py); None leaves each out:
    # the routing of a message without a dictionary condition, before the condition AI ...
    route_conditions: IdentifyCondition | None = None
    # ... the dossiers of the report's conditions in its prompt ...
    report_knowledge: LoadReportKnowledge | None = None
    # ... and the facts' conflicts among the report's warnings.
    # The report's study check (backend.ai.study_validation); None publishes without it.
    validate_studies: ValidateStudies | None = None
    # Orders the chat's products like the PDF's; None keeps the order by relevance alone.
    report_ranking: LoadReportRanking | None = None

    # Measurements must never stop a report: without them the configured budget applies.
    def _learned_thinking_tokens(self) -> int | None:
        if (
            self.recommend_report_thinking is None
            or not self.report_model_choice
            or self.report_ai_effort in (None, "low")
        ):
            return None
        try:
            return self.recommend_report_thinking(
                cast(ReportModel, self.report_model_choice), self.report_ai_effort
            ).tokens
        except Exception as exc:
            logger.warning("report_thinking_recommendation_unavailable type=%s", type(exc).__name__)
            return None

    def _record_batch_usage(self, job_id: str, usage: ReportUsage) -> None:
        if self.record_report_batch_usage is None or not self.report_model_choice:
            return
        try:
            self.record_report_batch_usage(
                cast(ReportModel, self.report_model_choice),
                self.report_ai_effort,
                usage.batches,
            )
        except Exception as exc:
            logger.error(
                "report_batch_usage_persistence_failed job_id=%s type=%s sqlstate=%s",
                job_id,
                type(exc).__name__,
                getattr(exc, "sqlstate", None),
            )

    # The search runs before a model is chosen, so it collects the fragment characters the
    # largest configured batch limit can hold; each model's own batch limit then splits them.
    def content_budget(self) -> int:
        limits = self.settings.report_generation_batch_max_chars
        return max(limits[model] for model in self.settings.report_generation_models)

    def budget(self, operation: SessionOperation) -> OperationBudget:
        def batch_progress(completed: int, total: int, report: ValidatedReport | None) -> None:
            search = operation.snapshot.search
            assert search is not None
            preview = (
                recommendation_text(report, search.evidence, include_ready_message=False)
                if report is not None
                else None
            )
            self.store.generation_batch(operation, completed, total, preview)

        return OperationBudget(
            operation.deadline,
            self.store.clock,
            lambda: self.store.checkpoint(operation),
            (
                lambda text: self.store.generation_output(
                    operation, text, batch_index=report_batch_index()
                )
            )
            if operation.kind == "generate"
            else None,
            report_thinking=(
                lambda text: self.store.generation_output(
                    operation, text, thinking=True, batch_index=report_batch_index()
                )
            )
            if operation.kind == "generate"
            else None,
            report_activity=(
                lambda event: self.store.generation_activity(
                    operation, event, batch_index=report_batch_index()
                )
            )
            if operation.kind == "generate"
            else None,
            report_batch=batch_progress if operation.kind == "generate" else None,
            language=operation.snapshot.language,
        )

    def close(self, cookie_id: str, tab_id: str) -> dict[str, Any]:
        self.store.delete(cookie_id, tab_id)
        return {
            "messages": [
                text_message(
                    "assistant",
                    tr("conversation.session_closed"),
                )
            ]
        }

    def deliver_email(self, operation: SessionOperation, address: str) -> OperationResult:
        self.store.checkpoint(operation)
        report = operation.snapshot.report
        assert report is not None
        try:
            with operation_budget(self.budget(operation)):
                status = self.email(report.health_problem, report.data, report.filename, address)
            reply = (
                tr("conversation.email_not_configured")
                if status == EMAIL_SKIPPED
                else tr("conversation.email_sent", recipient=address)
            )
        except OperationCancelled:
            raise
        except GmailAuthorizationError:
            logger.error(
                "report_stage_failed stage=email type=GmailAuthorizationError oauth_error=invalid_grant"
            )
            reply = tr("conversation.email_authorization_expired")
        except Exception as exc:
            logger.error("report_stage_failed stage=email type=%s", type(exc).__name__)
            reply = tr("conversation.email_failed")
        return self.store.commit_operation(
            operation,
            CommitChange(messages=[text_message("assistant", reply)]),
        )

    def message(
        self,
        session: SessionData,
        message: str,
        categories: set[str],
        signals: SearchSignals,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        message = message.strip()
        if not message:
            return {
                **OperationResult().as_dict(),
                "startSearch": False,
                "identifyCondition": False,
            }
        if len(message) > self.settings.max_chat_chars:
            raise ApplicationError(
                "MESSAGE_TOO_LONG",
                tr(
                    "conversation.message_too_long",
                    max_chars=self.settings.max_chat_chars,
                ),
                422,
            )
        operation = self.store.begin_operation(session, "message")
        try:
            snapshot = operation.snapshot
            fingerprint = hashlib.sha256(
                json.dumps(
                    [message, sorted(categories), signals.code, snapshot.language],
                    ensure_ascii=False,
                ).encode("utf-8")
            ).hexdigest()
            receipt = snapshot.message_receipts.get(request_id or "")
            if receipt is not None:
                revision, previous_fingerprint = receipt
                if previous_fingerprint != fingerprint:
                    raise ApplicationError(
                        "MESSAGE_ID_CONFLICT",
                        tr("conversation.message_id_reused"),
                        409,
                    )
                if revision != snapshot.context_revision:
                    return cancelled(
                        startSearch=False, identifyCondition=False, classifyMessage=False
                    )
                return {
                    **OperationResult().as_dict(),
                    "startSearch": False,
                    "identifyCondition": False,
                    "classifyMessage": True,
                    "contextRevision": revision,
                }
            previous = snapshot.routing
            routing = MessageRouting(
                message=message,
                clarification=previous.clarification,
                herb_choices=previous.herb_choices,
                top_herb_choices=previous.top_herb_choices,
                top_substance_choices=previous.top_substance_choices,
                top_substance_formula=previous.top_substance_formula,
                top_substance_category=previous.top_substance_category,
                top_active_substances=previous.top_active_substances,
                top_count=previous.top_count,
                top_category=previous.top_category,
                top_clarification=previous.top_clarification,
                top_condition=previous.top_condition,
                top_condition_choices=previous.top_condition_choices,
                top_condition_required=previous.top_condition_required,
                report_id=(
                    previous.report_id
                    if previous.clarification == "email_raport"
                    else snapshot.report_id
                ),
            )
            result = self.store.commit_operation(
                operation,
                CommitChange(
                    messages=[text_message("user", message)],
                    new_context=True,
                    selected_categories=categories,
                    search_signals=signals,
                    routing=routing,
                    message_receipt=(request_id, fingerprint) if request_id else None,
                ),
            )
            if not result.cancelled:
                logger.info(
                    "user_message_accepted chars=%s selected_categories=%s signals=%s",
                    len(message),
                    len(categories),
                    signals.code,
                )
            return {
                **result.as_dict(),
                "startSearch": False,
                "identifyCondition": False,
                "classifyMessage": not result.cancelled,
                "contextRevision": snapshot.context_revision + 1,
            }
        except OperationCancelled:
            return cancelled(startSearch=False, identifyCondition=False, classifyMessage=False)
        finally:
            self.store.finish_operation(operation)

    def classify(
        self, session: SessionData, expected_revision: int | None = None
    ) -> dict[str, Any]:
        try:
            operation = self.store.begin_operation(
                session, "classify", expected_revision=expected_revision
            )
        except OperationCancelled:
            return cancelled(startSearch=False, identifyCondition=False)
        try:
            snapshot = operation.snapshot
            routing = snapshot.routing
            if not routing.message:
                raise ApplicationError(
                    "MESSAGE_UNAVAILABLE", tr("conversation.message_required"), 409
                )
            if routing.classified:
                return {
                    **OperationResult().as_dict(),
                    "intent": routing.intent,
                    "startSearch": routing.start_search,
                    "identifyCondition": routing.identify_condition,
                    "contextRevision": snapshot.context_revision,
                }
            notices: list[dict[str, Any]] = []
            # "Cerceteaza formula antibacteriana" (the administrator's).
            formula_kind = explicit_microbe_formula(routing.message)
            if formula_kind is not None:
                self._clear_pending(routing)
                routing.intent = "top_plante"
                return self._route_microbe_formula(operation, formula_kind, notices)
            selected_herb = None
            if routing.top_herb_choices and re.fullmatch(r"[0-9]+", routing.message):
                # Resolve against the displayed order, without AI or a fresh ranking query.
                selected_herb = next(
                    (
                        name
                        for position, name in enumerate(routing.top_herb_choices, 1)
                        if str(position) == routing.message.lstrip("0")
                    ),
                    None,
                )
                if selected_herb is None:
                    routing.intent = "top_plante"
                    routing.classified = True
                    notices.append(
                        text_message(
                            "assistant",
                            tr(
                                "conversation.herb_ranking_selection_invalid",
                                count=len(routing.top_herb_choices),
                            ),
                        )
                    )
                    return self._commit_route(operation, notices)
            selected_substance = None
            if routing.top_substance_choices and re.fullmatch(r"[0-9]+", routing.message):
                # A substance of the last substances top: the products holding most of it.
                selected_substance = next(
                    (
                        name
                        for position, name in enumerate(routing.top_substance_choices, 1)
                        if str(position) == routing.message.lstrip("0")
                    ),
                    None,
                )
                if selected_substance is None:
                    routing.intent = "top_plante"
                    routing.classified = True
                    notices.append(
                        text_message(
                            "assistant",
                            tr(
                                "conversation.substance_ranking_selection_invalid",
                                count=len(routing.top_substance_choices),
                            ),
                        )
                    )
                    return self._commit_route(operation, notices)
                if routing.top_substance_formula:
                    # A substance of the last formula: its microorganisms, then its products.
                    formula_kind = routing.top_substance_formula
                    self._clear_pending(routing)
                    routing.intent = "top_plante"
                    return self._route_formula_substance(
                        operation, formula_kind, selected_substance, notices
                    )
            # An explicit request for a knowledge level needs neither the classifier nor a search.
            knowledge = (
                explicit_knowledge_request(routing.message)
                if selected_herb is None and selected_substance is None
                else None
            )
            if knowledge is not None:
                self._clear_pending(routing)
                routing.intent = "cunostinte"
                return self._route_knowledge(operation, knowledge, notices)
            # "Detalii despre <microorganism>" and "Detalii despre <substanta>" (the administrator's)
            # also need neither: a name that is none of them goes on exactly as before ("Detalii
            # despre usturoi").
            microbe, substance, product = (
                self._details_of(operation, routing.message)
                if selected_herb is None and selected_substance is None
                else (None, None, None)
            )
            if product is not None:
                self._clear_pending(routing)
                routing.intent = "planta"
                return self._route_product_indications(operation, product, notices)
            if microbe is not None:
                self._clear_pending(routing)
                routing.intent = "top_plante"
                return self._route_microbe_details(operation, microbe, notices)
            if substance is not None:
                self._clear_pending(routing)
                routing.intent = "planta" if substance["product"] else "top_plante"
                return self._route_substance_details(operation, substance, notices)
            try:
                self.store.checkpoint(operation)
                with operation_budget(self.budget(operation)):
                    if selected_herb is not None:
                        decision = MessageClassification(intent="planta", herb_name=selected_herb)
                    elif selected_substance is not None:
                        decision = MessageClassification(
                            intent="top_plante",
                            top_count=SUBSTANCE_SELECTION_TOP,
                            top_substance=selected_substance[:80],
                            # After a top limited to a category: its products only.
                            top_category=routing.top_substance_category,
                        )
                    elif self.classify_message is None:
                        raise AIUnavailable("Clasificatorul nu este configurat.")
                    else:
                        decision = self.classify_message(
                            routing.message,
                            {
                                "report_available": routing.report_id is not None,
                                "pending_clarification": routing.clarification or None,
                                "herb_choices": list(routing.herb_choices),
                                "top_count": routing.top_count,
                                "top_category": routing.top_category,
                                "top_clarification": routing.top_clarification,
                                "top_condition": routing.top_condition,
                                "top_condition_choices": list(routing.top_condition_choices),
                                "top_condition_required": routing.top_condition_required,
                                "top_active_substances": routing.top_active_substances,
                            },
                        )
            except OperationCancelled:
                raise
            except ModelLoadRequired:
                # Nothing is committed: the chat loads the classifier and asks again.
                return {
                    **OperationResult().as_dict(),
                    "loadClassifierModel": True,
                    "startSearch": False,
                    "identifyCondition": False,
                    "contextRevision": snapshot.context_revision,
                }
            except (AIUnavailable, ValueError) as exc:
                logger.warning(
                    "classification_fallback type=%s reason=%s",
                    type(exc).__name__,
                    getattr(exc, "reason", "invalid_output"),
                )
                explicit_top = explicit_herb_top(
                    routing.message,
                    {
                        "pending_clarification": routing.clarification,
                        "top_count": routing.top_count,
                        "top_category": routing.top_category,
                        "top_clarification": routing.top_clarification,
                        "top_condition": routing.top_condition,
                        "top_condition_choices": list(routing.top_condition_choices),
                        "top_condition_required": routing.top_condition_required,
                        "top_active_substances": routing.top_active_substances,
                    },
                )
                if explicit_top is not None:
                    decision = explicit_top
                elif EMAIL_PATTERN.fullmatch(routing.message):
                    decision = MessageClassification(intent="email_raport")
                elif email_request_hint(routing.message) or routing.clarification == "email_raport":
                    decision = MessageClassification(
                        intent="email_raport", needs_clarification=True
                    )
                    notices.append(
                        text_message(
                            "assistant",
                            tr("conversation.classification_email_clarification"),
                        )
                    )
                else:
                    decision = MessageClassification(intent="remedii")
                    notices.append(text_message("assistant", classification_unavailable()))
            self.store.checkpoint(operation)
            # Preserve the existing address-only command, independent of a model decision.
            if EMAIL_PATTERN.fullmatch(routing.message):
                decision = MessageClassification(intent="email_raport")
            routing.intent = decision.intent
            self._clear_pending(routing, keep_top_condition=decision.intent == "top_plante")
            if decision.intent == "diverse" and not decision.needs_clarification:
                notices.append(text_message("assistant", general_question_notice()))
            if decision.intent == "email_raport":
                return self._route_email(operation, decision, notices)
            if decision.intent == "planta":
                return self._route_herb(operation, decision, notices)
            if decision.intent == "top_plante":
                return self._route_top_herbs(operation, decision, notices)
            if decision.intent == "remedii" and decision.needs_clarification:
                resolved = resolve_query(routing.message)
                # A condition-only reply already supplies the missing subject,
                # including spellings recognised by the retrieval dictionary.
                if resolved.segments and all(
                    segment.conditions and not segment.remainder for segment in resolved.segments
                ):
                    decision = decision.model_copy(update={"needs_clarification": False})
            if decision.needs_clarification:
                if decision.intent == "remedii":
                    routing.clarification = "remedii"
                    notices.append(
                        text_message(
                            "assistant",
                            tr("conversation.condition_question"),
                        )
                    )
                    return self._commit_route(operation, notices)
                notices.append(
                    text_message(
                        "assistant",
                        tr("conversation.request_clarification"),
                    )
                )
                return self._commit_route(operation, notices)
            profile = snapshot.profile
            profile.replace_health_problem(routing.message)
            if (
                getattr(self.retriever, "category_tree", None) is not None
                and not snapshot.selected_categories
            ):
                notices.append(text_message("assistant", no_category_selected_message()))
            elif decision.intent == "diverse" and not (
                snapshot.search_signals.without_conditions
                or resolve_query(routing.message).conditions
            ):
                notices.append(text_message("assistant", diverse_signals_message()))
            else:
                routing.start_search = True
                routing.identify_condition = decision.intent == "remedii" and needs_condition_ai(
                    routing.message, snapshot.search_signals
                )
                if routing.identify_condition:
                    notices.append(text_message("assistant", condition_ai_notice()))
                else:
                    if decision.intent == "remedii":
                        identified = condition_identified_message(
                            routing.message, snapshot.search_signals
                        )
                        if identified:
                            notices.append(identified)
                    notices.append(report_started_message(snapshot, self.retriever))
            return self._commit_route(operation, notices, profile)
        except OperationCancelled:
            return cancelled(startSearch=False, identifyCondition=False)
        finally:
            self.store.finish_operation(operation)

    # A routed message answers whatever question was pending.
    @staticmethod
    def _clear_pending(routing: MessageRouting, *, keep_top_condition: bool = False) -> None:
        routing.classified = True
        routing.clarification = ""
        routing.herb_choices = ()
        routing.top_herb_choices = ()
        routing.top_substance_choices = ()
        routing.top_substance_formula = ""
        routing.top_substance_category = None
        routing.top_active_substances = False
        routing.top_count = None
        routing.top_category = None
        routing.top_clarification = None
        routing.top_condition = None
        routing.top_condition_choices = ()
        if not keep_top_condition:
            routing.top_condition_required = False

    # The level's published knowledge as a chat panel the user pages through; a level not built
    # yet is said in words.
    def _route_knowledge(
        self,
        operation: SessionOperation,
        request: KnowledgeRequest,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        # The substances keep their data in their own tables: they answer in words, not with a panel
        # of pages.
        if request.level == SUBSTANCES_LEVEL:
            if self.substance_knowledge is None:
                raise ApplicationError(
                    "KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503
                )
            with operation_budget(self.budget(operation)):
                answer = self.substance_knowledge(request.subject)
            self.store.checkpoint(operation)
            if isinstance(answer, dict):
                notices.append(answer)
            else:
                notices.append(
                    text_message(
                        "assistant",
                        answer
                        or tr(
                            "conversation.knowledge_level_not_built",
                            level=level_number(SUBSTANCES_LEVEL),
                        ),
                    )
                )
            return self._commit_route(operation, notices)
        # The microbes (the administrator's, the request is only recognized in the full scope) keep
        # their data in their own tables too, and their panel pages through its own endpoint.
        if request.level == MICROBES_LEVEL:
            if self.substance_microbes is None:
                raise ApplicationError(
                    "KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503
                )
            with operation_budget(self.budget(operation)):
                overview = self.substance_microbes(request.subject)
            self.store.checkpoint(operation)
            if overview["status"] == "not_built":
                notices.append(
                    text_message(
                        "assistant",
                        tr(
                            "conversation.knowledge_level_not_built",
                            level=level_number(MICROBES_LEVEL),
                        ),
                    )
                )
            else:
                notices.append(
                    {
                        "kind": "substance_microbes",
                        "role": "assistant",
                        **{key: value for key, value in overview.items() if key != "status"},
                    }
                )
            return self._commit_route(operation, notices)
        if self.knowledge_lookup is None:
            raise ApplicationError("KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503)
        with operation_budget(self.budget(operation)):
            data = self.knowledge_lookup(request.level, request.subject)
        self.store.checkpoint(operation)
        if data["status"] in ("not_built", "language_disabled", "not_listed"):
            key = {
                "not_built": "conversation.knowledge_level_not_built",
                "not_listed": "conversation.knowledge_level_not_listed",
            }.get(data["status"], "conversation.knowledge_language_disabled")
            notices.append(text_message("assistant", tr(key, level=level_number(request.level))))
        else:
            notices.append(
                {
                    "kind": "knowledge_level",
                    "role": "assistant",
                    **{key: value for key, value in data.items() if key != "status"},
                }
            )
        return self._commit_route(operation, notices)

    def _commit_route(
        self,
        operation: SessionOperation,
        messages: list[dict[str, Any]],
        profile: HealthProfile | None = None,
    ) -> dict[str, Any]:
        routing = operation.snapshot.routing
        result = self.store.commit_operation(
            operation, CommitChange(messages=messages, profile=profile, routing=routing)
        )
        return {
            **result.as_dict(),
            "intent": routing.intent,
            "startSearch": routing.start_search and not result.cancelled,
            "identifyCondition": routing.identify_condition and not result.cancelled,
            "contextRevision": operation.snapshot.context_revision,
        }

    # The top of the products by their content of substances with one activity (the substances
    # level, plan 2026-12-15): a model's knowledge, labelled so, with the laboratory concentration
    # of each substance where the model knew one. Only the administrator's message is classified
    # into it.
    def _route_substance_top(
        self,
        operation: SessionOperation,
        count: int,
        activity: TopProperty,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        products = None
        if self.top_substances is not None:
            with operation_budget(self.budget(operation)):
                products = self.top_substances(count, activity)
            self.store.checkpoint(operation)
        if products is None:
            raise ApplicationError(
                "HERB_CATALOG_UNAVAILABLE", tr("conversation.herb_catalog_unavailable"), 503
            )
        label = tr("conversation.substance_activity_" + activity.replace("-", "_"))
        if not products:
            notices.append(
                text_message("assistant", tr("conversation.substance_top_empty", activity=label))
            )
            return self._commit_route(operation, notices)
        lines = [
            tr("conversation.substance_top_title", count=len(products), activity=label),
            tr("conversation.herb_ranking_selection_hint"),
            "",
            tr("conversation.substance_top_notice"),
        ]
        operation.snapshot.routing.top_herb_choices = tuple(
            product["latin"] or product["name"] for product in products
        )
        if len(products) < count:
            lines.append(
                tr("conversation.substance_top_available", count=len(products), requested=count)
            )
        for position, product in enumerate(products, 1):
            name = product["name"]
            latin = product["latin"]
            lines.append(
                tr(
                    "conversation.substance_top_entry",
                    position=position,
                    name=name[:1].upper() + name[1:],
                    latin=f" ({latin.title()})"
                    if latin and latin.casefold() != name.casefold()
                    else "",
                    score=product["score"],
                    sources=tr("conversation.substance_top_in_sources")
                    if product["inSources"]
                    else "",
                )
            )
            lines += [
                tr(
                    "conversation.substance_top_substance",
                    name=substance["name"],
                    part=substance["part"],
                    amount=substance["amount"],
                    effects="".join(
                        tr("conversation.substance_top_effect", effect=effect)
                        for effect in substance["effects"]
                    ),
                )
                for substance in product["substances"]
            ]
        notices.append(text_message("assistant", "\n".join(lines)))
        return self._commit_route(operation, notices)

    # The question the top of the active substances starts with (plan
    # 2026-12-21-top-substante-active-pe-categorii): every product, or the products of which category.
    def _ask_substances_category(
        self, operation: SessionOperation, count: int, notices: list[dict[str, Any]]
    ) -> dict[str, Any]:
        routing = operation.snapshot.routing
        routing.clarification = "top_plante"
        routing.top_count = count
        routing.top_clarification = "category"
        routing.top_active_substances = True
        # Left by an earlier "top ... pentru <afectiune>", it would turn the reply into a top for a
        # condition.
        routing.top_condition_required = False
        labels = [tr("conversation.substance_list_all_categories"), *category_labels().values()]
        notices.append(
            text_message(
                "assistant",
                tr(
                    "conversation.substance_list_choose_category",
                    categories="\n".join(
                        f"{position}. {label[:1].upper()}{label[1:]}"
                        for position, label in enumerate(labels, 1)
                    ),
                ),
            )
        )
        return self._commit_route(operation, notices)

    # The substances held by the most products (the substances level, the user, 2026-12-17), for
    # everyone: the first is the one found in the most products, each with its number of products.
    # With a category only its products count, and a number sent afterwards stays inside it.
    def _route_active_substances_top(
        self,
        operation: SessionOperation,
        count: int,
        category: HerbCategory | None,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        found = None
        if self.top_active_substances is not None:
            with operation_budget(self.budget(operation)):
                found = self.top_active_substances(count, category)
            self.store.checkpoint(operation)
        if found is None:
            raise ApplicationError(
                "HERB_CATALOG_UNAVAILABLE", tr("conversation.herb_catalog_unavailable"), 503
            )
        labels = category_labels()
        if not found:
            notices.append(
                text_message(
                    "assistant",
                    tr("conversation.substance_list_empty")
                    if category is None
                    # The categories the substances level asks about, so the text follows it.
                    else tr(
                        "conversation.substance_list_empty_category",
                        category=labels[category],
                        categories=", ".join(
                            label for name, label in labels.items() if name in SUBSTANCE_CATEGORIES
                        ),
                    ),
                )
            )
            return self._commit_route(operation, notices)
        graded = "" if restricted() else "_graded"
        lines = [
            tr("conversation.substance_list_title" + graded, count=len(found))
            if category is None
            else tr(
                f"conversation.substance_list_title{graded}_category",
                count=len(found),
                category=labels[category],
            ),
            tr("conversation.substance_ranking_selection_hint"),
            "",
            (
                tr("conversation.substance_list_notice")
                if category is None
                else tr("conversation.substance_list_notice_category", category=labels[category])
            )
            # The grades are shown (and explained) only where the activities are: the full scope.
            + ("" if restricted() else " " + tr("conversation.substance_grade_note")),
        ]
        operation.snapshot.routing.top_substance_choices = tuple(entry["name"] for entry in found)
        operation.snapshot.routing.top_substance_category = category
        if len(found) < count:
            lines.append(
                tr("conversation.substance_list_available", count=len(found), requested=count)
            )
        lines += [
            (
                tr(
                    "conversation.substance_list_entry",
                    position=position,
                    name=entry["name"][:1].upper() + entry["name"][1:],
                    products=entry["products"],
                )
                if category is None
                else tr(
                    "conversation.substance_list_entry_category",
                    position=position,
                    name=entry["name"][:1].upper() + entry["name"][1:],
                    category=labels[category],
                    products=entry["products"],
                )
            )
            + (
                tr(
                    "conversation.knowledge_dossier_substance_activities",
                    activities=", ".join(
                        tr(
                            "conversation.substance_activity_grade",
                            activity=label,
                            grade=entry["grades"][activity],
                            effects="",
                        )
                        if activity in entry["grades"]
                        else label
                        for activity, label in (
                            (
                                activity,
                                tr("conversation.substance_activity_" + activity.replace("-", "_")),
                            )
                            for activity in entry["activities"]
                        )
                    ),
                )
                if entry["activities"]
                else ""
            )
            for position, entry in enumerate(found, 1)
        ]
        notices.append(text_message("assistant", "\n".join(lines)))
        return self._commit_route(operation, notices)

    # The top of the products by their content of one named substance (the substances level, the
    # user, 2026-12-17), for everyone: only substances both answers of the model named, labelled as
    # a model's knowledge. With a category (a number sent after a top limited to it), its products
    # only.
    def _route_substance_content_top(
        self,
        operation: SessionOperation,
        count: int,
        substance: str,
        notices: list[dict[str, Any]],
        category: HerbCategory | None = None,
    ) -> dict[str, Any]:
        found = None
        if self.top_substance_content is not None:
            with operation_budget(self.budget(operation)):
                found = self.top_substance_content(count, substance, category)
            self.store.checkpoint(operation)
        if found is None:
            raise ApplicationError(
                "HERB_CATALOG_UNAVAILABLE", tr("conversation.herb_catalog_unavailable"), 503
            )
        name, products = found
        if name is None:
            notices.append(
                text_message(
                    "assistant", tr("conversation.substance_content_unknown", substance=substance)
                )
            )
            return self._commit_route(operation, notices)
        if not products:
            notices.append(
                text_message(
                    "assistant", tr("conversation.substance_content_empty", substance=name)
                )
            )
            return self._commit_route(operation, notices)
        lines = self._content_lines(operation, name, products, category)
        if len(products) < count:
            lines.append(
                tr("conversation.substance_top_available", count=len(products), requested=count)
            )
        lines += self._content_entries(products)
        notices.append(text_message("assistant", "\n".join(lines)))
        return self._commit_route(operation, notices)

    # The head of the top of the products by their content of one substance (title, how to pick a
    # product, the label); a number sent afterwards picks one of the products, so they are set here.
    @staticmethod
    def _content_lines(
        operation: SessionOperation,
        substance: str,
        products: list[SubstanceTopProduct],
        category: HerbCategory | None = None,
    ) -> list[str]:
        operation.snapshot.routing.top_herb_choices = tuple(
            product["latin"] or product["name"] for product in products
        )
        return [
            tr("conversation.substance_content_title", count=len(products), substance=substance)
            if category is None
            else tr(
                "conversation.substance_content_title_category",
                count=len(products),
                substance=substance,
                category=category_labels()[category],
            ),
            tr("conversation.herb_ranking_selection_hint"),
            "",
            tr("conversation.substance_content_notice"),
        ]

    # One numbered line per product, the richest first: what the top and the sheet of a substance
    # both list.
    @staticmethod
    def _content_entries(products: list[SubstanceTopProduct]) -> list[str]:
        lines = []
        for position, product in enumerate(products, 1):
            product_name = product["name"]
            latin = product["latin"]
            amount = product["substances"][0]
            lines.append(
                tr(
                    "conversation.substance_content_entry",
                    position=position,
                    name=product_name[:1].upper() + product_name[1:],
                    latin=f" ({latin.title()})"
                    if latin and latin.casefold() != product_name.casefold()
                    else "",
                    part=amount["part"],
                    amount=amount["amount"],
                )
            )
        return lines

    @staticmethod
    def _phage_hosts_text(found: MicrobeTop) -> str:
        return "\n".join(
            [
                tr(
                    "conversation.phage_hosts_title",
                    name=found["name"],
                    hosts=", ".join(found["hosts"]),
                )
                if found["hosts"]
                else tr("conversation.phage_hosts_none", name=found["name"]),
                "",
                tr("conversation.phage_notice"),
            ]
        )

    # The bacteria one named bacteriophage attacks (the administrator's, like the top below): a
    # reviewed list of names, labelled so; a name that is no phage of the catalog is said so.
    def _route_phage_hosts(
        self, operation: SessionOperation, name: str, notices: list[dict[str, Any]]
    ) -> dict[str, Any]:
        if self.top_microbe_substances is None:
            raise ApplicationError("KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503)
        with operation_budget(self.budget(operation)):
            found = self.top_microbe_substances(1, name)
        self.store.checkpoint(operation)
        if found["status"] == "phage":
            text = self._phage_hosts_text(found)
        else:
            text = tr("conversation.phage_unknown", name=name)
        notices.append(text_message("assistant", text))
        return self._commit_route(operation, notices)

    # The label of the microbes level's answers: a model's knowledge and, for a run with the
    # evidence phase, what the PubMed gate says and does not say (plan 2026-12-19, A13).
    # For a run with the PubChem phase it says what a laboratory measurement is and what is only a model's
    # (plan 2026-12-19-l9-din-pubchem.md, A11).
    @staticmethod
    def _microbe_notice(evidence: bool, pubchem: bool = False) -> str:
        if pubchem:
            return tr("conversation.microbe_top_notice_pubchem")
        return tr(
            "conversation.microbe_top_notice_evidence"
            if evidence
            else "conversation.microbe_top_notice"
        )

    # One line: the score, then, when the sources were asked about the pair, the number of scientific
    # articles they found (PubMed, Europe PMC and ClinicalTrials.gov added up) as the link to the page
    # of all of them (`ref`; plan 2026-12-23-mai-multe-surse-in-dovada-perechilor.md), then what the
    # laboratory says about the pair (`measure`). The one way every pair is shown (the user, 2026-12-23:
    # the five formulas, the tops and the substance's details alike). Numbered when it is a pick of the
    # next message; a dash (`position` None) when it is not.
    @staticmethod
    def _scored_line(
        position: int | None,
        name: str,
        score: int,
        articles: int | None,
        ref: str,
        measure: str = "",
    ) -> str:
        line = (
            tr("conversation.substance_details_pair", name=name, score=score)
            if position is None
            else tr("conversation.microbe_top_entry", position=position, name=name, score=score)
        )
        if articles is not None:
            # With no result there is nothing to open, so the number is plain text.
            line += (
                tr("conversation.pair_articles_link", total=articles, ref=ref)
                if ref and articles
                else tr("conversation.pair_articles", total=articles)
            )
        if measure:
            line += f" · {measure}"
        return line

    # The numbered substances of a microorganism's top, the best first, with the label of a model's
    # knowledge: the microbes level's top and the last block of the microorganism's details show
    # the same list. A number sent afterwards picks a substance. `count` is what a top asked for, to
    # say when fewer have a score; None for the details, which ask for all.
    def _substance_lines(
        self, operation: SessionOperation, found: MicrobeTop, count: int | None
    ) -> list[str]:
        entries = found["entries"]
        kind = tr("conversation.microbe_kind_" + found["kind"])
        if not entries:
            return [tr("conversation.microbe_top_no_substances", name=found["name"], kind=kind)]
        lines = [
            tr(
                "conversation.microbe_top_title",
                count=len(entries),
                name=found["name"],
                kind=kind,
            ),
            tr("conversation.substance_ranking_selection_hint"),
            "",
            self._microbe_notice(found["evidence"], found["pubchem"]),
        ]
        operation.snapshot.routing.top_substance_choices = tuple(
            entry["name_ro"] or entry["name_en"] for entry in entries
        )
        if count is not None and len(entries) < count:
            lines.append(
                tr("conversation.microbe_top_available", count=len(entries), requested=count)
            )
        for position, entry in enumerate(entries, 1):
            name = entry["name_ro"] or entry["name_en"]
            label = f"**{name[:1].upper() + name[1:]}**"
            if entry["name_en"] and entry["name_en"].casefold() != name.casefold():
                label = f"{label} ({entry['name_en']})"
            lines.append(
                self._scored_line(
                    position,
                    label,
                    entry["score"],
                    entry["articles"],
                    entry["ref"],
                    entry["measure"],
                )
            )
        return lines

    # The bacteriophages that attack a bacterium, after a blank line; nothing for another kind.
    @staticmethod
    def _phage_lines(found: MicrobeTop) -> list[str]:
        phages = found["phages"]
        if not phages:
            return []
        lines = [
            "",
            tr(
                "conversation.phage_top_title",
                name=found["name"],
                shown=len(phages),
                total=found["phagesTotal"],
            ),
            tr("conversation.phage_notice"),
        ]
        # A dash, not a number: a number sent after the top picks a substance of the list above,
        # never a phage.
        for phage in phages:
            lines.append(
                tr(
                    "conversation.phage_top_entry",
                    name=phage["name"],
                    hosts=tr("conversation.phage_hosts_one")
                    if phage["hosts"] == 1
                    else tr("conversation.phage_hosts_many", count=phage["hosts"]),
                    temperate=tr("conversation.phage_temperate") if phage["temperate"] else "",
                    note=tr("conversation.phage_note", note=phage["note"]) if phage["note"] else "",
                )
            )
        return lines

    # The substances with the highest score against one microorganism (the microbes level, the
    # administrator's): the model's recollection of laboratory results, labelled so; a score of 0
    # never counts.
    def _route_microbe_top(
        self, operation: SessionOperation, count: int, name: str, notices: list[dict[str, Any]]
    ) -> dict[str, Any]:
        if self.top_microbe_substances is None:
            raise ApplicationError("KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503)
        with operation_budget(self.budget(operation)):
            found = self.top_microbe_substances(count, name)
        self.store.checkpoint(operation)
        status = found["status"]
        if status == "not_built":
            text = tr("conversation.knowledge_level_not_built", level=level_number(MICROBES_LEVEL))
        elif status == "unknown":
            text = tr("conversation.microbe_top_unknown", name=name)
        elif status == "no_data":
            text = tr("conversation.microbe_top_no_data", name=found["name"])
        elif status == "phage":
            text = self._phage_hosts_text(found)
        else:
            text = "\n".join(
                [
                    *self._substance_lines(operation, found, count),
                    *self._phage_lines(found),
                ]
            )
        notices.append(text_message("assistant", text))
        return self._commit_route(operation, notices)

    # What a "details about <name>" message names: the catalog microorganism or, when it is none,
    # the substance of the substances level or, when it is none either, the vitamin, amino acid,
    # supplement or mineral with ChEMBL indications; all None when the message is no such request or
    # the name is none of them.
    def _details_of(
        self, operation: SessionOperation, message: str
    ) -> tuple[MicrobeDetails | None, SubstanceDetails | None, ProductIndications | None]:
        name = explicit_details(message)
        if name is None:
            return None, None, None
        microbe = substance = product = None
        with operation_budget(self.budget(operation)):
            if self.microbe_details is not None:
                microbe = self.microbe_details(name)
            if microbe is None and self.substance_details is not None:
                substance = self.substance_details(name)
            if microbe is None and substance is None and self.product_indications is not None:
                product = self.product_indications(name)
        self.store.checkpoint(operation)
        return microbe, substance, product

    # ChEMBL's clinical indications (plan 2026-12-22-indicatii-chembl-detalii-substanta.md): the
    # block's title and label, the molecules the names matched, and each group's diseases.
    @staticmethod
    def _indication_lines(indications: ClinicalIndications) -> list[str]:
        lines = [
            tr("conversation.chembl_title", version=indications["version"]),
            tr("conversation.chembl_notice"),
            tr(
                "conversation.chembl_entries",
                entries=", ".join(
                    f"{entry['name']} ({entry['chemblId']})" for entry in indications["entries"]
                ),
            ),
        ]
        unlisted = False
        for group in indications["groups"]:
            names = []
            for disease in group["diseases"]:
                unlisted = unlisted or not disease["catalog"]
                names.append(disease["name"] if disease["catalog"] else disease["name"] + "*")
            lines.append(
                tr(
                    "conversation.chembl_group_" + group["phase"],
                    count=len(names),
                    diseases=", ".join(names),
                )
            )
        if unlisted:
            lines.append(tr("conversation.chembl_unlisted_note"))
        return lines

    # A catalog product that is no substance of the substances level: the ChEMBL block first, the
    # product's card in a second message.
    def _route_product_indications(
        self,
        operation: SessionOperation,
        details: ProductIndications,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        lines = self._indication_lines(details["indications"])
        lines += ["", tr("conversation.substance_details_product", name=details["name"])]
        notices.append(text_message("assistant", "\n".join(lines)))
        return self._route_herb(
            operation,
            MessageClassification(intent="planta", herb_name=details["product"]),
            notices,
        )

    # What the facts say about an entity, grouped by relation: the other node and how many claims of
    # the books stand for the edge (and against it). `labels` are the (relation, direction) pairs with
    # a label of their own under `prefix` (microbe_details or substance_details).
    @staticmethod
    def _edge_lines(
        edges: list[FactEdge], name: str, prefix: str, labels: frozenset[tuple[str, str]]
    ) -> list[str]:
        if not edges:
            return []
        groups: dict[tuple[str, str], list[str]] = {}
        for edge in edges:
            claims = (
                tr("conversation.microbe_details_claims_one")
                if edge["support"] == 1
                else tr("conversation.microbe_details_claims_many", count=edge["support"])
            )
            if edge["against"]:
                entry = tr(
                    "conversation.microbe_details_edge_against",
                    name=edge["other"],
                    claims=claims,
                    against=edge["against"],
                )
            elif edge["support"]:
                entry = tr("conversation.microbe_details_edge", name=edge["other"], claims=claims)
            else:
                # A "form of" edge states no claim of the books.
                entry = edge["other"]
            groups.setdefault((edge["relation"], edge["direction"]), []).append(entry)
        lines = ["", tr("conversation.microbe_details_facts_title")]
        for (relation, direction), entries in groups.items():
            label = (
                tr(f"conversation.{prefix}_{relation}_{direction}")
                if (relation, direction) in labels
                else tr("conversation.microbe_details_relation_other", relation=relation)
            )
            lines.append(
                tr(
                    "conversation.microbe_details_edge_line",
                    label=label,
                    entries=", ".join(entries),
                )
            )
        lines.append(tr("conversation.microbe_details_facts_sources", name=name))
        return lines

    # The count of the links' items whose chain passes through the entity's nodes; nothing when
    # there is none. `text` is the key of the sentence, which is in the entity's gender.
    @staticmethod
    def _links_lines(
        connections: int | None, hypotheses: int | None, name: str, text: str
    ) -> list[str]:
        if not (connections or hypotheses):
            return []
        return [
            "",
            tr("conversation.microbe_details_links_title"),
            tr(
                f"conversation.{text}",
                connections=connections or 0,
                hypotheses=hypotheses or 0,
                name=name,
            ),
        ]

    # The catalog conditions whose name holds the microorganism's, and the count of the links' items
    # whose chain passes through it: each block only when it has something to say.
    @staticmethod
    def _catalog_lines(details: MicrobeDetails) -> list[str]:
        lines: list[str] = []
        conditions = details["conditions"]
        if conditions:
            lines += [
                "",
                tr("conversation.microbe_details_conditions_title", count=len(conditions)),
                tr("conversation.microbe_details_conditions_notice"),
                *(f"- {condition}" for condition in conditions),
            ]
        return lines + ConversationService._links_lines(
            details["connections"],
            details["hypotheses"],
            details["name"],
            "microbe_details_links_text",
        )

    # The sheet of a bacteriophage: the reviewed list's uses, habitats, life cycle and note, and the
    # bacteria it attacks.
    @staticmethod
    def _phage_sheet_lines(details: MicrobeDetails) -> list[str]:
        lines = [tr("conversation.phage_notice")]
        if details["uses"]:
            lines.append(tr("conversation.microbe_details_uses", items=", ".join(details["uses"])))
        if details["habitats"]:
            lines.append(
                tr("conversation.microbe_details_habitats", items=", ".join(details["habitats"]))
            )
        lines.append(
            tr(
                "conversation.microbe_details_lifecycle",
                value=tr("conversation.microbe_details_lifecycle_temperate")
                if details["lifecycle"] == "temperate"
                else tr("conversation.microbe_details_lifecycle_unknown"),
            )
        )
        if details["note"]:
            lines.append(tr("conversation.microbe_details_note", note=details["note"]))
        lines.append(
            tr("conversation.microbe_details_hosts", hosts=", ".join(details["hosts"]))
            if details["hosts"]
            else tr("conversation.phage_hosts_none", name=details["name"])
        )
        return lines

    # "Detalii despre <microorganism>" (the administrator's, plan 2026-12-18-detalii-despre-
    # microorganism.md): everything the database holds about one catalog microorganism in one
    # message, the short blocks first and the microbes level's substances last, as the top shows
    # them.
    def _route_microbe_details(
        self, operation: SessionOperation, details: MicrobeDetails, notices: list[dict[str, Any]]
    ) -> dict[str, Any]:
        lines = [
            tr(
                "conversation.microbe_details_title",
                name=details["name"],
                kind=tr("conversation.microbe_kind_" + details["kind"]),
            )
        ]
        if details["aliases"]:
            lines.append(
                tr("conversation.microbe_details_aliases", aliases=", ".join(details["aliases"]))
            )
        if details["kind"] == "phage":
            lines += self._phage_sheet_lines(details)
        else:
            if self.top_microbe_substances is None:
                raise ApplicationError(
                    "KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503
                )
            with operation_budget(self.budget(operation)):
                top = self.top_microbe_substances(MAX_MICROBE_TOP, details["name"])
            self.store.checkpoint(operation)
            lines += self._phage_lines(top)
            lines += self._edge_lines(
                details["edges"], details["name"], "microbe_details", _MICROBE_EDGE_LABELS
            )
            lines += self._catalog_lines(details)
            if top["status"] == "not_built":
                lines += [
                    "",
                    tr(
                        "conversation.knowledge_level_not_built",
                        level=level_number(MICROBES_LEVEL),
                    ),
                ]
            elif top["status"] == "no_data":
                lines += ["", tr("conversation.microbe_top_no_data", name=top["name"])]
            elif top["status"] == "ready":
                lines += ["", *self._substance_lines(operation, top, None)]
        notices.append(text_message("assistant", "\n".join(lines)))
        return self._commit_route(operation, notices)

    # The sheet's lines of the substance's activities, PubChem identifiers and other names.
    @staticmethod
    def _substance_sheet_lines(details: SubstanceDetails) -> list[str]:
        name = details["name"]
        title = name[:1].upper() + name[1:]
        if details["nameEn"].casefold() != name.casefold():
            title += f" ({details['nameEn']})"
        lines = [
            tr("conversation.substance_details_title", name=title),
            tr("conversation.substance_details_notice"),
        ]
        if details["spellings"]:
            lines.append(
                tr(
                    "conversation.substance_details_spellings",
                    names=", ".join(details["spellings"]),
                )
            )
        if details["otherNames"]:
            lines.append(
                tr(
                    "conversation.substance_details_other_names",
                    names=", ".join(details["otherNames"]),
                )
            )
        if details["product"]:
            lines.append(tr("conversation.substance_details_product", name=details["productName"]))
        many = len(details["pubchem"]) > 1
        for compound in details["pubchem"]:
            scope = f" ({compound['name']})" if many else ""
            if compound["cid"] is None:
                lines.append(tr("conversation.substance_details_pubchem_unknown", scope=scope))
            else:
                lines.append(
                    tr(
                        "conversation.substance_details_pubchem",
                        scope=scope,
                        cid=compound["cid"],
                        weight=f"{compound['weight']:.2f}".replace(
                            ".", "," if current_language() == "ro" else "."
                        )
                        if compound["weight"] is not None
                        else "?",
                        forms=compound["forms"],
                    )
                )
        if details["activities"]:
            lines += [
                tr("conversation.substance_details_activities", activities=details["activities"]),
                tr("conversation.substance_grade_note"),
            ]
        return lines

    # The blocks of pairs: the microorganisms the substance acts against and the catalog's cancers
    # and inflammatory conditions, each with the label of the microbes level's answers.
    def _substance_pair_lines(self, details: SubstanceDetails) -> list[str]:
        if not details["microbesBuilt"]:
            return [
                "",
                tr("conversation.knowledge_level_not_built", level=level_number(MICROBES_LEVEL)),
            ]
        if not details["groups"]:
            return ["", tr("conversation.substance_details_no_pairs")]
        lines: list[str] = []
        labelled = False
        for group in details["groups"]:
            kind = group["kind"]
            conditions = kind in CONDITION_FORMULA_KINDS
            kinds = tr("conversation.microbe_formula_plural_" + kind)
            if not group["pairs"] and not group["noEffect"]:
                lines += [
                    "",
                    tr(
                        "conversation.substance_details_model_none",
                        kinds=kinds[:1].upper() + kinds[1:],
                        activity=tr("conversation.microbe_formula_kind_" + kind),
                    ),
                ]
                continue
            lines += [
                "",
                tr(
                    "conversation.substance_details_pairs_title",
                    kinds=kinds[:1].upper() + kinds[1:],
                    count=len(group["pairs"]),
                ),
            ]
            # One label for the blocks of microorganisms; the conditions' one on each of theirs.
            if conditions:
                lines.append(tr("conversation.substance_details_condition_notice"))
            elif not labelled:
                lines.append(self._microbe_notice(details["evidence"], details["pubchemRun"]))
                labelled = True
            lines += [
                self._scored_line(
                    None,
                    pair["name"],
                    pair["score"],
                    pair["articles"],
                    pair["ref"],
                    pair["measure"],
                )
                for pair in group["pairs"]
            ]
            if group["noEffect"]:
                lines.append(
                    tr(
                        "conversation.substance_details_no_effect",
                        names=", ".join(group["noEffect"]),
                    )
                )
        return lines

    # "Detalii despre <substanta>" (the administrator's, plan 2026-12-21-detalii-despre-
    # substanta.md): everything the database holds about one substance of the substances level in
    # one message, the short blocks first and the products that hold it last, as the top of the
    # products by its content shows them. A name that is also a catalog product gets the product's
    # card after the sheet, in a second message.
    def _route_substance_details(
        self, operation: SessionOperation, details: SubstanceDetails, notices: list[dict[str, Any]]
    ) -> dict[str, Any]:
        lines = self._substance_sheet_lines(details)
        lines += self._edge_lines(
            details["edges"], details["name"], "substance_details", _SUBSTANCE_EDGE_LABELS
        )
        lines += self._links_lines(
            details["connections"],
            details["hypotheses"],
            details["name"],
            "substance_details_links_text",
        )
        lines += self._substance_pair_lines(details)
        if details["indications"] is not None:
            lines += ["", *self._indication_lines(details["indications"])]
        elif not details["indicationsDownloaded"]:
            lines += ["", tr("conversation.chembl_not_downloaded")]
        if self.top_substance_content is not None:
            with operation_budget(self.budget(operation)):
                found = self.top_substance_content(MAX_MICROBE_TOP, details["asked"], None)
            self.store.checkpoint(operation)
            products = found[1] if found is not None else []
            if products:
                lines += ["", *self._content_lines(operation, details["asked"], products)]
                lines += self._content_entries(products)
        notices.append(text_message("assistant", "\n".join(lines)))
        if details["product"]:
            return self._route_herb(
                operation,
                MessageClassification(intent="planta", herb_name=details["product"]),
                notices,
            )
        return self._commit_route(operation, notices)

    # "Cerceteaza formula antibacteriana" (the administrator's, plan 2026-12-18-formula-
    # antimicrobiana.md): the shortest list of active substances that covers all the catalog's
    # microorganisms of the kind; the share of the catalog is not asked.
    def _route_microbe_formula(
        self,
        operation: SessionOperation,
        kind: str,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.research_microbe_formula is None:
            raise ApplicationError("KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503)
        with operation_budget(self.budget(operation)):
            found = self.research_microbe_formula(kind)
        self.store.checkpoint(operation)
        kinds = tr("conversation.microbe_formula_plural_" + kind)
        conditions = kind in CONDITION_FORMULA_KINDS
        if found["status"] == "not_built":
            text = tr(
                "conversation.condition_formula_not_built"
                if conditions
                else "conversation.microbe_formula_not_built"
            )
        elif found["status"] == "no_data":
            text = tr(
                "conversation.condition_formula_no_data"
                if conditions
                else "conversation.microbe_formula_no_data",
                catalog=found["catalog"],
            )
        else:
            text = "\n".join(self._formula_lines(operation, found, kinds))
        notices.append(text_message("assistant", text))
        return self._commit_route(operation, notices)

    # The label of a formula: that of the microbes level's answers and, for the formulas over
    # conditions, that these are laboratory results and no treatment (plan A14).
    def _formula_notice(self, found: MicrobeFormula) -> list[str]:
        lines = [self._microbe_notice(found["evidence"], found["pubchem"])]
        if found["kind"] in CONDITION_FORMULA_KINDS:
            lines.append(tr("conversation.condition_formula_notice"))
        lines.append(tr("conversation.microbe_formula_rule"))
        if found["minScore"] > 0:
            lines.append(
                tr(
                    "conversation.microbe_formula_threshold",
                    min=found["minScore"],
                    count=found["minMicrobes"],
                )
            )
        return lines

    # A number sent after the formula (the user, 2026-12-19): the numbered microorganisms the formula
    # gave that substance, the highest score first, then the top of the products by their content of
    # it. The formula is computed again, as it is never stored; a substance it no longer holds gets
    # the products alone.
    def _route_formula_substance(
        self,
        operation: SessionOperation,
        kind: str,
        substance: str,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.research_microbe_formula is None:
            raise ApplicationError("KNOWLEDGE_UNAVAILABLE", tr("errors.knowledge_unavailable"), 503)
        with operation_budget(self.budget(operation)):
            found = self.research_microbe_formula(kind)
        self.store.checkpoint(operation)
        chosen = next((item for item in found["substances"] if item["name"] == substance), None)
        if chosen is not None:
            lines = [
                tr(
                    "conversation.microbe_formula_microbes_title",
                    substance=substance[:1].upper() + substance[1:],
                    label=tr("conversation.microbe_formula_kind_" + kind),
                    kinds=tr("conversation.microbe_formula_plural_" + kind),
                    count=len(chosen["microbes"]),
                ),
                *self._formula_notice(found),
                "",
            ]
            lines += [
                self._scored_line(
                    position,
                    f"**{microbe['name']}**",
                    microbe["score"],
                    microbe["articles"],
                    microbe["ref"],
                    microbe["measure"],
                )
                for position, microbe in enumerate(chosen["microbes"], 1)
            ]
            notices.append(text_message("assistant", "\n".join(lines)))
        return self._route_substance_content_top(
            operation, SUBSTANCE_SELECTION_TOP, substance[:80], notices
        )

    # The formula's answer: the totals, then the numbered substances, each with how many
    # microorganisms it covers and the products that hold most of it (the user, 2026-12-19: no
    # microorganism names). A number sent afterwards opens the substance's microorganisms and its
    # top of products.
    def _formula_lines(
        self, operation: SessionOperation, found: MicrobeFormula, kinds: str
    ) -> list[str]:
        substances = found["substances"]
        lines = [
            tr(
                "conversation.microbe_formula_title",
                label=tr("conversation.microbe_formula_kind_" + found["kind"]),
            ),
            *self._formula_notice(found),
            tr(
                "conversation.microbe_formula_summary",
                kinds=kinds[:1].upper() + kinds[1:],
                catalog=found["catalog"],
                with_data=found["withData"],
                covered=found["covered"],
                substances=len(substances),
            ),
            tr(
                "conversation.microbe_formula_mean",
                mean=number_text(found["meanScore"]),
                best=number_text(found["bestMeanScore"]),
            ),
            tr("conversation.microbe_formula_selection_hint", kinds=kinds),
            "",
        ]
        operation.snapshot.routing.top_substance_choices = tuple(
            substance["name"] for substance in substances
        )
        operation.snapshot.routing.top_substance_formula = found["kind"]
        for position, substance in enumerate(substances, 1):
            name = substance["name"]
            products = []
            for product in substance["products"]:
                shown = product["name"]
                latin = product["latin"]
                products.append(
                    tr(
                        "conversation.microbe_formula_product",
                        name=shown[:1].upper() + shown[1:],
                        latin=f"{latin.title()} "
                        if latin and latin.casefold() != shown.casefold()
                        else "",
                        amount=range_text(product["percentMin"], product["percentMax"]),
                        substance=name,
                    )
                )
            lines.append(
                tr(
                    "conversation.microbe_formula_entry",
                    position=position,
                    name=name[:1].upper() + name[1:],
                    kinds=kinds,
                    count=len(substance["microbes"]),
                    exclusive=substance["exclusive"],
                    mean=number_text(substance["meanScore"]),
                    products=", ".join(products),
                )
            )
        without = found["withoutData"]
        if without:
            lines += [
                "",
                tr(
                    "conversation.condition_formula_without_data"
                    if found["kind"] in CONDITION_FORMULA_KINDS
                    else "conversation.microbe_formula_without_data",
                    count=len(without),
                    names=", ".join(without),
                ),
            ]
        return lines

    def _route_top_herbs(
        self,
        operation: SessionOperation,
        decision: MessageClassification,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if decision.top_phage is not None:
            return self._route_phage_hosts(operation, decision.top_phage, notices)
        if decision.top_microbe is not None and decision.top_count is not None:
            return self._route_microbe_top(
                operation, decision.top_count, decision.top_microbe, notices
            )
        if decision.top_active_substances and decision.top_count is not None:
            if decision.needs_clarification:
                return self._ask_substances_category(operation, decision.top_count, notices)
            return self._route_active_substances_top(
                operation, decision.top_count, decision.top_category, notices
            )
        if decision.top_substance is not None and decision.top_count is not None:
            return self._route_substance_content_top(
                operation,
                decision.top_count,
                decision.top_substance,
                notices,
                decision.top_category,
            )
        if decision.top_property is not None and decision.top_count is not None:
            return self._route_substance_top(
                operation, decision.top_count, decision.top_property, notices
            )
        if decision.needs_clarification or decision.top_count is None:
            routing = operation.snapshot.routing
            routing.clarification = "top_plante"
            routing.top_count = decision.top_count
            routing.top_category = decision.top_category
            routing.top_clarification = decision.top_clarification
            routing.top_condition = decision.top_condition
            # Keep a requested disease filter even when category and disease are both
            # missing; a category-only reply must not accidentally execute a global top.
            routing.top_condition_required = (
                decision.top_condition is not None
                or decision.top_clarification == "condition"
                or bool(re.search(r"\b(pentru|contra|impotriva)\b", _normalize(routing.message)))
                or routing.top_condition_required
                and not re.search(r"\b(top|topul|primele|cele mai)\b", _normalize(routing.message))
            )
            clarification = (
                tr(
                    "conversation.choose_category",
                    categories="\n".join(
                        f"{position}. {label[:1].upper()}{label[1:]}"
                        for position, label in enumerate(category_labels().values(), 1)
                    ),
                )
                if decision.top_clarification == "category"
                else tr("conversation.herb_ranking_condition_question")
                if decision.top_clarification == "condition"
                else tr("conversation.herb_ranking_count_question")
            )
            notices.append(text_message("assistant", clarification))
        else:
            if (
                self.top_herbs_for_condition is None
                if decision.top_condition is not None
                else self.top_herbs is None
            ):
                raise ApplicationError(
                    "HERB_CATALOG_UNAVAILABLE",
                    tr("conversation.herb_catalog_unavailable"),
                    503,
                )
            condition_name = None
            result = None
            with operation_budget(self.budget(operation)):
                if decision.top_condition is not None:
                    assert self.top_herbs_for_condition is not None
                    result = self.top_herbs_for_condition(
                        decision.top_count, decision.top_category, decision.top_condition
                    )
                    herbs = result.get("herbs", [])
                else:
                    assert self.top_herbs is not None
                    herbs = self.top_herbs(decision.top_count, decision.top_category)
            self.store.checkpoint(operation)
            # Commit only after the budget's final checkpoint; committing inside its
            # context would make that checkpoint reject our own completed operation.
            if result is not None:
                if result["status"] != "found":
                    routing = operation.snapshot.routing
                    routing.clarification = "top_plante"
                    routing.top_count = decision.top_count
                    routing.top_category = decision.top_category
                    routing.top_condition = decision.top_condition
                    routing.top_clarification = "condition"
                    routing.top_condition_choices = tuple(result.get("choices", []))[:10]
                    routing.top_condition_required = True
                    clarification = (
                        tr(
                            "conversation.herb_ranking_condition_choices",
                            choices="\n".join(
                                f"{position}. {name}"
                                for position, name in enumerate(routing.top_condition_choices, 1)
                            ),
                        )
                        if routing.top_condition_choices
                        else tr("conversation.herb_ranking_condition_unknown")
                    )
                    notices.append(text_message("assistant", clarification))
                    return self._commit_route(operation, notices)
                condition_name = result["condition"]["name"]
            operation.snapshot.routing.top_condition_required = False
            label = (
                category_labels()[decision.top_category]
                if decision.top_category
                else tr("conversation.herb_ranking_condition_global_label")
                if condition_name is not None
                else global_top_label()
            )
            if not herbs:
                content = (
                    tr(
                        "conversation.herb_ranking_condition_empty",
                        label=label,
                        condition=condition_name,
                    )
                    if condition_name is not None
                    else tr("conversation.herb_ranking_empty", label=label)
                )
            else:
                lines = [
                    tr(
                        "conversation.herb_ranking_condition_title"
                        if condition_name is not None
                        else "conversation.herb_ranking_title",
                        count=len(herbs),
                        label=label,
                        **({"condition": condition_name} if condition_name is not None else {}),
                    ),
                    tr("conversation.herb_ranking_selection_hint"),
                    "",
                    tr("conversation.herb_ranking_condition_notice", condition=condition_name)
                    if condition_name is not None
                    else tr("conversation.herb_ranking_notice"),
                ]
                if len(herbs) < decision.top_count:
                    lines.append(
                        tr(
                            "conversation.herb_ranking_available",
                            count=len(herbs),
                            requested=decision.top_count,
                        )
                    )
                for position, herb in enumerate(herbs, 1):
                    aliases = (
                        tr(
                            "conversation.herb_regional_names",
                            aliases=", ".join(herb["ro_regional"]),
                        )
                        if herb["ro_regional"]
                        else ""
                    )
                    conditions = (
                        tr("conversation.condition_singular")
                        if herb["ranking"] == 1
                        else tr("conversation.condition_plural")
                    )
                    # N1 and N2 exist only for per-condition tops; zero counts are not shown.
                    title_fragments = herb.get("title_fragments", 0)
                    text_fragments = herb.get("text_fragments", 0)
                    fragments = (
                        tr(
                            "conversation.herb_ranking_title_fragments_"
                            + ("one" if title_fragments == 1 else "other"),
                            count=title_fragments,
                        )
                        if title_fragments
                        else ""
                    ) + (
                        tr(
                            "conversation.herb_ranking_text_fragments_"
                            + ("one" if text_fragments == 1 else "other"),
                            count=text_fragments,
                        )
                        if text_fragments
                        else ""
                    )
                    name = herb["ro"][:1].upper() + herb["ro"][1:]
                    latin = f" ({herb['latin'].title()})" if herb["latin"] else ""
                    with operation_budget(self.budget(operation)):
                        useful = tr("common.herb_useful_" + herb_agreement(herb["ro"]))
                    lines.append(
                        tr(
                            "conversation.herb_ranking_entry",
                            position=position,
                            name=name,
                            latin=latin,
                            count=herb["ranking"],
                            conditions=conditions,
                            fragments=fragments,
                            aliases=aliases,
                            useful=useful,
                        )
                    )
                content = "\n".join(lines)
                # Latin identifies a botanical row even when several species share its name.
                operation.snapshot.routing.top_herb_choices = tuple(
                    herb["latin"] or herb["ro"] for herb in herbs
                )
            notices.append(text_message("assistant", content))
        return self._commit_route(operation, notices)

    def _route_herb(
        self,
        operation: SessionOperation,
        decision: MessageClassification,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        routing = operation.snapshot.routing
        if decision.needs_clarification or not decision.herb_name:
            routing.clarification = "planta"
            notices.append(
                text_message(
                    "assistant",
                    tr("conversation.herb_name_question"),
                )
            )
        else:
            if self.herb_lookup is None:
                raise ApplicationError(
                    "HERB_CATALOG_UNAVAILABLE",
                    tr("conversation.herb_catalog_unavailable"),
                    503,
                )
            with operation_budget(self.budget(operation)):
                data = self.herb_lookup(decision.herb_name)
                agreement = (
                    herb_agreement(data["herbName"]) if data["status"] == "found" else "feminine"
                )
            self.store.checkpoint(operation)
            if data["status"] == "not_found":
                routing.clarification = "planta"
                notices.append(
                    text_message(
                        "assistant",
                        tr("conversation.herb_not_found"),
                    )
                )
            elif data["status"] == "ambiguous":
                routing.clarification = "planta"
                routing.herb_choices = tuple(data["choices"])
                notices.append(
                    text_message(
                        "assistant",
                        tr(
                            "conversation.herb_ambiguous",
                            choices="\n".join(
                                f"{position}. {name[:1].upper()}{name[1:]}"
                                for position, name in enumerate(routing.herb_choices, 1)
                            ),
                        ),
                    )
                )
            else:
                # What the substances level holds about the product, as the card's last section: a
                # model's knowledge, which the card labels so.
                composition: list[str] = []
                herb_id = data.get("herbId")
                if self.product_composition is not None and herb_id is not None:
                    with operation_budget(self.budget(operation)):
                        composition = self.product_composition(herb_id)
                    self.store.checkpoint(operation)
                notices.append(
                    {
                        "kind": "herb_conditions",
                        "role": "assistant",
                        **{k: v for k, v in data.items() if k != "status"},
                        "herbAgreement": agreement,
                        "composition": composition,
                    }
                )
        return self._commit_route(operation, notices)

    def _route_email(
        self,
        operation: SessionOperation,
        decision: MessageClassification,
        notices: list[dict[str, Any]],
    ) -> dict[str, Any]:
        routing = operation.snapshot.routing
        addresses = email_candidates(routing.message)
        # More '@' tokens than validated recipients includes malformed/multiple addresses.
        valid = len(addresses) == 1 and routing.message.count("@") == 1
        valid = valid and (decision.email_address is None or decision.email_address == addresses[0])
        if routing.report_id is None:
            notices.append(
                text_message(
                    "assistant",
                    tr("conversation.previous_report_missing"),
                )
            )
        elif decision.needs_clarification or not valid:
            routing.clarification = "email_raport"
            notices.append(
                text_message(
                    "assistant",
                    tr("conversation.email_recipient_question"),
                )
            )
        else:
            # Claim the message revision before the irreversible external call; retries never resend.
            routing.email_attempted = True
            result = self._commit_route(operation, notices)
            if result["cancelled"]:
                return result
            self.store.finish_operation(operation)
            email_operation = self.store.begin_operation(
                operation.session,
                "email",
                expected_revision=operation.snapshot.context_revision,
                report_id=routing.report_id,
            )
            try:
                if email_operation.snapshot.report is None:
                    delivered = self.store.commit_operation(
                        email_operation,
                        CommitChange(
                            messages=[
                                text_message(
                                    "assistant",
                                    tr("conversation.previous_report_unavailable"),
                                )
                            ]
                        ),
                    )
                else:
                    delivered = self.deliver_email(email_operation, addresses[0])
                result["messages"].extend(delivered.messages)
                for key in ("evictedSearchIds", "evictedReportIds", "evictedGroupIds"):
                    result[key].extend(delivered.as_dict()[key])
                result["cancelled"] = delivered.cancelled
                return result
            finally:
                self.store.finish_operation(email_operation)
        return self._commit_route(operation, notices)

    def condition(
        self, session: SessionData, expected_revision: int | None = None
    ) -> dict[str, Any]:
        try:
            operation = self.store.begin_operation(
                session, "condition", expected_revision=expected_revision
            )
        except OperationCancelled:
            return cancelled(startSearch=False)
        try:
            snapshot = operation.snapshot
            if snapshot.routing.message and (
                not snapshot.routing.classified or snapshot.routing.intent != "remedii"
            ):
                return {
                    **OperationResult().as_dict(),
                    "startSearch": snapshot.routing.intent == "diverse"
                    and snapshot.routing.start_search,
                }
            if not needs_condition_ai(snapshot.profile.health_problem, snapshot.search_signals):
                self.store.checkpoint(operation)
                return {**OperationResult().as_dict(), "startSearch": True}
            self.store.checkpoint(operation)
            resolved = resolve_query(snapshot.profile.health_problem)
            with operation_budget(self.budget(operation)):
                routed, result = self._identify_conditions(resolved)
            self.store.checkpoint(operation)
            profile = snapshot.profile
            profile.ai_conditions = copy.deepcopy(
                tuple(sorted((*routed.answers, *result.answers), key=lambda item: item["index"]))
            )
            messages, start_search = [], True
            if routed.identified or result.identified:
                for found, by_dossier in ((routed, True), (result, False)):
                    identified = (
                        condition_identified_message(
                            with_ai_conditions(resolved, found.answers),
                            snapshot.search_signals,
                            by_ai=not by_dossier,
                            by_dossier=by_dossier,
                        )
                        if found.identified
                        else None
                    )
                    if identified:
                        messages.append(identified)
            elif not snapshot.search_signals.without_conditions:
                messages.append(text_message("assistant", condition_not_identified_stops()))
                start_search = False
            else:
                messages.append(text_message("assistant", condition_not_identified_continues()))
            if start_search:
                messages.append(report_started_message(snapshot, self.retriever))
            committed = self.store.commit_operation(
                operation, CommitChange(messages=messages, profile=profile)
            )
            return {
                **committed.as_dict(),
                "startSearch": start_search and not committed.cancelled,
            }
        except OperationCancelled:
            return cancelled(startSearch=False)
        finally:
            self.store.finish_operation(operation)

    # The conditions of the segments the dictionary does not know: first the closest
    # condition dossiers (route_conditions), then the AI for the segments still without one, its
    # answers renumbered to the message's segments. The AI is not asked when every segment was
    # routed, and is asked exactly as before when routing is off or found nothing.
    def _identify_conditions(
        self, resolved: ResolvedQuery
    ) -> tuple[AIConditionResult, AIConditionResult]:
        routed = (
            self.route_conditions(resolved)
            if self.route_conditions is not None
            else AIConditionResult()
        )
        if not routed.identified:
            return routed, self.identify(resolved)
        found = {answer["index"] for answer in routed.answers}
        remaining = [
            (index, segment)
            for index, segment in enumerate(resolved.segments, start=1)
            if index not in found and not segment.conditions
        ]
        if not remaining:
            return routed, AIConditionResult()
        result = self.identify(ResolvedQuery(tuple(segment for _, segment in remaining)))
        answers = tuple(
            IdentifiedCondition(
                index=remaining[answer["index"] - 1][0],
                name=answer["name"],
                terms=list(answer["terms"]),
            )
            for answer in result.answers
            if 1 <= answer["index"] <= len(remaining)
        )
        return routed, replace(result, answers=answers)

    def search(self, session: SessionData, expected_revision: int | None = None) -> dict[str, Any]:
        try:
            operation = self.store.begin_operation(
                session, "search", expected_revision=expected_revision
            )
        except OperationCancelled:
            return cancelled()
        try:
            snapshot = operation.snapshot
            if snapshot.routing.message and (
                not snapshot.routing.classified
                or snapshot.routing.intent not in {"remedii", "diverse"}
                or not snapshot.routing.start_search
            ):
                raise ApplicationError(
                    "SEARCH_NOT_ALLOWED",
                    tr("conversation.search_not_allowed"),
                    409,
                )
            tree = getattr(self.retriever, "category_tree", None)
            if tree is not None:
                # Validate even when an unresolved A-only query exits before collect().
                category_selection(snapshot.selected_categories, tree)
            signals = snapshot.search_signals
            if (
                signals.conditions
                and not signals.without_conditions
                and not resolved_for(snapshot.profile).conditions
            ):
                return self.store.commit_operation(
                    operation,
                    CommitChange(
                        messages=[
                            text_message(
                                "assistant",
                                diverse_signals_message()
                                if snapshot.routing.intent == "diverse"
                                else condition_not_identified_stops(),
                            )
                        ]
                    ),
                ).as_dict()
            self.store.checkpoint(operation)
            with operation_budget(self.budget(operation)):
                evidence = self.retriever.collect(snapshot, self.content_budget())
            self.store.checkpoint(operation)
            if not evidence:
                committed = self.store.commit_operation(
                    operation,
                    CommitChange(
                        messages=[
                            text_message(
                                "assistant",
                                tr("conversation.no_fragments_general")
                                if snapshot.routing.intent == "diverse"
                                else tr("conversation.no_fragments_condition"),
                            )
                        ]
                    ),
                ).as_dict()
                return {
                    **committed,
                    "indexGeneration": getattr(evidence, "index_generation", None),
                    "removedCategoryIds": getattr(evidence, "removed_category_ids", []),
                }
            search_id = secrets.token_hex(6)
            search_intent = snapshot.routing.intent or "remedii"
            messages = [
                fragments_message(
                    search_id,
                    evidence,
                    signals,
                    partial(self.store.keep_excerpts, session) if restricted() else None,
                )
            ]
            if search_intent == "remedii":
                messages.append(generate_message(search_id))
            committed = self.store.commit_operation(
                operation,
                CommitChange(
                    messages=messages,
                    search=(
                        search_id,
                        PendingSearch(
                            profile=snapshot.profile.as_dict(),
                            evidence=dict(evidence),
                            signals=signals,
                            index_generation=getattr(evidence, "index_generation", None),
                            intent=search_intent,
                        ),
                    ),
                ),
            ).as_dict()
            return {
                **committed,
                "indexGeneration": getattr(evidence, "index_generation", None),
                "removedCategoryIds": getattr(evidence, "removed_category_ids", []),
            }
        except OperationCancelled:
            return cancelled()
        finally:
            self.store.finish_operation(operation)

    # Checks the written report's products against published studies. A skip or a failure
    # never loses the report: it is published without the studies, or with the ones found.
    def _check_studies(
        self,
        operation: SessionOperation,
        profile: ProfilePayload,
        sections: ValidatedReport,
        study_model: StudyModelSwitch | None,
    ) -> StudyReport | None:
        if self.validate_studies is None:
            return None
        payload = sections.section_payload()
        if not safety_labels(payload):
            return None
        self.store.generation_studies_start(operation)
        hooks = StudyHooks(
            checkpoint=lambda: self.store.studies_checkpoint(operation),
            time_left=lambda: operation.deadline - self.store.clock(),
            progress=lambda phase, done, total, sources: self.store.generation_studies(
                operation, phase, done, total, sources
            ),
            release_report_model=lambda: study_model.release() if study_model else None,
            prepare_study_model=lambda model, checkpoint: (
                study_model.prepare(model, checkpoint) if study_model else None
            ),
        )
        try:
            with operation_budget(self.budget(operation)):
                return self.validate_studies(profile, payload, hooks)
        except StudiesSkipped:
            return None
        except OperationCancelled:
            raise
        except Exception as exc:
            logger.error("report_stage_failed stage=checking_studies type=%s", type(exc).__name__)
            return StudyReport(incomplete=True)
        finally:
            self.store.generation_studies_end(operation)

    def generate(
        self,
        session: SessionData,
        search_id: str,
        min_score: int = 0,
        *,
        admitted: SessionOperation | None = None,
        study_model: StudyModelSwitch | None = None,
    ) -> OperationResult:
        validate_min_score(min_score)
        generation_started_at = self.store.clock()
        operation = admitted or self.store.begin_operation(session, "generate", search_id=search_id)
        try:
            snapshot = operation.snapshot
            search = snapshot.search
            assert search is not None
            profile, evidence = search.profile, evidence_above(search.evidence, min_score)
            if not evidence:
                return self.store.commit_operation(
                    operation,
                    CommitChange(
                        messages=[
                            {
                                **text_message("assistant", no_fragment_above_min_score()),
                                "generationSearchId": search_id,
                            }
                        ]
                    ),
                )
            self.store.generation_stage(operation, "generating")
            characters = sum(len(item["text"]) for item in evidence.values())
            usage = ReportUsage()
            try:
                with (
                    report_usage_scope(usage),
                    report_thinking_scope(self._learned_thinking_tokens()),
                    operation_budget(self.budget(operation)),
                    report_knowledge_scope(
                        self.report_knowledge(profile) if self.report_knowledge is not None else ""
                    ),
                ):
                    sections = self.ai.generate(
                        profile,
                        evidence,
                        self.report_ai_effort,
                        self.report_batch_max_chars,
                        self.report_batch_workers,
                        self.report_max_output_tokens,
                        self.report_thinking_tokens,
                    )
            finally:
                self._record_batch_usage(operation.operation_id, usage)
            self.store.generation_stage(operation, "validating")
            if not isinstance(sections, ValidatedReport):
                sections = validate_report(sections, evidence)
            studies = self._check_studies(operation, profile, sections, study_model)
            self.store.generation_stage(operation, "rendering_pdf")
            with operation_budget(self.budget(operation)):
                # One read shared by the PDF and the chat text, so both show the same messages.
                labels = safety_labels(sections.section_payload())
                herb_safety = (
                    self.report_herb_safety(labels) if self.report_herb_safety is not None else ()
                )
                ranking = (
                    self.report_ranking(sections.section_payload(), evidence)
                    if self.report_ranking is not None
                    else None
                )
                extra: dict[str, Any] = {}
                if studies is not None:
                    extra["studies"] = studies
                if ranking is not None:
                    extra["ranking"] = ranking
                report = self.pdf(profile, sections, evidence, min_score, herb_safety, **extra)
            self.store.generation_stage(operation, "publishing")
            self.store.checkpoint(operation)
            report_id = secrets.token_urlsafe(18)
            filename = report_filename(snapshot, profile)
            catalog_names = catalog_condition_names(profile)
            payload = sections.section_payload()
            elapsed_seconds = max(0, int(self.store.clock() - generation_started_at))
            download = download_message(
                snapshot, report_id, profile, prefix=self.settings.public_root_path
            )
            # The report is long: its download section stands both above and below it.
            messages = [
                download,
                text_message(
                    "assistant",
                    recommendation_text(
                        sections,
                        evidence,
                        elapsed_seconds=elapsed_seconds,
                        ai_model=self.report_model,
                        herb_safety=herb_safety,
                        studies=studies,
                        ranking=ranking,
                    ),
                ),
                dict(download),
                text_message("assistant", email_offer()),
            ]
            committed = self.store.commit_operation(
                operation,
                CommitChange(
                    messages=messages,
                    report=(
                        report_id,
                        StoredReport(report, filename, profile.get("health_problem", "")),
                    ),
                    partial=sections.partial,
                    validation_warnings=[
                        warning.model_dump(exclude_none=True)
                        for warning in sections.validationWarnings
                    ][:32],
                ),
            )
            if not committed.cancelled:
                duration_ms = max(0, round((self.store.clock() - generation_started_at) * 1000))
                if self.record_report_metrics is not None:
                    try:
                        metrics_id = self.record_report_metrics(
                            ReportMetrics(
                                medical_condition=", ".join(catalog_names),
                                min_score=min_score,
                                characters=characters,
                                ai_model=self.report_model_choice,
                                ai_effort=self.report_ai_effort,
                                duration=duration_ms,
                                max_batch_output_tokens=usage.max_output_tokens,
                                evidence=report_evidence_log(
                                    search.evidence,
                                    evidence.keys(),
                                    {
                                        token
                                        for items in payload.values()
                                        for item in items
                                        for token in item["evidence_ids"]
                                    },
                                ),
                            )
                        )
                        logger.info(
                            "report_metrics_persisted job_id=%s metrics_id=%s",
                            operation.operation_id,
                            metrics_id,
                        )
                    except Exception as exc:
                        # Publishing has succeeded; metrics failure must not undo the PDF.
                        logger.error(
                            "report_metrics_persistence_failed job_id=%s type=%s sqlstate=%s",
                            operation.operation_id,
                            type(exc).__name__,
                            getattr(exc, "sqlstate", None),
                        )
                committed = replace(
                    committed,
                    partial=sections.partial,
                    validation_warnings=[
                        warning.model_dump(exclude_none=True)
                        for warning in sections.validationWarnings
                    ],
                )
            return committed
        except OperationCancelled:
            return OperationResult(cancelled=True)
        except ApplicationError:
            raise
        except Exception as exc:
            logger.error("report_stage_failed stage=generate type=%s", type(exc).__name__)
            if admitted is not None:
                raise
            reply = (
                tr("conversation.ai_unavailable")
                if isinstance(exc, AIUnavailable)
                else tr("conversation.report_failed")
            )
            return self.store.commit_operation(
                operation,
                CommitChange(
                    messages=[
                        {
                            **text_message("assistant", reply),
                            "generationSearchId": search_id,
                        }
                    ]
                ),
            )
        finally:
            if admitted is None:
                self.store.finish_operation(operation)
