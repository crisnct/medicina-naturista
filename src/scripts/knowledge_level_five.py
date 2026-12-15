"""Level 7 of the multilevel knowledge: the dream loop (plans
aiPlans/2026-12-08-nivelul-l5-visare-si-tribunal.md, stages F2-F3, and
aiPlans/2026-12-12-imbunatatiri-l7-ipoteze-libere.md).

Started by scripts.build_knowledge --level 7, only on levels 3-6 that agree (the active level 6 built
on the active levels 3-5). It reads them, then runs a continuous flow over DREAM_PARALLEL slots:
seeds (a bandit arm, strategy x temperature, per slot, every strategy kept above
EXPLORATION_FLOOR; `mutate` and `crossover` from the placed population's best) are dreamt freely
with thinking (a plain chat call, no schema), structured by a second call that names catalog entries
from a closed list, and recorded with the tribunal's signals (knowledge_l5). Validation is relaxed
(D11): every usable structured hypothesis that is not a near duplicate of anything written since the
last reset is written, with the signals as attributes. Tournament matches (the two orders of a pair
in parallel) share the slots: every new hypothesis plays PLACEMENT_MATCHES before it can be cut
from the working population, and each batch of seeds adds TOURNAMENT_PAIRS for the placed ones. The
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
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from backend.ai import knowledge_kge as kge
from backend.ai import knowledge_l5 as l5
from backend.ai.embedding_model import cached_query_model
from backend.ai.knowledge_consolidation import body_pattern
from backend.ai.knowledge_facts import CatalogLinker
from backend.ai.knowledge_l4 import Sampling, sha256_text
from backend.ai.knowledge_l4_validation import Names, check_edges, in_sentence
from backend.ai.knowledge_lbd import Graph as LbdGraph
from backend.ai.knowledge_lbd import (
    LbdEdge,
    NamedWindow,
    build_graph,
    co_mentions,
    form_edges,
    known_pairs,
    lbd_edges,
    named_windows,
)
from backend.ai.knowledge_repository import Fragment, KnowledgeRepository, NewItem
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
from scripts.build_knowledge import VLLM_PARALLEL, BuildStopped, KnowledgeModel, StopSignal
from scripts.knowledge_level_four import product_warnings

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
DEFAULT_SAMPLE_ITERATIONS = 3
PROGRESS_SECONDS = 3.0
EMPTY = np.zeros(0, dtype=np.float32)


@dataclass
class Inputs:
    seed_inputs: l5.SeedInputs
    graph: l5.Graph
    resolver: l5.Resolver
    linker: CatalogLinker
    names: Names
    terms_of: dict[str, frozenset[str]]
    helpers_of: dict[str, frozenset[str]]
    rules_by_target: dict[str, list[dict[str, Any]]]
    l4_pairs: frozenset[tuple[str, str]]
    edges_by_line: dict[str, list[int]]
    passages: dict[int, list[Any]]
    fragments_by_sha: dict[str, Fragment]
    # T6: the KGE scores of the published level 6's training (its cache), None without it.
    kge: l5.KgeLookup | None
    # T3: the level-0 windows naming a catalog product and a condition, and per key the windows
    # that name it (built once, so a hypothesis' pairs are looked up without reading the corpus).
    windows: list[tuple[str, int, int, str]]
    windows_of: dict[str, set[int]]
    # C3: the published level-2 safety messages of every catalog product, by key.
    warnings_of: dict[str, list[tuple[str, str, str]]]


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
            e.src for e in found if e.relation in l5.POSITIVE and e.src.startswith("herb:")
        )
        for key, found in in_edges.items()
    }
    fact_body = {
        int(item_id): str(body)
        for item_id, body in connection.execute(
            "SELECT item_id, body FROM knowledge_items WHERE run_id = %s AND kind = 'fact'",
            (l1_run_id,),
        ).fetchall()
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
        fact_body=fact_body,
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
    graph = l5.Graph(seed_inputs, verdicts, names)
    resolver = l5.Resolver(linker, list(graph.by_node))
    known = [*rows, *warned]
    usable_graph = build_graph(
        [edge for edge in edges if edge.fact_id in usable],
        [edge for edge in warnings if edge.fact_id in usable],
        form_edges(rows),
    )
    # The corpus is linked once (P4): the KGE's co-mentions and T3's windows are the same windows.
    named = named_windows(fragments, linker)
    kge_lookup = _kge_lookup(repository, l1_run_id, known, usable_graph, named)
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
        fragments_by_sha=fragments_by_sha,
        kge=kge_lookup,
        windows=windows,
        windows_of=windows_of,
        warnings_of=product_warnings(settings),
    )


# The published level 6's KGE scores from its cache (knowledge_kge, keyed by the graph's triples),
# on the axes of the same validated graph; None when the cache does not hold them (T6 then votes
# with the level-6 items and the LBD paths only). Never trains.
def _kge_lookup(
    repository: KnowledgeRepository,
    l1_run_id: int,
    rows: Sequence[Any],
    graph: LbdGraph,
    windows: Sequence[NamedWindow],
) -> l5.KgeLookup | None:
    mentioned = co_mentions(windows)
    known = known_pairs(rows, repository.condition_facts(l1_run_id), mentioned)
    found = kge.cached(kge.kge_input(graph, known.mentioned).key())
    if found is None:
        logger.info("knowledge_l5_kge_unavailable l1_run=%s", l1_run_id)
        return None
    products, conditions = list(graph.products.keys), list(graph.conditions.keys)
    if found.scores.shape != (len(products), len(conditions)):
        return None
    return l5.KgeLookup(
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


def _pair_windows(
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
    )
    if inputs.kge is None:
        # T6 then votes with the level-6 items and the LBD paths only: the learning window's
        # counters say so (level 6 trained on another graph than the one read here).
        base["kge_unavailable"] = True
    model = KnowledgeModel(settings, choice)
    dreamer = DreamClient(settings, model.spec.model)
    embedder = _embedder(snapshot.model_name)
    state = LoopState(
        members=[],
        bandit=l5.Bandit.from_counters({}),
        new_times=[],
        started=time.time(),
        embedder=embedder,
        carry={},
        started_utc=datetime.now(UTC).isoformat(),
        questions=QuestionVectors(embedder),
    )
    previous = None if sample is not None else _previous_epoch(repository, language, base)
    if previous is not None:
        _load_population(repository, previous, state)
        # The bandit's rewards hold only under the same prompts and constants (the level's hash):
        # after a change it starts over, while the population carries on.
        if previous.prompt_sha == prompt_sha:
            state.bandit = l5.Bandit.from_counters(previous.counters.get("bandit") or {})
        else:
            logger.info("knowledge_l5_bandit_reset previous=%s", previous.run_id)
    epoch = _new_epoch(
        repository, inputs, language, choice, prompt_sha, base, state, sample, previous
    )
    rng = random.Random(20261208 + epoch.run_id)
    # A sample run (--sample N) or a run on part of the data (--size N, the popup's "Set de date"):
    # N batches; otherwise the loop runs until stopped.
    batches = sample if sample is not None else size
    flow = Flow(repository, model, dreamer, inputs, language, rng, state, epoch, stop)
    try:
        with model.serving(stop):
            flow.run(batches, lambda: _rotate(flow, choice, prompt_sha, base))
        _close_epoch(repository, language, flow.epoch, state)
    except BuildStopped:
        logger.info("knowledge_l5_stopped run=%s", flow.epoch.run_id)
        raise
    except Exception:
        # An unexpected failure (the model's server gone, the database) closes the epoch with what
        # it wrote, so it is not left running and the next start takes its population over.
        try:
            _close_epoch(repository, language, flow.epoch, state)
        except Exception:
            logger.warning("knowledge_l5_close_failed run=%s", flow.epoch.run_id, exc_info=True)
        raise
    finally:
        flow.shutdown()
        state.questions.shutdown()
        dreamer.close()
        model.close()
    return {"run_id": flow.epoch.run_id, "sample": sample, **flow.epoch.counters}


# An epoch's time is up: it closes (and publishes), and the next one carries the archive over.
def _rotate(flow: Flow, choice: str, prompt_sha: str, base: dict[str, Any]) -> None:
    _close_epoch(flow.repository, flow.language, flow.epoch, flow.state)
    flow.epoch = _new_epoch(
        flow.repository,
        flow.inputs,
        flow.language,
        choice,
        prompt_sha,
        base,
        flow.state,
        None,
        None,
    )


@dataclass
class Epoch:
    """One level-7 run (plan 7.1): its counters, the items it wrote (units_done, hypotheses and
    their questions, carried ones included) and when it started."""

    run_id: int
    number: int
    counters: dict[str, Any]
    units_done: int
    started: float
    sample: bool


@dataclass
class Carried:
    """What a hypothesis of the archive needs to be written again into the next epoch."""

    kind: str
    subject: str | None
    input_sha: str
    attributes: dict[str, Any]
    fact_ids: list[int]
    questions: list[tuple[str, np.ndarray]]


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
    return _PreviousRun(int(row[0]), counters, str(row[2]))


@dataclass
class _PreviousRun:
    run_id: int
    counters: dict[str, Any]
    prompt_sha: str


def _load_population(repository: KnowledgeRepository, previous: Any, state: LoopState) -> None:
    rows = repository._connection.execute(
        """
        SELECT item_id, kind, body, subject_key, input_sha256, attributes, embedding
        FROM knowledge_items WHERE run_id = %s ORDER BY item_id
        """,
        (previous.run_id,),
    ).fetchall()
    questions: dict[int, list[tuple[str, np.ndarray]]] = defaultdict(list)
    for _item_id, kind, body, _subject, _sha, attributes, embedding in rows:
        if kind == "question":
            parent = (attributes or {}).get("hypothesis_item_id")
            if isinstance(parent, int):
                questions[parent].append((str(body), _vector(embedding)))
    for item_id, kind, body, subject, sha, attributes, embedding in rows:
        if kind == "question":
            continue
        attributes = dict(attributes or {})
        member = l5.Member(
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
        )
        state.add(member)
        state.carry[member.item_id] = Carried(
            kind=str(kind),
            subject=subject,
            input_sha=str(sha),
            attributes=attributes,
            fact_ids=[int(f) for f in attributes.get("fact_ids") or []],
            questions=questions.get(int(item_id), []),
        )
    l5.prune_population(state.members)


def _new_epoch(
    repository: KnowledgeRepository,
    inputs: Inputs,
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
        "safety_concerns_new",
        "juxtaposed_new",
        "safety_flagged_new",
        "pruned",
    ):
        counters[key] = 0
    for key in (
        "rejected",
        "plausible_by_strategy",
        "new_by_strategy",
        "drawn_by_strategy",
        "tribunal_states",
        "written_by_kind",
        "phase_seconds",
    ):
        counters[key] = {}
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
    _carry(repository, inputs, language, epoch, state)
    return epoch


# Everything gathered since the last reset, taken over into the new epoch (plan 2026-12-12, H2:
# the publication lists all of it, ordered by Elo): written again with its Elo, matches, `seen`,
# sources, vectors and questions, each hypothesis with its questions in one transaction (P4).
def _carry(
    repository: KnowledgeRepository,
    inputs: Inputs,
    language: Language,
    epoch: Epoch,
    state: LoopState,
) -> None:
    if not state.members:
        return
    # A member written before the loop embedded its hypotheses (run 69) gets its vector now, so
    # the new run can be published and the dedup sees it.
    missing = [member for member in state.members if not member.vector.size]
    for member, vector in zip(
        missing, _vectors_of(state.embedder, [m.statement for m in missing]), strict=True
    ):
        member.vector = vector
        state.dedup.add(member)
    carry: dict[int, Carried] = {}
    for member in state.members:
        data = state.carry.get(member.item_id)
        if data is None:
            continue
        attributes = {
            **data.attributes,
            **_member_patch(member),
            "seen": member.seen,
            "carried_from": member.item_id,
        }
        with repository._connection.transaction():
            epoch.units_done += 1
            item_id = repository.write_derived(
                epoch.run_id,
                language,
                NewItem(data.kind, member.statement, data.subject, attributes, data.input_sha),
                data.fact_ids,
                {},
                _sources(inputs, data.fact_ids),
                epoch.units_done,
                epoch.counters,
            )
            if member.vector.size:
                repository.store_embeddings([(item_id, member.vector)])
            _write_questions(
                repository, inputs, language, epoch, item_id, data.fact_ids, data.questions
            )
        member.item_id = item_id
        carry[item_id] = Carried(**{**data.__dict__, "attributes": attributes})
        epoch.counters["carried"] = int(epoch.counters["carried"]) + 1
    state.carry = carry
    _population_counters(epoch.counters, state)
    repository.progress(epoch.run_id, epoch.units_done, epoch.counters)


def _member_patch(member: l5.Member) -> dict[str, Any]:
    return {
        "elo": round(member.elo, 1),
        "matches": member.matches,
        "children": member.children,
    }


def _population_counters(counters: dict[str, Any], state: LoopState) -> None:
    counters["population"] = sum(1 for m in state.members if m.working)
    counters["archive"] = len(state.members)
    counters["unplaced"] = sum(1 for m in state.members if m.working and not m.placed)
    elos = [m.elo for m in state.members if m.placed]
    if elos:
        counters["elo_range"] = [round(min(elos), 1), round(max(elos), 1)]
        counters["elo_distinct"] = len({round(e, 1) for e in elos})


# A hypothesis' questions (plan 8.1, signal H): items of the run with the hypothesis' sources, so
# the search reaches its fragments through them. Their vectors are those of the CPU embedder: the
# carried ones are stored here, the new ones come later from QuestionVectors (P1). Returns the
# question item ids, in the questions' order.
def _write_questions(
    repository: KnowledgeRepository,
    inputs: Inputs,
    language: Language,
    epoch: Epoch,
    hypothesis_id: int,
    fact_ids: Sequence[int],
    questions: Sequence[tuple[str, np.ndarray]],
) -> list[int | None]:
    fragments = _sources(inputs, fact_ids)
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
def _close_epoch(
    repository: KnowledgeRepository, language: Language, epoch: Epoch, state: LoopState
) -> None:
    started = time.monotonic()
    embedded = state.questions.drain(repository, state, block=True)
    _add_seconds(epoch.counters, "question_embedding", embedded)
    _add_seconds(epoch.counters, "question_embedding_wait", time.monotonic() - started)
    epoch.counters.pop("phase", None)
    epoch.counters["closed_utc"] = datetime.now(UTC).isoformat()
    epoch.counters["seconds"] = round(time.monotonic() - epoch.started, 1)
    _population_counters(epoch.counters, state)
    repository.finish_open_run(epoch.run_id, epoch.units_done, epoch.counters)
    if epoch.sample:
        return
    _fill_vectors(repository, epoch.run_id, state.embedder)
    new = int(epoch.counters.get("written") or 0)
    safety = int(epoch.counters.get("safety_concerns_new") or 0)
    if safety:
        repository.notify(
            "l5_safety_concern",
            {"language": language, "epoch": epoch.number, "count": safety},
            dedup_key=f"l5_safety_concern:{epoch.run_id}",
        )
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


def _notify_saturation(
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
        vectors = _vectors_of(embedder, [str(body) for _, body in batch])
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
            return _vectors_of(self._embedder, texts), time.monotonic() - started

        self._pending.append((self._pool.submit(embed), [hypothesis_id, list(rows)]))

    def drain(self, repository: KnowledgeRepository, state: LoopState, block: bool) -> float:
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
            carried = state.carry.get(hypothesis_id)
            if carried is not None:
                for (_, position, text), vector in zip(rows, vectors, strict=True):
                    if position < len(carried.questions):
                        carried.questions[position] = (text, vector)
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

    members: list[l5.Member]
    bandit: l5.Bandit
    new_times: list[float]
    started: float
    embedder: Any | None
    # Per member item id: what writes it again into the next epoch.
    carry: dict[int, Carried]
    started_utc: str
    questions: QuestionVectors
    dedup: l5.DedupIndex = field(default_factory=l5.DedupIndex)
    pairs: set[tuple[str, str]] = field(default_factory=set)
    epochs: int = 0
    last_run_id: int | None = None
    saturation_notified: bool = False

    def add(self, member: l5.Member) -> None:
        self.members.append(member)
        self.dedup.add(member)
        self.pairs.update((p, c) for p in member.products for c in member.conditions)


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
def _vectors_of(embedder: Any | None, texts: Sequence[str]) -> list[np.ndarray]:
    empty = [np.zeros(0, dtype=np.float32) for _ in texts]
    if embedder is None or not texts:
        return empty
    try:
        found = [_vector(vector) for vector in embedder.query_embed(list(texts))]
    except (ApplicationError, ValueError):
        return empty
    return found if len(found) == len(texts) else empty


def _add_seconds(counters: dict[str, Any], phase: str, seconds: float) -> None:
    """P0: the seconds spent per phase, in the run's counters. The model's phases (dream, structure,
    judge) add up their requests, which run in parallel; the others are the loop's own time."""
    spent = dict(counters.get("phase_seconds") or {})
    spent[phase] = round(float(spent.get(phase, 0.0)) + seconds, 1)
    counters["phase_seconds"] = spent


