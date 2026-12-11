"""What levels 0-2 of the learning were built with (plan 2026-11-30): the hash each one's run records.

The levels themselves are scripts (knowledge_index_build, knowledge_rankings_build,
knowledge_safety_build); the learning window compares a published run's hash and model with these to
tell that another model, prompt or text representation makes it outdated.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from backend.ai import index_constants
from backend.ai.embedding_model import DEFAULT_MODEL, get_profile
from backend.ai.herb_association_classification import semantic_config
from backend.ai.herb_product_safety import STAGES, product_semantic, run_semantic
from backend.ai.index_state import passage_profile
from backend.config import Settings
from backend.core.language import LANGUAGES, language_scope


def _sha256(payload: Any) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


# Level 0: the embedding model, the passage profile and the text representation of the index.
def index_model() -> str:
    return DEFAULT_MODEL


def index_prompt_sha256(model_name: str | None = None) -> str:
    profile = get_profile(model_name or index_model())
    return _sha256(
        [
            index_constants.TEXT_REPR_VERSION,
            passage_profile(profile),
            profile.name,
            profile.dimension,
        ]
    )


# Level 1: the model that classifies the herb-condition pairs and the semantic policy of the
# classification (the rules, the prompt and the model's context) in the language in scope.
def positive_model(settings: Settings) -> str:
    return settings.herb_association_ai_model


def positive_prompt_sha256(settings: Settings) -> str:
    return _sha256(semantic_config(settings))


# Level 2: the model of the bilingual safety answers (the one of the rankings without the
# extension, which then has nothing to build) and the products, models and prompts it was built for.
def safety_model(settings: Settings) -> str:
    return settings.herb_safety_generation_model or settings.herb_association_ai_model


# With the bilingual extension, what its runs are made with (run_semantic: the prompt, the
# validation and filter versions, the model and the products); without it, the single-product
# flow's semantics, as before (plan 2026-12-11, F1).
def safety_prompt_sha256(settings: Settings) -> str:
    semantic = {}
    for language in LANGUAGES:
        with language_scope(language):
            semantic[language] = (
                run_semantic(settings, language, STAGES)
                if settings.herb_safety_extension_products
                else product_semantic(settings)
            )
    return _sha256(
        [
            settings.herb_safety_extension_products,
            settings.herb_safety_generation_model,
            semantic,
        ]
    )
