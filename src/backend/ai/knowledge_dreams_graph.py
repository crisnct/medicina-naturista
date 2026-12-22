"""The published dreams run as "Vizualizare graf" of the Administrare page draws it (plan 2026-12-22,
vizualizare-graf-vise): the dreams, the catalog products and conditions they are about and the ends of
their chains; the whole graph, the dreams of one product or condition, or one dream.

Read only and the administrator's alone: the callers refuse everyone else before they get here. No
document, passage or vector is read. The ends of a dream's links are free text, so each one is looked
up among the nodes of the facts the dreams were built on; one that is none of them is an "idea" node.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any, Literal, NamedTuple, TypedDict

from psycopg import Connection

from backend.ai.knowledge_dreams import RELATION_RO
from backend.ai.knowledge_graph_export import published_run, subject_key
from backend.ai.knowledge_text import fold_name
from backend.ai.substance_microbe_view import read_transaction
from backend.core.errors import ApplicationError
from backend.core.herb_categories import category_labels
from backend.core.language import Language
from backend.core.learning import DREAMS_LEVEL, FACTS_LEVEL
from backend.core.texts import tr

Show = Literal["all", "plausible"]
# Where a link of a dream comes from: a fact of the books it cited and the tribunal anchored, a fact
# it cited that does not say this, or a step of its own. `about` joins a dream to a node it touches.
Origin = Literal["fact", "cited", "new", "about"]
# A link that several dreams give takes the first of these origins.
_ORIGIN_ORDER: tuple[Origin, ...] = ("fact", "cited", "new", "about")
# Two nodes of one name: the product first, then the condition, then the others.
_KIND_ORDER = (
    "herb",
    "condition",
    "constituent",
    "property",
    "process",
    "symptom",
    "organ",
    "microbe",
    "drug",
    "term",
)
# The tribunal's signals a dream carries besides its verdict and votes.
_SIGNALS = ("in_links", "kge_top", "lbd", "juxtaposed", "rediscovered", "corpus_contradicted")
# The start of the statement in the list of dreams of the window.
_LIST_STATEMENT = 140


class DreamsRun(TypedDict):
    id: int
    publishedUtc: str | None
    dreams: int
    plausible: int


class DreamsSubject(TypedDict):
    id: int
    name: str
    # The dreams about it, and the plausible ones among them.
    dreams: int
    plausible: int


class DreamsProduct(DreamsSubject):
    category: str


class DreamEntry(TypedDict):
    id: int
    # The place by Elo among the ranked dreams; None for an unranked one.
    rank: int | None
    elo: float | None
    verdict: str
    kind: str
    products: list[str]
    statement: str


class DreamsSubjects(TypedDict):
    run: DreamsRun
    products: list[DreamsProduct]
    conditions: list[DreamsSubject]
    dreams: list[DreamEntry]


class BookVerdict(TypedDict):
    verdict: str
    quote: str


class DreamStep(TypedDict):
    # The link's place in `edges`; its own origin and sources may differ from the merged edge's.
    edge: int
    origin: Origin
    support: int
    against: int
    # What the check of a new step found in the books; None when it was not asked.
    books: BookVerdict | None


class DreamRef(TypedDict):
    rank: int | None
    statement: str


class DreamMatch(TypedDict):
    opponent: DreamRef | None
    # 1 won, 0 lost, 0.5 the two orders disagree.
    score: float
    aFirst: bool
    reasons: list[str]


class DreamCard(TypedDict, total=False):
    # The dream's place in `nodes`; -1 in the picture of one dream.
    node: int
    verdict: str
    contradicted: bool
    kind: str
    rank: int | None
    ranked: int
    elo: float | None
    statement: str
    products: list[str]
    conditions: list[str]
    population: str
    form: str
    # The nodes of its catalog products and conditions.
    about: list[int]
    # From here on: in the graph of one product or condition and in the picture of one dream.
    strategy: str
    votes: dict[str, bool]
    signals: list[str]
    record: tuple[int, int, int]
    parents: list[DreamRef]
    children: list[DreamRef]
    chain: list[DreamStep]
    questions: list[str]
    safety: list[tuple[str, str]]
    # In the picture of one dream only.
    matches: list[DreamMatch]
    raw: str


class DreamsGraph(TypedDict):
    runId: int
    publishedUtc: str | None
    nodes: list[tuple[str, str]]
    relations: list[str]
    # [source, target, relation, sources for, sources against, origin]
    edges: list[tuple[int, int, int, int, int, Origin]]
    centre: int | None
    dreams: list[DreamCard]


class _Fact(NamedTuple):
    source: str
    relation: str
    target: str
    support: int
    against: int


class _Dream(NamedTuple):
    item_id: int
    kind: str
    statement: str
    key: str
    attributes: dict[str, Any]


class _Step(NamedTuple):
    source: str
    relation: str
    target: str
    origin: Origin
    support: int
    against: int
    books: BookVerdict | None


def _run(connection: Connection) -> tuple[int, str | None, dict[str, Any]]:
    found = published_run(connection, DREAMS_LEVEL)
    if found is None:
        raise ApplicationError(
            "KNOWLEDGE_DREAMS_UNAVAILABLE", tr("errors.graph_dreams_unpublished"), 409
        )
    return found


def _dreams(connection: Connection, run_id: int) -> list[_Dream]:
    rows = connection.execute(
        "SELECT item_id, kind, body, input_sha256, attributes FROM knowledge_items "
        "WHERE run_id = %s AND kind <> 'question' ORDER BY item_id",
        (run_id,),
    ).fetchall()
    return [
        _Dream(int(item_id), str(kind), str(body), str(key or ""), dict(attributes or {}))
        for item_id, kind, body, key, attributes in rows
    ]


def _verdict(dream: _Dream) -> str:
    return str(dream.attributes.get("tribunal") or "weak")


def _elo(dream: _Dream) -> float | None:
    value = dream.attributes.get("elo")
    if _verdict(dream) == "unanchored" or not isinstance(value, (int, float)):
        return None
    return float(value)


# The dreams by Elo, the older first at equal Elo, the unranked last; and each one's place.
def _ranked(dreams: Sequence[_Dream]) -> tuple[list[_Dream], dict[int, int]]:
    ordered = sorted(dreams, key=lambda d: (_elo(d) is None, -(_elo(d) or 0.0), d.item_id))
    places = {d.item_id: place for place, d in enumerate(ordered, 1) if _elo(d) is not None}
    return ordered, places


def _names(dream: _Dream, field: str) -> list[str]:
    return [str(name) for name in dream.attributes.get(field) or ()]


def dreams_graph_subjects(language: Language) -> DreamsSubjects:
    """The published run and what can be chosen from it: every product and condition of the catalog
    with the number of its dreams, named in the interface language, and every dream."""
    with read_transaction() as connection:
        run_id, published, _ = _run(connection)
        dreams = _dreams(connection, run_id)
        herbs = connection.execute("SELECT id, ro, en, category FROM herbs").fetchall()
        conditions = connection.execute("SELECT id, name, en FROM medical_conditions").fetchall()
    total: defaultdict[str, int] = defaultdict(int)
    plausible: defaultdict[str, int] = defaultdict(int)
    for dream in dreams:
        for key in {*_names(dream, "products"), *_names(dream, "conditions")}:
            total[key] += 1
            plausible[key] += _verdict(dream) == "plausible"
    ordered, places = _ranked(dreams)
    labels = {str(key): label for key, label in category_labels().items()}
    english = language == "en"
    return {
        "run": {
            "id": run_id,
            "publishedUtc": published,
            "dreams": len(dreams),
            "plausible": sum(_verdict(d) == "plausible" for d in dreams),
        },
        "products": [
            {
                "id": int(herb_id),
                "name": str(en if english and en else ro),
                "category": labels.get(str(category), str(category)),
                "dreams": total.get(f"herb:{ro}", 0),
                "plausible": plausible.get(f"herb:{ro}", 0),
            }
            for herb_id, ro, en, category in herbs
        ],
        "conditions": [
            {
                "id": int(condition_id),
                "name": str(en if english and en else name),
                "dreams": total.get(f"condition:{name}", 0),
                "plausible": plausible.get(f"condition:{name}", 0),
            }
            for condition_id, name, en in conditions
        ],
        "dreams": [
            {
                "id": d.item_id,
                "rank": places.get(d.item_id),
                "elo": _elo(d),
                "verdict": _verdict(d),
                "kind": d.kind,
                "products": _names(d, "product_names"),
                "statement": d.statement[:_LIST_STATEMENT],
            }
            for d in ordered
        ],
    }


def _plain_name(key: str) -> str:
    return fold_name(key.partition(":")[2])


# The nodes of the facts run the dreams were built on, by folded name; the published one when that
# run is gone.
def _node_names(connection: Connection, facts_run_id: object) -> tuple[int | None, dict[str, str]]:
    runs = [facts_run_id] if isinstance(facts_run_id, int) else []
    published = published_run(connection, FACTS_LEVEL)
    if published is not None:
        runs.append(published[0])
    for run_id in runs:
        keys = [
            str(row[0])
            for row in connection.execute(
                "SELECT src_key FROM kg_edges WHERE run_id = %s "
                "UNION SELECT dst_key FROM kg_edges WHERE run_id = %s",
                (run_id, run_id),
            ).fetchall()
        ]
        if not keys:
            continue
        order = {kind: place for place, kind in enumerate(_KIND_ORDER)}
        keys.sort(key=lambda k: (order.get(k.partition(":")[0], len(order)), k))
        names: dict[str, str] = {}
        for key in keys:
            names.setdefault(_plain_name(key), key)
        return int(run_id), names
    return None, {}


# The edges of the facts the dreams cite. Their relation is the graph's ("acts_on" an organ), which
# the tribunal anchored the links by, not the one the fact was written with.
def _cited_facts(
    connection: Connection, run_id: int | None, dreams: Sequence[_Dream]
) -> dict[int, list[_Fact]]:
    ids = sorted({int(f) for d in dreams for f in d.attributes.get("fact_ids") or ()})
    found: dict[int, list[_Fact]] = defaultdict(list)
    if run_id is None or not ids:
        return found
    rows = connection.execute(
        "SELECT fact_item_id, src_key, relation, dst_key, support_count, against_count "
        "FROM kg_edges WHERE run_id = %s AND fact_item_id = ANY(%s)",
        (run_id, ids),
    ).fetchall()
    for fact_id, source, relation, target, support, against in rows:
        found[int(fact_id)].append(
            _Fact(str(source), str(relation), str(target), int(support), int(against))
        )
    return found


# The cited fact an anchored link stands on: its relation, and as many of its ends by name as can be.
def _anchor(link: Mapping[str, Any], facts: Sequence[_Fact]) -> _Fact | None:
    subject = fold_name(str(link.get("subject")))
    target = fold_name(str(link.get("object")))
    same = [f for f in facts if f.relation == link.get("relation")]
    if not same:
        return None
    best = max(same, key=lambda f: _matching(f, subject, target))
    return best if len(same) == 1 or _matching(best, subject, target) else None


def _matching(fact: _Fact, subject: str, target: str) -> int:
    return (_plain_name(fact.source) == subject) + (_plain_name(fact.target) == target)


# A dream's links as steps between nodes. An end is the node of the fact an anchored link cites, then
# the same name already settled in this dream, then a node of that exact name (the dream's catalog
# keys first), else an idea of the dream.
def _steps(
    dream: _Dream,
    facts: Mapping[int, Sequence[_Fact]],
    nodes: Mapping[str, str],
    ideas: dict[str, str],
) -> list[_Step]:
    attributes = dream.attributes
    links = [link for link in attributes.get("links") or () if isinstance(link, dict)]
    anchored = list(attributes.get("anchored") or ())
    cited = [f for fact_id in attributes.get("fact_ids") or () for f in facts.get(int(fact_id), ())]
    own = {
        _plain_name(key): key for key in (*_names(dream, "products"), *_names(dream, "conditions"))
    }
    found: list[_Fact | None] = []
    local: dict[str, str] = {}
    for place, link in enumerate(links):
        fact = _anchor(link, cited) if place < len(anchored) and anchored[place] else None
        found.append(fact)
        if fact is not None:
            local.setdefault(fold_name(str(link.get("subject"))), fact.source)
            local.setdefault(fold_name(str(link.get("object"))), fact.target)

    def node(written: str) -> str:
        name = fold_name(written)
        key = local.get(name) or own.get(name) or nodes.get(name)
        if key:
            return key
        # The same idea written twice is one node, in the words of its first writing.
        ideas.setdefault(name, written.strip())
        return f"idea:{name}"

    evidence = {
        str(entry.get("link")): entry
        for entry in attributes.get("evidence") or ()
        if isinstance(entry, dict)
    }
    steps: list[_Step] = []
    for place, link in enumerate(links):
        subject, relation = str(link.get("subject")), str(link.get("relation"))
        target = str(link.get("object"))
        fact = found[place]
        is_anchored = place < len(anchored) and bool(anchored[place])
        origin: Origin = (
            "fact" if is_anchored else "new" if link.get("source") != "fact" else "cited"
        )
        checked = evidence.get(f"{subject} | {RELATION_RO.get(relation, relation)} | {target}")
        steps.append(
            _Step(
                fact.source if fact else node(subject),
                relation,
                fact.target if fact else node(target),
                origin,
                fact.support if fact else 0,
                fact.against if fact else 0,
                {
                    "verdict": str(checked.get("verdict")),
                    "quote": str(checked.get("quote") or ""),
                }
                if origin == "new" and checked
                else None,
            )
        )
    return steps


def _card(dream: _Dream, places: Mapping[int, int]) -> DreamCard:
    attributes = dream.attributes
    return {
        "verdict": _verdict(dream),
        "contradicted": bool(
            attributes.get("contradicted") or attributes.get("corpus_contradicted")
        ),
        "kind": dream.kind,
        "rank": places.get(dream.item_id),
        "ranked": len(places),
        "elo": _elo(dream),
        "statement": dream.statement,
        "products": _names(dream, "product_names"),
        "conditions": _names(dream, "condition_names"),
        "population": str(attributes.get("population") or ""),
        "form": str(attributes.get("form") or ""),
    }


# What only the graph of one node and the picture of one dream show. The parents and the children are
# dreams of the same run, named by the hash of their input.
def _details(
    dream: _Dream, dreams: Sequence[_Dream], places: Mapping[int, int], single: bool
) -> DreamCard:
    attributes = dream.attributes
    by_key = {d.key: d for d in dreams if d.key}

    def ref(other: _Dream) -> DreamRef:
        return {"rank": places.get(other.item_id), "statement": other.statement}

    games = [g for g in attributes.get("tournament") or () if isinstance(g, dict)]
    scores = [float(g.get("score") or 0.0) for g in games]
    votes = attributes.get("votes") or {}
    card: DreamCard = {
        "strategy": str(attributes.get("strategy") or ""),
        "votes": {name: bool(votes.get(name)) for name in ("dossier", "rule", "links")},
        "signals": [name for name in _SIGNALS if attributes.get(name)],
        "record": (scores.count(1.0), scores.count(0.0), scores.count(0.5)),
        "parents": [ref(by_key[k]) for k in attributes.get("parents") or () if k in by_key],
        "children": [
            ref(d) for d in dreams if dream.key and dream.key in (d.attributes.get("parents") or ())
        ],
        "questions": _names(dream, "questions"),
        "safety": [
            (str(flag.get("product") or "").partition(":")[2], str(flag.get("text")))
            for flag in attributes.get("safety_flag") or ()
            if isinstance(flag, dict) and flag.get("text")
        ],
    }
    if single:
        card["matches"] = [
            {
                "opponent": ref(by_key[str(g.get("opponent"))])
                if str(g.get("opponent")) in by_key
                else None,
                "score": float(g.get("score") or 0.0),
                "aFirst": bool(g.get("a_first")),
                "reasons": [str(reason) for reason in g.get("reasons") or ()],
            }
            for g in games
        ]
        card["raw"] = str(attributes.get("dream") or "")
    return card


def dreams_graph(subject: str | None, show: Show) -> DreamsGraph:
    """The whole graph of the dreams `show` keeps (`subject` None), the dreams about the subject's
    node, or one dream ("dream:<item id>"), whatever `show` keeps. A dream that is not of the
    published run gives an empty graph: the window sees the run it came from and reloads its
    lists."""
    single = bool(subject and subject.startswith("dream:"))
    centre: str | None = None
    with read_transaction() as connection:
        run_id, published, counters = _run(connection)
        dreams = _dreams(connection, run_id)
        if single:
            item_id = int(str(subject).partition(":")[2])
            chosen = [d for d in dreams if d.item_id == item_id]
        else:
            chosen = [d for d in dreams if show == "all" or _verdict(d) == "plausible"]
            if subject is not None:
                centre = subject_key(connection, subject)
                chosen = [
                    d
                    for d in chosen
                    if centre in (*_names(d, "products"), *_names(d, "conditions"))
                ]
        facts_run_id, node_names = _node_names(connection, counters.get("facts_run_id"))
        facts = _cited_facts(connection, facts_run_id, chosen)
    ranked, places = _ranked(dreams)
    kept = {d.item_id for d in chosen}
    chosen = [d for d in ranked if d.item_id in kept]

    ideas: dict[str, str] = {}
    steps = {d.item_id: _steps(d, facts, node_names, ideas) for d in chosen}
    about = {
        d.item_id: list(dict.fromkeys((*_names(d, "products"), *_names(d, "conditions"))))
        for d in chosen
    }

    keys = {centre} if centre else set()
    for dream in chosen:
        keys.update(about[dream.item_id])
        keys.update(key for step in steps[dream.item_id] for key in (step.source, step.target))
    ordered = sorted(keys)
    nodes: list[tuple[str, str]] = []
    place_of: dict[str, int] = {}
    for index, key in enumerate(ordered):
        kind, _, name = key.partition(":")
        place_of[key] = index
        nodes.append((kind, ideas[name] if kind == "idea" else name))

    # The merged links of the chosen dreams: the strongest origin, with its sources.
    links: dict[tuple[str, str, str], _Step] = {}
    for dream in chosen:
        for step in steps[dream.item_id]:
            link = (step.source, step.relation, step.target)
            held = links.get(link)
            if held is None or (
                _ORIGIN_ORDER.index(step.origin),
                -step.support,
            ) < (_ORIGIN_ORDER.index(held.origin), -held.support):
                links[link] = step
    listed = sorted(links)
    edge_place = {link: index for index, link in enumerate(listed)}

    cards: list[DreamCard] = []
    membership: list[tuple[int, int]] = []
    for dream in chosen:
        card = _card(dream, places)
        card["node"] = -1
        card["about"] = [place_of[key] for key in about[dream.item_id]]
        if not single:
            # A dream is a node of its own, joined to every node it touches.
            card["node"] = len(nodes)
            number = places.get(dream.item_id)
            names = " + ".join(_names(dream, "product_names")) or dream.kind
            nodes.append(("dream", f"{number}. {names}" if number else names))
            touched = dict.fromkeys(
                [
                    *about[dream.item_id],
                    *(k for s in steps[dream.item_id] for k in (s.source, s.target)),
                ]
            )
            membership.extend((card["node"], place_of[key]) for key in touched)
        if single or centre is not None:
            card.update(_details(dream, dreams, places, single))
            card["chain"] = [
                {
                    "edge": edge_place[step.source, step.relation, step.target],
                    "origin": step.origin,
                    "support": step.support,
                    "against": step.against,
                    "books": step.books,
                }
                for step in steps[dream.item_id]
            ]
        cards.append(card)

    relations = sorted(
        {relation for _, relation, _ in listed} | ({"about"} if membership else set())
    )
    relation_place = {name: index for index, name in enumerate(relations)}
    edges: list[tuple[int, int, int, int, int, Origin]] = [
        (
            place_of[source],
            place_of[target],
            relation_place[relation],
            links[source, relation, target].support,
            links[source, relation, target].against,
            links[source, relation, target].origin,
        )
        for source, relation, target in listed
    ]
    edges.extend(
        (dream_node, node, relation_place["about"], 0, 0, "about")
        for dream_node, node in membership
    )
    return {
        "runId": run_id,
        "publishedUtc": published,
        "nodes": nodes,
        "relations": relations,
        "edges": edges,
        "centre": None if centre is None else place_of[centre],
        "dreams": cards,
    }
