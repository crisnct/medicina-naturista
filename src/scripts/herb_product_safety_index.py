"""The safety lists of the products: the bilingual extension, from the model's own knowledge of each product."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from typing import Any

import psycopg

from backend.ai.client import AIUnavailable
from backend.ai.herb_product_safety_repository import ProductSafetyRepository
from backend.config import Settings, parse_safety_scope, safety_vllm_choice
from backend.core.errors import ApplicationError, OperationCancelled
from backend.core.language import language_scope, validate_language
from backend.core.operation_context import OperationBudget, operation_budget
from scripts.herb_index_requests import emit_index_event, model_digest
from scripts.herb_product_safety_extension import ExtensionCoordinator, vllm_digest
from scripts.herb_safety_index import format_duration, workflow_progress


def run_product_safety_index(
    settings: Settings,
    *,
    analyze: bool = False,
    publish: str | None = None,
    resume: str | None = None,
    cancel: Callable[[], None] | None = None,
    counters: dict[str, Any] | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    # `limit` (the extension only): see ExtensionCoordinator. `cancel` raises OperationCancelled
    # when the admin stops the level (checked between two
    # requests, the answers already cached are kept); `counters` is the caller's own dict, which
    # the run fills and the learning window reads while it works.
    # Product safety is the bilingual extension's alone: the old single-product flow is gone
    # (review 2026-12-15, C5), so an empty HERB_SAFETY_EXTENSION_PRODUCTS means no safety lists.
    if parse_safety_scope(settings.herb_safety_extension_products).mode == "off":
        raise ValueError("HERB_SAFETY_EXTENSION_OFF")
    repository = ProductSafetyRepository()
    started = time.monotonic()
    counters = counters if counters is not None else {}
    counters.update(stage="herb_product_safety", progress_stage="product_safety_inventory")
    coordinator: ExtensionCoordinator | None = None
    stopped = threading.Event()

    def progress() -> None:
        elapsed = time.monotonic() - started
        counters["elapsed(hh:mm:ss)"] = format_duration(elapsed)
        counters["ai_requests_sent_total"] = counters.get("product_safety_ai_requests", 0)
        emit_index_event(
            {
                **counters,
                **workflow_progress(
                    counters,
                    elapsed,
                    coordinator.progress_metrics() if coordinator else None,
                ),
            }
        )

    def heartbeat() -> None:
        while not stopped.wait(60):
            progress()

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        with operation_budget(
            OperationBudget(
                started + settings.herb_safety_build_timeout_seconds,
                time.monotonic,
                cancel or (lambda: None),
            )
        ):
            if publish:
                # Each generation owns its language pointer, whatever --language says.
                language = repository.run_language(publish)
                # A run records the digest of the model that generated it.
                choice = safety_vllm_choice(settings)
                run_digest = (
                    vllm_digest(choice)
                    if choice
                    else model_digest(
                        replace(
                            settings,
                            herb_association_ai_model=settings.herb_safety_generation_model,
                        )
                    )
                )
                with language_scope(validate_language(language)) if language else nullcontext():
                    repository.publish(publish, settings, digest=run_digest)
                counters.update(run_id=publish, status="published", progress_stage="publication")
                return counters
            if resume and repository.run_state(resume) != "preparing":
                raise ValueError("HERB_PRODUCT_SAFETY_RESUME_NOT_FOUND")
            coordinator = ExtensionCoordinator(settings, repository, counters=counters, limit=limit)
            if analyze:
                return coordinator.analyze()
            coordinator.prepare()
            if limit is None:
                counters.update(run_id=counters["run_id_ro"], status="ready")
            return counters
    except (
        AIUnavailable,
        ApplicationError,
        ValueError,
        psycopg.Error,
        OSError,
        OperationCancelled,
    ) as error:
        counters.update(status="failed", error=type(error).__name__)
        raise
    finally:
        stopped.set()
        thread.join(timeout=1)
        progress()
