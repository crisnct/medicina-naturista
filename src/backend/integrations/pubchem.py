"""PubChem's PUG REST (plan 2026-12-19-l9-din-pubchem.md): a substance's identifier, the other forms of its
structure, the molecular masses, the list of a compound's tests and the record of one test.

Only the English names of the published substances (in the body of a POST, never in a URL) and PubChem's own
numeric identifiers leave the machine. Free, with at most five requests a second; the client keeps to four
and never sends a name or a key of the user. Every failure is an error with a code that carries nothing of
the request.
"""

from __future__ import annotations

import csv
import io
import json
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx

from backend.integrations.rate_limit import Checkpoint, RateLimiter, request_bytes

PUG_URL = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
# A generic client name; no e-mail is sent.
TOOL_NAME = "catalog-lookup"
REQUESTS_PER_SECOND = 3
# The code of the error that says PubChem refuses this address: the caller stops at once.
BLACKLISTED = "blacklisted"
# Compounds whose lists of tests one request holds (the rows carry their compound).
LIST_BATCH = 5
TIMEOUT_SECONDS = 90.0
# Property requests hold this many compound identifiers.
WEIGHTS_BATCH = 100
# The other forms of a structure kept for a substance.
MAX_FORMS = 8

# A busy PubChem (or a dropped network) is waited out: the first pause, doubling up to the longest, and
# how many times a request is sent again after a pause.
BUSY_RETRIES = 4
FIRST_PAUSE_SECONDS = 10.0
LONGEST_PAUSE_SECONDS = 120.0

_limiter = RateLimiter()
_pause = threading.Lock()
_pause_until = 0.0
_failures_in_a_row = 0


class PubChemError(Exception):
    pass


# A failure worth waiting out: PubChem says it is busy, or the request did not reach it. A 504 (the
# giant screening tests) or any other refusal is the request's own and goes to the caller.
def _busy(code: str) -> bool:
    return code in ("http_503", "http_429") or not code.startswith(
        ("http_", "invalid_", "response_")
    )


def _back_off() -> None:
    global _pause_until, _failures_in_a_row
    with _pause:
        delay = min(LONGEST_PAUSE_SECONDS, FIRST_PAUSE_SECONDS * 2**_failures_in_a_row)
        _failures_in_a_row += 1
        _pause_until = max(_pause_until, time.monotonic() + delay)


def _recovered() -> None:
    global _failures_in_a_row
    with _pause:
        _failures_in_a_row = 0


# Every thread waits here while a pause is on.
def _wait_out(checkpoint: Checkpoint) -> None:
    while (left := _pause_until - time.monotonic()) > 0:
        checkpoint()
        time.sleep(min(left, 0.5))


@dataclass(frozen=True)
class ListedTest:
    """One row of a compound's list of tests: the test, the substance record of the compound in it, its
    target (a protein: accession or gene), its title, the value in uM when PubChem has one, and the article."""

    aid: int
    sid: int
    cid: int
    protein_target: bool
    screening: bool
    activity: str
    value_um: float | None
    title: str
    pmid: int | None


@dataclass(frozen=True)
class RecordRow:
    sid: int
    measure: str
    relation: str
    value: float | None
    unit: str


@dataclass(frozen=True)
class AssayRecord:
    """The read of one test: its target (an organism when PubChem gives a taxonomy identifier) and the
    measurements of the compounds asked for."""

    target_name: str
    organism: bool
    rows: tuple[RecordRow, ...]


