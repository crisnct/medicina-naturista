"""A TestClient with a valid access code, whose every new session has accepted the terms, as the
real frontend does."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient as _TestClient

from backend.core.access_codes import AccessCodes, canonical, digest
from backend.core.consent import CONSENT_VERSION
from backend.web.main import ACCESS_COOKIE

ACCESS_CODE = canonical("TEST-TEST-TEST-TEST-TEST-TEST-TEST") or ""


class FakeAccessRepository:
    """Knows one code; every other answer is the empty table's."""

    def valid_until(self, code_hash):
        if code_hash == digest(ACCESS_CODE):
            return datetime.now(timezone.utc) + timedelta(days=30)
        return None

    def rows(self):
        return []


class TestClient(_TestClient):
    __test__ = False

    def __init__(self, app, **kwargs):
        super().__init__(app, **kwargs)
        dependencies = getattr(app.state, "dependencies", None)
        if dependencies is not None and dependencies.access_codes is None:
            dependencies.access_codes = AccessCodes("synthetic-key", FakeAccessRepository())
        self.cookies.set(ACCESS_COOKIE, ACCESS_CODE)

    # An explicit Cookie header replaces the client's own cookies, so the code is added to it.
    def request(self, method, url, **kwargs):
        headers = dict(kwargs.get("headers") or {})
        for name in headers:
            if name.lower() == "cookie":
                headers[name] += f"; {ACCESS_COOKIE}={ACCESS_CODE}"
        if headers:
            kwargs["headers"] = headers
        return super().request(method, url, **kwargs)

    def get(self, url, **kwargs):
        response = super().get(url, **kwargs)
        if str(url) == "/api/session" and response.status_code == 200:
            super().post(
                "/api/session/consent",
                json={
                    "termsAccepted": True,
                    "healthDataAccepted": True,
                    "adultConfirmed": True,
                    "version": CONSENT_VERSION,
                },
                headers=kwargs.get("headers"),
            )
        return response
