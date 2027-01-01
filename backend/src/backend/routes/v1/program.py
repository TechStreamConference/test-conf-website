from typing import Annotated
from typing import Final
from typing import Literal

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Response
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.content_language_selection import CONTENT_LANGUAGE_RESPONSE_HEADERS
from backend.content_language_selection import LANGUAGE_NEGOTIATION_RESPONSE_HEADERS
from backend.content_language_selection import get_requested_language_ranges
from backend.database import get_session
from backend.events import CURRENT_EVENT_ERROR_RESPONSES
from backend.events import NUMBERED_EVENT_ERROR_RESPONSES
from backend.events import require_current_event
from backend.events import require_numbered_event
from backend.models.responses import RequestValidationErrorResponseV1
from backend.models.responses import ScheduledTalkV1
from backend.models.responses import ScheduleResponseV1
from backend.models.responses import TalkNotFoundResponseV1
from backend.models.responses import UnsupportedLanguageTagResponseV1
from backend.program import fetch_public_program
from backend.program import fetch_public_talk
from backend.utils import IdInPath
from backend.utils import create_http_exception

ROUTER = APIRouter()

_RECORDING_DESCRIPTION = (
    "The link to the recording of a public talk is public as soon as it is entered, even before the talk starts."
)


@ROUTER.get(
    "/event/schedule",
    summary="Get the schedule of the current event",
    description=(
        "Retrieve the talks, panels and pause blocks of the event that is currently featured on the front page. "
        + "Talks that are not public yet are left out. "
        + _RECORDING_DESCRIPTION
    ),
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": ScheduleResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **CURRENT_EVENT_ERROR_RESPONSES,
    },
    operation_id="get schedule of current event v1",
)
async def get_schedule_of_current_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
) -> ScheduleResponseV1:
    event: Final = await require_current_event(session)
    return ScheduleResponseV1(entries=await fetch_public_program(session, event, language_ranges))


@ROUTER.get(
    "/event/{year}/{sequence_number}/schedule",
    summary="Get the schedule of an event",
    description=(
        "Retrieve the talks, panels and pause blocks of the public event with this year and number. "
        + "Talks that are not public yet are left out. "
        + _RECORDING_DESCRIPTION
    ),
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": ScheduleResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **NUMBERED_EVENT_ERROR_RESPONSES,
    },
    operation_id="get schedule of event v1",
)
async def get_schedule_of_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    year: int,
    sequence_number: int | Literal["latest"],
) -> ScheduleResponseV1:
    event: Final = await require_numbered_event(session, year, sequence_number)
    return ScheduleResponseV1(entries=await fetch_public_program(session, event, language_ranges))


@ROUTER.get(
    "/talks/{talk_id}",
    summary="Get a talk",
    description=(
        "Retrieve a talk or a panel with its time. A talk that is not public is not found. " + _RECORDING_DESCRIPTION
    ),
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": ScheduledTalkV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        status.HTTP_404_NOT_FOUND: {"model": TalkNotFoundResponseV1},
        # FastAPI rejects a `talk_id` that is not a valid ID.
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": UnsupportedLanguageTagResponseV1 | RequestValidationErrorResponseV1,
        },
    },
    operation_id="get talk v1",
)
async def get_talk(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
    talk_id: IdInPath,
) -> ScheduledTalkV1:
    talk: Final = await fetch_public_talk(session, talk_id, language_ranges)
    if talk is None:
        raise create_http_exception(status.HTTP_404_NOT_FOUND, TalkNotFoundResponseV1())
    response.headers["Content-Language"] = talk.talk.language_details.language_tag
    return talk
