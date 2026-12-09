"""Level 3 consolidation (plan 2026-11-27, phase 3 and 3.5b): the run's claims become facts and the
typed graph `kg_edges`.

Pure functions. A fact is every normal-relevance claim with the same canonical subject, relation and
object: the catalog key where the claim links, otherwise `term:<name>`, the name normalized (lower
case, no diacritics) with its synonyms merged by embedding under one dictionary-form name. A fact
counts its claims, its distinct documents and the claims of the opposite polarity on the same pair
(a conflict, like `mixed` in herb_positive). An edge weighs the distinct documents (books, not
fragments) by the trust of their folder, minus the opposing documents. Low-relevance claims, doses
and preparation steps never become edges.

Graph cleanup (plan 3.3, E8c), without the model: a fact whose subject or object does not fit its
relation's signature, a use whose quote denies it, and an empty or one- or two-letter term make no
edge; the fact stays, with the reason in `edge_rejected`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.ai.herb_index_catalog import normalize_herb_name

# Bumped when the meaning of the facts or edges changes: a published level 3 without this version is
# outdated, and the next start consolidates a new run (the extraction comes from the cache).
CONSOLIDATION_VERSION = 2
# Relations between two concepts; `dose` and `preparation` qualify a subject and stay facts only.
GRAPH_RELATIONS = frozenset(
    {
        "helps",
        "treats",
        "prevents",
        "contraindicated",
        "interacts",
        "side_effect",
        "causes",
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
# Catalog categories that are constituents of other products: "gutui contains vitamina A" is an edge,
# "patrunjel contains usturoi" is not. The catalog has no category for mixtures.
CONSTITUENT_CATEGORIES = frozenset({"vitamine", "minerale", "aminoacizi"})
# The kinds of node a relation may join (plan 3.3): whether its subject must be a remedy (a catalog
# product, or a term whose subject type is in REMEDY_TYPES) and the kinds its object may be:
# `condition`, `term`, `herb` (any catalog product), `constituent` (a product in
# CONSTITUENT_CATEGORIES) or `ingredient` (a catalog product inside a product the catalog does not
# list, usually a mixture: "ceai antigripal contains tei"). A fact outside its signature makes no
# edge.
_ANY_OBJECT = frozenset({"condition", "term", "herb"})
RELATION_SIGNATURES: Mapping[str, tuple[bool, frozenset[str]]] = {
    "helps": (True, frozenset({"condition", "term"})),
    "treats": (True, frozenset({"condition", "term"})),
    "prevents": (True, frozenset({"condition", "term"})),
    "side_effect": (True, frozenset({"condition", "term"})),
    "contraindicated": (True, _ANY_OBJECT),
    "caution": (True, _ANY_OBJECT),
    "interacts": (True, frozenset({"herb", "term"})),
    "contains": (True, frozenset({"term", "constituent", "ingredient"})),
    "property": (True, frozenset({"term"})),
    "causes": (False, _ANY_OBJECT),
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
# Characters between a denial and the object's mention in the normalized quote: about eight words.
NEGATION_DISTANCE = 60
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


@dataclass(frozen=True)
class Fact:
    """`claims` are the item ids of its claims, the representative (whose statement is the body)
    first; `sources` is the union of their sources and `evidence` the union of the passages they
    cite (knowledge_evidence ids), in order of first citation."""

    key: str
    body: str
    subject_key: str | None
    attributes: dict[str, Any]
    input_sha256: str
    claims: tuple[int, ...]
    sources: tuple[Source, ...]
    edge: Edge | None
    evidence: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreviousFact:
    """A fact of the published run, with the fragments its sources had."""

    item_id: int
    body: str
    subject_key: str | None
    attributes: Mapping[str, Any]
    input_sha256: str
    fragments: frozenset[str]


def term_name(value: object) -> str:
    return normalize_herb_name(value) if isinstance(value, str) else ""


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
    """Each name's canonical name. Leader clustering: by descending use, a name joins the closest
    earlier leader at cosine >= threshold, else it leads, so a group never chains through members.
    A group is named by its shortest name used at least half as often as its most used one: the
    dictionary form ("tanin" for "taninuri") without a rare clipped or foreign form ("alapt",
    "immune system") winning."""
    if not names:
        return {}
    matrix = np.asarray(vectors, dtype=np.float32)
    matrix = matrix / np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
    neighbours = _neighbours(matrix, threshold)
    order = sorted(range(len(names)), key=lambda i: (-counts.get(names[i], 0), names[i]))
    leader_of: dict[int, int] = {}
    for index in order:
        best: tuple[int, float] | None = None
        for other, cosine in neighbours[index]:
            if leader_of.get(other) == other and (best is None or cosine > best[1]):
                best = (other, cosine)
        leader_of[index] = index if best is None else best[0]
    groups: dict[int, list[str]] = {}
    for index, leader in leader_of.items():
        groups.setdefault(leader, []).append(names[index])
    canonical: dict[str, str] = {}
    for members in groups.values():
        most = max(counts.get(member, 0) for member in members)
        name = min(
            (member for member in members if 2 * counts.get(member, 0) >= most),
            key=lambda member: (len(member), -counts.get(member, 0), member),
        )
        canonical.update((member, name) for member in members)
    return canonical


# A side's node: its catalog key; else `term:<canonical name>` for a short unlinked name that may be a
# node; else `text:<normalized name>`, which identifies the fact but never makes an edge.
def _side_key(claim: Claim, side: str, canonical: Mapping[str, str], node: bool) -> str | None:
    key = claim.attributes.get(f"{side}_key")
    if isinstance(key, str) and key:
        return key
    name = term_name(claim.attributes.get(side))
    if not name:
        return None
    if node and is_node_term(name):
        return "term:" + canonical.get(name, name)
    return "text:" + name


def _graph_key(key: str) -> bool:
    return not key.startswith("text:")


def _kind(key: str) -> str:
    return key.split(":", 1)[0]


def empty_term(key: str) -> bool:
    if _kind(key) != "term":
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
        kind = _kind(src)
        if kind == "condition" or (kind == "term" and subject_type not in REMEDY_TYPES):
            return False
    kinds = {_kind(dst)}
    if categories.get(dst) in CONSTITUENT_CATEGORIES:
        kinds.add("constituent")
    if _kind(src) == "term" and _kind(dst) == "herb":
        kinds.add("ingredient")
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


def negated(claim: Claim) -> bool:
    """Whether a use's quote denies it: a denial within NEGATION_DISTANCE characters of the
    object's mention in the quote, not right after a conditional word. A quote that does not name
    the object denies nothing ("daca medicamentele nu au efect, se poate prescrie X")."""
    if claim.attributes.get("relation") not in POSITIVE_RELATIONS:
        return False
    quote = term_name(claim.attributes.get("quote"))
    denials = [
        match.start()
        for match in NEGATION.finditer(quote)
        if not CONDITIONAL.search(quote, max(0, match.start() - CONDITIONAL_SPAN), match.start())
    ]
    target = term_name(claim.attributes.get("object"))
    if not denials or not target:
        return False
    mentions = [match.start() for match in re.finditer(re.escape(target), quote)]
    return any(
        abs(denial - mention) <= NEGATION_DISTANCE for denial in denials for mention in mentions
    )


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


def consolidate(
    claims: Iterable[Claim],
    canonical: Mapping[str, str],
    display: Callable[[str], str],
    categories: Mapping[str, str] | None = None,
) -> list[Fact]:
    """The facts of the run's normal claims, ordered by their key. `display` names a catalog key in
    the run's language; `categories` holds the catalog category of a product key."""
    categories = categories or {}
    groups: dict[tuple[str, str, str], list[Claim]] = {}
    opposite: dict[tuple[str, str], dict[str, list[Claim]]] = {}
    for claim in claims:
        if not _normal(claim):
            continue
        relation = str(claim.attributes.get("relation", ""))
        src = _side_key(claim, "subject", canonical, node=True)
        dst = _side_key(claim, "object", canonical, node=relation in GRAPH_RELATIONS)
        if src is None or dst is None:
            continue
        groups.setdefault((src, relation, dst), []).append(claim)
        polarity = _polarity(relation)
        if polarity is not None:
            sides = opposite.setdefault((src, dst), {"positive": [], "negative": []})
            sides[polarity].append(claim)

    def name(key: str, claim: Claim, side: str) -> str:
        kind, _, value = key.partition(":")
        if kind == "term":
            return value
        if kind == "text":
            return str(claim.attributes.get(side, "")) or value
        return display(key)

    facts: list[Fact] = []
    for (src, relation, dst), members in sorted(groups.items()):
        members.sort(
            key=lambda claim: (
                -_claim_trust(claim),
                claim.item_id,
            )
        )
        lead = members[0]
        polarity = _polarity(relation)
        against: list[Claim] = []
        if polarity is not None:
            against = opposite[(src, dst)]["negative" if polarity == "positive" else "positive"]
        sources: dict[tuple[str, str, int], Source] = {}
        evidence: dict[str, None] = {}
        for claim in members:
            for source in claim.sources:
                sources.setdefault((source.text_sha256, source.document, source.line_start), source)
            evidence.update(dict.fromkeys(claim.attributes.get("evidence_ids") or ()))
        documents = {source.document for source in sources.values()}
        against_documents = {source.document for claim in against for source in claim.sources}
        weight = max(
            0.0,
            sum(map(document_trust, documents)) - sum(map(document_trust, against_documents)),
        )
        types = Counter(str(claim.attributes.get("subject_type", "")) for claim in members)
        subject_key = src if src.split(":", 1)[0] in ("herb", "condition") else None
        object_key = dst if dst.split(":", 1)[0] in ("herb", "condition") else None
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
            "relevance": "normal",
            "support_count": len(members),
            "against_count": len(against),
            "document_count": len(documents),
            "weight": round(weight, 3),
            "conflict": bool(against),
            "representative_item_id": lead.item_id,
        }
        if against:
            attributes["against_relations"] = sorted(
                {str(claim.attributes.get("relation")) for claim in against}
            )
        edge = None
        if relation in GRAPH_RELATIONS and _graph_key(src) and _graph_key(dst) and src != dst:
            # The edge counts only the claims whose quote does not deny them.
            supporting = [claim for claim in members if not negated(claim)]
            if len(supporting) < len(members):
                attributes["negated_count"] = len(members) - len(supporting)
            rejected = None
            if empty_term(src) or empty_term(dst):
                rejected = "empty_term"
            elif not fits_signature(src, relation, dst, attributes["subject_type"], categories):
                rejected = "signature"
            elif not supporting:
                rejected = "negation"
            if rejected is not None:
                attributes["edge_rejected"] = rejected
            else:
                edge_documents = {
                    source.document for claim in supporting for source in claim.sources
                }
                edge_weight = max(
                    0.0,
                    sum(map(document_trust, edge_documents))
                    - sum(map(document_trust, against_documents)),
                )
                edge = Edge(
                    src,
                    relation,
                    dst,
                    len(supporting),
                    len(against),
                    len(edge_documents),
                    round(edge_weight, 3),
                )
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
                edge,
                tuple(evidence),
            )
        )
    return facts


def carried_facts(
    previous: Iterable[PreviousFact], kept: set[str], current_fragments: set[str]
) -> list[PreviousFact]:
    """Facts of the published run that the new run no longer has only because every fragment they
    came from left the index: they stay published without sources (plan 5.4c). A fact whose
    fragments remain but whose claims changed is not carried."""
    return [
        fact
        for fact in previous
        if fact.attributes.get("fact_key") not in kept and not fact.fragments & current_fragments
    ]


# The attributes of a carried fact: nothing supports it in the index any more. Its passages stay
# linked (knowledge_item_evidence); the spans an earlier version kept in "quotes" are dropped.
def carried_attributes(fact: PreviousFact) -> dict[str, Any]:
    return {
        **{name: value for name, value in fact.attributes.items() if name != "quotes"},
        "support_count": 0,
        "against_count": 0,
        "document_count": 0,
        "weight": 0.0,
        "conflict": False,
        "against_relations": [],
        "representative_item_id": None,
    }
