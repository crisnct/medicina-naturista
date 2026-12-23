"""What the chat shows of the published microbes run (plan 2026-12-18): the panel of every bioactive
substance with the microorganisms a model says it acts against and their scores, and the top of the
substances against one microorganism.

All of it is a model's knowledge and is labelled so where it is shown; none of it is evidence. Both
are the administrator's alone (decision D5): the callers refuse everyone else before they get here.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal, TypedDict
from urllib.parse import quote

from psycopg import Connection

from backend.ai import db
from backend.ai.herb_substance_repository import active_run as substances_active_run
from backend.ai.herb_substance_repository import read_synonyms
from backend.ai.herb_substances import substance_key
from backend.ai.knowledge_microbes import GERM_KINDS
from backend.ai.phage_repository import phage_hosts, phages_against
from backend.ai.substance_microbe_repository import (
    MEASURED,
    TESTED_NONE,
    UNTESTED,
    MicrobeSubstanceLink,
    active_run,
    evidence_checked,
    pubchem_checked,
    read_condition_links,
    read_links,
)
from backend.ai.substance_microbes import CONDITION_KINDS, normalize_name
from backend.core.contracts import (
    MicrobeTop,
    MicrobeTopEntry,
    MicrobeTopPhage,
    SubstanceMicrobeKindCount,
    SubstanceMicrobeOverview,
    SubstanceMicrobeSubject,
)
from backend.core.errors import ApplicationError
from backend.core.operation_context import remaining_timeout
from backend.core.texts import tr

# The substances one page of the panel holds.
PAGE_SIZE = 20
# The kinds of the groups of a card, in the order they are shown, and the list of the model's
# answer each one comes from.
KINDS = ("bacterium", "fungus", "virus")
_LISTED = {"bacterium": "antibacterial", "fungus": "antifungal", "virus": "antiviral"}
_SUBJECT_PREFIXES = ("substance:", "microbe:")


class MicrobeLink(TypedDict):
    id: int
    name: str
    score: int
    # The PubMed articles that name the substance and the microorganism; None when never asked.
    articles: int | None
    # What the laboratory says (see `measure_label`); "" for a run without the PubChem phase.
    measure: str


class MicrobeGroup(TypedDict):
    kind: str
    # none: the model wrote 0 (the substance is not antibacterial, antifungal or antiviral);
    # unanswered: no valid answer came; listed: the model named microorganisms (`microbes` holds
    # those the catalog knows, which may be none).
    state: Literal["none", "unanswered", "listed"]
    microbes: list[MicrobeLink]


class SubstanceMicrobeCard(TypedDict):
    key: str
    nameRo: str
    nameEn: str
    groups: list[MicrobeGroup]


class SubstanceMicrobePage(TypedDict):
    total: int
    nextOffset: int | None
    items: list[SubstanceMicrobeCard]


@dataclass(frozen=True)
class MicrobeLinkRow:
    id: int
    kind: str
    name: str
    score: int
    articles: int | None = None
    measure: str = ""


# What the laboratory says about a pair, in the language of the request (plan
# 2026-12-19-l9-din-pubchem.md, A16): the median concentration and how many tests, said beside the
# other form of the structure when the tests were not made on the substance's own; "tested without
# effect"; or "not tested", the model's pair. Nothing for a run without the PubChem phase.
def measure_label(link: MicrobeSubstanceLink) -> str:
    if link.tested == MEASURED and link.concentration is not None:
        label = tr(
            "conversation.pubchem_measured",
            concentration=f"{link.concentration:.3g}",
            unit=link.unit,
            count=link.measurements,
        )
        if link.form_cid is not None:
            label += tr("conversation.pubchem_other_form", cid=link.form_cid)
        return label
    if link.tested == TESTED_NONE:
        return tr("conversation.pubchem_no_effect")
    if link.tested == UNTESTED:
        return tr("conversation.pubchem_untested")
    return ""


# The address of the page of all the articles of a pair, as the chat's link carries it; "" for a pair
# no source was asked about. The substance's key is encoded: it is free text.
def pair_ref(link: MicrobeSubstanceLink) -> str:
    if not link.evidence:
        return ""
    scope = "condition" if link.kind in CONDITION_KINDS else "microorganism"
    return f"{scope}/{link.microorganism_id}/{quote(link.substance_key, safe='')}"


@dataclass(frozen=True)
class _Subject:
    key: str
    name_en: str
    name_ro: str
    answered: bool
    listed: frozenset[str]
    links: tuple[MicrobeLinkRow, ...]

    @property
    def title(self) -> str:
        return self.name_ro or self.name_en


@contextmanager
def read_transaction() -> Iterator[Connection]:
    with (
        db.get_pool().connection(timeout=remaining_timeout(5.0)) as connection,
        connection.transaction(),
    ):
        connection.execute(
            "SELECT set_config('statement_timeout', %s, true)",
            (str(max(1, int(remaining_timeout(10.0) * 1000))),),
        )
        yield connection


def _stale() -> ApplicationError:
    return ApplicationError("KNOWLEDGE_STALE", tr("errors.knowledge_stale"), 409)


# Every substance of a run with its links, in the panel's order: the most links first (A13), the
# substances the model answered 0 for, and those without an answer, at the tail; the name decides
# between equals.
def _subjects(connection: Connection, run_id: int) -> list[_Subject]:
    rows = connection.execute(
        """
        SELECT substance_key, name_en, name_ro, answered, antibacterial, antifungal, antiviral
        FROM substance_microbe_subjects
        WHERE run_id = %s
        """,
        (run_id,),
    ).fetchall()
    # Both passes' links, the higher score for a pair both found (A19). A link of a substance the
    # run has no card for (a run on part of the substances) is not shown.
    links: dict[str, list[MicrobeLinkRow]] = {}
    for link in read_links(connection, run_id):
        links.setdefault(link.substance_key, []).append(
            MicrobeLinkRow(
                link.microorganism_id,
                link.kind,
                link.microorganism,
                link.score,
                link.articles,
                measure_label(link),
            )
        )
    subjects = [
        _Subject(
            str(key),
            str(name_en),
            str(name_ro),
            bool(answered),
            # A link the second pass found makes the kind listed even when the model wrote 0 for the
            # substance in the first.
            frozenset(
                kind for kind, flag in zip(KINDS, (bacteria, fungi, viruses), strict=True) if flag
            )
            | {link.kind for link in links.get(str(key), [])},
            tuple(sorted(links.get(str(key), []), key=lambda row: (-row.score, row.name))),
        )
        for key, name_en, name_ro, answered, bacteria, fungi, viruses in rows
    ]
    subjects.sort(key=lambda subject: (-len(subject.links), subject.name_en))
    return subjects


# The microorganism a name is, exactly by name or alias after normalization (A14); None for a name
# the catalog does not know or two microorganisms share.
def find_microbe(connection: Connection, text: str) -> tuple[int, str, str] | None:
    key = normalize_name(text)
    if not key:
        return None
    rows = connection.execute(
        """
        SELECT DISTINCT m.id, m.name, m.kind
        FROM microorganisms m LEFT JOIN microorganism_aliases a ON a.microorganism_id = m.id
        WHERE m.kind = ANY(%s) AND (lower(m.name) = %s OR a.name = %s)
        """,
        (list(GERM_KINDS), key, key),
    ).fetchall()
    return (int(rows[0][0]), str(rows[0][1]), str(rows[0][2])) if len(rows) == 1 else None


# What the chat's request for the microbes level about X names: a substance of the run, else a
# catalog microorganism, else free text that filters the cards (so the request is never refused).
def _subject(
    connection: Connection, text: str, subjects: Sequence[_Subject]
) -> tuple[SubstanceMicrobeSubject | None, str | None]:
    wanted = substance_key(text)
    # One of a substance's reviewed other names (migration 108) names the kept substance.
    wanted = read_synonyms(connection).get(wanted, (wanted, ""))[0]
    for subject in subjects:
        if wanted in (subject.key, substance_key(subject.name_ro)):
            return {
                "key": f"substance:{subject.key}",
                "name": subject.title,
                "type": "substance",
            }, None
    microbe = find_microbe(connection, text)
    if microbe is not None:
        return {"key": f"microbe:{microbe[0]}", "name": microbe[1], "type": "microbe"}, None
    return None, " ".join(text.split())


def _kind_counts(subjects: Sequence[_Subject]) -> list[SubstanceMicrobeKindCount]:
    return [
        {"kind": kind, "count": sum(any(link.kind == kind for link in s.links) for s in subjects)}
        for kind in KINDS
    ]


def _run(connection: Connection) -> tuple[int, str, Any, dict[str, Any]] | None:
    run_id = active_run(connection)
    if run_id is None:
        return None
    row = connection.execute(
        "SELECT model, published_utc, counters FROM knowledge_runs WHERE run_id = %s", (run_id,)
    ).fetchone()
    assert row is not None
    return run_id, str(row[0]), row[1], dict(row[2])


# The panel's header: the run, its figures and the filter a subject or text gives. Without a
# published microbes run, "not_built".
def substance_microbes_overview(subject_text: str | None) -> SubstanceMicrobeOverview:
    with read_transaction() as connection:
        run = _run(connection)
        if run is None:
            return {"status": "not_built"}
        run_id, model, published, counters = run
        subjects = _subjects(connection, run_id)
        subject, query = (
            _subject(connection, subject_text, subjects) if subject_text else (None, None)
        )
    microbes = {link.id for subject_ in subjects for link in subject_.links}
    overview: SubstanceMicrobeOverview = {
        "status": "ready",
        "version": str(run_id),
        "substancesCount": len(subjects),
        "linksCount": sum(len(item.links) for item in subjects),
        "microorganismsCount": len(microbes),
        "publishedUtc": published.isoformat() if published is not None else None,
        "model": model,
        "kinds": _kind_counts(subjects),
        "subject": subject,
        "query": query,
    }
    unmatched = counters.get("names_unmatched")
    if isinstance(unmatched, int):
        overview["unmatchedNames"] = unmatched
    # Only a run with the evidence phase has them: the pairs asked of PubMed and those it kept.
    checked, kept = counters.get("pairs_checked"), counters.get("pairs_with_articles")
    if isinstance(checked, int) and isinstance(kept, int):
        overview["pairsChecked"], overview["pairsWithArticles"] = checked, kept
    return overview


def _group(subject: _Subject, kind: str) -> MicrobeGroup:
    if not subject.answered:
        state: Literal["none", "unanswered", "listed"] = "unanswered"
    else:
        state = "listed" if kind in subject.listed else "none"
    return {
        "kind": kind,
        "state": state,
        "microbes": [
            {
                "id": link.id,
                "name": link.name,
                "score": link.score,
                "articles": link.articles,
                "measure": link.measure,
            }
            for link in subject.links
            if link.kind == kind
        ],
    }


# Whether a card is the named substance, or has a link to the named microorganism.
def _concerns(subject: _Subject, scope: str, value: str) -> bool:
    if scope == "substance":
        return subject.key == value
    return any(str(link.id) == value for link in subject.links)


def _matches(subject: _Subject, query: str) -> bool:
    wanted = normalize_name(query)
    names = [subject.name_en, subject.name_ro, *(link.name for link in subject.links)]
    return any(wanted in normalize_name(name) for name in names)


# One page of the cards, read from the run the message named; a newer publication makes it stale.
def substance_microbes_page(
    version: str,
    *,
    offset: int,
    kind: str | None = None,
    subject: str | None = None,
    query: str | None = None,
) -> SubstanceMicrobePage:
    with read_transaction() as connection:
        run = _run(connection)
        if run is None or str(run[0]) != version:
            raise _stale()
        subjects = _subjects(connection, run[0])
    chosen = subjects
    if subject is not None and subject.startswith(_SUBJECT_PREFIXES):
        scope, _, value = subject.partition(":")
        chosen = [item for item in chosen if _concerns(item, scope, value)]
    if kind in KINDS:
        chosen = [item for item in chosen if any(link.kind == kind for link in item.links)]
    if query:
        chosen = [item for item in chosen if _matches(item, query)]
    window = chosen[offset : offset + PAGE_SIZE]
    end = offset + len(window)
    return {
        "total": len(chosen),
        "nextOffset": end if end < len(chosen) else None,
        "items": [
            {
                "key": item.key,
                "nameRo": item.name_ro,
                "nameEn": item.name_en,
                "groups": [_group(item, group) for group in KINDS],
            }
            for item in window
        ],
    }


# The links of one microorganism from both passes of the run that count: a score above 0 (D7) and a
# substance that some product of the catalog holds in the published substances (the user,
# 2026-12-18): one a plant "contains" is one the plants' top by that substance can find. The best
# score first, the name deciding between equals. The top and the formula read it, so they never differ.
def held_links(
    connection: Connection, run_id: int, microbe_id: int | None, substances_run_id: int | None
) -> list[MicrobeSubstanceLink]:
    return _held(connection, read_links(connection, run_id, microbe_id), substances_run_id)


# The same for the conditions of one kind of the pass per condition (cancer or inflammation).
def held_condition_links(
    connection: Connection, run_id: int, kind: str, substances_run_id: int | None, *, english: bool
) -> list[MicrobeSubstanceLink]:
    return _held(
        connection,
        read_condition_links(connection, run_id, kind, english=english),
        substances_run_id,
    )


def _held(
    connection: Connection, found: Sequence[MicrobeSubstanceLink], substances_run_id: int | None
) -> list[MicrobeSubstanceLink]:
    links = [link for link in found if link.score > 0]
    if not links or substances_run_id is None:
        return []
    held = {
        str(key)
        for (key,) in connection.execute(
            "SELECT DISTINCT substance_key FROM herb_substance_contents "
            "WHERE run_id = %s AND substance_key = ANY(%s)",
            (substances_run_id, [link.substance_key for link in links]),
        ).fetchall()
    }
    # At the same score a pair measured in the laboratory comes before the model's (A15).
    return sorted(
        (link for link in links if link.substance_key in held),
        key=lambda link: (-link.score, link.tested != MEASURED, link.name_ro, link.name_en),
    )


# The substances with the highest score against one microorganism, the best first and the name
# deciding between equals (see `held_links`).
# A bacterium also gets the bacteriophages that attack it, in a block of their own (migration 103,
# plan 2026-12-18-bacteriofagi-si-bacteriile-tinta.md A6-A8): they are not substances and have no
# score. A name that is a phage answers with the bacteria it attacks (A10). The phages do not
# depend on the microbes level, so a bacterium with phages is answered even when no run is
# published.
def list_microbe_top(count: int, name: str) -> MicrobeTop:
    if type(count) is not int or not 1 <= count <= 10000:
        raise ValueError("INVALID_HERB_TOP_COUNT")
    unnamed: MicrobeTop = {
        "status": "unknown",
        "name": name,
        "kind": "",
        "total": 0,
        "entries": [],
        "phages": [],
        "phagesTotal": 0,
        "hosts": [],
        "evidence": False,
        "pubchem": False,
    }
    with read_transaction() as connection:
        run_id = active_run(connection)
        microbe = find_microbe(connection, name)
        if microbe is None:
            phage = phage_hosts(connection, name)
            if phage is not None:
                return {
                    **unnamed,
                    "status": "phage",
                    "name": phage[0],
                    "kind": "phage",
                    "hosts": phage[1],
                }
            return {**unnamed, "status": "not_built" if run_id is None else "unknown"}
        phages = phages_against(connection, microbe[0]) if microbe[2] == "bacterium" else []
        rows = (
            held_links(connection, run_id, microbe[0], substances_active_run(connection))
            if run_id is not None
            else []
        )
        evidence = run_id is not None and evidence_checked(connection, run_id)
        pubchem = run_id is not None and pubchem_checked(connection, run_id)
    entries: list[MicrobeTopEntry] = [
        {
            "name_ro": link.name_ro,
            "name_en": link.name_en,
            "score": link.score,
            "articles": link.articles,
            "ref": pair_ref(link),
            "measure": measure_label(link),
        }
        for link in rows[:count]
    ]
    shown: list[MicrobeTopPhage] = [
        {"name": phage.name, "hosts": phage.hosts, "temperate": phage.temperate, "note": phage.note}
        for phage in phages[:count]
    ]
    if rows or phages:
        status: Literal["ready", "not_built", "unknown", "no_data", "phage"] = "ready"
    else:
        status = "not_built" if run_id is None else "no_data"
    return {
        "status": status,
        "name": microbe[1],
        "kind": microbe[2],
        "total": len(rows),
        "entries": entries,
        "phages": shown,
        "phagesTotal": len(phages),
        "hosts": [],
        "evidence": evidence,
        "pubchem": pubchem,
    }
