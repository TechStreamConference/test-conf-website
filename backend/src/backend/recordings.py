"""The recordings of talks."""

from typing import Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import TALK
from backend.models.tables import TALK_RECORDING
from backend.models.tables import TalkRecordingFields
from backend.revisions import RevisionContent
from backend.revisions import WrittenRevision
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState


async def set_recording(
    session: AsyncSession,
    talk_id: int,
    url: str,
    *,
    action: RevisionAction,
    created_by: int | None,
) -> WrittenRevision:
    """Sets or replaces the link to the recording of a talk. It is public as soon as the talk is public."""
    return await add_revision(
        session,
        TALK_RECORDING,
        talk_id,
        state=RevisionState.PUBLISHED,
        action=action,
        created_by=created_by,
        content=RevisionContent(fields=TalkRecordingFields(url=url)),
    )


async def fetch_recordings(session: AsyncSession, event_id: int) -> dict[int, str]:
    """The links to the recordings of the talks of an event, by the ID of the talk."""
    recordings: Final = TALK_RECORDING.default_view
    result: Final = await session.execute(
        sa
        .select(recordings.c.talk_id, recordings.c.url)
        .join(TALK.identities, TALK.identities.c.id == recordings.c.talk_id)
        .where(TALK.identities.c.event_id == event_id),
    )
    return {row.talk_id: row.url for row in result}
