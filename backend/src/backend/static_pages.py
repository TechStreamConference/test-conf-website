"""Reading static pages in the language of a request."""

from typing import Final
from typing import NamedTuple
from typing import final

from fastapi import Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from backend.content_language_selection import language_details_v1_from_selection
from backend.content_language_selection import select_content_language
from backend.models.responses import LanguageDetailsV1
from backend.models.tables import STATIC_PAGE
from backend.models.tables import ContentLanguage
from backend.models.tables import StaticPageKind

_STATIC_PAGE_TRANSLATIONS = STATIC_PAGE.child_views["translation"]


@final
class LocalizedStaticPage(NamedTuple):
    content: str  # Markdown.
    language_details: LanguageDetailsV1


async def fetch_static_page(
    session: AsyncSession,
    kind: StaticPageKind,
    language_ranges: list[str],
    response: Response,
) -> LocalizedStaticPage | None:
    """The static page in the best language for `language_ranges`, or `None` if it has no published content.

    @param response: Gets the header `Content-Language`.
    """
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
        .where(_STATIC_PAGE_TRANSLATIONS.c.kind == kind)
        .order_by(_STATIC_PAGE_TRANSLATIONS.c.language_tag)
    )
    rows: Final = (await session.execute(statement)).all()
    if not rows:
        return None
    contents: Final[dict[str, str]] = {language_tag: content for language_tag, content, _ in rows}
    language_names: Final[dict[str, str]] = {language_tag: name for language_tag, _, name in rows}

    selection: Final = select_content_language(language_ranges, contents)
    response.headers["Content-Language"] = selection.language_tag
    return LocalizedStaticPage(
        content=contents[selection.language_tag],
        language_details=language_details_v1_from_selection(selection, language_names),
    )
