"""Writes content that `add_revision` would reject."""

from collections.abc import Mapping
from datetime import UTC
from datetime import date
from datetime import datetime
from typing import Final

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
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
        sponsors_visible_from=None,
        media_partners_visible_from=None,
        team_members_visible_from=None,
        schedule_visible_from=None,
    )


def event_translation(title: str) -> EventTranslationFields:
    return EventTranslationFields(
        title=title,
        subtitle="",
        presskit_url=None,
        trailer_url=None,
        trailer_poster_url=None,
        trailer_subtitles_url=None,
        description_headline="",
        description="",
    )


async def insert_revision(
    session: AsyncSession,
    entity: VersionedEntity,
    identity: object,
    fields: BaseModel,
    translations: Mapping[str, BaseModel],
) -> None:
    """Inserts the next published revision in exactly the given languages, even if supported display languages are
    missing. The translations are inserted in the given order.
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
        }),
    )
    for language_tag, translation in translations.items():
        _ = await session.execute(
            entity
            .child_tables["translation"]
            .insert()
            .values({**key, "language_tag": language_tag, **translation.model_dump()}),
        )
