"""Level 4's automatic prompt adjustment (plan 6.4, D17), the parts that need no model or database.

Two loops over the system prompt of KNOWLEDGE_L4_MODEL, never over weights:

- the bandit: a Thompson sampling over arms (a strategy hint x a temperature) that learns, from the
  samples that pass or fail the deterministic checks, how each candidate is best asked;
- the evolution of the strategy section: the model proposes a rewrite of that section alone (the
  immutable section's hash is fixed in knowledge_l4), a variant is scored on a dev and a test set
  of candidates with a known label (a pair a hidden book states, a pair no book states) and
  replaces the current one only if it is better on dev and not worse on test.
"""

from __future__ import annotations

import json
import random
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from backend.ai.knowledge_l4 import CandidateInput, Sample, sha256_text

TUNE_PROMPT_PATH = Path(__file__).resolve().parent / "prompts" / "knowledge_l4_tune_system.md"

# --- The bandit ------------------------------------------------------------------------------

# The strategy hints a candidate may be asked with; "free" adds nothing. Each is offered only to a
# candidate whose links can carry it (a hint for an analogy needs an analog link).
HINTS: Mapping[str, str] = {
    "free": "",
    "combine": "combine several paths into one mechanism.",
    "symptom": "reach the condition through a symptom it causes (symptomatic relief only).",
    "analogy": "an analogy with another product that helps with the condition.",
    "rule": "apply a level-3 rule.",
}
_ROLE_OF_HINT = {"analogy": "analog", "rule": "rule"}
TEMPERATURES = (0.8, 1.0, 1.2)


@dataclass(frozen=True)
class Arm:
    hint: str
    temperature: float

    @property
    def label(self) -> str:
        return f"{self.hint}@{self.temperature}"

    @property
    def text(self) -> str:
        return HINTS[self.hint]


def arms_for(candidate: CandidateInput) -> list[Arm]:
    roles = {link.role for link in candidate.links}
    return [
        Arm(hint, temperature)
        for hint in HINTS
        if _ROLE_OF_HINT.get(hint) is None or _ROLE_OF_HINT[hint] in roles
        for temperature in TEMPERATURES
    ]


@dataclass
class Bandit:
    """Beta posteriors per arm label: valid samples are successes, the rest failures. The state
    lives in the L4 run's counters and starts the next run."""

    state: dict[str, list[int]] = field(default_factory=dict)

    @classmethod
    def from_counters(cls, value: object) -> Bandit:
        state: dict[str, list[int]] = {}
        if isinstance(value, dict):
            for label, pair in value.items():
                if (
                    isinstance(pair, list)
                    and len(pair) == 2
                    and all(isinstance(n, int) for n in pair)
                ):
                    state[str(label)] = [max(0, pair[0]), max(0, pair[1])]
        return cls(state)

    # Thompson sampling with a seeded generator, so the same candidate gets the same arm when a run
    # is resumed from the same starting state.
    def draw(self, arms: Sequence[Arm], seed: str) -> Arm:
        chooser = random.Random(seed)
        best, best_value = arms[0], -1.0
        for arm in arms:
            successes, failures = self.state.get(arm.label, [0, 0])
            value = chooser.betavariate(1 + successes, 1 + failures)
            if value > best_value:
                best, best_value = arm, value
        return best

    def update(self, arm: Arm, valid: int, total: int) -> None:
        successes, failures = self.state.setdefault(arm.label, [0, 0])
        self.state[arm.label] = [successes + valid, failures + total - valid]


def arm_by_label(label: str) -> Arm | None:
    hint, _, temperature = label.partition("@")
    try:
        arm = Arm(hint, float(temperature))
    except ValueError:
        return None
    return arm if hint in HINTS and arm.temperature in TEMPERATURES else None


# --- Scoring a prompt variant ----------------------------------------------------------------

# The fewest candidates of each label a split needs.
MIN_SET_SIZE = 12
# At most this many candidates of each label per set (dev and test each).
SET_SIZE = 30
DEV_GAIN = 0.03
DEV_PASS_TOLERANCE = 0.02
TEST_TOLERANCE = 0.02
TEST_PASS_TOLERANCE = 0.05
DUPLICATE_TOLERANCE = 0.05
# Two statements sharing this share of their words are one statement said twice.
DUPLICATE_JACCARD = 0.8
PROPOSALS_PER_RUN = 2
MAX_STRATEGY_CHARS = 1200
MIN_STRATEGY_CHARS = 60
EXAMPLES_SHOWN = 8


@dataclass(frozen=True)
class Labeled:
    """A candidate with a known label and the split it belongs to (by the hidden book)."""

    split: str  # "dev" or "test"
    positive: bool
    candidate: CandidateInput
    book: str


def split_of(book: str) -> str:
    return "dev" if int(sha256_text(book)[:8], 16) % 2 == 0 else "test"


def auc(positives: Sequence[float], negatives: Sequence[float]) -> float:
    """The chance that a positive scores above a negative (a tie counts one half)."""
    if not positives or not negatives:
        return 0.5
    wins = sum(1.0 if p > n else 0.5 if p == n else 0.0 for p in positives for n in negatives)
    return wins / (len(positives) * len(negatives))


_WORDS = re.compile(r"\w+", re.UNICODE)


