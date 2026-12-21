"""The excerpt of a fragment shown outside the full source scope (plan 2026-12-13, A2).

A fragment gives at most EXCERPT_CHARS characters, its heading included: the passage around its
first highlight, else its beginning, cut at words, with "…" where text is missing. Offsets are
Unicode code points over the displayed text (whitespace collapsed), the same for every view, so a
session can keep one span per fragment and always show that one (SessionStore.keep_excerpts).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from backend.core.source_scope import EXCERPT_CHARS

ELLIPSIS = "…"
# A long heading is cut too, so that the text always keeps a useful part of the limit.
HEADING_CHARS = 180

Mark = dict[str, Any]
Span = tuple[int, int]
# Takes the spans chosen now by fragment key, returns the ones the session keeps for those keys.
KeepExcerpts = Callable[[Mapping[str, Span]], Mapping[str, Span]]


# The key of a fragment is its displayed text, so the same text found in two views is one fragment.
def fragment_key(shown: str) -> str:
    return hashlib.sha256(shown.encode("utf-8")).hexdigest()[:32]


def flatten(text: str, marks: Sequence[Mapping[str, Any]]) -> tuple[str, list[Mark]]:
    """The displayed text, its runs of whitespace collapsed, and the marks moved onto it."""
    shown: list[str] = []
    # positions[i]: where the i-th character of `text` starts in the displayed text.
    positions: list[int] = []
    for character in text:
        blank = character.isspace()
        if blank and (not shown or shown[-1] == " "):
            positions.append(max(len(shown) - 1, 0) if shown else 0)
            continue
        positions.append(len(shown))
        shown.append(" " if blank else character)
    if shown and shown[-1] == " ":
        shown.pop()
    length = len(shown)
    positions.append(length)
    moved = []
    for mark in marks:
        start = min(positions[mark["start"]], length)
        end = min(positions[mark["end"] - 1] + 1, length) if mark["end"] > mark["start"] else start
        if end > start:
            moved.append({**mark, "start": start, "end": end})
    return "".join(shown), moved


# The last word boundary at or before `end`, unless the piece is one long word.
def _cut_end(text: str, start: int, end: int) -> int:
    if end >= len(text) or text[end] == " ":
        return min(end, len(text))
    space = text.rfind(" ", start, end)
    return space if space > start else end


def choose(text: str, marks: Sequence[Mapping[str, Any]], room: int) -> Span:
    """The span shown of a displayed text, at most `room` characters with its ellipses."""
    if len(text) <= room:
        return 0, len(text)
    inside = max(room - 2 * len(ELLIPSIS), 1)
    anchor = min((int(mark["start"]) for mark in marks), default=0)
    # A quarter of the passage before the first highlight, so that it reads in context.
    start = max(0, min(anchor - inside // 4, len(text) - inside))
    if start > 0 and text[start - 1] != " ":
        space = text.find(" ", start, anchor)
        start = space + 1 if space >= 0 else anchor
    return start, _cut_end(text, start, min(start + inside, len(text)))


def cut(
    text: str, marks: Sequence[Mapping[str, Any]], span: Span, room: int
) -> tuple[str, list[Mark]]:
    """The excerpt of a kept span; `room` may be smaller than when the span was chosen."""
    start, end = span
    before = ELLIPSIS if start > 0 else ""
    if len(before) + end - start + (len(ELLIPSIS) if end < len(text) else 0) > room:
        end = _cut_end(text, start, start + max(room - len(before) - len(ELLIPSIS), 0))
    after = ELLIPSIS if end < len(text) else ""
    shift = len(before) - start
    kept = [
        {
            **mark,
            "start": max(mark["start"], start) + shift,
            "end": min(mark["end"], end) + shift,
        }
        for mark in marks
        if mark["start"] < end and mark["end"] > start
    ]
    return before + text[start:end] + after, kept


def limited_heading(
    heading: str, marks: Sequence[Mapping[str, Any]], limit: int = HEADING_CHARS
) -> tuple[str, list[Mark]]:
    shown, moved = flatten(heading, marks)
    return cut(shown, moved, (0, len(shown)), limit)


def limit_fragments(fragments: Sequence[dict[str, Any]], keep: KeepExcerpts) -> None:
    """Replaces, in place, the heading, text and highlights of a page's fragments (the product
    evidence, the index, the sources of a knowledge item) with their excerpts, marked `excerpt`."""
    prepared = []
    chosen: dict[str, Span] = {}
    for fragment in fragments:
        heading, heading_marks = limited_heading(fragment["heading"], fragment["headingHighlights"])
        fragment["heading"], fragment["headingHighlights"] = heading, heading_marks
        if fragment["text"] is None:  # no longer in the index
            continue
        room = EXCERPT_CHARS - len(heading)
        text, marks = flatten(fragment["text"], fragment["textHighlights"])
        key = fragment_key(text)
        chosen.setdefault(key, choose(text, marks, room))
        prepared.append((fragment, key, text, marks, room))
    kept = keep(chosen) if chosen else {}
    for fragment, key, text, marks, room in prepared:
        fragment["text"], fragment["textHighlights"] = cut(text, marks, kept[key], room)
        fragment["excerpt"] = True


def limit_panel(
    entries: Sequence[dict[str, Any]], heading_lengths: Sequence[int], keep: KeepExcerpts
) -> None:
    """The same for the fragments of a search, whose `text` carries the heading in front: the
    first `heading_length` characters of the displayed text, then a space."""
    prepared = []
    chosen: dict[str, Span] = {}
    for entry, length in zip(entries, heading_lengths, strict=True):
        start = length + 1 if length else 0
        marks = entry["highlights"]
        heading, heading_marks = limited_heading(
            entry["text"][:length], [mark for mark in marks if mark["end"] <= length]
        )
        lead = heading + " " if heading else ""
        text = entry["text"][start:]
        text_marks = [
            {**mark, "start": mark["start"] - start, "end": mark["end"] - start}
            for mark in marks
            if mark["start"] >= start
        ]
        room = EXCERPT_CHARS - len(lead)
        key = fragment_key(text)
        chosen.setdefault(key, choose(text, text_marks, room))
        prepared.append((entry, key, lead, heading_marks, text, text_marks, room))
    kept = keep(chosen) if chosen else {}
    for entry, key, lead, heading_marks, text, text_marks, room in prepared:
        excerpt, shown_marks = cut(text, text_marks, kept[key], room)
        entry["text"] = lead + excerpt
        entry["highlights"] = heading_marks + [
            {**mark, "start": mark["start"] + len(lead), "end": mark["end"] + len(lead)}
            for mark in shown_marks
        ]
        entry["excerpt"] = True
