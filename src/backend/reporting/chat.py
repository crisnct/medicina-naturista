"""Reusable conversation rendering and structured chat-message builders.

Every chat message is a small JSON-serializable dict, distinguished by its
"kind": "text" (plain assistant/user text), "fragments" (the retrieval
results shown before generation), "generate" (the "Generează raportul" call to
action for one search) or "download" (the finished PDF link). The frontend
renders each kind as its own component; nothing here produces HTML.
"""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

from backend.ai.fragment_highlights import display_text
from backend.ai.report_validation import ValidatedReport, partial_notice
from backend.ai.search import (
    ALL_SIGNALS,
    EVIDENCE_HEADING_SEPARATOR,
    SearchSignals,
    evidence_heading_prefix,
)
from backend.config import settings
from backend.core.contracts import (
    ProfilePayload,
    ReportHerbSafety,
    ReportRanking,
    StudyReport,
)
from backend.core.excerpts import KeepExcerpts, limit_panel
from backend.core.models import SessionData, SessionSnapshot
from backend.core.texts import tr
from backend.reporting.pdf import (
    bibliography_label,
    build_reference_index,
    nutrition_display_groups,
    report_title,
    sort_sections_by_relevance,
)
from backend.reporting.recommendations import (
    attach_herb_benefit_counts,
    safety_message_text,
    warning_entries,
)
from backend.reporting.studies import (
    item_studies,
    study_label,
    study_reference_index,
    study_summary,
    study_verdict_label,
    supporting_numbers,
)


# Build a plain text chat message.
def text(role: str, content: str) -> dict[str, Any]:
    return {"role": role, "kind": "text", "content": content}


def generate_label() -> str:
    return tr("report.generate_label")


# Build the "Generează raportul" call-to-action message for one search.
def generate_message(search_id: str, busy: bool = False) -> dict[str, Any]:
    return {"role": "assistant", "kind": "generate", "searchId": search_id, "busy": busy}


# Replace (or, with replacements=None, remove) the message holding one
# search's "generate" call to action, splicing `replacements` in its place so
# they land exactly where the removed message was — keeping chronological
# order. Looks the message up by its typed searchId field, not by scanning
# text for a marker.
def replace_generate_message(
    session: SessionData,
    search_id: str,
    replacements: list[dict[str, Any]] | None,
) -> None:
    for index, message in enumerate(session.history):
        if message.get("kind") == "generate" and message.get("searchId") == search_id:
            session.history[index : index + 1] = replacements or []
            return


# Convert the health problem into a safe downloadable PDF filename.
def report_filename(
    session: SessionData | SessionSnapshot, profile: ProfilePayload | None = None
) -> str:
    title = report_title(dict(profile if profile is not None else session.profile.as_dict()))
    safe = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "-", title)
    safe = re.sub(r"\s+", " ", safe).strip(" .")
    return f"{safe or tr('report.filename_fallback')}.pdf"


# Build the session-scoped download message for the generated PDF.
def download_message(
    session: SessionData | SessionSnapshot,
    report_id: str | None = None,
    profile: ProfilePayload | None = None,
    *,
    prefix: str | None = None,
) -> dict[str, Any]:
    report_id = report_id or session.report_id
    if not report_id:
        return text("assistant", "")
    # Kept behind an env var read here (not cached Settings) so a reverse
    # proxy that mounts the app under a sub-path (see PUBLIC_ROOT_PATH in the
    # deployment environment) can be changed without a restart, and so
    # tests can monkeypatch it around a single call.
    if prefix is None:
        prefix = os.getenv("PUBLIC_ROOT_PATH", os.getenv("GRADIO_ROOT_PATH", "")).rstrip("/")
    url = f"{prefix}/api/reports/{quote(session.tab_id, safe='')}/{quote(report_id, safe='')}"
    filename = report_filename(session, profile)
    return {
        "role": "assistant",
        "kind": "download",
        "reportId": report_id,
        "url": url,
        "filename": filename,
    }


# Collapse a fragment's whitespace/newlines into single spaces for display.
# The administrator's panel shows the fragment's full text, untruncated — every
# match (like a single incidental word deep in a long fragment) needs to be
# visible, not hidden behind a preview cutoff. Everyone else gets an excerpt
# (core/excerpts.py), cut here, on the server.
def normalize_text(text: str) -> str:
    return display_text(text)


# The length of the heading part (its label included) in a fragment's displayed evidence text,
# 0 without a heading: Retriever._context() writes it in front of the indexed text.
def _heading_length(text: str) -> int:
    if not text.startswith(evidence_heading_prefix()):
        return 0
    heading, separator, _ = text.partition(EVIDENCE_HEADING_SEPARATOR)
    return len(display_text(heading)) if separator else 0


