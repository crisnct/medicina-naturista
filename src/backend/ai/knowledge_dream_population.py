"""The dreams' population, tournament and evolution (plan 5.5, stage F3, plan 2026-12-12): the
members and their Elo, the dedup against the archive, the parents' seeds, the bandit over strategy x
temperature, the tournament's pairs and scores, and the saturation of the new hypotheses.

Pure functions; the settings that are part of the level's hash stay in knowledge_dreams."""

from __future__ import annotations

import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.ai.knowledge_dreams import (
    ARM_TEMPERATURES,
    DEDUP_COSINE,
    DEDUP_SAME_PRODUCTS,
    ELO_K,
    ELO_START,
    EXPLORATION_FLOOR,
    PARENT_MAX_CHILDREN,
    PLACEMENT_MATCHES,
    STRATEGIES,
    TOP_SHARE,
    Block,
    Seed,
    SeedInputs,
    key_blocks,
)

# The working population (what the tournament and the parents draw from) is capped by Elo; every
# hypothesis since the last reset stays in the archive, which the dedup and the publication read
# (plan 2026-12-12, C1-C2, H2).
POPULATION_MAX = 300


# Saturation (plan 5.6): new plausible hypotheses per hour over this window, against the first
# hour's rate; the threshold is provisional until F7.
SATURATION_WINDOW_SECONDS = 3 * 3600


SATURATION_SHARE = 0.05


# An epoch (plan 7.2, D3): a run of the dreams closes and is published after this long.
EPOCH_HOURS = 4


EPOCH_SECONDS = EPOCH_HOURS * 3600


@dataclass
class Member:
    """One hypothesis of the run's population: what the seeds, the tournament and the dedup read."""

    item_id: int
    kind: str
    statement: str
    products: tuple[str, ...]
    conditions: tuple[str, ...]
    verdict: str
    strategy: str
    vector: np.ndarray
    elo: float = ELO_START
    seen: int = 1
    # The tournament matches it played (H1) and the seeds it gave as a parent (C1).
    matches: int = 0
    children: int = 0
    # The structuring's own `usable` (C6: an unusable one is never a parent).
    usable: bool = True
    # In the working population; False once cut from it (it stays in the archive, H2).
    working: bool = True
    # Its item's input hash: the same in every epoch the archive is copied into, so the matches
    # name their opponents by it (plan 2026-12-15, P33).
    key: str = ""
    # The matches it played, kept on its item as `tournament`: the opponent's key, whether it was
    # A in the first order, both orders' winners and reasons, and its score (P33).
    games: list[dict[str, Any]] = field(default_factory=list)
    # Its placement ended before PLACEMENT_MATCHES, its rank already clear (X5, settle_members).
    settled: bool = False

    def __post_init__(self) -> None:
        # X5 (plan 2026-12-15): a hypothesis no cited fact anchors has no evidence to rank it on.
        # It stays in the archive, published unranked, and never plays nor becomes a parent.
        if not self.ranked:
            self.working = False

    @property
    def ranked(self) -> bool:
        return self.verdict != "unanchored"

    @property
    def placed(self) -> bool:
        return self.settled or self.matches >= PLACEMENT_MATCHES

    @property
    def opponents(self) -> set[str]:
        return {str(game.get("opponent")) for game in self.games}


def top_members(members: Sequence[Member], share: float = TOP_SHARE) -> list[Member]:
    """The best `share` of the placed, usable plausible ideas of the working population by Elo (at
    least one, when any), among those that may still be parents; the other placed ones evolve only
    when the run has no plausible one yet. Before its placement a member's Elo says nothing. A
    `safety_concern` carried from before N9 (plan 2026-12-15) is never a parent."""
    eligible = [
        m
        for m in members
        if m.working
        and m.placed
        and m.usable
        and m.kind != "safety_concern"
        and m.children < PARENT_MAX_CHILDREN
    ]
    ideas = [m for m in eligible if m.verdict == "plausible"] or eligible
    ranked = sorted(ideas, key=lambda m: -m.elo)
    return ranked[: max(1, int(len(ranked) * share))] if ranked else []


