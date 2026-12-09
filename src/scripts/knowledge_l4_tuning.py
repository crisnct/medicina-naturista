"""The automatic adjustment of the level-6 prompt inside a level-6 run (plan 6.4, D17, stage E12b).

After the run's candidates are written, the strategy section of the prompt is tried against two
sets of candidates with a known label: pairs a hidden book states (a book left out, as in the
hidden-sources evaluation) and pairs no book states. Books are split into dev and test by the hash
of their name, so the test set holds other books than dev. The current variant is scored on both;
KNOWLEDGE_L6_MODEL proposes rewrites of the strategy section alone (the immutable section's hash is
fixed in knowledge_l4); a proposal better on dev and not worse on test replaces the current variant,
and the admin is told afterwards (admin notice). The next level-6 run uses it. Every model answer
is cached, so a stopped run continues without asking again.
"""

from __future__ import annotations

import difflib
import logging
import random
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from typing import Any

import numpy as np

from backend.ai.knowledge_dossier_body import render_text
from backend.ai.knowledge_facts import CatalogLinker
from backend.ai.knowledge_l4 import (
    GENERATION,
    IMMUTABLE_SHA256,
    MAX_OUTPUT_TOKENS,
    MIN_P,
    SAMPLES,
    CandidateInput,
    Chosen,
    Evidence,
    Sample,
    Sampling,
    answer_schema,
    candidate_input,
    chosen_pair,
    default_strategy,
    generation_sha256,
    parse_sample,
    request_key,
    sha256_text,
    system_prompt,
    user_message,
)
from backend.ai.knowledge_l4_tuning import (
    PROPOSALS_PER_RUN,
    SET_SIZE,
    Labeled,
    SetScore,
    better_on_dev,
    enough,
    not_worse_on_test,
    parse_strategy,
    refuse_strategy,
    score_set,
    split_of,
    tune_message,
    tune_prompt,
    tune_schema,
)
from backend.ai.knowledge_l4_validation import Names
from backend.ai.knowledge_lbd import Graph, Known, Scores
from backend.ai.knowledge_lbd_holdout import Holdout
from backend.ai.knowledge_repository import KnowledgeRepository, PromptVariant
from backend.core.language import Language
from scripts.build_knowledge import BuildStopped, KnowledgeModel, StopSignal

logger = logging.getLogger("naturist.knowledge")

COLLECT_SEED = "e12b"
# Hidden pairs taken from one book (dev and test each stop at SET_SIZE of both labels).
PER_BOOK = 3
# The attempts at a random pair no book states, per hidden pair taken.
NEGATIVE_TRIES = 60
PROPOSAL_TEMPERATURE = 0.8


# The variant the language uses now; the default strategy text is saved as the first one.
def current_variant(repository: KnowledgeRepository, language: Language) -> PromptVariant:
    immutable = IMMUTABLE_SHA256[language]
    found = repository.active_variant(language, immutable)
    if found is not None:
        return found
    text = default_strategy()
    saved = repository.save_variant(
        language, text, sha256_text(text), immutable, None, "default", "retired"
    )
    repository.activate_variant(language, saved.variant_id)
    return saved


# --- The labeled sets ------------------------------------------------------------------------


class Collector:
    """Fills the dev and test sets while the hidden-sources evaluation walks the books: for each
    book left out, a few of the pairs only it states (still derivable from the rest) and as many
    pairs no source states. Its `observe` is the evaluation's callback, so nothing is scored twice."""

    def __init__(
        self,
        known: Known,
        evidence: Evidence,
        build: Callable[[Sequence[Chosen], Graph], list[CandidateInput]],
    ) -> None:
        self.items: list[Labeled] = []
        self._known = set(known.linked) | set(known.mentioned)
        self._evidence = evidence
        self._build = build

    def _count(self, split: str, positive: bool) -> int:
        return sum(1 for item in self.items if item.split == split and item.positive == positive)

    def observe(self, holdout: Holdout, scores: Scores) -> None:
        if holdout.shared:
            return
        split = split_of(holdout.name)
        if self._count(split, True) >= SET_SIZE and self._count(split, False) >= SET_SIZE:
            return
        chooser = random.Random(f"{COLLECT_SEED}:{holdout.name}")
        hidden = sorted(holdout.hidden)
        chooser.shuffle(hidden)
        positives: list[Chosen] = []
        for product, condition in hidden:
            found = chosen_pair(scores, "hypothesis", product, condition, "all", self._evidence)
            if found is not None:
                positives.append(found)
            if len(positives) >= PER_BOOK:
                break
        if not positives:
            return
        graph = scores.graph
        rows, columns = np.nonzero(scores.candidates["all"])
        negatives: list[Chosen] = []
        if rows.size:
            for _ in range(NEGATIVE_TRIES * len(positives)):
                at = chooser.randrange(rows.size)
                pair = (graph.products.keys[rows[at]], graph.conditions.keys[columns[at]])
                if pair in self._known or pair in holdout.hidden:
                    continue
                found = chosen_pair(scores, "hypothesis", *pair, "all", self._evidence)
                if found is not None and all(found.unit != other.unit for other in negatives):
                    negatives.append(found)
                if len(negatives) >= len(positives):
                    break
        if not negatives:
            return
        for chosen, label in ((positives, True), (negatives, False)):
            for candidate in self._build(chosen, graph):
                self.items.append(Labeled(split, label, candidate, holdout.name))


