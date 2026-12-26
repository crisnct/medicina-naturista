"""Build the learning levels (plan 2026-11-27): every level of core.learning, and the search
formula's evaluation as one more job.

Runs on the host, never in the web process; the levels built from the corpus use local models only
(the corpus never leaves the machine). The facts level, built here, sends every distinct fragment of
a language, in windows of numbered sentences, to KNOWLEDGE_FACTS_MODEL, keeps the claims and
questions that cite sentences of their window (a claim also only when its subject and object are named in them or in the section path; a fragment in
another language is skipped), caches every validated answer, embeds the items on vllm-embed,
consolidates the claims into facts and the typed graph
(knowledge_consolidation) and publishes the language's run atomically. A stopped or crashed run
continues on the next start, and a language whose published run is up to date is skipped; a run
whose fragments all come from the cache never starts the model's server. A run that would withdraw
the sources of over a fifth of the published run's fragments needs --confirm-removal (plan 5.4c).
--sample N writes an unpublished run and a review file. --size N builds and publishes the level from
N of its units only (the dataset column, plan 2026-12-08). Only Romanian is built unless
KNOWLEDGE_ENGLISH_ENABLED is on. The other levels have their own scripts: the index, the rankings
and the safety lists (knowledge_index_build, knowledge_rankings_build, knowledge_safety_build), the
dossiers of the catalog's conditions and products (knowledge_dossiers_build), the themes and rules
(knowledge_themes_build), the hypotheses and connections (knowledge_links_build), the dreams
(knowledge_dreams_build), and the substances and microorganisms, the only levels that ask a cloud
model, since they are told only catalog names (knowledge_substances_build,
knowledge_microbes_build).
The formula's job is no knowledge: it evaluates the search score formula on the labelled queries and
the reports' citations and proposes a better one to the admin (scripts/knowledge_formula.py, plan
8.5).

The app starts and stops it through the LLM host agent (plan 5.4b). A stop is the stop file: the
build sends no new request, finishes the ones in flight, stops the model servers it started, marks
the run paused and exits with 130, like Ctrl+C in a terminal.

  PYTHONPATH=src .venv/Scripts/python.exe -m scripts.build_knowledge --level NAME --sample 200

with NAME the level's name in core.learning (`facts` for the facts).
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal

import numpy as np

from backend.ai import knowledge_edges, knowledge_node_kinds
from backend.ai.embedding_model import create_embedding_model, get_profile
from backend.ai.index_state import IndexUnavailable
from backend.ai.knowledge_catalog_linker import CatalogLinker
from backend.ai.knowledge_consolidation import (
    Claim,
    Fact,
    carried_facts,
    catalog_roots,
    consolidate,
    consolidation_version,
    constituent_subjects,
    is_unlinked,
    linked_forms,
    merge_reviewed_terms,
    named_uses,
    node_kinds,
    property_vocabulary,
    term_catalog,
    term_counts,
    term_synonyms,
    with_stated_cause,
)
from backend.ai.knowledge_dossier_body import embedding_text
from backend.ai.knowledge_facts import (
    Extraction,
    ModelText,
    Window,
    claim_identity,
    extraction_from_output,
    finish_claim,
    halve,
    input_sha256,
    lost_claims,
    merge,
    merge_claim,
    model_text,
    numbered_text,
    parse_response,
    prompt_sha256,
    recover_evidence,
    response_schema,
    reused_prompts,
    split_sentences,
    split_windows,
    system_prompt,
    unsupported,
    user_message,
    with_antecedents,
    written_in,
)
from backend.ai.knowledge_microbes import catalog_hash, microbe_names
from backend.ai.knowledge_repository import Fragment, IndexSnapshot, KnowledgeRepository, NewItem
from backend.ai.knowledge_text import root_key, strip_diacritics
from backend.ai.vllm_embed_server import running_embedding_server
from backend.config import Settings, configure_settings, knowledge_languages
from backend.core.admin_notices import REJECTION_MIN_CANDIDATES, REJECTION_SHARE_ALERT
from backend.core.errors import ApplicationError
from backend.core.language import LANGUAGES, RANKING_LANGUAGE, Language, language_scope
from backend.core.learning import (
    DOSSIERS_LEVEL,
    DREAMS_LEVEL,
    FACTS_LEVEL,
    FORMULA_LEVEL,
    INDEX_LEVEL,
    LEVEL_ORDER,
    LINKS_LEVEL,
    MICROBES_LEVEL,
    POSITIVE_LEVEL,
    SAFETY_LEVEL,
    SPEED_SAMPLE_UNITS,
    SUBSTANCES_LEVEL,
    THEMES_LEVEL,
    IndexChanges,
    Level,
    dataset_counters,
    up_to_date,
)
from scripts.knowledge_level_run import StoppableBuild, UnitSpeed
from scripts.knowledge_model import Answer, KnowledgeModel, RequestRejected
from scripts.knowledge_signals import STOP_FILE_NAME, STOPPED_EXIT, BuildStopped, StopSignal

logger = logging.getLogger("naturist.knowledge")

LEVEL = FACTS_LEVEL
# Items embedded per database round trip.
EMBED_PAGE = 1_024
PROGRESS_SECONDS = 30.0
# The consolidation's closed questions sent to the model between two looks at the stop file.
QUESTIONS_PAGE = 240
# The review sample: distinct fragments of ordinary length (up to two windows), chosen reproducibly.
SAMPLE_SEED = 20261128
SAMPLE_MIN_CHARS, SAMPLE_MAX_CHARS = 150, 8_000
REVIEW_DIR = Path(__file__).resolve().parents[2] / "aiWork" / "knowledge-facts-sample"


@dataclass
class _Slot:
    """A fragment in flight: its windows, their cache keys and messages, and the answers so far.
    `bare_keys` are the keys of the same messages without the catalog names, `names` the names each
    message lists (plan X7)."""

    fragment: Fragment
    text: ModelText
    windows: list[Window]
    messages: list[str]
    keys: list[str]
    bare_keys: list[str]
    names: list[list[str]]
    results: list[Extraction | None]
    # The keys answered from the cache when the fragment was prepared.
    cached: frozenset[str] = frozenset()
    # The claims dropped by the support check (_items), for the review.
    unsupported: list[dict[str, Any]] = field(default_factory=list)

    # Whether any window had to be asked of the model; a fragment answered from the cache alone
    # takes no model time.
    @property
    def asked(self) -> bool:
        return any(key not in self.cached for key in self.keys)

    @property
    def complete(self) -> bool:
        return all(result is not None for result in self.results)


@dataclass
class FactsBuild(StoppableBuild):
    LEVEL = LEVEL
    UNITS = "fragments"
    repository: KnowledgeRepository
    model: KnowledgeModel
    language: Language
    run_id: int
    linker: CatalogLinker
    counters: dict[str, Any]
    units_done: int
    units_total: int
    review: list[dict[str, Any]] | None = None
    stop: StopSignal | None = None
    stopping: bool = False
    prompt: str = field(init=False)
    prompt_sha: str = field(init=False)
    schema: dict[str, Any] = field(init=False)
    # Only the fragments that needed the model enter its speed, since a resumed run first goes
    # through the fragments that gave nothing, answered from the cache in milliseconds.
    _speed: UnitSpeed = field(init=False)

    def __post_init__(self) -> None:
        self.prompt = system_prompt(self.language)
        self.prompt_sha = prompt_sha256(self.language)
        self.schema = response_schema()
        self._speed = UnitSpeed(self.counters, count_samples=True)

    def _add(self, name: str, value: int = 1) -> None:
        self.counters[name] = int(self.counters.get(name, 0)) + value

    # The message of one window: the section path, the catalog names found there and in the
    # window, and the window's text as numbered sentences (the ids its claims and questions cite);
    # with the names it lists and the same message without them.
    def _messages(
        self, fragment: Fragment, text: ModelText, window: Window, part: int, parts: int
    ) -> tuple[str, list[str], str]:
        excerpt = text.text[window.start : window.end]
        names = self.linker.names_in(f"{fragment.heading}\n{excerpt}", self.language)
        numbered = numbered_text(text.text, window, split_sentences(text.text, window))
        return (
            user_message(fragment.heading, numbered, part, parts, names),
            names,
            user_message(fragment.heading, numbered, part, parts),
        )

    def _message(
        self, fragment: Fragment, text: ModelText, window: Window, part: int, parts: int
    ) -> str:
        return self._messages(fragment, text, window, part, parts)[0]

    def _key(self, fragment: Fragment, message: str) -> str:
        return input_sha256(fragment.text_sha256, message, self.prompt_sha, self.model.choice)

    def _prepare(self, fragment: Fragment) -> _Slot:
        text = model_text(fragment.text)
        windows = split_windows(text.text)
        built = [
            self._messages(fragment, text, window, part, len(windows))
            for part, window in enumerate(windows, start=1)
        ]
        messages = [message for message, _, _ in built]
        names = [shown for _, shown, _ in built]
        keys = [self._key(fragment, message) for message in messages]
        bare_keys = [self._key(fragment, bare) for _, _, bare in built]
        # One query for the answers of the windows and their copies without the names (plan X9).
        stored = self.repository.cached_outputs(
            [*keys, *bare_keys], self.prompt_sha, self.model.choice
        )
        cached = self._stored(fragment, messages, keys, stored)
        cached |= self._renamed(keys, bare_keys, names, cached, stored)
        results: list[Extraction | None] = []
        for key, window in zip(keys, windows, strict=True):
            if key not in cached:
                results.append(None)
                continue
            result, recovered = recover_evidence(
                extraction_from_output(cached[key]), text, fragment.text, window
            )
            self._add("claims_evidence_recovered", recovered)
            results.append(result)
        self._add("windows", len(windows))
        self._add("cache_hits", len(cached))
        return _Slot(
            fragment, text, windows, messages, keys, bare_keys, names, results, frozenset(cached)
        )

    # The stored answers of the windows, by key: those of the prompt, then those of the earlier ones
    # that still hold (REUSED_PROMPTS), except those that lost claims to the unasked relations.
    # `stored` holds the prompt's answers read for the fragment.
    def _stored(
        self,
        fragment: Fragment,
        messages: Sequence[str],
        keys: Sequence[str],
        stored: Mapping[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        choice = self.model.choice
        found = {key: stored[key] for key in keys if key in stored}
        for prompt_sha in reused_prompts(self.language):
            missing = {
                input_sha256(fragment.text_sha256, message, prompt_sha, choice): key
                for message, key in zip(messages, keys, strict=True)
                if key not in found
            }
            if not missing:
                break
            earlier = self.repository.cached_outputs(list(missing), prompt_sha, choice)
            kept = {
                missing[key]: output for key, output in earlier.items() if not lost_claims(output)
            }
            self._add("cache_reasked_capped", len(earlier) - len(kept))
            found |= kept
        return found

    # Plan X7: every answer of the prompt is kept a second time under the key of its message without
    # the catalog names, with the names it listed. A window the catalog changed is then answered
    # again, linked locally (_items), unless it now lists a name the answer was not given; the
    # answers cached before that copy existed get it here, when found.
    def _renamed(
        self,
        keys: Sequence[str],
        bare_keys: Sequence[str],
        names: Sequence[list[str]],
        cached: Mapping[str, dict[str, Any]],
        stored: Mapping[str, dict[str, Any]],
    ) -> dict[str, dict[str, Any]]:
        choice = self.model.choice
        found: dict[str, dict[str, Any]] = {}
        for key, bare_key, shown in zip(keys, bare_keys, names, strict=True):
            earlier = stored.get(bare_key)
            if key in cached:
                if earlier is None:
                    self.repository.store_output(
                        bare_key, self.prompt_sha, choice, {**cached[key], "names": shown}
                    )
                continue
            if earlier is None or not set(shown) <= set(earlier.get("names") or ()):
                continue
            output = {name: value for name, value in earlier.items() if name != "names"}
            self.repository.store_output(key, self.prompt_sha, choice, output)
            found[key] = output
        self._add("cache_hits_renamed", len(found))
        return found

    # Runs in a worker thread. An answer that is truncated or not the promised JSON, or a request the
    # server refuses (plan P12), is asked again on the two halves of the window; at the smallest
    # size the window is given up (and cached so).
    def _extract(self, slot: _Slot, window: Window, message: str, part: int) -> Extraction:
        try:
            answer: Answer | None = self.model.complete(self.prompt, message, self.schema)
        except RequestRejected as exc:
            logger.warning(
                "knowledge_window_rejected fragment=%s part=%s chars=%s error=%s",
                slot.fragment.text_sha256[:12],
                part,
                window.end - window.start,
                exc,
            )
            answer = None
        parsed = (
            None
            if answer is None or answer.truncated
            else parse_response(answer.content, slot.text, slot.fragment.text, window)
        )
        if parsed is not None:
            return parsed
        halves = halve(slot.text.text, window)
        if halves is None:
            return Extraction(failed=True)
        merged = merge(self._extract_halves(slot, halves, part))
        return replace(merged, splits=merged.splits + 1)

    # The two halves are asked at the same time when the server takes parallel requests.
    def _extract_halves(
        self, slot: _Slot, halves: tuple[Window, Window], part: int
    ) -> list[Extraction]:
        def ask(half: Window) -> Extraction:
            message = self._message(slot.fragment, slot.text, half, part, len(slot.windows))
            return self._extract(slot, half, message, part)

        if self.model.parallel < 2:
            return [ask(half) for half in halves]
        with ThreadPoolExecutor(len(halves)) as pool:
            return list(pool.map(ask, halves))

    # The fragment's items: every claim finished locally (cleanup, catalog keys, relevance) and kept
    # only when its subject and object are named in the sentences it cites (unsupported); a claim
    # repeating an earlier one of the same fragment joins it (merge_claim); questions once each. Both
    # keep their evidence, the raw spans of the cited sentences. The support check runs here, not in
    # parse_response, so a change of it or of the catalog needs no new model answer.
    def _items(self, slot: _Slot) -> list[NewItem]:
        claims, keys = self._claims(slot)
        items: list[NewItem] = []
        for claim, key in zip(claims, keys, strict=True):
            subject_key, object_key = claim["subject_key"], claim["object_key"]
            items.append(
                NewItem("claim", claim["statement"], subject_key or object_key, claim, key)
            )
            self._add(f"evidence_sentences_{min(len(claim['evidence']), 3)}")
            self._add("evidence_antecedent", int(bool(claim.get("antecedent"))))
            self._add(f"relevance_{claim['relevance']}")
            self._add(f"type_{claim['subject_type']}")
            if subject_key or object_key:
                self._add("claims_linked")
            self._add("claims_linked_tolerant", int(bool(claim.get("linked_tolerant"))))
            if claim.get("plant_part") or claim.get("preparation_form"):
                self._add("claims_part_or_form")
        seen_questions: set[str] = set()
        for key, result in zip(slot.keys, slot.results, strict=True):
            assert result is not None
            for asked in result.questions:
                question = str(asked["question"])
                if self.language == "ro":
                    question = strip_diacritics(question)
                folded = " ".join(question.casefold().split())
                if folded not in seen_questions:
                    seen_questions.add(folded)
                    items.append(
                        NewItem("question", question, None, {"evidence": asked["evidence"]}, key)
                    )
            for rejected in result.rejected:
                self._add(f"rejected_{rejected.get('reason', 'unknown')}")
            self._add("windows_failed", int(result.failed))
            self._add("windows_at_cap", result.capped)
        return items

    # The fragment's supported claims, repeats joined, with the cache key of each one's first answer.
    def _claims(self, slot: _Slot) -> tuple[list[dict[str, Any]], list[str]]:
        whole = Window(0, len(slot.text.text))
        sentences = [
            slot.text.raw_span(sentence.start, sentence.end)
            for sentence in split_sentences(slot.text.text, whole)
        ]
        claims: list[dict[str, Any]] = []
        keys: list[str] = []
        same: dict[tuple[str, ...], list[dict[str, Any]]] = {}
        heading, raw = slot.fragment.heading, slot.fragment.text
        for key, result in zip(slot.keys, slot.results, strict=True):
            assert result is not None
            for raw_claim in result.claims:
                claim = with_antecedents(
                    finish_claim(raw_claim, self.linker, self.language),
                    heading,
                    self.linker,
                    raw,
                    sentences,
                )
                reason = unsupported(claim, heading, self.linker)
                if reason is not None:
                    self._add(f"rejected_{reason}")
                    slot.unsupported.append({"kind": "claim", "reason": reason, **claim})
                    continue
                repeats = same.setdefault(claim_identity(claim), [])
                if any(merge_claim(kept, claim, raw) for kept in repeats):
                    self._add("claims_merged")
                    continue
                repeats.append(claim)
                claims.append(claim)
                keys.append(key)
        return claims, keys

    # `began` is when a fragment the cache answered alone was taken up: its time, write included,
    # enters the cached speed after its own save.
    def _finish(self, slot: _Slot, began: float | None = None) -> None:
        items = self._items(slot)
        self.units_done += 1
        self._speed.unit(slot.asked)
        self.counters["usage"] = dict(self.model.usage)
        self.repository.write_fragment(
            self.run_id,
            self.language,
            slot.fragment,
            items,
            self.units_done,
            self.counters,
        )
        if began is not None and not slot.asked:
            self._speed.cached(began)
        if self.review is not None:
            self.review.append(_review_entry(slot, items))

    def _collect(self, future: Future[Extraction], slot: _Slot, index: int) -> None:
        result = future.result()
        output = result.as_output()
        choice = self.model.choice
        self.repository.store_output(slot.keys[index], self.prompt_sha, choice, output)
        self.repository.store_output(
            slot.bare_keys[index],
            self.prompt_sha,
            choice,
            {**output, "names": slot.names[index]},
            replace=True,
        )
        self._add("windows_split", result.splits)
        slot.results[index] = replace(result, splits=0)
        if slot.complete:
            self._finish(slot)

    # The model's server starts with the first window the cache cannot answer, so a run that only
    # repeats cached fragments (a new index generation, a new consolidation) never starts it.
    def extract(self, fragments: Sequence[Fragment]) -> None:
        started = time.monotonic()
        reported = started
        pending: dict[Future[Extraction], tuple[_Slot, int]] = {}
        pool = ThreadPoolExecutor(self.model.parallel)
        server = ExitStack()

        def drain(block: bool) -> None:
            nonlocal reported
            done, _ = wait(list(pending), timeout=None if block else 0, return_when=FIRST_COMPLETED)
            for future in done:
                slot, index = pending.pop(future)
                self._collect(future, slot, index)
            if time.monotonic() - reported >= PROGRESS_SECONDS:
                reported = time.monotonic()
                self._log_progress()

        try:
            with server:
                for fragment in fragments:
                    if self._stop_requested():
                        break
                    # A fragment in another language (an English book in the Romanian corpus) is
                    # not sent: it counts as processed, with no items.
                    if not written_in(fragment.text, self.language):
                        skipped = time.monotonic()
                        self.units_done += 1
                        self._add("fragments_other_language")
                        self._speed.unit(False)
                        self.repository.write_fragment(
                            self.run_id,
                            self.language,
                            fragment,
                            [],
                            self.units_done,
                            self.counters,
                        )
                        self._speed.cached(skipped)
                        continue
                    began = time.monotonic()
                    slot = self._prepare(fragment)
                    for index, result in enumerate(slot.results):
                        if result is None:
                            if not self._speed.started:
                                server.enter_context(self.model.serving(self.stop))
                                self._speed.start()
                            future = pool.submit(
                                self._extract,
                                slot,
                                slot.windows[index],
                                slot.messages[index],
                                index + 1,
                            )
                            pending[future] = (slot, index)
                    if slot.complete:
                        self._finish(slot, began)
                    while len(pending) >= 2 * self.model.parallel and not self._stop_requested():
                        drain(block=True)
                    drain(block=False)
                # On a stop the windows not sent yet are dropped; the ones answered are cached.
                if self._stop_requested():
                    for future in [future for future in pending if future.cancel()]:
                        pending.pop(future)
                while pending:
                    drain(block=True)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        # The last samples come while the queue drains, with few requests in flight: the speed kept
        # for the next run is this process's average.
        speed = self._speed
        if speed.first_start is not None and speed.model_units >= SPEED_SAMPLE_UNITS:
            self.counters["seconds_per_unit"] = round(
                (time.monotonic() - speed.first_start) / speed.model_units, 3
            )
        self.counters["extraction_seconds"] = round(
            float(self.counters.get("extraction_seconds", 0)) + time.monotonic() - started, 1
        )
        self._log_progress()
        if self.stopping:
            raise BuildStopped()

    def _log_progress(self) -> None:
        # The same speed as the app's time left (no server start, no pauses, the cache's share).
        speed = self.counters.get("seconds_per_fragment", self.counters.get("seconds_per_unit"))
        remaining = self.units_total - self.units_done
        eta = (
            f"{remaining * float(speed) / 60:.0f} min"
            if isinstance(speed, (int, float))
            else "estimating"
        )
        logger.info(
            "knowledge_progress language=%s level=%s run=%s fragments=%s/%s requests=%s "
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


def _review_entry(slot: _Slot, items: list[NewItem]) -> dict[str, Any]:
    results = [result for result in slot.results if result is not None]
    return {
        "fragment": slot.fragment,
        "windows": len(slot.windows),
        "claims": [item for item in items if item.kind == "claim"],
        "questions": [item for item in items if item.kind == "question"],
        "rejected": [rejected for result in results for rejected in result.rejected]
        + slot.unsupported,
        "failed": sum(int(result.failed) for result in results),
    }


# Items of the run get the vectors of identical items of the active run of the level, the rest are
# embedded with the index model on vllm-embed (same space as chunks.embedding), page by page so a
# stop keeps them. After each page the run's counters hold the items with a vector, all items and
# the measured seconds per item, which the learning popup turns into the progress and the ETA of
# this phase. A dossier is embedded by its title and its summary's sentences, or, without a
# summary, by the first `max_chars` characters of its text (knowledge_dossier_body.embedding_text());
# `embedding_version` (EMBEDDING_TEXT_VERSION for the dossiers) keeps the vectors of a run that
# embedded another text from being reused.
def embed_items(
    repository: KnowledgeRepository,
    run_id: int,
    language: Language,
    snapshot: IndexSnapshot,
    counters: dict[str, Any],
    units_done: int,
    stop: StopSignal | None = None,
    level: Level = LEVEL,
    max_chars: int | None = None,
    embedding_version: int | None = None,
) -> None:
    started = time.monotonic()
    reused = repository.reuse_embeddings(
        run_id, language, level, snapshot.model_dimension, embedding_version
    )
    counters["embeddings_reused"] = int(counters.get("embeddings_reused", 0)) + reused
    counters["embedding_done"], counters["embedding_total"] = repository.embedding_counts(run_id)
    counters.pop("embedding_seconds_per_item", None)
    repository.progress(run_id, units_done, counters)
    page = repository.items_without_embedding(run_id, EMBED_PAGE)
    if not page:
        return
    profile = get_profile(snapshot.model_name)
    embedder = create_embedding_model(snapshot.model_name)
    with running_embedding_server():
        # Measured from the first request, so the server's start does not count.
        measured_from = time.monotonic()
        measured = 0
        while page:
            if stop is not None and stop.requested():
                raise BuildStopped()
            vectors = list(
                embedder.embed(
                    [profile.passage_text(embedding_text(body, max_chars)) for _, body in page]
                )
            )
            repository.store_embeddings(
                [(item_id, vector) for (item_id, _), vector in zip(page, vectors, strict=True)]
            )
            measured += len(page)
            counters["embedded"] = int(counters.get("embedded", 0)) + len(page)
            counters["embedding_done"] = int(counters["embedding_done"]) + len(page)
            counters["embedding_seconds_per_item"] = round(
                (time.monotonic() - measured_from) / measured, 5
            )
            repository.progress(run_id, units_done, counters)
            logger.info(
                "knowledge_embedding language=%s run=%s embedded=%s",
                language,
                run_id,
                counters["embedded"],
            )
            page = repository.items_without_embedding(run_id, EMBED_PAGE)
    counters["embedding_seconds"] = round(
        float(counters.get("embedding_seconds", 0)) + time.monotonic() - started, 1
    )


# The unlinked names of the run's claims on vllm-embed, with the index model and the passage
# template on both sides, so their cosine compares like with like; unit rows in `names` order. With
# a repository, the vectors an earlier run stored are read back and only the new names are embedded
# (plan X9); the server is not started when every name is known.
def embed_terms(
    names: Sequence[str],
    snapshot: IndexSnapshot,
    stop: StopSignal | None = None,
    progress: Callable[[int, int], None] | None = None,
    page_size: int = EMBED_PAGE,
    repository: KnowledgeRepository | None = None,
) -> np.ndarray:
    if not names:
        return np.zeros((0, snapshot.model_dimension), dtype=np.float32)
    profile = get_profile(snapshot.model_name)
    texts = [profile.passage_text(name) for name in names]
    known: dict[str, np.ndarray] = {}
    if repository is not None:
        known = {
            text: vector
            for text, vector in repository.term_vectors(snapshot.model_name, texts).items()
            if vector.shape == (snapshot.model_dimension,)
        }
    missing = list(dict.fromkeys(text for text in texts if text not in known))
    if missing:
        embedder = create_embedding_model(snapshot.model_name)
        with running_embedding_server():
            for start in range(0, len(missing), page_size):
                if stop is not None and stop.requested():
                    raise BuildStopped()
                page = missing[start : start + page_size]
                found = [np.asarray(vector, dtype=np.float32) for vector in embedder.embed(page)]
                known.update(zip(page, found, strict=True))
                if repository is not None:
                    repository.store_term_vectors(
                        snapshot.model_name, list(zip(page, found, strict=True))
                    )
                if progress is not None:
                    progress(len(names) - len(missing) + start + len(page), len(names))
    return np.asarray([known[text] for text in texts], dtype=np.float32)


@dataclass(frozen=True)
class RunTerms:
    """The run's normal claims and the canonical name of every unlinked one, merged by root and by
    vector: the part of the consolidation that needs vllm-embed."""

    claims: list[Claim]
    canonical: dict[str, str]
    # The microbe catalog's canonical name of every name and alias by root, and the catalog's hash
    # (plan 2026-12-18); empty and None for a language without node kinds.
    microbes: Mapping[str, str] = field(default_factory=dict)
    microbe_catalog: str | None = None


def run_terms(
    repository: KnowledgeRepository,
    run_id: int,
    language: Language,
    snapshot: IndexSnapshot,
    stop: StopSignal | None = None,
) -> RunTerms:
    claims = repository.normal_claims(run_id)
    claims += constituent_subjects(claims, repository.normal_claims(run_id, "low"))
    counts = term_counts(claims)
    names = sorted(counts)
    vectors = embed_terms(names, snapshot, stop, repository=repository)
    # The microbe catalog's names join the reviewed synonyms, which win on a shared root, and take no
    # other name by vector (sealed: a genus never joins a species). Only a language with node kinds
    # reads the catalog, since its kind is `microbe`, which other languages cannot type.
    listed = knowledge_node_kinds.kind_list(language, root_key)
    if listed is None:
        return RunTerms(
            claims, merge_reviewed_terms(names, counts, vectors, term_synonyms(language))
        )
    entries = repository.microbe_entries()
    # A name the reviewed list types (a probiotic is `other`) stays as the list says, so the catalog
    # leaves it alone: its strains still merge with it by vector.
    microbes = {
        root: name
        for root, name in microbe_names(entries).items()
        if root_key(name) not in listed.kinds
    }
    return RunTerms(
        claims,
        merge_reviewed_terms(
            names,
            counts,
            vectors,
            {**microbes, **term_synonyms(language)},
            frozenset(microbes.values()),
        ),
        microbes,
        catalog_hash(entries),
    )


@dataclass
class ClosedQuestions:
    """The short closed questions of the consolidation (a name's kind, an edge's direction, a
    symptom or a complication), each answer kept in knowledge_cache. The model's server starts at
    the first question the cache does not answer and stays up until `server` is closed."""

    repository: KnowledgeRepository
    model: KnowledgeModel
    server: ExitStack
    stop: StopSignal | None = None
    asked: int = 0
    cached: int = 0

    def answers(
        self,
        system: str,
        schema: dict[str, Any],
        prompt_sha: str,
        messages: Mapping[str, str],
        max_tokens: int,
    ) -> dict[str, str]:
        """The answer's text of every message, by its cache key."""
        choice = self.model.choice
        found = {
            key: str(output.get("answer") or "")
            for key, output in self.repository.cached_outputs(
                list(messages), prompt_sha, choice
            ).items()
        }
        self.cached += len(found)
        missing = [key for key in messages if key not in found]
        if not missing:
            return found
        if self.asked == 0:
            self.server.enter_context(self.model.serving(self.stop))
        self.asked += len(missing)

        def ask(key: str) -> str:
            return self.model.complete(system, messages[key], schema, max_tokens).content

        with ThreadPoolExecutor(self.model.parallel) as pool:
            # A page at a time, so a stop waits for few requests and keeps the answers before it.
            for start in range(0, len(missing), QUESTIONS_PAGE):
                if self.stop is not None and self.stop.requested():
                    raise BuildStopped()
                page = missing[start : start + QUESTIONS_PAGE]
                for key, answer in zip(page, pool.map(ask, page), strict=True):
                    self.repository.store_output(key, prompt_sha, choice, {"answer": answer})
                    found[key] = answer
                logger.info("knowledge_questions asked=%s of %s", start + len(page), len(missing))
        return found


