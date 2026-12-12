"""Which English fragments show a Romanian piece of evidence (plan 2026-12-11, P2).

A Romanian and an English document are a pair when their file names match without directories and
extensions (a name used twice in one language pairs with nothing), and aligned only when both end on
the same indexed line: the translation keeps the lines, so the same line range is the same passage.
"""

from __future__ import annotations

from psycopg import Connection

_DOCUMENTS = r"""
SELECT stem, min(path) AS path, min(last) AS last FROM (
    SELECT source_relative_path AS path, max(line_end) AS last,
        lower(regexp_replace(regexp_replace(source_relative_path, '^.*/', ''),
            '(\.(md|pdf|docx?|gdoc|txt|rtf|epub|odt|html?))+$', '', 'i')) AS stem
    FROM chunks WHERE language = %s GROUP BY source_relative_path
) documents
GROUP BY stem HAVING count(*) = 1
"""


# Replaces the run's alignment, inside the transaction that publishes it.
def align_english(connection: Connection, run_id: str) -> int:
    connection.execute("DELETE FROM herb_positive_alignment WHERE run_id=%s", (run_id,))
    cursor = connection.execute(
        "INSERT INTO herb_positive_alignment (run_id, chunk_id, english_chunk_id) "
        f"WITH ro AS ({_DOCUMENTS}), en AS ({_DOCUMENTS}), "
        "pairs AS (SELECT ro.path AS ro_path, en.path AS en_path FROM ro JOIN en USING (stem) "
        "WHERE ro.last = en.last) "
        "SELECT DISTINCT e.run_id, c.chunk_id, t.chunk_id FROM herb_positive_evidence e "
        "JOIN chunks c ON c.chunk_id = e.chunk_id "
        "JOIN pairs p ON p.ro_path = c.source_relative_path "
        "JOIN chunks t ON t.language = 'en' AND t.source_relative_path = p.en_path "
        "AND t.line_start <= c.line_end AND t.line_end >= c.line_start "
        "WHERE e.run_id = %s",
        ("ro", "en", run_id),
    )
    return cursor.rowcount
