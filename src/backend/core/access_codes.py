"""Access codes of the named users. Only a nonce and the code's SHA-256 digest are persisted."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, TypedDict

import psycopg
from psycopg.rows import class_row

from backend.core.errors import ApplicationError
from backend.core.texts import tr

# Crockford's base 32: no I, L, O or U, which are misread or misheard.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_CHARS = 28  # 5 bits each: 140 bits, so a code cannot be guessed and needs no salt.
GROUP_CHARS = 4
# The periods the administrator chooses from, as PostgreSQL intervals (calendar months and years).
Period = Literal["1h", "1m", "3m", "1y"]
PERIODS: dict[Period, str] = {"1h": "1 hour", "1m": "1 month", "3m": "3 months", "1y": "1 year"}
MAX_NAME_CHARS = 80

_CODE_RE = re.compile(f"[{ALPHABET}]{{{CODE_CHARS}}}")
# What a typed or pasted code may carry between its groups, dashes of any kind included.
_SEPARATORS = re.compile(r"[\s\-‐-―−]+")
_MISREAD = str.maketrans({"O": "0", "I": "1", "L": "1"})

AccessStatus = Literal["active", "expired", "revoked"]


class AccessUser(TypedDict):
    id: int
    name: str
    # None when OWNER_KEY changed since: the code still works, but cannot be shown again.
    code: str | None
    createdUtc: str
    expiresUtc: str
    status: AccessStatus


@dataclass(frozen=True)
class AccessUserRow:
    access_user_id: int
    name: str
    code_nonce: str
    code_hash: str
    created_at: datetime
    expires_at: datetime
    revoked_at: datetime | None
    expired: bool


class AccessUserRepository(Protocol):
    def valid_until(self, code_hash: str) -> datetime | None: ...
    def rows(self) -> list[AccessUserRow]: ...
    def add(self, name: str, code_nonce: str, code_hash: str, interval: str) -> None: ...
    def renew(self, user_id: int, code_nonce: str, code_hash: str, interval: str) -> bool: ...
    def revoke(self, user_id: int) -> bool: ...
    def delete(self, user_id: int) -> bool: ...


_COLUMNS = (
    "access_user_id, name, code_nonce, code_hash, created_at, expires_at, revoked_at, "
    "expires_at <= CURRENT_TIMESTAMP AS expired"
)


class PostgresAccessUserRepository:
    """Short-lived connections with bounded timeouts, as for the owner's sessions: a check never
    waits behind a search for a pool connection. The database's clock and calendar decide."""

    def __init__(self, database_url: str) -> None:
        self._database_url = database_url

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(
            self._database_url, connect_timeout=5, options="-c statement_timeout=5000"
        )

    def _rows(self, query: str, parameters: tuple[object, ...]) -> list[tuple[datetime]]:
        try:
            with self._connect() as connection:
                return connection.execute(query, parameters).fetchall()
        except psycopg.Error:
            # Do not echo database exceptions: connection strings may contain credentials.
            raise unavailable() from None

    def valid_until(self, code_hash: str) -> datetime | None:
        rows = self._rows(
            "SELECT expires_at FROM access_users WHERE code_hash = %s AND revoked_at IS NULL "
            "AND expires_at > CURRENT_TIMESTAMP",
            (code_hash,),
        )
        return rows[0][0] if rows else None

    def rows(self) -> list[AccessUserRow]:
        try:
            with (
                self._connect() as connection,
                connection.cursor(row_factory=class_row(AccessUserRow)) as cursor,
            ):
                return cursor.execute(
                    f"SELECT {_COLUMNS} FROM access_users ORDER BY lower(name), access_user_id"
                ).fetchall()
        except psycopg.Error:
            raise unavailable() from None

    def add(self, name: str, code_nonce: str, code_hash: str, interval: str) -> None:
        self._rows(
            "INSERT INTO access_users (name, code_nonce, code_hash, expires_at) "
            "VALUES (%s, %s, %s, CURRENT_TIMESTAMP + %s::interval) "
            "RETURNING expires_at",
            (name, code_nonce, code_hash, interval),
        )

    def renew(self, user_id: int, code_nonce: str, code_hash: str, interval: str) -> bool:
        return bool(
            self._rows(
                "UPDATE access_users SET code_nonce = %s, code_hash = %s, revoked_at = NULL, "
                "created_at = CURRENT_TIMESTAMP, "
                "expires_at = CURRENT_TIMESTAMP + %s::interval "
                "WHERE access_user_id = %s RETURNING expires_at",
                (code_nonce, code_hash, interval, user_id),
            )
        )

    def revoke(self, user_id: int) -> bool:
        return bool(
            self._rows(
                "UPDATE access_users SET revoked_at = COALESCE(revoked_at, CURRENT_TIMESTAMP) "
                "WHERE access_user_id = %s RETURNING expires_at",
                (user_id,),
            )
        )

    def delete(self, user_id: int) -> bool:
        return bool(
            self._rows(
                "DELETE FROM access_users WHERE access_user_id = %s RETURNING expires_at",
                (user_id,),
            )
        )


