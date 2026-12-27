r"""Extract PDF text with PyMuPDF to Markdown with adaptive layout and headings.

A born-digital page keeps its text layer. A scanned page is turned upright (0/90/180/270
degrees) and straightened, then recognized by PaddleOCR on the GPU (pdf_paddle, run in its own
`.venv-ocr`); its old embedded OCR layer is never used. A page that PaddleOCR reads with low
confidence keeps its text and is named in the report as uncertain. With --ocr vision a local
vision model transcribes every page instead (pdf_vision); there is no fallback engine, so any
failure stops the run and leaves an earlier output untouched.
The source PDF is unchanged; corrected pages are prepared individually in memory.
The source wording is preserved, but the output never contains diacritics. Heading
reconstruction is heuristic, especially for OCR layers that do not encode bold fonts or
document semantics, and the vision model chooses its own heading levels.

Apel pentru un PDF:
    python src/scripts/extract_pdf_markdown.py "C:\GoogleDrive\Medicina\Books\Antivirale din plante.pdf"

Implicit, pentru carte.pdf creează folderul și salvează fișierul în:
    <rădăcina proiectului>/medicina-naturista-documente/data/documents/ro/Surse sigure/carte/carte.pdf.md
Calea este independentă de directorul de lansare. Îndreaptă separat fiecare pagină.
Opțiuni: -o "C:/Documente/carte.md" pentru altă destinație;
         --report "C:/Documente/carte.json" pentru raportul pe pagini;
         --ocr auto|always|never|vision (implicit auto: textul din PDF la paginile digitale,
           PaddleOCR la cele scanate; always: PaddleOCR pe toate paginile; never: doar textul
           din PDF; vision: modelul cu viziune pe toate paginile);
         --vision-model qwen3.5:9b pentru alt model Ollama cu viziune;
         --deskew off pentru dezactivarea îndreptării;
         --debug pentru logarea intrării în funcții și a parametrilor (parole mascate).
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import math
import re
import sys
import tempfile
import time
import unicodedata
from bisect import bisect_right
from collections import Counter, deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, fields, replace
from functools import lru_cache
from itertools import zip_longest
from operator import attrgetter
from pathlib import Path
from statistics import median

import numpy as np
import pymupdf

if __package__:
    from .pdf_chapters import find_structure
    from .pdf_deskew import deskew_page, estimate_page_skew, estimate_skew
    from .pdf_headings import (
        apply_ranks,
        heading_entries,
        measure_headings,
        numbered_book,
        ranks,
        section_size,
    )
    from .pdf_paddle import Confidence, Image, PaddleSession, Row, clean_rows, measure
    from .pdf_vision import DEFAULT_MODEL, VisionSession
    from .script_files import _commit_outputs, _remove_temp, _temporary_path
    from .script_logging import log_call
else:
    from pdf_chapters import find_structure
    from pdf_deskew import deskew_page, estimate_page_skew, estimate_skew
    from pdf_headings import (
        apply_ranks,
        heading_entries,
        measure_headings,
        numbered_book,
        ranks,
        section_size,
    )
    from pdf_paddle import Confidence, Image, PaddleSession, Row, clean_rows, measure
    from pdf_vision import DEFAULT_MODEL, VisionSession
    from script_files import _commit_outputs, _remove_temp, _temporary_path
    from script_logging import log_call


LOGGER = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT_ROOT = (
    PROJECT_ROOT / "medicina-naturista-documente" / "data" / "documents" / "ro" / "Surse sigure"
)
MAX_OCR_PIXELS = 64_000_000
# OCR sees no fonts, so bold is measured in the page image: a word whose strokes, relative to its
# text size, are 1.3 times the page median is bold. On the benchmark pages bold headings and
# labels measured 1.33-1.7 and regular words mostly 0.8-1.2; dark means a gray level below 128.
INK_LEVEL = 128
BOLD_STROKE = 1.3


@dataclass(frozen=True, slots=True)
class Options:
    columns: str = "auto"
    ocr: str = "auto"
    # Only the language named in the vision model's prompt; PaddleOCR reads Latin script.
    lang: str = "ron+eng"
    # PaddleOCR was measured at 300 DPI.
    dpi: int = 300
    deskew: bool = True
    max_skew: float = 30.0
    start_page: int = 1
    end_page: int | None = None
    vision_model: str = DEFAULT_MODEL
    # Pages sent to the vision model at the same time; Ollama must allow as many parallel slots.
    workers: int = 1
    password: str | None = field(default=None, repr=False)

    @log_call
    def __post_init__(self) -> None:
        if self.columns not in {"auto", "1", "2", "3"} or self.ocr not in {
            "auto",
            "always",
            "never",
            "vision",
        }:
            raise ValueError("Mod invalid pentru coloane sau OCR.")
        if not isinstance(self.workers, int) or not 1 <= self.workers <= 8:
            raise ValueError("--workers trebuie să fie un număr întreg între 1 și 8.")
        if not math.isfinite(self.max_skew) or not 0 <= self.max_skew <= 30:
            raise ValueError("--max-skew trebuie să fie un număr finit între 0 și 30.")
        if not isinstance(self.dpi, int) or not 72 <= self.dpi <= 600:
            raise ValueError("--dpi trebuie să fie un număr întreg între 72 și 600.")
        if (
            not isinstance(self.start_page, int)
            or self.start_page < 1
            or self.end_page is not None
            and (not isinstance(self.end_page, int) or self.end_page < self.start_page)
        ):
            raise ValueError("Intervalul de pagini este invalid.")
        if not self.lang or any(
            not re.fullmatch(r"[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)?", language)
            for language in self.lang.split("+")
        ):
            raise ValueError("Limbi OCR invalide; exemplu: ron+eng.")


@dataclass(frozen=True, slots=True)
class Glyph:
    text: str
    x0: float
    x1: float
    baseline: float
    size: float
    bold: bool = False
    # The OCR text row this word came from. The OCR engine already separates the columns, so two
    # rows are never merged into one line here, however narrow the gutter between them.
    row: int | None = None


@dataclass(frozen=True, slots=True)
class Line:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    bold: float
    column: int = 0
    # Rebuilt from OCR rows: its size is estimated, not read from a font.
    ocr: bool = False


LINE_VALUES = attrgetter(*(item.name for item in fields(Line)))


@dataclass(slots=True)
class Profile:
    sizes: Counter = field(default_factory=Counter)
    labels: Counter = field(default_factory=Counter)
    margins: Counter = field(default_factory=Counter)
    occurrences: Counter = field(default_factory=Counter)
    outlines: dict[str, int] = field(default_factory=dict)
    pages: int = 0
    parts: bool = False

    @log_call
    def observe(self, lines: list[Line]) -> None:
        self.pages += 1
        for line in lines:
            self.occurrences[_margin_key(line.text)] += 1
            if len(line.text) > 80:
                self.sizes[round(line.size * 2) / 2] += len(line.text)
            if _short_title(line.text):
                self.labels[_canonical(line.text)] += 1
            if (
                PART.match(line.text)
                and len(line.text) < 55
                and not line.text.endswith(("-", ",", "."))
            ):
                self.parts = True
        # Running headers can be far from the physical edge of a scanned page.
        # Only its first/last baseline is eligible, never interior repeated labels.
        for edge in (_edge_lines(lines), lines[-1:]):
            for line in edge:
                if len(line.text) < 140:
                    self.margins[_margin_key(line.text)] += 1

    @property
    @log_call
    def body_size(self) -> float:
        return self.sizes.most_common(1)[0][0] if self.sizes else 10.0


PART = re.compile(r"^(?:partea|part)\s+(?:[IVXLCDM]+|\d+|întâi|intai|unu|doi|trei)\b", re.I)
CHAPTER = re.compile(
    r"^(?:capitol(?:ul)?|chapter|secțiunea|sectiunea|section|anexa|appendix)\s+(?:[IVXLCDM]+|\d+)\b",
    re.I,
)
NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)(?:[.)]?\s+)\S")
BULLET = re.compile(r"^[•●▪■□*+\-]\s+(.+)$")
TOC = re.compile(r"(?:\.{3,}|(?:\.\s){3,}|…{2,})\s*\d+\s*$")
OCR_TOC = re.compile(r"\.\s*\.+\s*\d+\s*$")
OCR_WORD = re.compile(r"[^\W\d_]{3,}")
OCR_AUTHOR = re.compile(r"\b[A-Z][a-z]{0,6}\.$")
OCR_NUMBERED = re.compile(r"^(?:\d{1,2}[.)]|\d+\.\d+)")
OCR_SIZE_NOISE = 0.12


@lru_cache(maxsize=8192)
@log_call
def _canonical(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.upper())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


# The corpus is stored without diacritics, so retrieval never depends on how a source spells them.
@log_call
def _strip_diacritics(text: str) -> str:
    stripped = "".join(
        c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)
    )
    return unicodedata.normalize("NFC", stripped)


@lru_cache(maxsize=8192)
@log_call
def _margin_key(text: str) -> str:
    return re.sub(r"\s+", "", re.sub(r"^\d+\s*|\s*\d+$", "", _canonical(text))).strip()


@log_call
def _edge_lines(lines: list[Line]) -> list[Line]:
    if not lines:
        return []
    first = min(line.top for line in lines)
    return [line for line in lines[:4] if line.top <= first + line.size * 1.5]


@lru_cache(maxsize=8192)
@log_call
def _short_title(text: str) -> bool:
    return (
        2 <= len(text) <= 90
        and text[:1].isupper()
        and not text.endswith((".", ",", ";", ":", "!", "?", "-"))
        and not BULLET.match(text)
        and not TOC.search(text)
    )


@lru_cache(maxsize=8192)
@log_call
def _all_caps(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return len(letters) >= 3 and sum(c.isupper() for c in letters) / len(letters) >= 0.95


@log_call
def _open_pdf(source: Path | io.BytesIO, password: str | None = None) -> pymupdf.Document:
    document = (
        pymupdf.open(stream=source.getvalue(), filetype="pdf")
        if isinstance(source, io.BytesIO)
        else pymupdf.open(source)
    )
    try:
        if not document.is_pdf or not len(document):
            raise ValueError("Sursa trebuie să fie un PDF cu cel puțin o pagină.")
        if document.needs_pass and not document.authenticate(password or ""):
            raise ValueError("PDF-ul este protejat; furnizați parola corectă cu --password.")
        if document.is_repaired:
            LOGGER.warning("PDF reparat la deschidere: %s", source)
        return document
    except BaseException:
        document.close()
        raise


@log_call
def _text_glyphs(
    page: pymupdf.Page, options: Options, textpage: pymupdf.TextPage | None = None
) -> tuple[list[Glyph], float]:
    """Read native character baselines and font styles in displayed page coordinates."""
    raw = page.get_text(
        "rawdict",
        flags=pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES,
        textpage=textpage,
    )
    a, b, c, d, e, f = page.rotation_matrix
    small_heights = pymupdf.TOOLS.set_small_glyph_heights()
    chars = []
    seen: dict[tuple, list[tuple[float, float]]] = {}
    for block in raw["blocks"]:
        for line in block.get("lines", []):
            dx, dy = line["dir"]
            advance_x, advance_y = dx * a + dy * c, dx * b + dy * d
            for span in line["spans"]:
                size = float(span["size"])
                height = size * (1 if small_heights else span["ascender"] - span["descender"])
                hs, hc = height * abs(dy), height * abs(dx)
                bold = bool(span["flags"] & 16) or bool(
                    re.search(r"bold|black|heavy|semibold", span["font"], re.I)
                )
                for char in span["chars"]:
                    text = char["c"]
                    if not text:
                        continue
                    ox, oy = char["origin"]
                    x0, y0, x1, y1 = char["bbox"]
                    # Baseline length of the rotated glyph rectangle; avoids
                    # allocating Rect/Quad/Point objects for every character.
                    width = math.hypot(x1 - x0 - hs, y1 - y0 - hc)
                    x0, y0 = ox * a + oy * c + e, ox * b + oy * d + f
                    x1, y1 = x0 + advance_x * width, y0 + advance_y * width
                    # Match overlapping text layers without merging adjacent characters.
                    cell_x, cell_y = math.floor(x0 * 2), math.floor(y0 * 2)
                    style = (text, round(size, 2), bold)
                    duplicate = any(
                        abs(x0 - x) <= 0.5 and abs(y0 - y) <= 0.5
                        for cx in range(cell_x - 1, cell_x + 2)
                        for cy in range(cell_y - 1, cell_y + 2)
                        for x, y in seen.get((style, cx, cy), [])
                    )
                    if duplicate:
                        continue
                    seen.setdefault((style, cell_x, cell_y), []).append((x0, y0))
                    chars.append((text, x0, y0, x1, y1, size, bold))
    if not chars or not any(char[0].strip() for char in chars):
        return [], 0.0
    angle = 0.0
    if options.deskew:
        visible = [char for char in chars if char[0].strip()]
        if not visible:
            return [], 0.0
        x = np.array([(char[1] + char[3]) / 2 for char in visible])
        y = np.array([char[2] for char in visible])
        angle = estimate_skew(x, y, options.max_skew, max(1.0, median(c[5] for c in visible) * 0.2))
    cosine, sine = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    glyphs = []
    for text, x0, y0, x1, y1, size, bold in chars:
        start, end = x0 * cosine + y0 * sine, x1 * cosine + y1 * sine
        baseline = -(x0 + x1) / 2 * sine + (y0 + y1) / 2 * cosine
        glyphs.append(Glyph(text, min(start, end), max(start, end), baseline, size, bold))
    return glyphs, angle


@log_call
def _line_from_glyphs(chars: list[Glyph]) -> Line:
    ordered = chars  # _group_glyphs already sorted each row by x.
    gaps = [b.x0 - a.x1 for a, b in zip(ordered, ordered[1:]) if a.text.strip() and b.text.strip()]
    normal_gap = max(0.0, median(gaps)) if gaps else 0.0
    parts = []
    previous = None
    for char in ordered:
        if previous and not previous.text.endswith(" ") and not char.text.isspace():
            gap = char.x0 - previous.x1
            if gap > max(0.7, min(previous.size, char.size) * 0.15, normal_gap * 2):
                parts.append(" ")
        parts.append(char.text)
        previous = char
    text = re.sub(r"\s+", " ", "".join(parts)).strip()
    text = re.sub(r"\s+([,.;:!?%)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    sizes = [c.size for c in ordered if c.text.strip()]
    size = float(median(sizes)) if sizes else 10.0
    base = float(median(c.baseline for c in ordered))
    return Line(
        text,
        min(c.x0 for c in ordered),
        max(c.x1 for c in ordered),
        base - size,
        base,
        size,
        sum(len(c.text) for c in ordered if c.bold) / max(1, sum(len(c.text) for c in ordered)),
        ocr=ordered[0].row is not None,
    )


@log_call
def _group_glyphs(glyphs: list[Glyph]) -> list[Line]:
    if not glyphs:
        return []
    typical = median(c.size for c in glyphs)
    tolerance = max(1.5, min(4.0, typical * 0.28))
    groups: list[list[Glyph]] = []
    baseline = 0.0
    for char in sorted(glyphs, key=lambda c: (c.baseline, c.x0)):
        if not groups or abs(char.baseline - baseline) > tolerance:
            groups.append([char])
            baseline = char.baseline
        else:
            groups[-1].append(char)
            # Online mean avoids quadratic recomputation on long rows.
            baseline += (char.baseline - baseline) / len(groups[-1])
    lines = []
    for group in groups:
        ordered = sorted(group, key=lambda c: c.x0)
        # Separate columns, table cells, and horizontally distant captions.
        pieces: list[list[Glyph]] = [[]]
        for char in ordered:
            if pieces[-1] and (
                char.x0 - pieces[-1][-1].x1 > typical * 2.5 or char.row != pieces[-1][-1].row
            ):
                pieces.append([])
            pieces[-1].append(char)
        lines.extend(_line_from_glyphs(piece) for piece in pieces)
    return [line for line in lines if line.text]


@log_call
def _column_cuts(lines: list[Line], mode: str, ocr: bool = False) -> list[float]:
    if not lines or mode == "1":
        return []
    low, high = min(line_item.x0 for line_item in lines), max(line_item.x1 for line_item in lines)
    width = high - low
    if width < 50:
        return []
    if mode != "auto":
        return [low + width * n / int(mode) for n in range(1, int(mode))]
    # A gutter has many lines ending on its left and starting on its right,
    # with few prose lines crossing it. Full-width headings are permitted.
    body = [line_item for line_item in lines if len(line_item.text) > 18]
    if len(body) < 8:
        return []
    x0, x1, top, bottom, size = np.array(
        [(line.x0, line.x1, line.top, line.bottom, line.size) for line in body]
    ).T
    cuts = np.linspace(low + width * 0.2, high - width * 0.2, 100)
    left, right = x1 <= cuts[:, None] - 4, x0 >= cuts[:, None] + 4
    crossing = (x0 < cuts[:, None]) & (x1 > cuts[:, None])
    counts = np.minimum(left.sum(axis=1), right.sum(axis=1))
    min_overlap = 4 * float(np.median(size))
    candidates = []
    for index in np.flatnonzero(counts >= 4):
        lmask, rmask = left[index], right[index]
        start = max(top[lmask].min(), top[rmask].min())
        stop = min(bottom[lmask].max(), bottom[rmask].max())
        # On an OCR page only lines beside both columns cross the gutter: full-width text above
        # or below them (prose under a caption block) is read by _reading_order as a band
        # boundary. A text layer keeps the stricter page-wide count, because there it would also
        # split two-column tables that read better row by row.
        beside = (bottom > start) & (top < stop) if ocr else True
        crossings = int((crossing[index] & beside).sum())
        gutter = x0[rmask].min() - x1[lmask].max()
        if crossings <= len(body) * 0.12 and stop - start >= min_overlap and gutter >= 8:
            candidates.append((counts[index] - crossings * 3, gutter, float(cuts[index])))
    if not candidates:
        return []
    best = max(candidates)[2]
    cuts = [best]
    # Detect a possible third column on either side of the strongest gutter.
    for subset in (
        [line_item for line_item in lines if line_item.x1 < best],
        [line_item for line_item in lines if line_item.x0 > best],
    ):
        extra = (
            _column_cuts(subset, "auto", ocr)
            if len(subset) < len(lines) and len(subset) >= 12
            else []
        )
        if extra:
            cuts.append(extra[0])
    return sorted(cuts)[:2]


@log_call
def _reading_order(lines: list[Line], cuts: list[float]) -> list[Line]:
    if not cuts:
        return _coalesce_rows(lines)
    spanning, rest = [], []
    for line in lines:
        (spanning if any(line.x0 < cut - 4 and line.x1 > cut + 4 for cut in cuts) else rest).append(
            line
        )
    spanning.sort(key=lambda line: line.top)
    tops = [line.top for line in spanning]
    bands = [[[] for _ in range(len(cuts) + 1)] for _ in range(len(spanning) + 1)]
    for line in rest:
        bands[bisect_right(tops, line.top)][bisect_right(cuts, line.x0)].append(line)
    result = []
    for band, boundary in zip_longest(bands, spanning):
        for column, segment in enumerate(band):
            result.extend(replace(line, column=column) for line in _coalesce_rows(segment))
        if boundary is not None:
            result.append(boundary)
    return result


@log_call
def _coalesce_rows(lines: list[Line]) -> list[Line]:
    """Reunite separated fragments after the actual column boundaries are known."""
    result: list[Line] = []
    for line in sorted(lines, key=lambda line_item: (line_item.bottom, line_item.x0)):
        if (
            result
            and abs(result[-1].bottom - line.bottom) <= min(result[-1].size, line.size) * 0.28
        ):
            previous = result.pop()
            left, right = sorted((previous, line), key=lambda line_item: line_item.x0)
            size = (previous.size * len(previous.text) + line.size * len(line.text)) / (
                len(previous.text) + len(line.text)
            )
            result.append(
                Line(
                    left.text + " " + right.text,
                    min(left.x0, right.x0),
                    max(left.x1, right.x1),
                    min(left.top, right.top),
                    (left.bottom + right.bottom) / 2,
                    size,
                    max(left.bold, right.bold),
                    left.column,
                    left.ocr,
                )
            )
        else:
            result.append(line)
    return result


# A page over the pixel limit is rendered at the highest resolution that fits, returned with the
# image. A straightened copy grows with its angle, and a nearly blank page can get a false one: a
# page with a few specks was turned by 28 and then 51 degrees and stopped its book (2026-12-27).
@log_call
def _render(page: pymupdf.Page, dpi: int) -> tuple[pymupdf.Pixmap, int]:
    width, height = page.rect.width, page.rect.height
    if not all(math.isfinite(value) and value > 0 for value in (width, height)):
        raise ValueError("Dimensiuni invalide pentru pagina OCR.")
    dpi = min(dpi, int(72 * math.sqrt(MAX_OCR_PIXELS / (width * height))))
    while dpi >= 72 and math.ceil(width * dpi / 72) * math.ceil(height * dpi / 72) > MAX_OCR_PIXELS:
        dpi -= 1
    if dpi < 72:
        raise ValueError("Pagina este prea mare pentru OCR (peste 64 megapixeli la 72 DPI).")
    return page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False), dpi


# Mean horizontal run of dark pixels in a word box: the width of its vertical strokes, in pixels.
def _stroke(gray: np.ndarray, x0: float, y0: float, x1: float, y1: float) -> float | None:
    crop = gray[max(0, int(y0)) : math.ceil(y1), max(0, int(x0)) : math.ceil(x1)]
    dark = crop < INK_LEVEL
    if not dark.size:
        return None
    runs = int(np.count_nonzero(dark[:, 1:] & ~dark[:, :-1]) + np.count_nonzero(dark[:, 0]))
    return float(dark.sum()) / runs if runs >= 5 else None


# Width of an OCR row in lowercase-letter units. Fitted on the benchmark rows: capitals are 1.35
# and digits 1.2 times as wide, punctuation 0.8, and the detector's box adds about one letter at
# its ends. Without these, single words and capitals looked 20-30% larger than prose.
def _text_units(text: str) -> float:
    return 1.0 + sum(
        1.35 if c.isupper() else 1.2 if c.isdigit() else 1.0 if c.isalpha() or c == " " else 0.8
        for c in text
    )


@log_call
def _row_glyphs(rows: list[Row], scale: float, gray: np.ndarray | None = None) -> list[Glyph]:
    """Word glyphs, in page points, from OCR text rows whose boxes are in pixels of `gray`."""
    # A row box has no font metrics, so the relative text size is inferred from the mean
    # character width, normalized to the default body size of 10. Larger headings stay larger.
    widths = [(row.box[2] - row.box[0]) / _text_units(row.text) for row in rows]
    typical = median(widths) if widths else 1.0
    words = []
    for index, (row, width) in enumerate(zip(rows, widths)):
        x0, y0, x1, y1 = row.box
        size = max(1.0, 10.0 * width / max(0.001, typical))
        parts = row.text.split()
        # Each word gets a share of the row proportional to its characters plus one space.
        total = sum(len(part) + 1 for part in parts)
        x = x0
        for part in parts:
            advance = (x1 - x0) * (len(part) + 1) / total
            stroke = _stroke(gray, x, y0, x + advance, y1) if gray is not None else None
            # Larger print has thicker strokes without being bold.
            words.append((index, part, x, x + advance, y1, size, stroke and stroke / size))
            x += advance
    # Bold is judged against the page's own print: ink, scan and resolution change the strokes.
    usual = [w[6] for w in words if w[6] and sum(c.isalpha() for c in w[1]) >= 4]
    normal = median(usual) if len(usual) >= 10 else None
    return [
        Glyph(
            part + " ",
            start * scale,
            end * scale,
            bottom * scale,
            size,
            bool(
                normal
                and relative
                and relative >= normal * BOLD_STROKE
                and sum(c.isalpha() for c in part) >= 3
            ),
            row=index,
        )
        for index, part, start, end, bottom, size, relative in words
    ]


@dataclass(frozen=True, slots=True)
class OcrJob:
    # The rendered page waits for PaddleOCR on a background thread while the main thread prepares
    # the next page; PyMuPDF itself never leaves the main thread.
    image: Image
    gray: np.ndarray
    scale: float
    angle: float
    # Only a scanned page can be a photograph or a scan turned sideways.
    classify: bool


@log_call
def _ocr_job(page: pymupdf.Page, options: Options, angle: float, classify: bool) -> OcrJob:
    pixmap, dpi = _render(page, options.dpi)
    rgb = pixmap.samples
    gray = np.frombuffer(rgb, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3).min(axis=2)
    return OcrJob(Image(pixmap.width, pixmap.height, rgb), gray, 72 / dpi, angle, classify)


# Runs on the background thread: the PaddleOCR worker's answer for one page.
def _read_job(job: OcrJob, paddle: PaddleSession) -> tuple[int, list[Row] | None]:
    return paddle.read(job.image) if job.classify else (0, paddle.recognize(job.image))


@log_call
def _is_scanned_page(page: pymupdf.Page, min_coverage: float = 0.85) -> bool:
    """Identify page-sized raster scans, even when a poor OCR layer exists.

    A page-sized image with an overlaid text layer is common in scanned PDFs.
    The mere presence of embedded characters does not guarantee readable text.
    """
    # PyMuPDF image rectangles are in *unrotated* page coordinates.
    bounds = pymupdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)
    page_area = bounds.get_area()
    if page_area <= 0:
        return False

    for image in page.get_images(full=True):
        xref = image[0]
        for rect in page.get_image_rects(xref):
            visible_area = (rect & bounds).get_area()
            if visible_area / page_area >= min_coverage:
                return True
    return False


@dataclass(frozen=True, slots=True)
class PageText:
    glyphs: list[Glyph]
    angle: float
    method: str
    # A vision transcription has no geometry to rebuild, so it bypasses the layout rendering.
    markdown: str | None = None
    # Counter-clockwise turn that made an OCR page upright.
    orientation: int = 0
    confidence: Confidence | None = None


@dataclass(frozen=True, slots=True)
class VisionJob:
    # The rendered page waits for a worker thread; PyMuPDF itself never leaves the main thread.
    image: bytes
    angle: float


# The page is straightened and turned upright in a private copy, so the source PDF is never
# modified. PaddleOCR classifies the orientation of the straightened page: on the rotation test a
# page skewed by 20-25 degrees was classified as turned by 180 when it was classified first, and
# its text came out upside down. A turned page is straightened again, because its true skew was
# invisible while its lines ran vertically.
@contextmanager
def _straightened(
    page: pymupdf.Page, options: Options, orientation: int = 0
) -> Iterator[tuple[pymupdf.Page, float]]:
    angle = 0.0
    with ExitStack() as resources:
        source = page

        # One page object per copy: deskew_page reloads the page, which PyMuPDF refuses while a
        # second object for the same page is alive.
        def private_copy() -> pymupdf.Page:
            if page is not source:
                return page
            corrected = resources.enter_context(pymupdf.open())
            corrected.insert_pdf(source.parent, from_page=source.number, to_page=source.number)
            return corrected[0]

        def deskew() -> None:
            nonlocal page, angle
            found = estimate_page_skew(page, options.max_skew)
            if found:
                page = deskew_page(private_copy(), found)
                angle += found

        if options.deskew:
            deskew()
        if orientation:
            page = private_copy()
            # PyMuPDF turns pages clockwise; the classifier names a counter-clockwise turn.
            page.set_rotation((page.rotation + 360 - orientation) % 360)
            if options.deskew:
                deskew()
        yield page, angle


@log_call
def _prepare_page(
    page: pymupdf.Page, options: Options, vision: VisionSession
) -> PageText | VisionJob | OcrJob:
    """Prepare this page independently: its text layer when born digital, a rendered image for
    PaddleOCR when scanned, or a rendered image for the vision model in vision mode."""
    if options.ocr == "vision":
        vision.check()
        with _straightened(page, options) as (straight, angle):
            return VisionJob(vision.render(straight), angle)
    scanned = options.ocr != "never" and _is_scanned_page(page)
    if options.ocr == "never" or options.ocr == "auto" and not scanned:
        with _straightened(page, options) as (straight, angle):
            glyphs, _ = _text_glyphs(straight, replace(options, deskew=False))
        # A page drawn as pictures without any text layer still needs OCR in auto mode.
        if glyphs or options.ocr == "never" or not page.get_images():
            return PageText(glyphs, angle, "text")
    with _straightened(page, options) as (straight, angle):
        return _ocr_job(straight, options, angle, scanned)


@log_call
def _heading_level(
    line: Line, profile: Profile, body: float, gap: float, prose_width: float = math.inf
) -> int | None:
    text = line.text
    if (
        len(text) > 180
        or not any(c.isalpha() for c in text)
        or BULLET.match(text)
        or TOC.search(text)
    ):
        return None
    if line.ocr:
        letters = sum(c.isalpha() for c in text)
        # Drawing labels, chemical formulas ("CH2OH") and table rows of figures have no word of
        # three letters or are mostly digits; a contents line whose dots OCR read as ". .".
        if (
            not OCR_WORD.search(text)
            or sum(c.isdigit() for c in text) > letters * 0.5
            or OCR_TOC.search(text)
        ):
            return None
        # An estimated size varies by about 12% between rows of one font; only the excess above
        # that counts as larger print.
        line = replace(line, size=max(min(line.size, body), line.size - body * OCR_SIZE_NOISE))
        # A plant heading can end with its abbreviated author ("Eucalyptus globulus, Labill."),
        # which is not the end of a sentence.
        if len(text.split()) <= 6 and OCR_AUTHOR.search(text):
            text = text[:-1]
    if _canonical(text) in profile.outlines:
        return profile.outlines[_canonical(text)]
    if (
        PART.match(text)
        and not text.endswith(("-", ",", "."))
        and (len(text) < 55 or line.size > body * 1.15)
    ):
        return 2
    if (
        CHAPTER.match(text)
        and not text.endswith(("-", ",", "."))
        and (len(text) < 55 or line.size > body * 1.15)
    ):
        return 3 if profile.parts else 2
    numbered = NUMBERED.match(text)
    # On a scan a table cell or a running head ("200 UI zilnic", "440 Glucosum") also starts with
    # a figure; there a section number needs its own dot or parenthesis, or a nested form.
    if numbered and line.ocr and not OCR_NUMBERED.match(text):
        numbered = None
    styled = line.size >= body * 1.08 or line.bold >= 0.6
    if numbered and len(text) < 120 and (styled or gap > body * 0.5):
        return min(6, 2 + numbered.group(1).count("."))
    if text.endswith((".", ":", ";", "!", "?")) and not styled:
        return None
    if line.size >= body * 1.35:
        return 2
    if _all_caps(text) and len(text) < 130 and not text.endswith((".", ";", "!", "?")):
        return 3 if line.size < body * 1.2 else 2
    if _short_title(text) and profile.labels[_canonical(text)] >= 4:
        return 4
    if (
        not text.endswith((".", ":", ";", "!", "?", "-"))
        and math.isfinite(gap)
        and gap > body * 1.25
        # A scanned book spaces paragraphs too; a full-width first line is not a title.
        and not (line.ocr and len(text) > 30 and line.x1 - line.x0 > prose_width * 0.8)
        and text[:1].isupper()
        and len(text.split()) <= 16
        and len(text) < 150
    ):
        return 3
    if (
        len(text) > 50
        and line.x1 - line.x0 > prose_width * 0.8
        and line.size < body * 1.18
        and line.bold < 0.6
    ):
        return None
    if (
        styled
        and not text.endswith((".", ":", ";", "!", "?", "-"))
        and (line.bold >= 0.6 or line.size >= body * 1.18 or gap > body * 0.7 and len(text) < 150)
    ):
        return 3
    return None


@log_call
def _join_text(previous: str, text: str) -> str:
    if previous.endswith("-") and text[:1].isalpha():
        return previous[:-1] + text
    return previous + " " + text


@log_call
def _render_page(lines: list[Line], profile: Profile) -> tuple[str, int]:
    if not lines:
        return "*[Pagină fără text detectabil]*", 0
    ocr = lines[0].ocr
    # A photographed spread or a narrow column of a scan can have no line over 60 characters.
    prose = [line for line in lines if len(line.text) > (40 if ocr else 60)]
    sizes = Counter()
    for line in prose:
        sizes[round(line.size * 2) / 2] += len(line.text)
    body = sizes.most_common(1)[0][0] if sizes else profile.body_size
    if ocr and prose:
        # Estimated sizes are continuous; the mode of rounded values can sit 5% off the middle.
        body = float(median(line.size for line in prose))
    prose_widths = [line.x1 - line.x0 for line in prose]
    prose_width = median(prose_widths) if prose_widths else math.inf
    removed = set()
    edge_threshold = max(3, math.ceil(profile.pages * 0.015))
    edges = {id(line) for line in _edge_lines(lines)}
    edge_indexes = {i for i, line in enumerate(lines) if id(line) in edges} | {len(lines) - 1}
    for index in edge_indexes:
        line = lines[index]
        if re.fullmatch(r"[\s–—-]*\d+[\s–—-]*", line.text):
            removed.add(index)
        elif (
            (key := _margin_key(line.text))
            and profile.margins[key] >= max(edge_threshold, profile.occurrences[key] * 0.75)
            and line.size < body * 1.12
        ):
            removed.add(index)
    blocks: list[tuple[str, int | None]] = []
    paragraph = ""
    previous = None
    heading_count = 0

    @log_call
    def flush():
        nonlocal paragraph
        if paragraph:
            blocks.append((paragraph, None))
            paragraph = ""

    # A scanned book often marks a paragraph only by an indented first line, which OCR rows keep
    # as their left edge; each column's prose margins are where most of its long lines start/end.
    margins: dict[int, tuple[float, float]] = {}
    for column in {line.column for line in lines} if ocr else ():
        prose = [line for line in lines if line.column == column and len(line.text) > 40]
        if len(prose) >= 3:
            margins[column] = (
                median(line.x0 for line in prose),
                median(line.x1 for line in prose),
            )
    for index, line in enumerate(lines):
        if index in removed:
            continue
        gap = (
            line.top - previous.bottom if previous and previous.column == line.column else math.inf
        )
        column_changed = previous is not None and previous.column != line.column
        level = _heading_level(line, profile, body, gap, prose_width)
        if len(lines) <= 3 and _all_caps(line.text):
            level = 2
        if (
            level is None
            and blocks
            and blocks[-1][1] is not None
            and not paragraph
            and previous is not None
            and (
                previous.text.endswith((",", "-", "("))
                or previous.text.count("(") > previous.text.count(")")
            )
            and gap < body * 0.6
            and not column_changed
            and len(line.text) < 120
            and abs(previous.size - line.size) < body * 0.1
        ):
            level = blocks[-1][1]
        text = line.text.replace("#", r"\#")
        bullet = BULLET.match(text)
        if level:
            flush()
            # Wrapped headings with the same style form a single Markdown title.
            if (
                blocks
                and blocks[-1][1] == level
                and previous is not None
                and gap < body * 0.6
                and not column_changed
                and abs(previous.size - line.size) < body * 0.1
                and not CHAPTER.match(text)
                and not PART.match(text)
            ):
                prior, _ = blocks[-1]
                blocks[-1] = (_join_text(prior, text), level)
            else:
                blocks.append((text, level))
                heading_count += 1
        elif bullet:
            flush()
            blocks.append(("- " + bullet.group(1), None))
        elif TOC.search(text):
            flush()
            blocks.append((text, None))
        else:
            start, end = margins.get(line.column, (math.inf, math.inf))
            indented = (
                previous is not None
                and not column_changed
                and body * 0.7 <= line.x0 - start <= body * 4
                and (
                    previous.text.endswith((".", "!", "?", ":", '"', "”"))
                    or previous.x1 < end - body * 2
                )
            )
            if column_changed or gap > body * 0.65 or indented:
                flush()
            if (
                blocks
                and blocks[-1][0].startswith("- ")
                and not paragraph
                and gap < body * 0.6
                and previous is not None
                and line.x0 <= previous.x0 + body
                and not (previous.text.endswith((".", ";", "!", "?")) and line.text[:1].isupper())
            ):
                prior, prior_level = blocks[-1]
                blocks[-1] = (_join_text(prior, text), prior_level)
            else:
                paragraph = _join_text(paragraph, text) if paragraph else text
        previous = line
    flush()
    rendered = []
    for text, level in blocks:
        block = "#" * level + " " + text if level else text
        if rendered and block.startswith("- ") and rendered[-1].startswith("- "):
            rendered[-1] += "\n" + block
        else:
            rendered.append(block)
    return "\n\n".join(rendered), heading_count


@log_call
def _validate_paths(pdf_path: Path, output_path: Path, report_path: Path | None):
    paths = [
        Path(path).expanduser().resolve()
        for path in (pdf_path, output_path, report_path)
        if path is not None
    ]
    for index, path in enumerate(paths):
        if any(
            path == previous or path.exists() and previous.exists() and path.samefile(previous)
            for previous in paths[:index]
        ):
            raise ValueError("Sursa PDF, Markdown și raportul trebuie să aibă căi diferite.")
    if not paths[0].is_file():
        raise FileNotFoundError(f"Fișierul PDF nu există: {paths[0]}")
    for target in paths[1:]:
        if target.is_dir():
            raise IsADirectoryError(f"Destinația este un director: {target}")
    return paths[0], paths[1], paths[2] if report_path is not None else None


# Hours do not wrap at 24, so a multi-hour vision run still reads as a single duration.
def _clock(seconds: float) -> str:
    hours, rest = divmod(round(max(0.0, seconds)), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


@log_call
def extract_markdown(
    pdf_path: Path,
    output_path: Path,
    options: Options | None = None,
    report_path: Path | None = None,
    *,
    title: str | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> tuple[int, int]:
    """Extract the PDF to Markdown; returns its pages and characters.

    `title` replaces the PDF's file name as the document title. `progress(done, total)` counts the
    pages; an exception it raises stops the run and leaves an earlier output untouched.
    """
    options = options or Options()
    pdf_path, output_path, report_path = _validate_paths(pdf_path, output_path, report_path)
    document_title = _strip_diacritics(title or pdf_path.stem)
    started = last_log = time.monotonic()
    profile = Profile()
    report = {
        "source": str(pdf_path),
        "pages": [],
        "headings": 0,
        "characters": 0,
        "warnings": [
            "Ierarhia titlurilor este dedusă euristic; verificați rezultatul pentru documente complexe."
        ],
    }
    # Spool lightweight line records, freeing PDF caches after every page.
    # A failed extraction never replaces an existing output.
    temporary_root = PROJECT_ROOT / "aiPlans" / "tmp" / "pdfs"
    temporary_root.mkdir(parents=True, exist_ok=True)
    with ExitStack() as resources:
        directory = Path(resources.enter_context(tempfile.TemporaryDirectory(dir=temporary_root)))
        spool = directory / "pages.jsonl"
        # Both are started lazily, only when a page needs them; closing releases their GPU memory.
        vision = resources.enter_context(
            VisionSession(options.vision_model, options.lang.split("+")[0])
        )
        paddle = resources.enter_context(PaddleSession())
        staged = _temporary_path(output_path.parent)
        resources.callback(_remove_temp, staged)
        outputs = {output_path: staged}
        if report_path is not None:
            outputs[report_path] = _temporary_path(report_path.parent)
            resources.callback(_remove_temp, outputs[report_path])
        with (
            _open_pdf(pdf_path, options.password) as document,
            spool.open("w", encoding="utf-8") as records,
        ):
            outline = document.get_toc()
            for level, title, *_ in outline:
                profile.outlines[_canonical(title)] = min(6, int(level) + 1)
            # An outline already names the chapters; only a book without one needs its running
            # heads read, and that is independent of how each page's text is extracted.
            structure = None if outline else find_structure(document)
            report["chapters"] = [
                {"page": chapter.opener, "title": _strip_diacritics(chapter.title)}
                for chapter in (structure.chapters if structure else ())
            ]
            total = len(document)
            end = options.end_page if options.end_page is not None else total
            if not 1 <= options.start_page <= end <= total:
                raise ValueError(f"Interval invalid; documentul are {total} pagini.")
            count = end - options.start_page + 1
            LOGGER.info(
                "Analiză: %s pagini; coloane=%s, OCR=%s, deskew=%s",
                count,
                options.columns,
                options.ocr,
                options.deskew,
            )
            if progress is not None:
                progress(0, count)

            def finish(
                number: int, prepared: PageText | VisionJob | OcrJob, future: Future
            ) -> None:
                nonlocal last_log
                page_text = prepared
                try:
                    if isinstance(prepared, VisionJob):
                        page_text = PageText([], prepared.angle, "vision", future.result())
                    elif isinstance(prepared, OcrJob):
                        job = prepared
                        orientation, rows = future.result()
                        if rows is None:
                            # Rare (photographs, scans turned sideways): the page is turned,
                            # straightened again and read here.
                            with _straightened(document[number - 1], options, orientation) as (
                                straight,
                                angle,
                            ):
                                job = _ocr_job(straight, options, angle, False)
                            rows = paddle.recognize(job.image)
                        glyphs = _row_glyphs(clean_rows(rows), job.scale, job.gray)
                        page_text = PageText(
                            glyphs, job.angle, "ocr", None, orientation, measure(rows)
                        )
                    lines = _group_glyphs(page_text.glyphs)
                except Exception as exc:
                    raise RuntimeError(f"Pagina {number}: {exc}") from exc
                cuts: list[float] = []
                if page_text.markdown is None:
                    cuts = _column_cuts(lines, options.columns, page_text.method == "ocr")
                    lines = _reading_order(lines, cuts)
                    profile.observe(lines)
                    record = {"number": number, "lines": list(map(LINE_VALUES, lines))}
                    found = len(lines)
                else:
                    # The printed size of each heading is read now, while the page is open; the
                    # level it implies depends on every other page, so it is applied at the end.
                    # A chapter's opening page loses its title lines anyway.
                    opening = structure is not None and structure.opens(number)
                    entries = heading_entries(page_text.markdown.splitlines(), 1)
                    measured = [] if opening else measure_headings(document[number - 1], entries)
                    record = {
                        "number": number,
                        "markdown": page_text.markdown,
                        "headings": measured,
                    }
                    found = len(page_text.markdown.splitlines())
                records.write(json.dumps(record, ensure_ascii=False) + "\n")
                entry = {
                    "page": number,
                    "method": page_text.method,
                    "orientation": page_text.orientation,
                    "skew_degrees": round(page_text.angle, 2),
                    "columns": len(cuts) + 1,
                    "lines": found,
                }
                confidence = page_text.confidence
                if confidence is not None:
                    entry["confidence"] = confidence.mean
                    entry["low_confidence_share"] = confidence.low_share
                    entry["uncertain"] = confidence.uncertain
                    if confidence.uncertain and found:
                        report["warnings"].append(
                            f"Pagina {number}: PaddleOCR are încredere mică (medie "
                            f"{confidence.mean:.3f}, {confidence.low_share:.1%} din litere în "
                            "rânduri nesigure); textul poate avea cuvinte greșite."
                        )
                report["pages"].append(entry)
                if not found:
                    report["warnings"].append(
                        f"Pagina {number}: fără text detectabil ({page_text.method})."
                    )
                if progress is not None:
                    progress(number - options.start_page + 1, count)
                now = time.monotonic()
                if now - last_log >= 10 or number == end:
                    done = number - options.start_page + 1
                    rate = done / max(0.001, now - started)
                    LOGGER.info(
                        "%s/%s (%.1f%%), %.2f pagini/s, timp=%s, ETA=%s",
                        done,
                        count,
                        100 * done / count,
                        rate,
                        _clock(now - started),
                        _clock((count - done) / rate),
                    )
                    last_log = now

            # Pages are prepared on this thread, because PyMuPDF is not thread-safe, and read on
            # background threads: by the vision model, or by PaddleOCR one page at a time. Results
            # are collected in page order, and one page more than the readers can take is always
            # ready, so the GPU never waits for the next page to be rendered and straightened.
            pool = ThreadPoolExecutor(max_workers=options.workers)
            resources.callback(pool.shutdown, wait=False, cancel_futures=True)
            reader = ThreadPoolExecutor(max_workers=1)
            resources.callback(reader.shutdown, wait=False, cancel_futures=True)
            pending: deque[tuple[int, PageText | VisionJob | OcrJob, Future | None]] = deque()
            for number in range(options.start_page, end + 1):
                try:
                    prepared = _prepare_page(document[number - 1], options, vision)
                except Exception as exc:
                    raise RuntimeError(f"Pagina {number}: {exc}") from exc
                future = None
                if isinstance(prepared, VisionJob):
                    future = pool.submit(vision.transcribe_image, prepared.image)
                elif isinstance(prepared, OcrJob):
                    future = reader.submit(_read_job, prepared, paddle)
                pending.append((number, prepared, future))
                while len(pending) > options.workers:
                    finish(*pending.popleft())
            while pending:
                finish(*pending.popleft())
        # What separates a section heading from a smaller one is learned from the whole book, so
        # a page that holds only small headings cannot promote them to sections.
        with spool.open(encoding="utf-8") as records:
            measured_pages = [json.loads(line).get("headings", []) for line in records]
        threshold = section_size(measured_pages)
        # A numbered book ("2.", "2.1.", "2.1.1.") gives the level of each heading itself.
        numbered = numbered_book(measured_pages)
        report["section_heading_size"] = threshold
        report["numbered_headings"] = numbered
        with (
            staged.open("w", encoding="utf-8", newline="\n") as output,
            spool.open(encoding="utf-8") as records,
        ):
            output.write(
                f"# {document_title}\n\n"
                "<!-- Text extras local, fara diacritice. Titlurile sunt deduse din aspect "
                "si numerotare. -->\n"
            )
            for record in records:
                data = json.loads(record)
                if "markdown" in data:
                    lines = data["markdown"].splitlines()
                    entries = heading_entries(lines, 1)
                    measured = data.get("headings", [])
                    # A chapter's opening page was not measured; its headings keep the model's.
                    if entries and len(measured) == len(entries):
                        # Level 2 is where the model puts sections; `arrange` nests it below
                        # the chapter.
                        lines = apply_ranks(lines, entries, ranks(measured, threshold, numbered), 2)
                    text = "\n".join(lines)
                    headings = sum(line.startswith("#") for line in text.splitlines())
                else:
                    text, headings = _render_page([Line(*line) for line in data["lines"]], profile)
                if structure is not None:
                    text = structure.arrange(data["number"], text)
                    headings = sum(line.startswith("#") for line in text.splitlines())
                text = _strip_diacritics(text)
                output.write(f"\n\n<!-- Pagina PDF {data['number']} -->\n\n{text}\n")
                report["headings"] += headings
                report["characters"] += len(text)
        report["elapsed_seconds"] = round(time.monotonic() - started, 2)
        if report_path is not None:
            outputs[report_path].write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        _commit_outputs(outputs)
    LOGGER.info(
        "Titluri: %s; pagini fără text: %s",
        report["headings"],
        sum(page["lines"] == 0 for page in report["pages"]),
    )
    return len(report["pages"]), report["characters"]


@log_call
def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help=f"Implicit: {DEFAULT_OUTPUT_ROOT}/<nume fără extensie>/<fișier PDF>.md; creează folderul.",
    )
    parser.add_argument("--columns", choices=("auto", "1", "2", "3"), default="auto")
    parser.add_argument(
        "--ocr",
        choices=("auto", "always", "never", "vision"),
        default="auto",
        help="auto: textul din PDF la paginile digitale, PaddleOCR la cele scanate; always: "
        "PaddleOCR pe toate; never: doar textul din PDF; vision: modelul cu viziune pe toate.",
    )
    parser.add_argument(
        "--vision-model", default=DEFAULT_MODEL, help="Model Ollama cu viziune pentru --ocr vision."
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Pagini trimise simultan modelului cu viziune. Ollama nu rulează în paralel cereri pentru "
        "modelele qwen3.5, deci peste 1 nu câștigă timp cu ele.",
    )
    parser.add_argument(
        "--lang", default="ron+eng", help="Limba cerută modelului cu viziune (prima din listă)."
    )
    parser.add_argument("--dpi", type=int, default=300, help="Rezoluția randării pentru PaddleOCR.")
    parser.add_argument(
        "--deskew",
        choices=("auto", "off"),
        default="auto",
        help="Îndreaptă separat fiecare pagină înainte de extragere/OCR (implicit: auto).",
    )
    parser.add_argument("--max-skew", type=float, default=30.0)
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--end-page", type=int)
    parser.add_argument("--password")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Loghează intrarea în fiecare funcție și parametrii mascați/rezumați.",
    )
    parser.add_argument(
        "--report", type=Path, help="Raport JSON: unghi, coloane, OCR și avertismente pe pagină"
    )
    args = parser.parse_args()
    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
    try:
        output_path = args.output or DEFAULT_OUTPUT_ROOT / args.pdf.stem / f"{args.pdf.name}.md"
        options = Options(
            **{
                item.name: args.deskew == "auto"
                if item.name == "deskew"
                else getattr(args, item.name)
                for item in fields(Options)
            }
        )
        pages, characters = extract_markdown(args.pdf, output_path, options, args.report)
    except KeyboardInterrupt:
        LOGGER.warning("Extragerea a fost întreruptă.")
        return 130
    except Exception as exc:
        LOGGER.debug("Detalii eroare extragere", exc_info=True)
        LOGGER.error("Extragerea a eșuat: %s", exc)
        return 1
    print(f"Scris: {output_path.expanduser().resolve()}\nPagini: {pages}; caractere: {characters}")
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.DEBUG if "--debug" in sys.argv[1:] else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    raise SystemExit(main())
