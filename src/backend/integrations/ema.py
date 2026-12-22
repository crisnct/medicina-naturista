"""EMA's public data: the list of the herbal substances its committee (HMPC) assessed, with their
monographs, and the list of the centrally authorised medicines with their indications.

The two lists are the same for everyone. A monograph is asked by its plant's page, so EMA learns
which plant is read, never for which condition. No key and no cookie, and nothing logged names
what was read.
"""

from __future__ import annotations

import io
import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from html import unescape
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any, Literal

import httpx
from pypdf import PdfReader

from backend.integrations.europe_pmc import plain_text
from backend.integrations.rate_limit import Checkpoint, RateLimiter, hide_address, request_bytes

logger = logging.getLogger("naturist.studies")

BASE_URL = "https://www.ema.europa.eu"
HERBAL_LIST_PATH = (
    "/en/documents/report/medicines-output-herbal_medicines-report-output-json_en.json"
)
MEDICINES_LIST_PATH = "/en/documents/report/medicines-output-medicines_json-report_en.json"
# A generic client name; nothing about who we are.
USER_AGENT = "study-lookup/1.0"
# The site publishes no limit; about 3 requests a second were refused after some 190 pages.
REQUESTS_PER_SECOND = 1
TIMEOUT_SECONDS = 60.0

_PAGE_ADDRESS = re.compile(
    r"https://www\.ema\.europa\.eu/en/medicines/(herbal/[a-z0-9-]+|human/EPAR/[a-z0-9-]+)"
)
_DOCUMENT_BLOCK = re.compile(r'data-ema-document-type="([^"]*)"')
_TITLE = re.compile(r'<h\d[^>]*class="file-title[ "][^>]*>(.*?)</h\d>', re.DOTALL)
_REFERENCE = re.compile(r'reference-number">.*?class="value">(.*?)</span>', re.DOTALL)
_MONOGRAPH_PDF = re.compile(r'href="(/en/documents/herbal-monograph/[a-z0-9_-]+\.pdf)"')
# The monograph in force: not every one says "Final", drafts and superseded ones say so.
_IN_FORCE = re.compile(
    r"(?:Final )?((?:revised )?(?:European Union|Community) herbal monograph\b.*)"
)
# Each indication of section 4.1 names its kind.
_INDICATION = re.compile(r"(traditional\s+)?herbal\s+medicinal\s+product", re.IGNORECASE)
USES = ("well_established", "traditional")
_COLUMNS = re.compile(r"(?:Well-established use ?)?(?:Traditional use)?")
# The sentence an indication starts with; the capital keeps a mention inside a sentence out.
_STATED = re.compile(r"(?<!\[)\b(?:Traditional\s+herbal|Herbal)\s+medicinal\s+product")
_INDICATIONS = re.compile(r"(?m)^\s*4\s*\.\s*1\s*\.?\s*Therapeutic\s+indications")
_POSOLOGY = re.compile(r"(?m)^\s*4\s*\.\s*2\s*\.?\s*Posology")

_limiter = RateLimiter()


class EMAError(Exception):
    pass


# One assessed part of a plant, or one authorised medicine.
@dataclass(frozen=True)
class EMAEntry:
    # The page under /en/medicines/: "herbal/zingiberis-rhizoma", "human/EPAR/circadin".
    ema_id: str
    kind: Literal["herbal", "medicine"]
    # The Latin name of the herbal substance, or the medicine's name.
    name: str
    # The herbal substance's English name; "" for a medicine.
    english_name: str
    # The botanical name, or the active substance.
    substance: str
    combination: bool = False
    # What the assessment ended in; "" for a medicine.
    outcome: str = ""
    # The monograph's title and reference number, once it was read.
    title: str = ""
    reference: str = ""
    # What the model judges: the indication, or the monograph up to its indications. None until
    # the monograph is read, "" when the plant has no final one.
    body: str | None = None


@dataclass(frozen=True)
class EMADocument:
    title: str
    reference: str
    text: str


def _text(value: object) -> str:
    return " ".join(str("" if value is None else value).split())


def _ema_id(value: object) -> str:
    match = _PAGE_ADDRESS.fullmatch(_text(value))
    return match.group(1) if match else ""


def herbal_entry(item: Mapping[str, Any]) -> EMAEntry | None:
    ema_id = _ema_id(item.get("herbal_medicine_url"))
    if not ema_id.startswith("herbal/"):
        return None
    return EMAEntry(
        ema_id=ema_id,
        kind="herbal",
        name=_text(item.get("latin_name")),
        english_name=_text(item.get("english_common_name")),
        substance=_text(item.get("botanical_name")),
        combination=_text(item.get("combination")).casefold() == "yes",
        outcome=_text(item.get("outcome_of_european_assessment")),
    )


# Only an authorised medicine for people, with its indication.
def medicine_entry(item: Mapping[str, Any]) -> EMAEntry | None:
    ema_id = _ema_id(item.get("medicine_url"))
    indication = plain_text(item.get("therapeutic_indication"))
    if (
        not ema_id.startswith("human/")
        or item.get("category") != "Human"
        or item.get("medicine_status") != "Authorised"
        or not indication
    ):
        return None
    return EMAEntry(
        ema_id=ema_id,
        kind="medicine",
        name=_text(item.get("name_of_medicine")),
        english_name="",
        substance=_text(item.get("active_substance")),
        body=indication,
    )


