"""What the builds of the facts, dossiers, themes and links share while they run (plan C13): the
stop, the speed the page's time left reads, the progress of the preparation and the index windows
kept on disk."""

from __future__ import annotations

import hashlib
import logging
import os
import pickle
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from backend.core.learning import RECENT_UNITS, SPEED_SAMPLE_UNITS, blended_speed, update_speed

if TYPE_CHECKING:
    from backend.ai.knowledge_catalog_linker import CatalogLinker
    from backend.ai.knowledge_lbd import NamedWindow
    from backend.ai.knowledge_repository import Fragment, KnowledgeRepository
    from backend.core.language import Language
    from backend.core.learning import Level
    from scripts.knowledge_signals import StopSignal

logger = logging.getLogger("naturist.knowledge")


class StoppableBuild:
    """A level's build that stops once the stop file appears: it marks the run "stopping" once and
    then finishes what it has under way. The dataclass that inherits it holds the attributes."""

    LEVEL: ClassVar[Level]
    # What the build counts, for the log ("fragments", "dossiers").
    UNITS: ClassVar[str]
    repository: KnowledgeRepository
    language: Language
    run_id: int
    counters: dict[str, Any]
    units_done: int
    units_total: int
    stop: StopSignal | None
    stopping: bool

    def _stop_requested(self) -> bool:
        if self.stopping or self.stop is None or not self.stop.requested():
            return self.stopping
        self.stopping = True
        logger.info(
            "knowledge_stop_requested language=%s level=%s run=%s %s=%s/%s",
            self.language,
            self.LEVEL,
            self.run_id,
            self.UNITS,
            self.units_done,
            self.units_total,
        )
        self.repository.set_status(self.run_id, "stopping", self.counters)
        return True


@dataclass
class UnitSpeed:
    """The speed a build saves in its counters with the progress, where the app's time left reads
    it. `seconds_per_unit` is a moving average over samples of SPEED_SAMPLE_UNITS units sent to the
    model; a sample starts once the model serves (`start`), so neither the server's start nor a
    pause enters it. `seconds_per_fragment` (the name the popup reads for every level) is the share
    of the last RECENT_UNITS units answered at once (cache or skip) at their measured time, the rest
    at the model's speed: a rerun from the cache shows minutes, a resumed run past its cached units
    the model's hours, not an average of both."""

    counters: dict[str, Any]
    # Whether each sample is counted in `speed_samples` (the facts).
    count_samples: bool = False
    model_units: int = 0
    # When the first sample started, None before the model served.
    first_start: float | None = None
    _mark: tuple[float, int] | None = None
    _cached_units: int = 0
    _cached_seconds: float = 0.0
    _recent: deque[bool] = field(default_factory=lambda: deque(maxlen=RECENT_UNITS))

    @property
    def started(self) -> bool:
        return self._mark is not None

    def start(self) -> None:
        self._mark = (time.monotonic(), self.model_units)
        if self.first_start is None:
            self.first_start = self._mark[0]

    # One unit done: `asked` when it needed the model.
    def unit(self, asked: bool) -> None:
        self._recent.append(not asked)
        if asked:
            self.model_units += 1
            self._sample()
        speed = self.counters.get("seconds_per_unit")
        model = float(speed) if isinstance(speed, (int, float)) else None
        fast = self._cached_seconds / self._cached_units if self._cached_units else 0.0
        blended = blended_speed(self._recent, fast, model)
        if blended is not None:
            self.counters["seconds_per_fragment"] = round(blended, 3)

    # The time of a unit answered at once, taken up at `began`.
    def cached(self, began: float) -> None:
        self._cached_units += 1
        self._cached_seconds += time.monotonic() - began

    def _sample(self) -> None:
        if self._mark is None:
            return
        started, done = self._mark
        units = self.model_units - done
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
        if self.count_samples:
            self.counters["speed_samples"] = int(self.counters.get("speed_samples", 0)) + 1
        self._mark = (now, self.model_units)


