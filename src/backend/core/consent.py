"""Version of the terms and privacy text the consent screen shows, and the proof of each consent.

Bump the version whenever that text changes in substance: a session whose recorded version differs
is refused until the user accepts again, and the frontend asks again when its stored version differs.
"""

from __future__ import annotations

from typing import Protocol

CONSENT_VERSION = "v1.4"


class ConsentRecords(Protocol):
    """One row per consent given on the screen, without any identifying data (plan G3)."""

    def add(self, version: str, language: str) -> str: ...
    def exists(self, consent_id: str, version: str) -> bool: ...
