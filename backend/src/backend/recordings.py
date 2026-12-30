"""The recordings of talks."""

from collections import defaultdict
from collections.abc import Sequence
from typing import Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import TALK
from backend.models.tables import TALK_RECORDINGS
from backend.models.tables import TalkRecordingFields
from backend.models.tables import TalkRecordingsFields
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import WrittenRevision
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState


async def set_recordings(
    session: AsyncSession,
    talk_id: int,
    urls: Sequence[str],
    *,
    action: RevisionAction,
    created_by: int | None,
) -> WrittenRevision:
    """Replaces the links to the recordings of a talk. They are public together with the talk.

    @param urls: At least one link, in the display order.
    """
    return await add_revision(
        session,
        TALK_RECORDINGS,
        talk_id,
        state=RevisionState.PUBLISHED,
        action=action,
        created_by=created_by,
        content=RevisionContent(
            fields=TalkRecordingsFields(),
            children={
                "link": [
                    ChildRow(key={"position": position}, fields=TalkRecordingFields(url=url))
                    for position, url in enumerate(urls)
                ],
            },
        ),
    )


async def fetch_recordings(session: AsyncSession, event_id: int) -> defaultdict[int, list[str]]:
    """The links to the recordings of all talks of an event, by the ID of the talk."""
    links: Final = TALK_RECORDINGS.child_views["link"]
    rows: Final = await session.execute(
        sa
        .select(links.c.talk_id, links.c.url)
        .join(TALK.identities, TALK.identities.c.id == links.c.talk_id)
        .where(TALK.identities.c.event_id == event_id)
        .order_by(links.c.talk_id, links.c.position),
    )
    recordings: Final[defaultdict[int, list[str]]] = defaultdict(list)
    for talk_id, url in rows:
        recordings[talk_id].append(url)
    return recordings