# The kinds of the names that decide an edge (plan 2026-12-14, 4.1): the reviewed list and the safe
# rules first, then the model, once per name. Nothing without a reviewed list (English).
def typed_names(
    claims: Sequence[Claim],
    terms: RunTerms,
    vocabulary: frozenset[str] | None,
    catalog: Mapping[str, str],
    listed: knowledge_node_kinds.KindList,
    language: Language,
    questions: ClosedQuestions,
) -> knowledge_node_kinds.Typing:
    uses = named_uses(claims, terms.canonical)
    roles = node_kinds(claims, terms.canonical, vocabulary)
    microbes = frozenset(root_key(name) for name in terms.microbes.values())
    found = knowledge_node_kinds.type_names(uses, roles, catalog, listed, root_key, {}, microbes)
    if not found.open:
        return found
    keys = {name: knowledge_node_kinds.name_sha256(name) for name in found.open}
    raw = questions.answers(
        knowledge_node_kinds.system_prompt(language),
        knowledge_node_kinds.answer_schema(),
        knowledge_node_kinds.prompt_sha256(language),
        {
            keys[name]: knowledge_node_kinds.user_message(name, uses[shown])
            for name, shown in found.open.items()
        },
        knowledge_node_kinds.MAX_OUTPUT_TOKENS,
    )
    answers = {name: knowledge_node_kinds.parse_answer(raw[key]) for name, key in keys.items()}
    return knowledge_node_kinds.type_names(
        uses, roles, catalog, listed, root_key, answers, microbes
    )


