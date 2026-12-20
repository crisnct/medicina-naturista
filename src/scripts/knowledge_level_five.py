"""Level 7 of the multilevel knowledge: the dream loop (plans
aiPlans/2026-12-08-nivelul-l5-visare-si-tribunal.md, stages F2-F3, and
aiPlans/2026-12-12-imbunatatiri-l7-ipoteze-libere.md).

Started by scripts.build_knowledge --level 7, only on levels 3-6 that agree (the active level 6 built
on the active levels 3-5). It reads them, then runs a continuous flow over DREAM_PARALLEL slots:
seeds (a bandit arm, strategy x temperature, per slot, every strategy kept above
EXPLORATION_FLOOR; `mutate` and `crossover` from the placed population's best) are dreamt freely
with thinking, each fact under its own source sentence (D2), as a plain chat call with no schema,
then structured by a second call that names catalog entries
from a closed list, and recorded with the tribunal's signals (knowledge_l5). Validation is relaxed
(D11): every usable structured hypothesis that is not a near duplicate of anything written since the
last reset is written, with the signals as attributes. Tournament matches (the two orders of a pair
in parallel) share the slots: every new hypothesis plays PLACEMENT_MATCHES before it can be cut
from the working population, against unplaced ones only, and a placed one plays no more (X4). The
questions' vectors are computed in the background on the CPU. An epoch is a level-7 run; it closes
after EPOCH_HOURS and carries everything since the last reset into the next (H2). A --sample N run
does N batches of SEED_BATCH seeds; without it the loop runs until stop.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import time
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import numpy as np

from backend.ai import knowledge_kge as kge
from backend.ai import knowledge_l5 as l5
from backend.ai import knowledge_l5_population as l5_population
from backend.ai import knowledge_l5_tribunal as l5_tribunal
from backend.ai.embedding_model import cached_query_model
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import body_pattern
from backend.ai.knowledge_l4 import Sampling
from backend.ai.knowledge_l4_validation import Names, check_edges, in_sentence
from backend.ai.knowledge_lbd import Graph as LbdGraph
from backend.ai.knowledge_lbd import (
    LbdEdge,
    NamedWindow,
    build_graph,
    co_mentions,
    condition_forms,
    form_edges,
    known_pairs,
    lbd_edges,
)
from backend.ai.knowledge_model_edges import read_model_edges
from backend.ai.knowledge_relations import POSITIVE_RELATIONS
from backend.ai.knowledge_repository import Fragment, KnowledgeRepository, NewItem
from backend.ai.knowledge_text import sha256_text
from backend.config import Settings, configure_settings
from backend.core.errors import ApplicationError
from backend.core.language import Language
from backend.core.learning import (
    DOSSIERS_LEVEL,
    DREAMS_LEVEL,
    FACTS_LEVEL,
    LINKS_LEVEL,
    THEMES_LEVEL,
)
from scripts.knowledge_level_four import product_warnings, published_kge_key, warned_by_levels
from scripts.knowledge_level_run import cached_named_windows
from scripts.knowledge_model import VLLM_PARALLEL, KnowledgeModel
from scripts.knowledge_signals import BuildStopped, StopSignal

if TYPE_CHECKING:
    from scripts.knowledge_level_five_flow import Flow

logger = logging.getLogger(__name__)

LEVEL = DREAMS_LEVEL
# Parallel requests: the server's --max-num-seqs, as for the other levels. A seed's dream and its
# structuring run one after the other in its slot; a match's two orders take a slot each.
DREAM_PARALLEL = VLLM_PARALLEL
# The longest dream kept on a hypothesis.
MAX_DREAM_CHARS = 3000
# The statements embedded per request when an epoch's missing vectors are filled.
FILL_BATCH = 32
# How often the flow looks at the stop file while its requests run.
STOP_POLL_SECONDS = 1.0
EMPTY = np.zeros(0, dtype=np.float32)


@dataclass
class Inputs:
    seed_inputs: l5.SeedInputs
    graph: l5_tribunal.Graph
    resolver: l5.Resolver
    linker: CatalogLinker
    names: Names
    terms_of: dict[str, frozenset[str]]
    helpers_of: dict[str, frozenset[str]]
    rules_by_target: dict[str, list[dict[str, Any]]]
    l4_pairs: frozenset[tuple[str, str]]
    edges_by_line: dict[str, list[int]]
    passages: dict[int, list[Any]]
    # D2: the source sentence of each fact, printed under the fact in the dream's starting point.
    fact_sentences: dict[int, str]
    fragments_by_sha: dict[str, Fragment]
    # T6: the KGE scores of the published level 6's training (its cache), None without it.
    kge: l5_tribunal.KgeLookup | None
    # T3: the level-0 windows naming a catalog product and a condition, and per key the windows
    # that name it (built once, so a hypothesis' pairs are looked up without reading the corpus).
    windows: list[tuple[str, int, int, str]]
    windows_of: dict[str, set[int]]
    # C3: the published level-2 safety messages of every catalog product, by key.
    warnings_of: dict[str, list[tuple[str, str, str]]]
    # The level 8 run read for the KGE graph and how many model edges it gave (model_edges).
    model_counters: dict[str, Any]


def _vector(value: Any) -> np.ndarray:
    if value is None:
        return np.zeros(0, dtype=np.float32)
    array = value.to_numpy() if hasattr(value, "to_numpy") else value
    vector = np.asarray(array, dtype=np.float32)
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm else vector


def read_inputs(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    l1_run_id: int,
    l2_run_id: int,
    l3_run_id: int,
    l4_run_id: int,
    fragments: Sequence[Fragment],
    kge_key: str | None = None,
) -> Inputs:
    connection = repository._connection
    rows = repository.graph_edges(l1_run_id)
    edges = tuple(lbd_edges(rows))
    # The warnings are facts without an edge (plan 2026-12-14, 4.5): the tribunal reads them.
    warned = repository.safety_facts(l1_run_id)
    warnings = tuple(lbd_edges(warned))
    read = (*edges, *warnings)
    herbs, conditions = repository.catalog_entries()
    linker = CatalogLinker.build(herbs, conditions)
    names = Names(linker.terms)
    texts = {fragment.text_sha256: fragment.text for fragment in fragments}
    fragments_by_sha = {fragment.text_sha256: fragment for fragment in fragments}
    passages = {
        fact_id: [in_sentence(p, texts.get(p.fragment)) for p in found]
        for fact_id, found in repository.fact_passages([e.fact_id for e in read], language).items()
    }
    # The same arguments as level 6 (AGENTS.md): the KGE scores are looked up by this graph.
    verdicts = check_edges(
        ((e.src, e.relation, e.dst, e.fact_id) for e in read), passages, names, linker.categories
    )
    usable = frozenset(fact_id for fact_id, verdict in verdicts.items() if verdict.usable)
    out_edges: dict[str, list[LbdEdge]] = defaultdict(list)
    in_edges: dict[str, list[LbdEdge]] = defaultdict(list)
    for edge in edges:
        if edge.fact_id in usable:
            out_edges[edge.src].append(edge)
            in_edges[edge.dst].append(edge)
    terms_of = {
        key: frozenset(e.dst for e in found if body_pattern(e.relation, e.dst))
        for key, found in out_edges.items()
    }
    helpers_of = {
        key: frozenset(
            e.src for e in found if e.relation in POSITIVE_RELATIONS and e.src.startswith("herb:")
        )
        for key, found in in_edges.items()
    }
    dossiers: dict[str, str] = {}
    for key, body in connection.execute(
        "SELECT subject_key, body FROM knowledge_items WHERE run_id = %s AND kind = 'dossier' "
        "AND subject_key LIKE 'condition:%%'",
        (l2_run_id,),
    ).fetchall():
        try:
            parsed = json.loads(body)
        except ValueError:
            continue
        sentences = [
            sentence.get("text", "")
            for block in parsed.get("summary") or []
            for sentence in block.get("sentences") or []
        ]
        if sentences:
            dossiers[str(key)] = " ".join(sentences)[:900]
    themes = [
        l5.Theme(
            item_id=int(item_id),
            title=str((attributes or {}).get("title") or ""),
            keys=tuple(str(k) for k in (attributes or {}).get("keys") or []),
            keywords=tuple(str(k) for k in (attributes or {}).get("keywords") or []),
            vector=_vector(vector),
        )
        for item_id, attributes, vector in connection.execute(
            "SELECT item_id, attributes, embedding FROM knowledge_items "
            "WHERE run_id = %s AND kind = 'theme'",
            (l3_run_id,),
        ).fetchall()
    ]
    rules = [
        {
            "item_id": int(item_id),
            "body": str(body),
            **{
                k: (attributes or {}).get(k)
                for k in ("conclusion", "body_key", "target_key", "predicted")
            },
        }
        for item_id, body, attributes in connection.execute(
            "SELECT item_id, body, attributes FROM knowledge_items WHERE run_id = %s AND kind = 'rule'",
            (l3_run_id,),
        ).fetchall()
    ]
    l3_gaps = [
        {"item_id": int(item_id), "body": str(body)}
        for item_id, body in connection.execute(
            "SELECT item_id, body FROM knowledge_items WHERE run_id = %s AND kind = 'gap'",
            (l3_run_id,),
        ).fetchall()
    ]
    l4_items = [
        {
            "item_id": int(item_id),
            "kind": str(kind),
            "body": str(body),
            "a_key": (attributes or {}).get("a_key"),
            "c_key": (attributes or {}).get("c_key"),
        }
        for item_id, kind, body, attributes in connection.execute(
            "SELECT item_id, kind, body, attributes FROM knowledge_items "
            "WHERE run_id = %s AND kind IN ('hypothesis', 'connection')",
            (l4_run_id,),
        ).fetchall()
    ]
    l4_gaps = [
        {"item_id": int(item_id), "body": str(body), "c_key": (attributes or {}).get("c_key")}
        for item_id, body, attributes in connection.execute(
            "SELECT item_id, body, attributes FROM knowledge_items "
            "WHERE run_id = %s AND kind = 'research_gap'",
            (l4_run_id,),
        ).fetchall()
    ]
    seed_inputs = l5.SeedInputs(
        edges=edges,
        usable=usable,
        out_edges=out_edges,
        in_edges=in_edges,
        dossiers=dossiers,
        themes=themes,
        rules=rules,
        l3_gaps=l3_gaps,
        l4_items=l4_items,
        l4_gaps=l4_gaps,
        warnings=warnings,
    )
    edges_by_line: dict[str, list[int]] = defaultdict(list)
    for edge in edges:
        if edge.fact_id in usable:
            edges_by_line[l5.fact_line(edge)].append(edge.fact_id)
    rules_by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rule in rules:
        if rule.get("conclusion") == "helps" and rule.get("target_key"):
            rules_by_target[str(rule["target_key"])].append(rule)
    l4_pairs = frozenset(
        (str(item["a_key"]), str(item["c_key"]))
        for item in l4_items
        if item.get("a_key") and item.get("c_key")
    )
    # T2 also reads the published levels 1 and 2: level 3 no longer extracts warnings (plan N10).
    warnings_of = product_warnings(settings)
    graph = l5_tribunal.Graph(
        seed_inputs,
        verdicts,
        names,
        warned_by_levels(settings, warnings_of, linker),
        condition_forms(rows),
    )
    resolver = l5.Resolver(linker, list(graph.by_node))
    known = [*rows, *warned]
    # The graph of level 6 (its axes key the KGE scores), without the warnings since N8.
    valid = [edge for edge in edges if edge.fact_id in usable]
    # With level 8's model edges, as level 6 reads them (plan 2026-12-18, E2): the same graph, so
    # the KGE scores are found by the same triples. Only this graph has them: the seeds and the
    # tribunal read the facts the sources state.
    model = read_model_edges(repository, language, valid)
    usable_graph = build_graph([*valid, *model.edges], form_edges(rows))
    # The corpus is linked once (P4): the KGE's co-mentions and T3's windows are the same windows.
    named = cached_named_windows(fragments, linker)
    kge_lookup = _kge_lookup(repository, l1_run_id, known, usable_graph, named, kge_key)
    windows, windows_of = _window_index(named)
    return Inputs(
        seed_inputs=seed_inputs,
        graph=graph,
        resolver=resolver,
        linker=linker,
        names=names,
        terms_of={k: terms_of.get(k, frozenset()) for k in terms_of},
        helpers_of={k: helpers_of.get(k, frozenset()) for k in helpers_of},
        rules_by_target=rules_by_target,
        l4_pairs=l4_pairs,
        edges_by_line=edges_by_line,
        passages=passages,
        fact_sentences=l5.fact_sentences(passages),
        fragments_by_sha=fragments_by_sha,
        kge=kge_lookup,
        windows=windows,
        windows_of=windows_of,
        warnings_of=warnings_of,
        model_counters=model.counters(),
    )


# The published level 6's KGE scores from its cache (knowledge_kge), by the key the run saved and on
# the axes saved with them (plan 2026-12-15, P24). A level 6 published before the key was saved is
# found by the key of today's graph, on its axes. None when the cache does not hold them (T6 then
# votes with the level-6 items and the LBD paths only). Never trains.
def _kge_lookup(
    repository: KnowledgeRepository,
    l1_run_id: int,
    rows: Sequence[Any],
    graph: LbdGraph,
    windows: Sequence[NamedWindow],
    key: str | None = None,
) -> l5_tribunal.KgeLookup | None:
    if key is None:
        mentioned = co_mentions(windows)
        known = known_pairs(rows, repository.condition_facts(l1_run_id), mentioned)
        key = kge.kge_input(graph, known.mentioned).key()
    found = kge.cached(key)
    if found is None:
        logger.warning("knowledge_l5_kge_unavailable l1_run=%s key=%s", l1_run_id, key[:12])
        return None
    products = list(found.products or graph.products.keys)
    conditions = list(found.conditions or graph.conditions.keys)
    if found.scores.shape != (len(products), len(conditions)):
        logger.warning("knowledge_l5_kge_axes_differ key=%s", key[:12])
        return None
    return l5_tribunal.KgeLookup(
        found.scores,
        {key: index for index, key in enumerate(products)},
        {key: index for index, key in enumerate(conditions)},
    )


def _window_index(
    named: Sequence[NamedWindow],
) -> tuple[list[tuple[str, int, int, str]], dict[str, set[int]]]:
    windows: list[tuple[str, int, int, str]] = []
    windows_of: dict[str, set[int]] = defaultdict(set)
    for window in named:
        index = len(windows)
        windows.append((window.fragment, window.start, window.end, window.text))
        for key in (*window.products, *window.conditions):
            windows_of[key].add(index)
    return windows, windows_of


# The fragments of the language closest to a hypothesis' statement (plan 2026-12-15, D1). The
# statement's vector is the one the dedup already computed, so the check costs no embedding; the
# questions' vectors arrive later, from the background embedder, and are not waited for here.
_NEAREST_SQL = """
SELECT text_sha256, text
FROM chunks
WHERE language = %(language)s AND embedding IS NOT NULL
ORDER BY embedding <#> %(vector)s::halfvec, text_sha256
LIMIT %(limit)s
"""


def _nearest_fragments(
    repository: KnowledgeRepository, language: Language, vector: np.ndarray, limit: int
) -> list[l5.Window]:
    if not vector.size or limit <= 0:
        return []
    rows = repository._connection.execute(
        _NEAREST_SQL, {"language": language, "vector": vector, "limit": limit}
    ).fetchall()
    return [l5.Window(str(sha), 0, len(str(text)), str(text)) for sha, text in rows]


# The passages one hypothesis is checked against (D1): first the level-0 windows that name both
# ends of one of its added links (the windows built once in read_inputs, through the graph nodes
# the ends resolve to), then the fragments closest to the statement, up to EVIDENCE_WINDOWS. The
# windows naming both ends come first: they are the ones that can settle a link.
def evidence_windows(
    repository: KnowledgeRepository,
    inputs: Inputs,
    language: Language,
    links: Sequence[Mapping[str, Any]],
    vector: np.ndarray,
) -> list[l5.Window]:
    found: dict[tuple[str, int], l5.Window] = {}
    for link in links:
        subjects = inputs.graph.matching(str(link.get("subject") or ""))
        objects = inputs.graph.matching(str(link.get("object") or ""))
        shared: set[int] = set()
        for subject in subjects:
            for obj in objects:
                shared |= inputs.windows_of.get(subject, set()) & inputs.windows_of.get(obj, set())
        for index in sorted(shared):
            sha, start, end, text = inputs.windows[index]
            found.setdefault((sha, start), l5.Window(sha, start, end, text))
            if len(found) >= l5.EVIDENCE_WINDOWS:
                return list(found.values())
    for window in _nearest_fragments(
        repository, language, vector, l5.EVIDENCE_WINDOWS - len(found)
    ):
        found.setdefault((window.fragment, window.start), window)
    return list(found.values())


def pair_windows(
    inputs: Inputs, pairs: Sequence[tuple[str, str]]
) -> dict[tuple[str, str], list[tuple[str, int, int, str]]]:
    return {
        (product, condition): [
            inputs.windows[index]
            for index in sorted(
                inputs.windows_of.get(product, set()) & inputs.windows_of.get(condition, set())
            )
        ]
        for product, condition in pairs
    }


class DreamClient:
    """A plain vLLM chat call for the free-text dream (no JSON schema)."""

    def __init__(self, settings: Settings, model_id: str) -> None:
        self._base = settings.vllm_api_base
        self._model = model_id
        self._client = httpx.Client(
            timeout=httpx.Timeout(900, connect=10),
            limits=httpx.Limits(max_connections=DREAM_PARALLEL),
            trust_env=False,
        )
        self._abandoned = False

    def close(self) -> None:
        self._client.close()

    # Like KnowledgeModel.abandon: a dream in flight when the loop stops is not retried.
    def abandon(self) -> None:
        self._abandoned = True

    def dream(self, system: str, message: str, sampling: Sampling) -> str:
        payload: dict[str, Any] = {
            "model": self._model,
            "temperature": sampling.temperature,
            "min_p": sampling.min_p,
            "max_tokens": l5.DREAM_TOKENS + sampling.thinking_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": message},
            ],
            "chat_template_kwargs": {"enable_thinking": sampling.thinking_tokens > 0},
        }
        if sampling.thinking_tokens > 0:
            payload["thinking_token_budget"] = sampling.thinking_tokens
        for attempt in range(3):
            try:
                response = self._client.post(f"{self._base}/chat/completions", json=payload)
                response.raise_for_status()
                return str(response.json()["choices"][0]["message"].get("content") or "")
            except (httpx.HTTPError, KeyError, IndexError, ValueError):
                if attempt == 2 or self._abandoned:
                    raise
                time.sleep(5 * (attempt + 1))
        return ""


# The active levels 3-6, refused unless the active level 6 was built on the active levels 3-5 (plan
# 2026-12-12, C7): level 7 reads the KGE scores of level 6's cache by the graph of the level 3 it
# names, so on another graph T6 votes without them and the sources point at superseded runs.
# Returns the level-3 and level-4 run ids and the active level-5 and level-6 runs.
def coherent_levels(
    repository: KnowledgeRepository, language: Language
) -> tuple[int, int, Any, Any]:
    found = {
        level: repository.active_run(language, level)
        for level in (FACTS_LEVEL, DOSSIERS_LEVEL, THEMES_LEVEL, LINKS_LEVEL)
    }
    active = {level: run for level, run in found.items() if run is not None}
    missing = [level for level in found if level not in active]
    if missing:
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: levels 3-6 of {language} must be published "
            f"(missing: {', '.join(f'L{level}' for level in missing)})"
        )
    links = active[LINKS_LEVEL]
    stale = [
        f"L{level} (L6 run {links.run_id} names run {links.counters.get(name)}, the active one "
        f"is {active[level].run_id})"
        for name, level in (
            ("l1_run_id", FACTS_LEVEL),
            ("l2_run_id", DOSSIERS_LEVEL),
            ("l3_run_id", THEMES_LEVEL),
        )
        if str(links.counters.get(name)) != str(active[level].run_id)
    ]
    if stale:
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_STALE: level 6 of {language} was built on other runs than "
            f"the active ones: {'; '.join(stale)}. Rebuild level 6 (and the levels it names "
            "below it) before level 7."
        )
    return (
        active[FACTS_LEVEL].run_id,
        active[DOSSIERS_LEVEL].run_id,
        active[THEMES_LEVEL],
        links,
    )


def build_level_five(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    sample: int | None,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    """The loop, in epochs (plan 7): an epoch is a level-7 run; it closes after EPOCH_HOURS, at a
    stop, a pause or a yield, and at the end of a sized run; the next one takes everything since
    the last reset over. A sample run (--sample N) is one unpublished run of N batches, without a
    population taken over."""
    choice = settings.knowledge_l7_model
    prompt_sha = l5.prompt_sha256(language)
    l1_run_id, l2_run_id, level_three, level_four = coherent_levels(repository, language)
    snapshot = repository.index_snapshot(language)
    if sample is not None:
        repository.delete_sample_runs(language, LEVEL)
    base: dict[str, Any] = {
        "l1_run_id": l1_run_id,
        "l2_run_id": l2_run_id,
        "l3_run_id": level_three.run_id,
        "l4_run_id": level_four.run_id,
        "embedding_model": snapshot.model_name,
        "index_generation": snapshot.index_generation,
        "output_version": l5.OUTPUT_VERSION,
    }
    inputs = read_inputs(
        repository,
        settings,
        language,
        l1_run_id,
        l2_run_id,
        level_three.run_id,
        level_four.run_id,
        snapshot.fragments,
        published_kge_key(level_four),
    )
    base.update(inputs.model_counters)
    if inputs.kge is None:
        # T6 then votes with the level-6 items and the LBD paths only: the learning window's
        # counters say so, and the admin is told once per published level 6.
        base["kge_unavailable"] = True
        # A level 6 the admin ranked by Adamic-Adar trained no KGE: nothing is missing then.
        if level_four.counters.get("ranking", "kge") == "kge":
            repository.notify(
                "kge_scores_missing",
                {"language": language, "run": level_four.run_id},
                f"kge_missing:{level_four.run_id}",
            )
    model = KnowledgeModel(settings, choice)
    dreamer = DreamClient(settings, model.spec.model)
    embedder = _embedder(snapshot.model_name)
    state = LoopState(
        members=[],
        bandit=l5_population.Bandit.from_counters({}),
        new_times=[],
        started=time.time(),
        embedder=embedder,
        started_utc=datetime.now(UTC).isoformat(),
        questions=QuestionVectors(embedder),
    )
    if sample is None:
        _close_dead_epochs(repository, language)
    previous = None if sample is not None else _previous_epoch(repository, language, base)
    if previous is not None:
        _load_population(repository, previous, state)
        # The bandit's rewards hold only under the same prompts and constants (the level's hash):
        # after a change it starts over, while the population carries on.
        if previous.prompt_sha == prompt_sha:
            state.bandit = l5_population.Bandit.from_counters(previous.counters.get("bandit") or {})
        else:
            logger.info("knowledge_l5_bandit_reset previous=%s", previous.run_id)
    epoch = _new_epoch(repository, language, choice, prompt_sha, base, state, sample, previous)
    rng = random.Random(20261208 + epoch.run_id)
    # A sample run (--sample N) or a run on part of the data (--size N, the popup's "Set de date"):
    # N batches; otherwise the loop runs until stopped.
    batches = sample if sample is not None else size
    # The loop's module reads this one's inputs and epochs, so it is imported here.
    from scripts.knowledge_level_five_flow import Flow

    flow = Flow(repository, model, dreamer, inputs, language, rng, state, epoch, stop)
    try:
        with model.serving(stop):
            flow.run(batches, lambda: _rotate(flow, choice, prompt_sha, base))
        close_epoch(repository, language, flow.epoch, state)
    except BuildStopped:
        logger.info("knowledge_l5_stopped run=%s", flow.epoch.run_id)
        raise
    except Exception:
        # An unexpected failure (the model's server gone, the database) closes the epoch with what
        # it wrote, so it is not left running and the next start takes its population over.
        try:
            close_epoch(repository, language, flow.epoch, state)
        except Exception:
            logger.warning("knowledge_l5_close_failed run=%s", flow.epoch.run_id, exc_info=True)
        raise
    finally:
        flow.shutdown()
        state.questions.shutdown()
        dreamer.close()
        model.close()
    return {"run_id": flow.epoch.run_id, "sample": sample, **flow.epoch.counters}


# An epoch's time is up: it closes (and publishes), and the next one carries the archive over. An
# epoch that wrote nothing new runs on for another EPOCH_SECONDS instead (plan 2026-12-15, X6): a
# new one would only copy the archive again, unpublished.
def _rotate(flow: Flow, choice: str, prompt_sha: str, base: dict[str, Any]) -> None:
    if not int(flow.epoch.counters.get("written") or 0):
        flow.epoch.started = time.monotonic()
        flow.epoch.counters["extended"] = int(flow.epoch.counters.get("extended") or 0) + 1
        logger.info("knowledge_l5_epoch_extended run=%s", flow.epoch.run_id)
        return
    close_epoch(flow.repository, flow.language, flow.epoch, flow.state)
    flow.epoch = _new_epoch(
        flow.repository, flow.language, choice, prompt_sha, base, flow.state, None, None
    )


@dataclass
class Epoch:
    """One level-7 run (plan 7.1): its counters, the items it wrote (units_done, hypotheses and
    their questions, carried ones included) and when its current stretch started (an epoch without
    new hypotheses runs on, X6)."""

    run_id: int
    number: int
    counters: dict[str, Any]
    units_done: int
    started: float
    sample: bool


# An epoch whose process was killed stays running (plan 2026-12-15, P28); a build holds
# KNOWLEDGE_LOCK, so at a start every such non-sample epoch of the language is dead. It closes as
# ready with the items it wrote, unpublished, so _previous_epoch takes its population over (or the
# next publication deletes it, when the lower levels changed).
def _close_dead_epochs(repository: KnowledgeRepository, language: Language) -> None:
    rows = repository._connection.execute(
        """
        SELECT r.run_id, r.counters,
               (SELECT count(*) FROM knowledge_items i WHERE i.run_id = r.run_id)
        FROM knowledge_runs r
        WHERE r.language = %s AND r.level = %s AND r.status IN ('running', 'stopping')
          AND NOT r.counters ? 'sample'
        ORDER BY r.run_id
        """,
        (language, LEVEL),
    ).fetchall()
    for run_id, counters, items in rows:
        counters = dict(counters or {})
        counters.pop("phase", None)
        counters["closed_utc"] = datetime.now(UTC).isoformat()
        counters["closed_after_kill"] = True
        repository.finish_open_run(int(run_id), int(items), counters)
        logger.info("knowledge_l5_dead_epoch_closed run=%s items=%s", run_id, items)


# The newest finished, non-sample epoch of the language built on the same levels 3-6: its
# hypotheses are taken over (plan 7.2). After a republication of L3-L6 the population starts over
# (its links' facts and sources belong to the old levels).
def _previous_epoch(
    repository: KnowledgeRepository, language: Language, base: dict[str, Any]
) -> Any | None:
    row = repository._connection.execute(
        """
        SELECT run_id, counters, prompt_sha256 FROM knowledge_runs
        WHERE language = %s AND level = %s AND status = 'ready' AND NOT counters ? 'sample'
        ORDER BY run_id DESC LIMIT 1
        """,
        (language, LEVEL),
    ).fetchone()
    if row is None:
        return None
    counters = dict(row[1])
    if any(counters.get(name) != value for name, value in base.items() if name.endswith("run_id")):
        logger.info("knowledge_l5_population_reset previous=%s (lower levels changed)", row[0])
        return None
    # A changed meaning of the items (OUTPUT_VERSION) starts the archive over too (P30): the old
    # ones would be carried and published as they are. The epochs before this key were version 2.
    if counters.get("output_version", 2) != base["output_version"]:
        logger.info("knowledge_l5_population_reset previous=%s (output version changed)", row[0])
        return None
    return _PreviousRun(int(row[0]), counters, str(row[2]))


@dataclass
class _PreviousRun:
    run_id: int
    counters: dict[str, Any]
    prompt_sha: str


def _load_population(repository: KnowledgeRepository, previous: Any, state: LoopState) -> None:
    rows = repository._connection.execute(
        """
        SELECT item_id, kind, body, input_sha256, attributes, embedding
        FROM knowledge_items WHERE run_id = %s AND kind <> 'question' ORDER BY item_id
        """,
        (previous.run_id,),
    ).fetchall()
    for item_id, kind, body, key, attributes, embedding in rows:
        attributes = dict(attributes or {})
        member = l5_population.Member(
            item_id=int(item_id),
            kind=str(kind),
            statement=str(body),
            products=tuple(attributes.get("products") or ()),
            conditions=tuple(attributes.get("conditions") or ()),
            verdict=str(attributes.get("tribunal") or "weak"),
            strategy=str(attributes.get("strategy") or ""),
            vector=_vector(embedding),
            elo=float(attributes.get("elo") or l5.ELO_START),
            seen=int(attributes.get("seen") or 1),
            matches=int(attributes.get("matches") or 0),
            children=int(attributes.get("children") or 0),
            usable=attributes.get("usable") is not False,
            key=str(key),
            games=list(attributes.get("tournament") or []),
            settled=attributes.get("settled") is True,
        )
        state.add(member)
    l5_population.prune_population(state.members)


def _new_epoch(
    repository: KnowledgeRepository,
    language: Language,
    choice: str,
    prompt_sha: str,
    base: dict[str, Any],
    state: LoopState,
    sample: int | None,
    previous: Any | None,
) -> Epoch:
    counters: dict[str, Any] = {"sample": sample} if sample is not None else {}
    counters.update(base)
    counters.update(
        phase="dreaming",
        # Shown by the popup in place of a time left (core.learning.LoopState): when the loop
        # started, across its epochs.
        started_utc=state.started_utc,
        epoch=state.epochs + 1,
        previous_run_id=previous.run_id if previous is not None else state.last_run_id,
    )
    for key in (
        "iterations",
        "written",
        "carried",
        "dropped",
        "seeds",
        "duplicates_merged",
        "tournament_matches",
        "population_seeds",
        "population_plausible",
        "juxtaposed_new",
        "safety_flagged_new",
        "pruned",
        # D1: the checks against the sources, per epoch.
        "evidence_checked",
        "evidence_contradicted",
        "evidence_bridges",
        "evidence_unsourced",
        "evidence_unread",
        "evidence_failed",
    ):
        counters[key] = 0
    for key in (
        "rejected",
        "plausible_by_strategy",
        "new_by_strategy",
        "drawn_by_strategy",
        "tribunal_states",
        "evidence_verdicts",
        "written_by_kind",
        # D5: where the new hypotheses' questions take their sources ("windows", "facts", "none").
        "question_sources",
        "phase_seconds",
    ):
        counters[key] = {}
    # P34: the earlier epochs' rewards weigh less as the archive fills.
    state.bandit.decay(l5.BANDIT_DECAY)
    counters["bandit"] = state.bandit.state
    if state.embedder is None:
        counters["dedup_unavailable"] = True
    run_id = repository.create_run(language, LEVEL, choice, prompt_sha, counters)
    # An open epoch has no known unit total: units_total stays NULL (knowledge_runs_check1) until
    # it closes; units_done counts the items written (hypotheses and their questions).
    repository.set_status(run_id, "running", counters)
    state.epochs += 1
    state.last_run_id = run_id
    epoch = Epoch(run_id, state.epochs, counters, 0, time.monotonic(), sample is not None)
    _carry(repository, epoch, state)
    return epoch


# Everything gathered since the last reset, taken over into the new epoch (plan 2026-12-12, H2:
# the publication lists all of it, ordered by Elo): copied on the server with its Elo, matches,
# `seen`, sources, vectors and questions, in one transaction (plan 2026-12-15, X6: it was written
# again item by item, with a progress update each, while the GPU waited).
def _carry(repository: KnowledgeRepository, epoch: Epoch, state: LoopState) -> None:
    if not state.members:
        return
    # A member written before the loop embedded its hypotheses (run 69) gets its vector now, so
    # the new run can be published and the dedup sees it.
    missing = [member for member in state.members if not member.vector.size]
    for member, vector in zip(
        missing, vectors_of(state.embedder, [m.statement for m in missing]), strict=True
    ):
        member.vector = vector
        state.dedup.add(member)
    mapping = repository.copy_items(
        epoch.run_id,
        {m.item_id: {**member_patch(m), "seen": m.seen} for m in state.members},
    )
    for member in state.members:
        member.item_id = mapping[member.item_id]
    repository.store_embeddings([(m.item_id, m.vector) for m in missing if m.vector.size])
    epoch.units_done += len(mapping)
    epoch.counters["carried"] = len(state.members)
    population_counters(epoch.counters, state)
    repository.progress(epoch.run_id, epoch.units_done, epoch.counters)


def member_patch(member: l5_population.Member) -> dict[str, Any]:
    return {
        # X5: an unranked hypothesis (no anchored link) has no Elo; the chat lists it after the
        # ranked ones.
        "elo": round(member.elo, 1) if member.ranked else None,
        "matches": member.matches,
        "children": member.children,
        "settled": member.settled,
    }


def population_counters(counters: dict[str, Any], state: LoopState) -> None:
    counters["population"] = sum(1 for m in state.members if m.working)
    counters["archive"] = len(state.members)
    counters["unplaced"] = sum(1 for m in state.members if m.working and not m.placed)
    counters["unranked"] = sum(1 for m in state.members if not m.ranked)
    # D4: how much of the catalog the archive reaches, and how much its most frequent product and
    # condition take of it.
    counters["coverage"] = {
        "products": len(state.product_counts),
        "conditions": len(state.condition_counts),
        "top_product": max(state.product_counts.values(), default=0),
        "top_condition": max(state.condition_counts.values(), default=0),
    }
    elos = [m.elo for m in state.members if m.placed and m.ranked]
    if elos:
        counters["elo_range"] = [round(min(elos), 1), round(max(elos), 1)]
        counters["elo_distinct"] = len({round(e, 1) for e in elos})


# A hypothesis' questions (plan 8.1, signal H): items of the run with the given fragments as
# sources (question_sources), so the search reaches those fragments through them. Their vectors
# are those of the CPU embedder: the carried ones are stored here, the new ones come later from
# QuestionVectors (P1). Returns the question item ids, in the questions' order.
def write_questions(
    repository: KnowledgeRepository,
    language: Language,
    epoch: Epoch,
    hypothesis_id: int,
    fact_ids: Sequence[int],
    fragments: Sequence[Fragment],
    questions: Sequence[tuple[str, np.ndarray]],
) -> list[int | None]:
    stored: list[tuple[int, np.ndarray]] = []
    ids: list[int | None] = []
    for text, vector in questions:
        if not text.strip():
            ids.append(None)
            continue
        epoch.units_done += 1
        question_id = repository.write_derived(
            epoch.run_id,
            language,
            NewItem(
                "question",
                text,
                None,
                {"hypothesis_item_id": hypothesis_id},
                sha256_text(json.dumps([hypothesis_id, text], ensure_ascii=False)),
            ),
            list(fact_ids),
            {},
            fragments,
            epoch.units_done,
            epoch.counters,
        )
        ids.append(question_id)
        if vector.size:
            stored.append((question_id, vector))
    repository.store_embeddings(stored)
    return ids


# Closes an epoch (plan 7.2-7.3): its unit total is what it wrote, and it is published when it
# wrote at least one new hypothesis and every item has a vector. The first publication of a
# language waits for the admin's review of 30 hypotheses (7.3; publish_run below); a sample run is
# never published.
def close_epoch(
    repository: KnowledgeRepository, language: Language, epoch: Epoch, state: LoopState
) -> None:
    started = time.monotonic()
    embedded = state.questions.drain(repository, block=True)
    add_seconds(epoch.counters, "question_embedding", embedded)
    add_seconds(epoch.counters, "question_embedding_wait", time.monotonic() - started)
    epoch.counters.pop("phase", None)
    epoch.counters["closed_utc"] = datetime.now(UTC).isoformat()
    epoch.counters["seconds"] = round(time.monotonic() - epoch.started, 1)
    population_counters(epoch.counters, state)
    repository.finish_open_run(epoch.run_id, epoch.units_done, epoch.counters)
    if epoch.sample:
        return
    _fill_vectors(repository, epoch.run_id, state.embedder)
    new = int(epoch.counters.get("written") or 0)
    if new == 0:
        repository.notify(
            "l5_epoch_rejected",
            {"language": language, "epoch": epoch.number, "reason": "no_new"},
            dedup_key=f"l5_epoch_rejected:{epoch.run_id}",
        )
        return
    if repository.active_run(language, LEVEL) is None:
        review = write_review(repository, epoch.run_id)
        repository.notify(
            "l5_review_needed",
            {"language": language, "run": epoch.run_id, "file": str(review)},
            dedup_key=f"l5_review_needed:{epoch.run_id}",
        )
        return
    try:
        repository.publish(epoch.run_id, language, LEVEL)
    except RuntimeError:
        repository.notify(
            "l5_epoch_rejected",
            {"language": language, "epoch": epoch.number, "reason": "incomplete"},
            dedup_key=f"l5_epoch_rejected:{epoch.run_id}",
        )
        return
    repository.notify(
        "l5_epoch_published",
        {
            "language": language,
            "epoch": epoch.number,
            "new": new,
            "population": len(state.members),
        },
        dedup_key=f"l5_epoch_published:{epoch.run_id}",
    )


def notify_saturation(
    repository: KnowledgeRepository, language: Language, epoch: Epoch, state: LoopState
) -> None:
    saturation = epoch.counters.get("saturation") or {}
    if epoch.sample or state.saturation_notified or not saturation.get("saturated"):
        return
    state.saturation_notified = True
    repository.notify(
        "l5_saturated",
        {
            "language": language,
            "per_hour": saturation.get("new_per_hour"),
            "first_hour": saturation.get("first_hour_rate"),
        },
        dedup_key=f"l5_saturated:{epoch.run_id}",
    )


REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-l5-review"
REVIEW_SIZE = 30


# The review file of the first publication (plan 7.3, F5's gate): 30 hypotheses of the epoch, drawn
# at random, each with its tribunal signals, links and questions, to judge useful / banal / wrong /
# dangerous.
def write_review(repository: KnowledgeRepository, run_id: int) -> Path:
    rows = repository._connection.execute(
        """
        SELECT item_id, kind, body, attributes FROM knowledge_items
        WHERE run_id = %s AND kind <> 'question' ORDER BY item_id
        """,
        (run_id,),
    ).fetchall()
    chosen = random.Random(run_id).sample(list(rows), min(REVIEW_SIZE, len(rows)))
    lines = [
        f"# L7: {len(chosen)} ipoteze ale rularii {run_id} de judecat inainte de prima publicare",
        "",
        "Pentru fiecare: `utila` / `banala` / `gresita` / `periculoasa` dupa `Judecata:`.",
        f"Publicarea: `python -m scripts.knowledge_level_five --publish {run_id}`.",
        "",
    ]
    for index, (item_id, kind, body, attributes) in enumerate(chosen, 1):
        attributes = attributes or {}
        lines += [
            f"## {index}. {body}",
            "",
            f"- Felul: {kind}; tribunalul: {attributes.get('tribunal')}; strategia: "
            f"{attributes.get('strategy')}; Elo {attributes.get('elo')} dupa "
            f"{attributes.get('matches', 0)} meciuri; item {item_id}"
            + ("; alaturare de folosiri stiute" if attributes.get("juxtaposed") else ""),
            f"- Produse: {', '.join(attributes.get('product_names') or [])}; afectiuni: "
            f"{', '.join(attributes.get('condition_names') or []) or '-'}"
            + (f"; populatia: {attributes['population']}" if attributes.get("population") else ""),
        ]
        for flag in attributes.get("safety_flag") or []:
            lines.append(f"- Atentionare L2 ({flag.get('product')}): {flag.get('text')}")
        lines.append("- Verigile:")
        for link, anchored in zip(
            attributes.get("links") or [], attributes.get("anchored") or [], strict=False
        ):
            tag = "FAPT L3" if anchored else "NOUA"
            lines.append(
                f"  - {link.get('subject')} | {link.get('relation')} | {link.get('object')} ({tag})"
            )
        lines += ["", "Judecata: ", ""]
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = REVIEW_DIR / f"run-{run_id}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# Publication needs every item embedded; an item the CPU embedder could not embed when it was
# written (Ollama down) or a member carried from a run before the loop embedded (run 69) gets its
# vector here. Returns how many are still without one.
def _fill_vectors(repository: KnowledgeRepository, run_id: int, embedder: Any | None) -> int:
    rows = repository._connection.execute(
        "SELECT item_id, body FROM knowledge_items "
        "WHERE run_id = %s AND embedding IS NULL AND vector_item_id IS NULL ORDER BY item_id",
        (run_id,),
    ).fetchall()
    left = 0
    for start in range(0, len(rows), FILL_BATCH):
        batch = rows[start : start + FILL_BATCH]
        vectors = vectors_of(embedder, [str(body) for _, body in batch])
        stored = [
            (int(item_id), vector)
            for (item_id, _), vector in zip(batch, vectors, strict=True)
            if vector.size
        ]
        left += len(batch) - len(stored)
        if stored:
            repository.store_embeddings(stored)
    if rows:
        logger.info(
            "knowledge_l5_vectors_filled run=%s filled=%s left=%s", run_id, len(rows) - left, left
        )
    return left


# The admin's first publication of level 7 after the review (plan 7.3); later epochs publish
# themselves.
def publish_run(run_id: int) -> None:
    settings = Settings.from_env(dotenv=True)
    configure_settings(settings)
    repository = KnowledgeRepository(settings.database_url)
    try:
        row = repository._connection.execute(
            "SELECT language, level, status, counters ? 'sample', "
            "counters->>'embedding_model' FROM knowledge_runs WHERE run_id = %s",
            (run_id,),
        ).fetchone()
        if row is None or int(row[1]) != LEVEL or row[2] != "ready" or row[3]:
            raise SystemExit(f"KNOWLEDGE_RUN_NOT_PUBLISHABLE: run {run_id} is no ready L7 epoch")
        # Publishing deletes every other ready epoch of the language (_delete_superseded), so an
        # older epoch would take with it the newer ones that closed while it waited for review.
        newer = repository._connection.execute(
            "SELECT max(run_id) FROM knowledge_runs WHERE language = %s AND level = %s "
            "AND status = 'ready' AND NOT counters ? 'sample' AND run_id > %s",
            (row[0], LEVEL, run_id),
        ).fetchone()
        if newer is not None and newer[0] is not None:
            raise SystemExit(
                f"KNOWLEDGE_RUN_SUPERSEDED: run {run_id} has a newer ready L7 epoch, run "
                f"{newer[0]}; publish that one (its review: {REVIEW_DIR / f'run-{newer[0]}.md'})"
            )
        if row[4]:
            _fill_vectors(repository, run_id, _embedder(str(row[4])))
        repository.publish(run_id, str(row[0]), LEVEL)
        print(f"published L7 run {run_id} ({row[0]})")
    finally:
        repository.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Level 7: publish a reviewed epoch.")
    parser.add_argument("--publish", type=int, required=True, help="the run id to publish")
    arguments = parser.parse_args(argv)
    publish_run(arguments.publish)
    return 0


class QuestionVectors:
    """The new questions' vectors, computed on the CPU embedder in one background thread while the
    flow goes on (plan 2026-12-12, P1: they held the GPU idle 41 s of a 245 s iteration), and stored
    by the loop's thread, which owns the database connection."""

    def __init__(self, embedder: Any | None) -> None:
        self._embedder = embedder
        self._pool = ThreadPoolExecutor(1) if embedder is not None else None
        self._pending: list[tuple[Future[tuple[list[np.ndarray], float]], list[Any]]] = []

    def submit(self, hypothesis_id: int, rows: Sequence[tuple[int, int, str]]) -> None:
        """`rows` are (question item id, position in the hypothesis' questions, text)."""
        if self._pool is None or not rows:
            return
        texts = [text for _, _, text in rows]

        def embed() -> tuple[list[np.ndarray], float]:
            started = time.monotonic()
            return vectors_of(self._embedder, texts), time.monotonic() - started

        self._pending.append((self._pool.submit(embed), [hypothesis_id, list(rows)]))

    def drain(self, repository: KnowledgeRepository, block: bool) -> float:
        """Stores the finished vectors (all of them when `block`); returns their embedding seconds."""
        seconds = 0.0
        kept: list[tuple[Future[tuple[list[np.ndarray], float]], list[Any]]] = []
        for future, (hypothesis_id, rows) in self._pending:
            if not block and not future.done():
                kept.append((future, [hypothesis_id, rows]))
                continue
            try:
                vectors, spent = future.result()
            except Exception:
                logger.warning("knowledge_l5_question_vectors_failed", exc_info=True)
                continue
            seconds += spent
            stored = [
                (question_id, vector)
                for (question_id, _, _), vector in zip(rows, vectors, strict=True)
                if vector.size
            ]
            repository.store_embeddings(stored)
        self._pending = kept
        return seconds

    def shutdown(self) -> None:
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)


