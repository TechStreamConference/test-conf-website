from typing import Final
from typing import Optional

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from backend.config import SETTINGS
from backend.csrf import derive_csrf_token
from backend.csrf import get_csrf_token
from backend.csrf import require_csrf_protection
from backend.models.responses import CsrfProtectionResponseV1
from backend.models.responses import NotAuthenticatedResponseV1
from backend.session import SESSION_COOKIE_NAME
from backend.utils import hash_token

_SESSION_TOKEN = "session-token"
_CSRF_TOKEN = derive_csrf_token(_SESSION_TOKEN)


def _request(
    method: str,
    *,
    origin: Optional[str] = None,
    csrf_token: Optional[str] = None,
    session_token: Optional[str] = _SESSION_TOKEN,
) -> Request:
    headers: Final = {
        "origin": origin,
        "x-csrf-token": csrf_token,
        "cookie": None if session_token is None else f"{SESSION_COOKIE_NAME}={session_token}",
    }
    return Request({
        "type": "http",
        "method": method,
        "headers": [
            (name.encode("latin-1"), value.encode("latin-1")) for name, value in headers.items() if value is not None
        ],
    })


def test_csrf_token_is_bound_to_the_session_token() -> None:
    assert derive_csrf_token(_SESSION_TOKEN) == _CSRF_TOKEN
    assert derive_csrf_token("other-session-token") != _CSRF_TOKEN


def test_csrf_token_reveals_neither_the_session_token_nor_its_stored_hash() -> None:
    assert _CSRF_TOKEN not in {_SESSION_TOKEN, hash_token(_SESSION_TOKEN)}


@pytest.mark.asyncio
async def test_csrf_token_of_a_request_belongs_to_its_session_cookie() -> None:
    assert await get_csrf_token(_SESSION_TOKEN) == _CSRF_TOKEN


@pytest.mark.asyncio
async def test_csrf_token_requires_a_session_cookie() -> None:
    with pytest.raises(HTTPException) as exc_info:
        _ = await get_csrf_token(None)

    assert exc_info.value.status_code == 401
    assert exc_info.value.detail == NotAuthenticatedResponseV1().detail


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.asyncio
async def test_state_changing_request_with_origin_and_token_is_accepted(method: str) -> None:
    await require_csrf_protection(_request(method, origin=SETTINGS.frontend_origin, csrf_token=_CSRF_TOKEN))


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize(
    ("origin", "csrf_token"),
    [
        pytest.param(None, _CSRF_TOKEN, id="missing-origin"),
        pytest.param("null", _CSRF_TOKEN, id="unknown-origin"),
        pytest.param("https://attacker.example", _CSRF_TOKEN, id="wrong-origin"),
        pytest.param(f"{SETTINGS.frontend_origin}.attacker.example", _CSRF_TOKEN, id="origin-with-same-prefix"),
        pytest.param(SETTINGS.frontend_origin, None, id="missing-token"),
        pytest.param(SETTINGS.frontend_origin, "", id="empty-token"),
        pytest.param(SETTINGS.frontend_origin, "\xe4", id="non-ascii-token"),
        pytest.param(SETTINGS.frontend_origin, derive_csrf_token("other"), id="token-of-another-session"),
    ],
)
@pytest.mark.asyncio
async def test_state_changing_request_with_wrong_origin_or_token_is_rejected(
    method: str,
    origin: Optional[str],
    csrf_token: Optional[str],
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        await require_csrf_protection(_request(method, origin=origin, csrf_token=csrf_token))

    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == CsrfProtectionResponseV1().detail


@pytest.mark.parametrize("method", ["GET", "HEAD", "OPTIONS"])
@pytest.mark.asyncio
async def test_reading_request_needs_neither_origin_nor_token(method: str) -> None:
    await require_csrf_protection(_request(method))


@pytest.mark.asyncio
async def test_request_without_a_session_cookie_needs_neither_origin_nor_token() -> None:
    await require_csrf_protection(_request("POST", session_token=None))
