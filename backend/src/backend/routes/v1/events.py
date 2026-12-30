from typing import Annotated
from typing import Any
from typing import Final
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Response
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.content_language_selection import CONTENT_LANGUAGE_RESPONSE_HEADERS
from backend.content_language_selection import LANGUAGE_NEGOTIATION_RESPONSE_HEADERS
from backend.content_language_selection import get_requested_language_ranges
from backend.content_language_selection import language_details_v1_from_selection
from backend.content_language_selection import select_content_language
from backend.database import get_session
from backend.events import PublicEvent
from backend.files import fetch_file_url
from backend.files import fetch_images
from backend.events import require_current_event
from backend.events import require_numbered_event
from backend.models.responses import EventNotFoundResponseV1
from backend.models.responses import EventResponseV1
from backend.models.responses import InvalidSequenceNumberResponseV1
from backend.models.responses import MediaPartnersResponseV1
from backend.models.responses import RequestValidationErrorResponseV1
from backend.models.responses import SponsorsResponseV1
from backend.models.responses import UnsupportedLanguageTagResponseV1
from backend.supporters import fetch_public_media_partners
from backend.supporters import fetch_public_sponsors

ROUTER = APIRouter()

_CURRENT_EVENT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_404_NOT_FOUND: {"model": EventNotFoundResponseV1},
    status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": UnsupportedLanguageTagResponseV1},
}

_NUMBERED_EVENT_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status.HTTP_400_BAD_REQUEST: {"model": InvalidSequenceNumberResponseV1},
    status.HTTP_404_NOT_FOUND: {"model": EventNotFoundResponseV1},
    # FastAPI rejects a `year` or `sequence_number` that doesn’t match its type.
    status.HTTP_422_UNPROCESSABLE_CONTENT: {
        "model": UnsupportedLanguageTagResponseV1 | RequestValidationErrorResponseV1,
    },
}


@ROUTER.get(
    "/event",
    summary="Get the current event",
    description="Retrieve the public event that is currently featured on the front page.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": EventResponseV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        **_CURRENT_EVENT_ERROR_RESPONSES,
    },
    operation_id="get current event v1",
)
async def get_current_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
) -> EventResponseV1:
    return await _event_response_v1(session, await require_current_event(session), language_ranges, response)


@ROUTER.get(
    "/event/{year}/{sequence_number}",
    summary="Get event by year and sequence number",
    description=(
        "Retrieve a public event by its year and its number among the public events of that year. "
        + "Events that are not published yet are not found."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": EventResponseV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        **_NUMBERED_EVENT_ERROR_RESPONSES,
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
    event: Final = await require_numbered_event(session, year, sequence_number)
    return await _event_response_v1(session, event, language_ranges, response)


@ROUTER.get(
    "/event/sponsors",
    summary="Get the sponsors of the current event",
    description="Retrieve the sponsors of the event that is currently featured on the front page.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": SponsorsResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **_CURRENT_EVENT_ERROR_RESPONSES,
    },
    operation_id="get sponsors of current event v1",
)
async def get_sponsors_of_current_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
) -> SponsorsResponseV1:
    event: Final = await require_current_event(session)
    return SponsorsResponseV1(sponsors=await fetch_public_sponsors(session, event, language_ranges))


@ROUTER.get(
    "/event/{year}/{sequence_number}/sponsors",
    summary="Get the sponsors of an event",
    description="Retrieve the sponsors of the public event with this year and number.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": SponsorsResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **_NUMBERED_EVENT_ERROR_RESPONSES,
    },
    operation_id="get sponsors of event v1",
)
async def get_sponsors_of_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    year: int,
    sequence_number: int | Literal["latest"],
) -> SponsorsResponseV1:
    event: Final = await require_numbered_event(session, year, sequence_number)
    return SponsorsResponseV1(sponsors=await fetch_public_sponsors(session, event, language_ranges))


@ROUTER.get(
    "/event/media-partners",
    summary="Get the media partners of the current event",
    description="Retrieve the media partners of the event that is currently featured on the front page.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": MediaPartnersResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **_CURRENT_EVENT_ERROR_RESPONSES,
    },
    operation_id="get media partners of current event v1",
)
async def get_media_partners_of_current_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
) -> MediaPartnersResponseV1:
    event: Final = await require_current_event(session)
    return MediaPartnersResponseV1(media_partners=await fetch_public_media_partners(session, event, language_ranges))


@ROUTER.get(
    "/event/{year}/{sequence_number}/media-partners",
    summary="Get the media partners of an event",
    description="Retrieve the media partners of the public event with this year and number.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": MediaPartnersResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **_NUMBERED_EVENT_ERROR_RESPONSES,
    },
    operation_id="get media partners of event v1",
)
async def get_media_partners_of_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    year: int,
    sequence_number: int | Literal["latest"],
) -> MediaPartnersResponseV1:
    event: Final = await require_numbered_event(session, year, sequence_number)
    return MediaPartnersResponseV1(media_partners=await fetch_public_media_partners(session, event, language_ranges))


async def _event_response_v1(
    session: AsyncSession,
    event: PublicEvent,
    language_ranges: list[str],
    response: Response,
) -> EventResponseV1:
    selection: Final = select_content_language(language_ranges, event.translations)
    translation: Final = event.translations[selection.language_tag]
    fields: Final = event.fields
    response.headers["Content-Language"] = selection.language_tag

    return EventResponseV1(
        id=event.event_id,
        year=event.year,
        sequence_number=event.sequence_number,
        language_details=language_details_v1_from_selection(selection, event.language_names),
        title=translation.title,
        subtitle=translation.subtitle,
        presskit_url=await _file_url(session, translation.presskit_id),
        trailer_url=await _file_url(session, translation.trailer_id),
        trailer_poster=(
            (await fetch_images(session, [poster_id]))[poster_id]
            if (poster_id := translation.trailer_poster_id) is not None
            else None
        ),
        trailer_subtitles_url=await _file_url(session, translation.trailer_subtitles_id),
        description_headline=translation.description_headline,
        description=translation.description,
        start_date=fields.start_date,
        end_date=fields.end_date,
        discord_url=fields.discord_url,
        twitch_url=fields.twitch_url,
        youtube_channel_url=fields.youtube_channel_url,
        call_for_papers_start=fields.call_for_papers_start,
        call_for_papers_end=fields.call_for_papers_end,
    )


async def _file_url(session: AsyncSession, file_id: UUID | None) -> str | None:
    return None if file_id is None else await fetch_file_url(session, file_id)
