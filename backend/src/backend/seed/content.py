"""Writes the first revisions of translated content."""

from collections.abc import Mapping
from typing import Final

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import EVENT
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import add_revision
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState


async def add_event_identity(session: AsyncSession) -> int:
    """Adds an event without any revision and returns its ID."""
    identities: Final = EVENT.identity_table
    if identities is None:
        raise RuntimeError("Events have no identity table.")
    event_id: Final[object] = await session.scalar(identities.insert().returning(identities.c.id))
    if not isinstance(event_id, int):
        message: Final = f"Expected the ID of the new event to be an integer, but got `{event_id!r}`."
        raise TypeError(message)
    return event_id


async def seed_translated_content(
    session: AsyncSession,
    entity: VersionedEntity,
    identity: object,
    *,
    fields: BaseModel,
    translations: Mapping[ContentLanguageTag, BaseModel],
) -> None:
    """Publishes the first revision of an entity whose only child table is `translation`. Raises a `RuntimeError` if
    the entity already has a revision, so that existing content is never overwritten.
    """
    if await entity.latest_revision(session, identity) is not None:
        message: Final = f"The {entity.name} `{identity}` already exists. Reset the database before seeding it again."
        raise RuntimeError(message)
    _ = await add_revision(
        session,
        entity,
        identity,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.CREATED,
        created_by=None,
        content=RevisionContent(
            fields=fields,
            children={
                "translation": [
                    ChildRow(key={"language_tag": language_tag}, fields=translation)
                    for language_tag, translation in translations.items()
                ],
            },
        ),
    )
