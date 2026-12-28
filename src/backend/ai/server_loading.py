"""The app's own local models run on llama-server processes of the host, which the LLM host agent
starts: a client has its server started before a request. A server stays until a report takes its
memory (ai.model_runtime).

The web app registers the loader at startup when it has an llm-orchestrator (VllmRuntime relays
the calls to the agent), and a script on the host registers it the same way
(ai.model_runtime.use_host_servers). Without one (native runs) the servers are the operator's.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Literal

import httpx

from backend.ai.providers import LOCAL_HOSTS
from backend.core.operation_context import ReportActivity, emit_report_activity

logger = logging.getLogger("naturist.server_loading")

# `busy`: a start for the chat would take the memory a running llama.cpp report uses, so the chat
# waits; `skipped`: no start (none registered, a Colibri report running, or the agent failed), so
# the request itself finds what there is.
LoadResult = Literal["loaded", "busy", "skipped"]
# The server's address, its alias, for the chat -> the outcome.
Loader = Callable[[str, str, bool], LoadResult]

_PROBE_TIMEOUT = httpx.Timeout(2.0, connect=1.0)
_loader: Loader | None = None


def use_loader(loader: Loader | None) -> None:
    global _loader
    _loader = loader


# True when the agent starts the servers.
def loads_through_agent() -> bool:
    return _loader is not None


# A start for the chat (from_chat) may answer `busy`; the requests' own starts never wait.
def load_through_agent(base_url: str, alias: str, *, from_chat: bool = False) -> LoadResult:
    if _loader is None:
        return "skipped"
    return _loader(base_url, alias, from_chat)


# Before a request to one of the app's servers: one that does not run is started by the agent.
def ensure_loaded(base_url: str, alias: str) -> None:
    if _loader is None or (httpx.URL(base_url).host or "") not in LOCAL_HOSTS:
        return
    if is_loaded(base_url, alias):
        return
    # Inside a report the job shows the model warm-up while the agent loads; elsewhere no-op.
    emit_report_activity(ReportActivity("model_loading"))
    try:
        result = _loader(base_url, alias, False)
    finally:
        emit_report_activity(ReportActivity("model_loaded"))
    if result != "loaded":
        logger.info("server_start_left_to_request model=%s", alias)


# Whether the server at `base_url` serves `alias`: llama-server answers nothing but 503 until its
# model is loaded, and a server that does not run answers nothing.
def is_loaded(base_url: str, alias: str) -> bool:
    try:
        response = httpx.get(f"{base_url}/models", timeout=_PROBE_TIMEOUT)
        response.raise_for_status()
        return any(item.get("id") == alias for item in response.json().get("data") or [])
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return False
