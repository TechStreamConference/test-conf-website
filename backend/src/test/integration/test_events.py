from collections.abc import AsyncGenerator
from collections.abc import Callable
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine

from backend.config import SETTINGS
from backend.models.responses import ContentLanguageV1
from backend.models.responses import EventNotFoundResponseV1
from backend.models.responses import EventResponseV1
from backend.models.responses import GlobalsResponseV1
from backend.models.responses import InvalidSequenceNumberResponseV1
from backend.models.tables import EVENT
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.versioned_entities import ALLOW_REVISION_CHANGES_SETTING
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import event_fields
from .content import event_translation
from .content import insert_revision

pytestmark: Final = [
    pytest.mark.integration,
    pytest.mark.usefixtures("migrate_and_seed_database"),
]

_GERMAN = ContentLanguageV1(language_tag="de", name="Deutsch")
_ENGLISH = ContentLanguageV1(language_tag="en", name="English")
_SPANISH = ContentLanguageV1(language_tag="es", name="español")


@pytest_asyncio.fixture
async def session() -> AsyncGenerator[AsyncSession]:
    """A session for the database of the running backend. Revisions and events that a test adds are deleted again."""
    engine: Final = create_async_engine(
        SETTINGS.database_url,
        pool_pre_ping=True,
    )
    session_factory: Final = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    revisions: Final = EVENT.revision_table
    translations: Final = EVENT.child_tables["translation"]
    identities: Final = EVENT.identity_table
    assert identities is not None
    try:
        async with session_factory() as session:
            latest_revision_rows: Final = await session.execute(
                sa.select(revisions.c.event_id, sa.func.max(revisions.c.revision)).group_by(revisions.c.event_id),
            )
            latest_revisions: Final[dict[int, int]] = dict(latest_revision_rows.tuples().all())
            try:
                yield session
            finally:
                await session.rollback()
                _ = await session.execute(sa.select(sa.func.set_config(ALLOW_REVISION_CHANGES_SETTING, "on", True)))
                for table in [translations, revisions]:
                    for event_id, revision in latest_revisions.items():
                        _ = await session.execute(
                            table.delete().where(table.c.event_id == event_id, table.c.revision > revision),
                        )
                    _ = await session.execute(table.delete().where(table.c.event_id.not_in(latest_revisions)))
                _ = await session.execute(identities.delete().where(identities.c.id.not_in(latest_revisions)))
                await session.commit()
    finally:
        await engine.dispose()


async def _spotlight(session: AsyncSession, spotlight_dates: Callable[[int], datetime | None]) -> list[int]:
    """Gives every event the spotlight date that `spotlight_dates` returns for its position. Returns the event IDs."""
    events: Final = EVENT.default_view
    event_rows: Final = (
        (await session.execute(sa.select(events).order_by(events.c.start_date, events.c.event_id))).mappings().all()
    )
    translations: Final = EVENT.child_views["translation"]
    for index, event in enumerate(event_rows):
        translation_rows = await session.execute(
            sa.select(translations).where(translations.c.event_id == event["event_id"]),
        )
        fields = EventFields.model_validate(dict(event))
        _ = await add_revision(
            session,
            EVENT,
            event["event_id"],
            state=RevisionState.PUBLISHED,
            action=RevisionAction.EDITED,
            created_by=None,
            content=RevisionContent(
                fields=fields.model_copy(update={"frontpage_spotlight_date": spotlight_dates(index)}),
                children={
                    "translation": [
                        ChildRow(
                            key={"language_tag": row["language_tag"]},
                            fields=EventTranslationFields.model_validate(dict(row)),
                        )
                        for row in translation_rows.mappings()
                    ],
                },
            ),
        )
    await session.commit()
    return [event["event_id"] for event in event_rows]


_SAME_DAY_EVENTS_YEAR = 2099


