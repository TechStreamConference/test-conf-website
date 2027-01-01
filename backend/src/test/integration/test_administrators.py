"""Tests the administrators and their seeding against a real PostgreSQL database."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import SQLModel
from sqlmodel import col

from backend.administrators import fetch_permission_level
from backend.administrators import lock_administrators
from backend.models.tables import ADMINISTRATOR
from backend.models.tables import Account
from backend.models.tables import AdministratorFields
from backend.models.tables import PermissionLevel
from backend.models.tables import User
from backend.oidc import UserClaims
from backend.revisions import RevisionContent
from backend.revisions import add_revision
from backend.seed.administrators import SeededAdministrator
from backend.seed.administrators import seed_administrators
from backend.seed.cli import Environment
from backend.seed.cli import _run  # type: ignore[reportPrivateUsage]
from backend.session import find_or_create_user
from backend.versioned_entities import ALLOW_REVISION_CHANGES_SETTING
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .people import ban_from_participation

pytestmark: Final = pytest.mark.integration

_ADMIN = PermissionLevel.ADMIN
_OWNER = PermissionLevel.OWNER


async def _user_id(db: AsyncSession, zitadel_user_id: str) -> int:
    return (
        await db.execute(sa.select(col(Account.user_id)).where(col(Account.zitadel_user_id) == zitadel_user_id))
    ).scalar_one()


async def _seed(db: AsyncSession, zitadel_user_id: str, level: PermissionLevel) -> int:
    await seed_administrators(db, [SeededAdministrator(zitadel_user_id, level)])
    return await _user_id(db, zitadel_user_id)


def _claims(zitadel_user_id: str) -> UserClaims:
    return UserClaims(
        sub=zitadel_user_id,
        email="owner@example.com",
        email_verified=True,
        preferred_username="owner",
        sid=None,
    )


async def _remove(db: AsyncSession, user_id: int) -> None:
    _ = await add_revision(
        db,
        ADMINISTRATOR,
        user_id,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )


@pytest.mark.asyncio
async def test_seeding_creates_accounts_with_placeholders(db: AsyncSession) -> None:
    await seed_administrators(db, [SeededAdministrator("a", _OWNER), SeededAdministrator("b", _ADMIN)])

    first_id: Final = await _user_id(db, "a")
    second_id: Final = await _user_id(db, "b")
    assert await fetch_permission_level(db, first_id) == _OWNER
    assert await fetch_permission_level(db, second_id) == _ADMIN
    account: Final = await db.get_one(Account, first_id)
    assert account.email == "a@placeholder.invalid"
    assert account.username == "pending-a"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "second", "expected", "revisions"),
    [
        pytest.param(_OWNER, _OWNER, _OWNER, 1, id="same owner"),
        pytest.param(_ADMIN, _ADMIN, _ADMIN, 1, id="same admin"),
        pytest.param(_OWNER, _ADMIN, _OWNER, 1, id="never demotes"),
        pytest.param(_ADMIN, _OWNER, _OWNER, 2, id="promotes"),
    ],
)
async def test_seeding_twice_never_takes_rights_away(
    db: AsyncSession,
    first: PermissionLevel,
    second: PermissionLevel,
    expected: PermissionLevel,
    revisions: int,
) -> None:
    user_id: Final = await _seed(db, "a", first)
    other_id: Final = await _seed(db, "not listed again", _ADMIN)

    assert await _seed(db, "a", second) == user_id

    assert await fetch_permission_level(db, user_id) == expected
    assert await ADMINISTRATOR.latest_revision(db, user_id) == revisions
    assert await fetch_permission_level(db, other_id) == _ADMIN


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", list(Environment))
async def test_second_run_of_a_seeder_only_adds_administrators(db: AsyncSession, environment: Environment) -> None:
    async def count_rows() -> dict[str, int]:
        return {
            name: (await db.execute(sa.select(sa.func.count()).select_from(table))).scalar_one()
            for name, table in SQLModel.metadata.tables.items()
        }

    @asynccontextmanager
    async def open_session() -> AsyncGenerator[AsyncSession]:
        yield db

    before: Final = await count_rows()

    await _run(
        environment=environment,
        administrators=[SeededAdministrator("new", _OWNER)],
        num_users=10,
        seed=12345,
        session_factory_override=open_session,
    )

    assert await fetch_permission_level(db, await _user_id(db, "new")) == _OWNER
    after: Final = await count_rows()
    assert {name: after[name] - before[name] for name in after if after[name] != before[name]} == {
        "users": 1,
        "accounts": 1,
        "administrator_revisions": 1,
    }


@pytest.mark.asyncio
async def test_first_login_replaces_the_placeholders(db: AsyncSession) -> None:
    user_id: Final = await _seed(db, "a", _OWNER)
    await db.commit()

    logged_in_id: Final = await find_or_create_user(
        db,
        _claims("a"),
    )

    assert logged_in_id == user_id
    account: Final = await db.get_one(Account, user_id)
    assert (account.email, account.username) == ("owner@example.com", "owner")
    assert await fetch_permission_level(db, user_id) == _OWNER


@pytest.mark.asyncio
async def test_seeding_uses_the_account_of_a_concurrent_first_login(db_engine: AsyncEngine) -> None:
    async with AsyncSession(db_engine, expire_on_commit=False) as login, AsyncSession(db_engine) as seeder:
        user: Final = User()
        login.add(user)
        await login.flush()
        assert user.id is not None
        account: Final = Account(user_id=user.id, zitadel_user_id="a", email="owner@example.com", username="owner")
        login.add(account)
        await login.flush()
        users_before: Final = await seeder.scalar(sa.select(sa.func.count()).select_from(User))

        # The seeder doesn't see the account yet, so it tries to create it and waits for the login.
        administrators: Final = [SeededAdministrator("b", _ADMIN), SeededAdministrator("a", _OWNER)]
        seeding: Final = asyncio.create_task(seed_administrators(seeder, administrators))
        done, _ = await asyncio.wait({seeding}, timeout=0.5)
        assert not done
        await login.commit()
        try:
            await asyncio.wait_for(seeding, timeout=5)

            assert await _user_id(seeder, "a") == user.id
            assert await fetch_permission_level(seeder, user.id) == _OWNER
            assert await fetch_permission_level(seeder, await _user_id(seeder, "b")) == _ADMIN
            # Only the users of the login and of the other administrator were added.
            assert await seeder.scalar(sa.select(sa.func.count()).select_from(User)) == (users_before or 0) + 2
        finally:
            await seeder.rollback()
            await login.delete(account)
            await login.flush()
            await login.delete(user)
            await login.commit()


@pytest.mark.asyncio
async def test_first_login_during_the_seeding_replaces_the_placeholders(db_engine: AsyncEngine) -> None:
    async with AsyncSession(db_engine) as seeder, AsyncSession(db_engine, expire_on_commit=False) as login:
        await seed_administrators(seeder, [SeededAdministrator("a", _OWNER)])
        user_id: Final = await _user_id(seeder, "a")

        # The login doesn't see the account yet, so it tries to create it and waits for the seeder.
        logging_in: Final = asyncio.create_task(find_or_create_user(login, _claims("a")))
        done, _ = await asyncio.wait({logging_in}, timeout=0.5)
        assert not done
        await seeder.commit()
        try:
            assert await asyncio.wait_for(logging_in, timeout=5) == user_id

            account: Final = await login.get_one(Account, user_id, populate_existing=True)
            assert (account.email, account.username) == ("owner@example.com", "owner")
        finally:
            await login.rollback()
            _ = await login.execute(sa.select(sa.func.set_config(ALLOW_REVISION_CHANGES_SETTING, "on", True)))
            revisions: Final = ADMINISTRATOR.revision_table
            _ = await login.execute(revisions.delete().where(revisions.c.user_id == user_id))
            _ = await login.execute(sa.delete(Account).where(col(Account.user_id) == user_id))
            _ = await login.execute(sa.delete(User).where(col(User.id) == user_id))
            await login.commit()


@pytest.mark.asyncio
async def test_seeding_records_what_it_did(db: AsyncSession) -> None:
    user_id: Final = await _seed(db, "a", _ADMIN)
    _ = await _seed(db, "a", _OWNER)
    await _remove(db, user_id)
    _ = await _seed(db, "a", _OWNER)

    revisions: Final = ADMINISTRATOR.revision_table
    rows: Final = await db.execute(
        sa
        .select(revisions.c.action, revisions.c.created_by)
        .where(revisions.c.user_id == user_id)
        .order_by(revisions.c.revision),
    )
    assert rows.tuples().all() == [
        (RevisionAction.CREATED, None),
        (RevisionAction.EDITED, None),
        (RevisionAction.REMOVED, None),
        (RevisionAction.RESTORED, None),
    ]


@pytest.mark.asyncio
async def test_removed_administrators_have_no_level(db: AsyncSession) -> None:
    user_id: Final = await _seed(db, "a", _OWNER)

    await _remove(db, user_id)

    assert await fetch_permission_level(db, user_id) is None

    # The list of the seeder is authoritative for granting rights, so seeding again brings them back.
    _ = await _seed(db, "a", _ADMIN)
    assert await fetch_permission_level(db, user_id) == _ADMIN


@pytest.mark.asyncio
async def test_users_without_an_account_cannot_be_administrators(db: AsyncSession) -> None:
    user: Final = User()
    db.add(user)
    await db.flush()

    with pytest.raises(IntegrityError):
        _ = await add_revision(
            db,
            ADMINISTRATOR,
            user.id,
            state=RevisionState.PUBLISHED,
            action=RevisionAction.CREATED,
            created_by=None,
            content=RevisionContent(fields=AdministratorFields(permission_level=_ADMIN)),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first_shared", "second_shared", "waits"),
    [
        pytest.param(True, True, False, id="shared and shared"),
        pytest.param(True, False, True, id="shared and exclusive"),
        pytest.param(False, True, True, id="exclusive and shared"),
    ],
)
async def test_lock_blocks_only_conflicting_transactions(
    db_engine: AsyncEngine,
    first_shared: bool,
    second_shared: bool,
    waits: bool,
) -> None:
    async with AsyncSession(db_engine) as first, AsyncSession(db_engine) as second:
        await lock_administrators(first, shared=first_shared)
        waiting: Final = asyncio.create_task(lock_administrators(second, shared=second_shared))

        done, _ = await asyncio.wait({waiting}, timeout=0.5)

        assert (waiting not in done) is waits
        await first.rollback()
        await asyncio.wait_for(waiting, timeout=5)


@pytest.mark.asyncio
async def test_seeding_never_promotes_banned_users(db: AsyncSession) -> None:
    user_id: Final = await _seed(db, "a", _ADMIN)
    await _remove(db, user_id)
    await ban_from_participation(db, user_id)

    with pytest.raises(RuntimeError, match="banned"):
        _ = await _seed(db, "a", _ADMIN)

    assert await fetch_permission_level(db, user_id) is None
