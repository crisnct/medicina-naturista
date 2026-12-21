"""What the published facts and links hold about the nodes of one entity: the reads that the details of
a microorganism and of a substance share (plans 2026-12-18-detalii-despre-microorganism.md and
2026-12-21-detalii-despre-substanta.md).

Both work on a list of node keys and only read; the entity decides which nodes stand for it.
"""

from __future__ import annotations

from psycopg import Connection

from backend.core.contracts import FactEdge
from backend.core.language import RANKING_LANGUAGE
from backend.core.learning import LINKS_LEVEL, Level

_LINK_KINDS = ("connection", "hypothesis")


def active_run(connection: Connection, level: Level) -> int | None:
    row = connection.execute(
        "SELECT run_id FROM knowledge_runs WHERE is_active AND level = %s AND language = %s",
        (level, RANKING_LANGUAGE),
    ).fetchone()
    return int(row[0]) if row else None


# What the facts of a run say about the nodes: one entry per edge, with the claims for and against
# it summed over the nodes.
def edges(connection: Connection, run_id: int | None, keys: list[str]) -> list[FactEdge]:
    if run_id is None or not keys:
        return []
    found: dict[tuple[str, str, str], list[int]] = {}
    for src, relation, dst, support, against in connection.execute(
        """
        SELECT src_key, relation, dst_key, support_count, against_count
        FROM kg_edges
        WHERE run_id = %s AND (src_key = ANY(%s) OR dst_key = ANY(%s))
        """,
        (run_id, keys, keys),
    ).fetchall():
        # An edge between two nodes of the same entity says nothing.
        if src in keys and dst in keys:
            continue
        direction, other = ("out", dst) if src in keys else ("in", src)
        totals = found.setdefault((str(relation), direction, other.split(":", 1)[-1]), [0, 0])
        totals[0] += int(support)
        totals[1] += int(against)
    return [
        {
            "relation": relation,
            "direction": "out" if direction == "out" else "in",
            "other": other,
            "support": totals[0],
            "against": totals[1],
        }
        for (relation, direction, other), totals in sorted(
            found.items(), key=lambda item: (item[0][0], item[0][1], -item[1][0], item[0][2])
        )
    ]


def _like_patterns(keys: list[str]) -> list[str]:
    return [
        '%"' + key.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + '"%'
        for key in keys
    ]


# The links' connections and hypotheses whose chain passes through one of the nodes. The links keep
# the nodes only in `attributes`, so the count is the items naming a key there, a different set
# from the items that name the entity in their text.
def link_counts(connection: Connection, keys: list[str]) -> tuple[int | None, int | None]:
    run_id = active_run(connection, LINKS_LEVEL)
    if run_id is None:
        return None, None
    counts = {
        str(kind): int(count)
        for kind, count in connection.execute(
            """
            SELECT kind, count(*) FROM knowledge_items
            WHERE run_id = %s AND kind = ANY(%s) AND attributes::text LIKE ANY(%s)
            GROUP BY kind
            """,
            (run_id, list(_LINK_KINDS), _like_patterns(keys)),
        ).fetchall()
    }
    return int(counts.get("connection", 0)), int(counts.get("hypothesis", 0))
