"""The stop and retry signals of the learning levels' builds (scripts.build_knowledge and the
levels it starts): files the LLM host agent writes in the temp folder."""

from __future__ import annotations

import _thread
import threading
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


class StopWatch:
    """A level's long steps that never look at the stop file (reading and validating the graph,
    the evaluation, choosing the candidates: tens of minutes of Python loops) still end on the
    admin's stop: between start() and end() a thread looks at the file every `seconds` and, once
    it appears, interrupts the main thread like Ctrl+C, which the level handles as a stop
    (KeyboardInterrupt). Not for a step that runs a child process it must end itself."""

    def __init__(self, stop: StopSignal | None, seconds: float = 1.0) -> None:
        self._stop = stop
        self._seconds = seconds
        self._ended: threading.Event | None = None

    def start(self) -> None:
        if self._stop is None or self._ended is not None:
            return
        ended = self._ended = threading.Event()
        stop, seconds = self._stop, self._seconds

        def watch() -> None:
            while not ended.wait(seconds):
                if stop.requested():
                    _thread.interrupt_main()
                    return

        threading.Thread(target=watch, name="stop-watch", daemon=True).start()

    def end(self) -> None:
        if self._ended is not None:
            self._ended.set()
            self._ended = None
