"""Tests which sponsors and media partners the public sees, with a real PostgreSQL database."""

from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final
from typing import NamedTuple
from typing import final

import httpx
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.responses import MediaPartnersResponseV1
from backend.models.responses import SponsorsResponseV1
from backend.models.responses import SupporterV1
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SPONSOR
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
from .content import insert_revision

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_YEAR = 2098
_PAST = datetime.now(UTC) - timedelta(hours=1)
_FUTURE = datetime.now(UTC) + timedelta(days=1)


@final
class _Kind(NamedTuple):
    """Sponsors or media partners, and where to find them."""

    entity: VersionedEntity
    path: str

    async def fetch(
        self, api: httpx.AsyncClient, *, event: str = f"/{_YEAR}/1", language: str = "de"
    ) -> list[SupporterV1]:
        response: Final = await api.get(f"event{event}/{self.path}", params={"language": language})
        body: Final[object] = response.raise_for_status().json()
        if self.entity is SPONSOR:
            return SponsorsResponseV1.model_validate(body).sponsors
        return MediaPartnersResponseV1.model_validate(body).media_partners


_KINDS = [
    pytest.param(_Kind(SPONSOR, "sponsors"), id="sponsors"),
    pytest.param(_Kind(MEDIA_PARTNER, "media-partners"), id="media partners"),
]


async def _add_event(db: AsyncSession, *, month: int = 5, **dates: datetime | None) -> int:
    return await add_event(db, event_fields(date(_YEAR, month, 1)).model_copy(update=dates))


async def _add_supporter(
    db: AsyncSession,
    entity: VersionedEntity,
    event_id: int,
    name: str = "Name",
    languages: tuple[str, ...] = ("de", "en"),
    *,
    has_dark_logo: bool = False,
    visible_from: datetime | None = _PAST,
    position: int = 0,
) -> int:
    identity: Final = await add_identity(db, entity, event_id=event_id)
    await insert_revision(
        db,
        entity,
        identity,
        SupporterFields(
            name=name,
            url="https://example.com",
            logo_id=await add_image(db, 200),
            dark_logo_id=await add_image(db, 100) if has_dark_logo else None,
            visible_from=visible_from,
            position=position,
        ),
        {
            language: SupporterTranslationFields(alternative_text=f"Logo ({language})", copyright=f"© ({language})")
            for language in languages
        },
    )
    return identity


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
@pytest.mark.parametrize(
    ("visible_from", "is_visible"),
    [
        pytest.param(None, False, id="no date"),
        pytest.param(_FUTURE, False, id="future date"),
        pytest.param(_PAST, True, id="past date"),
    ],
)
async def test_supporters_are_public_from_their_own_date(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: _Kind,
    visible_from: datetime | None,
    is_visible: bool,
) -> None:
    event_id: Final = await _add_event(db)
    public_id: Final = await _add_supporter(db, kind.entity, event_id)
    supporter_id: Final = await _add_supporter(db, kind.entity, event_id, visible_from=visible_from)

    supporters: Final = await kind.fetch(api)

    assert [supporter.id for supporter in supporters] == [public_id, *([supporter_id] if is_visible else [])]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
async def test_supporters_are_sorted_by_position_and_then_by_id(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: _Kind,
) -> None:
    event_id: Final = await _add_event(db)
    ids: Final = [await _add_supporter(db, kind.entity, event_id, position=position) for position in (2, 1, 2, -1, 1)]

    supporters: Final = await kind.fetch(api)

    assert [supporter.id for supporter in supporters] == [ids[3], ids[1], ids[4], ids[0], ids[2]]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
async def test_supporters_of_an_unpublished_event_are_not_found(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: _Kind,
) -> None:
    event_id: Final = await _add_event(db, publish_date=_FUTURE)
    _ = await _add_supporter(db, kind.entity, event_id)

    response: Final = await api.get(f"event/{_YEAR}/1/{kind.path}")

    assert response.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
async def test_each_event_has_its_own_supporters(db: AsyncSession, api: httpx.AsyncClient, kind: _Kind) -> None:
    for month in (5, 6):
        event_id = await _add_event(
            db,
            month=month,
            frontpage_spotlight_date=_PAST + timedelta(minutes=month),
        )
        for name in ("First", "Second"):
            _ = await _add_supporter(db, kind.entity, event_id, f"{name} {month}")
    other: Final = MEDIA_PARTNER if kind.entity is SPONSOR else SPONSOR
    _ = await _add_supporter(db, other, event_id, "Other kind")

    names: Final = {
        event: [supporter.name for supporter in await kind.fetch(api, event=event)]
        for event in (f"/{_YEAR}/1", f"/{_YEAR}/2", f"/{_YEAR}/latest", "")
    }

    second: Final = ["First 6", "Second 6"]
    assert names == {
        f"/{_YEAR}/1": ["First 5", "Second 5"],
        f"/{_YEAR}/2": second,
        f"/{_YEAR}/latest": second,
        "": second,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
async def test_each_supporter_has_the_best_available_language(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: _Kind,
) -> None:
    event_id: Final = await _add_event(db)
    for languages in [("de", "en", "es"), ("de", "en"), ("de",)]:
        _ = await _add_supporter(db, kind.entity, event_id, languages=languages)

    supporters: Final = await kind.fetch(api, language="es")

    assert [supporter.alternative_text for supporter in supporters] == ["Logo (es)", "Logo (en)", "Logo (de)"]
    assert [supporter.copyright for supporter in supporters] == ["© (es)", "© (en)", "© (de)"]
    assert [supporter.language_details.language_tag for supporter in supporters] == ["es", "en", "de"]
    assert [supporter.language_details.is_language_fallback for supporter in supporters] == [False, True, True]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
async def test_the_logo_for_the_dark_theme_is_optional(db: AsyncSession, api: httpx.AsyncClient, kind: _Kind) -> None:
    event_id: Final = await _add_event(db)
    for has_dark_logo in (True, False):
        _ = await _add_supporter(db, kind.entity, event_id, has_dark_logo=has_dark_logo)

    with_dark_logo, without_dark_logo = await kind.fetch(api)

    assert [variant.width for variant in with_dark_logo.logo.variants] == [160, 200]
    assert with_dark_logo.dark_logo is not None
    assert [variant.width for variant in with_dark_logo.dark_logo.variants] == [100]
    assert without_dark_logo.dark_logo is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
async def test_removed_supporters_are_hidden(db: AsyncSession, api: httpx.AsyncClient, kind: _Kind) -> None:
    event_id: Final = await _add_event(db)
    supporter_id: Final = await _add_supporter(db, kind.entity, event_id)
    _ = await add_revision(
        db,
        kind.entity,
        supporter_id,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )

    assert await kind.fetch(api) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", _KINDS)
async def test_a_supporter_needs_an_existing_event(db: AsyncSession, kind: _Kind) -> None:
    with pytest.raises(IntegrityError):
        _ = await add_identity(db, kind.entity, event_id=-1)
