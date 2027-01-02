from collections.abc import Callable
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final

import httpx
import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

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


async def _spotlight(db: AsyncSession, spotlight_dates: Callable[[int], datetime | None]) -> list[int]:
    """Gives every event the spotlight date that `spotlight_dates` returns for its position. Returns the event IDs."""
    events: Final = EVENT.default_view
    event_rows: Final = (
        (await db.execute(sa.select(events).order_by(events.c.start_date, events.c.event_id))).mappings().all()
    )
    translations: Final = EVENT.child_views["translation"]
    for index, event in enumerate(event_rows):
        translation_rows = await db.execute(
            sa.select(translations).where(translations.c.event_id == event["event_id"]),
        )
        fields = EventFields.model_validate(dict(event))
        _ = await add_revision(
            db,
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
            # The events of the old website exist only in German.
            allowed_gaps={"translation": frozenset({("en",)})},
        )
    await db.commit()
    return [event["event_id"] for event in event_rows]


_YEAR_WITHOUT_SEEDED_EVENTS = 2099
_PUBLISHED = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.mark.asyncio
async def test_current_event_route_returns_most_recently_spotlighted_event(
    api: httpx.AsyncClient,
    db: AsyncSession,
) -> None:
    now: Final = datetime.now(UTC)
    spotlight_dates: Final = {
        0: now - timedelta(days=2),
        1: now - timedelta(days=1),
        2: now + timedelta(days=1),
    }
    event_ids: Final = await _spotlight(db, spotlight_dates.get)
    assert len(event_ids) >= 3

    response: Final = (await api.get("event", params={"language": "en"})).raise_for_status()
    current_event: Final = EventResponseV1.model_validate(response.json())

    assert current_event.id == event_ids[1]
    assert current_event.language_details.language_tag == "en"
    assert current_event.language_details.is_language_fallback is False


@pytest.mark.asyncio
async def test_current_event_route_returns_not_found_when_no_event_is_applicable(
    api: httpx.AsyncClient,
    db: AsyncSession,
) -> None:
    future: Final = datetime.now(UTC) + timedelta(days=1)
    _ = await _spotlight(db, lambda index: None if index % 2 == 0 else future)

    response: Final = await api.get("event", params={"language": "de"})

    assert response.status_code == 404
    assert EventNotFoundResponseV1.model_validate(response.json()) == EventNotFoundResponseV1()


@pytest.mark.asyncio
async def test_event_route_returns_numbered_and_latest_events(api: httpx.AsyncClient) -> None:
    first_response: Final = (await api.get("event/2024/1", params={"language": "es"})).raise_for_status()
    second_response: Final = (await api.get("event/2024/2", params={"language": "es"})).raise_for_status()
    latest_response: Final = (await api.get("event/2024/latest", params={"language": "es"})).raise_for_status()

    first: Final = EventResponseV1.model_validate(first_response.json())
    second: Final = EventResponseV1.model_validate(second_response.json())
    latest: Final = EventResponseV1.model_validate(latest_response.json())

    assert first.id != second.id
    assert first.start_date.year == 2024
    assert first.language_details.available_languages == [_GERMAN]
    assert first.language_details.language_tag == "de"
    # We asked for Spanish, but only German is available.
    assert first.language_details.is_language_fallback is True

    assert second.language_details.available_languages == [_GERMAN, _ENGLISH, _SPANISH]
    assert second.language_details.language_tag == "es"
    assert second.language_details.is_language_fallback is False
    assert latest == second
    assert second_response.headers["Content-Language"] == "es"


@pytest.mark.asyncio
async def test_event_route_negotiates_the_language_from_accept_language(api: httpx.AsyncClient) -> None:
    response: Final = (
        await api.get("event/2024/2", headers={"Accept-Language": "fr, es;q=0.8, en;q=0.5"})
    ).raise_for_status()
    event: Final = EventResponseV1.model_validate(response.json())

    assert event.language_details.language_tag == "es"
    assert event.language_details.is_language_fallback is True
    assert response.headers["Content-Language"] == "es"
    assert "Accept-Language" in response.headers["Vary"]


