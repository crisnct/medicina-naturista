"""Level 5 of the multilevel knowledge: the themes of the published level 4 condition dossiers, with
the patterns and gaps counted over them, and the rules mined from the level-3 graph.

Started by scripts.build_knowledge --level 5 (from the learning popup through the LLM host agent).
It reads the published level 4 dossiers once, groups the condition dossiers that have sources
(knowledge_themes, which needs scikit-learn on the host) and refuses a grouping that misses its
gates, has KNOWLEDGE_L5_MODEL write each theme's title (knowledge_l3: the level-3 machinery of
parallel requests, strict JSON, cache, lazy server start and the stop file) and asks once more for
a refused or repeated one, writes each theme with its members' sources and its centroid as its
vector, mines the rules from the graph of the level 3 that level 4 was built on (knowledge_rules,
plan 5.2; their hidden-pairs recall goes into the counters), counts the patterns and gaps
(knowledge_theme_patterns, the rules of a theme among them) and publishes the language's run
atomically; only the themes have a vector, since nothing reads the others'. A stopped run
continues on the next start with the themes it has not written; a run built on another published
level 4 is not continued, and a published level 5 whose model, prompt, level 4 and index are
unchanged is skipped (plan 5.3). A sample run also lists RULES_REVIEWED rules at random for the
admin's verdict (plan 5.2, the gate of E10b).
"""

from __future__ import annotations

import json
import logging
import random
import time
from collections import Counter, deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_dossier_body import render_text
from backend.ai.knowledge_l3 import (
    GROUPING_OPTIONS,
    KEYWORD_COUNT,
    LINKED_SHOWN,
    MAX_OUTPUT_TOKENS,
    fallback_title,
    grouping_text,
    naming_sha256,
    parse_title,
    prompt_sha256,
    repeated_titles,
    retry_message,
    system_prompt,
    theme_body,
    theme_schema,
    title_key,
    user_message,
)
from backend.ai.knowledge_repository import KnowledgeRepository, NewItem
from backend.ai.knowledge_rules import Rule, holdout_recall, mine_rules, rule_edges
from backend.ai.knowledge_text import request_key, sha256_text
from backend.ai.knowledge_theme_patterns import Finding, ThemeView, findings, rule_text
from backend.ai.knowledge_themes import (
    THEMED,
    Theme,
    ThemeDossier,
    by_closeness,
    centroid,
    group_dossiers,
    keywords,
    normalized,
    symmetric_links,
    theme_ids,
    words,
)
from backend.config import Settings
from backend.core.language import Language
from backend.core.learning import (
    DOSSIERS_LEVEL,
    RECENT_UNITS,
    SPEED_SAMPLE_UNITS,
    THEMES_LEVEL,
    blended_speed,
    dataset_counters,
    dataset_size,
    update_speed,
)
from scripts.build_knowledge import embed_terms
from scripts.knowledge_model import KnowledgeModel
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = THEMES_LEVEL
SAMPLE_SEED = 20261201
REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-themes-sample"
# The popup's step progress is written at most this often (it reads the state every 3 s).
PREPARING_SECONDS = 3.0
# The condition names embedded per request, small enough for the step to move.
NAME_PAGE = 128
# The rules a sample run lists for the admin's verdict (useful, trivial or false; plan 5.2).
RULES_REVIEWED = 30


@dataclass
class ThemePlan:
    """A theme to write: its members (closest to the centre first), what its body lists and the
    message that asks for its title."""

    theme: Theme
    members: tuple[ThemeDossier, ...]
    keywords: list[str]
    linked: list[tuple[str, int]]
    message: str
    title: str = ""
    # Where the title comes from: the model's first answer, its second ("retry") or the members'
    # names ("fallback").
    title_source: str = "model"
    requests: int = 0
    body: str = ""


@dataclass(frozen=True)
class NamingRequest:
    plan: ThemePlan
    message: str
    key: str


@dataclass
class Grouped:
    """The themes, the condition dossiers no theme took and the gates the grouping missed."""

    themes: list[tuple[Theme, tuple[ThemeDossier, ...]]] = field(default_factory=list)
    unassigned: list[ThemeDossier] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


