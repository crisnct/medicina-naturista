"""Embedding model profiles and the two clients of the one local model, Qwen3-Embedding-4B,
used both when syncing the index (scripts/build_hybrid_index.py) and when embedding a
query (ai/search.py).

Index builds embed the windows through the local vLLM server (the `vllm-embed` Compose
service, on the GPU, so neither the web app nor its Docker image needs torch). Questions
are embedded by a llama-server of the host on the CPU, so the GPU stays free for reports."""

from __future__ import annotations

from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable, Iterator

import numpy as np

from backend.ai.server_loading import ensure_loaded, is_loaded, load_through_agent
from backend.config import settings
from backend.core.errors import ApplicationError, LocalModelBusy
from backend.core.llama_servers import EMBEDDER_SERVER
from backend.core.texts import tr

# Instruction Qwen3-Embedding was trained to expect in front of a query (kept in
# English on purpose; the question itself stays Romanian). Neither vLLM nor llama-server adds
# it, so the code does. Changing it needs no reindex, but the retrieval evaluation must
# be rerun.
QWEN_QUERY_TEMPLATE = (
    "Instruct: Given a question about natural medicine in Romanian, retrieve passages "
    "from herbal and naturopathic texts that answer it\nQuery:{text}"
)

# Seconds one embeddings request may take; a request holds at most a few dozen windows.
VLLM_REQUEST_TIMEOUT_SECONDS = 600
# vLLM's uvicorn closes a keep-alive connection after 5 idle seconds. The client drops its own idle
# connections sooner, so it never sends on one the server is closing (index run 153 stopped on a
# RemoteProtocolError, 2026-12-15).
VLLM_KEEPALIVE_SECONDS = 2.0

# One question takes under 1 s on the CPU.
QUERY_TIMEOUT_SECONDS = 60
# The context and batch of the question embedder's llama-server (scripts.llm_host_agent); a
# question is far shorter.
QUERY_MAX_TOKENS = 1024


# Address of the vllm-embed server on this machine (Compose publishes it on the loopback only).
def vllm_embed_url() -> str:
    return f"http://127.0.0.1:{settings.vllm_embed_port}/v1"


@dataclass(frozen=True)
class EmbeddingProfile:
    """Everything that depends on the embedding model: its vector width, how a
    query and a passage are written for it, and the size of one embedding window."""

    name: str
    dimension: int
    query_template: str  # "{text}" is the user's question
    passage_template: str  # "{text}" is the fragment's context line plus window
    max_chars: int  # a longer fragment is embedded as overlapping windows
    overlap_chars: int
    # The alias of the llama-server that answers questions (a Q8_0 build of the same model).
    query_model: str = ""

    # The text fed to the model for a user question.
    def query_text(self, query: str) -> str:
        return self.query_template.format(text=query)

    # The text fed to the model for one window of a fragment.
    def passage_text(self, text: str) -> str:
        return self.passage_template.format(text=text)


PROFILES: dict[str, EmbeddingProfile] = {
    profile.name: profile
    for profile in (
        EmbeddingProfile(
            "Qwen/Qwen3-Embedding-4B",
            2560,
            QWEN_QUERY_TEMPLATE,
            "{text}",
            1400,
            240,
            EMBEDDER_SERVER,
        ),
    )
}

# The model the index is built with and queried with, unless --model says otherwise
# (KNOWLEDGE_INDEX_MODEL; an unknown name stops the start, see get_profile()).
DEFAULT_MODEL = settings.knowledge_index_model

# Simultaneous requests of the index build to the vllm-embed server (also its --max-num-seqs in
# docker-compose.yaml; measured: 24 give the top speed on the 4B model).
EMBEDDING_THREADS = 24


# Profile of a known model; an unknown name is an error, never a silent guess.
def get_profile(model_name: str) -> EmbeddingProfile:
    try:
        return PROFILES[model_name]
    except KeyError:
        raise ValueError(
            f"Unknown embedding model {model_name!r}; known models: {', '.join(sorted(PROFILES))}"
        ) from None


