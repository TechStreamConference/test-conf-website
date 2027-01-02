import hashlib
import secrets
import unicodedata
from collections.abc import Mapping
from datetime import UTC
from datetime import datetime
from typing import Annotated
from typing import Final

from fastapi import HTTPException
from fastapi import Path
from pydantic import BaseModel

_BROWSER_SECRET_BYTES = 32
_SESSION_TOKEN_BYTES = 32

# Letters that Unicode doesn't split into a base letter and an accent.
_BASE_LETTERS = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "æ": "ae"})


# An ID in the address of a route. Larger numbers don't fit into the ID columns of the database.
type IdInPath = Annotated[int, Path(ge=1, le=2**31 - 1)]


def utc_now() -> datetime:
    """Current time as a timezone-aware UTC datetime."""
    return datetime.now(UTC)


def is_reached(moment: datetime | None) -> bool:
    """Whether the moment is now or in the past. `False` without a moment, since content without a date is hidden."""
    return moment is not None and moment <= utc_now()


def alphabetical_key(text: str) -> str:
    """A key that sorts texts without regard to case and accents, so that `Änne` comes before `Zoe`."""
    decomposed: Final = unicodedata.normalize("NFKD", text.casefold())
    return "".join(
        character for character in decomposed.translate(_BASE_LETTERS) if not unicodedata.combining(character)
    )


def generate_browser_secret() -> str:
    """Secret handed to the browser in the login cookie and stored hashed in the transaction.

    Binds the callback to the user agent that started the flow.
    """
    return secrets.token_urlsafe(_BROWSER_SECRET_BYTES)


def generate_session_token() -> str:
    """Opaque bearer token handed to the browser as the application session cookie.

    Only its hash is stored, so a database leak alone cannot yield a usable session.
    """
    return secrets.token_urlsafe(_SESSION_TOKEN_BYTES)


def hash_token(token: str) -> str:
    """Hash a bearer-style token for storage at rest."""
    # Plain SHA-256 suffices because these tokens are high-entropy random values,
    # so there is nothing for an attacker to brute-force.
    return hashlib.sha256(token.encode()).hexdigest()


def qualified_type_name(exception: BaseException) -> str:
    """Fully qualified name of the exception's type, e.g. `sqlalchemy.exc.IntegrityError`."""
    exception_type: Final = type(exception)
    return f"{exception_type.__module__}.{exception_type.__qualname__}"


def create_http_exception(
    status_code: int,
    body: BaseModel,
    headers: Mapping[str, str] | None = None,
) -> HTTPException:
    """
    Create an `HTTPException` with a detail payload derived from a Pydantic model.
    Note: FastAPI wraps `exc.detail` into a top-level `{"detail": exc.detail}`. If the
    provided model only contains a `detail` field, we unwrap it to avoid returning
    `{"detail": {"detail": "..."}}`.
    """
    dumped: Final = body.model_dump()
    detail: Final = dumped["detail"] if set(dumped.keys()) == {"detail"} else dumped
    return HTTPException(
        status_code=status_code,
        detail=detail,
        headers=dict(headers) if headers is not None else None,
    )
