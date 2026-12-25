"""The substances level of the learning: the bioactive substances a model names for a catalog
product, how much of each, and what each substance does (plan 2026-12-15). Pure logic, no I/O but
the prompt files.

Only catalog names are sent, never the corpus, so this is the one level a cloud model may build.
Every product and every substance is asked twice: an answer alone gives about 60% of the list, and
agreement of the two is the only confidence the level has. Nothing here is evidence.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from backend.ai.herbs import Herb
from backend.ai.knowledge_consolidation import term_name
from backend.ai.knowledge_text import root_key, strip_diacritics
from backend.core.herb_categories import TOP_PROPERTIES
from backend.core.report_models import DEFAULT_REPORT_OUTPUT_TOKENS

# Bumped when the meaning of the stored output changes: the published level is then outdated.
OUTPUT_VERSION = 1
# The catalog categories the level covers (the user's decision D3); the others are never asked.
CATEGORIES = ("plante medicinale", "uleiuri esentiale", "fructe", "legume", "cereale")
ESSENTIAL_OIL_CATEGORY = "uleiuri esentiale"
# The closed list of activities, as the model names them, and the property node of the facts'
# graph each one is (resources/knowledge_property_vocabulary.ro.txt).
ACTIVITIES: tuple[str, ...] = TOP_PROPERTIES
ACTIVITY_PROPERTIES: Mapping[str, str] = {
    "antibacterial": "antibacterian",
    "anti-inflammatory": "antiinflamator",
    "antiviral": "antiviral",
    "antifungal": "antifungic",
    "anticancer": "anticancerigen",
}
BASES = ("plant", "essential oil")
MEASURES = ("MIC", "IC50", "EC50")
UNITS = ("ug/mL", "uM")
# Each product and each substance is asked once (the user, 2026-12-18; it was twice, 1 and 2, and a
# published run made so still holds answers of 2). The tuple keeps the cache key of the first answer.
SAMPLES = (1,)
# 25 products were 5-7 thousand output tokens (the user's decision D12), so 40 are about 8-11
# thousand, under the 20,000 of the limit, which is the catalog's.
PRODUCTS_PER_REQUEST = 40
SUBSTANCES_PER_REQUEST = 50
MAX_OUTPUT_TOKENS = DEFAULT_REPORT_OUTPUT_TOKENS
MAX_SUBSTANCES = 10
# The synonyms a product's line carries besides its Latin and English names (D7).
MAX_LATIN_SYNONYMS = 2
MAX_ENGLISH_SYNONYMS = 3
MAX_NAME_CHARS = 120
MAX_PART_CHARS = 60
MAX_TEST_CHARS = 80
# A range that starts at 0 has no geometric mean: its lower end counts as this share of the upper.
ZERO_MINIMUM_SHARE = 0.1
_PROMPTS = Path(__file__).with_name("prompts")
PRODUCTS_PROMPT_PATH = _PROMPTS / "herb_substances_system.md"
ACTIVITIES_PROMPT_PATH = _PROMPTS / "herb_substance_activities_system.md"
_GREEK = {
    "α": "alpha",
    "β": "beta",
    "γ": "gamma",
    "δ": "delta",
    "ε": "epsilon",
    "ω": "omega",
}
_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
_MICRO = dict.fromkeys(map(ord, "µμ"), "u")


def _sha256(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


# The prompts are read directly: one file each, whatever the application language.
def products_prompt() -> str:
    return PRODUCTS_PROMPT_PATH.read_text(encoding="utf-8").strip()


def activities_prompt() -> str:
    return ACTIVITIES_PROMPT_PATH.read_text(encoding="utf-8").strip()


def covered(herb: Herb) -> bool:
    return herb.category in CATEGORIES


def is_essential_oil(herb: Herb) -> bool:
    return herb.category == ESSENTIAL_OIL_CATEGORY


# A Romanian alias among the English ones ("ulei esential de valerian") tells the model nothing.
def _english_synonyms(herb: Herb) -> list[str]:
    return sorted({name for name in herb.en_alt if not name.casefold().startswith("ulei ")})


# What the model is told about a product, and so what keys its cached answer: the id, the Latin and
# English names and a few synonyms. A product with neither name cannot be asked.
def product_line(herb: Herb) -> str | None:
    names = [name for name in (herb.latin, herb.en) if name]
    if not names:
        return None
    synonyms = [
        *sorted(set(herb.latin_synonyms))[:MAX_LATIN_SYNONYMS],
        *_english_synonyms(herb)[:MAX_ENGLISH_SYNONYMS],
    ]
    line = f"id={herb.id} | " + " | ".join(names)
    return line + (f" | also called: {', '.join(synonyms)}" if synonyms else "")


def products_message(lines: Sequence[str]) -> str:
    return "Products:\n" + "\n".join(lines)


def substances_message(names: Sequence[str]) -> str:
    return "Substances:\n" + "\n".join(
        f"id={position} | {name}" for position, name in enumerate(names, 1)
    )


# The identity of a substance within a run: its English name whatever the case, the spacing, the
# dash or the Greek letter it was written with ("α-pinene" is "alpha-pinene").
def substance_key(name: str) -> str:
    text = name.translate(_DASHES)
    for letter, word in _GREEK.items():
        text = text.replace(letter, word)
    text = " ".join(strip_diacritics(text).casefold().split())
    return text.replace(" - ", "-").replace("- ", "-").replace(" -", "-")


def product_cache_key(line: str, model: str, sample: int) -> str:
    return _sha256(["product", line, _sha256(products_prompt()), model, sample])


def substance_cache_key(key: str, model: str, sample: int) -> str:
    return _sha256(["substance", key, _sha256(activities_prompt()), model, sample])


# The products the level covers, as one hash: a catalog change makes the published level outdated,
# and the next run asks only the products whose line changed (their cache keys). `sources` is the hash
# of the public archives the amounts were taken from (migration 117), empty while none is loaded: a new
# archive outdates the level, and an empty one leaves the hash as it was.
def catalog_hash(herbs: Iterable[Herb], sources: str = "") -> str:
    lines = sorted(line for herb in herbs if covered(herb) and (line := product_line(herb)))
    return _sha256([lines, sources] if sources else lines)


# What the level was built with; the learning window compares it with the published run's.
def prompt_sha256(catalog: str) -> str:
    return _sha256(
        [
            OUTPUT_VERSION,
            products_prompt(),
            activities_prompt(),
            list(CATEGORIES),
            list(ACTIVITIES),
            len(SAMPLES),
            PRODUCTS_PER_REQUEST,
            SUBSTANCES_PER_REQUEST,
            catalog,
        ]
    )


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _text(value: Any, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    return text if text and len(text) <= limit else None


def _percent_range(low: Any, high: Any) -> tuple[float, float] | None:
    minimum, maximum = _number(low), _number(high)
    if minimum is None or maximum is None or not 0 <= minimum <= maximum <= 100:
        return None
    return minimum, maximum


@dataclass(frozen=True)
class Content:
    """One substance of a product as one answer gave it: the amount on the basis the model chose."""

    name: str
    part: str
    basis: str
    percent_min: float
    percent_max: float


@dataclass(frozen=True)
class ProductAnswer:
    herb_id: int
    # The essential oil the dried plant part holds, percent; None for a plant without one.
    oil: tuple[float, float] | None
    substances: tuple[Content, ...]

    def payload(self) -> dict[str, Any]:
        return {
            "id": self.herb_id,
            "essential_oil_percent_min": self.oil[0] if self.oil else None,
            "essential_oil_percent_max": self.oil[1] if self.oil else None,
            "substances": [
                {
                    "name": content.name,
                    "part": content.part,
                    "basis": content.basis,
                    "percent_min": content.percent_min,
                    "percent_max": content.percent_max,
                }
                for content in self.substances
            ],
        }


# One product of an answer. Any broken rule rejects the whole product, which is then asked once
# more: a list with a hole in it would read as the model's whole knowledge. A compound named twice
# keeps its first amount, and only the first MAX_SUBSTANCES are kept (the largest come first).
def validate_product(raw: Any, herb: Herb) -> ProductAnswer:
    if not isinstance(raw, dict) or type(raw.get("id")) is not int or raw["id"] != herb.id:
        raise ValueError("HERB_SUBSTANCES_INVALID_PRODUCT")
    listed = raw.get("substances")
    if not isinstance(listed, list):
        raise ValueError("HERB_SUBSTANCES_INVALID_PRODUCT")
    oil_product = is_essential_oil(herb)
    oil: tuple[float, float] | None = None
    low, high = raw.get("essential_oil_percent_min"), raw.get("essential_oil_percent_max")
    if not oil_product and (low is not None or high is not None):
        oil = _percent_range(low, high)
        if oil is None:
            raise ValueError("HERB_SUBSTANCES_INVALID_YIELD")
    substances: dict[str, Content] = {}
    for item in listed:
        if not isinstance(item, dict):
            raise ValueError("HERB_SUBSTANCES_INVALID_SUBSTANCE")
        name, part = (
            _text(item.get("name"), MAX_NAME_CHARS),
            _text(item.get("part"), MAX_PART_CHARS),
        )
        amount = _percent_range(item.get("percent_min"), item.get("percent_max"))
        basis = item.get("basis")
        if name is None or part is None or amount is None or basis not in BASES:
            raise ValueError("HERB_SUBSTANCES_INVALID_SUBSTANCE")
        # The product an essential-oil entry names is the oil itself, whatever basis was written.
        if oil_product:
            basis = "essential oil"
        elif basis == "essential oil" and oil is None:
            raise ValueError("HERB_SUBSTANCES_YIELD_MISSING")
        key = substance_key(name)
        if key and key not in substances and len(substances) < MAX_SUBSTANCES:
            substances[key] = Content(name, part, basis, *amount)
    return ProductAnswer(herb.id, oil, tuple(substances.values()))


def _objects(text: str, field: str) -> list[Any]:
    try:
        raw = json.loads(text)
    except ValueError:
        raise ValueError("HERB_SUBSTANCES_INVALID_JSON") from None
    if not isinstance(raw, dict) or not isinstance(raw.get(field), list):
        raise ValueError("HERB_SUBSTANCES_INVALID_RESPONSE")
    return list(raw[field])


# The valid products of one answer, by id. The envelope is all-or-nothing (not JSON, or an id that
# was not asked or comes twice); inside a valid envelope only the broken products are left out, and
# the caller asks them, with the missing ones, once more.
def parse_products(text: str, herbs: Sequence[Herb]) -> dict[int, ProductAnswer]:
    asked = {herb.id: herb for herb in herbs}
    seen: set[int] = set()
    answers: dict[int, ProductAnswer] = {}
    for entry in _objects(text, "products"):
        herb_id = entry.get("id") if isinstance(entry, dict) else None
        if type(herb_id) is not int or herb_id not in asked or herb_id in seen:
            raise ValueError("HERB_SUBSTANCES_INVALID_RESPONSE")
        seen.add(herb_id)
        try:
            answers[herb_id] = validate_product(entry, asked[herb_id])
        except ValueError:
            continue
    return answers


# The amount as percent of the product the catalog names: an oil-basis amount of a plant is that
# share of the essential oil the plant part holds (menthol 30-55% of 0.5-4% oil is 0.15-2.2%).
def product_range(
    content: Content, answer: ProductAnswer, oil_product: bool
) -> tuple[float, float]:
    if oil_product or content.basis == "plant" or answer.oil is None:
        return content.percent_min, content.percent_max
    return (
        content.percent_min * answer.oil[0] / 100,
        content.percent_max * answer.oil[1] / 100,
    )


@dataclass(frozen=True)
class ProductContent:
    """One substance of a product after the union of its answers (A2): `answers` says how many
    named it, and with two the product range is the envelope of both."""

    key: str
    name: str
    part: str
    basis: str
    percent_min: float
    percent_max: float
    product_min: float
    product_max: float
    answers: int
    # Where the amount comes from: the model's answer, or a public source (Dr. Duke's databases).
    origin: str = "model"


@dataclass(frozen=True)
class ProductResult:
    herb_id: int
    # How many of the two requests gave a valid answer; 0 leaves the product without data.
    answers: int
    oil: tuple[float, float] | None
    contents: tuple[ProductContent, ...]


# The union of a product's answers. The given range is the first answer's, widened by the second
# only when both chose the same basis; the product range is always the envelope.
def merge_product(herb: Herb, answers: Sequence[ProductAnswer]) -> ProductResult:
    oil_product = is_essential_oil(herb)
    merged: dict[str, ProductContent] = {}
    for answer in answers:
        for content in answer.substances:
            key = substance_key(content.name)
            low, high = product_range(content, answer, oil_product)
            known = merged.get(key)
            if known is None:
                merged[key] = ProductContent(
                    key,
                    content.name,
                    content.part,
                    content.basis,
                    content.percent_min,
                    content.percent_max,
                    low,
                    high,
                    1,
                )
                continue
            same_basis = known.basis == content.basis
            merged[key] = ProductContent(
                key,
                known.name,
                known.part,
                known.basis,
                min(known.percent_min, content.percent_min) if same_basis else known.percent_min,
                max(known.percent_max, content.percent_max) if same_basis else known.percent_max,
                min(known.product_min, low),
                max(known.product_max, high),
                known.answers + 1,
            )
    yields = [answer.oil for answer in answers if answer.oil is not None]
    oil = (min(low for low, _ in yields), max(high for _, high in yields)) if yields else None
    return ProductResult(herb.id, len(answers), oil, tuple(merged.values()))


@dataclass(frozen=True)
class Effect:
    """The concentration at which a substance showed an activity in the laboratory (D11): never a
    dose for a person."""

    measure: str
    minimum: float
    maximum: float
    unit: str
    test: str

    def payload(self) -> dict[str, Any]:
        return {
            "measure": self.measure,
            "min": self.minimum,
            "max": self.maximum,
            "unit": self.unit,
            "test": self.test,
        }


@dataclass(frozen=True)
class SubstanceAnswer:
    name_ro: str
    # Activity -> its laboratory concentration, when the model knew one.
    activities: Mapping[str, Effect | None]

    def payload(self) -> dict[str, Any]:
        return {
            "name_ro": self.name_ro,
            "activities": [
                {"activity": activity, **(effect.payload() if effect else {})}
                for activity, effect in self.activities.items()
            ],
        }


# A figure the model is unsure of comes as null or out of the lists: the activity then stays
# without one, since the figure is only shown, never counted.
def _effect(item: Mapping[str, Any]) -> Effect | None:
    unit = item.get("unit")
    unit = "".join(unit.translate(_MICRO).split()) if isinstance(unit, str) else None
    unit = next((known for known in UNITS if unit and known.casefold() == unit.casefold()), None)
    low = _number(item.get("effective_min", item.get("min")))
    high = _number(item.get("effective_max", item.get("max")))
    test = _text(item.get("test"), MAX_TEST_CHARS)
    measure = item.get("measure")
    if (
        measure not in MEASURES
        or unit is None
        or test is None
        or low is None
        or high is None
        or not 0 <= low <= high
        or high == 0
    ):
        return None
    return Effect(measure, low, high, unit, test)


# One substance of an activities answer, read back from the cache in the same shape. An activity
# outside the closed list ("antioxidant") is left out alone: the model repeats it when asked again,
# and the listed activities beside it still hold.
def validate_substance(raw: Any) -> SubstanceAnswer:
    if not isinstance(raw, dict) or not isinstance(raw.get("activities"), list):
        raise ValueError("HERB_SUBSTANCES_INVALID_SUBSTANCE")
    activities: dict[str, Effect | None] = {}
    for item in raw["activities"]:
        if not isinstance(item, dict):
            raise ValueError("HERB_SUBSTANCES_INVALID_ACTIVITY")
        if item.get("activity") in ACTIVITIES:
            activities.setdefault(item["activity"], _effect(item))
    return SubstanceAnswer(_text(raw.get("name_ro"), MAX_NAME_CHARS) or "", activities)


# The valid substances of one activities answer, by their position in the request (from 0).
def parse_substances(text: str, count: int) -> dict[int, SubstanceAnswer]:
    seen: set[int] = set()
    answers: dict[int, SubstanceAnswer] = {}
    for entry in _objects(text, "substances"):
        position = entry.get("id") if isinstance(entry, dict) else None
        if type(position) is not int or not 1 <= position <= count or position in seen:
            raise ValueError("HERB_SUBSTANCES_INVALID_RESPONSE")
        seen.add(position)
        try:
            answers[position - 1] = validate_substance(entry)
        except ValueError:
            continue
    return answers


@dataclass(frozen=True)
class SubstanceResult:
    key: str
    name_en: str
    name_ro: str
    # How many of the activities requests answered for the substance.
    answers: int
    # Per activity: {"activity", "answers", "effects"}; every one counts, whatever its answers.
    activities: tuple[dict[str, Any], ...]


# The figures of an activity: one envelope when the answers measured the same thing in the same
# unit, else each answer's own.
def _effects(found: Sequence[Effect]) -> list[dict[str, Any]]:
    if len(found) == 2 and (found[0].measure, found[0].unit) == (found[1].measure, found[1].unit):
        tests = list(dict.fromkeys(effect.test for effect in found))
        return [
            Effect(
                found[0].measure,
                min(effect.minimum for effect in found),
                max(effect.maximum for effect in found),
                found[0].unit,
                "; ".join(tests),
            ).payload()
        ]
    return [effect.payload() for effect in found]


def merge_substance(key: str, name_en: str, answers: Sequence[SubstanceAnswer]) -> SubstanceResult:
    name_ro = next((answer.name_ro for answer in answers if answer.name_ro), name_en)
    activities = []
    for activity in ACTIVITIES:
        given = [answer for answer in answers if activity in answer.activities]
        if given:
            effects = [effect for answer in given if (effect := answer.activities[activity])]
            activities.append(
                {"activity": activity, "answers": len(given), "effects": _effects(effects)}
            )
    return SubstanceResult(key, name_en, name_ro, len(answers), tuple(activities))


# Folds the other names of a substance into the kept one, after every name was asked on its own:
# `synonyms` is the reviewed list of migration 108, another name's key -> (the kept key, its English
# name). A product that held two names keeps the part and the given range of the kept name's own row
# (of the first other name in key order when it has none) and, as product range, the envelope of
# both; the kept substance keeps its own activities and gets those only another name was given. The
# migration folded the published runs by the same rule: change both together.
def fold_synonyms(
    products: Sequence[ProductResult],
    substances: Mapping[str, SubstanceResult],
    synonyms: Mapping[str, tuple[str, str]],
) -> tuple[list[ProductResult], dict[str, SubstanceResult]]:
    def kept(key: str) -> str:
        return synonyms[key][0] if key in synonyms else key

    def own_first(key: str) -> tuple[bool, str]:
        return key in synonyms, key

    folded_products: list[ProductResult] = []
    for product in products:
        held: dict[str, list[ProductContent]] = {}
        for content in product.contents:
            held.setdefault(kept(content.key), []).append(content)
        contents = []
        for key, found in held.items():
            first = min(found, key=lambda content: own_first(content.key))
            contents.append(
                replace(
                    first,
                    key=key,
                    name=first.name if first.key == key else synonyms[first.key][1],
                    product_min=min(content.product_min for content in found),
                    product_max=max(content.product_max for content in found),
                    answers=max(content.answers for content in found),
                )
            )
        folded_products.append(replace(product, contents=tuple(contents)))
    named: dict[str, list[SubstanceResult]] = {}
    for key, substance in substances.items():
        named.setdefault(kept(key), []).append(substance)
    folded: dict[str, SubstanceResult] = {}
    for key, group in named.items():
        group.sort(key=lambda substance: own_first(substance.key))
        first_named = group[0]
        if len(group) == 1 and first_named.key == key:
            folded[key] = first_named
            continue
        given: dict[str, dict[str, Any]] = {}
        for substance in group:
            for entry in substance.activities:
                given.setdefault(str(entry["activity"]), entry)
        folded[key] = SubstanceResult(
            key,
            first_named.name_en if first_named.key == key else synonyms[first_named.key][1],
            first_named.name_ro,
            max(substance.answers for substance in group),
            tuple(given[activity] for activity in ACTIVITIES if activity in given),
        )
    return folded_products, folded


# The central estimate of a range: secondary metabolites are spread log-normally, so the geometric
# mean of the ends, not the arithmetic one, which would be almost the maximum (A7).
def central_amount(minimum: float, maximum: float) -> float:
    if maximum <= 0:
        return 0.0
    return math.sqrt((minimum if minimum > 0 else ZERO_MINIMUM_SHARE * maximum) * maximum)


# A product's score for an activity: the sum, over its substances with that activity, of their
# central amounts. It ranks content, never efficacy.
def activity_score(ranges: Iterable[tuple[float, float]]) -> float:
    return sum(central_amount(minimum, maximum) for minimum, maximum in ranges)


# The node of a substance in the facts' graph: its Romanian name through the same normalization
# and reviewed synonyms as the facts' unlinked names, so the model's "cvercetina" is the sources'.
def constituent_node(name_ro: str, synonyms: Mapping[str, str]) -> str | None:
    name = term_name(name_ro)
    if not name:
        return None
    return "constituent:" + synonyms.get(root_key(name) or name, name)


# The edges a run adds under its own id (A9): product contains constituent, for every substance the
# model named, and constituent has property, for every activity it was given (one answer or both,
# the user 2026-12-18). The support is the number of answers; two substances that become one node
# keep the larger.
def model_edges(
    herb_names: Mapping[int, str],
    products: Iterable[ProductResult],
    substances: Mapping[str, SubstanceResult],
    synonyms: Mapping[str, str],
) -> list[tuple[str, str, str, int]]:
    edges: dict[tuple[str, str, str], int] = {}
    nodes = {
        key: node
        for key, substance in substances.items()
        if (node := constituent_node(substance.name_ro, synonyms)) is not None
    }
    for product in products:
        herb = herb_names.get(product.herb_id)
        for content in product.contents:
            node = nodes.get(content.key)
            if herb and node:
                edge = (f"herb:{herb}", "contains", node)
                edges[edge] = max(edges.get(edge, 0), content.answers)
    used = {dst for _src, _relation, dst in edges}
    for key, node in nodes.items():
        if node in used:
            for entry in substances[key].activities:
                edge = (node, "property", "property:" + ACTIVITY_PROPERTIES[str(entry["activity"])])
                edges[edge] = max(edges.get(edge, 0), int(entry["answers"]))
    return [
        (src, relation, dst, support) for (src, relation, dst), support in sorted(edges.items())
    ]


# The same edges for either graph (plan 2026-12-18, E1), whose constituent and property nodes carry
# the language's names: rebuilt from a published run's rows, so a change of the rule above reaches a
# run already published (the edges `kg_edges` holds from its build are no longer read). `contents` are (the product's Romanian catalog name, substance key, answers) and
# `substances` (key -> English name, Romanian name, (activity, answers) pairs). A product key is
# the catalog's Romanian name in both languages.
def language_model_edges(
    contents: Iterable[tuple[str, str, int]],
    substances: Mapping[str, tuple[str, str, Sequence[tuple[str, int]]]],
    synonyms: Mapping[str, str],
    language: str,
) -> list[tuple[str, str, str, int]]:
    english = language == "en"
    nodes = {
        key: node
        for key, (name_en, name_ro, _) in substances.items()
        if (node := constituent_node(name_en if english else name_ro, synonyms)) is not None
    }
    edges: dict[tuple[str, str, str], int] = {}
    for herb, key, answers in contents:
        node = nodes.get(key)
        if node:
            edge = (f"herb:{herb}", "contains", node)
            edges[edge] = max(edges.get(edge, 0), answers)
    used = {dst for _src, _relation, dst in edges}
    for key, node in nodes.items():
        if node in used:
            for activity, answers in substances[key][2]:
                name = activity if english else ACTIVITY_PROPERTIES[activity]
                edge = (node, "property", f"property:{name}")
                edges[edge] = max(edges.get(edge, 0), answers)
    return [
        (src, relation, dst, support) for (src, relation, dst), support in sorted(edges.items())
    ]
