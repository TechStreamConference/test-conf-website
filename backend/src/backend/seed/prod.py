from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import GLOBAL_VALUE
from backend.models.tables import STATIC_PAGE
from backend.models.tables import GlobalKey
from backend.models.tables import GlobalValueFields
from backend.models.tables import GlobalValueTranslationFields
from backend.models.tables import StaticPageFields
from backend.models.tables import StaticPageKind
from backend.models.tables import StaticPageTranslationFields
from backend.seed.content import seed_translated_content


async def seed_prod(session: AsyncSession) -> None:
    await seed_translated_content(
        session,
        GLOBAL_VALUE,
        GlobalKey.FOOTER_TEXT,
        fields=GlobalValueFields(),
        translations={
            "de": GlobalValueTranslationFields(value="Fußzeile"),
            "en": GlobalValueTranslationFields(value="Footer"),
        },
    )
    await seed_translated_content(
        session,
        STATIC_PAGE,
        StaticPageKind.IMPRINT,
        fields=StaticPageFields(),
        translations={
            "de": StaticPageTranslationFields(content="Impressum"),
            "en": StaticPageTranslationFields(content="Imprint"),
        },
    )

    await session.commit()
