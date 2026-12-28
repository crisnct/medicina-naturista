"""The local classifier model (message classification and condition identification): its
llama-server is started before the first call that needs it and stays, until a llama.cpp or Colibri
report takes its memory.

Only where the host agent starts the servers (backend.ai.server_loading); in native runs the
server is the operator's.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from backend.ai.server_loading import (
    LoadResult,
    is_loaded,
    load_through_agent,
    loads_through_agent,
)
from backend.config import settings
from backend.core.errors import ModelLoadRequired
from backend.core.llama_servers import server_alias

_ask_before_load: ContextVar[bool] = ContextVar("classifier_model_ask", default=False)


def _server() -> str:
    return server_alias(settings.medical_condition_ai_local_model)


# One request of the chat. With ask_before_load, a classification that needs the model while its
# server does not run raises ModelLoadRequired instead of starting it unannounced.
@contextmanager
def request_scope(*, ask_before_load: bool) -> Iterator[None]:
    token = _ask_before_load.set(ask_before_load)
    try:
        yield
    finally:
        _ask_before_load.reset(token)


# Called right before a request to the model.
def before_call() -> None:
    if _ask_before_load.get() and loads_through_agent() and not loaded():
        raise ModelLoadRequired("classifier")


def loaded() -> bool:
    return is_loaded(settings.condition_ai_local_base, _server())


# `busy` while a running llama.cpp report holds the memory it needs (the chat waits); `skipped`
# leaves the request to what there is.
def load() -> LoadResult:
    return load_through_agent(settings.condition_ai_local_base, _server(), from_chat=True)
