"""Protects state-changing requests against cross-site request forgery (CSRF)."""

import hashlib
import hmac
from typing import Annotated
from typing import Final
from typing import Optional

from fastapi import Cookie
from fastapi import Request
from fastapi import status

from backend.config import SETTINGS
from backend.models.responses import CsrfProtectionResponseV1
from backend.models.responses import NotAuthenticatedResponseV1
from backend.session import SESSION_COOKIE_NAME
from backend.utils import create_http_exception

CSRF_HEADER_NAME = "X-CSRF-Token"

# Methods that never change state. Every other method counts as state-changing.
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

# Separates the CSRF token from any other value that is derived from a session token.
_CSRF_TOKEN_CONTEXT = b"csrf-token"


def derive_csrf_token(session_token: str) -> str:
    """Derive the CSRF token that belongs to a session token.

    The session token is the key of the HMAC, so the CSRF token reveals neither the session token nor its stored
    hash, and it can only be computed with the session token.
    """
    return hmac.new(session_token.encode(), _CSRF_TOKEN_CONTEXT, hashlib.sha256).hexdigest()


async def get_csrf_token(
    session_token: Annotated[Optional[str], Cookie(alias=SESSION_COOKIE_NAME)] = None,
) -> str:
    """Return the CSRF token that belongs to the session cookie of the request."""
    if session_token is None:
        raise create_http_exception(status.HTTP_401_UNAUTHORIZED, NotAuthenticatedResponseV1())
    return derive_csrf_token(session_token)


async def require_csrf_protection(request: Request) -> None:
    """Reject a state-changing request with a session cookie unless it comes from the website and carries the CSRF
    token of the session.

    A request without a session cookie passes: the browser added no credentials that another site could misuse.
    """
    if request.method in _SAFE_METHODS:
        return

    session_token: Final = request.cookies.get(SESSION_COOKIE_NAME)
    if session_token is None:
        return

    has_expected_origin: Final = request.headers.get("Origin") == SETTINGS.frontend_origin
    # Compared as bytes because `compare_digest` raises for strings with non-ASCII characters.
    has_expected_token: Final = hmac.compare_digest(
        request.headers.get(CSRF_HEADER_NAME, "").encode(),
        derive_csrf_token(session_token).encode(),
    )
    if not has_expected_origin or not has_expected_token:
        raise create_http_exception(status.HTTP_403_FORBIDDEN, CsrfProtectionResponseV1())
