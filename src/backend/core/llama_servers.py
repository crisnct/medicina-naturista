"""The llama-server processes of the app's own local models, besides the report models, by the
alias the LLM host agent starts them under (its table of servers repeats these names)."""

from __future__ import annotations

from typing import Final

# The two text models by the tag that the settings (with a `llamacpp-` prefix), the runs and the
# caches name them with, unchanged since Ollama served them, so the saved answers stay valid.
CLASSIFIER_TAG: Final = "qwen3.5:4b"
RANKINGS_TAG: Final = "qwen3.5:9b"
# The rankings' saved answers are keyed by the weights' digest: the one Ollama reported for this
# file, whose SHA-256 was checked when it was copied to llama.cpp.
RANKINGS_DIGEST: Final = "56671c2ab9385f9cfcb404638e32cd62d88e3501d44822208363c010179a3c90"


# The alias of the server that runs the model of a tag ("qwen3.5:9b" -> "qwen3.5-9b").
def server_alias(tag: str) -> str:
    return tag.replace(":", "-")


# Message classification and condition identification, on the CPU.
CLASSIFIER_SERVER: Final = server_alias(CLASSIFIER_TAG)
# The rankings' model, on the GPU, only while the rankings are built.
RANKINGS_SERVER: Final = server_alias(RANKINGS_TAG)
# The embedder of the questions, on the CPU.
EMBEDDER_SERVER: Final = "qwen3-embedding-4b"
