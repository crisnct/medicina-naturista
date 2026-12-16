"""Level 4 of the multilevel knowledge: the dossiers of conditions, products and free groups of facts.

Started by scripts.build_knowledge --level 4 (from the learning popup through the LLM host agent).
It reads every dossier's inputs once, in one index snapshot (knowledge_dossier_inputs: the chat's
condition search, its "La ce e bun X" answer, its safety messages and top, plus the published L3
facts), groups the facts that name no catalog entity by their embeddings (the free dossiers, which
need scikit-learn on the host), sends the summary requests to KNOWLEDGE_L4_MODEL with the level-3 machinery (parallel
requests, strict JSON, cache, lazy server start, the stop file), writes each dossier with its
sources, parents and ancestors in one transaction, embeds them and publishes the language's run
atomically. A stopped run continues on the next start with the dossiers it has not written; a run
built on another published level 3 is not continued, and a published level 4 whose model, prompt,
level 3 and catalog generations are unchanged is skipped (plan section 26).
"""

from __future__ import annotations

import json
import logging
import random
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.ai.embedding_model import get_profile
from backend.ai.herb_caution_repository import active_caution_run
from backend.ai.herb_product_safety_repository import active_product_safety_run
from backend.ai.herb_run_cache import active_run
from backend.ai.index_state import index_reader
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_dossier_body import EMBEDDING_TEXT_VERSION, dossier_json, render_text
from backend.ai.knowledge_dossier_free import grouping_keys
from backend.ai.knowledge_dossier_inputs import (
    DossierPlan,
    FreeGrouping,
    dossier_plans,
    free_facts,
    free_plans,
    group_free,
)
from backend.ai.knowledge_dossiers import (
    BODY_SECTION,
    MAX_OUTPUT_TOKENS,
    RETRY_NOTE,
    DossierFact,
    DossierRequest,
    ParsedAnswer,
    better_answer,
    needs_retry,
    parse_answer,
    prompt_sha256,
    quote_spans,
    response_schema,
    system_prompt,
    user_message,
)
from backend.ai.knowledge_repository import Fragment, KnowledgeRepository, NewItem
from backend.ai.knowledge_text import request_key, sha256_text
from backend.config import Settings
from backend.core.errors import ApplicationError
from backend.core.language import Language
from backend.core.learning import (
    DOSSIERS_LEVEL,
    FACTS_LEVEL,
    RECENT_UNITS,
    SPEED_SAMPLE_UNITS,
    blended_speed,
    dataset_counters,
    dataset_size,
    update_speed,
)
from backend.core.texts import tr
from scripts.build_knowledge import PROGRESS_SECONDS, embed_items
from scripts.knowledge_model import KnowledgeModel
from scripts.knowledge_signals import BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = DOSSIERS_LEVEL
SAMPLE_SEED = 20261129
REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-dossiers-sample"
# The unlinked product names of a run (plan L4 C7): the first of them in the counters, all in a file.
UNLINKED_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-l4-unlinked"
UNLINKED_COUNTED = 50
# The model name under which the free facts' grouping is cached (plan L4 P2).
GROUPING_CACHE = "grouping"
# The model's kind of subject, in the message.
_SUBJECT_KINDS = {
    "condition": "medical condition",
    "herb": "natural product",
    "free": "group of related facts; its name here is only its most frequent subjects",
}
# The requests in flight are bounded by their tokens, not only by their number: the KV cache of
# vllm-qwen35 holds ~222,000 tokens (its log, 2026-11-29) and a level-4 prompt runs up to ~20,000, so
# 24 at once overflowed it and vLLM preempted requests and read their prompts again (43 preemptions
# in the first minutes of run 19). A request is sent while the estimate of those in flight, its own
# included, stays under INFLIGHT_TOKENS (one is always allowed): its prompt at CHARS_PER_TOKEN
# characters per token (3.245 measured on the 38 pilot requests of run 18) plus
# ANSWER_TOKENS for the answer it is still writing.
INFLIGHT_TOKENS = 190_000
CHARS_PER_TOKEN = 3.2
ANSWER_TOKENS = 1_500


def request_tokens(system: str, message: str) -> int:
    return round((len(system) + len(message)) / CHARS_PER_TOKEN) + ANSWER_TOKENS