# The condition dossiers grouped by their vectors, with the gates; a theme keeps the id of the
# previous run's theme it matches.
def group_all(
    members: Sequence[ThemeDossier],
    vectors: np.ndarray,
    links: Mapping[str, Mapping[str, int]],
    previous: Sequence[tuple[str, str, str, frozenset[str]]],
    counters: dict[str, Any],
    progress: Callable[[int, int], None] | None = None,
) -> Grouped:
    grouped = Grouped()
    if not members:
        grouped.failed.append("themes")
        return grouped
    groups, quality = group_dossiers(
        vectors,
        [dossier.sources for dossier in members],
        [links.get(dossier.key, {}) for dossier in members],
        GROUPING_OPTIONS,
        progress,
    )
    counters["grouping"] = quality.counters()
    grouped.failed = [name for name, passed in quality.gates().items() if not passed]
    taken = {index for group in groups for index in group}
    grouped.unassigned = [dossier for index, dossier in enumerate(members) if index not in taken]
    ids = theme_ids(
        THEMED,
        [frozenset(members[index].key for index in group) for group in groups],
        [(theme_id, keys) for kind, theme_id, _, keys in previous if kind == THEMED],
    )
    for theme_id, group in zip(ids, groups, strict=True):
        center = centroid(vectors[list(group)])
        order = by_closeness(vectors, group, center)
        grouped.themes.append(
            (Theme(THEMED, theme_id, order, center), tuple(members[index] for index in order))
        )
    return grouped


# The text a theme's keywords come from: its members' titles, the names they link to and a
# product's terms; never the members' whole text, whose section titles repeat in every dossier.
def theme_words(members: Sequence[ThemeDossier]) -> list[str]:
    found: list[str] = []
    for member in members:
        found += words(member.title)
        for other in member.links:
            found += words(other.split(":", 1)[-1])
        for term in member.terms:
            found += words(term)
    return found


def linked_entities(members: Sequence[ThemeDossier]) -> list[tuple[str, int]]:
    counted = Counter(other.split(":", 1)[-1] for member in members for other in member.links)
    return sorted(counted.items(), key=lambda pair: (-pair[1], pair[0]))[:LINKED_SHOWN]


def theme_plans(
    repository: KnowledgeRepository, grouped: Grouped, language: Language
) -> list[ThemePlan]:
    found = [theme_words(members) for _, members in grouped.themes]
    stems = repository.stems(sorted({word for words in found for word in words}), language)
    plans: list[ThemePlan] = []
    for (theme, members), keys in zip(
        grouped.themes, keywords(found, stems, KEYWORD_COUNT), strict=True
    ):
        linked = linked_entities(members)
        plans.append(ThemePlan(theme, members, keys, linked, user_message(keys, members, linked)))
    return plans


# The review sample: themes chosen at random, with a fixed seed.
def sample_plans(plans: Sequence[ThemePlan], size: int) -> list[ThemePlan]:
    chosen = list(plans)
    random.Random(SAMPLE_SEED).shuffle(chosen)
    return chosen[:size]