# The inputs of candidates scored on a holdout graph: the same facts, dossiers and rules the
# production candidates get (their texts are the full graph's, only the links differ).
def candidate_inputs(
    repository: KnowledgeRepository,
    inputs: Any,
    l2_run_id: int,
    language: Language,
    evidence: Evidence,
    chosen: Sequence[Chosen],
    graph: Graph,
) -> list[CandidateInput]:
    fact_ids = {edge.fact_id for item in chosen for edge in item.edges()}
    through = {
        edge.fact_id
        for item in chosen
        for path in item.paths
        for other in path.through
        for edge in [
            *graph.by_pair.get((other, path.term), ()),
            *graph.by_pair.get((other, item.condition), ()),
        ]
    }
    bodies = repository.item_bodies(sorted(fact_ids | through))
    keys = sorted({key for item in chosen for key in (item.product, item.condition)})
    dossiers = {
        key: (item_id, render_text(body, language, with_places=False)[:600])
        for key, (item_id, body) in repository.dossier_items(l2_run_id, keys).items()
    }
    return [
        candidate_input(
            item,
            graph,
            inputs.passages,
            bodies,
            inputs.undecided,
            inputs.theme_items.get(item.condition),
            dossiers,
            inputs.rule_ids,
            inputs.linker,
            language,
            evidence,
        )
        for item in chosen
    ]


# --- Scoring a variant -----------------------------------------------------------------------


@dataclass
class Evaluation:
    score: SetScore
    failures: Counter[str]
    examples: list[str]


@dataclass
class Tuner:
    repository: KnowledgeRepository
    model: KnowledgeModel
    language: Language
    linker: CatalogLinker
    names: Names
    stop: StopSignal | None
    report: Callable[[str], None]

    def _check_stop(self) -> None:
        if self.stop is not None and self.stop.requested():
            raise BuildStopped()

    # Every labeled candidate of a split, SAMPLES answers each (cached ones as they are), parsed and
    # scored. The model is asked in parallel; the cache is written here, in the calling thread.
    def evaluate(self, strategy: str, labeled: Sequence[Labeled]) -> Evaluation:
        sha = generation_sha256(self.language, strategy)
        choice = self.model.choice
        messages = [user_message(item.candidate) for item in labeled]
        keys = [
            tuple(request_key(message, number, sha, choice) for number in range(SAMPLES))
            for message in messages
        ]
        answers = self.repository.cached_outputs(
            [key for group in keys for key in group], sha, choice
        )
        system = system_prompt(self.language, strategy)

        def ask(index: int) -> dict[str, dict[str, Any]]:
            missing = [key for key in keys[index] if key not in answers]
            if not missing:
                return {}
            fresh = self.model.complete_many(
                system,
                messages[index],
                answer_schema(),
                MAX_OUTPUT_TOKENS,
                GENERATION,
                len(missing),
            )
            return {
                key: {"content": answer.content, "truncated": answer.truncated}
                for key, answer in zip(missing, fresh, strict=True)
            }

        pending = [
            index for index, group in enumerate(keys) if any(k not in answers for k in group)
        ]
        if pending:
            pool = ThreadPoolExecutor(self.model.parallel)
            futures: set[Future[dict[str, dict[str, Any]]]] = set()
            try:
                with self.model.serving(self.stop):
                    queue = list(pending)
                    while queue or futures:
                        self._check_stop()
                        while queue and len(futures) < self.model.parallel:
                            futures.add(pool.submit(ask, queue.pop(0)))
                        done, _ = wait(futures, return_when=FIRST_COMPLETED)
                        for future in done:
                            futures.discard(future)
                            for key, output in future.result().items():
                                answers[key] = output
                                self.repository.store_output(key, sha, choice, output)
            finally:
                pool.shutdown(wait=True, cancel_futures=True)
        results: list[tuple[bool, list[Sample]]] = []
        failures: Counter[str] = Counter()
        examples: list[str] = []
        for item, group in zip(labeled, keys, strict=True):
            samples = [
                parse_sample(
                    str(answers[key].get("content", "")),
                    item.candidate,
                    self.linker,
                    self.names,
                    self.language,
                    bool(answers[key].get("truncated")),
                )
                for key in group
            ]
            results.append((item.positive, samples))
            for sample in samples:
                if sample.failure:
                    failures[sample.failure] += 1
                    if len(examples) < 30:
                        examples.append(f"- {sample.failure}: {item.candidate.unit}")
        return Evaluation(score_set(results), failures, examples)

    # Both sets of a variant; its scores are saved on its row (with the sizes of the sets they were
    # computed on), so a later run reads them without asking the model again.
    def score(
        self, variant: PromptVariant, dev: Sequence[Labeled], test: Sequence[Labeled]
    ) -> tuple[Evaluation, Evaluation]:
        saved = variant.scores
        if "dev" in saved and "test" in saved and saved.get("sets") == [len(dev), len(test)]:
            return (
                Evaluation(
                    SetScore.from_json(saved["dev"]), Counter(saved.get("failures", {})), []
                ),
                Evaluation(SetScore.from_json(saved["test"]), Counter(), []),
            )
        first = self.evaluate(variant.strategy, dev)
        second = self.evaluate(variant.strategy, test)
        self.repository.set_variant_scores(
            variant.variant_id,
            {
                "dev": first.score.as_json(),
                "test": second.score.as_json(),
                "failures": dict(first.failures),
                "sets": [len(dev), len(test)],
            },
        )
        return first, second

    def propose(self, strategy: str, dev: Evaluation) -> str | None:
        answer = self.model.complete(
            tune_prompt(),
            tune_message(strategy, dev.score, dev.failures, dev.examples),
            tune_schema(),
            1024,
            # Warm, so two proposals in one run differ.
            Sampling(PROPOSAL_TEMPERATURE, MIN_P, 0),
        )
        return None if answer.truncated else parse_strategy(answer.content)


