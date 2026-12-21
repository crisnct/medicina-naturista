"""The warnings the chat attaches to a dossier when it is read (plan N5).

A dossier stores no warning, so no model of the themes, links, dreams or report is given one and a
new run of the rankings or the safety lists does not make the dossiers old. When a condition's or a
product's dossier is shown, the current published runs give its warnings: the products the sources
prohibit in a condition (the rankings), and a product's prohibitions (the rankings) and safety
messages (the safety lists, a model's own knowledge or a documentary source, each in its own
labelled section).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from psycopg import Connection

from backend.ai.herb_caution_repository import active_caution_run
from backend.ai.herb_product_safety_repository import active_product_safety_run
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.herb_run_cache import active_run
from backend.ai.herb_safety import product_safety_messages
from backend.ai.knowledge_dossier_body import Section, section, text_node
from backend.config import settings
from backend.core.errors import ApplicationError
from backend.core.language import current_language
from backend.core.texts import tr

SAFETY_PREFIX = {
    "warning": "report.herb_safety_warning_prefix",
    "contraindication": "report.herb_safety_contraindication_prefix",
    "interaction": "report.herb_safety_interaction_prefix",
}
# A product's safety messages by origin: (origin, the section's part, the note under its title).
SAFETY_SECTIONS = (
    ("model", "safety_messages", "interface.herb_warnings_ai_note"),
    ("source", "safety_source_messages", "interface.herb_warnings_source_note"),
)


def _condition_column() -> str:
    return "mc.en" if current_language() == "en" else "mc.name"


def _recommended(recommended: bool) -> str:
    return tr("conversation.knowledge_dossier_prohibited_recommended") if recommended else ""


def _caution_run(connection: Connection) -> tuple[str | None, str | None]:
    try:
        positive = active_run(connection, settings)
    except ApplicationError:
        return None, None
    caution, _status = active_caution_run(connection, positive)
    return positive, caution


def _condition_warnings(connection: Connection, name: str) -> list[Section]:
    _positive, caution = _caution_run(connection)
    if caution is None:
        return []
    herbs = {herb.id: herb.ro for herb in catalog_snapshot(connection).catalog.herbs}
    rows = connection.execute(
        """
        SELECT p.herb_id, p.prohibition_count, p.has_recommendation
        FROM herb_caution_pairs p JOIN medical_conditions mc ON mc.id = p.medical_condition_id
        WHERE p.run_id = %s AND mc.name = %s AND p.prohibition_count > 0
        ORDER BY p.prohibition_count DESC, p.herb_id
        """,
        (caution, name),
    ).fetchall()
    nodes = [
        text_node(
            tr("conversation.knowledge_dossier_prohibited", name=herbs[herb_id], count=int(count))
            + _recommended(bool(recommended)),
            prohibited=herbs[herb_id],
            fragments=int(count),
            recommended=bool(recommended),
        )
        for herb_id, count, recommended in rows
        if herb_id in herbs
    ]
    if not nodes:
        return []
    return [section(tr("conversation.knowledge_dossier_avoid"), nodes, part="avoid")]


def _product_warnings(connection: Connection, herb_id: int) -> list[Section]:
    sections: list[Section] = []
    positive, caution = _caution_run(connection)
    if caution is not None:
        rows = connection.execute(
            f"""
            SELECT {_condition_column()}, p.has_recommendation OR COALESCE(
                hp.positive_count > 0 OR hp.mixed_count > 0, false)
            FROM herb_caution_pairs p JOIN medical_conditions mc ON mc.id = p.medical_condition_id
            LEFT JOIN herb_positive_pairs hp ON hp.run_id = %s AND hp.herb_id = p.herb_id
                AND hp.medical_condition_id = p.medical_condition_id
            WHERE p.run_id = %s AND p.herb_id = %s AND p.prohibition_count > 0
            ORDER BY {_condition_column()}, mc.id
            """,
            (positive, caution, herb_id),
        ).fetchall()
        nodes = [
            text_node(
                tr("conversation.knowledge_dossier_product_prohibited", name=str(name))
                + _recommended(bool(recommended)),
                prohibited=str(name),
                recommended=bool(recommended),
            )
            for name, recommended in rows
        ]
        if nodes:
            sections.append(
                section(tr("conversation.knowledge_dossier_product_safety"), nodes, part="safety")
            )
    safety_run, _status = active_product_safety_run(connection, settings)
    if safety_run is not None:
        messages = product_safety_messages(connection, safety_run, [herb_id]).get(herb_id, [])
        sections += [
            section(
                tr("interface.herb_warnings_title"),
                [
                    text_node(f"{tr(SAFETY_PREFIX[kind])}: {problem}", message=kind)
                    for kind, problem, message_origin in messages
                    if message_origin == origin
                ],
                part=part,
                origin=origin,
                note=tr(note),
            )
            for origin, part, note in SAFETY_SECTIONS
            if any(message_origin == origin for _kind, _problem, message_origin in messages)
        ]
    return sections


def dossier_warnings(
    connection: Connection, subject_key: str, attributes: Mapping[str, Any]
) -> list[Section]:
    """The warnings of a condition's or a product's dossier; none for any other item."""
    subject_type = attributes.get("subject_type")
    if subject_type == "condition" and subject_key.startswith("condition:"):
        return _condition_warnings(connection, subject_key.split(":", 1)[1])
    herb_id = attributes.get("herb_id")
    if subject_type == "herb" and isinstance(herb_id, int):
        return _product_warnings(connection, herb_id)
    return []
