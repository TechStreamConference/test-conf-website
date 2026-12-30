"""Selects the public data of a backup of the old website and converts it for the import."""

from collections import defaultdict
from collections.abc import Collection
from collections.abc import Iterable
from collections.abc import Sequence
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from itertools import pairwise
from typing import Annotated
from typing import Final
from typing import final
from zoneinfo import ZoneInfo

from pydantic import AfterValidator
from pydantic import BaseModel
from pydantic import StringConstraints

from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import SocialLinkFields
from backend.models.tables import SocialLinkType
from backend.models.tables import SupporterTranslationFields
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkTranslationFields
from backend.old_website.backup import Backup
from backend.old_website.backup import InvalidBackupError
from backend.old_website.data import OldContributor
from backend.old_website.data import OldEvent
from backend.old_website.data import OldPanel
from backend.old_website.data import OldPerson
from backend.old_website.data import OldSpeaker
from backend.old_website.data import OldSupporter
from backend.old_website.data import OldTag
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.schedules import PauseBlock
from backend.schedules import ScheduleEntry
from backend.schedules import TalkEntry

# The old website stored German time without a timezone.
_OLD_TIMEZONE = ZoneInfo("Europe/Berlin")

# The only talk with guests that is no panel. Its guests presented it together with its owner.
JOINT_TALK_IDS = frozenset({58})

_TRACK = 1
_MIN_PAUSE = timedelta(minutes=45)
_PAUSE_TITLES = {"de": "Pause", "en": "Break"}

# The colors for the light and the dark theme. The old website stored only a number, which counts from 1.
_TAG_COLORS = (
    ("#39a68d", "#66cdaa"),
    ("#1d5b4d", "#377c6a"),
    ("#6a45c9", "#7956b7"),
    ("#4a2f8f", "#6a5acd"),
    ("#167f7f", "#20b2aa"),
    ("#0a4d4d", "#007272"),
    ("#67ab67", "#8fbc8f"),
    ("#325c32", "#5f9f6f"),
    ("#8b3a8b", "#dda0dd"),
    ("#662966", "#9932cc"),
    ("#3cb371", "#90ee90"),
    ("#266b44", "#3cb371"),
    ("#3ebfb4", "#7fffd4"),
    ("#267b73", "#48d1cc"),
    ("#595959", "#000000"),
    ("#131313", "#464646"),
    ("#00c475", "#00fa9a"),
    ("#006b41", "#1fc065"),
    ("#60b460", "#98fb98"),
    ("#326b32", "#549b54"),
    ("#943aad", "#ba55d3"),
    ("#682c7a", "#9400d3"),
    ("#1c0c9a", "#3918fc"),
    ("#0d045d", "#2210a2"),
)


def _from_old_timezone(value: datetime) -> datetime:
    return value.replace(tzinfo=_OLD_TIMEZONE).astimezone(UTC)


_OldTime = Annotated[datetime, AfterValidator(_from_old_timezone)]
_OldUrl = Annotated[str, StringConstraints(strip_whitespace=True)]


# The columns that the export reads. Other columns, such as notes for the organizers, are ignored.


@final
class _EventRow(BaseModel):
    id: int
    title: str
    subtitle: str
    start_date: date
    end_date: date
    discord_url: str | None
    twitch_url: str | None
    presskit_url: str | None
    youtube_channel_url: str | None
    trailer_url: str | None
    trailer_poster_url: str | None
    trailer_subtitles_url: str | None
    description_headline: str
    description: str
    call_for_papers_start: _OldTime | None
    call_for_papers_end: _OldTime | None
    publish_date: _OldTime | None
    frontpage_date: _OldTime | None
    schedule_visible_from: _OldTime | None


@final
class _ContributorRow(BaseModel):
    """A speaker or a team member. Each change of a profile added a row."""

    id: int
    user_id: int
    event_id: int
    name: str
    short_bio: str
    bio: str
    photo: str
    is_approved: bool
    visible_from: _OldTime | None


@final
class _SupporterRow(BaseModel):
    id: int
    event_id: int
    url: _OldUrl
    logo: str
    logo_alternative: str | None
    name: str
    alt_text: str
    copyright: str | None
    visible_from: _OldTime | None


@final
class _LinkRow(BaseModel):
    """A change of a link either changed the row or added a new one."""

    id: int
    user_id: int
    social_media_type_id: int
    url: _OldUrl
    approved: bool
    updated_at: datetime


@final
class _LinkTypeRow(BaseModel):
    id: int
    name: str


@final
class _TagRow(BaseModel):
    id: int
    text: str
    color_index: int


@final
class _TalkRow(BaseModel):
    id: int
    event_id: int
    user_id: int
    title: str
    description: str
    is_approved: bool
    requested_changes: str | None
    time_slot_id: int | None
    time_slot_accepted: bool
    youtube_url: _OldUrl | None


@final
class _TimeSlotRow(BaseModel):
    id: int
    start_time: _OldTime
    duration: int
    is_special: bool


@final
class _GuestRow(BaseModel):
    talk_id: int
    user_id: int


