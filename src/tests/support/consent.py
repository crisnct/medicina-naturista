"""A TestClient whose every new session has accepted the terms, as the real frontend does."""

from __future__ import annotations

from fastapi.testclient import TestClient as _TestClient

from backend.core.consent import CONSENT_VERSION


class TestClient(_TestClient):
    __test__ = False

    def get(self, url, **kwargs):
        response = super().get(url, **kwargs)
        if str(url) == "/api/session" and response.status_code == 200:
            super().post(
                "/api/session/consent",
                json={
                    "termsAccepted": True,
                    "healthDataAccepted": True,
                    "version": CONSENT_VERSION,
                },
                headers=kwargs.get("headers"),
            )
        return response
