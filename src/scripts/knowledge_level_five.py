"""Level 7 of the multilevel knowledge: the dream loop (plan
aiPlans/2026-12-08-nivelul-l5-visare-si-tribunal.md, stages F2-F3).

Started by scripts.build_knowledge --level 7. It reads the published levels L3-L6, then loops: each
iteration draws a batch of seeds (a bandit arm, strategy x temperature, per slot; `mutate` and
`crossover` from the population's best), the model dreams each one freely with thinking (a plain chat
call, no schema), a second call structures the dream, and the tribunal records its signals
(knowledge_l5). Validation is relaxed (D11): every usable structured hypothesis that is not a near
duplicate of the population is written, with the signals as attributes. Pairs of the population are
then judged for Elo. Stop is honoured between iterations. A --sample N run does N iterations;
without it the loop runs until stop. Publishing and epochs (F5) and the search signal (F6) come later.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

import httpx
import numpy as np

from backend.ai import knowledge_kge as kge
from backend.ai import knowledge_l5 as l5
from backend.ai.embedding_model import cached_query_model
from backend.ai.knowledge_consolidation import body_pattern
from backend.ai.knowledge_facts import CatalogLinker, split_windows
from backend.ai.knowledge_l4 import Sampling, sha256_text
from backend.ai.knowledge_l4_validation import Names, check_edges, in_sentence
from backend.ai.knowledge_lbd import Graph as LbdGraph
from backend.ai.knowledge_lbd import (
    LbdEdge,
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
from backend.core.learning import DREAMS_LEVEL, LINKS_LEVEL, THEMES_LEVEL
from scripts.build_knowledge import VLLM_PARALLEL, BuildStopped, KnowledgeModel, StopSignal

logger = logging.getLogger(__name__)

LEVEL = DREAMS_LEVEL
# Parallel requests: the server's --max-num-seqs, as for the other levels (a seed's dream and its
# structuring run one after the other in its thread, so the batch keeps the server full).
DREAM_PARALLEL = VLLM_PARALLEL
# The longest dream kept on a hypothesis.
MAX_DREAM_CHARS = 3000
# The statements embedded per request when an epoch's missing vectors are filled.
FILL_BATCH = 32
# How often a parallel step of the loop looks at the stop file while its requests run.
STOP_POLL_SECONDS = 1.0

T = TypeVar("T")
R = TypeVar("R")
DEFAULT_SAMPLE_ITERATIONS = 3
PROGRESS_SECONDS = 3.0


@dataclass
class Inputs:
    seed_inputs: l5.SeedInputs
    graph: l5.Graph
    resolver: l5.Resolver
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


def _vector(value: Any) -> np.ndarray:
    if value is None:
        return np.zeros(0, dtype=np.float32)
    array = value.to_numpy() if hasattr(value, "to_numpy") else value
    vector = np.asarray(array, dtype=np.float32)
    norm = float(np.linalg.norm(vector))
    return vector / norm if norm else vector


def read_inputs(
    repository: KnowledgeRepository,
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
    kge_lookup = _kge_lookup(repository, l1_run_id, known, usable_graph, fragments, linker)
    windows, windows_of = _window_index(fragments, linker)
    return Inputs(
        seed_inputs=seed_inputs,
        graph=graph,
        resolver=resolver,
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
    )


# The published level 6's KGE scores from its cache (knowledge_kge, keyed by the graph's triples),
# on the axes of the same validated graph; None when the cache does not hold them (T6 then votes
# with the level-6 items and the LBD paths only). Never trains.
def _kge_lookup(
    repository: KnowledgeRepository,
    l1_run_id: int,
    rows: Sequence[Any],
    graph: LbdGraph,
    fragments: Sequence[Fragment],
    linker: CatalogLinker,
) -> l5.KgeLookup | None:
    mentioned = co_mentions(named_windows(fragments, linker))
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
    fragments: Sequence[Fragment], linker: CatalogLinker
) -> tuple[list[tuple[str, int, int, str]], dict[str, set[int]]]:
    windows: list[tuple[str, int, int, str]] = []
    windows_of: dict[str, set[int]] = defaultdict(set)
    for fragment in fragments:
        for window in split_windows(fragment.text):
            part = fragment.text[window.start : window.end]
            keys = set(linker.terms_in(part))
            if not any(k.startswith("herb:") for k in keys) or not any(
                k.startswith("condition:") for k in keys
            ):
                continue
            index = len(windows)
            windows.append((fragment.text_sha256, window.start, window.end, part))
            for key in keys:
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


def build_level_five(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    sample: int | None,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    """The loop, in epochs (plan 7): an epoch is a level-7 run; it closes after EPOCH_HOURS, at a
    stop, a pause or a yield, and at the end of a sized run; the next one takes the population over.
    A sample run (--sample N) is one unpublished run of N iterations, without a population taken
    over."""
    choice = settings.knowledge_l7_model
    prompt_sha = l5.prompt_sha256(language)
    level_three = repository.active_run(language, THEMES_LEVEL)
    level_four = repository.active_run(language, LINKS_LEVEL)
    if level_three is None or level_four is None:
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: levels 1-4 of {language} must be published"
        )
    lower = [level_three.counters.get(name) for name in ("l1_run_id", "l2_run_id")]
    if not all(str(value).isdigit() for value in lower):
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: level 5 of {language} names no L3/L4 run"
        )
    l1_run_id, l2_run_id = (int(str(value)) for value in lower)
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
        language,
        l1_run_id,
        l2_run_id,
        level_three.run_id,
        level_four.run_id,
        snapshot.fragments,
    )
    model = KnowledgeModel(settings, choice)
    dreamer = DreamClient(settings, model.spec.model)
    state = LoopState(
        members=[],
        bandit=l5.Bandit.from_counters({}),
        new_times=[],
        started=time.time(),
        embedder=_embedder(snapshot.model_name),
        carry={},
        started_utc=datetime.now(UTC).isoformat(),
    )
    previous = None if sample is not None else _previous_epoch(repository, language, base)
    if previous is not None:
        _load_population(repository, previous, state)
        # The bandit's rewards hold only under the same prompts and constants (the level's hash):
        # after a change (e.g. the stricter dedup of 2026-12-09, which stopped counting mutate's
        # near copies as new) it starts over, while the population carries on.
        if previous.prompt_sha == prompt_sha:
            state.bandit = l5.Bandit.from_counters(previous.counters.get("bandit") or {})
        else:
            logger.info("knowledge_l5_bandit_reset previous=%s", previous.run_id)
    epoch = _new_epoch(
        repository, inputs, language, choice, prompt_sha, base, state, sample, previous
    )
    rng = random.Random(20261208 + epoch.run_id)
    # A sample run (--sample N) or a run on part of the data (--size N, the popup's "Set de date"):
    # N iterations; otherwise the loop runs until stopped.
    iterations = sample if sample is not None else size
    try:
        with model.serving(stop):
            iteration = 0
            while iterations is None or iteration < iterations:
                # A stop, a pause (local report) or a yield (D5) closes the epoch between
                # iterations; the process exits as stopped (130), so the agent resumes or requeues
                # the loop.
                if stop is not None and stop.requested():
                    _close_epoch(repository, language, epoch, state)
                    raise BuildStopped()
                if sample is None and time.monotonic() - epoch.started >= l5.EPOCH_SECONDS:
                    _close_epoch(repository, language, epoch, state)
                    epoch = _new_epoch(
                        repository, inputs, language, choice, prompt_sha, base, state, None, None
                    )
                _iteration(
                    repository,
                    model,
                    dreamer,
                    inputs,
                    language,
                    rng,
                    state,
                    epoch,
                    iteration,
                    stop,
                )
                iteration += 1
                epoch.counters["iterations"] = int(epoch.counters["iterations"]) + 1
                repository.progress(epoch.run_id, epoch.units_done, epoch.counters)
                _notify_saturation(repository, language, epoch, state)
        _close_epoch(repository, language, epoch, state)
    except BuildStopped:
        logger.info("knowledge_l5_stopped run=%s", epoch.run_id)
        raise
    except Exception:
        # An unexpected failure (the model's server gone, the database) closes the epoch with what
        # it wrote, so it is not left running and the next start takes its population over.
        try:
            _close_epoch(repository, language, epoch, state)
        except Exception:
            logger.warning("knowledge_l5_close_failed run=%s", epoch.run_id, exc_info=True)
        raise
    finally:
        dreamer.close()
        model.close()
    return {"run_id": epoch.run_id, "sample": sample, **epoch.counters}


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
    """What a population member needs to be written again into the next epoch."""

    kind: str
    subject: str | None
    input_sha: str
    attributes: dict[str, Any]
    fact_ids: list[int]
    questions: list[tuple[str, np.ndarray]]


# The newest finished, non-sample epoch of the language built on the same levels 3-6: its
# population is taken over (plan 7.2). After a republication of L3-L6 the population starts over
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
        )
        state.members.append(member)
        state.carry[member.item_id] = Carried(
            kind=str(kind),
            subject=subject,
            input_sha=str(sha),
            attributes=attributes,
            fact_ids=[int(f) for f in attributes.get("fact_ids") or []],
            questions=questions.get(int(item_id), []),
        )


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
    ):
        counters[key] = 0
    for key in (
        "rejected",
        "plausible_by_strategy",
        "new_by_strategy",
        "tribunal_states",
        "written_by_kind",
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


# The population taken over into the new epoch (plan 7.2): the best POPULATION_MAX by Elo, written
# again with their Elo, `seen`, sources, vectors and questions.
def _carry(
    repository: KnowledgeRepository,
    inputs: Inputs,
    language: Language,
    epoch: Epoch,
    state: LoopState,
) -> None:
    if not state.members:
        return
    state.members.sort(key=lambda m: -m.elo)
    del state.members[l5.POPULATION_MAX :]
    # A member written before the loop embedded its hypotheses (run 69) gets its vector now, so
    # the new run can be published and the dedup sees it.
    missing = [member for member in state.members if not member.vector.size]
    for member, vector in zip(
        missing, _vectors_of(state.embedder, [m.statement for m in missing]), strict=True
    ):
        member.vector = vector
    carry: dict[int, Carried] = {}
    for member in state.members:
        data = state.carry.get(member.item_id)
        if data is None:
            continue
        attributes = {
            **data.attributes,
            "elo": round(member.elo, 1),
            "seen": member.seen,
            "carried_from": member.item_id,
        }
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
        epoch.units_done = _write_questions(
            repository, inputs, language, epoch, item_id, data.fact_ids, data.questions
        )
        member.item_id = item_id
        carry[item_id] = Carried(**{**data.__dict__, "attributes": attributes})
        epoch.counters["carried"] = int(epoch.counters["carried"]) + 1
    state.carry = carry
    epoch.counters["population"] = len(state.members)
    repository.progress(epoch.run_id, epoch.units_done, epoch.counters)


# A hypothesis' questions (plan 8.1, signal H): items of the run with the hypothesis' sources, so
# the search reaches its fragments through them; their vectors are those of the CPU embedder.
def _write_questions(
    repository: KnowledgeRepository,
    inputs: Inputs,
    language: Language,
    epoch: Epoch,
    hypothesis_id: int,
    fact_ids: Sequence[int],
    questions: Sequence[tuple[str, np.ndarray]],
) -> int:
    fragments = _sources(inputs, fact_ids)
    stored: list[tuple[int, np.ndarray]] = []
    for text, vector in questions:
        if not text.strip():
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
        if vector.size:
            stored.append((question_id, vector))
    repository.store_embeddings(stored)
    return epoch.units_done


# Closes an epoch (plan 7.2-7.3): its unit total is what it wrote, and it is published when it
# wrote at least one new hypothesis and every item has a vector. The first publication of a
# language waits for the admin's review of 30 hypotheses (7.3; publish_run below); a sample run is
# never published.
def _close_epoch(
    repository: KnowledgeRepository, language: Language, epoch: Epoch, state: LoopState
) -> None:
    epoch.counters.pop("phase", None)
    epoch.counters["closed_utc"] = datetime.now(UTC).isoformat()
    epoch.counters["seconds"] = round(time.monotonic() - epoch.started, 1)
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
        f"# L5: {len(chosen)} ipoteze ale rularii {run_id} de judecat inainte de prima publicare",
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
            f"{attributes.get('strategy')}; item {item_id}",
            f"- Produse: {', '.join(attributes.get('product_names') or [])}; afectiuni: "
            f"{', '.join(attributes.get('condition_names') or []) or '-'}"
            + (f"; populatia: {attributes['population']}" if attributes.get("population") else ""),
            "- Verigile:",
        ]
        for link, anchored in zip(
            attributes.get("links") or [], attributes.get("anchored") or [], strict=False
        ):
            tag = "FAPT L1" if anchored else "NOUA"
            lines.append(
                f"  - {link.get('subject')} | {link.get('relation')} | {link.get('object')} ({tag})"
            )
        lines += ["", "Judecata: ", ""]
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = REVIEW_DIR / f"run-{run_id}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# The admin's first publication of level 7 after the review (plan 7.3); later epochs publish
# themselves.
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
            raise SystemExit(f"KNOWLEDGE_RUN_NOT_PUBLISHABLE: run {run_id} is no ready L5 epoch")
        if row[4]:
            _fill_vectors(repository, run_id, _embedder(str(row[4])))
        repository.publish(run_id, str(row[0]), LEVEL)
        print(f"published L5 run {run_id} ({row[0]})")
    finally:
        repository.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Level 5: publish a reviewed epoch.")
    parser.add_argument("--publish", type=int, required=True, help="the run id to publish")
    arguments = parser.parse_args(argv)
    publish_run(arguments.publish)
    return 0


@dataclass
class LoopState:
    """What the loop keeps between iterations (plan 5.5-5.6): the population, the bandit, the times
    of the new hypotheses (saturation) and the statement embedder (dedup; None when unavailable)."""

    members: list[l5.Member]
    bandit: l5.Bandit
    new_times: list[float]
    started: float
    embedder: Any | None
    # Per member item id: what writes it again into the next epoch.
    carry: dict[int, Carried]
    started_utc: str
    epochs: int = 0
    last_run_id: int | None = None
    saturation_notified: bool = False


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


def _draw(
    inputs: Inputs,
    state: LoopState,
    rng: random.Random,
    counters: dict[str, Any],
    iteration: int,
) -> list[tuple[l5.Seed, l5.Arm, bool]]:
    """The batch's seeds: one bandit arm per slot (strategy x temperature); `mutate` and
    `crossover` take the population's best when it has them (plan 5.5), else the level-6 items.
    A strategy that gives no seed this iteration is not drawn again in it."""
    chosen: list[tuple[l5.Seed, l5.Arm, bool]] = []
    excluded: set[str] = set()
    attempts = 0
    while len(chosen) < l5.SEED_BATCH and attempts < l5.SEED_BATCH * 4:
        attempts += 1
        candidates = [arm for arm in l5.arms() if arm.strategy not in excluded]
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
        seed = replace(seed, seed_id=f"{arm.strategy}-{iteration + 1}-{len(chosen) + 1}")
        chosen.append((seed, arm, from_population))
    counters["population_seeds"] = int(counters["population_seeds"]) + sum(
        1 for _, _, from_population in chosen if from_population
    )
    return chosen


def _iteration(
    repository: KnowledgeRepository,
    model: KnowledgeModel,
    dreamer: DreamClient,
    inputs: Inputs,
    language: Language,
    rng: random.Random,
    state: LoopState,
    epoch: Epoch,
    iteration: int,
    stop: StopSignal | None = None,
) -> None:
    counters = epoch.counters
    drawn = _draw(inputs, state, rng, counters, iteration)
    structure_system = l5.structure_prompt(language)
    dream_system = l5.dream_prompt(language)
    schema = l5.structure_schema()

    # Each seed's dream, kept on its hypothesis (plan 5.2: the admin sees where the idea started).
    dreams: dict[str, str] = {}

    def produce(
        item: tuple[l5.Seed, l5.Arm, bool],
    ) -> tuple[l5.Seed, l5.Arm, bool, list[dict[str, Any]], l5.Structured | None]:
        seed, arm, from_population = item
        facts = l5.numbered_facts(seed, inputs.edges_by_line)
        text = dreamer.dream(
            dream_system,
            l5.dream_user_message(seed, facts),
            l5.dream_sampling(arm.temperature),
        )
        dreams[seed.seed_id] = text
        if not text.strip():
            return seed, arm, from_population, facts, None
        answer = model.complete(
            structure_system,
            l5.structure_user_message(text, facts),
            schema,
            l5.STRUCTURE_TOKENS,
            l5.validation_sampling(),
        )
        structured = l5.parse_structured(answer.content, facts, inputs.resolver, language)
        return seed, arm, from_population, facts, structured

    def abandon() -> None:
        model.abandon()
        dreamer.abandon()

    # A stop keeps the seeds already dreamt and structured; the others are not counted.
    produced = _gather(produce, drawn, stop, abandon)
    counters["seeds"] = int(counters["seeds"]) + len(produced)

    # Validation relaxed (D11): every structured hypothesis is written, with the tribunal's signals
    # as attributes; only an unusable structuring (no statement, no product, another language) and a
    # near duplicate of a member are not written.
    rejected: Counter[str] = Counter(counters.get("rejected") or {})
    states: Counter[str] = Counter(counters.get("tribunal_states") or {})
    plausible_by: Counter[str] = Counter(counters.get("plausible_by_strategy") or {})
    new_by: Counter[str] = Counter(counters.get("new_by_strategy") or {})
    kinds: Counter[str] = Counter(counters.get("written_by_kind") or {})
    outcome_of: dict[str, bool] = {}
    seen_patches: dict[int, dict[str, Any]] = {}
    # The new members of this batch, before they have an item id (a duplicate within the batch
    # merges into the first), and what is written for them.
    pending: list[l5.Member] = []
    to_write: list[tuple[l5.Seed, l5.Arm, l5.Structured, l5.Verdict, l5.Member]] = []
    usable = [
        item[4].statement for item in produced if item[4] is not None and item[4].structurable
    ]
    vectors = dict(zip(usable, _vectors_of(state.embedder, usable), strict=True))
    for seed, arm, from_population, facts, structured in produced:
        outcome_of[seed.seed_id] = False
        if structured is None:
            rejected["no_structure"] += 1
            continue
        if not structured.structurable:
            for failure in structured.failures:
                rejected[failure] += 1
            continue
        cited = {f["number"]: f["fact_ids"] for f in facts}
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
        states[verdict.state] += 1
        if verdict.state == "plausible":
            plausible_by[seed.strategy] += 1
            if from_population:
                counters["population_plausible"] = int(counters["population_plausible"]) + 1
        vector = vectors.get(structured.statement, np.zeros(0, dtype=np.float32))
        twin = l5.duplicate_of(
            vector,
            [*state.members, *pending],
            tuple(k for k in structured.product_keys if k),
        )
        if twin is not None:
            twin.seen += 1
            if twin.item_id > 0:
                seen_patches[twin.item_id] = {"seen": twin.seen}
            counters["duplicates_merged"] = int(counters["duplicates_merged"]) + 1
            continue
        member = l5.Member(
            item_id=-(len(pending) + 1),
            kind=structured.kind,
            statement=structured.statement,
            products=tuple(k for k in structured.product_keys if k),
            conditions=tuple(k for k in structured.condition_keys if k),
            verdict=verdict.state,
            strategy=seed.strategy,
            vector=vector,
        )
        pending.append(member)
        to_write.append((seed, arm, structured, verdict, member))
        new_by[seed.strategy] += 1
        kinds[structured.kind] += 1
        # The bandit's reward (the admin's decision, 2026-12-09): a new hypothesis the tribunal
        # labels plausible whose product-condition pair is not already a level-6 item. Without the
        # level-6 condition (8 h of F7) it locked on `mutate` and `combo`, whose pairs L6 often
        # has, and starved `walk`, `gap` and `invert`, the newest ones.
        outcome_of[seed.seed_id] = verdict.state == "plausible" and not verdict.in_l4
    _write_new(repository, inputs, language, state, epoch, to_write, dreams)
    repository.update_item_attributes(seen_patches)
    counters["tribunal_states"] = dict(states)
    counters["written_by_kind"] = dict(kinds)

    for seed, arm, _ in drawn:
        if seed.seed_id in outcome_of:
            state.bandit.update(arm, outcome_of[seed.seed_id])
    if stop is None or not stop.requested():
        _tournament(repository, model, language, state, rng, counters, stop)
    if len(state.members) > l5.POPULATION_MAX:
        state.members.sort(key=lambda m: -m.elo)
        del state.members[l5.POPULATION_MAX :]
    counters["dropped"] = (
        int(counters["dropped"])
        + sum(rejected.values())
        - sum((counters.get("rejected") or {}).values())
    )
    counters["rejected"] = dict(rejected)
    counters["plausible_by_strategy"] = dict(plausible_by)
    counters["new_by_strategy"] = dict(new_by)
    counters["bandit"] = state.bandit.state
    counters["population"] = len(state.members)
    counters["saturation"] = l5.saturation(state.new_times, state.started, time.time())


# The batch's new hypotheses (D11: every usable one), each with its vector and its questions; the
# questions of the whole batch are embedded in one request to the CPU embedder.
def _write_new(
    repository: KnowledgeRepository,
    inputs: Inputs,
    language: Language,
    state: LoopState,
    epoch: Epoch,
    to_write: Sequence[tuple[l5.Seed, l5.Arm, l5.Structured, l5.Verdict, l5.Member]],
    dreams: dict[str, str],
) -> None:
    texts = [q for _, _, structured, _, _ in to_write for q in structured.questions if q.strip()]
    vectors = dict(zip(texts, _vectors_of(state.embedder, texts), strict=True))
    empty = np.zeros(0, dtype=np.float32)
    for seed, arm, structured, verdict, member in to_write:
        epoch.units_done += 1
        attributes, input_sha, subject, fact_ids = _item_parts(
            seed,
            structured,
            verdict,
            {
                "temperature": arm.temperature,
                "elo": l5.ELO_START,
                "seen": 1,
                "dream": l5.uncited(dreams.get(seed.seed_id, "")).strip()[:MAX_DREAM_CHARS],
            },
        )
        item_id = repository.write_derived(
            epoch.run_id,
            language,
            NewItem(structured.kind, structured.statement, subject, attributes, input_sha),
            fact_ids,
            {},
            _sources(inputs, fact_ids),
            epoch.units_done,
            epoch.counters,
        )
        if member.vector.size:
            repository.store_embeddings([(item_id, member.vector)])
        questions = [(q, vectors.get(q, empty)) for q in structured.questions if q.strip()]
        epoch.units_done = _write_questions(
            repository, inputs, language, epoch, item_id, fact_ids, questions
        )
        member.item_id = item_id
        state.members.append(member)
        state.carry[item_id] = Carried(
            kind=structured.kind,
            subject=subject,
            input_sha=input_sha,
            attributes=attributes,
            fact_ids=list(fact_ids),
            questions=questions,
        )
        state.new_times.append(time.time())
        epoch.counters["written"] = int(epoch.counters.get("written", 0)) + 1
        if structured.kind == "safety_concern":
            epoch.counters["safety_concerns_new"] = (
                int(epoch.counters.get("safety_concerns_new", 0)) + 1
            )


# The tournament (plan 5.5): pairs of close Elo judged at temperature 0 in both orders; two
# different verdicts are a draw. The Elo of every member it touched is written to its attributes.
# The function over the items, DREAM_PARALLEL at a time, the results in the items' order. A stop
# (the admin's, a pause for a local report, a yield) returns at once what has finished: the
# requests in flight are abandoned (not retried) and fail when the build stops the model's server,
# so the loop closes its epoch in seconds instead of after the whole batch (about 2.5 minutes).
def _gather(
    function: Callable[[T], R],
    items: Sequence[T],
    stop: StopSignal | None,
    abandon: Callable[[], None],
) -> list[R]:
    pool = ThreadPoolExecutor(DREAM_PARALLEL)
    futures = [pool.submit(function, item) for item in items]
    try:
        pending = set(futures)
        while pending:
            _, pending = wait(pending, timeout=STOP_POLL_SECONDS)
            if pending and stop is not None and stop.requested():
                abandon()
                logger.info("knowledge_l5_batch_abandoned in_flight=%s", len(pending))
                break
        return [future.result() for future in futures if future.done() and not future.cancelled()]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _tournament(
    repository: KnowledgeRepository,
    model: KnowledgeModel,
    language: Language,
    state: LoopState,
    rng: random.Random,
    counters: dict[str, Any],
    stop: StopSignal | None = None,
) -> None:
    pairs = l5.tournament_pairs(state.members, rng)
    if not pairs:
        return
    system = l5.tournament_prompt(language)
    schema = l5.tournament_schema()

    def match(pair: tuple[l5.Member, l5.Member]) -> tuple[l5.Member, l5.Member, float]:
        first, second = pair
        forward = model.complete(
            system,
            l5.tournament_message(first, second),
            schema,
            l5.JUDGE_TOKENS,
            l5.validation_sampling(),
        )
        backward = model.complete(
            system,
            l5.tournament_message(second, first),
            schema,
            l5.JUDGE_TOKENS,
            l5.validation_sampling(),
        )
        score = l5.tournament_score(
            str(_json(forward.content).get("winner") or "tie"),
            str(_json(backward.content).get("winner") or "tie"),
        )
        return first, second, score

    results = _gather(match, pairs, stop, model.abandon)
    patches: dict[int, dict[str, Any]] = {}
    for first, second, score in results:
        first.elo, second.elo = l5.elo_update(first.elo, second.elo, score)
        patches[first.item_id] = {"elo": round(first.elo, 1)}
        patches[second.item_id] = {"elo": round(second.elo, 1)}
    repository.update_item_attributes(patches)
    counters["tournament_matches"] = int(counters["tournament_matches"]) + len(results)
    if state.members:
        elos = [m.elo for m in state.members]
        counters["elo_range"] = [round(min(elos), 1), round(max(elos), 1)]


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
        "fact_ids": fact_ids,
        "usable": structured.usable,
        "product_names": list(structured.product_names),
        "condition_names": list(structured.condition_names),
        "new_links": structured.new_links,
        "strategy": seed.strategy,
        "seed": seed.seed_id,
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