@pytest.mark.asyncio
async def test_event_route_keeps_events_starting_on_the_same_day_apart(
    api: httpx.AsyncClient,
    db: AsyncSession,
) -> None:
    event_ids: Final = [await add_identity(db, EVENT) for _ in range(2)]
    for event_id in event_ids:
        await insert_revision(
            db,
            EVENT,
            event_id,
            event_fields(date(_YEAR_WITHOUT_SEEDED_EVENTS, 5, 1)),
            {tag: event_translation(f"Event {event_id}") for tag in ["de", "en"]},
        )
    await db.commit()

    responses: Final = [
        await api.get(f"event/{_YEAR_WITHOUT_SEEDED_EVENTS}/{sequence_number}", params={"language": "en"})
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
    api: httpx.AsyncClient,
    db: AsyncSession,
    publish_date: datetime | None,
    hidden_month: int,
) -> None:
    hidden_id: Final = await add_identity(db, EVENT)
    public_id: Final = await add_identity(db, EVENT)
    for event_id, month, date_, spotlight_age in [
        (hidden_id, hidden_month, publish_date, timedelta(hours=1)),
        (public_id, 6, datetime.now(UTC), timedelta(hours=2)),
    ]:
        await insert_revision(
            db,
            EVENT,
            event_id,
            event_fields(date(_YEAR_WITHOUT_SEEDED_EVENTS, month, 1), publish_date=date_).model_copy(
                # The hidden event would win if the spotlight date were enough.
                update={"frontpage_spotlight_date": datetime.now(UTC) - spotlight_age},
            ),
            {tag: event_translation(f"Event {event_id} ({tag})") for tag in ["de", "en"]},
        )
    await db.commit()

    current: Final = (await api.get("event")).raise_for_status()
    first: Final = await api.get(f"event/{_YEAR_WITHOUT_SEEDED_EVENTS}/1")
    second: Final = (await api.get(f"event/{_YEAR_WITHOUT_SEEDED_EVENTS}/2")).raise_for_status()
    latest: Final = (await api.get(f"event/{_YEAR_WITHOUT_SEEDED_EVENTS}/latest")).raise_for_status()
    globals_: Final = GlobalsResponseV1.model_validate(
        (await api.get("globals", params={"language": "de"})).raise_for_status().json(),
    )

    assert EventResponseV1.model_validate(current.json()).id == public_id
    # The hidden event has a number, too. Otherwise, the public one would get another number when both are public.
    assert first.status_code == 404
    assert EventResponseV1.model_validate(second.json()).id == public_id
    assert EventResponseV1.model_validate(latest.json()).id == public_id
    assert hidden_id not in {event.id for event in globals_.events}
    assert globals_.events[-1].id == public_id
    assert globals_.events[-1].title == f"Event {public_id} (de)"
    assert (globals_.events[-1].year, globals_.events[-1].sequence_number) == (_YEAR_WITHOUT_SEEDED_EVENTS, 2)


async def _save_event(
    db: AsyncSession,
    event_id: int,
    start_date: date,
    *,
    publish_date: datetime | None = _PUBLISHED,
) -> None:
    await insert_revision(
        db,
        EVENT,
        event_id,
        event_fields(start_date, publish_date=publish_date),
        {tag: event_translation(f"Event {event_id}") for tag in ["de", "en"]},
        # The whole test runs in one transaction, so the database would use the same time for all revisions.
        created_at=datetime.now(UTC),
    )
    await db.commit()


async def _fetch_event(api: httpx.AsyncClient, year: int, sequence_number: int | str) -> tuple[int, int, int] | None:
    """The ID, the year and the number of the event that the route returns, or `None` if it finds no event."""
    response: Final = await api.get(f"event/{year}/{sequence_number}")
    if response.status_code == 404:
        return None
    event: Final = EventResponseV1.model_validate(response.raise_for_status().json())
    return event.id, event.year, event.sequence_number


