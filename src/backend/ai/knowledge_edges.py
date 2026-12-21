"""The edges of the facts' graph (plan 2026-12-14, F2): what a fact says as a step of a mechanism.

Pure functions (the prompts are the only files read). A fact keeps its relation; the edge it makes has
its own, after the kinds of its two nodes (knowledge_node_kinds). A use of a process is
`stimulates`, `inhibits` or, when its sentences do not say which way, `acts_on`; a use of an organ is
`acts_on`, of a microbe `acts_against`. A condition's `causes` is `symptom_of`, turned around, when
the other end is its symptom, `raises` or `lowers` when the words say which way it moves a process,
and `affects` when they do not or the other end is an organ; a microbe's cause of a condition stays
`causes`. The warnings, the interactions, the other causes and everything about
people make no edge: their facts stay, with the reason in `edge_rejected`, and the levels read the
warnings from the facts (KnowledgeRepository.safety_facts). `form_of` comes from the names alone.

What the words do not settle (which way, symptom or complication) is asked of the level's local model
with a closed answer: `build_edges` returns the open questions, then takes their answers.
Several facts may say one edge ("scaderea colesterolului", "colesterol"): it counts them together.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from backend.ai.herb_index_catalog import normalize_herb_name
from backend.ai.knowledge_consolidation import EMPTY_TERMS, Edge, Fact, is_unlinked
from backend.ai.knowledge_node_kinds import (
    BETTER,
    DOWN,
    NEUTRAL,
    TYPED_KINDS,
    UP,
    DirectedName,
)
from backend.ai.knowledge_relations import POSITIVE_RELATIONS, SAFETY_RELATIONS
from backend.ai.knowledge_text import mentions, root_key
from backend.core.language import Language, read_prompt

_PROMPTS = Path(__file__).resolve().parent / "prompts"
STIMULATES, INHIBITS, ACTS_ON = "stimulates", "inhibits", "acts_on"
ACTS_AGAINST, SYMPTOM_OF, AFFECTS, FORM_OF = "acts_against", "symptom_of", "affects", "form_of"
# A condition's move of a process, when the words say which way (plan 2026-12-15, D8): a product
# that moves the same process the other way is a mechanism for that condition (the links, pattern
# M).
RAISES, LOWERS = "raises", "lowers"
# The relations that make no edge of their own (a microbe's `causes` excepted, B1).
REMOVED_RELATIONS = SAFETY_RELATIONS | {"causes"}
RELATION_REMOVED, PERSON_REJECTED = "relation_removed", "person"
_OPPOSITE = {STIMULATES: INHIBITS, INHIBITS: STIMULATES, RAISES: LOWERS, LOWERS: RAISES}

# --- Which way a use moves a process (4.3) ---------------------------------------------------

# The words that move what they are next to, normalized; `_HOLD` is a move that is kept from
# happening ("impiedica scaderea"). A noun may also name what the remedy is for ("util in scaderea
# apetitului"), so it counts alone only for a value that moves the way remedies are asked to.
_UP_WORDS = (
    r"stimul\w*|creste|cresc|creasca|crescand|mareste|maresc|activeaza"
    r"|activarea|amplifica|sporeste|sporesc|sporirea|intensifica|accelereaza|favorizeaza"
    r"|favorizarea|imbunatat\w*|intareste|intaresc|intarirea|tonifi\w*|restabil\w*|reface"
    r"|refacerea|ridica|faciliteaza|facilitarea|usureaza|inlesneste|promoveaza|deschide"
)
_DOWN_WORDS = (
    r"reduce|reduc|reduca|reducand|scade|scad|scada|scazand|diminueaza|micsoreaza|inhib\w*|blocheaza"
    r"|blocarea|incetin\w*|suprim\w*|coboara|coborarea|taie|atenueaza|opreste|oprirea|franeaza"
    r"|limiteaza|calmeaza"
)
_UP_NOUNS = r"cresterea|cresterii|crestere|marirea"
_DOWN_NOUNS = (
    r"scaderea|scaderii|scadere|reducerea|reducerii|reducere|diminuarea|diminuarii|micsorarea"
)
_HOLD_WORDS = r"impiedica|previn\w*|prevenirea|evita|combate\w*|contracareaza|corecteaza"
_EVEN_WORDS = r"regl\w*|echilibr\w*|normaliz\w*|stabiliz\w*|mentin\w*|control\w*|influenteaza"
_MOVES = re.compile(
    rf"\b(?:(?P<up>{_UP_WORDS})|(?P<down>{_DOWN_WORDS})|(?P<hold>{_HOLD_WORDS})"
    rf"|(?P<even>{_EVEN_WORDS})|(?P<upn>{_UP_NOUNS})|(?P<downn>{_DOWN_NOUNS}))\b"
)
_DENIED = re.compile(r"\b(?:nu|fara)\s(?:\w+\s){0,2}$")
# Letters between a move and the process it moves, and between two moves said one of the other.
MOVE_DISTANCE = 45
MOVES_DISTANCE = 18
# The values a remedy is recommended for when they are too high: "ajuta la scaderea colesterolului"
# lowers it, while "util in scaderea imunitatii" is said of a decline, which the words do not tell.
_LOWERED = re.compile(
    r"^(?:colesterol|triglicerid|glicemi|glucoz|tensiun|presiun|greutat|grasim|lipid|homocistein"
    r"|acid\w* uric|aciditat|uree|creatinin|puls|temperatur|ldl)"
)
# The processes that are themselves a help ("vindecarea ranilor", "eliminarea toxinelor"): a use of one
# that reads as lowering it is a misreading ("reduce inflamatia si ajuta digestia"; "distruge radicalii
# liberi" eliminates them): the words alone do not decide it, and the model's "down" is no direction.
_HELPFUL = re.compile(
    r"^(?:vindec|elimin|curat|curati|detoxif|regener|refac|repar|formar|asimil|absorb|digest"
    r"|cicatriz|oxigen|hidrat|memor|functi|eficien|cheal|chel|indepart|inlatur|crestere|crescand|cresterand"
    r"|acuit|imunit|proces|vedere|coagul|peristalt|diurez|tranzit)"
)


def _move_before(text: str, at: int, lowered: bool) -> str | None:
    """The direction the words right before a mention give it, composed over two moves said one of
    the other ("impiedica scaderea X" is up), or None."""
    moves = [match for match in _MOVES.finditer(text, 0, at)]
    if (
        not moves
        or at - moves[-1].end() > MOVE_DISTANCE
        or _DENIED.search(text[: moves[-1].start()])
    ):
        return None
    last = moves[-1]
    before = moves[-2] if len(moves) > 1 else None
    joined = before is not None and last.start() - before.end() <= MOVES_DISTANCE
    if last.group("even"):
        return NEUTRAL
    if last.group("hold"):
        return None
    way = UP if last.group("up") or last.group("upn") else DOWN
    if joined and before is not None:
        if before.group("hold") or before.group("down"):
            return _turned(way)
        if before.group("up"):
            return way
    if (last.group("upn") and lowered) or (last.group("downn") and not lowered):
        return None
    return way


def worded_direction(name: str, sentences: Iterable[str]) -> str | None:
    """The way the sentences say the process `name` is moved: the one most mentions give, None when
    none does or they disagree evenly."""
    words = normalize_herb_name(name).split()
    lowered = bool(_LOWERED.match(" ".join(words)))
    votes: Counter[str] = Counter()
    for sentence in dict.fromkeys(sentences):
        text = normalize_herb_name(sentence)
        found = {_move_before(text, at, lowered) for at in mentions(words, text)} - {None}
        if len(found) == 1:
            votes[str(found.pop())] += 1
    ranked = votes.most_common(2)
    if not ranked or (len(ranked) > 1 and ranked[0][1] == ranked[1][1]):
        return None
    return ranked[0][0]


def _turned(direction: str) -> str:
    return {UP: DOWN, DOWN: UP}.get(direction, direction)


# Everything that decides a worded direction, for the hash of the levels that check it.
def direction_constants() -> list[object]:
    return [_MOVES.pattern, _DENIED.pattern, _LOWERED.pattern, MOVE_DISTANCE, MOVES_DISTANCE]


# --- What a condition's cause is (4.4) -------------------------------------------------------

_SYMPTOM_PHRASE = re.compile(
    r"\b(?:se manifesta (?:\w+ ){0,2}prin|se caracterizeaza (?:\w+ ){0,2}prin|simptom\w*"
    r"|semne|semnele|semn al|manifestari\w*|se insoteste de|insotit\w* de)\b"
)


def worded_symptom(subject: str, obj: str, sentences: Iterable[str]) -> bool:
    """Whether a sentence names the condition, then a symptom phrase, then the other end."""
    for sentence in sentences:
        text = normalize_herb_name(sentence)
        subjects = mentions(normalize_herb_name(subject).split(), text)
        objects = mentions(normalize_herb_name(obj).split(), text)
        for phrase in _SYMPTOM_PHRASE.finditer(text):
            if min(subjects, default=len(text)) <= phrase.end() + MOVE_DISTANCE and any(
                at >= phrase.end() for at in objects
            ):
                return bool(subjects) and min(subjects) < max(objects)
    return False


# --- The questions to the local model --------------------------------------------------------

DIRECTION, SYMPTOM, AFFECT = "direction", "symptom", "affects"
QUESTION_KINDS = (DIRECTION, SYMPTOM, AFFECT)
_QUESTION_PROMPTS = {
    DIRECTION: _PROMPTS / "knowledge_edge_direction_system.md",
    SYMPTOM: _PROMPTS / "knowledge_edge_symptom_system.md",
    AFFECT: _PROMPTS / "knowledge_edge_affects_system.md",
}
_ANSWERS: Mapping[str, tuple[str, tuple[str, ...]]] = {
    DIRECTION: ("direction", (UP, DOWN, "unclear")),
    SYMPTOM: ("link", ("symptom", "complication", "reversed", "other")),
    AFFECT: ("link", ("affects", "other")),
}
QUESTION_SENTENCES = 3
QUESTION_SENTENCE_CHARS = 300
MAX_OUTPUT_TOKENS = 24


@dataclass(frozen=True)
class Question:
    """One closed question about one fact's edge; the same message is asked once."""

    kind: str
    message: str

    @property
    def key(self) -> str:
        return _sha256([self.kind, self.message])


