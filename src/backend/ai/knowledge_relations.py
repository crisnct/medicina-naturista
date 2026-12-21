"""The groups of fact relations that the levels built from the corpus read, defined once (plan
C8)."""

from __future__ import annotations

# A use of the subject for the object. Against an UNSAFE relation on the same pair it is a conflict,
# like a use against a warning in herb_positive (`mixed`). `causes` is no warning: on run 14 most of
# its "conflicts" were a deficiency ("lack of vitamin A causes night blindness" against "vitamin A
# treats it").
POSITIVE_RELATIONS = frozenset({"helps", "treats", "prevents"})
# A warning against the use: who must not take it, where it needs care, what it does wrong.
UNSAFE_RELATIONS = frozenset({"contraindicated", "caution", "side_effect"})
# Every safety claim: the warnings and what the subject must not be combined with.
SAFETY_RELATIONS = UNSAFE_RELATIONS | {"interacts"}
# How to prepare or dose a remedy.
USAGE_RELATIONS = frozenset({"preparation", "dose"})
# The product's properties and constituents (the B terms of the links, plan 3.5b). A tuple: the
# themes hash it in this order.
BODY_RELATIONS = ("property", "contains")
