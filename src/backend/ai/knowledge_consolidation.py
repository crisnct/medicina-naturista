"""Level 3 consolidation (plan 2026-11-27, phase 3 and 3.5b; plan 2026-12-10, F2): the run's claims
become facts and the typed graph `kg_edges`.

Pure functions (the reviewed lists are the only files read). A fact is every normal-relevance
claim with the same canonical subject, relation and object: the catalog key where the claim links,
otherwise `<kind>:<name>`, the name normalized (lower case, no diacritics) with its synonyms merged,
first by word root, then by embedding, under one dictionary-form name. A name that differs from a
catalog entry only by its form ("hepatite") is that entry (`linked_forms`). The kind of an unlinked
node comes from its role: `property`, `constituent`, `population`, `drug`, else `term`, which the
caller may type further (`symptom`, `process`, `organ`, `microbe`; knowledge_node_kinds). A claim that
links nothing and warns of nothing is kept only when one of its terms already has an edge with a
catalog entity.

The relation of a fact is not always the claim's: `treats` joins `helps` (the fact says `strength`),
a product's lack that `causes` something is `deficiency_causes`, and a `property` that is a catalog
condition is a use. A product's side effects and its other `causes` are left out (plan N1): level 3
looks for what remedies do for a condition, levels 1 and 2 hold the warnings. A fact counts its claims, its distinct documents
and the claims against it (the opposite polarity on the same pair, or the same claim denied): a
conflict, like `mixed` in herb_positive. It weighs the distinct books that support it by the
trust of their folder, and keeps the opposing books apart (`against_weight`): a conflict never
erases a warning. Low-relevance claims, doses and preparation steps never become edges.

Graph cleanup (plan 3.3, E8c), without the model: a fact whose subject or object does not fit its
relation's signature, a use denied by its quote, an empty or one- or two-letter term and a property
outside the reviewed vocabulary make no edge; the fact stays, with the reason in `edge_rejected`. The
facts that pass are `accepted`; knowledge_edges says which edge each one makes, or that it makes none.
A `causes` claim whose own statement says the opposite is turned around first (`with_stated_cause`).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from backend.ai.herb_index_catalog import normalize_herb_name
from backend.ai.knowledge_catalog_linker import STATE_NAMES
from backend.ai.knowledge_cause_direction import states_opposite, words_cause
from backend.ai.knowledge_facts import SAFETY_RELATIONS, UNASKED_RELATIONS
from backend.ai.knowledge_node_kinds import PERSON, TYPED_KINDS
from backend.ai.knowledge_node_kinds import prompt_sha256 as node_kinds_prompt_sha256
from backend.core.language import Language

# Bumped when the code changes the meaning of the facts or edges: a published level 3 without this
# version is outdated, and the next start consolidates a new run (the extraction comes from the
# cache). The reviewed lists and the consolidation's questions need no bump (consolidation_version).
CONSOLIDATION_VERSION = 14
# The reviewed lists the consolidation reads, as resources/<name>.<language>.txt.
CONSOLIDATION_LISTS = (
    "knowledge_property_vocabulary",
    "knowledge_term_synonyms",
    "knowledge_term_catalog",
    "knowledge_node_kinds",
)
# How many runs in a row a fact whose fragments all left the index stays published (plan P9).
MAX_CARRIED_RUNS = 5
# Relations between two concepts; `dose` and `preparation` qualify a subject and stay facts only. The
# warnings, the interactions and most causes are told by the fact alone (knowledge_edges).
GRAPH_RELATIONS = frozenset(
    {
        "helps",
        "treats",
        "prevents",
        "contraindicated",
        "interacts",
        "side_effect",
        "causes",
        "deficiency_causes",
        "caution",
        "contains",
        "property",
    }
)
# Two claims of opposite polarity on the same subject and object are a conflict, like a use against
# a warning in herb_positive (`mixed`). `causes` is no warning: on run 14 most of its "conflicts"
# were a deficiency ("lack of vitamin A causes night blindness" against "vitamin A treats it").
POSITIVE_RELATIONS = frozenset({"helps", "treats", "prevents"})
NEGATIVE_RELATIONS = frozenset({"contraindicated", "side_effect", "caution"})
# An unlinked name of more words is a phrase, not a concept: its fact stays, without an edge.
MAX_TERM_WORDS = 4
# The rounds in which the loose claims join the terms the accepted facts reach (consolidate).
JOIN_ROUNDS = 3
# Two unlinked names at least this close (index model, unit vectors) are one term. Measured at E7 on
# the 24,818 short terms of run 14 (plan section 25): above it almost only inflections and true
# synonyms ("antiinflamator" = "anti inflammatory" 0.944); at 0.90-0.92 opposites and other
# compounds merge ("reglarea" / "reprimare a emotiilor", magnesium sulphate / citrate).
TERM_SYNONYM_COSINE = 0.94
# Trust of a document by its folder (the second part of its path); anything else counts as unknown.
FOLDER_TRUST: Mapping[str, float] = {
    "surse sigure": 1.0,
    "safe": 1.0,
    "surse partial sigure": 0.6,
    "partial safe": 0.6,
    "surse necunoscute": 0.3,
    "unknown": 0.3,
}
DEFAULT_TRUST = 0.3
# Distinct values of a qualifier (dose, plant part, ...) shown on a fact, most trusted claim first.
MAX_QUALIFIER_VALUES = 5
# Subject types that may use, contain or warn: products, foods, medicines and practices (L3 schema).
REMEDY_TYPES = frozenset(
    {
        "herb",
        "supplement",
        "fruit",
        "veggie",
        "cereal",
        "oil",
        "essential_oil",
        "aminoacid",
        "vitamin",
        "mineral",
        "medicine",
        "practice",
    }
)
# Subjects whose `causes` is a side effect or the harm of their lack (D3): a practice, a habit, a
# microbe or a condition goes on causing.
PRODUCT_TYPES = REMEDY_TYPES - {"practice"}
# Catalog categories that are nutrients of other products: "gutui contains vitamina A" is an edge,
# "patrunjel contains usturoi" is not. The catalog has no category for mixtures.
CONSTITUENT_CATEGORIES = frozenset({"vitamine", "minerale", "aminoacizi"})
# The catalog categories a product may contain (`nutrient` in the `contains` signature): the
# supplements too, mostly constituents ("cicoarea contine inulina"; plan D16, 167 of the 457
# `contains` facts run 139 rejected on the signature).
CONTAINED_CATEGORIES = CONSTITUENT_CATEGORIES | {"suplimente"}
# The subject type of a catalog product by its category, for the subject a turned claim gets.
CATEGORY_TYPES: Mapping[str, str] = {
    "vitamine": "vitamin",
    "minerale": "mineral",
    "aminoacizi": "aminoacid",
}
# The node kinds of the names no catalog holds (D4); `term` is everything without a role of its own.
UNLINKED_KINDS = frozenset({"term", "property", "constituent", "population", "drug"}) | TYPED_KINDS
# Who a remedy is or is not for, normalized: the states and the groups of people.
POPULATION_NAMES = STATE_NAMES | frozenset(
    {
        "adolescenti",
        "adulti",
        "batrani",
        "bebelusi",
        "copii",
        "copii mici",
        "copil",
        "femei",
        "femei care alapteaza",
        "femei gravide",
        "femei insarcinate",
        "barbati",
        "gravide",
        "mame care alapteaza",
        "perioada alaptarii",
        "perioada de alaptare",
        "perioada de sarcina",
        "perioada sarcinii",
        "persoane in varsta",
        "sugari",
        "sugar",
        "timpul alaptarii",
        "timpul sarcinii",
        "varstnici",
        "adults",
        "children",
        "elderly",
        "infants",
        "pregnant women",
        "breastfeeding women",
    }
)
# The people or the state named right after a RECOMMENDATION denial ("nu este indicat in timpul
# sarcinii"): the first word of a POPULATION_NAMES entry, by its stem, so inflected forms match.
FOR_PEOPLE = re.compile(
    r"\s*(?:(?:in|la|pentru|de|for|during|to)\s+)*(?:"
    + "|".join(
        sorted(
            {
                re.escape(word[:-1] if len(word) > 5 else word)
                for word in {name.split()[0] for name in POPULATION_NAMES} | {"persoane"}
            }
        )
    )
    + r")\w*"
)
# The kinds of node a relation may join (plan 3.3, D4): whether its subject must be a remedy (a
# catalog product, or an unlinked name whose subject type is in REMEDY_TYPES) and the kinds its
# object may be: a kind of node, `herb` (any catalog product), `nutrient` (a product in
# CONSTITUENT_CATEGORIES) or `ingredient` (a catalog product inside a product the catalog does not
# list, usually a mixture: "ceai antigripal contains tei"). A fact outside its signature makes no
# edge.
_EFFECTS = frozenset({"condition", "term", "property"}) | TYPED_KINDS
_WARNED = _EFFECTS | {"herb", "population", "drug"}
RELATION_SIGNATURES: Mapping[str, tuple[bool, frozenset[str]]] = {
    "helps": (True, _EFFECTS),
    "treats": (True, _EFFECTS),
    "prevents": (True, _EFFECTS),
    "side_effect": (True, _EFFECTS),
    "deficiency_causes": (True, _EFFECTS),
    "contraindicated": (True, _WARNED),
    "caution": (True, _WARNED),
    "interacts": (True, frozenset({"herb", "term", "drug"}) | TYPED_KINDS),
    "contains": (
        True,
        frozenset({"term", "constituent", "property", "drug", "nutrient", "ingredient"})
        | TYPED_KINDS,
    ),
    "property": (True, frozenset({"property"})),
    # A cause is never a product of the catalog: "microbi causes usturoi" is the wrong way round.
    "causes": (False, _WARNED - {"herb"}),
}
# Terms that say nothing as a node (measured on run 16, plan A.10.1), normalized; a term of at most
# MAX_EMPTY_TERM_LETTERS letters and digits ("p", "ca", "99") is empty too.
EMPTY_TERMS = frozenset(
    {
        "pulbere",
        "pudra",
        "pudra amestecata",
        "util",
        "utila",
        "utile",
        "scent",
        "planta",
        "plante",
        "plante medicinale",
        "efect",
        "efecte",
        "efecte secundare",
        "beneficii",
        "sanatate",
        "remediu",
        "remedii",
        "tratament",
        "produs",
        "produse",
        "preparat",
        "substante",
    }
)
MAX_EMPTY_TERM_LETTERS = 2
# A use (POSITIVE_RELATIONS) whose quote denies it near its object ("nu ajuta la tuse", "fara
# efect"), on the normalized quote. Not denials: "fara efecte secundare", "ulcere care nu se
# vindeca" (the wound, not the remedy) and a condition ("daca tratamentul nu este eficient, ...").
NEGATION = re.compile(
    r"\b(?:"
    r"nu se recomanda"
    r"|nu (?:il |o |le )?(?:recomanda|ajuta|trateaza|vindeca|previne|amelioreaza)"
    r"|nu (?:este|e|sunt) (?:recomandat|recomandata|recomandate|eficient|eficienta|eficiente"
    r"|indicat|indicata|indicate)"
    r"|nu (?:are|au) (?:niciun |nici un )?efect"
    r"|fara (?:niciun |nici un )?efect"
    r"|ineficient|ineficienta|ineficiente"
    r"|not recommended|no effect|not effective|ineffective"
    r"|(?:does|do|did) not (?:help|treat|prevent|cure|work)"
    r")\b"
)
# Characters from a denial to the object's mention after it, in one normalized sentence: about eight
# words.
NEGATION_DISTANCE = 60
# The end of a sentence or clause in the raw quote; the normalized quote has no punctuation left.
SENTENCE_END = re.compile(r"(?<=[.!?;])\s+")
# A denial that only says who should not take the remedy ("nu se recomanda copiilor").
RECOMMENDATION = re.compile(r"recomand|indicat|recommended")
# A lack worded in a quote ("carenta de vitamina A"): such a `causes` is no side effect, even when
# the extraction did not say the subject's state.
LACK = (
    r"\b(?:carent\w*|lips\w*|deficit\w*|deficien\w*|insuficient\w*|lack"
    r"|nivel\w* (?:\w+ )?(?:scazut\w*|redus\w*)|aport\w* (?:scazut\w*|redus\w*)"
    r"|scad\w* nivelul)\b"
)
# Subjects whose symptoms a text mostly lists for their lack: their `causes` is a side effect only
# when the passage speaks of too much of them or of harm (EXCESS).
NUTRIENT_TYPES = frozenset({"vitamin", "mineral", "aminoacid"})
EXCESS = re.compile(
    r"\b(?:exces\w*|supradoz\w*|doze (?:mari|prea mari|ridicate)|ridicat\w*|prea mult\w*"
    r"|acumular\w*|toxic\w*|intoxic\w*|efecte (?:secundare|adverse)|reactii (?:alergice|adverse)"
    r"|overdose|too much)\b"
)
# Characters between the lack and the subject it is the lack of.
LACK_DISTANCE = 40
RESOURCES = Path(__file__).resolve().parents[1] / "resources"
# Romanian gender and number endings, longest first, cut from a word that keeps 4 letters without
# them; the feminine and plural of "-or" and "-os" go back to them ("tonica" = "tonic",
# "antiinflamatoare" = "antiinflamator").
_ROOT_SWAPS = (
    ("oarele", "or"),
    ("oare", "or"),
    ("orie", "or"),
    ("oasele", "os"),
    ("oase", "os"),
    ("oasa", "os"),
)
# The "-ie" nouns lose the whole ending in every form, so "infectie", "infectia", "infectiei",
# "infectii", "infectiile" and "infectiilor" share "infect" (plan P11).
_ROOT_ENDINGS = (
    "iilor",
    "ilor",
    "elor",
    "ului",
    "iile",
    "ile",
    "ele",
    "lor",
    "iei",
    "ul",
    "ii",
    "ie",
    "ia",
    "ei",
    "le",
    "a",
    "e",
    "i",
)
ROOT_LETTERS = 4
# Words that only announce a property: "efect laxativ" is "laxativ".
_ROOT_HEADS = frozenset(
    {"actiune", "actiuni", "activitate", "efect", "efecte", "proprietate", "proprietati"}
)
# A denial within this many characters after one of these words is a condition, not a denial.
CONDITIONAL = re.compile(r"\b(?:daca|cand|if|when)\b")
CONDITIONAL_SPAN = 30
# Rows of the similarity matrix computed at once (2,048 x 30,000 float32 is about 240 MB).
SIMILARITY_BLOCK = 2_048
_QUALIFIERS = ("plant_part", "preparation_form", "dose", "duration", "population")


def document_trust(document: str) -> float:
    for part in document.replace("\\", "/").split("/")[:3]:
        trust = FOLDER_TRUST.get(part.strip().casefold())
        if trust is not None:
            return trust
    return DEFAULT_TRUST


@dataclass(frozen=True)
class Source:
    text_sha256: str
    document: str
    line_start: int
    line_end: int


@dataclass(frozen=True)
class Claim:
    """A claim of the run with its sources (every occurrence of its fragment's text)."""

    item_id: int
    input_sha256: str
    body: str
    attributes: Mapping[str, Any]
    sources: tuple[Source, ...]


@dataclass(frozen=True)
class Edge:
    src_key: str
    relation: str
    dst_key: str
    support_count: int
    against_count: int
    document_count: int
    weight: float
    against_weight: float = 0.0
    # The facts that say it (Fact.key), the best supported first; none for `form_of`.
    fact_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class Fact:
    """`claims` are the item ids of its claims, the representative (whose statement is the body)
    first; `sources` is the union of their sources and `evidence` the union of the passages they
    cite (knowledge_evidence ids), in order of first citation. `accepted`: the fact may make an edge;
    `statements`, `documents` and the books (with their trust) are those of the claims that support
    it, for that edge (knowledge_edges)."""

    key: str
    body: str
    subject_key: str | None
    attributes: dict[str, Any]
    input_sha256: str
    claims: tuple[int, ...]
    sources: tuple[Source, ...]
    evidence: tuple[str, ...] = ()
    accepted: bool = False
    statements: tuple[str, ...] = ()
    documents: frozenset[str] = frozenset()
    books: Mapping[str, float] = field(default_factory=dict)
    against_books: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class PreviousFact:
    """A fact of the published run, with the fragments its sources had."""

    item_id: int
    body: str
    subject_key: str | None
    attributes: Mapping[str, Any]
    input_sha256: str
    fragments: frozenset[str]


# The book a document belongs to: its folder in the sources the admin trusts (one book or course
# per folder), the document itself elsewhere (the unknown sources' folders are subjects).
def book_of(document: str) -> str:
    path = document.replace("\\", "/")
    if document_trust(path) > DEFAULT_TRUST and "/" in path:
        return path.rsplit("/", 1)[0]
    return path


def books_of(claims: Iterable[Claim]) -> dict[str, float]:
    """The distinct books of some claims, each with the trust of its folder."""
    books: dict[str, float] = {}
    for claim in claims:
        for source in claim.sources:
            book = book_of(source.document)
            books[book] = max(books.get(book, 0.0), document_trust(source.document))
    return books


def term_name(value: object) -> str:
    return normalize_herb_name(value) if isinstance(value, str) else ""


def _kind(key: str) -> str:
    return key.split(":", 1)[0]


def is_unlinked(key: str) -> bool:
    return _kind(key) in UNLINKED_KINDS


def body_pattern(relation: str, dst: str) -> str | None:
    """What an edge gives its subject: "P" a property (the `property` relation, or a use whose
    object is a property node), "K" a constituent, None neither."""
    if relation == "property" or (relation in POSITIVE_RELATIONS and _kind(dst) == "property"):
        return "P"
    return "K" if relation == "contains" else None


# The name's words cut to their roots and joined, so spaces, hyphens, gender and number do not
# tell two names apart.
def root_key(name: str) -> str:
    words = name.replace("-", " ").split()
    if len(words) > 1 and words[0] in _ROOT_HEADS:
        words = words[1:]
    roots = []
    for word in words:
        for ending, back in _ROOT_SWAPS:
            if word.endswith(ending) and len(word) - len(ending) >= ROOT_LETTERS - len(back):
                word = word[: -len(ending)] + back
                break
        else:
            for ending in _ROOT_ENDINGS:
                if word.endswith(ending) and len(word) - len(ending) >= ROOT_LETTERS:
                    word = word[: -len(ending)]
                    break
        roots.append(word)
    return "".join(roots)


def property_vocabulary(language: str) -> frozenset[str] | None:
    """The roots of the reviewed property names of a language (D5), or None without a list: then
    any name used mostly as a property is one."""
    path = RESOURCES / f"knowledge_property_vocabulary.{language}.txt"
    if not path.is_file():
        return None
    return frozenset(
        root_key(term_name(line))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    )


def term_synonyms(language: str) -> dict[str, str]:
    """The canonical name of every reviewed synonym of a language, by root (plan 2026-12-12, C7);
    a canonical name has its own root too. Empty without a list."""
    path = RESOURCES / f"knowledge_term_synonyms.{language}.txt"
    if not path.is_file():
        return {}
    found: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        head, _, variants = line.partition(":")
        canonical = term_name(head)
        for name in (canonical, *(term_name(variant) for variant in variants.split(","))):
            if name and found.setdefault(root_key(name) or name, canonical) != canonical:
                raise ValueError(f"Term synonyms: {name!r} has two canonical names")
    return found


def term_catalog(language: str) -> dict[str, str]:
    """The catalog key of every reviewed unlinked name of a language that names a catalog entry
    (plan 2026-12-15, D18), by root: lines "<name> => <catalog key>" chosen from the candidates of
    scripts.knowledge_term_catalog. Empty without a list."""
    path = RESOURCES / f"knowledge_term_catalog.{language}.txt"
    if not path.is_file():
        return {}
    found: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        head, separator, tail = line.partition("=>")
        name, key = term_name(head), tail.strip()
        if not separator or not name or ":" not in key:
            raise ValueError(f"Term catalog: malformed line {line!r}")
        if found.setdefault(root_key(name) or name, key) != key:
            raise ValueError(f"Term catalog: {name!r} has two catalog keys")
    return found


def is_node_term(name: str) -> bool:
    return 0 < len(name.split()) <= MAX_TERM_WORDS


def _normal(claim: Claim) -> bool:
    return claim.attributes.get("relevance") == "normal"


def _unlinked(claim: Claim, side: str) -> str:
    key = claim.attributes.get(f"{side}_key")
    return "" if isinstance(key, str) and key else term_name(claim.attributes.get(side))


# The unlinked names that may become graph nodes, with the claims using them: the subject of every
# normal claim and the object of a graph relation.
def term_counts(claims: Iterable[Claim]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for claim in claims:
        if not _normal(claim):
            continue
        sides = ("subject", "object") if claim.attributes.get("relation") in GRAPH_RELATIONS else ()
        for side in sides or ("subject",):
            name = _unlinked(claim, side)
            if is_node_term(name):
                counts[name] += 1
    return counts


# For each row, the other rows at cosine >= threshold, computed block by block.
def _neighbours(vectors: np.ndarray, threshold: float) -> list[list[tuple[int, float]]]:
    result: list[list[tuple[int, float]]] = [[] for _ in range(len(vectors))]
    for start in range(0, len(vectors), SIMILARITY_BLOCK):
        block = vectors[start : start + SIMILARITY_BLOCK] @ vectors.T
        rows, columns = np.nonzero(block >= threshold)
        for row, column in zip(rows.tolist(), columns.tolist(), strict=True):
            if start + row != column:
                result[start + row].append((column, float(block[row, column])))
    return result


def merge_terms(
    names: Sequence[str],
    counts: Mapping[str, int],
    vectors: np.ndarray,
    threshold: float = TERM_SYNONYM_COSINE,
) -> dict[str, str]:
    """Each name's canonical name. Names of one root (gender, number, spaces) are one group; the
    most used name of each root then goes through leader clustering: by descending use, it joins the
    closest earlier leader at cosine >= threshold, else it leads, so a group never chains through
    members. A group is named by its shortest name used at least half as often as its most used one:
    the dictionary form ("tanin" for "taninuri") without a rare clipped or foreign form ("alapt",
    "immune system") winning."""
    if not names:
        return {}
    roots: dict[str, list[int]] = {}
    for index, name in enumerate(names):
        roots.setdefault(root_key(name) or name, []).append(index)
    members_of: dict[int, list[str]] = {}
    uses: dict[int, int] = {}
    for group in roots.values():
        head = min(group, key=lambda i: (-counts.get(names[i], 0), names[i]))
        members_of[head] = [names[i] for i in group]
        uses[head] = sum(counts.get(names[i], 0) for i in group)
    heads = sorted(members_of, key=lambda i: (-uses[i], names[i]))
    matrix = np.asarray(vectors, dtype=np.float32)[heads]
    matrix = matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
    neighbours = _neighbours(matrix, threshold)
    leader_of: dict[int, int] = {}
    for position in range(len(heads)):
        best: tuple[int, float] | None = None
        for other, cosine in neighbours[position]:
            if leader_of.get(other) == other and (best is None or cosine > best[1]):
                best = (other, cosine)
        leader_of[position] = position if best is None else best[0]
    groups: dict[int, list[str]] = {}
    for position, leader in leader_of.items():
        groups.setdefault(leader, []).extend(members_of[heads[position]])
    canonical: dict[str, str] = {}
    for members in groups.values():
        most = max(counts.get(member, 0) for member in members)
        name = min(
            (member for member in members if 2 * counts.get(member, 0) >= most),
            key=lambda member: (len(member), -counts.get(member, 0), member),
        )
        canonical.update((member, name) for member in members)
    return canonical


def merge_reviewed_terms(
    names: Sequence[str],
    counts: Mapping[str, int],
    vectors: np.ndarray,
    synonyms: Mapping[str, str],
) -> dict[str, str]:
    """merge_terms after the reviewed synonyms (term_synonyms): each name first becomes its
    canonical name, which names its group whatever its frequency and is never merged with another
    canonical name."""
    reviewed = {name: synonyms.get(root_key(name) or name, name) for name in names}
    uses: Counter[str] = Counter()
    # A canonical name no book writes is compared by its most used variant.
    written: dict[str, int] = {}
    for index, name in enumerate(names):
        canonical = reviewed[name]
        uses[canonical] += counts.get(name, 0)
        best = written.get(canonical)
        if (
            best is None
            or name == canonical
            or (names[best] != canonical and counts.get(name, 0) > counts.get(names[best], 0))
        ):
            written[canonical] = index
    heads = sorted(written)
    groups: dict[str, list[str]] = {}
    for head, name in merge_terms(heads, uses, vectors[[written[h] for h in heads]]).items():
        groups.setdefault(name, []).append(head)
    fixed = set(synonyms.values())
    merged: dict[str, str] = {}
    for name, members in groups.items():
        known = [member for member in members if member in fixed]
        chosen = max(known, key=lambda member: (uses[member], member)) if known else name
        merged.update((member, member if member in fixed else chosen) for member in members)
    return {name: merged[canonical] for name, canonical in reviewed.items()}


# The role an unlinked name plays on one side of a claim.
def _role(claim: Claim, side: str) -> str:
    if side == "object":
        return {"property": "property", "contains": "constituent", "interacts": "drug"}.get(
            str(claim.attributes.get("relation")), "term"
        )
    if claim.attributes.get("constituent_subject") is True:
        return "constituent"
    return "drug" if claim.attributes.get("subject_type") == "medicine" else "term"


def constituent_subjects(claims: Iterable[Claim], low: Iterable[Claim]) -> list[Claim]:
    """The low-relevance claims (subject type `other`) about a constituent that a normal claim says a
    product contains ("alicina este antibacteriana", plan D15), kept as normal: the constituents are
    the link terms of the discovery. `constituent_subject` makes their subject a constituent node,
    which may stand for a remedy (fits_signature)."""
    contained = {
        root_key(name)
        for claim in claims
        if _normal(claim) and claim.attributes.get("relation") == "contains"
        for name in (_unlinked(claim, "object"),)
        if is_node_term(name)
    }
    return [
        replace(
            claim,
            attributes={**claim.attributes, "relevance": "normal", "constituent_subject": True},
        )
        for claim in low
        if claim.attributes.get("subject_type") == "other"
        for name in (_unlinked(claim, "subject"),)
        if is_node_term(name) and root_key(name) in contained
    ]


def catalog_roots(
    terms: Mapping[str, str], excluded: frozenset[str] = frozenset()
) -> dict[str, str]:
    """The catalog key of every root only one entry's names (`terms`, CatalogLinker.terms) have."""
    keys: dict[str, set[str]] = {}
    for term, key in terms.items():
        keys.setdefault(root_key(term), set()).add(key)
    return {
        root: next(iter(found))
        for root, found in keys.items()
        if len(found) == 1 and root and root not in excluded
    }


def linked_forms(
    claims: Iterable[Claim],
    canonical: Mapping[str, str],
    terms: Mapping[str, str],
    excluded: frozenset[str] = frozenset(),
    reviewed: Mapping[str, str] | None = None,
) -> list[Claim]:
    """The claims with the unlinked names that are another form of one catalog entry linked to it
    ("hepatite", "cresterii tensiunii"; plan 2026-12-14, 4.1). `terms` are the catalog's names
    (CatalogLinker.terms); `excluded` the roots whose likeness is an accident ("mersul" is not MERS).
    A root that two entries share links nothing. `reviewed` (term_catalog, plan D18) links the
    names the admin matched to an entry; a key the catalog no longer has links nothing."""
    known = set(terms.values())
    forms = catalog_roots(terms, excluded) | {
        root: key for root, key in (reviewed or {}).items() if key in known
    }
    linked: list[Claim] = []
    for claim in claims:
        found: dict[str, Any] = {}
        for side in ("subject", "object"):
            name = _unlinked(claim, side)
            if name and is_node_term(name):
                key = forms.get(root_key(canonical.get(name, name)))
                if key is not None:
                    found[f"{side}_key"] = key
        linked.append(replace(claim, attributes={**claim.attributes, **found}) if found else claim)
    return linked


def named_uses(claims: Iterable[Claim], canonical: Mapping[str, str]) -> dict[str, tuple[str, ...]]:
    """The unlinked names a use or a cause speaks of, by canonical name, each with the statements of
    its claims, most trusted first: the names whose kind decides an edge (knowledge_node_kinds)."""
    found: dict[str, list[Claim]] = {}
    for claim in claims:
        relation = claim.attributes.get("relation")
        if not _normal(claim) or not (relation in POSITIVE_RELATIONS or relation == "causes"):
            continue
        for side in ("object", "subject") if relation == "causes" else ("object",):
            name = _unlinked(claim, side)
            if is_node_term(name):
                found.setdefault(canonical.get(name, name), []).append(claim)
    return {
        name: tuple(
            dict.fromkeys(
                claim.body for claim in sorted(members, key=lambda c: (-_claim_trust(c), c.item_id))
            )
        )
        for name, members in sorted(found.items())
    }


def node_kinds(
    claims: Iterable[Claim],
    canonical: Mapping[str, str],
    vocabulary: frozenset[str] | None = None,
    typed: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """The kind of every unlinked node name (D4): a population by its name, a property by the
    reviewed vocabulary, else the role it has most often. With a vocabulary only its names are
    properties. `typed` holds the kinds found for the names (knowledge_node_kinds.ANSWERS, by
    canonical name): they come after the properties and before the role."""
    typed = typed or {}
    roles: dict[str, Counter[str]] = {}
    for claim in claims:
        if not _normal(claim):
            continue
        for side in ("subject", "object"):
            name = _unlinked(claim, side)
            if is_node_term(name):
                roles.setdefault(canonical.get(name, name), Counter())[_role(claim, side)] += 1
    kinds: dict[str, str] = {}
    # A tie goes to the plainer kind (the last).
    candidates: tuple[str, ...] = ("property", "constituent", "drug", "term")
    if vocabulary is not None:
        candidates = candidates[1:]
    for name, counted in roles.items():
        if name in POPULATION_NAMES:
            kinds[name] = "population"
        elif vocabulary is not None and root_key(name) in vocabulary:
            kinds[name] = "property"
        elif typed.get(name) == PERSON:
            kinds[name] = "population"
        elif typed.get(name) in TYPED_KINDS:
            kinds[name] = typed[name]
        else:
            kinds[name] = max(reversed(candidates), key=lambda role: counted[role])
    return kinds


# A side's node: its catalog key; else `<kind>:<canonical name>` for a short unlinked name that may
# be a node; else `text:<normalized name>`, which identifies the fact but never makes an edge.
def _side_key(
    claim: Claim,
    side: str,
    canonical: Mapping[str, str],
    kinds: Mapping[str, str],
    node: bool,
) -> str | None:
    key = claim.attributes.get(f"{side}_key")
    if isinstance(key, str) and key:
        return key
    name = term_name(claim.attributes.get(side))
    if not name:
        return None
    if node and is_node_term(name):
        name = canonical.get(name, name)
        return f"{kinds.get(name, 'term')}:{name}"
    return "text:" + name


def _graph_key(key: str) -> bool:
    return not key.startswith("text:")


# Whether the claim's passage words a lack of its subject, or names the condition of that lack.
def _lack(claim: Claim, dst: str) -> bool:
    if re.match(r"condition:(?:deficit|carenta)\b", dst, re.IGNORECASE):
        return True
    words = term_name(claim.attributes.get("subject")).split()
    quote = term_name(claim.attributes.get("quote"))
    return bool(
        words and re.search(rf"{LACK}.{{0,{LACK_DISTANCE}}}?\b{re.escape(words[0][:5])}", quote)
    )


def _of_product(claim: Claim, src: str) -> bool:
    return src.startswith("herb:") or (
        is_unlinked(src) and claim.attributes.get("subject_type") in PRODUCT_TYPES
    )


# Whether a product's `causes` may be read as its side effect: not a worded lack, and for a nutrient
# only with an excess or a harm in the passage.
def _harm(claim: Claim, dst: str) -> bool:
    if _lack(claim, dst):
        return False
    return claim.attributes.get("subject_type") not in NUTRIENT_TYPES or bool(
        EXCESS.search(term_name(claim.attributes.get("quote")))
    )


def fact_relation(claim: Claim, src: str, dst: str) -> str:
    """The relation the claim supports in the graph (D2, D3): `treats` is `helps`; a property that
    is a catalog condition, a process, an organ or a microbe is a use (plan D16; knowledge_edges
    moves it as one); a product that causes has a side effect, its lack
    `deficiency_causes`. A lack the extraction did not mark, and a nutrient's `causes` with no
    excess or harm worded, stay `causes`, without an edge."""
    relation = str(claim.attributes.get("relation", ""))
    if relation == "treats" or (
        relation == "property"
        and (dst.startswith("condition:") or _kind(dst) in ("process", "organ", "microbe"))
    ):
        return "helps"
    if relation == "causes" and _of_product(claim, src):
        state = claim.attributes.get("subject_state")
        if state == "deficiency":
            return "deficiency_causes"
        if state == "excess" or _harm(claim, dst):
            return "side_effect"
    return relation


# A product's side effect, or a `causes` of a product that is no lack (plan N1): no fact. The causes
# between conditions and from a microbe stay; `symptom_of` and the microbe chains rest on them.
def _product_harm(claim: Claim, placed: _Placed) -> bool:
    return placed.relation == "side_effect" or (
        placed.relation == "causes" and _of_product(claim, placed.src)
    )


def with_stated_cause(
    claim: Claim, display: Callable[[str], str], categories: Mapping[str, str]
) -> Claim:
    """The claim, or a `causes` claim turned around when its statement says that its object causes
    its subject: the extraction writes the statement right more often than the two names. A product
    becomes the cause only when the passage words a cause too: "cataplasma pentru entorse" was
    extracted as "Maghiran cauzeaza entorse", and turning it would invent a side effect. The claim
    keeps its own attributes in the database; `cause_turned` marks the turned one here."""
    found = claim.attributes
    if found.get("relation") != "causes":
        return claim
    subject, obj = str(found.get("subject") or ""), str(found.get("object") or "")
    subject_key, key = str(found.get("subject_key") or ""), str(found.get("object_key") or "")
    if not states_opposite(
        claim.body,
        (subject, display(subject_key)) if subject_key else (subject,),
        (obj, display(key)) if key else (obj,),
    ):
        return claim
    subject_type = "medical_condition" if _kind(key) == "condition" else "other"
    if _kind(key) == "herb":
        if not words_cause(str(found.get("quote") or "")):
            return claim
        subject_type = CATEGORY_TYPES.get(categories.get(key, ""), "herb")
    # The state (lack, excess) was the old subject's.
    kept = {name: value for name, value in found.items() if name != "subject_state"}
    return replace(
        claim,
        attributes={
            **kept,
            "subject": obj,
            "object": subject,
            "subject_key": found.get("object_key"),
            "object_key": found.get("subject_key"),
            "subject_type": subject_type,
            "cause_turned": True,
        },
    )


def empty_term(key: str) -> bool:
    if not is_unlinked(key):
        return False
    name = key.split(":", 1)[1]
    return name in EMPTY_TERMS or len(name.replace(" ", "")) <= MAX_EMPTY_TERM_LETTERS


def fits_signature(
    src: str, relation: str, dst: str, subject_type: str, categories: Mapping[str, str]
) -> bool:
    """Whether the relation may join these nodes (RELATION_SIGNATURES); `categories` holds the
    catalog category of a product key."""
    signature = RELATION_SIGNATURES.get(relation)
    if signature is None:
        return False
    remedy_subject, objects = signature
    if remedy_subject:
        if _kind(src) == "condition" or (
            is_unlinked(src) and subject_type not in REMEDY_TYPES and _kind(src) != "constituent"
        ):
            return False
    kinds = {_kind(dst)}
    if categories.get(dst) in CONTAINED_CATEGORIES:
        kinds.add("nutrient")
    if is_unlinked(src) and _kind(dst) == "herb":
        kinds.add("ingredient")
    # People found by name alone ("persoane cu astm") count as a term here, so the loose claims
    # about them stay facts; knowledge_edges keeps them out of the graph.
    if _kind(dst) == "population" and dst.split(":", 1)[1] not in POPULATION_NAMES:
        kinds.add("term")
    return bool(kinds & objects)


# The spans an item stored before the evidence tables (migration 052) marks in its fragment: the
# sentences it cites (`evidence`, level 3 version 3 samples) or its located quote (version 2).
def claim_spans(attributes: Mapping[str, Any]) -> list[tuple[int, int]]:
    evidence = attributes.get("evidence")
    pairs = (
        evidence
        if isinstance(evidence, list)
        else [[attributes.get("quote_start"), attributes.get("quote_end")]]
    )
    return [
        (span[0], span[1])
        for span in pairs
        if isinstance(span, list)
        and len(span) == 2
        and isinstance(span[0], int)
        and isinstance(span[1], int)
        and span[0] < span[1]
    ]


def negated(claim: Claim, relation: str | None = None) -> bool:
    """Whether the claim is denied: the extraction says so, or a use's quote has a denial at most
    NEGATION_DISTANCE characters before the object's mention, in the same sentence of the raw quote
    and not right after a conditional word (plan P10). "Ajuta la tuse, dar nu are efect asupra
    insomniei" does not deny the cough. A denial that only says who should not take the remedy
    ("nu se recomanda copiilor") denies nothing, unless those people are the object. A quote that
    does not name the object denies nothing ("daca medicamentele nu au efect, se poate prescrie
    X")."""
    if claim.attributes.get("negated") is True:
        return True
    if (relation or claim.attributes.get("relation")) not in POSITIVE_RELATIONS:
        return False
    raw = claim.attributes.get("quote")
    target = term_name(claim.attributes.get("object"))
    if not isinstance(raw, str) or not target:
        return False
    for sentence in SENTENCE_END.split(raw):
        quote = term_name(sentence)
        mentions = [match.start() for match in re.finditer(re.escape(target), quote)]
        for match in NEGATION.finditer(quote) if mentions else ():
            denial = match.start()
            if CONDITIONAL.search(quote, max(0, denial - CONDITIONAL_SPAN), denial):
                continue
            people = (
                FOR_PEOPLE.match(quote, match.end())
                if RECOMMENDATION.search(match.group(0))
                else None
            )
            if people is not None and not any(
                people.start() <= mention < people.end() for mention in mentions
            ):
                continue
            if any(0 <= mention - denial <= NEGATION_DISTANCE for mention in mentions):
                return True
    return False


def _polarity(relation: str) -> str | None:
    if relation in POSITIVE_RELATIONS:
        return "positive"
    if relation in NEGATIVE_RELATIONS:
        return "negative"
    return None


def _claim_trust(claim: Claim) -> float:
    return max((document_trust(source.document) for source in claim.sources), default=0.0)


def _distinct(values: Iterable[object], limit: int) -> str:
    seen: dict[str, None] = {}
    for value in values:
        text = str(value or "").strip()
        if text and text.casefold() not in {item.casefold() for item in seen}:
            seen[text] = None
    return "; ".join(list(seen)[:limit])


def _sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


def consolidation_version(language: Language) -> str:
    """The consolidation a published level 3 of a language must carry (plan C3): CONSOLIDATION_VERSION
    with a hash of the reviewed lists and of the questions put to the model, so a changed list or
    prompt outdates the facts without a hand-bumped version. A language without a list of node kinds
    asks nothing (and has no prompts)."""
    from backend.ai import knowledge_edges  # it imports this module

    lists = []
    for name in CONSOLIDATION_LISTS:
        path = RESOURCES / f"{name}.{language}.txt"
        lists.append(path.read_text(encoding="utf-8") if path.is_file() else None)
    questions = None
    if (RESOURCES / f"knowledge_node_kinds.{language}.txt").is_file():
        questions = [
            node_kinds_prompt_sha256(language),
            *(
                knowledge_edges.question_sha256(kind, language)
                for kind in knowledge_edges.QUESTION_KINDS
            ),
        ]
    inputs = _sha256([lists, questions])
    return f"{CONSOLIDATION_VERSION}-{inputs[:16]}"


# Whether a claim stands on its own: it names a catalog entity or warns. The others stay only when
# one of their terms already has an edge with a catalog entity (F2.1).
def _anchored(claim: Claim) -> bool:
    return bool(
        claim.attributes.get("subject_key")
        or claim.attributes.get("object_key")
        or claim.attributes.get("relation") in SAFETY_RELATIONS
    )


def _catalog_key(key: str) -> bool:
    return _kind(key) in ("herb", "condition")


@dataclass(frozen=True)
class _Placed:
    """A claim with its nodes and the relation it supports."""

    claim: Claim
    src: str
    relation: str
    dst: str


def _facts(
    placed: Iterable[_Placed],
    display: Callable[[str], str],
    categories: Mapping[str, str],
) -> list[Fact]:
    groups: dict[tuple[str, str, str], list[Claim]] = {}
    opposite: dict[tuple[str, str], dict[str, list[Claim]]] = {}
    for item in placed:
        groups.setdefault((item.src, item.relation, item.dst), []).append(item.claim)
        polarity = _polarity(item.relation)
        if polarity is not None and not negated(item.claim, item.relation):
            sides = opposite.setdefault((item.src, item.dst), {"positive": [], "negative": []})
            sides[polarity].append(item.claim)

    def name(key: str, claim: Claim, side: str) -> str:
        if is_unlinked(key):
            return key.split(":", 1)[1]
        if _kind(key) == "text":
            return str(claim.attributes.get(side, "")) or key.split(":", 1)[1]
        return display(key)

    facts: list[Fact] = []
    for (src, relation, dst), members in sorted(groups.items()):
        # The claims that are not denied lead and support; the denied ones count against.
        denied = {claim.item_id for claim in members if negated(claim, relation)}
        members.sort(
            key=lambda claim: (claim.item_id in denied, -_claim_trust(claim), claim.item_id)
        )
        lead = members[0]
        supporting = [claim for claim in members if claim.item_id not in denied]
        polarity = _polarity(relation)
        against: list[Claim] = []
        if polarity is not None and (src, dst) in opposite:
            against = list(
                opposite[(src, dst)]["negative" if polarity == "positive" else "positive"]
            )
        against += [claim for claim in members if claim.item_id in denied]
        sources: dict[tuple[str, str, int], Source] = {}
        evidence: dict[str, None] = {}
        for claim in members:
            for source in claim.sources:
                sources.setdefault((source.text_sha256, source.document, source.line_start), source)
            evidence.update(dict.fromkeys(claim.attributes.get("evidence_ids") or ()))
        documents = {source.document for source in sources.values()}
        books, against_books = books_of(supporting), books_of(against)
        types = Counter(str(claim.attributes.get("subject_type", "")) for claim in members)
        subject_key = src if _catalog_key(src) else None
        object_key = dst if _catalog_key(dst) else None
        key = json.dumps([src, relation, dst], ensure_ascii=False)
        attributes: dict[str, Any] = {
            "fact_key": key,
            "subject": name(src, lead, "subject"),
            "subject_type": types.most_common(1)[0][0],
            "relation": relation,
            "object": name(dst, lead, "object"),
            "subject_key": subject_key,
            "object_key": object_key,
            "src_key": src if _graph_key(src) else None,
            "dst_key": dst if _graph_key(dst) else None,
            **{
                field: _distinct(
                    (claim.attributes.get(field) for claim in members), MAX_QUALIFIER_VALUES
                )
                for field in _QUALIFIERS
            },
            # A fact whose every claim is denied is no statement of use or warning.
            "relevance": "normal" if supporting else "low",
            "support_count": len(supporting),
            "against_count": len(against),
            "document_count": len(documents),
            "weight": round(sum(books.values()), 3),
            "against_weight": round(sum(against_books.values()), 3),
            "conflict": bool(against),
            "representative_item_id": lead.item_id,
        }
        if relation == "helps" and any(
            claim.attributes.get("relation") == "treats" for claim in supporting
        ):
            attributes["strength"] = "treats"
        if against:
            attributes["against_relations"] = sorted(
                {str(claim.attributes.get("relation")) for claim in against}
            )
        if denied:
            attributes["negated_count"] = len(denied)
        turned = sum(claim.attributes.get("cause_turned") is True for claim in members)
        if turned:
            attributes["cause_turned_count"] = turned
        accepted = False
        if relation in GRAPH_RELATIONS and _graph_key(src) and _graph_key(dst) and src != dst:
            rejected = None
            if empty_term(src) or empty_term(dst):
                rejected = "empty_term"
            elif relation == "property" and _kind(dst) != "property":
                rejected = "property_vocabulary"
            elif relation == "causes" and any(_of_product(claim, src) for claim in members):
                rejected = "deficiency_wording"
            elif not fits_signature(src, relation, dst, attributes["subject_type"], categories):
                rejected = "signature"
            elif not supporting:
                rejected = "negation"
            if rejected is not None:
                attributes["edge_rejected"] = rejected
            else:
                accepted = True
        facts.append(
            Fact(
                key,
                lead.body,
                subject_key or object_key,
                attributes,
                _sha256(
                    [
                        CONSOLIDATION_VERSION,
                        key,
                        sorted([claim.input_sha256, claim.body] for claim in members),
                    ]
                ),
                tuple(claim.item_id for claim in members),
                tuple(sources.values()),
                tuple(evidence),
                accepted,
                tuple(
                    dict.fromkeys(
                        text
                        for claim in supporting
                        for text in (claim.body, str(claim.attributes.get("quote") or ""))
                        if text
                    )
                ),
                frozenset(source.document for claim in supporting for source in claim.sources),
                books,
                against_books,
            )
        )
    return facts


def consolidate(
    claims: Iterable[Claim],
    canonical: Mapping[str, str],
    display: Callable[[str], str],
    categories: Mapping[str, str] | None = None,
    vocabulary: frozenset[str] | None = None,
    typed: Mapping[str, str] | None = None,
) -> list[Fact]:
    """The facts of the run's normal claims, ordered by their key. `display` names a catalog key in
    the run's language; `categories` holds the catalog category of a product key; `vocabulary` the
    roots of the reviewed property names (property_vocabulary); `typed` the kinds found for the
    other names (node_kinds)."""
    categories = categories or {}
    claims = [with_stated_cause(claim, display, categories) for claim in claims if _normal(claim)]
    kinds = node_kinds(claims, canonical, vocabulary, typed)
    anchored: list[_Placed] = []
    loose: list[_Placed] = []
    for claim in claims:
        relation = str(claim.attributes.get("relation", ""))
        src = _side_key(claim, "subject", canonical, kinds, node=True)
        dst = _side_key(claim, "object", canonical, kinds, node=relation in GRAPH_RELATIONS)
        if src is None or dst is None:
            continue
        placed = _Placed(claim, src, fact_relation(claim, src, dst), dst)
        if _product_harm(claim, placed):
            continue
        (anchored if _anchored(claim) else loose).append(placed)
    facts = _facts(anchored, display, categories)
    # The terms that an accepted fact joins to a catalog entity let the loose claims about them in,
    # whatever its relation: a warning makes no edge, but its term is known. A joined claim reaches
    # the terms it joins in turn, so this repeats until nothing joins, at most JOIN_ROUNDS times
    # (plan D16).
    reached: set[str] = set()
    joined: list[_Placed] = []
    for _ in range(JOIN_ROUNDS):
        reached |= {
            end
            for fact in facts
            if fact.accepted
            for end, other in (
                (fact.attributes["src_key"], fact.attributes["dst_key"]),
                (fact.attributes["dst_key"], fact.attributes["src_key"]),
            )
            if is_unlinked(end) and (_catalog_key(other) or other in reached)
        }
        more = [item for item in loose if item.src in reached or item.dst in reached]
        if len(more) == len(joined):
            break
        joined = more
        facts = _facts([*anchored, *joined], display, categories)
    return facts


def carried_facts(
    previous: Iterable[PreviousFact], kept: set[str], current_fragments: set[str]
) -> list[PreviousFact]:
    """Facts of the published run that the new run no longer has only because every fragment they
    came from left the index: they stay published without sources (plan 5.4c), for at most
    MAX_CARRIED_RUNS runs (a carried fact has no fragment, so nothing else ends it), and never for a
    relation level 3 no longer asks (UNASKED_RELATIONS, plan P9). A fact whose fragments remain but
    whose claims changed is not carried."""
    return [
        fact
        for fact in previous
        if fact.attributes.get("fact_key") not in kept
        and not fact.fragments & current_fragments
        and fact.attributes.get("relation") not in UNASKED_RELATIONS
        and int(fact.attributes.get("carried_runs", 0)) < MAX_CARRIED_RUNS
    ]


# The attributes of a carried fact: nothing supports it in the index any more. Its passages stay
# linked (knowledge_item_evidence); the spans an earlier version kept in "quotes" are dropped.
# `carried_runs` counts the runs it has been carried in.
def carried_attributes(fact: PreviousFact) -> dict[str, Any]:
    return {
        **{name: value for name, value in fact.attributes.items() if name != "quotes"},
        "carried_runs": int(fact.attributes.get("carried_runs", 0)) + 1,
        "support_count": 0,
        "against_count": 0,
        "document_count": 0,
        "weight": 0.0,
        "against_weight": 0.0,
        "conflict": False,
        "against_relations": [],
        "representative_item_id": None,
    }
