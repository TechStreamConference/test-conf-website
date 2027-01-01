"""The roles of a user, and dependencies that let only users with certain roles use a route.

Roles are computed from the database on every request. A change that needs a role checks it again in its transaction,
while it holds the lock that protects the role, because the role could be taken away after the dependency ran.
"""

from enum import StrEnum
from enum import auto
from typing import Annotated
from typing import Final
from typing import NamedTuple
from typing import final

from fastapi import Depends
from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.administrators import fetch_permission_level
from backend.database import get_session
from backend.models.responses import MissingRoleResponseV1
from backend.models.tables import PermissionLevel
from backend.participation_bans import is_banned_from_participation
from backend.session import AuthenticatedSession
from backend.session import get_current_user
from backend.utils import create_http_exception


@final
class Role(StrEnum):
    OWNER = auto()
    ADMIN = auto()
    SPEAKER = auto()
    TEAM_MEMBER = auto()


@final
class UserPermissions(NamedTuple):
    # Contains `ADMIN` for every owner.
    roles: frozenset[Role]
    # Whether the user is banned from taking part in events.
    participation_banned: bool


async def fetch_permissions(session: AsyncSession, user_id: int) -> UserPermissions:
    roles: Final[set[Role]] = set()
    match await fetch_permission_level(session, user_id):
        case PermissionLevel.OWNER:
            roles.update({Role.OWNER, Role.ADMIN})
        case PermissionLevel.ADMIN:
            roles.add(Role.ADMIN)
        case None:
            pass
    return UserPermissions(
        roles=frozenset(roles),
        participation_banned=await is_banned_from_participation(session, user_id),
    )


@final
class RequireAnyRole:
    """A dependency that returns the current user if they have at least one of the given roles.

    Otherwise, the request is rejected with status code 403, or with 401 if nobody is logged in. A route that needs
    several roles at the same time uses one dependency for each of them.
    """

    def __init__(self, first: Role, *others: Role) -> None:
        self._roles: Final = frozenset({first, *others})

    async def __call__(
        self,
        authenticated: Annotated[AuthenticatedSession, Depends(get_current_user)],
        session: Annotated[AsyncSession, Depends(get_session)],
    ) -> AuthenticatedSession:
        permissions: Final = await fetch_permissions(session, authenticated.account.user_id)
        if self._roles.isdisjoint(permissions.roles):
            raise create_http_exception(status.HTTP_403_FORBIDDEN, MissingRoleResponseV1())
        return authenticated
