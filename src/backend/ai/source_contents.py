"""The amounts of the substances from the public sources, put over the model's (plan
2026-12-24-cantitati-din-surse-publice-pentru-substante, step 7). Pure logic.

Dr. Duke's amount of a substance replaces the model's range for the same product and substance; a
substance only Dr. Duke gives enters when the level already knows it (a Romanian name and activities, so
no new request to the model); a substance only the model gave stays as it was. A product keeps its ten
largest amounts, as the model's list did (the user, 2026-12-24).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from backend.ai.duke_contents import (
    OIL_BASIS,
    PLANT_BASIS,
    SOURCE,
    DukeRow,
    binomial,
    chemical_key,
    choose_amount,
    part_counts,
)
from backend.ai.herb_substances import (
    MAX_SUBSTANCES,
    ProductContent,
    ProductResult,
    SubstanceResult,
    central_amount,
    is_essential_oil,
)
from backend.ai.herbs import Herb

# Dr. Duke's rows by the genus and species of the plant.
DukeIndex = Mapping[str, Sequence[DukeRow]]


@dataclass(frozen=True)
class DukeFigures:
    """What the phase did, for the run's counters."""

    products: int = 0
    # Products with a plant name (or an essential-oil source) whose plant has no amount in Dr. Duke.
    not_found: int = 0
    replaced: int = 0
    added: int = 0
    narrowed: int = 0
    # Amounts left out because the product's ten largest were kept.
    cut: int = 0

    def counters(self) -> dict[str, int]:
        return {
            "duke_products": self.products,
            "duke_products_not_found": self.not_found,
            "duke_replaced": self.replaced,
            "duke_added": self.added,
            "duke_narrowed": self.narrowed,
            "duke_cut": self.cut,
        }


# A chemical of Dr. Duke's key -> the key of the substance of the run it is: by its own name or by one
# of the reviewed other names of a substance (migration 108).
def _lookup(
    substances: Mapping[str, SubstanceResult], synonyms: Mapping[str, tuple[str, str]]
) -> dict[str, str]:
    found: dict[str, str] = {}
    for key in sorted(substances):
        found.setdefault(chemical_key(key), key)
    for name_key, (kept, _name) in sorted(synonyms.items()):
        if kept in substances:
            found.setdefault(chemical_key(name_key), kept)
    return found


def merge_duke(
    herbs: Sequence[Herb],
    products: Sequence[ProductResult],
    substances: Mapping[str, SubstanceResult],
    synonyms: Mapping[str, tuple[str, str]],
    duke: DukeIndex,
    oil_sources: Mapping[str, str],
) -> tuple[list[ProductResult], DukeFigures]:
    """The products with Dr. Duke's amounts over the model's, and what was done. `herbs` and `products`
    are in the same order. A plant product is matched by the genus and species of its Latin name, an
    essential-oil product by the reviewed list `oil_sources` (its Romanian name -> the plant) and only to
    the amounts of the plant's essential oil."""
    lookup = _lookup(substances, synonyms)
    merged: list[ProductResult] = []
    covered = not_found = replaced = added = narrowed = cut = 0
    for herb, product in zip(herbs, products, strict=True):
        oil = is_essential_oil(herb)
        plant = oil_sources.get(herb.ro) if oil else binomial(herb.latin)
        if plant is None:
            merged.append(product)
            continue
        basis = OIL_BASIS if oil else PLANT_BASIS
        rows = [row for row in duke.get(plant, ()) if row.basis == basis]
        if not rows:
            not_found += 1
            merged.append(product)
            continue
        counts = part_counts(rows)
        by_key: dict[str, list[DukeRow]] = {}
        for row in rows:
            kept = lookup.get(row.key)
            if kept is not None:
                by_key.setdefault(kept, []).append(row)
        model = {content.key: content for content in product.contents}
        contents = dict(model)
        used = 0
        for key, found in sorted(by_key.items()):
            held = model.get(key)
            if held is None and not substances[key].activities:
                continue
            amount = choose_amount(found, held.part if held else None, counts)
            if amount is None:
                continue
            used += 1
            narrowed += amount.narrowed
            replaced += held is not None
            added += held is None
            contents[key] = ProductContent(
                key,
                held.name if held else substances[key].name_en,
                OIL_BASIS if oil else amount.part,
                basis,
                amount.low,
                amount.high,
                amount.low,
                amount.high,
                held.answers if held else 1,
                SOURCE,
            )
        if not used:
            merged.append(product)
            continue
        covered += 1
        ranked = sorted(
            contents.values(),
            key=lambda content: (
                -central_amount(content.product_min, content.product_max),
                content.name,
            ),
        )
        cut += max(len(ranked) - MAX_SUBSTANCES, 0)
        merged.append(replace(product, contents=tuple(ranked[:MAX_SUBSTANCES])))
    return merged, DukeFigures(covered, not_found, replaced, added, narrowed, cut)
