"""Strict, concise product safety from local model knowledge, independent of the corpus."""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from backend.ai.herb_association_rules import content_hash
from backend.ai.herbs import Herb
from backend.config import Settings, safety_vllm_choice
from backend.core.language import current_language, read_prompt

logger = logging.getLogger("naturist.ai")
MessageType = Literal["warning", "contraindication", "interaction"]
MESSAGE_TYPES = ("warning", "contraindication", "interaction")
MAX_CHARS = 240
MAX_WORDS = 40
PROMPT_PATH = Path(__file__).with_name("prompts") / "herb_product_safety_system.md"
# One prompt for both languages and both model stages; it never follows the application language.
BILINGUAL_PROMPT_PATH = (
    Path(__file__).with_name("prompts") / "herb_product_safety_bilingual_system.md"
)
Stage = Literal["ministral"]
STAGES: tuple[Stage, ...] = ("ministral",)
BILINGUAL_VERSION = 2
# Bumped when the bilingual text validation changes, so earlier cached answers are asked again.
BILINGUAL_VALIDATION_VERSION = 3
# Bumped when the deterministic filters applied after the cache change (plan 2026-12-11, F2).
FILTER_VERSION = 1
# The thinking budget of a vLLM model, on top of the answer's tokens.
THINKING_TOKENS = 1024
# Most severe first; decides which of two equal messages of one source survives.
SEVERITY = {"contraindication": 0, "interaction": 1, "warning": 2}


def product_identity(herb: Herb) -> dict[str, Any]:
    identity = asdict(herb)
    for key in ("ro_regional", "latin_synonyms", "en_alt"):
        identity[key] = sorted(set(identity[key]))
    return identity


# What the level 2 model is told about a product, its cache key and the per-product validity of a
# published list (plan 2026-12-11, D2): never a synonym, so a synonym correction in the catalog
# neither re-asks the model nor hides the product's published list.
def safety_identity(herb: Herb) -> dict[str, Any]:
    return {
        "id": herb.id,
        "latin": herb.latin,
        "ro": herb.ro,
        "en": herb.en,
        "category": herb.category,
        "family": herb.family,
    }


def safety_identity_hash(herb: Herb) -> str:
    return content_hash(safety_identity(herb))


def catalog_identity(herbs: tuple[Herb, ...]) -> str:
    return content_hash([product_identity(herb) for herb in sorted(herbs, key=lambda h: h.id)])


def product_prompt() -> str:
    return read_prompt(PROMPT_PATH)


def product_semantic(settings: Settings) -> dict[str, Any]:
    return {
        "version": 1,
        "source": "model_knowledge",
        "language": current_language(),
        "prompt": content_hash(product_prompt()),
        "validation_version": 1,
        "max_chars": MAX_CHARS,
        "max_words": MAX_WORDS,
        "message_types": list(MESSAGE_TYPES),
        "model": settings.herb_association_ai_model,
        "temperature": 0,
    }


# Other products and corpus edits must not invalidate an unchanged product's answer.
def product_cache_key(herb: Herb, semantic: dict[str, Any], digest: str) -> str:
    return content_hash([product_identity(herb), semantic, digest])


def product_response_schema(herb_id: int) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["herb_id", "status", "messages"],
        "properties": {
            "herb_id": {"type": "integer", "const": herb_id},
            "status": {"type": "string", "enum": ["complete", "uncertain"]},
            "messages": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["message_type", "problem"],
                    "properties": {
                        "message_type": {"type": "string", "enum": list(MESSAGE_TYPES)},
                        "problem": {"type": "string", "minLength": 1, "maxLength": MAX_CHARS},
                    },
                },
            },
        },
    }


@dataclass(frozen=True)
class ProductSafetyMessage:
    message_type: MessageType
    problem: str

    @property
    def identity(self) -> str:
        return content_hash([self.message_type, self.problem])


@dataclass(frozen=True)
class ProductSafetyResult:
    herb_id: int
    status: Literal["complete", "uncertain"]
    messages: tuple[ProductSafetyMessage, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "herb_id": self.herb_id,
            "status": self.status,
            "messages": [asdict(message) for message in self.messages],
        }


