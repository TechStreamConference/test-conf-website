"""The part of the schedule and the talks of an event that the public may see."""

from collections.abc import Mapping
from collections.abc import Sequence
from typing import Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.content_language_selection import select_content_language
from backend.contributors import fetch_public_contributors
from backend.contributors import fetch_withdrawn_speaker_ids
from backend.events import PublicEvent
from backend.events import fetch_public_events
from backend.models.responses import PanelV1
from backend.models.responses import PauseBlockV1
from backend.models.responses import ScheduledTalkV1
from backend.models.responses import SpeakerSummaryV1
from backend.models.responses import TagV1
from backend.models.responses import TalkV1
from backend.models.tables import TAG
from backend.models.tables import TALK
from backend.models.tables import ContributorKind
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.recordings import fetch_recordings
from backend.schedules import PauseBlock
from backend.schedules import fetch_published_schedule
from backend.talks import ApprovedTalk
from backend.talks import Panel
from backend.talks import Talk
from backend.talks import fetch_approved_talks
from backend.translations import fetch_translated
from backend.utils import alphabetical_key
from backend.utils import is_reached


async def fetch_public_program(
    session: AsyncSession,
    event: PublicEvent,
    language_ranges: Sequence[str],
) -> list[ScheduledTalkV1 | PauseBlockV1]:
    """The entries of the published schedule that the public may see. Empty before `schedule_visible_from` of the event
    is reached.

    A talk has to be approved, and all of its presenters have to be public. Presenters who were removed or banned don't
    count: the talk stays, but without their name. A panel doesn't wait for its people. It only shows those who are
    public.
    """
    if not is_reached(event.fields.schedule_visible_from):
        return []
    speakers: Final = {
        speaker.id: SpeakerSummaryV1(id=speaker.id, name=speaker.name, photo=speaker.photo)
        for speaker in await fetch_public_contributors(session, event, ContributorKind.SPEAKER, language_ranges)
    }
    withdrawn_ids: Final = await fetch_withdrawn_speaker_ids(session, event.event_id)
    talks: Final = {
        talk.texts.identity: talk
        for talk in await fetch_approved_talks(session, event.event_id)
        if _is_public(talk, speakers.keys() | withdrawn_ids)
    }
    tags: Final = await _fetch_tags(
        session,
        frozenset(tag_id for talk in talks.values() for tag_id in talk.content.tag_ids),
        language_ranges,
    )
    recordings: Final = await fetch_recordings(session, event.event_id)

    program: Final[list[ScheduledTalkV1 | PauseBlockV1]] = []
    for entry in await fetch_published_schedule(session, event.event_id):
        if isinstance(entry, PauseBlock):
            language_tag = select_content_language(language_ranges, entry.titles).language_tag
            program.append(
                PauseBlockV1(
                    kind=entry.kind,
                    track=entry.track,
                    starts_at=entry.starts_at,
                    minutes=entry.minutes,
                    title=entry.titles[language_tag],
                    language_tag=language_tag,
                ),
            )
        elif (talk := talks.get(entry.talk_id)) is not None:
            program.append(
                ScheduledTalkV1(
                    kind=entry.kind,
                    track=entry.track,
                    starts_at=entry.starts_at,
                    minutes=entry.minutes,
                    talk=_talk_v1(talk, speakers, tags, recordings[entry.talk_id], language_ranges),
                ),
            )
    return program


async def fetch_public_talk(
    session: AsyncSession,
    talk_id: int,
    language_ranges: Sequence[str],
) -> ScheduledTalkV1 | None:
    """A talk or a panel of any public event with its time. `None` if the public may not see it."""
    event_id: Final[object] = await session.scalar(
        sa.select(TALK.identities.c.event_id).where(TALK.identities.c.id == talk_id),
    )
    event: Final = next((event for event in await fetch_public_events(session) if event.event_id == event_id), None)
    if event is None:
        return None
    program: Final = await fetch_public_program(session, event, language_ranges)
    return next((entry for entry in program if isinstance(entry, ScheduledTalkV1) and entry.talk.id == talk_id), None)


def _is_public(talk: ApprovedTalk, settled_speaker_ids: frozenset[int] | set[int]) -> bool:
    """Whether an approved talk that is in the public schedule may be shown.

    @param settled_speaker_ids: The speakers who are public, removed or banned, so that talks don't wait for them.
    """
    match talk.content:
        case Talk(presenters=presenters):
            return settled_speaker_ids.issuperset(presenters)
        case Panel():
            return True


def _talk_v1(
    talk: ApprovedTalk,
    speakers: Mapping[int, SpeakerSummaryV1],
    tags: Mapping[int, TagV1],
    recording_urls: list[str],
    language_ranges: Sequence[str],
) -> TalkV1 | PanelV1:
    def public(contributor_ids: Sequence[int]) -> list[SpeakerSummaryV1]:
        return [speakers[contributor_id] for contributor_id in contributor_ids if contributor_id in speakers]

    translation, language_details = talk.texts.translate(language_ranges)
    talk_tags: Final = sorted(
        (tags[tag_id] for tag_id in talk.content.tag_ids if tag_id in tags),
        key=lambda tag: alphabetical_key(tag.text),
    )
    match talk.content:
        case Talk() as content:
            return TalkV1(
                id=talk.texts.identity,
                format=content.format,
                language_details=language_details,
                title=translation.title,
                description=translation.description,
                tags=talk_tags,
                recording_urls=recording_urls,
                presenters=public(content.presenters),
            )
        case Panel() as content:
            return PanelV1(
                id=talk.texts.identity,
                format=content.format,
                language_details=language_details,
                title=translation.title,
                description=translation.description,
                tags=talk_tags,
                recording_urls=recording_urls,
                moderators=public(content.moderators),
                panelists=public(content.panelists),
            )


async def _fetch_tags(
    session: AsyncSession,
    tag_ids: frozenset[int],
    language_ranges: Sequence[str],
) -> dict[int, TagV1]:
    """The tags that still exist, by their ID."""
    tags: Final[dict[int, TagV1]] = {}
    for tag in await fetch_translated(
        session,
        TAG,
        TagFields,
        TagTranslationFields,
        TAG.child_views["translation"].c.tag_id.in_(tag_ids),
    ):
        translation, language_details = tag.translate(language_ranges)
        tags[tag.identity] = TagV1(
            id=tag.identity,
            text=translation.text,
            language_tag=language_details.language_tag,
            light_color=tag.fields.light_color,
            dark_color=tag.fields.dark_color,
        )
    return tags