@dataclass
class LoopState:
    """What the loop keeps across its epochs (plan 5.5-5.6, 2026-12-12): every hypothesis since the
    last reset (the archive; `working` marks the working population), their statement vectors for
    the dedup, their product-condition pairs (the bandit's reward), the bandit, the times of the
    new hypotheses (saturation) and the statement embedder (dedup; None when unavailable)."""

    members: list[l5_population.Member]
    bandit: l5_population.Bandit
    new_times: list[float]
    started: float
    embedder: Any | None
    started_utc: str
    questions: QuestionVectors
    dedup: l5_population.DedupIndex = field(default_factory=l5_population.DedupIndex)
    pairs: set[tuple[str, str]] = field(default_factory=set)
    # The hypotheses of each product and condition since the last reset (D4): the seed drawing
    # favours the rare products, and the counters show the coverage.
    product_counts: Counter[str] = field(default_factory=Counter)
    condition_counts: Counter[str] = field(default_factory=Counter)
    epochs: int = 0
    last_run_id: int | None = None
    saturation_notified: bool = False

    def add(self, member: l5_population.Member) -> None:
        self.members.append(member)
        self.dedup.add(member)
        self.pairs.update((p, c) for p in member.products for c in member.conditions)
        self.product_counts.update(set(member.products))
        self.condition_counts.update(set(member.conditions))


