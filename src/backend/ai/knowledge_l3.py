"""Level 5 of the multilevel knowledge: the themes' names and bodies (plans 5.3 and 2026-12-12).

Pure functions (the prompt file and the texts are the only things read). Level 5 groups only the
condition dossiers the library documents (decided 2026-12-01: no product grouping passed the
pilot's gates; the products show inside a condition theme). The model writes only a theme's title,
from its keywords, the names of all its members and the products recommended for most of them; a
title may name only catalog entities its members are and may not repeat another theme's. Everything
else in a theme's body is listed from the data. The grouping and pattern constants decide the run's
themes and findings, so they are part of the level's hash.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from backend.ai import knowledge_rules as rules
from backend.ai import knowledge_theme_patterns as patterns
from backend.ai import knowledge_themes as themes
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_dossier_body import dossier_json, section, text_node
from backend.ai.knowledge_dossiers import MAX_TITLE_CHARS, group_title
from backend.ai.knowledge_facts import strip_diacritics
from backend.ai.knowledge_themes import GroupingOptions, ThemeDossier
from backend.core.language import Language, read_prompt
from backend.core.texts import tr

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l3_system.md"
# Bumped when the meaning of the stored output changes, so the cache and the runs start over. 2: the
# model writes only the title (plan 2026-12-12).
OUTPUT_VERSION = 2
# The grouping of the condition dossiers, fixed by the pilot (plan 5.3): HDBSCAN (eom) on a PCA of
# the vectors of their names, the left-out dossiers attached to the closest theme at this cosine.
GROUPING_OPTIONS = GroupingOptions(
    pca_dimensions=50,
    min_cluster_size=5,
    min_samples=3,
    attach_cosine=0.60,
    seed=20261201,
    selection="eom",
)
KEYWORD_COUNT = 10
# A theme without a valid title of its own is named by its most documented members.
TITLE_MEMBERS = 3
# The products recommended for most of a theme's conditions, listed in its body and its message.
LINKED_SHOWN = 10
# The members shown of each theme whose title was the same, when the title is asked again.
CONFUSED_MEMBERS = 5
MAX_OUTPUT_TOKENS = 256
# What a title must not start with: the body already says that it is a theme.
_THEME_WORDS = frozenset({"tema", "teme", "temele", "theme", "themes"})


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def system_prompt(language: Language) -> str:
    return read_prompt(PROMPT_PATH, language)


def theme_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"title": {"type": "string"}},
        "required": ["title"],
        "additionalProperties": False,
    }


# What changes how the model is asked and how its answer is read (the members are in the message
# itself): the key of the model's answers in the cache, so a change to the grouping or to the
# findings never asks the model again for an unchanged theme.
def naming_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [OUTPUT_VERSION, system_prompt(language), theme_schema(), MAX_OUTPUT_TOKENS],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# Everything that changes the run's themes, their text, the findings or the rules: the run's prompt
# hash, so a change makes the published level 5 outdated. The hidden-pairs evaluation only measures
# the rules, so its constants are not part of it.
def prompt_sha256(language: Language) -> str:
    return sha256_text(
        json.dumps(
            [
                naming_sha256(language),
                asdict(GROUPING_OPTIONS),
                KEYWORD_COUNT,
                TITLE_MEMBERS,
                MAX_TITLE_CHARS,
                LINKED_SHOWN,
                CONFUSED_MEMBERS,
                themes.MAX_UNASSIGNED,
                themes.MAX_THEME_SHARE,
                themes.MIN_STABILITY,
                themes.MIN_MODULARITY,
                themes.GRAPH_MIN_JACCARD,
                themes.GRAPH_NEIGHBORS,
                themes.MATCH_MIN_JACCARD,
                patterns.FINDINGS_VERSION,
                patterns.CHARACTERISTIC_PRODUCTS,
                patterns.OVERLAP_MIN_SHARED,
                patterns.CONTRADICTION_MIN_CONFLICTS,
                patterns.CONTRADICTION_FACTOR,
                patterns.GAP_MIN_MEMBERS,
                patterns.RULE_THEME_MIN_CONDITIONS,
                rules.RULES_VERSION,
                rules.MIN_PRODUCTS,
                rules.MIN_DOCUMENTS,
                rules.MIN_LIFT,
                rules.WILSON_Z,
                sorted(rules.BODY_KINDS),
                sorted(rules.PREPARATION_FORMS),
                sorted(rules.PLANT_PARTS),
                sorted(rules.HELPS_RELATIONS),
                sorted(rules.UNSAFE_RELATIONS),
                rules.BODY_RELATIONS,
                {kind: sorted(kinds) for kind, kinds in rules.TARGET_KINDS.items()},
            ],
            ensure_ascii=False,
            sort_keys=True,
        )
    )


# The Merkle key of one request: the exact message, the naming hash and the model.
def request_key(message: str, prompt_sha: str, model: str) -> str:
    return sha256_text(json.dumps([message, prompt_sha, model], ensure_ascii=False))


# What a condition dossier is grouped by: its name, embedded with the index model. In the pilot of
# plan 2026-12-12 its synonyms, its products and the stored dossier vector each gave themes of less
# stable and less related conditions.
def grouping_text(dossier: ThemeDossier) -> str:
    return dossier.title


def most_documented(members: Iterable[ThemeDossier]) -> list[ThemeDossier]:
    return sorted(members, key=lambda member: (-member.documents, -member.sources, member.title))


def user_message(
    keywords: Sequence[str],
    members: Sequence[ThemeDossier],
    linked: Sequence[tuple[str, int]],
) -> str:
    return "\n".join(
        [
            f"Members ({len(members)}), the most documented first: "
            + ", ".join(member.title for member in most_documented(members)),
            f"Keywords: {', '.join(keywords) or '-'}",
            "Products recommended for most members: "
            + (", ".join(f"{name} ({count})" for name, count in linked) or "-"),
        ]
    )


# The message asked again, once, when a title was refused or given to several themes: the other
# themes' titles and, for a repeated title, the first members of the themes it was confused with.
def retry_message(
    message: str,
    titles: Sequence[str],
    repeated: str = "",
    confused: Sequence[Sequence[ThemeDossier]] = (),
) -> str:
    lines = [message, ""]
    if repeated:
        lines.append(
            f'The title "{repeated}" fits several themes, so it tells none of them apart. Write '
            "one that fits only the members above. The other themes it was given to have the members:"
        )
        lines += [
            "- " + ", ".join(m.title for m in most_documented(members)[:CONFUSED_MEMBERS])
            for members in confused
        ]
    else:
        lines.append(
            "Your last title was refused: too long, or naming a product or a condition that is not "
            "among the members. Write another one."
        )
    if titles:
        lines += ["Titles already given to other themes:", *(f"- {title}" for title in titles)]
    return "\n".join(lines)


def title_key(title: str) -> str:
    return " ".join(strip_diacritics(title).casefold().split())


# The title of an answer, empty when it is cut, broken, too long, starts by calling itself a theme
# or names a catalog entity the members do not.
def parse_title(
    content: object,
    members: Sequence[ThemeDossier],
    linker: CatalogLinker,
    language: Language,
) -> str:
    try:
        data = json.loads(content) if isinstance(content, str) else None
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    allowed = frozenset(member.key for member in members).union(
        *(linker.terms_in(member.title) for member in members)
    )
    title = group_title(data.get("title"), allowed, linker, language)
    return "" if title_key(title).split(" ", 1)[0] in _THEME_WORDS else title


# The titles more than one theme has, by title_key.
def repeated_titles(titles: Iterable[str]) -> set[str]:
    counts = Counter(title_key(title) for title in titles if title)
    return {title for title, count in counts.items() if count > 1}


def fallback_title(members: Sequence[ThemeDossier]) -> str:
    return ", ".join(member.title for member in most_documented(members)[:TITLE_MEMBERS]) or "-"


def _number(value: float, language: Language) -> str:
    text = f"{value:.2f}"
    return text.replace(".", ",") if language == "ro" else text


def _plain(text: str, language: Language) -> str:
    return strip_diacritics(text) if language == "ro" else text


# A theme's body, a dossier/1 JSON of kind "theme" without a summary (the chat reads it like a
# dossier): its title, the members closest first, the products recommended for most of them and the
# keywords.
def theme_body(
    name: str,
    members: Sequence[ThemeDossier],
    linked: Sequence[tuple[str, int]],
    keywords: Sequence[str],
    cohesion: float,
    language: Language,
) -> str:
    sections = [
        section(
            tr("conversation.knowledge_theme_members", count=len(members)),
            [text_node(member.title, member=member.key) for member in members],
        )
    ]
    if linked:
        sections.append(
            section(
                tr("conversation.knowledge_theme_linked"),
                [
                    text_node(
                        tr("conversation.knowledge_theme_linked_item", name=other, count=count)
                    )
                    for other, count in linked
                ],
            )
        )
    if keywords:
        sections.append(
            section(
                "",
                text=_plain(
                    tr("conversation.knowledge_theme_keywords", words=", ".join(keywords)),
                    language,
                ),
            )
        )
    return dossier_json(
        "theme",
        tr("conversation.knowledge_theme_title", name=name),
        {},
        sections,
        tr(
            "conversation.knowledge_theme_counts",
            members=len(members),
            cohesion=_number(cohesion, language),
        ),
        language,
    )
