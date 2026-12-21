"""PubMed through NCBI's E-utilities: the IDs a search finds, the records of those articles, and
from PubMed Central the full text of an article that Europe PMC gives none for.

Only the query (product and condition names for the study check, substance and microorganism names
for the microbes level's evidence) and the API key leave the machine. Both travel in the body of a POST, never
in a URL, and nothing logged names them.
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass

import httpx

from backend.integrations.rate_limit import Checkpoint, RateLimiter, request_bytes

EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
# A generic client name; no e-mail is sent.
TOOL_NAME = "study-lookup"
# esearch returns at most this many PubMed IDs.
SEARCH_MAX = 10_000
FETCH_BATCH = 200

_limiter = RateLimiter()


class NCBIError(Exception):
    pass


@dataclass(frozen=True)
class PubMedArticle:
    pmid: str
    # "" when PubMed Central does not hold the article.
    pmcid: str
    title: str
    authors: str
    journal: str
    year: str
    abstract: str


def _text(element: ET.Element | None) -> str:
    """The text of a title or abstract, inline markup (italics, sub, sup) included."""
    return "" if element is None else " ".join("".join(element.itertext()).split())


def _authors(article: ET.Element) -> str:
    names = []
    for author in article.findall("AuthorList/Author"):
        name = _text(author.find("CollectiveName")) or " ".join(
            part
            for part in (_text(author.find("LastName")), _text(author.find("Initials")))
            if part
        )
        if name:
            names.append(name)
    if len(names) <= 3:
        return ", ".join(names)
    return f"{names[0]} et al."


def _year(article: ET.Element) -> str:
    published = article.find("Journal/JournalIssue/PubDate")
    if published is not None:
        # MedlineDate is free text such as "2019 Jan-Feb".
        year = _text(published.find("Year")) or _text(published.find("MedlineDate"))[:4]
        if year.isdigit():
            return year
    return _text(article.find("ArticleDate/Year"))


def _abstract(article: ET.Element) -> str:
    parts = []
    for part in article.findall("Abstract/AbstractText"):
        text = _text(part)
        if text:
            label = part.get("Label", "")
            parts.append(f"{label}: {text}" if label else text)
    return "\n".join(parts)


def _record(element: ET.Element) -> PubMedArticle | None:
    pmid = _text(element.find("MedlineCitation/PMID"))
    article = element.find("MedlineCitation/Article")
    if not pmid.isdigit() or article is None:
        return None
    # Only the article's own IDs: the reference list has IDs of other articles.
    pmcid = ""
    for identifier in element.findall("PubmedData/ArticleIdList/ArticleId"):
        value = _text(identifier)
        if identifier.get("IdType") == "pmc" and value.startswith("PMC") and value[3:].isdigit():
            pmcid = value
    return PubMedArticle(
        pmid=pmid,
        pmcid=pmcid,
        title=_text(article.find("ArticleTitle")),
        authors=_authors(article),
        journal=_text(article.find("Journal/Title")),
        year=_year(article),
        abstract=_abstract(article),
    )


# A book chapter of PubMed: it has its book where an article has its journal, and no PMCID.
def _chapter(element: ET.Element) -> PubMedArticle | None:
    document = element.find("BookDocument")
    pmid = "" if document is None else _text(document.find("PMID"))
    if document is None or not pmid.isdigit():
        return None
    return PubMedArticle(
        pmid=pmid,
        pmcid="",
        title=_text(document.find("ArticleTitle")) or _text(document.find("Book/BookTitle")),
        authors=_authors(document),
        journal=_text(document.find("Book/BookTitle")),
        year=_text(document.find("Book/PubDate/Year")),
        abstract=_abstract(document),
    )


def parse_articles(xml: bytes) -> list[PubMedArticle]:
    # PubMed's records declare no entities; one that does is not parsed (entity expansion).
    if b"<!ENTITY" in xml:
        raise NCBIError("invalid_response")
    try:
        root = ET.fromstring(xml)
    except (ET.ParseError, ValueError):
        raise NCBIError("invalid_response") from None
    readers = {"PubmedArticle": _record, "PubmedBookArticle": _chapter}
    return [record for item in root if item.tag in readers and (record := readers[item.tag](item))]


class NCBIClient:
    def __init__(
        self,
        api_key: str,
        *,
        timeout_seconds: float,
        requests_per_second: int,
        http: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self.requests_per_second = requests_per_second
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(timeout_seconds, connect=10.0),
            headers={"User-Agent": f"{TOOL_NAME}/1.0"},
        )

    def close(self) -> None:
        self.http.close()

    def _post(
        self, program: str, fields: dict[str, str], checkpoint: Checkpoint, db: str = "pubmed"
    ) -> bytes:
        data = {**fields, "db": db, "tool": TOOL_NAME}
        # Without a key NCBI still answers, at three requests a second (the microbes level's evidence).
        if self._api_key:
            data["api_key"] = self._api_key
        content = request_bytes(
            lambda: self.http.post(f"{EUTILS_URL}/{program}", data=data),
            limiter=_limiter,
            rate=self.requests_per_second,
            checkpoint=checkpoint,
            error=NCBIError,
            source="ncbi",
        )
        if content is None:
            raise NCBIError("http_404")
        return content

    # The PubMed IDs a query finds, most relevant first, up to `limit` (0: all esearch gives).
    def search(self, query: str, limit: int, checkpoint: Checkpoint) -> list[str]:
        content = self._post(
            "esearch.fcgi",
            {
                "term": query,
                "sort": "relevance",
                "retmax": str(min(limit or SEARCH_MAX, SEARCH_MAX)),
                "retmode": "json",
            },
            checkpoint,
        )
        try:
            result = json.loads(content)["esearchresult"]
            ids = [str(pmid) for pmid in result["idlist"]]
        except (ValueError, KeyError, TypeError):
            raise NCBIError("invalid_response") from None
        return [pmid for pmid in ids if pmid.isdigit()]

    # How many articles a query finds, with the IDs of the first `kept`, most relevant first. An
    # error body has no count, so a refused search is never read as "no article".
    def count(self, query: str, kept: int, checkpoint: Checkpoint) -> tuple[int, list[str]]:
        content = self._post(
            "esearch.fcgi",
            {"term": query, "sort": "relevance", "retmax": str(kept), "retmode": "json"},
            checkpoint,
        )
        try:
            result = json.loads(content)["esearchresult"]
            total = int(result["count"])
            ids = [str(pmid) for pmid in result["idlist"]]
        except (ValueError, KeyError, TypeError):
            raise NCBIError("invalid_response") from None
        if total < 0:
            raise NCBIError("invalid_response")
        return total, [pmid for pmid in ids if pmid.isdigit()][:kept]

    # The records of the IDs given.
    def fetch(self, pmids: Sequence[str], checkpoint: Checkpoint) -> list[PubMedArticle]:
        articles: list[PubMedArticle] = []
        for start in range(0, len(pmids), FETCH_BATCH):
            batch = ",".join(pmids[start : start + FETCH_BATCH])
            content = self._post("efetch.fcgi", {"id": batch, "retmode": "xml"}, checkpoint)
            articles.extend(parse_articles(content))
        return articles

    # PubMed Central's XML of an article; without a body when the publisher does not allow it.
    def full_text(self, pmcid: str, checkpoint: Checkpoint) -> bytes:
        if not pmcid.startswith("PMC") or not pmcid[3:].isdigit():
            raise NCBIError("invalid_pmcid")
        return self._post("efetch.fcgi", {"id": pmcid[3:]}, checkpoint, db="pmc")
