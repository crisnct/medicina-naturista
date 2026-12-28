"""The learned link prediction of the links (plan 2026-11-27 6.6, E15): KGE ranks the hypotheses.

A knowledge-graph embedding (ComplEx with N3, scripts/kge_worker.py in `.venv-kge`) is trained on
the validated facts' graph of the run, plus the index co-mentions as `co_mentioned` edges; every
product x condition pair gets a score, the mean over three seeds of ComplEx(p, helps, c) +
ComplEx(c, helps^-1, p). It replaces Adamic-Adar as the ranking of the scope `all` and of the
connections (decided 2026-12-07): on the hidden sources of facts run 52 it found 64 pairs at 200 on
validation against 45, on the test 17 against 16 on the books and 21 against 16 on the shared
pairs, and 19 of the 30 best discoveries were useful against 12 (B.22).

This module builds the triples, runs the worker, reads its scores (cached by the hash of the
triples and the method, so a run on the same facts does not train again) and explains a pair by
its neighbours: the products closest to it in the KGE space that the sources say help with the
condition. The GPU memory is the caller's (knowledge_links_build): the host agent stops the GPU's
llama-server, and when that is not enough the admin is asked. There is no CPU variant and no fallback to
Adamic-Adar: without the environment or with a failed worker the run stops with
KNOWLEDGE_KGE_UNAVAILABLE.
"""

from __future__ import annotations

import functools
import hashlib
import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from collections import deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from backend.ai.knowledge_consolidation import body_pattern
from backend.ai.knowledge_lbd import Graph, LbdEdge, Pair, harmful
from backend.ai.knowledge_relations import POSITIVE_RELATIONS

logger = logging.getLogger("naturist.knowledge")

PROJECT_ROOT = Path(__file__).resolve().parents[3]
WORKER = PROJECT_ROOT / "src" / "scripts" / "kge_worker.py"
INTERPRETER = (
    PROJECT_ROOT / ".venv-kge" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
)
CACHE_DIR = PROJECT_ROOT / "var" / "kge"
# The newest trainings kept in the cache (one per facts' graph a run read).
CACHE_KEEP = 3
# Bump it whenever a change alters the scores: in scripts/kge_worker.py (its constants included),
# the triples or the explanation (plan 2026-12-15, C1). Comments and refactors need none.
# 2: the graph of consolidation 7, with its `form_of` edges and without the warnings.
# 3: an edge with claims against it stays unless they weigh as much as those for it (plan N3).
# 4: the harmful properties are left out of the triples (plan 2026-12-15, P21).
# 5: the co-mentions find inflected names and read the section path (plan 2026-12-15, P22).
# 6: a condition's move of a process is `raises` or `lowers` (plan 2026-12-15, D8).
# 7: the graph holds the substances' model edges, product contains constituent and constituent
#    property activity (plan 2026-12-18).
# 8: every activity a substance was given makes a property edge, whether one answer or both named
#    it, and a model edge weighs by its answers against the one request the substances now make.
# 9: batches of 16384 triples and the 1-vs-all scores in bfloat16 (2026-12-20).
KGE_VERSION = 9
HELPS = "helps"
CO_MENTIONED = "co_mentioned"
# What one training needs on the GPU: with batches of 16384 the 1-vs-all scores dominate. A
# synthetic step on 23,400 nodes (2026-12-20) peaked at 5.25 GB allocated (bfloat16), the CUDA
# context takes ~0.5 GB more; the rest is a margin for the triples and a larger graph.
VRAM_NEEDED_GB = 7.0
# The pairs at the top of the KGE ranking that count as a KGE convergence (6.3, point 6).
CONVERGENCE_TOP = 200
# The explanation of a pair: its closest neighbours that help with the condition, and the terms
# (properties, constituents) shown that each shares with the product.
NEIGHBOURS = 4
SHARED_SHOWN = 4
# The worker's last lines kept for the error message.
STDERR_LINES = 20


class KgeUnavailable(RuntimeError):
    """The environment is missing or the worker failed: the links run stops (no fallback)."""

    def __init__(self, detail: str) -> None:
        super().__init__(f"KNOWLEDGE_KGE_UNAVAILABLE: {detail}")


# The method's hash, part of the links' prompt hash: a new KGE_VERSION or constant makes the
# published links outdated.
@functools.cache
def method_sha256() -> str:
    constants = [KGE_VERSION, HELPS, CO_MENTIONED, CONVERGENCE_TOP, NEIGHBOURS, SHARED_SHOWN]
    return hashlib.sha256(json.dumps(constants).encode()).hexdigest()


def _clean(label: str) -> str:
    return label.replace("\t", " ").replace("\n", " ").replace("\r", " ")


