"""Messages the application writes for the admin on its own initiative (plan 2026-11-27, 8.3).

Code writes an event kind with numbers and short codes; the text per interface language comes
from the catalogs, so a message can only state what the data says. The kinds are the CHECK list of
migration 057_admin_notices.sql.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from backend.core.learning import (
    DOSSIERS_LEVEL,
    DREAMS_LEVEL,
    FACTS_LEVEL,
    INDEX_LEVEL,
    LINKS_LEVEL,
    MICROBES_LEVEL,
    POSITIVE_LEVEL,
    SAFETY_LEVEL,
    SUBSTANCES_LEVEL,
    THEMES_LEVEL,
)
from backend.core.text_contract import TEXT_PARAMETERS
from backend.core.texts import tr

# The name of each level in its text keys (interface.learning_level_<name>); a notice stores the
# level's number.
LEVEL_KEYS: Mapping[int, str] = {
    INDEX_LEVEL: "index",
    POSITIVE_LEVEL: "rankings",
    SAFETY_LEVEL: "safety",
    SUBSTANCES_LEVEL: "substances",
    MICROBES_LEVEL: "microbes",
    FACTS_LEVEL: "facts",
    DOSSIERS_LEVEL: "dossiers",
    THEMES_LEVEL: "themes",
    LINKS_LEVEL: "links",
    DREAMS_LEVEL: "dreams",
}
# A run of the links whose model candidates were rejected above this share, from this many
# candidates, is unusual (the sample runs of E11c rejected 3 to 25% of 60).
REJECTION_SHARE_ALERT = 0.4
REJECTION_MIN_CANDIDATES = 20
# The longest error code a failure message quotes.
MAX_ERROR_CHARS = 160
# The labelled queries of tests/eval the search formula was evaluated on before it could use part
# of them.
LABELLED_QUERIES = 120

# The parameters each kind carries, all required.
KIND_PARAMETERS: Mapping[str, tuple[str, ...]] = {
    "learning_finished": ("level", "language", "items"),
    "learning_stopped": ("level", "language", "done", "total"),
    "learning_failed": ("level", "language", "error"),
    "level_not_published": ("level", "language", "reason"),
    "removal_confirmation": ("language", "removed", "processed", "percent"),
    "safety_conflicts_new": ("language", "count"),
    "rejection_rate_high": ("language", "rejected", "total", "percent"),
    "prompt_variant_applied": (
        "language",
        "old_id",
        "new_id",
        "dev_old",
        "dev_new",
        "test_old",
        "test_new",
    ),
    # A better search score formula (plan 8.5, stage E13): the formula in force and the proposed one
    # with their K, the nDCG@10 figures in percent (total, without and with a condition) and the
    # labelled queries they were measured on, of all of them (a run on part of them, plan 2026-12-08).
    "search_formula_better": (
        "current",
        "current_k",
        "proposed",
        "k",
        "ndcg_old",
        "ndcg_new",
        "without_old",
        "without_new",
        "with_old",
        "with_new",
        "queries",
        "total",
    ),
    # The dreams (plan 2026-12-08, 6-7): an epoch published, one not published (reason: no_new, no
    # new hypothesis; incomplete, an item without a vector), the first publication waiting for the
    # admin's review (the run and its review file), the saturation of the loop and the new safety
    # concerns of an epoch.
    "dreams_epoch_published": ("language", "epoch", "new", "population"),
    "dreams_epoch_rejected": ("language", "epoch", "reason"),
    "dreams_review_needed": ("language", "run", "file"),
    "dreams_saturated": ("language", "per_hour", "first_hour"),
    "dreams_safety_concern": ("language", "epoch", "count"),
    # The dreams found no KGE scores of the published run of the links (plan 2026-12-15, P24).
    "kge_scores_missing": ("language", "run"),
}


@dataclass(frozen=True)
class AdminNotice:
    notice_id: int
    kind: str
    params: Mapping[str, Any]
    created_utc: str


def validated_params(kind: str, params: Mapping[str, Any]) -> dict[str, Any]:
    expected = KIND_PARAMETERS.get(kind)
    if expected is None or set(params) != set(expected):
        raise ValueError(f"Admin notice {kind!r}: expected parameters {expected}")
    clean = dict(params)
    if "error" in clean:
        clean["error"] = str(clean["error"])[:MAX_ERROR_CHARS]
    return clean


# The message in the given interface language; the level's name comes from the learning window's
# texts. A notice the catalog cannot render (an old kind) raises, and the endpoint skips it.
def render_notice(notice: AdminNotice, language: str) -> str:
    params = dict(notice.params)
    # The better formulas announced before the dataset sizes (2026-12-08) were all measured on the
    # 120 labelled queries.
    if notice.kind == "search_formula_better":
        params.setdefault("queries", LABELLED_QUERIES)
        params.setdefault("total", LABELLED_QUERIES)
    if "level" in params:
        params["level_name"] = tr(
            f"interface.learning_level_{LEVEL_KEYS[int(params['level'])]}", language=language
        )
    key = f"admin_notices.{notice.kind}"
    # `language` is tr's own keyword, so the knowledge language is the text parameter `lang`.
    if "language" in params:
        params["lang"] = str(params["language"]).upper()
    values = {name: params[name] for name in TEXT_PARAMETERS[key]}
    return tr(key, language=language, **values)
