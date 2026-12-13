"""Which sources a request may show (plan 2026-12-13, D2, D9): the only definition of the safe ones.

The scope travels in a ContextVar, like the language. The web app sets "safe" for everyone but the
administrator; scripts and level builds keep the default "full", so no level ever loses a source.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

SourceScope = Literal["full", "safe"]

# The folders of relative_path / source_relative_path everyone with access may see. When the index
# has none of them nothing is visible, never everything.
SAFE_FOLDERS: tuple[str, ...] = ("ro/Surse sigure/", "en/Safe/")

# The most characters of one fragment, its heading included, shown outside the full scope (A2).
EXCERPT_CHARS = 300

_scope: ContextVar[SourceScope] = ContextVar("source_scope", default="full")


def current_scope() -> SourceScope:
    return _scope.get()


def restricted() -> bool:
    return _scope.get() != "full"


@contextmanager
def source_scope(scope: SourceScope) -> Iterator[None]:
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)


def is_visible(path: str) -> bool:
    return not restricted() or path.startswith(SAFE_FOLDERS)


def visible_sql(column: str) -> str:
    """The same rule as an SQL condition over a path column; TRUE in the full scope. `column` is a
    name written in the code, never a value."""
    if not restricted():
        return "TRUE"
    return "(" + " OR ".join(f"starts_with({column}, '{folder}')" for folder in SAFE_FOLDERS) + ")"
