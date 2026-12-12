"""Validated languages and isolated execution scopes; no process-wide mutable locale."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Literal, cast

Language = Literal["ro", "en"]
LANGUAGES: tuple[Language, ...] = ("ro", "en")
# Level 1's rankings (tops, scores, warnings, evidence) are built from the Romanian index only and
# read by both languages (plan 2026-12-11, P2): English shows the aligned English fragments.
RANKING_LANGUAGE: Language = "ro"
_language: ContextVar[Language] = ContextVar("application_language", default="ro")


def validate_language(value: str) -> Language:
    if value not in LANGUAGES:
        raise ValueError("INVALID_LANGUAGE")
    return cast(Language, value)


def current_language() -> Language:
    return _language.get()


@contextmanager
def language_scope(language: Language) -> Iterator[None]:
    token = _language.set(validate_language(language))
    try:
        yield
    finally:
        _language.reset(token)


# A prompt's English variant sits next to it, with `_en` before the extension.
def prompt_path(path: Path, language: Language | None = None) -> Path:
    selected = validate_language(language or current_language())
    return path if selected == "ro" else path.with_name(f"{path.stem}_en{path.suffix}")


def read_prompt(path: Path, language: Language | None = None) -> str:
    return prompt_path(path, language).read_text(encoding="utf-8").strip()
