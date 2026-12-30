"""The speakers and team members of events."""

from typing import Final
from typing import NamedTuple
from typing import final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import ContributorKind
from backend.workflows import RevisionState

_IDENTITIES = EVENT_CONTRIBUTOR.identities
_CURRENT_ENTRIES = EVENT_CONTRIBUTOR.default_view
_HISTORY = EVENT_CONTRIBUTOR.history_view


@final
class PendingChange(NamedTuple):
    contributor_id: int
    # The revision that waits for approval, which is always the latest one of the contributor.
    revision: int


async def fetch_contributor_kinds(session: AsyncSession, user_id: int) -> frozenset[ContributorKind]:
    """In which ways the user contributes to at least one event. Entries that were never approved, or whose user was
    removed from the event, don't count. The result doesn't depend on whether the user is banned.
    """
    kinds: Final = await session.scalars(
        sa
        .select(_IDENTITIES.c.kind)
        .distinct()
        .join(_CURRENT_ENTRIES, _CURRENT_ENTRIES.c.event_contributor_id == _IDENTITIES.c.id)
        .where(_IDENTITIES.c.user_id == user_id),
    )
    return frozenset(ContributorKind(kind) for kind in kinds)


async def fetch_pending_changes(session: AsyncSession, event_id: int) -> list[PendingChange]:
    """The changes of the contributors of an event that wait for approval, sorted by the ID of the contributor."""
    latest: Final = (
        sa
        .select(_HISTORY.c.event_contributor_id, sa.func.max(_HISTORY.c.revision).label("revision"))
        .group_by(_HISTORY.c.event_contributor_id)
        .subquery("latest")
    )
    rows: Final = await session.execute(
        sa
        .select(_HISTORY.c.event_contributor_id, _HISTORY.c.revision)
        .join(
            latest,
            sa.and_(
                latest.c.event_contributor_id == _HISTORY.c.event_contributor_id,
                latest.c.revision == _HISTORY.c.revision,
            ),
        )
        .join(_IDENTITIES, _IDENTITIES.c.id == _HISTORY.c.event_contributor_id)
        .where(_IDENTITIES.c.event_id == event_id, _HISTORY.c.state == RevisionState.PENDING)
        .order_by(_HISTORY.c.event_contributor_id),
    )
    return [PendingChange(contributor_id, revision) for contributor_id, revision in rows.tuples()]