def unavailable() -> ApplicationError:
    return ApplicationError("ACCESS_UNAVAILABLE", tr("errors.access_unavailable"), 503)


# One answer for a missing, wrong, expired or revoked code: the reason is never told.
def access_required() -> ApplicationError:
    return ApplicationError("ACCESS_REQUIRED", tr("errors.access_required"), 403)


# The typed code as stored and compared, or None when it cannot be one. Case, spaces, dashes and
# the letters the alphabet leaves out do not matter.
def canonical(code: str) -> str | None:
    plain = _SEPARATORS.sub("", code).upper().translate(_MISREAD)
    return plain if _CODE_RE.fullmatch(plain) else None


def grouped(code: str) -> str:
    return "-".join(
        code[start : start + GROUP_CHARS] for start in range(0, CODE_CHARS, GROUP_CHARS)
    )


def digest(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


class AccessCodes:
    def __init__(self, key: str, repository: AccessUserRepository) -> None:
        self._key = key.encode("utf-8")
        self.repository = repository

    # Computed from the key and the nonce, so a stolen database alone gives no code.
    def _code(self, nonce: str) -> str:
        bits = int.from_bytes(
            hmac.new(self._key, f"access-code.v1.{nonce}".encode("ascii"), hashlib.sha256).digest()
        )
        return "".join(ALPHABET[(bits >> (5 * index)) & 31] for index in range(CODE_CHARS))

    def _new(self) -> tuple[str, str]:
        if not self._key:
            raise unavailable()
        nonce = secrets.token_urlsafe(24)
        return nonce, digest(self._code(nonce))

    # Asked on every request, never cached: an expiry or a revocation counts at once, also in an
    # open session.
    def valid_until(self, code: str) -> datetime | None:
        plain = canonical(code)
        return None if plain is None else self.repository.valid_until(digest(plain))

    def users(self) -> list[AccessUser]:
        return [self._shown(row) for row in self.repository.rows()]

    def _shown(self, row: AccessUserRow) -> AccessUser:
        code = self._code(row.code_nonce) if self._key else ""
        known = bool(code) and hmac.compare_digest(digest(code), row.code_hash)
        return {
            "id": row.access_user_id,
            "name": row.name,
            "code": grouped(code) if known else None,
            "createdUtc": row.created_at.isoformat(),
            "expiresUtc": row.expires_at.isoformat(),
            "status": "revoked" if row.revoked_at else "expired" if row.expired else "active",
        }

    def add(self, name: str, period: Period) -> None:
        name = " ".join(name.split())
        if not name or len(name) > MAX_NAME_CHARS or period not in PERIODS:
            raise ApplicationError("INVALID_REQUEST", tr("errors.request_invalid"), 422)
        self.repository.add(name, *self._new(), PERIODS[period])

    # Another code for the same user: the old one stops working at once.
    def renew(self, user_id: int, period: Period) -> None:
        if period not in PERIODS:
            raise ApplicationError("INVALID_REQUEST", tr("errors.request_invalid"), 422)
        self._found(self.repository.renew(user_id, *self._new(), PERIODS[period]))

    def revoke(self, user_id: int) -> None:
        self._found(self.repository.revoke(user_id))

    def delete(self, user_id: int) -> None:
        self._found(self.repository.delete(user_id))

    @staticmethod
    def _found(changed: bool) -> None:
        if not changed:
            raise ApplicationError("ACCESS_USER_NOT_FOUND", tr("errors.access_user_not_found"), 404)
