#!/usr/bin/env python3
"""Measure retrieval quality and latency of ai/search.rank() against the
rule-labelled queries in tests/eval/retrieval_queries.json.

Metrics per query (chunk level, over rank()'s ordered output): Precision@10,
Reciprocal Rank of the first relevant chunk, nDCG@10 (binary gains) and
Recall@50 against ALL relevant chunks in the index. Latency is wall time of
one rank() call (the query embedding is warmed up first). It also counts
priority_order_violations: fragments with the named condition in their title
that rank below one without it (reported only when the conditions signal is on).
With SEARCH_SCORE_FORMULA at 4*P1+...+(K+1)/(K+V) it is 0 by construction; with V
counting double (the default) a fragment without the condition can pass one with it
when its lexical and semantic ranks are both near the top, so the count is a measured
trade-off (181 over the 120 queries on 2026-11-24, against 0), not an invariant. --signals picks the signals the
score is made of (A conditions, B lexical, C semantic, D questions, E dreams questions; default ABCDE), to compare
combinations; --formula scores with another SEARCH_SCORE_FORMULA without touching .env, e.g.
the one with the questions signal, 4*P1+2*P2+((K+1)/(K+L))/2.0+(K+1)/(K+V)+(K+1)/(K+Q). The
summary splits nDCG@10 by whether the query names a condition (the gate of the questions
signal: +0.03 without a condition, no regression with one) and counts the queries the
questions signal was used for (0 without a published facts run or without Q in the formula).
Read-only: never writes to the database. Run it before and after a scoring change and compare
the summaries (--output saves the full JSON for diffing).
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import time
import unicodedata
from dataclasses import replace
from pathlib import Path

from psycopg.rows import namedtuple_row

from backend.ai import conditions, search
from backend.ai.index_state import index_reader
from backend.ai.search import ALL_SIGNALS, SearchSignals, rank
from backend.core.language import current_language, language_scope, validate_language

CASES_PATH = Path(__file__).resolve().parents[1] / "tests" / "eval" / "retrieval_queries.json"


# Case/diacritic-insensitive form used for every label comparison.
def plain(value: str) -> str:
    value = unicodedata.normalize("NFKD", value.casefold())
    return "".join(char for char in value if not unicodedata.combining(char))


def load_cases(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


# chunk_id -> (path, heading), both normalized, for every chunk in the index.
def load_chunk_index() -> dict[int, tuple[str, str]]:
    with index_reader() as (connection, _metadata):
        with connection.cursor(row_factory=namedtuple_row) as cursor:
            rows = cursor.execute(
                "SELECT chunk_id, source_relative_path, heading FROM chunks WHERE language=%s",
                (current_language(),),
            ).fetchall()
    return {row.chunk_id: (plain(row.source_relative_path), plain(row.heading)) for row in rows}


def relevant_ids(case: dict, index: dict[int, tuple[str, str]]) -> set[int]:
    paths = [plain(item) for item in case.get("paths", [])]
    headings = [plain(item) for item in case.get("headings", [])]
    return {
        chunk_id
        for chunk_id, (path, heading) in index.items()
        if any(item in path for item in paths) or any(item in heading for item in headings)
    }


def ndcg_at(ranked: list[int], relevant: set[int], k: int) -> float:
    gains = [1.0 if chunk_id in relevant else 0.0 for chunk_id in ranked[:k]]
    dcg = sum(gain / math.log2(position + 2) for position, gain in enumerate(gains))
    ideal = sum(1.0 / math.log2(position + 2) for position in range(min(k, len(relevant))))
    return dcg / ideal if ideal else 0.0


def evaluate_case(
    case: dict, index: dict[int, tuple[str, str]], signals: SearchSignals = ALL_SIGNALS
) -> dict:
    relevant = relevant_ids(case, index)
    started = time.perf_counter()
    results = rank(case["query"], signals=signals)
    latency_ms = (time.perf_counter() - started) * 1000
    ranked = [int(item["chunk_id"]) for item in results]
    named = conditions.resolve_query(case["query"]).condition_names
    used = results[0]["signals"] if results else None
    first = next(
        (position for position, chunk_id in enumerate(ranked, start=1) if chunk_id in relevant),
        None,
    )
    return {
        "query": case["query"],
        "relevant_total": len(relevant),
        "candidates": len(ranked),
        "precision_at_10": sum(chunk_id in relevant for chunk_id in ranked[:10]) / 10,
        "reciprocal_rank": 1.0 / first if first else 0.0,
        "ndcg_at_10": ndcg_at(ranked, relevant, 10),
        "recall_at_50": (sum(chunk_id in relevant for chunk_id in ranked[:50]) / len(relevant))
        if relevant
        else None,
        "latency_ms": latency_ms,
        "has_condition": bool(named),
        "questions_used": bool(used and used.questions),
        "priority_order_violations": priority_order_violations(results)
        if named and signals.conditions
        else 0,
    }


# Fragments with the named condition in their title (P1) ideally come before every
# other fragment: counts the P1 fragments that appear after a non-P1 one. Zero only
# while 4*P1 cannot be beaten by the lower terms (see the weights in ai/search.py).
def priority_order_violations(results: list[dict]) -> int:
    violations = 0
    seen_other = False
    for item in results:
        if item["condition_in_title"]:
            violations += seen_other
        else:
            seen_other = True
    return violations


def summarize(
    rows: list[dict], signals: SearchSignals = ALL_SIGNALS, formula: str | None = None
) -> dict:
    def mean(key: str, subset: list[dict] | None = None) -> float:
        values = [row[key] for row in (rows if subset is None else subset) if row[key] is not None]
        return statistics.fmean(values) if values else 0.0

    with_condition = [row for row in rows if row.get("has_condition")]
    without_condition = [row for row in rows if not row.get("has_condition")]

    latencies = sorted(row["latency_ms"] for row in rows)
    p95 = latencies[min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1)]
    summary = {
        "signals": signals.code,
        "formula": formula,
        "queries": len(rows),
        "precision_at_10": mean("precision_at_10"),
        "mrr": mean("reciprocal_rank"),
        "ndcg_at_10": mean("ndcg_at_10"),
        "recall_at_50": mean("recall_at_50"),
        "queries_with_condition": len(with_condition),
        "ndcg_at_10_with_condition": mean("ndcg_at_10", with_condition),
        "queries_without_condition": len(without_condition),
        "ndcg_at_10_without_condition": mean("ndcg_at_10", without_condition),
        "queries_with_questions": sum(bool(row.get("questions_used")) for row in rows),
        "latency_p50_ms": statistics.median(latencies),
        "latency_p95_ms": p95,
    }
    # Without the conditions signal there is no condition priority to violate.
    if signals.conditions:
        summary["priority_order_violations"] = sum(
            row.get("priority_order_violations", 0) for row in rows
        )
    return summary


def main() -> None:
    if "--content" in sys.argv:
        content_main()
        return
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument(
        "--no-conditions",
        action="store_true",
        help="do not recognise conditions (no P1/P2, no synonyms)",
    )
    parser.add_argument("--output", type=Path, help="write the full per-query JSON here")
    parser.add_argument(
        "--signals",
        default=ALL_SIGNALS.code,
        help="signals of the score: any combination of A (conditions), B (lexical), C (semantic), "
        "D (questions), E (dreams questions); default ABCDE",
    )
    parser.add_argument(
        "--formula",
        help="score with this SEARCH_SCORE_FORMULA instead of the one in .env (same grammar and checks)",
    )
    parser.add_argument("--language", choices=("ro", "en"), default="ro")
    args = parser.parse_args()
    with language_scope(validate_language(args.language)):
        _evaluate_legacy(args, parser)


def _evaluate_legacy(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    from backend.config import Settings, configure_settings

    settings = Settings.from_env(dotenv=True)
    try:
        if args.formula:  # replace() validates the formula like the startup does
            settings = replace(settings, search_score_formula=args.formula.strip())
        signals = SearchSignals.from_code(args.signals)
    except ValueError as exc:
        parser.error(str(exc))
    configure_settings(settings)

    cases = load_cases(args.cases)
    with index_reader():
        index = load_chunk_index()
        if args.no_conditions:
            search.resolve_query = conditions.ConditionDictionary([]).resolve
            conditions.resolve_query = search.resolve_query
        rank("warmup", signals=signals)  # load the embedding model outside the timed section
        rows = [evaluate_case(case, index, signals) for case in cases]
    for row in rows:
        recall = "  n/a" if row["recall_at_50"] is None else f"{row['recall_at_50']:5.2f}"
        print(
            f"P@10={row['precision_at_10']:.1f} RR={row['reciprocal_rank']:.2f} "
            f"nDCG@10={row['ndcg_at_10']:.2f} R@50={recall} "
            f"rel={row['relevant_total']:4d} cand={row['candidates']:5d} "
            f"{row['latency_ms']:6.0f}ms  {row['query']}"
        )
    summary = summarize(rows, signals, settings.search_score_formula)
    print(json.dumps(summary, indent=2))
    if args.output:
        args.output.write_text(
            json.dumps({"summary": summary, "queries": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


def content_main() -> None:
    """Compare manually labelled content under one compatible index generation."""

    parser = argparse.ArgumentParser(description="Content-labelled RAG evaluation (read-only)")
    parser.add_argument("--content", action="store_true", required=True)
    parser.add_argument("--cases", type=Path, default=CASES_PATH.with_name("content_cases.json"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument(
        "--rankings",
        type=Path,
        help="replay synthetic captured rankings; never presented as a live model benchmark",
    )
    parser.add_argument("--capture-rankings", type=Path)
    parser.add_argument("--signals", default="ABC")
    parser.add_argument(
        "--dotenv", action="store_true", help="explicitly load local .env for live evaluation"
    )
    parser.add_argument("--language", choices=("ro", "en"), default="ro")
    args = parser.parse_args()
    with language_scope(validate_language(args.language)):
        _evaluate_content(args, parser)


def _evaluate_content(args: argparse.Namespace, parser: argparse.ArgumentParser) -> None:
    from backend.ai.content_evaluation import FragmentKey, compare, evaluate, load_suite
    from backend.config import Settings, configure_settings

    suite = load_suite(args.cases)
    signals = SearchSignals.from_code(args.signals)
    rankings = {}
    if args.rankings:
        captured = json.loads(args.rankings.read_text(encoding="utf-8"))
        metadata = captured["metadata"]
        if metadata.get("language", "ro") != current_language():
            parser.error("captured rankings use a different language")
        if metadata["signals"] != signals.code:
            parser.error("captured rankings use different signals")
        corpus = [FragmentKey.model_validate(item) for item in captured["corpus"]]
        rankings = {
            key: [FragmentKey.model_validate(item) for item in value]
            for key, value in captured["rankings"].items()
        }
        metadata = {**metadata, "evaluation_mode": "replay"}
    else:
        configure_settings(Settings.from_env(dotenv=args.dotenv))
        with index_reader() as (connection, index):
            rows = connection.execute(
                "SELECT source_relative_path, text FROM chunks WHERE language=%s",
                (current_language(),),
            ).fetchall()
            corpus = [FragmentKey.from_text(path, text) for path, text in rows]
            metadata = {
                **index.model_dump(),
                "signals": signals.code,
                "evaluation_mode": "live",
                "language": current_language(),
            }
            # Fail on outdated annotations before loading the model or running queries.
            from backend.ai.content_evaluation import validate_fragments

            validate_fragments(suite, corpus)
            rank("warmup", signals=signals)
            for position, case in enumerate(suite.cases, 1):
                results = rank(case.query, signals=signals)
                rankings[case.id] = [
                    FragmentKey.from_text(item["source_relative_path"], item["text"])
                    for item in results
                ]
                rankings[case.id] = list(
                    {item.identity: item for item in rankings[case.id]}.values()
                )
                print(f"Evaluated {position}/{len(suite.cases)} id={case.id}", flush=True)
    report = evaluate(suite, rankings, corpus, metadata)
    if args.capture_rankings:
        args.capture_rankings.parent.mkdir(parents=True, exist_ok=True)
        args.capture_rankings.write_text(
            json.dumps(
                {
                    "metadata": metadata,
                    "corpus": [key.model_dump() for key in corpus],
                    "rankings": {
                        key: [item.model_dump() for item in value]
                        for key, value in rankings.items()
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    regressions = (
        compare(json.loads(args.baseline.read_text(encoding="utf-8")), report)
        if args.baseline
        else []
    )
    report["regressions"] = regressions
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report["summary"], indent=2))
    if regressions:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
