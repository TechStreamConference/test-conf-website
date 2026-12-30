"""Adds users and their rights."""

from typing import Final
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import ADMINISTRATOR
from backend.models.tables import PARTICIPATION_BLOCK
from backend.models.tables import Account
from backend.models.tables import AdministratorFields
from backend.models.tables import ParticipationBlockFields
from backend.models.tables import PermissionLevel
from backend.models.tables import User
from backend.revisions import RevisionContent
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState


async def add_user(session: AsyncSession) -> int:
    """Adds a user without an account and returns their ID."""
    user: Final = User()
    session.add(user)
    await session.flush()
    if user.id is None:
        raise RuntimeError("A flushed user always has an ID.")
    return user.id


async def add_account(session: AsyncSession) -> int:
    """Adds a user with an account and returns their ID."""
    user_id: Final = await add_user(session)
    session.add(
        Account(user_id=user_id, zitadel_user_id=str(uuid4()), email="user@example.com", username=f"user-{user_id}"),
    )
    await session.flush()
    return user_id


async def make_administrator(session: AsyncSession, user_id: int, level: PermissionLevel) -> None:
    _ = await add_revision(
        session,
        ADMINISTRATOR,
        user_id,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.CREATED,
        created_by=None,
        content=RevisionContent(fields=AdministratorFields(permission_level=level)),
    )


async def block_participation(session: AsyncSession, user_id: int) -> None:
    _ = await add_revision(
        session,
        PARTICIPATION_BLOCK,
        user_id,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.CREATED,
        created_by=None,
        content=RevisionContent(fields=ParticipationBlockFields(note="Reason")),
    )


async def unblock_participation(session: AsyncSession, user_id: int) -> None:
    _ = await add_revision(
        session,
        PARTICIPATION_BLOCK,
        user_id,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )
