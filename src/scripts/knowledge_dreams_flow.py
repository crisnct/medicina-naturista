"""The loop of the dreams (Flow): seeds drawn in batches, dreamed and structured in parallel slots,
the tribunal, the dedup against the population, the placement and evolution matches, the bandit and
the epochs' rotation. Built and run by scripts.knowledge_dreams_build.build_dreams, whose inputs,
epochs and helpers it uses."""

from __future__ import annotations

import json
import logging
import random
import time
from collections import Counter, deque
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np

from backend.ai import knowledge_dream_population as population
from backend.ai import knowledge_dream_tribunal as tribunal
from backend.ai import knowledge_dreams as dreams
from backend.ai.knowledge_repository import KnowledgeRepository, NewItem
from backend.ai.knowledge_text import sha256_text
from backend.core.language import Language
from scripts.knowledge_dreams_build import (
    DREAM_PARALLEL,
    EMPTY,
    MAX_DREAM_CHARS,
    STOP_POLL_SECONDS,
    DreamClient,
    Epoch,
    Inputs,
    LoopState,
    add_seconds,
    close_epoch,
    evidence_windows,
    member_patch,
    notify_saturation,
    pair_windows,
    population_counters,
    question_sources,
    sources,
    vectors_of,
    write_questions,
)
from scripts.knowledge_model import KnowledgeModel
from scripts.knowledge_signals import BuildStopped, StopSignal
from scripts.knowledge_studies import BuildStudies

logger = logging.getLogger("scripts.knowledge_dreams_build")

# A seed or a match whose request still fails after the model's retries is dropped and counted;
# this many failures in a row (no request succeeding between them) stop the loop (plan 2026-12-15,
# P29): the model's server is gone, not one request.
FAILURES_IN_ROW = 10
# The judge's reason kept with each match on the members' items (P33).
MAX_REASON_CHARS = 300


@dataclass
class SeedResult:
    seed: dreams.Seed
    arm: population.Arm
    from_population: bool
    batch: int
    facts: list[dict[str, Any]]
    dream: str
    structured: dreams.Structured | None
    vector: np.ndarray
    seconds: dict[str, float]


@dataclass
class Match:
    """A pair of the tournament: its two orders run as two requests in parallel (P2)."""

    first: population.Member
    second: population.Member
    winners: list[str | None] = field(default_factory=lambda: [None, None])
    reasons: list[str] = field(default_factory=lambda: ["", ""])
    failed: bool = False


