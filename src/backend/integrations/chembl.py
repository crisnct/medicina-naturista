"""ChEMBL's REST API (plan 2026-12-22-indicatii-chembl-detalii-substanta.md): the database's version, the
whole table of clinical indications and the names of the molecules it mentions.

Every request is a GET that carries only ChEMBL's own identifiers and page numbers: nothing of the
application's database leaves the machine. At most three requests a second; every failure is an error
with a code that carries nothing of the request.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Sequence
from typing import Any

import httpx

from backend.integrations.rate_limit import Checkpoint, RateLimiter, hide_address, request_bytes

CHEMBL_URL = "https://www.ebi.ac.uk/chembl/api/data/"
# A generic client name; no e-mail is sent.
TOOL_NAME = "catalog-lookup"
REQUESTS_PER_SECOND = 3
TIMEOUT_SECONDS = 120.0
# Indication rows of one page, and molecules of one request (their identifiers are in the address).
PAGE = 1000
BATCH = 80
MOLECULE_FIELDS = "molecule_chembl_id,pref_name,molecule_synonyms,molecule_type"

# A busy ChEMBL (or a dropped network) is waited out: the first pause, doubling up to the longest, and
# how many times a request is sent again after a pause.
BUSY_RETRIES = 4
FIRST_PAUSE_SECONDS = 10.0
LONGEST_PAUSE_SECONDS = 120.0

# Called after every page or batch with the number read and the number to read.
Progress = Callable[[int, int], None]

_limiter = RateLimiter()


class ChemblError(Exception):
    pass


# A failure worth waiting out: ChEMBL says it is busy or failing, or the request did not reach it.
def _busy(code: str) -> bool:
    return code == "http_429" or not code.startswith(("http_4", "invalid_", "response_"))


class ChemblClient:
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
            headers={"User-Agent": f"{TOOL_NAME}/1.0", "Accept": "application/json"},
            follow_redirects=True,
        )
        hide_address(CHEMBL_URL)

    def close(self) -> None:
        self.http.close()

    def _get(self, path: str, checkpoint: Checkpoint) -> dict[str, Any]:
        for attempt in range(BUSY_RETRIES + 1):
            try:
                content = request_bytes(
                    lambda: self.http.get(CHEMBL_URL + path),
                    limiter=_limiter,
                    rate=self.requests_per_second,
                    checkpoint=checkpoint,
                    error=ChemblError,
                    source="chembl",
                )
            except ChemblError as exc:
                if not _busy(str(exc)) or attempt == BUSY_RETRIES:
                    raise
                until = time.monotonic() + min(
                    LONGEST_PAUSE_SECONDS, FIRST_PAUSE_SECONDS * 2**attempt
                )
                while time.monotonic() < until:
                    checkpoint()
                    time.sleep(0.5)
                continue
            if content is None:
                raise ChemblError("http_404")
            try:
                found = json.loads(content)
            except ValueError:
                raise ChemblError("invalid_response") from None
            if not isinstance(found, dict):
                raise ChemblError("invalid_response")
            return found
        raise ChemblError("unreachable")

    # The version of the database ("ChEMBL_37") and its release date.
    def version(self, checkpoint: Checkpoint) -> tuple[str, str]:
        status = self._get("status.json", checkpoint)
        version = status.get("chembl_db_version")
        released = status.get("chembl_release_date")
        if not isinstance(version, str) or not version or not isinstance(released, str):
            raise ChemblError("invalid_response")
        return version, released

    # Every row of the drug_indication table. A table that came in short is an error, never a
    # smaller table.
    def indications(self, checkpoint: Checkpoint, progress: Progress) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        offset, total = 0, 1
        while offset < total:
            data = self._get(f"drug_indication.json?limit={PAGE}&offset={offset}", checkpoint)
            try:
                total = int(data["page_meta"]["total_count"])
                page = list(data["drug_indications"])
            except (KeyError, TypeError, ValueError):
                raise ChemblError("invalid_response") from None
            rows += page
            offset += PAGE
            progress(len(rows), total)
        if not rows or len(rows) != total:
            raise ChemblError("invalid_response")
        return rows

    # The records of the molecules asked for, with their names and synonyms.
    def molecules(
        self, identifiers: Sequence[str], checkpoint: Checkpoint, progress: Progress
    ) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for start in range(0, len(identifiers), BATCH):
            part = identifiers[start : start + BATCH]
            data = self._get(
                f"molecule.json?molecule_chembl_id__in={','.join(part)}&limit={BATCH}"
                f"&only={MOLECULE_FIELDS}",
                checkpoint,
            )
            records = data.get("molecules")
            if not isinstance(records, list):
                raise ChemblError("invalid_response")
            found += records
            progress(start + len(part), len(identifiers))
        if identifiers and not found:
            raise ChemblError("invalid_response")
        return found
