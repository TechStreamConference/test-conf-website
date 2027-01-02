from collections.abc import AsyncGenerator
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final
from typing import Literal
from unittest.mock import AsyncMock
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi import Response
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from backend.database import get_session
from backend.main import app
from backend.models.responses import ContentLanguageV1
from backend.models.responses import EventResponseV1
from backend.models.responses import RequestValidationErrorResponseV1
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.routes.v1.events import get_current_event
from backend.routes.v1.events import get_event_by_year_and_sequence_number


def _event(
    event_id: int,
    start_date: date,
    *,
    frontpage_spotlight_date: datetime | None = None,
) -> dict[str, object]:
    return {
        "event_id": event_id,
        **EventFields(
            start_date=start_date,
            end_date=start_date,
            discord_url=None,
            twitch_url=None,
            youtube_channel_url=None,
            publish_date=None,
            call_for_papers_start=None,
            call_for_papers_end=None,
            frontpage_spotlight_date=frontpage_spotlight_date,
            schedule_visible_from=None,
        ).model_dump(),
    }


def _translation(event_id: int, language_tag: str) -> dict[str, object]:
    return {
        "language_tag": language_tag,
        **EventTranslationFields(
            title=f"Title {event_id} ({language_tag})",
            subtitle="Subtitle",
            presskit_id=None,
            trailer_id=None,
            trailer_poster_id=None,
            trailer_subtitles_id=None,
            description_headline="Headline",
            description="Description",
        ).model_dump(),
    }


def _language(language_tag: str) -> ContentLanguageV1:
    return ContentLanguageV1(language_tag=language_tag, name=f"Language ({language_tag})")


def _row(event: dict[str, object], translation: dict[str, object]) -> dict[str, object]:
    return {**event, **translation, "revision": 1, "language_name": f"Language ({translation['language_tag']})"}


def _session_with_rows(rows: list[dict[str, object]], numbers: list[tuple[int, int, int]]) -> AsyncMock:
    """A session that returns the rows of the translations first, and then the numbers of the events.

    @param numbers: The ID, the year and the number in this year of each event.
    """
    session: Final = AsyncMock()
    session.execute.side_effect = [
        Mock(mappings=Mock(return_value=Mock(all=Mock(return_value=rows)))),
        Mock(tuples=Mock(return_value=Mock(all=Mock(return_value=numbers)))),
    ]
    return session


@pytest.mark.asyncio
async def test_current_event_returns_spotlighted_event_and_requested_translation() -> None:
    event: Final = _event(
        2,
        date(2026, 9, 1),
        frontpage_spotlight_date=datetime(2026, 8, 1, tzinfo=UTC),
    )
    session: Final = _session_with_rows(
        [
            _row(event, _translation(2, "de")),
            _row(event, _translation(2, "en")),
        ],
        [(2, 2026, 1)],
    )

    result: Final = await get_current_event(session, ["en"], Response())

    assert isinstance(result, EventResponseV1)
    assert result.id == 2
    assert result.language_details.available_languages == [_language("de"), _language("en")]
    assert result.language_details.language_tag == "en"
    assert result.language_details.is_language_fallback is False
    assert session.execute.await_count == 2


@pytest.mark.asyncio
async def test_current_event_returns_not_found_when_no_event_is_applicable() -> None:
    session: Final = _session_with_rows([], [])

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_current_event(session, ["de"], Response())

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Event not found in the database."


@pytest.mark.asyncio
async def test_current_event_ignores_spotlight_dates_that_are_not_reached() -> None:
    now: Final = datetime.now(UTC)
    events: Final = [
        _event(1, date(2024, 5, 1), frontpage_spotlight_date=now - timedelta(days=2)),
        _event(2, date(2025, 5, 1), frontpage_spotlight_date=now - timedelta(days=1)),
        _event(3, date(2026, 5, 1), frontpage_spotlight_date=now + timedelta(days=1)),
        _event(4, date(2027, 5, 1)),
    ]
    session: Final = _session_with_rows(
        [_row(event, _translation(index, "de")) for index, event in enumerate(events)],
        [(1, 2024, 1), (2, 2025, 1), (3, 2026, 1), (4, 2027, 1)],
    )

    result: Final = await get_current_event(session, ["de"], Response())

    assert result.id == 2
    assert (result.year, result.sequence_number) == (2025, 1)


@pytest.mark.asyncio
async def test_event_returns_requested_numbered_event_and_translation() -> None:
    first_event: Final = _event(1, date(2024, 5, 1))
    second_event: Final = _event(2, date(2024, 9, 1))
    session: Final = _session_with_rows(
        [
            _row(first_event, _translation(1, "de")),
            _row(second_event, _translation(2, "de")),
            _row(second_event, _translation(2, "en")),
        ],
        [(1, 2024, 1), (2, 2024, 2)],
    )

    result: Final = await get_event_by_year_and_sequence_number(
        session,
        ["en"],
        Response(),
        2024,
        2,
    )

    assert isinstance(result, EventResponseV1)
    assert result.id == 2
    assert result.language_details.available_languages == [_language("de"), _language("en")]
    assert result.language_details.language_tag == "en"
    assert result.language_details.is_language_fallback is False