def population_seed(
    strategy: str, members: Sequence[Member], inputs: SeedInputs, rng: random.Random
) -> Seed | None:
    """A `mutate` or `crossover` seed from the population's best (plan 5.5), with the facts of the
    parents' keys numbered; None when the population is too small, so the caller falls back to the
    items of the links."""
    top = top_members(members)
    if strategy == "mutate" and top:
        member = rng.choice(top)
        blocks = [
            Block("Ipoteza de modificat", (member.statement,)),
            *key_blocks(inputs, [*member.products, *member.conditions], rng, 5),
        ]
        return Seed(
            "mutate-pop",
            "mutate",
            tuple(b for b in blocks if b.lines),
            tuple(sorted({*member.products, *member.conditions})),
            (member.key,),
        )
    if strategy == "crossover" and len(top) >= 2:
        first, second = rng.sample(top, 2)
        blocks = [
            Block("Ipoteza (A)", (first.statement,)),
            Block("Ipoteza (B)", (second.statement,)),
            *key_blocks(
                inputs,
                [*first.products, *first.conditions, *second.products, *second.conditions],
                rng,
                3,
            ),
        ]
        return Seed(
            "crossover-pop",
            "crossover",
            tuple(b for b in blocks if b.lines),
            tuple(
                sorted({*first.products, *first.conditions, *second.products, *second.conditions})
            ),
            (first.key, second.key),
        )
    return None


class DedupIndex:
    """Every statement vector written since the last reset, as one matrix (plan 2026-12-12, C2: the
    dedup compared only with the 300 of the working population, so the loop forgot what it wrote and
    225 pairs of run 77 on the same products were above DEDUP_SAME_PRODUCTS). Ideas on the same
    catalog products and the same conditions merge from DEDUP_SAME_PRODUCTS, ideas without a linked
    product from DEDUP_COSINE, ideas on different products or conditions never (plan 2026-12-15,
    D4: the same products for another condition is another idea). A member's `vector` becomes a
    view of its row, so each vector is held once (plan 2026-12-15, P34)."""

    def __init__(self) -> None:
        self._matrix = np.zeros((0, 0), dtype=np.float32)
        self._size = 0
        self._members: list[Member] = []
        self._group_ids: list[int] = []
        self._ids: dict[tuple[frozenset[str], frozenset[str]], int] = {}

    def __len__(self) -> int:
        return self._size

    def add(self, member: Member) -> None:
        vector = member.vector
        if not vector.size:
            return
        if self._size == 0 or self._matrix.shape[1] != vector.size:
            if self._size:
                return  # another embedding width: not comparable
            self._matrix = np.zeros((256, vector.size), dtype=np.float32)
        if self._size == self._matrix.shape[0]:
            grown = np.zeros((self._size * 2, vector.size), dtype=np.float32)
            grown[: self._size] = self._matrix
            self._matrix = grown
            # The members' views move to the new matrix, so the old one is freed.
            for row, held in enumerate(self._members):
                held.vector = grown[row]
        self._matrix[self._size] = vector
        member.vector = self._matrix[self._size]
        self._size += 1
        self._members.append(member)
        self._group_ids.append(self._group_id(member.products, member.conditions))

    # The idea's group: its products and conditions; -1 without a linked product.
    def _group_id(self, products: Sequence[str], conditions: Sequence[str]) -> int:
        if not products:
            return -1
        return self._ids.setdefault((frozenset(products), frozenset(conditions)), len(self._ids))

    def find(
        self, vector: np.ndarray, products: Sequence[str] = (), conditions: Sequence[str] = ()
    ) -> Member | None:
        if not vector.size or not self._size or self._matrix.shape[1] != vector.size:
            return None
        values = self._matrix[: self._size] @ vector
        ids = np.asarray(self._group_ids)
        if products:
            own_id = self._ids.get((frozenset(products), frozenset(conditions)), -2)
            thresholds = np.where(
                ids == -1, DEDUP_COSINE, np.where(ids == own_id, DEDUP_SAME_PRODUCTS, np.inf)
            )
        else:
            thresholds = np.full(self._size, DEDUP_COSINE)
        hits = np.flatnonzero(values >= thresholds)
        if not hits.size:
            return None
        return self._members[int(hits[np.argmax(values[hits])])]


