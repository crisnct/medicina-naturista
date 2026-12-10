"""Europe PMC's REST API: paged search and the full text of open access articles.

Only the query (product and condition names) leaves the machine. Every request, retries included,
passes the process-wide rate limit, and nothing logged names what was searched.
"""

from __future__ import annotations

import logging
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from html import unescape
from re import sub
from urllib.parse import urlencode, urlsplit

import httpx

logger = logging.getLogger("naturist.studies")

# A generic client name: the API asks for nothing about who we are.
USER_AGENT = "study-lookup/1.0"
RETRIES = 2
MAX_RETRY_AFTER_SECONDS = 30.0
MAX_RESPONSE_BYTES = 20 * 1024 * 1024
PAGE_SIZE = 1000
# Elements whose text is not the article's prose.
_SKIPPED = frozenset(
    "table-wrap table fig fig-group disp-formula supplementary-material xref ref-list "
    "table-wrap-foot media graphic".split()
)

Checkpoint = Callable[[], None]


class EuropePMCError(Exception):
    pass


@dataclass(frozen=True)
class SearchHit:
    pmcid: str
    title: str
    authors: str
    journal: str
    year: str
    abstract: str


class _RateLimiter:
    """Spaces the requests of every thread evenly, so that no second holds more than `rate`."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self, rate: int) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + 1.0 / rate
        if slot > now:
            time.sleep(slot - now)


_limiter = _RateLimiter()


def plain_text(value: object) -> str:
    """Titles and abstracts carry inline HTML tags and entities."""
    return " ".join(unescape(sub(r"<[^>]+>", " ", str(value or ""))).split())


def _author_short(value: str) -> str:
    names = [name.strip() for name in value.rstrip(".").split(",") if name.strip()]
    if len(names) <= 3:
        return ", ".join(names)
    return f"{names[0]} et al."


def _hit(item: dict) -> SearchHit | None:
    pmcid = str(item.get("pmcid") or "")
    if not pmcid.startswith("PMC") or not pmcid[3:].isdigit():
        return None
    journal = (item.get("journalInfo") or {}).get("journal") or {}
    return SearchHit(
        pmcid=pmcid,
        title=plain_text(item.get("title")),
        authors=_author_short(plain_text(item.get("authorString"))),
        journal=plain_text(journal.get("title") or item.get("journalTitle")),
        year=str(item.get("pubYear") or ""),
        abstract=plain_text(item.get("abstractText")),
    )


class EuropePMCClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float,
        requests_per_second: int,
        http: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.requests_per_second = requests_per_second
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(timeout_seconds, connect=10.0),
            headers={"User-Agent": USER_AGENT},
        )

    def close(self) -> None:
        self.http.close()

    # 429, 5xx and network failures are retried; None answers a 404 (an article without XML).
    def _get(self, url: str, checkpoint: Checkpoint) -> bytes | None:
        for attempt in range(RETRIES + 1):
            checkpoint()
            _limiter.wait(self.requests_per_second)
            delay = 1.0 + 2.0 * attempt
            try:
                response = self.http.get(url)
            except httpx.HTTPError as exc:
                failure = type(exc).__name__
            else:
                if response.status_code == 404:
                    return None
                if response.status_code < 400:
                    if len(response.content) > MAX_RESPONSE_BYTES:
                        raise EuropePMCError("response_too_large")
                    return response.content
                failure = f"http_{response.status_code}"
                if response.status_code != 429 and response.status_code < 500:
                    raise EuropePMCError(failure)
                retry_after = response.headers.get("Retry-After", "")
                if retry_after.isdigit():
                    delay = min(float(retry_after), MAX_RETRY_AFTER_SECONDS)
            logger.warning("europe_pmc_request_failed attempt=%s reason=%s", attempt + 1, failure)
            if attempt < RETRIES:
                until = time.monotonic() + delay
                while time.monotonic() < until:
                    checkpoint()
                    time.sleep(0.2)
        raise EuropePMCError(failure)

    # The articles a query finds, in Europe PMC's relevance order, following nextPageUrl up to
    # `limit` (0: all). resultType=core brings the abstract, used for an article without the
    # sections read from its full text.
    def search(self, query: str, limit: int, checkpoint: Checkpoint) -> list[SearchHit]:
        size = min(limit, PAGE_SIZE) if limit else PAGE_SIZE
        url = f"{self.base_url}/search?" + urlencode(
            {"query": query, "format": "json", "resultType": "core", "pageSize": size}
        )
        hits: dict[str, SearchHit] = {}
        cursor = None
        while True:
            content = self._get(url, checkpoint)
            if content is None:
                raise EuropePMCError("http_404")
            try:
                payload = httpx.Response(200, content=content).json()
                results = payload["resultList"]["result"]
            except (ValueError, KeyError, TypeError):
                raise EuropePMCError("invalid_response") from None
            for item in results:
                if isinstance(item, dict) and (hit := _hit(item)) is not None:
                    hits.setdefault(hit.pmcid, hit)
            if limit and len(hits) >= limit:
                return list(hits.values())[:limit]
            next_url = payload.get("nextPageUrl")
            next_cursor = payload.get("nextCursorMark")
            if not results or not next_url or next_cursor == cursor:
                return list(hits.values())
            # Only a page of the same server is followed.
            if urlsplit(next_url).hostname != urlsplit(self.base_url).hostname:
                raise EuropePMCError("foreign_next_page")
            url, cursor = str(next_url).replace("http://", "https://", 1), next_cursor

    def full_text(self, pmcid: str, checkpoint: Checkpoint) -> bytes | None:
        if not pmcid.startswith("PMC") or not pmcid[3:].isdigit():
            raise EuropePMCError("invalid_pmcid")
        return self._get(f"{self.base_url}/{pmcid}/fullTextXML", checkpoint)


def _prose(element: ET.Element) -> str:
    parts: list[str] = []

    def walk(node: ET.Element) -> None:
        if node.tag not in _SKIPPED:
            if node.text:
                parts.append(node.text)
            for child in node:
                walk(child)
            if node.tag in {"p", "title", "list-item"}:
                parts.append("\n")
        if node.tail:
            parts.append(node.tail)

    if element.text:
        parts.append(element.text)
    for child in element:
        walk(child)
    lines = (" ".join(line.split()) for line in "".join(parts).split("\n"))
    return "\n".join(line for line in lines if line)


# The Discussion and Conclusions sections of an article's body, by title ("5. Conclusions",
# "Results and discussion") or sec-type; "" when it has none. Over `max_chars`, the conclusions are
# kept and the discussion is cut.
def extract_sections(xml: bytes, max_chars: int) -> str:
    # Published articles declare no entities; one that does is not parsed (entity expansion).
    if b"<!ENTITY" in xml:
        return ""
    try:
        root = ET.fromstring(xml)
    except (ET.ParseError, ValueError):
        return ""
    body = root.find(".//body")
    if body is None:
        return ""
    discussion: list[str] = []
    conclusions: list[str] = []
    for section in body.findall("sec"):
        title = section.find("title")
        label = " ".join("".join(title.itertext()).split()) if title is not None else ""
        marker = f"{label} {section.get('sec-type', '')}".casefold()
        if "conclusion" in marker:
            conclusions.append(_prose(section))
        elif "discussion" in marker:
            discussion.append(_prose(section))
    end = "\n\n".join(conclusions)[:max_chars]
    start = "\n\n".join(discussion)[: max(0, max_chars - len(end))]
    return "\n\n".join(part for part in (start, end) if part)
