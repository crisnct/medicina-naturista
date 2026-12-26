"""The studies of a build's hypotheses (plan 2026-12-26-studii-stiintifice-in-ipoteze), for the
links and the dreams: the pairs are asked while the level writes, the build waits for them at the
end of a run with its model still served, and the second check then has the GPU to itself."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any

from backend.ai.hypothesis_studies import StudyQueue, checked_item
from backend.ai.model_runtime import VllmRuntime
from backend.config import Settings
from backend.core.language import Language
from scripts.knowledge_model import KnowledgeModel
from scripts.knowledge_signals import StopSignal


def require_study_judge(settings: Settings, choice: str) -> None:
    """The studies are judged by the model the reports check them with, while the level's own is
    served: they must be one and the same."""
    if settings.study_validation_model != choice:
        raise RuntimeError(
            f"KNOWLEDGE_STUDIES_MODEL_MISMATCH: the studies are judged by "
            f"{settings.study_validation_model} (STUDY_VALIDATION_MODEL) and the level runs on "
            f"{choice}; set them to the same model or start the level without the studies"
        )


class BuildStudies:
    def __init__(
        self,
        settings: Settings,
        language: Language,
        stop: StopSignal | None,
        counters: dict[str, Any],
        publish: Callable[[], None],
    ) -> None:
        self._stop = stop
        self._counters = counters
        self._publish = publish
        self._queue = StudyQueue(settings, language, self._stopped)
        # A build runs on the host: the orchestrator is at its published port.
        self._runtime = VllmRuntime(
            replace(
                settings,
                llm_orchestrator_url=f"http://127.0.0.1:{settings.llm_orchestrator_host_port}",
            )
        )

    def _stopped(self) -> bool:
        return self._stop is not None and self._stop.requested()

    # An item as the level wrote it; only the hypotheses are checked, each counted once.
    def submit(self, item_id: int, kind: str, attributes: Mapping[str, Any]) -> None:
        if checked_item(kind, attributes):
            self._queue.submit(item_id, attributes)
            self._count()

    # Whether the figures changed: the caller's next progress writes them.
    def _count(self) -> bool:
        checked, total = self._queue.progress
        confirmed, to_confirm = self._queue.confirmations
        figures = {
            "studies_checked": checked,
            "studies_total": total,
            "studies_confirmed": confirmed,
            "studies_to_confirm": to_confirm,
        }
        changed = any(self._counters.get(name) != value for name, value in figures.items())
        self._counters.update(figures)
        return changed

    def _tick(self) -> None:
        if self._count():
            self._publish()

    # Runs `work` as a phase of its own, then gives the level's phase back.
    def _as_phase(self, phase: str, work: Callable[[], None]) -> None:
        previous = self._counters.get("phase")
        self._counters["phase"] = phase
        self._count()
        self._publish()
        try:
            work()
        finally:
            if previous is None:
                self._counters.pop("phase", None)
            else:
                self._counters["phase"] = previous
            self._count()
            self._publish()

    # Waits for what is left to ask and judge, which the level's model, still served, does.
    def wait(self) -> None:
        self._as_phase("studies", lambda: self._queue.finish(self._tick))

    # The second check, with the GPU to itself: the level's server leaves it meanwhile. A stop
    # abandons it; what was saved stays.
    def confirm(self, model: KnowledgeModel) -> None:
        if self._stopped():
            return
        self._as_phase(
            "confirming",
            lambda: self._queue.confirm(
                self._runtime,
                lambda: model.set_aside(self._stop),
                self._stopped,
                self._tick,
            ),
        )

    def close(self) -> None:
        self._queue.close()