@dataclass
class SeedResult:
    seed: l5.Seed
    arm: l5.Arm
    from_population: bool
    batch: int
    facts: list[dict[str, Any]]
    dream: str
    structured: l5.Structured | None
    vector: np.ndarray
    seconds: dict[str, float]


@dataclass
class Match:
    """A pair of the tournament: its two orders run as two requests in parallel (P2)."""

    first: l5.Member
    second: l5.Member
    winners: list[str | None] = field(default_factory=lambda: [None, None])
    failed: bool = False


class Flow:
    """The loop's continuous flow (plan 2026-12-12, P2): DREAM_PARALLEL slots always busy with
    seeds (dream then structuring) and the tournament's requests, the tournament first. Results
    are recorded by this thread as they come: the tribunal, the dedup against the archive, the
    writing, the bandit and the matches' Elo. A batch of SEED_BATCH seeds is one iteration."""

    def __init__(
        self,
        repository: KnowledgeRepository,
        model: KnowledgeModel,
        dreamer: DreamClient,
        inputs: Inputs,
        language: Language,
        rng: random.Random,
        state: LoopState,
        epoch: Epoch,
        stop: StopSignal | None,
    ) -> None:
        self.repository = repository
        self.model = model
        self.dreamer = dreamer
        self.inputs = inputs
        self.language = language
        self.rng = rng
        self.state = state
        self.epoch = epoch
        self.stop = stop
        self.pool = ThreadPoolExecutor(DREAM_PARALLEL)
        self.inflight: dict[Future[Any], tuple[str, Any]] = {}
        self.seeds: deque[tuple[l5.Seed, l5.Arm, bool, int]] = deque()
        self.judges: deque[tuple[int, int]] = deque()
        self.matches: dict[int, Match] = {}
        self.busy: set[int] = set()
        self.batch_left: dict[int, int] = {}
        self.batches_drawn = 0
        self.match_ids = 0
        self.draining = False
        self.dream_system = l5.dream_prompt(language)
        self.structure_system = l5.structure_prompt(language)
        self.judge_system = l5.tournament_prompt(language)
        self.judge_schema = l5.tournament_schema()

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    def abandon(self) -> None:
        self.model.abandon()
        self.dreamer.abandon()

    def run(self, batches: int | None, rotate: Callable[[], None]) -> None:
        while True:
            # A stop, a pause (local report) or a yield (D5) closes the epoch at once: the
            # requests in flight are abandoned (not retried) and fail when the build stops the
            # model's server, so the loop ends in seconds; the process exits as stopped (130).
            if self.stop is not None and self.stop.requested():
                self.abandon()
                logger.info("knowledge_l5_flow_abandoned in_flight=%s", len(self.inflight))
                _close_epoch(self.repository, self.language, self.epoch, self.state)
                raise BuildStopped()
            epoch_over = (
                not self.epoch.sample and time.monotonic() - self.epoch.started >= l5.EPOCH_SECONDS
            )
            if epoch_over and not self.draining:
                # The epoch's last requests finish; the matches not started yet are dropped (the
                # members keep their match counts and play on in the next epoch).
                self.draining = True
                for match_id, _ in self.judges:
                    self._release(match_id)
                self.judges.clear()
                self.seeds.clear()
            may_draw = not self.draining and (batches is None or self.batches_drawn < batches)
            self._fill(may_draw)
            if not self.inflight:
                if self.draining:
                    rotate()
                    self.draining = False
                    self.batch_left.clear()
                    continue
                break
            done, _ = wait(
                list(self.inflight), timeout=STOP_POLL_SECONDS, return_when=FIRST_COMPLETED
            )
            for future in done:
                self._finished(future)
            embedded = self.state.questions.drain(self.repository, self.state, block=False)
            if embedded:
                # The background thread's own time on the CPU (P0), not a wait of the loop.
                _add_seconds(self.epoch.counters, "question_embedding", embedded)

    def _fill(self, may_draw: bool) -> None:
        future: Future[Any]
        while len(self.inflight) < DREAM_PARALLEL:
            if self.judges:
                match_id, order = self.judges.popleft()
                if match_id not in self.matches:
                    continue
                future = self.pool.submit(self._judge, self.matches[match_id], order)
                self.inflight[future] = ("judge", (match_id, order))
            elif self.seeds:
                item = self.seeds.popleft()
                future = self.pool.submit(self._produce, item)
                self.inflight[future] = ("seed", item)
            elif may_draw:
                self._draw_batch()
                if not self.seeds:
                    break
            else:
                break

    # --- the requests, in the pool's threads -------------------------------------------------

    def _produce(self, item: tuple[l5.Seed, l5.Arm, bool, int]) -> SeedResult:
        seed, arm, from_population, batch = item
        started = time.monotonic()
        facts = l5.numbered_facts(seed, self.inputs.edges_by_line)
        text = self.dreamer.dream(
            self.dream_system,
            l5.dream_user_message(seed, facts),
            l5.dream_sampling(arm.temperature),
        )
        dreamt = time.monotonic()
        seconds = {"dream": dreamt - started}
        if not text.strip():
            return SeedResult(seed, arm, from_population, batch, facts, text, None, EMPTY, seconds)
        choices = l5.catalog_choices(text, seed, self.inputs.linker, self.language)
        answer = self.model.complete(
            self.structure_system,
            l5.structure_user_message(text, facts, choices),
            l5.structure_schema(choices),
            l5.STRUCTURE_TOKENS,
            l5.validation_sampling(),
        )
        structured_at = time.monotonic()
        seconds["structure"] = structured_at - dreamt
        structured = l5.parse_structured(
            answer.content, facts, self.inputs.resolver, self.language, choices
        )
        vector = EMPTY
        if structured is not None and structured.structurable:
            # The statement's vector here, in the slot, so the dedup reads it at once.
            vector = _vectors_of(self.state.embedder, [structured.statement])[0]
            seconds["statement_embedding"] = time.monotonic() - structured_at
        return SeedResult(
            seed, arm, from_population, batch, facts, text, structured, vector, seconds
        )

    def _judge(self, match: Match, order: int) -> tuple[str, float]:
        started = time.monotonic()
        first, second = (match.first, match.second) if order == 0 else (match.second, match.first)
        answer = self.model.complete(
            self.judge_system,
            l5.tournament_message(first, second),
            self.judge_schema,
            l5.JUDGE_TOKENS,
            l5.validation_sampling(),
        )
        return str(_json(answer.content).get("winner") or "tie"), time.monotonic() - started

    # --- the results, in the loop's thread --------------------------------------------------

    def _finished(self, future: Future[Any]) -> None:
        kind, payload = self.inflight.pop(future)
        error = future.exception()
        if kind == "judge":
            match_id, order = payload
            match = self.matches.get(match_id)
            if match is None:
                return
            if error is not None:
                if self.stop is not None and self.stop.requested():
                    return
                raise error
            winner, seconds = future.result()
            _add_seconds(self.epoch.counters, "judge", seconds)
            match.winners[order] = winner
            if all(w is not None for w in match.winners):
                self._played(match_id, match)
            return
        if error is not None:
            if self.stop is not None and self.stop.requested():
                return
            raise error
        self._seed_done(future.result())

    def _played(self, match_id: int, match: Match) -> None:
        score = l5.tournament_score(str(match.winners[0]), str(match.winners[1]))
        first, second = match.first, match.second
        first.elo, second.elo = l5.elo_update(first.elo, second.elo, score)
        first.matches += 1
        second.matches += 1
        self.repository.update_item_attributes(
            {first.item_id: _member_patch(first), second.item_id: _member_patch(second)}
        )
        self.epoch.counters["tournament_matches"] = (
            int(self.epoch.counters["tournament_matches"]) + 1
        )
        self._release(match_id)
        self._schedule(unplaced_only=True)

    def _release(self, match_id: int) -> None:
        match = self.matches.pop(match_id, None)
        if match is not None:
            self.busy.discard(match.first.item_id)
            self.busy.discard(match.second.item_id)

    # New pairs of the members not playing now: the placement matches of the new members (H1), or
    # with a new batch the evolution of the placed ones (TOURNAMENT_PAIRS).
    def _schedule(self, unplaced_only: bool) -> None:
        if self.draining:
            return
        free = [m for m in self.state.members if m.working and m.item_id not in self.busy]
        limit = len(free) if unplaced_only else l5.TOURNAMENT_PAIRS
        for first, second in l5.tournament_pairs(free, self.rng, limit, unplaced_only):
            self.match_ids += 1
            self.matches[self.match_ids] = Match(first, second)
            self.busy.update({first.item_id, second.item_id})
            self.judges.extend([(self.match_ids, 0), (self.match_ids, 1)])

    def _draw_batch(self) -> None:
        self.batches_drawn += 1
        batch = self.batches_drawn
        drawn = _draw(self.inputs, self.state, self.rng, self.epoch.counters, batch)
        # _draw counted the parents' children; they are kept on the items for the next epoch.
        by_id = {m.item_id: m for m in self.state.members}
        self.repository.update_item_attributes(
            {
                parent: {"children": by_id[parent].children}
                for seed, _, _ in drawn
                for parent in seed.parents
                if parent in by_id
            }
        )
        self.seeds.extend(
            (seed, arm, from_population, batch) for seed, arm, from_population in drawn
        )
        self.batch_left[batch] = len(drawn)
        self._schedule(unplaced_only=False)

    def _seed_done(self, result: SeedResult) -> None:
        counters = self.epoch.counters
        for phase, seconds in result.seconds.items():
            _add_seconds(counters, phase, seconds)
        counters["seeds"] = int(counters["seeds"]) + 1
        started = time.monotonic()
        success = self._record(result)
        self.state.bandit.update(result.arm, success)
        counters["bandit"] = self.state.bandit.state
        _add_seconds(counters, "record", time.monotonic() - started)
        self._schedule(unplaced_only=True)
        left = self.batch_left.get(result.batch, 0) - 1
        self.batch_left[result.batch] = left
        if left <= 0:
            self.batch_left.pop(result.batch, None)
            self._iteration_done()

    def _iteration_done(self) -> None:
        counters = self.epoch.counters
        counters["iterations"] = int(counters["iterations"]) + 1
        counters["pruned"] = int(counters["pruned"]) + l5.prune_population(
            [m for m in self.state.members if m.item_id not in self.busy]
        )
        _population_counters(counters, self.state)
        counters["saturation"] = l5.saturation(
            self.state.new_times, self.state.started, time.time()
        )
        self.repository.progress(self.epoch.run_id, self.epoch.units_done, counters)
        _notify_saturation(self.repository, self.language, self.epoch, self.state)

    # Validation relaxed (D11): every structured hypothesis is written, with the tribunal's signals
    # as attributes; only an unusable structuring (no statement, no product, another language) and
    # a near duplicate of a hypothesis since the last reset are not. Returns the bandit's outcome.
    def _record(self, result: SeedResult) -> bool:
        counters = self.epoch.counters
        inputs = self.inputs
        structured, seed = result.structured, result.seed
        rejected: Counter[str] = Counter(counters.get("rejected") or {})
        try:
            if structured is None:
                rejected["no_structure"] += 1
                return False
            if not structured.structurable:
                for failure in structured.failures:
                    rejected[failure] += 1
                return False
        finally:
            counters["dropped"] = (
                int(counters["dropped"])
                + sum(rejected.values())
                - sum((counters.get("rejected") or {}).values())
            )
            counters["rejected"] = dict(rejected)
        cited = {f["number"]: f["fact_ids"] for f in result.facts}
        pairs = [
            (p, c)
            for p in structured.product_keys
            if p
            for c in structured.condition_keys
            if c and c.startswith("condition:")
        ]
        verdict = l5.tribunal(
            structured,
            inputs.graph,
            cited,
            inputs.seed_inputs,
            inputs.terms_of,
            inputs.helpers_of,
            inputs.rules_by_target,
            inputs.l4_pairs,
            inputs.kge,
            _pair_windows(inputs, pairs),
            inputs.names,
        )
        flags = l5.safety_flags(structured, inputs.warnings_of, inputs.names)
        _count(counters, "tribunal_states", verdict.state)
        if verdict.state == "plausible":
            _count(counters, "plausible_by_strategy", seed.strategy)
            if result.from_population:
                counters["population_plausible"] = int(counters["population_plausible"]) + 1
        products = tuple(k for k in structured.product_keys if k)
        twin = self.state.dedup.find(result.vector, products)
        if twin is not None:
            twin.seen += 1
            self.repository.update_item_attributes({twin.item_id: {"seen": twin.seen}})
            counters["duplicates_merged"] = int(counters["duplicates_merged"]) + 1
            return False
        # The bandit's reward (C5): a new plausible hypothesis whose product-condition pair is
        # neither a level-6 item nor one the archive already holds.
        new_pair = any(pair not in self.state.pairs for pair in verdict.pairs)
        success = verdict.state == "plausible" and not verdict.in_l4 and new_pair
        member = l5.Member(
            item_id=0,
            kind=structured.kind,
            statement=structured.statement,
            products=products,
            conditions=tuple(k for k in structured.condition_keys if k),
            verdict=verdict.state,
            strategy=seed.strategy,
            vector=result.vector,
            usable=structured.usable,
        )
        started = time.monotonic()
        self._write(result, structured, verdict, flags, member)
        _add_seconds(counters, "write", time.monotonic() - started)
        _count(counters, "new_by_strategy", seed.strategy)
        _count(counters, "written_by_kind", structured.kind)
        if verdict.juxtaposed:
            counters["juxtaposed_new"] = int(counters["juxtaposed_new"]) + 1
        if flags:
            counters["safety_flagged_new"] = int(counters["safety_flagged_new"]) + 1
        return success

    # A new hypothesis with its vector and its questions, in one transaction (P4); the questions'
    # vectors follow from the background embedder (P1).
    def _write(
        self,
        result: SeedResult,
        structured: l5.Structured,
        verdict: l5.Verdict,
        flags: list[dict[str, str]],
        member: l5.Member,
    ) -> None:
        epoch, inputs, repository = self.epoch, self.inputs, self.repository
        attributes, input_sha, subject, fact_ids = _item_parts(
            result.seed,
            structured,
            verdict,
            {
                "temperature": result.arm.temperature,
                "seen": 1,
                "safety_flag": flags,
                "dream": l5.uncited(result.dream).strip()[:MAX_DREAM_CHARS],
                **_member_patch(member),
            },
        )
        questions = [(q, EMPTY) for q in structured.questions if q.strip()]
        with repository._connection.transaction():
            epoch.units_done += 1
            item_id = repository.write_derived(
                epoch.run_id,
                self.language,
                NewItem(structured.kind, structured.statement, subject, attributes, input_sha),
                fact_ids,
                {},
                _sources(inputs, fact_ids),
                epoch.units_done,
                epoch.counters,
            )
            if member.vector.size:
                repository.store_embeddings([(item_id, member.vector)])
            question_ids = _write_questions(
                repository, inputs, self.language, epoch, item_id, fact_ids, questions
            )
        member.item_id = item_id
        self.state.add(member)
        self.state.carry[item_id] = Carried(
            kind=structured.kind,
            subject=subject,
            input_sha=input_sha,
            attributes=attributes,
            fact_ids=list(fact_ids),
            questions=questions,
        )
        self.state.questions.submit(
            item_id,
            [
                (question_id, position, text)
                for position, ((text, _), question_id) in enumerate(
                    zip(questions, question_ids, strict=True)
                )
                if question_id is not None
            ],
        )
        self.state.new_times.append(time.time())
        epoch.counters["written"] = int(epoch.counters.get("written", 0)) + 1
        if structured.kind == "safety_concern":
            epoch.counters["safety_concerns_new"] = (
                int(epoch.counters.get("safety_concerns_new", 0)) + 1
            )