def duplicate_rate(statements: Sequence[str]) -> float:
    """The share of statements that another one repeats."""
    words = [frozenset(_WORDS.findall(text.lower())) for text in statements]
    repeated = 0
    for index, first in enumerate(words):
        for second in words[:index]:
            union = first | second
            if union and len(first & second) / len(union) >= DUPLICATE_JACCARD:
                repeated += 1
                break
    return repeated / len(words) if words else 0.0


@dataclass(frozen=True)
class SetScore:
    auc: float
    pass_rate: float
    duplicates: float
    positives: int
    negatives: int

    def as_json(self) -> dict[str, float | int]:
        return {
            "auc": round(self.auc, 4),
            "pass_rate": round(self.pass_rate, 4),
            "duplicates": round(self.duplicates, 4),
            "positives": self.positives,
            "negatives": self.negatives,
        }

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> SetScore:
        return cls(
            float(value["auc"]),
            float(value["pass_rate"]),
            float(value["duplicates"]),
            int(value["positives"]),
            int(value["negatives"]),
        )


# One candidate's score: the mean plausibility over its samples, a sample that failed a check
# counting zero (the gate), so a variant is rewarded for being right and for passing the checks.
def pair_score(samples: Sequence[Sample]) -> float:
    return sum(sample.plausibility if sample.valid else 0 for sample in samples) / len(samples)


def score_set(
    results: Sequence[tuple[bool, Sequence[Sample]]],
) -> SetScore:
    positives = [pair_score(samples) for positive, samples in results if positive]
    negatives = [pair_score(samples) for positive, samples in results if not positive]
    every = [sample for _, samples in results for sample in samples]
    valid = [sample for sample in every if sample.valid]
    return SetScore(
        auc(positives, negatives),
        len(valid) / len(every) if every else 0.0,
        duplicate_rate([sample.statement for sample in valid]),
        len(positives),
        len(negatives),
    )


# A split is usable only with enough candidates of each label.
def enough(labeled: Sequence[Labeled]) -> bool:
    positives = sum(1 for item in labeled if item.positive)
    return positives >= MIN_SET_SIZE and len(labeled) - positives >= MIN_SET_SIZE


def better_on_dev(current: SetScore, new: SetScore) -> bool:
    return (
        new.auc >= current.auc + DEV_GAIN
        and new.pass_rate >= current.pass_rate - DEV_PASS_TOLERANCE
        and new.duplicates <= current.duplicates + DUPLICATE_TOLERANCE
    )


def not_worse_on_test(current: SetScore, new: SetScore) -> bool:
    return (
        new.auc >= current.auc - TEST_TOLERANCE
        and new.pass_rate >= current.pass_rate - TEST_PASS_TOLERANCE
    )


# --- The proposal ----------------------------------------------------------------------------


def tune_prompt() -> str:
    return TUNE_PROMPT_PATH.read_text(encoding="utf-8").strip()


def tune_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {"strategy": {"type": "string"}},
        "required": ["strategy"],
        "additionalProperties": False,
    }


# What the model reads to rewrite the section: the current text, its dev scores and the answers
# that failed the checks, with the reason of each.
def tune_message(
    strategy: str, dev: SetScore, failures: Mapping[str, int], examples: Sequence[str]
) -> str:
    lines = [
        "Current strategy section:",
        strategy,
        "",
        f"Dev set: AUC {dev.auc:.3f} (0.5 = no better than chance), "
        f"{dev.pass_rate:.0%} of the answers passed the checks, "
        f"{dev.positives} pairs a hidden book states, {dev.negatives} pairs no book states.",
        "Failed checks: "
        + (", ".join(f"{reason} {count}" for reason, count in sorted(failures.items())) or "none"),
    ]
    if examples:
        lines += ["", "Examples of answers that failed:", *examples[:EXAMPLES_SHOWN]]
    return "\n".join(lines)


# Typographic characters a model likes to write, in their plain ASCII form (the section is ASCII).
_TYPOGRAPHY = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "–": "-",
        "—": "-",
        "…": "...",
        " ": " ",
    }
)
_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")


# The proposal's lines in the shape of the section: every list item starts with "- ".
def normalize_strategy(text: str) -> str:
    text = text.translate(_TYPOGRAPHY)
    return "\n".join(
        _BULLET.sub("- ", line) if _BULLET.match(line) else line.rstrip()
        for line in text.strip().splitlines()
    )


def parse_strategy(content: str) -> str | None:
    try:
        data = json.loads(content)
    except ValueError:
        return None
    value = data.get("strategy") if isinstance(data, dict) else None
    return normalize_strategy(value) if isinstance(value, str) else None


# A proposal is refused with its reason, or None when it may be tried. Only the strategy section
# changes (the immutable one is not in the text), and a text already tried is not tried again.
def refuse_strategy(text: str, tried: Sequence[str]) -> str | None:
    if not MIN_STRATEGY_CHARS <= len(text) <= MAX_STRATEGY_CHARS:
        return "length"
    if not text.isascii():
        return "not_ascii"
    if "{" in text or "}" in text:
        return "braces"
    key = " ".join(text.split()).lower()
    if any(key == " ".join(other.split()).lower() for other in tried):
        return "repeat"
    return None
