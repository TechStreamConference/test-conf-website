"""Tests which speakers and team members the public sees, with a real PostgreSQL database."""

from collections.abc import Awaitable
from collections.abc import Callable
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final
from typing import NamedTuple
from typing import final

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.contributors import PendingChange
from backend.contributors import fetch_pending_changes
from backend.models.responses import ContributorV1
from backend.models.responses import SpeakersResponseV1
from backend.models.responses import TeamMembersResponseV1
from backend.models.tables import CONTRIBUTOR_RELEASE
from backend.models.tables import ContributorKind
from backend.models.tables import SocialLinkFields
from backend.models.tables import SocialLinkType
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_event
from .content import event_fields
from .people import add_contributor
from .people import add_social_link
from .people import add_user
from .people import ban_from_participation
from .people import change_contributor_state
from .people import change_profile
from .people import change_social_link
from .people import end_participation_ban
from .people import release_contributor

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_YEAR = 2098
_PAST = datetime.now(UTC) - timedelta(hours=1)
_FUTURE = datetime.now(UTC) + timedelta(days=1)

_SPEAKER = ContributorKind.SPEAKER
_TEAM_MEMBER = ContributorKind.TEAM_MEMBER


@final
class _Person(NamedTuple):
    user_id: int
    contributor_id: int


async def _add_event(db: AsyncSession, *, month: int = 5, **dates: datetime | None) -> int:
    return await add_event(db, event_fields(date(_YEAR, month, 1)).model_copy(update=dates))


async def _add_public(
    db: AsyncSession,
    kind: ContributorKind,
    event_id: int,
    name: str = "Name",
    languages: tuple[str, ...] = ("de", "en"),
) -> _Person:
    user_id: Final = await add_user(db)
    contributor_id: Final = await add_contributor(db, user_id, event_id, kind, name=name, languages=languages)
    await release_contributor(db, contributor_id, _PAST)
    return _Person(user_id, contributor_id)


async def _fetch(
    api: httpx.AsyncClient,
    kind: ContributorKind,
    event: str = f"/{_YEAR}/1",
    language: str = "de",
) -> list[ContributorV1]:
    path: Final = "speakers" if kind is _SPEAKER else "team-members"
    response: Final = await api.get(f"event{event}/{path}", params={"language": language})
    body: Final[object] = response.raise_for_status().json()
    if kind is _SPEAKER:
        return SpeakersResponseV1.model_validate(body).speakers
    return TeamMembersResponseV1.model_validate(body).team_members


async def _assert_visible(api: httpx.AsyncClient, kind: ContributorKind, contributor_id: int, *, visible: bool) -> None:
    """Checks the list of the event and the route of the single person."""
    assert [person.id for person in await _fetch(api, kind)] == ([contributor_id] if visible else [])
    path: Final = "speakers" if kind is _SPEAKER else "team-members"
    assert (await api.get(f"{path}/{contributor_id}")).status_code == (200 if visible else 404)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