@dataclass
class _Slot:
    """A dossier in flight: its requests, their cache keys and messages, and the answers so far."""

    plan: DossierPlan
    messages: list[str]
    keys: list[str]
    answers: list[ParsedAnswer | None]
    # Whether any of its requests went to the model (else the cache answered them all).
    asked: bool = False
    # The first answer of a request asked once more, by the request's index.
    first: dict[int, ParsedAnswer] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return all(answer is not None for answer in self.answers)


# The quotes of the model's sentences and those of a computed dossier, per fragment, once each.
def merge_quotes(*parts: dict[str, list[list[int]]]) -> dict[str, list[list[int]]]:
    merged: dict[str, list[list[int]]] = {}
    for part in parts:
        for sha, spans in part.items():
            known = merged.setdefault(sha, [])
            known.extend(span for span in spans if span not in known)
    return {sha: sorted(spans) for sha, spans in merged.items()}


# The generations the dossiers are read from: when all are unchanged (with the same model and
# prompt), a published level 4 is up to date. A positive ranking that is missing or stale (after a
# catalog or index change) stops the build with a code the learning window shows; missing
# prohibitions or safety messages are only recorded as absent.
def source_generations(settings: Settings, l1_run_id: int, index_generation: str) -> dict[str, Any]:
    with index_reader() as (connection, _):
        try:
            positive = active_run(connection, settings)
            caution, _status = active_caution_run(connection, positive)
            safety, _safety_status = active_product_safety_run(connection, settings)
        except ApplicationError as exc:
            raise RuntimeError(
                "KNOWLEDGE_HERB_RANKINGS_UNAVAILABLE: the positive ranking is missing or outdated "
                "for the current catalog and index"
            ) from exc
    return {
        "l1_run_id": l1_run_id,
        "positive_run": positive,
        "caution_run": caution,
        "safety_run": safety,
        "index_generation": index_generation,
        # What the vectors are made of: a published run embedded another way is outdated, and its
        # vectors are not reused (the dossiers' text comes again from the cache, no model request).
        "embedding_text_version": EMBEDDING_TEXT_VERSION,
    }


