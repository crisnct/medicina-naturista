#!/usr/bin/env python3
r"""
Merge book PDF fragments in numeric book-page order.

Expected filenames:
    pag01-31.pdf
    pag32-53.pdf
    pag115-144.pdf
    ...

Behavior:
- reads PDF fragments from the folder passed as argument;
- extracts first/last book page from each filename;
- sorts numerically by the FIRST page number;
- reports missing page ranges but DOES NOT stop;
- stops on overlapping/invalid page ranges;
- checks actual page counts during the same read used for merging (unless skipped);
- merges, straightens and turns pages upright in memory with PyMuPDF, preserving original PDF
  content (the same mechanism as extract_pdf_markdown.py: deskew, orientation, deskew again);
- orientation (0/90/180/270) comes from the PaddleOCR classifier, which runs in the `.venv-ocr`
  worker on the GPU and only classifies; no text is recognized;
- cuts scanned two-page spreads at the gutter, one book page per PDF page: pag68-171.pdf with
  52 pages holds two book pages on each (--split-spreads on cuts every wide page, off none);
- uses --deskew off to disable tilt correction and --orient off to skip orientation
  (without it the worker, its models and a free GPU are not needed);
- saves the result in the project root unless `--output-dir` is provided;
- the output filename is the source folder name + ".pdf";
- use --debug for function-entry logs with named parameters (large objects summarized).

Install:
    py -m pip install -e ".[pdf]"

Run:
    python src/scripts/merge_book_pdfs.py "C:\GoogleDrive\Medicina\_DeExtrasTextulCuAI\Antivirale din plante"
"""

from __future__ import annotations

import argparse
import logging
import math
import re
import sys
import time
from collections import deque
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from operator import attrgetter
from pathlib import Path
from statistics import median

import pymupdf

if __package__:
    from .pdf_paddle import Image, PaddleSession
    from .script_files import _commit_outputs, _remove_temp, _temporary_path
    from .script_logging import log_call
else:
    from pdf_paddle import Image, PaddleSession
    from script_files import _commit_outputs, _remove_temp, _temporary_path
    from script_logging import log_call

LOGGER = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parents[2]
PART_ORDER = attrgetter("first_page", "last_page", "path")
# The classifier resizes its input to 224 pixels and was measured on ~100 DPI renders.
ORIENTATION_SIDE = 1200
# The halves of 456 straightened spreads were at most 2.3 degrees off; anything larger was a blank
# page or a drawing without lines of text, "straightened" by up to 30 degrees.
HALF_MAX_SKEW = 3.0
SPLIT_MODES = ("auto", "on", "off")