def _count(counters: dict[str, Any], name: str, key: str) -> None:
    found = Counter(counters.get(name) or {})
    found[key] += 1
    counters[name] = dict(found)


def _draw(
    inputs: Inputs,
    state: LoopState,
    rng: random.Random,
    counters: dict[str, Any],
    iteration: int,
) -> list[tuple[l5.Seed, l5.Arm, bool]]:
    """The batch's seeds: one bandit arm per slot (strategy x temperature), after the seeds the
    exploration floor owes (C5); `mutate` and `crossover` take the placed population's best when
    it has them (plan 5.5), else the level-6 items. A strategy that gives no seed this batch is not
    drawn again in it."""
    chosen: list[tuple[l5.Seed, l5.Arm, bool]] = []
    excluded: set[str] = set()
    owed = deque(l5.floor_strategies(counters.get("drawn_by_strategy") or {}, l5.SEED_BATCH))
    attempts = 0
    while len(chosen) < l5.SEED_BATCH and attempts < l5.SEED_BATCH * 4:
        attempts += 1
        forced = None
        while owed and forced is None:
            strategy = owed.popleft()
            forced = strategy if strategy not in excluded else None
        candidates = [
            arm
            for arm in l5.arms()
            if arm.strategy not in excluded and (forced is None or arm.strategy == forced)
        ]
        if not candidates:
            break
        arm = state.bandit.draw(candidates, rng)
        seed: l5.Seed | None = None
        from_population = False
        if arm.strategy in ("mutate", "crossover"):
            seed = l5.population_seed(arm.strategy, state.members, inputs.seed_inputs, rng)
            from_population = seed is not None
        if seed is None:
            drawn = l5.draw_seeds(inputs.seed_inputs, rng, 1, {arm.strategy: 1})
            seed = drawn[0] if drawn else None
        if seed is None:
            excluded.add(arm.strategy)
            continue
        seed = replace(seed, seed_id=f"{arm.strategy}-{iteration}-{len(chosen) + 1}")
        chosen.append((seed, arm, from_population))
        # A parent counts its children as they are drawn, so one batch does not take it 24 times.
        for parent in seed.parents:
            for member in state.members:
                if member.item_id == parent:
                    member.children += 1
    for seed, _, _ in chosen:
        _count(counters, "drawn_by_strategy", seed.strategy)
    counters["population_seeds"] = int(counters["population_seeds"]) + sum(
        1 for _, _, from_population in chosen if from_population
    )
    return chosen