# Romanian label for a fragment's provenance, built from the found_by_<signal>
# booleans set by ai/search.py's rank() (propagated via Retriever.collect()).
# Shown next to the relevance score so the patient can see when a result was an
# exact lexical match. There is no semantic label: every fragment is ranked
# semantically, so it would appear on all of them. Adding a selective signal
# later only means adding one more (label, flag) pair to _match_type_signals.
def _match_type_signals() -> tuple[tuple[str, str], ...]:
    return ((tr("report.lexical_match"), "found_by_lexical"),)


def match_type_label(item: dict) -> str:
    found_labels = [label for label, key in _match_type_signals() if item.get(key)]
    if not found_labels:
        return ""
    return tr("report.match_prefix") + tr("report.list_conjunction").join(found_labels)


# Where the condition the patient named was found in a fragment: "title" (P1,
# the fragment's own title), "text" (P2, its text) or None when neither.
def condition_match(item: dict) -> str | None:
    if item.get("condition_in_title"):
        return "title"
    if item.get("condition_in_text"):
        return "text"
    return None


# Build the structured "fragments found" message shown before the patient
# decides to send them to the AI — a single flat list, sorted by relevance
# score (evidence's raw "score" field, from Retriever.collect()), descending.
# `signals` are the ones the search was scored with; they travel in the message
# so the panel hides the score components and filters of the signals that were
# off (and keep doing so when the patient changes the choice for a later search).
# With `keep` (the session's kept excerpts) every fragment is cut to its excerpt.
def fragments_message(
    search_id: str,
    evidence: dict,
    signals: SearchSignals = ALL_SIGNALS,
    keep: KeepExcerpts | None = None,
) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    heading_lengths: list[int] = []
    all_documents: set[str] = set()
    for item in evidence.values():
        document = item["source"].split(":", 1)[0].removeprefix("documents/")
        all_documents.add(document)
        heading_lengths.append(_heading_length(item["text"]))
        entries.append(
            {
                "document": document,
                "text": normalize_text(item["text"]),
                "charactersCount": len(item["text"]),
                "score": item.get("score", float("-inf")),
                "relevancePercent": item.get("relevance_percent"),
                "semanticSimilarity": item.get("semantic_similarity"),
                "semanticRank": item.get("semantic_rank"),
                "lexicalRank": item.get("lexical_rank"),
                "questionRank": item.get("question_rank"),
                "lexicalPercent": item.get("lexical_percent"),
                "conditionMatch": condition_match(item),
                "matchLabel": match_type_label(item),
                "foundByLexical": bool(item.get("found_by_lexical")),
                "highlights": item.get("highlights", []),
            }
        )
    if keep is not None:
        limit_panel(entries, heading_lengths, keep)
    entries.sort(key=lambda entry: entry["score"], reverse=True)
    for entry in entries:
        del entry["score"]
    return {
        "role": "assistant",
        "kind": "fragments",
        "searchId": search_id,
        "signals": {
            "conditions": signals.conditions,
            "lexical": signals.lexical,
            "semantic": signals.semantic,
            "questions": signals.questions,
            "dreamQuestions": signals.dream_questions,
        },
        # The search kept no fragment below this cosine similarity, so the panel offers no filter value under it.
        "minSemanticSimilarity": settings.search_min_semantic_similarity,
        # BM25 scores this close (relative) share a lexical rank: the smallest value the panel offers.
        "lexicalTieTolerance": settings.search_lexical_tie_tolerance,
        "indexGeneration": getattr(evidence, "index_generation", None),
        "removedCategoryIds": getattr(evidence, "removed_category_ids", []),
        "fragmentsCount": len(evidence),
        "documentsCount": len(all_documents),
        "fragments": entries,
    }


# Append a chat message while keeping history bounded to recent entries.
def append(session: SessionData, message: dict[str, Any]) -> None:
    session.history.append(message)
    if len(session.history) > 60:
        session.history = session.history[-60:]


# Add an assistant question to both the visible history and the profile transcript.
def ask(session: SessionData, question: str) -> None:
    append(session, text("assistant", question))
    session.profile.add_transcript("assistant", question)


