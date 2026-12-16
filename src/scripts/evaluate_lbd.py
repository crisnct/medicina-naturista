"""Level 6's literature-based discovery and its ranker, measured on the published graph (plan 6.2,
6.3; E11a, E11b); read-only.

Reads the graph of the level 3 that the published level 5 was built on (that of level 4 without a
level 5), the level-5 themes, the level-4 dossier vectors and the level-0 fragments (the novelty
filter's co-mentions), runs the hidden-sources evaluation and trains and evaluates the ranker on
it (knowledge_lbd_holdout, knowledge_lbd_ranker; a few minutes), and lists the best candidates of
every pattern and of the ranker with their paths and facts for the admin to read. With --kge it
also trains the KGE that ranks level 6 (knowledge_kge, on the GPU: three seeds per hidden set,
~2 hours; stop the vLLM servers first) on every hidden set and compares it with Adamic-Adar, which it
replaced (plan 6.6): over the path candidates (what level 6 ranks) and over every unknown pair:
aiWork/knowledge-l4-lbd/<language>-l1run<id>.md (never overwritten: a second run writes -2, -3,
...), the figures also as .json next to it. Nothing is written to the database and no language
model is called.

    python -m scripts.evaluate_lbd [--language ro] [--per-pattern 5] [--no-holdout] [--kge]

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
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import is_unlinked
from backend.ai.knowledge_l4_chains import (
    Chain,
    Evidence,
    candidate_paths,
    general_terms,
    grounded_chains,
    holds,
)
from backend.ai.knowledge_lbd import (
    LINK_PATTERNS,
    RANKING_MEASURES,
    SCOPES,
    Candidate,
    Gap,
    LbdEdge,
    LinkPath,
    Scores,
    build_graph,
    candidates,
    co_mentions,
    form_edges,
    gaps,
    known_pairs,
    lbd_edges,
    link_paths,
    named_windows,
    ranking,
    rules_for,
    score,
    with_kge,
)
from backend.ai.knowledge_lbd_holdout import LbdInputs, Tally, holdouts, record
from backend.ai.knowledge_lbd_ranker import (
    RANKER,
    Ranker,
    candidate_mask,
    features,
    ranked,
    ranker_evaluation,
)
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.config import Settings, configure_settings, knowledge_languages
from backend.core.language import Language
from backend.core.learning import DOSSIERS_LEVEL, THEMES_LEVEL

logger = logging.getLogger("naturist.knowledge")

REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-l4-lbd"
# The groups the admin reads (plan 6.2: P, K, S, N and W, the rules' hypotheses R, the gaps G).
REVIEW_SCOPES = (*LINK_PATTERNS, "R", "W")
PATTERN_NAMES = {
    "P": "property",
    "K": "constituent",
    "S": "symptom (symptomatic only)",
    "N": "analog",
    "R": "level-3 rules",
    "M": "same effect on a process or a microbe",
    "W": "safety (precaution)",
    "RW": "level-3 unsafe rules",
    "all": "P, K, S and N together",
}
EDGES_SHOWN = 2
# The attempts at a random pair no source states, per hidden pair (general_terms_evaluation).
UNSTATED_TRIES = 60
# The ranker's best candidates listed for the admin (plan 6.3; E11b).
LEARNED_SHOWN = 15
THROUGH_SHOWN = 8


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
    if scope in ("W", "RW"):
        return ("W",)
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
    conflict = " — the corpus recommends it for C (safety_conflict)" if candidate.conflict else ""
    lines = [
        f"### {number}. {_name(candidate.product)} → {_name(candidate.condition)}{conflict}",
        "",
        "[ ] useful [ ] trivial [ ] false",
        "",
        "Measures: " + ", ".join(f"{name} {value:g}" for name, value in candidate.measures.items()),
        "",
    ]
    if candidate.scope in ("R", "RW"):
        conclusion = "unsafe" if candidate.scope == "RW" else "helps"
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


# The KGE ranking of level 6 on the hidden sets (plan 6.6.2): a training per set, without the cache.
# `paths` ranks the path candidates (what level 6 chooses from) by KGE and by Adamic-Adar; `unknown`
# ranks every unknown pair by KGE (the laboratory's figure, B.22).
def kge_evaluation(inputs: LbdInputs) -> dict[str, Any]:
    started = time.monotonic()
    tallies: dict[str, dict[str, Tally]] = {
        group: {"paths": Tally(), "unknown": Tally()} for group in ("by_books", "by_shared_pairs")
    }
    count = 0
    for holdout in holdouts(inputs):
        if not holdout.hidden:
            continue
        scores = holdout.scores(inputs)
        data = kge.kge_input(scores.graph, holdout.known.mentioned)
        last = [0.0]

        def progress(done: int, total: int, name: str = holdout.name) -> None:
            now = time.monotonic()
            if done == total or now - last[0] >= 30:
                last[0] = now
                logger.info("kge_evaluation set=%s epochs=%s/%s", name, done, total)

        trained = kge.train(data, progress, lambda: None, cache_dir=None)
        with_kge(scores, trained.scores)
        group = tallies["by_shared_pairs" if holdout.shared else "by_books"]
        record(
            group["paths"],
            scores,
            holdout.hidden,
            scores.known,
            scores.candidates["all"],
            {
                "kge": ranking(scores, "all", "kge"),
                "adamic_adar": ranking(scores, "all", "adamic_adar"),
            },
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
        count += 1
    return {
        "sets": count,
        **{
            group: {name: tally.summary() for name, tally in found.items() if tally.hidden}
            for group, found in tallies.items()
        },
        "seconds": round(time.monotonic() - started, 1),
    }


def _kge_lines(summary: Mapping[str, Any]) -> list[str]:
    lines = [
        f"{summary['sets']} hidden sets, a training each; {summary['seconds']} s. Each cell: "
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
    return [*lines, ""]


# A path that does not exist yet: the review never overwrites one the admin may have marked.
def _free_path(language: Language, l1_run_id: int) -> Path:
    stem = f"{language}-l1run{l1_run_id}"
    path, number = REVIEW_DIR / f"{stem}.md", 1
    while path.exists():
        number += 1
        path = REVIEW_DIR / f"{stem}-{number}.md"
    return path


def write_review(
    language: Language,
    l1_run_id: int,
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
    path = _free_path(language, l1_run_id)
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
        f"# L4 discovery (E11a, E11b), {language}, level-1 run {l1_run_id}",
        "",
        "```json",
        json.dumps(counters, ensure_ascii=False, indent=1, sort_keys=True),
        "```",
        "",
    ]
    if evaluation is not None:
        lines += ["## Hidden-sources evaluation", ""] + _figures_lines(evaluation)
    if kge_summary is not None:
        lines += ["## KGE, the ranking of level 4 (E15)", ""] + _kge_lines(kge_summary)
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


def evaluate(
    repository: KnowledgeRepository,
    language: Language,
    per_pattern: int,
    holdout: bool,
    with_kge_evaluation: bool = False,
) -> dict[str, Any]:
    level_three = repository.active_run(language, THEMES_LEVEL)
    level_two = repository.active_run(language, DOSSIERS_LEVEL)
    upper = level_three or level_two
    level_one = upper.counters.get("l1_run_id") if upper is not None else None
    if not isinstance(level_one, (int, str)) or not str(level_one).isdigit():
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: no published level 4 or 5 of {language} names "
            "its level 3 run"
        )
    l1_run_id = int(level_one)
    started = time.monotonic()
    themes = {
        key: theme_id
        for _, theme_id, _, keys in (
            repository.run_themes(level_three.run_id) if level_three is not None else []
        )
        for key in keys
    }
    dossiers = repository.dossier_vectors(level_two.run_id) if level_two is not None else {}
    rows = repository.graph_edges(l1_run_id)
    warned = repository.safety_facts(l1_run_id)
    facts = repository.condition_facts(l1_run_id)
    snapshot = repository.index_snapshot(language)
    linker = CatalogLinker.build(*repository.catalog_entries())
    loaded = time.monotonic()
    mentioned = co_mentions(named_windows(snapshot.fragments, linker))
    mentions_seconds = time.monotonic() - loaded
    inputs = LbdInputs(
        tuple(lbd_edges(rows)),
        known_pairs([*rows, *warned], facts, mentioned),
        themes,
        dossiers,
        tuple(lbd_edges(warned)),
        tuple(form_edges(rows)),
    )
    result = ranker_evaluation(inputs) if holdout else None
    evaluation = result.evaluation if result is not None else None
    ranker = result.ranker if result is not None else None
    model = result.model if result is not None else None
    kge_summary = kge_evaluation(inputs) if with_kge_evaluation else None
    began = time.monotonic()
    graph = build_graph(inputs.edges, inputs.safety, inputs.forms)
    scores = score(graph, inputs.known, themes, dossiers)
    counters: dict[str, Any] = {
        "l1_run_id": l1_run_id,
        "l2_run_id": level_two.run_id if level_two is not None else None,
        "l3_run_id": level_three.run_id if level_three is not None else None,
        "edges": len(rows),
        "edges_usable": len(inputs.edges),
        "relations": dict(Counter(edge.relation for edge in inputs.edges)),
        "products": len(graph.products),
        "conditions": len(graph.conditions),
        "nodes": len(graph.nodes),
        "analogs": sum(len(found) for found in graph.analogs.values()),
        "themed_conditions": len(themes),
        "dossier_vectors": len(dossiers),
        "known_linked": len(inputs.known.linked),
        "known_mentioned": len(inputs.known.mentioned),
        "known_any": len(set(inputs.known.linked) | set(inputs.known.mentioned)),
        "known_warned": len(inputs.known.warned),
        "rules": dict(Counter(rule.conclusion for rule in scores.rules)),
        "candidates": {scope: int(scores.candidates[scope].sum()) for scope in SCOPES},
        "candidates_ranked": int(candidate_mask(scores).sum()),
        "gaps": len(gaps(graph)),
        "seconds_loading": round(loaded - started, 1),
        "seconds_mentions": round(mentions_seconds, 1),
        "seconds_scoring": round(time.monotonic() - began, 1),
    }
    review = write_review(
        language,
        l1_run_id,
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
    from scripts.knowledge_level_four import read_inputs

    themes = repository.active_run(language, THEMES_LEVEL)
    if themes is None:
        raise SystemExit(f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: level 5 of {language} is not published")
    inputs = read_inputs(
        repository,
        settings,
        language,
        int(str(themes.counters["l1_run_id"])),
        int(str(themes.counters["l2_run_id"])),
        themes.run_id,
        repository.index_snapshot(language).fragments,
        {},
        lambda name: lambda done, total: None,
    )
    valid = tuple(edge for edge in inputs.edges if inputs.verdicts[edge.fact_id].usable)
    safety = tuple(edge for edge in inputs.safety if inputs.verdicts[edge.fact_id].usable)
    graph = build_graph(valid, safety, inputs.forms)
    now = Evidence(
        frozenset(edge.fact_id for edge in valid if not inputs.verdicts[edge.fact_id].anchored),
        general_terms(graph),
    )
    before = replace(now, general=frozenset(key for key in now.general if is_unlinked(key)))
    known = set(inputs.known.linked) | set(inputs.known.mentioned)
    counted: Counter[str] = Counter()
    lbd_inputs = LbdInputs(
        valid, inputs.known, inputs.themes, inputs.dossier_vectors, safety, inputs.forms
    )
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
    parser = argparse.ArgumentParser(description="Evaluate level 4's discovery (read-only).")
    parser.add_argument("--language", default="ro", choices=("ro", "en"))
    parser.add_argument("--per-pattern", type=int, default=5, help="candidates read per pattern")
    parser.add_argument(
        "--no-holdout", action="store_true", help="skip the hidden-sources evaluation"
    )
    parser.add_argument(
        "--kge",
        action="store_true",
        help="train the KGE on every hidden set (GPU, ~2 hours) and compare it with Adamic-Adar",
    )
    parser.add_argument(
        "--general-terms",
        action="store_true",
        help="only measure the rule for the general link terms",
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
            arguments.language,
            max(1, arguments.per_pattern),
            not arguments.no_holdout,
            arguments.kge,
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