FILE_PATTERN = re.compile(
    r"^pag(?P<first>\d+)-(?P<last>\d+)\.pdf$",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class PdfPart:
    path: Path
    first_page: int
    last_page: int

    @log_call
    def __post_init__(self) -> None:
        if not all(
            isinstance(page, int) and not isinstance(page, bool)
            for page in (self.first_page, self.last_page)
        ):
            raise ValueError("Book page numbers must be integers.")
        if self.first_page < 1 or self.last_page < self.first_page:
            raise ValueError(f"{self.path}: invalid page range {self.first_page}-{self.last_page}.")
        object.__setattr__(self, "path", Path(self.path).expanduser().resolve())

    @property
    @log_call
    def expected_page_count(self) -> int:
        return self.last_page - self.first_page + 1


@dataclass(slots=True)
class PageChanges:
    corrected: int = 0
    turned: int = 0
    split: int = 0
    # Wide pages (1-based, in the fragment) left whole because no gutter was found.
    whole: list[int] = field(default_factory=list)
    # For each source page, the index in the output of the first page made from it.
    starts: list[int] = field(default_factory=list)


@dataclass(slots=True)
class MergeReport:
    """What the merge only warns about, for a caller that shows it (scripts.ingest_sources)."""

    # Per fragment file name: the wide pages left whole, 1-based in the fragment.
    whole: dict[str, list[int]] = field(default_factory=dict)
    # Per fragment file name: the pages its range implies and the pages it holds.
    mismatched: dict[str, tuple[int, int]] = field(default_factory=dict)


@log_call
def parse_pdf_part(path: Path) -> PdfPart | None:
    match = FILE_PATTERN.fullmatch(path.name)
    return PdfPart(path, *map(int, match.groups())) if match else None


@log_call
def discover_parts(folder: Path) -> tuple[list[PdfPart], list[Path]]:
    parts: list[PdfPart] = []
    ignored: list[Path] = []

    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() != ".pdf":
            continue

        part = parse_pdf_part(path)
        if part is None:
            ignored.append(path)
        else:
            parts.append(part)

    parts.sort(key=PART_ORDER)
    ignored.sort(key=lambda path: path.name.lower())

    return parts, ignored


@log_call
def validate_ranges(parts: list[PdfPart]) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    gaps: list[str] = []

    if not parts:
        return ["No matching PDF fragments were found."], gaps

    for previous, current in zip(parts, parts[1:]):
        expected_next = previous.last_page + 1

        if current.first_page > expected_next:
            gaps.append(
                f"Missing book pages {expected_next}-{current.first_page - 1} "
                f"between {previous.path.name} and {current.path.name}"
            )

        elif current.first_page < expected_next:
            errors.append(
                f"Overlapping page ranges: "
                f"{previous.path.name} ({previous.first_page}-{previous.last_page}) "
                f"and {current.path.name} "
                f"({current.first_page}-{current.last_page})"
            )

    return errors, gaps


@log_call
def _skew_value(value: str | float) -> float:
    angle = float(value)
    if not math.isfinite(angle) or not 0 <= angle <= 30:
        raise ValueError("--max-skew must be a finite number between 0 and 30.")
    return angle


@log_call
def _open_pdf(path: Path) -> pymupdf.Document:
    document = pymupdf.open(path)
    try:
        if not document.is_pdf or not len(document):
            raise ValueError(f"{path.name}: expected a PDF with at least one page.")
        if document.needs_pass:
            raise ValueError(f"{path.name}: password-protected PDFs are not supported.")
        if document.is_repaired:
            LOGGER.warning("PDF repaired while opening: %s", path)
        return document
    except BaseException:
        document.close()
        raise


@log_call
def _validate_inputs(parts: list[PdfPart], output_path: Path) -> None:
    errors, gaps = validate_ranges(parts)
    if errors:
        raise ValueError("\n".join(errors))
    for gap in gaps:
        LOGGER.warning(gap)
    if output_path.is_dir():
        raise IsADirectoryError(f"Output path is a directory: {output_path}")
    output_exists = output_path.exists()
    for part in parts:
        if not part.path.is_file():
            raise FileNotFoundError(f"Source PDF does not exist: {part.path}")
        if output_path == part.path or output_exists and output_path.samefile(part.path):
            raise ValueError("The output file is also one of the input files (or an alias).")


@log_call
def _upright_turn(document: pymupdf.Document, number: int, paddle: PaddleSession) -> int:
    """The counter-clockwise turn (0/90/180/270) that makes the page upright."""
    page = document[number]
    scale = ORIENTATION_SIDE / max(page.rect.width, page.rect.height)
    pixmap = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB, alpha=False
    )
    return paddle.orient(Image(pixmap.width, pixmap.height, pixmap.samples))


# The same order as extract_pdf_markdown._straightened: the tilt is removed first, because a page
# skewed by 20-25 degrees was classified as turned by 180 when it was classified first; a turned
# page is straightened again, because its true tilt was invisible while its lines ran vertically.
# Every step fetches the page anew: deskew_page reloads it, which PyMuPDF refuses while a second
# object for the same page is alive.
@log_call
def _straighten_page(
    document: pymupdf.Document, number: int, max_skew: float, paddle: PaddleSession | None
) -> tuple[float, int]:
    if __package__:
        from .pdf_deskew import deskew_page, estimate_page_skew
    else:
        from pdf_deskew import deskew_page, estimate_page_skew
    tilt = 0.0

    def deskew() -> None:
        nonlocal tilt
        if not max_skew:
            return
        page = document[number]
        found = estimate_page_skew(page, max_skew)
        if found:
            deskew_page(page, found)
            tilt += found

    deskew()
    turn = _upright_turn(document, number, paddle) if paddle else 0
    if turn:
        # PyMuPDF turns pages clockwise; the classifier names a counter-clockwise turn.
        page = document[number]
        page.set_rotation((page.rotation + 360 - turn) % 360)
        del page
        deskew()
    return tilt, turn


@log_call
def _holds_spreads(part: PdfPart, count: int, split: str) -> bool:
    """Whether the wide pages of the fragment are cut; `auto` trusts the range in its filename."""
    return split == "on" or split == "auto" and 2 * part.expected_page_count >= 3 * count


@log_call
def _split_page(
    document: pymupdf.Document, number: int, max_skew: float, near: float | None
) -> float | None:
    """Cut one spread in two; returns the position of the cut, None for a page left whole."""
    if __package__:
        from .pdf_deskew import deskew_page, estimate_page_skew
        from .pdf_split import split_spread
    else:
        from pdf_deskew import deskew_page, estimate_page_skew
        from pdf_split import split_spread
    position = split_spread(document, number, straighten=bool(max_skew), near=near)
    if position is None or not max_skew:
        return position
    # The two pages of an open book rarely lie at the same angle.
    limit = min(max_skew, HALF_MAX_SKEW)
    for half in (number, number + 1):
        page = document[half]
        tilt = estimate_page_skew(page, limit)
        # An answer at the edge of the search is not a peak: the page has no lines to follow.
        if tilt and abs(tilt) < limit - 0.1:
            deskew_page(page, tilt)
        del page
    return position


