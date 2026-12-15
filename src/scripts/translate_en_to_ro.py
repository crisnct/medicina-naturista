#!/usr/bin/env python3
r"""Translate the English paragraphs of the Romanian corpus into Romanian (plan 2026-12-11, D1, F1.2).

The files of documents/ro hold English text (Walter Last, Grow Your Own Drugs, Herbal Antibiotics and
scattered paragraphs) that the Romanian index cannot match against Romanian names. Only the
paragraphs written in English are translated; every other paragraph is copied through. The original
English text stays in documents/en. The model is tencent/Hy-MT3-7B-FP8 on vLLM (compose profile
vllm-translate), asked through /v1/chat/completions with the model card's own prompts.

    list       the files with English paragraphs and whether documents/en has a file of that name
    translate  translated copies into --output, never touching documents/ro
    install    --output over documents/ro, each original first copied into --backup

Per segment (a paragraph, cut at line ends when long): the card's terminology prompt with the catalog
names found in it ("garlic translates to usturoi"); when the answer no longer names a product, the
name ladder of ai/product_name_translation.py (substitution, lost names hidden, all names hidden). A
translation is accepted only when its structural lines (headings, list items) agree, every digit string of the source is there
(or written in words) and no product is lost; otherwise the segment is translated again in halves,
and a segment that still fails stays English and is listed in the report. English names that the
catalog marks ambiguous (herb_translation_ambiguous_names) are left to the model. Accepted segments
are kept in --cache, so an interrupted run continues. Nothing leaves the machine.

    PYTHONPATH=src python -m scripts.translate_en_to_ro translate --output aiWork/en-ro-out
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import httpx
import psycopg

from backend.ai.conditions import _normalize
from backend.ai.herb_repository import read_herbs
from backend.ai.knowledge_facts import written_in
from backend.ai.product_name_translation import ProductNames
from backend.ai.query_terms import plain
from backend.config import Settings
from scripts.build_hybrid_index import normalize_text, read_markdown
from scripts.translate_ro_to_en import PersistentMap, format_duration

DEFAULT_MODEL = "hy-mt3"
DEFAULT_HOST = "http://127.0.0.1:8000"
# Requests in flight at once: the service's --max-num-seqs (docker-compose.yaml).
WORKERS = 12
# A segment is at most this long; longer paragraphs are cut at line ends, then at sentences.
MAX_SEGMENT_CHARS = 1800
MAX_TOKENS = 2048
# A paragraph needs this many letters to be worth a request.
MIN_LETTERS = 40
# Translated text this share of the source length, at least and at most (Romanian is longer).
MIN_RATIO = 0.5
MAX_RATIO = 2.5
# A rejected segment is translated again in halves down to this depth.
MAX_SPLIT_DEPTH = 2
DEFAULT_CACHE = Path.home() / ".cache" / "medicina-naturista" / "translate_english_paragraphs.jsonl"

# The prompts of the model card (the user message is the whole prompt).
PLAIN_PROMPT = (
    "Translate the following text into Romanian. Note that you should only output the "
    "translated result without any additional explanation:\n\n{text}"
)
TERMS_PROMPT = (
    "Reference the following translations:\n{terms}\n\nTranslate the following text into "
    "Romanian. Note that you must ONLY output the translated result without any additional "
    "explanation:\n\n{text}"
)
DELIMITERS_PROMPT = (
    "Please accurately translate the following text into Romanian.\nYou must retain the exact "
    "same number of delimiters in the translation. Strictly do not omit, escape, or translate "
    "these symbols, and pay close attention to their placement.\n\n{text}"
)

_SEPARATOR = re.compile(r"(\n[ \t]*\n\s*)")
_LETTERS = re.compile(r"[^\W\d_]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_PLACEHOLDER = re.compile(r"\[\[(\d+)\]\]")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# Numbers up to twenty are often written in words by a translator; plain() forms, no diacritics.
_NUMBER_WORDS = {
    1: ("un", "o", "unu", "una", "unei", "unui", "intai", "prima", "primul", "singur", "singura"),
    2: ("doi", "doua", "doilea", "dubla", "dublu", "ambele", "amandoi"),
    3: ("trei", "treia", "treilea", "treime", "triplu"),
    4: ("patru", "patrulea", "sfert"),
    5: ("cinci", "cincilea"),
    6: ("sase", "saselea"),
    7: ("sapte", "saptelea"),
    8: ("opt", "optulea"),
    9: ("noua", "noualea"),
    10: ("zece", "zecea", "zecelea"),
    11: ("unsprezece",),
    12: ("doisprezece", "douasprezece", "duzina"),
    13: ("treisprezece",),
    14: ("paisprezece", "patrusprezece"),
    15: ("cincisprezece",),
    16: ("saisprezece",),
    17: ("saptesprezece",),
    18: ("optsprezece",),
    19: ("nouasprezece",),
    20: ("douazeci",),
}
_HALF_WORDS = ("jumatate", "jumatati", "sfert", "treime")


def _numbers(text: str) -> Counter[str]:
    return Counter(re.sub(r"[.,]", "", match) for match in _NUMBER.findall(text))


# Whether the translation keeps every digit string of the source (a small one may be in words).
def digits_kept(source: str, answer: str) -> bool:
    missing = _numbers(source) - _numbers(answer)
    if not missing:
        return True
    words = set(re.findall(r"[^\W_]+", plain(answer)))
    for digits in missing:
        if not digits.isdigit() or int(digits) > 20:
            return False
        if not words.intersection(_NUMBER_WORDS.get(int(digits), ()) + _HALF_WORDS):
            return False
    return True


def _lines(text: str) -> int:
    return sum(1 for line in text.split("\n") if line.strip())


# Lines that carry Markdown structure (headings, list items, quotes, table rows). Text from a PDF
# is broken in the middle of sentences and a translation joins those lines, so only these must
# keep their number.
_STRUCTURE = re.compile(r"^\s*(?:#{1,6}\s|[-*+]\s|\d{1,3}[.)]\s|>|\|)")


def _structure(text: str) -> int:
    return sum(1 for line in text.split("\n") if _STRUCTURE.match(line))


def english_paragraph(paragraph: str) -> bool:
    """A paragraph worth translating: enough letters, written in English."""
    if len(_LETTERS.findall(paragraph)) < MIN_LETTERS or paragraph.lstrip().startswith("```"):
        return False
    return not written_in(paragraph, "ro")


def split_document(text: str) -> list[tuple[bool, str]]:
    """The document as (is it English, text) pieces whose concatenation is the document."""
    pieces = _SEPARATOR.split(text)
    return [
        (index % 2 == 0 and english_paragraph(piece), piece) for index, piece in enumerate(pieces)
    ]


def _cut(text: str, limit: int) -> list[str]:
    """`text` cut into pieces of at most `limit` characters, at line ends, then at sentences."""
    if len(text) <= limit:
        return [text]
    pieces: list[str] = []
    current = ""
    for line in text.split("\n"):
        for part in _fit(line, limit):
            if current and len(current) + 1 + len(part) > limit:
                pieces.append(current)
                current = part
            else:
                current = f"{current}\n{part}" if current else part
    if current:
        pieces.append(current)
    return pieces


def _fit(line: str, limit: int) -> list[str]:
    if len(line) <= limit:
        return [line]
    parts: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(line):
        while len(sentence) > limit:
            parts.append(sentence[:limit])
            sentence = sentence[limit:]
        if current and len(current) + 1 + len(sentence) > limit:
            parts.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}" if current else sentence
    if current:
        parts.append(current)
    return parts


def _halves(text: str) -> list[str] | None:
    """Two halves of a segment cut where a line or sentence ends, or None when it is too short."""
    if len(text) < 2 * 80:
        return None
    lines = text.split("\n")
    if len(lines) > 1:
        middle = len(lines) // 2
        return ["\n".join(lines[:middle]), "\n".join(lines[middle:])]
    sentences = _SENTENCE_END.split(text)
    if len(sentences) > 1:
        middle = len(sentences) // 2
        return [" ".join(sentences[:middle]), " ".join(sentences[middle:])]
    return None


def _ambiguous_names(connection: psycopg.Connection) -> frozenset[str]:
    return frozenset(
        _normalize(name)
        for (name,) in connection.execute(
            "SELECT name FROM herb_translation_ambiguous_names"
        ).fetchall()
    )


class TranslationCancelled(Exception):
    """The run was stopped: the segments in flight send no further request."""


class Translator:
    def __init__(
        self, client: httpx.Client, model: str, names: ProductNames, cache: PersistentMap
    ) -> None:
        self._client = client
        self._model = model
        self._names = names
        self._cache = cache
        self._lock = threading.Lock()
        self.requests = 0
        self.completion_tokens = 0
        self.failed: list[dict[str, object]] = []
        self.accepted = 0
        # Segments answered from the cache, without a request.
        self.cached = 0
        self._cancelled = threading.Event()

    # A segment may take a dozen requests (the name ladder, the halves), so a stop that waited for
    # the segments in flight took over a minute.
    def cancel(self) -> None:
        self._cancelled.set()

    def _ask(self, prompt: str) -> str | None:
        if self._cancelled.is_set():
            raise TranslationCancelled()
        response = self._client.post(
            "/v1/chat/completions",
            json={
                "model": self._model,
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": MAX_TOKENS,
                "temperature": 0,
            },
        )
        response.raise_for_status()
        body = response.json()
        with self._lock:
            self.requests += 1
            self.completion_tokens += body["usage"]["completion_tokens"]
        choice = body["choices"][0]
        if choice["finish_reason"] == "length":
            return None
        return (choice["message"]["content"] or "").strip() or None

    def _sound(self, source: str, answer: str | None) -> bool:
        if answer is None:
            return False
        ratio = len(answer) / max(len(source), 1)
        return (
            _structure(answer) == _structure(source)
            and ("\n\n" in source or "\n\n" not in answer)
            and (len(source) < 40 or MIN_RATIO <= ratio <= MAX_RATIO)
            and digits_kept(source, answer)
        )

    # One request of the ladder: the text with its names written, or hidden as [[n]].
    def _send(self, source: str):
        def send(text: str, values: list[str]) -> str | None:
            answer = self._ask((DELIMITERS_PROMPT if values else PLAIN_PROMPT).format(text=text))
            if answer is None:
                return None
            if {int(number) for number in _PLACEHOLDER.findall(answer)} != set(range(len(values))):
                return None
            restored = _PLACEHOLDER.sub(lambda match: values[int(match.group(1))], answer)
            return restored if self._sound(source, restored) else None

        return send

    def _segment(self, text: str) -> str | None:
        replacements, _left = self._names.find(text)
        terms: dict[str, str] = {}
        for item in replacements:
            if item.local:
                terms.setdefault(text[item.start : item.end].lower(), item.local)
        if terms:
            lines = "\n".join(
                f"{source} translates to {target}" for source, target in terms.items()
            )
            answer = self._ask(TERMS_PROMPT.format(terms=lines, text=text))
        else:
            answer = self._ask(PLAIN_PROMPT.format(text=text))
        if self._sound(text, answer) and not (
            answer is not None and self._names.missing(answer, replacements)
        ):
            return answer
        # The glossary answer lost a name or broke a check: the ladder, which also re-checks.
        return self._names.translate(text, self._send(text)).text

    def translate(self, text: str, source: str, depth: int = 0) -> str | None:
        key = hashlib.sha256(f"{self._model}\n{text}".encode()).hexdigest()
        cached = self._cache.get(key)
        if cached is not None:
            with self._lock:
                self.cached += 1
            return cached
        result = self._segment(text)
        if result is None and depth < MAX_SPLIT_DEPTH and (halves := _halves(text)):
            parts = [self.translate(half, source, depth + 1) for half in halves]
            if all(part is not None for part in parts):
                joiner = "\n" if "\n" in text and _lines(text) > 1 else " "
                result = joiner.join(part for part in parts if part is not None)
        if result is None:
            with self._lock:
                self.failed.append({"file": source, "chars": len(text), "start": text[:60]})
            return None
        self._cache.put(key, result)
        with self._lock:
            self.accepted += 1
        return result


# The catalog's names for this direction; reads the database, so a run loads them once.
def load_names(settings: Settings) -> ProductNames:
    with psycopg.connect(settings.database_url) as connection:
        return ProductNames(read_herbs(connection), "en", skip=_ambiguous_names(connection))


def english_letters(text: str) -> tuple[int, int]:
    """Letters in the English paragraphs, and in all the paragraphs long enough to be judged."""
    english = judged = 0
    for index, piece in enumerate(_SEPARATOR.split(text)):
        letters = len(_LETTERS.findall(piece)) if index % 2 == 0 else 0
        if letters >= MIN_LETTERS and not piece.lstrip().startswith("```"):
            judged += letters
            english += letters if english_paragraph(piece) else 0
    return english, judged


# `on_characters` hears the length of every finished segment, and 0 about once a second while none
# finishes; an exception it raises gives up the segments not sent yet.
def translate_document(
    text: str,
    source: str,
    translator: Translator,
    *,
    limit_paragraphs: int = 0,
    on_characters: Callable[[int], None] | None = None,
) -> tuple[str, int]:
    """The text with its English paragraphs translated, and how many paragraphs were sent.

    A segment no answer was accepted for stays English and is listed in `translator.failed`.
    """
    pieces = split_document(text)
    english = [index for index, (is_english, _) in enumerate(pieces) if is_english]
    if limit_paragraphs:
        english = english[:limit_paragraphs]
    segments = {index: _cut(pieces[index][1], MAX_SEGMENT_CHARS) for index in english}
    with ThreadPoolExecutor(WORKERS) as pool:
        futures = {
            pool.submit(translator.translate, segment, source): (index, number)
            for index, parts in segments.items()
            for number, segment in enumerate(parts)
        }
        pending = set(futures)
        try:
            while pending:
                done, pending = wait(pending, timeout=1.0, return_when=FIRST_COMPLETED)
                characters = 0
                for future in done:
                    index, number = futures[future]
                    characters += len(segments[index][number])
                    result = future.result()
                    if result is not None:
                        segments[index][number] = result
                if on_characters is not None:
                    on_characters(characters)
        except BaseException:
            translator.cancel()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    output = [
        "\n".join(segments[index]) if index in segments else piece
        for index, (_, piece) in enumerate(pieces)
    ]
    return "".join(output), len(english)


def _files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file() and path.suffix == ".md")


def _english_names(root: Path) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in _files(root):
        found.setdefault(path.name, []).append(path.relative_to(root).as_posix())
    return found


def list_files(settings: Settings, only: str) -> list[tuple[Path, int, int, int]]:
    """(file, English paragraphs, English characters, paragraphs) of each file with English text."""
    rows = []
    for path in _files(settings.documents_dir):
        if only and only not in path.as_posix():
            continue
        pieces = split_document(normalize_text(read_markdown(path)[0]))
        english = [piece for is_english, piece in pieces if is_english]
        if english:
            total = sum(1 for index, (_, piece) in enumerate(pieces) if index % 2 == 0 and piece)
            rows.append((path, len(english), sum(map(len, english)), total))
    return sorted(rows, key=lambda row: -row[2])


def command_list(settings: Settings, args: argparse.Namespace) -> int:
    pairs = _english_names(settings.documents_en_dir)
    rows = list_files(settings, args.only)
    print(
        f"{len(rows)} files, {sum(row[1] for row in rows)} English paragraphs, "
        f"{sum(row[2] for row in rows):,} characters"
    )
    for path, count, chars, total in rows:
        relative = path.relative_to(settings.documents_dir).as_posix()
        pair = "pair in documents/en" if path.name in pairs else "NO pair in documents/en"
        print(f"{chars:>10,} chars  {count:>4}/{total:<4} paragraphs  {pair}  {relative}")
    return 0


def command_translate(settings: Settings, args: argparse.Namespace) -> int:
    names = load_names(settings)
    client = httpx.Client(base_url=args.host, timeout=900)
    cache = PersistentMap(args.cache)
    translator = Translator(client, args.model, names, cache)
    rows = list_files(settings, args.only)
    if args.limit_paragraphs:
        print(f"sample: at most {args.limit_paragraphs} paragraphs per file", flush=True)
    started = time.monotonic()
    total_chars = sum(row[2] for row in rows)
    done_chars = 0

    def count(characters: int) -> None:
        nonlocal done_chars
        done_chars += characters

    for path, _count, _chars, _total in rows:
        relative = path.relative_to(settings.documents_dir).as_posix()
        output, english = translate_document(
            normalize_text(read_markdown(path)[0]),
            relative,
            translator,
            limit_paragraphs=args.limit_paragraphs,
            on_characters=count,
        )
        target = args.output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(output, encoding="utf-8", newline="")
        elapsed = time.monotonic() - started
        eta = elapsed * (total_chars - done_chars) / max(done_chars, 1)
        print(
            f"{relative}: {english} paragraphs, {translator.accepted} segments accepted, "
            f"{len(translator.failed)} left English, ETA {format_duration(eta)}",
            flush=True,
        )
    cache.close()
    report = {
        "requests": translator.requests,
        "completion_tokens": translator.completion_tokens,
        "segments_left_english": translator.failed,
        "names": names.report(),
    }
    (args.output / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps({key: report[key] for key in ("requests", "completion_tokens")}))
    return 1 if translator.failed else 0


def command_install(settings: Settings, args: argparse.Namespace) -> int:
    if not args.backup:
        print("--backup is required", file=sys.stderr)
        return 2
    count = 0
    for path in _files(args.output):
        relative = path.relative_to(args.output)
        target = settings.documents_dir / relative
        backup = args.backup / relative
        backup.parent.mkdir(parents=True, exist_ok=True)
        if not backup.exists():
            shutil.copy2(target, backup)
        temporary = target.with_name(f".translate-{target.name}")
        shutil.copyfile(path, temporary)
        os.replace(temporary, target)
        count += 1
    print(f"{count} files replaced in {settings.documents_dir}; originals in {args.backup}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("list", "translate", "install"))
    parser.add_argument("--output", type=Path, default=Path("aiWork/en-ro-out"))
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--only", default="", help="only files whose path contains this text")
    parser.add_argument("--limit-paragraphs", type=int, default=0, help="a sample per file")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    args = parser.parse_args(argv)
    settings = Settings.from_env(dotenv=True)
    return {"list": command_list, "translate": command_translate, "install": command_install}[
        args.command
    ](settings, args)


if __name__ == "__main__":
    raise SystemExit(main())