class Flow:
    """The loop's continuous flow (plan 2026-12-12, P2): DREAM_PARALLEL slots always busy with
    seeds (dream then structuring) and the tournament's requests, the tournament first. Results
    are recorded by this thread as they come: the tribunal, the dedup against the archive, the
    writing, the bandit and the matches' Elo. A batch of SEED_BATCH seeds is one iteration."""

    def __init__(
        self,
        repository: KnowledgeRepository,
        model: KnowledgeModel,
        dreamer: DreamClient,
        inputs: Inputs,
        language: Language,
        rng: random.Random,
        state: LoopState,
        epoch: Epoch,
        stop: StopSignal | None,
    ) -> None:
        self.repository = repository
        self.model = model
        self.dreamer = dreamer
        self.inputs = inputs
        self.language = language
        self.rng = rng
        self.state = state
        self.epoch = epoch
        self.stop = stop
        # The studies of the epoch's hypotheses (--studies), set by the build.
        self.studies: BuildStudies | None = None
        self.pool = ThreadPoolExecutor(DREAM_PARALLEL)
        self.inflight: dict[Future[Any], tuple[str, Any]] = {}
        self.seeds: deque[tuple[dreams.Seed, population.Arm, bool, int]] = deque()
        self.judges: deque[tuple[int, int]] = deque()
        # D1: one check per written hypothesis, its passages already searched in this thread.
        self.checks: deque[tuple[int, str, list[dict[str, Any]], list[dreams.Window]]] = deque()
        self.matches: dict[int, Match] = {}
        self.busy: set[int] = set()
        self.batch_left: dict[int, int] = {}
        self.batches_drawn = 0
        # The batch whose seeds are still being drawn, one per free slot (P32): how many it drew,
        # the strategies that gave no seed in it and the ones its exploration floor still owes.
        self.batch_open = False
        self.batch_count = 0
        self.batch_excluded: set[str] = set()
        self.batch_owed: deque[str] = deque()
        self.match_ids = 0
        self.draining = False
        self.failures_in_row = 0
        self.dream_system = dreams.dream_prompt(language)
        self.structure_system = dreams.structure_prompt(language)
        self.judge_system = dreams.tournament_prompt(language)
        self.judge_schema = population.tournament_schema()
        self.evidence_system = dreams.evidence_prompt(language)

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)

    def abandon(self) -> None:
        self.model.abandon()
        self.dreamer.abandon()

    def run(self, batches: int | None, rotate: Callable[[], None]) -> None:
        while True:
            # A stop, a pause (local report) or a yield (D5) closes the epoch at once: the
            # requests in flight are abandoned (not retried) and fail when the build stops the
            # model's server, so the loop ends in seconds; the process exits as stopped (130).
            if self.stop is not None and self.stop.requested():
                self.abandon()
                logger.info("knowledge_dreams_flow_abandoned in_flight=%s", len(self.inflight))
                close_epoch(self.repository, self.language, self.epoch, self.state)
                raise BuildStopped()
            epoch_over = (
                not self.epoch.sample
                and time.monotonic() - self.epoch.started >= population.EPOCH_SECONDS
            )
            if epoch_over and not self.draining:
                # The epoch's last requests finish; the matches not started yet are dropped (the
                # members keep their match counts and play on in the next epoch).
                self.draining = True
                for match_id, _ in self.judges:
                    self._release(match_id)
                self.judges.clear()
                self.seeds.clear()
            may_draw = not self.draining and (
                self.batch_open or batches is None or self.batches_drawn < batches
            )
            self._fill(may_draw)
            if not self.inflight:
                if self.draining:
                    rotate()
                    self.draining = False
                    self.batch_left.clear()
                    self.batch_open = False
                    continue
                break
            done, _ = wait(
                list(self.inflight), timeout=STOP_POLL_SECONDS, return_when=FIRST_COMPLETED
            )
            for future in done:
                self._finished(future)
            embedded = self.state.questions.drain(self.repository, block=False)
            if embedded:
                # The background thread's own time on the CPU (P0), not a wait of the loop.
                add_seconds(self.epoch.counters, "question_embedding", embedded)

    def _fill(self, may_draw: bool) -> None:
        future: Future[Any]
        while len(self.inflight) < DREAM_PARALLEL:
            if self.judges:
                match_id, order = self.judges.popleft()
                if match_id not in self.matches:
                    continue
                future = self.pool.submit(self._judge, self.matches[match_id], order)
                self.inflight[future] = ("judge", (match_id, order))
            elif self.checks:
                check = self.checks.popleft()
                future = self.pool.submit(self._verify, check[1], check[2], check[3])
                self.inflight[future] = ("evidence", check)
            elif self.seeds:
                item = self.seeds.popleft()
                future = self.pool.submit(self._produce, item)
                self.inflight[future] = ("seed", item)
            elif may_draw:
                if not self._draw_seed():
                    break
            else:
                break

    # --- the requests, in the pool's threads -------------------------------------------------

    def _produce(self, item: tuple[dreams.Seed, population.Arm, bool, int]) -> SeedResult:
        seed, arm, from_population, batch = item
        started = time.monotonic()
        facts = dreams.numbered_facts(seed, self.inputs.edges_by_line, self.inputs.fact_sentences)
        text = self.dreamer.dream(
            self.dream_system,
            dreams.dream_user_message(seed, facts),
            dreams.dream_sampling(arm.temperature),
        )
        dreamt = time.monotonic()
        seconds = {"dream": dreamt - started}
        if not text.strip():
            return SeedResult(seed, arm, from_population, batch, facts, text, None, EMPTY, seconds)
        choices = dreams.catalog_choices(text, seed, self.inputs.linker, self.language)
        answer = self.model.complete(
            self.structure_system,
            dreams.structure_user_message(text, facts, choices),
            dreams.structure_schema(choices),
            dreams.STRUCTURE_TOKENS,
            dreams.validation_sampling(),
        )
        structured_at = time.monotonic()
        seconds["structure"] = structured_at - dreamt
        structured = dreams.parse_structured(
            answer.content, facts, self.inputs.resolver, self.language, choices
        )
        vector = EMPTY
        if structured is not None and structured.structurable:
            # The statement's vector here, in the slot, so the dedup reads it at once.
            vector = vectors_of(self.state.embedder, [structured.statement])[0]
            seconds["statement_embedding"] = time.monotonic() - structured_at
        return SeedResult(
            seed, arm, from_population, batch, facts, text, structured, vector, seconds
        )

    # The winner ("A", "B" or "tie") and the reason of one order; an answer without a valid winner
    # is a tie with no reason (None), counted apart (P33: it was a silent tie).
    def _judge(self, match: Match, order: int) -> tuple[str, str | None, float]:
        started = time.monotonic()
        first, second = (match.first, match.second) if order == 0 else (match.second, match.first)
        answer = self.model.complete(
            self.judge_system,
            population.tournament_message(first, second),
            self.judge_schema,
            dreams.JUDGE_TOKENS,
            dreams.validation_sampling(dreams.JUDGE_THINKING_TOKENS),
        )
        parsed = _json(answer.content)
        winner = parsed.get("winner")
        seconds = time.monotonic() - started
        if winner not in ("A", "B", "tie"):
            return "tie", None, seconds
        return str(winner), str(parsed.get("reason") or "")[:MAX_REASON_CHARS], seconds

    # D1: the added links of one written hypothesis labelled against its passages, at temperature 0.
    # The passages were searched in the loop's thread (one connection); here only the model is asked.
    def _verify(
        self, statement: str, links: list[dict[str, Any]], windows: list[dreams.Window]
    ) -> tuple[list[dict[str, Any]], float]:
        started = time.monotonic()
        answer = self.model.complete(
            self.evidence_system,
            dreams.evidence_user_message(statement, links, [w.text for w in windows]),
            dreams.evidence_schema(len(links)),
            dreams.EVIDENCE_TOKENS,
            dreams.validation_sampling(),
        )
        return dreams.parse_evidence(answer.content, links, windows), time.monotonic() - started

    # --- the results, in the loop's thread --------------------------------------------------

    def _finished(self, future: Future[Any]) -> None:
        kind, payload = self.inflight.pop(future)
        error = future.exception()
        if kind == "judge":
            match_id, order = payload
            match = self.matches.get(match_id)
            if match is None:
                return
            if error is not None:
                if self.stop is not None and self.stop.requested():
                    return
                # The match is dropped: its members keep their match counts and play again; the
                # other order, if still running, finds no match.
                self._failed("judge_failed", error)
                self._release(match_id)
                return
            self.failures_in_row = 0
            winner, reason, seconds = future.result()
            add_seconds(self.epoch.counters, "judge", seconds)
            if reason is None:
                self.epoch.counters["judge_invalid"] = (
                    int(self.epoch.counters.get("judge_invalid") or 0) + 1
                )
            match.winners[order] = winner
            match.reasons[order] = reason or ""
            if all(w is not None for w in match.winners):
                self._played(match_id, match)
            return
        if kind == "evidence":
            if error is not None:
                if self.stop is not None and self.stop.requested():
                    return
                # The hypothesis stays written, without the labels (D11: they label, never filter).
                self._failed("evidence_failed", error)
                return
            self.failures_in_row = 0
            entries, seconds = future.result()
            add_seconds(self.epoch.counters, "evidence", seconds)
            self._checked(payload[0], entries)
            return
        if error is not None:
            if self.stop is not None and self.stop.requested():
                return
            # The seed is dropped (no bandit outcome); its batch still completes.
            self._failed("seed_failed", error)
            self._batch_step(payload[3])
            return
        self.failures_in_row = 0
        self._seed_done(future.result())

    def _failed(self, counter: str, error: BaseException) -> None:
        self.epoch.counters[counter] = int(self.epoch.counters.get(counter) or 0) + 1
        self.failures_in_row += 1
        logger.warning(
            "knowledge_dreams_request_failed kind=%s in_row=%s error=%r",
            counter,
            self.failures_in_row,
            error,
        )
        if self.failures_in_row >= FAILURES_IN_ROW:
            raise error

    # The check's labels on the written item and in the epoch's counters (D1). The population keeps
    # them too, so the next epoch carries them with the hypothesis.
    def _checked(self, item_id: int, entries: list[dict[str, Any]]) -> None:
        if not entries:
            self.epoch.counters["evidence_unread"] = (
                int(self.epoch.counters.get("evidence_unread") or 0) + 1
            )
            return
        summary = dreams.evidence_summary(entries)
        self.repository.update_item_attributes({item_id: summary})
        counters = self.epoch.counters
        counters["evidence_checked"] = int(counters.get("evidence_checked") or 0) + 1
        for entry in entries:
            _count(counters, "evidence_verdicts", str(entry.get("verdict")))
        if summary["corpus_contradicted"]:
            counters["evidence_contradicted"] = int(counters.get("evidence_contradicted") or 0) + 1
        if summary["bridge"]:
            counters["evidence_bridges"] = int(counters.get("evidence_bridges") or 0) + 1

    def _played(self, match_id: int, match: Match) -> None:
        forward, backward = str(match.winners[0]), str(match.winners[1])
        score = population.tournament_score(forward, backward)
        # D3: whether the judge carries a signal; a match whose orders agree only on the position
        # is a draw by the score, and counted apart.
        _count(
            self.epoch.counters,
            "tournament_results",
            population.match_result(forward, backward),
        )
        first, second = match.first, match.second
        first.elo, second.elo = population.elo_update(first.elo, second.elo, score)
        first.matches += 1
        second.matches += 1
        # P33: each member keeps the match (its opponent by key, both orders, its own score), so a
        # pair is never replayed, also in a later epoch, and the verdicts can be read again.
        for member, other, own, as_a in (
            (first, second, score, True),
            (second, first, 1 - score, False),
        ):
            member.games.append(
                {
                    "opponent": other.key,
                    "a_first": as_a,
                    "winners": [forward, backward],
                    "reasons": list(match.reasons),
                    "score": own,
                }
            )
        self.repository.update_item_attributes(
            {
                first.item_id: {**member_patch(first), "tournament": first.games},
                second.item_id: {**member_patch(second), "tournament": second.games},
            }
        )
        self.epoch.counters["tournament_matches"] = (
            int(self.epoch.counters["tournament_matches"]) + 1
        )
        self._release(match_id)
        self._schedule()

    def _release(self, match_id: int) -> None:
        match = self.matches.pop(match_id, None)
        if match is not None:
            self.busy.discard(match.first.item_id)
            self.busy.discard(match.second.item_id)

    # New pairs of the members not playing now: the placement matches of the new members (H1), an
    # unplaced member against an unplaced one only; a placed member plays no more (plan 2026-12-15,
    # X4: the placed ones' extra pairs and partners took 188 matches for about 70 members). A
    # member whose rank is already clear ends its placement first (X5).
    def _schedule(self) -> None:
        if self.draining:
            return
        free = [m for m in self.state.members if m.working and m.item_id not in self.busy]
        settled = population.settle_members(self.state.members, free)
        if settled:
            self.repository.update_item_attributes({m.item_id: member_patch(m) for m in settled})
            self.epoch.counters["tournament_settled"] = int(
                self.epoch.counters.get("tournament_settled") or 0
            ) + len(settled)
        for first, second in population.tournament_pairs(
            free, self.rng, len(free), unplaced_only=True
        ):
            self.match_ids += 1
            self.matches[self.match_ids] = Match(first, second)
            self.busy.update({first.item_id, second.item_id})
            self.judges.extend([(self.match_ids, 0), (self.match_ids, 1)])

    # One seed, drawn when a slot is free (plan 2026-12-15, P32): a whole batch drawn at once bound
    # its parents before anything was placed, so `mutate` and `crossover` found no population in a
    # sample run. A batch (SEED_BATCH seeds) stays the unit of the iterations. Returns whether a
    # seed was queued.
    def _draw_seed(self) -> bool:
        counters = self.epoch.counters
        if not self.batch_open:
            self.batches_drawn += 1
            self.batch_open = True
            self.batch_count = 0
            self.batch_excluded = set()
            self.batch_owed = deque(
                population.floor_strategies(
                    counters.get("drawn_by_strategy") or {}, dreams.SEED_BATCH
                )
            )
            self.batch_left[self.batches_drawn] = 0
        batch = self.batches_drawn
        drawn = _draw(
            self.inputs,
            self.state,
            self.rng,
            counters,
            f"{batch}-{self.batch_count + 1}",
            self.batch_excluded,
            self.batch_owed,
        )
        if drawn is not None:
            seed, arm, from_population = drawn
            # _draw counted the parents' children; they are kept on the items for the next epoch.
            by_key = {m.key: m for m in self.state.members}
            self.repository.update_item_attributes(
                {
                    by_key[p].item_id: {"children": by_key[p].children}
                    for p in seed.parents
                    if p in by_key
                }
            )
            self.seeds.append((seed, arm, from_population, batch))
            self.batch_count += 1
            self.batch_left[batch] += 1
        if drawn is None or self.batch_count >= dreams.SEED_BATCH:
            self.batch_open = False
            if self.batch_left.get(batch, 0) <= 0:
                # Nothing of the batch is still running: it is done (or it drew nothing).
                self.batch_left.pop(batch, None)
                if self.batch_count:
                    self._iteration_done()
        return drawn is not None

    def _seed_done(self, result: SeedResult) -> None:
        counters = self.epoch.counters
        for phase, seconds in result.seconds.items():
            add_seconds(counters, phase, seconds)
        counters["seeds"] = int(counters["seeds"]) + 1
        started = time.monotonic()
        success = self._record(result)
        self.state.bandit.update(result.arm, success)
        counters["bandit"] = self.state.bandit.state
        add_seconds(counters, "record", time.monotonic() - started)
        self._schedule()
        self._batch_step(result.batch)

    def _batch_step(self, batch: int) -> None:
        left = self.batch_left.get(batch, 0) - 1
        self.batch_left[batch] = left
        # A batch still drawing its seeds is not done when its running ones are (P32).
        if left <= 0 and not (self.batch_open and batch == self.batches_drawn):
            self.batch_left.pop(batch, None)
            self._iteration_done()

    def _iteration_done(self) -> None:
        counters = self.epoch.counters
        counters["iterations"] = int(counters["iterations"]) + 1
        counters["pruned"] = int(counters["pruned"]) + population.prune_population(
            [m for m in self.state.members if m.item_id not in self.busy]
        )
        population_counters(counters, self.state)
        counters["saturation"] = population.saturation(
            self.state.new_times, self.state.started, time.time()
        )
        self.repository.progress(self.epoch.run_id, self.epoch.units_done, counters)
        notify_saturation(self.repository, self.language, self.epoch, self.state)

    # Validation relaxed (D11): every structured hypothesis is written, with the tribunal's signals
    # as attributes; only an unusable structuring (no statement, no product, another language) and
    # a near duplicate of a hypothesis since the last reset are not. Returns the bandit's outcome.
    def _record(self, result: SeedResult) -> bool:
        counters = self.epoch.counters
        inputs = self.inputs
        structured, seed = result.structured, result.seed
        rejected: Counter[str] = Counter(counters.get("rejected") or {})
        try:
            if structured is None:
                rejected["no_structure"] += 1
                return False
            if not structured.structurable:
                for failure in structured.failures:
                    rejected[failure] += 1
                return False
        finally:
            counters["dropped"] = (
                int(counters["dropped"])
                + sum(rejected.values())
                - sum((counters.get("rejected") or {}).values())
            )
            counters["rejected"] = dict(rejected)
        cited = {f["number"]: f["fact_ids"] for f in result.facts}
        pairs = [
            (p, c)
            for p in structured.product_keys
            if p
            for c in structured.condition_keys
            if c and c.startswith("condition:")
        ]
        verdict = tribunal.tribunal(
            structured,
            inputs.graph,
            cited,
            inputs.seed_inputs,
            inputs.terms_of,
            inputs.helpers_of,
            inputs.rules_by_target,
            inputs.link_pairs,
            inputs.kge,
            pair_windows(inputs, pairs),
            inputs.names,
        )
        flags = tribunal.safety_flags(structured, inputs.warnings_of, inputs.names)
        _count(counters, "tribunal_states", verdict.state)
        if verdict.state == "plausible":
            _count(counters, "plausible_by_strategy", seed.strategy)
            if result.from_population:
                counters["population_plausible"] = int(counters["population_plausible"]) + 1
        products = tuple(k for k in structured.product_keys if k)
        conditions = tuple(k for k in structured.condition_keys if k)
        twin = self.state.dedup.find(result.vector, products, conditions)
        if twin is not None:
            twin.seen += 1
            self.repository.update_item_attributes({twin.item_id: {"seen": twin.seen}})
            counters["duplicates_merged"] = int(counters["duplicates_merged"]) + 1
            return False
        # The bandit's reward (C5): a new plausible hypothesis whose product-condition pair is
        # neither an item of the links nor one the archive already holds.
        new_pair = any(pair not in self.state.pairs for pair in verdict.pairs)
        success = verdict.state == "plausible" and not verdict.in_links and new_pair
        member = population.Member(
            item_id=0,
            kind=structured.kind,
            statement=structured.statement,
            products=products,
            conditions=conditions,
            verdict=verdict.state,
            strategy=seed.strategy,
            vector=result.vector,
            usable=structured.usable,
        )
        links = dreams.new_links(structured)
        windows = self._evidence(links, result.vector)
        started = time.monotonic()
        self._write(result, structured, verdict, flags, member, windows)
        add_seconds(counters, "write", time.monotonic() - started)
        self._queue_check(member, structured, links, windows)
        _count(counters, "new_by_strategy", seed.strategy)
        _count(counters, "written_by_kind", structured.kind)
        if verdict.juxtaposed:
            counters["juxtaposed_new"] = int(counters["juxtaposed_new"]) + 1
        if flags:
            counters["safety_flagged_new"] = int(counters["safety_flagged_new"]) + 1
        return success

    # D1: the passages for the check, searched here because the repository has one connection,
    # before the hypothesis is written: its questions take them as sources (D5). A hypothesis that
    # added no link has none.
    def _evidence(self, links: list[dict[str, Any]], vector: np.ndarray) -> list[dreams.Window]:
        if not links:
            return []
        started = time.monotonic()
        windows = evidence_windows(self.repository, self.inputs, self.language, links, vector)
        add_seconds(self.epoch.counters, "evidence_search", time.monotonic() - started)
        if not windows:
            self.epoch.counters["evidence_unsourced"] = (
                int(self.epoch.counters.get("evidence_unsourced") or 0) + 1
            )
        return windows

    # D1: the written hypothesis queued for a check slot with its passages. One that added no link,
    # or one no passage comes near, is not checked: there would be nothing to label it against.
    def _queue_check(
        self,
        member: population.Member,
        structured: dreams.Structured,
        links: list[dict[str, Any]],
        windows: list[dreams.Window],
    ) -> None:
        if not links or not windows or self.draining:
            return
        self.checks.append((member.item_id, structured.statement, links, windows))

    # A new hypothesis with its vector and its questions, in one transaction (P4); the questions'
    # vectors follow from the background embedder (P1).
    def _write(
        self,
        result: SeedResult,
        structured: dreams.Structured,
        verdict: tribunal.Verdict,
        flags: list[dict[str, str]],
        member: population.Member,
        windows: list[dreams.Window],
    ) -> None:
        epoch, inputs, repository = self.epoch, self.inputs, self.repository
        attributes, input_sha, subject, fact_ids = _item_parts(
            result.seed,
            structured,
            verdict,
            {
                "temperature": result.arm.temperature,
                "seen": 1,
                "safety_flag": flags,
                "dream": dreams.uncited(result.dream).strip()[:MAX_DREAM_CHARS],
                **member_patch(member),
            },
        )
        member.key = input_sha
        questions = [(q, EMPTY) for q in structured.questions if q.strip()]
        # D5: the questions lead to the D1 passages, else to the cited facts' fragments; a
        # hypothesis with neither gets no questions (they would add nothing to the signal H).
        fragments, origin = question_sources(inputs, windows, fact_ids)
        if questions:
            _count(epoch.counters, "question_sources", origin)
            if not fragments:
                questions = []
        with repository._connection.transaction():
            epoch.units_done += 1
            item_id = repository.write_derived(
                epoch.run_id,
                self.language,
                NewItem(structured.kind, structured.statement, subject, attributes, input_sha),
                fact_ids,
                {},
                sources(inputs, fact_ids),
                epoch.units_done,
                epoch.counters,
            )
            if member.vector.size:
                repository.store_embeddings([(item_id, member.vector)])
            question_ids = write_questions(
                repository, self.language, epoch, item_id, fact_ids, fragments, questions
            )
        member.item_id = item_id
        self.state.add(member)
        self.state.questions.submit(
            item_id,
            [
                (question_id, position, text)
                for position, ((text, _), question_id) in enumerate(
                    zip(questions, question_ids, strict=True)
                )
                if question_id is not None
            ],
        )
        self.state.new_times.append(time.time())
        epoch.counters["written"] = int(epoch.counters.get("written", 0)) + 1
        if self.studies is not None:
            self.studies.submit(item_id, structured.kind, attributes)


