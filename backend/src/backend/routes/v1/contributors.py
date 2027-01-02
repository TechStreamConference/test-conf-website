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
from backend.contributors import fetch_public_contributor
from backend.contributors import fetch_public_contributors
from backend.database import get_session
from backend.events import CURRENT_EVENT_ERROR_RESPONSES
from backend.events import NUMBERED_EVENT_ERROR_RESPONSES
from backend.events import require_current_event
from backend.events import require_numbered_event
from backend.models.responses import ContributorV1
from backend.models.responses import RequestValidationErrorResponseV1
from backend.models.responses import SpeakerNotFoundResponseV1
from backend.models.responses import SpeakersResponseV1
from backend.models.responses import TeamMemberNotFoundResponseV1
from backend.models.responses import TeamMembersResponseV1
from backend.models.responses import UnsupportedLanguageTagResponseV1
from backend.models.tables import ContributorKind
from backend.utils import IdInPath
from backend.utils import create_http_exception

ROUTER = APIRouter()


@ROUTER.get(
    "/event/speakers",
    summary="Get the speakers of the current event",
    description="Retrieve the public speakers of the event that is currently featured on the front page.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": SpeakersResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **CURRENT_EVENT_ERROR_RESPONSES,
    },
    operation_id="get speakers of current event v1",
)
async def get_speakers_of_current_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
) -> SpeakersResponseV1:
    event: Final = await require_current_event(session)
    return SpeakersResponseV1(
        speakers=await fetch_public_contributors(session, event, ContributorKind.SPEAKER, language_ranges),
    )


@ROUTER.get(
    "/event/{year}/{sequence_number}/speakers",
    summary="Get the speakers of an event",
    description="Retrieve the public speakers of the public event with this year and number.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": SpeakersResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **NUMBERED_EVENT_ERROR_RESPONSES,
    },
    operation_id="get speakers of event v1",
)
async def get_speakers_of_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    year: int,
    sequence_number: int | Literal["latest"],
) -> SpeakersResponseV1:
    event: Final = await require_numbered_event(session, year, sequence_number)
    return SpeakersResponseV1(
        speakers=await fetch_public_contributors(session, event, ContributorKind.SPEAKER, language_ranges),
    )


@ROUTER.get(
    "/speakers/{contributor_id}",
    summary="Get a speaker",
    description="Retrieve the profile of a speaker for one event. A speaker who is not public is not found.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": ContributorV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        status.HTTP_404_NOT_FOUND: {"model": SpeakerNotFoundResponseV1},
        # FastAPI rejects a `contributor_id` that is not a valid ID.
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": UnsupportedLanguageTagResponseV1 | RequestValidationErrorResponseV1,
        },
    },
    operation_id="get speaker v1",
)
async def get_speaker(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
    contributor_id: IdInPath,
) -> ContributorV1:
    speaker: Final = await fetch_public_contributor(
        session,
        contributor_id,
        ContributorKind.SPEAKER,
        language_ranges,
    )
    if speaker is None:
        raise create_http_exception(status.HTTP_404_NOT_FOUND, SpeakerNotFoundResponseV1())
    response.headers["Content-Language"] = speaker.language_details.language_tag
    return speaker


@ROUTER.get(
    "/event/team-members",
    summary="Get the team members of the current event",
    description="Retrieve the public team members of the event that is currently featured on the front page.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": TeamMembersResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **CURRENT_EVENT_ERROR_RESPONSES,
    },
    operation_id="get team members of current event v1",
)
async def get_team_members_of_current_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
) -> TeamMembersResponseV1:
    event: Final = await require_current_event(session)
    return TeamMembersResponseV1(
        team_members=await fetch_public_contributors(session, event, ContributorKind.TEAM_MEMBER, language_ranges),
    )


@ROUTER.get(
    "/event/{year}/{sequence_number}/team-members",
    summary="Get the team members of an event",
    description="Retrieve the public team members of the public event with this year and number.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": TeamMembersResponseV1, "headers": LANGUAGE_NEGOTIATION_RESPONSE_HEADERS},
        **NUMBERED_EVENT_ERROR_RESPONSES,
    },
    operation_id="get team members of event v1",
)
async def get_team_members_of_event(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    year: int,
    sequence_number: int | Literal["latest"],
) -> TeamMembersResponseV1:
    event: Final = await require_numbered_event(session, year, sequence_number)
    return TeamMembersResponseV1(
        team_members=await fetch_public_contributors(session, event, ContributorKind.TEAM_MEMBER, language_ranges),
    )


@ROUTER.get(
    "/team-members/{contributor_id}",
    summary="Get a team member",
    description="Retrieve the profile of a team member for one event. A team member who is not public is not found.",
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": ContributorV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        status.HTTP_404_NOT_FOUND: {"model": TeamMemberNotFoundResponseV1},
        # FastAPI rejects a `contributor_id` that is not a valid ID.
        status.HTTP_422_UNPROCESSABLE_CONTENT: {
            "model": UnsupportedLanguageTagResponseV1 | RequestValidationErrorResponseV1,
        },
    },
    operation_id="get team member v1",
)
async def get_team_member(
    session: Annotated[AsyncSession, Depends(get_session)],
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
    contributor_id: IdInPath,
) -> ContributorV1:
    team_member: Final = await fetch_public_contributor(
        session,
        contributor_id,
        ContributorKind.TEAM_MEMBER,
        language_ranges,
    )
    if team_member is None:
        raise create_http_exception(status.HTTP_404_NOT_FOUND, TeamMemberNotFoundResponseV1())
    response.headers["Content-Language"] = team_member.language_details.language_tag
    return team_member
