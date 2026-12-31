"""The speakers and team members of events."""

from collections.abc import Sequence
from typing import Final
from typing import NamedTuple
from typing import final
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.events import PublicEvent
from backend.events import fetch_public_events
from backend.files import fetch_images
from backend.models.responses import ContributorV1
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import PARTICIPATION_BAN
from backend.models.tables import SPEAKER_RELEASE
from backend.models.tables import ContributorKind
from backend.models.tables import EventContributorTranslationFields
from backend.translations import fetch_translated
from backend.utils import alphabetical_key
from backend.utils import is_reached
from backend.utils import utc_now
from backend.workflows import RevisionState

_IDENTITIES = EVENT_CONTRIBUTOR.identities
_CURRENT_ENTRIES = EVENT_CONTRIBUTOR.default_view
_HISTORY = EVENT_CONTRIBUTOR.history_view
_SPEAKER_RELEASES = SPEAKER_RELEASE.default_view


@final
class _PublicProfile(BaseModel):
    """The fields of an approved profile, which is always complete."""

    name: str
    photo_id: UUID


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


async def fetch_public_contributors(
    session: AsyncSession,
    event: PublicEvent,
    kind: ContributorKind,
    language_ranges: Sequence[str],
    *,
    contributor_id: int | None = None,
) -> list[ContributorV1]:
    """The speakers or the team members of an event that the public may see, sorted by name.

    Their profile is approved, and they were neither removed from the event nor banned. Speakers also need a public date
    of their own that is reached. Team members are public from `team_members_visible_from` of the event.

    @param contributor_id: Only fetches this contributor, if they are public.
    """
    if kind is ContributorKind.TEAM_MEMBER and not is_reached(event.fields.team_members_visible_from):
        return []
    contributor_ids = sa.select(_IDENTITIES.c.id).where(
        _IDENTITIES.c.event_id == event.event_id,
        _IDENTITIES.c.kind == kind,
        _IDENTITIES.c.user_id.not_in(sa.select(PARTICIPATION_BAN.default_view.c.user_id)),
    )
    if kind is ContributorKind.SPEAKER:
        contributor_ids = contributor_ids.join(
            _SPEAKER_RELEASES,
            _SPEAKER_RELEASES.c.event_contributor_id == _IDENTITIES.c.id,
        ).where(_SPEAKER_RELEASES.c.visible_from <= utc_now())
    if contributor_id is not None:
        contributor_ids = contributor_ids.where(_IDENTITIES.c.id == contributor_id)
    contributors: Final = await fetch_translated(
        session,
        EVENT_CONTRIBUTOR,
        _PublicProfile,
        EventContributorTranslationFields,
        EVENT_CONTRIBUTOR.child_views["translation"].c.event_contributor_id.in_(contributor_ids),
    )
    photos: Final = await fetch_images(session, {contributor.fields.photo_id for contributor in contributors})
    responses: Final[list[ContributorV1]] = []
    for contributor in sorted(contributors, key=lambda contributor: alphabetical_key(contributor.fields.name)):
        translation, language_details = contributor.translate(language_ranges)
        responses.append(
            ContributorV1(
                id=contributor.identity,
                language_details=language_details,
                name=contributor.fields.name,
                photo=photos[contributor.fields.photo_id],
                short_bio=translation.short_bio,
                bio=translation.bio,
            ),
        )
    return responses


async def fetch_public_contributor(
    session: AsyncSession,
    contributor_id: int,
    kind: ContributorKind,
    language_ranges: Sequence[str],
) -> ContributorV1 | None:
    """A speaker or a team member of any public event. `None` if the public may not see them, or if the contributor is
    of the other kind.
    """
    event_id: Final[object] = await session.scalar(
        sa.select(_IDENTITIES.c.event_id).where(_IDENTITIES.c.id == contributor_id),
    )
    event: Final = next((event for event in await fetch_public_events(session) if event.event_id == event_id), None)
    if event is None:
        return None
    contributors: Final = await fetch_public_contributors(
        session,
        event,
        kind,
        language_ranges,
        contributor_id=contributor_id,
    )
    return next(iter(contributors), None)
