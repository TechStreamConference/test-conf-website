"""Tests what the seeder of the development data writes into a real PostgreSQL database."""

from collections import Counter
from collections.abc import Mapping
from typing import Final

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.content_languages import SUPPORTED_DISPLAY_LANGUAGES
from backend.models.responses import EventResponseV1
from backend.models.responses import GlobalsResponseV1
from backend.models.responses import ScheduledTalkV1
from backend.models.responses import ScheduleResponseV1
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import GLOBAL_VALUE
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SOCIAL_LINK_TYPE
from backend.models.tables import SPONSOR
from backend.models.tables import STATIC_PAGE
from backend.models.tables import TAG
from backend.models.tables import TALK
from backend.models.tables import GlobalKey
from backend.models.tables import StaticPageKind
from backend.old_website.data import OldWebsiteData
from backend.seed.dev import OLD_WEBSITE_DIRECTORY
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionState

pytestmark = pytest.mark.integration


async def _languages(db: AsyncSession, entity: VersionedEntity) -> Mapping[object, set[str]]:
    """The languages of the translations by the identity of the entity."""
    translations: Final = entity.child_views["translation"]
    identity: Final = translations.c[entity.identity_column.name]
    languages: Final[dict[object, set[str]]] = {}
    for key, language_tag in await db.execute(sa.select(identity, translations.c.language_tag)):
        languages.setdefault(key, set()).add(language_tag)
    return languages


@pytest.mark.asyncio
async def test_seeder_provides_every_static_page_and_global_value(db: AsyncSession) -> None:
    pages: Final = await _languages(db, STATIC_PAGE)
    global_values: Final = await _languages(db, GLOBAL_VALUE)

    assert pages.keys() == set(StaticPageKind)
    assert global_values.keys() == set(GlobalKey)
    assert all(tags >= SUPPORTED_DISPLAY_LANGUAGES for tags in [*pages.values(), *global_values.values()])


@pytest.mark.asyncio
async def test_seeder_provides_types_of_links(db: AsyncSession) -> None:
    names: Final = set(await db.scalars(sa.select(SOCIAL_LINK_TYPE.default_view.c.name)))

    assert {"Website", "GitHub", "YouTube"} <= names


@pytest.mark.asyncio
async def test_seeder_combines_events_of_the_old_website_and_made_up_ones(api: httpx.AsyncClient) -> None:
    old_dates: Final = {event.fields.start_date for event in OldWebsiteData.read(OLD_WEBSITE_DIRECTORY).events}

    events: Final = GlobalsResponseV1.model_validate_json((await api.get("globals")).content).events
    dates: Final = {event.start_date for event in events}
    events_per_year: Final = Counter(date.year for date in dates)

    assert old_dates < dates
    # A year with an old and a made-up event, and a year with only an old event.
    assert (events_per_year[2024], events_per_year[2025]) == (2, 1)


@pytest.mark.asyncio
async def test_seeded_event_of_the_old_website_has_its_program(api: httpx.AsyncClient) -> None:
    event: Final = EventResponseV1.model_validate_json((await api.get("event/2025/1")).content)
    entries: Final = ScheduleResponseV1.model_validate_json((await api.get("event/2025/1/schedule")).content).entries

    assert [language.language_tag for language in event.language_details.available_languages] == ["de"]
    assert any(isinstance(entry, ScheduledTalkV1) for entry in entries)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entity", [SPONSOR, MEDIA_PARTNER, EVENT_CONTRIBUTOR, TALK, TAG], ids=lambda entity: entity.name
)
async def test_seeder_provides_german_only_and_multilingual_content(db: AsyncSession, entity: VersionedEntity) -> None:
    languages: Final = {frozenset(tags) for tags in (await _languages(db, entity)).values()}

    assert {frozenset({"de"}), frozenset({"de", "en"}), frozenset({"de", "en", "es"})} <= languages


@pytest.mark.asyncio
@pytest.mark.parametrize("entity", [EVENT_CONTRIBUTOR, TALK], ids=lambda entity: entity.name)
async def test_seeder_provides_content_that_waits_for_approval(db: AsyncSession, entity: VersionedEntity) -> None:
    pending: Final = await db.scalar(
        sa
        .select(sa.func.count())
        .select_from(entity.revision_table)
        .where(entity.revision_table.c.state == RevisionState.PENDING),
    )

    assert pending
