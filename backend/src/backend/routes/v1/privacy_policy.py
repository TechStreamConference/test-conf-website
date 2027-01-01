from typing import Annotated
from typing import Final

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Response
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.content_language_selection import CONTENT_LANGUAGE_RESPONSE_HEADERS
from backend.content_language_selection import get_requested_language_ranges
from backend.database import get_session
from backend.models.responses import PrivacyPolicyNotFoundResponseV1
from backend.models.responses import PrivacyPolicyResponseV1
from backend.models.responses import UnsupportedLanguageTagResponseV1
from backend.models.tables import StaticPageKind
from backend.static_pages import fetch_static_page
from backend.utils import create_http_exception

ROUTER = APIRouter()


@ROUTER.get(
    "/privacy-policy",
    summary="Get the markdown contents of the privacy policy",
    description=(
        "Retrieve the markdown contents of the privacy policy stored in the database. "
        + "The requested `language` is matched by its primary language subtag (`de-AT` delivers `de`). "
        + "If it is not available, English is returned instead, or, if that is not available either, "
        + "the lexicographically first available language."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": PrivacyPolicyResponseV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        status.HTTP_404_NOT_FOUND: {"model": PrivacyPolicyNotFoundResponseV1},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": UnsupportedLanguageTagResponseV1},
    },
    operation_id="get privacy policy v1",
)
async def get_privacy_policy(
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> PrivacyPolicyResponseV1:
    page: Final = await fetch_static_page(session, StaticPageKind.PRIVACY_POLICY, language_ranges, response)
    if page is None:
        raise create_http_exception(
            status.HTTP_404_NOT_FOUND,
            PrivacyPolicyNotFoundResponseV1(),
        )
    return PrivacyPolicyResponseV1(content=page.content, language_details=page.language_details)
