"""The JSON body of a level 4 dossier (knowledge_items.body) and its text for reading and embedding.

Pure functions. A dossier's body is one JSON object (FORMAT): its kind and title, the model's
summary with its citations, the computed sections, the counts line and, in a product's dossier, the
root list of the fragments its facts cite. A section holds nodes; a node is an L3 fact (its id,
statement, qualifiers and the count of its documents, or in a product's dossier the ids of its
fragments in the root list), a recommending or mentioning sentence of a fragment (its hash and
span), or a text, each with optional child nodes. A root fragment is its place in the index,
document path:first-last line, listed once. The chat shows, and the embedding reads, the text
render_text() makes of it. Romanian is stored without diacritics, except the paths, kept as the
index stores them.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, NamedTuple

from backend.ai.knowledge_dossiers import DossierFact
from backend.ai.knowledge_text import fold_spaces, strip_diacritics
from backend.core.excerpts import ELLIPSIS
from backend.core.language import Language, current_language
from backend.core.source_scope import EXCERPT_CHARS, is_visible
from backend.core.texts import tr

FORMAT = "dossier/1"
# What a dossier's vector is made of (embedding_text()); a run stores it in its counters, and the
# vectors of a run with another version are never reused. 1: the first window of the text; 2: the
# title and the summary's sentences, the first window only without a summary (2026-12-01); 3: a
# condition's names and the facts of what it causes and is, whatever its summary (plan L4 F7).
EMBEDDING_TEXT_VERSION = 3
# The "about the condition" groups in a condition's vector, in order: its symptoms describe it the
# way a message without its name does.
_ROUTING_GROUPS = ("effect", "property")
# The sections of warnings: what to avoid in a condition, a product's safety, its safety messages
# (a model's own knowledge or a documentary source, never given to a model) and the disagreements.
SAFETY_PARTS = frozenset(
    {"avoid", "safety", "safety_messages", "safety_source_messages", "disagreements"}
)
Node = dict[str, Any]
Section = dict[str, Any]
# The L3 qualifiers a fact node keeps, with the label of each in the text.
QUALIFIER_LABELS = (
    ("plant_part", "part"),
    ("preparation_form", "form"),
    ("dose", "dose"),
    ("duration", "duration"),
    ("population", "population"),
)
_INDENT = ("- ", "   - ", "      - ")
# Kept verbatim in a Romanian body: the fragments' places (document path:lines).
VERBATIM_KEYS = frozenset({"fragments"})
# Stands for the paths in a label, so the label alone loses its diacritics.
_PATHS = "\x00"


# A place of a fragment in the index: document relative path, first and last line.
Location = tuple[str, int, int]


# The given fragments as document path:first-last line, every place each once, sorted.
def fragment_paths(shas: Iterable[str], locations: Mapping[str, Sequence[Location]]) -> list[str]:
    return sorted(
        {f"{path}:{start}-{end}" for sha in shas for path, start, end in locations.get(sha, ())}
    )


def fact_node(
    item_id: int,
    text: str,
    documents: int,
    qualifiers: Iterable[tuple[str, str]] = (),
    fragments: Sequence[str] = (),
) -> Node:
    """`fragments`, when given, are the places of the fact's fragments (path:first-last line),
    cited instead of the count of its documents; the body cites them by their root id."""
    node: Node = {"fact": item_id, "text": text.strip()}
    if fragments:
        node["fragments"] = list(fragments)
    else:
        node["documents"] = documents
    values = {name: value for name, value in qualifiers if value}
    if values:
        node["qualifiers"] = values
    return node


def from_fact(fact: DossierFact, fragments: Sequence[str] = ()) -> Node:
    return fact_node(fact.item_id, fact.body, fact.document_count, fact.values, fragments)


# A fact level 3 marked as a conflict, with the claims for and against it.
def conflict_node(fact: DossierFact) -> Node:
    return text_node(
        tr(
            "conversation.knowledge_dossier_conflict",
            text=fact.body.strip().rstrip("."),
            support=fact.support,
            against=fact.against,
        ),
        conflict=fact.item_id,
    )


# What the sources disagree on: the facts in conflict, then the remedies both recommended and
# prohibited (`both`, by name). None when there is nothing.
def disagreements_section(conflicts: Iterable[DossierFact], both: Iterable[str]) -> Section | None:
    nodes = unique_nodes(
        [conflict_node(fact) for fact in conflicts]
        + [
            text_node(tr("conversation.knowledge_dossier_recommended_and_prohibited", name=name))
            for name in both
        ]
    )
    if not nodes:
        return None
    return section(tr("conversation.knowledge_dossier_disagreements"), nodes, part="disagreements")


def sentence_node(text: str, sha: str, start: int, end: int) -> Node:
    return {"quote": text, "fragment": sha, "span": [start, end]}


def text_node(text: str, items: Sequence[Node] = (), **extra: Any) -> Node:
    node: Node = {"text": text, **extra}
    if items:
        node["items"] = list(items)
    return node


def section(title: str, items: Sequence[Node] = (), **extra: Any) -> Section:
    return {"title": title, "items": list(items), **extra}


# A label of the catalog, without diacritics in Romanian; `paths` replace {paths} verbatim.
def _label(key: str, language: Language | None, paths: Sequence[str] = (), **params: Any) -> str:
    text = tr(key, paths=_PATHS, **params) if paths else tr(key, **params)
    if (language or current_language()) == "ro":
        text = strip_diacritics(text)
    return text.replace(_PATHS, "; ".join(paths))


def fact_text(
    text: str,
    qualifiers: Mapping[str, str],
    documents: int | Sequence[str],
    language: Language | None = None,
    with_places: bool = True,
) -> str:
    """`documents` is the count of the fact's documents, or the places of its fragments (none: the
    statement alone); without `with_places` the places are only counted."""
    shown = "; ".join(
        f"{_label(f'conversation.knowledge_dossier_qualifier_{label}', language)}: "
        f"{qualifiers[name]}"
        for name, label in QUALIFIER_LABELS
        if qualifiers.get(name)
    )
    statement = text.strip().rstrip(".") + "."
    if not isinstance(documents, int) and not documents:
        return f"{statement}{f' [{shown}]' if shown else ''}"
    if isinstance(documents, int):
        cited = _label("conversation.knowledge_dossier_documents", language, count=documents)
    elif with_places:
        cited = _label("conversation.knowledge_dossier_fragment_places", language, documents)
    else:
        cited = _label("conversation.knowledge_dossier_fragments", language, count=len(documents))
    return f"{statement}{f' [{shown}]' if shown else ''} ({cited})"


# `places` resolves the ids a stored fact cites in "fragments" (the body's root list); a fact not
# yet stored cites the places themselves.
def node_text(
    node: Node,
    language: Language | None = None,
    places: Mapping[int, str] | None = None,
    with_places: bool = True,
) -> str:
    if "fact" in node:
        fragments = node.get("fragments")
        return fact_text(
            str(node.get("text") or ""),
            node.get("qualifiers") or {},
            [
                (places or {}).get(place, str(place)) if isinstance(place, int) else str(place)
                for place in fragments
            ]
            if isinstance(fragments, list) and (fragments or "documents" not in node)
            else int(node.get("documents") or 0),
            language,
            with_places,
        )
    if "quote" in node:
        return _label("conversation.knowledge_dossier_recommendation", language, text=node["quote"])
    return str(node.get("text") or "")


# Nodes whose text was already shown at the same place (a statement level 3 filed twice) show once.
def unique_nodes(nodes: Iterable[Node]) -> list[Node]:
    seen: set[str] = set()
    kept = []
    for node in nodes:
        folded = fold_spaces(node_text(node))
        if folded not in seen:
            seen.add(folded)
            kept.append(node)
    return kept


def _strip(value: Any) -> Any:
    if isinstance(value, str):
        return strip_diacritics(value)
    if isinstance(value, list):
        return [_strip(item) for item in value]
    if isinstance(value, dict):
        return {key: item if key in VERBATIM_KEYS else _strip(item) for key, item in value.items()}
    return value


# A copy of a section or node in which every fact cites its fragments' places by their id in
# `places`, numbered from 1 in order of first appearance.
def _cite(value: Any, places: dict[str, int]) -> Any:
    if isinstance(value, list):
        return [_cite(item, places) for item in value]
    if not isinstance(value, dict):
        return value
    cited = {key: _cite(item, places) for key, item in value.items()}
    if "fact" in value and isinstance(value.get("fragments"), list):
        cited["fragments"] = [
            places.setdefault(str(path), len(places) + 1) for path in value["fragments"]
        ]
    return cited


def dossier_json(
    kind: str,
    title: str,
    summary: Mapping[str, Sequence[Mapping[str, Any]]],
    sections: Sequence[Section],
    counts: str,
    language: Language,
    names: Sequence[str] = (),
) -> str:
    """`summary` maps the model's sections ("intro", "summary") to their kept sentences, each
    {"text", "facts", "quotes"}; empty ones are left out. `names` are a condition's display name
    and synonyms, kept for its vector and never shown."""
    places: dict[str, int] = {}
    body: dict[str, Any] = {
        "format": FORMAT,
        "kind": kind,
        "title": title,
        "summary": [
            {
                "title": tr(f"conversation.knowledge_dossier_section_{name}"),
                "sentences": list(sentences),
            }
            for name, sentences in summary.items()
            if sentences
        ],
        "sections": [_cite(item, places) for item in sections if _shown(item)],
        "counts": counts,
    }
    if names:
        body["names"] = list(dict.fromkeys(names))
    # Every place a fact cites, once, with the id the facts cite it by.
    if places:
        body["fragments"] = [{"id": number, "path": path} for path, number in places.items()]
    # The fragment hashes and spans are ASCII and the paths stay verbatim; the text loses its
    # diacritics.
    stored = _strip(body) if language == "ro" else body
    return json.dumps(stored, ensure_ascii=False)


def _shown(item: Section) -> bool:
    return bool(item.get("items") or item.get("text") or item.get("terms"))


def parse(body: str) -> dict[str, Any] | None:
    if not body.startswith("{"):
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("format") == FORMAT else None


# The sections whose lines stay whatever their source: hiding a warning would make the application
# more dangerous (decision D11). Their quotes and places are limited like everywhere else.
_SAFETY_PARTS = frozenset({"avoid", "safety", "disagreements"})


class VisibleSources(NamedTuple):
    """Outside the full source scope: the hashes of a dossier's fragments from visible sources and
    the level 3 facts with at least one such source."""

    fragments: Collection[str]
    facts: Collection[int]


def _facts(value: Any) -> Iterable[int]:
    if isinstance(value, list):
        for item in value:
            yield from _facts(item)
    elif isinstance(value, dict):
        if isinstance(value.get("fact"), int):
            yield value["fact"]
        for item in value.values():
            yield from _facts(item)


def cited_facts(body: str) -> set[int]:
    """Every level 3 fact a dossier lists, or cites in its summary."""
    data = parse(body) or {}
    cited = {
        int(fact)
        for part in data.get("summary") or []
        for sentence in part.get("sentences") or []
        for fact in sentence.get("facts") or []
    }
    return cited | set(_facts(data.get("sections") or []))


class _Visible:
    """What of a dossier leaves the server outside the full source scope (decision D9): no quote and
    no place of another source, no fact or summary sentence resting only on such sources, no line
    left without any of its details, and at most EXCERPT_CHARS quoted characters from one
    fragment. The safety sections keep their lines (_SAFETY_PARTS)."""

    def __init__(self, data: Mapping[str, Any], sources: VisibleSources) -> None:
        self._data = data
        self._fragments, self._facts = sources
        self._places = {
            place["id"]
            for place in data.get("fragments") or []
            if isinstance(place, dict) and is_visible(str(place.get("path") or ""))
        }
        self._quoted: dict[str, int] = defaultdict(int)

    def body(self) -> dict[str, Any]:
        sections = []
        for item in self._data.get("sections") or []:
            if item.get("items"):
                item = {**item, "items": self._nodes(item["items"], item.get("part"))}
                if not item["items"]:
                    continue
            sections.append(item)
        summary = [
            {**part, "sentences": sentences}
            for part in self._data.get("summary") or []
            if (sentences := [s for s in part.get("sentences") or [] if self._supported(s)])
        ]
        return {**self._data, "summary": summary, "sections": sections}

    def _supported(self, sentence: Mapping[str, Any]) -> bool:
        return any(fact in self._facts for fact in sentence.get("facts") or []) or any(
            quote.get("fragment") in self._fragments
            for quote in sentence.get("quotes") or []
            if isinstance(quote, dict)
        )

    def _nodes(self, nodes: Iterable[Node], part: str | None) -> list[Node]:
        safety = part in _SAFETY_PARTS
        kept = []
        for node in nodes:
            if "fact" in node and not safety and node["fact"] not in self._facts:
                continue
            shown = self._quote(node) if "quote" in node else dict(node)
            if shown is None:
                continue
            if "fact" in node and isinstance(node.get("fragments"), list):
                shown["fragments"] = [
                    place
                    for place in node["fragments"]
                    if (place in self._places if isinstance(place, int) else is_visible(str(place)))
                ]
            if node.get("items"):
                shown["items"] = self._nodes(node["items"], part)
                if not shown["items"] and not safety:
                    continue
            kept.append(shown)
        return kept

    def _quote(self, node: Node) -> Node | None:
        sha, text = str(node.get("fragment") or ""), str(node["quote"])
        room = EXCERPT_CHARS - self._quoted[sha]
        if sha not in self._fragments or room <= len(ELLIPSIS):
            return None
        if len(text) > room:
            text = text[: room - len(ELLIPSIS)].rsplit(" ", 1)[0] + ELLIPSIS
        self._quoted[sha] += len(text)
        return {**node, "quote": text}


def _node_lines(
    node: Node,
    depth: int,
    language: Language | None,
    places: Mapping[int, str],
    with_places: bool,
) -> list[str]:
    text = node_text(node, language, places, with_places)
    if "position" in node:
        line = f"{node['position']}. {text}"
    else:
        line = _INDENT[min(depth, len(_INDENT) - 1)] + text
    lines = [line]
    for child in node.get("items") or []:
        lines += _node_lines(child, depth + 1, language, places, with_places)
    return lines


def _section_lines(
    item: Section, language: Language | None, places: Mapping[int, str], with_places: bool
) -> list[str]:
    if item.get("text"):
        return [str(item["text"])]
    if item.get("terms"):
        terms = [str(term) for term in item["terms"]]
        return [
            _label(
                "conversation.knowledge_dossier_properties",
                language,
                count=len(terms),
                names=", ".join(terms),
            )
        ]
    lines = [str(item.get("title") or "")]
    if item.get("note"):
        lines.append(str(item["note"]))
    for node in item.get("items") or []:
        lines += _node_lines(node, 0, language, places, with_places)
    return lines


# A dossier's text: the title, the summary, the sections and the counts, a blank line between
# them, in the language's labels (Romanian without diacritics, as stored, the paths verbatim); a
# body that is not a dossier's JSON is returned as it is. Without `with_places` a fact names only
# the count of its fragments, not their places: the report's prompt (plan 8.1) has no use for them
# and must not take them for citable sources.
def render_text(
    body: str,
    language: Language | None = None,
    with_places: bool = True,
    visible: VisibleSources | None = None,
    exclude: Collection[str] = (),
) -> str:
    """`visible`, outside the full source scope, leaves out what rests on other sources;
    `exclude` the sections of these parts."""
    data = parse(body)
    if data is None:
        return body
    if visible is not None:
        data = _Visible(data, visible).body()
    places = {
        int(place["id"]): str(place["path"])
        for place in data.get("fragments") or []
        if isinstance(place, dict) and "id" in place
    }
    lines = [str(data.get("title") or "")]
    for part in data.get("summary") or []:
        lines += ["", str(part.get("title") or "")]
        lines += [f"- {sentence.get('text', '')}" for sentence in part.get("sentences") or []]
    for item in data.get("sections") or []:
        if item.get("part") not in exclude:
            lines += ["", *_section_lines(item, language, places, with_places)]
    if data.get("counts"):
        lines += ["", str(data["counts"])]
    return "\n".join(lines)


# A dossier's title, then every sentence of its summary (the model's "In short"), one per line,
# whole; a dossier without one, or any other item: the first `max_chars` characters of its text.
def summary_text(body: str, max_chars: int | None = None) -> str:
    data = parse(body)
    sentences = [
        str(sentence.get("text") or "").strip()
        for part in (data or {}).get("summary") or []
        for sentence in part.get("sentences") or []
    ]
    sentences = [sentence for sentence in sentences if sentence]
    if data is not None and sentences:
        return "\n".join([str(data.get("title") or ""), *sentences]).strip()
    return render_text(body)[:max_chars]


# The text a knowledge item is embedded by. A condition's dossier, which the messages without a
# condition are routed to (knowledge_report): its names, then the facts of what it causes and what
# it is. On 60 messages that name no condition this found 27 at the routing threshold, the summary
# 20. Any other item: summary_text().
def embedding_text(body: str, max_chars: int | None = None) -> str:
    data = parse(body)
    names = [str(name) for name in (data or {}).get("names") or []]
    if data is None or not names:
        return summary_text(body, max_chars)
    groups = [
        node
        for item in data.get("sections") or []
        if item.get("part") == "about"
        for node in item.get("items") or []
    ]
    facts = [
        str(fact.get("text") or "")
        for group in _ROUTING_GROUPS
        for node in groups
        if node.get("group") == group
        for fact in node.get("items") or []
    ]
    return "\n".join([names[0], ", ".join(names[1:]), *facts])[:max_chars]
