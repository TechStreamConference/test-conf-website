from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Final
from typing import final
from unittest.mock import Mock
from unittest.mock import call

import pytest
from pydantic import BaseModel
from pydantic import ValidationError

import backend.utils as utils_module
from backend.config import SETTINGS
from backend.config import Settings
from backend.models.responses import NotAuthenticatedResponseV1
from backend.utils import alphabetical_key
from backend.utils import create_http_exception
from backend.utils import generate_browser_secret
from backend.utils import generate_session_token
from backend.utils import hash_token
from backend.utils import utc_now


@final
class _MultiFieldBody(BaseModel):
    detail: str
    reason: str


def test_settings_build_oidc_and_database_urls() -> None:
    assert SETTINGS.zitadel_redirect_uri == f"{SETTINGS.frontend_root_uri.rstrip('/')}/auth/callback"
    assert SETTINGS.database_url.startswith("postgresql+psycopg://")
    assert SETTINGS.database_user in SETTINGS.database_url
    assert SETTINGS.database_host in SETTINGS.database_url
    assert str(SETTINGS.database_port) in SETTINGS.database_url
    assert SETTINGS.database_url.endswith(f"/{SETTINGS.database_name}")


@pytest.mark.parametrize(
    ("frontend_root_uri", "expected"),
    [
        ("http://localhost", "http://localhost"),
        ("http://localhost:5173/", "http://localhost:5173"),
        ("https://Staging.Test-Conf.de/website/", "https://staging.test-conf.de"),
        ("https://test-conf.de:443", "https://test-conf.de"),
        ("http://test-conf.de:80", "http://test-conf.de"),
        ("http://test-conf.de:443", "http://test-conf.de:443"),
    ],
)
def test_frontend_origin_is_written_like_browsers_send_it(
    monkeypatch: pytest.MonkeyPatch,
    frontend_root_uri: str,
    expected: str,
) -> None:
    monkeypatch.setenv("FRONTEND_ROOT_URI", frontend_root_uri)

    assert Settings().frontend_origin == expected  # type: ignore[reportCallIssue]


@pytest.mark.parametrize("locale", ["en_US", "not a locale"])
def test_settings_reject_an_invalid_default_locale(monkeypatch: pytest.MonkeyPatch, locale: str) -> None:
    monkeypatch.setenv("DEFAULT_LOCALE", locale)

    with pytest.raises(ValidationError, match="Locale must be a valid BCP 47 language tag"):
        _ = Settings()  # type: ignore[reportCallIssue]


@pytest.mark.parametrize("timezone", ["localtime", "posix/Europe/Berlin", "Europe/Does_Not_Exist"])
def test_settings_reject_an_invalid_default_timezone(monkeypatch: pytest.MonkeyPatch, timezone: str) -> None:
    monkeypatch.setenv("DEFAULT_TIMEZONE", timezone)

    with pytest.raises(ValidationError, match="Timezone must be a valid IANA timezone identifier"):
        _ = Settings()  # type: ignore[reportCallIssue]


def test_utc_now_returns_aware_utc_timestamp() -> None:
    before: Final = datetime.now(UTC)
    result: Final = utc_now()
    after: Final = datetime.now(UTC)

    assert result.utcoffset() == timedelta(0)
    assert before <= result <= after


def test_secret_generators_use_expected_entropy(monkeypatch: pytest.MonkeyPatch) -> None:
    token_urlsafe: Final = Mock(side_effect=["browser", "session"])
    monkeypatch.setattr(utils_module.secrets, "token_urlsafe", token_urlsafe)

    assert generate_browser_secret() == "browser"
    assert generate_session_token() == "session"
    assert token_urlsafe.call_args_list == [
        call(32),
        call(32),
    ]


def test_hash_token_is_deterministic_sha256() -> None:
    assert hash_token("token") == "3c469e9d6c5875d37a43f353d4f88e61fcf812c66eee3457465a40b0da4153e0"
    assert hash_token("token") != hash_token("different")


def test_create_http_exception_unwraps_detail_only_model() -> None:
    exception: Final = create_http_exception(401, NotAuthenticatedResponseV1())

    assert exception.status_code == 401
    assert exception.detail == "Not authenticated."


def test_create_http_exception_preserves_multi_field_body() -> None:
    exception: Final = create_http_exception(400, _MultiFieldBody(detail="bad", reason="invalid"))

    assert exception.status_code == 400
    assert exception.detail == {"detail": "bad", "reason": "invalid"}


def test_alphabetical_key_sorts_letters_like_their_base_letters() -> None:
    names: Final = ["Zoe", "Øystein", "Pia", "Æneas", "Ødön", "Lutz", "Łukasz", "Đorđe", "Eva", "Dora", "Änne", "Lea"]

    assert sorted(names, key=alphabetical_key) == [
        "Æneas",
        "Änne",
        "Dora",
        "Đorđe",
        "Eva",
        "Lea",
        "Łukasz",
        "Lutz",
        "Ødön",
        "Øystein",
        "Pia",
        "Zoe",
    ]