@dataclass
class ThemeBuild:
    repository: KnowledgeRepository
    model: KnowledgeModel
    language: Language
    run_id: int
    linker: CatalogLinker
    vectors: Mapping[int, np.ndarray]
    counters: dict[str, Any]
    units_done: int
    units_total: int
    # The naming hash: the key of the model's answers in the cache.
    prompt_sha: str
    review: list[ThemePlan] | None = None
    stop: StopSignal | None = None
    stopping: bool = False
    prompt: str = ""
    # The themes with a first answer, not written yet.
    named: int = field(init=False, default=0)
    _speed_mark: tuple[float, int] | None = field(init=False, default=None)
    _model_units: int = field(init=False, default=0)
    _cached_units: int = field(init=False, default=0)
    _cached_seconds: float = field(init=False, default=0.0)
    _recent: deque[bool] = field(init=False, default_factory=lambda: deque(maxlen=RECENT_UNITS))

    def _add(self, name: str, value: int = 1) -> None:
        self.counters[name] = int(self.counters.get(name, 0)) + value

    def _stop_requested(self) -> bool:
        if self.stopping or self.stop is None or not self.stop.requested():
            return self.stopping
        self.stopping = True
        logger.info(
            "knowledge_stop_requested language=%s level=%s run=%s themes=%s/%s",
            self.language,
            LEVEL,
            self.run_id,
            self.units_done,
            self.units_total,
        )
        self.repository.set_status(self.run_id, "stopping", self.counters)
        return True

    # Runs in a worker thread: the raw answer, cached by the main thread as it is.
    def _ask(self, request: NamingRequest) -> dict[str, Any]:
        answer = self.model.complete(
            self.prompt, request.message, theme_schema(), MAX_OUTPUT_TOKENS
        )
        return {"content": answer.content, "truncated": answer.truncated}

    def _speeds(self, asked: bool, began: float | None) -> None:
        self._recent.append(not asked)
        if asked:
            self._model_units += 1
            if self._speed_mark is not None:
                started, done = self._speed_mark
                units = self._model_units - done
                if units >= SPEED_SAMPLE_UNITS:
                    now = time.monotonic()
                    previous = self.counters.get("seconds_per_unit")
                    self.counters["seconds_per_unit"] = round(
                        update_speed(
                            float(previous) if isinstance(previous, (int, float)) else None,
                            (now - started) / units,
                        ),
                        3,
                    )
                    self._speed_mark = (now, self._model_units)
        elif began is not None:
            self._cached_units += 1
            self._cached_seconds += time.monotonic() - began
        speed = self.counters.get("seconds_per_unit")
        cached = self._cached_seconds / self._cached_units if self._cached_units else 0.0
        blended = blended_speed(
            self._recent, cached, float(speed) if isinstance(speed, (int, float)) else None
        )
        # The popup reads every level's speed from this name.
        if blended is not None:
            self.counters["seconds_per_fragment"] = round(blended, 3)

    def _named(
        self,
        request: NamingRequest,
        output: Mapping[str, Any],
        asked: bool,
        began: float | None = None,
    ) -> None:
        plan = request.plan
        plan.title = parse_title(output.get("content"), plan.members, self.linker, self.language)
        # A first answer counts a theme done (a retry comes after all of them); the themes are
        # written together at the end, since a title is final only beside all the others.
        self.named += plan.requests == 0
        plan.requests += 1
        self._speeds(asked, began)
        self.counters["usage"] = dict(self.model.usage)
        self.repository.progress(self.run_id, self.units_done + self.named, self.counters)

    # One answer per request, from the cache or the model (started on the first request it needs).
    def _answer(
        self, requests: Sequence[NamingRequest], pool: ThreadPoolExecutor, server: ExitStack
    ) -> None:
        cached = self.repository.cached_outputs(
            [request.key for request in requests], self.prompt_sha, self.model.choice
        )
        self._add("requests", len(requests))
        self._add("cache_hits", sum(1 for request in requests if request.key in cached))
        pending: dict[Future[dict[str, Any]], NamingRequest] = {}
        for request in requests:
            if self._stop_requested():
                break
            if request.key in cached:
                self._named(request, cached[request.key], False, time.monotonic())
                continue
            if self._speed_mark is None:
                server.enter_context(self.model.serving(self.stop))
                self._speed_mark = (time.monotonic(), self._model_units)
            pending[pool.submit(self._ask, request)] = request
            while len(pending) >= self.model.parallel:
                self._drain(pending)
        while pending:
            if self._stop_requested():
                for future in list(pending):
                    if future.cancel():
                        pending.pop(future)
            if pending:
                self._drain(pending)
        if self.stopping:
            raise BuildStopped()

    def _request(self, plan: ThemePlan, message: str) -> NamingRequest:
        return NamingRequest(
            plan, message, request_key(message, self.prompt_sha, self.model.choice)
        )

    # What is asked again after the first answers: a refused title, and every title several themes
    # have. `written` holds the titles a stopped run already wrote.
    def _retries(self, plans: Sequence[ThemePlan], written: Sequence[str]) -> list[NamingRequest]:
        repeated = repeated_titles([*(plan.title for plan in plans), *written])
        again = [plan for plan in plans if not plan.title or title_key(plan.title) in repeated]
        refused = sum(1 for plan in again if not plan.title)
        self._add("titles_rejected", refused)
        self._add("titles_duplicate", len(again) - refused)
        self._add("titles_retried", len(again))
        taken = [
            *(plan.title for plan in plans if plan.title and title_key(plan.title) not in repeated),
            *written,
        ]
        return [
            self._request(
                plan,
                retry_message(
                    plan.message,
                    taken,
                    plan.title,
                    [
                        other.members
                        for other in again
                        if other is not plan
                        and plan.title
                        and title_key(other.title) == title_key(plan.title)
                    ],
                ),
            )
            for plan in again
        ]

    # The titles of the themes, each its own: a title refused or repeated is asked again once, and
    # one still refused or equal to another is replaced by the members' names.
    def _name(self, plans: Sequence[ThemePlan], written: Sequence[str]) -> None:
        pool = ThreadPoolExecutor(self.model.parallel)
        try:
            with ExitStack() as server:
                self._answer([self._request(plan, plan.message) for plan in plans], pool, server)
                retries = self._retries(plans, written)
                if retries:
                    self._answer(retries, pool, server)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        repeated = repeated_titles([*(plan.title for plan in plans), *written])
        for plan in plans:
            if plan.requests > 1:
                plan.title_source = "retry"
            if not plan.title or title_key(plan.title) in repeated:
                # A title the first answers already settled stays with its theme.
                if plan.title and plan.requests == 1:
                    continue
                plan.title, plan.title_source = fallback_title(plan.members), "fallback"
                self._add("titles_fallback")

    def _write(self, plan: ThemePlan) -> None:
        theme = plan.theme
        member_vectors = normalized(
            np.stack([self.vectors[member.item_id] for member in plan.members]).astype(np.float64)
        )
        cohesion = float((member_vectors @ theme.centroid).mean())
        plan.body = theme_body(
            plan.title, plan.members, plan.linked, plan.keywords, cohesion, self.language
        )
        attributes = {
            "theme_id": theme.theme_id,
            "grouping": theme.grouping,
            "title": plan.title,
            "title_source": plan.title_source,
            "keys": [member.key for member in plan.members],
            "member_count": len(plan.members),
            "keywords": plan.keywords,
            "cohesion": round(cohesion, 4),
            "requests": plan.requests,
        }
        input_sha = sha256_text(
            json.dumps(
                [
                    theme.theme_id,
                    plan.title,
                    plan.message,
                    [member.input_sha256 for member in plan.members],
                ],
                ensure_ascii=False,
            )
        )
        self.units_done += 1
        self.repository.write_item(
            self.run_id,
            self.language,
            NewItem("theme", plan.body, theme.theme_id, attributes, input_sha),
            [member.item_id for member in plan.members],
            DOSSIERS_LEVEL,
            (),
            self.units_done,
            self.counters,
            embedding=theme.centroid,
        )
        if self.review is not None:
            self.review.append(plan)

    def write(self, plans: Sequence[ThemePlan], written: Sequence[str] = ()) -> None:
        started = time.monotonic()
        try:
            self._name(plans, written)
        finally:
            self.counters["naming_seconds"] = round(
                float(self.counters.get("naming_seconds", 0)) + time.monotonic() - started, 1
            )
        for plan in plans:
            self._write(plan)

    def _drain(self, pending: dict[Future[dict[str, Any]], NamingRequest]) -> None:
        done, _ = wait(list(pending), return_when=FIRST_COMPLETED)
        for future in done:
            request = pending.pop(future)
            output = future.result()
            self.repository.store_output(request.key, self.prompt_sha, self.model.choice, output)
            self._named(request, output, True)
        self._stop_requested()


