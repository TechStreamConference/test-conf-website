"""Reading versioned entities together with their translations."""

from collections.abc import Iterable
from collections.abc import Mapping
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
    rows: Final = (await session.execute(statement)).mappings().all()
    return _group_by_entity(rows, identity_name, fields, translation_fields)


async def fetch_translated_with_removed[Fields: BaseModel, TranslationFields: BaseModel](
    session: AsyncSession,
    entity: VersionedEntity,
    fields: type[Fields],
    translation_fields: type[TranslationFields],
    identities: frozenset[int],
) -> list[TranslatedEntity[Fields, TranslationFields]]:
    """The last public revisions of entities, sorted by their identity. A removed entity has the content from before its
    removal. An entity that was never public is left out.

    @param entity: An entity with a generated identity and the child table `translation`.
    @param fields: The type of the fields of the entity.
    @param translation_fields: The type of the fields of a translation.
    @param identities: The IDs of the entities.
    """
    history: Final = entity.history_view
    translations: Final = entity.child_tables["translation"]
    identity_name: Final = entity.identity_column.name
    last_public: Final = (
        sa
        .select(history.c[identity_name], sa.func.max(history.c.revision).label("revision"))
        .where(history.c[identity_name].in_(identities), history.c.state.in_(entity.workflow.public_states))
        .group_by(history.c[identity_name])
        .subquery("last_public_revisions")
    )
    statement: Final = (
        sa
        .select(
            *history.c,
            *(column for column in translations.c if column.name not in history.c),
            col(ContentLanguage.name).label("language_name"),
        )
        .join(
            last_public,
            sa.and_(
                last_public.c[identity_name] == history.c[identity_name],
                last_public.c.revision == history.c.revision,
            ),
        )
        .join(
            translations,
            sa.and_(
                translations.c[identity_name] == history.c[identity_name],
                translations.c.revision == history.c.revision,
            ),
        )
        .join(ContentLanguage, col(ContentLanguage.tag) == translations.c.language_tag)
        # The rows of an entity have to be adjacent.
        .order_by(history.c[identity_name], translations.c.language_tag)
    )
    rows: Final = (await session.execute(statement)).mappings().all()
    return _group_by_entity(rows, identity_name, fields, translation_fields)


def _group_by_entity[Fields: BaseModel, TranslationFields: BaseModel](
    rows: Iterable[Mapping[Any, Any]],
    identity_name: str,
    fields: type[Fields],
    translation_fields: type[TranslationFields],
) -> list[TranslatedEntity[Fields, TranslationFields]]:
    """Joins the rows of an entity, one per translation. They have to be adjacent."""
    entities: Final[list[TranslatedEntity[Fields, TranslationFields]]] = []
    for row in rows:
        values = dict(row)
        if not entities or entities[-1].identity != values[identity_name]:
            entities.append(
                TranslatedEntity(values[identity_name], values["revision"], fields.model_validate(values), {}, {}),
            )
        entities[-1].translations[values["language_tag"]] = translation_fields.model_validate(values)
        entities[-1].language_names[values["language_tag"]] = values["language_name"]
    return entities