@final
class _TalkTagRow(BaseModel):
    talk_id: int
    tag_id: int


@final
class _TalkDurationRow(BaseModel):
    talk_id: int
    duration: int


@final
class _DurationRow(BaseModel):
    duration: int


def export_public_data(backup: Backup, *, joint_talk_ids: Collection[int] = JOINT_TALK_IDS) -> OldWebsiteData:
    """Everything that was public on the old website when the backup was made.

    @param joint_talk_ids: The talks whose guests are presenters. All other talks with guests become panels, with the
        owner of the talk as the moderator.
    """
    return _Exporter(backup, joint_talk_ids).run()


@final
class _Exporter:
    def __init__(self, backup: Backup, joint_talk_ids: Collection[int]) -> None:
        self._backup: Final = backup
        self._joint_talk_ids: Final = joint_talk_ids
        self._time_slots: Final = {slot.id: slot for slot in self._rows("TimeSlot", _TimeSlotRow)}
        self._guests: Final[defaultdict[int, list[int]]] = defaultdict(list)
        for guest in self._rows("Guest", _GuestRow):
            self._guests[guest.talk_id].append(guest.user_id)
        self._tags: Final[defaultdict[int, set[int]]] = defaultdict(set)
        for tag in self._rows("TalkHasTag", _TalkTagRow):
            self._tags[tag.talk_id].add(tag.tag_id)
        self._durations: Final[defaultdict[int, set[int]]] = defaultdict(set)
        for duration in self._rows("PossibleTalkDuration", _TalkDurationRow):
            self._durations[duration.talk_id].add(duration.duration)

    def run(self) -> OldWebsiteData:
        events: Final = [
            self._event(event)
            for event in sorted(self._rows("Event", _EventRow), key=lambda event: event.start_date)
            if self._is_public(event.publish_date)
        ]
        people: Final = {
            profile.person
            for event in events
            for profile in [*(speaker.profile for speaker in event.speakers), *event.team_members]
        }
        return OldWebsiteData(
            tags=[
                OldTag(key=tag.id, fields=_tag_colors(tag.color_index), translations={"de": _tag_text(tag.text)})
                for tag in self._rows("Tag", _TagRow)
            ],
            talk_durations=sorted(
                {choice.duration for choice in self._rows("TalkDurationChoice", _DurationRow)}.union(
                    *(talk.possible_durations for event in events for talk in event.talks),
                ),
            ),
            people=self._people(people),
            events=events,
        )

    def _rows[RowModel: BaseModel](self, table: str, model: type[RowModel]) -> list[RowModel]:
        if table not in self._backup.tables:
            message: Final = f"The database dump lacks the table {table}."
            raise InvalidBackupError(message)
        return [model.model_validate(row) for row in self._backup.tables[table] if row.get("deleted_at") is None]

    def _is_public(self, visible_from: datetime | None) -> bool:
        return visible_from is not None and visible_from <= self._backup.created_at

    def _people(self, user_ids: Collection[int]) -> list[OldPerson]:
        """The people with their links. The old website showed only the latest approved link of each type."""
        types: Final = {
            link_type.id: SocialLinkType(link_type.name.lower())
            for link_type in self._rows("SocialMediaType", _LinkTypeRow)
        }
        urls: Final[defaultdict[int, dict[SocialLinkType, str]]] = defaultdict(dict)
        for link in sorted(self._rows("SocialMediaLink", _LinkRow), key=lambda link: (link.updated_at, link.id)):
            if link.approved:
                urls[link.user_id][types[link.social_media_type_id]] = link.url
        return [
            OldPerson(
                key=user_id,
                social_links=[SocialLinkFields(type=link_type, url=url) for link_type, url in urls[user_id].items()],
            )
            for user_id in sorted(user_ids)
        ]

    def _event(self, event: _EventRow) -> OldEvent:
        speakers: Final = self._contributors("Speaker", event.id)
        team_members: Final = self._contributors("TeamMember", event.id)
        sponsors: Final = self._supporters("Sponsor", event.id)
        media_partners: Final = self._supporters("MediaPartner", event.id)
        talks: Final = self._talks(event.id) if self._is_public(event.schedule_visible_from) else []
        return OldEvent(
            fields=EventFields(
                start_date=event.start_date,
                end_date=event.end_date,
                discord_url=event.discord_url,
                twitch_url=event.twitch_url,
                youtube_channel_url=event.youtube_channel_url,
                publish_date=event.publish_date,
                call_for_papers_start=event.call_for_papers_start,
                call_for_papers_end=event.call_for_papers_end,
                frontpage_spotlight_date=event.frontpage_date,
                sponsors_visible_from=_latest_date(sponsors),
                media_partners_visible_from=_latest_date(media_partners),
                team_members_visible_from=_latest_date(team_members),
                schedule_visible_from=event.schedule_visible_from,
            ),
            translations={
                "de": EventTranslationFields(
                    title=event.title,
                    subtitle=event.subtitle,
                    presskit_url=event.presskit_url,
                    trailer_url=event.trailer_url,
                    trailer_poster_url=event.trailer_poster_url,
                    trailer_subtitles_url=event.trailer_subtitles_url,
                    description_headline=event.description_headline,
                    description=event.description,
                ),
            },
            sponsors=[_supporter(sponsor) for sponsor in sponsors],
            media_partners=[_supporter(media_partner) for media_partner in media_partners],
            speakers=[
                OldSpeaker(profile=_contributor(speaker), visible_from=speaker.visible_from)
                for speaker in speakers
                if speaker.visible_from is not None
            ],
            team_members=[_contributor(team_member) for team_member in team_members],
            talks=[self._talk(talk) for talk in talks],
            schedule=self._schedule(talks),
        )

    def _contributors(self, table: str, event_id: int) -> list[_ContributorRow]:
        """The latest public profile of each person."""
        latest: Final[dict[int, _ContributorRow]] = {}
        for row in sorted(self._rows(table, _ContributorRow), key=lambda row: row.id):
            if row.event_id == event_id and row.is_approved and self._is_public(row.visible_from):
                latest[row.user_id] = row
        return list(latest.values())

    def _supporters(self, table: str, event_id: int) -> list[_SupporterRow]:
        return [
            row
            for row in self._rows(table, _SupporterRow)
            if row.event_id == event_id and self._is_public(row.visible_from)
        ]

    def _talks(self, event_id: int) -> list[_TalkRow]:
        return [
            talk
            for talk in self._rows("Talk", _TalkRow)
            if talk.event_id == event_id
            and talk.is_approved
            and talk.requested_changes is None
            and talk.time_slot_accepted
            and talk.time_slot_id is not None
        ]

    def _talk(self, talk: _TalkRow) -> OldTalk | OldPanel:
        guests: Final = self._guests[talk.id]
        translations: Final = {"de": TalkTranslationFields(title=talk.title, description=talk.description)}
        tags: Final = sorted(self._tags[talk.id])
        possible_durations: Final = sorted(self._durations[talk.id])
        recording_urls: Final = [talk.youtube_url] if talk.youtube_url else []
        if guests and talk.id not in self._joint_talk_ids:
            return OldPanel(
                key=talk.id,
                translations=translations,
                tags=tags,
                possible_durations=possible_durations,
                recording_urls=recording_urls,
                moderators=[talk.user_id],
                panelists=guests,
            )
        return OldTalk(
            key=talk.id,
            translations=translations,
            tags=tags,
            possible_durations=possible_durations,
            recording_urls=recording_urls,
            presenters=[talk.user_id, *guests],
        )

    def _schedule(self, talks: Iterable[_TalkRow]) -> list[ScheduleEntry]:
        entries: Final[list[TalkEntry]] = []
        for talk in talks:
            if talk.time_slot_id is not None:
                slot = self._time_slots[talk.time_slot_id]
                entries.append(
                    TalkEntry(
                        kind=ScheduleEntryKind.EXTRA_VIDEO if slot.is_special else ScheduleEntryKind.TALK,
                        talk_id=talk.id,
                        track=_TRACK,
                        starts_at=slot.start_time,
                        minutes=slot.duration,
                    ),
                )
        return sorted([*entries, *_pause_blocks(entries)], key=lambda entry: entry.starts_at)


