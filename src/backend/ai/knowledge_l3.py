"""Level 5 of the multilevel knowledge: the themes' names, summaries and bodies (plan 5.3).

Pure functions (the prompt file and the texts are the only things read). Level 5 groups only the
condition dossiers (decided 2026-12-01: no product grouping passed the pilot's gates; the products
show inside a condition theme). The model names a theme and writes its short summary from its
keywords, its members closest to the centre and the representative fragments, with the request,
schema and checks of level 4: a sentence must cite a member or a quote located in a fragment, and
may name only catalog entities its citations name. The grouping and pattern constants decide the
run's themes and findings, so they are part of the level's hash.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from backend.ai import knowledge_rules as rules
from backend.ai import knowledge_theme_patterns as patterns
from backend.ai import knowledge_themes as themes
from backend.ai.knowledge_dossier_body import dossier_json, embedding_text, section, text_node
from backend.ai.knowledge_dossiers import (
    DossierFact,
    DossierFragment,
    DossierRequest,
    ParsedAnswer,
    parse_answer,
    response_schema,
)
from backend.ai.knowledge_facts import CatalogLinker, model_text, strip_diacritics
from backend.ai.knowledge_themes import GroupingOptions, ThemeDossier
from backend.core.language import Language, read_prompt
from backend.core.texts import tr

PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l3_system.md"
# Bumped when the meaning of the stored output changes, so the cache and the runs start over.
OUTPUT_VERSION = 1
THEME_SECTIONS = ("summary",)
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
# What the model is given of a theme: its members closest to the centre, each by its title and
# summary (or the start of its text), and its representative fragments, each cut at a sentence.
MEMBERS_SHOWN = 10
MEMBER_CHARS = 600
FRAGMENTS_SHOWN = 10
FRAGMENT_CHARS = 1_500
MAX_FRAGMENTS_PER_DOCUMENT = 2
# The fragments closest to the centre read from the database, of which FRAGMENTS_SHOWN are kept.
FRAGMENT_CANDIDATES = 60
KEYWORD_COUNT = 10
# A theme without a valid title from the model is named by its first keywords.
TITLE_KEYWORDS = 3
# The products recommended for most of a theme's conditions, listed in its body.
LINKED_SHOWN = 10
# As at level 4: at 2,048 the sample's answers with long quotes were cut (3 of 12, 2026-12-01).
MAX_OUTPUT_TOKENS = 4_096
_CATALOG_PREFIXES = ("condition:", "herb:")
# The title at the start of an answer, as a JSON string.
_TITLE = re.compile(r'^\s*\{\s*"title"\s*:\s*("(?:[^"\\]|\\.)*")')


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def system_prompt(language: Language) -> str:
    return read_prompt(PROMPT_PATH, language)


def theme_schema() -> dict[str, Any]:
    return response_schema(THEME_SECTIONS)


# What changes how the model is asked and how its answer is read (the members and fragments are in
# the message itself): the key of the model's answers in the cache, so a change to the grouping or
# to the findings never asks the model again for an unchanged theme.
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
                MEMBERS_SHOWN,
                MEMBER_CHARS,
                FRAGMENTS_SHOWN,
                FRAGMENT_CHARS,
                MAX_FRAGMENTS_PER_DOCUMENT,
                FRAGMENT_CANDIDATES,
                KEYWORD_COUNT,
                TITLE_KEYWORDS,
                LINKED_SHOWN,
                themes.MAX_UNASSIGNED,
                themes.MAX_THEME_SHARE,
                themes.MIN_STABILITY,
                themes.GRAPH_MIN_JACCARD,
                themes.GRAPH_NEIGHBORS,
                themes.MATCH_MIN_JACCARD,
                patterns.FINDINGS_VERSION,
                patterns.OVERLAP_MIN_JACCARD,
                patterns.OVERLAP_MIN_SHARED,
                patterns.CONTRADICTION_MIN_CONFLICTS,
                patterns.CONTRADICTION_FACTOR,
                patterns.GAP_MIN_MEMBERS,
                patterns.RULE_THEME_MIN_CONDITIONS,
                rules.RULES_VERSION,
                rules.MIN_PRODUCTS,
                rules.MIN_DOCUMENTS,
                rules.MIN_LIFT,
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


# What a condition dossier is grouped by: its name, embedded with the index model. The stored
# dossier vectors mix a summary with the start of a template and did not group (plan 5.3, pilot);
# they stay what the routing at answer time compares messages with.
def grouping_text(dossier: ThemeDossier) -> str:
    return dossier.title


# A member as level 4's checks read a fact: its title and excerpt, and the catalog key it is about.
def member_fact(dossier: ThemeDossier) -> DossierFact:
    excerpt = " ".join(embedding_text(dossier.body, MEMBER_CHARS).split())[:MEMBER_CHARS]
    return DossierFact(
        dossier.item_id,
        excerpt,
        "member",
        dossier.title,
        "",
        dossier.documents,
        0.0,
        False,
        "",
        frozenset({dossier.key}) if dossier.key.startswith(_CATALOG_PREFIXES) else frozenset(),
    )


# A fragment's start, cut at the last sentence end within FRAGMENT_CHARS (or at the limit); the
# start keeps the offsets of the whole text, so a located quote points into the stored fragment.
def theme_fragment(text_sha256: str, heading: str, text: str, document: str) -> DossierFragment:
    cut = text
    if len(text) > FRAGMENT_CHARS:
        window = text[:FRAGMENT_CHARS]
        end = max(window.rfind(mark) for mark in (". ", "! ", "? ", ".\n", "\n\n"))
        cut = window[: end + 1] if end > FRAGMENT_CHARS // 3 else window
    return DossierFragment(text_sha256, heading, cut, document, len(model_text(cut).text))


# The representative fragments among the candidates (closest to the centre first): distinct, at
# most MAX_FRAGMENTS_PER_DOCUMENT from one document, at most FRAGMENTS_SHOWN.
def pick_fragments(candidates: Iterable[tuple[str, str]]) -> list[str]:
    chosen: list[str] = []
    per_document: dict[str, int] = {}
    for sha, document in candidates:
        if sha in chosen or per_document.get(document, 0) >= MAX_FRAGMENTS_PER_DOCUMENT:
            continue
        chosen.append(sha)
        per_document[document] = per_document.get(document, 0) + 1
        if len(chosen) == FRAGMENTS_SHOWN:
            break
    return chosen


def theme_request(
    members: Sequence[ThemeDossier], fragments: Sequence[DossierFragment]
) -> DossierRequest:
    return DossierRequest(
        THEME_SECTIONS,
        tuple(member_fact(member) for member in members[:MEMBERS_SHOWN]),
        tuple(fragments),
        len(members),
        len(fragments),
    )


def user_message(keywords: Sequence[str], request: DossierRequest) -> str:
    lines = [
        f"Theme of medical conditions: {request.facts_total} members, the "
        f"{len(request.facts)} closest to its centre below",
        f"Keywords: {', '.join(keywords) or '-'}",
        "",
        'Members (cite them by number in "facts"):',
        *(
            f"[{number}] {member.subject}: {member.body}"
            for number, member in enumerate(request.facts, start=1)
        ),
        "",
        'Fragments (cite them by number in "quotes", copying their exact words):',
    ]
    for number, fragment in enumerate(request.fragments, start=1):
        lines += [
            f"[{number}] Section path: {fragment.heading or '-'}",
            "<<<",
            model_text(fragment.text).text,
            ">>>",
        ]
    if not request.fragments:
        lines.append("(none)")
    return "\n".join(lines)


def parse_theme(
    content: str,
    request: DossierRequest,
    theme_id: str,
    linker: CatalogLinker,
    language: Language,
    truncated: bool = False,
) -> ParsedAnswer:
    if not truncated:
        parsed = parse_answer(content, request, theme_id, linker, language)
        if not parsed.failed:
            return parsed
    # A cut or broken answer still names the theme: the title comes first in the schema, and it
    # gets the same checks; the summary is lost.
    match = _TITLE.match(content)
    if match is None:
        return ParsedAnswer(failed=True)
    try:
        title = json.loads(match.group(1))
    except ValueError:
        return ParsedAnswer(failed=True)
    salvaged = parse_answer(
        json.dumps({"title": title, "summary": []}), request, theme_id, linker, language
    )
    salvaged.failed = True
    return salvaged


def fallback_title(keywords: Sequence[str], members: Sequence[ThemeDossier]) -> str:
    return ", ".join(keywords[:TITLE_KEYWORDS]) or (members[0].title if members else "-")


def _number(value: float, language: Language) -> str:
    text = f"{value:.2f}"
    return text.replace(".", ",") if language == "ro" else text


def _plain(text: str, language: Language) -> str:
    return strip_diacritics(text) if language == "ro" else text


# A theme's body, a dossier/1 JSON of kind "theme" (the chat and the embedding read it like a
# dossier): its title, the model's summary, the members closest first, the products recommended
# for most of them and the keywords. The representative fragments are among its sources.
def theme_body(
    name: str,
    sentences: Sequence[Mapping[str, Any]],
    members: Sequence[ThemeDossier],
    linked: Sequence[tuple[str, int]],
    keywords: Sequence[str],
    fragments: int,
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
        {"summary": sentences},
        sections,
        tr(
            "conversation.knowledge_theme_counts",
            members=len(members),
            fragments=fragments,
            cohesion=_number(cohesion, language),
        ),
        language,
    )