class VllmEmbedding:
    """Client of the local vLLM embedding server, used by the index build only. The server's
    precision is set in docker-compose.yaml; the server must already be running (see
    backend.ai.vllm_embed_server)."""

    def __init__(self, model_name: str) -> None:
        import httpx

        self._httpx = httpx
        self._model_name = model_name
        self._dimension = get_profile(model_name).dimension
        self._url = f"{vllm_embed_url()}/embeddings"
        self._threads = EMBEDDING_THREADS

    # One request: the vectors of `texts`, in order. A connection the server dropped before
    # answering is asked once more: nothing was computed for it. Any other HTTP or shape error
    # stops the build, because a wrong vector would be written to the index.
    def _request(self, client, texts: list[str]) -> list[np.ndarray]:
        payload = {"model": self._model_name, "input": texts}
        try:
            try:
                response = client.post(self._url, json=payload)
            except (self._httpx.RemoteProtocolError, self._httpx.ConnectError):
                response = client.post(self._url, json=payload)
            response.raise_for_status()
            rows = sorted(response.json()["data"], key=lambda row: row["index"])
        except (self._httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError(f"VLLM_EMBED_REQUEST_FAILED: {type(exc).__name__}") from None
        vectors = [np.asarray(row["embedding"], dtype=np.float32) for row in rows]
        if len(vectors) != len(texts) or any(v.shape != (self._dimension,) for v in vectors):
            raise RuntimeError("VLLM_EMBED_BAD_RESPONSE")
        return vectors

    # Embed `documents` in order, yielding one unit-length vector at a time. Up to
    # `EMBEDDING_THREADS` requests of `batch_size` windows are in flight; the server
    # regroups them into its own steps. `parallel` is ignored, kept for the build's protocol.
    def embed(
        self, documents: Iterable[str], batch_size: int = 16, parallel=None
    ) -> Iterator[np.ndarray]:
        texts = list(documents)
        batches = (texts[start : start + batch_size] for start in range(0, len(texts), batch_size))
        pending: deque[Future[list[np.ndarray]]] = deque()
        limit = 2 * self._threads  # bounded look-ahead keeps the memory and the progress honest
        timeout = self._httpx.Timeout(VLLM_REQUEST_TIMEOUT_SECONDS)
        pool = ThreadPoolExecutor(self._threads)
        try:
            with self._httpx.Client(
                timeout=timeout,
                limits=self._httpx.Limits(
                    max_connections=self._threads, keepalive_expiry=VLLM_KEEPALIVE_SECONDS
                ),
            ) as client:
                for batch in batches:
                    pending.append(pool.submit(self._request, client, batch))
                    if len(pending) >= limit:
                        yield from self._take(pending)
                while pending:
                    yield from self._take(pending)
        finally:
            pool.shutdown(wait=True, cancel_futures=True)

    @staticmethod
    def _take(pending: deque[Future[list[np.ndarray]]]) -> Iterator[np.ndarray]:
        yield from pending.popleft().result()


class LlamaServerQueryEmbedding:
    """Client of the host's llama-server that embeds questions on the CPU. Its Q8_0 vectors agree
    with the vLLM fp8 ones of the index to a cosine above 0.96 (mean 0.992) with the same ranking
    quality. An unreachable server stops the semantic search with SEMANTIC_MODEL_UNAVAILABLE;
    it never falls back to another signal quietly."""

    def __init__(self, profile: EmbeddingProfile) -> None:
        import httpx

        self._httpx = httpx
        self._profile = profile
        self._base = settings.query_embedding_api_base
        self._client = httpx.Client(timeout=httpx.Timeout(QUERY_TIMEOUT_SECONDS))

    # True when the question model's server runs, so a question needs no load first.
    def is_loaded(self) -> bool:
        return is_loaded(self._base, self._profile.query_model)

    # Has the host agent start the server, which stays. While a running report holds the RAM it
    # needs, LocalModelBusy: the chat waits and asks again. Without an agent the server is the
    # operator's.
    def load(self) -> None:
        result = load_through_agent(self._base, self._profile.query_model, from_chat=True)
        if result == "busy":
            raise LocalModelBusy("query_embedding")
        if result == "loaded" or self.is_loaded():
            return
        raise _semantic_model_unavailable()

    # The text as it is sent: the server refuses one above its context instead of cutting it, so a
    # longer one is sent as its first tokens, closed by the model's last (end of text) token. A
    # token holds at least one byte, so a short text needs no count.
    def _input(self, text: str) -> str | list[int]:
        if len(text.encode("utf-8")) < QUERY_MAX_TOKENS:
            return text
        response = self._client.post(
            f"{self._base.removesuffix('/v1')}/tokenize",
            json={"content": text, "add_special": True},
        )
        response.raise_for_status()
        tokens = response.json()["tokens"]
        if len(tokens) <= QUERY_MAX_TOKENS:
            return text
        return [*tokens[: QUERY_MAX_TOKENS - 1], tokens[-1]]

    # The vectors of `texts`, in order (not normalized: the caller does that).
    def query_embed(self, texts: list[str]) -> Iterator[np.ndarray]:
        ensure_loaded(self._base, self._profile.query_model)
        vectors: list[np.ndarray] = []
        try:
            # One text per request: the server's batch holds one full context.
            for text in texts:
                response = self._client.post(
                    f"{self._base}/embeddings",
                    json={"model": self._profile.query_model, "input": self._input(text)},
                )
                response.raise_for_status()
                row = response.json()["data"][0]["embedding"]
                vectors.append(np.asarray(row, dtype=np.float32))
        except (self._httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise _semantic_model_unavailable() from None
        if any(vector.shape != (self._profile.dimension,) for vector in vectors):
            raise _semantic_model_unavailable()
        yield from vectors


def _semantic_model_unavailable() -> ApplicationError:
    return ApplicationError(
        "SEMANTIC_MODEL_UNAVAILABLE", tr("errors.semantic_model_unavailable"), 503
    )


# The client of the vLLM server that embeds the index windows.
def create_embedding_model(model_name: str) -> VllmEmbedding:
    get_profile(model_name)  # unknown models fail here, before anything is loaded
    return VllmEmbedding(model_name)


@lru_cache(maxsize=4)
# The question embedder of the model the index was built with, memoized per process (it only
# holds an HTTP client; the model itself stays in its server).
def cached_query_model(model_name: str) -> LlamaServerQueryEmbedding:
    return LlamaServerQueryEmbedding(get_profile(model_name))