def _pause_blocks(entries: Iterable[TalkEntry]) -> list[PauseBlock]:
    """The long gaps between live talks on the same day."""
    live_talks: Final = sorted(
        (entry for entry in entries if entry.kind is ScheduleEntryKind.TALK),
        key=lambda entry: entry.starts_at,
    )
    return [
        PauseBlock(
            track=_TRACK,
            starts_at=previous.ends_at,
            minutes=(following.starts_at - previous.ends_at) // timedelta(minutes=1),
            titles=_PAUSE_TITLES,
        )
        for previous, following in pairwise(live_talks)
        if following.starts_at - previous.ends_at >= _MIN_PAUSE
        and _old_date(previous.starts_at) == _old_date(following.starts_at)
    ]


def _old_date(time: datetime) -> date:
    return time.astimezone(_OLD_TIMEZONE).date()


def _latest_date(rows: Sequence[_ContributorRow] | Sequence[_SupporterRow]) -> datetime | None:
    """The old website had a date for each row, but events have one date for all."""
    return max((row.visible_from for row in rows if row.visible_from is not None), default=None)


def _contributor(row: _ContributorRow) -> OldContributor:
    return OldContributor(
        person=row.user_id,
        name=row.name,
        photo=row.photo,
        translations={"de": EventContributorTranslationFields(short_bio=row.short_bio, bio=row.bio)},
    )


def _supporter(row: _SupporterRow) -> OldSupporter:
    return OldSupporter(
        name=row.name,
        url=row.url,
        logo=row.logo,
        dark_logo=row.logo_alternative,
        translations={"de": SupporterTranslationFields(alternative_text=row.alt_text, copyright=row.copyright)},
    )


def _tag_colors(color_index: int) -> TagFields:
    light_color, dark_color = _TAG_COLORS[color_index - 1]
    return TagFields(light_color=light_color, dark_color=dark_color)


def _tag_text(text: str) -> TagTranslationFields:
    return TagTranslationFields(text=text)
