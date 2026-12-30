"""Finding the sponsors and media partners that the public may see."""

from collections.abc import Sequence
from datetime import datetime
from typing import Final

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.events import PublicEvent
from backend.files import fetch_images
from backend.models.responses import SupporterV1
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SPONSOR
from backend.models.tables import SupporterFields
from backend.models.tables import SupporterTranslationFields
from backend.translations import fetch_translated
from backend.utils import is_reached
from backend.versioned_entities import VersionedEntity


async def fetch_public_sponsors(
    session: AsyncSession,
    event: PublicEvent,
    language_ranges: Sequence[str],
) -> list[SupporterV1]:
    """The sponsors of an event. Empty before `sponsors_visible_from` of the event is reached."""
    return await _fetch_supporters(session, SPONSOR, event, event.fields.sponsors_visible_from, language_ranges)


async def fetch_public_media_partners(
    session: AsyncSession,
    event: PublicEvent,
    language_ranges: Sequence[str],
) -> list[SupporterV1]:
    """The media partners of an event. Empty before `media_partners_visible_from` of the event is reached."""
    return await _fetch_supporters(
        session,
        MEDIA_PARTNER,
        event,
        event.fields.media_partners_visible_from,
        language_ranges,
    )


async def _fetch_supporters(
    session: AsyncSession,
    entity: VersionedEntity,
    event: PublicEvent,
    visible_from: datetime | None,
    language_ranges: Sequence[str],
) -> list[SupporterV1]:
    if not is_reached(visible_from):
        return []
    identities: Final = entity.identity_table
    if identities is None:
        message: Final = f"The entity `{entity.name}` has no identity table."
        raise ValueError(message)
    supporters: Final = await fetch_translated(
        session,
        entity,
        SupporterFields,
        SupporterTranslationFields,
        entity
        .child_views["translation"]
        .c[entity.identity_column.name]
        .in_(sa.select(identities.c.id).where(identities.c.event_id == event.event_id)),
    )
    images: Final = await fetch_images(
        session,
        {
            logo_id
            for supporter in supporters
            for logo_id in (supporter.fields.logo_id, supporter.fields.dark_logo_id)
            if logo_id is not None
        },
    )
    responses: Final[list[SupporterV1]] = []
    for supporter in supporters:
        translation, language_details = supporter.translate(language_ranges)
        fields = supporter.fields
        responses.append(
            SupporterV1(
                id=supporter.identity,
                language_details=language_details,
                name=fields.name,
                url=fields.url,
                logo=images[fields.logo_id],
                dark_logo=images[fields.dark_logo_id] if fields.dark_logo_id is not None else None,
                alternative_text=translation.alternative_text,
                copyright=translation.copyright,
            ),
        )
    return responses