def _count(counters: dict[str, Any], name: str, key: str) -> None:
    found = Counter(counters.get(name) or {})
    found[key] += 1
    counters[name] = dict(found)


def _draw(
    inputs: Inputs,
    state: LoopState,
    rng: random.Random,
    counters: dict[str, Any],
    seed_id: str,
    excluded: set[str],
    owed: deque[str],
) -> tuple[dreams.Seed, population.Arm, bool] | None:
    """One seed of the batch (P32): a bandit arm (strategy x temperature), after the seeds the
    batch's exploration floor still owes (C5, `owed`, consumed here); `mutate` and `crossover` take
    the placed population's best when it has them (plan 5.5), else the items of the links. A strategy
    that gives no seed joins `excluded` and is not drawn again in the batch. None when no strategy
    gives one."""
    # Each failure excludes one more strategy, so the loop ends.
    while True:
        forced = None
        while owed and forced is None:
            strategy = owed.popleft()
            forced = strategy if strategy not in excluded else None
        candidates = [
            arm
            for arm in population.arms()
            if arm.strategy not in excluded and (forced is None or arm.strategy == forced)
        ]
        if not candidates:
            return None
        arm = state.bandit.draw(candidates, rng)
        seed: dreams.Seed | None = None
        from_population = False
        if arm.strategy in ("mutate", "crossover"):
            seed = population.population_seed(arm.strategy, state.members, inputs.seed_inputs, rng)
            from_population = seed is not None
        if seed is None:
            seed = dreams.draw_seed(inputs.seed_inputs, rng, arm.strategy, state.product_counts)
        if seed is None:
            excluded.add(arm.strategy)
            continue
        seed = replace(seed, seed_id=f"{arm.strategy}-{seed_id}")
        # A parent counts its children as they are drawn, so one batch does not take it 24 times.
        for parent in seed.parents:
            for member in state.members:
                if member.key == parent:
                    member.children += 1
        _count(counters, "drawn_by_strategy", seed.strategy)
        counters["population_seeds"] = int(counters["population_seeds"]) + int(from_population)
        return seed, arm, from_population


