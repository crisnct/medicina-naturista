"""Which English fragments show a Romanian piece of evidence (plan 2026-12-11, P2).

A Romanian and an English document are a pair when their file names match without directories and
extensions (a name used twice in one language pairs with nothing). A translation keeps the headings
but not the line numbers, so a pair with the same heading levels in the same order is aligned section
by section: a Romanian line maps to the English line at the same relative place between the same two
headings. When the levels differ somewhere (a heading added or dropped in one language), the headings
are paired as a sequence (review 2026-12-15, D21): same level, in order, at nearly the same relative
place in the document; the unpaired ones are skipped and the sections between two pairs are mapped
the same way. Without any pair, only documents ending on the same line are aligned, line for line.
The headings are read from the files, as the fragments do not carry the empty sections.
"""

from __future__ import annotations

import hashlib
import re
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from psycopg import Connection

from backend.config import settings

_HEADING = re.compile(r"^(#{1,6})[ \t]")
_EXTENSIONS = re.compile(r"(\.(md|pdf|docx?|gdoc|txt|rtf|epub|odt|html?))+$")
# How far apart, as a share of each document's length, two headings may be and still be paired.
_PLACE_TOLERANCE = 0.1


@dataclass
class _Document:
    path: str
    sha256: str
    last: int = 0
    fragments: list[tuple[int, int, int]] = field(default_factory=list)  # chunk_id, start, end


# The documents whose name only one of them has in their language, keyed by that name.
def _documents(connection: Connection, language: str) -> dict[str, _Document]:
    documents: dict[str, _Document] = {}
    for chunk_id, path, sha256, start, end in connection.execute(
        "SELECT chunk_id, source_relative_path, source_sha256, line_start, line_end "
        "FROM chunks WHERE language = %s",
        (language,),
    ):
        document = documents.setdefault(path, _Document(path, sha256))
        document.last = max(document.last, end)
        document.fragments.append((chunk_id, start, end))
    named: dict[str, list[_Document]] = {}
    for path, document in documents.items():
        name = _EXTENSIONS.sub("", path.rsplit("/", 1)[-1].lower())
        named.setdefault(name, []).append(document)
    return {name: same[0] for name, same in named.items() if len(same) == 1}


# (line, level) of every heading; none when the file is not the one that was indexed.
def _headings(root: Path, document: _Document) -> list[tuple[int, int]]:
    try:
        data = (root / document.path.split("/", 1)[1]).read_bytes()
    except OSError:
        return []
    if hashlib.sha256(data).hexdigest() != document.sha256:
        return []
    lines = data.decode("utf-8", "replace").splitlines()
    return [
        (number, len(match[1]))
        for number, line in enumerate(lines, 1)
        if (match := _HEADING.match(line))
    ]


# The heading pairs (Romanian line, English line) of the best sequence alignment: same level, in
# order, each pair worth more the closer the two relative places are, none farther apart than
# _PLACE_TOLERANCE. A weighted longest common subsequence, one numpy row at a time.
def _paired_headings(
    ro: list[tuple[int, int]], ro_last: int, en: list[tuple[int, int]], en_last: int
) -> list[tuple[int, int]]:
    if not ro or not en:
        return []
    ro_place = np.array([line for line, _ in ro], dtype=np.float64) / max(ro_last, 1)
    en_place = np.array([line for line, _ in en], dtype=np.float64) / max(en_last, 1)
    en_level = np.array([level for _, level in en])
    best = np.zeros((len(ro) + 1, len(en) + 1))
    for i, (_, level) in enumerate(ro, 1):
        distance = np.abs(en_place - ro_place[i - 1])
        worth = np.where(
            (en_level == level) & (distance < _PLACE_TOLERANCE),
            1 - distance / _PLACE_TOLERANCE,
            0.0,
        )
        row = np.maximum(best[i - 1, 1:], best[i - 1, :-1] + worth)
        best[i, 1:] = np.maximum.accumulate(row)
    pairs = []
    i, j = len(ro), len(en)
    while i and j:
        if best[i, j] == best[i - 1, j]:
            i -= 1
        elif best[i, j] == best[i, j - 1]:
            j -= 1
        else:
            pairs.append((ro[i - 1][0], en[j - 1][0]))
            i, j = i - 1, j - 1
    return pairs[::-1]


# The lines that correspond in the two documents, or None when nothing tells which do.
def _anchors(romanian: _Document, english: _Document) -> tuple[list[int], list[int]] | None:
    ro = _headings(settings.documents_dir, romanian)
    en = _headings(settings.documents_en_dir, english)
    if ro and [level for _, level in ro] == [level for _, level in en]:
        return (
            [1, *(line for line, _ in ro), romanian.last + 1],
            [1, *(line for line, _ in en), english.last + 1],
        )
    pairs = _paired_headings(ro, romanian.last, en, english.last)
    if pairs:
        return (
            [1, *(line for line, _ in pairs), romanian.last + 1],
            [1, *(line for _, line in pairs), english.last + 1],
        )
    if romanian.last == english.last:
        return [1, romanian.last + 1], [1, english.last + 1]
    return None


def _english_line(line: int, anchors: tuple[list[int], list[int]]) -> int:
    ro, en = anchors
    index = min(max(bisect_right(ro, line) - 1, 0), len(ro) - 2)
    width = ro[index + 1] - ro[index]
    if not width:
        return en[index]
    return en[index] + (line - ro[index]) * (en[index + 1] - en[index]) // width


# The English fragments that share at least half of the shorter of the two line ranges, so a
# neighbor touched by a line or two is left out; the closest one when none shares that much.
def _covering(start: int, end: int, english: _Document) -> list[int]:
    shared = [
        (min(end, last) - max(start, first) + 1, chunk_id, last - first + 1)
        for chunk_id, first, last in english.fragments
        if first <= end and last >= start
    ]
    enough = [
        chunk_id for overlap, chunk_id, size in shared if 2 * overlap >= min(size, end - start + 1)
    ]
    return enough or [chunk_id for _, chunk_id, _ in sorted(shared, reverse=True)[:1]]


# Replaces the run's alignment, inside the transaction that publishes it.
def align_english(connection: Connection, run_id: str) -> int:
    connection.execute("DELETE FROM herb_positive_alignment WHERE run_id=%s", (run_id,))
    evidence = {
        row[0]
        for row in connection.execute(
            "SELECT DISTINCT chunk_id FROM herb_positive_evidence WHERE run_id=%s", (run_id,)
        )
    }
    english = _documents(connection, "en")
    rows: list[tuple[str, int, int]] = []
    for name, romanian in _documents(connection, "ro").items():
        cited = [fragment for fragment in romanian.fragments if fragment[0] in evidence]
        twin = english.get(name)
        if not cited or twin is None:
            continue
        anchors = _anchors(romanian, twin)
        if anchors is None:
            continue
        for chunk_id, start, end in cited:
            first = _english_line(start, anchors)
            last = max(first, _english_line(end + 1, anchors) - 1)
            rows.extend((run_id, chunk_id, other) for other in _covering(first, last, twin))
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO herb_positive_alignment (run_id, chunk_id, english_chunk_id) "
            "VALUES (%s,%s,%s)",
            rows,
        )
    return len(rows)
