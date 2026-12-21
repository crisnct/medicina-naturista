"""Small, validated intent decisions through the existing local Ollama model."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from backend.ai import classifier_model
from backend.ai.client import OllamaReportClient
from backend.ai.conditions import _normalize
from backend.ai.herb_repository import HerbCatalogUnavailable
from backend.ai.herbs import HerbCatalog
from backend.ai.providers import (
    LOCAL_CLASSIFIER_CONTEXT_TOKENS,
    LOCAL_CLASSIFIER_NUM_GPU,
    ProviderConfig,
)
from backend.ai.query_terms import plain
from backend.config import Settings
from backend.core.errors import ModelLoadRequired
from backend.core.herb_categories import (
    CATEGORY_ALIASES,
    GLOBAL_TOP_ALIASES,
    HERB_CATEGORIES,
    HerbCategory,
    TopClarification,
    TopProperty,
)
from backend.core.language import current_language, read_prompt
from backend.core.learning import (
    DOSSIERS_LEVEL,
    DREAMS_LEVEL,
    FACTS_LEVEL,
    INDEX_LEVEL,
    LEVEL_ORDER,
    LINKS_LEVEL,
    MICROBES_LEVEL,
    POSITIVE_LEVEL,
    SAFETY_LEVEL,
    SUBSTANCES_LEVEL,
    THEMES_LEVEL,
    Level,
)
from backend.core.source_scope import restricted

logger = logging.getLogger("naturist.classification")
MessageIntent = Literal["remedii", "planta", "diverse", "email_raport", "top_plante"]
PROMPT = Path(__file__).parent / "prompts" / "message_classification_system.md"


class MessageClassification(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    intent: MessageIntent
    herb_name: str | None = Field(default=None, min_length=1, max_length=160)
    email_address: str | None = Field(default=None, min_length=1, max_length=254)
    top_count: int | None = Field(default=None, ge=1, le=10000)
    top_category: HerbCategory | None = None
    top_condition: str | None = Field(default=None, min_length=1, max_length=240)
    top_clarification: TopClarification | None = None
    # A top by the products' bioactive substances with this activity (the substances level); never
    # the model's decision, only explicit_herb_top's.
    top_property: TopProperty | None = None
    # A top by the content of one named substance (the substances level), as the message wrote it;
    # the answer looks it up in the published run. Never the model's decision, only
    # explicit_herb_top's.
    top_substance: str | None = Field(default=None, min_length=1, max_length=80)
    # The top of the active substances by how many products hold them (the substances level); True
    # or None.
    top_active_substances: bool | None = None
    # A top of the substances by their score against one named microorganism (the microbes level),
    # as the message wrote it; the answer looks it up in the catalog. Never the model's decision,
    # only explicit_herb_top's, and only for the administrator.
    top_microbe: str | None = Field(default=None, min_length=1, max_length=120)
    # The bacteria one named bacteriophage attacks ("ce bacterii ataca Escherichia phage T4"), as the
    # message wrote it; the answer looks it up in the catalog. Never the model's decision, only
    # explicit_herb_top's, and only for the administrator.
    top_phage: str | None = Field(default=None, min_length=1, max_length=120)
    needs_clarification: bool = False

    @model_validator(mode="after")
    def valid_fields(self) -> MessageClassification:
        if self.intent != "planta" and self.herb_name is not None:
            raise ValueError("herb_name is only valid for planta")
        if self.intent != "email_raport" and self.email_address is not None:
            raise ValueError("email_address is only valid for email_raport")
        if self.intent != "top_plante" and any(
            value is not None
            for value in (
                self.top_count,
                self.top_category,
                self.top_condition,
                self.top_clarification,
                self.top_property,
                self.top_substance,
                self.top_active_substances,
                self.top_microbe,
                self.top_phage,
            )
        ):
            raise ValueError("top_count is only valid for top_plante")
        if self.intent == "top_plante" and not self.needs_clarification and self.top_count is None:
            raise ValueError("top_plante needs a count or clarification")
        if self.intent == "top_plante":
            if self.top_condition is not None and not self.top_condition.strip():
                raise ValueError("top_condition must name a subject")
            if self.needs_clarification != (self.top_clarification is not None):
                raise ValueError("top clarification needs an explicit reason")
            if self.top_clarification == "count" and self.top_count is not None:
                raise ValueError("count clarification must not include a count")
            if self.top_clarification == "category" and self.top_category is not None:
                raise ValueError("category clarification must not select a category")
        if self.intent == "planta" and not self.needs_clarification and not self.herb_name:
            raise ValueError("planta needs a name or clarification")
        return self


def explicit_remedy_request(message: str) -> MessageClassification | None:
    """A single explicit remedy request already supplies its intent and subject."""
    normalized = _normalize(message)
    if current_language() == "en":
        if normalized in {"remedies", "natural remedies", "treatments", "natural treatments"}:
            return MessageClassification(intent="remedii", needs_clarification=True)
        if re.fullmatch(
            r"(?:(?:please|find|show me|give me|i want) )?(?:natural |herbal )?(?:remedies|treatments)(?: for| against) .+",
            normalized,
        ) and not re.search(r"\b(email|report|top|do not)\b|@", normalized):
            return MessageClassification(intent="remedii")
    if normalized in {"remedii", "remedii naturale", "remedii naturiste", "tratamente naturiste"}:
        return MessageClassification(intent="remedii", needs_clarification=True)
    match = re.fullmatch(
        r"(?:(?:te|va) rog )?"
        r"(?:(?:cauta|caut|vreau|doresc|as vrea|da mi|recomanda mi|arata mi|gaseste mi|gaseste) )?"
        r"(?:remedii(?:le)?|tratamente(?:le)?)(?: (?:naturale|naturiste))? "
        r"(?:for|against|pentru|contra|impotriva) (.+)",
        normalized,
    )
    if match is None:
        return None
    # Compound commands, quoted/negative requests and unrelated actions still
    # need semantic classification. Several conditions are one remedy request.
    if (
        "@" in message
        or re.search(
            r"\b(email|mail|raport|trimite|trimiterea|top|compara|nu cauta|nu vreau)\b",
            normalized,
        )
        or re.search(r"[\"«»„”]", message)
    ):
        return None
    if match[1] in {"mine", "noi", "asta", "aceasta", "ceva", "o afectiune"}:
        return MessageClassification(intent="remedii", needs_clarification=True)
    return MessageClassification(intent="remedii")


@dataclass(frozen=True)
class KnowledgeRequest:
    level: Level
    # The optional "about <subject>" part, normalized; recognized later against the catalogs.
    subject: str | None = None


# The levels by the names a message may call them, in either language (normalized: no diacritics).
_LEVEL_NAMES: dict[str, Level] = {
    **dict.fromkeys(("index", "indexul", "indexului"), INDEX_LEVEL),
    **dict.fromkeys(("clasamente", "clasamentele", "clasamentelor", "rankings"), POSITIVE_LEVEL),
    **dict.fromkeys(("siguranta", "sigurantei", "safety"), SAFETY_LEVEL),
    **dict.fromkeys(("substante", "substantele", "substantelor", "substances"), SUBSTANCES_LEVEL),
    **dict.fromkeys(
        ("microorganisme", "microorganismele", "microorganismelor", "microorganisms", "microbes"),
        MICROBES_LEVEL,
    ),
    **dict.fromkeys(("fapte", "faptele", "faptelor", "facts"), FACTS_LEVEL),
    **dict.fromkeys(("dosare", "dosarele", "dosarelor", "dossiers"), DOSSIERS_LEVEL),
    **dict.fromkeys(("teme", "temele", "temelor", "themes"), THEMES_LEVEL),
    **dict.fromkeys(("conexiuni", "conexiunile", "conexiunilor", "links"), LINKS_LEVEL),
    **dict.fromkeys(("vise", "visele", "viselor", "dreams"), DREAMS_LEVEL),
}
_NAMES = "|".join(sorted(_LEVEL_NAMES, key=len, reverse=True))

# The whole message must be the request, so a health message mentioning a vertebra ("durere la
# nivelul L6") or a number never becomes one; a bare "L3" or a bare name needs the word for
# knowledge or level.
_KNOWLEDGE_PATTERNS = (
    re.compile(
        r"(?:(?:te|va) rog )?"
        r"(?:(?:da mi|dati mi|arata mi|aratati mi|afiseaza|afiseaza mi|listeaza|vreau|as vrea"
        r"|doresc|vreau sa vad) )?"
        r"(?:(?:toate )?(?P<knowledge>cunostintele|cunostinte)"
        r"(?: (?:de pe|de la|din|pe|la|de))? )?"
        r"(?:(?P<word>nivelul|nivelului|nivel|level) (?:l?(?P<level>[0-9]{1,2})|(?P<name>"
        + _NAMES
        + r"))"
        r"|l(?P<short>[0-9]{1,2})|(?P<bare>" + _NAMES + r"))"
        r"(?: (?:despre|pentru|legate de|privind|cu privire la) (?P<subject>.+))?"
    ),
    re.compile(
        r"(?:please )?"
        r"(?:(?:show me|give me|show|list|display|i want|i d like) )?"
        r"(?:(?:all )?(?:the )?(?P<knowledge>knowledge)(?: (?:on|from|at|of|in))?(?: the)? )?"
        r"(?:(?P<word>level) (?:l?(?P<level>[0-9]{1,2})|(?P<name>" + _NAMES + r"))"
        r"|(?:the )?(?P<named>" + _NAMES + r") (?P<word_after>level)"
        r"|l(?P<short>[0-9]{1,2})|(?P<bare>" + _NAMES + r"))(?: knowledge)?"
        r"(?: (?:about|on|for|regarding|related to) (?P<subject>.+))?"
    ),
)


# "Da-mi cunostintele de pe nivelul fapte despre gastrita", "nivelul L5" or "knowledge level 4":
# the level, by its name or the number it is shown with (its place in LEVEL_ORDER), and the optional
# subject, read locally in either language, without the model. The microbes (the microorganisms of the substances) are the administrator's:
# for everyone else the message is no request and goes on as before.
def explicit_knowledge_request(message: str) -> KnowledgeRequest | None:
    normalized = _normalize(message)
    for pattern in _KNOWLEDGE_PATTERNS:
        match = pattern.fullmatch(normalized)
        if match is None:
            continue
        groups = match.groupdict()
        if not (groups["knowledge"] or groups["word"] or groups.get("word_after")):
            continue
        name = groups["name"] or groups.get("named") or groups["bare"]
        if name:
            level = _LEVEL_NAMES[name]
        else:
            number = int(groups["level"] or groups["short"])
            if number >= len(LEVEL_ORDER):
                continue
            level = LEVEL_ORDER[number]
        if level == MICROBES_LEVEL and restricted():
            return None
        return KnowledgeRequest(level, groups["subject"] or None)
    return None


# "Detalii despre Escherichia coli", "toate informatiile despre bacteria E. coli", "details about
# Escherichia phage T4", "detalii despre limonen": everything the database holds about one
# microorganism (plan 2026-12-18-detalii-despre-microorganism.md, D3) or one bioactive substance
# (plan 2026-12-21-detalii-despre-substanta.md, A1), for the administrator alone. Normalized text;
# the whole message is the request, so "spune-mi despre X" or "ce stii despre X" stay what they are.
# The word for the kind in front of the name ("bacteria", "bacteriofagul", "substanta activa") is
# dropped.
_DETAILS_LEAD = (
    r"(?:(?:the )?(?:bacteria|bacterium|bacteriei|bacteriile|bacteriofagul|bacteriofagului|fagul"
    r"|fagului|bacteriophage|virusul|virusului|fungul|fungului|microorganismul|microorganismului"
    r"|microorganism|germenul|substanta activa|substantei active|substanta|substantei|compusul"
    r"|compusului|active substance|substance|compound) )?"
)
_DETAILS = (
    re.compile(
        r"(?:(?:te|va) rog )?"
        r"(?:(?:vreau|doresc|as vrea|da mi|dati mi|arata mi|aratati mi|afiseaza|afiseaza mi) )?"
        r"(?:toate )?(?:detalii|detaliile|informatii|informatiile) despre "
        + _DETAILS_LEAD
        + r"(?P<name>[^;\n]{2,120})"
    ),
    re.compile(
        r"(?:please )?"
        r"(?:(?:i want|i d like|give me|show me|tell me) )?"
        r"(?:all )?(?:the )?(?:details|information) (?:about|on) "
        + _DETAILS_LEAD
        + r"(?P<name>[^;\n]{2,120})"
    ),
)


def explicit_details(message: str) -> str | None:
    """The name a "details about <name>" request wrote, or None. The catalog and the substances
    decide later whether it is a microorganism or a substance (no I/O here); no model decides
    anything."""
    if restricted():
        return None
    normalized = _normalize(message)
    for pattern in _DETAILS:
        match = pattern.fullmatch(normalized)
        if match is not None:
            return " ".join(match["name"].split())
    return None


# "Cerceteaza formula antibacteriana", "cerceteaza o formula antifungica", "research the antiviral
# formula": the shortest list of products that covers all the catalog's bacteria, fungi or viruses,
# for the administrator alone (plan 2026-12-18-formula-antimicrobiana.md, D1, D5, A12, A13; the
# share of the catalog is no longer asked, it is always all). Normalized text, the whole message is
# the request; no model decides anything.
_FORMULA_KINDS = {
    "antibacteriana": "bacterium",
    "antifungica": "fungus",
    "antimicotica": "fungus",
    "antivirala": "virus",
    "antibacterial": "bacterium",
    "antifungal": "fungus",
    "antiviral": "virus",
    # Over catalog conditions instead of microorganisms (plan
    # 2026-12-19-formule-antiinflamatoare-si-anticancerigena.md).
    "antiinflamatoare": "inflammation",
    "anti inflamatoare": "inflammation",
    "anticancerigena": "cancer",
    "anticanceroasa": "cancer",
    "antitumorala": "cancer",
    "antiinflammatory": "inflammation",
    "anti inflammatory": "inflammation",
    "anticancer": "cancer",
    "antitumor": "cancer",
    "antitumour": "cancer",
}
_MICROBE_FORMULA = (
    re.compile(
        r"(?:te rog )?cerceteaza (?:mi )?(?:o )?formula (?P<kind>antibacteriana|antifungica"
        r"|antimicotica|antivirala|anti ?inflamatoare|anticancerigena|anticanceroasa|antitumorala)"
    ),
    re.compile(
        r"(?:please )?research (?:the |a |an )?(?P<kind>antibacterial|antifungal|antiviral"
        r"|anti ?inflammatory|anticancer|antitumou?r) formula"
    ),
)


def explicit_microbe_formula(message: str) -> str | None:
    """The kind (bacterium, fungus, virus, cancer or inflammation) a formula request wrote, or None;
    None for everyone but the administrator."""
    if restricted():
        return None
    normalized = _normalize(message)
    for pattern in _MICROBE_FORMULA:
        match = pattern.fullmatch(normalized)
        if match is not None:
            return _FORMULA_KINDS[match["kind"]]
    return None


# A longer category phrase owns its span; a separate generic phrase still counts.
def _top_categories(normalized: str) -> set[HerbCategory]:
    matches = [
        (category, match.start(), match.end())
        for category, aliases in CATEGORY_ALIASES.items()
        for alias in aliases
        for match in re.finditer(r"\b" + re.escape(alias) + r"\b", normalized)
    ]
    return {
        category
        for category, start, end in matches
        if not any(
            other_start <= start and end <= other_end and (other_start < start or end < other_end)
            for _, other_start, other_end in matches
        )
    }


def _top_decision(
    count: int | None,
    category: HerbCategory | None,
    *,
    unknown: bool = False,
    condition: str | None = None,
    missing_condition: bool = False,
) -> MessageClassification:
    reason: TopClarification | None = (
        "category"
        if unknown
        else "condition"
        if missing_condition
        else "count"
        if count is None or not 1 <= count <= 10000
        else None
    )
    return MessageClassification(
        intent="top_plante",
        top_count=count if count is not None and 1 <= count <= 10000 else None,
        top_category=None if unknown else category,
        top_condition=condition,
        top_clarification=reason,
        needs_clarification=reason is not None,
    )


def _condition_herb_top(message: str, context: dict[str, object]) -> MessageClassification | None:
    normalized = _normalize(message)
    if re.search(r'["«»„”\n;]', message) or re.search(
        r"\b(email|mail|raport|nu|compara|trimite)\b|@", normalized
    ):
        return None
    parts = re.split(
        r"\b(?:for|against|pentru|contra|[iî]mpotriva)\b", message, maxsplit=1, flags=re.I
    )
    if len(parts) == 2:
        base = explicit_herb_top(parts[0].strip(), {}, for_condition=True)
        if base is not None:
            subject = _normalize(parts[1])
            missing = subject in {"", "o afectiune", "ceva", "asta", "mine", "noi"}
            missing = missing or len(subject) > 240
            return _top_decision(
                base.top_count,
                base.top_category,
                unknown=base.top_clarification == "category",
                condition=None if missing else subject,
                missing_condition=missing,
            )
    if context.get("pending_clarification") != "top_plante":
        return None
    saved = context.get("top_condition")
    condition = saved if isinstance(saved, str) else None
    reason = context.get("top_clarification")
    count = context.get("top_count")
    count = count if type(count) is int else None
    category = context.get("top_category")
    category = category if category in HERB_CATEGORIES else None
    if reason == "condition":
        # New complete commands belong to their own route, even during clarification.
        if complete_general_question(message) or re.search(
            r"\b(top|topul|primele|cele mai|remedii|tratamente|despre|cauta|cum|ce|la ce)\b",
            normalized,
        ):
            return None
        if re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", message.strip()):
            choices = context.get("top_condition_choices")
            position = int(message.strip()) if re.fullmatch(r"\d+", message.strip()) else 0
            if isinstance(choices, (list, tuple)) and 1 <= position <= len(choices):
                choice = choices[position - 1]
                if isinstance(choice, str):
                    return _top_decision(count, category, condition=choice)
            return _top_decision(
                count, category, condition=condition, missing_condition=condition is None
            )
        subject = _normalize(parts[1]) if len(parts) == 2 and not parts[0].strip() else normalized
        if subject and len(subject) <= 240:
            return _top_decision(count, category, condition=subject)
        return _top_decision(count, category, condition=condition, missing_condition=True)
    if (condition is not None or context.get("top_condition_required") is True) and reason in {
        "count",
        "category",
    }:
        base = explicit_herb_top(
            message,
            {
                **context,
                "top_condition": None,
                "top_condition_choices": (),
                "top_condition_required": False,
            },
        )
        if base is not None:
            # Only short replies inherit the disease; a new top replaces the old request.
            if re.search(r"\b(top|topul|primele|cele mai)\b", normalized):
                return base
            return _top_decision(
                base.top_count,
                base.top_category,
                unknown=base.top_clarification == "category",
                condition=condition,
                missing_condition=condition is None,
            )
    return None


# The forms of each activity of a top by bioactive substances, in normalized Romanian and English
# text ("antibacteriene", "antimicotic" for antifungal, "antitumoral" for anticancer).
_TOP_ACTIVITIES: tuple[tuple[TopProperty, str], ...] = (
    ("antibacterial", r"antibacteri(?:an|ana|ene|eni|al)"),
    ("anti-inflammatory", r"anti ?inflam(?:ator|atoare|atori|atorii|matory)"),
    ("antiviral", r"antiviral(?:a|e|i)?"),
    ("antifungal", r"anti(?:fungic|micotic)(?:a|e|i)?|antifungal|antimycotic"),
    (
        "anticancer",
        r"anticancerigen(?:a|e|i)?|anticancero(?:s|asa|ase|si)|antitumoral(?:a|e|i)?"
        r"|anticancer|antitumou?r",
    ),
)
# What may stand beside the activity in such a request: the products as a whole, never a category
# (one top over all the products, the user's decision D5).
_TOP_ACTIVITY_WORDS = re.compile(
    r"\b(?:plante(?:le)?|produse(?:le)?(?: naturiste)?|herbs|plants|(?:natural )?products"
    r"|cu|efect(?:e)?|actiune|activitate|proprietati|with|effect|activity|properties)\b"
)


# The activity a top's subject names when it names nothing else ("plante antibacteriene",
# "antifungal products"), for the administrator alone (decision D6): everyone else's message goes
# on as before. No model decides it.
def _top_activity(domain: str) -> TopProperty | None:
    if restricted():
        return None
    found = [
        (activity, match)
        for activity, forms in _TOP_ACTIVITIES
        for match in re.finditer(r"\b(?:" + forms + r")\b", domain)
    ]
    if len(found) != 1:
        return None
    activity, match = found[0]
    rest = domain[: match.start()] + " " + domain[match.end() :]
    return activity if not _TOP_ACTIVITY_WORDS.sub(" ", rest).strip() else None


# "Top 10 substante active impotriva Staphylococcus aureus", "top 5 bioactive substances against
# Candida albicans": the substances ranked by their score against the microorganism that follows,
# for the administrator alone (the microbes level, decision D5). Normalized text, so no
# diacritics. The name is looked up in the microorganism catalog later (no catalog I/O here); no
# model decides it.
_TOP_MICROBE = re.compile(
    r"(?:(?:te|va) rog )?(?:(?:da mi|arata mi|vreau|doresc|as vrea|show me|give me|i want) )?"
    r"(?:top(?:ul)?|primele|best)(?:\s+(?P<count>\d+))?\s+"
    r"(?:substante(?:le)?(?:\s+(?:active|bioactive))?|(?:(?:active|bioactive)\s+)?substances)\s+"
    r"(?:impotriva|contra|pentru|against|for)\s+(?P<name>[^;\n]{2,120})"
)


def _top_microbe(normalized: str) -> MessageClassification | None:
    if restricted():
        return None
    match = _TOP_MICROBE.fullmatch(normalized)
    if match is None:
        return None
    count = int(match["count"]) if match["count"] else 100
    if not 1 <= count <= 10000:
        return None
    return MessageClassification(
        intent="top_plante", top_count=count, top_microbe=" ".join(match["name"].split())
    )


# "Ce bacterii ataca Escherichia phage T4", "care sunt bacteriile tinta ale ...", "what bacteria does
# ... attack": the bacteria of one bacteriophage, for the administrator alone like the top above.
# Normalized text, so the hyphen of a name is already a space; the name is looked up in the catalog
# later (no catalog I/O here). The lead words of a name ("bacteriofagul") are dropped.
_PHAGE_LEAD = r"(?:(?:the )?(?:bacteriofagul|bacteriofagului|fagul|fagului|bacteriophage) )?"
_PHAGE_HOSTS = (
    re.compile(
        r"(?:(?:te|va) rog )?(?:(?:spune mi|arata mi|da mi|vreau sa stiu|as vrea sa stiu) )?"
        r"(?:pe )?(?:ce|care|cate) bacterii (?:le )?"
        r"(?:ataca|distruge|infecteaza|omoara|lizeaza|vizeaza|tinteste) "
        + _PHAGE_LEAD
        + r"(?P<name>[^;\n]{2,120})"
    ),
    re.compile(
        r"(?:(?:spune mi|arata mi|da mi) )?(?:care sunt )?"
        r"(?:bacteriile tinta|bacteriile gazda|gazdele)(?: ale| lui| a)? "
        + _PHAGE_LEAD
        + r"(?P<name>[^;\n]{2,120})"
    ),
    re.compile(
        r"(?:please )?(?:(?:tell me|show me) )?(?:what|which) bacteria (?:does|do|can) "
        + _PHAGE_LEAD
        + r"(?P<name>[^;\n]{2,120}?) (?:attack|kill|infect|target|destroy|lyse)"
    ),
    re.compile(
        r"(?:(?:tell me|show me) )?(?:what|which) are the (?:target |host )?(?:bacteria|hosts) of "
        + _PHAGE_LEAD
        + r"(?P<name>[^;\n]{2,120})"
    ),
)


def _phage_hosts(normalized: str) -> MessageClassification | None:
    if restricted():
        return None
    for pattern in _PHAGE_HOSTS:
        match = pattern.fullmatch(normalized)
        if match is not None:
            return MessageClassification(
                intent="top_plante", top_count=1, top_phage=" ".join(match["name"].split())
            )
    return None


# "plante cu cea mai mare concentratie de citral", "produse bogate in geranial", "plants with the
# highest content of citral": the substance is whatever follows, looked up in the published run
# later (no catalog I/O here). Normalized text, so no diacritics.
_TOP_SUBSTANCE = re.compile(
    r"(?:(?:plante(?:le)?|produse(?:le)?|herbs|plants|products)\s+)?"
    r"(?:(?:cu\s+)?ce[al]\s+mai\s+(?:mare|multa?)\s+(?:concentratie|cantitate|continut|procent)"
    r"(?:\s+(?:de|din))?"
    r"|(?:cu\s+)?cel\s+mai\s+mult"
    r"|bogat[ae]\s+in"
    r"|(?:with\s+)?(?:the\s+)?(?:highest|largest|most)\s+(?:concentration|content|amount)"
    r"(?:\s+of)?"
    r"|rich\s+in)"
    r"\s+(?:de\s+)?(.+?)(?:\s+te rog)?"
)


# "top 100 substante active": the substances the most products hold, for everyone (the user,
# 2026-12-17), optionally "din uleiuri esentiale" / "in essential oils": the product category the
# top is limited to (plan 2026-12-21-top-substante-active-pe-categorii). Normalized text.
_TOP_ACTIVE_SUBSTANCES = re.compile(
    r"(?:substante(?:le)?(?: active| bioactive)?|(?:active |bioactive )?substances)"
    r"(?: (?:din|in|from)(?: (?:categoria|the category|category))? (?P<scope>.+?))?(?: te rog)?"
)
# What names every product, in such a request or in the reply to its question.
_ALL_SUBSTANCE_SCOPES = frozenset(
    ("toate", "toate categoriile", "toate produsele", "all", "all categories", "all products")
)


# The decision for the top of the active substances: over every product, over one category, or
# (`ask`) the question which of them, with the count kept for the reply.
def _substances_decision(
    count: int, category: HerbCategory | None = None, *, ask: bool = False
) -> MessageClassification:
    return MessageClassification(
        intent="top_plante",
        top_count=count,
        top_category=None if ask else category,
        top_active_substances=True,
        top_clarification="category" if ask else None,
        needs_clarification=ask,
    )


# The request for the top of the active substances a top's subject makes, or None when the subject
# is something else: without a scope, or with "plante" / "produse" (no category: it may mean the
# medicinal plants or everything), it asks the category.
def _top_active_substances(domain: str, count: int) -> MessageClassification | None:
    match = _TOP_ACTIVE_SUBSTANCES.fullmatch(domain)
    if match is None:
        return None
    scope = match["scope"]
    if scope is None or scope in {"plante", "plantele", "produse", "produsele"}:
        return _substances_decision(count, ask=True)
    if scope in _ALL_SUBSTANCE_SCOPES:
        return _substances_decision(count)
    for category, aliases in CATEGORY_ALIASES.items():
        if scope in aliases:
            return _substances_decision(count, category)
    if len(_top_categories(scope)) > 1:
        return _substances_decision(count, ask=True)
    return None


# The reply to the question which category the top of the active substances is for: the number
# shown ("Toate" is 1, the categories follow in the catalog's order) or a name. A number outside the
# list or several categories ask again; None for anything else, which is then a new message.
def _substances_reply(normalized: str, context: dict[str, object]) -> MessageClassification | None:
    saved = context.get("top_count")
    count = saved if type(saved) is int and 1 <= saved <= 10000 else 100
    if re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", normalized):
        selection = int(normalized) if re.fullmatch(r"\d+", normalized) else 0
        if selection == 1:
            return _substances_decision(count)
        if 2 <= selection <= len(HERB_CATEGORIES) + 1:
            return _substances_decision(count, HERB_CATEGORIES[selection - 2])
        return _substances_decision(count, ask=True)
    if re.search(r"\b(top|topul|primele|cele mai)\b", normalized):
        return None
    if normalized in _ALL_SUBSTANCE_SCOPES:
        return _substances_decision(count)
    categories = _top_categories(normalized)
    if len(categories) == 1:
        return _substances_decision(count, next(iter(categories)))
    return _substances_decision(count, ask=True) if categories else None


# The substance a top's subject asks the content of, as written; for everyone (the user,
# 2026-12-17), unlike the top by an activity.
def _top_substance(domain: str) -> str | None:
    match = _TOP_SUBSTANCE.fullmatch(domain)
    if match is None:
        return None
    substance = match[1].strip()
    return substance if 1 <= len(substance) <= 80 else None


def explicit_herb_top(
    message: str, context: dict[str, object], *, for_condition: bool = False
) -> MessageClassification | None:
    """Resolve complete rankings and short replies without model or catalog I/O."""
    # First: "impotriva", "contra" and "pentru" otherwise make a top one for a condition or send
    # the message to the model.
    if not for_condition and (microbe := _top_microbe(_normalize(message))) is not None:
        return microbe
    if not for_condition and (phage := _phage_hosts(_normalize(message))) is not None:
        return phage
    condition_top = _condition_herb_top(message, context)
    if condition_top is not None:
        return condition_top
    if (
        context.get("pending_clarification") == "top_plante"
        and context.get("top_clarification") == "condition"
        and re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", message.strip())
    ):
        return None
    normalized = _normalize(message)
    numeric = re.search(r"(?<!\w)[+-]?\d+(?:[.,]\d+)?", message)
    if numeric is not None:
        # Text normalization discards signs and decimal punctuation; quantities must not.
        normalized = normalized.replace(_normalize(numeric[0]), numeric[0], 1)
    if normalized == "toate categoriile" and context.get("pending_clarification") != "top_plante":
        return _top_decision(100, None)
    if re.search(r'["«»„”\n;]', message) or re.search(
        r"\b(pentru|contra|impotriva|email|mail|raport|nu|compara|trimite)\b|@", normalized
    ):
        return None
    pending = context.get("pending_clarification") == "top_plante"
    if (
        pending
        and context.get("top_active_substances") is True
        and context.get("top_clarification") == "category"
    ):
        reply = _substances_reply(normalized, context)
        if reply is not None:
            return reply
        # Nothing below may read the reply as one to the products' top question (its list of
        # categories is numbered differently).
        pending = False
    if pending and re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", normalized):
        if context.get("top_clarification") == "category":
            selection = int(normalized) if re.fullmatch(r"\d+", normalized) else 0
            count = context.get("top_count")
            return _top_decision(
                count if type(count) is int else None,
                HERB_CATEGORIES[selection - 1] if 1 <= selection <= len(HERB_CATEGORIES) else None,
                unknown=not 1 <= selection <= len(HERB_CATEGORIES),
            )
        category = context.get("top_category")
        category = category if category in HERB_CATEGORIES else None
        return _top_decision(
            int(normalized) if re.fullmatch(r"[+-]?\d+", normalized) else None,
            category,
            unknown=context.get("top_clarification") == "category",
        )
    if pending:
        if (
            context.get("top_clarification") == "category"
            and not re.search(r"\b(top|topul|primele|cele mai)\b", normalized)
            and (normalized in GLOBAL_TOP_ALIASES or _top_categories(normalized))
        ):
            count = context.get("top_count")
            return _top_decision(count if type(count) is int else None, None, unknown=True)
        for category, aliases in CATEGORY_ALIASES.items():
            if normalized in aliases:
                count = context.get("top_count")
                return _top_decision(count if type(count) is int else None, category)
        if normalized in GLOBAL_TOP_ALIASES and normalized:
            count = context.get("top_count")
            return _top_decision(count if type(count) is int else None, None)
    match = re.fullmatch(
        r"(?:(?:te|va) rog )?(?:(?:da mi|arata mi|vreau|doresc|as vrea) )?"
        r"(?:(?:top(?:ul)?|best|primele)\b|(?:care sunt )?cele mai (?:utile|recomandate|bune|folosite))"
        r"(?:\s+([+-]?\d+(?:[.,]\d+)?))?(?:\s+(.*))?",
        normalized,
    )
    if match is None:
        return None
    raw_count, domain = match.groups()
    count = (
        100
        if raw_count is None
        else int(raw_count)
        if re.fullmatch(r"[+-]?\d+", raw_count)
        else None
    )
    if not for_condition and count is not None and 1 <= count <= 10000:
        substances = _top_active_substances(domain or "", count)
        if substances is not None:
            return substances
    substance = None if for_condition else _top_substance(domain or "")
    if substance is not None and count is not None and 1 <= count <= 10000:
        return MessageClassification(intent="top_plante", top_count=count, top_substance=substance)
    domain = re.sub(r"^de | te rog$", "", domain or "")
    domain = re.sub(
        r"\b(care|sunt|cele|mai|recomandate|utile|bune|folosite|eficiente|populare)\b", "", domain
    )
    domain = re.sub(r"\b(din catalog|din lista|in general)\b", "", domain)
    domain = " ".join(domain.split())
    # Only with a usable count: the routing keeps no activity through a clarification.
    activity = None if for_condition else _top_activity(domain)
    if activity is not None and count is not None and 1 <= count <= 10000:
        return MessageClassification(intent="top_plante", top_count=count, top_property=activity)
    for category, aliases in CATEGORY_ALIASES.items():
        if domain in aliases:
            return _top_decision(count, category)
    if domain in GLOBAL_TOP_ALIASES:
        return _top_decision(
            count,
            None,
            unknown=not for_condition and domain in {"produse naturiste", "produsele naturiste"},
        )
    categories = _top_categories(domain)
    if (
        len(categories) > 1
        or not categories
        and not re.match(r"(?:herbs|plants|natural products|plante(?:le)?)\b", domain)
    ):
        return _top_decision(count, None, unknown=True)
    if len(categories) == 1:
        category = next(iter(categories))
        remainder = domain
        for alias in sorted(CATEGORY_ALIASES[category], key=len, reverse=True):
            remainder = re.sub(r"\b" + re.escape(alias) + r"\b", " ", remainder)
        if not re.sub(r"\bsi\b", "", remainder).strip():
            return _top_decision(count, category)
    # Unknown qualifiers after a known group may be a medical subject. The model
    # must decide the intent; its ranking decision is still scope-checked below.
    return None


def complete_general_question(message: str) -> bool:
    """Recognize a named informational subject without authorizing another action."""
    normalized = _normalize(message)
    match = re.fullmatch(
        r"(?:(?:te|va) rog )?"
        r"(?:(?:spune mi(?: tot ce stii)?|ce (?:stii|imi poti spune)|"
        r"(?:vreau|doresc|as vrea) (?:informatii|detalii)|informatii|detalii) despre|"
        r"despre|cine (?:este|a fost)|cum functioneaza) (.+)",
        normalized,
    )
    if match is None or "@" in message or re.search(r"[;\n]", message):
        return False
    subject = match[1].strip()
    if subject in {"asta", "acesta", "aceasta", "ceva", "el", "ea", "ei", "ele"}:
        return False
    # Incomplete plant/remedy requests and compound commands still need the
    # model's clarification; a general question never authorizes an email.
    return not re.search(
        r"\b(planta|plante|remediu|remedii|tratament|tratamente|afectiune|boala|"
        r"trimite|email|mail|raport|top|cauta|recomanda)\b",
        subject,
    )


def explicit_herb_request(message: str, catalog: HerbCatalog) -> MessageClassification | None:
    """Resolve a request about a catalog plant without relying on a model label."""

    def decision(name: str) -> MessageClassification | None:
        matches = catalog.request_matches(name)
        if not matches:
            return None
        if len(matches) == 1:
            herb = matches[0]
            # Keep species-specific aliases specific when the primary name is shared.
            name = herb.ro if len(catalog.lookup(herb.ro)) == 1 else (herb.latin or herb.ro)
        return MessageClassification(intent="planta", herb_name=name)

    bare = decision(message.strip())
    if bare is not None:
        return bare
    normalized = _normalize(message)
    if current_language() == "en":
        english = re.fullmatch(
            r"(?:please )?(?:tell me (?:everything you know )?about|information about|about|what (?:is|are)) (.+?)(?: useful for| good for)?",
            normalized,
        )
        if english is not None:
            return decision(english[1])
    match = re.fullmatch(
        r"(?:(?:te|va) rog )?"
        r"(?:(?:spune mi(?: tot ce stii)?|ce (?:stii|imi poti spune)|"
        r"(?:vreau|doresc|as vrea) (?:informatii|detalii)|informatii|detalii) despre|"
        r"despre|la ce (?:e|este|sunt) (?:bun|buna|buni|bune)) (.+)",
        normalized,
    )
    if match is None:
        return None
    subject = re.sub(r"^planta | te rog$", "", match[1])
    # A shared name reaches the species-selection flow without choosing a plant.
    return decision(subject)


def _semantic_condition_top(raw: dict[str, object], message: str) -> MessageClassification:
    validated = MessageClassification.model_validate(raw)
    condition = validated.top_condition
    # Category words and digits inside the disease name are never ranking parameters.
    parts = re.split(r"\b(?:for|against|pentru|contra|impotriva)\b", plain(message), maxsplit=1)
    header = parts[0]
    if len(parts) == 2:
        condition = _normalize(parts[1]) or None
    elif condition is not None:
        if plain(condition) not in header:
            condition = None
        else:
            header = header.replace(plain(condition), " ")
    if condition is not None and len(condition) > 240:
        condition = None
    scopes = _top_categories(_normalize(header))
    quantities = re.findall(r"(?<!\w)[+-]?\d+(?:[.,]\d+)?", header)
    count: int | None = validated.top_count if validated.top_count is not None else 100
    if quantities:
        count = (
            int(quantities[0])
            if len(quantities) == 1 and re.fullmatch(r"[+-]?\d+", quantities[0])
            else None
        )
    return _top_decision(
        count,
        next(iter(scopes)) if len(scopes) == 1 else None,
        unknown=len(scopes) > 1
        or not scopes
        and (
            validated.top_category is not None
            or validated.top_clarification == "category"
            or not re.search(
                r"\b(herbs|plants|natural products|all categories|plante|produse(?:le)? naturiste|general|toate categoriile)\b",
                header,
            )
        ),
        condition=condition,
        missing_condition=condition is None,
    )


class MessageClassifier:
    def __init__(
        self, settings: Settings, herb_catalog: Callable[[], HerbCatalog] | None = None
    ) -> None:
        self.settings = settings
        self.herb_catalog = herb_catalog
        self.prompt = read_prompt(PROMPT, "ro")
        self.english_prompt = read_prompt(PROMPT, "en")
        # Native Ollama requests support an explicit residency timeout without an extra request.
        self.client = OllamaReportClient(
            ProviderConfig(
                name="ollama",
                label="Ollama (local)",
                base_url=settings.condition_ai_local_base,
                keep_alive_seconds=settings.ollama_keep_alive_seconds,
                keep_alive_policy=lambda: classifier_model.keep_alive("classify"),
                thinking=False,
                model=settings.medical_condition_ai_local_model,
                # Keep the bounded output budget for the final routing JSON.
                reasoning_effort="none",
                api_key=lambda: "",
                api_key_env="",
                api_key_required=False,
                json_format=None,
                send_store=False,
                max_context_chars=0,
                max_output_tokens=settings.message_classification_max_output_tokens,
                context_tokens=LOCAL_CLASSIFIER_CONTEXT_TOKENS,
                num_gpu=LOCAL_CLASSIFIER_NUM_GPU,
                read_timeout_seconds=settings.message_classification_timeout_seconds,
                stream=False,
                temperature=0.0,
                response_schema={
                    "oneOf": [
                        {
                            "type": "object",
                            "additionalProperties": False,
                            "required": [
                                "intent",
                                "herb_name",
                                "email_address",
                                "top_count",
                                "top_category",
                                "top_condition",
                                "top_clarification",
                                "needs_clarification",
                            ],
                            "properties": {
                                "intent": {"type": "string", "enum": [intent]},
                                "herb_name": {
                                    "type": ["string", "null"] if intent == "planta" else "null"
                                },
                                "email_address": {
                                    "type": ["string", "null"]
                                    if intent == "email_raport"
                                    else "null"
                                },
                                "needs_clarification": {"type": "boolean"},
                                "top_category": {
                                    "enum": [*HERB_CATEGORIES, None]
                                    if intent == "top_plante"
                                    else [None],
                                },
                                "top_condition": {
                                    "type": ["string", "null"]
                                    if intent == "top_plante"
                                    else "null",
                                    **(
                                        {"minLength": 1, "maxLength": 240}
                                        if intent == "top_plante"
                                        else {}
                                    ),
                                },
                                "top_clarification": {
                                    "enum": ["count", "category", "condition", None]
                                    if intent == "top_plante"
                                    else [None],
                                },
                                "top_count": {
                                    "type": ["integer", "null"]
                                    if intent == "top_plante"
                                    else "null",
                                    **(
                                        {"minimum": 1, "maximum": 10000}
                                        if intent == "top_plante"
                                        else {}
                                    ),
                                },
                            },
                        }
                        for intent in ("remedii", "planta", "diverse", "email_raport", "top_plante")
                    ],
                },
            ),
            settings,
        )

    def __call__(self, message: str, context: dict[str, object]) -> MessageClassification:
        started = time.monotonic()
        try:
            explicit = explicit_remedy_request(message) or explicit_herb_top(message, context)
            if explicit is not None:
                logger.info(
                    "message_classified intent=%s needs_clarification=%s source=explicit duration_ms=%s",
                    explicit.intent,
                    explicit.needs_clarification,
                    round((time.monotonic() - started) * 1000),
                )
                return explicit
            # The model is never told of the substances top (its prompt does not know it): the
            # mark is dropped, and a reply the rules did not recognize is a new message for it,
            # or it could complete a top of products instead.
            if context.get("top_active_substances") is True:
                context = {
                    **context,
                    "pending_clarification": None,
                    "top_count": None,
                    "top_category": None,
                    "top_clarification": None,
                }
            context = {
                key: value for key, value in context.items() if key != "top_active_substances"
            }
            catalog = None
            candidates: list[str] = []
            if self.herb_catalog is not None:
                try:
                    catalog = self.herb_catalog()
                    candidates = sorted({herb.ro for herb in catalog.mentions(message)})
                except HerbCatalogUnavailable:
                    logger.warning("classification_catalog_unavailable")
            choices = context.get("herb_choices")
            selected = (
                catalog.selected_choice(
                    message, [choice for choice in choices if isinstance(choice, str)]
                )
                if catalog is not None
                and isinstance(choices, (list, tuple))
                and context.get("pending_clarification") == "planta"
                else None
            )
            named_request = (
                MessageClassification(intent="planta", herb_name=selected.latin or selected.ro)
                if selected is not None
                else explicit_herb_request(message, catalog)
                if catalog is not None
                else None
            )
            if named_request is not None:
                logger.info(
                    "message_classified intent=planta needs_clarification=false source=catalog duration_ms=%s",
                    round((time.monotonic() - started) * 1000),
                )
                return named_request
            context = {**context, "recognized_herbs": candidates[:10]}
            classifier_model.before_call()
            raw = self.client.complete_json(
                self.english_prompt if current_language() == "en" else self.prompt,
                json.dumps({"message": message, "context": context}, ensure_ascii=False),
                self.settings.message_classification_max_output_tokens,
            )
            if isinstance(raw, dict) and catalog is not None:
                exact_names = {herb.ro for herb in catalog.lookup(message)}
                # A bare catalog name is a complete plant request, including replies to
                # clarification. It never authorizes an email or changes a remedy question.
                if exact_names and raw.get("intent") in {"planta", "diverse", "remedii"}:
                    raw = {
                        **raw,
                        "intent": "planta",
                        "herb_name": next(iter(exact_names))
                        if len(exact_names) == 1
                        else message.strip(),
                        "email_address": None,
                        "needs_clarification": False,
                    }
                elif raw.get("intent") == "planta":
                    named_tokens = catalog.mentioned_names(message)
                    if len(candidates) > 1 and len(named_tokens) > 1:
                        raw = {**raw, "herb_name": None, "needs_clarification": True}
                    elif (
                        candidates
                        and len(named_tokens) == 1
                        and not re.search(
                            r"\b(si|sau|ori|versus|vs|compara|comparatie|email|mail|raport)\b",
                            _normalize(message),
                        )
                        and "@" not in message
                    ):
                        # Resolve an explicitly named, unambiguous catalog plant rather
                        # than trusting a small model's spurious missing-name flag.
                        raw = {
                            **raw,
                            "herb_name": candidates[0] if len(candidates) == 1 else named_tokens[0],
                            "needs_clarification": False,
                        }
            if (
                isinstance(raw, dict)
                and raw.get("intent") == "diverse"
                and raw.get("needs_clarification") is True
                and not candidates
                and complete_general_question(message)
            ):
                # A complete general question needs no missing plant, condition
                # or answer from the classifier before retrieval can start.
                raw = {**raw, "needs_clarification": False}
            if isinstance(raw, dict) and raw.get("intent") == "top_plante":
                if (
                    raw.get("top_condition") is not None
                    or raw.get("top_clarification") == "condition"
                    or re.search(r"\b(pentru|contra|impotriva)\b", _normalize(message))
                ):
                    return _semantic_condition_top(raw, message)
                scopes = _top_categories(_normalize(message))
                if len(scopes) > 1:
                    raw = {
                        **raw,
                        "top_category": None,
                        "top_clarification": "category",
                        "needs_clarification": True,
                    }
                elif scopes:
                    # A semantic decision cannot widen an explicitly requested scope.
                    raw = {**raw, "top_category": next(iter(scopes))}
                elif raw.get("top_category") is not None or not re.search(
                    r"\b(produse naturiste|general|toate categoriile)\b|"
                    r"\bplante(?:le)?(?: (?:care|sunt|cele|mai|utile|recomandate|bune|folosite|"
                    r"din|catalog|in|lista|general))*$",
                    _normalize(message),
                ):
                    explicit_quantities = re.findall(r"(?<!\w)[+-]?\d+(?:[.,]\d+)?", message)
                    count = (
                        int(explicit_quantities[0])
                        if len(explicit_quantities) == 1
                        and re.fullmatch(r"[+-]?\d+", explicit_quantities[0])
                        else None
                        if explicit_quantities
                        else raw.get("top_count")
                    )
                    return _top_decision(count if type(count) is int else None, None, unknown=True)
                quantities = re.findall(r"(?<!\w)[+-]?\d+(?:[.,]\d+)?", message)
                if quantities:
                    valid_count = (
                        int(quantities[0])
                        if len(quantities) == 1 and re.fullmatch(r"[+-]?\d+", quantities[0])
                        else None
                    )
                    if valid_count is None or not 1 <= valid_count <= 10000:
                        return _top_decision(
                            None,
                            next(iter(scopes)) if len(scopes) == 1 else None,
                            unknown=len(scopes) > 1,
                        )
                    raw = {**raw, "top_count": valid_count}
                elif raw.get("top_count") is None and raw.get("needs_clarification") is False:
                    raw = {**raw, "top_count": 100}
                if (
                    not scopes
                    and re.search(r"\bproduse(?:le)? naturiste\b", _normalize(message))
                    and not re.search(r"\btoate categoriile\b", _normalize(message))
                ):
                    count = raw.get("top_count")
                    return _top_decision(count if type(count) is int else None, None, unknown=True)
                try:
                    result = MessageClassification.model_validate(raw)
                except ValueError:
                    return _top_decision(
                        None,
                        next(iter(scopes)) if len(scopes) == 1 else None,
                        unknown=len(scopes) != 1,
                    )
            else:
                result = MessageClassification.model_validate(raw)
            logger.info(
                "message_classified intent=%s needs_clarification=%s source=model duration_ms=%s",
                result.intent,
                result.needs_clarification,
                round((time.monotonic() - started) * 1000),
            )
            return result
        except ModelLoadRequired:
            # Not a failure: the chat loads the model and asks again.
            raise
        except Exception as exc:
            logger.warning(
                "classification_failed provider=ollama model=%s stage=classification "
                "type=%s reason=%s validation_errors=%s duration_ms=%s",
                self.client.provider.model,
                type(exc).__name__,
                getattr(exc, "reason", "invalid_output"),
                exc.error_count() if isinstance(exc, ValidationError) else 0,
                round((time.monotonic() - started) * 1000),
            )
            raise

    def close(self) -> None:
        self.client.close()
