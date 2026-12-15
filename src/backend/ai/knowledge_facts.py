"""Level 3 of the multilevel knowledge: prompt, output schema, windows, evidence, linking.

Pure functions (the prompt file is the only thing read). Version 3: the model sees its window as
numbered sentences ([S1], [S2], ...) and every claim and question must cite the sentences that
support it. An item survives only when every id it cites is a sentence of its window, and a claim
only when its subject (also from the section path) and its object are named in what it cites; the
evidence stored is always the fragment's own text with its offsets, never what the model wrote.
Version 2 (E4c) gave the model the catalog names found in its text, asked for the subject's type, the
plant part and the preparation form, and filed every claim with a relevance after a local cleanup.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from backend.ai.herb_index_catalog import HERB_TOKENS, normalize_herb_name
from backend.core.language import Language, read_prompt

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_facts_system.md"

RELATIONS: tuple[str, ...] = (
    "helps",
    "treats",
    "prevents",
    "side_effect",
    "causes",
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
# What level 3 does not ask of its model (the user's decision of 2026-12-14): who must not use a
# product, where it needs care and what it must not be combined with. Levels 1 and 2 read those. The
# facts extracted before that still have them (a published run, KnowledgeRepository.safety_facts).
UNASKED_RELATIONS = frozenset({"contraindicated", "caution", "interacts"})
# The prompts whose stored answers still hold, by language: they asked for the same and for the
# UNASKED_RELATIONS, which `extraction_from_output` drops. A fragment they answered is not asked again,
# except a window whose answer `lost_claims` (plan P8).
REUSED_PROMPTS: Mapping[str, tuple[str, ...]] = {
    "ro": ("54ee83c001cf862a88daf364d78b2933a653d6171778e087c5f36db0e3252b27",),
}
# A claim with one of these relations is kept at normal relevance even when nothing links.
SAFETY_RELATIONS = frozenset({"contraindicated", "interacts", "side_effect", "caution"})
MAX_CLAIMS = 25
MAX_QUESTIONS = 5
# A fragment longer than this is sent in windows: the E0 pilot truncated the answer (4096 tokens)
# only on dense fragments of about 8,000 characters, and the corpus has fragments of 1.9 M.
WINDOW_CHARS = 4_000
# A window whose answer is still truncated or not JSON is halved down to this size, then given up.
MIN_WINDOW_CHARS = 1_000
# A tolerant quote match needs this many letters and digits, so a short common word never matches
# (level 4 locates its quotes so; level 3 cites numbered sentences instead).
MIN_QUOTE_KEY_CHARS = 8
# A sentence longer than this (a list or a table without punctuation) is cut at a line break or a
# space, so a cited sentence stays a precise piece of evidence.
MAX_SENTENCE_CHARS = 500
# A piece shorter than this (a list number "1.", an abbreviation "Dr.") joins the next sentence.
MIN_SENTENCE_CHARS = 12
# Sentences one claim or question may cite.
MAX_EVIDENCE = 6
# The answer's token limit. Version 2 writes 11 fields per claim, often the same long quote for every
# claim of a sentence, and the 4B model indents its JSON: at 4,096 the E4c sample lost 8 of 211
# windows (fragments of 600-1,900 characters cannot be halved). vLLM serves 32,768 per request.
MAX_OUTPUT_TOKENS = 8_192
# Bumped when the meaning of the stored output changes, so the cache and the runs start over.
OUTPUT_VERSION = 3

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
    evidence = {"type": "array", "minItems": 1, "maxItems": MAX_EVIDENCE, "items": text}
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
                        "evidence": evidence,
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
                        "evidence",
                    ],
                    "additionalProperties": False,
                },
            },
            "questions": {
                "type": "array",
                "maxItems": MAX_QUESTIONS,
                "items": {
                    "type": "object",
                    "properties": {"question": text, "evidence": evidence},
                    "required": ["question", "evidence"],
                    "additionalProperties": False,
                },
            },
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
                MAX_SENTENCE_CHARS,
                MIN_SENTENCE_CHARS,
                MAX_EVIDENCE,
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


# The end of a sentence: final punctuation (with closing quotes or brackets) and the space after it,
# a blank line, or a line break before a list item or a heading.
_SENTENCE_END = re.compile(
    r"[.!?…]+[\"'”»)\]]*\s+|\n[ \t]*\n\s*|\n(?=[ \t]*(?:[-*•#]|\d+[.)][ \t]))"
)


# The sentences of text[window], numbered from 1 in order, as spans of `text` without their leading
# and trailing spaces. They cover every non-blank character of the window, so whatever the model
# reads it can cite; a piece shorter than MIN_SENTENCE_CHARS joins the next one and a sentence longer
# than MAX_SENTENCE_CHARS is cut like a window.
def split_sentences(text: str, window: Window) -> list[Window]:
    cuts = [match.end() for match in _SENTENCE_END.finditer(text, window.start, window.end)]
    pieces: list[Window] = []
    start = window.start
    for end in [*cuts, window.end]:
        if end <= start:
            continue
        if len(text[start:end].strip()) < MIN_SENTENCE_CHARS and end < window.end:
            continue
        pieces.extend(split_windows(text, start, end, MAX_SENTENCE_CHARS))
        start = end
    sentences = []
    for piece in pieces:
        chunk = text[piece.start : piece.end]
        lead = len(chunk) - len(chunk.lstrip())
        trail = len(chunk.rstrip())
        if trail > lead:
            sentences.append(Window(piece.start + lead, piece.start + trail))
    return sentences


# text[window] as the model reads it: every sentence preceded by its id, the rest unchanged.
def numbered_text(text: str, window: Window, sentences: Sequence[Window]) -> str:
    parts = []
    cursor = window.start
    for number, sentence in enumerate(sentences, start=1):
        parts += [
            text[cursor : sentence.start],
            f"[S{number}] ",
            text[sentence.start : sentence.end],
        ]
        cursor = sentence.end
    parts.append(text[cursor : window.end])
    return "".join(parts)


_EVIDENCE_ID = re.compile(r"\[?\s*S?\s*(\d+)\s*\]?", re.IGNORECASE)


# The sentence numbers an item cites, in order and once each, or the reason it has no valid evidence:
# "evidence_missing" (none) or "evidence_invalid" (no id is a sentence of the window). An id that is
# not one is dropped and the others kept (plan D16).
def cited_sentences(value: object, count: int) -> tuple[int, ...] | str:
    if not isinstance(value, list) or not value:
        return "evidence_missing"
    numbers: list[int] = []
    for item in value:
        match = _EVIDENCE_ID.fullmatch(str(item).strip()) if isinstance(item, (str, int)) else None
        number = int(match.group(1)) if match else 0
        if 1 <= number <= count and number not in numbers:
            numbers.append(number)
    return tuple(sorted(numbers)) if numbers else "evidence_invalid"


# `names` are the catalog names found in the section path and the text (CatalogLinker.names_in); they
# are part of the message, so of the cache key. The build also keys each answer without them (plan
# X7): a catalog change asks again only the windows that now list a name their answer was not given.
def user_message(heading: str, text: str, part: int, parts: int, names: Sequence[str] = ()) -> str:
    position = f" (part {part} of {parts} of a longer text)" if parts > 1 else ""
    known = (
        "Known catalog names:\n" + "\n".join(f"- {name}" for name in names) + "\n\n"
        if names
        else ""
    )
    return (
        f"Section path: {heading or '-'}\n\n{known}Fragment{position}, numbered sentences:\n"
        f"<<<\n{text}\n>>>"
    )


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
)


@dataclass(frozen=True)
class Extraction:
    """The validated answer for one window, in fragment coordinates (raw offsets), ready for the
    cache. A claim or a question carries `evidence`, the [start, end] spans of the sentences it
    cites; `rejected` keeps every dropped item with its reason, for the counters and the review;
    `capped` counts the answers that used all the MAX_CLAIMS claims."""

    claims: tuple[dict[str, Any], ...] = ()
    questions: tuple[dict[str, Any], ...] = ()
    rejected: tuple[dict[str, Any], ...] = ()
    failed: bool = False
    splits: int = field(default=0, compare=False)
    capped: int = field(default=0, compare=False)

    def as_output(self) -> dict[str, Any]:
        return {
            "claims": list(self.claims),
            "questions": list(self.questions),
            "rejected": list(self.rejected),
            "failed": self.failed,
            "capped": self.capped,
        }


# An answer cached before the cap was counted hit it when its claims, kept and rejected, fill it.
def extraction_from_output(output: Mapping[str, Any]) -> Extraction:
    claims = tuple(
        claim
        for claim in output.get("claims") or ()
        if claim.get("relation") not in UNASKED_RELATIONS
    )
    rejected = tuple(output.get("rejected") or ())
    capped = output.get("capped")
    if capped is None:
        asked = len(claims) + sum(item.get("kind", "claim") == "claim" for item in rejected)
        capped = int(asked >= MAX_CLAIMS)
    return Extraction(
        claims,
        tuple(output.get("questions") or ()),
        rejected,
        bool(output.get("failed")),
        capped=int(capped),
    )


# An answer of an earlier prompt that used all the MAX_CLAIMS claims and had some of them taken by the
# UNASKED_RELATIONS: the slots they freed would have held other claims, so the window is asked again.
def lost_claims(output: Mapping[str, Any]) -> bool:
    dropped = any(
        claim.get("relation") in UNASKED_RELATIONS for claim in output.get("claims") or ()
    )
    return dropped and extraction_from_output(output).capped > 0


def recover_evidence(
    result: Extraction, fragment: ModelText, raw: str, window: Window
) -> tuple[Extraction, int]:
    """A cached answer whose claims were rejected for one evidence id outside the window, with those
    claims kept on their valid ids (cited_sentences, plan D16), and how many came back. The support
    check (unsupported) still reads them. A window answered in halves cited the halves' sentences:
    a claim whose ids land elsewhere is then mostly rejected by that check."""
    sentences = split_sentences(fragment.text, window)
    claims, rejected = list(result.claims), []
    for item in result.rejected:
        cited = (
            cited_sentences(item.get("evidence"), len(sentences))
            if item.get("kind") == "claim" and item.get("reason") == "evidence_invalid"
            else "evidence_invalid"
        )
        if isinstance(cited, str) or item.get("relation") in UNASKED_RELATIONS:
            rejected.append(item)
            continue
        spans, quote = _evidence(fragment, raw, sentences, cited)
        claims.append(
            {**{name: item.get(name, "") for name in _FIELDS}, "evidence": spans, "quote": quote}
        )
    found = len(result.rejected) - len(rejected)
    if not found:
        return result, 0
    return replace(result, claims=tuple(claims), rejected=tuple(rejected)), found


def merge(parts: Iterable[Extraction]) -> Extraction:
    items = list(parts)
    return Extraction(
        tuple(claim for part in items for claim in part.claims),
        unique_questions(question for part in items for question in part.questions),
        tuple(rejected for part in items for rejected in part.rejected),
        any(part.failed for part in items),
        sum(part.splits for part in items),
        sum(part.capped for part in items),
    )


# Questions once each by their text (case and spacing ignored), the first one's evidence kept.
def unique_questions(
    questions: Iterable[dict[str, Any]], limit: int | None = None
) -> tuple[dict[str, Any], ...]:
    seen: set[str] = set()
    kept: list[dict[str, Any]] = []
    for question in questions:
        key = " ".join(str(question.get("question", "")).casefold().split())
        if key and key not in seen:
            seen.add(key)
            kept.append(question)
    return tuple(kept[:limit] if limit is not None else kept)


def _text(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


# The [start, end] spans in the raw fragment of the cited sentences, and their text joined by line.
def _evidence(
    fragment: ModelText, raw: str, sentences: Sequence[Window], numbers: Sequence[int]
) -> tuple[list[list[int]], str]:
    spans = [list(fragment.raw_span(sentences[n - 1].start, sentences[n - 1].end)) for n in numbers]
    return spans, "\n".join(raw[start:end] for start, end in spans)


# The model's answer for text[window] checked against the fragment, or None when it is not the
# promised JSON object (the caller then halves the window). Every item must cite sentences of the
# window (split_sentences); its evidence is their raw spans and its "quote" their raw text.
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
    sentences = split_sentences(fragment.text, window)
    claims: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for item in data["claims"][:MAX_CLAIMS]:
        if not isinstance(item, dict):
            rejected.append({"kind": "claim", "reason": "invalid_shape"})
            continue
        values = {name: _text(item.get(name)) for name in _FIELDS}
        cited = cited_sentences(item.get("evidence"), len(sentences))
        reason = None
        if values["relation"] not in RELATIONS:
            reason = "unknown_relation"
        elif values["subject_type"] not in SUBJECT_TYPES:
            reason = "unknown_subject_type"
        elif not (values["subject"] and values["object"] and values["statement"]):
            reason = "missing_field"
        if reason is None and not isinstance(cited, str):
            spans, quote = _evidence(fragment, raw, sentences, cited)
            claims.append({**values, "evidence": spans, "quote": quote})
            continue
        rejected.append(
            {"kind": "claim", "reason": reason or cited, **values, "evidence": item.get("evidence")}
        )
    questions: list[dict[str, Any]] = []
    for item in data["questions"]:
        question = _text(item.get("question")) if isinstance(item, dict) else ""
        if not question:
            continue
        cited = cited_sentences(item.get("evidence"), len(sentences))
        if isinstance(cited, str):
            rejected.append(
                {
                    "kind": "question",
                    "reason": cited,
                    "question": question,
                    "evidence": item.get("evidence"),
                }
            )
            continue
        spans, _ = _evidence(fragment, raw, sentences, cited)
        questions.append({"question": question, "evidence": spans})
    return Extraction(
        tuple(claims),
        unique_questions(questions, MAX_QUESTIONS),
        tuple(rejected),
        capped=int(len(data["claims"]) >= MAX_CLAIMS),
    )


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


# Romanian definite-article and plural endings a name may carry and the catalog's does not
# ("ardeiul iute" -> "ardei iute"), each with the shortest stem it may leave.
_RO_ENDINGS: tuple[tuple[str, int], ...] = (
    ("ile", 3),
    ("ul", 3),
    ("le", 3),
    ("ua", 4),
    ("ii", 4),
    ("a", 4),
)
# Words left as written: "parul" is mostly the hair, "par" the pear.
_KEPT_ENDINGS = frozenset({"parul"})
# A longer name is not tried without its endings.
MAX_INFLECTED_WORDS = 5
# A word in the names of at least this many products ("ulei", "vitamina", "acid") does not say which
# product a text means.
GENERIC_WORD_PRODUCTS = 3
# Subject types a product named in the cited sentences may stand for.
_PRODUCT_TYPES = frozenset(SUBJECT_TYPES) - {
    "medicine",
    "medical_condition",
    "symptom",
    "practice",
    "other",
}


def _ro_forms(word: str) -> set[str]:
    forms = {word}
    if word in _KEPT_ENDINGS:
        return forms
    for ending, shortest in _RO_ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= shortest:
            forms.add(word[: -len(ending)])
    # "ardeii" is "ardei" with the article, not "arde".
    if word.endswith("ii") and len(word) > 4:
        forms.add(word[:-1])
    return forms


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
    # Key -> every normalized term that links to it (its names in all languages, aliases, synonyms).
    names: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    # Words in the names of GENERIC_WORD_PRODUCTS products or more.
    generic: frozenset[str] = frozenset()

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
        names: dict[str, list[str]] = {}
        holders: dict[str, set[str]] = {}
        for term, key in terms.items():
            names.setdefault(key, []).append(term)
            if key.startswith("herb:"):
                for word in term.split():
                    holders.setdefault(word, set()).add(key)
        return cls(
            terms,
            display,
            {term: tuple(sorted(spelled)) for term, spelled in acronyms.items() if term in terms},
            max((term.count(" ") + 1 for term in terms), default=1),
            categories,
            tuple(sorted(set(dropped))),
            {key: tuple(sorted(found)) for key, found in names.items()},
            frozenset(word for word, keys in holders.items() if len(keys) >= GENERIC_WORD_PRODUCTS),
        )

    # Every catalog name of a key (none for None or an unknown key).
    def names_of(self, key: str | None) -> tuple[str, ...]:
        return self.names.get(key, ()) if key else ()

    # The name the model is asked to use for a key in this language (its catalog name otherwise).
    def display_name(self, key: str, language: str) -> str:
        return self.display.get(key, {}).get(language) or key.split(":", 1)[1]

    # The key of a name, else of the name without its plant part and preparation form.
    def link_exact(self, name: str, language: str = "ro") -> str | None:
        key = self.terms.get(normalize_herb_name(name))
        if key is None:
            rest, _ = split_name(name, language)
            key = self.terms.get(rest)
        return key

    # The exact key, else the single key the name gets once its words drop a Romanian article or
    # plural ending.
    def link(self, name: str, language: str = "ro") -> str | None:
        return self.link_exact(name, language) or self._inflected(name, language)

    def _inflected(self, name: str, language: str) -> str | None:
        if language != "ro":
            return None
        keys: set[str] = set()
        for variant in {normalize_herb_name(name), split_name(name, language)[0]}:
            words = variant.split()
            if not 0 < len(words) <= MAX_INFLECTED_WORDS:
                continue
            for forms in itertools.product(*map(_ro_forms, words)):
                term = " ".join(forms)
                if term in self.terms and term not in self.acronyms:
                    keys.add(self.terms[term])
        return keys.pop() if len(keys) == 1 else None

    # The single product named in `quote` whose names hold every word of an unlinked subject, one of
    # them telling products apart ("astragalus" where the text says "astragal").
    def named_product(self, subject: str, quote: str, language: str = "ro") -> str | None:
        words = _name_words(split_name(subject, language)[0])
        if not any(word not in self.generic for word in words):
            return None
        found = []
        for key in self.terms_in(quote):
            if not key.startswith("herb:"):
                continue
            known = {part for term in self.names_of(key) for part in term.split()}
            if all(any(_longer_form(word, part) for part in known) for word in words):
                found.append(key)
        return found[0] if len(found) == 1 else None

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
# them empty, its catalog keys and its relevance (`low` for type `other` only; the consolidation
# decides what to keep of the claims that link nothing).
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
    subject, target = str(result.get("subject", "")), str(result.get("object", ""))
    subject_key = linker.link(subject, language)
    object_key = linker.link(target, language)
    if subject_key is None and result.get("subject_type") in _PRODUCT_TYPES:
        subject_key = linker.named_product(subject, str(result.get("quote", "")), language)
    if (subject_key and linker.link_exact(subject, language) is None) or (
        object_key and linker.link_exact(target, language) is None
    ):
        result["linked_tolerant"] = True
    result.update(
        subject_key=subject_key,
        object_key=object_key,
        relevance="low" if result.get("subject_type") == "other" else "normal",
    )
    return result


# Words a name may hold that name nothing on their own; a name made only of them is not checked.
_FILLER_WORDS = frozenset(
    {
        "ale", "and", "are", "care", "catre", "cel", "cea", "cei", "cele", "din", "dupa", "este",
        "fara", "for", "from", "pentru", "prin", "sau", "sub", "sunt", "the", "unei", "unui",
        "with",
    }
)  # fmt: skip


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", strip_diacritics(text).casefold())


# The words of a name that say something: 3 letters or more, not a filler word.
def _name_words(name: str) -> list[str]:
    return [word for word in _words(name) if len(word) >= 3 and word not in _FILLER_WORDS]


# Whether a word of a name stands in the text in some inflection: the same first max(4, length - 3)
# letters ("musetel" in "musetelului", "parodontala" in "parodontoza"); a word of fewer than 4
# letters only as itself.
def _same_word(name_word: str, text_word: str) -> bool:
    if len(name_word) < 4:
        return name_word == text_word
    size = max(4, len(name_word) - 3)
    return text_word[:size] == name_word[:size] and len(text_word) >= size


# Whether two words are one word and its longer form ("astragal", "astragalus"): equal, or the
# shorter one, of 5 letters or more, starts the longer one with at most 3 letters left.
def _longer_form(first: str, second: str) -> bool:
    short, long = sorted((first, second), key=len)
    return short == long or (
        len(short) >= 5 and long.startswith(short) and len(long) - len(short) <= 3
    )


# Whether any of `names` is named in `text`: one of its words that says something stands there. True
# when no name has such a word, since there is nothing to look for. Asking for every word of a name,
# or for more of its letters, rejected mostly true claims (sample of 100, plan 2026-12-10, F1.2).
def named_in(names: Iterable[str], text: str) -> bool:
    found = set(_words(text))
    checked = False
    for name in names:
        wanted = _name_words(name)
        if not wanted:
            continue
        checked = True
        if any(_same_word(word, text_word) for word in wanted for text_word in found):
            return True
    return not checked


def _side_names(claim: Mapping[str, Any], side: str, linker: CatalogLinker) -> list[str]:
    return [str(claim.get(side, "")), *linker.names_of(claim.get(f"{side}_key"))]


# Why a finished claim is not supported by the sentences it cites, or None. Its subject and its object
# must each be named in them, by the name the model wrote or by any catalog name of its key (the
# Latin and regional names of a plant, the synonyms of a condition). The section path may stand for
# one of the two (a recipe in a plant's chapter leaves the plant implicit, "Plante utile: ..." under
# a condition's heading leaves the condition implicit), and both only from different levels of it (a
# condition's subsection in a plant's chapter, plan D16).
def unsupported(claim: Mapping[str, Any], heading: str, linker: CatalogLinker) -> str | None:
    quote = str(claim.get("quote", ""))
    levels = heading.split(" > ")
    from_heading: list[set[int]] = []
    for side in ("subject", "object"):
        names = _side_names(claim, side, linker)
        if named_in(names, quote):
            continue
        if not named_in(names, f"{heading}\n{quote}"):
            return f"unsupported_{side}"
        from_heading.append(
            {index for index, level in enumerate(levels) if _names_level(names, level)}
        )
    if len(from_heading) == 2:
        subject_levels, object_levels = from_heading
        if not any(a != b for a in subject_levels for b in object_levels):
            return "unsupported_heading"
    return None


# Whether a level of the section path names one of the names (named_in, without its default for a
# side with no word to check).
def _names_level(names: Iterable[str], level: str) -> bool:
    return any(_name_words(name) for name in names) and named_in(names, level)


# Sentences before the cited ones that may name a subject or object the claim leaves implicit.
ANTECEDENT_SENTENCES = 2


# A claim whose subject or object is not named in what it cites, completed with the nearest of the
# ANTECEDENT_SENTENCES sentences before its first cited one that names it ("Se ia de 3 ori pe zi."
# after the sentence naming the onion syrup): `sentences` are the fragment's sentences as raw spans.
# The added sentence joins the evidence and the quote; the claim is returned unchanged when nothing
# is missing or no such sentence names what is.
def with_antecedents(
    claim: Mapping[str, Any],
    heading: str,
    linker: CatalogLinker,
    raw: str,
    sentences: Sequence[tuple[int, int]],
) -> dict[str, Any]:
    result = dict(claim)
    evidence = [list(span) for span in result.get("evidence") or []]
    if not evidence:
        return result
    first = min(start for start, _ in evidence)
    before = [span for span in sentences if span[1] <= first][-ANTECEDENT_SENTENCES:]
    names = {side: _side_names(result, side, linker) for side in ("subject", "object")}

    def complete(side: str) -> bool:
        for start, end in reversed(before):
            if named_in(names[side], raw[start:end]) and [start, end] not in evidence:
                evidence.append([start, end])
                evidence.sort()
                result["evidence"] = evidence
                result["quote"] = "\n".join(raw[a:b] for a, b in evidence)
                result["antecedent"] = True
                return True
        return False

    for side in names:
        if not named_in(names[side], f"{heading}\n{result.get('quote', '')}"):
            complete(side)
    # The section path stands for one side only: the cited text must name the other.
    if not any(named_in(found, str(result.get("quote", ""))) for found in names.values()):
        any(complete(side) for side in names)
    return result


# Function words of each language a corpus folder may hold; ones shared with Romanian ("de", "la",
# "in", "a", "e") are left out, so they count for no language.
_FUNCTION_WORDS: Mapping[str, frozenset[str]] = {
    "ro": frozenset(
        "si este sunt pentru care sau din cu pe nu se mai ca dupa fara prin iar sa lui acest "
        "aceasta poate foarte".split()
    ),
    "en": frozenset(
        "the and of is are with for that this to be it as from or by which can should your".split()
    ),
    "fr": frozenset("les des est et du une pour dans qui sont avec pas".split()),
    "de": frozenset("der die das und ist nicht mit von den zu sind auch".split()),
    "es": frozenset("los las del que y por para con es son como".split()),
    "it": frozenset("il gli della che per sono con non delle nel".split()),
}


# Whether a fragment is written in the run's language: it is not when another language's function
# words are at least 3 and more than twice the run language's own. A heading or a list of names (no
# function words at all) counts as the run's language. In the Romanian corpus 1,361 of 11,930
# fragments are English (2026-11-30); none is in another language.
def written_in(text: str, language: str) -> bool:
    words = _words(text)
    own = sum(1 for word in words if word in _FUNCTION_WORDS.get(language, frozenset()))
    foreign = max(
        (
            sum(1 for word in words if word in function_words)
            for lang, function_words in _FUNCTION_WORDS.items()
            if lang != language
        ),
        default=0,
    )
    return not (foreign >= 3 and foreign > 2 * own)


# The identity of a claim inside one fragment: subject, relation and object, normalized. Two claims
# of one identity are one claim unless they name another dose, preparation form or population.
def claim_identity(claim: Mapping[str, Any]) -> tuple[str, ...]:
    return (
        normalize_herb_name(str(claim.get("subject", ""))),
        str(claim.get("relation", "")),
        normalize_herb_name(str(claim.get("object", ""))),
    )


_DISTINCT_QUALIFIERS = ("dose", "preparation_form", "population")
_QUALIFIER_FIELDS = (*_DISTINCT_QUALIFIERS, "plant_part", "duration")


def _folded(value: object) -> str:
    return " ".join(str(value or "").casefold().split())


def merge_claim(kept: dict[str, Any], other: Mapping[str, Any], raw: str) -> bool:
    """Whether `other`, of the same identity, repeats `kept` (no other dose, form or population);
    if so `kept` takes its passages, the qualifiers it lacks and the catalog keys it lacks."""
    for name in _DISTINCT_QUALIFIERS:
        mine, theirs = _folded(kept.get(name)), _folded(other.get(name))
        if mine and theirs and mine != theirs:
            return False
    for name in _QUALIFIER_FIELDS:
        value = other.get(name)
        if not value:
            continue
        if not kept.get(name):
            kept[name] = value
        elif _folded(value) not in _folded(kept[name]).split("; "):
            kept[name] = f"{kept[name]}; {value}"
    spans = sorted({(start, end) for start, end in [*kept["evidence"], *other.get("evidence", ())]})
    kept["evidence"] = [list(span) for span in spans]
    kept["quote"] = "\n".join(raw[start:end] for start, end in spans)
    for side in ("subject", "object"):
        if not kept.get(f"{side}_key") and other.get(f"{side}_key"):
            kept[f"{side}_key"] = other[f"{side}_key"]
    for name in ("antecedent", "linked_tolerant"):
        if other.get(name):
            kept[name] = True
    if other.get("relevance") == "normal":
        kept["relevance"] = "normal"
    return True