class Preparing:
    """The step a run's preparation is at and what it has done of it, written for the popup while
    no unit is counted yet: a new step and a finished one at once, the rest every `seconds`. Only
    the counters change: a resumed run keeps its units meanwhile. `marks` holds when each step
    began, for its seconds in the counters."""

    def __init__(
        self,
        repository: KnowledgeRepository,
        run_id: int,
        counters: dict[str, Any],
        seconds: float,
    ) -> None:
        self.repository = repository
        self.run_id = run_id
        self.counters = counters
        self.seconds = seconds
        self.marks: list[tuple[str, float]] = []
        self._reported = 0.0

    def __call__(self, step: str, done: int = 0, total: int = 0) -> None:
        now = time.monotonic()
        if not self.marks or self.marks[-1][0] != step:
            self.marks.append((step, now))
        if (
            step == self.counters.get("preparing_step")
            and done < total
            and now - self._reported < self.seconds
        ):
            return
        self._reported = now
        self.counters.update(preparing_step=step, preparing_done=done, preparing_total=total)
        self.repository.set_status(self.run_id, "running", self.counters)

    def step(self, name: str) -> Callable[[int, int], None]:
        return lambda done, total: self(name, done, total)


# The index windows that name a product and a condition (knowledge_lbd.named_windows) took an
# hour on 23,000 fragments once the names were also found by their first letters (plan P22), at
# every start of the links and the dreams. A start whose fragments, catalog and code are the same
# reads them from here instead. Bump WINDOWS_VERSION whenever a change alters what named_windows
# finds: knowledge_lbd (named_windows, _PrefixNames), knowledge_facts.split_windows,
# knowledge_link_validation (mentions, normalized, MIN_SHORT_FORM), knowledge_text's letter limits or
# the linker's terms_in. Comments and refactors need none.
WINDOWS_VERSION = 1
WINDOWS_CACHE_DIR = Path(__file__).resolve().parents[2] / "var" / "windows"
# The newest windows kept (one per index and catalog a start read).
WINDOWS_CACHE_KEEP = 3


# The key of what named_windows reads: every field of the linker and every fragment's text, section
# path and books, in order. Sets and mappings are sorted, since their order changes between
# processes and the key must not.
def windows_key(fragments: Sequence[Fragment], linker: CatalogLinker) -> str:
    digest = hashlib.sha256(f"windows-{WINDOWS_VERSION}".encode())
    linked = [
        sorted(linker.terms.items()),
        sorted((key, sorted(names.items())) for key, names in linker.display.items()),
        sorted(linker.acronyms.items()),
        linker.longest,
        sorted(linker.categories.items()),
        list(linker.dropped),
        sorted(linker.names.items()),
        sorted(linker.generic),
    ]
    digest.update(repr(linked).encode("utf-8"))
    for fragment in fragments:
        books = sorted({location.source_relative_path for location in fragment.locations})
        digest.update(repr((fragment.text_sha256, fragment.heading, books)).encode("utf-8"))
    return digest.hexdigest()


def cached_named_windows(
    fragments: Sequence[Fragment],
    linker: CatalogLinker,
    progress: Callable[[int, int], None] | None = None,
    cache_dir: Path = WINDOWS_CACHE_DIR,
) -> list[NamedWindow]:
    """named_windows, read from the disk when the same fragments, catalog and code were linked
    before, else linked and written there (the oldest beyond WINDOWS_CACHE_KEEP removed)."""
    from backend.ai.knowledge_lbd import named_windows

    key = windows_key(fragments, linker)
    path = cache_dir / f"{key}.pickle"
    try:
        with path.open("rb") as file:
            found: list[NamedWindow] = pickle.load(file)
        os.utime(path)
        if progress is not None:
            progress(len(fragments), len(fragments))
        logger.info("windows_cached key=%s windows=%s", key[:12], len(found))
        return found
    except FileNotFoundError:
        pass
    except (OSError, pickle.UnpicklingError, EOFError, AttributeError, ValueError) as exc:
        logger.warning("windows_cache_unreadable key=%s type=%s", key[:12], type(exc).__name__)
    found = named_windows(fragments, linker, progress)
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(".partial")
        with partial.open("wb") as file:
            pickle.dump(found, file, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(partial, path)
        kept = sorted(cache_dir.glob("*.pickle"), key=lambda item: item.stat().st_mtime)
        for old in kept[: max(0, len(kept) - WINDOWS_CACHE_KEEP)]:
            old.unlink(missing_ok=True)
        logger.info("windows_saved key=%s windows=%s", key[:12], len(found))
    except OSError as exc:
        logger.warning("windows_cache_not_written key=%s type=%s", key[:12], type(exc).__name__)
    return found
