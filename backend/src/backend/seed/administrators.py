"""Seeds the initial admins and owners."""

import re
from typing import Final
from typing import NamedTuple
from typing import Optional
from typing import final

from pydantic import Field
from pydantic_settings import BaseSettings
from pydantic_settings import SettingsConfigDict
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from backend.administrators import fetch_permission_level
from backend.administrators import lock_administrators
from backend.config import ROOT_ENV_FILE
from backend.models.tables import ADMINISTRATOR
from backend.models.tables import Account
from backend.models.tables import AdministratorFields
from backend.models.tables import PermissionLevel
from backend.models.tables import User
from backend.participation_bans import is_banned_from_participation
from backend.revisions import RevisionContent
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

_ENTRY_PATTERN = re.compile(rf"(?P<id>[0-9]+):(?P<level>{'|'.join(PermissionLevel)})")

# The ID in `.env.example`, which belongs to nobody.
_EXAMPLE_ZITADEL_USER_ID = "123456789012345678"


@final
class SeededAdministrator(NamedTuple):
    zitadel_user_id: str
    permission_level: PermissionLevel


@final
class AdministratorLists(BaseSettings):
    """The lists of initial admins and owners. They are separate from the settings of the application, because only the
    seeders need them, and each seeder only needs its own.
    """

    model_config = SettingsConfigDict(env_file=ROOT_ENV_FILE, extra="ignore")

    seed_administrators_dev: Optional[str] = Field(default=None)
    seed_administrators_prod: Optional[str] = Field(default=None)


def parse_administrators(name: str, value: str | None, *, allow_example_id: bool) -> list[SeededAdministrator]:
    """Parses a list such as `123:owner,456:admin`.

    @param name: The name of the setting, which the error messages contain.
    @param allow_example_id: Whether the list may contain the ID of `.env.example`. Nobody can log in with it.
    @raises ValueError: If the list is missing, empty or malformed, contains a user twice, contains no owner, or
        contains the example ID although it is not permitted.
    """
    if value is None or not value.strip():
        missing_message: Final = (
            f"`{name}` is missing or empty. It needs at least one entry like `<ZITADEL user ID>:owner`."
        )
        raise ValueError(missing_message)
    administrators: Final[list[SeededAdministrator]] = []
    for entry in value.split(","):
        match = _ENTRY_PATTERN.fullmatch(entry.strip())
        if match is None:
            message = (
                f"`{name}` contains `{entry.strip()}`, which is not `<ZITADEL user ID>:owner` or `...:admin`. "
                + "The ID is a number."
            )
            raise ValueError(message)
        administrators.append(SeededAdministrator(match["id"], PermissionLevel(match["level"])))
    if not allow_example_id and any(
        administrator.zitadel_user_id == _EXAMPLE_ZITADEL_USER_ID for administrator in administrators
    ):
        example_message: Final = (
            f"`{name}` still contains the example ID `{_EXAMPLE_ZITADEL_USER_ID}`. "
            + "Replace it with a real ZITADEL user ID."
        )
        raise ValueError(example_message)
    if len({administrator.zitadel_user_id for administrator in administrators}) != len(administrators):
        duplicate_message: Final = f"`{name}` contains a user more than once."
        raise ValueError(duplicate_message)
    if not any(administrator.permission_level == PermissionLevel.OWNER for administrator in administrators):
        # Only owners can add administrators.
        no_owner_message: Final = f"`{name}` contains no owner."
        raise ValueError(no_owner_message)
    return administrators


async def _create_account(session: AsyncSession, zitadel_user_id: str) -> int:
    """Creates an account with placeholders that the first login replaces, and returns its user ID."""
    user: Final = User()
    session.add(user)
    await session.flush()
    if user.id is None:
        raise RuntimeError("A flushed user always has an ID.")
    session.add(
        Account(
            user_id=user.id,
            zitadel_user_id=zitadel_user_id,
            # `.invalid` is a reserved top-level domain that never resolves.
            email=f"{zitadel_user_id}@placeholder.invalid",
            username=f"pending-{zitadel_user_id}",
        ),
    )
    await session.flush()
    return user.id


async def _find_or_create_account(session: AsyncSession, zitadel_user_id: str) -> int:
    """The user ID of the account."""
    find_user_id: Final = select(Account.user_id).where(Account.zitadel_user_id == zitadel_user_id)
    existing_id: Final = await session.scalar(find_user_id)
    if existing_id is not None:
        return existing_id
    try:
        # The savepoint keeps the lock and the other administrators if the account can't be created.
        async with session.begin_nested():
            return await _create_account(session, zitadel_user_id)
    except IntegrityError:
        # The user logged in for the first time since the account was looked up.
        return (await session.execute(find_user_id)).scalar_one()


async def seed_administrators(session: AsyncSession, administrators: list[SeededAdministrator]) -> None:
    """Makes every listed user an admin or owner. Never takes rights away: users who already have the same or a higher
    level, and users who are not listed, stay as they are. A listed user whose rights were removed or reduced
    gets them back.

    @raises RuntimeError: If a user who would get rights is banned from taking part in events.
    """
    await lock_administrators(session, shared=False)
    for administrator in administrators:
        user_id = await _find_or_create_account(session, administrator.zitadel_user_id)
        current_level = await fetch_permission_level(session, user_id)
        if current_level in {PermissionLevel.OWNER, administrator.permission_level}:
            continue
        if await is_banned_from_participation(session, user_id):
            message = (
                f"The user with the ZITADEL user ID `{administrator.zitadel_user_id}` is banned from taking part in "
                + "events, so they can't become an administrator. End the ban first."
            )
            raise RuntimeError(message)
        if current_level is not None:
            action = RevisionAction.EDITED
        elif await ADMINISTRATOR.latest_revision(session, user_id) is None:
            action = RevisionAction.CREATED
        else:
            action = RevisionAction.RESTORED
        _ = await add_revision(
            session,
            ADMINISTRATOR,
            user_id,
            state=RevisionState.PUBLISHED,
            action=action,
            created_by=None,
            content=RevisionContent(fields=AdministratorFields(permission_level=administrator.permission_level)),
        )
