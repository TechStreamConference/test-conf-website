from collections.abc import AsyncGenerator
from datetime import date
from typing import Final

import pytest
import pytest_asyncio
from fastapi import HTTPException
from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine

from backend.models.responses import ContentLanguageV1
from backend.models.tables import EVENT
from backend.models.tables import GLOBAL_VALUE
from backend.models.tables import STATIC_PAGE
from backend.models.tables import GlobalKey
from backend.models.tables import GlobalValueFields
from backend.models.tables import GlobalValueTranslationFields
from backend.models.tables import StaticPageFields
from backend.models.tables import StaticPageKind
from backend.models.tables import StaticPageTranslationFields
from backend.revisions import add_revision
from backend.routes.v1.events import get_event_by_year_and_sequence_number
from backend.routes.v1.globals import get_globals
from backend.routes.v1.imprint import get_imprint
from backend.seed.content import add_event_identity
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import event_fields
from .content import event_translation
from .content import insert_revision

pytestmark: Final = pytest.mark.integration

_GERMAN = ContentLanguageV1(language_tag="de", name="Deutsch")
_ENGLISH = ContentLanguageV1(language_tag="en", name="English")
_SPANISH = ContentLanguageV1(language_tag="es", name="español")
_JAPANESE = ContentLanguageV1(language_tag="ja", name="日本語")

# No seeded event starts in this year.
_EVENT_YEAR = 2098


@pytest_asyncio.fixture
async def session(migrate_and_seed_database: str) -> AsyncGenerator[AsyncSession]:
    # Every test runs in a transaction that is rolled back, so that the seeded data stays untouched.
    engine: Final = create_async_engine(migrate_and_seed_database, pool_pre_ping=True)
    try:
        async with async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)() as session:
            try:
                yield session
            finally:
                await session.rollback()
    finally:
        await engine.dispose()


async def _replace_imprint(session: AsyncSession, language_tags: list[str]) -> None:
    await insert_revision(
        session,
        STATIC_PAGE,
        StaticPageKind.IMPRINT,
        StaticPageFields(),
        {tag: StaticPageTranslationFields(content=f"Imprint ({tag})") for tag in language_tags},
    )


async def _replace_footer_text(session: AsyncSession, language_tags: list[str]) -> None:
    await insert_revision(
        session,
        GLOBAL_VALUE,
        GlobalKey.FOOTER_TEXT,
        GlobalValueFields(),
        {tag: GlobalValueTranslationFields(value=f"Footer ({tag})") for tag in language_tags},
    )


async def _add_event(session: AsyncSession, language_tags: list[str]) -> None:
    await insert_revision(
        session,
        EVENT,
        await add_event_identity(session),
        event_fields(date(_EVENT_YEAR, 5, 1)),
        {tag: event_translation(f"Title ({tag})") for tag in language_tags},
    )


async def _remove(session: AsyncSession, entity: VersionedEntity, identity: object) -> None:
    _ = await add_revision(
        session,
        entity,
        identity,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )


@pytest.mark.asyncio
async def test_removed_imprint_is_not_found(session: AsyncSession) -> None:
    # Content that lacks a supported display language can still be removed.
    await _replace_imprint(session, ["de"])
    await _remove(session, STATIC_PAGE, StaticPageKind.IMPRINT)

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_imprint(["de"], Response(), session)

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_imprint_with_one_page_delivers_it(session: AsyncSession) -> None:
    await _replace_imprint(session, ["de"])

    imprint: Final = await get_imprint(["en-GB"], Response(), session)

    assert imprint.language_details.available_languages == [_GERMAN]
    assert imprint.language_details.language_tag == "de"
    assert imprint.language_details.is_language_fallback is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language_ranges", "expected_language", "expected_fallback"),
    [
        pytest.param(["JA-jp"], "ja", False, id="regional request"),
        pytest.param(["de-AT"], "de", False, id="seeded language"),
        pytest.param(["fr"], "en", True, id="unavailable language"),
        pytest.param([], "en", False, id="no preference"),
    ],
)
async def test_imprint_with_several_pages_selects_by_lookup(
    session: AsyncSession,
    language_ranges: list[str],
    expected_language: str,
    expected_fallback: bool,
) -> None:
    await _replace_imprint(session, ["ja", "en", "de"])

    response: Final = Response()
    imprint: Final = await get_imprint(language_ranges, response, session)

    assert response.headers["Content-Language"] == expected_language
    assert imprint.language_details.available_languages == [_GERMAN, _ENGLISH, _JAPANESE]
    assert imprint.language_details.language_tag == expected_language
    assert imprint.language_details.is_language_fallback is expected_fallback


@pytest.mark.asyncio
async def test_event_without_translations_is_not_found(session: AsyncSession) -> None:
    await _add_event(session, [])

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_event_by_year_and_sequence_number(
            session,
            ["de"],
            Response(),
            _EVENT_YEAR,
            1,
        )

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
async def test_event_with_one_translation_delivers_it(session: AsyncSession) -> None:
    await _add_event(session, ["ja"])

    event: Final = await get_event_by_year_and_sequence_number(
        session,
        ["de"],
        Response(),
        _EVENT_YEAR,
        1,
    )

    assert event.title == "Title (ja)"
    assert event.language_details.available_languages == [_JAPANESE]
    assert event.language_details.language_tag == "ja"
    assert event.language_details.is_language_fallback is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language_ranges", "expected_language", "expected_fallback"),
    [
        pytest.param(["es-419"], "es", False, id="regional request"),
        pytest.param(["fr"], "de", True, id="first language without English"),
        pytest.param([], "de", False, id="no preference"),
    ],
)
async def test_event_with_several_translations_selects_by_lookup(
    session: AsyncSession,
    language_ranges: list[str],
    expected_language: str,
    expected_fallback: bool,
) -> None:
    await _add_event(session, ["ja", "es", "de"])

    response: Final = Response()
    event: Final = await get_event_by_year_and_sequence_number(
        session,
        language_ranges,
        response,
        _EVENT_YEAR,
        1,
    )

    assert response.headers["Content-Language"] == expected_language
    assert event.title == f"Title ({expected_language})"
    assert event.language_details.available_languages == [_GERMAN, _SPANISH, _JAPANESE]
    assert event.language_details.language_tag == expected_language
    assert event.language_details.is_language_fallback is expected_fallback


@pytest.mark.asyncio
async def test_removed_globals_are_not_found(session: AsyncSession) -> None:
    await _remove(session, GLOBAL_VALUE, GlobalKey.FOOTER_TEXT)

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_globals(["de"], Response(), session)

    assert exc_info.value.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("language_ranges", "expected_language", "expected_fallback"),
    [
        pytest.param(["JA-jp"], "ja", False, id="regional request"),
        pytest.param(["de-AT"], "de", False, id="seeded language"),
        pytest.param(["fr"], "en", True, id="unavailable language"),
        pytest.param([], "en", False, id="no preference"),
    ],
)
async def test_globals_with_several_translations_select_by_lookup(
    session: AsyncSession,
    language_ranges: list[str],
    expected_language: str,
    expected_fallback: bool,
) -> None:
    await _replace_footer_text(session, ["ja", "en", "de"])

    response: Final = Response()
    globals_: Final = await get_globals(language_ranges, response, session)

    assert response.headers["Content-Language"] == expected_language
    assert globals_.language_details.available_languages == [_GERMAN, _ENGLISH, _JAPANESE]
    assert globals_.language_details.language_tag == expected_language
    assert globals_.language_details.is_language_fallback is expected_fallback