@pytest.mark.parametrize(
    ("visible_from", "visible"),
    [
        pytest.param(None, False, id="no date"),
        pytest.param(_FUTURE, False, id="future date"),
        pytest.param(_PAST, True, id="past date"),
    ],
)
async def test_people_are_public_from_their_own_date(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
    visible_from: datetime | None,
    visible: bool,
) -> None:
    event_id: Final = await _add_event(db)
    user_id: Final = await add_user(db)
    contributor_id: Final = await add_contributor(db, user_id, event_id, kind)
    if visible_from is not None:
        await release_contributor(db, contributor_id, visible_from)
    # The dates of the same person at another event and in the other role have no effect.
    for other_event_id, other_kind in [
        (await _add_event(db, month=6), kind),
        (event_id, _TEAM_MEMBER if kind is _SPEAKER else _SPEAKER),
    ]:
        other_id = await add_contributor(db, user_id, other_event_id, other_kind)
        await release_contributor(db, other_id, _FUTURE if visible else _PAST)

    await _assert_visible(api, kind, contributor_id, visible=visible)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_only_some_people_of_an_event_are_public(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    event_id: Final = await _add_event(db)
    public: Final = await _add_public(db, kind, event_id)
    _ = await add_contributor(db, await add_user(db), event_id, kind)

    await _assert_visible(api, kind, public.contributor_id, visible=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_people_are_hidden_again_without_their_date(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    person: Final = await _add_public(db, kind, await _add_event(db))
    _ = await add_revision(
        db,
        CONTRIBUTOR_RELEASE,
        person.contributor_id,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )

    await _assert_visible(api, kind, person.contributor_id, visible=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_people_of_an_unpublished_event_are_not_found(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    event_id: Final = await _add_event(db, publish_date=_FUTURE)
    person: Final = await _add_public(db, kind, event_id)
    path: Final = "speakers" if kind is _SPEAKER else "team-members"

    assert (await api.get(f"event/{_YEAR}/1/{path}")).status_code == 404
    assert (await api.get(f"{path}/{person.contributor_id}")).status_code == 404


async def _remove(db: AsyncSession, person: _Person) -> None:
    await change_contributor_state(db, person.contributor_id, RevisionState.REMOVED)


async def _ban(db: AsyncSession, person: _Person) -> None:
    await ban_from_participation(db, person.user_id)


async def _ban_and_unban(db: AsyncSession, person: _Person) -> None:
    await ban_from_participation(db, person.user_id)
    await end_participation_ban(db, person.user_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
@pytest.mark.parametrize(
    ("change", "visible"),
    [
        pytest.param(_remove, False, id="removed"),
        pytest.param(_ban, False, id="banned"),
        pytest.param(_ban_and_unban, True, id="not banned anymore"),
    ],
)
async def test_removed_and_banned_people_are_hidden(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
    change: Callable[[AsyncSession, _Person], Awaitable[None]],
    visible: bool,
) -> None:
    person: Final = await _add_public(db, kind, await _add_event(db))

    await change(db, person)

    await _assert_visible(api, kind, person.contributor_id, visible=visible)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_a_ban_applies_to_all_events_and_a_removal_to_one(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    first: Final = await _add_public(db, kind, await _add_event(db))
    second_id: Final = await add_contributor(db, first.user_id, await _add_event(db, month=6), kind)
    await release_contributor(db, second_id, _PAST)

    async def visible_ids() -> list[list[int]]:
        return [[person.id for person in await _fetch(api, kind, f"/{_YEAR}/{number}")] for number in (1, 2)]

    await ban_from_participation(db, first.user_id)
    assert await visible_ids() == [[], []]

    await end_participation_ban(db, first.user_id)
    await _remove(db, first)
    assert await visible_ids() == [[], [second_id]]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_a_new_application_after_a_removal_is_hidden_until_it_is_approved(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    person: Final = await _add_public(db, kind, await _add_event(db))
    await _remove(db, person)

    await change_profile(db, person.contributor_id, "New", state=RevisionState.PENDING)

    await _assert_visible(api, kind, person.contributor_id, visible=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_a_profile_that_was_never_approved_is_hidden(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    event_id: Final = await _add_event(db)
    contributor_id: Final = await add_contributor(db, await add_user(db), event_id, kind, state=RevisionState.PENDING)
    await release_contributor(db, contributor_id, _PAST)

    for state in (RevisionState.PENDING, RevisionState.REJECTED, RevisionState.DRAFT):
        await change_contributor_state(db, contributor_id, state)
        await _assert_visible(api, kind, contributor_id, visible=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_a_change_of_a_profile_is_hidden_until_it_is_approved(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    person: Final = await _add_public(db, kind, await _add_event(db), "Old")

    await change_profile(db, person.contributor_id, "New", state=RevisionState.PENDING)
    assert [person.name for person in await _fetch(api, kind)] == ["Old"]

    await change_contributor_state(db, person.contributor_id, RevisionState.APPROVED)
    assert [(person.name, person.bio) for person in await _fetch(api, kind)] == [("New", "Bio of New (de)")]


@pytest.mark.asyncio
async def test_setting_the_public_date_keeps_a_change_that_waits_for_approval(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    contributor_id: Final = await add_contributor(db, await add_user(db), event_id, _SPEAKER)
    await change_profile(db, contributor_id, "New", state=RevisionState.PENDING)

    await release_contributor(db, contributor_id, _PAST)

    assert await fetch_pending_changes(db, event_id) == [PendingChange(contributor_id, 2)]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_each_event_has_its_own_people_sorted_by_name(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    for month in (5, 6):
        event_id = await _add_event(
            db,
            month=month,
            frontpage_spotlight_date=_PAST + timedelta(minutes=month),
        )
        for name in (f"b{month}", f"Z{month}", f"Äc{month}", f"A{month}"):
            _ = await _add_public(db, kind, event_id, name)
        _ = await _add_public(db, _TEAM_MEMBER if kind is _SPEAKER else _SPEAKER, event_id, "Other kind")

    names: Final = {
        event: [person.name for person in await _fetch(api, kind, event)]
        for event in (f"/{_YEAR}/1", f"/{_YEAR}/latest", "")
    }

    assert names == {
        f"/{_YEAR}/1": ["A5", "Äc5", "b5", "Z5"],
        f"/{_YEAR}/latest": ["A6", "Äc6", "b6", "Z6"],
        "": ["A6", "Äc6", "b6", "Z6"],
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("kind", "path"), [(_SPEAKER, "speakers"), (_TEAM_MEMBER, "team-members")])
async def test_a_profile_has_the_best_available_language(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
    path: str,
) -> None:
    event_id: Final = await _add_event(db)
    first: Final = await _add_public(db, kind, event_id, "A", ("de", "en", "es"))
    _ = await _add_public(db, kind, event_id, "B")

    people: Final = await _fetch(api, kind, language="es")
    response: Final = await api.get(f"{path}/{first.contributor_id}", params={"language": "es"})

    assert [person.short_bio for person in people] == ["Short bio of A (es)", "Short bio of B (en)"]
    assert [person.language_details.is_language_fallback for person in people] == [False, True]
    assert people[0].photo.variants
    assert ContributorV1.model_validate(response.raise_for_status().json()) == people[0]
    assert response.headers["Content-Language"] == "es"


@pytest.mark.asyncio
async def test_a_speaker_is_not_found_as_a_team_member(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db)
    speaker: Final = await _add_public(db, _SPEAKER, event_id)
    team_member: Final = await _add_public(db, _TEAM_MEMBER, event_id)

    assert (await api.get(f"team-members/{speaker.contributor_id}")).status_code == 404
    assert (await api.get(f"speakers/{team_member.contributor_id}")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["speakers", "team-members"])
@pytest.mark.parametrize(("contributor_id", "status_code"), [(2**31 - 1, 404), (2**31, 422), (0, 422)])
async def test_ids_that_the_database_cannot_store_are_rejected(
    api: httpx.AsyncClient,
    path: str,
    contributor_id: int,
    status_code: int,
) -> None:
    assert (await api.get(f"{path}/{contributor_id}")).status_code == status_code


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ContributorKind)
async def test_a_profile_contains_the_links_of_the_person(
    db: AsyncSession,
    api: httpx.AsyncClient,
    kind: ContributorKind,
) -> None:
    event_id: Final = await _add_event(db, team_members_visible_from=_PAST)
    person: Final = await _add_public(db, kind, event_id, "A")
    other: Final = await _add_public(db, kind, event_id, "B")
    for link_type, url in [
        (SocialLinkType.WEB, "https://example.com/2"),
        (SocialLinkType.GITHUB, "https://example.com/1"),
        (SocialLinkType.WEB, "https://example.com/3"),
    ]:
        _ = await add_social_link(db, person.user_id, link_type, url)
    _ = await add_social_link(db, other.user_id, SocialLinkType.X, "https://example.com/other")

    people: Final = await _fetch(api, kind)

    assert [[(link.type, link.url) for link in person.social_links] for person in people] == [
        [
            (SocialLinkType.GITHUB, "https://example.com/1"),
            (SocialLinkType.WEB, "https://example.com/2"),
            (SocialLinkType.WEB, "https://example.com/3"),
        ],
        [(SocialLinkType.X, "https://example.com/other")],
    ]


@pytest.mark.asyncio
async def test_only_approved_links_are_public(db: AsyncSession, api: httpx.AsyncClient) -> None:
    speaker: Final = await _add_public(db, _SPEAKER, await _add_event(db))
    web: Final = SocialLinkType.WEB
    pending: Final = await add_social_link(
        db,
        speaker.user_id,
        web,
        "https://example.com/pending",
        state=RevisionState.PENDING,
    )
    changed: Final = await add_social_link(db, speaker.user_id, web, "https://example.com/old")
    await change_social_link(db, changed, web, "https://example.com/new", state=RevisionState.PENDING)
    removed: Final = await add_social_link(db, speaker.user_id, web, "https://example.com/removed")
    await change_social_link(db, removed, web, "https://example.com/removed", state=RevisionState.REMOVED)

    assert [link.url for link in (await _fetch(api, _SPEAKER))[0].social_links] == ["https://example.com/old"]

    for link_id, url in [(pending, "https://example.com/pending"), (changed, "https://example.com/new")]:
        await change_social_link(db, link_id, web, url, state=RevisionState.APPROVED)
    assert [link.url for link in (await _fetch(api, _SPEAKER))[0].social_links] == [
        "https://example.com/pending",
        "https://example.com/new",
    ]


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "example.com",
        "https://",
        "https:///path",
        "https://?q=1",
        "https://#bio",
        "https://:80",
        "https://user@",
        "https://example.com@example.org",
        "https://example.com/a b",
        "",
    ],
)
def test_links_have_to_be_web_addresses(url: str) -> None:
    with pytest.raises(ValidationError):
        _ = SocialLinkFields(type=SocialLinkType.WEB, url=url)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://example.com:8080",
        "https://müller.example/@name?a=b:c#d",
        "https://example.com?q=1",
    ],
)
def test_links_can_have_all_parts_of_a_web_address(url: str) -> None:
    assert SocialLinkFields(type=SocialLinkType.WEB, url=url).url == url
