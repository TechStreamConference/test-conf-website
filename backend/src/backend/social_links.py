"""The types of the links of people."""

from typing import Annotated
from typing import final

from pydantic import BaseModel
from pydantic import StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import SOCIAL_LINK_TYPE
from backend.models.tables import SocialLinkTypeFields
from backend.models.tables import SocialLinkTypeHostFields
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import WrittenRevision
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

# The name of a host in lower case, such as `youtube.com`.
_Host = Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)+$")]


@final
class SocialLinkType(BaseModel):
    """The complete content of a type of links."""

    fields: SocialLinkTypeFields
    # The hosts that the links usually have. Empty for types that can have any host.
    hosts: frozenset[_Host]


async def add_social_link_type_revision(
    session: AsyncSession,
    type_id: int,
    link_type: SocialLinkType,
    *,
    action: RevisionAction,
    created_by: int | None,
) -> WrittenRevision:
    """Changes the content of a type of links. Raises the same errors as `add_revision`."""
    return await add_revision(
        session,
        SOCIAL_LINK_TYPE,
        type_id,
        state=RevisionState.PUBLISHED,
        action=action,
        created_by=created_by,
        content=RevisionContent(
            fields=link_type.fields,
            children={
                "host": [ChildRow(key={"host": host}, fields=SocialLinkTypeHostFields()) for host in link_type.hosts]
            },
        ),
    )