@pytest.mark.asyncio
async def test_current_event_route_returns_most_recently_spotlighted_event(session: AsyncSession) -> None:
    now: Final = datetime.now(UTC)
    spotlight_dates: Final = {
        0: now - timedelta(days=2),
        1: now - timedelta(days=1),
        2: now + timedelta(days=1),
    }
    event_ids: Final = await _spotlight(session, spotlight_dates.get)
    assert len(event_ids) >= 3

    response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event",
        params={"language": "en"},
    ).raise_for_status()
    current_event: Final = EventResponseV1.model_validate(response.json())

    assert current_event.id == event_ids[1]
    assert current_event.language_details.language_tag == "en"
    assert current_event.language_details.is_language_fallback is False


@pytest.mark.asyncio
async def test_current_event_route_returns_not_found_when_no_event_is_applicable(session: AsyncSession) -> None:
    future: Final = datetime.now(UTC) + timedelta(days=1)
    _ = await _spotlight(session, lambda index: None if index % 2 == 0 else future)

    response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event",
        params={"language": "de"},
    )

    assert response.status_code == 404
    assert EventNotFoundResponseV1.model_validate(response.json()) == EventNotFoundResponseV1()


@pytest.mark.asyncio
async def test_event_route_returns_numbered_and_latest_events() -> None:
    first_response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event/2024/1",
        params={"language": "es"},
    ).raise_for_status()
    second_response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event/2024/2",
        params={"language": "es"},
    ).raise_for_status()
    latest_response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event/2024/latest",
        params={"language": "es"},
    ).raise_for_status()

    first: Final = EventResponseV1.model_validate(first_response.json())
    second: Final = EventResponseV1.model_validate(second_response.json())
    latest: Final = EventResponseV1.model_validate(latest_response.json())

    assert first.id != second.id
    assert first.start_date.year == 2024
    assert first.language_details.available_languages == [_GERMAN, _ENGLISH]
    assert first.language_details.language_tag == "en"
    # We asked for Spanish, but only German and English are available.
    assert first.language_details.is_language_fallback is True

    assert second.language_details.available_languages == [_GERMAN, _ENGLISH, _SPANISH]
    assert second.language_details.language_tag == "es"
    assert second.language_details.is_language_fallback is False
    assert latest == second
    assert second_response.headers["Content-Language"] == "es"


@pytest.mark.asyncio
async def test_event_route_negotiates_the_language_from_accept_language() -> None:
    response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event/2024/2",
        headers={"Accept-Language": "fr, es;q=0.8, en;q=0.5"},
    ).raise_for_status()
    event: Final = EventResponseV1.model_validate(response.json())

    assert event.language_details.language_tag == "es"
    assert event.language_details.is_language_fallback is True
    assert response.headers["Content-Language"] == "es"
    assert "Accept-Language" in response.headers["Vary"]


@pytest.mark.asyncio
async def test_event_route_keeps_events_starting_on_the_same_day_apart(session: AsyncSession) -> None:
    event_ids: Final = [await add_identity(session, EVENT) for _ in range(2)]
    for event_id in event_ids:
        await insert_revision(
            session,
            EVENT,
            event_id,
            event_fields(date(_SAME_DAY_EVENTS_YEAR, 5, 1)),
            {tag: event_translation(f"Event {event_id}") for tag in ["de", "en"]},
        )
    await session.commit()

    responses: Final = [
        httpx.get(
            f"{SETTINGS.backend_root_uri}/v1/event/{_SAME_DAY_EVENTS_YEAR}/{sequence_number}",
            params={"language": "en"},
        )
        for sequence_number in [1, 2, 3]
    ]

    numbered_events: Final = [
        EventResponseV1.model_validate(response.raise_for_status().json()) for response in responses[:2]
    ]
    assert [event.id for event in numbered_events] == event_ids
    for event in numbered_events:
        assert event.language_details.available_languages == [_GERMAN, _ENGLISH]
    assert responses[2].status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("publish_date", [None, datetime.now(UTC) + timedelta(days=1)], ids=["no date", "future date"])
