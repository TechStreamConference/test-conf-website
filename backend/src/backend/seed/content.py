"""Writes the first revisions of translated content."""

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.content_languages import SUPPORTED_DISPLAY_LANGUAGES
from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import GLOBAL_VALUE
from backend.models.tables import GlobalKey
from backend.models.tables import StaticPageTranslationFields
from backend.revisions import NO_GAPS
from backend.revisions import AllowedGaps
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import add_revision
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

# To avoid putting large bodies of text into the code, we store them in separate files.
_DATA_PATH = Path(__file__).parent / "data"


def static_page_translations(name: str) -> dict[ContentLanguageTag, BaseModel]:
    """The texts of a static page from the files `<name>.<language tag>.md` in the directory `data`."""
    return {
        language_tag: StaticPageTranslationFields(
            content=(_DATA_PATH / f"{name}.{language_tag}.md").read_text(encoding="utf-8"),
        )
        for language_tag in SUPPORTED_DISPLAY_LANGUAGES
    }


async def is_content_seeded(session: AsyncSession) -> bool:
    """Whether a seeder has already written its content."""
    return await GLOBAL_VALUE.latest_revision(session, GlobalKey.FOOTER_TEXT) is not None


async def seed_translated_content(
    session: AsyncSession,
    entity: VersionedEntity,
    identity: object,
    *,
    fields: BaseModel,
    translations: Mapping[ContentLanguageTag, BaseModel],
    columns: Mapping[str, object] = MappingProxyType({}),
    state: RevisionState = RevisionState.PUBLISHED,
    allowed_gaps: AllowedGaps = NO_GAPS,
) -> None:
    """Adds the first revision of an entity whose only child table is `translation`. Raises a `RuntimeError` if
    the entity already has a revision, so that existing content is never overwritten.
    """
    if await entity.latest_revision(session, identity) is not None:
        message: Final = f"The {entity.name} `{identity}` already exists. Reset the database before seeding it again."
        raise RuntimeError(message)
    _ = await add_revision(
        session,
        entity,
        identity,
        state=state,
        action=RevisionAction.CREATED,
        created_by=None,
        allowed_gaps=allowed_gaps,
        content=RevisionContent(
            fields=fields,
            columns=columns,
            children={
                "translation": [
                    ChildRow(key={"language_tag": language_tag}, fields=translation)
                    for language_tag, translation in translations.items()
                ],
            },
        ),
    )
