"""Finding events that the public may see."""

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from typing import Final
from typing import Literal
from typing import NamedTuple
from typing import Self
from typing import final
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import EVENT
from backend.models.tables import ContentLanguage
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.models.tables import StoredFile
from backend.models.tables import StoredImage
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import WrittenRevision
from backend.revisions import add_revision
from backend.utils import utc_now
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

# The media types that the files of an event must have, by the name of their field.
_FILE_MEDIA_TYPES = {
    "presskit_id": "application/zip",
    "trailer_id": "video/mp4",
    "trailer_subtitles_id": "text/vtt",
}

_EVENT_TRANSLATIONS = EVENT.child_views["translation"]


@final
class InvalidEventFileError(Exception):
    """A file of an event doesn't exist or is of the wrong kind."""


@final
class PublicEvent(NamedTuple):
    """An event whose publish date is reached."""

    event_id: int
    year: int
    # Counts the public events of a year from 1, in the order of their start dates.
    sequence_number: int
    fields: EventFields
    # The translations and the names of their languages, by language tag.
    translations: dict[ContentLanguageTag, EventTranslationFields]
    language_names: dict[ContentLanguageTag, str]

    @classmethod
    def after(cls, previous: Self | None, event_id: int, fields: EventFields) -> Self:
        """The event that follows `previous` in the order of the start dates, without translations."""
        year: Final = fields.start_date.year
        return cls(
            event_id=event_id,
            year=year,
            sequence_number=(previous.sequence_number + 1 if previous is not None and previous.year == year else 1),
            fields=fields,
            translations={},
            language_names={},
        )


async def fetch_public_events(session: AsyncSession) -> list[PublicEvent]:
    """All events whose publish date is reached, sorted by their start date. No date means hidden."""
    statement: Final = (
        select(*_EVENT_TRANSLATIONS.c, col(ContentLanguage.name).label("language_name"))
        .join(ContentLanguage, col(ContentLanguage.tag) == _EVENT_TRANSLATIONS.c.language_tag)
        .where(_EVENT_TRANSLATIONS.c.publish_date <= utc_now())
        # The rows of an event have to be adjacent, even if another event starts on the same day.
        .order_by(
            _EVENT_TRANSLATIONS.c.start_date,
            _EVENT_TRANSLATIONS.c.event_id,
            _EVENT_TRANSLATIONS.c.language_tag,
        )
    )
    events: Final[list[PublicEvent]] = []
    for row in (await session.execute(statement)).mappings().all():
        values = dict(row)
        if not events or events[-1].event_id != values["event_id"]:
            events.append(
                PublicEvent.after(
                    events[-1] if events else None,
                    values["event_id"],
                    EventFields.model_validate(values),
                ),
            )
        events[-1].translations[values["language_tag"]] = EventTranslationFields.model_validate(values)
        events[-1].language_names[values["language_tag"]] = values["language_name"]
    return events


def current_event(events: Sequence[PublicEvent], now: datetime) -> PublicEvent | None:
    """The event that is featured on the front page: the one with the latest spotlight date that is reached."""

    def spotlight_date(event: PublicEvent) -> datetime | None:
        date: Final = event.fields.frontpage_spotlight_date
        return date if date is not None and date <= now else None

    candidates: Final = [
        (spotlight, event.fields.start_date, event.event_id, event)
        for event in events
        if (spotlight := spotlight_date(event)) is not None
    ]
    return max(candidates, key=lambda candidate: candidate[:3])[3] if candidates else None


def numbered_event(
    events: Sequence[PublicEvent],
    year: int,
    sequence_number: int | Literal["latest"],
) -> PublicEvent | None:
    """The event with the given number in a year, or the last event of this year."""
    events_of_year: Final = [event for event in events if event.year == year]
    if sequence_number == "latest":
        return events_of_year[-1] if events_of_year else None
    return next((event for event in events_of_year if event.sequence_number == sequence_number), None)


async def add_event_revision(
    session: AsyncSession,
    event_id: int,
    fields: EventFields,
    translations: Mapping[ContentLanguageTag, EventTranslationFields],
    *,
    state: RevisionState,
    action: RevisionAction,
    created_by: int | None,
) -> WrittenRevision:
    """Changes the content of an event. Raises `InvalidEventFileError` if a file doesn't exist or is of the wrong kind,
    and otherwise the same errors as `add_revision`.
    """
    await _require_valid_files(session, translations.values())
    return await add_revision(
        session,
        EVENT,
        event_id,
        state=state,
        action=action,
        created_by=created_by,
        content=RevisionContent(
            fields=fields,
            children={
                "translation": [
                    ChildRow(key={"language_tag": language_tag}, fields=translation)
                    for language_tag, translation in translations.items()
                ],
            },
        ),
    )


async def _require_valid_files(session: AsyncSession, translations: Iterable[EventTranslationFields]) -> None:
    for translation in translations:
        for name, media_type in _FILE_MEDIA_TYPES.items():
            file_id: UUID | None = getattr(translation, name)
            if file_id is None:
                continue
            file = await session.get(StoredFile, file_id)
            if file is None or file.media_type != media_type:
                message = f"`{name}` has to be a stored file of the type `{media_type}`."
                raise InvalidEventFileError(message)
        poster_id = translation.trailer_poster_id
        if poster_id is not None and await session.get(StoredImage, poster_id) is None:
            raise InvalidEventFileError("`trailer_poster_id` has to be a stored image.")
