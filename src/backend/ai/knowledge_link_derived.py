"""The links' items worded by the code, never by the model (plan 6.1, gate of E11c): the research
gaps and the connections (X1). The precautions and the warning conflicts were removed with the
negative output of the levels built from the corpus (plan 2026-12-15, N8); the warnings remain
filters only (against_pairs).

Pure functions (the texts are the only thing read)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from backend.ai import knowledge_lbd as lbd
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_lbd import Graph
from backend.ai.knowledge_link_chains import Chain, name_of
from backend.ai.knowledge_link_validation import normalized
from backend.ai.knowledge_links import (
    ADVICE_WORDS,
    EXCESS_WORDS,
    GAPS,
    MAX_CHAINS_PICKED,
    MAY_CAUSE_WORDS,
    OUTPUT_VERSION,
    CandidateInput,
    Sample,
    display_key,
    plain,
    unit_key,
)
from backend.ai.knowledge_relations import POSITIVE_RELATIONS
from backend.ai.knowledge_text import sha256_text
from backend.core.language import Language
from backend.core.texts import tr


@dataclass(frozen=True)
class Derived:
    """An item the code words: its kind, text, attributes and parents (facts, the themes' rules),
    and its origin."""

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
        return _t(language, f"knowledge_link_reason_{name}_via", via=carrier, **params)
    return _t(language, f"knowledge_link_reason_{name}", **params)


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
        "knowledge_link_connection",
        product=display_key(candidate.product, linker, language),
        condition=display_key(candidate.condition, linker, language),
        reasons="; ".join(reasons),
    )
    return Sample(
        statement=statement[:1].upper() + statement[1:],
        chains=tuple(number for number, _ in picked),
        terms=frozenset(chain.term for _, chain in picked),
    )


# The (product, condition) pairs a product's published safety-list contraindication or warning
# speaks against (_against), so that the links never propose such a use and the dreams' tribunal
# marks it (plan 2026-12-15, N10). `warnings` are (kind, text, origin) by product key.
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
                    "knowledge_link_gap",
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