# The review sample: a third conditions (among those with an introduction to write), a third
# products, a third free dossiers.
def sample_plans(plans: Sequence[DossierPlan], size: int) -> list[DossierPlan]:
    chooser = random.Random(SAMPLE_SEED)
    chosen: list[DossierPlan] = []
    for kind, count in (
        ("condition", (size + 2) // 3),
        ("herb", (size + 1) // 3),
        ("free", size // 3),
    ):
        pool = [
            plan
            for plan in plans
            if plan.subject.kind == kind and (plan.requests or kind == "herb")
        ]
        chooser.shuffle(pool)
        chosen += pool[:count]
    return chosen


@dataclass
class DossierBuild:
    repository: KnowledgeRepository
    model: KnowledgeModel
    language: Language
    run_id: int
    linker: CatalogLinker
    fragments: dict[str, Fragment]
    counters: dict[str, Any]
    units_done: int
    units_total: int
    review: list[dict[str, Any]] | None = None
    stop: StopSignal | None = None
    stopping: bool = False
    prompt: str = field(init=False)
    prompt_sha: str = field(init=False)
    _speed_mark: tuple[float, int] | None = field(init=False, default=None)
    _model_units: int = field(init=False, default=0)
    _cached_units: int = field(init=False, default=0)
    _cached_seconds: float = field(init=False, default=0.0)
    # Whether each of the last RECENT_UNITS dossiers was answered from the cache alone.
    _recent: deque[bool] = field(init=False, default_factory=lambda: deque(maxlen=RECENT_UNITS))

    def __post_init__(self) -> None:
        self.prompt = system_prompt(self.language)
        self.prompt_sha = prompt_sha256(self.language)

    def _add(self, name: str, value: int = 1) -> None:
        self.counters[name] = int(self.counters.get(name, 0)) + value

    def _prepare(self, plan: DossierPlan) -> _Slot:
        kind = _SUBJECT_KINDS[plan.subject.kind]
        messages = [user_message(plan.subject.title, kind, request) for request in plan.requests]
        keys = [request_key(message, self.prompt_sha, self.model.choice) for message in messages]
        cached = self.repository.cached_outputs(keys, self.prompt_sha, self.model.choice)
        slot = _Slot(plan, messages, keys, [None] * len(keys))
        self._add("requests", len(keys))
        self._add("cache_hits", len(cached))
        for index, key in enumerate(keys):
            if key in cached:
                self._accept(slot, index, self._parse(cached[key], plan, plan.requests[index]))
        return slot

    # Takes the answer to one request. A cut off one, or one with fewer valid sentences than asked
    # for, is asked once more (plan L4 D4), with its own message and so its own cache key; the
    # better of the two answers is kept. An unanswered retry leaves the answer empty, with the
    # request's message and key replaced by the retry's, for the model.
    def _accept(self, slot: _Slot, index: int, parsed: ParsedAnswer) -> None:
        request = slot.plan.requests[index]
        first = slot.first.get(index)
        if first is None and needs_retry(parsed, request):
            slot.first[index] = parsed
            slot.messages[index] = f"{slot.messages[index]}\n\n{RETRY_NOTE}"
            slot.keys[index] = request_key(slot.messages[index], self.prompt_sha, self.model.choice)
            self._add("requests_retried")
            key = slot.keys[index]
            cached = self.repository.cached_outputs([key], self.prompt_sha, self.model.choice)
            if key in cached:
                self._accept(slot, index, self._parse(cached[key], slot.plan, request))
            return
        slot.answers[index] = parsed if first is None else better_answer(first, parsed)

    # The model's raw answer as cached, checked sentence by sentence: a truncated answer or one that
    # is not the promised JSON gives no sentences; the dossier keeps its computed part.
    def _parse(
        self, output: dict[str, Any], plan: DossierPlan, request: DossierRequest
    ) -> ParsedAnswer:
        if output.get("truncated") or not isinstance(output.get("content"), str):
            return ParsedAnswer(failed=True)
        return parse_answer(
            output["content"], request, plan.subject.key, self.linker, self.language, plain=True
        )

    # Runs in a worker thread: the raw answer, cached by the main thread as it is.
    def _ask(self, slot: _Slot, index: int) -> dict[str, Any]:
        request: DossierRequest = slot.plan.requests[index]
        answer = self.model.complete(
            self.prompt, slot.messages[index], response_schema(request.sections), MAX_OUTPUT_TOKENS
        )
        return {"content": answer.content, "truncated": answer.truncated}

    def _sample_speed(self) -> None:
        if self._speed_mark is None:
            return
        started, done = self._speed_mark
        units = self._model_units - done
        if units < SPEED_SAMPLE_UNITS:
            return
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

    # As at level 3 (saved as seconds_per_fragment, which the popup reads for every level): the
    # share of the last RECENT_UNITS dossiers answered from the cache alone at their measured time,
    # the rest at the model's speed.
    def _unit_speed(self) -> None:
        speed = self.counters.get("seconds_per_unit")
        model = float(speed) if isinstance(speed, (int, float)) else None
        cached = self._cached_seconds / self._cached_units if self._cached_units else 0.0
        blended = blended_speed(self._recent, cached, model)
        if blended is not None:
            self.counters["seconds_per_fragment"] = round(blended, 3)

    def _stop_requested(self) -> bool:
        if self.stopping or self.stop is None or not self.stop.requested():
            return self.stopping
        self.stopping = True
        logger.info(
            "knowledge_stop_requested language=%s level=%s run=%s dossiers=%s/%s",
            self.language,
            LEVEL,
            self.run_id,
            self.units_done,
            self.units_total,
        )
        self.repository.set_status(self.run_id, "stopping", self.counters)
        return True

    def _item(self, slot: _Slot) -> NewItem:
        plan = slot.plan
        answers = [answer for answer in slot.answers if answer is not None]
        # A free dossier's title is the model's when valid, else its most frequent subjects.
        name = next((answer.title for answer in answers if answer.title), plan.subject.title)
        title = tr(f"conversation.knowledge_dossier_{plan.subject.kind}", name=name)
        sections: dict[str, list[dict[str, Any]]] = {section: [] for section in plan.sections}
        for answer in answers:
            for section, sentences in answer.sections.items():
                sections.setdefault(BODY_SECTION.get(section, section), []).extend(
                    {
                        "text": sentence.text,
                        "facts": list(sentence.fact_ids),
                        "quotes": [list(quote) for quote in sentence.quotes],
                    }
                    for sentence in sentences
                )
            for counter, value in answer.counters.items():
                self._add(counter, value)
        body = dossier_json(
            plan.subject.kind,
            title,
            sections,
            plan.computed,
            plan.footer or "",
            self.language,
            plan.names,
        )
        failed = sum(1 for answer in answers if answer.failed)
        self._add("requests_failed", failed)
        self._add(f"dossiers_{plan.subject.kind}")
        if not plan.requests:
            self._add("dossiers_computed_only")
        attributes = {
            "unit": plan.subject.unit,
            "subject_type": plan.subject.kind,
            "title": name,
            "sections": sections,
            "quotes": merge_quotes(quote_spans(answers), plan.quotes),
            "requests": len(plan.requests),
            "requests_failed": failed,
            "facts_total": plan.facts_total,
            "facts_used": len(plan.fact_ids),
            "fragments_total": plan.fragments_total,
            "fragments_used": len(plan.fragments),
            **plan.attributes,
        }
        input_sha = sha256_text(
            json.dumps(
                [
                    plan.subject.unit,
                    slot.keys,
                    list(plan.computed),
                    list(plan.names),
                    self.prompt_sha,
                ],
                ensure_ascii=False,
            )
        )
        return NewItem("dossier", body, plan.subject.key, attributes, input_sha)

    def _finish(self, slot: _Slot, began: float | None = None) -> None:
        item = self._item(slot)
        self.units_done += 1
        self._recent.append(not slot.asked)
        if slot.asked:
            self._model_units += 1
            self._sample_speed()
        self._unit_speed()
        self.counters["usage"] = dict(self.model.usage)
        fragments = [self.fragments[sha] for sha in slot.plan.fragments if sha in self.fragments]
        self.repository.write_dossier(
            self.run_id,
            self.language,
            item,
            slot.plan.fact_ids,
            fragments,
            self.units_done,
            self.counters,
        )
        if began is not None and not slot.asked:
            self._cached_units += 1
            self._cached_seconds += time.monotonic() - began
        if self.review is not None:
            self.review.append({"plan": slot.plan, "item": item, "answers": slot.answers})

    def _collect(self, future: Future[dict[str, Any]], slot: _Slot, index: int) -> None:
        output = future.result()
        self.repository.store_output(slot.keys[index], self.prompt_sha, self.model.choice, output)
        self._accept(slot, index, self._parse(output, slot.plan, slot.plan.requests[index]))
        if slot.complete:
            self._finish(slot)

    # Whether any request of the plans still has to be asked, so the server is worth starting.
    def _needs_model(self, plans: Sequence[DossierPlan]) -> bool:
        keys = [
            request_key(
                user_message(plan.subject.title, _SUBJECT_KINDS[plan.subject.kind], request),
                self.prompt_sha,
                self.model.choice,
            )
            for plan in plans
            for request in plan.requests
        ]
        cached = self.repository.cached_outputs(keys, self.prompt_sha, self.model.choice)
        return any(key not in cached for key in keys)

    def write(self, plans: Sequence[DossierPlan]) -> None:
        started = time.monotonic()
        reported = started
        pending: dict[Future[dict[str, Any]], tuple[_Slot, int, int]] = {}
        # Requests waiting for room under INFLIGHT_TOKENS, in order.
        waiting: deque[tuple[_Slot, int, int]] = deque()
        in_flight = 0
        pool = ThreadPoolExecutor(self.model.parallel)
        # The server starts in a thread of its own, so the computed dossiers are written meanwhile.
        starter = ThreadPoolExecutor(1)
        server = ExitStack()
        starting: Future[float] | None = None
        ready = False
        waited = 0.0

        def start() -> float:
            began = time.monotonic()
            server.enter_context(self.model.serving(self.stop))
            return time.monotonic() - began

        def need_server() -> None:
            nonlocal starting
            if starting is None:
                starting = starter.submit(start)

        def queue(slot: _Slot) -> None:
            for index, answer in enumerate(slot.answers):
                if answer is None:
                    need_server()
                    slot.asked = True
                    tokens = request_tokens(self.prompt, slot.messages[index])
                    waiting.append((slot, index, tokens))

        def send() -> None:
            nonlocal in_flight, ready, waited
            if waiting and not ready:
                assert starting is not None
                began = time.monotonic()
                self.counters["server_start_seconds"] = round(starting.result(), 1)
                waited += time.monotonic() - began
                ready = True
                self._speed_mark = (time.monotonic(), self._model_units)
            while waiting and len(pending) < self.model.parallel:
                slot, index, tokens = waiting[0]
                if pending and in_flight + tokens > INFLIGHT_TOKENS:
                    return
                waiting.popleft()
                in_flight += tokens
                pending[pool.submit(self._ask, slot, index)] = (slot, index, tokens)

        def drain(block: bool) -> None:
            nonlocal reported, in_flight
            done, _ = wait(list(pending), timeout=None if block else 0, return_when=FIRST_COMPLETED)
            for future in done:
                slot, index, tokens = pending.pop(future)
                in_flight -= tokens
                self._collect(future, slot, index)
                # A retry of this request goes to the front, so its dossier is finished first.
                if slot.answers[index] is None:
                    retry = request_tokens(self.prompt, slot.messages[index])
                    waiting.appendleft((slot, index, retry))
            if not self._stop_requested():
                send()
            if time.monotonic() - reported >= PROGRESS_SECONDS:
                reported = time.monotonic()
                self._log_progress()

        try:
            if self._needs_model(plans):
                need_server()
            # The computed dossiers (no request) first: they need no server.
            for plan in sorted(plans, key=lambda plan: bool(plan.requests)):
                if self._stop_requested():
                    break
                began = time.monotonic()
                slot = self._prepare(plan)
                queue(slot)
                if slot.complete:
                    self._finish(slot, began)
                send()
                # The next dossier is prepared only once every request so far is sent.
                while waiting and not self._stop_requested():
                    drain(block=True)
                drain(block=False)
            # On a stop the requests not sent are dropped; the answers received are cached.
            while True:
                if self._stop_requested():
                    waiting.clear()
                if not pending:
                    if not waiting:
                        break
                    send()
                drain(block=True)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            starter.shutdown(wait=True)
            server.close()
        self.counters["writing_seconds"] = round(
            float(self.counters.get("writing_seconds", 0)) + time.monotonic() - started - waited, 1
        )
        self._log_progress()
        if self.stopping:
            raise BuildStopped()

    def _log_progress(self) -> None:
        speed = self.counters.get("seconds_per_fragment", self.counters.get("seconds_per_unit"))
        remaining = self.units_total - self.units_done
        eta = (
            f"{remaining * float(speed) / 60:.0f} min"
            if isinstance(speed, (int, float))
            else "estimating"
        )
        logger.info(
            "knowledge_progress language=%s level=%s run=%s dossiers=%s/%s requests=%s "
            "output_tokens=%s eta=%s",
            self.language,
            LEVEL,
            self.run_id,
            self.units_done,
            self.units_total,
            self.model.usage["requests"],
            self.model.usage["output_tokens"],
            eta,
        )


# The review file of a sample run (git-ignored aiWork/): each dossier's text, then every kept
# sentence with the facts and quotes it cites, and what the model was given.
def write_review(
    language: Language, run_id: int, counters: dict[str, Any], entries: list[dict[str, Any]]
) -> Path:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = REVIEW_DIR / f"{language}-run{run_id}.md"
    lines = [
        f"# Level 4 sample, {language}, run {run_id}",
        "",
        "```json",
        json.dumps(counters, ensure_ascii=False, indent=1, sort_keys=True),
        "```",
        "",
    ]
    for number, entry in enumerate(entries, start=1):
        plan: DossierPlan = entry["plan"]
        item: NewItem = entry["item"]
        lines += [
            f"## {number}. {plan.subject.title} ({plan.subject.kind}, {plan.subject.unit})",
            "",
            "```text",
            render_text(item.body, language),
            "```",
            "",
        ]
        facts = {fact.item_id: fact for request in plan.requests for fact in request.facts}
        for request, answer in zip(plan.requests, entry["answers"], strict=True):
            lines.append(
                f"### Request {', '.join(request.sections)}: facts {len(request.facts)} of "
                f"{request.facts_total}, fragments {len(request.fragments)} of "
                f"{request.fragments_total}"
                + (" — **failed**" if answer is not None and answer.failed else "")
            )
            lines.append("")
            if answer is None:
                continue
            lines.append(f"Counters: {json.dumps(answer.counters, sort_keys=True)}")
            for section, sentences in answer.sections.items():
                for sentence in sentences:
                    lines.append(f"- [{section}] {sentence.text}")
                    for fact_id in sentence.fact_ids:
                        fact = facts.get(fact_id)
                        if fact is not None:
                            lines.append(
                                f"  - fact {fact_id}: {fact.relation} {fact.subject} -> "
                                f"{fact.object} ({fact.document_count} docs): {fact.body}"
                            )
                    for sha, start, end in sentence.quotes:
                        fragment = next(
                            (f for f in request.fragments if f.text_sha256 == sha), None
                        )
                        quote = fragment.text[start:end] if fragment is not None else "?"
                        lines.append(
                            f"  - quote {sha[:10]}: {json.dumps(quote, ensure_ascii=False)}"
                        )
            lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


# The seconds of each preparation step from the marks of their starts; the last mark only ends
# the step before it, and a step marked twice adds up.
def step_seconds(marks: Sequence[tuple[str, float]]) -> dict[str, float]:
    seconds: dict[str, float] = {}
    for (name, began), (_next, ended) in zip(marks, marks[1:], strict=False):
        seconds[name] = round(seconds.get(name, 0.0) + ended - began, 1)
    return seconds


# The free dossiers of the facts, their grouping taken from the cache when the facts and the
# grouping constants are unchanged (plan L4 P2).
def grouped_free(
    repository: KnowledgeRepository,
    free: Sequence[DossierFact],
    fragments: Sequence[Fragment],
    counters: dict[str, Any],
    mark: Callable[[str], None],
) -> FreeGrouping:
    ids = [fact.item_id for fact in free]
    key, constants = grouping_keys(ids)
    cached = repository.cached_outputs([key], constants, GROUPING_CACHE).get(key)
    counters["grouping_cached"] = cached is not None
    if cached is None:
        mark("vectors")
        vectors = repository.fact_vectors(ids)
        mark("grouping")
        cached = group_free(free, vectors)
        repository.store_output(key, constants, GROUPING_CACHE, cached)
    return free_plans(free, cached, fragments)


# Every unlinked product name of the run, one per line: name, facts, documents.
def write_unlinked(language: Language, run_id: int, grouping: FreeGrouping) -> None:
    UNLINKED_DIR.mkdir(parents=True, exist_ok=True)
    lines = ["name\tfacts\tdocuments"]
    lines += [f"{item.name}\t{item.facts}\t{item.documents}" for item in grouping.unlinked]
    path = UNLINKED_DIR / f"{language}-run{run_id}.tsv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def build_dossiers(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    sample: int | None,
    stop: StopSignal | None = None,
    size: int | None = None,
) -> dict[str, Any]:
    choice = settings.knowledge_l4_model
    prompt_sha = prompt_sha256(language)
    level_one = repository.active_run(language, FACTS_LEVEL)
    if level_one is None:
        raise RuntimeError(
            f"KNOWLEDGE_LOWER_LEVEL_REQUIRED: level 3 of {language} is not published"
        )
    snapshot = repository.index_snapshot(language)
    generations = source_generations(settings, level_one.run_id, snapshot.index_generation)
    run = None
    if sample is not None:
        repository.delete_sample_runs(language, LEVEL)
    else:
        run = repository.resumable_run(language, LEVEL, choice, prompt_sha, size)
        if run is not None and run.counters.get("l1_run_id") != level_one.run_id:
            logger.info(
                "knowledge_not_resumed language=%s run=%s (other level 3)", language, run.run_id
            )
            run = None
        active = repository.active_run(language, LEVEL)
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
    else:
        run_id, counters = run.run_id, run.counters
        counters["resumed"] = int(counters.get("resumed", 0)) + 1
        logger.info("knowledge_resume language=%s run=%s status=%s", language, run_id, run.status)
    counters.update(generations, embedding_model=snapshot.model_name, phase="preparing")
    # A new run counts no unit until its plans are read; a resumed one keeps its progress meanwhile.
    if run is None:
        repository.start_run(run_id, 0, 0)
        repository.progress(run_id, 0, counters)
    else:
        repository.set_status(run_id, "running", counters)
    model = KnowledgeModel(settings, choice)
    build: DossierBuild | None = None
    reported = 0.0
    # When each step of the preparation began, for its seconds in the counters.
    marks: list[tuple[str, float]] = []

    # The preparation takes minutes with no dossier counted yet: its step and the subjects done of
    # it are written (a new step and a finished one at once, the progress every few seconds) for
    # the popup to show. Only the counters change: a resumed run keeps its units meanwhile.
    def prepared(step: str, done: int = 0, total: int = 0) -> None:
        nonlocal reported
        now = time.monotonic()
        if not marks or marks[-1][0] != step:
            marks.append((step, now))
        if (
            step == counters.get("preparing_step")
            and done < total
            and now - reported < PROGRESS_SECONDS
        ):
            return
        reported = now
        counters.update(preparing_step=step, preparing_done=done, preparing_total=total)
        repository.set_status(run_id, "running", counters)

    try:
        started = time.monotonic()
        prepared("facts")
        herbs, conditions = repository.catalog_entries()
        linker = CatalogLinker.build(herbs, conditions)
        fact_rows = repository.dossier_facts(level_one.run_id)
        plans, sources = dossier_plans(
            fact_rows, snapshot.fragments, linker, language, settings, prepared
        )
        # The free dossiers (plan 26.8): the facts no condition or product dossier lists, grouped
        # by their level-3 embeddings.
        prepared("grouping")
        free = free_facts(fact_rows)
        grouping = grouped_free(
            repository,
            free,
            snapshot.fragments,
            counters,
            lambda step: marks.append((step, time.monotonic())),
        )
        marks.append(("end", time.monotonic()))
        plans += grouping.plans
        counters.update(
            grouping.counters,
            preparing_seconds_by_step=step_seconds(marks),
            unlinked_subjects=[
                {"name": item.name, "facts": item.facts, "documents": item.documents}
                for item in grouping.unlinked[:UNLINKED_COUNTED]
            ],
        )
        write_unlinked(language, run_id, grouping)
        if sample is not None:
            plans = sample_plans(plans, sample)
        else:
            # A run on part of the data (--size) writes the samples' dossiers and publishes them.
            counters["dataset_total"] = len(plans)
            if size is not None:
                plans = sample_plans(plans, size)
        # The generations the plans were actually read from (an index snapshot of their own).
        counters.update(
            positive_run=sources.positive_run,
            caution_run=sources.caution_run,
            safety_run=sources.safety_run,
            preparing_seconds=round(time.monotonic() - started, 1),
        )
        done = repository.dossier_units(run_id)
        todo = [plan for plan in plans if plan.subject.unit not in done]
        units_done = len(plans) - len(todo)
        for name in ("preparing_step", "preparing_done", "preparing_total"):
            counters.pop(name, None)
        counters["phase"] = "writing"
        repository.start_run(run_id, len(plans), units_done)
        repository.progress(run_id, units_done, counters)
        logger.info(
            "knowledge_start language=%s level=%s run=%s model=%s dossiers=%s todo=%s",
            language,
            LEVEL,
            run_id,
            choice,
            len(plans),
            len(todo),
        )
        build = DossierBuild(
            repository,
            model,
            language,
            run_id,
            linker,
            {fragment.text_sha256: fragment for fragment in snapshot.fragments},
            counters,
            units_done,
            len(plans),
            [] if sample is not None else None,
            stop,
        )
        build.write(todo)
        counters["phase"] = "embedding"
        repository.progress(run_id, build.units_done, counters)
        # embed_items starts vllm-embed only when some dossier's vector is not reused.
        embed_items(
            repository,
            run_id,
            language,
            snapshot,
            counters,
            build.units_done,
            stop,
            level=LEVEL,
            max_chars=get_profile(snapshot.model_name).max_chars,
            embedding_version=EMBEDDING_TEXT_VERSION,
        )
        counters["items"] = repository.item_counts(run_id)
        counters.pop("phase", None)
        repository.set_status(run_id, "ready", counters)
        if sample is None:
            repository.publish(run_id, language, LEVEL)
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
        summary["review_file"] = str(write_review(language, run_id, counters, build.review))
    return summary
