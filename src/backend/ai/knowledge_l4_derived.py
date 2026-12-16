"""Level 6's items worded by the code, never by the model (plan 6.1, gate of E11c): the precautions of
a path through an interaction, the conflicts between a product's published warnings and a condition
it would help, and the research gaps.

Pure functions (the texts are the only thing read)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.ai import knowledge_lbd as lbd
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_l4 import (
    ADVICE_WORDS,
    EXCESS_WORDS,
    GAPS,
    MAX_CHAINS_PICKED,
    MAY_CAUSE_WORDS,
    OUTPUT_VERSION,
    PATH_PRECAUTIONS,
    WARNING_CONFLICTS,
    CandidateInput,
    Sample,
    display_key,
    plain,
    unit_key,
)
from backend.ai.knowledge_l4_chains import Chain, Evidence, name_of
from backend.ai.knowledge_l4_validation import normalized
from backend.ai.knowledge_lbd import Graph, Scores
from backend.ai.knowledge_relations import POSITIVE_RELATIONS
from backend.ai.knowledge_text import sha256_text
from backend.core.language import Language
from backend.core.texts import tr


@dataclass(frozen=True)
class Derived:
    """An item the code words: its kind, text, attributes and parents (level-3 facts, level-5
    rules), and its origin."""

    kind: str
    product: str | None
    condition: str
    body: str
    attributes: dict[str, Any]
    facts: tuple[int, ...]
    rule_ids: tuple[int, ...] = ()
    origin: str = "corpus"

    @property
    def unit(self) -> str:
        return unit_key(self.kind, self.product or "", self.condition)


def _t(language: Language, key: str, **params: Any) -> str:
    return plain(tr(f"conversation.{key}", **params), language)


# A precaution's text, or a safety conflict's when the corpus recommends the product for the
# condition: the same reason after either opening.
def _caution_text(
    language: Language, conflict: bool, product: str, condition: str, reason: str
) -> str:
    key = "knowledge_l4_conflict" if conflict else "knowledge_l4_precaution"
    return _t(language, key, product=product, condition=condition, reason=reason)


def _recommended(graph: Graph, product: str, condition: str) -> bool:
    return any(
        edge.relation in POSITIVE_RELATIONS for edge in graph.by_pair.get((product, condition), ())
    )


def path_precautions(
    scores: Scores,
    linker: CatalogLinker,
    language: Language,
    limit: int = PATH_PRECAUTIONS,
    evidence: Evidence = Evidence(),
) -> list[Derived]:
    """The interactions of pattern W on the validated graph (an `interacts` edge worded as a risk and
    anchored by the strict relations, with a term that an anchored edge says helps with the
    condition): a precaution, or a safety conflict when the corpus recommends the product for the
    condition. The warnings about a term the condition causes give none: they read as false ("cere
    prudenta in operatii, iar operatii apare la Boala celiaca"; plan 2026-12-12, D3)."""
    graph = scores.graph
    found: list[Derived] = []
    for candidate in lbd.candidates(scores, "W", int(scores.candidates["W"].sum())):
        paths = [
            path
            for path in lbd.link_paths(graph, candidate.product, candidate.condition, ("W",))
            if path.first[0].relation == "interacts"
            and any(evidence.anchored(edge) for edge in path.second)
        ]
        if not paths:
            continue
        path = paths[0]
        product = display_key(candidate.product, linker, language)
        condition = display_key(candidate.condition, linker, language)
        term = display_key(path.term, linker, language)
        reason = _t(
            language, "knowledge_l4_reason_risk", product=product, condition=condition, term=term
        )
        conflict = _recommended(graph, candidate.product, candidate.condition)
        text = _caution_text(language, conflict, product, condition, reason)
        edges = [*path.first, *[edge for edge in path.second if evidence.anchored(edge)][:2]]
        found.append(
            Derived(
                "safety_conflict" if conflict else "precaution",
                candidate.product,
                candidate.condition,
                text,
                {
                    "source": "path",
                    "term": path.term,
                    "edges": [[e.src, e.relation, e.dst, e.fact_id] for e in edges],
                    "report": conflict,
                },
                tuple(dict.fromkeys(edge.fact_id for edge in edges)),
            )
        )
        if len(found) >= limit:
            break
    return found


_SENTENCES = re.compile(r"(?<=[.!?;])\s+|\n+")


# Whether a warning speaks against using the product for the condition: it names the condition, not
# only for too much of the product, in a sentence that does more than list it among the effects.
def _against(text: str, condition: str, linker: CatalogLinker) -> bool:
    if EXCESS_WORDS.search(normalized(text)):
        return False
    naming = [part for part in _SENTENCES.split(text) if condition in linker.terms_in(part)]
    return any(
        not MAY_CAUSE_WORDS.search(sentence) or ADVICE_WORDS.search(sentence)
        for sentence in map(normalized, naming)
    )


# The patterns a connection's reason is worded by, and those worded with the other product that
# carries the chain to the condition.
_REASONS = {"P": "property", "K": "constituent", "M": "effect", "N": "analog", "KGE": "analog"}
_REASONS.update({"S": "symptom", "R": "rule"})
_THROUGH = frozenset({"P", "K", "M"})


def _reason(
    chain: Chain, product: str, condition: str, linker: CatalogLinker, language: Language
) -> str:
    name = _REASONS.get(chain.pattern, "other")
    last = chain.links[-1] if chain.links else None
    via = chain.via or (
        last.src
        if last is not None and last.src.startswith("herb:") and last.src != product
        else ""
    )
    params = {
        "term": display_key(chain.term, linker, language),
        "condition": display_key(condition, linker, language),
    }
    carrier = display_key(via, linker, language) if via else ""
    # A constituent that is a product itself ("vitamina A") is no other product carrying it.
    if chain.pattern in _THROUGH and carrier and carrier != params["term"]:
        return _t(language, f"knowledge_l6_reason_{name}_via", via=carrier, **params)
    return _t(language, f"knowledge_l6_reason_{name}", **params)


# A connection worded by the code from its chains (plan 2026-12-15, X1): the model only picked up to
# three of the chains the code had built and ordered, and worded them. The first chains that may
# stand alone are taken (the first chain when none may), each one reason, in the run's language.
def connection_sample(
    candidate: CandidateInput, linker: CatalogLinker, language: Language
) -> Sample:
    numbered = list(enumerate(candidate.chains, start=1))
    picked = [(number, chain) for number, chain in numbered if chain.specific]
    picked = picked[:MAX_CHAINS_PICKED] or numbered[:1]
    reasons = dict.fromkeys(
        _reason(chain, candidate.product, candidate.condition, linker, language)
        for _, chain in picked
    )
    statement = _t(
        language,
        "knowledge_l6_connection",
        product=display_key(candidate.product, linker, language),
        condition=display_key(candidate.condition, linker, language),
        reasons="; ".join(reasons),
    )
    return Sample(
        statement=statement[:1].upper() + statement[1:],
        chains=tuple(number for number, _ in picked),
        terms=frozenset(chain.term for _, chain in picked),
    )


# The (product, condition) pairs a product's published level 2 contraindication or warning speaks
# against (_against), so that level 6 never proposes such a use and level 7's tribunal marks it
# (plan 2026-12-15, N10). `warnings` are (kind, text, origin) by product key.
def against_pairs(
    warnings: Mapping[str, Sequence[tuple[str, str, str]]], linker: CatalogLinker
) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for product, messages in warnings.items():
        for kind, text, _origin in messages:
            if kind not in ("contraindication", "warning"):
                continue
            named = {
                key
                for part in _SENTENCES.split(text)
                for key in linker.terms_in(part)
                if key.startswith("condition:")
            }
            found |= {
                (product, condition) for condition in named if _against(text, condition, linker)
            }
    return found


def warning_conflicts(
    graph: Graph,
    warnings: Mapping[str, Sequence[tuple[str, str, str]]],
    linker: CatalogLinker,
    language: Language,
    limit: int = WARNING_CONFLICTS,
    evidence: Evidence = Evidence(),
) -> list[Derived]:
    """A use the corpus recommends (an anchored edge) against an existing contraindication or
    warning of the product that names the condition by one of its catalog names ("obstructie
    bronsica" is no "Bronsita"), unless it only warns about too much of the product or only says
    that it may cause the condition (_against; plan 6.1, origin `warning`): the warning is quoted verbatim and labelled by where it comes from, the
    model's knowledge or a documentary source (`warnings` are (kind, text, origin))."""
    found: list[Derived] = []
    for (product, condition), edges in sorted(graph.by_pair.items()):
        if not (product.startswith("herb:") and condition.startswith("condition:")):
            continue
        uses = [
            edge
            for edge in edges
            if edge.relation in POSITIVE_RELATIONS and evidence.anchored(edge)
        ]
        if not uses:
            continue
        against = [
            (kind, text, origin)
            for kind, text, origin in warnings.get(product, ())
            if kind in ("contraindication", "warning") and _against(text, condition, linker)
        ]
        if not against:
            continue
        _kind, warning, warning_origin = against[0]
        found.append(
            Derived(
                "safety_conflict",
                product,
                condition,
                _t(
                    language,
                    "knowledge_l4_warning_conflict_source"
                    if warning_origin == "source"
                    else "knowledge_l4_warning_conflict",
                    product=display_key(product, linker, language),
                    condition=display_key(condition, linker, language),
                    warning=warning,
                ),
                {
                    "source": "warning",
                    "warnings": [
                        {"kind": kind, "text": text, "origin": origin}
                        for kind, text, origin in against
                    ],
                    "edges": [[e.src, e.relation, e.dst, e.fact_id] for e in uses],
                    "report": True,
                },
                tuple(dict.fromkeys(edge.fact_id for edge in uses)),
                origin="warning",
            )
        )
    found.sort(
        key=lambda item: (
            -sum(len(e.documents) for e in graph.by_pair[(item.product or "", item.condition)]),
            item.unit,
        )
    )
    return found[:limit]


def gap_items(
    graph: Graph, linker: CatalogLinker, language: Language, limit: int = GAPS
) -> list[Derived]:
    """Pattern G: a condition whose main documented terms no product linked to it has."""
    found: list[Derived] = []
    for gap in lbd.gaps(graph)[:limit]:
        edges = [
            edge
            for term, _, _ in gap.terms
            for edge in graph.by_pair.get((term, gap.condition), ())
            if edge.relation in POSITIVE_RELATIONS
        ]
        found.append(
            Derived(
                "research_gap",
                None,
                gap.condition,
                _t(
                    language,
                    "knowledge_l4_gap",
                    condition=display_key(gap.condition, linker, language),
                    terms=", ".join(f"„{name_of(term)}”" for term, _, _ in gap.terms),
                    products=gap.products,
                ),
                {
                    "terms": [term for term, _, _ in gap.terms],
                    "documented": gap.documented,
                    "products": gap.products,
                    "edges": [[e.src, e.relation, e.dst, e.fact_id] for e in edges],
                },
                tuple(dict.fromkeys(edge.fact_id for edge in edges)),
            )
        )
    return found


def derived_attributes(item: Derived) -> dict[str, Any]:
    keys = [key for key in (item.product, item.condition) if key]
    return {
        "unit": item.unit,
        "a_key": item.product,
        "c_key": item.condition,
        "keys": keys,
        **item.attributes,
    }


def derived_input_sha(item: Derived) -> str:
    return sha256_text(
        json.dumps([OUTPUT_VERSION, item.unit, item.body, sorted(item.facts)], ensure_ascii=False)
    )
