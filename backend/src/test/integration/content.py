"""Writes content for tests, also content that `add_revision` would reject."""

import io
from collections.abc import Mapping
from datetime import UTC
from datetime import date
from datetime import datetime
from typing import Final
from uuid import UUID

from PIL import Image
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.files import store_image
from backend.models.tables import EVENT
from backend.models.tables import TAG
from backend.models.tables import TALK_DURATION
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkDurationFields
from backend.revisions import add_identity
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

_PAST = datetime(2020, 1, 1, tzinfo=UTC)


def event_fields(start_date: date, *, publish_date: datetime | None = _PAST) -> EventFields:
    """An event that is public, unless `publish_date` says otherwise."""
    return EventFields(
        start_date=start_date,
        end_date=start_date,
        discord_url=None,
        twitch_url=None,
        youtube_channel_url=None,
        publish_date=publish_date,
        call_for_papers_start=None,
        call_for_papers_end=None,
        frontpage_spotlight_date=None,
        schedule_visible_from=None,
    )


def event_translation(title: str) -> EventTranslationFields:
    return EventTranslationFields(
        title=title,
        subtitle="",
        presskit_id=None,
        trailer_id=None,
        trailer_poster_id=None,
        trailer_subtitles_id=None,
        description_headline="",
        description="",
    )


async def add_event(session: AsyncSession, fields: EventFields) -> int:
    """Adds an event in German and English and returns its ID."""
    event_id: Final = await add_identity(session, EVENT)
    await insert_revision(session, EVENT, event_id, fields, {tag: event_translation("Event") for tag in ("de", "en")})
    return event_id


async def add_image(session: AsyncSession, width: int = 160) -> UUID:
    """Stores an image with the given width and returns its ID."""
    output: Final = io.BytesIO()
    Image.new("RGB", (width, 100)).save(output, "PNG")
    return await store_image(session, output.getvalue(), name="image.png", uploaded_by=None)


async def insert_revision(
    session: AsyncSession,
    entity: VersionedEntity,
    identity: object,
    fields: BaseModel,
    translations: Mapping[str, BaseModel],
    *,
    created_at: datetime | None = None,
) -> None:
    """Inserts the next published revision in exactly the given languages, even if supported display languages are
    missing. The translations are inserted in the given order.

    @param created_at: The time of the revision. Without it, all revisions of a transaction have the same time.
    """
    key: Final = {
        entity.identity_column.name: identity,
        "revision": (await entity.latest_revision(session, identity) or 0) + 1,
    }
    _ = await session.execute(
        entity.revision_table.insert().values({
            **key,
            **fields.model_dump(),
            "state": RevisionState.PUBLISHED,
            "action": RevisionAction.EDITED,
            **({} if created_at is None else {"created_at": created_at}),
        }),
    )
    for language_tag, translation in translations.items():
        _ = await session.execute(
            entity
            .child_tables["translation"]
            .insert()
            .values({**key, "language_tag": language_tag, **translation.model_dump()}),
        )


async def add_tag(session: AsyncSession, texts: Mapping[str, str]) -> int:
    """Adds a tag with a text per language and returns its ID."""
    tag_id: Final = await add_identity(session, TAG)
    await insert_revision(
        session,
        TAG,
        tag_id,
        TagFields(light_color="#000000", dark_color="#ffffff"),
        {language: TagTranslationFields(text=text) for language, text in texts.items()},
    )
    return tag_id


async def add_duration(session: AsyncSession, minutes: int) -> int:
    """Adds a possible duration of talks and returns its ID. The seeded durations are multiples of 15 minutes."""
    duration_id: Final = await add_identity(session, TALK_DURATION, minutes=minutes)
    await insert_revision(session, TALK_DURATION, duration_id, TalkDurationFields(), {})
    return duration_id
