"""Collect the PDF links of the archive.org items that match the naturopathy title search.

    python -m scripts.archive_pdf_links [--output aiPlans/archive-org-pdf-links.jsonl]

The search page (`output=tables`) loads its rows from the `output=json` form of the same query, so
the script reads that form. For each identifier it asks the item's metadata and keeps one link: the
"Text PDF" file (shown as "PDF with text" on the site), else any other PDF file. Links use the
stable `archive.org/download/<identifier>/<file>` form, which redirects to the item's current
server. One JSON object per line ({"identifier", "title", "link"}, the title is the book's); items
without a PDF are skipped. Progress, rate and ETA go to the log. Lines added by hand may leave out
the "identifier"; the script reads only the "link" of the lines already in the file.

Stop and resume: Ctrl+C saves what is done and exits; running the same command again continues
with the identifiers not finished yet (listed in the `.done` file next to the output file).
Records are appended to the file from a buffer every 10 seconds, in the order the items finish.
Delete both files to start over.
"""

from __future__ import annotations

import argparse
import json
import logging
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote, urlencode

LOGGER = logging.getLogger("archive_pdf_links")

QUERY = (
    'title:(fitoterapie OR "medicina naturista" OR "tratamente naturiste" OR leacuri OR '
    'phytotherapy OR "herbal medicine" OR "naturopathic medicine" OR naturopathy OR '
    '"natural medicine" OR "natural treatments" OR "herbal treatments" OR remedies)'
)
SEARCH_URL = "https://archive.org/advancedsearch.php"
METADATA_URL = "https://archive.org/metadata/"
DOWNLOAD_URL = "https://archive.org/download/"
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "aiPlans" / "archive-org-pdf-links.jsonl"
USER_AGENT = "Mozilla/5.0 (compatible; medicina-naturista-link-collector)"
WORKERS = 8
RETRIES = 4
TIMEOUT_SECONDS = 60
TEXT_PDF_FORMAT = "Text PDF"
FLUSH_SECONDS = 10


def fetch_json(url: str) -> dict:
    for attempt in range(1, RETRIES + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt == RETRIES:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def search_identifiers() -> list[str]:
    params = urlencode(
        {"q": QUERY, "fl[]": "identifier", "rows": 6000, "page": 1, "output": "json"}
    )
    body = fetch_json(f"{SEARCH_URL}?{params}")["response"]
    identifiers = [doc["identifier"] for doc in body["docs"]]
    if len(identifiers) < body["numFound"]:
        LOGGER.warning(
            "only %d of %d results returned by the search", len(identifiers), body["numFound"]
        )
    return identifiers


def pick_pdf(files: list[dict]) -> tuple[str, str] | None:
    """The file name and which kind it is: "text" for Text PDF, "pdf" for any other PDF."""
    text_pdfs = [f["name"] for f in files if f.get("format") == TEXT_PDF_FORMAT]
    if text_pdfs:
        return text_pdfs[0], "text"
    other = [f["name"] for f in files if str(f.get("format", "")).endswith("PDF")]
    other += [
        f["name"] for f in files if f["name"].lower().endswith(".pdf") and f["name"] not in other
    ]
    return (other[0], "pdf") if other else None


def item_title(metadata: dict, identifier: str) -> str:
    title = metadata.get("metadata", {}).get("title") or identifier
    if isinstance(title, list):
        title = title[0] if title else identifier
    return " ".join(str(title).split())


def item_link(identifier: str) -> tuple[dict[str, str] | None, str]:
    """The item's record (identifier, title, link) or None, and the kind: text, pdf, none, error."""
    try:
        metadata = fetch_json(METADATA_URL + quote(identifier, safe=""))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        LOGGER.warning("%s: metadata failed (%s)", identifier, error)
        return None, "error"
    picked = pick_pdf(metadata.get("files", []))
    if picked is None:
        return None, "none"
    name, kind = picked
    link = f"{DOWNLOAD_URL}{quote(identifier, safe='')}/{quote(name, safe='/')}"
    return {"identifier": identifier, "title": item_title(metadata, identifier), "link": link}, kind


def format_duration(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    return f"{seconds // 3600:d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def read_lines(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {line for line in path.read_text(encoding="utf-8").splitlines() if line}


class Progress:
    """The JSONL file of records and the list of finished identifiers, appended to from buffers.

    New records and finished identifiers wait in memory and are appended to the two files at most
    every FLUSH_SECONDS (and once more on exit), so a stop loses at most those seconds of work.
    An identifier counts as finished once its metadata was read, with or without a PDF; failed
    requests are not recorded and are asked again on the next run.
    """

    def __init__(self, output: Path) -> None:
        output.parent.mkdir(parents=True, exist_ok=True)
        self.output = output
        self.done_path = output.with_suffix(".done")
        self.links = {json.loads(line)["link"] for line in read_lines(output)}
        self.done = read_lines(self.done_path)
        self.new_links: list[str] = []
        self.new_done: list[str] = []
        self.last_flush = time.monotonic()

    def add(self, identifier: str, record: dict[str, str] | None) -> None:
        if record and record["link"] not in self.links:
            self.links.add(record["link"])
            self.new_links.append(json.dumps(record, ensure_ascii=False))
        self.done.add(identifier)
        self.new_done.append(identifier)

    def flush(self, force: bool = False) -> None:
        if not force and time.monotonic() - self.last_flush < FLUSH_SECONDS:
            return
        self.last_flush = time.monotonic()
        if not self.new_links and not self.new_done:
            return
        for path, lines in ((self.output, self.new_links), (self.done_path, self.new_done)):
            with path.open("a", encoding="utf-8") as handle:
                handle.write("".join(f"{line}\n" for line in lines))
        LOGGER.info(
            "flushed %d links and %d identifiers to %s (%d links in total)",
            len(self.new_links), len(self.new_done), self.output, len(self.links),
        )  # fmt: skip
        self.new_links.clear()
        self.new_done.clear()


def collect(identifiers: list[str], progress: Progress) -> bool:
    """Ask the items not finished yet; returns False when stopped before the end."""
    pending = [name for name in identifiers if name not in progress.done]
    total = len(identifiers)
    already = total - len(pending)
    LOGGER.info("%d identifiers, %d already done, %d to do", total, already, len(pending))
    counts = {"text": 0, "pdf": 0, "none": 0, "error": 0}
    started = time.monotonic()
    pool = ThreadPoolExecutor(max_workers=WORKERS)
    futures = {pool.submit(item_link, name): name for name in pending}
    try:
        for count, future in enumerate(as_completed(futures), start=1):
            record, kind = future.result()
            counts[kind] += 1
            if kind != "error":
                progress.add(futures[future], record)
            progress.flush()
            elapsed = time.monotonic() - started
            eta = elapsed / count * (len(pending) - count)
            LOGGER.info(
                "%d/%d (%.1f%%) text=%d pdf=%d none=%d error=%d | %.1f items/s | elapsed %s | ETA %s",
                already + count, total, (already + count) * 100 / total, counts["text"],
                counts["pdf"], counts["none"], counts["error"], count / elapsed,
                format_duration(elapsed), format_duration(eta),
            )  # fmt: skip
        return True
    except KeyboardInterrupt:
        LOGGER.warning("stopped: saving what is done; run again to continue")
        return False
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
        progress.flush(force=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    progress = Progress(arguments.output)
    finished = collect(search_identifiers(), progress)
    LOGGER.info("%d links in %s", len(progress.links), arguments.output)
    return 0 if finished else 130


if __name__ == "__main__":
    raise SystemExit(main())
