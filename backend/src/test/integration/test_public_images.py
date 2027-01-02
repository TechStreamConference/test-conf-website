"""Tests which images the public can load, with a real PostgreSQL database and the file system."""

from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final
from uuid import UUID
from uuid import uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import SETTINGS
from backend.files import fetch_images
from backend.models.tables import EVENT
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SPONSOR
from backend.models.tables import ContributorKind
from backend.models.tables import SupporterFields
from backend.models.tables import SupporterTranslationFields
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_event
from .content import add_image
from .content import event_fields
from .content import event_translation
from .content import insert_revision
from .people import add_contributor
from .people import add_user
from .people import ban_from_participation
from .people import change_contributor_state
from .people import change_profile
from .people import end_participation_ban
from .people import release_contributor

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_PAST = datetime.now(UTC) - timedelta(hours=1)
_FUTURE = datetime.now(UTC) + timedelta(days=1)


async def _get(
    db: AsyncSession,
    api: httpx.AsyncClient,
    image_id: UUID,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    (variant, *_) = (await fetch_images(db, [image_id]))[image_id].variants
    return await api.get(variant.url.removeprefix(f"{SETTINGS.backend_root_uri}/v1/"), headers=headers)


async def _is_reachable(db: AsyncSession, api: httpx.AsyncClient, image_id: UUID) -> bool:
    response: Final = await _get(db, api, image_id)
    if response.status_code == 200:
        assert response.headers["Cache-Control"] == "public, max-age=3600"
        return True
    unknown: Final = await api.get(f"files/{uuid4()}-160.webp")
    assert (response.status_code, response.json()) == (unknown.status_code, unknown.json())
    assert response.headers["Cache-Control"] == unknown.headers["Cache-Control"] == "no-store"
    return False


async def _add_event(db: AsyncSession, publish_date: datetime | None = _PAST) -> int:
    return await add_event(db, event_fields(date(2098, 5, 1), publish_date=publish_date))


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_a_photo_is_reachable_while_the_person_is_public(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    photo_id: Final = await add_image(db)
    user_id: Final = await add_user(db)
    contributor_id: Final = await add_contributor(db, user_id, await _add_event(db), kind, photo_id=photo_id)
    assert not await _is_reachable(db, api, photo_id)

    await release_contributor(db, contributor_id, _FUTURE)
    assert not await _is_reachable(db, api, photo_id)

    await release_contributor(db, contributor_id, _PAST)
    assert await _is_reachable(db, api, photo_id)

    await ban_from_participation(db, user_id)
    assert not await _is_reachable(db, api, photo_id)

    await end_participation_ban(db, user_id)
    assert await _is_reachable(db, api, photo_id)

    await change_contributor_state(db, contributor_id, RevisionState.REMOVED)
    assert not await _is_reachable(db, api, photo_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_only_the_photo_of_the_approved_profile_is_reachable(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    old_id: Final = await add_image(db)
    new_id: Final = await add_image(db)
    contributor_id: Final = await add_contributor(
        db,
        await add_user(db),
        await _add_event(db),
        kind,
        state=RevisionState.PENDING,
        photo_id=old_id,
    )
    await release_contributor(db, contributor_id, _PAST)
    assert not await _is_reachable(db, api, old_id)

    await change_contributor_state(db, contributor_id, RevisionState.APPROVED)
    await change_profile(db, contributor_id, "Name", state=RevisionState.PENDING, photo_id=new_id)
    assert [await _is_reachable(db, api, image_id) for image_id in (old_id, new_id)] == [True, False]

    await change_contributor_state(db, contributor_id, RevisionState.APPROVED)
    assert [await _is_reachable(db, api, image_id) for image_id in (old_id, new_id)] == [False, True]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_a_photo_of_an_unpublished_event_is_not_reachable(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    photo_id: Final = await add_image(db)
    event_id: Final = await _add_event(db, _FUTURE)
    contributor_id: Final = await add_contributor(db, await add_user(db), event_id, kind, photo_id=photo_id)
    await release_contributor(db, contributor_id, _PAST)

    assert not await _is_reachable(db, api, photo_id)


@pytest.mark.asyncio
async def test_an_image_is_reachable_while_one_of_its_profiles_is_public(
    db: AsyncSession,
    api: httpx.AsyncClient,
) -> None:
    photo_id: Final = await add_image(db)
    user_id: Final = await add_user(db)
    contributor_ids: Final = [
        await add_contributor(db, user_id, await _add_event(db), ContributorKind.SPEAKER, photo_id=photo_id)
        for _ in range(2)
    ]
    for contributor_id in contributor_ids:
        await release_contributor(db, contributor_id, _PAST)

    await change_contributor_state(db, contributor_ids[0], RevisionState.REMOVED)
    assert await _is_reachable(db, api, photo_id)

    await change_contributor_state(db, contributor_ids[1], RevisionState.REMOVED)
    assert not await _is_reachable(db, api, photo_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("entity", [SPONSOR, MEDIA_PARTNER], ids=["sponsor", "media partner"])
async def test_logos_are_reachable_while_the_supporter_is_public(
    db: AsyncSession,
    api: httpx.AsyncClient,
    entity: VersionedEntity,
) -> None:
    logo_ids: Final = [await add_image(db) for _ in range(2)]

    async def add_supporter(event_id: int, visible_from: datetime | None) -> int:
        supporter_id: Final = await add_identity(db, entity, event_id=event_id)
        await insert_revision(
            db,
            entity,
            supporter_id,
            SupporterFields(
                name="Name",
                url="https://example.com",
                logo_id=logo_ids[0],
                dark_logo_id=logo_ids[1],
                visible_from=visible_from,
                position=0,
            ),
            {
                language: SupporterTranslationFields(alternative_text="Logo", copyright=None)
                for language in ("de", "en")
            },
        )
        return supporter_id

    async def reachable() -> list[bool]:
        return [await _is_reachable(db, api, logo_id) for logo_id in logo_ids]

    event_id: Final = await _add_event(db)
    for visible_from in (None, _FUTURE):
        _ = await add_supporter(event_id, visible_from)
    _ = await add_supporter(await _add_event(db, _FUTURE), _PAST)
    assert await reachable() == [False, False]

    supporter_id: Final = await add_supporter(event_id, _PAST)
    assert await reachable() == [True, True]

    _ = await add_revision(
        db,
        entity,
        supporter_id,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )
    assert await reachable() == [False, False]


@pytest.mark.asyncio
@pytest.mark.parametrize(("publish_date", "reachable"), [(None, False), (_FUTURE, False), (_PAST, True)])
async def test_the_preview_image_of_a_trailer_is_reachable_while_the_event_is_public(
    db: AsyncSession,
    api: httpx.AsyncClient,
    publish_date: datetime | None,
    reachable: bool,
) -> None:
    poster_id: Final = await add_image(db)
    translation: Final = event_translation("Event").model_copy(update={"trailer_poster_id": poster_id})
    await insert_revision(
        db,
        EVENT,
        await add_identity(db, EVENT),
        event_fields(date(2098, 5, 1), publish_date=publish_date),
        {"de": event_translation("Event"), "en": translation},
    )

    assert await _is_reachable(db, api, poster_id) is reachable


@pytest.mark.asyncio
async def test_an_unchanged_image_is_only_sent_once(db: AsyncSession, api: httpx.AsyncClient) -> None:
    photo_id: Final = await add_image(db)
    event_id: Final = await _add_event(db)
    contributor_id: Final = await add_contributor(
        db,
        await add_user(db),
        event_id,
        ContributorKind.SPEAKER,
        photo_id=photo_id,
    )
    await release_contributor(db, contributor_id, _PAST)
    etag: Final = (await _get(db, api, photo_id)).headers["ETag"]

    for value in (etag, f'"other", W/{etag}', "*"):
        unchanged = await _get(db, api, photo_id, {"If-None-Match": value})
        assert (unchanged.status_code, unchanged.content) == (304, b"")
        assert unchanged.headers["ETag"] == etag
        assert unchanged.headers["Cache-Control"] == "public, max-age=3600"
    assert (await _get(db, api, photo_id, {"If-None-Match": '"other"'})).status_code == 200

    await change_contributor_state(db, contributor_id, RevisionState.REMOVED)
    assert (await _get(db, api, photo_id, {"If-None-Match": etag})).status_code == 404
