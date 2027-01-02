"""Tests the roles of users against a real PostgreSQL database."""

from collections.abc import AsyncGenerator
from datetime import date
from datetime import timedelta
from typing import Annotated
from typing import Final

import httpx
import pytest
import pytest_asyncio
from fastapi import Depends
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_session
from backend.main import app
from backend.models.responses import MeResponseV1
from backend.models.responses import RolesV1
from backend.models.tables import ADMINISTRATOR
from backend.models.tables import ContributorKind
from backend.models.tables import PermissionLevel
from backend.models.tables import UserSession
from backend.revisions import add_revision
from backend.roles import RequireAnyRole
from backend.roles import Role
from backend.session import SESSION_COOKIE_NAME
from backend.session import AuthenticatedSession
from backend.utils import generate_session_token
from backend.utils import hash_token
from backend.utils import utc_now
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_event
from .content import event_fields
from .people import add_account
from .people import add_contributor
from .people import ban_from_participation
from .people import end_participation_ban
from .people import make_administrator

pytestmark: Final = pytest.mark.integration

_NO_ROLES = RolesV1(owner=False, admin=False, speaker=False, team_member=False)

_GUARDED_APP = FastAPI()


@_GUARDED_APP.get("/admins")
def _admins_only(user: Annotated[AuthenticatedSession, Depends(RequireAnyRole(Role.ADMIN))]) -> int:
    return user.account.user_id


@_GUARDED_APP.get("/owners-or-speakers")
def _owners_or_speakers(
    user: Annotated[AuthenticatedSession, Depends(RequireAnyRole(Role.SPEAKER, Role.OWNER))],
) -> int:
    return user.account.user_id


async def _log_in(db: AsyncSession, user_id: int) -> dict[str, str]:
    """Returns the cookies of a new session of the user."""
    token: Final = generate_session_token()
    expires_at: Final = utc_now() + timedelta(days=1)
    db.add(
        UserSession(
            user_id=user_id, token_hash=hash_token(token), expires_at=expires_at, absolute_expires_at=expires_at
        ),
    )
    await db.flush()
    return {SESSION_COOKIE_NAME: token}


async def _get(application: FastAPI, path: str, cookies: dict[str, str]) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application),
        base_url="https://testserver",
        cookies=cookies,
    ) as client:
        return await client.get(path)


@pytest_asyncio.fixture(autouse=True)
async def use_test_database(db: AsyncSession) -> AsyncGenerator[None]:
    applications: Final = [app, _GUARDED_APP]
    for application in applications:
        application.dependency_overrides[get_session] = lambda: db
    yield
    for application in applications:
        application.dependency_overrides.clear()


async def _me(db: AsyncSession, user_id: int) -> MeResponseV1:
    response: Final = await _get(app, "/v1/auth/me", await _log_in(db, user_id))
    return MeResponseV1.model_validate(response.raise_for_status().json())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("level", "expected"),
    [
        pytest.param(None, _NO_ROLES, id="regular user"),
        pytest.param(PermissionLevel.ADMIN, _NO_ROLES.model_copy(update={"admin": True}), id="admin"),
        pytest.param(
            PermissionLevel.OWNER,
            _NO_ROLES.model_copy(update={"admin": True, "owner": True}),
            id="an owner is also an admin",
        ),
    ],
)
async def test_me_returns_the_administrator_roles(
    db: AsyncSession,
    level: PermissionLevel | None,
    expected: RolesV1,
) -> None:
    user_id: Final = await add_account(db)
    if level is not None:
        await make_administrator(db, user_id, level)

    me: Final = await _me(db, user_id)

    assert me.roles == expected
    assert me.participation_banned is False


@pytest.mark.asyncio
@pytest.mark.usefixtures("files_directory")
@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        pytest.param(ContributorKind.SPEAKER, _NO_ROLES.model_copy(update={"speaker": True}), id="speaker"),
        pytest.param(ContributorKind.TEAM_MEMBER, _NO_ROLES.model_copy(update={"team_member": True}), id="team member"),
    ],
)
async def test_me_returns_the_roles_of_contributors(
    db: AsyncSession,
    kind: ContributorKind,
    expected: RolesV1,
) -> None:
    user_id: Final = await add_account(db)
    _ = await add_contributor(db, user_id, await add_event(db, event_fields(date(2098, 5, 1))), kind)

    assert (await _me(db, user_id)).roles == expected


@pytest.mark.asyncio
async def test_roles_are_computed_on_every_request(db: AsyncSession) -> None:
    user_id: Final = await add_account(db)
    await make_administrator(db, user_id, PermissionLevel.OWNER)
    cookies: Final = await _log_in(db, user_id)
    assert (await _get(_GUARDED_APP, "/admins", cookies)).status_code == 200

    _ = await add_revision(
        db,
        ADMINISTRATOR,
        user_id,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )

    assert (await _get(_GUARDED_APP, "/admins", cookies)).status_code == 403


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("level", "path", "expected"),
    [
        pytest.param(None, "/admins", 403, id="regular user"),
        pytest.param(PermissionLevel.ADMIN, "/admins", 200, id="admin"),
        pytest.param(PermissionLevel.OWNER, "/admins", 200, id="owner counts as admin"),
        pytest.param(PermissionLevel.ADMIN, "/owners-or-speakers", 403, id="admin is no owner"),
        pytest.param(PermissionLevel.OWNER, "/owners-or-speakers", 200, id="one of several roles is enough"),
    ],
)
async def test_routes_are_guarded_by_role(
    db: AsyncSession,
    level: PermissionLevel | None,
    path: str,
    expected: int,
) -> None:
    user_id: Final = await add_account(db)
    if level is not None:
        await make_administrator(db, user_id, level)

    response: Final = await _get(_GUARDED_APP, path, await _log_in(db, user_id))

    assert response.status_code == expected
    if expected == 200:
        assert response.json() == user_id


@pytest.mark.asyncio
async def test_me_tells_whether_the_user_is_banned(db: AsyncSession) -> None:
    user_id: Final = await add_account(db)
    other_id: Final = await add_account(db)

    await ban_from_participation(db, user_id)
    assert (await _me(db, user_id)).participation_banned is True
    assert (await _me(db, other_id)).participation_banned is False

    await end_participation_ban(db, user_id)
    assert (await _me(db, user_id)).participation_banned is False


@pytest.mark.asyncio
async def test_guarded_routes_need_a_login(db: AsyncSession) -> None:
    assert (await _get(_GUARDED_APP, "/admins", {})).status_code == 401