def prune_population(members: Sequence[Member], limit: int = POPULATION_MAX) -> int:
    """The working population after a cut (C1): the placed members by Elo, then by matches played,
    up to `limit` with the unplaced ones, which are never cut. Returns how many left it."""
    working = [m for m in members if m.working]
    unplaced = [m for m in working if not m.placed]
    placed = sorted((m for m in working if m.placed), key=lambda m: (-m.elo, -m.matches))
    keep = max(0, limit - len(unplaced))
    for member in placed[keep:]:
        member.working = False
    return len(placed[keep:])


def settle_members(
    members: Sequence[Member], candidates: Sequence[Member], limit: int = POPULATION_MAX
) -> list[Member]:
    """The `candidates` in placement whose remaining placement matches can no longer carry them
    across a line as it stands (plan 2026-12-15, X5): above the parent line (the lowest Elo of
    top_members) or below the cut line (the Elo prune_population would keep the last placed member
    at). A match moves an Elo by less than ELO_K. Only after one match: before it the Elo says
    nothing. They are marked settled, placed from now on, and returned."""
    working = [m for m in members if m.working]
    top = top_members(working)
    parent_line = min(m.elo for m in top) if top else None
    placed = sorted((m.elo for m in working if m.placed), reverse=True)
    unplaced = sum(1 for m in working if not m.placed)
    # Once placed, a member keeps its place while fewer than `keep` placed ones stand above it.
    keep = limit - (unplaced - 1)
    cut_line = placed[keep - 1] if 1 <= keep <= len(placed) else None
    settled: list[Member] = []
    for member in candidates:
        if not member.working or member.placed or member.matches < 1:
            continue
        swing = (PLACEMENT_MATCHES - member.matches) * ELO_K
        above = parent_line is not None and member.elo - swing > parent_line
        below = cut_line is not None and member.elo + swing < cut_line
        if above or below:
            member.settled = True
            settled.append(member)
    return settled


@dataclass
class Arm:
    strategy: str
    temperature: float

    @property
    def label(self) -> str:
        return f"{self.strategy}@{self.temperature}"


def arms() -> list[Arm]:
    return [Arm(s, t) for s in STRATEGIES for t in ARM_TEMPERATURES]


@dataclass
class Bandit:
    """Thompson sampling over strategy x temperature (the mechanism of the links' bandit, E12b): a
    seed that ends as a new written hypothesis the tribunal labels `plausible`, whose
    product-condition pair is not already an item of the links nor one of the hypotheses gathered
    since the last reset (plan 2026-12-12, C5), is a success, any other a failure (D11: the label
    steers the effort, it refuses nothing; the condition on the links is the admin's, 2026-12-09). EXPLORATION_FLOOR keeps
    every strategy drawn. The state lives in the run's counters (plan 9.1) and starts the next
    run; each new epoch keeps BANDIT_DECAY of the counts (P34)."""

    state: dict[str, list[float]]

    @classmethod
    def from_counters(cls, value: object) -> Bandit:
        state: dict[str, list[float]] = {}
        if isinstance(value, dict):
            for label, pair in value.items():
                if (
                    isinstance(pair, list)
                    and len(pair) == 2
                    and all(isinstance(n, int | float) for n in pair)
                ):
                    state[str(label)] = [max(0.0, float(pair[0])), max(0.0, float(pair[1]))]
        return cls(state)

    def decay(self, factor: float) -> None:
        for label, (successes, failures) in self.state.items():
            self.state[label] = [round(successes * factor, 3), round(failures * factor, 3)]

    def draw(self, candidates: Sequence[Arm], rng: random.Random) -> Arm:
        best, best_value = candidates[0], -1.0
        for arm in candidates:
            successes, failures = self.state.get(arm.label, [0, 0])
            value = rng.betavariate(1 + successes, 1 + failures)
            if value > best_value:
                best, best_value = arm, value
        return best

    def update(self, arm: Arm, success: bool) -> None:
        successes, failures = self.state.setdefault(arm.label, [0.0, 0.0])
        self.state[arm.label] = [successes + int(success), failures + int(not success)]


def elo_update(winner_elo: float, loser_elo: float, score: float) -> tuple[float, float]:
    """`score` is the first player's result: 1 win, 0.5 draw, 0 loss."""
    expected = 1.0 / (1.0 + 10 ** ((loser_elo - winner_elo) / 400.0))
    change = ELO_K * (score - expected)
    return winner_elo + change, loser_elo - change