# Render report sections and bibliography as the textual chatbot response.
# Kept as one Markdown-flavoured string (rendered by the frontend), rather
# than a fully structured payload, since the section/nutrition/citation
# formatting rules here are shared with reporting/pdf.py's own numbering.
def recommendation_text(
    sections: ValidatedReport | dict,
    evidence: dict,
    *,
    elapsed_seconds: int | None = None,
    ai_model: str | None = None,
    include_ready_message: bool = True,
    herb_safety: Sequence[ReportHerbSafety] = (),
    studies: StudyReport | None = None,
    ranking: ReportRanking | None = None,
) -> str:
    partial = isinstance(sections, ValidatedReport) and sections.partial
    if isinstance(sections, ValidatedReport):
        sections = sections.section_payload()
    labels = (
        ("uz_intern", tr("report.internal_use")),
        ("nutritie", tr("report.nutrition")),
        ("uz_extern", tr("report.external_use")),
        ("alte_recomandari", tr("report.other_recommendations_chat")),
        ("atentionari", tr("report.warnings")),
    )
    # The same order as the PDF; a batch preview has no ranking and sorts by relevance alone.
    fragments = None
    if ranking is not None:
        sections = attach_herb_benefit_counts(sections, ranking.herb_scores)
        fragments = ranking.product_fragments
    sections = sort_sections_by_relevance(sections, evidence, fragments, studies)
    reference_numbers, references = build_reference_index(sections, evidence)
    study_numbers, study_references = study_reference_index(sections, studies, len(references) + 1)
    ready_message = tr("report.ready")
    if elapsed_seconds is not None:
        minutes, seconds = divmod(elapsed_seconds, 60)
        minute_label = tr("report.minute_singular") if minutes == 1 else tr("report.minute_plural")
        second_label = tr("report.second_singular") if seconds == 1 else tr("report.second_plural")
        ready_message += tr(
            "report.duration_summary",
            minutes=minutes,
            minute_label=minute_label,
            seconds=seconds,
            second_label=second_label,
        )
    if ai_model:
        ready_message += tr("report.model_suffix", model=ai_model)
    lines = (
        [tr("report.ready_summary", ready_message=ready_message)] if include_ready_message else []
    )
    if partial:
        lines.append(partial_notice())
    if studies is not None and studies.incomplete:
        lines.append(tr("report.study_incomplete"))
    found = False
    # Warnings follow the bibliography, as in the PDF.
    warning_lines: list[str] = []
    for key, label in labels:
        items = sections.get(key) or []
        if not items and not (key == "atentionari" and herb_safety):
            continue
        found = True
        if key == "atentionari":
            warning_lines.append(f"\n{label}:")
            for entry in warning_entries(items, herb_safety):
                if isinstance(entry, ReportHerbSafety):
                    warning_lines.append(f"• **{entry.title}**")
                    warning_lines.extend(
                        f"    {safety_message_text(kind, message)}"
                        for kind, message in entry.messages
                    )
                    continue
                citations = [
                    evidence[token]["source"]
                    for token in entry.get("evidence_ids", [])
                    if token in evidence
                ]
                numbers = list(dict.fromkeys(reference_numbers[source] for source in citations))
                markers = " ".join(f"[{number}]" for number in numbers)
                warning_lines.append(f"• {entry['text']} {markers}".rstrip())
            continue
        lines.append(f"\n{label}:")
        if key == "nutritie":
            for nutrition_key, nutrition_label, nutrition_items in nutrition_display_groups(items):
                formatted_items = []
                for item in nutrition_items:
                    citations = [
                        evidence[token]["source"]
                        for token in item.get("evidence_ids", [])
                        if token in evidence
                    ]
                    unique_numbers = list(
                        dict.fromkeys(reference_numbers[source] for source in citations)
                    )
                    markers = " ".join(f"[{number}]" for number in unique_numbers)
                    formatted_items.append(f"{item['text']} {markers}".rstrip())
                if nutrition_key == "recipes":
                    lines.append(f"**• {nutrition_label}:**")
                    if not formatted_items:
                        lines.append("    -")
                    else:
                        lines.extend(f"    - {item}" for item in formatted_items)
                    continue
                content = "; ".join(formatted_items) if formatted_items else "-"
                lines.append(f"**• {nutrition_label}:** {content}")
            continue
        for item in items:
            citations = [
                evidence[token]["source"]
                for token in item.get("evidence_ids", [])
                if token in evidence
            ]
            unique_numbers = list(dict.fromkeys(reference_numbers[source] for source in citations))
            markers = " ".join(f"[{number}]" for number in unique_numbers)
            line = f"• {item['text']} {markers}".rstrip()
            checked = item_studies(studies, key, item)
            if checked and checked.validated:
                # `==…==` is the chat's red label (frontend lib/inlineMarkdown).
                line += f" =={tr('report.study_validated_chip')}=="
            lines.append(line)
            if numbers := supporting_numbers(checked, study_numbers):
                cited = " ".join(f"[{number}]" for number in numbers)
                lines.append(f"    {tr('report.study_reference', numbers=cited)}")
    if not found:
        lines.append(tr("report.recommendations_empty"))
    if references or study_references:
        lines.append(tr("report.bibliography_chat"))
        lines.extend(
            f"{number} - {bibliography_label(source)}"
            for number, source in enumerate(references, start=1)
        )
        for number, reference in enumerate(study_references, start=len(references) + 1):
            links = " ".join(f"[{source}]({url})" for source, url in reference.article.links)
            lines.append(f"{number} - {study_label(reference.article)} {links}")
            for product, finding in reference.verdicts:
                summary = study_summary(finding)
                lines.append(
                    f"    {product} — {study_verdict_label(finding)}"
                    + (f": {summary}" if summary else "")
                )
    lines.extend(warning_lines)
    return "\n".join(lines)
