"""Level 1 of the multilevel knowledge: prompt, output schema, windows, quote location, linking.

Pure functions (the prompt file is the only thing read). A claim survives only when its quote is found
in the fragment, and the quote stored is always the fragment's own text with its offsets, never what
the model wrote. Version 2 (E4c) gives the model the catalog names found in its text, asks for the
subject's type, the plant part and the preparation form, and files every claim with a relevance
after a local cleanup.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.ai.herb_index_catalog import HERB_TOKENS, normalize_herb_name
from backend.core.language import Language, read_prompt

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l1_system.md"

RELATIONS: tuple[str, ...] = (
    "helps",
    "treats",
    "prevents",
    "contraindicated",
    "interacts",
    "side_effect",
    "causes",
    "caution",
    "dose",
    "preparation",
    "contains",
    "property",
)
# Closed list of what a claim is about; `other` (physics, general chemistry, history) is always low
# relevance. A catalog row of `herbs` may have any product type (herb:vitamina C is a vitamin).
SUBJECT_TYPES: tuple[str, ...] = (
    "herb",
    "supplement",
    "fruit",
    "veggie",
    "cereal",
    "oil",
    "essential_oil",
    "aminoacid",
    "vitamin",
    "mineral",
    "medicine",
    "medical_condition",
    "symptom",
    "practice",
    "other",
)
# A claim with one of these relations is kept at normal relevance even when nothing links.
SAFETY_RELATIONS = frozenset({"contraindicated", "interacts", "side_effect", "caution"})
MAX_CLAIMS = 25
MAX_QUESTIONS = 5
# A fragment longer than this is sent in windows: the E0 pilot truncated the answer (4096 tokens)
# only on dense fragments of about 8,000 characters, and the corpus has fragments of 1.9 M.
WINDOW_CHARS = 4_000
# A window whose answer is still truncated or not JSON is halved down to this size, then given up.
MIN_WINDOW_CHARS = 1_000
# A tolerant quote match needs this many letters and digits, so a short common word never matches.
MIN_QUOTE_KEY_CHARS = 8
# The answer's token limit. Version 2 writes 11 fields per claim, often the same long quote for every
# claim of a sentence, and the 4B model indents its JSON: at 4,096 the E4c sample lost 8 of 211
# windows (fragments of 600-1,900 characters cannot be halved). vLLM serves 32,768 per request.
MAX_OUTPUT_TOKENS = 8_192
# Bumped when the meaning of the stored output changes, so the cache and the runs start over.
OUTPUT_VERSION = 2

# Models drop Markdown emphasis when they copy a quote (E0: 83% -> 100% exact on qwen3.5:9b), so the
# model sees the fragment without bold/italic markers and the quote is located in that text. Links
# keep only their label: web-scraped sources hold `[tratament](javascript:void(0))` inside sentences.
_MARKUP = re.compile(
    r"\*\*|__|(?P<open>!?\[)(?P<label>[^\[\]\n]*)(?P<close>\]\((?:[^()\s]|\([^()\s]*\))*\))"
)


def _markup_spans(raw: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for marker in _MARKUP.finditer(raw):
        if marker.group("open") is None:
            spans.append(marker.span())
        else:
            spans.extend((marker.span("open"), marker.span("close")))
    return spans


def response_schema() -> dict[str, Any]:
    text = {"type": "string"}
    return {
        "type": "object",
        "properties": {
            "claims": {
                "type": "array",
                "maxItems": MAX_CLAIMS,
                "items": {
                    "type": "object",
                    "properties": {
                        "subject": text,
                        "subject_type": {"type": "string", "enum": list(SUBJECT_TYPES)},
                        "relation": {"type": "string", "enum": list(RELATIONS)},
                        "object": text,
                        "plant_part": text,
                        "preparation_form": text,
                        "dose": text,
                        "duration": text,
                        "population": text,
                        "statement": text,
                        "quote": text,
                    },
                    "required": [
                        "subject",
                        "subject_type",
                        "relation",
                        "object",
                        "plant_part",
                        "preparation_form",
                        "dose",
                        "duration",
                        "population",
                        "statement",
                        "quote",
                    ],
                    "additionalProperties": False,
                },
            },
            "questions": {"type": "array", "maxItems": MAX_QUESTIONS, "items": text},
        },
        "required": ["claims", "questions"],
        "additionalProperties": False,
    }


def system_prompt(language: Language) -> str:
    return read_prompt(PROMPT_PATH, language)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# Everything that changes what the model is asked or how its answer is read; part of every cache key.
def prompt_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                OUTPUT_VERSION,
                system_prompt(language),
                response_schema(),
                WINDOW_CHARS,
                MIN_WINDOW_CHARS,
                MIN_QUOTE_KEY_CHARS,
                MAX_OUTPUT_TOKENS,
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# The Merkle key of one model input: its L0 parent, the exact message, the prompt and the model.
def input_sha256(text_sha256: str, message: str, prompt_sha: str, model: str) -> str:
    return sha256_text(json.dumps([text_sha256, message, prompt_sha, model], ensure_ascii=False))


@dataclass(frozen=True)
class ModelText:
    """The fragment as the model sees it, with the position in the original text of every character
    (plus one past the end), so a located quote maps back to the stored fragment."""

    text: str
    raw_positions: tuple[int, ...]

    def raw_span(self, start: int, end: int) -> tuple[int, int]:
        return self.raw_positions[start], self.raw_positions[end - 1] + 1


def model_text(raw: str) -> ModelText:
    kept: list[str] = []
    positions: list[int] = []
    cursor = 0
    for start, end in _markup_spans(raw):
        kept.append(raw[cursor:start])
        positions.extend(range(cursor, start))
        cursor = end
    kept.append(raw[cursor:])
    positions.extend(range(cursor, len(raw)))
    positions.append(len(raw))
    return ModelText("".join(kept), tuple(positions))


@dataclass(frozen=True)
class Window:
    start: int
    end: int


# The best cut in text[low:high]: after a blank line, then a line break, then a space; else `high`.
def _cut(text: str, low: int, high: int) -> int:
    for separator in ("\n\n", "\n", " "):
        position = text.rfind(separator, low, high)
        if position > low:
            return position + len(separator)
    return high


# Consecutive windows of at most `limit` characters covering text[start:end], cut at paragraph or
# line boundaries where possible. They do not overlap: a claim's quote must sit inside one window.
def split_windows(
    text: str, start: int = 0, end: int | None = None, limit: int = WINDOW_CHARS
) -> list[Window]:
    stop = len(text) if end is None else end
    windows = []
    cursor = start
    while stop - cursor > limit:
        cut = _cut(text, cursor + limit // 2, cursor + limit)
        windows.append(Window(cursor, cut))
        cursor = cut
    if stop > cursor:
        windows.append(Window(cursor, stop))
    return windows


# Two halves of a window whose answer did not fit, or None when it is already the smallest size.
def halve(text: str, window: Window) -> tuple[Window, Window] | None:
    length = window.end - window.start
    if length < 2 * MIN_WINDOW_CHARS:
        return None
    middle = window.start + length // 2
    cut = _cut(text, window.start + MIN_WINDOW_CHARS, middle + MIN_WINDOW_CHARS // 2)
    return Window(window.start, cut), Window(cut, window.end)


# `names` are the catalog names found in the section path and the text (CatalogLinker.names_in); they
# are part of the message, so of the cache key: a catalog change redoes only the fragments it touches.
def user_message(heading: str, text: str, part: int, parts: int, names: Sequence[str] = ()) -> str:
    position = f" (part {part} of {parts} of a longer text)" if parts > 1 else ""
    known = (
        "Known catalog names:\n" + "\n".join(f"- {name}" for name in names) + "\n\n"
        if names
        else ""
    )
    return f"Section path: {heading or '-'}\n\n{known}Fragment{position}:\n<<<\n{text}\n>>>"


# Letters and digits only, lower case, without diacritics, each with its position in `text`: OCR line
# breaks, broken words ("galac-tagoge") and spacing then no longer decide whether a quote is found.
def _match_key(text: str) -> tuple[str, list[int]]:
    letters: list[str] = []
    positions: list[int] = []
    for index, character in enumerate(text):
        for part in unicodedata.normalize("NFKD", character):
            if unicodedata.combining(part):
                continue
            for folded in part.casefold():
                if folded.isalnum():
                    letters.append(folded)
                    positions.append(index)
    return "".join(letters), positions


# Where the model's quote is in `text`: (start, end, "exact" | "tolerant"), or None when it is not
# there even after ignoring case, diacritics, spacing and punctuation.
def locate_quote(text: str, quote: str) -> tuple[int, int, str] | None:
    stripped = quote.strip()
    if not stripped:
        return None
    position = text.find(stripped)
    if position >= 0:
        return position, position + len(stripped), "exact"
    wanted, _ = _match_key(stripped)
    if len(wanted) < MIN_QUOTE_KEY_CHARS:
        return None
    haystack, positions = _match_key(text)
    found = haystack.find(wanted)
    if found < 0:
        return None
    return positions[found], positions[found + len(wanted) - 1] + 1, "tolerant"


_FIELDS = (
    "subject",
    "subject_type",
    "relation",
    "object",
    "plant_part",
    "preparation_form",
    "dose",
    "duration",
    "population",
    "statement",
    "quote",
)


@dataclass(frozen=True)
class Extraction:
    """The validated answer for one window, in fragment coordinates (raw offsets), ready for the
    cache. `rejected` keeps every dropped claim with its reason, for the counters and the review."""

    claims: tuple[dict[str, Any], ...] = ()
    questions: tuple[str, ...] = ()
    rejected: tuple[dict[str, Any], ...] = ()
    failed: bool = False
    splits: int = field(default=0, compare=False)

    def as_output(self) -> dict[str, Any]:
        return {
            "claims": list(self.claims),
            "questions": list(self.questions),
            "rejected": list(self.rejected),
            "failed": self.failed,
        }


def extraction_from_output(output: Mapping[str, Any]) -> Extraction:
    return Extraction(
        tuple(output.get("claims") or ()),
        tuple(output.get("questions") or ()),
        tuple(output.get("rejected") or ()),
        bool(output.get("failed")),
    )


def merge(parts: Iterable[Extraction]) -> Extraction:
    items = list(parts)
    return Extraction(
        tuple(claim for part in items for claim in part.claims),
        unique_questions(question for part in items for question in part.questions),
        tuple(rejected for part in items for rejected in part.rejected),
        any(part.failed for part in items),
        sum(part.splits for part in items),
    )


def unique_questions(questions: Iterable[str], limit: int | None = None) -> tuple[str, ...]:
    seen: set[str] = set()
    kept: list[str] = []
    for question in questions:
        key = " ".join(question.casefold().split())
        if key and key not in seen:
            seen.add(key)
            kept.append(question)
    return tuple(kept[:limit] if limit is not None else kept)


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


# The model's answer for text[window] checked against the fragment, or None when it is not the
# promised JSON object (the caller then halves the window).
def parse_response(
    content: str, fragment: ModelText, raw: str, window: Window
) -> Extraction | None:
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("claims"), list)
        or not isinstance(data.get("questions"), list)
    ):
        return None
    excerpt = fragment.text[window.start : window.end]
    claims: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for item in data["claims"][:MAX_CLAIMS]:
        if not isinstance(item, dict):
            rejected.append({"reason": "invalid_shape"})
            continue
        values = {name: _text(item.get(name)) for name in _FIELDS}
        quote = item.get("quote")
        values["quote"] = quote if isinstance(quote, str) else ""
        reason = None
        if values["relation"] not in RELATIONS:
            reason = "unknown_relation"
        elif values["subject_type"] not in SUBJECT_TYPES:
            reason = "unknown_subject_type"
        elif not (values["subject"] and values["object"] and values["statement"]):
            reason = "missing_field"
        located = locate_quote(excerpt, values["quote"]) if reason is None else None
        if reason is None and located is None:
            reason = "quote_not_found"
        if reason is not None or located is None:
            rejected.append({"reason": reason or "quote_not_found", **values})
            continue
        start, end = fragment.raw_span(window.start + located[0], window.start + located[1])
        claims.append(
            {
                **values,
                "quote": raw[start:end],
                "quote_start": start,
                "quote_end": end,
                "quote_match": located[2],
            }
        )
    questions = unique_questions(
        (_text(question) for question in data["questions"] if _text(question)), MAX_QUESTIONS
    )
    return Extraction(tuple(claims), questions, tuple(rejected))


# The plant part or preparation form a name may start with ("radacina de ipeca", "tinctura de
# arnica") or, in English, end with ("valerian root") or start with ("tincture of arnica"): normalized
# word(s) -> (field, value in dictionary form). The name links without them; the value is kept.
_RO_PREFIXES: dict[str, tuple[str, str]] = {
    **{
        word: ("plant_part", value)
        for value, words in (
            ("radacina", ("radacina", "radacini", "radacinile")),
            ("rizom", ("rizom", "rizomi")),
            ("frunze", ("frunze", "frunza", "frunzele")),
            ("flori", ("flori", "floare", "florile")),
            ("muguri", ("muguri", "mugur", "mugurii")),
            ("germeni", ("germeni",)),
            ("seminte", ("seminte", "samanta", "semintele")),
            ("fructe", ("fructe", "fruct", "fructele")),
            ("scoarta", ("scoarta", "coaja")),
            ("pulpa", ("pulpa", "miez")),
            ("planta intreaga", ("planta intreaga",)),
            ("parti aeriene", ("parti aeriene", "partea aeriana")),
        )
        for word in words
    },
    **{
        word: ("preparation_form", value)
        for value, words in (
            ("ceai", ("ceai", "ceaiul")),
            ("infuzie", ("infuzie", "infuzia")),
            ("decoct", ("decoct", "decoctul", "decoctie")),
            ("macerat", ("macerat", "maceratul", "maceratie")),
            ("tinctura", ("tinctura",)),
            ("pulbere", ("pulbere", "pulberea")),
            ("extract", ("extract", "extractul")),
            ("sirop", ("sirop", "siropul")),
            ("suc", ("suc", "sucul")),
            ("ulei esential", ("ulei esential", "uleiul esential")),
            ("ulei", ("ulei", "uleiul")),
            ("unguent", ("unguent",)),
            ("cataplasma", ("cataplasma",)),
            ("compresa", ("compresa", "comprese")),
            ("gargara", ("gargara",)),
        )
        for word in words
    },
}
_EN_AFFIXES: dict[str, tuple[str, str]] = {
    **{
        word: ("plant_part", value)
        for value, words in (
            ("root", ("root", "roots")),
            ("rhizome", ("rhizome", "rhizomes")),
            ("leaf", ("leaf", "leaves")),
            ("flower", ("flower", "flowers")),
            ("bud", ("bud", "buds")),
            ("seed", ("seed", "seeds")),
            ("fruit", ("fruit", "fruits", "berry", "berries")),
            ("pulp", ("pulp", "flesh")),
            ("bark", ("bark",)),
            ("whole plant", ("whole plant",)),
            ("aerial parts", ("aerial parts",)),
        )
        for word in words
    },
    **{
        word: ("preparation_form", value)
        for value, words in (
            ("tea", ("tea",)),
            ("infusion", ("infusion",)),
            ("decoction", ("decoction",)),
            ("tincture", ("tincture",)),
            ("powder", ("powder",)),
            ("extract", ("extract",)),
            ("syrup", ("syrup",)),
            ("juice", ("juice",)),
            ("essential oil", ("essential oil",)),
            ("oil", ("oil",)),
            ("ointment", ("ointment",)),
            ("poultice", ("poultice",)),
            ("compress", ("compress",)),
        )
        for word in words
    },
}
# The word between a leading part or form and the name: "radacina de ...", "tincture of ...".
_LINK_WORDS = {"ro": ("de", "din"), "en": ("of",)}


def _affix(
    words: list[str], table: Mapping[str, tuple[str, str]], at_start: bool
) -> tuple[tuple[str, str], int] | None:
    for size in (2, 1):
        if len(words) <= size:
            continue
        piece = " ".join(words[:size] if at_start else words[-size:])
        if piece in table:
            return table[piece], size
    return None


# A normalized name without its leading (and, in English, trailing) plant part and preparation form,
# and the {field: value} taken off: "tinctura din radacina de ipeca" -> "ipeca", form and part.
def split_name(name: str, language: str) -> tuple[str, dict[str, str]]:
    words = normalize_herb_name(name).split()
    taken: dict[str, str] = {}
    table = _RO_PREFIXES if language == "ro" else _EN_AFFIXES
    links = _LINK_WORDS["ro" if language == "ro" else "en"]
    while True:
        found = _affix(words, table, at_start=True)
        if found and len(words) > found[1] + 1 and words[found[1]] in links:
            (name_field, value), size = found
            taken.setdefault(name_field, value)
            words = words[size + 1 :]
            continue
        found = None if language == "ro" else _affix(words, table, at_start=False)
        if found is None:
            break
        (name_field, value), size = found
        taken.setdefault(name_field, value)
        words = words[:-size]
    return " ".join(words), taken


@dataclass(frozen=True)
class CatalogEntry:
    """One catalog row: the name its key uses, the English name, the Latin name (herbs) and every
    other name it is known by (Latin synonyms, regional and English aliases, condition synonyms)."""

    name: str
    en: str | None = None
    latin: str | None = None
    aliases: tuple[str, ...] = ()
    # The herb's catalog category ("vitamine", "plante medicinale", ...); None for a condition.
    category: str | None = None


# States of a person, not products: a product alias spelled so names the state in a text ("sarcina"
# was a regional alias of sulfina, which made sulfina the most contraindicated product, plan 3.3).
STATE_NAMES = frozenset(
    {"sarcina", "graviditate", "alaptare", "lactatie", "pregnancy", "breastfeeding", "lactation"}
)


# A one-word catalog name in capitals, or of at most 4 characters with a capital ("PE", "Hpv",
# "MSM"), is an acronym: a text holds it only written so, never as the common word ("pe" = "on").
def _acronym(term: str) -> bool:
    stripped = term.strip()
    return " " not in stripped and (
        stripped.isupper() or (len(stripped) <= 4 and any(char.isupper() for char in stripped))
    )


@dataclass(frozen=True)
class CatalogLinker:
    """Normalized catalog names (herbs with Latin names and aliases, conditions with synonyms) to
    entity keys (`herb:<name>`, `condition:<canonical name>`). A canonical name wins over other
    entities' aliases ("musetel" is one herb's name and another's regional alias); any other shared
    name links to none. A Latin genus links only when a single herb has it. A herb's other name that
    is a condition's name or synonym, or a state (STATE_NAMES), is dropped: it names the condition or
    the state in a text, not the product. `display` holds the name the model is asked to use, per
    language."""

    terms: Mapping[str, str]
    display: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    # Normalized one-word term -> the acronyms spelling it, found in a text only as written.
    acronyms: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Words in the longest term: the widest window names_in tries.
    longest: int = 1
    # Herb key -> catalog category.
    categories: Mapping[str, str] = field(default_factory=dict)
    # The herbs' other names dropped as a condition's or a state's name: "herb:<name>: <alias>".
    dropped: tuple[str, ...] = ()

    @classmethod
    def build(
        cls, herbs: Iterable[CatalogEntry], conditions: Iterable[CatalogEntry]
    ) -> CatalogLinker:
        # owners[term] = (keys owning it as canonical name, keys owning it as an alias)
        owners: dict[str, tuple[set[str], set[str]]] = {}
        display: dict[str, dict[str, str]] = {}
        acronyms: dict[str, set[str]] = {}
        genera: dict[str, set[str]] = {}
        categories: dict[str, str] = {}
        dropped: list[str] = []
        conditions = list(conditions)
        reserved = {normalize_herb_name(name) for name in STATE_NAMES} | {
            normalize_herb_name(name)
            for entry in conditions
            for name in (entry.name, entry.en, entry.latin, *entry.aliases)
            if name
        }
        for prefix, entries in (("herb", herbs), ("condition", conditions)):
            for entry in entries:
                key = f"{prefix}:{entry.name}"
                display[key] = {"ro": entry.name, "en": entry.en or entry.latin or entry.name}
                if entry.category:
                    categories[key] = entry.category
                others = [name for name in (entry.en, entry.latin, *entry.aliases) if name]
                for tier, term in [(0, entry.name), *((1, name) for name in others)]:
                    normalized = normalize_herb_name(term)
                    if not normalized:
                        continue
                    if prefix == "herb" and tier == 1 and normalized in reserved:
                        dropped.append(f"{key}: {term}")
                        continue
                    owners.setdefault(normalized, (set(), set()))[tier].add(key)
                    if _acronym(term):
                        acronyms.setdefault(normalized, set()).add(term.strip())
                latin_words = normalize_herb_name(entry.latin or "").split()
                if len(latin_words) > 1:
                    genera.setdefault(latin_words[0], set()).add(key)
        terms = {}
        for term, (canonical, aliases) in owners.items():
            keys = canonical or aliases
            if len(keys) == 1:
                terms[term] = next(iter(keys))
        for genus, keys in genera.items():
            if len(keys) == 1 and genus not in owners:
                terms[genus] = next(iter(keys))
        return cls(
            terms,
            display,
            {term: tuple(sorted(spelled)) for term, spelled in acronyms.items() if term in terms},
            max((term.count(" ") + 1 for term in terms), default=1),
            categories,
            tuple(sorted(set(dropped))),
        )

    # The name the model is asked to use for a key in this language (its catalog name otherwise).
    def display_name(self, key: str, language: str) -> str:
        return self.display.get(key, {}).get(language) or key.split(":", 1)[1]

    # The key of a name, else of the name without its plant part and preparation form.
    def link(self, name: str, language: str = "ro") -> str | None:
        key = self.terms.get(normalize_herb_name(name))
        if key is None:
            rest, _ = split_name(name, language)
            key = self.terms.get(rest)
        return key

    # The catalog names in `text` (the section path and one window) in order of first appearance,
    # each as the language's display name, followed by the form found in the text when that differs
    # ("levantica (in the text: lavandula)"). Longest match first; acronyms only as written.
    def names_in(self, text: str, language: str) -> list[str]:
        names = []
        for key, term in self.terms_in(text).items():
            shown = self.display_name(key, language)
            names.append(
                shown if normalize_herb_name(shown) == term else f"{shown} (in the text: {term})"
            )
        return names

    # The keys of the catalog names in `text`, in order of first appearance, each with the
    # normalized form found; same matching as names_in.
    def terms_in(self, text: str) -> dict[str, str]:
        pairs = [(token, normalize_herb_name(token)) for token in HERB_TOKENS.findall(text)]
        written = [token for token, word in pairs if word]
        words = [word for _, word in pairs if word]
        found: dict[str, str] = {}
        index = 0
        while index < len(words):
            size = min(self.longest, len(words) - index)
            while size > 0:
                term = " ".join(words[index : index + size])
                key = self.terms.get(term)
                spelled = self.acronyms.get(term) if size == 1 else None
                if key is not None and (
                    not spelled
                    or any(written[index] in (acronym, acronym.upper()) for acronym in spelled)
                ):
                    found.setdefault(key, term)
                    break
                size -= 1
            index += max(size, 1)
        return found


def strip_diacritics(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    return unicodedata.normalize(
        "NFC", "".join(char for char in decomposed if not unicodedata.combining(char))
    )


# A duration written in a dose or preparation object ("20 de zile", "10-14 days"), copied to an
# empty "duration"; a frequency ("de 3 ori pe zi") has no number right before its unit.
_DURATION = re.compile(
    r"\b\d+(?:[.,]\d+)?(?:\s*-\s*\d+(?:[.,]\d+)?)?\s*(?:de\s+)?"
    r"(?:zile|zi|saptamani|saptamana|luni|luna|ani|days?|weeks?|months?|years?)\b",
    re.IGNORECASE,
)
# The fields written in the run's language (the quote keeps the fragment's own characters).
_TEXT_FIELDS = (
    "statement",
    "subject",
    "object",
    "plant_part",
    "preparation_form",
    "dose",
    "duration",
    "population",
)


# A claim as it is stored: cleaned locally (Romanian without diacritics except the quote; a `dose`
# claim's empty dose filled with its object; a duration in a dose or preparation object copied to an
# empty duration), with the plant part and preparation form taken off the subject when the model left
# them empty, its catalog keys and its relevance (`low` for type `other`, or when nothing links and
# the relation is not a safety one).
def finish_claim(claim: Mapping[str, Any], linker: CatalogLinker, language: str) -> dict[str, Any]:
    result = dict(claim)
    if language == "ro":
        for name in _TEXT_FIELDS:
            result[name] = strip_diacritics(str(result.get(name) or ""))
    if result.get("relation") == "dose" and not result.get("dose"):
        result["dose"] = result.get("object", "")
    if result.get("relation") in ("dose", "preparation") and not result.get("duration"):
        duration = _DURATION.search(str(result.get("object", "")))
        if duration:
            result["duration"] = duration.group(0)
    _, taken = split_name(str(result.get("subject", "")), language)
    for name, value in taken.items():
        if not result.get(name):
            result[name] = value
    subject_key = linker.link(str(result.get("subject", "")), language)
    object_key = linker.link(str(result.get("object", "")), language)
    normal = result.get("subject_type") != "other" and (
        subject_key is not None
        or object_key is not None
        or result.get("relation") in SAFETY_RELATIONS
    )
    result.update(
        subject_key=subject_key,
        object_key=object_key,
        relevance="normal" if normal else "low",
    )
    return result


# The identity of a claim inside one fragment, for dropping exact duplicates: subject, relation and
# object, normalized.
def claim_identity(claim: Mapping[str, Any]) -> tuple[str, str, str]:
    return (
        normalize_herb_name(str(claim.get("subject", ""))),
        str(claim.get("relation", "")),
        normalize_herb_name(str(claim.get("object", ""))),
    )
