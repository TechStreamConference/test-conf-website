from datetime import date
from typing import Final
from unittest.mock import AsyncMock
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi import Response

from backend.events import EventNumber
from backend.events import PublicEvent
from backend.models.responses import ContentLanguageV1
from backend.models.responses import GlobalsResponseV1
from backend.models.tables import GlobalKey
from backend.routes.v1 import globals as globals_module
from backend.routes.v1.globals import get_globals

from .integration.content import event_fields
from .integration.content import event_translation


def _footer_text(language_tag: str) -> tuple[GlobalKey, str, str, str]:
    return (GlobalKey.FOOTER_TEXT, language_tag, f"Footer ({language_tag})", f"Language ({language_tag})")


def _language(language_tag: str) -> ContentLanguageV1:
    return ContentLanguageV1(language_tag=language_tag, name=f"Language ({language_tag})")


def _session_with_translations(rows: list[tuple[GlobalKey, str, str, str]]) -> AsyncMock:
    session: Final = AsyncMock()
    # The global values, then the public events, and then their numbers.
    session.execute.side_effect = [
        Mock(all=Mock(return_value=rows)),
        Mock(mappings=Mock(return_value=Mock(all=Mock(return_value=[])))),
        Mock(tuples=Mock(return_value=Mock(all=Mock(return_value=[])))),
    ]
    return session


@pytest.mark.asyncio
async def test_globals_returns_requested_language() -> None:
    response: Final = Response()
    session: Final = _session_with_translations([_footer_text("de"), _footer_text("en")])

    result: Final = await get_globals(["de"], response, session)

    assert isinstance(result, GlobalsResponseV1)
    assert result.footer_text == "Footer (de)"
    assert result.language_details.available_languages == [_language("de"), _language("en")]
    assert result.language_details.language_tag == "de"
    assert result.language_details.is_language_fallback is False
    assert response.headers["Content-Language"] == "de"
    assert result.events == []


@pytest.mark.asyncio
async def test_globals_matches_regional_requests_case_insensitively() -> None:
    response: Final = Response()
    session: Final = _session_with_translations([_footer_text("de"), _footer_text("en")])

    result: Final = await get_globals(["DE-at"], response, session)

    assert result.footer_text == "Footer (de)"
    assert result.language_details.language_tag == "de"
    assert result.language_details.is_language_fallback is False


@pytest.mark.asyncio
async def test_globals_falls_back_to_english_when_requested_language_is_missing() -> None:
    response: Final = Response()
    session: Final = _session_with_translations([_footer_text("de"), _footer_text("en"), _footer_text("es")])

    result: Final = await get_globals(["fr"], response, session)

    assert result.footer_text == "Footer (en)"
    assert result.language_details.available_languages == [_language("de"), _language("en"), _language("es")]
    assert result.language_details.language_tag == "en"
    assert result.language_details.is_language_fallback is True
    assert response.headers["Content-Language"] == "en"


@pytest.mark.asyncio
async def test_globals_falls_back_to_first_language_when_english_is_missing() -> None:
    response: Final = Response()
    session: Final = _session_with_translations([_footer_text("es"), _footer_text("de")])

    result: Final = await get_globals(["fr"], response, session)

    assert result.footer_text == "Footer (de)"
    assert result.language_details.available_languages == [_language("de"), _language("es")]
    assert result.language_details.language_tag == "de"
    assert result.language_details.is_language_fallback is True


@pytest.mark.asyncio
async def test_globals_returns_each_event_title_with_its_own_language(monkeypatch: pytest.MonkeyPatch) -> None:
    fields: Final = event_fields(date(2027, 6, 1))
    events: Final = [
        PublicEvent(
            event_id=index,
            number=EventNumber(2027, index),
            all_numbers=frozenset({EventNumber(2027, index)}),
            fields=fields,
            translations={language_tag: event_translation(f"Title ({language_tag})") for language_tag in language_tags},
            language_names={},
        )
        for index, language_tags in enumerate([["de", "en"], ["en", "es"], ["es"]], start=1)
    ]
    monkeypatch.setattr(globals_module, "fetch_public_events", AsyncMock(return_value=events))
    session: Final = _session_with_translations([_footer_text("de"), _footer_text("en")])

    result: Final = await get_globals(["de"], Response(), session)

    assert result.language_details.language_tag == "de"
    assert [(event.title, event.language_tag) for event in result.events] == [
        ("Title (de)", "de"),
        ("Title (en)", "en"),
        ("Title (es)", "es"),
    ]


@pytest.mark.asyncio
async def test_globals_raises_exception_when_not_found() -> None:
    response: Final = Response()
    session: Final = _session_with_translations([])

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_globals(["de"], response, session)
    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Global values not found in the database."
