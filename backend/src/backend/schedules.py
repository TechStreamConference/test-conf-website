"""Reading and writing the schedules of events."""

from collections import Counter
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from itertools import groupby
from typing import Annotated
from typing import Final
from typing import Literal
from typing import final

import sqlalchemy as sa
from pydantic import AwareDatetime
from pydantic import BaseModel
from pydantic import Field
from pydantic import field_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.content_languages import SUPPORTED_DISPLAY_LANGUAGES
from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import SCHEDULE
from backend.models.tables import TALK
from backend.models.tables import ScheduleEntryFields
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import ScheduleFields
from backend.models.tables import SchedulePauseTitleFields
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import WrittenRevision
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState


class _EntryBase(BaseModel):
    track: int = Field(ge=1)
    starts_at: AwareDatetime
    minutes: int = Field(gt=0)

    @field_validator("starts_at")
    @classmethod
    def _convert_to_utc(cls, starts_at: datetime) -> datetime:
        # Python calculates with the local time of time zones, which is wrong when the clocks change.
        return starts_at.astimezone(UTC)

    @property
    def ends_at(self) -> datetime:
        return self.starts_at + timedelta(minutes=self.minutes)


@final
class TalkEntry(_EntryBase):
    """A talk or a panel, either in the live stream or as an extra video."""

    kind: Literal[ScheduleEntryKind.TALK, ScheduleEntryKind.EXTRA_VIDEO]
    talk_id: int


@final
class PauseBlock(_EntryBase):
    kind: Literal[ScheduleEntryKind.PAUSE] = ScheduleEntryKind.PAUSE
    titles: Mapping[ContentLanguageTag, str]

    @field_validator("titles")
    @classmethod
    def _require_titles(cls, titles: Mapping[ContentLanguageTag, str]) -> Mapping[ContentLanguageTag, str]:
        missing: Final = sorted(SUPPORTED_DISPLAY_LANGUAGES - titles.keys())
        if missing:
            message: Final = f"A pause block needs a title in the languages {missing}."
            raise ValueError(message)
        if not all(title.strip() for title in titles.values()):
            raise ValueError("The title of a pause block must not be empty.")
        return titles


type ScheduleEntry = Annotated[TalkEntry | PauseBlock, Field(discriminator="kind")]


@final
class OverlappingEntriesError(Exception):
    """Two entries on the same track overlap."""

    def __init__(self, first: ScheduleEntry, second: ScheduleEntry) -> None:
        super().__init__(
            f"On track {first.track}, the entry at {first.starts_at} ends after the start of the entry at "
            + f"{second.starts_at}.",
        )
        self.first: Final = first
        self.second: Final = second


@final
class InvalidTalksError(Exception):
    """A schedule contains talks of another event, or talks that don't exist."""

    def __init__(self, talk_ids: frozenset[int]) -> None:
        super().__init__(f"The talks {sorted(talk_ids)} don't belong to the event of the schedule.")
        self.talk_ids: Final = talk_ids


@final
class RepeatedTalksError(Exception):
    """A schedule contains talks more than once."""

    def __init__(self, talk_ids: frozenset[int]) -> None:
        super().__init__(f"The talks {sorted(talk_ids)} are in the schedule more than once.")
        self.talk_ids: Final = talk_ids


