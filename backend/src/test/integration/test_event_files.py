"""Tests the press kits and trailers of events with a real PostgreSQL database and the file system."""

import io
from datetime import date
from typing import Final
from uuid import UUID
from uuid import uuid4

import httpx
import pytest
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import SETTINGS
from backend.events import InvalidEventFileError
from backend.events import add_event_revision
from backend.files import store_file
from backend.files import store_image
from backend.models.responses import EventResponseV1
from backend.models.tables import EVENT
from backend.models.tables import EventTranslationFields
from backend.revisions import add_identity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import event_fields
from .content import event_translation

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_YEAR = 2098


async def _store(db: AsyncSession, name: str) -> UUID:
    return await store_file(db, io.BytesIO(name.encode()), name=name, uploaded_by=None)


async def _store_poster(db: AsyncSession) -> UUID:
    output: Final = io.BytesIO()
    Image.new("RGB", (320, 180), "red").save(output, "PNG")
    return await store_image(db, output.getvalue(), name="poster.png", uploaded_by=None)


async def _add_event(db: AsyncSession, german: EventTranslationFields, english: EventTranslationFields) -> None:
    _ = await add_event_revision(
        db,
        await add_identity(db, EVENT),
        event_fields(date(_YEAR, 6, 1)),
        {"de": german, "en": english},
        state=RevisionState.PUBLISHED,
        action=RevisionAction.CREATED,
        created_by=None,
    )


async def _fetch_event(api: httpx.AsyncClient, language: str) -> EventResponseV1:
    response: Final = await api.get(f"event/{_YEAR}/1", params={"language": language})
    return EventResponseV1.model_validate(response.raise_for_status().json())


@pytest.mark.asyncio
async def test_event_has_addresses_of_its_files_in_the_requested_language(
    db: AsyncSession,
    api: httpx.AsyncClient,
) -> None:
    german: Final = event_translation("Event").model_copy(
        update={
            "presskit_id": await _store(db, "german.zip"),
            "trailer_id": await _store(db, "german.mp4"),
            "trailer_poster_id": await _store_poster(db),
            "trailer_subtitles_id": await _store(db, "german.vtt"),
        },
    )
    await _add_event(db, german, event_translation("Event"))

    event: Final = await _fetch_event(api, "de")
    without_files: Final = await _fetch_event(api, "en")

    for url, expected in [
        (event.presskit_url, b"german.zip"),
        (event.trailer_url, b"german.mp4"),
        (event.trailer_subtitles_url, b"german.vtt"),
    ]:
        assert url is not None
        response = await api.get(url.removeprefix(f"{SETTINGS.backend_root_uri}/v1/"))
        assert response.content == expected
    assert event.trailer_poster is not None
    assert [(variant.width, variant.height) for variant in event.trailer_poster.variants] == [(160, 90), (320, 180)]
    assert without_files.presskit_url is None
    assert without_files.trailer_url is None
    assert without_files.trailer_poster is None
    assert without_files.trailer_subtitles_url is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "wrong_name"),
    [
        ("presskit_id", "trailer.mp4"),
        ("trailer_id", "captions.vtt"),
        ("trailer_subtitles_id", "presskit.zip"),
        ("trailer_poster_id", "trailer.mp4"),
        ("presskit_id", None),
        ("trailer_poster_id", None),
    ],
)
async def test_unknown_files_and_wrong_kinds_are_refused(db: AsyncSession, field: str, wrong_name: str | None) -> None:
    file_id: Final = uuid4() if wrong_name is None else await _store(db, wrong_name)
    translation: Final = event_translation("Event").model_copy(update={field: file_id})

    with pytest.raises(InvalidEventFileError, match=field):
        await _add_event(db, translation, event_translation("Event"))


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["presskit_id", "trailer_id", "trailer_subtitles_id"])
async def test_images_are_refused_as_other_files(db: AsyncSession, field: str) -> None:
    translation: Final = event_translation("Event").model_copy(update={field: await _store_poster(db)})

    with pytest.raises(InvalidEventFileError, match=field):
        await _add_event(db, translation, event_translation("Event"))