# One concise single-line text; shared by the monolingual and the bilingual validators.
def clean_problem(value: str) -> str:
    problem = value.strip()
    if (
        not problem
        or len(problem) > MAX_CHARS
        or len(problem.split()) > MAX_WORDS
        or "\n" in problem
        or "\r" in problem
        or any(ord(char) < 32 for char in problem)
        or re.match(r"^(?:[-*#•]|\d+[.)]\s)", problem)
    ):
        raise ValueError("HERB_PRODUCT_SAFETY_INVALID_MESSAGE")
    return problem


# A malformed or oversized answer is never truncated, repaired or cached as an empty result.
def validate_product_response(raw: Any, herb_id: int) -> ProductSafetyResult:
    if (
        not isinstance(raw, dict)
        or set(raw) != {"herb_id", "status", "messages"}
        or type(raw["herb_id"]) is not int
        or raw["herb_id"] != herb_id
        or raw["status"] not in ("complete", "uncertain")
        or not isinstance(raw["messages"], list)
    ):
        raise ValueError("HERB_PRODUCT_SAFETY_INVALID_RESPONSE")
    messages: dict[str, ProductSafetyMessage] = {}
    for item in raw["messages"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"message_type", "problem"}
            or item["message_type"] not in MESSAGE_TYPES
            or not isinstance(item["problem"], str)
        ):
            raise ValueError("HERB_PRODUCT_SAFETY_INVALID_MESSAGE")
        message = ProductSafetyMessage(item["message_type"], clean_problem(item["problem"]))
        messages[message.identity] = message
    return ProductSafetyResult(herb_id, raw["status"], tuple(messages.values()))


def serialize_product(herb: Herb) -> str:
    return json.dumps(
        {"product": product_identity(herb)}, ensure_ascii=False, separators=(",", ":")
    )


# --- Bilingual extension: one answer per product serves both languages. ---


@dataclass(frozen=True)
class BilingualMessage:
    message_type: MessageType
    problem_ro: str
    problem_en: str

    @property
    def identity(self) -> str:
        return content_hash([self.message_type, self.problem_ro, self.problem_en])


@dataclass(frozen=True)
class BilingualResult:
    herb_id: int
    status: Literal["complete", "uncertain"]
    messages: tuple[BilingualMessage, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "herb_id": self.herb_id,
            "status": self.status,
            "messages": [asdict(message) for message in self.messages],
        }


# The prompt file is read directly: it is the same for Romanian and English runs.
def bilingual_prompt() -> str:
    return BILINGUAL_PROMPT_PATH.read_text(encoding="utf-8").strip()