@pytest.mark.parametrize("hidden_month", [5, 7], ids=["before the public event", "after the public event"])
async def test_unpublished_events_are_hidden_everywhere(
    session: AsyncSession,
    publish_date: datetime | None,
    hidden_month: int,
) -> None:
    hidden_id: Final = await add_identity(session, EVENT)
    public_id: Final = await add_identity(session, EVENT)
    for event_id, month, date_, spotlight_age in [
        (hidden_id, hidden_month, publish_date, timedelta(hours=1)),
        (public_id, 6, datetime.now(UTC), timedelta(hours=2)),
    ]:
        await insert_revision(
            session,
            EVENT,
            event_id,
            event_fields(date(_SAME_DAY_EVENTS_YEAR, month, 1), publish_date=date_).model_copy(
                # The hidden event would win if the spotlight date were enough.
                update={"frontpage_spotlight_date": datetime.now(UTC) - spotlight_age},
            ),
            {tag: event_translation(f"Event {event_id} ({tag})") for tag in ["de", "en"]},
        )
    await session.commit()

    current: Final = httpx.get(f"{SETTINGS.backend_root_uri}/v1/event").raise_for_status()
    first: Final = httpx.get(f"{SETTINGS.backend_root_uri}/v1/event/{_SAME_DAY_EVENTS_YEAR}/1").raise_for_status()
    second: Final = httpx.get(f"{SETTINGS.backend_root_uri}/v1/event/{_SAME_DAY_EVENTS_YEAR}/2")
    latest: Final = httpx.get(f"{SETTINGS.backend_root_uri}/v1/event/{_SAME_DAY_EVENTS_YEAR}/latest").raise_for_status()
    globals_: Final = GlobalsResponseV1.model_validate(
        httpx.get(f"{SETTINGS.backend_root_uri}/v1/globals", params={"language": "de"}).raise_for_status().json(),
    )

    assert EventResponseV1.model_validate(current.json()).id == public_id
    # A hidden event doesn't count for the numbers of the public ones.
    assert EventResponseV1.model_validate(first.json()).id == public_id
    assert second.status_code == 404
    assert EventResponseV1.model_validate(latest.json()).id == public_id
    assert hidden_id not in {event.id for event in globals_.events}
    assert globals_.events[-1].id == public_id
    assert globals_.events[-1].title == f"Event {public_id} (de)"
    assert (globals_.events[-1].year, globals_.events[-1].sequence_number) == (_SAME_DAY_EVENTS_YEAR, 1)


@pytest.mark.asyncio
async def test_event_route_falls_back_to_english() -> None:
    response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event/2023/1",
        params={"language": "fr"},
    ).raise_for_status()
    event: Final = EventResponseV1.model_validate(response.json())

    assert event.language_details.available_languages == [_GERMAN, _ENGLISH]
    assert event.language_details.language_tag == "en"
    assert event.language_details.is_language_fallback is True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sequence_number",
    [
        pytest.param(0, id="zero"),
        pytest.param(-1, id="negative"),
    ],
)
async def test_event_route_rejects_invalid_sequence_numbers(sequence_number: int) -> None:
    response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event/2024/{sequence_number}",
        params={"language": "de"},
    )

    assert response.status_code == 400
    assert InvalidSequenceNumberResponseV1.model_validate(response.json()) == InvalidSequenceNumberResponseV1()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("year", "sequence_number"),
    [
        pytest.param(2025, 1, id="year without events"),
        pytest.param(2024, 3, id="nonexistent sequence number"),
    ],
)
async def test_event_route_returns_not_found_for_missing_events(year: int, sequence_number: int) -> None:
    response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/event/{year}/{sequence_number}",
        params={"language": "de"},
    )

    assert response.status_code == 404
    assert EventNotFoundResponseV1.model_validate(response.json()) == EventNotFoundResponseV1()
