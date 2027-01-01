"""Adds users and their rights."""

from datetime import datetime
from typing import Final
from uuid import UUID
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import ADMINISTRATOR
from backend.models.tables import CONTRIBUTOR_RELEASE
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import PARTICIPATION_BAN
from backend.models.tables import SOCIAL_LINK
from backend.models.tables import SOCIAL_LINK_TYPE
from backend.models.tables import Account
from backend.models.tables import AdministratorFields
from backend.models.tables import ContributorKind
from backend.models.tables import ContributorReleaseFields
from backend.models.tables import EventContributorFields
from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import ParticipationBanFields
from backend.models.tables import PermissionLevel
from backend.models.tables import SocialLinkFields
from backend.models.tables import SocialLinkTypeFields
from backend.models.tables import User
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.social_links import SocialLinkType
from backend.social_links import add_social_link_type_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_image


async def add_user(session: AsyncSession) -> int:
    """Adds a user without an account and returns their ID."""
    user: Final = User()
    session.add(user)
    await session.flush()
    if user.id is None:
        raise RuntimeError("A flushed user always has an ID.")
    return user.id


async def add_account(session: AsyncSession) -> int:
    """Adds a user with an account and returns their ID."""
    user_id: Final = await add_user(session)
    session.add(
        Account(user_id=user_id, zitadel_user_id=str(uuid4()), email="user@example.com", username=f"user-{user_id}"),
    )
    await session.flush()
    return user_id


async def make_administrator(session: AsyncSession, user_id: int, level: PermissionLevel) -> None:
    _ = await add_revision(
        session,
        ADMINISTRATOR,
        user_id,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.CREATED,
        created_by=None,
        content=RevisionContent(fields=AdministratorFields(permission_level=level)),
    )


async def ban_from_participation(session: AsyncSession, user_id: int) -> None:
    _ = await add_revision(
        session,
        PARTICIPATION_BAN,
        user_id,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.CREATED,
        created_by=None,
        content=RevisionContent(fields=ParticipationBanFields(note="Reason")),
    )


async def end_participation_ban(session: AsyncSession, user_id: int) -> None:
    _ = await add_revision(
        session,
        PARTICIPATION_BAN,
        user_id,
        state=RevisionState.REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )


async def add_contributor(
    session: AsyncSession,
    user_id: int,
    event_id: int,
    kind: ContributorKind,
    *,
    name: str = "Name",
    state: RevisionState = RevisionState.APPROVED,
    languages: tuple[str, ...] = ("de", "en"),
    photo_id: UUID | None = None,
) -> int:
    """Adds a speaker or a team member with a complete profile and returns the ID of the contributor."""
    contributor_id: Final = await add_identity(
        session,
        EVENT_CONTRIBUTOR,
        user_id=user_id,
        event_id=event_id,
        kind=kind,
    )
    await change_profile(session, contributor_id, name, state=state, languages=languages, photo_id=photo_id)
    return contributor_id


async def change_profile(
    session: AsyncSession,
    contributor_id: int,
    name: str,
    *,
    state: RevisionState = RevisionState.APPROVED,
    languages: tuple[str, ...] = ("de", "en"),
    photo_id: UUID | None = None,
) -> None:
    """Adds a revision with a complete profile, which has a new photo unless there is a `photo_id`."""
    _ = await add_revision(
        session,
        EVENT_CONTRIBUTOR,
        contributor_id,
        state=state,
        action=RevisionAction.EDITED,
        created_by=None,
        content=RevisionContent(
            fields=EventContributorFields(name=name, photo_id=photo_id or await add_image(session)),
            children={
                "translation": [
                    ChildRow(
                        key={"language_tag": language},
                        fields=EventContributorTranslationFields(
                            short_bio=f"Short bio of {name} ({language})",
                            bio=f"Bio of {name} ({language})",
                        ),
                    )
                    for language in languages
                ],
            },
            columns={"copied_from": None},
        ),
    )


async def change_contributor_state(session: AsyncSession, contributor_id: int, state: RevisionState) -> None:
    """Adds a revision with another state and the same profile."""
    _ = await add_revision(
        session,
        EVENT_CONTRIBUTOR,
        contributor_id,
        state=state,
        action=RevisionAction.EDITED,
        created_by=None,
    )


async def release_contributor(session: AsyncSession, contributor_id: int, visible_from: datetime) -> None:
    """Sets the date from which the speaker or team member is public."""
    _ = await add_revision(
        session,
        CONTRIBUTOR_RELEASE,
        contributor_id,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.EDITED,
        created_by=None,
        content=RevisionContent(fields=ContributorReleaseFields(visible_from=visible_from)),
    )


async def add_social_link_type(session: AsyncSession, name: str) -> int:
    """Adds a type of links and returns its ID."""
    type_id: Final = await add_identity(session, SOCIAL_LINK_TYPE)
    _ = await add_social_link_type_revision(
        session,
        type_id,
        SocialLinkType(
            fields=SocialLinkTypeFields(name=name, icon_path="M0 0h8v8z", icon_width=8, icon_height=16),
            hosts=frozenset({"example.com"}),
        ),
        action=RevisionAction.CREATED,
        created_by=None,
    )
    return type_id


async def add_social_link(
    session: AsyncSession,
    user_id: int,
    link_type_id: int,
    url: str,
    *,
    state: RevisionState = RevisionState.APPROVED,
) -> int:
    """Adds a link of a user and returns its ID."""
    link_id: Final = await add_identity(session, SOCIAL_LINK, user_id=user_id)
    await change_social_link(session, link_id, link_type_id, url, state=state)
    return link_id


async def change_social_link(
    session: AsyncSession,
    link_id: int,
    link_type_id: int,
    url: str,
    *,
    state: RevisionState,
) -> None:
    _ = await add_revision(
        session,
        SOCIAL_LINK,
        link_id,
        state=state,
        action=RevisionAction.EDITED,
        created_by=None,
        content=RevisionContent(fields=SocialLinkFields(social_link_type_id=link_type_id, url=url)),
    )