def _sha256(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


def question_prompt(kind: str, language: Language) -> str:
    return read_prompt(_QUESTION_PROMPTS[kind], language)


def question_schema(kind: str) -> dict[str, Any]:
    name, answers = _ANSWERS[kind]
    return {
        "type": "object",
        "properties": {name: {"type": "string", "enum": list(answers)}},
        "required": [name],
        "additionalProperties": False,
    }


def question_sha256(kind: str, language: Language) -> str:
    return _sha256([question_prompt(kind, language), question_schema(kind)])


def parse_answer(kind: str, content: str) -> str:
    """The model's answer; anything unreadable is the kind's last answer, which makes no claim."""
    name, answers = _ANSWERS[kind]
    try:
        answer = json.loads(content).get(name)
    except (ValueError, AttributeError):
        return answers[-1]
    return answer if answer in answers else answers[-1]


def _question(kind: str, first: str, second: str, sentences: Iterable[str]) -> Question:
    labels = ("Remedy", "Process") if kind == DIRECTION else ("A", "B")
    shown = list(
        dict.fromkeys(" ".join(text.split())[:QUESTION_SENTENCE_CHARS] for text in sentences)
    )
    lines = [f"{labels[0]}: {first}", f"{labels[1]}: {second}", "Sentences:"]
    lines += [f"- {text}" for text in shown[:QUESTION_SENTENCES] if text]
    return Question(kind, "\n".join(lines))


# --- The edges -------------------------------------------------------------------------------


@dataclass
class EdgeBuild:
    """The facts with their edge's attributes, the edges and the questions still open."""

    facts: list[Fact]
    edges: list[Edge]
    questions: list[Question] = field(default_factory=list)


def _kind(key: str) -> str:
    return key.split(":", 1)[0]


def _name(key: str) -> str:
    return key.split(":", 1)[1]


@dataclass
class _Builder:
    directed: Mapping[str, DirectedName]
    answers: Mapping[str, str]
    questions: dict[str, Question] = field(default_factory=dict)

    def _ask(self, question: Question) -> str | None:
        answer = self.answers.get(question.key)
        if answer is None:
            self.questions[question.key] = question
        return answer

    # A use of a process: the direction the name holds, the one its sentences word, or the
    # model's. A name that says a decline of something good, or a rise of something recommended
    # against when high, is what the remedy is for, not what it does: the model decides.
    def _moved(self, fact: Fact, process: str, way: str | None) -> str:
        prevents = fact.attributes["relation"] == "prevents"
        worded = worded_direction(process, fact.statements)
        helpful = not prevents and bool(_HELPFUL.match(process))
        found: str | None = None if helpful and worded == DOWN else worded
        if way in (UP, DOWN, BETTER):
            own = UP if way == BETTER else str(way)
            lowered = bool(_LOWERED.match(process))
            if prevents:
                found = _turned(own)
            elif (own == DOWN) == lowered:
                found = own
            else:
                found = None
        elif way == NEUTRAL:
            found = NEUTRAL
        elif prevents and worded is not None:
            # "previne cresterea tensiunii": the sentence's own "previne" is already composed.
            found = worded
        if found is None:
            found = self._ask(
                _question(DIRECTION, str(fact.attributes["subject"]), process, fact.statements)
            )
            if found == DOWN and helpful:
                found = None
        return {UP: STIMULATES, DOWN: INHIBITS}.get(found or "", ACTS_ON)

    def _use(self, fact: Fact, src: str, relation: str, dst: str) -> tuple[str, str, str] | str:
        if _kind(src) in TYPED_KINDS:
            return "signature"
        named = self.directed.get(_name(dst)) if is_unlinked(dst) else None
        if named is not None:
            kind = _kind(named.key)
            if kind == "process":
                return src, self._moved(fact, _name(named.key), named.direction), named.key
            if kind == "organ" and named.direction != DOWN:
                return src, ACTS_ON, named.key
            # Less of a complaint is a use for the complaint ("reducerea durerii").
            if (
                kind in ("symptom", "condition")
                and named.direction in (DOWN, BETTER)
                and relation == "helps"
            ):
                return src, relation, named.key
            return src, relation, dst
        kind = _kind(dst)
        if kind == "process":
            return src, self._moved(fact, _name(dst), None), dst
        if kind == "organ":
            return src, ACTS_ON, dst
        if kind == "microbe":
            return src, ACTS_AGAINST, dst
        return src, relation, dst

    # Which way a condition moves a process: the direction a name made of one holds ("cresterea
    # colesterolului"), or the one its sentences word ("artrita creste inflamatia"); `affects`, as
    # before, when the words do not say it (plan 2026-12-15, D8). An organ has no direction.
    def _moves(self, fact: Fact, process: str, way: str | None) -> str:
        if way not in (UP, DOWN):
            way = worded_direction(process, fact.statements)
        return {UP: RAISES, DOWN: LOWERS}.get(way or "", AFFECTS)

    def _cause(self, fact: Fact, src: str, dst: str) -> tuple[str, str, str] | str:
        source, target = _kind(src), _kind(dst)
        if source == "microbe" and target == "condition":
            return src, "causes", dst
        way: str | None = None
        named = (
            self.directed.get(_name(dst)) if source == "condition" and is_unlinked(dst) else None
        )
        if named is not None and _kind(named.key) in ("organ", "process"):
            dst, target, way = named.key, _kind(named.key), named.direction
        if source == "condition" and target in ("organ", "process"):
            question = _question(
                AFFECT, str(fact.attributes["subject"]), _name(dst), fact.statements
            )
            if self._ask(question) != "affects":
                return RELATION_REMOVED
            relation = AFFECTS if target == "organ" else self._moves(fact, _name(dst), way)
            return src, relation, dst
        if source == "condition" and target in ("symptom", "condition"):
            subject, obj = str(fact.attributes["subject"]), str(fact.attributes["object"])
            if worded_symptom(subject, obj, fact.statements):
                return dst, SYMPTOM_OF, src
            if self._ask(_question(SYMPTOM, subject, obj, fact.statements)) == "symptom":
                return dst, SYMPTOM_OF, src
        return RELATION_REMOVED

    def edge_of(self, fact: Fact) -> tuple[str, str, str] | str:
        """The edge (src, relation, dst) of an accepted fact, or why it makes none."""
        src, dst = str(fact.attributes["src_key"]), str(fact.attributes["dst_key"])
        relation = str(fact.attributes["relation"])
        if relation == "causes":
            return self._cause(fact, src, dst)
        if relation in REMOVED_RELATIONS:
            return RELATION_REMOVED
        if "population" in (_kind(src), _kind(dst)):
            return PERSON_REJECTED
        if relation in POSITIVE_RELATIONS:
            return self._use(fact, src, relation, dst)
        return src, relation, dst


def _merged(key: tuple[str, str, str], facts: Sequence[Fact]) -> Edge:
    """One edge of every fact that says it, the best supported first."""
    ordered = sorted(
        facts,
        key=lambda f: (-f.attributes["weight"], -f.attributes["support_count"], f.key),
    )
    books: dict[str, float] = {}
    against: dict[str, float] = {}
    for fact in ordered:
        books.update(fact.books)
        against.update(fact.against_books)
    return Edge(
        *key,
        support_count=sum(int(fact.attributes["support_count"]) for fact in ordered),
        against_count=sum(int(fact.attributes["against_count"]) for fact in ordered),
        document_count=len({document for fact in ordered for document in fact.documents}),
        weight=round(sum(books.values()), 3),
        against_weight=round(sum(against.values()), 3),
        fact_keys=tuple(fact.key for fact in ordered),
    )


def build_edges(
    facts: Iterable[Fact],
    directed: Mapping[str, DirectedName],
    answers: Mapping[str, str],
    general: Mapping[str, str] | None = None,
) -> EdgeBuild:
    """The edges of the accepted facts. `directed` holds the names made of a direction and a
    process; `answers` the model's, by Question.key (a missing one counts as unclear and is
    returned in `questions`); `general` the catalog names a longer name may be a form of, by root
    (form_edges), None for no `form_of`."""
    builder = _Builder(directed, answers)
    marked: list[Fact] = []
    groups: dict[tuple[str, str, str], list[Fact]] = {}
    for fact in facts:
        if not fact.accepted:
            marked.append(fact)
            continue
        found = builder.edge_of(fact)
        if not isinstance(found, str) and found[0] == found[2]:
            found = "signature"
        if isinstance(found, str):
            marked.append(replace(fact, attributes={**fact.attributes, "edge_rejected": found}))
            continue
        groups.setdefault(found, []).append(fact)
        marked.append(replace(fact, attributes={**fact.attributes, "edge_relation": found[1]}))
    edges = {key: _merged(key, members) for key, members in groups.items()}
    # The two ways of one process against each other (4.3, point 5).
    for (src, relation, dst), edge in list(edges.items()):
        other = edges.get((src, _OPPOSITE.get(relation, ""), dst))
        if other is not None:
            edges[(src, relation, dst)] = replace(
                edge,
                against_count=edge.against_count + len_support(groups, other),
                against_weight=round(edge.against_weight + other.weight, 3),
            )
    rows = list(edges.values())
    if general is not None:
        rows += form_edges(rows, general)
    rows.sort(key=lambda edge: (edge.src_key, edge.relation, edge.dst_key))
    return EdgeBuild(marked, rows, list(builder.questions.values()))


def len_support(groups: Mapping[tuple[str, str, str], Sequence[Fact]], edge: Edge) -> int:
    members = groups[(edge.src_key, edge.relation, edge.dst_key)]
    return sum(int(fact.attributes["support_count"]) for fact in members)


# --- form_of: a name that is a general name with a qualifier (4.4) ----------------------------

# The words that make a longer name something else than a form of the shorter one.
_NO_FORM = frozenset("lipsa fara anti dupa si sau nu contra post non".split())
_FORM_KINDS = TYPED_KINDS | {"term"}


def form_edges(edges: Iterable[Edge], general: Mapping[str, str]) -> list[Edge]:
    """`form_of` from the names of the graph's own nodes: a name that starts with a whole general
    name (a catalog entry, or another typed node) and adds a qualifier is a form of the longest such
    name. It has no fact, no book and no weight: it is never evidence."""
    nodes = {key for edge in edges for key in (edge.src_key, edge.dst_key)}
    known = {
        root_key(_name(key)): key
        for key in sorted(nodes)
        if _kind(key) in TYPED_KINDS and _name(key) not in EMPTY_TERMS
    }
    known.update(general)
    found: list[Edge] = []
    for key in sorted(nodes):
        if _kind(key) not in _FORM_KINDS:
            continue
        words = _name(key).split()
        if _NO_FORM & set(words):
            continue
        for size in range(len(words) - 1, 0, -1):
            target = known.get(root_key(" ".join(words[:size])))
            # A red eye is no form of the eye: only a condition's name takes other kinds.
            if target is not None and target != key and _kind(target) in (_kind(key), "condition"):
                found.append(Edge(key, FORM_OF, target, 0, 0, 0, 0.0))
                break
    return found