# What a new hypothesis is written with: its attributes (the tribunal's signals, recorded for the
# stricter validation to come, D11: none refused it), its input hash, subject and level-3 facts.
def _item_parts(
    seed: l5.Seed,
    structured: l5.Structured,
    verdict: l5.Verdict,
    extra: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str, str | None, list[int]]:
    fact_ids = sorted({fid for fid in verdict.anchoring.fact_ids if fid is not None})
    conditions = [k for k in structured.condition_keys if k]
    products = [k for k in structured.product_keys if k]
    subject = conditions[0] if conditions else (products[0] if products else None)
    attributes: dict[str, Any] = {
        "tribunal": verdict.state,
        "contradicted": verdict.contradicted,
        "rediscovered": verdict.rediscovered,
        "in_l4": verdict.in_l4,
        "kge_top": verdict.kge_top,
        "lbd": verdict.lbd,
        "juxtaposed": verdict.juxtaposed,
        "fact_ids": fact_ids,
        "usable": structured.usable,
        "product_names": list(structured.product_names),
        "condition_names": list(structured.condition_names),
        "new_links": structured.new_links,
        "strategy": seed.strategy,
        "seed": seed.seed_id,
        "parents": list(seed.parents),
        "products": products,
        "conditions": conditions,
        "population": structured.population,
        "form": structured.form,
        "links": list(structured.links),
        "anchored": list(verdict.anchoring.anchored),
        "questions": list(structured.questions),
        "votes": {"l2": verdict.votes.l2, "l3": verdict.votes.l3, "l4": verdict.votes.l4},
        "a_key": products[0] if products else None,
        "c_key": conditions[0] if conditions else None,
        # The catalog keys the chat filters a level by (knowledge_view: attributes.keys).
        "keys": [*products, *conditions],
        **(extra or {}),
    }
    input_sha = sha256_text(
        json.dumps(
            [structured.statement, attributes["links"], sorted(products), sorted(conditions)],
            ensure_ascii=False,
        )
    )
    return attributes, input_sha, subject, fact_ids


def _sources(inputs: Inputs, fact_ids: Sequence[int]) -> list[Fragment]:
    shas: list[str] = []
    for fact_id in fact_ids:
        for passage in inputs.passages.get(fact_id, ()):
            if passage.fragment and passage.fragment not in shas:
                shas.append(passage.fragment)
    found = [inputs.fragments_by_sha[sha] for sha in shas if sha in inputs.fragments_by_sha]
    return found


def _json(content: str) -> dict[str, Any]:
    try:
        parsed = json.loads(content)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


if __name__ == "__main__":
    raise SystemExit(main())
