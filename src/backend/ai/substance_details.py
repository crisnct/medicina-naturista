"""What the database holds about one bioactive substance (plan 2026-12-21-detalii-despre-substanta.md).

The chat's "Detalii despre <substanta>" is the administrator's alone: the caller refuses everyone
else before it gets here. Nothing here asks a model or searches; it reads the published substances,
microbes, facts and links runs. The products that hold the substance are not read here: they come from
`list_substance_content_top`, so the sheet and the top never differ.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from psycopg import Connection

from backend.ai.chembl_indications import clinical_indications
from backend.ai.chembl_repository import read_state as chembl_state
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.herb_substance_repository import active_run as substances_active_run
from backend.ai.herb_substance_repository import read_synonyms
from backend.ai.herb_substance_view import (
    ACTIVITY_LABELS,
    _resolve_substances,
    activity_entry_text,
    effect_texts,
)
from backend.ai.herb_substances import constituent_node
from backend.ai.knowledge_consolidation import term_synonyms
from backend.ai.node_details import active_run, edges, link_counts
from backend.ai.substance_activity_grades import Grades, grade_links
from backend.ai.substance_microbe_repository import (
    MEASURED,
    TESTED_NONE,
    MicrobeSubstanceLink,
    evidence_checked,
    pubchem_checked,
    read_condition_links,
    read_links,
)
from backend.ai.substance_microbe_repository import active_run as microbes_active_run
from backend.ai.substance_microbe_view import (
    measure_label,
    pair_ref,
    read_transaction,
)
from backend.ai.substance_microbes import CONDITION_KINDS
from backend.core.contracts import (
    SubstanceDetails,
    SubstancePair,
    SubstancePairGroup,
    SubstancePubchem,
)
from backend.core.language import RANKING_LANGUAGE, current_language
from backend.core.learning import FACTS_LEVEL

# The kinds of pair, in the order the sheet shows them, and the column of `substance_microbe_subjects`
# (after the key and `answered`) that says whether the model gave the substance that activity at all
# (the microorganisms' only).
_KINDS = ("bacterium", "fungus", "virus", *CONDITION_KINDS)
_LISTED = {"bacterium": 2, "fungus": 3, "virus": 4}


def _name(name_ro: str, name_en: str) -> str:
    return name_en if current_language() == "en" else name_ro


# The activities of the stored spellings, one entry per activity: the highest grade, and the
# laboratory concentrations of every spelling.
def _activities(rows: list[tuple[Any, ...]], grades: Grades) -> str:
    entries = []
    for activity in ACTIVITY_LABELS:
        held = [
            entry
            for row in rows
            for entry in row[3] or ()
            if isinstance(entry, dict) and entry.get("activity") == activity
        ]
        if not held:
            continue
        grade = max(
            (grades[str(row[0]), activity] for row in rows if (str(row[0]), activity) in grades),
            default=None,
        )
        effects = list(
            dict.fromkeys(text for entry in held for text in effect_texts(entry.get("effects")))
        )
        entries.append(activity_entry_text(activity, grade, effects))
    return "; ".join(entries)


# The pairs of one kind the substance's spellings have: one per target, the higher score when two
# spellings name the same target; a pair with a score first, those tested without effect by name.
def _group(
    kind: str, links: Iterable[MicrobeSubstanceLink], model_none: bool
) -> SubstancePairGroup:
    best: dict[int, MicrobeSubstanceLink] = {}
    for link in links:
        held = best.get(link.microorganism_id)
        if held is None or link.score > held.score:
            best[link.microorganism_id] = link
    scored = sorted(
        (link for link in best.values() if link.score > 0),
        key=lambda link: (-link.score, link.tested != MEASURED, link.microorganism),
    )
    pairs: list[SubstancePair] = [
        {
            "name": link.microorganism,
            "score": link.score,
            "articles": link.articles,
            "ref": pair_ref(link),
            "measure": measure_label(link),
        }
        for link in scored
    ]
    tested = sorted(
        (link.microorganism for link in best.values() if link.tested == TESTED_NONE),
        key=str.casefold,
    )
    return {"kind": kind, "pairs": pairs, "noEffect": tested, "modelNone": model_none and not pairs}


def _pubchem(
    connection: Connection, keys: list[str], names: dict[str, str]
) -> list[SubstancePubchem]:
    stored = {
        str(key): (None if cid is None else int(cid), [int(form) for form in forms or ()])
        for key, cid, forms in connection.execute(
            "SELECT substance_key, cid, form_cids FROM pubchem_compounds WHERE substance_key = ANY(%s)",
            (keys,),
        ).fetchall()
    }
    cids = sorted({cid for cid, _ in stored.values() if cid is not None})
    weights = {
        int(cid): float(weight)
        for cid, weight in connection.execute(
            "SELECT cid, molecular_weight FROM pubchem_weights WHERE cid = ANY(%s)", (cids,)
        ).fetchall()
    }
    found: list[SubstancePubchem] = []
    for key in keys:
        cid, forms = stored.get(key, (None, []))
        # Two spellings that PubChem resolves to the same compound are one line.
        if cid is not None and any(item["cid"] == cid for item in found):
            continue
        found.append(
            {
                "name": names[key],
                "cid": cid,
                "weight": weights.get(cid) if cid is not None else None,
                "forms": len(forms),
            }
        )
    return found


# The one catalog product that a name of the substance also is ("curcumina", "camfor"), by the same
# lookup the chat does for a product; None when no product or more than one carries the names.
def _product(connection: Connection, names: Iterable[str]) -> tuple[str, str] | None:
    catalog = catalog_snapshot(connection).catalog
    found = {herb.id: herb for name in names for herb in catalog.lookup(name)}
    if len(found) != 1:
        return None
    herb = next(iter(found.values()))
    english = current_language() == "en"
    shown = (herb.en or herb.latin) if english else herb.ro
    return herb.latin or shown, shown


# The details of the substance a name is, by the same rules as the top of the products by content
# (the name in English or Romanian, without Romanian endings, or one of its reviewed other names), or
# None for any other name or without a published substances run.
def substance_details(asked: str) -> SubstanceDetails | None:
    english = current_language() == "en"
    with read_transaction() as connection:
        run_id = substances_active_run(connection)
        if run_id is None:
            return None
        keys = sorted(_resolve_substances(connection, run_id, asked))
        if not keys:
            return None
        rows = connection.execute(
            "SELECT substance_key, name_en, name_ro, activities FROM herb_substances "
            "WHERE run_id = %s AND substance_key = ANY(%s) ORDER BY substance_key",
            (run_id, keys),
        ).fetchall()
        synonyms = {
            name: key for name, (key, _) in read_synonyms(connection).items() if key in keys
        }
        # The substance's reviewed other names also name its nodes in the facts.
        terms = term_synonyms(RANKING_LANGUAGE)
        nodes = sorted(
            {
                node
                for key, name_en, name_ro, _ in rows
                for text in (
                    name_ro,
                    name_en,
                    key,
                    *(name for name, owner in synonyms.items() if owner == key),
                )
                if (node := constituent_node(str(text), terms)) is not None
            }
        )
        connections, hypotheses = link_counts(connection, nodes) if nodes else (None, None)
        fact_edges = edges(connection, active_run(connection, FACTS_LEVEL), nodes)

        pairs: dict[str, list[MicrobeSubstanceLink]] = defaultdict(list)
        model_none: dict[str, bool] = {}
        grades: Grades = {}
        microbes_run = microbes_active_run(connection)
        evidence = pubchem = False
        if microbes_run is not None:
            evidence = evidence_checked(connection, microbes_run)
            pubchem = pubchem_checked(connection, microbes_run)
            every = read_links(connection, microbes_run)
            for kind in CONDITION_KINDS:
                every += read_condition_links(connection, microbes_run, kind, english=english)
            # The grades compare the substance with every other of the run.
            grades = grade_links(every)
            for link in every:
                if link.substance_key in keys:
                    pairs[link.kind].append(link)
            subjects = connection.execute(
                "SELECT substance_key, answered, antibacterial, antifungal, antiviral "
                "FROM substance_microbe_subjects WHERE run_id = %s AND substance_key = ANY(%s)",
                (microbes_run, keys),
            ).fetchall()
            model_none = {
                kind: bool(subjects)
                and all(subject[1] and not subject[column] for subject in subjects)
                for kind, column in _LISTED.items()
            }
        first = rows[0]
        # Each stored spelling by its English name, which is what its key is made of.
        names = {str(key): str(name_en) for key, name_en, _, _ in rows}
        details: SubstanceDetails = {
            "name": _name(str(first[2]), str(first[1])),
            "nameEn": str(first[1]),
            "asked": " ".join(asked.split()),
            "spellings": [
                name_ro
                if str(name_ro).casefold() == str(name_en).casefold()
                else f"{name_ro} ({name_en})"
                for _, name_en, name_ro, _ in rows
            ]
            if len(rows) > 1
            else [],
            "otherNames": sorted(synonyms),
            "pubchem": _pubchem(connection, keys, names),
            "activities": _activities(rows, grades),
            "edges": fact_edges,
            "connections": connections,
            "hypotheses": hypotheses,
            "microbesBuilt": microbes_run is not None,
            "evidence": evidence,
            "pubchemRun": pubchem,
            "groups": [],
            "product": None,
            "productName": "",
            # ChEMBL knows English names only: every spelling's, and the reviewed other names.
            "indications": clinical_indications(connection, [*names.values(), *synonyms]),
            "indicationsDownloaded": chembl_state(connection).version is not None,
        }
        product = _product(
            connection,
            [asked, *(str(text) for _, name_en, name_ro, _ in rows for text in (name_en, name_ro))],
        )
        if product is not None:
            details["product"], details["productName"] = product
    for kind in _KINDS:
        group = _group(kind, pairs.get(kind, ()), model_none.get(kind, False))
        if group["pairs"] or group["noEffect"] or group["modelNone"]:
            details["groups"].append(group)
    return details
