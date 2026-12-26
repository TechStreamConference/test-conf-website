from collections.abc import AsyncGenerator
from datetime import timedelta
from typing import Final
from typing import Optional

import httpx
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine

from backend.config import SETTINGS
from backend.csrf import CSRF_HEADER_NAME
from backend.database import get_session
from backend.main import app
from backend.models.responses import CsrfProtectionResponseV1
from backend.models.tables import Account
from backend.models.tables import RegionalSettingsSuggestion
from backend.models.tables import User
from backend.models.tables import UserPreferences
from backend.models.tables import UserSession
from backend.session import SESSION_COOKIE_NAME
from backend.utils import generate_session_token
from backend.utils import hash_token
from backend.utils import utc_now

pytestmark: Final = pytest.mark.integration


@pytest_asyncio.fixture
async def logged_in_client(migrate_and_seed_database: str) -> AsyncGenerator[httpx.AsyncClient]:
    """A client for the application with the session cookie of a new user, who has a pending timezone suggestion."""
    engine: Final = create_async_engine(migrate_and_seed_database, pool_pre_ping=True)
    session_factory: Final = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    token: Final = generate_session_token()
    now: Final = utc_now()

    async def override_session() -> AsyncGenerator[AsyncSession]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        async with session_factory() as session:
            user: Final = User()
            session.add(user)
            await session.flush()
            assert user.id is not None
            session.add(
                Account(
                    user_id=user.id,
                    zitadel_user_id=f"csrf-test-{user.id}",
                    email="user@example.com",
                    username="test-user",
                ),
            )
            session.add(UserPreferences(user_id=user.id, timezone="Europe/Berlin", locale="de-DE"))
            user_session: Final = UserSession(
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=now + timedelta(days=1),
                absolute_expires_at=now + timedelta(days=30),
            )
            session.add(user_session)
            await session.flush()
            assert user_session.id is not None
            session.add(RegionalSettingsSuggestion(session_id=user_session.id, timezone="Asia/Tokyo", locale=None))
            await session.commit()

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://backend.test",
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={token}"},
        ) as client:
            yield client
    finally:
        _ = app.dependency_overrides.pop(get_session)
        await engine.dispose()


@pytest.mark.parametrize(
    ("method", "path", "body", "expected_status_code"),
    [
        ("PUT", "/v1/users/me/preferences", {"timezone": "Europe/Berlin", "locale": "de-DE"}, 200),
        ("PUT", "/v1/users/me/display-language", {"language": "de"}, 200),
        ("DELETE", "/v1/users/me/display-language", None, 204),
        ("PUT", "/v1/users/me/reported-regional-settings", {"timezone": "Asia/Tokyo", "locale": "de-DE"}, 204),
        ("PUT", "/v1/users/me/regional-settings-changes/{suggestion_id}/decision", {"timezone": "accept"}, 204),
    ],
)
@pytest.mark.asyncio
async def test_state_changing_routes_require_origin_and_csrf_token(
    logged_in_client: httpx.AsyncClient,
    method: str,
    path: str,
    body: Optional[dict[str, str]],
    expected_status_code: int,
) -> None:
    user: Final = (await logged_in_client.get("/v1/auth/me")).json()
    url: Final = path.format(suggestion_id=user["regionalSettingsChange"]["id"])
    origin: Final = {"Origin": SETTINGS.frontend_origin}
    token: Final = {CSRF_HEADER_NAME: user["csrfToken"]}

    for headers in (
        {},
        origin,
        token,
        {"Origin": "https://attacker.example", **token},
        {**origin, CSRF_HEADER_NAME: "wrong"},
    ):
        rejected = await logged_in_client.request(method, url, json=body, headers=headers)
        assert rejected.status_code == 403
        assert rejected.json() == CsrfProtectionResponseV1().model_dump()
    assert (await logged_in_client.get("/v1/auth/me")).json() == user

    accepted: Final = await logged_in_client.request(method, url, json=body, headers={**origin, **token})
    assert accepted.status_code == expected_status_code