def monograph_link(page: str) -> tuple[str, str, str] | None:
    """(PDF path, title, reference) of the page's final monograph, the current one first; None
    when the page lists documents and none is a final monograph. A page without any recognisable
    document raises: the site changed, and the plant is not settled by it."""
    blocks = list(_DOCUMENT_BLOCK.finditer(page))
    if not any(block.group(1).startswith("herbal-") for block in blocks):
        raise EMAError("ema_monograph_not_found")
    for index, block in enumerate(blocks):
        if block.group(1) != "herbal-monograph":
            continue
        end = blocks[index + 1].start() if index + 1 < len(blocks) else len(page)
        chunk = page[block.end() : end]
        title, link = _TITLE.search(chunk), _MONOGRAPH_PDF.search(chunk)
        if title is None or link is None:
            raise EMAError("ema_monograph_not_found")
        name = _IN_FORCE.fullmatch(plain_text(unescape(title.group(1))))
        if name is None:
            continue
        reference = _REFERENCE.search(chunk)
        return link.group(1), name.group(1), plain_text(reference.group(1)) if reference else ""
    return None


def cut_to_indications(text: str, max_chars: int) -> str:
    """From the start (the plant and the preparations the indications point to) to the end of
    section 4.1, each indication marked with its kind; the whole text when the section is not
    marked."""
    start = _INDICATIONS.search(text)
    end = _POSOLOGY.search(text, start.end()) if start else None
    if start and end:
        section = _STATED.sub(_mark, text[start.start() : end.start()])
        text = text[: start.start()] + section
    lines = (" ".join(line.split()) for line in text.splitlines())
    # The table's column headers repeat over every section, filled or not; left in, the model
    # reads them as what the indication is.
    return "\n".join(line for line in lines if line and not _COLUMNS.fullmatch(line))[:max_chars]


def _mark(match: re.Match[str]) -> str:
    kind = "traditional" if match.group(0).startswith("Traditional") else "well-established"
    return f"[{kind} use] {match.group(0)}"


def monograph_uses(text: str) -> tuple[str, ...]:
    """The kinds of indication a monograph holds. Its two-column table keeps both headers even
    when one column is empty, so the indications' own wording is read; both when none is found."""
    start = _INDICATIONS.search(text)
    found = {
        "traditional" if match.group(1) else "well_established"
        for match in _INDICATION.finditer(text, start.end() if start else 0)
    }
    return tuple(use for use in USES if use in found) or USES


# "" for a PDF without text (a scan) or one that cannot be read.
def monograph_text(pdf: bytes, max_chars: int) -> str:
    try:
        pages = PdfReader(io.BytesIO(pdf)).pages
        text = "\n".join(page.extract_text() for page in pages)
    # pypdf raises many kinds of errors on a damaged file.
    except Exception as error:
        logger.warning("ema_pdf_unreadable type=%s", type(error).__name__)
        return ""
    return cut_to_indications(text, max_chars)


class EMAClient:
    def __init__(self, *, http: httpx.Client | None = None) -> None:
        hide_address(BASE_URL)
        # A jar that refuses every cookie keeps the requests unlinkable.
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(TIMEOUT_SECONDS, connect=10.0),
            headers={"User-Agent": USER_AGENT},
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        )

    def close(self) -> None:
        self.http.close()

    def _get(self, path: str, checkpoint: Checkpoint) -> bytes:
        content = request_bytes(
            lambda: self.http.get(f"{BASE_URL}{path}"),
            limiter=_limiter,
            rate=REQUESTS_PER_SECOND,
            checkpoint=checkpoint,
            error=EMAError,
            source="ema",
        )
        if content is None:
            raise EMAError("http_404")
        return content

    def _list(self, path: str, checkpoint: Checkpoint) -> list[Mapping[str, Any]]:
        content = self._get(path, checkpoint)
        try:
            data = json.loads(content)["data"]
            if not isinstance(data, list) or not data:
                raise TypeError
        except (ValueError, KeyError, TypeError):
            raise EMAError("invalid_response") from None
        return [item for item in data if isinstance(item, dict)]

    def herbal_list(self, checkpoint: Checkpoint) -> list[EMAEntry]:
        items = self._list(HERBAL_LIST_PATH, checkpoint)
        entries = [entry for item in items if (entry := herbal_entry(item)) is not None]
        if not entries:
            raise EMAError("invalid_response")
        return entries

    def medicines_list(self, checkpoint: Checkpoint) -> list[EMAEntry]:
        items = self._list(MEDICINES_LIST_PATH, checkpoint)
        entries = [entry for item in items if (entry := medicine_entry(item)) is not None]
        if not entries:
            raise EMAError("invalid_response")
        return entries

    # The final monograph of a herbal entry, None when its page has none. Two requests.
    def monograph(self, ema_id: str, max_chars: int, checkpoint: Checkpoint) -> EMADocument | None:
        if not _PAGE_ADDRESS.fullmatch(f"{BASE_URL}/en/medicines/{ema_id}"):
            raise EMAError("invalid_id")
        page = self._get(f"/en/medicines/{ema_id}", checkpoint)
        found = monograph_link(page.decode("utf-8", "replace"))
        if found is None:
            return None
        path, title, reference = found
        pdf = self._get(path, checkpoint)
        if not pdf.startswith(b"%PDF"):
            raise EMAError("invalid_response")
        text = monograph_text(pdf, max_chars)
        return EMADocument(title, reference, text) if text else None