@log_call
def _prepare_pages(
    document: pymupdf.Document,
    start: int,
    count: int,
    max_skew: float,
    paddle: PaddleSession | None,
    spreads: bool,
    on_page: Callable[[int], None] | None = None,
) -> PageChanges:
    """Straighten, turn and, for `spreads`, cut `count` pages from `start`; `on_page` hears how many
    are done and may raise to stop the merge."""
    changes = PageChanges()
    if not max_skew and paddle is None and not spreads:
        changes.starts = list(range(start, start + count))
        return changes
    number = start
    # Where the gutter lay on the last spreads; the fold moves slowly as the pages are turned.
    recent: deque[float] = deque(maxlen=9)
    started = last_log = time.monotonic()
    for index in range(count):
        changes.starts.append(number)
        tilt, turn = _straighten_page(document, number, max_skew, paddle)
        changes.corrected += bool(tilt or turn)
        changes.turned += bool(turn)
        LOGGER.debug("page=%s correction=%+.2f degrees, turn=%s", number + 1, tilt, turn)
        size = document[number].rect
        if spreads and size.width > size.height:
            # A cover or a title page alone is no guide to the pages that follow it.
            near = median(recent) if len(recent) >= 5 else None
            position = _split_page(document, number, max_skew, near)
            if position is None:
                changes.whole.append(index + 1)
            else:
                recent.append(position)
                changes.split += 1
                number += 1
        number += 1
        if on_page is not None:
            on_page(index + 1)
        now = time.monotonic()
        if now - last_log >= 10 or index + 1 == count:
            rate = (index + 1) / max(0.001, now - started)
            LOGGER.info(
                "Prepare %s/%s (%.1f%%), %.2f pages/s, elapsed=%.0fs, ETA=%.0fs",
                index + 1,
                count,
                100 * (index + 1) / count,
                rate,
                now - started,
                (count - index - 1) / rate,
            )
            last_log = now
    return changes


@log_call
def merge_pdfs(
    parts: list[PdfPart],
    output_path: Path,
    *,
    deskew: bool = True,
    orient: bool = True,
    max_skew: float = 30.0,
    split: str = "auto",
    check_page_counts: bool = True,
    progress: Callable[[int, int], None] | None = None,
    report: MergeReport | None = None,
) -> int:
    """Read each fragment once, verify the staged PDF, and publish it atomically.

    `progress(done, total)` counts the source PDF pages; an exception it raises stops the merge
    without publishing anything.
    """
    max_skew = _skew_value(max_skew)
    if not all(isinstance(flag, bool) for flag in (deskew, orient, check_page_counts)):
        raise ValueError("deskew, orient and check_page_counts must be booleans.")
    if split not in SPLIT_MODES:
        raise ValueError(f"split must be one of {', '.join(SPLIT_MODES)}.")
    parts = sorted(parts, key=PART_ORDER)
    output_path = Path(output_path).expanduser().resolve()
    _validate_inputs(parts, output_path)
    corrected = turned = cut = 0
    read = total_source = 0
    if progress is not None:
        for part in parts:
            with _open_pdf(part.path) as document:
                total_source += len(document)
        progress(0, total_source)
    outlines = []
    temporary_path = None
    try:
        # The worker starts on the first page that needs it and stops with the session.
        with (
            PaddleSession() if orient else nullcontext() as paddle,
            pymupdf.open() as writer,
        ):
            for index, part in enumerate(parts, start=1):
                LOGGER.info(
                    "[%s/%s] adding %s (book pages %s-%s)",
                    index,
                    len(parts),
                    part.path.name,
                    part.first_page,
                    part.last_page,
                )
                first_index = len(writer)
                with _open_pdf(part.path) as document:
                    count = len(document)
                    writer.insert_pdf(document)
                    outline = document.get_toc()
                changes = _prepare_pages(
                    writer,
                    first_index,
                    count,
                    max_skew if deskew else 0.0,
                    paddle,
                    _holds_spreads(part, count, split),
                    None
                    if progress is None
                    else lambda done, before=read: progress(before + done, total_source),
                )
                read += count
                outlines.extend(
                    [level, title, changes.starts[page - 1] + 1 if page > 0 else -1]
                    for level, title, page in outline
                )
                corrected += changes.corrected
                turned += changes.turned
                cut += changes.split
                if changes.split:
                    LOGGER.info(
                        "%s: %s of %s pages cut in two", part.path.name, changes.split, count
                    )
                if changes.whole and report is not None:
                    report.whole[part.path.name] = list(changes.whole)
                if changes.whole:
                    LOGGER.warning(
                        "%s: no gutter found, left whole: PDF pages %s",
                        part.path.name,
                        ", ".join(map(str, changes.whole)),
                    )
                made = count + changes.split
                if check_page_counts and made != part.expected_page_count:
                    if report is not None:
                        report.mismatched[part.path.name] = (part.expected_page_count, made)
                    LOGGER.warning(
                        "%s: range %s-%s implies %s pages, but PDF contains %s; continuing.",
                        part.path.name,
                        part.first_page,
                        part.last_page,
                        part.expected_page_count,
                        made,
                    )
            if outlines:
                writer.set_toc(outlines)
            total_pages = len(writer)
            temporary_path = _temporary_path(output_path.parent, prefix=".merge-", suffix=".pdf")
            writer.save(temporary_path, garbage=3, deflate=True)
        with _open_pdf(temporary_path) as verification:
            if verification.is_repaired or len(verification) != total_pages:
                raise RuntimeError(
                    "Merged PDF verification failed: damaged PDF or incorrect page count."
                )
        _commit_outputs({output_path: temporary_path})
    finally:
        if temporary_path is not None:
            _remove_temp(temporary_path)
    LOGGER.info(
        "Done: %s; pages=%s, corrected=%s, turned=%s, split=%s",
        output_path,
        total_pages,
        corrected,
        turned,
        cut,
    )
    return total_pages