def _number(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


class PubChemClient:
    def __init__(
        self,
        *,
        requests_per_second: int = REQUESTS_PER_SECOND,
        timeout_seconds: float = TIMEOUT_SECONDS,
        http: httpx.Client | None = None,
    ) -> None:
        self.requests_per_second = requests_per_second
        self.http = http or httpx.Client(
            timeout=httpx.Timeout(timeout_seconds, connect=10.0),
            headers={"User-Agent": f"{TOOL_NAME}/1.0"},
            follow_redirects=True,
        )

    def close(self) -> None:
        self.http.close()

    # The body of an answer, or None when PubChem has nothing (404, and 400 for a name it cannot read).
    # One request. A 503 whose throttling header says "blacklist" is PubChem refusing this address for
    # a while (2026-12-20): waiting in short pauses only prolongs it, so it is raised as `blacklisted`.
    def _send(self, url: str, fields: dict[str, str] | None) -> httpx.Response:
        response = self.http.post(url, data=fields) if fields is not None else self.http.get(url)
        if (
            response.status_code == 503
            and "blacklist" in response.headers.get("X-Throttling-Control", "").lower()
        ):
            raise PubChemError(BLACKLISTED)
        return response

    #
    # When PubChem is busy (503, 429) or the network drops, every thread waits out a pause that doubles
    # with each failure in a row (the 2026-12-20 run died on 30 refusals in a row at four a second), and
    # the request is then sent again; only after BUSY_RETRIES pauses does the failure go to the caller.
    def _call(
        self, path: str, checkpoint: Checkpoint, fields: dict[str, str] | None = None
    ) -> bytes | None:
        url = f"{PUG_URL}/{path}"
        for attempt in range(BUSY_RETRIES + 1):
            _wait_out(checkpoint)
            try:
                found = request_bytes(
                    lambda: self._send(url, fields),
                    limiter=_limiter,
                    rate=self.requests_per_second,
                    checkpoint=checkpoint,
                    error=PubChemError,
                    source="pubchem",
                )
            except PubChemError as exc:
                code = str(exc)
                if code == "http_400":
                    return None
                if not _busy(code) or attempt == BUSY_RETRIES:
                    raise
                _back_off()
            else:
                _recovered()
                return found
        raise PubChemError("unreachable")

    @staticmethod
    def _json(content: bytes) -> Any:
        try:
            return json.loads(content)
        except ValueError:
            raise PubChemError("invalid_response") from None

    # The identifier of the compound a name stands for, the first when it stands for several.
    def cid(self, name: str, checkpoint: Checkpoint) -> int | None:
        content = self._call("compound/name/cids/JSON", checkpoint, {"name": name})
        if content is None:
            return None
        try:
            found = self._json(content).get("IdentifierList", {}).get("CID", [])
            return int(found[0]) if found else None
        except (AttributeError, TypeError, ValueError):
            raise PubChemError("invalid_response") from None

    # The identifiers of the other forms of a structure ("same connectivity": isomers, salts), at most
    # MAX_FORMS, in PubChem's order.
    def forms(self, cid: int, checkpoint: Checkpoint) -> list[int]:
        content = self._call(
            f"compound/fastidentity/cid/{cid}/cids/JSON?identity_type=same_connectivity", checkpoint
        )
        if content is None:
            return []
        try:
            found = self._json(content).get("IdentifierList", {}).get("CID", [])
            return [int(other) for other in found if int(other) != cid][:MAX_FORMS]
        except (AttributeError, TypeError, ValueError):
            raise PubChemError("invalid_response") from None

    def weights(self, cids: Sequence[int], checkpoint: Checkpoint) -> dict[int, float]:
        found: dict[int, float] = {}
        for start in range(0, len(cids), WEIGHTS_BATCH):
            batch = ",".join(str(cid) for cid in cids[start : start + WEIGHTS_BATCH])
            content = self._call(f"compound/cid/{batch}/property/MolecularWeight/JSON", checkpoint)
            if content is None:
                continue
            try:
                for row in self._json(content)["PropertyTable"]["Properties"]:
                    weight = _number(str(row.get("MolecularWeight", "")))
                    if weight:
                        found[int(row["CID"])] = weight
            except (KeyError, TypeError, ValueError):
                raise PubChemError("invalid_response") from None
        return found

    # Every test of the compounds given (LIST_BATCH at most in one request; each row carries its
    # compound): one row per measured substance record, with the title and the value in uM that
    # PubChem itself computes where the test gives one.
    def tests(self, cids: Sequence[int], checkpoint: Checkpoint) -> list[ListedTest]:
        wanted = ",".join(str(cid) for cid in cids)
        content = self._call(f"compound/cid/{wanted}/assaysummary/CSV", checkpoint)
        if content is None:
            return []
        found: list[ListedTest] = []
        for row in csv.DictReader(io.StringIO(content.decode("utf-8", "replace"))):
            try:
                pmid = row["PubMed ID"].strip()
                found.append(
                    ListedTest(
                        aid=int(row["AID"]),
                        sid=int(row["SID"]),
                        cid=int(row["CID"]),
                        protein_target=bool(row["Target Accession"] or row["Target GeneID"]),
                        screening=row["Assay Type"] == "Screening",
                        activity=row["Activity Name"],
                        value_um=_number(row["Activity Value [uM]"]),
                        title=row["Assay Name"],
                        pmid=int(pmid) if pmid.isdigit() else None,
                    )
                )
            except (KeyError, ValueError):
                raise PubChemError("invalid_response") from None
        return found

    # One test's record, with the rows of the compounds given only. None when PubChem has no record
    # (the giant screenings answer 504 and are retried and then given up by the caller).
    def record(self, aid: int, cids: Sequence[int], checkpoint: Checkpoint) -> AssayRecord | None:
        wanted = ",".join(str(cid) for cid in sorted(cids))
        content = self._call(f"assay/aid/{aid}/JSON?cid={wanted}", checkpoint)
        if content is None:
            return None
        try:
            record = self._json(content)["PC_AssaySubmit"]
            description = record["assay"]["descr"]
            target = (description.get("target") or [{}])[0]
            columns = {int(c["tid"]): str(c["name"]) for c in description.get("results", [])}
            rows = []
            for row in record.get("data", []):
                cells: dict[str, Any] = {}
                for cell in row.get("data", []):
                    cells[columns.get(int(cell["tid"]), "")] = next(
                        iter(cell.get("value", {}).values()), None
                    )
                value = cells.get("Standard Value")
                rows.append(
                    RecordRow(
                        sid=int(row["sid"]),
                        measure=str(cells.get("Standard Type", "")),
                        relation=str(cells.get("Standard Relation", "")).strip("'"),
                        value=float(value)
                        if isinstance(value, (int, float)) and not isinstance(value, bool)
                        else None,
                        unit=str(cells.get("Standard Units", "")),
                    )
                )
            return AssayRecord(
                target_name=str(target.get("name", "")),
                organism="tax_id" in target.get("mol_id", {}),
                rows=tuple(rows),
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            raise PubChemError("invalid_response") from None
