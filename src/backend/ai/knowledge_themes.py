"""Level 5 of the multilevel knowledge: the themes, groups of related level 4 dossiers (plan 5.3).

Pure functions. The condition dossiers of a language are grouped by the vectors of their names
with the HDBSCAN code of the free dossiers (knowledge_dossier_free.group_facts); the products the
dossiers list (a condition's products, the conditions of a product's dossier) only check the
grouping (modularity) and feed the keywords and the patterns. scikit-learn and scipy are imported
only when grouping, so the web app never needs them. A theme keeps its id across runs while its
members mostly stay (Jaccard on the member keys, best one-to-one match).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.ai.knowledge_dossier_free import group_facts

# The kind of dossier grouped into themes (no grouping of products or free dossiers passed the
# pilot's gates, 2026-12-01), and the kinds read for their links: a condition's products and the
# conditions of a product's dossier.
THEMED = "condition"
LINKED = ("condition", "herb")
# The share of the dossiers' sources the themes may leave out (the sources, not the dossiers: what a
# theme misses is a documented condition), the largest theme's share of the dossiers (a bigger one is
# grouped again), the stability and the silhouette a grouping must reach to be published (plan 5.3).
MAX_UNASSIGNED = 0.30
MAX_THEME_SHARE = 0.10
# 0.7, not 0.8, since 2026-12-13 (the user's decision): the same names gave 0.72 to 0.76, as their
# vectors differed slightly from run to run (they are cached since review D12), and no other
# grouping measured was more stable. Kept for the measure of D12 (the user, 2026-12-16).
MIN_STABILITY = 0.7
MIN_SILHOUETTE = 0.0
# The modularity on the graph of shared products: half of what the pilot of plan 2026-12-12 measured
# (0.0465), so themes whose conditions share no products are not published.
MIN_MODULARITY = 0.023
# The stability: the mean ARI of the grouping of STABILITY_SAMPLES subsamples of this share against
# the whole one (HDBSCAN on a PCA is deterministic, so seeds alone would always agree), on the
# dossiers both groupings put in a theme: the ARI takes the left-out ones for one more group
# (review D12). Ten samples, as three gave a noisy mean next to the gate.
STABILITY_SHARE = 0.9
STABILITY_SAMPLES = 10
# The graph the modularity is measured on: two dossiers of a grouping are linked by the Jaccard of
# their links when it reaches GRAPH_MIN_JACCARD, each keeping its GRAPH_NEIGHBORS strongest.
GRAPH_MIN_JACCARD = 0.10
GRAPH_NEIGHBORS = 20
# A theme keeps the id of the previous run's theme it matches best when they share this much.
MATCH_MIN_JACCARD = 0.5
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)


@dataclass(frozen=True)
class ThemeDossier:
    """A published level 4 dossier, as the themes use it."""

    item_id: int
    key: str
    grouping: str
    title: str
    body: str
    input_sha256: str
    # The keys of the dossiers of the other kind it lists, each with the cited items under it.
    links: Mapping[str, int] = field(default_factory=dict)
    terms: tuple[str, ...] = ()
    # Distinct documents of its sources, and whether one of its fragments is a chapter dedicated
    # to a condition (R1), for a condition's dossier to that condition.
    documents: int = 0
    dedicated: bool = False
    # Its sources (source_count): how much of the library it rests on; none means that the books
    # never name the condition.
    sources: int = 0


@dataclass(frozen=True)
class GroupingQuality:
    dossiers: int
    themes: int
    # Left out, those of the catch-all groups no new grouping placed (`dissolved`) included, and
    # the share of all the sources they hold.
    unassigned: int
    unassigned_sources: float
    dissolved: int
    # The catch-all groups grouped again.
    regrouped: int
    largest: int
    silhouette: float
    stability: float
    modularity: float | None
    # The standard deviation and the lowest of the stability's samples.
    stability_spread: float = 0.0
    stability_min: float = 1.0

    # A theme is never over MAX_THEME_SHARE (a bigger one is split or left out), so the share left
    # out is what keeps a grouping from leaving out too much.
    def gates(self) -> dict[str, bool]:
        return {
            "unassigned": self.unassigned_sources <= MAX_UNASSIGNED,
            "silhouette": self.silhouette > MIN_SILHOUETTE,
            "stability": self.stability >= MIN_STABILITY,
            "modularity": self.modularity is not None and self.modularity >= MIN_MODULARITY,
            "themes": self.themes > 1,
        }

    def counters(self) -> dict[str, Any]:
        return {
            "dossiers": self.dossiers,
            "themes": self.themes,
            "unassigned": self.unassigned,
            "unassigned_sources": round(self.unassigned_sources, 4),
            "dissolved": self.dissolved,
            "regrouped": self.regrouped,
            "largest": self.largest,
            "silhouette": round(self.silhouette, 4),
            "stability": round(self.stability, 4),
            "stability_spread": round(self.stability_spread, 4),
            "stability_min": round(self.stability_min, 4),
            "modularity": None if self.modularity is None else round(self.modularity, 4),
            "gates": self.gates(),
        }


@dataclass(frozen=True)
class Theme:
    """One theme: its grouping and id, its members (indices into the grouping's dossiers) closest
    to the centroid first, and the centroid of their normalized vectors."""

    grouping: str
    theme_id: str
    members: tuple[int, ...]
    centroid: np.ndarray


def _nodes(value: Any) -> Iterable[dict[str, Any]]:
    for node in value if isinstance(value, list) else []:
        if isinstance(node, dict):
            yield node


def _cited(node: Mapping[str, Any]) -> int:
    return sum(
        (1 if "fact" in child or "quote" in child else 0) + _cited(child)
        for child in _nodes(node.get("items"))
    )


def _data(body: str) -> dict[str, Any]:
    try:
        data = json.loads(body)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


# What a dossier's body lists: the products of a condition (its top and the products of its facts),
# the conditions of a product ("La ce e bun"), each with the cited items under it (at least 1), or
# for a product of the top the fragments that recommend it; a product's terms.
def read_dossier(grouping: str, body: str) -> tuple[dict[str, int], tuple[str, ...]]:
    data = _data(body)
    name = {"condition": "herb", "herb": "condition"}.get(grouping)
    links: dict[str, int] = {}
    terms: list[str] = []
    for section in _nodes(data.get("sections")):
        terms += [str(term) for term in section.get("terms") or [] if str(term).strip()]
        for item in _nodes(section.get("items")):
            if name is None or not item.get(name):
                continue
            key = f"{name}:{item[name]}"
            fragments = int(item.get("title_fragments") or 0) + int(item.get("text_fragments") or 0)
            links[key] = max(links.get(key, 0), fragments, _cited(item), 1)
    return links, tuple(dict.fromkeys(terms))


# A pair of a condition and a product seen from both dossiers keeps the larger weight, on both sides.
def symmetric_links(dossiers: Iterable[ThemeDossier]) -> dict[str, dict[str, int]]:
    links: dict[str, dict[str, int]] = {}
    for dossier in dossiers:
        for other, weight in dossier.links.items():
            for left, right in ((dossier.key, other), (other, dossier.key)):
                row = links.setdefault(left, {})
                row[right] = max(row.get(right, 0), weight)
    return links


def normalized(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(norms == 0, 1.0, norms)


def _labels(groups: Sequence[Sequence[int]], count: int) -> np.ndarray:
    labels = np.full(count, -1)
    for label, indices in enumerate(groups):
        labels[list(indices)] = label
    return labels


# Two dossiers of a grouping share links: their Jaccard, the weak and the surplus pairs dropped.
def link_graph(links: Sequence[Iterable[str]]) -> Any:
    from scipy import sparse

    rows = [set(row) for row in links]
    vocabulary = {key: index for index, key in enumerate(sorted(set().union(*rows)))}
    if not vocabulary:
        return sparse.csr_matrix((len(rows), len(rows)))
    incidence = sparse.csr_matrix(
        (
            np.ones(sum(len(row) for row in rows)),
            (
                [index for index, row in enumerate(rows) for _ in row],
                [vocabulary[key] for row in rows for key in row],
            ),
        ),
        shape=(len(rows), len(vocabulary)),
    )
    shared = (incidence @ incidence.T).toarray()
    sizes = np.asarray(incidence.sum(axis=1)).ravel()
    union = sizes[:, None] + sizes[None, :] - shared
    jaccard = np.divide(shared, union, out=np.zeros_like(shared), where=union > 0)
    np.fill_diagonal(jaccard, 0)
    jaccard[jaccard < GRAPH_MIN_JACCARD] = 0
    keep = np.zeros(jaccard.shape, dtype=bool)
    for index, row in enumerate(jaccard):
        best = np.argsort(-row, kind="stable")[:GRAPH_NEIGHBORS]
        keep[index, best[row[best] > 0]] = True
    return sparse.csr_matrix(np.where(keep | keep.T, jaccard, 0))


# Newman's modularity of the themes on the graph; the dossiers left out count in no theme.
def modularity(graph: Any, labels: np.ndarray) -> float | None:
    total = float(graph.sum())
    if total == 0:
        return None
    degree = np.asarray(graph.sum(axis=1)).ravel()
    score = 0.0
    for label in sorted(set(labels.tolist()) - {-1}):
        members = np.flatnonzero(labels == label)
        score += float(graph[members][:, members].sum()) / total
        score -= (float(degree[members].sum()) / total) ** 2
    return score


@dataclass(frozen=True)
class GroupingOptions:
    pca_dimensions: int
    min_cluster_size: int
    min_samples: int
    attach_cosine: float
    seed: int
    selection: str = "eom"

    def arguments(self) -> dict[str, Any]:
        return {
            "pca_dimensions": self.pca_dimensions,
            "min_cluster_size": self.min_cluster_size,
            "min_samples": self.min_samples,
            "attach_cosine": self.attach_cosine,
            "selection": self.selection,
        }


@dataclass(frozen=True)
class _Groups:
    """HDBSCAN's themes by size, the dossiers of the catch-all groups left out in the end and how
    many such groups were grouped again."""

    themes: tuple[tuple[int, ...], ...]
    dissolved: int
    regrouped: int


# A group over MAX_THEME_SHARE of the dossiers is a catch-all (in the pilot, alopecia beside
# frostbite, burnout and yellow fever): its members are grouped again on their own, with the same
# options (the PCA is fitted on them), until every part is under the limit. What the new grouping
# leaves out stays without a theme, and so does the whole group when it finds no parts.
def _themes(vectors: np.ndarray, options: GroupingOptions) -> _Groups:
    limit = MAX_THEME_SHARE * len(vectors)
    kept: list[tuple[int, ...]] = []
    dissolved = regrouped = 0
    waiting = list(group_facts(vectors, **options.arguments()).groups)
    while waiting:
        group = waiting.pop()
        if len(group) <= limit:
            kept.append(group)
            continue
        parts = [
            tuple(group[index] for index in part)
            for part in group_facts(vectors[list(group)], **options.arguments()).groups
            # A part as large as its group would come back forever.
            if len(part) < len(group)
        ]
        regrouped += bool(parts)
        dissolved += len(group) - sum(len(part) for part in parts)
        waiting += parts
    kept.sort(key=lambda group: (-len(group), group[0]))
    return _Groups(tuple(kept), dissolved, regrouped)


# The themes of one grouping (indices of their dossiers, by size) and the grouping's quality;
# `sources` counts each dossier's sources.
def group_dossiers(
    vectors: np.ndarray,
    sources: Sequence[int],
    links: Sequence[Iterable[str]] | None,
    options: GroupingOptions,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[tuple[tuple[int, ...], ...], GroupingQuality]:
    from sklearn.metrics import adjusted_rand_score, silhouette_score

    count = len(vectors)
    # The groupings to run: the whole and the stability's subsamples.
    runs = 1 + STABILITY_SAMPLES
    if progress is not None:
        progress(0, runs)
    grouped = _themes(vectors, options)
    groups = grouped.themes
    if progress is not None:
        progress(1, runs)
    labels = _labels(groups, count)
    kept = labels >= 0
    unit = normalized(np.asarray(vectors, dtype=np.float64))
    silhouette = (
        float(silhouette_score(unit[kept], labels[kept], metric="cosine"))
        if len(set(labels[kept].tolist())) > 1
        else 0.0
    )
    stability, spread, lowest = 1.0, 0.0, 1.0
    if groups:
        chooser = np.random.default_rng(options.seed)
        scores = []
        for _ in range(STABILITY_SAMPLES):
            chosen = np.sort(
                chooser.choice(count, size=int(count * STABILITY_SHARE), replace=False)
            )
            whole = labels[chosen]
            part = _labels(_themes(vectors[chosen], options).themes, len(chosen))
            both = (whole >= 0) & (part >= 0)
            scores.append(
                float(adjusted_rand_score(whole[both], part[both])) if both.sum() > 1 else 0.0
            )
            if progress is not None:
                progress(1 + len(scores), runs)
        stability = float(np.mean(scores))
        spread, lowest = float(np.std(scores)), float(min(scores))
    weights = np.asarray(sources, dtype=np.float64)
    quality = GroupingQuality(
        count,
        len(groups),
        count - int(kept.sum()),
        float(weights[~kept].sum() / max(1.0, weights.sum())),
        grouped.dissolved,
        grouped.regrouped,
        max((len(group) for group in groups), default=0),
        silhouette,
        stability,
        modularity(link_graph(links), labels) if links is not None else None,
        spread,
        lowest,
    )
    return groups, quality


def centroid(vectors: np.ndarray) -> np.ndarray:
    mean = normalized(np.asarray(vectors, dtype=np.float64)).mean(axis=0)
    norm = np.linalg.norm(mean)
    return (mean / norm if norm else mean).astype(np.float32)


# A theme's members, the closest to its centroid first (then by input order, so it is stable).
def by_closeness(
    vectors: np.ndarray, members: Sequence[int], center: np.ndarray
) -> tuple[int, ...]:
    similarity = normalized(np.asarray(vectors[list(members)], dtype=np.float64)) @ center
    order = sorted(range(len(members)), key=lambda index: (-similarity[index], members[index]))
    return tuple(members[index] for index in order)


def new_theme_id(grouping: str, keys: Iterable[str]) -> str:
    digest = hashlib.sha256("\n".join(sorted(keys)).encode("utf-8")).hexdigest()
    return f"theme:{grouping}-{digest[:8]}"


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = len(left | right)
    return len(left & right) / union if union else 0.0


# The id of each new theme: the previous theme of the same grouping it matches best one to one, when
# they share at least MATCH_MIN_JACCARD of their members; otherwise a new id from its members.
def theme_ids(
    grouping: str,
    themes: Sequence[frozenset[str]],
    previous: Sequence[tuple[str, frozenset[str]]],
) -> list[str]:
    ids = [new_theme_id(grouping, keys) for keys in themes]
    if not themes or not previous:
        return ids
    from scipy.optimize import linear_sum_assignment

    scores = np.array([[jaccard(keys, old) for _, old in previous] for keys in themes])
    for row, column in zip(*linear_sum_assignment(-scores), strict=True):
        if scores[row, column] >= MATCH_MIN_JACCARD:
            ids[row] = previous[column][0]
    # Two themes can never share an id (a new id equal to a kept one is from the same members).
    seen: set[str] = set()
    for index, theme_id in enumerate(ids):
        if theme_id in seen:
            ids[index] = new_theme_id(grouping, [*sorted(themes[index]), str(index)])
        seen.add(ids[index])
    return ids


def words(text: str) -> list[str]:
    return [word.casefold() for word in _WORD.findall(text)]


# c-TF-IDF (BERTopic): a stem's frequency in a theme times log(1 + A / its frequency in all the
# grouping's themes), A the mean count of stems per theme; the best `count` stems, each shown in
# the word form most frequent for it in the theme.
def keywords(
    theme_words: Sequence[Sequence[str]], stems: Mapping[str, str], count: int
) -> list[list[str]]:
    counts = [Counter(stems[word] for word in found if stems.get(word)) for found in theme_words]
    totals: Counter[str] = Counter()
    for theme in counts:
        totals.update(theme)
    average = sum(totals.values()) / max(1, len(counts))
    chosen: list[list[str]] = []
    for found, theme in zip(theme_words, counts, strict=True):
        forms: dict[str, Counter[str]] = {}
        for word in found:
            stem = stems.get(word)
            if stem:
                forms.setdefault(stem, Counter())[word] += 1
        scored = sorted(
            theme,
            key=lambda stem: (-theme[stem] * np.log(1 + average / totals[stem]), stem),
        )
        chosen.append([forms[stem].most_common(1)[0][0] for stem in scored[:count]])
    return chosen
