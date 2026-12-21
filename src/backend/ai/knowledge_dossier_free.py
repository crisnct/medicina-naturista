"""The free dossiers (plan section 26.8): the facts that name no catalog entity.

A fact whose subject and object are neither a catalog condition nor a catalog product belongs to no
condition or product dossier. Those facts are grouped by their embeddings (HDBSCAN on a PCA of the
normalized vectors, deterministic); a fact HDBSCAN leaves out joins the group with the closest
centroid when the cosine reaches ATTACH_COSINE, otherwise it stays a fact only. A free
dossier lists its facts from the data, by relation and subject; the model writes only its title and
a short summary. scikit-learn is imported only when grouping, so the web app never needs it.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from backend.ai.knowledge_dossier_body import (
    Section,
    from_fact,
    node_text,
    section,
    text_node,
)
from backend.ai.knowledge_dossiers import (
    FREE_ATTACH_COSINE,
    FREE_MIN_CLUSTER_SIZE,
    FREE_MIN_SAMPLES,
    FREE_PCA_DIMENSIONS,
    FREE_SEED,
    RESIDUAL_MIN_DOCUMENTS,
    RESIDUAL_MIN_FACTS,
    DossierFact,
)
from backend.ai.knowledge_text import fold_name
from backend.core.texts import tr

# The fallback title names the group's most frequent subjects.
TITLE_SUBJECTS = 3
# The sections of a free dossier in the order they are listed, each with its relations; any other
# relation goes under "Altele".
RELATION_SECTIONS: Mapping[str, tuple[str, ...]] = {
    "uses": ("helps", "treats", "prevents"),
    "properties": ("property", "contains"),
    "usage": ("preparation", "dose"),
    "causes": ("causes",),
}
_SECTION_OF = {
    relation: name for name, relations in RELATION_SECTIONS.items() for relation in relations
}
_CATALOG_PREFIXES = ("condition:", "herb:")


def _catalog(key: str) -> bool:
    return key.startswith(_CATALOG_PREFIXES)


# A fact no condition or product dossier lists: neither its subject nor its object is linked to the
# catalog (unlinked ends carry no key).
def is_free(fact: DossierFact) -> bool:
    return not _catalog(fact.subject_key) and not _catalog(fact.object_key)


@dataclass(frozen=True)
class Grouping:
    # One group per free dossier: the indices of its facts in the input, in input order; groups by
    # size, then by their first fact.
    groups: tuple[tuple[int, ...], ...]
    clustered: int
    attached: int
    unassigned: int


def _normalized(vectors: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(norms == 0, 1.0, norms)


# HDBSCAN on the PCA of the normalized vectors (euclidean distance there ranks like the cosine),
# then the left-out facts attached to the closest centroid of the full vectors when close enough.
# `selection` "leaf" takes the finest clusters of HDBSCAN's tree instead of the most persistent
# ("eom"), which on the dossiers the themes group were a few giant ones (plan 5.3, pilot).
def group_facts(
    vectors: np.ndarray,
    *,
    pca_dimensions: int = FREE_PCA_DIMENSIONS,
    min_cluster_size: int = FREE_MIN_CLUSTER_SIZE,
    min_samples: int = FREE_MIN_SAMPLES,
    attach_cosine: float = FREE_ATTACH_COSINE,
    selection: str = "eom",
) -> Grouping:
    count = len(vectors)
    if count < min_cluster_size:
        return Grouping((), 0, 0, count)
    try:
        from sklearn.cluster import HDBSCAN
        from sklearn.decomposition import PCA
    except ImportError as error:
        raise RuntimeError(
            "KNOWLEDGE_CLUSTERING_UNAVAILABLE: the free dossiers need scikit-learn on the host "
            "(install the dev lock)"
        ) from error

    unit = _normalized(np.asarray(vectors, dtype=np.float64))
    dimensions = min(pca_dimensions, count - 1, unit.shape[1])
    reduced = PCA(dimensions, svd_solver="full", random_state=FREE_SEED).fit_transform(unit)
    labels = HDBSCAN(
        min_cluster_size=min_cluster_size,
        min_samples=min_samples,
        cluster_selection_method=selection,
        # The reduced vectors are used once; copying them would change nothing but the memory.
        copy=False,
    ).fit_predict(reduced)
    found = sorted(set(int(label) for label in labels) - {-1})
    members: dict[int, list[int]] = {label: [] for label in found}
    for index, label in enumerate(labels):
        if label != -1:
            members[int(label)].append(index)
    clustered = sum(len(indices) for indices in members.values())
    attached = 0
    if found:
        centroids = _normalized(np.stack([unit[members[label]].mean(axis=0) for label in found]))
        for left_out in np.flatnonzero(labels == -1).tolist():
            similarity = centroids @ unit[left_out]
            best = int(np.argmax(similarity))
            if similarity[best] >= attach_cosine:
                members[found[best]].append(left_out)
                attached += 1
    groups = sorted(
        (tuple(sorted(indices)) for indices in members.values()),
        key=lambda indices: (-len(indices), indices[0]),
    )
    return Grouping(tuple(groups), clustered, attached, count - clustered - attached)


# The key of a grouping in knowledge_cache: the free facts (a facts run's ids never change their
# vectors) and the grouping constants, as (input hash, constants hash). The same key means the same
# groups, so the vectors are not read and PCA and HDBSCAN not run again (the dossiers' plan, P2).
def grouping_keys(item_ids: Iterable[int]) -> tuple[str, str]:
    constants = json.dumps(
        [
            "free-grouping-1",
            FREE_PCA_DIMENSIONS,
            FREE_MIN_CLUSTER_SIZE,
            FREE_MIN_SAMPLES,
            FREE_ATTACH_COSINE,
            FREE_SEED,
        ]
    )
    ids = json.dumps(sorted(item_ids))
    return (
        hashlib.sha256(ids.encode("ascii")).hexdigest(),
        hashlib.sha256(constants.encode("ascii")).hexdigest(),
    )


# The run's unit of a group: stable while its facts are the same, whatever the group's position.
def group_unit(facts: Iterable[DossierFact]) -> str:
    ids = ",".join(str(item_id) for item_id in sorted(fact.item_id for fact in facts))
    return "free:" + hashlib.sha256(ids.encode("ascii")).hexdigest()[:16]


# The group's most frequent subjects, as the facts wrote them (the first spelling seen).
def subjects(facts: Iterable[DossierFact]) -> list[str]:
    counts: Counter[str] = Counter()
    spelled: dict[str, str] = {}
    for fact in facts:
        name = " ".join(fact.subject.split())
        if name:
            folded = fold_name(name)
            counts[folded] += 1
            spelled.setdefault(folded, name)
    return [spelled[name] for name, _ in sorted(counts.items(), key=lambda p: (-p[1], p[0]))]


def fallback_title(facts: Sequence[DossierFact]) -> str:
    return ", ".join(subjects(facts)[:TITLE_SUBJECTS]) or tr(
        "conversation.knowledge_dossier_about_other"
    )


# The facts' subject types that are products (plant, supplement, vitamin, mineral, oil, food).
PRODUCT_TYPES = frozenset(
    {
        "herb",
        "supplement",
        "aminoacid",
        "vitamin",
        "mineral",
        "oil",
        "essential_oil",
        "fruit",
        "veggie",
        "cereal",
    }
)


@dataclass(frozen=True)
class UnlinkedSubject:
    name: str
    facts: int
    documents: int


# The product names of the free facts, which the catalog does not link, most facts first: a report
# for the catalog's curation (aliases, new products), which changes nothing by itself. `documents`
# maps each fragment hash to its document.
def unlinked_subjects(
    facts: Iterable[DossierFact], documents: Mapping[str, str]
) -> list[UnlinkedSubject]:
    spelled: dict[str, str] = {}
    counts: Counter[str] = Counter()
    found: dict[str, set[str]] = defaultdict(set)
    for fact in facts:
        name = " ".join(fact.subject.split())
        if not name or fact.subject_type not in PRODUCT_TYPES:
            continue
        folded = fold_name(name)
        spelled.setdefault(folded, name)
        counts[folded] += 1
        found[folded].update(documents[sha] for sha in fact.sources if sha in documents)
    return [
        UnlinkedSubject(spelled[folded], count, len(found[folded]))
        for folded, count in sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    ]


# The facts no group took, by their unlinked product (plan D14): one group per product with at
# least RESIDUAL_MIN_FACTS facts from RESIDUAL_MIN_DOCUMENTS documents, as (its name as the facts
# wrote it first, its facts), most facts first. `documents` maps each fragment hash to its document.
def residual_groups(
    facts: Iterable[DossierFact], documents: Mapping[str, str]
) -> list[tuple[str, list[DossierFact]]]:
    spelled: dict[str, str] = {}
    members: dict[str, list[DossierFact]] = defaultdict(list)
    for fact in facts:
        name = " ".join(fact.subject.split())
        if not name or fact.subject_type not in PRODUCT_TYPES:
            continue
        folded = fold_name(name)
        spelled.setdefault(folded, name)
        members[folded].append(fact)
    found = [
        (spelled[folded], items)
        for folded, items in members.items()
        if len(items) >= RESIDUAL_MIN_FACTS
        and len({documents[sha] for fact in items for sha in fact.sources if sha in documents})
        >= RESIDUAL_MIN_DOCUMENTS
    ]
    return sorted(found, key=lambda pair: (-len(pair[1]), fold_name(pair[0])))


@dataclass(frozen=True)
class FreeDossier:
    # The computed sections of the dossier's JSON body (knowledge_dossier_body).
    sections: tuple[Section, ...]
    fact_ids: tuple[int, ...]


def _section_title(name: str) -> str:
    if name in RELATION_SECTIONS:
        return tr(f"conversation.knowledge_dossier_free_{name}")
    return tr("conversation.knowledge_dossier_about_other")


# Every fact of the group, by section (RELATION_SECTIONS) and, within one, by subject (most facts
# first); a statement the facts filed twice shows once; the conflicts again at the end.
def free_dossier(facts: Sequence[DossierFact]) -> FreeDossier:
    by_relation: dict[str, dict[str, list[DossierFact]]] = defaultdict(lambda: defaultdict(list))
    spelled: dict[str, str] = {}
    for fact in facts:
        folded = fold_name(fact.subject)
        spelled.setdefault(folded, " ".join(fact.subject.split()))
        by_relation[_SECTION_OF.get(fact.relation, "")][folded].append(fact)
    order = [name for name in RELATION_SECTIONS if name in by_relation]
    order += [""] if "" in by_relation else []
    sections: list[Section] = []
    shown: set[str] = set()
    for name in order:
        groups = by_relation[name]
        subjects_nodes = []
        for subject, items in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0])):
            listed = []
            for fact in sorted(items, key=lambda fact: (-fact.document_count, fact.item_id)):
                node = from_fact(fact)
                folded = fold_name(node_text(node))
                if folded not in shown:
                    shown.add(folded)
                    listed.append(node)
            if listed:
                subjects_nodes.append(text_node(spelled[subject] or "-", listed, subject=True))
        sections.append(
            section(
                f"{_section_title(name)} ({sum(len(g) for g in groups.values())})",
                subjects_nodes,
                relation=name or "other",
            )
        )
    return FreeDossier(tuple(sections), tuple(dict.fromkeys(fact.item_id for fact in facts)))