# The training's triples: the graph's edges, the positive relations merged into `helps` and every
# other relation by itself (plan 2026-12-14, 4.6), the `form_of` edges, and the index co-mentions
# (pairs named together in a window, which the facts may not have read).
def triples(edges: Iterable[LbdEdge], mentioned: Iterable[Pair]) -> list[tuple[str, str, str]]:
    found = {
        (
            _clean(edge.src),
            HELPS if edge.relation in POSITIVE_RELATIONS else _clean(edge.relation),
            _clean(edge.dst),
        )
        for edge in edges
        # A harmful property teaches the space that two products are alike (plan 2026-12-15, P21).
        if not harmful(edge.src) and not harmful(edge.dst)
    }
    found |= {
        (_clean(product), CO_MENTIONED, _clean(condition)) for product, condition in mentioned
    }
    return sorted(found)


@dataclass(frozen=True)
class KgeInput:
    """What the worker reads: the triples and the graph's products and conditions, in its order."""

    triples: tuple[tuple[str, str, str], ...]
    products: tuple[str, ...]
    conditions: tuple[str, ...]

    def files(self) -> dict[str, str]:
        return {
            "triples.tsv": "\n".join("\t".join(row) for row in self.triples),
            "products.txt": "\n".join(_clean(key) for key in self.products),
            "conditions.txt": "\n".join(_clean(key) for key in self.conditions),
        }

    def key(self) -> str:
        digest = hashlib.sha256()
        digest.update(method_sha256().encode())
        for name, text in sorted(self.files().items()):
            digest.update(name.encode())
            digest.update(hashlib.sha256(text.encode("utf-8")).digest())
        return digest.hexdigest()


def kge_input(graph: Graph, mentioned: Iterable[Pair]) -> KgeInput:
    return KgeInput(
        tuple(triples((*graph.edges, *graph.forms), mentioned)),
        tuple(graph.products.keys),
        tuple(graph.conditions.keys),
    )


@dataclass(frozen=True)
class KgeScores:
    """The worker's output: products x conditions scores (-inf where a node had no triple) and each
    seed's unit product vectors (seeds x products x width), with what the training reported, and the
    axes of the scores (the product and condition keys; empty in a cache written before 2026-12-16)."""

    scores: np.ndarray
    vectors: np.ndarray
    report: Mapping[str, Any]
    cached: bool
    products: tuple[str, ...] = ()
    conditions: tuple[str, ...] = ()

    # The cosine of every pair of products, averaged over the seeds.
    def product_cosine(self) -> np.ndarray:
        total = np.zeros((self.vectors.shape[1], self.vectors.shape[1]), dtype=np.float64)
        for seed in self.vectors:
            total += seed.astype(np.float64) @ seed.astype(np.float64).T
        return total / max(1, self.vectors.shape[0])


def environment_problem() -> str | None:
    """Why the worker cannot start, or None."""
    if not INTERPRETER.is_file():
        return f"the .venv-kge interpreter is missing ({INTERPRETER}); install requirements-kge.txt"
    if not WORKER.is_file():
        return f"the worker is missing ({WORKER})"
    return None


# The axes files of a training, kept with its scores so a reader maps the keys without rebuilding
# the graph (plan 2026-12-15, P24).
AXES = ("products.txt", "conditions.txt")


def _axis(folder: Path, name: str) -> tuple[str, ...]:
    path = folder / name
    if not path.is_file():
        return ()
    return tuple(line for line in path.read_text(encoding="utf-8").split("\n") if line)


def cached(key: str, cache_dir: Path = CACHE_DIR) -> KgeScores | None:
    folder = cache_dir / key
    try:
        report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
        return KgeScores(
            np.load(folder / "scores.npy"),
            np.load(folder / "products.npy"),
            report,
            True,
            _axis(folder, AXES[0]),
            _axis(folder, AXES[1]),
        )
    except (OSError, ValueError):
        return None


# The newest trainings beside `keep`, never the `pinned` ones (the published links' training,
# which the dreams read).
def _prune(cache_dir: Path, keep: str, pinned: Iterable[str] = ()) -> None:
    held = {keep, *pinned}
    entries = [path for path in cache_dir.iterdir() if path.is_dir() and path.name not in held]
    entries.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    kept = sum(1 for name in held if (cache_dir / name).is_dir())
    for path in entries[max(0, CACHE_KEEP - kept) :]:
        shutil.rmtree(path, ignore_errors=True)


def train(
    data: KgeInput,
    on_progress: Callable[[int, int], None],
    stopped: Callable[[], None],
    cache_dir: Path | None = CACHE_DIR,
    pinned: Iterable[str] = (),
) -> KgeScores:
    """The scores of `data`, from the cache or a new training. `on_progress(done, total)` sees each
    epoch (over every seed); `stopped()` raises to stop, and the worker is ended between epochs.
    `cache_dir` None trains in a temporary folder and keeps nothing (the hidden-sources
    evaluation); the `pinned` trainings are never pruned."""
    problem = environment_problem()
    if problem is not None:
        raise KgeUnavailable(problem)
    key = data.key()
    if cache_dir is not None:
        found = cached(key, cache_dir)
        if found is not None:
            logger.info("kge_cached key=%s", key[:12])
            return found
    with tempfile.TemporaryDirectory(prefix="kge-") as temporary:
        folder = Path(temporary)
        for name, text in data.files().items():
            (folder / name).write_text(text, encoding="utf-8")
        report = _run_worker(folder, on_progress, stopped)
        scores = np.load(folder / "scores.npy")
        vectors = np.load(folder / "products.npy")
        if cache_dir is not None:
            target = cache_dir / key
            target.mkdir(parents=True, exist_ok=True)
            for name in ("scores.npy", "products.npy", *AXES):
                shutil.copyfile(folder / name, target / name)
            (target / "report.json").write_text(json.dumps(report), encoding="utf-8")
            _prune(cache_dir, key, pinned)
    return KgeScores(scores, vectors, report, False, data.products, data.conditions)