@log_call
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Merge pag<first>-<last>.pdf files in numeric book-page order. "
            "The result is saved in the project root by default, using the source "
            "folder name as the PDF filename."
        )
    )

    parser.add_argument(
        "folder",
        type=Path,
        help="Folder containing the PDF fragments.",
    )

    parser.add_argument(
        "--skip-page-count-check",
        action="store_true",
        help=(
            "Skip the page-count warning during merge when the PDF does not match "
            "the range encoded in the filename."
        ),
    )

    parser.add_argument(
        "--deskew",
        choices=("auto", "off"),
        default="auto",
        help="Automatically straighten tilted pages (default: auto).",
    )
    parser.add_argument(
        "--orient",
        choices=("auto", "off"),
        default="auto",
        help=(
            "Turn pages by 90/180/270 degrees with the PaddleOCR orientation classifier "
            "(default: auto; needs .venv-ocr, its models and a free GPU)."
        ),
    )
    parser.add_argument(
        "--max-skew",
        type=_skew_value,
        default=30.0,
        help="Maximum tilt to detect in degrees, from 0 to 30 (default: 30).",
    )

    parser.add_argument(
        "--split-spreads",
        choices=SPLIT_MODES,
        default="auto",
        help=(
            "Cut two-page spreads at the gutter. auto (default): the wide pages of fragments whose "
            "filename range holds about twice as many pages as the PDF; on: every wide page."
        ),
    )

    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT,
        help="Destination folder (default: %(default)s, the project root).",
    )

    parser.add_argument(
        "--debug",
        action="store_true",
        help="Log function entry and named parameters; summarize large objects.",
    )
    return parser


@log_call
def main() -> int:
    args = build_parser().parse_args()
    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)
    try:
        source_folder = args.folder.expanduser().resolve()
        if not source_folder.is_dir():
            LOGGER.error("Source folder does not exist: %s", source_folder)
            return 2
        parts, ignored = discover_parts(source_folder)
        if not parts:
            LOGGER.error("No files matching pag<first>-<last>.pdf were found in %s.", source_folder)
            return 3
        if ignored:
            LOGGER.warning(
                "Ignored PDFs (filename does not match): %s", ", ".join(p.name for p in ignored)
            )
        output_dir = args.output_dir.expanduser().resolve()
        output_path = output_dir / f"{source_folder.name}.pdf"
        merge_pdfs(
            parts,
            output_path,
            deskew=args.deskew == "auto",
            orient=args.orient == "auto",
            max_skew=args.max_skew,
            split=args.split_spreads,
            check_page_counts=not args.skip_page_count_check,
        )
    except KeyboardInterrupt:
        LOGGER.warning("Merge interrupted; no partial PDF was published.")
        return 130
    except ValueError as exc:
        LOGGER.debug("Merge validation failed", exc_info=True)
        LOGGER.error("Merge rejected: %s", exc)
        return 4
    except Exception as exc:
        LOGGER.debug("Merge failed", exc_info=True)
        LOGGER.error("Merge failed: %s", exc)
        return 6
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.DEBUG if "--debug" in sys.argv[1:] else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    raise SystemExit(main())