# The edges of the facts (plan 2026-12-14, 4.2): built once to find what the words do not settle,
# then again with the model's answers (None: a language whose names are not typed asks nothing).
def run_edges(
    facts: Sequence[Fact],
    directed: Mapping[str, knowledge_node_kinds.DirectedName],
    general: Mapping[str, str] | None,
    language: Language,
    questions: ClosedQuestions | None,
) -> knowledge_edges.EdgeBuild:
    built = knowledge_edges.build_edges(facts, directed, {}, general)
    if questions is None:
        return built
    answers: dict[str, str] = {}
    for kind in knowledge_edges.QUESTION_KINDS:
        messages = {item.key: item.message for item in built.questions if item.kind == kind}
        if not messages:
            continue
        raw = questions.answers(
            knowledge_edges.question_prompt(kind, language),
            knowledge_edges.question_schema(kind),
            knowledge_edges.question_sha256(kind, language),
            messages,
            knowledge_edges.MAX_OUTPUT_TOKENS,
        )
        answers |= {key: knowledge_edges.parse_answer(kind, text) for key, text in raw.items()}
    return knowledge_edges.build_edges(facts, directed, answers, general) if answers else built


# The facts' consolidation (plan 5.4 step 5, 5.4c): the run's normal claims become facts and
# kg_edges, the unlinked names merged by embedding (`terms`) and typed; the facts of the published run whose
# fragments all left the index stay without sources. Replaces any earlier consolidation of the run,
# so a stopped consolidation simply runs again on the next start. It may start the model's server:
# vllm-embed must have left the GPU.
def consolidate_run(
    repository: KnowledgeRepository,
    run_id: int,
    language: Language,
    snapshot: IndexSnapshot,
    linker: CatalogLinker,
    counters: dict[str, Any],
    units_done: int,
    carry: bool,
    terms: RunTerms,
    model: KnowledgeModel,
    stop: StopSignal | None = None,
) -> None:
    started = time.monotonic()

    def display(key: str) -> str:
        return linker.display_name(key, language)

    vocabulary = property_vocabulary(language)
    listed = knowledge_node_kinds.kind_list(language, root_key)
    claims: Sequence[Claim] = terms.claims
    catalog: dict[str, str] = {}
    if listed is not None:
        claims = linked_forms(
            claims, terms.canonical, linker.terms, listed.not_catalog, term_catalog(language)
        )
        catalog = catalog_roots(linker.terms, listed.not_catalog)
    claims = [with_stated_cause(claim, display, linker.categories) for claim in claims]
    typed = knowledge_node_kinds.Typing()
    with ExitStack() as server:
        questions = ClosedQuestions(repository, model, server, stop)
        if listed is not None:
            typed = typed_names(claims, terms, vocabulary, catalog, listed, language, questions)
        facts = consolidate(
            claims, terms.canonical, display, linker.categories, vocabulary, typed.kinds
        )
        built = run_edges(
            facts,
            typed.directed,
            {root: key for root, key in catalog.items() if key.startswith("condition:")}
            if listed is not None
            else None,
            language,
            questions if listed is not None else None,
        )
    facts, edges = built.facts, built.edges
    carried = []
    active = repository.active_run(language, LEVEL) if carry else None
    if active is not None and active.run_id != run_id:
        current = {fragment.text_sha256 for fragment in snapshot.fragments}
        carried = carried_facts(
            repository.run_facts(active.run_id), {fact.key for fact in facts}, current
        )
    if stop is not None and stop.requested():
        raise BuildStopped()
    repository.write_facts(run_id, language, facts, edges, carried)
    counters.update(
        consolidation_version=consolidation_version(language, terms.microbe_catalog),
        microbe_catalog=terms.microbe_catalog,
        microbe_names=len(set(terms.canonical.values()) & set(terms.microbes.values())),
        terms=len(terms.canonical),
        term_groups=len(set(terms.canonical.values())),
        node_kinds=dict(Counter(typed.kinds.values())),
        questions_asked=questions.asked,
        questions_cached=questions.cached,
        facts=len(facts) + len(carried),
        facts_conflict=sum(1 for fact in facts if fact.attributes["conflict"]),
        facts_without_sources=len(carried),
        edges=len(edges),
        edges_by_relation=dict(Counter(edge.relation for edge in edges)),
        edges_term=sum(
            1 for edge in edges if is_unlinked(edge.src_key) or is_unlinked(edge.dst_key)
        ),
        property_vocabulary=None if vocabulary is None else len(vocabulary),
        # The graph cleanup (plan 3.3): the facts that make no edge, by reason, the denied claims
        # and the products' other names dropped as a condition's or a state's name.
        **{
            f"edges_rejected_{reason}": sum(
                1 for fact in facts if fact.attributes.get("edge_rejected") == reason
            )
            for reason in (
                "signature",
                "negation",
                "empty_term",
                "property_vocabulary",
                knowledge_edges.RELATION_REMOVED,
                knowledge_edges.PERSON_REJECTED,
            )
        },
        claims_negated=sum(int(fact.attributes.get("negated_count", 0)) for fact in facts),
        claims_constituent_subject=sum(
            claim.attributes.get("constituent_subject") is True for claim in terms.claims
        ),
        claims_cause_turned=sum(
            int(fact.attributes.get("cause_turned_count", 0)) for fact in facts
        ),
        catalog_aliases_dropped=list(linker.dropped),
        consolidation_seconds=round(
            float(counters.get("consolidation_seconds", 0)) + time.monotonic() - started, 1
        ),
    )
    repository.progress(run_id, units_done, counters)
    logger.info(
        "knowledge_consolidated language=%s run=%s facts=%s conflicts=%s edges=%s carried=%s",
        language,
        run_id,
        counters["facts"],
        counters["facts_conflict"],
        counters["edges"],
        len(carried),
    )