# A rule as an item: about its condition (a state of the body is no catalog entity), listing its
# instances' products and the condition in `keys`, so the chat finds it by either.
def rule_item(rule: Rule, language: Language) -> NewItem:
    condition = rule.target if rule.target.startswith("condition:") else None
    attributes = {
        "conclusion": rule.conclusion,
        "body_relation": rule.body_relation,
        "body_key": rule.body,
        "target_key": rule.target,
        "keys": ([condition] if condition else []) + list(rule.products),
        "products": list(rule.products),
        "body_products": rule.body_products,
        "documents": rule.documents,
        "confidence": rule.confidence,
        "confidence_low": rule.confidence_low,
        "lift": rule.lift,
        "pca_confidence": rule.pca_confidence,
        "predicted": list(rule.predicted),
    }
    return NewItem(
        "rule",
        rule_text(rule, language),
        condition,
        attributes,
        sha256_text(json.dumps([rule.key, list(rule.products), list(rule.facts)])),
    )


def finding_item(finding: Finding) -> NewItem:
    attributes = {
        "type": finding.type,
        "themes": list(finding.theme_ids),
        "keys": list(finding.keys),
        **{name: value for name, value in finding.numbers.items()},
    }
    return NewItem(
        finding.kind,
        finding.text,
        finding.theme_ids[0] if finding.theme_ids else None,
        attributes,
        sha256_text(json.dumps([finding.text, sorted(finding.parents)], ensure_ascii=False)),
    )