@pytest.mark.asyncio
async def test_event_returns_first_of_several_events_in_a_year() -> None:
    first_event: Final = _event(1, date(2024, 5, 1))
    second_event: Final = _event(2, date(2024, 9, 1))
    session: Final = _session_with_rows(
        [
            _row(first_event, _translation(1, "en")),
            _row(second_event, _translation(2, "en")),
        ],
        [(1, 2024, 1), (2, 2024, 2)],
    )

    result: Final = await get_event_by_year_and_sequence_number(
        session,
        ["en"],
        Response(),
        2024,
        1,
    )

    assert result.id == 1
    assert result.title == "Title 1 (en)"
    assert result.language_details.available_languages == [_language("en")]
    assert result.language_details.language_tag == "en"
    assert result.language_details.is_language_fallback is False


@pytest.mark.asyncio
async def test_event_latest_falls_back_to_english() -> None:
    event: Final = _event(1, date(2024, 5, 1))
    session: Final = _session_with_rows(
        [
            _row(event, _translation(1, "de")),
            _row(event, _translation(1, "en")),
        ],
        [(1, 2024, 1)],
    )

    result: Final = await get_event_by_year_and_sequence_number(
        session,
        ["fr"],
        Response(),
        2024,
        "latest",
    )

    assert result.language_details.language_tag == "en"
    assert result.language_details.is_language_fallback is True


@pytest.mark.asyncio
async def test_event_falls_back_to_first_available_translation() -> None:
    event: Final = _event(1, date(2024, 5, 1))
    session: Final = _session_with_rows([_row(event, _translation(1, "de"))], [(1, 2024, 1)])

    result: Final = await get_event_by_year_and_sequence_number(
        session,
        ["fr"],
        Response(),
        2024,
        1,
    )

    assert result.language_details.language_tag == "de"
    assert result.language_details.is_language_fallback is True


@pytest.mark.asyncio
async def test_event_matches_regional_requests_and_does_not_depend_on_the_order_of_translations() -> None:
    event: Final = _event(1, date(2024, 5, 1))
    session: Final = _session_with_rows(
        [
            _row(event, _translation(1, "es")),
            _row(event, _translation(1, "en")),
            _row(event, _translation(1, "de")),
        ],
        [(1, 2024, 1)],
    )

    result: Final = await get_event_by_year_and_sequence_number(
        session,
        ["de-CH"],
        Response(),
        2024,
        1,
    )

    assert result.title == "Title 1 (de)"
    assert result.language_details.available_languages == [_language("de"), _language("en"), _language("es")]
    assert result.language_details.language_tag == "de"
    assert result.language_details.is_language_fallback is False


@pytest.mark.asyncio
async def test_event_rejects_invalid_sequence_number() -> None:
    session: Final = AsyncMock()

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_event_by_year_and_sequence_number(
            session,
            ["de"],
            Response(),
            2024,
            0,
        )

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == "Invalid sequence number."
    session.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("sequence_number", [1, "latest"])
async def test_event_returns_not_found_when_no_event_exists(sequence_number: int | Literal["latest"]) -> None:
    session: Final = _session_with_rows([], [])

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_event_by_year_and_sequence_number(
            session,
            ["de"],
            Response(),
            2025,
            sequence_number,
        )

    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Event not found in the database."


@pytest.mark.parametrize("path", ["/v1/event/abc/1?language=de", "/v1/event/2024/abc?language=de"])
def test_event_documents_fastapis_validation_errors(path: str) -> None:
    session: Final = AsyncMock(spec=AsyncSession)

    async def override_session() -> AsyncGenerator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = override_session
    try:
        response: Final = TestClient(app).get(path)
    finally:
        _ = app.dependency_overrides.pop(get_session)

    # The documented model mirrors FastAPI’s own, so it must describe the whole body.
    assert response.status_code == 422
    body: Final = RequestValidationErrorResponseV1.model_validate(response.json())
    assert body.model_dump(mode="json", exclude_unset=True) == response.json()
    session.execute.assert_not_awaited()


@pytest.mark.parametrize("path", ["/v1/event", "/v1/event/2024/1"])
@pytest.mark.parametrize(
    ("params", "headers", "expected_language", "varies_by_accept_language"),
    [
        pytest.param({}, {"Accept-Language": "fr, de;q=0.5"}, "de", True, id="Accept-Language"),
        pytest.param({}, {}, "en", True, id="no preference"),
        pytest.param({"language": "de-AT"}, {"Accept-Language": "en"}, "de", False, id="language parameter"),
    ],
)
def test_event_routes_send_content_language_and_vary(
    path: str,
    params: dict[str, str],
    headers: dict[str, str],
    expected_language: str,
    varies_by_accept_language: bool,
) -> None:
    event: Final = _event(1, date(2024, 5, 1), frontpage_spotlight_date=datetime(2024, 4, 1, tzinfo=UTC))
    session: Final = _session_with_rows(
        [
            _row(event, _translation(1, "de")),
            _row(event, _translation(1, "en")),
        ],
        [(1, 2024, 1)],
    )

    async def override_session() -> AsyncGenerator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = override_session
    try:
        response: Final = TestClient(app).get(path, params=params, headers=headers)
    finally:
        _ = app.dependency_overrides.pop(get_session)

    assert response.status_code == 200
    assert EventResponseV1.model_validate(response.json()).language_details.language_tag == expected_language
    assert response.headers["Content-Language"] == expected_language
    assert ("Accept-Language" in response.headers.get("Vary", "")) is varies_by_accept_language
