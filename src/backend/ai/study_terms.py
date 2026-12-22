"""The names a study search uses: only English and Latin ones go to Europe PMC, PubMed and
ClinicalTrials.gov.

The catalog's condition synonyms mix Romanian and English without a language column, so each is
classified with the shipped Hunspell word lists; only the clearly Romanian ones are left out.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable, Sequence
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any, Literal

from backend.ai.client import AIUnavailable
from backend.ai.conditions import _fold_word, _normalize
from backend.ai.herb_repository import HerbCatalogUnavailable
from backend.ai.herbs import Herb, HerbCatalog, load_herbs
from backend.ai.product_name_translation import ProductNames

logger = logging.getLogger("naturist.studies")

TRANSLATION_PROMPT = (
    Path(__file__).resolve().parent / "prompts" / "study_condition_translation_system.md"
)
# Shorter terms ("TA", "IR") match far more than the condition they abbreviate.
MIN_TERM_CHARS = 3
# Catalog names that in articles mostly mean something else ("elder" is an old person); left out
# when the product has other names.
AMBIGUOUS_NAMES = frozenset({"elder"})


@lru_cache(maxsize=1)
def _word_lists() -> tuple[frozenset[str], frozenset[str]]:
    """(English, Romanian) dictionary stems, diacritics and case folded."""
    root = files("scripts").joinpath("dictionaires")

    def stems(folder: str, name: str) -> frozenset[str]:
        lines = root.joinpath(folder).joinpath(name).read_text(encoding="utf-8").splitlines()
        return frozenset(
            _normalize(line.partition("/")[0]) for line in lines[1:] if line and line[0].isalpha()
        )

    english = stems("en", "en_US.dic")
    romanian = stems("ro", "ro_RO.dic")
    return english, romanian | frozenset(_fold_word(word) for word in romanian)


def _english_forms(word: str) -> Iterable[str]:
    yield word
    for suffix, replacement in (("ies", "y"), ("es", ""), ("s", ""), ("ing", ""), ("ed", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            yield word[: -len(suffix)] + replacement


# Which dictionary recognises more of a synonym's words; "unknown" covers a tie and the medical
# terms neither knows.
def synonym_language(term: str) -> Literal["en", "ro", "unknown"]:
    english, romanian = _word_lists()
    words = _normalize(term).split()
    en = sum(any(form in english for form in _english_forms(word)) for word in words)
    ro = sum(word in romanian or _fold_word(word) in romanian for word in words)
    return "en" if en > ro else "ro" if ro > en else "unknown"


def _unique(terms: Iterable[str]) -> tuple[str, ...]:
    found: dict[str, str] = {}
    for term in terms:
        clean = " ".join(str(term or "").replace('"', " ").replace("\\", " ").split())
        if len(clean) >= MIN_TERM_CHARS:
            found.setdefault(clean.casefold(), clean)
    return tuple(found.values())


# Latin names are the scientific ones English articles use; supplements have none.
def product_search_terms(herb: Herb) -> tuple[str, ...]:
    terms = _unique((herb.latin, *herb.latin_synonyms, herb.en, *herb.en_alt))
    clear = tuple(term for term in terms if term.casefold() not in AMBIGUOUS_NAMES)
    return clear or terms


def condition_search_terms(english: str, synonyms: Sequence[str]) -> tuple[str, ...]:
    try:
        kept = [term for term in synonyms if synonym_language(term) != "ro"]
    except OSError as error:
        logger.warning("study_dictionary_unavailable type=%s", type(error).__name__)
        kept = list(synonyms)
    return _unique((english, *kept))


def search_query(product: Collection[str], condition: Collection[str]) -> str:
    def group(terms: Collection[str]) -> str:
        return "(" + " OR ".join(f'TITLE_ABS:"{term}"' for term in terms) + ")"

    return f"{group(product)} AND {group(condition)} AND OPEN_ACCESS:y AND HAS_FT:y"


# PubMed's pair of the query above: title and abstract, and only articles the model can judge.
def pubmed_query(product: Collection[str], condition: Collection[str]) -> str:
    def group(terms: Collection[str]) -> str:
        return "(" + " OR ".join(f'"{term}"[tiab]' for term in terms) + ")"

    return f"{group(product)} AND {group(condition)} AND hasabstract"


# ClinicalTrials.gov's pair: its intervention and condition fields, each with any of the names.
def clinical_trials_query(product: Collection[str], condition: Collection[str]) -> tuple[str, str]:
    def group(terms: Collection[str]) -> str:
        return " OR ".join(f'"{term}"' for term in terms)

    return group(product), group(condition)


def catalog_conditions(
    connection: Any, names: Sequence[str]
) -> dict[str, tuple[int, str, list[str]]]:
    """name -> (ID, English name, every synonym) for the names the catalog holds. Read from the
    tables: the English dictionary snapshot keeps only the English name."""
    rows = connection.execute(
        "SELECT c.name, c.id, c.en, s.synonym FROM medical_conditions c "
        "LEFT JOIN medical_condition_synonyms s ON s.medical_condition_id = c.id "
        "WHERE c.name = ANY(%s) ORDER BY c.id, s.id",
        (list(names),),
    ).fetchall()
    found: dict[str, tuple[int, str, list[str]]] = {}
    for name, condition_id, english, synonym in rows:
        synonyms = found.setdefault(name, (condition_id, english, []))[2]
        if synonym:
            synonyms.append(synonym)
    return found


# One matcher per catalog snapshot: building it expands every name's inflections.
@lru_cache(maxsize=2)
def _product_names(catalog: HerbCatalog) -> ProductNames:
    return ProductNames(catalog.herbs, "ro")


# A condition the AI named that the catalog lacks, translated by the local identification model;
# None when it cannot, and the condition is then not searched. A product name inside it is written
# in English before the model sees it (product_name_translation).
def translate_condition(name: str) -> str | None:
    from backend.ai import condition_ai

    def send(text: str, hidden: list[str]) -> str | None:
        try:
            answer = condition_ai._client().complete_json(
                TRANSLATION_PROMPT.read_text(encoding="utf-8"),
                text,
                condition_ai.settings.condition_ai_max_output_tokens,
            )
        except (AIUnavailable, ValueError) as error:
            logger.warning("study_condition_translation_failed type=%s", type(error).__name__)
            return None
        english = answer.get("english") if isinstance(answer, dict) else None
        if not isinstance(english, str):
            return None
        for index, value in enumerate(hidden):
            if f"[[{index}]]" not in english:
                return None
            english = english.replace(f"[[{index}]]", value)
        return english

    try:
        names = _product_names(load_herbs())
    except HerbCatalogUnavailable as error:
        logger.warning("study_condition_translation_failed type=%s", type(error).__name__)
        return None
    english = names.translate(name, send).text
    if english is None or len(english) > condition_ai.MAX_NAME_CHARS:
        return None
    return " ".join(english.split()) or None
