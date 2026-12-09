"""Shared compatibility constants for index creation and reading."""

from typing import Final

TEXT_REPR_VERSION: Final[str] = "13"

# The sync_metadata key of an index publication in progress (plan 2026-11-30, 3.1): the build writes it
# (the generation it will publish) before its first document and deletes it with the new generation.
# While it exists no reader trusts the index, whoever holds the writer lock: a build that died
# between its transactions leaves some documents new and the rest old.
PUBLICATION_MARKER_KEY: Final[str] = "index_publication"