def serialize_batch(herbs: Sequence[Herb]) -> str:
    return json.dumps(
        {"products": [safety_identity(herb) for herb in herbs]},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def batch_response_schema(herb_ids: Sequence[int]) -> dict[str, Any]:
    message = {
        "type": "object",
        "additionalProperties": False,
        "required": ["message_type", "problem_ro", "problem_en"],
        "properties": {
            "message_type": {"type": "string", "enum": list(MESSAGE_TYPES)},
            "problem_ro": {"type": "string", "minLength": 1, "maxLength": MAX_CHARS},
            "problem_en": {"type": "string", "minLength": 1, "maxLength": MAX_CHARS},
        },
    }
    product = {
        "type": "object",
        "additionalProperties": False,
        "required": ["herb_id", "status", "messages"],
        "properties": {
            "herb_id": {"type": "integer", "enum": list(herb_ids)},
            "status": {"type": "string", "enum": ["complete", "uncertain"]},
            "messages": {"type": "array", "items": message},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["products"],
        "properties": {
            "products": {
                "type": "array",
                "items": product,
                "minItems": len(herb_ids),
                "maxItems": len(herb_ids),
            }
        },
    }


# Small models sometimes mix another script into a word (a Cyrillic letter inside Romanian text).
def is_latin(text: str) -> bool:
    return all(
        not char.isalpha() or unicodedata.name(char, "").startswith("LATIN") for char in text
    )


# A malformed item rejects its whole product: there are no half-bilingual items. A well-formed
# message whose text breaks a rule (too long, a list marker, another script) is left out alone:
# a deterministic model repeats the same glitch on a retry, so the product's other messages stay.
def validate_bilingual_product(raw: Any, herb_id: int) -> BilingualResult:
    if (
        not isinstance(raw, dict)
        or set(raw) != {"herb_id", "status", "messages"}
        or type(raw["herb_id"]) is not int
        or raw["herb_id"] != herb_id
        or raw["status"] not in ("complete", "uncertain")
        or not isinstance(raw["messages"], list)
    ):
        raise ValueError("HERB_PRODUCT_SAFETY_INVALID_RESPONSE")
    messages: dict[str, BilingualMessage] = {}
    for item in raw["messages"]:
        if (
            not isinstance(item, dict)
            or set(item) != {"message_type", "problem_ro", "problem_en"}
            or item["message_type"] not in MESSAGE_TYPES
            or not isinstance(item["problem_ro"], str)
            or not isinstance(item["problem_en"], str)
        ):
            raise ValueError("HERB_PRODUCT_SAFETY_INVALID_MESSAGE")
        try:
            message = BilingualMessage(
                item["message_type"],
                clean_problem(item["problem_ro"]),
                clean_problem(item["problem_en"]),
            )
        except ValueError:
            logger.warning("herb_safety_bilingual_message_dropped herb_id=%s reason=text", herb_id)
            continue
        if not (is_latin(message.problem_ro) and is_latin(message.problem_en)):
            logger.warning(
                "herb_safety_bilingual_message_dropped herb_id=%s reason=script", herb_id
            )
            continue
        messages[message.identity] = message
    return BilingualResult(herb_id, raw["status"], tuple(messages.values()))


# The envelope is all-or-nothing; inside a valid envelope only the broken products are dropped.
# Returns the valid answers by ID and the requested IDs that were invalid or missing.
def validate_batch_response(
    raw: Any, herb_ids: Sequence[int]
) -> tuple[dict[int, BilingualResult], list[int]]:
    if (
        not isinstance(raw, dict)
        or set(raw) != {"products"}
        or not isinstance(raw["products"], list)
    ):
        raise ValueError("HERB_PRODUCT_SAFETY_INVALID_RESPONSE")
    requested = set(herb_ids)
    seen: set[int] = set()
    results: dict[int, BilingualResult] = {}
    for entry in raw["products"]:
        herb_id = entry.get("herb_id") if isinstance(entry, dict) else None
        if type(herb_id) is not int or herb_id not in requested or herb_id in seen:
            raise ValueError("HERB_PRODUCT_SAFETY_INVALID_RESPONSE")
        seen.add(herb_id)
        try:
            results[herb_id] = validate_bilingual_product(entry, herb_id)
        except ValueError:
            continue
    return results, [herb_id for herb_id in herb_ids if herb_id not in results]


# A monolingual projection keeps order, type and count of the bilingual list.
def project_language(
    herb_id: int,
    status: Literal["complete", "uncertain"],
    messages: Sequence[BilingualMessage],
    language: str,
) -> ProductSafetyResult:
    return ProductSafetyResult(
        herb_id,
        status,
        tuple(
            ProductSafetyMessage(
                message.message_type, message.problem_ro if language == "ro" else message.problem_en
            )
            for message in messages
        ),
    )


def stage_semantic(settings: Settings, stage: Stage) -> dict[str, Any]:
    semantic: dict[str, Any] = {
        "version": BILINGUAL_VERSION,
        "source": "model_knowledge_bilingual",
        "stage": stage,
        "prompt": content_hash(bilingual_prompt()),
        "validation_version": BILINGUAL_VALIDATION_VERSION,
        "max_chars": MAX_CHARS,
        "max_words": MAX_WORDS,
        "message_types": list(MESSAGE_TYPES),
    }
    return {**semantic, **model_semantic(settings)}


# The model and how it is sampled. A vLLM model thinks before it answers, within a budget.
def model_semantic(settings: Settings) -> dict[str, Any]:
    semantic: dict[str, Any] = {"model": settings.herb_safety_generation_model, "temperature": 0}
    if safety_vllm_choice(settings) is not None:
        semantic["thinking_tokens"] = THINKING_TOKENS
    return semantic


# The model only sees the safety identity, so only that identity keys its answer.
def stage_cache_key(herb: Herb, semantic: dict[str, Any], digest: str | None) -> str:
    return content_hash([safety_identity(herb), semantic, digest])


# --- Deterministic filters, applied after the cache (plan 2026-12-11, F2). ---

# A message that only denies or doubts a risk ("No known contraindications", "Nu exista dovezi")
# is not a warning. It is kept when a contrast follows ("..., but people with kidney disease...")
# because the rest of the sentence then states a real precaution.
_DENIAL_RO = re.compile(
    r"^nu (exista|sunt (cunoscute|raportate|documentate)|se cunosc|"
    r"au fost (raportate|identificate|documentate)|este cunoscut)\b"
)
_DENIAL_EN = re.compile(
    r"^(no (known|major|significant|specific|clear|solid|sufficient|reported|serious|"
    r"evidence|data|natural|nutrient|vitamin)\b|there (is|are) no\b|none (are )?known\b|"
    r"not known\b)"
)
_CONTRAST_RO = re.compile(r"(,|;)\s*(dar|insa|totusi)\b")
_CONTRAST_EN = re.compile(r"(,|;)\s*(but|however|yet)\b")


def _plain(text: str) -> str:
    stripped = "".join(
        char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char)
    )
    return " ".join(stripped.casefold().split())


def is_denial(message: BilingualMessage) -> bool:
    ro, en = _plain(message.problem_ro), _plain(message.problem_en)
    if not (_DENIAL_RO.match(ro) or _DENIAL_EN.match(en)):
        return False
    return not (_CONTRAST_RO.search(ro) or _CONTRAST_EN.search(en))


DropReason = Literal["denial", "unidentified"]


# The list a product publishes: a product the model could not identify (status `uncertain` and no
# Latin name, D4) publishes none, and the messages that only deny a risk are left out. Returns the
# filtered answer and what was dropped, with the reason, for the run's report.
def filter_result(
    herb: Herb, result: BilingualResult
) -> tuple[BilingualResult, list[tuple[DropReason, BilingualMessage]]]:
    if result.status == "uncertain" and not herb.latin:
        return BilingualResult(result.herb_id, result.status, ()), [
            ("unidentified", message) for message in result.messages
        ]
    kept: list[BilingualMessage] = []
    dropped: list[tuple[DropReason, BilingualMessage]] = []
    for message in result.messages:
        if is_denial(message):
            dropped.append(("denial", message))
        else:
            kept.append(message)
    return BilingualResult(result.herb_id, result.status, tuple(kept)), dropped


# Run semantics of a generation. Scope and the stage list decide how a generation was made, not
# whether it is still valid, so they stay out of the runtime comparison below.
def run_semantic(settings: Settings, language: str, stages: Sequence[Stage]) -> dict[str, Any]:
    return {
        "version": BILINGUAL_VERSION,
        "source": "model_knowledge_bilingual",
        "language": language,
        "prompt": content_hash(bilingual_prompt()),
        "validation_version": BILINGUAL_VALIDATION_VERSION,
        "filter_version": FILTER_VERSION,
        "max_chars": MAX_CHARS,
        "max_words": MAX_WORDS,
        "message_types": list(MESSAGE_TYPES),
        **model_semantic(settings),
        "stages": list(stages),
        "scope": settings.herb_safety_extension_products,
    }


# What a reader needs from a published bilingual generation: its language and the shape of its
# messages. A newer prompt, validator, filter or model makes the level outdated in the learning
# window (knowledge_index_levels), but the published lists stay readable until a new generation
# replaces them (plan 2026-12-11, D1).
RUNTIME_KEYS = (
    "version",
    "source",
    "language",
    "max_chars",
    "max_words",
    "message_types",
)


# Whether a stored generation can still be read by this process: exact for the single-product
# flow, and language plus message format for the bilingual extension.
def semantic_is_current(stored: Any, settings: Settings) -> bool:
    if not isinstance(stored, dict):
        return False
    if stored.get("version") != BILINGUAL_VERSION:
        return bool(stored == product_semantic(settings))
    expected = run_semantic(settings, current_language(), ())
    return all(stored.get(key) == expected[key] for key in RUNTIME_KEYS)