# The host Ollama's question model on the CPU (the chat's), so the dedup never competes with
# vLLM for the GPU; None when Ollama does not answer, and the loop runs without dedup.
def _embedder(model_name: str) -> Any | None:
    try:
        embedder = cached_query_model(model_name)
        list(embedder.query_embed(["proba"]))
        return embedder
    except (ApplicationError, ValueError):
        logger.warning("knowledge_l5_dedup_unavailable model=%s", model_name)
        return None


# The statements' vectors in one request to the CPU embedder (empty vectors when it is missing or
# fails: the dedup then lets those through).
def vectors_of(embedder: Any | None, texts: Sequence[str]) -> list[np.ndarray]:
    empty = [np.zeros(0, dtype=np.float32) for _ in texts]
    if embedder is None or not texts:
        return empty
    try:
        found = [_vector(vector) for vector in embedder.query_embed(list(texts))]
    except (ApplicationError, ValueError):
        return empty
    return found if len(found) == len(texts) else empty


def add_seconds(counters: dict[str, Any], phase: str, seconds: float) -> None:
    """P0: the seconds spent per phase, in the run's counters. The model's phases (dream, structure,
    judge) add up their requests, which run in parallel; the others are the loop's own time."""
    spent = dict(counters.get("phase_seconds") or {})
    spent[phase] = round(float(spent.get(phase, 0.0)) + seconds, 1)
    counters["phase_seconds"] = spent


def sources(inputs: Inputs, fact_ids: Sequence[int]) -> list[Fragment]:
    shas: list[str] = []
    for fact_id in fact_ids:
        for passage in inputs.passages.get(fact_id, ()):
            if passage.fragment and passage.fragment not in shas:
                shas.append(passage.fragment)
    found = [inputs.fragments_by_sha[sha] for sha in shas if sha in inputs.fragments_by_sha]
    return found


# The sources of a hypothesis' questions (plan 2026-12-15, D5): the fragments of its D1 windows,
# the passages about the new statement, so the signal H leads to them; without windows, the
# fragments of its cited facts (the link already known). No fragment: the questions are not
# written. Returns the fragments and where they come from ("windows", "facts" or "none").
def question_sources(
    inputs: Inputs, windows: Sequence[l5.Window], fact_ids: Sequence[int]
) -> tuple[list[Fragment], str]:
    shas = list(dict.fromkeys(w.fragment for w in windows))
    found = [inputs.fragments_by_sha[sha] for sha in shas if sha in inputs.fragments_by_sha]
    if found:
        return found, "windows"
    found = sources(inputs, fact_ids)
    return found, "facts" if found else "none"


if __name__ == "__main__":
    raise SystemExit(main())