# The partners a member's opponent is chosen from: the closest by Elo, the same condition preferred.
PARTNER_WINDOW = 5


def tournament_pairs(
    members: Sequence[Member],
    rng: random.Random,
    limit: int,
    unplaced_only: bool = False,
) -> list[tuple[Member, Member]]:
    """Disjoint pairs of the working population (plan 2026-12-12, C1): the members with the fewest
    matches first (it played the tail of the ranking only, so 299 of the 300 carried into run 77
    never played), each against one of the PARTNER_WINDOW closest by Elo, the same condition
    preferred. `unplaced_only` pairs members still in placement (H1) with each other only (plan
    2026-12-15, X4: a placed partner played a match it did not need, 188 matches for about 70
    members instead of about 100). Two members that already met are not paired again (P33: at
    temperature 0 a replay repeats the verdict and counts it twice)."""
    working = [m for m in members if m.working]
    pool = sorted(working, key=lambda m: (m.matches, rng.random()))
    used: set[int] = set()
    pairs: list[tuple[Member, Member]] = []
    for first in pool:
        if len(pairs) >= limit:
            break
        if first.item_id in used or (unplaced_only and first.placed):
            continue
        others = [
            m
            for m in working
            if m.item_id != first.item_id
            and m.item_id not in used
            and not (unplaced_only and m.placed)
            and m.key not in first.opponents
            and first.key not in m.opponents
        ]
        if not others:
            continue
        window = sorted(others, key=lambda m: (abs(m.elo - first.elo), m.matches))[:PARTNER_WINDOW]
        same = [m for m in window if set(m.conditions) & set(first.conditions)]
        second = (same or window)[0]
        used.update({first.item_id, second.item_id})
        pairs.append((first, second))
    return pairs


def floor_strategies(drawn: Mapping[str, int], batch: int) -> list[str]:
    """The strategies a batch must draw first so that each holds EXPLORATION_FLOOR of the epoch's
    seeds once the batch is drawn (C5), one entry per seed owed."""
    total = sum(drawn.values()) + batch
    owed: list[str] = []
    for strategy in STRATEGIES:
        needed = int(np.ceil(EXPLORATION_FLOOR * total)) - int(drawn.get(strategy, 0))
        owed += [strategy] * max(0, needed)
    return owed[:batch]


def tournament_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "winner": {"type": "string", "enum": ["A", "B", "tie"]},
            "reason": {"type": "string"},
        },
        "required": ["winner", "reason"],
        "additionalProperties": False,
    }


def tournament_message(first: Member, second: Member) -> str:
    return f"Hypothesis A: {first.statement}\n\nHypothesis B: {second.statement}"


def tournament_score(forward: str, backward: str) -> float:
    """The first member's score from the judge asked in both orders (A=first, then A=second); two
    different verdicts are a draw (plan 5.5: a small model favours what it reads first)."""
    if forward == "A" and backward == "B":
        return 1.0
    if forward == "B" and backward == "A":
        return 0.0
    return 0.5


def match_result(forward: str, backward: str) -> str:
    """What the two orders of one match gave (plan 2026-12-15, D3): `decisive` when both name the
    same member, `split` when both name the same position (the order decided, not the members),
    `tie` when either answered a tie. Only `decisive` moves the Elo away from a draw."""
    if (forward, backward) in (("A", "B"), ("B", "A")):
        return "decisive"
    if forward == backward and forward in ("A", "B"):
        return "split"
    return "tie"


def saturation(new_times: Sequence[float], started: float, now: float) -> dict[str, Any]:
    """New hypotheses per hour over the last window, and against the first hour (plan 5.6)."""
    elapsed = max(1.0, now - started)
    window = min(elapsed, SATURATION_WINDOW_SECONDS)
    recent = sum(1 for t in new_times if t >= now - window)
    rate = round(recent / (window / 3600.0), 2)
    first_hour = sum(1 for t in new_times if t < started + 3600)
    first_rate = float(first_hour) if elapsed >= 3600 else None
    saturated = (
        first_rate is not None
        and elapsed >= 2 * 3600
        and first_rate > 0
        and rate < SATURATION_SHARE * first_rate
    )
    return {
        "new_per_hour": rate,
        "window_hours": round(window / 3600.0, 2),
        "first_hour_rate": first_rate,
        "saturated": saturated,
    }