def sample_fragments(fragments: Sequence[Fragment], size: int) -> list[Fragment]:
    pool = [
        fragment
        for fragment in fragments
        if SAMPLE_MIN_CHARS <= len(fragment.text) <= SAMPLE_MAX_CHARS
    ]
    random.Random(SAMPLE_SEED).shuffle(pool)
    return pool[:size]


def _lines(location: Any) -> str:
    return f"{location.source_relative_path}:{location.line_start}-{location.line_end}"


# The review file of a sample run (git-ignored aiWork/): every fragment with its claims, questions
# and rejected items, each with the sentences it cites, and the fragment text.
def write_review(
    language: Language, run_id: int, counters: dict[str, Any], entries: list[dict[str, Any]]
) -> Path:
    REVIEW_DIR.mkdir(parents=True, exist_ok=True)
    path = REVIEW_DIR / f"{language}-run{run_id}.md"
    lines = [
        f"# Facts sample, {language}, run {run_id}",
        "",
        "```json",
        json.dumps(counters, ensure_ascii=False, indent=1, sort_keys=True),
        "```",
        "",
    ]
    for number, entry in enumerate(entries, start=1):
        fragment: Fragment = entry["fragment"]
        lines += [
            f"## {number}. {_lines(fragment.locations[0])}",
            "",
            f"Section: {fragment.heading or '-'} · {len(fragment.text)} chars · "
            f"{entry['windows']} window(s) · occurrences: "
            + ", ".join(_lines(location) for location in fragment.locations)
            + (f" · **failed windows: {entry['failed']}**" if entry["failed"] else ""),
            "",
            f"### Claims ({len(entry['claims'])})",
            "",
        ]
        for item in entry["claims"]:
            claim = item.attributes
            keys = " · ".join(
                key for key in (claim.get("subject_key"), claim.get("object_key")) if key
            )
            qualifiers = ", ".join(
                f"{name.replace('_', ' ')} {claim[name]}"
                for name in ("plant_part", "preparation_form", "dose", "duration", "population")
                if claim.get(name)
            )
            lines.append(
                f"- {'' if claim.get('relevance') == 'normal' else '(low) '}"
                f"**{claim['subject']}** _{claim.get('subject_type', '')}_ "
                f"`{claim['relation']}` **{claim['object']}**"
                + (f" ({qualifiers})" if qualifiers else "")
                + (f" [{keys}]" if keys else "")
                + f" — {item.body}"
            )
            lines.append(
                f"  - evidence {claim['evidence']}: "
                + json.dumps(claim["quote"], ensure_ascii=False)
            )
        lines += ["", f"### Questions ({len(entry['questions'])})", ""]
        for item in entry["questions"]:
            spans = item.attributes["evidence"]
            cited = "\n".join(fragment.text[start:end] for start, end in spans)
            lines.append(f"- {item.body}")
            lines.append(f"  - evidence {spans}: " + json.dumps(cited, ensure_ascii=False))
        lines += ["", f"### Rejected ({len(entry['rejected'])})", ""]
        for rejected in entry["rejected"]:
            text = rejected.get("statement") or rejected.get("question", "")
            cited = rejected.get("quote") or rejected.get("evidence")
            lines.append(
                f"- {rejected.get('kind', 'claim')} {rejected.get('reason')}: {text}"
                + (
                    f" ({rejected.get('subject', '')} / {rejected.get('object', '')})"
                    if rejected.get("kind", "claim") == "claim"
                    else ""
                )
                + " — cites "
                + json.dumps(cited, ensure_ascii=False)
            )
        lines += [
            "",
            "<details><summary>Fragment text</summary>",
            "",
            "```text",
            fragment.text.replace("```", "'''"),
            "```",
            "",
            "</details>",
            "",
        ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def removal_refusal(language: str, changes: IndexChanges) -> str:
    return (
        f"KNOWLEDGE_REMOVAL_CONFIRMATION_REQUIRED: {changes.removed} of the {changes.processed} "
        f"fragments ({changes.removed_percent}%) of the published {language} facts left the "
        "index; if the reindex is complete and intended, confirm the removal in the learning "
        "window (or pass --confirm-removal)"
    )


def build_facts(
    repository: KnowledgeRepository,
    settings: Settings,
    language: Language,
    sample: int | None,
    stop: StopSignal | None = None,
    confirm_removal: bool = False,
    size: int | None = None,
) -> dict[str, Any]:
    choice = settings.knowledge_facts_model
    prompt_sha = prompt_sha256(language)
    snapshot = repository.index_snapshot(language)
    herbs, conditions = repository.catalog_entries()
    linker = CatalogLinker.build(herbs, conditions)
    fragments: Sequence[Fragment] = snapshot.fragments
    # A size of at least every fragment is a run on all of them.
    if size is not None and size >= len(fragments):
        size = None
    run = None
    if sample is not None:
        repository.delete_sample_runs(language, LEVEL)
        fragments = sample_fragments(fragments, sample)
    else:
        # A run on part of the data (--size) takes the samples' fragments, so a bigger size holds
        # the smaller one's and finds its answers in the cache; it publishes like a full run, and
        # the facts of the fragments left out are not carried (they are still in the index).
        if size is not None:
            fragments = sample_fragments(fragments, size)
        run = repository.resumable_run(language, LEVEL, choice, prompt_sha, size)
        active = repository.active_run(language, LEVEL)
        # A new run would repeat the published one (a start after a pause in the next language).
        if (
            run is None
            and active
            and up_to_date(
                active,
                choice,
                prompt_sha,
                snapshot.index_generation,
                {
                    language: consolidation_version(
                        language, catalog_hash(repository.microbe_entries())
                    )
                },
                size,
            )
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
        # The run that replaces the published one withdraws the sources of the fragments that
        # left the index; past a fifth of them only on the admin's word, which the run keeps for
        # its resumes on the same index.
        if active is not None:
            changes = repository.index_changes(active.run_id, language)
            confirmed = confirm_removal or (
                run is not None
                and run.counters.get("removal_confirmed") == snapshot.index_generation
            )
            if changes.needs_confirmation and not confirmed:
                if sample is None:
                    repository.notify(
                        "removal_confirmation",
                        {
                            "language": language,
                            "removed": changes.removed,
                            "processed": changes.processed,
                            "percent": changes.removed_percent,
                        },
                        f"removal:{language}:{snapshot.index_generation}",
                    )
                raise RuntimeError(removal_refusal(language, changes))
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
    counters.update(
        index_generation=snapshot.index_generation,
        embedding_model=snapshot.model_name,
        phase="extracting",
    )
    if sample is None:
        counters["dataset_total"] = len(snapshot.fragments)
    if confirm_removal:
        counters["removal_confirmed"] = snapshot.index_generation
    current = {fragment.text_sha256 for fragment in fragments}
    removed = repository.processed_fragments(run_id) - current
    if removed:
        repository.delete_fragment_items(run_id, removed)
    done = repository.processed_fragments(run_id)
    todo = [fragment for fragment in fragments if fragment.text_sha256 not in done]
    repository.start_run(run_id, len(fragments), len(fragments) - len(todo))
    logger.info(
        "knowledge_start language=%s level=%s run=%s model=%s fragments=%s todo=%s",
        language,
        LEVEL,
        run_id,
        choice,
        len(fragments),
        len(todo),
    )
    model = KnowledgeModel(settings, choice)
    build = FactsBuild(
        repository,
        model,
        language,
        run_id,
        linker,
        counters,
        len(fragments) - len(todo),
        len(fragments),
        [] if sample is not None else None,
        stop,
    )
    try:
        build.extract(todo)
        counters["phase"] = "embedding"
        repository.progress(run_id, build.units_done, counters)
        # One vllm-embed start for the items' vectors and the consolidation's terms.
        with running_embedding_server():
            embed_items(repository, run_id, language, snapshot, counters, build.units_done, stop)
            counters["phase"] = "consolidating"
            repository.progress(run_id, build.units_done, counters)
            terms = run_terms(repository, run_id, language, snapshot, stop)
        consolidate_run(
            repository,
            run_id,
            language,
            snapshot,
            linker,
            counters,
            build.units_done,
            carry=sample is None,
            terms=terms,
            model=model,
            stop=stop,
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
    if build.review is not None:
        summary["review_file"] = str(write_review(language, run_id, counters, build.review))
    return summary


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a level of the learning.")
    parser.add_argument(
        "--level",
        # The pool's warnings job is `--level safety --caution`, never a level of its own here.
        choices=(*LEVEL_ORDER, FORMULA_LEVEL),
        required=True,
    )
    parser.add_argument(
        "--language",
        choices=(*LANGUAGES, "all"),
        default="all",
        help="all = the knowledge languages: ro, plus en with KNOWLEDGE_ENGLISH_ENABLED",
    )
    parser.add_argument(
        "--sample",
        type=int,
        metavar="N",
        help="process N fragments (facts), N dossiers (dossiers), N themes (themes) or N "
        "candidates (links) into an unpublished run and write a review file; N queries of the "
        "formula's evaluation, which writes nothing",
    )
    parser.add_argument(
        "--size",
        type=int,
        metavar="N",
        help="build and publish the level from part of its data: N fragments (facts), N dossiers "
        "(dossiers), N themes (themes), N candidates (links), N products (substances), N "
        "substances (microbes) or N labelled queries (the formula); "
        "the samples' choice, so a bigger N holds a smaller one's units",
    )
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="the rankings and the safety lists only: inventory the cache and say what would be "
        "asked, no model",
    )
    parser.add_argument(
        "--caution",
        action="store_true",
        help="the safety lists only: recompute and publish the product warnings instead (no model)",
    )
    parser.add_argument(
        "--ranking",
        choices=("kge", "adamic_adar"),
        default="kge",
        help="the links only: what ranks the new hypotheses of `all`: the KGE (trained on the GPU) "
        "or Adamic-Adar (nothing is trained)",
    )
    parser.add_argument(
        "--studies",
        action="store_true",
        help="the links and the dreams only: check the scientific studies of the hypotheses "
        "(PubMed, Europe PMC, ClinicalTrials.gov)",
    )
    parser.add_argument(
        "--confirm-removal",
        action="store_true",
        help="withdraw the sources even when over a fifth of the published fragments left the index",
    )
    parser.add_argument(
        "--stop-file",
        type=Path,
        help="stop gracefully (resumable) once this file appears; the app's host agent writes it",
    )
    return parser.parse_args(argv)


# The admin's messages (plan 8.3) for a finished language build: the run's summary, the links' new
# safety conflicts and their unusual rejection rate. A probe (--sample) writes none.
def notify_finished(repository: KnowledgeRepository, summary: Mapping[str, Any]) -> None:
    if not summary.get("published"):
        return
    level, language, run_id = summary["level"], str(summary["language"]), summary["run_id"]
    items = summary.get("items")
    repository.notify(
        "learning_finished",
        {
            "level": level,
            "language": language,
            "items": sum(items.values()) if isinstance(items, dict) else 0,
        },
        f"finished:{run_id}",
    )
    if level != LINKS_LEVEL:
        return
    # The links write no safety conflicts since N8 (plan 2026-12-15): no `safety_conflicts_new`.
    rejected = int(summary.get("candidates_rejected", 0))
    total = rejected + sum(
        int(count) for name, count in summary.items() if name.startswith("written_")
    )
    if total >= REJECTION_MIN_CANDIDATES and rejected > REJECTION_SHARE_ALERT * total:
        repository.notify(
            "rejection_rate_high",
            {
                "language": language,
                "rejected": rejected,
                "total": total,
                "percent": round(100 * rejected / total),
            },
            f"rejection:{run_id}",
        )


# The failure of a level, with its whole stack trace, in the failed run for the admin's error window
# (plan 2026-11-30, 5.2). The index, the rankings and the safety lists are one pass for every
# language, the others one run per language; a failure that cannot be written is only logged.
def record_failure(
    repository: KnowledgeRepository,
    level: Level | Literal["formula"],
    language: str,
    error: BaseException,
) -> None:
    from backend.core.error_report import error_report

    try:
        report = error_report(error, level=level, language=language)
        if level == FORMULA_LEVEL:
            repository.record_formula_error(report)
        else:
            index_level = level in (INDEX_LEVEL, POSITIVE_LEVEL, SAFETY_LEVEL)
            repository.record_error(level, None if index_level else language, report)
    except Exception:
        logger.warning("knowledge_error_not_recorded level=%s", level, exc_info=True)


# The admin's message for a build that did not finish: stopped by the admin (a pause for a local
# report is no news), the grouping's gates failed (the level stays unpublished) or any other
# failure, with its error code. The removal confirmation was written where it was found.
def notify_interrupted(
    repository: KnowledgeRepository,
    level: Level | Literal["formula"],
    language: str,
    error: BaseException | None,
    stop: StopSignal,
) -> None:
    if error is None:
        if stop.is_pause() or stop.is_yield() or level == FORMULA_LEVEL:
            return
        done, total = repository.run_progress(language, level)
        repository.notify(
            "learning_stopped", {"level": level, "language": language, "done": done, "total": total}
        )
        return
    code, _, detail = str(error).partition(":")
    if code == "KNOWLEDGE_REMOVAL_CONFIRMATION_REQUIRED":
        return
    if code == "KNOWLEDGE_THEME_GATES_FAILED":
        repository.notify(
            "level_not_published",
            # The gates' names, between the parentheses of the error.
            {
                "level": level,
                "language": language,
                "reason": detail[detail.find("(") + 1 :].rstrip(") "),
            },
        )
        return
    if isinstance(error, ApplicationError):
        code, detail = error.code, error.message
    repository.notify(
        "learning_failed",
        {"level": level, "language": language, "error": code if detail else type(error).__name__},
    )


# The cache and inventory analysis of the rankings (per language) or the safety lists, without a
# model or a run.
def analyze_index_level(settings: Settings, level: Level, languages: Sequence[Language]) -> None:
    from scripts.knowledge_rankings_build import host_settings

    settings = host_settings(settings)
    if level == POSITIVE_LEVEL:
        from scripts.positive_herb_ranking import run_positive_ranking

        for language in languages:
            with language_scope(language):
                run_positive_ranking(settings, analyze=True)
    else:
        from scripts.herb_safety_index import run_safety_index

        run_safety_index(settings, analyze=True)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parse_args(argv)
    if arguments.sample is not None and arguments.sample < 1:
        print("KNOWLEDGE_INVALID_SAMPLE: --sample must be at least 1", file=sys.stderr)
        return 2
    if arguments.size is not None and arguments.size < 1:
        print("KNOWLEDGE_INVALID_SIZE: --size must be at least 1", file=sys.stderr)
        return 2
    if arguments.size is not None and arguments.sample is not None:
        print("KNOWLEDGE_INVALID_SIZE: --size and --sample exclude each other", file=sys.stderr)
        return 2
    if (
        arguments.level
        in (INDEX_LEVEL, POSITIVE_LEVEL, SAFETY_LEVEL, SUBSTANCES_LEVEL, MICROBES_LEVEL)
        and arguments.sample
    ):
        print(
            "KNOWLEDGE_INVALID_SIZE: the index, the rankings, the safety lists, the substances "
            "and the microbes take no --sample",
            file=sys.stderr,
        )
        return 2
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # One line per model or embedding request would bury the progress lines (~60,000 per language).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = Settings.from_env(dotenv=True)
    configure_settings(settings)
    # The rankings and the safety lists are the index's own, whatever the knowledge languages are:
    # the safety lists in both index languages, the rankings in Romanian alone. The substances and
    # the microbes have one control row, Romanian like the rankings'; their data has no language.
    enabled = (
        (RANKING_LANGUAGE,)
        if arguments.level in (POSITIVE_LEVEL, SUBSTANCES_LEVEL, MICROBES_LEVEL)
        else LANGUAGES
        if arguments.level == SAFETY_LEVEL
        else knowledge_languages(settings)
    )
    if arguments.level == POSITIVE_LEVEL and arguments.language not in ("all", RANKING_LANGUAGE):
        print(
            "KNOWLEDGE_LANGUAGE_DISABLED: the rankings are built in Romanian; English reads them",
            file=sys.stderr,
        )
        return 2
    if arguments.language != "all" and arguments.language not in enabled:
        print(
            f"KNOWLEDGE_LANGUAGE_DISABLED: the knowledge is built for {', '.join(enabled)} only; "
            "set KNOWLEDGE_ENGLISH_ENABLED=true to build English",
            file=sys.stderr,
        )
        return 2
    languages: tuple[Language, ...] = (
        enabled if arguments.language == "all" else (arguments.language,)
    )
    stop = StopSignal(arguments.stop_file or Path(tempfile.gettempdir()) / STOP_FILE_NAME)
    repository = KnowledgeRepository(settings.database_url)
    language: Language = languages[0]
    try:
        if not repository.try_lock():
            print("KNOWLEDGE_BUILD_RUNNING: another knowledge build is running", file=sys.stderr)
            return 1
        # An index publication that did not finish: only the index (which goes on from where it
        # stopped) and the formula's evaluation (it reads no index) may start.
        if arguments.level not in (INDEX_LEVEL, FORMULA_LEVEL) and (
            repository.index_publication_incomplete()
        ):
            print(
                "INDEX_PUBLICATION_INCOMPLETE: the index publication did not finish; "
                "build the index first",
                file=sys.stderr,
            )
            return 1
        if arguments.analyze:
            if arguments.level not in (POSITIVE_LEVEL, SAFETY_LEVEL):
                print(
                    "KNOWLEDGE_INVALID_OPTION: --analyze is for the rankings and the safety lists",
                    file=sys.stderr,
                )
                return 2
            analyze_index_level(settings, arguments.level, languages)
            return 0
        if arguments.level == SAFETY_LEVEL:
            from scripts.knowledge_safety_build import build_safety, build_warnings

            if arguments.caution:
                summary = build_warnings(settings)
            else:
                summary = build_safety(repository, settings, stop, arguments.size)
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True, default=str), flush=True)
            if not arguments.caution:
                notify_finished(repository, summary)
            return 0
        if arguments.caution:
            print(
                "KNOWLEDGE_INVALID_OPTION: --caution is for the safety level only", file=sys.stderr
            )
            return 2
        if arguments.ranking != "kge" and arguments.level != LINKS_LEVEL:
            print(
                "KNOWLEDGE_INVALID_OPTION: --ranking is for the links level only", file=sys.stderr
            )
            return 2
        if arguments.studies and arguments.level not in (LINKS_LEVEL, DREAMS_LEVEL):
            print(
                "KNOWLEDGE_INVALID_OPTION: --studies is for the links and the dreams only",
                file=sys.stderr,
            )
            return 2
        if arguments.level == INDEX_LEVEL:
            from scripts.knowledge_index_build import build_index

            summary = build_index(repository, settings, stop, arguments.size)
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)
            notify_finished(repository, summary)
            return 0
        if arguments.level == SUBSTANCES_LEVEL:
            from scripts.knowledge_substances_build import build_substances

            summary = build_substances(repository, settings, stop, arguments.size)
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)
            notify_finished(repository, summary)
            return 0
        if arguments.level == MICROBES_LEVEL:
            from scripts.knowledge_microbes_build import build_microbes

            summary = build_microbes(repository, settings, stop, arguments.size)
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)
            notify_finished(repository, summary)
            return 0
        if arguments.level == FORMULA_LEVEL:
            from scripts.knowledge_formula import build_formula

            print(
                json.dumps(
                    build_formula(settings, stop, arguments.sample, arguments.size),
                    ensure_ascii=False,
                    sort_keys=True,
                ),
                flush=True,
            )
            return 0
        for language in languages:
            with language_scope(language):
                if arguments.level == POSITIVE_LEVEL:
                    from scripts.knowledge_rankings_build import build_rankings

                    summary = build_rankings(repository, settings, language, stop, arguments.size)
                elif arguments.level == DOSSIERS_LEVEL:
                    from scripts.knowledge_dossiers_build import build_dossiers

                    summary = build_dossiers(
                        repository, settings, language, arguments.sample, stop, arguments.size
                    )
                elif arguments.level == THEMES_LEVEL:
                    from scripts.knowledge_themes_build import build_themes

                    summary = build_themes(
                        repository, settings, language, arguments.sample, stop, arguments.size
                    )
                elif arguments.level == LINKS_LEVEL:
                    from scripts.knowledge_links_build import build_links

                    summary = build_links(
                        repository,
                        settings,
                        language,
                        arguments.sample,
                        stop,
                        arguments.size,
                        arguments.ranking,
                        arguments.studies,
                    )
                elif arguments.level == DREAMS_LEVEL:
                    from scripts.knowledge_dreams_build import build_dreams

                    summary = build_dreams(
                        repository,
                        settings,
                        language,
                        arguments.sample,
                        stop,
                        arguments.size,
                        arguments.studies,
                    )
                else:
                    # FACTS_LEVEL: --level accepts nothing else here.
                    summary = build_facts(
                        repository,
                        settings,
                        language,
                        arguments.sample,
                        stop,
                        arguments.confirm_removal,
                        arguments.size,
                    )
            print(json.dumps(summary, ensure_ascii=False, sort_keys=True), flush=True)
            if arguments.sample is None:
                notify_finished(repository, summary)
    except (KeyboardInterrupt, BuildStopped):
        print("Stopped; the next start continues the run.", file=sys.stderr)
        if arguments.sample is None:
            notify_interrupted(repository, arguments.level, language, None, stop)
        return STOPPED_EXIT
    except IndexUnavailable as exc:
        print(f"{exc.code}: the index is being rebuilt or needs a resync", file=sys.stderr)
        # The admin sees it like any other failure (plan 2026-12-15, P4).
        if arguments.sample is None:
            notify_interrupted(repository, arguments.level, language, exc, stop)
            record_failure(repository, arguments.level, language, exc)
        return 1
    except Exception as exc:
        if arguments.sample is None:
            notify_interrupted(repository, arguments.level, language, exc, stop)
            record_failure(repository, arguments.level, language, exc)
        raise
    finally:
        repository.close()
    return 0


if __name__ == "__main__":
    # Run with `python -m scripts.build_knowledge`, this module is `__main__`; the level modules
    # import `scripts.build_knowledge`, which would load it a second time with its own BuildStopped,
    # so a stop raised there would miss main's handler and read as a failure. One module, one class.
    sys.modules.setdefault("scripts.build_knowledge", sys.modules[__name__])
    raise SystemExit(main())
