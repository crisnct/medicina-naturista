"""Catalog matching and fingerprints shared by association indexing and reading."""

from __future__ import annotations

import hashlib
import json
import re
from types import MappingProxyType

from backend.ai.condition_repository import CatalogUnavailable
from backend.ai.conditions import _normalize
from backend.ai.herb_repository import HERBS_INDEX_VERSION, HerbCatalogUnavailable
from backend.ai.herb_validation import catalog_problems
from backend.ai.herbs import Herb
from backend.ai.query_terms import plain

HERB_TOKENS = re.compile(r"\w+")


def normalize_herb_name(value: str) -> str:
    """Preserve the indexer's ASCII and Unicode token/boundary semantics."""
    return " ".join(HERB_TOKENS.findall(value.lower() if value.isascii() else plain(value)))


# Romanian text is also scanned for the inflected forms of a product's one-word name (plan 2026-12-11,
# point 5): "banane", "migdalelor" for "banan", "migdal". The forms are written out from the ending of
# the name, never found by folding the text: a folded stem also matches words of its own ("violet",
# "galben", "mare" for "mar"), which an explicit list of forms cannot. A name ends in a consonant
# (masculine: "banan"), in "a" ("salata") or in "e" ("salvie"); any other name (a plural, a
# definite form, a word in "i" or "u") keeps its exact form only. Only a product's own Romanian name
# (herbs.ro) gets forms: an alias is often a word of everyday text ("hepatica", "creat") whose forms
# ("hepatice", "creata") are other words.
# A shorter stem makes words of its own ("menta" + "e" is "mente", the mind).
HERB_FORMS_MIN_STEM = 5
_CONSONANT_ENDINGS = ("ul", "ului", "i", "ilor", "a", "e", "ei", "ele", "elor")
_A_ENDINGS = ("e", "ei", "ele", "elor", "i", "ile", "ilor")
_E_ENDINGS = ("a", "ei", "i", "ii", "ile", "ilor", "ele", "elor")


def read_primary_names(connection):
    """The normalized Romanian name of every product with the product's position, as in `names`."""
    rows = connection.execute("SELECT ro FROM herbs ORDER BY id").fetchall()
    return tuple((normalize_herb_name(ro), (position,)) for position, (ro,) in enumerate(rows))


def herb_inflected_names(names, primary):
    """Extra one-word spellings (inflected forms) of the products' own names, for Romanian text."""
    taken = {name for name, _ in names}
    forms: dict[str, set[int]] = {}
    for name, positions in primary:
        if " " in name or not name.isalpha() or not name.isascii():
            continue
        if name[-1] == "a":
            stem, endings = name[:-1], _A_ENDINGS
        elif name[-1] == "e":
            stem, endings = name[:-1], _E_ENDINGS
        elif name[-1] not in "iou":
            stem, endings = name, _CONSONANT_ENDINGS
        else:
            continue
        if len(stem) < HERB_FORMS_MIN_STEM:
            continue
        for ending in endings:
            form = stem + ending
            if form not in taken:
                forms.setdefault(form, set()).update(positions)
    return tuple((form, tuple(sorted(found))) for form, found in sorted(forms.items()))


def product_form_names(names, primary, blocked=frozenset()):
    """The rankings' extra spellings of the products' own one-word names (plan 2026-12-15, D20): the
    forms above plus the paradigm the bundled Romanian dictionary gives for the same names. A form
    that is already a name, a condition (`blocked`, normalized) or the form of two different names
    is left out, as is any form shorter than HERB_FORMS_MIN_STEM. Species sharing one name share its
    forms, as they share the name."""
    from backend.ai.romanian_inflections import word_variants

    taken = {name for name, _ in names}
    eligible = tuple(
        (name, positions)
        for name, positions in primary
        if " " not in name
        and name.isalpha()
        and name.isascii()
        and len(name) >= HERB_FORMS_MIN_STEM
    )
    owners: dict[str, set[int]] = {}
    sources: dict[str, set[str]] = {}
    name_of = {position: name for name, positions in eligible for position in positions}
    for form, positions in herb_inflected_names(names, eligible):
        owners.setdefault(form, set()).update(positions)
        sources.setdefault(form, set()).update(name_of[position] for position in positions)
    paradigms = word_variants(frozenset(name for name, _ in eligible))
    for name, positions in eligible:
        for form in paradigms.get(name, ()):
            if form.isalpha() and form.isascii() and len(form) >= HERB_FORMS_MIN_STEM:
                owners.setdefault(form, set()).update(positions)
                sources.setdefault(form, set()).add(name)
    return tuple(
        (form, tuple(sorted(found)))
        for form, found in sorted(owners.items())
        if len(sources[form]) == 1 and form not in taken and form not in blocked
    )


