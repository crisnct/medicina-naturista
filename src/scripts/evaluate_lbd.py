"""Level 4's literature-based discovery measured on the published graph (plan 6.2, E11a); read-only.

Reads the graph of the level 1 that the published level 3 was built on (that of level 2 without a
level 3), the level-3 themes, the level-2 dossier vectors and the level-0 fragments (the novelty
filter's co-mentions), runs the hidden-sources evaluation (knowledge_lbd_holdout, a few minutes)
and lists the best candidates of every pattern with their paths and facts for the admin to read:
aiWork/knowledge-l4-lbd/<language>-l1run<id>.md, the figures also as .json next to it. Nothing is
written to the database and no model is called.

    python -m scripts.evaluate_lbd [--language ro] [--per-pattern 5] [--no-holdout]
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any

from backend.ai.index_state import IndexUnavailable
from backend.ai.knowledge_l1 import CatalogLinker
from backend.ai.knowledge_lbd import (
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
    gaps,
    known_pairs,
    lbd_edges,
    link_paths,
    rules_for,
    score,
)
from backend.ai.knowledge_lbd_holdout import LbdInputs, holdout_evaluation
from backend.ai.knowledge_repository import KnowledgeRepository
from backend.config import Settings, configure_settings, knowledge_languages
from backend.core.language import Language

logger = logging.getLogger("naturist.knowledge")

REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-l4-lbd"
# The groups the admin reads (plan 6.2: P, K, S, N and W, the rules' hypotheses R, the gaps G).
REVIEW_SCOPES = ("P", "K", "S", "N", "R", "W")
PATTERN_NAMES = {
    "P": "property",
    "K": "constituent",
    "S": "symptom (symptomatic only)",
    "N": "analog",
    "R": "level-3 rules",
    "W": "safety (precaution)",
    "RW": "level-3 unsafe rules",
    "all": "P, K, S and N together",
}
EDGES_SHOWN = 2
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
        return ("P", "K", "S", "N")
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


def write_review(
    language: Language,
    l1_run_id: int,
    counters: Mapping[str, Any],
    evaluation: Mapping[str, Any] | None,
    scores: Scores,
    per_pattern: int,
    bodies_of: Any,
) -> Path:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = REVIEW_DIR / f"{language}-l1run{l1_run_id}.md"
    chosen = {scope: candidates(scores, scope, per_pattern) for scope in REVIEW_SCOPES}
    paths = {
        (candidate.scope, candidate.product, candidate.condition): link_paths(
            scores.graph, candidate.product, candidate.condition, _path_patterns(candidate.scope)
        )
        for found in chosen.values()
        for candidate in found
    }
    fact_ids = {
        edge.fact_id
        for found in paths.values()
        for path in found
        for edge in (*path.first, *path.second)
    }
    bodies = bodies_of(sorted(fact_ids))
    found_gaps = gaps(scores.graph)[:per_pattern]
    lines = [
        f"# L4 discovery (E11a), {language}, level-1 run {l1_run_id}",
        "",
        "```json",
        json.dumps(counters, ensure_ascii=False, indent=1, sort_keys=True),
        "```",
        "",
    ]
    if evaluation is not None:
        lines += ["## Hidden-sources evaluation", ""] + _figures_lines(evaluation)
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
    lines += ["## G: gaps (research questions)", ""]
    for number, gap in enumerate(found_gaps, start=1):
        lines += _gap_lines(f"G{number}", gap)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def evaluate(
    repository: KnowledgeRepository, language: Language, per_pattern: int, holdout: bool
) -> dict[str, Any]:
    level_three = repository.active_run(language, 3)
    level_two = repository.active_run(language, 2)
    upper = level_three or level_two
    level_one = upper.counters.get("l1_run_id") if upper is not None else None
    if not isinstance(level_one, (int, str)) or not str(level_one).isdigit():
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: no published level 2 or 3 of {language} names "
            "its level 1 run"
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
    facts = repository.condition_facts(l1_run_id)
    snapshot = repository.index_snapshot(language)
    linker = CatalogLinker.build(*repository.catalog_entries())
    loaded = time.monotonic()
    mentioned = co_mentions(
        (
            (fragment.text, {location.source_relative_path for location in fragment.locations})
            for fragment in snapshot.fragments
        ),
        lambda text: linker.terms_in(text).keys(),
    )
    mentions_seconds = time.monotonic() - loaded
    inputs = LbdInputs(
        tuple(lbd_edges(rows)), known_pairs(rows, facts, mentioned), themes, dossiers
    )
    evaluation = holdout_evaluation(inputs) if holdout else None
    began = time.monotonic()
    graph = build_graph(inputs.edges)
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
        "gaps": len(gaps(graph)),
        "seconds_loading": round(loaded - started, 1),
        "seconds_mentions": round(mentions_seconds, 1),
        "seconds_scoring": round(time.monotonic() - began, 1),
    }
    review = write_review(
        language, l1_run_id, counters, evaluation, scores, per_pattern, repository.item_bodies
    )
    figures = {"counters": counters, "evaluation": evaluation}
    review.with_suffix(".json").write_text(
        json.dumps(figures, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8"
    )
    return {"review_file": str(review), **figures}


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluate level 4's discovery (read-only).")
    parser.add_argument("--language", default="ro", choices=("ro", "en"))
    parser.add_argument("--per-pattern", type=int, default=5, help="candidates read per pattern")
    parser.add_argument(
        "--no-holdout", action="store_true", help="skip the hidden-sources evaluation"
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
        summary = evaluate(
            repository, arguments.language, max(1, arguments.per_pattern), not arguments.no_holdout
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
