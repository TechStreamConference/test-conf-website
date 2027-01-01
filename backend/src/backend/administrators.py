"""The admins and owners of the website."""

from typing import Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import ADMINISTRATOR
from backend.models.tables import PermissionLevel

_ADMINISTRATORS = ADMINISTRATOR.default_view

# The key of the advisory lock that protects the admin and owner rights of all users.
_LOCK_NAME = "administrators"


async def lock_administrators(session: AsyncSession, *, shared: bool) -> None:
    """Takes the lock that protects the admin and owner rights until the end of the transaction.

    @param shared: `True` keeps the rights of all users from changing, but lets other transactions do the same.
        `False` waits until no other transaction holds the lock, which is needed to change rights.
    """
    lock: Final = sa.func.pg_advisory_xact_lock_shared if shared else sa.func.pg_advisory_xact_lock
    _ = await session.execute(sa.select(lock(sa.func.hashtextextended(_LOCK_NAME, 0))))


async def fetch_permission_level(session: AsyncSession, user_id: int) -> PermissionLevel | None:
    """The current level of a user, or `None` if the user is neither an admin nor an owner."""
    level: Final[object] = await session.scalar(
        sa.select(_ADMINISTRATORS.c.permission_level).where(_ADMINISTRATORS.c.user_id == user_id),
    )
    return None if level is None else PermissionLevel(level)