def _percent(value: float) -> int:
    return round(100 * value)


def _diff(old: str, new: str) -> list[str]:
    return list(difflib.unified_diff(old.splitlines(), new.splitlines(), "old", "new", lineterm=""))


# One tuning cycle: the current variant's scores, then up to PROPOSALS_PER_RUN rewrites. Returns
# what the run's counters and report keep; a replaced variant also writes the admin's message.
def tune(tuner: Tuner, labeled: Sequence[Labeled]) -> dict[str, Any]:
    # One start of the model server for the whole cycle (the scoring, the proposals): a server
    # that is already running is used and left running, so the nested scoring does not restart it.
    with tuner.model.serving(tuner.stop):
        return _tune(tuner, labeled)


def _tune(tuner: Tuner, labeled: Sequence[Labeled]) -> dict[str, Any]:
    repository, language = tuner.repository, tuner.language
    dev = [item for item in labeled if item.split == "dev"]
    test = [item for item in labeled if item.split == "test"]
    summary: dict[str, Any] = {"dev": len(dev), "test": len(test), "proposals": []}
    if not (enough(dev) and enough(test)):
        summary["skipped"] = "sets_too_small"
        return summary
    current = current_variant(repository, language)
    tuner.report("baseline")
    current_dev, current_test = tuner.score(current, dev, test)
    summary["current"] = {
        "variant": current.variant_id,
        "dev": current_dev.score.as_json(),
        "test": current_test.score.as_json(),
    }
    tried = repository.variant_strategies(language)
    for number in range(PROPOSALS_PER_RUN):
        tuner._check_stop()
        tuner.report(f"proposal {number + 1}")
        if not current_dev.failures and current_dev.score.auc >= 0.99:
            break
        text = tuner.propose(current.strategy, current_dev)
        outcome: dict[str, Any] = {"number": number + 1}
        summary["proposals"].append(outcome)
        reason = "unreadable" if text is None else refuse_strategy(text, tried)
        if text is None or reason is not None:
            outcome["refused"] = reason
            # What was refused stays in the report, so the rule can be corrected from facts.
            outcome["text"] = (text or "")[:800]
            continue
        tried.append(text)
        variant = repository.save_variant(
            language,
            text,
            sha256_text(text),
            IMMUTABLE_SHA256[language],
            current.variant_id,
            "evolved",
            "rejected",
        )
        new_dev = tuner.evaluate(text, dev)
        outcome["dev"] = new_dev.score.as_json()
        scores: dict[str, Any] = {"dev": new_dev.score.as_json(), "parent": current.variant_id}
        if not better_on_dev(current_dev.score, new_dev.score):
            outcome["rejected"] = "dev"
            repository.set_variant_scores(variant.variant_id, scores)
            continue
        new_test = tuner.evaluate(text, test)
        outcome["test"] = new_test.score.as_json()
        scores |= {
            "test": new_test.score.as_json(),
            "failures": dict(new_dev.failures),
            "sets": [len(dev), len(test)],
        }
        repository.set_variant_scores(variant.variant_id, scores)
        if not not_worse_on_test(current_test.score, new_test.score):
            outcome["rejected"] = "test"
            continue
        repository.activate_variant(language, variant.variant_id)
        outcome["applied"] = variant.variant_id
        summary["applied"] = {
            "old": current.variant_id,
            "new": variant.variant_id,
            "diff": _diff(current.strategy, text),
        }
        repository.notify(
            "prompt_variant_applied",
            {
                "language": language,
                "old_id": current.variant_id,
                "new_id": variant.variant_id,
                "dev_old": _percent(current_dev.score.auc),
                "dev_new": _percent(new_dev.score.auc),
                "test_old": _percent(current_test.score.auc),
                "test_new": _percent(new_test.score.auc),
            },
            f"prompt_variant:{variant.variant_id}",
        )
        logger.info(
            "knowledge_prompt_variant_applied language=%s old=%s new=%s",
            language,
            current.variant_id,
            variant.variant_id,
        )
        break
    return summary
