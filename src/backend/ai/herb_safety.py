"""Read published safety messages (the model's and the documentary source's); consultation never
invokes a model."""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Sequence
from typing import Literal, cast

import psycopg
from psycopg import Connection
from psycopg_pool import PoolTimeout

from backend.ai.herb_association_rules import NameMatcher
from backend.ai.herb_product_safety_repository import (
    ProductSafetyRepository as SafetyRepository,
)
from backend.ai.herb_product_safety_repository import (
    active_product_safety_run as active_safety_run,
)
from backend.ai.herb_product_safety_repository import unavailable, valid_products
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.herbs import Herb
from backend.ai.index_state import IndexUnavailable
from backend.config import Settings
from backend.config import settings as default_settings
from backend.core.contracts import (
    HerbCautionStatus,
    HerbHighlight,
    HerbSafetyEvidencePage,
    HerbSafetyKind,
    HerbSafetyPage,
    ReportHerbSafety,
    ReportSafetyKind,
    SafetyOrigin,
)
from backend.core.errors import ApplicationError
from backend.core.language import current_language
from backend.core.texts import tr

PAGE_SIZE = 20

# A product's messages as one list: the active generation's (the model's) and the documentary
# source's (herb_safety_source_messages, migration 066), which no generation owns. Both are read
# only once the caller holds the active, ready generation of the language, so the source messages
# appear and disappear with it. The model's messages of a product count only while its list is
# still valid (`valid`, herb_product_safety_repository.valid_products); the source ones do not depend
# on it (plan 2026-12-11, D3). The source ids are prefixed so that they never equal a model id.
MESSAGES_SQL = (
    "SELECT herb_id,message_id,message_type,problem,'model' AS origin FROM herb_safety_messages "
    "WHERE run_id=%(run)s AND herb_id=ANY(%(herbs)s) AND herb_id=ANY(%(valid)s) "
    "UNION ALL SELECT herb_id,'source-'||message_id,message_type,problem,'source' "
    "FROM herb_safety_source_messages_by_language "
    "WHERE language=%(language)s AND herb_id=ANY(%(herbs)s)"
)
KIND_ORDER = "CASE message_type WHEN 'warning' THEN 0 WHEN 'contraindication' THEN 1 ELSE 2 END"

logger = logging.getLogger("naturist.herbs")


def require_run(connection: Connection, run_id: str, settings: Settings) -> None:
    active, status = active_safety_run(connection, settings)
    if active is None:
        raise unavailable(status == "stale")
    if active != run_id:
        raise unavailable(True)


def source_unavailable() -> ApplicationError:
    return ApplicationError("HERB_SAFETY_UNAVAILABLE", tr("errors.herb_safety_unavailable"), 404)


def lookup_herb_safety(
    herb_id: int, run_id: str, *, offset: int = 0, settings: Settings = default_settings
) -> HerbSafetyPage:
    try:
        with SafetyRepository().transaction() as connection:
            require_run(connection, run_id, settings)
            valid = valid_products(connection, run_id)
            parameters = {
                "run": run_id,
                "herbs": [herb_id],
                "valid": list(valid),
                "language": current_language(),
            }
            total = connection.execute(
                f"SELECT count(*) FROM ({MESSAGES_SQL}) AS messages", parameters
            ).fetchone()
            analysis = connection.execute(
                "SELECT status FROM herb_product_safety_results WHERE run_id=%s AND herb_id=%s",
                (run_id, herb_id),
            ).fetchone()
            rows = connection.execute(
                f"SELECT message_id,problem,message_type,origin FROM ({MESSAGES_SQL}) AS messages "
                f"ORDER BY {KIND_ORDER},problem,message_id LIMIT %(limit)s OFFSET %(offset)s",
                {**parameters, "limit": PAGE_SIZE, "offset": offset},
            ).fetchall()
            assert total is not None
            status: HerbCautionStatus
            if herb_id in valid:
                if analysis is None:
                    raise unavailable(True)
                status = "ready" if analysis[0] == "complete" else "partial"
            elif total[0]:
                status = "partial"
            else:
                raise unavailable(True)
            return {
                "herbId": herb_id,
                "safetyRunId": run_id,
                "warningsStatus": status,
                "warningsCount": total[0],
                "warnings": [
                    {
                        "id": identifier,
                        "text": text,
                        "kind": kind,
                        "origin": cast(SafetyOrigin, origin),
                        "partners": [],
                        "sourcesCount": 0,
                    }
                    for identifier, text, kind, origin in rows
                ],
                "nextOffset": offset + len(rows)
                if rows and offset + len(rows) < total[0]
                else None,
            }
    except (psycopg.Error, PoolTimeout):
        raise ApplicationError(
            "HERB_SAFETY_UNAVAILABLE", tr("errors.herb_safety_unavailable"), 503
        ) from None