@pytest.mark.asyncio
async def test_event_numbers_stay_the_same_when_events_of_the_year_change(
    api: httpx.AsyncClient,
    db: AsyncSession,
) -> None:
    year: Final = _YEAR_WITHOUT_SEEDED_EVENTS
    # The IDs are in another order than the numbers.
    spring_id, autumn_id = [await add_identity(db, EVENT) for _ in range(2)]

    await _save_event(db, autumn_id, date(year, 10, 1))
    assert await _fetch_event(api, year, 1) == (autumn_id, year, 1)

    # The event that is added later starts earlier.
    await _save_event(db, spring_id, date(year, 4, 1))
    assert await _fetch_event(api, year, 1) == (autumn_id, year, 1)
    assert await _fetch_event(api, year, 2) == (spring_id, year, 2)
    assert await _fetch_event(api, year, "latest") == (autumn_id, year, 1)

    await _save_event(db, autumn_id, date(year, 10, 1), publish_date=None)
    assert await _fetch_event(api, year, 1) is None
    assert await _fetch_event(api, year, 2) == (spring_id, year, 2)

    await _save_event(db, autumn_id, date(year, 3, 1))
    assert await _fetch_event(api, year, 1) == (autumn_id, year, 1)
    assert await _fetch_event(api, year, 2) == (spring_id, year, 2)
    assert await _fetch_event(api, year, "latest") == (spring_id, year, 2)


@pytest.mark.asyncio
async def test_event_keeps_its_old_number_when_it_moves_to_another_year(
    api: httpx.AsyncClient,
    db: AsyncSession,
) -> None:
    year: Final = _YEAR_WITHOUT_SEEDED_EVENTS
    new_id, next_year_id, other_id, moved_id = [await add_identity(db, EVENT) for _ in range(4)]
    await _save_event(db, moved_id, date(year, 12, 1))
    await _save_event(db, other_id, date(year, 6, 1))
    await _save_event(db, next_year_id, date(year + 1, 6, 1))

    await _save_event(db, moved_id, date(year + 1, 1, 15))
    await _save_event(db, new_id, date(year, 7, 1))

    # The old number leads to the event, and the response contains the new one.
    assert await _fetch_event(api, year, 1) == (moved_id, year + 1, 2)
    assert await _fetch_event(api, year + 1, 2) == (moved_id, year + 1, 2)
    assert await _fetch_event(api, year + 1, 1) == (next_year_id, year + 1, 1)
    assert await _fetch_event(api, year, 2) == (other_id, year, 2)
    assert await _fetch_event(api, year, 3) == (new_id, year, 3)
    assert await _fetch_event(api, year, "latest") == (new_id, year, 3)

    await _save_event(db, moved_id, date(year, 12, 1))
    assert await _fetch_event(api, year, 1) == (moved_id, year, 1)
    assert await _fetch_event(api, year + 1, 2) == (moved_id, year, 1)


@pytest.mark.asyncio
async def test_event_route_falls_back_to_english(api: httpx.AsyncClient) -> None:
    response: Final = (await api.get("event/2023/1", params={"language": "fr"})).raise_for_status()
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
async def test_event_route_rejects_invalid_sequence_numbers(api: httpx.AsyncClient, sequence_number: int) -> None:
    response: Final = await api.get(f"event/2024/{sequence_number}", params={"language": "de"})

    assert response.status_code == 400
    assert InvalidSequenceNumberResponseV1.model_validate(response.json()) == InvalidSequenceNumberResponseV1()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("year", "sequence_number"),
    [
        pytest.param(2021, 1, id="year without events"),
        pytest.param(2024, 3, id="nonexistent sequence number"),
    ],
)
async def test_event_route_returns_not_found_for_missing_events(
    api: httpx.AsyncClient,
    year: int,
    sequence_number: int,
) -> None:
    response: Final = await api.get(f"event/{year}/{sequence_number}", params={"language": "de"})

    assert response.status_code == 404
    assert EventNotFoundResponseV1.model_validate(response.json()) == EventNotFoundResponseV1()
