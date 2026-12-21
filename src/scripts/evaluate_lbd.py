"""The links' literature-based discovery and its ranker, measured on the published graph (plan 6.2,
6.3; E11a, E11b); read-only.

Reads the graph of the facts the published themes were built on as a links run reads it (the edges
its validation keeps; plan 2026-12-15, D9), the themes, the dossier vectors and the index fragments
(the novelty filter's co-mentions), runs the hidden-sources evaluation and trains and evaluates the
ranker on it (knowledge_lbd_holdout, knowledge_lbd_ranker; a few minutes), and lists the best
candidates of every pattern and of the ranker with their paths and facts for the admin to read.
With --kge it also trains the KGE that ranks the links (knowledge_kge, on the GPU: three seeds per
hidden set, ~2 hours; stop the vLLM servers first) on every hidden set and compares it with
Adamic-Adar, which it replaced (plan 6.6): over the path candidates (what the links rank) and over
every unknown pair; it also counts the hidden pairs a run would choose (knowledge_links.choose),
with bootstrap intervals over the hidden pairs (D9), and ranks by two KGE variants against the
hubs, double-centred and per condition, with the distinct conditions and products of each ranking's
first 200 (D10): aiWork/knowledge-links-lbd/<language>-facts-run<id>.md (never overwritten: a
second run writes -2, -3,
...), the figures also as .json next to it. Nothing is written to the database and no language
model is called.

    python -m scripts.evaluate_lbd [--language ro] [--per-pattern 5] [--no-holdout] [--kge [shared]]

`--kge shared` measures the shared pairs hidden alone: the KGE cache holds that training after every
links run (it is read, never written here), so it takes seconds, else one training (~6 minutes).

With --general-terms it only measures, on the validated graph, the rule for the general link terms
against the one before it (plan 2026-12-12, C3; general_terms_evaluation) and prints its figures.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path, PurePosixPath
from typing import Any

import numpy as np

from backend.ai import knowledge_kge as kge
from backend.ai.index_state import IndexUnavailable
from backend.ai.knowledge_consolidation import is_unlinked
from backend.ai.knowledge_lbd import (
    LINK_PATTERNS,
    MODEL,
    RANKING_MEASURES,
    SCOPES,
    Candidate,
    Gap,
    LbdEdge,
    LinkPath,
    Scores,
    build_graph,
    candidates,
    gaps,
    link_paths,
    ranking,
    rules_for,
    score,
    with_kge,
)
from backend.ai.knowledge_lbd_holdout import (
    LbdInputs,
    Tally,
    bootstrap_interval,
    hidden_ranks,
    holdouts,
    record,
)
from backend.ai.knowledge_lbd_ranker import (
    RANKER,
    Ranker,
    candidate_mask,
    features,
    ranked,
    ranker_evaluation,
)
from backend.ai.knowledge_link_chains import (
    Chain,
    Evidence,
    candidate_paths,
    general_terms,
    grounded_chains,
    holds,
)
from backend.ai.knowledge_links import NEW_HYPOTHESES, NEW_RULE_HYPOTHESES, choose
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.config import Settings, configure_settings, knowledge_languages
from backend.core.language import Language
from backend.core.learning import THEMES_LEVEL

logger = logging.getLogger("naturist.knowledge")

REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-links-lbd"
# The groups the admin reads (plan 6.2: P, K, S and N, the rules' hypotheses R, the gaps G; the
# precautions W left with N8).
REVIEW_SCOPES = (*LINK_PATTERNS, "R")
PATTERN_NAMES = {
    "P": "property",
    "K": "constituent",
    "S": "symptom (symptomatic only)",
    "N": "analog",
    "R": "the themes' rules",
    "M": "same effect on a process or a microbe",
    "all": "P, K, S and N together",
}
EDGES_SHOWN = 2
# The attempts at a random pair no source states, per hidden pair (general_terms_evaluation).
UNSTATED_TRIES = 60
# The ranker's best candidates listed for the admin (plan 6.3; E11b).
LEARNED_SHOWN = 15
THROUGH_SHOWN = 8
# The KGE variants measured against the raw scores (_kge_variants; plan 2026-12-15, D10).
VARIANTS = ("kge_centred", "kge_percentile")


def _name(key: str) -> str:
    return key.split(":", 1)[-1]


def _document(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).stem


def _edge_text(edge: LbdEdge, bodies: Mapping[int, str]) -> str:
    documents = ", ".join(sorted(_document(document) for document in edge.documents)[:3])
    return (
        f"{_name(edge.src)} --{edge.relation}--> {_name(edge.dst)}: "
        f"„{bodies.get(edge.fact_id, '?')}” ({documents})"
    )


def _path_lines(path: LinkPath, bodies: Mapping[int, str]) -> list[str]:
    if path.pattern == "N":
        head = f"- N: analog {_name(path.term)} (cosine {path.similarity:.2f})"
    else:
        head = f"- {path.pattern}: through „{_name(path.term)}” (weight {path.weight:g})"
    lines = [head]
    lines += [f"  - A-B: {_edge_text(edge, bodies)}" for edge in path.first[:EDGES_SHOWN]]
    lines += [f"  - B-C: {_edge_text(edge, bodies)}" for edge in path.second[:EDGES_SHOWN]]
    if path.through:
        shown = ", ".join(_name(key) for key in path.through[:THROUGH_SHOWN])
        more = ", ..." if len(path.through) > THROUGH_SHOWN else ""
        lines.append(f"  - B-C through {len(path.through)} other products: {shown}{more}")
    return lines


# The patterns whose paths explain a candidate of the scope (a rule's body is a P or K path).
def _path_patterns(scope: str) -> tuple[str, ...]:
    if scope in ("R", "all"):
        return LINK_PATTERNS
    return (scope,)


def _candidate_lines(
    number: str,
    candidate: Candidate,
    scores: Scores,
    paths: Sequence[LinkPath],
    bodies: Mapping[int, str],
) -> list[str]:
    lines = [
        f"### {number}. {_name(candidate.product)} → {_name(candidate.condition)}",
        "",
        "[ ] useful [ ] trivial [ ] false",
        "",
        "Measures: " + ", ".join(f"{name} {value:g}" for name, value in candidate.measures.items()),
        "",
    ]
    if candidate.scope == "R":
        conclusion = "helps"
        for rule in rules_for(scores, candidate.product, candidate.condition, conclusion)[:3]:
            lines.append(
                f"- rule: {rule.body_relation} „{_name(rule.body)}” → {conclusion} "
                f"{_name(rule.target)}: {len(rule.products)} of {rule.body_products} products, "
                f"{rule.documents} documents, lift {rule.lift}"
            )
    for path in paths:
        lines += _path_lines(path, bodies)
    lines.append("")
    return lines


def _gap_lines(number: str, gap: Gap) -> list[str]:
    terms = "; ".join(
        f"„{_name(term)}” (weight {weight:g}, {products} products elsewhere)"
        for term, weight, products in gap.terms
    )
    return [
        f"### {number}. {_name(gap.condition)}: {len(gap.terms)} main terms without a product",
        "",
        "[ ] useful [ ] trivial [ ] false",
        "",
        f"- {gap.documented} terms documented as helping, {gap.products} products linked; "
        f"not covered: {terms}",
        "",
    ]


def _figures_lines(evaluation: Mapping[str, Any]) -> list[str]:
    lines = [
        f"Books left out: {evaluation['books']}; {evaluation['seconds']} s. Each cell: "
        "recall@50 / recall@200 / MRR; `random` is a random ranking of the unknown pairs.",
        "",
    ]
    for title, name in (("Books left out", "by_books"), ("Shared pairs hidden", "by_shared_pairs")):
        lines += [f"### {title}", ""]
        lines += [
            "| scope | hidden | known | reachable | candidates | measure | r@50 | r@200 | MRR |",
            "|---|---|---|---|---|---|---|---|---|",
        ]
        for scope, figures in evaluation[name].items():
            rows = [("random", figures["random"])] + list(figures["measures"].items())
            for measure, rates in rows:
                lines.append(
                    f"| {scope} | {figures['hidden']} | {figures['hidden_known']} | "
                    f"{figures['hidden_reachable']} | {figures['candidates_mean']} | {measure} | "
                    f"{rates.get('recall@50')} | {rates.get('recall@200')} | {rates.get('mrr')} |"
                )
        lines.append("")
    lines += [f"Winners (books): {json.dumps(evaluation['winners'], sort_keys=True)}", ""]
    return lines


def _ranker_lines(summary: Mapping[str, Any]) -> list[str]:
    if "by_books" not in summary:
        return [f"Ranker: {json.dumps(summary)}", ""]
    model = summary["model"]
    lines = [
        f"Trained on {model['positives']} positives and {model['negatives']} negatives "
        f"({summary['negatives_per_set']} per book); each book is ranked by the ranker trained on the "
        "other books, the shared pairs by the one trained on every book; the other rows rank the same "
        f"candidates by one measure. {summary['seconds']} s.",
        "",
        "Coefficients (standardized features): "
        + json.dumps(model["coefficients"], sort_keys=True),
        "",
    ]
    for title, name in (("books left out", "by_books"), ("shared pairs hidden", "by_shared_pairs")):
        figures = summary.get(name)
        if not figures:
            continue
        lines += [
            f"### Ranker, {title}: {figures['hidden']} hidden, {figures['hidden_known']} known, "
            f"{figures['hidden_reachable']} reachable, {figures['candidates_mean']} candidates",
            "",
            "| ranking | r@50 | r@200 | MRR |",
            "|---|---|---|---|",
        ]
        rows = [("random", figures["random"])] + sorted(
            figures["measures"].items(), key=lambda item: -(item[1].get("recall@200") or 0)
        )
        for measure, rates in rows:
            lines.append(
                f"| {measure} | {rates.get('recall@50')} | {rates.get('recall@200')} | "
                f"{rates.get('mrr')} |"
            )
        gain = summary.get("gain_" + name.removeprefix("by_"))
        lines += ["", f"Gain: {json.dumps(gain, sort_keys=True)}", ""]
    return lines


def _ranked_candidates(
    scores: Scores, model: Ranker, limit: int
) -> list[tuple[str, str, float, dict[str, float]]]:
    order = ranked(scores, model)[:limit]
    values = features(scores, order)
    columns = len(scores.graph.conditions)
    found = []
    for flat, row_values in zip(order, values, strict=True):
        row, column = divmod(int(flat), columns)
        found.append(
            (
                scores.graph.products.keys[row],
                scores.graph.conditions.keys[column],
                float(model.score(row_values[None, :])[0]),
                model.contributions(row_values),
            )
        )
    return found


def _ranker_candidate_lines(
    number: int,
    found: tuple[str, str, float, dict[str, float]],
    scores: Scores,
    paths: Sequence[LinkPath],
    bodies: Mapping[int, str],
) -> list[str]:
    product, condition, value, contributions = found
    strongest = sorted(contributions.items(), key=lambda item: -abs(item[1]))
    lines = [
        f"### L{number}. {_name(product)} → {_name(condition)}",
        "",
        "[ ] useful [ ] trivial [ ] false",
        "",
        f"Ranker score {value:.3f}; contributions: "
        + ", ".join(f"{name} {term:+g}" for name, term in strongest),
        "",
    ]
    for rule in rules_for(scores, product, condition, "helps")[:3]:
        lines.append(
            f"- rule: {rule.body_relation} „{_name(rule.body)}” → helps {_name(rule.target)}: "
            f"{len(rule.products)} of {rule.body_products} products, {rule.documents} documents, "
            f"lift {rule.lift}"
        )
    for path in paths:
        lines += _path_lines(path, bodies)
    lines.append("")
    return lines


# The hidden pairs among the new hypotheses a run would choose: the best by KGE (`all`), then the
# rules' own (`R`), as knowledge_links_build takes them on a run without carried items.
def _chosen_hits(scores: Scores, hidden: set[tuple[str, str]], evidence: Evidence) -> np.ndarray:
    chosen = choose(scores, "all", "hypothesis", (), NEW_HYPOTHESES, evidence)
    exclude = {found.unit for found in chosen}
    chosen += choose(scores, "R", "hypothesis", exclude, NEW_RULE_HYPOTHESES, evidence, chosen)
    taken = {(found.product, found.condition) for found in chosen}
    return np.array([pair in taken for pair in sorted(hidden)], dtype=np.float64)


# The KGE scores against the hub products and conditions (plan 2026-12-15, D10), still KGE only,
# from the worker's matrix (-inf where a node had no triple; such a pair stays last): double-centred
# (each product's and each condition's mean over its finite scores taken out), and as the share of
# the condition's finite scores below the pair's, as the dreams read it
# (knowledge_dream_tribunal.KgeLookup).
def _kge_variants(raw: np.ndarray) -> dict[str, np.ndarray]:
    finite = np.isfinite(raw)
    values = np.where(finite, raw, 0.0).astype(np.float64)

    def mean(axis: int | None) -> np.ndarray:
        counted = finite.sum(axis=axis, keepdims=axis is not None)
        return values.sum(axis=axis, keepdims=axis is not None) / np.maximum(counted, 1)

    centred = np.where(finite, values - mean(1) - mean(0) + mean(None), -np.inf)
    percentile = np.full(values.shape, -np.inf)
    for column in range(values.shape[1]):
        kept = finite[:, column]
        ordered = np.sort(values[kept, column])
        if ordered.size:
            below = np.searchsorted(ordered, values[kept, column], side="left")
            percentile[kept, column] = below / ordered.size
    return {"kge_centred": centred, "kge_percentile": percentile}


# The candidates of `all` by `values`, ties by the raw KGE score, then the index.
def _variant_order(scores: Scores, values: np.ndarray) -> np.ndarray:
    flat = np.flatnonzero(scores.candidates["all"])
    raw = scores.measures["all"]["kge"].ravel()[flat]
    return flat[np.lexsort((flat, -raw, -values.ravel()[flat]))]


# How many distinct conditions and products the first 200 of an order hold.
def _spread(order: np.ndarray, columns: int) -> dict[str, int]:
    top = order[:200]
    return {
        "conditions": int(np.unique(top % columns).size),
        "products": int(np.unique(top // columns).size),
    }


# Per hidden-set group: each figure's hidden pairs found, their share and its bootstrap interval,
# the margin of KGE over Adamic-Adar at 200 on the same pairs, and that of each KGE variant over
# the raw KGE (D10).
def _production(found: Mapping[str, list[np.ndarray]]) -> dict[str, Any]:
    joined = {name: np.concatenate(arrays) for name, arrays in found.items()}
    margins = {"kge_minus_adamic_adar@200": joined["kge@200"] - joined["adamic_adar@200"]}
    for name in VARIANTS:
        margins[f"{name}_minus_kge@200"] = joined[f"{name}@200"] - joined["kge@200"]
    joined.update(margins)
    return {
        "hidden": int(joined["chosen"].size),
        "figures": {
            name: {
                "found": int(values.sum()),
                "rate": round(float(values.mean()), 5) if values.size else None,
                "interval": bootstrap_interval(values),
            }
            for name, values in joined.items()
        },
    }


# The KGE ranking of the links on the hidden sets (plan 6.6.2): a training per set, unless the KGE
# cache holds it (read only: a training here is never stored, so the cache's pruning never removes
# the published links', which the dreams read). `shared_only` takes the shared pairs hidden alone,
# the set every links run trains and caches (kge_check): seconds after a run, else one training.
# `paths` ranks the path candidates (what the links choose from) by KGE and by Adamic-Adar; `unknown`
# ranks every unknown pair by KGE (the laboratory's figure, B.22); `production` counts what a run
# would choose (_chosen_hits) and found at 200, with bootstrap intervals (plan 2026-12-15, D9). The
# path candidates are also ranked by the KGE variants against the hubs, and `spread@200` counts the
# distinct conditions and products of every ranking's first 200 (D10).
def kge_evaluation(
    inputs: LbdInputs, evidence: Evidence, shared_only: bool = False
) -> dict[str, Any]:
    started = time.monotonic()
    cached = 0
    groups = ("by_books", "by_shared_pairs")
    tallies: dict[str, dict[str, Tally]] = {
        group: {"paths": Tally(), "unknown": Tally()} for group in groups
    }
    hits: dict[str, dict[str, list[np.ndarray]]] = {group: {} for group in groups}
    spreads: dict[str, dict[str, dict[str, list[int]]]] = {group: {} for group in groups}
    count = 0
    for holdout in holdouts(inputs):
        if not holdout.hidden or (shared_only and not holdout.shared):
            continue
        scores = holdout.scores(inputs)
        data = kge.kge_input(scores.graph, holdout.known.mentioned)
        last = [0.0]

        def progress(done: int, total: int, name: str = holdout.name) -> None:
            now = time.monotonic()
            if done == total or now - last[0] >= 30:
                last[0] = now
                logger.info("kge_evaluation set=%s epochs=%s/%s", name, done, total)

        trained = kge.cached(data.key()) or kge.train(data, progress, lambda: None, cache_dir=None)
        cached += trained.cached
        with_kge(scores, trained.scores)
        name = "by_shared_pairs" if holdout.shared else "by_books"
        group = tallies[name]
        orders = {
            "kge": ranking(scores, "all", "kge"),
            "adamic_adar": ranking(scores, "all", "adamic_adar"),
        }
        for variant, values in _kge_variants(trained.scores).items():
            orders[variant] = _variant_order(scores, values)
        columns = len(scores.graph.conditions)
        spread = spreads[name]
        for measure, order in orders.items():
            for axis, distinct in _spread(order, columns).items():
                spread.setdefault(measure, {}).setdefault(axis, []).append(distinct)
        record(
            group["paths"], scores, holdout.hidden, scores.known, scores.candidates["all"], orders
        )
        unknown = ~scores.known
        flat = np.flatnonzero(unknown.ravel())
        values = scores.measures["all"]["kge"].ravel()[flat]
        record(
            group["unknown"],
            scores,
            holdout.hidden,
            scores.known,
            unknown,
            {"kge": flat[np.lexsort((flat, -values))]},
        )
        found = hits[name]
        for measure, order in orders.items():
            ranks = hidden_ranks(
                scores, holdout.hidden, scores.known, scores.candidates["all"], order
            )
            found.setdefault(f"{measure}@200", []).append(
                ((ranks > 0) & (ranks <= 200)).astype(np.float64)
            )
        found.setdefault("chosen", []).append(
            _chosen_hits(
                scores, holdout.hidden, replace(evidence, general=general_terms(scores.graph))
            )
        )
        count += 1
    return {
        "sets": count,
        "sets_cached": cached,
        **{
            group: {name: tally.summary() for name, tally in found.items() if tally.hidden}
            for group, found in tallies.items()
        },
        "production": {group: _production(found) for group, found in hits.items() if found},
        # The distinct conditions and products in each ranking's first 200, the mean over the sets.
        "spread@200": {
            group: {
                measure: {axis: round(float(np.mean(values)), 1) for axis, values in axes.items()}
                for measure, axes in found.items()
            }
            for group, found in spreads.items()
            if found
        },
        "seconds": round(time.monotonic() - started, 1),
    }


def _kge_lines(summary: Mapping[str, Any]) -> list[str]:
    lines = [
        f"{summary['sets']} hidden sets, a training each ({summary.get('sets_cached', 0)} from the "
        f"cache); {summary['seconds']} s. Each cell: "
        "found at 50 / found at 200 / MRR (rates of the hidden pairs).",
        "",
        "| hidden set | candidates | ranking | r@50 | r@200 | MRR |",
        "|---|---|---|---|---|---|",
    ]
    for group in ("by_books", "by_shared_pairs"):
        for name, figures in summary.get(group, {}).items():
            for measure, rates in [("random", figures["random"]), *figures["measures"].items()]:
                lines.append(
                    f"| {group} | {name} | {measure} | {rates.get('recall@50')} | "
                    f"{rates.get('recall@200')} | {rates.get('mrr')} |"
                )
    production = summary.get("production", {})
    if production:
        lines += [
            "",
            "What a run would choose (`chosen`: the new hypotheses, by KGE then the rules) and found "
            "at 200 over the path candidates, with 95% bootstrap intervals over the hidden pairs.",
            "",
            "| hidden set | hidden | figure | found | rate | interval |",
            "|---|---|---|---|---|---|",
        ]
        for group, found in production.items():
            for name, figures in found["figures"].items():
                lines.append(
                    f"| {group} | {found['hidden']} | {name} | {figures['found']} | "
                    f"{figures['rate']} | {figures['interval']} |"
                )
    spread = summary.get("spread@200", {})
    if spread:
        lines += [
            "",
            "Distinct conditions and products in each ranking's first 200 path candidates, the mean "
            "over the hidden sets (D10: `kge_centred`, `kge_percentile` against the hubs).",
            "",
            "| hidden set | ranking | conditions | products |",
            "|---|---|---|---|",
        ]
        for group, found in spread.items():
            for measure, axes in found.items():
                lines.append(
                    f"| {group} | {measure} | {axes.get('conditions')} | {axes.get('products')} |"
                )
    return [*lines, ""]


# A path that does not exist yet: the review never overwrites one the admin may have marked.
def _free_path(language: Language, facts_run_id: int) -> Path:
    stem = f"{language}-facts-run{facts_run_id}"
    path, number = REVIEW_DIR / f"{stem}.md", 1
    while path.exists():
        number += 1
        path = REVIEW_DIR / f"{stem}-{number}.md"
    return path


def write_review(
    language: Language,
    facts_run_id: int,
    counters: Mapping[str, Any],
    evaluation: Mapping[str, Any] | None,
    scores: Scores,
    per_pattern: int,
    bodies_of: Any,
    ranker: Mapping[str, Any] | None = None,
    model: Ranker | None = None,
    kge_summary: Mapping[str, Any] | None = None,
) -> Path:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = _free_path(language, facts_run_id)
    learned = _ranked_candidates(scores, model, LEARNED_SHOWN) if model is not None else []
    chosen = {scope: candidates(scores, scope, per_pattern) for scope in REVIEW_SCOPES}
    paths = {
        (candidate.scope, candidate.product, candidate.condition): link_paths(
            scores.graph, candidate.product, candidate.condition, _path_patterns(candidate.scope)
        )
        for found in chosen.values()
        for candidate in found
    }
    for product, condition, _, _ in learned:
        paths[("L", product, condition)] = link_paths(
            scores.graph, product, condition, LINK_PATTERNS
        )
    fact_ids = {
        edge.fact_id
        for found in paths.values()
        for path in found
        for edge in (*path.first, *path.second)
    }
    bodies = bodies_of(sorted(fact_ids))
    found_gaps = gaps(scores.graph)[:per_pattern]
    lines = [
        f"# Links discovery (E11a, E11b), {language}, facts run {facts_run_id}",
        "",
        "```json",
        json.dumps(counters, ensure_ascii=False, indent=1, sort_keys=True),
        "```",
        "",
    ]
    if evaluation is not None:
        lines += ["## Hidden-sources evaluation", ""] + _figures_lines(evaluation)
    if kge_summary is not None:
        lines += ["## KGE, the ranking of the links (E15)", ""] + _kge_lines(kge_summary)
    if ranker is not None:
        lines += ["## Learned ranker (E11b)", ""] + _ranker_lines(ranker)
    lines += [
        "## Candidates to read: useful, trivial or false?",
        "",
        "Ranked by " + json.dumps(dict(RANKING_MEASURES), sort_keys=True) + ".",
        "",
    ]
    for scope in REVIEW_SCOPES:
        lines += [f"## {scope}: {PATTERN_NAMES[scope]}", ""]
        for candidate in chosen[scope]:
            lines += _candidate_lines(
                f"{scope}{candidate.rank}",
                candidate,
                scores,
                paths[(candidate.scope, candidate.product, candidate.condition)],
                bodies,
            )
    if learned:
        lines += [
            f"## L: the learned ranker's top {len(learned)} (P, K, S, N and the rules)",
            "",
        ]
        for number, found in enumerate(learned, start=1):
            lines += _ranker_candidate_lines(
                number, found, scores, paths[("L", found[0], found[1])], bodies
            )
    lines += ["## G: gaps (research questions)", ""]
    for number, gap in enumerate(found_gaps, start=1):
        lines += _gap_lines(f"G{number}", gap)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# The graph the links rank, read as their run reads it (knowledge_links_build.read_inputs; plan
# 2026-12-15, D9): the edges the validation keeps, and the facts kept although their passages do not
# name both ends (Evidence). The published themes name the facts' and the dossiers' runs.
def _links_inputs(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    with_model: bool = False,
) -> tuple[Any, LbdInputs, Evidence, dict[str, Any]]:
    from scripts.knowledge_links_build import read_inputs

    themes = repository.active_run(language, THEMES_LEVEL)
    if themes is None:
        raise SystemExit(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: the themes of {language} are not published"
        )
    counters: dict[str, Any] = {
        "facts_run_id": int(str(themes.counters["facts_run_id"])),
        "dossiers_run_id": int(str(themes.counters["dossiers_run_id"])),
        "themes_run_id": themes.run_id,
    }
    inputs = read_inputs(
        repository,
        settings,
        language,
        counters["facts_run_id"],
        counters["dossiers_run_id"],
        themes.run_id,
        repository.index_snapshot(language).fragments,
        counters,
        lambda name: lambda done, total: None,
    )
    valid = tuple(edge for edge in inputs.edges if inputs.verdicts[edge.fact_id].usable)
    unanchored = frozenset(
        edge.fact_id for edge in valid if not inputs.verdicts[edge.fact_id].anchored
    )
    # `--model-edges` (plan 2026-12-18, E5): the substances' model edges join the graph, the hidden books
    # and the known pairs unchanged, so the figures compare with those without them.
    edges = (*valid, *inputs.model) if with_model else valid
    lbd_inputs = LbdInputs(edges, inputs.known, inputs.themes, inputs.dossier_vectors, inputs.forms)
    counters["with_model_edges"] = with_model
    return inputs, lbd_inputs, Evidence(unanchored), counters


def evaluate(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    per_pattern: int,
    holdout: bool,
    kge_sets: str | None = None,
    with_model: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    links_inputs, inputs, evidence, counters = _links_inputs(
        repository, settings, language, with_model
    )
    facts_run_id = int(counters["facts_run_id"])
    loaded = time.monotonic()
    result = ranker_evaluation(inputs) if holdout else None
    evaluation = result.evaluation if result is not None else None
    ranker = result.ranker if result is not None else None
    model = result.model if result is not None else None
    kge_summary = (
        kge_evaluation(inputs, evidence, kge_sets == "shared") if kge_sets is not None else None
    )
    began = time.monotonic()
    graph = build_graph(inputs.edges, inputs.forms)
    scores = score(graph, inputs.known, inputs.themes, inputs.dossiers)
    counters.update(
        {
            "edges": len(links_inputs.edges),
            "edges_usable": len(inputs.edges),
            "relations": dict(Counter(edge.relation for edge in inputs.edges)),
            # The substances most products hold by the model's composition (M6: whether the
            # widespread ones need a cap).
            "top_model_substances": Counter(
                edge.dst
                for edge in inputs.edges
                if edge.origin == MODEL and edge.relation == "contains"
            ).most_common(20),
            "products": len(graph.products),
            "conditions": len(graph.conditions),
            "nodes": len(graph.nodes),
            "analogs": sum(len(found) for found in graph.analogs.values()),
            "themed_conditions": len(inputs.themes),
            "dossier_vectors": len(inputs.dossiers),
            "known_linked": len(inputs.known.linked),
            "known_mentioned": len(inputs.known.mentioned),
            "known_any": len(inputs.known.pairs()),
            "known_warned": len(inputs.known.warned),
            "rules": dict(Counter(rule.conclusion for rule in scores.rules)),
            "candidates": {scope: int(scores.candidates[scope].sum()) for scope in SCOPES},
            "candidates_ranked": int(candidate_mask(scores).sum()),
            "gaps": len(gaps(graph)),
            "seconds_loading": round(loaded - started, 1),
            "seconds_scoring": round(time.monotonic() - began, 1),
        }
    )
    review = write_review(
        language,
        facts_run_id,
        counters,
        evaluation,
        scores,
        per_pattern,
        repository.item_bodies,
        ranker,
        model,
        kge_summary,
    )
    figures = {"counters": counters, "evaluation": evaluation, RANKER: ranker, "kge": kge_summary}
    review.with_suffix(".json").write_text(
        json.dumps(figures, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8"
    )
    return {"review_file": str(review), **figures}


def _is_candidate(scores: Scores, pair: tuple[str, str]) -> bool:
    row = scores.graph.products.at.get(pair[0])
    column = scores.graph.conditions.at.get(pair[1])
    return row is not None and column is not None and bool(scores.candidates["all"][row, column])


# Every grounded chain of a pair (the KGE ones aside).
def _chains(scores: Scores, pair: tuple[str, str], evidence: Evidence) -> list[Chain]:
    graph = scores.graph
    paths = candidate_paths(graph, *pair)
    found = grounded_chains(graph, *pair, paths, rules_for(scores, *pair, "helps"), evidence)
    return [chain for chains in found for chain in chains]


# The rule before 2026-12-13: a chain that may stand alone, or any two link terms.
def _held_before(chains: Sequence[Chain]) -> bool:
    return any(chain.specific for chain in chains) or len({chain.term for chain in chains}) >= 2


def general_terms_evaluation(
    repository: KnowledgeRepository, settings: Settings, language: Language
) -> dict[str, Any]:
    """What the rule for the general link terms removes (plan 2026-12-12, C3, its gate: the catalog's
    products counted as terms, two general terms only through the same other product; `holds`): of the
    pairs that the rule before it kept, the share it rejects among those only a hidden book states,
    against as many pairs no source states, over the books left out in turn."""
    _, lbd_inputs, anchors, _ = _links_inputs(repository, settings, language)
    now = replace(anchors, general=general_terms(build_graph(lbd_inputs.edges, lbd_inputs.forms)))
    before = replace(now, general=frozenset(key for key in now.general if is_unlinked(key)))
    known = lbd_inputs.known.pairs()
    counted: Counter[str] = Counter()
    for holdout in holdouts(lbd_inputs):
        scores = holdout.scores(lbd_inputs)
        chooser = random.Random(f"general-terms:{holdout.name}")
        stated = [
            pair
            for pair in sorted(holdout.hidden)
            if _is_candidate(scores, pair) and _held_before(_chains(scores, pair, before))
        ]
        rows, columns = np.nonzero(scores.candidates["all"])
        unstated: set[tuple[str, str]] = set()
        for _ in range(UNSTATED_TRIES * len(stated)):
            if len(unstated) >= len(stated):
                break
            at = chooser.randrange(rows.size)
            pair = (
                scores.graph.products.keys[rows[at]],
                scores.graph.conditions.keys[columns[at]],
            )
            if pair in known or pair in holdout.hidden:
                continue
            if _held_before(_chains(scores, pair, before)):
                unstated.add(pair)
        for label, group in (("stated", stated), ("unstated", sorted(unstated))):
            counted[label] += len(group)
            counted[f"{label}_rejected"] += sum(
                1 for pair in group if not holds(_chains(scores, pair, now))
            )
        counted["hidden_sets"] += 1
    return {
        "general_terms": len(now.general),
        "general_terms_before": len(before.general),
        **dict(counted),
        "stated_rejected_share": round(counted["stated_rejected"] / max(1, counted["stated"]), 4),
        "unstated_rejected_share": round(
            counted["unstated_rejected"] / max(1, counted["unstated"]), 4
        ),
    }


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate the links' discovery (read-only).")
    parser.add_argument("--language", default="ro", choices=("ro", "en"))
    parser.add_argument("--per-pattern", type=int, default=5, help="candidates read per pattern")
    parser.add_argument(
        "--no-holdout", action="store_true", help="skip the hidden-sources evaluation"
    )
    parser.add_argument(
        "--kge",
        nargs="?",
        const="all",
        choices=("all", "shared"),
        help="train the KGE on every hidden set (GPU, ~2 hours) and compare it with Adamic-Adar; "
        "`--kge shared`: the shared pairs hidden only (from the KGE cache after a links run, "
        "else ~6 minutes)",
    )
    parser.add_argument(
        "--general-terms",
        action="store_true",
        help="only measure the rule for the general link terms",
    )
    parser.add_argument(
        "--model-edges",
        action="store_true",
        help="add the substances' model edges to the graph (plan 2026-12-18, E5): run it with and "
        "without and compare the two reviews",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = Settings.from_env(dotenv=True)
    configure_settings(settings)
    if arguments.language not in knowledge_languages(settings):
        print(
            f"KNOWLEDGE_LANGUAGE_DISABLED: the knowledge is built for "
            f"{', '.join(knowledge_languages(settings))} only",
            file=sys.stderr,
        )
        return 2
    repository = KnowledgeRepository(settings.database_url)
    try:
        if arguments.general_terms:
            figures = general_terms_evaluation(repository, settings, arguments.language)
            print(json.dumps(figures, ensure_ascii=False, sort_keys=True, indent=1), flush=True)
            return 0
        summary = evaluate(
            repository,
            settings,
            arguments.language,
            max(1, arguments.per_pattern),
            not arguments.no_holdout,
            arguments.kge,
            arguments.model_edges,
        )
    except IndexUnavailable as exc:
        print(f"{exc.code}: the index is being rebuilt or needs a resync", file=sys.stderr)
        return 1
    finally:
        repository.close()
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=1), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
