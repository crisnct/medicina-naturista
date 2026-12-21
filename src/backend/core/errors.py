"""Stable, non-sensitive application failures translated at the HTTP boundary."""


class ApplicationError(Exception):
    def __init__(
        self, code: str, message: str, status: int = 409, *, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retry_after = retry_after


class OperationCancelled(Exception):
    """A closed, superseded or timed-out operation must discard its result."""


class OperationTimedOut(OperationCancelled):
    """The operation's time budget ran out: a cancellation everywhere, except where a stop and a
    timeout must read differently (the rankings and the safety lists record it as a failure, plan 2026-12-15, P5)."""


class LocalModelBusy(Exception):
    """The memory a local model needs is held by a model in use (a running report, vllm-embed,
    vllm-translate); the chat waits and asks again."""


class ModelLoadRequired(Exception):
    """A local model must be loaded before this step, and the caller asked to load it itself
    (the chat says why the message waits); nothing was changed."""


class StudiesSkipped(Exception):
    """The user skipped the report's study check; the report is published without it."""
