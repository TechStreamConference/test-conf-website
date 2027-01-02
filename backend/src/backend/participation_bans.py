"""Bans of users from taking part in events."""

from typing import Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import PARTICIPATION_BAN

_PARTICIPATION_BANS = PARTICIPATION_BAN.default_view


async def is_banned_from_participation(session: AsyncSession, user_id: int) -> bool:
    result: Final[object] = await session.scalar(
        sa.select(sa.exists().where(_PARTICIPATION_BANS.c.user_id == user_id)),
    )
    return result is True
