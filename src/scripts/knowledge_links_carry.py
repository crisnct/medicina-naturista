"""What a run of the links level keeps of the published links (plan 2026-12-12, C4): the items
whose chains and statement still pass the checks on the new validated graph."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from backend.ai import knowledge_kge as kge
from backend.ai.knowledge_link_chains import Chain, Evidence
from backend.ai.knowledge_links import MODEL_KINDS, Chosen, Counting, chosen_pair, rechecked
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.core.language import Language

if TYPE_CHECKING:
    from scripts.knowledge_links_build import Inputs


@dataclass
class Carried:
    """An item of the published links whose chains hold on the new graph."""

    kind: str
    body: str
    attributes: dict[str, Any]
    chosen: Chosen
    chains: list[Chain]
    status: str
    previous_status: str | None


# The share of the model's answers that agree on an item's mechanism, as the chat orders them.
def _agreed_share(attributes: Mapping[str, Any]) -> float:
    found = attributes.get("agreement") or {}
    return int(found.get("agreeing") or 0) / max(1, int(found.get("samples") or 0))


# The items of the published links the new run keeps: their chains and statement checked again on
# the validated graph as a new sample's (knowledge_links.rechecked; plan 2026-12-12, C4), their status
# from the facts and the windows (check 6), the decided ones first, then in the chat's order
# (knowledge_view). At most `limit` hypotheses; the connections have no limit (2026-12-07). The
# hypotheses the corpus now contradicts are not carried (plan 2026-12-15, P25). Also the hypotheses
# left out, contradicted or over the cap, which the run counts as tried.
def carry(
    repository: KnowledgeRepository,
    active_run_id: int | None,
    inputs: Inputs,
    product_cosine: Any,
    language: Language,
    rows_by_pair: Mapping[tuple[str, str], set[str]],
    limit: int,
    counters: dict[str, Any],
    evidence: Evidence,
    count: Counting | None = None,
    published: Sequence[tuple[int, str, str, dict[str, Any], str | None]] | None = None,
) -> tuple[list[Carried], list[Carried]]:
    """`published` is the published run's items (repository.run_items) when the caller has read
    them; `count` holds the part "carry" (their number) reserved."""
    if active_run_id is None or limit <= 0:
        if count is not None:
            count.close("carry")
        return [], []
    scores, graph = inputs.scores, inputs.scores.graph
    # A resumed run carries again: the count is this pass's, not a sum.
    counters["carried_dropped"] = 0
    counters["carried_contradicted"] = 0
    contradicted: list[Carried] = []
    # The published hypotheses the novelty filter would no longer let through: their pair is now
    # named together or through a form of the condition, with no fact linking it (plan P22).
    known = inputs.known.pairs()
    # The pairs warned about, by a fact or by the published rankings and safety lists, closed over
    # the forms.
    warned = inputs.known.warned_pairs()
    counters["carried_not_new"] = 0
    found: list[Carried] = []
    if published is None:
        published = repository.run_items(active_run_id, MODEL_KINDS)
    if count is not None:
        count.expect(len(published), "carry")
    for _item_id, kind, body, attributes, status in published:
        if count is not None:
            count.tick()
        product, condition = attributes.get("a_key"), attributes.get("c_key")
        if not isinstance(product, str) or not isinstance(condition, str):
            continue
        chosen = chosen_pair(scores, kind, product, condition, "all", evidence)
        chains = (
            rechecked(
                body,
                attributes.get("chains"),
                chosen,
                graph,
                kge.neighbours(graph, product_cosine, product, condition, evidence.anchored),
                evidence,
                inputs.linker,
                inputs.names,
                language,
            )
            if chosen is not None
            else None
        )
        if chosen is None or chains is None:
            counters["carried_dropped"] += 1
            continue
        relations = rows_by_pair.get((product, condition), set())
        if (
            kind == "hypothesis"
            and (product, condition) in known
            and (product, condition) not in inputs.known.linked
        ):
            counters["carried_not_new"] += 1
        decided = None
        if kind == "hypothesis" and (product, condition) in known:
            decided = (
                "supported"
                if relations & {"helps", "treats", "prevents"}
                else "contradicted"
                if relations & {"contraindicated", "caution", "side_effect"}
                or (product, condition) in warned
                else None
            )
        entry = Carried(
            kind, body, dict(attributes), chosen, chains, decided or "no_evidence", status
        )
        if decided == "contradicted":
            counters["carried_contradicted"] += 1
            contradicted.append(entry)
            continue
        found.append(entry)
    found.sort(
        key=lambda item: (
            item.status == "no_evidence",
            not item.chosen.robust,
            not any(chain.specific for chain in item.chains),
            -_agreed_share(item.attributes),
            -len(item.attributes.get("convergence") or []),
        )
    )
    kept: list[Carried] = []
    over_cap: list[Carried] = []
    hypotheses = 0
    for item in found:
        if item.kind == "connection" or hypotheses < limit:
            kept.append(item)
            hypotheses += item.kind != "connection"
        else:
            over_cap.append(item)
    counters["carried_over_cap"] = len(over_cap)
    return kept, [*contradicted, *over_cap]
