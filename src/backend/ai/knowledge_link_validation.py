"""The deterministic validation of the links (plan 6.5): no model, the last word on a candidate.

Pure functions. The checks of 6.2-6.3 hold the model's text to the graph; these hold the graph's
edges to their quotes, which every earlier check took for granted. An edge enters a path only when
one of its passages names its object and the passage or its fragment's section path names its
subject (anchoring), when a cause, or the direction of a process, is not stated the other way round
(direction), when no
passage denies it near its object (negation, for every relation) and, for an `interacts` edge, when
the passage words a risk rather than a synergy; a `contains` edge from a nutrient to a food or from a
product to a preparation is read backwards ("bor contine nuci"). A candidate is robust when it keeps a valid path
whichever book is left out; a single-source one is labelled and ranked after the robust ones. Later
index windows naming a hypothesis' product and condition confirm or contradict it (check 6).
The checks are lexical: they read the usual wordings, not every sentence. Their phrases and
thresholds are part of the links' hash.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from backend.ai.herb_index_catalog import normalize_herb_name
from backend.ai.knowledge_consolidation import (
    CONDITIONAL,
    CONDITIONAL_SPAN,
    CONSTITUENT_CATEGORIES,
    NEGATION,
    NEGATION_DISTANCE,
)
from backend.ai.knowledge_edges import direction_constants, worded_direction
from backend.ai.knowledge_relations import SAFETY_RELATIONS
from backend.ai.knowledge_text import MIN_WORD_LETTERS, PREFIX_LETTERS

# The relations whose edges must be anchored in a passage (6.5, check 2): a cause, an interaction
# and the safety relations, where the E11a gate found its false paths and where a precaution is
# worded. On the other relations an edge whose passages do not name both ends is kept, labelled:
# its subject is often only implied ("Planta…", a chapter on another species) or paraphrased
# (gate of E11c: 17 of 30 such rejections were true facts); it never carries a path alone.
# `symptom_of` is a cause read from its effect: the condition causes the symptom.
SYMPTOM_OF = "symptom_of"
CAUSE_RELATIONS = frozenset({"causes", "affects", "raises", "lowers", SYMPTOM_OF})
# The relations that say which way a process goes (plan 2026-12-14): a passage that words the other
# way rejects the edge.
MOVE_RELATIONS: Mapping[str, str] = {"stimulates": "up", "inhibits": "down"}
STRICT_RELATIONS = CAUSE_RELATIONS | SAFETY_RELATIONS
# Bumped when a check changes meaning (it is part of the links' hash with the phrases below).
VALIDATION_VERSION = 5
# The catalog categories a nutrient cannot contain (plan 2026-12-12, N): "manganul contine seminte"
# is a list of the foods that contain manganese, read backwards.
FOOD_CATEGORIES = frozenset({"plante medicinale", "fructe", "legume", "cereale", "seminte"})
# The unlinked nodes a nutrient cannot contain either: foods, supplements and enzymes that hold it
# ("magneziu contine Ultra Nails", "vitamina B3 contine pui"), whichever of these kinds the facts gave.
NUTRIENT_REVERSED_KINDS = frozenset({"term", "constituent", "drug"})
# A preparation that a product "contains" is one the product goes into ("sulfina contine ceai
# ierburile vietii"), read by the first word of its name.
PREPARATION_NAMES = re.compile(
    r"^(?:ceai\w*|comprimat\w*|capsul\w*|tinctur\w*|sirop\w*|alifi\w*|unguent\w*|crem\w*|pilul\w*"
    r"|tablet\w*|formul\w*|amestec\w*|supliment\w*|extract\w*|infuzi\w*|decoct\w*|macerat\w*|tonicul\w*"
    r"|pulber\w*|retet\w*|preparat\w*|teas?|tinctures?|syrups?|ointments?|creams?|capsules?"
    r"|infusions?|decoctions?|mixtures?|supplements?|powders?)\b"
)
# A name's word is found by its first letters in the text's words (PREFIX_LETTERS, inflection:
# "gutei" for "guta"); words shorter than MIN_WORD_LETTERS ("de", "la") are ignored, a name of only
# short words must match whole. A word in the text may also be a shorter form of the name's.
MIN_SHORT_FORM = 4
SHORT_FORM_LETTERS = 3
# The denials of 3.3 extended to every relation (6.5, check 5): a property, a constituent, a cause or
# an interaction denied near its object.
EXTENDED_NEGATION = re.compile(
    r"\b(?:"
    r"nu (?:contine|contin|are|au) (?:proprietati|actiune|actiuni|efect|efecte)?"
    r"|nu (?:provoaca|cauzeaza|duce la|determina|produce|interactioneaza)"
    r"|does not (?:contain|cause|interact)|do not (?:contain|cause|interact)"
    r")\b"
)
# An object named only as absent ("se poate substitui cu cascara daca nu exista constipatie"): the
# passage states no use of it. Read right before the object, conditional or not.
ABSENCE = re.compile(
    r"\b(?:nu exista|nu prezinta|in absenta|fara a li se face|fara riscul de|fara a provoca"
    r"|fara sa provoace|in the absence of|without any|without causing|without the risk of)\b"
)
ABSENCE_DISTANCE = 20
# Check 3, the direction of `causes` (C causes B: the condition, then its symptom or effect). A
# forward phrase between C and B ("C provoaca B"), a passive one between B and C ("B cauzat de C")
# or a symptom word ("simptomele C sunt B", "B, simptom al C") state it; the reverse order states
# the opposite.
FORWARD_CAUSE = re.compile(
    r"\b(?:provoaca|provoca|cauzeaza|duce la|conduce la|determina|genereaza|declanseaza"
    r"|se manifesta prin|se caracterizeaza prin|se insoteste de|insotita de|insotit de"
    r"|produce|pot aparea|poate aparea|apare|apar|prezinta|da senzatie de"
    r"|causes?|leads? to|results? in|triggers?|manifests? as|is characterized by)\b"
)
BACKWARD_CAUSE = re.compile(
    r"\b(?:cauzat|cauzata|cauzate|cauzati|provocat|provocata|provocate|provocati|determinat"
    r"|determinata|determinate|declansat|declansata|declansate|produs de|produsa de|produse de"
    r"|din cauza|datorita|datorata|datorat|ca urmare a|in urma|caused by|due to|because of"
    r"|results? from|triggered by)\b"
)
SYMPTOM_WORDS = re.compile(r"\b(?:simptom\w*|semn|semne|semnele|manifestar\w*|symptoms?|signs?)\b")
# Check 5 at pattern W: an `interacts` passage must word a risk, not a synergy ("seleniu interacts
# vitamina E" was mostly "impreuna cu"). Risk wins when both appear.
RISK_WORDS = re.compile(
    r"\b(?:scade|scad|reduce|reduc|diminueaza|anuleaza|inhiba|blocheaza|potenteaza|amplifica"
    r"|creste efectul|cresc efectul|intensifica efectul|risc|riscul|riscuri|pericol|periculos"
    r"|periculoasa|nu se asociaza|nu se combina|nu se administreaza|evitati|evita|evitata"
    r"|interfera|interfereaza|afecteaza absorbtia|afecta absorbtia|impiedica absorbtia"
    r"|contraindicat|contraindicata|contraindicate|toxic|toxica|toxicitate|sangerar\w*"
    r"|decreases?|reduces?|inhibits?|potentiates?|risks?|avoid|interferes?|impairs?|toxicity)\b"
)
SYNERGY_WORDS = re.compile(
    r"\b(?:impreuna cu|in combinatie cu|combinat cu|combinata cu|asociat cu|asociata cu"
    r"|sinergic|sinergica|sinergie|ajuta absorbtia|creste absorbtia|favorizeaza absorbtia"
    r"|actioneaza cu|together with|in combination with|synergy|synergistic|enhances? absorption"
    r"|works with)\b"
)
# Check 6: a later window naming the product and the condition supports a hypothesis with a use
# word and no denial near the condition; a contradiction word or a denial contradicts it.
SUPPORT_WORDS = re.compile(
    r"\b(?:ajuta|ajuta la|util|utila|utile|recomandat|recomandata|recomandate|se recomanda"
    r"|trateaza|vindeca|amelioreaza|calmeaza|combate|eficient|eficienta|benefic|benefica"
    r"|indicat|indicata|indicate|folosit|folosita|folosite|se foloseste|se folosesc"
    r"|se administreaza|helps?|treats?|used for|recommended|effective|relieves?|beneficial)\b"
)
CONTRADICTION_WORDS = re.compile(
    r"\b(?:contraindicat|contraindicata|contraindicate|nu se recomanda|evitati|agraveaza"
    r"|inrautateste|inrautatesc|worsens?|aggravates?|contraindicated|avoid)\b"
)
# Characters between a word of check 6 and the condition's mention: about a dozen words.
CONFIRMATION_DISTANCE = 80
DIRECTIONS = ("forward", "reversed", "undecided")
# Characters between a subject and an object mention around a cause phrase that votes.
DIRECTION_SPAN = 120


# A word split at a line end ("confu-\nzie") is joined again before the text is read.
_HYPHENATED = re.compile(r"(\w)-[ \t]*\r?\n\s*(\w)")


def normalized(text: str) -> str:
    return normalize_herb_name(_HYPHENATED.sub(r"\1\2", text))


@dataclass(frozen=True)
class Passage:
    """One passage an edge's fact cites (index text), the section path of its fragment, the
    fragment's hash and the passage's span in the fragment's text (-1 when unknown). A widened
    passage keeps the cited text in `cited`: only the names are looked for in the context; a denial,
    a risk or a synergy is read in what the fact cites ("Calciul actioneaza cu magneziul" stays a
    synergy whatever the next sentence says)."""

    text: str
    heading: str
    fragment: str = ""
    start: int = -1
    end: int = -1
    cited: str = ""

    @property
    def own(self) -> str:
        return self.cited or self.text


# A sentence ends at a period, question or exclamation mark before a space, or at an empty line; an
# OCR line break inside a sentence does not end it.
SENTENCE_END = re.compile(r"[.!?](?=\s)|\n[ \t]*\n")
# How far a passage is widened on each side, at most.
MAX_CONTEXT_CHARS = 300
# The whole sentences before the passage's own that are read with it.
SENTENCES_BEFORE = 1


# The passage widened to its whole sentence in the fragment: the facts cite sentences as their
# splitter cut them, and on OCR pages a cited "sentence" is often one printed line ("Cu toate",
# "Acestea pot") whose subject or object stands on the next line (gate of E11c). A passage whose
# span does not match the fragment (another text, a fragment that left the index) stays as cited.
def in_sentence(passage: Passage, text: str | None) -> Passage:
    if not text or passage.start < 0 or text[passage.start : passage.end] != passage.text:
        return passage
    left_window = text[max(0, passage.start - MAX_CONTEXT_CHARS) : passage.start]
    ends = list(SENTENCE_END.finditer(left_window))
    # The sentence before too: "carenta poate provoca … cadere a parului" names its vitamin there.
    kept = ends[-1 - SENTENCES_BEFORE] if len(ends) > SENTENCES_BEFORE else None
    start = (
        passage.start - len(left_window) + kept.end()
        if kept is not None
        else max(0, passage.start - MAX_CONTEXT_CHARS)
    )
    right_window = text[passage.end : passage.end + MAX_CONTEXT_CHARS]
    found = SENTENCE_END.search(right_window)
    end = passage.end + (found.end() if found else len(right_window))
    return Passage(
        text[start:end].strip(), passage.heading, passage.fragment, start, end, passage.text
    )


# A fact's passages from one fragment read as one text: a statement cut over two cited sentences
# (a table row, a page's line breaks: "Triptofan | ..." then "-greata, dureri de stomac") still
# names both its ends.
def by_fragment(passages: Iterable[Passage]) -> list[Passage]:
    found: list[Passage] = []
    for passage in passages:
        last = found[-1] if found else None
        if last is not None and passage.fragment and passage.fragment == last.fragment:
            found[-1] = Passage(
                f"{last.text}\n{passage.text}",
                last.heading,
                last.fragment,
                last.start,
                passage.end,
                f"{last.own}\n{passage.own}",
            )
        else:
            found.append(passage)
    return found


class Names:
    """Every name of a node as the texts are searched: a catalog key by its catalog names (the
    linker's normalized terms), a term by its own name."""

    def __init__(self, catalog_terms: Mapping[str, str]) -> None:
        self._catalog: dict[str, list[tuple[str, ...]]] = {}
        for term, key in catalog_terms.items():
            self._catalog.setdefault(key, []).append(tuple(term.split()))

    def of(self, key: str) -> list[tuple[str, ...]]:
        kind, _, name = key.partition(":")
        if kind in ("herb", "condition"):
            found = self._catalog.get(key)
            if found:
                return found
        words = tuple(normalized(name).split())
        return [words] if words else []


def _word_matches(word: str, token: str) -> bool:
    if len(word) >= PREFIX_LETTERS:
        if token.startswith(word[:PREFIX_LETTERS]):
            return True
        # A shorter form in the text ("boli" for "bolile"), at most SHORT_FORM_LETTERS shorter.
        return (
            len(token) >= MIN_SHORT_FORM
            and word.startswith(token)
            and (len(word) - len(token) <= SHORT_FORM_LETTERS)
        )
    return token == word or token.startswith(word)


class TokenIndex:
    """The words of one text by their first letters, to ask of many names whether mentions() finds
    them, without reading the whole text for each name (the links ask it of thousands of catalog
    names per window). The answer is the same as bool(mentions([name], text)): a token
    _word_matches only when it starts with the word's first MIN_SHORT_FORM letters (the whole word
    when shorter), since MIN_SHORT_FORM <= PREFIX_LETTERS, so only those tokens are tried."""

    def __init__(self, text: str) -> None:
        self._by_start: dict[str, list[str]] = {}
        for token in set(text.split()):
            for size in range(1, min(len(token), MIN_SHORT_FORM) + 1):
                self._by_start.setdefault(token[:size], []).append(token)
        self._found: dict[str, bool] = {}

    def _has(self, word: str) -> bool:
        found = self._found.get(word)
        if found is None:
            tokens = self._by_start.get(word[:MIN_SHORT_FORM], ())
            found = self._found[word] = any(_word_matches(word, token) for token in tokens)
        return found

    def mentions(self, name: Sequence[str]) -> bool:
        significant = [word for word in name if len(word) >= MIN_WORD_LETTERS] or list(name)
        return bool(significant) and all(self._has(word) for word in significant)


# The character positions (in the normalized text) where one of the names starts: each of its
# significant words is found among the text's words, the position being that of its first word.
def mentions(names: Sequence[tuple[str, ...]], text: str) -> list[int]:
    tokens = [(match.start(), match.group()) for match in re.finditer(r"\S+", text)]
    found: list[int] = []
    for name in names:
        significant = [word for word in name if len(word) >= MIN_WORD_LETTERS] or list(name)
        if not significant:
            continue
        first = [start for start, token in tokens if _word_matches(significant[0], token)]
        if not first:
            continue
        rest = significant[1:]
        if all(any(_word_matches(word, token) for _, token in tokens) for word in rest):
            found += first
    return sorted(set(found))


def _denied(text: str, at: Sequence[int]) -> bool:
    denials = [
        match.start()
        for pattern in (NEGATION, EXTENDED_NEGATION)
        for match in pattern.finditer(text)
        if not CONDITIONAL.search(text, max(0, match.start() - CONDITIONAL_SPAN), match.start())
    ]
    if any(abs(denial - mention) <= NEGATION_DISTANCE for denial in denials for mention in at):
        return True
    return any(
        0 <= mention - match.end() <= ABSENCE_DISTANCE
        for match in ABSENCE.finditer(text)
        for mention in at
    )


# Check 3 on one passage: votes of the cause phrases by where the two ends stand around them, each
# phrase only between a subject and an object mention at most DIRECTION_SPAN characters apart (a
# widened passage holds other sentences' phrases). The subject named only in the section path stands
# before the passage, at any distance.
def _direction(text: str, subject: Sequence[int], obj: Sequence[int]) -> str:
    def between(first: Sequence[int], second: Sequence[int], at: int) -> bool:
        return any(a < at < b and (a < 0 or b - a <= DIRECTION_SPAN) for a in first for b in second)

    forward = reversed_ = 0
    for match in FORWARD_CAUSE.finditer(text):
        at = match.start()
        if between(subject, obj, at):
            forward += 1
        elif between(obj, subject, at):
            reversed_ += 1
    for match in BACKWARD_CAUSE.finditer(text):
        at = match.start()
        if between(obj, subject, at):
            forward += 1
        elif between(subject, obj, at):
            reversed_ += 1
    if SYMPTOM_WORDS.search(text):
        forward += 1
    if forward > reversed_:
        return "forward"
    if reversed_ > forward:
        return "reversed"
    return "undecided"


@dataclass(frozen=True)
class EdgeVerdict:
    """What the passages of one edge's fact say about it."""

    anchored: bool
    negated: bool
    # For a cause: forward, reversed or undecided; for a process' direction: forward or reversed
    # when its passages word one; "" otherwise.
    direction: str = ""
    # Only for `interacts`: risk, synergy or none; "" otherwise.
    risk: str = ""
    # One of STRICT_RELATIONS: not anchored means rejected, not only labelled.
    strict: bool = False
    # Only for `contains`: read backwards (reversed_contains).
    contains_reversed: bool = False

    @property
    def usable(self) -> bool:
        return (
            (self.anchored or not self.strict)
            and not self.contains_reversed
            and not self.negated
            and self.direction != "reversed"
            and self.risk in ("", "risk")
        )

    def reasons(self) -> tuple[str, ...]:
        found = []
        if not self.anchored:
            found.append("not_anchored")
        if self.negated:
            found.append("negated")
        if self.direction == "reversed":
            found.append("reversed")
        if self.risk in ("synergy", "none"):
            found.append(f"interacts_{self.risk}")
        if self.contains_reversed:
            found.append("contains_reversed")
        return tuple(found)


# A `contains` edge read backwards: from a vitamin, a mineral or an amino acid to an unlinked node or
# to a food of the catalog (the other nutrients stay: "beta-caroten contine vitamina A"), or from any
# product to a preparation.
def reversed_contains(src: str, relation: str, dst: str, categories: Mapping[str, str]) -> bool:
    if relation != "contains":
        return False
    kind, _, name = dst.partition(":")
    if kind != "herb" and PREPARATION_NAMES.match(normalized(name)):
        return True
    return categories.get(src) in CONSTITUENT_CATEGORIES and (
        kind in NUTRIENT_REVERSED_KINDS or categories.get(dst) in FOOD_CATEGORIES
    )


def check_edge(
    src: str,
    relation: str,
    dst: str,
    passages: Iterable[Passage],
    names: Names,
    categories: Mapping[str, str],
) -> EdgeVerdict:
    """Checks 2, 3 and 5 on the passages of one edge: anchored when one passage names the object
    and itself or its section path the subject; the direction and the risk are read from the
    anchored passages (all of them when none is). A `symptom_of` edge is checked as what its
    passages say: the condition causes the symptom."""
    subject_names, object_names = names.of(src), names.of(dst)
    if relation == SYMPTOM_OF:
        subject_names, object_names = object_names, subject_names
    anchored_texts: list[tuple[str, list[int], list[int]]] = []
    texts: list[tuple[str, list[int], list[int]]] = []
    # What the passages themselves cite, read for denials, risks and synergies.
    own_texts: list[str] = []
    anchored_own: list[str] = []
    for passage in by_fragment(passages):
        own = normalized(passage.own)
        own_texts.append(own)
        text = normalized(passage.text)
        heading = normalized(passage.heading)
        obj = mentions(object_names, text)
        subject = mentions(subject_names, text)
        if not subject and mentions(subject_names, heading):
            subject = [-1]
        # An object named only in the section path ("Leucemie" over "suc din radacini de nalba
        # de padure", "Pentru durerea in gat" over a propolis passage): the chapter is its
        # context, when the passage names the subject.
        elif not obj and subject and mentions(object_names, heading):
            obj = [len(text) + 1]
        texts.append((text, subject, obj))
        # A cause named only in the section path anchors a `causes` edge only through a stated
        # direction ("Dispepsie" over "Tendinta de avort spontan, leucoree" states no cause).
        heading_only = subject == [-1]
        if (
            obj
            and subject
            and not (
                relation in CAUSE_RELATIONS
                and heading_only
                and _direction(text, subject, obj) != "forward"
            )
        ):
            anchored_texts.append((text, subject, obj))
            anchored_own.append(own)
    read = anchored_texts or texts
    read_own = anchored_own if anchored_texts else own_texts
    negated = any(_denied(own, mentions(object_names, own)) for own in read_own)
    direction = ""
    if relation in CAUSE_RELATIONS:
        votes = [_direction(text, subject, obj) for text, subject, obj in read]
        direction = (
            "reversed"
            if votes and all(vote == "reversed" for vote in votes)
            else "forward"
            if "forward" in votes
            else "undecided"
        )
    elif relation in MOVE_RELATIONS:
        worded = worded_direction(dst.partition(":")[2], read_own)
        if worded in MOVE_RELATIONS.values():
            direction = "forward" if worded == MOVE_RELATIONS[relation] else "reversed"
    risk = ""
    if relation == "interacts":
        joined = " ".join(read_own)
        risk = (
            "risk"
            if RISK_WORDS.search(joined)
            else "synergy"
            if SYNERGY_WORDS.search(joined)
            else "none"
        )
    return EdgeVerdict(
        bool(anchored_texts),
        negated,
        direction,
        risk,
        relation in STRICT_RELATIONS,
        reversed_contains(src, relation, dst, categories),
    )


# The verdict of every edge by its fact id; an edge whose fact cites no passage is not anchored.
# `categories` are the catalog products' (CatalogLinker.categories).
def check_edges(
    edges: Iterable[tuple[str, str, str, int]],
    passages: Mapping[int, Sequence[Passage]],
    names: Names,
    categories: Mapping[str, str],
    progress: Callable[[int, int], None] | None = None,
) -> dict[int, EdgeVerdict]:
    """Every edge's verdict by its fact; `progress` gets the edges checked and their number, for
    the popup."""
    listed = list(edges)
    verdicts: dict[int, EdgeVerdict] = {}
    for done, (src, relation, dst, fact_id) in enumerate(listed):
        if progress is not None:
            progress(done, len(listed))
        verdicts[fact_id] = check_edge(
            src, relation, dst, passages.get(fact_id, ()), names, categories
        )
    if progress is not None:
        progress(len(listed), len(listed))
    return verdicts


@dataclass(frozen=True)
class Leg:
    """One leg of a path: the alternatives that carry it, each a set of edges that must all
    survive (a direct edge alone; another product's term and use together)."""

    alternatives: tuple[tuple[frozenset[str], ...], ...]

    def survives(self, document: str) -> bool:
        return any(
            all(documents - {document} for documents in alternative)
            for alternative in self.alternatives
        )

    def documents(self) -> set[str]:
        return {
            document
            for alternative in self.alternatives
            for documents in alternative
            for document in documents
        }


# Check 4: a candidate is robust when every book it rests on can be left out and a path remains
# (each path a list of legs, each leg with its alternatives); a candidate without a book is not.
def robust(paths: Sequence[Sequence[Leg]]) -> bool:
    books = {document for legs in paths for leg in legs for document in leg.documents()}
    if not books:
        return False
    return all(any(all(leg.survives(book) for leg in legs) for legs in paths) for book in books)


@dataclass(frozen=True)
class Confirmation:
    """Check 6 on one window naming the product and the condition: supports, contradicts or says
    nothing about the use."""

    verdict: str
    text_sha256: str
    start: int
    end: int


def confirmation(window: str, condition_names: Sequence[tuple[str, ...]]) -> str:
    text = normalized(window)
    at = mentions(condition_names, text)
    if not at:
        return "silent"

    def near(pattern: re.Pattern[str]) -> bool:
        return any(
            abs(match.start() - mention) <= CONFIRMATION_DISTANCE
            for match in pattern.finditer(text)
            for mention in at
        )

    if near(CONTRADICTION_WORDS) or _denied(text, at):
        return "contradicts"
    if near(SUPPORT_WORDS):
        return "supports"
    return "silent"


class ConfirmationText:
    """One window read once for the confirmation of every condition asked of it (the links ask a
    window again for each pair that names it). confirmed() answers as confirmation(window, names):
    the normalized text, the names' positions as mentions() finds them (a token can match a word
    only when it starts with the word's first MIN_SHORT_FORM letters, see TokenIndex) and the cue
    words' positions, which do not depend on the condition, found once."""

    def __init__(self, window: str) -> None:
        self.text = normalized(window)
        self._all = [(match.start(), match.group()) for match in re.finditer(r"\S+", self.text)]
        # The tokens of each word's first letters, gathered when a word asks for them.
        self._by_start: dict[str, list[tuple[int, str]]] = {}
        self._starts: dict[str, list[int]] = {}
        self._denials: list[int] | None = None
        self._absences: list[int] | None = None

    def _tokens(self, word: str) -> list[tuple[int, str]]:
        start = word[:MIN_SHORT_FORM]
        found = self._by_start.get(start)
        if found is None:
            found = self._by_start[start] = [
                (position, token) for position, token in self._all if token.startswith(start)
            ]
        return found

    # mentions(names, self.text).
    def mentions(self, names: Sequence[tuple[str, ...]]) -> list[int]:
        found: list[int] = []
        for name in names:
            significant = [word for word in name if len(word) >= MIN_WORD_LETTERS] or list(name)
            if not significant:
                continue
            first = [
                start
                for start, token in self._tokens(significant[0])
                if _word_matches(significant[0], token)
            ]
            if not first:
                continue
            if all(
                any(_word_matches(word, token) for _, token in self._tokens(word))
                for word in significant[1:]
            ):
                found += first
        return sorted(set(found))

    def _pattern_starts(self, pattern: re.Pattern[str]) -> list[int]:
        found = self._starts.get(pattern.pattern)
        if found is None:
            found = self._starts[pattern.pattern] = [m.start() for m in pattern.finditer(self.text)]
        return found

    # _denied(self.text, at).
    def _denied(self, at: Sequence[int]) -> bool:
        if self._denials is None:
            text = self.text
            self._denials = [
                match.start()
                for pattern in (NEGATION, EXTENDED_NEGATION)
                for match in pattern.finditer(text)
                if not CONDITIONAL.search(
                    text, max(0, match.start() - CONDITIONAL_SPAN), match.start()
                )
            ]
            self._absences = [match.end() for match in ABSENCE.finditer(text)]
        if any(
            abs(denial - mention) <= NEGATION_DISTANCE for denial in self._denials for mention in at
        ):
            return True
        return any(
            0 <= mention - end <= ABSENCE_DISTANCE for end in self._absences or () for mention in at
        )

    # confirmation(window, condition_names).
    def confirmed(self, condition_names: Sequence[tuple[str, ...]]) -> str:
        at = self.mentions(condition_names)
        if not at:
            return "silent"

        def near(pattern: re.Pattern[str]) -> bool:
            return any(
                abs(start - mention) <= CONFIRMATION_DISTANCE
                for start in self._pattern_starts(pattern)
                for mention in at
            )

        if near(CONTRADICTION_WORDS) or self._denied(at):
            return "contradicts"
        if near(SUPPORT_WORDS):
            return "supports"
        return "silent"


# A hypothesis' status from the windows found: supported by support alone, contradicted by any
# contradiction (both lists kept, as a conflict of the facts), no evidence otherwise.
def verification_status(found: Iterable[Confirmation]) -> str:
    verdicts = {item.verdict for item in found}
    if "contradicts" in verdicts:
        return "contradicted"
    if "supports" in verdicts:
        return "supported"
    return "no_evidence"


# Everything that decides a verdict, for the links' hash.
def validation_constants() -> list[object]:
    return [
        VALIDATION_VERSION,
        direction_constants(),
        PREFIX_LETTERS,
        MIN_WORD_LETTERS,
        NEGATION.pattern,
        EXTENDED_NEGATION.pattern,
        NEGATION_DISTANCE,
        ABSENCE.pattern,
        ABSENCE_DISTANCE,
        sorted(STRICT_RELATIONS),
        sorted(CONSTITUENT_CATEGORIES),
        sorted(FOOD_CATEGORIES),
        sorted(NUTRIENT_REVERSED_KINDS),
        PREPARATION_NAMES.pattern,
        MIN_SHORT_FORM,
        SHORT_FORM_LETTERS,
        SENTENCE_END.pattern,
        MAX_CONTEXT_CHARS,
        SENTENCES_BEFORE,
        DIRECTION_SPAN,
        FORWARD_CAUSE.pattern,
        BACKWARD_CAUSE.pattern,
        SYMPTOM_WORDS.pattern,
        RISK_WORDS.pattern,
        SYNERGY_WORDS.pattern,
        SUPPORT_WORDS.pattern,
        CONTRADICTION_WORDS.pattern,
        CONFIRMATION_DISTANCE,
    ]
