"""ChEMBL's clinical indications (plan 2026-12-22-indicatii-chembl-detalii-substanta.md): the cleaning of
what a download brought, and what the details of a substance or product show of it.

The chat's "Detalii despre <substanta>" is the administrator's alone: the caller refuses everyone else
before it gets here. Nothing here asks a model or anything outside the database.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any

from psycopg import Connection

from backend.ai.chembl_repository import (
    Indication,
    Molecule,
    indications_of,
    molecules_named,
    read_state,
)
from backend.ai.conditions import Condition, ConditionDictionary, load_dictionary
from backend.ai.herb_repository import catalog_snapshot
from backend.ai.query_terms import plain
from backend.ai.substance_microbe_view import read_transaction
from backend.core.contracts import ClinicalDisease, ClinicalIndications, ProductIndications
from backend.core.language import current_language

# The product categories whose products get the block; a level 8 substance gets it whatever its
# products' categories (decisions D1, D2).
PRODUCT_CATEGORIES = ("vitamine", "aminoacizi", "suplimente", "minerale")
# The groups of the block, best first (A3).
PHASE_GROUPS = ("approved", "post_approval", "phase3", "phase2", "phase1", "early", "unknown")
# A shorter name ("msm", "nac") matches too much to be trusted.
MIN_KEY = 4

_PHASES = {4.0: "approved", 3.0: "phase3", 2.0: "phase2", 1.0: "phase1", 0.5: "early"}
_UNKNOWN_PHASE = -1.0
# The references that make a phase 4 row an approved use: labels and drug classifications.
_LABELS = frozenset(("DailyMed", "ATC", "EMA", "FDA"))
_TRIALS = "ClinicalTrials"
# Synonyms that are no name of the substance: brands collide with plant names ("heather",
# "coconut oil"), codes with anything.
_UNUSED_SYNONYMS = frozenset(("TRADE_NAME", "RESEARCH_CODE"))
_GREEK = str.maketrans(
    {
        "α": "alpha",
        "β": "beta",
        "γ": "gamma",
        "δ": "delta",
        "ε": "epsilon",
        "ω": "omega",
        "κ": "kappa",
    }
)


# A name as letters and digits only, so spaces, hyphens and brackets do not separate two spellings.
def name_key(name: str) -> str:
    text = unicodedata.normalize("NFKD", name.casefold().translate(_GREEK))
    return re.sub(r"[^a-z0-9]", "", text)


def _keys(names: Iterable[str]) -> set[str]:
    return {key for name in names if len(key := name_key(name)) >= MIN_KEY}


# A disease name as words without plurals, "neoplasm" read as "cancer"; a heading with commas
# ("Colitis, Ulcerative") also in its natural order.
def disease_keys(term: str) -> set[str]:
    forms = {term}
    parts = [part.strip() for part in term.split(",")]
    if len(parts) > 1:
        forms.add(" ".join(reversed(parts)))
        forms.add(" ".join(parts[1:] + parts[:1]))
    keys: set[str] = set()
    for form in forms:
        text = unicodedata.normalize("NFKD", form.casefold())
        text = "".join(char for char in text if not unicodedata.combining(char))
        words = [
            "cancer" if word in ("neoplasm", "neoplasms") else word
            for word in re.findall(r"[a-z0-9]+", text)
        ]
        words = [
            word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
            for word in words
        ]
        if words:
            keys.add(" ".join(words))
    return keys


@dataclass(frozen=True)
class Downloaded:
    molecules: list[Molecule]
    names: list[tuple[str, str]]
    indications: list[Indication]


def _text(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("chembl_shape")
    return " ".join(value.split())


# The parent of every molecule the indication rows mention: the identifiers whose records are read.
def mentioned_molecules(rows: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    parents: dict[str, str] = {}
    for row in rows:
        molecule = row.get("molecule_chembl_id")
        parent = row.get("parent_molecule_chembl_id") or molecule
        for identifier in (molecule, parent):
            if not isinstance(identifier, str) or not identifier.startswith("CHEMBL"):
                raise ValueError("chembl_shape")
        parents[str(molecule)] = str(parent)
        parents[str(parent)] = str(parent)
    return parents


def _indication(row: Mapping[str, Any], parent: str) -> Indication:
    phase = float(row["max_phase_for_ind"])
    if phase not in _PHASES and phase != _UNKNOWN_PHASE:
        raise ValueError("chembl_shape")
    references = [str(reference["ref_type"]) for reference in row["indication_refs"]]
    return Indication(
        chembl_id=parent,
        mesh_id=_text(row["mesh_id"]),
        mesh_heading=_text(row["mesh_heading"]),
        efo_id=_text(row["efo_id"]),
        efo_term=_text(row["efo_term"]),
        max_phase=phase,
        label_refs=sum(reference in _LABELS for reference in references),
        trial_refs=sum(reference == _TRIALS for reference in references),
    )


# What is stored of a download: one row per parent and disease (the references of the rows at the
# highest phase, so a lower phase's label never makes a higher one approved), the parents and their
# names. Raises ValueError on a shape it does not know, so the old data stays.
def clean(rows: list[dict[str, Any]], records: list[dict[str, Any]]) -> Downloaded:
    try:
        parents = mentioned_molecules(rows)
        found: dict[tuple[str, str, str], Indication] = {}
        for row in rows:
            parent = parents[row["molecule_chembl_id"]]
            indication = _indication(row, parent)
            key = (parent, indication.mesh_id, indication.efo_id)
            held = found.get(key)
            if held is None or indication.max_phase > held.max_phase:
                found[key] = indication
            elif indication.max_phase == held.max_phase:
                found[key] = replace(
                    held,
                    label_refs=held.label_refs + indication.label_refs,
                    trial_refs=held.trial_refs + indication.trial_refs,
                )
        molecules: dict[str, Molecule] = {}
        names: set[tuple[str, str]] = set()
        for record in records:
            identifier = record["molecule_chembl_id"]
            parent = parents.get(identifier)
            if parent is None:
                continue
            preferred = _text(record.get("pref_name"))
            if identifier == parent:
                molecules[parent] = Molecule(parent, preferred, _text(record.get("molecule_type")))
            synonyms = [
                _text(synonym.get("molecule_synonym"))
                for synonym in record.get("molecule_synonyms") or []
                if synonym.get("syn_type") not in _UNUSED_SYNONYMS
            ]
            names.update((key, parent) for key in _keys([preferred, *synonyms]))
    except (AttributeError, KeyError, TypeError):
        raise ValueError("chembl_shape") from None
    # A parent without its own record would be a disease list without a name to reach it by.
    for parent in set(parents.values()) - molecules.keys():
        molecules[parent] = Molecule(parent, "", "")
    return Downloaded(
        molecules=[molecules[key] for key in sorted(molecules)],
        names=sorted(names),
        indications=[found[key] for key in sorted(found)],
    )


def _group(phase: float, label_refs: int) -> str:
    group = _PHASES.get(phase, "unknown")
    return "post_approval" if group == "approved" and not label_refs else group


# The catalog's conditions by disease key: the English names, and every other name and synonym.
# Kept per dictionary, which is one object per version of the catalog.
@lru_cache(maxsize=2)
def _catalog_index(
    dictionary: ConditionDictionary,
) -> tuple[dict[str, Condition], dict[str, Condition]]:
    english: dict[str, Condition] = {}
    others: dict[str, Condition] = {}
    for condition in dictionary.sources:
        for key in disease_keys(condition.english):
            english.setdefault(key, condition)
        for term in condition.terms:
            for key in disease_keys(term):
                others.setdefault(key, condition)
    return english, others


# The catalog condition one of the two ChEMBL names of a disease is, an English name before a synonym.
def _condition(mesh: str, efo: str) -> Condition | None:
    for index in _catalog_index(load_dictionary()):
        for term in (mesh, efo):
            for key in sorted(disease_keys(term)):
                if key in index:
                    return index[key]
    return None


def _capitalized(name: str) -> str:
    return name[:1].upper() + name[1:]


# The indications of the molecules that carry one of the names (A7), each disease once, in its best
# group, the catalog's names first; None when no molecule carries them.
def clinical_indications(
    connection: Connection, names: Iterable[str]
) -> ClinicalIndications | None:
    version = read_state(connection).version
    if version is None:
        return None
    entries = molecules_named(connection, sorted(_keys(names)))
    if not entries:
        return None
    best: dict[tuple[bool, str], tuple[int, ClinicalDisease]] = {}
    for mesh, efo, phase, label_refs in indications_of(connection, [key for key, _ in entries]):
        if not (mesh or efo):
            continue
        condition = _condition(mesh, efo)
        name = condition.display_name if condition is not None else efo or mesh
        rank = PHASE_GROUPS.index(_group(phase, label_refs))
        key = (condition is None, name.casefold())
        held = best.get(key)
        if held is None or rank < held[0]:
            disease: ClinicalDisease = {
                "name": _capitalized(name),
                "catalog": condition is not None,
            }
            best[key] = (rank, disease)
    if not best:
        return None
    ordered = sorted(
        best.values(), key=lambda item: (item[0], not item[1]["catalog"], plain(item[1]["name"]))
    )
    return {
        "version": version,
        "entries": [
            {"chemblId": chembl_id, "name": pref_name or chembl_id}
            for chembl_id, pref_name in entries
        ],
        "groups": [
            {"phase": group, "diseases": diseases}
            for rank, group in enumerate(PHASE_GROUPS)
            if (diseases := [disease for held, disease in ordered if held == rank])
        ],
    }


# The indications of the one catalog product of the four categories that a name is; None for any
# other name, several products or a product ChEMBL says nothing about.
def product_indications(asked: str) -> ProductIndications | None:
    with read_transaction() as connection:
        found = catalog_snapshot(connection).catalog.lookup(asked)
        if len(found) != 1 or found[0].category not in PRODUCT_CATEGORIES:
            return None
        herb = found[0]
        indications = clinical_indications(
            connection, (herb.en, herb.latin, *herb.en_alt, *herb.latin_synonyms)
        )
    if indications is None:
        return None
    shown = (herb.en or herb.latin) if current_language() == "en" else herb.ro
    return {"name": shown, "product": herb.latin or shown, "indications": indications}
