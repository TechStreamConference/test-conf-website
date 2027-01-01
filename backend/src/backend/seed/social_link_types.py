"""Adds the types of links that every server starts with.

The icons in `data/social-link-types.json` are from Font Awesome Free (https://fontawesome.com), licensed under
CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
"""

from pathlib import Path
from typing import Final
from typing import final

from pydantic import BaseModel
from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import SOCIAL_LINK_TYPE
from backend.models.tables import SocialLinkTypeFields
from backend.revisions import add_identity
from backend.social_links import SocialLinkType
from backend.social_links import add_social_link_type_revision
from backend.workflows import RevisionAction

_DATA_PATH = Path(__file__).parent / "data" / "social-link-types.json"


@final
class _Entry(BaseModel):
    """A type of links as it is stored in the file."""

    name: str
    icon_path: str
    icon_width: int
    icon_height: int
    hosts: list[str]


async def seed_social_link_types(session: AsyncSession) -> dict[str, int]:
    """Returns the IDs of the types by their name."""
    ids: Final[dict[str, int]] = {}
    for entry in TypeAdapter(list[_Entry]).validate_json(_DATA_PATH.read_bytes()):
        type_id = await add_identity(session, SOCIAL_LINK_TYPE)
        _ = await add_social_link_type_revision(
            session,
            type_id,
            SocialLinkType(
                fields=SocialLinkTypeFields.model_validate(entry.model_dump(exclude={"hosts"})),
                hosts=frozenset(entry.hosts),
            ),
            action=RevisionAction.CREATED,
            created_by=None,
        )
        ids[entry.name] = type_id
    return ids