# The rules a sample run lists for the admin's verdict: chosen at random, with a fixed seed.
def sample_rules(rules: Sequence[Rule], size: int = RULES_REVIEWED) -> list[Rule]:
    chosen = list(rules)
    random.Random(SAMPLE_SEED).shuffle(chosen)
    return chosen[:size]


# The review file of a sample run (git-ignored aiWork/): each theme's title, where it comes from and
# all its members, then the patterns and gaps, the rules to judge and the recall of their
# predictions per book left out.
def write_review(
    language: Language,
    run_id: int,
    counters: Mapping[str, Any],
    plans: Sequence[ThemePlan],
    found: Sequence[Finding],
    rules: Sequence[Rule] = (),
    holdout: Mapping[str, Any] | None = None,
) -> Path:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = REVIEW_DIR / f"{language}-run{run_id}.md"
    lines = [
        f"# Level 5 sample, {language}, run {run_id}",
        "",
        "```json",
        json.dumps(counters, ensure_ascii=False, indent=1, sort_keys=True),
        "```",
        "",
    ]
    for number, plan in enumerate(plans, start=1):
        lines += [
            f"## {number}. {plan.title} ({plan.title_source}, {len(plan.members)} members, "
            f"{plan.theme.theme_id}) — title fits? [ ] coherent? [ ]",
            "",
            "Members: " + ", ".join(f"{member.title} {member.sources}" for member in plan.members),
            "",
            "```text",
            render_text(plan.body, language),
            "```",
            "",
        ]
    lines += ["## Patterns and gaps", ""]
    lines += [f"- [{finding.kind}/{finding.type}] {finding.text}" for finding in found]
    lines += ["", f"## {len(rules)} rules at random: useful, trivial or false?", ""]
    for number, rule in enumerate(rules, start=1):
        predicted = [key.split(":", 1)[-1] for key in rule.predicted]
        lines += [
            f"{number}. [ ] useful [ ] trivial [ ] false: {rule_text(rule, language)}",
            f"   - confidence {rule.confidence} (at least {rule.confidence_low}), "
            f"PCA confidence {rule.pca_confidence}",
            f"   - products: {', '.join(key.split(':', 1)[-1] for key in rule.products)}",
            f"   - predicted ({len(predicted)}): "
            + ", ".join(predicted[:20])
            + (", ..." if len(predicted) > 20 else ""),
        ]
    if holdout:
        lines += ["", "## Hidden pairs, per book left out", ""]
        lines += [
            f"- {book['document']}: {book['found']} / {book['hidden']} (random {book['random']})"
            for book in holdout.get("per_book", ())
        ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def build_themes(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    sample: int | None,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    choice = settings.knowledge_l5_model
    prompt_sha = prompt_sha256(language)
    naming_sha = naming_sha256(language)
    level_two = repository.active_run(language, DOSSIERS_LEVEL)
    if level_two is None:
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: level 4 of {language} is not published"
        )
    # The rules read the graph of the level 3 that level 4 was built on, so the chain holds even
    # while a newer level 3 is published and level 4 is not yet rebuilt on it.
    level_one = level_two.counters.get("l1_run_id")
    if not isinstance(level_one, (int, str)) or not str(level_one).isdigit():
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: level 4 of {language} names no level 3 run"
        )
    snapshot = repository.index_snapshot(language)
    generations = {
        "l1_run_id": int(level_one),
        "l2_run_id": level_two.run_id,
        "index_generation": snapshot.index_generation,
    }
    active = repository.active_run(language, LEVEL)
    run = None
    if sample is not None:
        repository.delete_sample_runs(language, LEVEL)
    else:
        run = repository.resumable_run(language, LEVEL, choice, prompt_sha, size)
        if run is not None and run.counters.get("l2_run_id") != level_two.run_id:
            logger.info(
                "knowledge_not_resumed language=%s run=%s (other level 4)", language, run.run_id
            )
            run = None
        if (
            run is None
            and active is not None
            and active.model == choice
            and active.prompt_sha256 == prompt_sha
            and dataset_size(active.counters) == size
            and all(active.counters.get(name) == value for name, value in generations.items())
        ):
            logger.info(
                "knowledge_up_to_date language=%s level=%s run=%s", language, LEVEL, active.run_id
            )
            return {
                "language": language,
                "level": LEVEL,
                "run_id": active.run_id,
                "published": True,
                "skipped": "up_to_date",
            }
    if run is None:
        counters: dict[str, Any] = (
            {"sample": sample} if sample is not None else dataset_counters(size)
        )
        speed = repository.previous_speed(LEVEL, choice)
        if speed is not None:
            counters["seconds_per_unit"] = speed
        run_id = repository.create_run(language, LEVEL, choice, prompt_sha, counters)
        repository.start_run(run_id, 0, 0)
    else:
        run_id, counters = run.run_id, run.counters
        counters["resumed"] = int(counters.get("resumed", 0)) + 1
        logger.info("knowledge_resume language=%s run=%s status=%s", language, run_id, run.status)
    counters.update(generations, embedding_model=snapshot.model_name, phase="grouping")
    repository.set_status(run_id, "running", counters)
    model = KnowledgeModel(settings, choice)
    build: ThemeBuild | None = None
    found: list[Finding] = []
    rules: list[Rule] = []
    holdout: dict[str, Any] = {}
    reported = 0.0

    # The step the run is at and what it has done of it, for the popup while no theme is counted
    # yet: a new step and a finished one are written at once, the rest every PREPARING_SECONDS.
    def prepared(step: str, done: int = 0, total: int = 0) -> None:
        nonlocal reported
        now = time.monotonic()
        if (
            step == counters.get("preparing_step")
            and done < total
            and now - reported < PREPARING_SECONDS
        ):
            return
        reported = now
        counters.update(preparing_step=step, preparing_done=done, preparing_total=total)
        repository.set_status(run_id, "running", counters)

    def step(name: str) -> Callable[[int, int], None]:
        return lambda done, total: prepared(name, done, total)

    try:
        started = time.monotonic()
        prepared("dossiers")
        dossiers = repository.theme_dossiers(level_two.run_id)
        links = symmetric_links(dossiers)
        conditions_read = [dossier for dossier in dossiers if dossier.grouping == THEMED]
        # A condition no source names (a catalog entry only) has nothing to say in a theme or in a
        # gap: more than a third of them, which made the themes follow the catalog (plan 2026-12-12).
        members = [dossier for dossier in conditions_read if dossier.sources]
        counters["undocumented"] = len(conditions_read) - len(members)
        # The grouping vectors: each condition's name embedded with the index model (plan 5.3; the
        # stored level 4 vectors mix summaries with the start of a template). The vector server
        # starts first, so the step shows none done for its first minute.
        prepared("names", 0, len(members))
        vectors = embed_terms(
            [grouping_text(dossier) for dossier in members],
            snapshot,
            stop,
            step("names"),
            NAME_PAGE,
        )
        counters["embedding_seconds_grouping"] = round(time.monotonic() - started, 1)
        previous = repository.run_themes(active.run_id) if active is not None else []
        grouped = group_all(members, vectors, links, previous, counters, step("themes"))
        counters["grouping_seconds"] = round(time.monotonic() - started, 1)
        if grouped.failed and sample is None:
            counters["gates_failed"] = grouped.failed
            raise RuntimeError(
                "KNOWLEDGE_THEME_GATES_FAILED: the grouping misses its gates ("
                + ", ".join(grouped.failed)
                + ")"
            )
        # A resumed run whose grouping now passes no longer reports the earlier failure.
        counters.pop("gates_failed", None)
        herbs, conditions = repository.catalog_entries()
        linker = CatalogLinker.build(herbs, conditions)
        plans = theme_plans(repository, grouped, language)
        if sample is not None:
            plans = sample_plans(plans, sample)
        else:
            # A run on part of the data (--size) names the samples' themes and publishes only
            # them; the grouping and the rules still read every dossier and the whole graph.
            counters["dataset_total"] = len(plans)
            if size is not None:
                plans = sample_plans(plans, size)
        written = {theme_id: title for _, theme_id, title, _ in repository.run_themes(run_id)}
        todo = [plan for plan in plans if plan.theme.theme_id not in written]
        units_done = len(plans) - len(todo)
        for name in ("preparing_step", "preparing_done", "preparing_total"):
            counters.pop(name, None)
        counters["phase"] = "naming"
        counters["preparing_seconds"] = round(time.monotonic() - started, 1)
        repository.start_run(run_id, len(plans), units_done)
        repository.progress(run_id, units_done, counters)
        logger.info(
            "knowledge_start language=%s level=%s run=%s model=%s themes=%s todo=%s",
            language,
            LEVEL,
            run_id,
            choice,
            len(plans),
            len(todo),
        )
        build = ThemeBuild(
            repository,
            model,
            language,
            run_id,
            linker,
            {dossier.item_id: vector for dossier, vector in zip(members, vectors, strict=True)},
            counters,
            units_done,
            len(plans),
            naming_sha,
            [] if sample is not None else None,
            stop,
            prompt=system_prompt(language),
        )
        build.write(todo, list(written.values()))
        # Every theme's name as written (a resumed run wrote some before), for the patterns.
        names = {theme_id: title for _, theme_id, title, _ in repository.run_themes(run_id)}
        counters["phase"] = "rules"
        repository.progress(run_id, build.units_done, counters)
        began = mark = time.monotonic()
        edges = rule_edges(repository.product_edges(int(level_one)))
        rules = mine_rules(edges)
        counters["rules_mining_seconds"] = round(time.monotonic() - mark, 1)
        mark = time.monotonic()
        rule_ids = repository.write_rules(
            run_id,
            language,
            [(rule.key, rule_item(rule, language), rule.facts) for rule in rules],
            build.units_done,
            counters,
        )
        counters["rules_writing_seconds"] = round(time.monotonic() - mark, 1)
        mark = time.monotonic()
        holdout = holdout_recall(edges)
        counters["rules_holdout_seconds"] = round(time.monotonic() - mark, 1)
        counters["rules"] = {
            **Counter(rule.conclusion for rule in rules),
            "predictions": sum(len(rule.predicted) for rule in rules),
            "edges": len(edges),
        }
        # The per-book figures name documents: only the aggregates go into the counters.
        counters["rules_holdout"] = {
            name: value for name, value in holdout.items() if name != "per_book"
        }
        counters["rules_seconds"] = round(time.monotonic() - began, 1)
        counters["phase"] = "patterns"
        repository.progress(run_id, build.units_done, counters)
        views = [
            ThemeView(
                plan.theme.theme_id,
                names.get(plan.theme.theme_id, plan.theme.theme_id),
                plan.members,
            )
            for plan in plans
        ]
        found = findings(views, grouped.unassigned, links, language, rules, rule_ids)
        counters["findings"] = dict(Counter(f"{finding.kind}_{finding.type}" for finding in found))
        repository.write_findings(
            run_id,
            language,
            [(finding_item(finding), finding.parents, finding.parent_level) for finding in found],
            build.units_done,
            counters,
        )
        counters["items"] = repository.item_counts(run_id)
        counters.pop("phase", None)
        repository.set_status(run_id, "ready", counters)
        if sample is None:
            repository.publish(run_id, language, LEVEL, vector_kinds=("theme",))
    except (KeyboardInterrupt, BuildStopped):
        repository.set_status(run_id, "paused", counters)
        raise
    except BaseException:
        repository.set_status(run_id, "failed", counters)
        raise
    finally:
        model.close()
    summary: dict[str, Any] = {
        "language": language,
        "level": LEVEL,
        "run_id": run_id,
        "published": sample is None,
        **counters,
    }
    if build is not None and build.review is not None:
        summary["review_file"] = str(
            write_review(
                language, run_id, counters, build.review, found, sample_rules(rules), holdout
            )
        )
    return summary