def fingerprint_rows(rows) -> str:
    raw = json.dumps(
        [HERBS_INDEX_VERSION, sorted(rows)], ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def read_condition_catalog(connection):
    """The condition rows the index fingerprints and the positions of each term, validated."""
    conditions = connection.execute(
        "SELECT c.id, c.name, COALESCE(array_agg(DISTINCT s.synonym ORDER BY s.synonym) "
        "FILTER (WHERE s.synonym IS NOT NULL), ARRAY[]::text[]) || ARRAY[c.en] "
        "FROM medical_conditions c LEFT JOIN medical_condition_synonyms s "
        "ON s.medical_condition_id=c.id GROUP BY c.id, c.name ORDER BY c.id"
    ).fetchall()
    if not conditions:
        raise CatalogUnavailable()
    condition_rows = []
    positions_by_term: dict[str, set[int]] = {}
    seen_names = set()
    for position, (condition_id, name, synonyms) in enumerate(conditions):
        if (
            type(condition_id) is not int
            or condition_id <= 0
            or not isinstance(name, str)
            or not _normalize(name)
            or name != " ".join(name.split())
            or _normalize(name) in seen_names
            or not all(isinstance(term, str) and _normalize(term) for term in synonyms)
        ):
            raise CatalogUnavailable()
        seen_names.add(_normalize(name))
        condition_rows.append([condition_id, name, sorted(set(synonyms))])
        for term in (name, *synonyms):
            positions_by_term.setdefault(term, set()).add(position)
    return conditions, condition_rows, positions_by_term


def read_index_catalogs(connection):
    """Two aggregated queries, preserving exact condition terms and all herb owners."""
    conditions, condition_rows, positions_by_term = read_condition_catalog(connection)
    rows = connection.execute(
        "SELECT h.id, h.category, h.family, h.latin, h.ro, h.en, "
        "COALESCE(array_agg(DISTINCT a.name ORDER BY a.name) FILTER "
        "(WHERE a.kind='ro_regional'), ARRAY[]::text[]), "
        "COALESCE(array_agg(DISTINCT a.name ORDER BY a.name) FILTER "
        "(WHERE a.kind='latin_synonyms'), ARRAY[]::text[]), "
        "COALESCE(array_agg(DISTINCT a.name ORDER BY a.name) FILTER "
        "(WHERE a.kind='en_alt'), ARRAY[]::text[]) "
        "FROM herbs h LEFT JOIN herb_aliases a ON a.herb_id=h.id "
        "GROUP BY h.id, h.category, h.family, h.latin, h.ro, h.en ORDER BY h.id"
    ).fetchall()
    herbs = [
        Herb(
            id=i,
            category=category,
            family="" if f is None else f,
            latin="" if latin is None else latin,
            ro=r,
            en=e,
            ro_regional=tuple(rr),
            latin_synonyms=tuple(ls),
            en_alt=tuple(ea),
        )
        for i, category, f, latin, r, e, rr, ls, ea in rows
    ]
    if catalog_problems(
        sorted(herbs, key=lambda h: (_normalize(h.ro), _normalize(h.latin))), source=False
    ):
        raise HerbCatalogUnavailable()
    names: dict[str, set[int]] = {}
    herb_rows = []
    for position, herb in enumerate(herbs):
        normalized = sorted({normalize_herb_name(name) for name in herb.names} - {""})
        if not normalized:
            raise HerbCatalogUnavailable()
        herb_rows.append([herb.id, normalized])
        for name in normalized:
            names.setdefault(name, set()).add(position)
    return (
        tuple(row[0] for row in conditions),
        tuple(h.id for h in herbs),
        MappingProxyType({k: tuple(sorted(v)) for k, v in positions_by_term.items()}),
        tuple((k, tuple(sorted(v))) for k, v in sorted(names.items())),
        fingerprint_rows(condition_rows),
        fingerprint_rows(herb_rows),
    )
