"""The kinds of the level-3 nodes no catalog holds (plan 2026-12-14, F1): what a name is in the body.

Pure functions (the reviewed list and the prompt are the only files read). A name gets one kind in the
whole run, from the first that knows it: the catalog (a name that differs from an entry only by its
form is that entry), the reviewed list, the safe rules on its first word, then the level's local
model, asked once per name with a closed answer. Without any it keeps the kind of its role (`term`,
`constituent`, `drug`). A direction word ("scaderea colesterolului") is no part of a process: it is
taken out of the name (`directed`), which leaves the process and the way it goes.
A language without a list is not typed: its names keep the kinds of their roles.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.ai.herb_index_catalog import normalize_herb_name
from backend.ai.knowledge_text import word_starts
from backend.core.language import Language, read_prompt

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_node_kinds_system.md"
# The kinds a name may get here; `population` nodes are people and make no edge (A4), `other` keeps
# the kind of the name's role.
TYPED_KINDS = frozenset({"symptom", "process", "organ", "microbe"})
PERSON, OTHER, MICROBE = "person", "other", "microbe"
ANSWERS = (*sorted(TYPED_KINDS), PERSON, OTHER)
# The other lines of the reviewed list: the names whose form only looks like a catalog entry's, and
# the processes whose first word is a direction that belongs to them ("cresterea parului").
NOT_CATALOG, WHOLE = "not_catalog", "whole"
EXAMPLES = 3
EXAMPLE_CHARS = 220
MAX_OUTPUT_TOKENS = 24

# `better` raises a process and lessens a complaint ("ameliorarea somnului", "ameliorarea durerii").
# `plain` says nothing: "nivelul colesterolului" is the cholesterol.
UP, DOWN, NEUTRAL, BETTER, PLAIN = "up", "down", "neutral", "better", "plain"
# The first words that only say which way a process goes, or that it is kept in order.
_DIRECTIONS: Mapping[str, str] = {
    **dict.fromkeys(
        "cresterea crestere marirea marire stimularea stimulare activarea activare accelerarea"
        " accelerare intensificarea intarirea intarire sporirea"
        " favorizarea sustinerea tonifierea ridicarea".split(),
        UP,
    ),
    **dict.fromkeys(
        "scaderea scadere scade reducerea reducere diminuarea diminuare inhibarea inhibitia"
        " blocarea incetinirea suprimarea micsorarea atenuarea calmarea calmare coborarea"
        " combaterea oprirea".split(),
        DOWN,
    ),
    **dict.fromkeys("nivelul nivelului nivel nivelurile niveluri".split(), PLAIN),
    **dict.fromkeys("imbunatatirea imbunatatire ameliorarea ameliorare".split(), BETTER),
    **dict.fromkeys(
        "reglarea reglare echilibrarea mentinerea normalizarea controlul".split(), NEUTRAL
    ),
}
# "scadere A colesterolului", "scaderea IN greutate", "crestere TREPTATA A ...": left out with it.
_LINKING = re.compile(
    r"^(?:(?:treptata|rapida|lenta|temporara|imediata|neintentionata|usoara|notabila) )?"
    r"(?:a|al|ale|in|de|nivelului de|nivelului|nivelurilor de|nivelurilor|nivelul) "
)
_LEVEL = re.compile(r"^(?:nivelul|nivelului|nivelurilor|valorii|valorilor)(?: de)? (?=\S)")

# An organ or a function worded as sick is a symptom or a disease, never the organ: no rule decides.
_SICK = re.compile(
    r"\b(?:slab\w*|lent\w*|lenes\w*|deficit\w*|proast\w*|prost|hiperactiv\w*|iritat\w*|inflamat\w*"
    r"|bolnav\w*|marit\w*|scazut\w*|crescut\w*|redus\w*|ridicat\w*|anormal\w*|excesiv\w*|exces"
    r"|dificil\w*|afectat\w*|insuficient\w*|congestionat\w*|compromis\w*|perturbat\w*|defectuo\w*"
    r"|dereglat\w*|incomplet\w*|inadecvat\w*|tulburat\w*|blocat\w*|alcalin\w*|obosit\w*|dureros\w*"
    r"|abundent\w*|canceroas\w*|tumoral\w*|impotriva|si)\b"
)
# The safe rules, by the name's first words, the first that fits; the last column says whether a sick
# word undoes it. What harms the body comes first: "deteriorarea nervilor" is no process to support.
_RULES: Sequence[tuple[re.Pattern[str], str, bool]] = (
    # A disease that heals, and a function worded as poor, are not processes either.
    (
        re.compile(
            r"^(?:vindecarea|vindecare) (?:\w+ )?(?:infect|cancer|bol[iu]|bolil|ulcer|durer|conjunct"
            r"|traum|tumor|scabi|herpes)\w*"
        ),
        OTHER,
        False,
    ),
    (
        re.compile(
            r"^(?:digesti|circulati|vedere|memori|somn|respirati|irigar|apetit)\w* (?:\w+ ){0,3}?"
            r"(?:slab|lent|lenes|deficit|proast|dificil|inadecvat|incomplet|tulbur|incetosat|neregulat"
            r"|nelinist|agitat|necontrolat|redus|scazut|superficial)\w*"
        ),
        "symptom",
        False,
    ),
    (
        re.compile(
            r"^(?:deterior\w+|degrad\w+|degener\w+|distrug\w+|infund\w+|malabsorb\w+|neabsorb\w+"
            r"|neelimin\w+|aggravar\w+|agravar\w+|suprainmult\w+|supraproduct\w+|suprasolicit\w+"
            r"|epuizar\w+ (?:celul|resurs|intracel)\w*|impiedic\w+|intrerup\w+|interrup\w+|omorarea"
            r"|moartea|afectar\w+|proliferar\w+|inmultirea|acumular\w+|depuner\w+"
            r"|(?:dezvoltare|dezvoltarea|cresterii|cresterea) (?:si inmultirea )?"
            r"(?:bacter|fungi|candid|germen|tumor|cancer|celulelor anormale|celulelor cancer|parazit"
            r"|genului)\w*|formare(?:a)? (?:basic|depozit|placi|cheag|excesiv|radical|de aderen|gazelor)"
            r"\w*|consumul|consum|nevoia|nevoile|tratarea|ingrijirea|intretinerea|protejarea|protectia"
            r"|protejare)\b"
        ),
        OTHER,
        False,
    ),
    (
        re.compile(
            r"^(?:persoan\w+|pacient\w*|bolnavi\w*|femei\w*|barbat\w*|copi(?:i|ii|lul|l|lor)"
            r"|sugar\w*|varstnic\w*|adolescent\w*|batran(?:i|ii)|gravide\w*|mame\w*|diabetici\w*"
            r"|hipertensivi\w*|sportivi\w*|fumatori\w*|oameni\w*|ce[il]e? (?:care|suferin\w+))\b"
        ),
        PERSON,
        False,
    ),
    (
        re.compile(
            r"^(?:durer\w+|mancarim\w+|ameteli\w*|ameteal\w+|oboseal\w+|frisoan\w+|cramp\w+"
            r"|tuse|tusea|tusei|diare\w+|constipati\w+|greata|greturi\w*|voma|varsatur\w+|vomis\w+"
            r"|sangerar\w+|hemoragi\w+|eruptii\w*|iritati(?:e|a|i|ile|ilor)|disconfort\w*"
            r"|senzati(?:e|a|i|ile) de|balonar\w+|spasme\w*|spasmul|umflatur\w+|umflarea|palpitati\w+"
            r"|tremur\w*|insomni\w+|somnolent\w+|uscaciun\w+|slabiciun\w+|amorteal\w+|transpirati\w+"
            r"|vajai\w+|tiuit\w*|raguseal\w+|nervozitat\w+|iritabilitat\w+|dificultati (?:de|in) "
            r"(?:respir|inghit|concentr|urin|digest|mers|vorb)\w*|inrosir\w+|pete|petele"
            r"|scaune \w+|urinare dureroasa|urinari \w+|junghi\w*|respirati\w+ (?:grea|greoaie"
            r"|dificil|suierat|accelerat|insuficient)\w*)\b"
        ),
        "symptom",
        False,
    ),
    (
        re.compile(
            r"^(?:stare|starea|stari|starile) de (?:agitati|anxiet|confuzi|depresi|dispozitie scaz"
            r"|epuiz|excitat|greata|incordar|lesin|nelinist|nervoz|obos|slabiciun|somnolen|teama"
            r"|tensiun|vertij|voma)\w*"
        ),
        "symptom",
        False,
    ),
    (
        re.compile(
            r"^(?:pierdere a|pierderea|pierdere|pierderi de|lipsa|scaderea|slabirea|diminuarea)"
            r" (?:brusca a |masiva |rapida |de |in |parului|poftei|a )*(?:auz|veder|vaz|memori|par|apetit"
            r"|poft|greutat|cunostint|echilibr|coordonar|libido|energi|concentrar|somn|miros|gust"
            r"|simturilor)\w*"
        ),
        "symptom",
        False,
    ),
    (
        re.compile(
            r"^(?:ten|tenul|tenuri|piele|pielea|ochi|ochii|maini|picioare|picioarele|gat|gatul|gingii"
            r"|unghii|par|buze|articulatii|muschi|muschii|scalp) (?:\w+ ){0,2}?(?:uscat|iritat|aspr"
            r"|crapat|umflat|inrosit|obosit|dureros|durerosi|sensibil|congestionat|deshidratat|palid"
            r"|rosi[ei]|reci|casant|fragil|lacrimeaza|incordat|tensionat|usturat|injectat|acneic"
            r"|seboreic|sangerand|infierbantat)\w*"
        ),
        "symptom",
        False,
    ),
    (
        re.compile(
            r"^febr[aei]\w*(?! (?:a |al )?(?:fan|galben|tifoid|malari|reumat|aftoas|dengu|produsa"
            r"|hemorag|recurent|cu apa|q))\b"
        ),
        "symptom",
        False,
    ),
    (
        re.compile(
            r"^(?:virus|virusul|virusuri|virusurile|bacteri[aei]\w*|stafilococ\w*|streptococ\w*"
            r"|parazit(?:i|ii|ilor)|germen(?:i|ii|ilor)(?! (?:de|ai|ii de) grau)|fungi|microbi\w*|viermi"
            r"|viermii|salmonella|candida|acarieni\w*|bacilul)\b(?!.*\b(?:bun|prieten|ingera))"
        ),
        "microbe",
        True,
    ),
    (
        re.compile(
            r"^(?:(?:sistem|sistemul|sistemului|aparatul|aparatului|tractul|tractului|glanda"
            r"|glandele|mucoasa|mucoasele|muschii|peretii|caile|celulele|tesutul|tesuturile|organele"
            r"|vasele|nervii) \w+|muschi|muschii|mucoase|organe|organe interne|organism|organismul"
            r"|gatul|gatlej|nas|nasul|membrane mucoase|vezica|urina|picioarele|mainile)\b"
            r"(?!.*\b(?:afectat|lezat|cancer|care|in exces))"
        ),
        "organ",
        True,
    ),
    (
        re.compile(
            r"^(?:absorbti[ae]|asimilarea|digesti[aei]|digestiei|metabolism|metabolismul|secreti[ae]"
            r"|producti[ae]|producerea|sinteza|functi[ae]|functiile|functionarea|circulati[ae]"
            r"|vindecarea|regenerarea|refacerea|detoxifierea|oxigenarea|coagularea|eliminarea toxinelor"
            r"|hidratarea|buna functionare|apetit|apetitul|energie|energia|vedere|vederea|greutatea"
            r"|menstruatia|somn odihnitor|somn sanatos|somnul)\b"
        ),
        "process",
        True,
    ),
    (
        re.compile(
            r"^(?:bol[iu]\w*|boal\w+|afectiun\w+|problem\w+|tulburar\w+|infecti\w+|infectar\w+|cancer\w*"
            r"|tumor\w*|sindro\w+|suferint\w+|deranjament\w+|dereglar\w+|disfuncti\w+|complicati\w+"
            r"|carent\w+|deficient\w+|deficit\w*|inflamati\w+|inflamar\w+|micoze\w*|dieta|regim\w*"
            r"|tratament\w*|terapi\w+|intoxicati\w+|accident\w*|prevenirea|evitarea|riscul|suplimente"
            r"|medicament\w*|lactobacil\w*|acidophilus|bifid\w*|l reuteri)\b"
        ),
        OTHER,
        False,
    ),
)


def _normalized(value: str) -> str:
    return normalize_herb_name(value)


@dataclass(frozen=True)
class KindList:
    """The reviewed list of a language, by word roots (`root`, the caller's root_key)."""

    kinds: Mapping[str, str] = field(default_factory=dict)
    not_catalog: frozenset[str] = frozenset()
    whole: frozenset[str] = frozenset()


def kind_list(language: str, root: Callable[[str], str]) -> KindList | None:
    """The reviewed list of a language, or None without one: its names are then not typed."""
    path = RESOURCES / f"knowledge_node_kinds.{language}.txt"
    if not path.is_file():
        return None
    kinds: dict[str, str] = {}
    others: dict[str, set[str]] = {NOT_CATALOG: set(), WHOLE: set()}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        head, _, names = line.partition(":")
        kind = head.strip()
        if kind not in ANSWERS and kind not in others:
            raise ValueError(f"Node kinds: unknown kind {kind!r}")
        for name in map(_normalized, names.split(",")):
            if not name:
                continue
            if kind in others:
                others[kind].add(root(name))
            elif kinds.setdefault(root(name), kind) != kind:
                raise ValueError(f"Node kinds: {name!r} has two kinds")
    return KindList(kinds, frozenset(others[NOT_CATALOG]), frozenset(others[WHOLE]))


def rule_kind(name: str) -> str | None:
    """The kind the safe rules give a normalized name, or None."""
    for pattern, kind, healthy in _RULES:
        if pattern.search(name):
            return None if healthy and _SICK.search(name) else kind
    return None


def directed(name: str) -> tuple[str, str] | None:
    """The name without its direction word, and the direction; None without one or when nothing is
    left. "scaderea tensiunii arteriale" -> ("tensiunii arteriale", "down")."""
    first, _, rest = name.partition(" ")
    direction = _DIRECTIONS.get(first)
    if direction is None:
        return None
    rest = _LEVEL.sub("", _LINKING.sub("", rest)).strip()
    if not rest or (direction == PLAIN and _SICK.search(rest)):
        return None
    return rest, direction


@dataclass(frozen=True)
class DirectedName:
    """A name made of a direction word and a process ("scaderea colesterolului"): the node it is
    about ("process:colesterol", or a catalog condition) and the way it goes."""

    key: str
    direction: str


@dataclass
class Typing:
    """The kinds found for the names, the names that hold a direction, and those only the model can
    tell (they count as `other` until it answers), each with the name whose sentences show it."""

    kinds: dict[str, str] = field(default_factory=dict)
    directed: dict[str, DirectedName] = field(default_factory=dict)
    open: dict[str, str] = field(default_factory=dict)


def type_names(
    names: Iterable[str],
    roles: Mapping[str, str],
    catalog: Mapping[str, str],
    listed: KindList,
    root: Callable[[str], str],
    answers: Mapping[str, str],
    microbes: Collection[str] = frozenset(),
) -> Typing:
    """The kinds of the canonical `names`. `roles` gives every unlinked name its kind by role: only a
    `term` is typed. `catalog` holds the catalog's keys by root, `answers` the model's by name.
    `microbes` are the roots of the microbe catalog's names (knowledge_microbes): the reviewed list
    comes first, then the catalog, the safe rules and the model, so a name of the catalog is never
    asked and a reviewed `other` (a probiotic) stays what the list says."""
    found = Typing()
    by_root: dict[str, str] = {}
    by_start: dict[tuple[str, ...], str] = {}
    for name in sorted(roles):
        by_root.setdefault(root(name), name)
        by_start.setdefault(word_starts(name), name)

    def kind_of(name: str, shown: str) -> str | None:
        known = (
            listed.kinds.get(root(name))
            or (MICROBE if root(name) in microbes else None)
            or rule_kind(name)
            or answers.get(name)
        )
        if known is None:
            found.open.setdefault(name, shown)
        return known

    for name in names:
        own = root(name)
        split = (
            None
            if own in listed.whole or own in listed.kinds or own in microbes
            else directed(name)
        )
        if split is None:
            if roles.get(name, "term") == "term":
                kind = kind_of(name, name)
                if kind is not None and kind != OTHER:
                    found.kinds[name] = kind
            continue
        rest, direction = split
        key = catalog.get(root(rest))
        if key is None:
            rest = by_root.get(root(rest)) or by_start.get(word_starts(rest), rest)
            role = roles.get(rest, "term")
            kind = kind_of(rest, name) if role == "term" else None
            if kind not in TYPED_KINDS:
                continue
            found.kinds[rest] = str(kind)
            key = f"{kind}:{rest}"
        elif not key.startswith("condition:"):
            continue
        found.directed[name] = DirectedName(key, direction)
    return found


# --- The question to the local model ----------------------------------------------------------


def system_prompt(language: Language) -> str:
    return read_prompt(PROMPT_PATH, language)


def answer_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"kind": {"type": "string", "enum": list(ANSWERS)}},
        "required": ["kind"],
        "additionalProperties": False,
    }


def prompt_sha256(language: Language) -> str:
    return _sha256([system_prompt(language), answer_schema()])


def _sha256(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()


# The cache key of a name: the name alone, so a new book never asks for a known name again.
def name_sha256(name: str) -> str:
    return _sha256(["node_kind", name])


def user_message(name: str, sentences: Iterable[str]) -> str:
    lines = [f"Name: {name}"]
    shown = list(dict.fromkeys(" ".join(text.split())[:EXAMPLE_CHARS] for text in sentences))
    lines += [f"- {text}" for text in shown[:EXAMPLES] if text]
    return "\n".join(lines)


def parse_answer(content: str) -> str:
    """The model's kind; anything unreadable is `other`."""
    try:
        kind = json.loads(content).get("kind")
    except (ValueError, AttributeError):
        return OTHER
    return kind if kind in ANSWERS else OTHER
