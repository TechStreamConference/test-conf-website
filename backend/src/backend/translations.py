"""Reading versioned entities together with their translations."""

from collections.abc import Sequence
from typing import Any
from typing import Final
from typing import NamedTuple
from typing import final

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from backend.content_language_selection import language_details_v1_from_selection
from backend.content_language_selection import select_content_language
from backend.models.content_language_types import ContentLanguageTag
from backend.models.responses import LanguageDetailsV1
from backend.models.tables import ContentLanguage
from backend.versioned_entities import VersionedEntity


@final
class TranslatedEntity[Fields: BaseModel, TranslationFields: BaseModel](NamedTuple):
    """The public revision of an entity with all of its translations."""

    identity: int
    revision: int
    fields: Fields
    # The translations and the names of their languages, by language tag.
    translations: dict[ContentLanguageTag, TranslationFields]
    language_names: dict[ContentLanguageTag, str]

    def translate(self, language_ranges: Sequence[str]) -> tuple[TranslationFields, LanguageDetailsV1]:
        """The translation that fits the preferred languages best, and the details about its language.

        @param language_ranges: The preferred languages, most preferred first.
        """
        selection: Final = select_content_language(language_ranges, self.translations)
        return (
            self.translations[selection.language_tag],
            language_details_v1_from_selection(selection, self.language_names),
        )


async def fetch_translated[Fields: BaseModel, TranslationFields: BaseModel](
    session: AsyncSession,
    entity: VersionedEntity,
    fields: type[Fields],
    translation_fields: type[TranslationFields],
    condition: sa.ColumnElement[bool],
    *,
    order_by: Sequence[sa.ColumnElement[Any]] = (),
) -> list[TranslatedEntity[Fields, TranslationFields]]:
    """The public revisions of all entities that fulfill the condition. An entity without translations is left out.

    @param entity: An entity with a generated identity and the child table `translation`.
    @param fields: The type of the fields of the entity.
    @param translation_fields: The type of the fields of a translation.
    @param condition: Refers to the columns of the view of the translations, which has all columns of the entity, too.
    @param order_by: Columns of the same view. Entities with equal values are sorted by their identity.
    """
    view: Final = entity.child_views["translation"]
    identity_name: Final = entity.identity_column.name
    statement: Final = (
        sa
        .select(*view.c, col(ContentLanguage.name).label("language_name"))
        .join(ContentLanguage, col(ContentLanguage.tag) == view.c.language_tag)
        .where(condition)
        # The rows of an entity have to be adjacent.
        .order_by(*order_by, view.c[identity_name], view.c.language_tag)
    )
    entities: Final[list[TranslatedEntity[Fields, TranslationFields]]] = []
    for row in (await session.execute(statement)).mappings().all():
        values = dict(row)
        if not entities or entities[-1].identity != values[identity_name]:
            entities.append(
                TranslatedEntity(values[identity_name], values["revision"], fields.model_validate(values), {}, {}),
            )
        entities[-1].translations[values["language_tag"]] = translation_fields.model_validate(values)
        entities[-1].language_names[values["language_tag"]] = values["language_name"]
    return entities