# What a new hypothesis is written with: its attributes (the tribunal's signals, recorded for the
# stricter validation to come, D11: none refused it), its input hash, subject and facts.
def _item_parts(
    seed: dreams.Seed,
    structured: dreams.Structured,
    verdict: tribunal.Verdict,
    extra: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str, str | None, list[int]]:
    fact_ids = sorted({fid for fid in verdict.anchoring.fact_ids if fid is not None})
    conditions = [k for k in structured.condition_keys if k]
    products = [k for k in structured.product_keys if k]
    subject = conditions[0] if conditions else (products[0] if products else None)
    attributes: dict[str, Any] = {
        "tribunal": verdict.state,
        "contradicted": verdict.contradicted,
        "rediscovered": verdict.rediscovered,
        "in_links": verdict.in_links,
        "kge_top": verdict.kge_top,
        "lbd": verdict.lbd,
        "juxtaposed": verdict.juxtaposed,
        "fact_ids": fact_ids,
        "usable": structured.usable,
        "product_names": list(structured.product_names),
        "condition_names": list(structured.condition_names),
        "new_links": structured.new_links,
        "strategy": seed.strategy,
        "seed": seed.seed_id,
        "parents": list(seed.parents),
        "products": products,
        "conditions": conditions,
        "population": structured.population,
        "form": structured.form,
        "links": list(structured.links),
        "anchored": list(verdict.anchoring.anchored),
        "questions": list(structured.questions),
        "votes": {
            "dossier": verdict.votes.dossier,
            "rule": verdict.votes.rule,
            "links": verdict.votes.links,
        },
        "a_key": products[0] if products else None,
        "c_key": conditions[0] if conditions else None,
        # The catalog keys the chat filters a level by (knowledge_view: attributes.keys).
        "keys": [*products, *conditions],
        **(extra or {}),
    }
    input_sha = sha256_text(
        json.dumps(
            [structured.statement, attributes["links"], sorted(products), sorted(conditions)],
            ensure_ascii=False,
        )
    )
    return attributes, input_sha, subject, fact_ids


def _json(content: str) -> dict[str, Any]:
    try:
        parsed = json.loads(content)
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}
