"""Finding events that the public may see."""

from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from typing import Final
from typing import Literal
from typing import NamedTuple
from typing import Self
from typing import final
from uuid import UUID

import sqlalchemy as sa
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.content_language_types import ContentLanguageTag
from backend.models.responses import EventNotFoundResponseV1
from backend.models.responses import InvalidSequenceNumberResponseV1
from backend.models.responses import RequestValidationErrorResponseV1
from backend.models.responses import UnsupportedLanguageTagResponseV1
from backend.models.tables import EVENT
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.models.tables import StoredFile
from backend.models.tables import StoredImage
from backend.revisions import NO_GAPS
from backend.revisions import AllowedGaps
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import WrittenRevision
from backend.revisions import add_revision
from backend.translations import TranslatedEntity
from backend.translations import fetch_translated
from backend.utils import create_http_exception
from backend.utils import utc_now
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

# The media types that the files of an event must have, by the name of their field.
_FILE_MEDIA_TYPES = {
    "presskit_id": "application/zip",
    "trailer_id": "video/mp4",
    "trailer_subtitles_id": "text/vtt",
}


@final
class InvalidEventFileError(Exception):
    """A file of an event doesn't exist or is of the wrong kind."""


# OpenAPI description of the errors of `require_current_event` and of an unsupported language.
CURRENT_EVENT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"model": EventNotFoundResponseV1},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": UnsupportedLanguageTagResponseV1},
}

# OpenAPI description of the errors of `require_numbered_event` and of an unsupported language.
NUMBERED_EVENT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_400_BAD_REQUEST: {"model": InvalidSequenceNumberResponseV1},
    status.HTTP_404_NOT_FOUND: {"model": EventNotFoundResponseV1},
    # FastAPI rejects a `year` or `sequence_number` that doesn’t match its type.
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": UnsupportedLanguageTagResponseV1 | RequestValidationErrorResponseV1,
    },
}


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
    def after(
        cls,
        previous: Self | None,
        event: TranslatedEntity[EventFields, EventTranslationFields],
    ) -> Self:
        """The event that follows `previous` in the order of the start dates."""
        year: Final = event.fields.start_date.year
        return cls(
            event_id=event.identity,
            year=year,
            sequence_number=(previous.sequence_number + 1 if previous is not None and previous.year == year else 1),
            fields=event.fields,
            translations=event.translations,
            language_names=event.language_names,
        )


def public_event_ids() -> sa.Select[tuple[int]]:
    """Selects the IDs of all events whose publish date is reached. No date means hidden."""
    view: Final = EVENT.default_view
    return sa.select(view.c.event_id).where(view.c.publish_date <= utc_now())


def public_poster_ids() -> sa.Select[tuple[UUID | None]]:
    """Selects the preview images of the trailers of all public events."""
    view: Final = EVENT.child_views["translation"]
    return sa.select(view.c.trailer_poster_id).where(view.c.event_id.in_(public_event_ids()))


async def fetch_public_events(session: AsyncSession) -> list[PublicEvent]:
    """All public events, sorted by their start date."""
    view: Final = EVENT.child_views["translation"]
    events: Final[list[PublicEvent]] = []
    for event in await fetch_translated(
        session,
        EVENT,
        EventFields,
        EventTranslationFields,
        view.c.event_id.in_(public_event_ids()),
        order_by=[view.c.start_date],
    ):
        events.append(PublicEvent.after(events[-1] if events else None, event))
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


async def require_current_event(session: AsyncSession) -> PublicEvent:
    """The event that is currently featured on the front page. Responds with 404 if there is none."""
    return _require_event(current_event(await fetch_public_events(session), utc_now()))


async def require_numbered_event(
    session: AsyncSession,
    year: int,
    sequence_number: int | Literal["latest"],
) -> PublicEvent:
    """The event with the given number in a year, or the last event of this year. Responds with 404 if there is none,
    and with 400 if the number is not positive.
    """
    if isinstance(sequence_number, int) and sequence_number <= 0:
        raise create_http_exception(status.HTTP_400_BAD_REQUEST, InvalidSequenceNumberResponseV1())
    return _require_event(numbered_event(await fetch_public_events(session), year, sequence_number))


def _require_event(event: PublicEvent | None) -> PublicEvent:
    if event is None:
        raise create_http_exception(status.HTTP_404_NOT_FOUND, EventNotFoundResponseV1())
    return event


async def add_event_revision(
    session: AsyncSession,
    event_id: int,
    fields: EventFields,
    translations: Mapping[ContentLanguageTag, EventTranslationFields],
    *,
    state: RevisionState,
    action: RevisionAction,
    created_by: int | None,
    allowed_gaps: AllowedGaps = NO_GAPS,
) -> WrittenRevision:
    """Changes the content of an event. Raises `InvalidEventFileError` if a file doesn't exist or is of the wrong kind,
    and otherwise the same errors as `add_revision`.

    @param allowed_gaps: As in `add_revision`.
    """
    await _require_valid_files(session, translations.values())
    return await add_revision(
        session,
        EVENT,
        event_id,
        state=state,
        action=action,
        created_by=created_by,
        allowed_gaps=allowed_gaps,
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