async def add_schedule_revision(
    session: AsyncSession,
    event_id: int,
    entries: Sequence[ScheduleEntry],
    *,
    state: RevisionState,
    action: RevisionAction,
    created_by: int | None,
) -> WrittenRevision:
    """Replaces all entries of the schedule of an event, as a draft or as the published version.

    Raises `OverlappingEntriesError` if entries on the same track overlap, `InvalidTalksError` if a talk doesn't belong
    to the event, `RepeatedTalksError` if a talk is in the schedule more than once, and otherwise the same errors as
    `add_revision`.
    """
    # The order of the entries has no meaning, so the same entries always get the same numbers.
    sorted_entries: Final = sorted(entries, key=lambda entry: (entry.starts_at, entry.track))
    _require_no_overlaps(sorted_entries)
    talk_counts: Final = Counter(entry.talk_id for entry in entries if isinstance(entry, TalkEntry))
    repeated_ids: Final = frozenset(talk_id for talk_id, count in talk_counts.items() if count > 1)
    if repeated_ids:
        raise RepeatedTalksError(repeated_ids)
    await _require_talks_of_event(session, event_id, frozenset(talk_counts))
    return await add_revision(
        session,
        SCHEDULE,
        event_id,
        state=state,
        action=action,
        created_by=created_by,
        content=RevisionContent(
            fields=ScheduleFields(),
            children={
                "entry": [
                    ChildRow(
                        key={"entry_number": number},
                        fields=ScheduleEntryFields(
                            kind=entry.kind,
                            talk_id=entry.talk_id if isinstance(entry, TalkEntry) else None,
                            track=entry.track,
                            starts_at=entry.starts_at,
                            minutes=entry.minutes,
                        ),
                    )
                    for number, entry in enumerate(sorted_entries, start=1)
                ],
                "pause_title": [
                    ChildRow(
                        key={"entry_number": number, "language_tag": language_tag},
                        fields=SchedulePauseTitleFields(title=title),
                    )
                    for number, entry in enumerate(sorted_entries, start=1)
                    if isinstance(entry, PauseBlock)
                    for language_tag, title in entry.titles.items()
                ],
            },
        ),
    )


async def fetch_published_schedule(session: AsyncSession, event_id: int) -> list[ScheduleEntry]:
    """The entries of the last published version, sorted by their start and their track. Empty if the schedule was never
    published. The public may only see them from `schedule_visible_from` of the event.
    """
    entries: Final = SCHEDULE.child_views["entry"]
    titles: Final = SCHEDULE.child_views["pause_title"]
    # Another version could be published between two queries, so a single one reads everything.
    result: Final = await session.execute(
        sa
        .select(*entries.c, titles.c.language_tag, titles.c.title)
        .select_from(entries)
        .outerjoin(
            titles,
            sa.and_(titles.c.event_id == entries.c.event_id, titles.c.entry_number == entries.c.entry_number),
        )
        .where(entries.c.event_id == event_id)
        .order_by(entries.c.entry_number),
    )
    schedule: Final[list[ScheduleEntry]] = []
    for _, group in groupby(result.mappings(), key=lambda row: row["entry_number"]):
        # One row for each title of a pause block, and a single row without a title for all other entries.
        rows = list(group)
        fields = ScheduleEntryFields.model_validate(dict(rows[0]))
        if fields.kind is ScheduleEntryKind.PAUSE:
            schedule.append(
                PauseBlock(
                    track=fields.track,
                    starts_at=fields.starts_at,
                    minutes=fields.minutes,
                    titles={row["language_tag"]: row["title"] for row in rows if row["language_tag"] is not None},
                ),
            )
        else:
            schedule.append(TalkEntry.model_validate(fields.model_dump()))
    return schedule


def _require_no_overlaps(sorted_entries: Sequence[ScheduleEntry]) -> None:
    """Expects the entries in the order of their start."""
    last_by_track: Final[dict[int, ScheduleEntry]] = {}
    for entry in sorted_entries:
        last = last_by_track.get(entry.track)
        if last is not None and last.ends_at > entry.starts_at:
            raise OverlappingEntriesError(last, entry)
        last_by_track[entry.track] = entry


async def _require_talks_of_event(session: AsyncSession, event_id: int, talk_ids: frozenset[int]) -> None:
    talks: Final = TALK.identities
    valid_ids: Final = await session.scalars(
        sa.select(talks.c.id).where(talks.c.id.in_(talk_ids), talks.c.event_id == event_id),
    )
    invalid_ids: Final = talk_ids - set(valid_ids)
    if invalid_ids:
        raise InvalidTalksError(invalid_ids)
