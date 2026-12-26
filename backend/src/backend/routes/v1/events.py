from collections.abc import Sequence
from typing import Annotated
from typing import Final
from typing import Literal
from typing import NamedTuple
from typing import Optional
from typing import Self
from typing import final

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Response
from fastapi import status
from sqlalchemy import ColumnElement
from sqlalchemy import RowMapping
from sqlalchemy import extract
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from backend.content_language_selection import CONTENT_LANGUAGE_RESPONSE_HEADERS
from backend.content_language_selection import get_requested_language_ranges
from backend.content_language_selection import language_details_v1_from_selection
from backend.content_language_selection import select_content_language
from backend.database import get_session
from backend.models.content_language_types import ContentLanguageTag
from backend.models.responses import EventNotFoundResponseV1
from backend.models.responses import EventResponseV1
from backend.models.responses import InvalidSequenceNumberResponseV1
from backend.models.responses import RequestValidationErrorResponseV1
from backend.models.responses import UnsupportedLanguageTagResponseV1
from backend.models.tables import EVENT
from backend.models.tables import ContentLanguage
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.utils import create_http_exception
from backend.utils import utc_now

ROUTER = APIRouter()


_EVENTS = EVENT.default_view
_EVENT_TRANSLATIONS = EVENT.child_views["translation"]


@final
class _EventRow(NamedTuple):
    """An event in one of its languages."""

    event_id: int
    event: EventFields
    language_tag: ContentLanguageTag
    language_name: str
    translation: EventTranslationFields

    @classmethod
    def from_mapping(cls, row: RowMapping) -> Self:
        values: Final = dict(row)
        return cls(
            event_id=values["event_id"],
            event=EventFields.model_validate(values),
            language_tag=values["language_tag"],
            language_name=values["language_name"],
            translation=EventTranslationFields.model_validate(values),
        )


async def _fetch_event_rows(session: AsyncSession, condition: ColumnElement[bool]) -> list[_EventRow]:
    """All languages of the events that fulfill the condition. The events are sorted by their start date, and the rows
    of an event are adjacent, even if another event starts on the same day.
    """
    statement: Final = (
        select(*_EVENT_TRANSLATIONS.c, col(ContentLanguage.name).label("language_name"))
        .join(ContentLanguage, col(ContentLanguage.tag) == _EVENT_TRANSLATIONS.c.language_tag)
        .where(condition)
        .order_by(
            _EVENT_TRANSLATIONS.c.start_date,
            _EVENT_TRANSLATIONS.c.event_id,
            _EVENT_TRANSLATIONS.c.language_tag,
        )
    )
    return [_EventRow.from_mapping(row) for row in (await session.execute(statement)).mappings().all()]


@ROUTER.get(
    "/event",
    summary="Get the current event",
    description="Retrieve the event that is currently featured on the front page.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": EventResponseV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        status.HTTP_404_NOT_FOUND: {"model": EventNotFoundResponseV1},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": UnsupportedLanguageTagResponseV1},
    },
    operation_id="get current event v1",
)
async def get_current_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
) -> EventResponseV1:
    now: Final = utc_now()
    current_event_id: Final = (
        select(_EVENTS.c.event_id)
        .where(
            _EVENTS.c.frontpage_spotlight_date.is_not(None),
            _EVENTS.c.frontpage_spotlight_date <= now,
        )
        .order_by(
            _EVENTS.c.frontpage_spotlight_date.desc(),
            _EVENTS.c.start_date.desc(),
            _EVENTS.c.event_id.desc(),
        )
        .limit(1)
        .scalar_subquery()
    )
    rows: Final = await _fetch_event_rows(session, _EVENT_TRANSLATIONS.c.event_id == current_event_id)
    return _event_response_v1_from_rows(rows, language_ranges, response)


@ROUTER.get(
    "/event/{year}/{sequence_number}",
    summary="Get event by year and sequence number",
    description="Retrieve a specific event based on the provided year and sequence number.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": EventResponseV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        status.HTTP_400_BAD_REQUEST: {"model": InvalidSequenceNumberResponseV1},
        status.HTTP_404_NOT_FOUND: {"model": EventNotFoundResponseV1},
        # FastAPI rejects a `year` or `sequence_number` that doesn’t match its type.
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": UnsupportedLanguageTagResponseV1 | RequestValidationErrorResponseV1,
        },
    },
    operation_id="get event by year and sequence number v1",
)
async def get_event_by_year_and_sequence_number(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
    year: int,
    sequence_number: int | Literal["latest"],
) -> EventResponseV1:
    if isinstance(sequence_number, int) and sequence_number <= 0:
        raise create_http_exception(
            status.HTTP_400_BAD_REQUEST,
            InvalidSequenceNumberResponseV1(),
        )

    rows: Final = await _fetch_event_rows(session, extract("year", _EVENT_TRANSLATIONS.c.start_date) == year)

    current_sequence_number = 0
    last_event_id: Optional[int] = None
    current_rows: Final[list[_EventRow]] = []
    for row in rows:
        if last_event_id is None or last_event_id != row.event_id:
            last_event_id = row.event_id
            if current_sequence_number == sequence_number:
                return _event_response_v1_from_rows(
                    current_rows,
                    language_ranges,
                    response,
                )
            current_sequence_number += 1
            current_rows.clear()

        current_rows.append(row)

    if sequence_number == current_sequence_number or sequence_number == "latest":
        return _event_response_v1_from_rows(
            current_rows,
            language_ranges,
            response,
        )

    raise create_http_exception(
        status.HTTP_404_NOT_FOUND,
        EventNotFoundResponseV1(),
    )


def _event_response_v1_from_rows(
    rows: Sequence[_EventRow],
    language_ranges: list[str],
    response: Response,
) -> EventResponseV1:
    if not rows:
        raise create_http_exception(
            status.HTTP_404_NOT_FOUND,
            EventNotFoundResponseV1(),
        )

    # All rows have the same data for the actual event (everything except
    # for things that have to be translated). Thus, we can just take the first
    # row and take all the basic data from that record.
    event: Final = rows[0].event
    translations_by_language_tag: Final = {row.language_tag: row.translation for row in rows}
    language_names_by_language_tag: Final = {row.language_tag: row.language_name for row in rows}

    selection: Final = select_content_language(language_ranges, translations_by_language_tag)
    translation: Final = translations_by_language_tag[selection.language_tag]
    response.headers["Content-Language"] = selection.language_tag

    return EventResponseV1(
        id=rows[0].event_id,
        language_details=language_details_v1_from_selection(selection, language_names_by_language_tag),
        title=translation.title,
        subtitle=translation.subtitle,
        presskit_url=translation.presskit_url,
        trailer_url=translation.trailer_url,
        trailer_poster_url=translation.trailer_poster_url,
        trailer_subtitles_url=translation.trailer_subtitles_url,
        description_headline=translation.description_headline,
        description=translation.description,
        start_date=event.start_date,
        end_date=event.end_date,
        discord_url=event.discord_url,
        twitch_url=event.twitch_url,
        youtube_channel_url=event.youtube_channel_url,
        call_for_papers_start=event.call_for_papers_start,
        call_for_papers_end=event.call_for_papers_end,
        speakers_visible_from=event.speakers_visible_from,
        sponsors_visible_from=event.sponsors_visible_from,
        media_partners_visible_from=event.media_partners_visible_from,
        team_members_visible_from=event.team_members_visible_from,
        schedule_visible_from=event.schedule_visible_from,
    )
