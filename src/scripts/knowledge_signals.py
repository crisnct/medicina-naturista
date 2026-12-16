"""The stop and retry signals of the learning levels' builds (scripts.build_knowledge and the
levels it starts): files the LLM host agent writes in the temp folder."""

from __future__ import annotations

from pathlib import Path

# The file whose appearance stops the build, in the temp folder unless --stop-file names one; the
# host agent writes it (same user, same temp folder), so a build started by hand stops on the app's
# "stop all" too.
STOP_FILE_NAME = "medicina-knowledge-build.stop"
# The host agent writes it when the admin answers "retry" in the learning window (level 6 waiting
# for GPU memory before its KGE training), next to the stop file.
RETRY_FILE_NAME = "medicina-knowledge-build.retry"
STOPPED_EXIT = 130


class BuildStopped(Exception):
    """The stop file appeared: the admin stopped the build or a local report paused it."""


class StopSignal:
    """A stop is the stop file written after this build started: a file already there (a stop
    meant for an earlier build, which Windows may refuse to delete while another process such as
    the virus scanner holds it) is ignored, so the build never has to delete it."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._baseline = self._stamp()

    def _stamp(self) -> int | None:
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return None

    def requested(self) -> bool:
        stamp = self._stamp()
        return stamp is not None and stamp != self._baseline

    # The host agent writes "pause" for a local report's pause, "yield" when the loop of level 7
    # gives its place to another level (it comes back after it) and "stop" for the admin's stop.
    def is_pause(self) -> bool:
        return self._reason() == "pause"

    def is_yield(self) -> bool:
        return self._reason() == "yield"

    def _reason(self) -> str:
        try:
            lines = self.path.read_text(encoding="ascii").splitlines()
            return lines[0].strip() if lines else ""
        except OSError:
            return ""


class RetrySignal(StopSignal):
    """The admin's "retry" (the retry file written after this build started); each one is taken
    once, so the next write is a new retry."""

    def take(self) -> bool:
        if not self.requested():
            return False
        self._baseline = self._stamp()
        return True