def _capitalized(name: str) -> str:
    return name[:1].upper() + name[1:]


# The catalog stores lowercase names. The report capitalizes the product name and the Latin
# genus (the species epithet stays lowercase) and names the product once when both are equal.
def report_herb_title(herb: Herb) -> str:
    name = (herb.en or herb.latin or herb.ro) if current_language() == "en" else herb.ro
    title = _capitalized(name)
    if herb.latin and herb.latin.casefold() != name.casefold():
        title += f" ({_capitalized(herb.latin)})"
    return title


# The published safety messages of the products (warnings, then contraindications, then
# interactions), as the report and the chat show them, each with its origin: the model's own
# knowledge or a documentary source, never the corpus. The level 4 dossiers attach them verbatim,
# labelled by origin, and never give them to the dossier's model (plan section 26).
def product_safety_messages(
    connection: Connection, run_id: str, herb_ids: Sequence[int]
) -> dict[int, list[tuple[HerbSafetyKind, str, SafetyOrigin]]]:
    rows = connection.execute(
        f"SELECT herb_id,message_type,problem,origin FROM ({MESSAGES_SQL}) AS messages "
        f"ORDER BY herb_id,{KIND_ORDER},problem,message_id",
        {
            "run": run_id,
            "herbs": list(herb_ids),
            "valid": list(valid_products(connection, run_id)),
            "language": current_language(),
        },
    ).fetchall()
    messages: dict[int, list[tuple[HerbSafetyKind, str, SafetyOrigin]]] = {}
    for herb_id, kind, problem, origin in rows:
        messages.setdefault(herb_id, []).append(
            (cast(HerbSafetyKind, kind), problem, cast(SafetyOrigin, origin))
        )
    return messages


# Every catalog product named by a report label, once, with its messages from the active
# generation of the current language. The report must not fail for these extra items, so an
# unavailable database or generation yields none.
def load_report_herb_safety(
    labels: Sequence[str], *, settings: Settings = default_settings
) -> tuple[ReportHerbSafety, ...]:
    if not labels:
        return ()
    try:
        with SafetyRepository().transaction() as connection:
            run_id, _ = active_safety_run(connection, settings)
            if run_id is None:
                return ()
            catalog = catalog_snapshot(connection).catalog
            herbs = {
                herb.id: herb for label in dict.fromkeys(labels) for herb in catalog.mentions(label)
            }
            if not herbs:
                return ()
            messages = product_safety_messages(connection, run_id, list(herbs))
    except (psycopg.Error, PoolTimeout, IndexUnavailable) as error:
        logger.error("report_herb_safety_unavailable error_type=%s", type(error).__name__)
        return ()
    return tuple(
        ReportHerbSafety(
            report_herb_title(herbs[herb_id]),
            tuple(
                (cast(ReportSafetyKind, f"source_{kind}" if origin == "source" else kind), text)
                for kind, text, origin in items
            ),
        )
        for herb_id, items in messages.items()
    )


# A warning highlight may contain a product highlight; emit non-overlapping code-point spans.
def warning_highlights(
    text: str, matcher: NameMatcher, quotes: list[tuple[int, int]]
) -> list[HerbHighlight]:
    events: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for index, spans in enumerate((list(span for span, _ in matcher.spans(text)), quotes)):
        for start, end in spans:
            if 0 <= start < end <= len(text):
                events[start][index] += 1
                events[end][index] -= 1
    counts = [0, 0]
    previous = 0
    result: list[HerbHighlight] = []
    for position, delta in sorted(events.items()):
        if previous < position and any(counts):
            kind: Literal["herb", "warning"] = "herb" if counts[0] else "warning"
            if result and result[-1]["kind"] == kind and result[-1]["end"] == previous:
                result[-1]["end"] = position
            else:
                result.append({"start": previous, "end": position, "kind": kind})
        counts = [count + change for count, change in zip(counts, delta, strict=True)]
        previous = position
    return result


def lookup_herb_safety_evidence(
    herb_id: int,
    run_id: str,
    *,
    warning_id: str,
    offset: int = 0,
    settings: Settings = default_settings,
) -> HerbSafetyEvidencePage:
    # Model knowledge has no local evidence; the legacy authenticated route must not invent it.
    raise source_unavailable()
