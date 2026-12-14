"""Cut a scanned two-page spread at its gutter, without rasterizing the PDF page."""

from __future__ import annotations

import io
import math
import re
from typing import NamedTuple

import numpy as np
import pymupdf
from PIL import Image, JpegImagePlugin

if __package__:
    from .pdf_deskew import deskew_page
else:
    from pdf_deskew import deskew_page

PREVIEW_SIDE = 900
# The part of the width searched for the gutter; off-centre scans had it between 0.39 and 0.61.
SEARCH = (0.36, 0.64)
# The gutter may lean by this share of the height from top to bottom, relative to the text.
MAX_LEAN = 0.03
# A line of text changes between ink and paper all the way down; a gutter is evenly dark or blank.
MAX_TEXT = 0.06
# How much of a line's darkness over its neighbours is discounted for crossing text.
TEXT_PENALTY = 500
# Discount for a distance of the whole width from where the gutter lay on the previous spreads: a
# table printed sideways has blank lines between its rows that look like a gutter.
DRIFT_PENALTY = 900
# JPEG blocks are at most 16 pixels wide. A crop that starts on a block and keeps the quantization
# tables of the scan re-encodes the same coefficients, so nothing is visibly lost.
JPEG_BLOCK = 16
# Points next to the cut where the hidden text layer is kept: the boxes of an OCR layer are inexact,
# and letters of the shown page that reach over the cut would be removed with the other page.
TEXT_MARGIN = 15


class Gutter(NamedTuple):
    # Position at mid-height, as a share of the width.
    position: float
    # Clockwise tilt to remove with deskew_page so that the gutter becomes vertical.
    angle: float


def find_gutter(values: np.ndarray, near: float | None = None) -> Gutter | None:
    """Find the darkest line near the middle of a grayscale spread that crosses no text.

    `near` is the usual position of the gutter in this scan, as a share of the width.
    """
    values = values.astype(np.int16)
    height, width = values.shape
    rows = np.arange(int(height * 0.08), int(height * 0.92))
    columns = np.arange(int(width * SEARCH[0]), int(width * SEARCH[1]))
    if len(rows) < 100 or len(columns) < 50:
        return None
    reach = int(height * MAX_LEAN)
    drift = 0 if near is None else DRIFT_PENALTY * np.abs(columns / width - near)
    best = None
    # Upright first: on blank paper every lean scores the same and the first one is kept.
    for lean in sorted(range(-reach, reach + 1), key=abs):
        offsets = np.rint((rows / height - 0.5) * lean).astype(int)
        band = values[rows[:, None], columns + offsets[:, None]]
        text = (np.abs(np.diff(band, axis=0)) > 30).mean(axis=0)
        text = np.convolve(text, np.ones(3) / 3, "same")
        dark = 255 - band.mean(axis=0)
        # Mean darkness 4-8 pixels away on both sides: the shadow of a fold is wide, the fold thin.
        nearby = np.convolve(dark, np.r_[np.ones(5), np.zeros(7), np.ones(5)] / 10, "same")
        score = np.where(text < MAX_TEXT, dark - nearby - TEXT_PENALTY * text - drift, -np.inf)
        score[:8] = score[-8:] = -np.inf
        index = int(np.argmax(score))
        if np.isfinite(score[index]) and (best is None or score[index] > best[0]):
            best = float(score[index]), int(columns[index]), lean
    if best is None:
        return None
    _, column, lean = best
    return Gutter((column + 0.5) / width, -math.degrees(math.atan(lean / height)))


def _page_gutter(page: pymupdf.Page, near: float | None = None) -> Gutter | None:
    scale = PREVIEW_SIDE / max(page.rect.width, page.rect.height)
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
    values = np.frombuffer(pixmap.samples, dtype=np.uint8)
    return find_gutter(values.reshape(pixmap.height, pixmap.width), near)


def _crop_jpeg(document: pymupdf.Document, xref: int, box: tuple[int, int, int, int]) -> int:
    """Store the `box` pixels of a JPEG image as a new image; returns its xref, 0 if unsuitable."""
    if document.xref_get_key(xref, "Filter")[1] != "/DCTDecode":
        return 0
    with Image.open(io.BytesIO(document.xref_stream_raw(xref))) as scan:
        if scan.mode not in ("L", "RGB"):
            return 0
        options = {"qtables": scan.quantization, "optimize": True}
        if scan.mode == "RGB":
            options["subsampling"] = JpegImagePlugin.get_sampling(scan)
        output = io.BytesIO()
        scan.crop(box).save(output, "JPEG", **options)
    cropped = document.get_new_xref()
    document.update_object(cropped, document.xref_object(xref))
    document.update_stream(cropped, output.getvalue(), compress=False)
    # Replacing the stream drops its filter.
    document.xref_set_key(cropped, "Filter", "/DCTDecode")
    document.xref_set_key(cropped, "DecodeParms", "null")
    document.xref_set_key(cropped, "Width", str(box[2] - box[0]))
    document.xref_set_key(cropped, "Height", str(box[3] - box[1]))
    return cropped


