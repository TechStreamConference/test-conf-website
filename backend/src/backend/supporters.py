"""Finding the sponsors and media partners that the public may see."""

from collections.abc import Sequence
from typing import Final
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from backend.events import PublicEvent
from backend.events import public_event_ids
from backend.files import fetch_images
from backend.models.responses import SupporterV1
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SPONSOR
from backend.models.tables import SupporterFields
from backend.models.tables import SupporterTranslationFields
from backend.translations import fetch_translated
from backend.utils import utc_now
from backend.versioned_entities import VersionedEntity


def _released_supporter_ids(entity: VersionedEntity) -> sa.Select[tuple[int]]:
    """Selects the sponsors or media partners whose own publish date is reached. No date means hidden. The public may
    see them if the event is public, too.
    """
    view: Final = entity.default_view
    return (
        sa
        .select(entity.identities.c.id)
        .join(view, view.c[entity.identity_column.name] == entity.identities.c.id)
        .where(view.c.visible_from <= utc_now())
    )


def public_logo_ids() -> list[sa.Select[tuple[UUID | None]]]:
    """Selects the logos for both themes of all public sponsors and media partners."""
    return [
        sa.select(entity.default_view.c[name]).where(
            entity.default_view.c[entity.identity_column.name].in_(
                _released_supporter_ids(entity).where(entity.identities.c.event_id.in_(public_event_ids())),
            ),
        )
        for entity in (SPONSOR, MEDIA_PARTNER)
        for name in ("logo_id", "dark_logo_id")
    ]


async def fetch_public_sponsors(
    session: AsyncSession,
    event: PublicEvent,
    language_ranges: Sequence[str],
) -> list[SupporterV1]:
    """The sponsors of an event whose own publish date is reached, in the order in which they are shown."""
    return await _fetch_supporters(session, SPONSOR, event, language_ranges)


async def fetch_public_media_partners(
    session: AsyncSession,
    event: PublicEvent,
    language_ranges: Sequence[str],
) -> list[SupporterV1]:
    """The media partners of an event whose own publish date is reached, in the order in which they are shown."""
    return await _fetch_supporters(session, MEDIA_PARTNER, event, language_ranges)


async def _fetch_supporters(
    session: AsyncSession,
    entity: VersionedEntity,
    event: PublicEvent,
    language_ranges: Sequence[str],
) -> list[SupporterV1]:
    view: Final = entity.child_views["translation"]
    supporters: Final = await fetch_translated(
        session,
        entity,
        SupporterFields,
        SupporterTranslationFields,
        view.c[entity.identity_column.name].in_(
            _released_supporter_ids(entity).where(entity.identities.c.event_id == event.event_id),
        ),
        order_by=[view.c.position],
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
