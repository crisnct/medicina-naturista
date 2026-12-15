"""The error text of a failed source (plan 2026-12-14, 5.6): enough for an AI agent that saw nothing.

Pure: the failure, the environment and the logs come in. Never the book's text, at most a page
number; the secrets of the environment are replaced by ***.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from backend.core.error_report import redact
from backend.core.ingestion import BatchSource, SourceError, WorkState, target_path
from backend.core.texts import tr

# What each step runs, relative to the repository.
STEP_SCRIPTS: Mapping[str, str] = {
    "upload": "src/backend/ai/ingestion_control.py",
    "verify": "src/scripts/ingest_sources.py",
    "merge": "src/scripts/merge_book_pdfs.py",
    "extract": "src/scripts/extract_pdf_markdown.py",
    "clean": "src/scripts/clean_documents.py",
    "translate": "src/scripts/translate_en_to_ro.py",
    "final_clean": "src/scripts/clean_documents.py",
}


@dataclass(frozen=True)
class Surroundings:
    """Where the failure happened, as far as the caller can see it."""

    repo_dir: str
    batch_dir: str
    log_path: str
    # Runs the failed step alone; None when no step of the process can be repeated.
    command: str | None = None
    trace: str | None = None
    log: str | None = None
    server_log: str | None = None
    environment: Sequence[tuple[str, str]] = ()


def step_label(step: str) -> str:
    return tr(f"interface.sources_step_{step}")


def _section(title: str, rows: Sequence[tuple[str, object | None]]) -> list[str]:
    lines = [f"- {label}: {value}" for label, value in rows if value not in (None, "")]
    return ["", f"## {title}", "", *lines] if lines else []


def _block(title: str, text: str | None) -> list[str]:
    return ["", f"## {title}", "", "```", text.strip("\n"), "```"] if text else []


def ingestion_report(
    source: BatchSource,
    work: WorkState,
    error: SourceError,
    around: Surroundings,
    environ: Mapping[str, str] | None = None,
) -> str:
    label = tr
    step = error["step"]
    size = sum(item["size"] for item in source["files"])
    progress = f"{work['done']} / {work['total']}" if work["total"] else None
    if progress:
        unit = "characters" if step == "translate" else "pages"
        progress = f"{progress} {label(f'interface.sources_unit_{unit}')}"
    lines = [
        f"# {label('interface.sources_report_title', name=source['dropped'])}",
        "",
        label("interface.sources_report_context", repo=around.repo_dir),
        *_section(
            label("interface.sources_report_source"),
            [
                (label("interface.sources_report_name"), source["dropped"]),
                (
                    label("interface.sources_report_kind"),
                    label(f"interface.sources_kind_{source['kind']}"),
                ),
                (label("interface.sources_report_files"), len(source["files"])),
                (label("interface.sources_report_size"), f"{size / 1024**2:.1f} MB"),
                (label("interface.sources_report_pages"), work["pages"]),
                (label("interface.sources_report_language"), source["language"]),
                (label("interface.sources_report_detected"), work["language"]),
                (
                    label("interface.sources_report_target"),
                    "documents/ro/"
                    + target_path(source["location"], source["subfolder"], source["name"]),
                ),
            ],
        ),
        *_section(
            label("interface.sources_report_failure"),
            [
                (label("interface.sources_report_step"), step_label(step)),
                (label("interface.sources_report_script"), STEP_SCRIPTS.get(step)),
                (label("interface.sources_report_progress"), progress),
                (label("interface.sources_report_time"), error["timeUtc"]),
                (
                    label("interface.sources_report_done"),
                    ", ".join(step_label(item) for item in work["finished"]),
                ),
            ],
        ),
        *_section(
            label("interface.sources_report_error"),
            [
                (label("interface.sources_report_code"), error["code"]),
                (label("interface.sources_report_type"), error["type"]),
                (label("interface.sources_report_message"), error["message"]),
            ],
        ),
        *_block("Traceback", around.trace),
        *_block(label("interface.sources_report_log"), around.log),
        *_block(label("interface.sources_report_server_log"), around.server_log),
        *_section(label("interface.sources_report_environment"), list(around.environment)),
        *_section(
            label("interface.sources_report_paths"),
            [
                (label("interface.sources_report_batch_dir"), around.batch_dir),
                (label("interface.sources_report_log_path"), around.log_path),
            ],
        ),
        *_block(label("interface.sources_report_command"), around.command),
    ]
    return redact("\n".join(lines) + "\n", environ)