def _own_dictionary(document: pymupdf.Document, xref: int, key: str) -> None:
    """Give an object its own copy of a dictionary that other pages may share."""
    kind, value = document.xref_get_key(xref, key)
    if kind == "xref":
        document.xref_set_key(xref, key, document.xref_object(int(value.split()[0])))


def _crop_images(document: pymupdf.Document, number: int) -> None:
    """Cut the JPEG scans that reach outside the page down to the part the page shows.

    Other image types stay whole behind the clipping path: the page looks the same, but a viewer
    still selects the full spread.
    """
    page = document[number]
    shown = pymupdf.Rect(0, 0, page.cropbox.width, page.cropbox.height)
    contents = page.read_contents()
    placed = {item["xref"]: item for item in page.get_image_info(xrefs=True)}
    for xref, mask, width, height, _, _, _, name, _, parent in page.get_images(full=True):
        draw = re.compile(rb"/" + re.escape(name.encode("latin-1")) + rb"\s+Do\b")
        if mask or parent or xref not in placed or len(draw.findall(contents)) != 1:
            continue
        part = shown * ~pymupdf.Matrix(placed[xref]["transform"])
        box = (
            max(0, math.floor(part.x0 * width / JPEG_BLOCK) * JPEG_BLOCK),
            max(0, math.floor(part.y0 * height / JPEG_BLOCK) * JPEG_BLOCK),
            min(width, math.ceil(part.x1 * width / JPEG_BLOCK) * JPEG_BLOCK),
            min(height, math.ceil(part.y1 * height / JPEG_BLOCK) * JPEG_BLOCK),
        )
        if box == (0, 0, width, height) or box[0] >= box[2] or box[1] >= box[3]:
            continue
        cropped = _crop_jpeg(document, xref, box)
        if not cropped:
            continue
        # An image fills the unit square with its first row at the top; the crop fills its part.
        place = (
            f"q {(box[2] - box[0]) / width:.8f} 0 0 {(box[3] - box[1]) / height:.8f} "
            f"{box[0] / width:.8f} {1 - box[3] / height:.8f} cm /{name} Do Q"
        ).encode("latin-1")
        contents = draw.sub(lambda _match, place=place: place, contents)
        for key in ("Resources", "Resources/XObject"):
            _own_dictionary(document, page.xref, key)
        document.xref_set_key(page.xref, f"Resources/XObject/{name}", f"{cropped} 0 R")
    document.update_stream(page.get_contents()[0], contents)
    document.reload_page(page)


def _keep(
    document: pymupdf.Document, number: int, shown: pymupdf.Rect, hidden: pymupdf.Rect
) -> None:
    """Reduce a page to `shown`, removing the text and the scan of `hidden` (displayed rectangles).

    The clipping path hides the strip of the other half that a later rotation would bring back
    into the box.
    """
    page = document[number]
    removed = pymupdf.Rect(hidden)
    if hidden.x0 > shown.x0:
        removed.x0 += TEXT_MARGIN
    else:
        removed.x1 -= TEXT_MARGIN
    page.add_redact_annot(removed * page.derotation_matrix, fill=False, cross_out=False)
    page.apply_redactions(
        images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE
    )
    box = (shown * page.derotation_matrix * ~page.transformation_matrix).normalize()
    page.wrap_contents()
    clip = f"q\n{box.x0:.4f} {box.y0:.4f} {box.width:.4f} {box.height:.4f} re W n\n"
    xref = document.get_new_xref()
    document.update_object(xref, "<<>>")
    document.update_stream(xref, clip.encode("ascii") + page.read_contents() + b"\nQ\n")
    page.set_contents(xref)
    value = "[" + " ".join(f"{item:.4f}" for item in box) + "]"
    for name in ("MediaBox", "CropBox"):
        document.xref_set_key(page.xref, name, value)
    for name in ("BleedBox", "TrimBox", "ArtBox"):
        document.xref_set_key(page.xref, name, "null")
    document.reload_page(page)
    del page
    _crop_images(document, number)


def split_spread(
    document: pymupdf.Document, number: int, *, straighten: bool, near: float | None = None
) -> float | None:
    """Replace an upright spread with its left and right pages.

    Returns the position of the cut, to be used as `near` for the next spreads, or None when no
    gutter was found and the page was left whole.
    """
    gutter = _page_gutter(document[number], near)
    if gutter is None:
        return None
    if straighten and gutter.angle:
        # A leaning gutter cut vertically would take the ends of the lines from one of the pages.
        deskew_page(document[number], gutter.angle)
        gutter = _page_gutter(document[number], gutter.position) or gutter
    left = pymupdf.Rect(document[number].rect)
    right = pymupdf.Rect(left)
    left.x1 = right.x0 = left.x0 + left.width * gutter.position
    document.fullcopy_page(number, number)
    _keep(document, number, left, right)
    _keep(document, number + 1, right, left)
    return gutter.position
