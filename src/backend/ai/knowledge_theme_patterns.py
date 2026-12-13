"""The patterns and gaps level 5 counts over its condition themes (plan 5.3) and the text of its
rules (plan 5.2), worded from templates.

Pure functions; no model. An overlap is two themes that share several of their characteristic
products (the ones recommended far more in the theme than in the others); a contradiction, a theme with far more source conflicts than the themes' average; the
rules of a theme, a body whose `helps` rules conclude several of its conditions. The gaps are the
conditions of a theme without a dedicated chapter (R1) and the condition dossiers no theme took.
Every finding names the dossiers (or, for the rules of a theme, the rules) it counts, which are its
parents and so carry its sources back to level 0.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any

from backend.ai.knowledge_facts import strip_diacritics
from backend.ai.knowledge_rules import Rule
from backend.ai.knowledge_themes import ThemeDossier, keywords
from backend.core.language import Language
from backend.core.learning import DOSSIERS_LEVEL, THEMES_LEVEL
from backend.core.texts import tr

# An overlap: themes that share at least OVERLAP_MIN_SHARED of their CHARACTERISTIC_PRODUCTS. Over
# all the products of their conditions a third of the theme pairs overlapped, by the common plants
# found everywhere (run 105, plan 2026-12-12).
CHARACTERISTIC_PRODUCTS = 10
OVERLAP_MIN_SHARED = 3
# A contradiction: at least this many conflicts, at this multiple of the conflicts per dossier of
# all the themes.
CONTRADICTION_MIN_CONFLICTS = 5
CONTRADICTION_FACTOR = 2.0
# A gap of a theme names at least this many of its members.
GAP_MIN_MEMBERS = 3
# The rules of a theme: one body's `helps` rules conclude at least this many of its conditions.
RULE_THEME_MIN_CONDITIONS = 3
# Bumped when the wording of the findings or of the rules changes, so the published level 5 shows
# as outdated. 2: every name listed, never cut after ten (2026-12-01). 3: the rules (E10b). 4: the
# overlaps of characteristic products, the gaps' most documented conditions first (2026-12-12).
FINDINGS_VERSION = 4


@dataclass(frozen=True)
class ThemeView:
    """A named theme, as the patterns use it."""

    theme_id: str
    name: str
    members: tuple[ThemeDossier, ...]


@dataclass(frozen=True)
class Finding:
    kind: str
    type: str
    text: str
    theme_ids: tuple[str, ...]
    # The catalog keys the finding is about (the chat filters by them).
    keys: tuple[str, ...]
    # The dossiers it counts (item ids of level 4).
    parents: tuple[int, ...]
    numbers: Mapping[str, Any] = field(default_factory=dict)
    # The level of the parents: the dossiers, or the rules of a theme (level 7 items).
    parent_level: int = DOSSIERS_LEVEL


def _text(language: Language, key: str, **params: Any) -> str:
    text = tr(f"conversation.{key}", **params)
    return strip_diacritics(text) if language == "ro" else text


def _number(value: float, language: Language) -> str:
    text = f"{value:.1f}"
    return text.replace(".", ",") if language == "ro" else text


# Every name, in full: the list is what a gap or an overlap is about.
def _listed(names: Sequence[str]) -> str:
    return ", ".join(names)


# The characteristic products of each theme, as its keywords are chosen: how many of its conditions
# a product is recommended for, weighed down by how often it is recommended in all the themes.
def characteristic_products(
    themes: Sequence[ThemeView], links: Mapping[str, Mapping[str, int]]
) -> list[list[str]]:
    listed = [
        [other for member in theme.members for other in links.get(member.key, {})]
        for theme in themes
    ]
    same = {product: product for products in listed for product in products}
    return keywords(listed, same, CHARACTERISTIC_PRODUCTS)


# The conditions a gap lists: the most documented first, since a reader may see only the start.
def _documented(members: Iterable[ThemeDossier]) -> list[ThemeDossier]:
    return sorted(members, key=lambda member: (-member.sources, member.title))


def overlaps(
    themes: Sequence[ThemeView], links: Mapping[str, Mapping[str, int]], language: Language
) -> list[Finding]:
    found: list[Finding] = []
    characteristic = [set(products) for products in characteristic_products(themes, links)]
    for (first, left), (second, right) in combinations(zip(themes, characteristic, strict=True), 2):
        common = left & right
        if len(common) < OVERLAP_MIN_SHARED:
            continue
        shared = sorted(common)
        parents = [
            member.item_id
            for theme in (first, second)
            for member in theme.members
            if common & set(links.get(member.key, {}))
        ]
        found.append(
            Finding(
                "pattern",
                "overlap",
                _text(
                    language,
                    "knowledge_theme_overlap",
                    first=first.name,
                    second=second.name,
                    shared=len(shared),
                    names=_listed([key.split(":", 1)[-1] for key in shared]),
                ),
                (first.theme_id, second.theme_id),
                tuple(shared),
                tuple(parents),
                {"shared": len(shared)},
            )
        )
    return found


def contradictions(themes: Sequence[ThemeView], language: Language) -> list[Finding]:
    members = sum(len(theme.members) for theme in themes)
    conflicts = sum(member.conflicts for theme in themes for member in theme.members)
    if not members or not conflicts:
        return []
    average = conflicts / members
    found: list[Finding] = []
    for theme in themes:
        count = sum(member.conflicts for member in theme.members)
        factor = count / len(theme.members) / average
        if count < CONTRADICTION_MIN_CONFLICTS or factor < CONTRADICTION_FACTOR:
            continue
        involved = [member for member in theme.members if member.conflicts]
        found.append(
            Finding(
                "pattern",
                "contradiction",
                _text(
                    language,
                    "knowledge_theme_contradiction",
                    name=theme.name,
                    conflicts=count,
                    factor=_number(factor, language),
                ),
                (theme.theme_id,),
                tuple(member.key for member in involved),
                tuple(member.item_id for member in involved),
                {"conflicts": count, "factor": round(factor, 3)},
            )
        )
    return found


def gaps(
    themes: Sequence[ThemeView], unassigned: Sequence[ThemeDossier], language: Language
) -> list[Finding]:
    found: list[Finding] = []
    for theme in themes:
        missing = _documented(member for member in theme.members if not member.dedicated)
        if len(missing) < GAP_MIN_MEMBERS:
            continue
        found.append(
            Finding(
                "gap",
                "no_dedicated_chapter",
                _text(
                    language,
                    "knowledge_theme_gap_no_dedicated_chapter",
                    name=theme.name,
                    count=len(missing),
                    members=len(theme.members),
                    names=_listed([member.title for member in missing]),
                ),
                (theme.theme_id,),
                tuple(member.key for member in missing),
                tuple(member.item_id for member in missing),
                {"count": len(missing), "members": len(theme.members)},
            )
        )
    if unassigned:
        left_out = _documented(unassigned)
        found.append(
            Finding(
                "gap",
                "unassigned",
                _text(
                    language,
                    "knowledge_theme_gap_unassigned",
                    count=len(left_out),
                    names=_listed([member.title for member in left_out]),
                ),
                (),
                tuple(member.key for member in left_out),
                tuple(member.item_id for member in left_out),
                {"count": len(left_out)},
            )
        )
    return found


def name_of(key: str) -> str:
    return key.split(":", 1)[-1]


# A rule as the chat shows it: "The products with the property "astringent" help with Diaree: 8 of
# 23 products, 7 documents, lift 11.2."
def rule_text(rule: Rule, language: Language) -> str:
    return _text(
        language,
        f"knowledge_rule_{rule.conclusion}_{rule.body_relation}",
        body=name_of(rule.body),
        target=name_of(rule.target),
        products=len(rule.products),
        body_products=rule.body_products,
        documents=rule.documents,
        lift=_number(rule.lift, language),
    )


# The rules of each theme: a body whose `helps` rules conclude at least RULE_THEME_MIN_CONDITIONS
# of the theme's conditions, its parents those rules (`rule_ids` by Rule.key).
def theme_rules(
    themes: Sequence[ThemeView],
    rules: Sequence[Rule],
    rule_ids: Mapping[str, int],
    language: Language,
) -> list[Finding]:
    found: list[Finding] = []
    for theme in themes:
        members = {member.key for member in theme.members}
        by_body: dict[tuple[str, str], list[Rule]] = {}
        for rule in rules:
            if rule.conclusion == "helps" and rule.target in members and rule.key in rule_ids:
                by_body.setdefault((rule.body_relation, rule.body), []).append(rule)
        for (relation, body), chosen in sorted(by_body.items()):
            if len(chosen) < RULE_THEME_MIN_CONDITIONS:
                continue
            chosen.sort(key=lambda rule: (-rule.lift, rule.target))
            found.append(
                Finding(
                    "pattern",
                    "theme_rules",
                    _text(
                        language,
                        f"knowledge_theme_rules_{relation}",
                        body=name_of(body),
                        count=len(chosen),
                        name=theme.name,
                        names=_listed([name_of(rule.target) for rule in chosen]),
                    ),
                    (theme.theme_id,),
                    tuple(rule.target for rule in chosen),
                    tuple(rule_ids[rule.key] for rule in chosen),
                    {
                        "body": body,
                        "body_relation": relation,
                        "rules": len(chosen),
                        "max_lift": chosen[0].lift,
                    },
                    THEMES_LEVEL,
                )
            )
    return found


# Every pattern and gap of the themes, in a stable order: overlaps, contradictions, the rules of
# the themes, then the gaps.
def findings(
    themes: Iterable[ThemeView],
    unassigned: Sequence[ThemeDossier],
    links: Mapping[str, Mapping[str, int]],
    language: Language,
    rules: Sequence[Rule] = (),
    rule_ids: Mapping[str, int] | None = None,
) -> list[Finding]:
    listed = list(themes)
    return [
        *overlaps(listed, links, language),
        *contradictions(listed, language),
        *theme_rules(listed, rules, rule_ids or {}, language),
        *gaps(listed, unassigned, language),
    ]