def _run_worker(
    folder: Path, on_progress: Callable[[int, int], None], stopped: Callable[[], None]
) -> dict[str, Any]:
    command = [str(INTERPRETER), str(WORKER), str(folder)]
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        raise KgeUnavailable(f"the worker did not start ({type(exc).__name__})") from None
    errors: deque[str] = deque(maxlen=STDERR_LINES)
    reader = threading.Thread(
        target=lambda: errors.extend(line.rstrip() for line in process.stderr or ()),
        daemon=True,
    )
    reader.start()
    report: dict[str, Any] = {}
    total = 0
    try:
        for line in process.stdout or ():
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if message.get("start"):
                report["start"] = message
                total = int(message.get("seeds", 0)) * int(message.get("epochs", 0))
                logger.info("kge_training %s", json.dumps(message, sort_keys=True))
                on_progress(0, total)
            elif "epoch" in message and total:
                epochs = total // int(report["start"]["seeds"])
                on_progress((int(message["seed"]) - 1) * epochs + int(message["epoch"]), total)
            elif message.get("done"):
                report["done"] = message
            stopped()
    except BaseException:
        process.kill()
        process.wait()
        raise
    code = process.wait()
    reader.join(timeout=5)
    if code != 0 or "done" not in report:
        detail = next((line for line in reversed(errors) if line.startswith("KGE_")), "")
        detail = detail or (errors[-1] if errors else f"exit code {code}")
        logger.error("kge_worker_failed code=%s detail=%s", code, detail)
        raise KgeUnavailable(f"the worker failed: {detail}")
    logger.info("kge_trained %s", json.dumps(report["done"], sort_keys=True))
    return report


# --- The ranking and its explanation ------------------------------------------------------------


def ranks(scores: np.ndarray, candidates: np.ndarray) -> np.ndarray:
    """Each candidate's place in the KGE ranking of the candidates (1 the best; 0 elsewhere): by
    the score, then the fixed index order, as the ranking of the scope `all`."""
    flat = np.flatnonzero(candidates.ravel())
    order = flat[np.lexsort((flat, -scores.ravel()[flat]))]
    found = np.zeros(scores.size, dtype=np.int64)
    found[order] = np.arange(1, order.size + 1)
    return found.reshape(scores.shape)


@dataclass(frozen=True)
class Neighbour:
    """A product close to the pair's product in the KGE space that the sources say helps with the
    condition: its cosine, its positive edge and the terms it shares with the product."""

    product: str
    cosine: float
    edge: LbdEdge
    shared: tuple[str, ...]


def _terms(graph: Graph, product: str) -> set[str]:
    return {
        edge.dst
        for edge in graph.out.get(product, ())
        if body_pattern(edge.relation, edge.dst) and not harmful(edge.dst)
    }


def neighbours(
    graph: Graph,
    cosine: np.ndarray | None,
    product: str,
    condition: str,
    anchored: Callable[[LbdEdge], bool] = lambda edge: True,
) -> list[Neighbour]:
    """The NEIGHBOURS products closest to `product` (cosine averaged over the seeds) with an
    anchored positive edge to `condition`, closest first. Without the cosine (a links run
    ranked by Adamic-Adar trains no KGE) there are none."""
    row = graph.products.at.get(product)
    if row is None or cosine is None:
        return []
    own = _terms(graph, product)
    found: list[Neighbour] = []
    for edge in graph.into.get(condition, ()):
        other = graph.products.at.get(edge.src)
        if (
            other is None
            or other == row
            or edge.relation not in POSITIVE_RELATIONS
            or not anchored(edge)
        ):
            continue
        shared = tuple(sorted(own & _terms(graph, edge.src))[:SHARED_SHOWN])
        found.append(Neighbour(edge.src, float(cosine[row, other]), edge, shared))
    best: dict[str, Neighbour] = {}
    for item in sorted(found, key=lambda item: (-item.cosine, item.product, item.edge.fact_id)):
        best.setdefault(item.product, item)
    return list(best.values())[:NEIGHBOURS]


def neighbour_attributes(found: Sequence[Neighbour]) -> list[dict[str, Any]]:
    return [
        {
            "product": item.product,
            "cosine": round(item.cosine, 3),
            "edge": [item.edge.src, item.edge.relation, item.edge.dst, item.edge.fact_id],
            "shared": list(item.shared),
        }
        for item in found
    ]
