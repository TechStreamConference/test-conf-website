from typing import Annotated
from typing import Final

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Response
from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from backend.content_language_selection import CONTENT_LANGUAGE_RESPONSE_HEADERS
from backend.content_language_selection import get_requested_language_ranges
from backend.content_language_selection import language_details_v1_from_selection
from backend.content_language_selection import select_content_language
from backend.database import get_session
from backend.models.responses import ImprintPageContentNotFoundResponseV1
from backend.models.responses import ImprintResponseV1
from backend.models.responses import UnsupportedLanguageTagResponseV1
from backend.models.tables import STATIC_PAGE
from backend.models.tables import ContentLanguage
from backend.models.tables import StaticPageKind
from backend.utils import create_http_exception

ROUTER = APIRouter()

_STATIC_PAGE_TRANSLATIONS = STATIC_PAGE.child_views["translation"]


@ROUTER.get(
    "/imprint",
    summary="Get the markdown contents of the imprint page",
    description=(
        "Retrieve the markdown contents of the imprint page stored in the database. "
        + "The requested `language` is matched by its primary language subtag (`de-AT` delivers `de`). "
        + "If it is not available, English is returned instead, or, if that is not available either, "
        + "the lexicographically first available language."
    ),
    status_code=status.HTTP_200_OK,
    responses={
        status.HTTP_200_OK: {"model": ImprintResponseV1, "headers": CONTENT_LANGUAGE_RESPONSE_HEADERS},
        status.HTTP_404_NOT_FOUND: {"model": ImprintPageContentNotFoundResponseV1},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": UnsupportedLanguageTagResponseV1},
    },
    operation_id="get imprint v1",
)
async def get_imprint(
    language_ranges: Annotated[list[str], Depends(get_requested_language_ranges)],
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> ImprintResponseV1:
    statement: Final = (
        select(
            _STATIC_PAGE_TRANSLATIONS.c.language_tag,
            _STATIC_PAGE_TRANSLATIONS.c.content,
            col(ContentLanguage.name),
        )
        .join(
            ContentLanguage,
            col(ContentLanguage.tag) == _STATIC_PAGE_TRANSLATIONS.c.language_tag,
        )
        .where(_STATIC_PAGE_TRANSLATIONS.c.kind == StaticPageKind.IMPRINT)
        .order_by(_STATIC_PAGE_TRANSLATIONS.c.language_tag)
    )
    rows: Final = (await session.execute(statement)).all()
    contents_by_language_tag: Final[dict[str, str]] = {language_tag: content for language_tag, content, _ in rows}
    language_names: Final[dict[str, str]] = {language_tag: language_name for language_tag, _, language_name in rows}
    if not contents_by_language_tag:
        raise create_http_exception(
            status.HTTP_404_NOT_FOUND,
            ImprintPageContentNotFoundResponseV1(),
        )

    selection: Final = select_content_language(language_ranges, contents_by_language_tag)
    response.headers["Content-Language"] = selection.language_tag

    return ImprintResponseV1(
        content=contents_by_language_tag[selection.language_tag],
        language_details=language_details_v1_from_selection(selection, language_names),
    )
