"""Finding out whether the public may see an image."""

from typing import Final
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.contributors import public_photo_ids
from backend.events import public_poster_ids
from backend.supporters import public_logo_ids


async def is_public_image(session: AsyncSession, file_id: UUID) -> bool:
    """Whether anything that is public at the moment shows the image."""
    image_ids: Final = sa.union_all(public_photo_ids(), *public_logo_ids(), public_poster_ids()).subquery("image_ids")
    (column,) = image_ids.c
    return bool(await session.scalar(sa.select(sa.exists().where(column == file_id))))
