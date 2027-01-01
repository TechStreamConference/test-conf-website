"""Tests the speakers and team members of events against a real PostgreSQL database."""

from datetime import date
from typing import Final

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.contributors import PendingChange
from backend.contributors import fetch_pending_changes
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import ContributorKind
from backend.models.tables import EventContributorFields
from backend.revisions import MissingValuesError
from backend.revisions import RevisionContent
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.roles import Role
from backend.roles import fetch_permissions
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_event
from .content import event_fields
from .people import add_contributor
from .people import add_user
from .people import ban_from_participation
from .people import change_contributor_state
from .people import end_participation_ban

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_SPEAKER = ContributorKind.SPEAKER
_TEAM_MEMBER = ContributorKind.TEAM_MEMBER
_DRAFT = RevisionState.DRAFT
_PENDING = RevisionState.PENDING
_APPROVED = RevisionState.APPROVED
_REJECTED = RevisionState.REJECTED
_REMOVED = RevisionState.REMOVED


async def _add_event(db: AsyncSession) -> int:
    return await add_event(db, event_fields(date(2098, 5, 1)))


async def _roles(db: AsyncSession, user_id: int) -> frozenset[Role]:
    return (await fetch_permissions(db, user_id)).roles


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("states", "has_role"),
    [
        pytest.param([_DRAFT], False, id="draft"),
        pytest.param([_PENDING], False, id="waiting"),
        pytest.param([_PENDING, _DRAFT], False, id="withdrawn"),
        pytest.param([_PENDING, _REJECTED], False, id="rejected"),
        pytest.param([_APPROVED], True, id="approved"),
        pytest.param([_APPROVED, _PENDING], True, id="approved with a waiting change"),
        pytest.param([_APPROVED, _PENDING, _DRAFT], True, id="approved with a withdrawn change"),
        pytest.param([_APPROVED, _PENDING, _REJECTED], True, id="approved with a rejected change"),
        pytest.param([_APPROVED, _REMOVED], False, id="removed"),
        pytest.param([_APPROVED, _REMOVED, _PENDING], False, id="applied again after removal"),
        pytest.param([_APPROVED, _REMOVED, _APPROVED], True, id="approved again after removal"),
    ],
)
@pytest.mark.parametrize(("kind", "role"), [(_SPEAKER, Role.SPEAKER), (_TEAM_MEMBER, Role.TEAM_MEMBER)])
async def test_only_approved_contributors_have_the_role(
    db: AsyncSession,
    kind: ContributorKind,
    role: Role,
    states: list[RevisionState],
    has_role: bool,
) -> None:
    user_id: Final = await add_user(db)
    contributor_id: Final = await add_contributor(db, user_id, await _add_event(db), kind, state=states[0])
    for state in states[1:]:
        await change_contributor_state(db, contributor_id, state)

    assert await _roles(db, user_id) == (frozenset({role}) if has_role else frozenset())


@pytest.mark.asyncio
async def test_the_role_is_kept_while_the_user_contributes_to_another_event(db: AsyncSession) -> None:
    user_id: Final = await add_user(db)
    contributor_ids: Final = [
        await add_contributor(db, user_id, await _add_event(db), _SPEAKER),
        await add_contributor(db, user_id, await _add_event(db), _SPEAKER),
    ]

    await change_contributor_state(db, contributor_ids[0], _REMOVED)
    assert await _roles(db, user_id) == {Role.SPEAKER}

    await change_contributor_state(db, contributor_ids[1], _REMOVED)
    assert await _roles(db, user_id) == frozenset()


@pytest.mark.asyncio
async def test_banned_contributors_lose_their_roles_until_the_ban_ends(db: AsyncSession) -> None:
    user_id: Final = await add_user(db)
    event_id: Final = await _add_event(db)
    for kind in ContributorKind:
        _ = await add_contributor(db, user_id, event_id, kind)

    await ban_from_participation(db, user_id)
    assert await _roles(db, user_id) == frozenset()

    await end_participation_ban(db, user_id)
    assert await _roles(db, user_id) == {Role.SPEAKER, Role.TEAM_MEMBER}


@pytest.mark.asyncio
async def test_pending_changes_are_the_latest_revisions_that_wait_for_approval(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    expected: Final[list[PendingChange]] = []
    for states in [
        [_PENDING],
        [_APPROVED, _PENDING],
        [_APPROVED],
        [_PENDING, _REJECTED],
        [_PENDING, _DRAFT],
        [_PENDING, _APPROVED],
    ]:
        contributor_id = await add_contributor(db, await add_user(db), event_id, _SPEAKER, state=states[0])
        for state in states[1:]:
            await change_contributor_state(db, contributor_id, state)
        if states[-1] == _PENDING:
            expected.append(PendingChange(contributor_id, len(states)))
    _ = await add_contributor(db, await add_user(db), await _add_event(db), _SPEAKER, state=_PENDING)

    assert len(expected) == 2
    assert await fetch_pending_changes(db, event_id) == expected


@pytest.mark.asyncio
async def test_an_incomplete_profile_can_wait_for_approval_but_not_be_approved(db: AsyncSession) -> None:
    contributor_id: Final = await add_identity(
        db,
        EVENT_CONTRIBUTOR,
        user_id=await add_user(db),
        event_id=await _add_event(db),
        kind=_TEAM_MEMBER,
    )
    _ = await add_revision(
        db,
        EVENT_CONTRIBUTOR,
        contributor_id,
        state=_PENDING,
        action=RevisionAction.CREATED,
        created_by=None,
        content=RevisionContent(
            fields=EventContributorFields(name="", photo_id=None),
            children={"translation": []},
            columns={"copied_from": None},
        ),
    )

    with pytest.raises(MissingValuesError) as exc_info:
        await change_contributor_state(db, contributor_id, _APPROVED)

    assert exc_info.value.field_names == {"name", "photo_id"}


@pytest.mark.asyncio
async def test_a_user_has_one_entry_per_event_and_kind(db: AsyncSession) -> None:
    user_id: Final = await add_user(db)
    event_id: Final = await _add_event(db)
    for kind in ContributorKind:
        _ = await add_contributor(db, user_id, event_id, kind)

    with pytest.raises(IntegrityError):
        _ = await add_contributor(db, user_id, event_id, _SPEAKER)
