"""Browser-session identity for steward-scoped records.

This is not production authentication; there is no user/role model or login.
The server derives the owner hash from the HttpOnly cookie token rather than
accepting an owner ID in the request body. A new token is issued when needed.

The token is hashed with SHA-256 for the owner identifier. The cookie is
configured for local HTTP use (Secure is disabled).
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass

from fastapi import Request, Response

STEWARD_COOKIE_NAME = "gh_steward"
STEWARD_COOKIE_MAX_AGE = 60 * 60 * 24 * 365
_MIN_TOKEN_LEN = 32


@dataclass(frozen=True)
class StewardSession:
    """Server-derived owner for user-scoped non-case records."""

    owner_id: str
    issued_new: bool


def hash_steward_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _valid_token(token: str | None) -> bool:
    if not token:
        return False
    stripped = token.strip()
    return len(stripped) >= _MIN_TOKEN_LEN and stripped.isascii()


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=STEWARD_COOKIE_NAME,
        value=token,
        max_age=STEWARD_COOKIE_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/",
        secure=False,
    )


def resolve_steward_session(request: Request, response: Response) -> StewardSession:
    """Return the current steward owner, issuing a cookie when needed."""

    presented = request.cookies.get(STEWARD_COOKIE_NAME)
    if _valid_token(presented):
        assert presented is not None
        return StewardSession(
            owner_id=hash_steward_token(presented.strip()),
            issued_new=False,
        )

    token = secrets.token_urlsafe(32)
    _set_cookie(response, token)
    return StewardSession(owner_id=hash_steward_token(token), issued_new=True)


def owner_id_from_token(token: str) -> str:
    """Test helper: map a known cookie token to its persisted owner hash."""

    return hash_steward_token(token.strip())
