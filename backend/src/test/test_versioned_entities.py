from datetime import datetime
from enum import StrEnum
from enum import auto
from typing import Annotated
from typing import Final
from typing import final
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import sqlalchemy as sa
from pydantic import AwareDatetime
from pydantic import BaseModel
from pydantic import Field
from pydantic import StringConstraints
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy_declarative_extensions import Functions
from sqlalchemy_declarative_extensions import Triggers
from sqlalchemy_declarative_extensions import View
from sqlalchemy_declarative_extensions import Views

from backend.versioned_entities import REVISION_TABLE_INFO_KEY
from backend.versioned_entities import VIEW_SOURCES_INFO_KEY
from backend.versioned_entities import ChildTable
from backend.versioned_entities import EnumIdentity
from backend.versioned_entities import ExternalIdentity
from backend.versioned_entities import GeneratedIdentity
from backend.versioned_entities import VersionedEntity
from backend.versioned_entities import _source_tables  # type: ignore[reportPrivateUsage]
from backend.versioned_entities import make_append_only
from backend.workflows import Workflow


@final
class _Format(StrEnum):
    TALK = auto()
    PANEL = auto()


@final
class _PageKind(StrEnum):
    IMPRINT = auto()
    PRIVACY = auto()


@final
class _SimpleFields(BaseModel):
    title: str


@final
class _TranslationFields(BaseModel):
    summary: str


def _metadata_with_users() -> sa.MetaData:
    metadata: Final = sa.MetaData()
    _ = sa.Table("users", metadata, sa.Column("id", sa.Integer, primary_key=True))
    return metadata


def _view_definitions(metadata: sa.MetaData) -> dict[str, str]:
    definitions: Final[dict[str, str]] = {}
    for view in Views.extract(metadata):
        assert isinstance(view, View)
        definitions[view.name] = view.compile_definition()
    return definitions


def _simple_entity(metadata: sa.MetaData, **kwargs: object) -> VersionedEntity:
    return VersionedEntity(
        name="talk",
        workflow=Workflow.REVIEW_AND_APPROVE,
        fields=_SimpleFields,
        metadata=metadata,
        **kwargs,  # type: ignore[reportArgumentType]
    )


def test_names_of_tables_and_views_are_plural() -> None:
    metadata: Final = _metadata_with_users()
    entity: Final = _simple_entity(metadata)

    assert entity.identity_table is not None
    assert entity.identity_table.name == "talk_identities"
    assert entity.revision_table.name == "talk_revisions"
    assert entity.default_view.name == "talks"
    assert entity.history_view.name == "talk_history"
    assert _view_definitions(metadata).keys() == {"talks", "talk_history"}


def test_definition_can_set_the_plural() -> None:
    entity: Final = VersionedEntity(
        name="person",
        plural="people",
        workflow=Workflow.AUTO_PUBLISH,
        fields=_SimpleFields,
        metadata=_metadata_with_users(),
    )

    assert entity.default_view.name == "people"
    assert entity.revision_table.name == "person_revisions"


def test_revision_table_has_the_columns_of_a_revision() -> None:
    entity: Final = _simple_entity(_metadata_with_users())
    revisions: Final = entity.revision_table

    assert [column.name for column in revisions.columns] == [
        "talk_id",
        "revision",
        "title",
        "state",
        "action",
        "created_at",
        "created_by",
    ]
    assert [column.name for column in revisions.primary_key.columns] == ["talk_id", "revision"]
    assert entity.identity_column is revisions.c.talk_id
    assert {key.target_fullname for key in revisions.c.talk_id.foreign_keys} == {"talk_identities.id"}
    assert {key.target_fullname for key in revisions.c.created_by.foreign_keys} == {"users.id"}
    assert revisions.c.created_by.nullable
    assert not revisions.c.created_at.nullable
    assert revisions.info[REVISION_TABLE_INFO_KEY] is True


def test_state_check_allows_only_the_states_of_the_workflow() -> None:
    entity: Final = VersionedEntity(
        name="page",
        workflow=Workflow.AUTO_PUBLISH,
        fields=_SimpleFields,
        metadata=_metadata_with_users(),
    )
    checks: Final = {
        constraint.name: str(constraint.sqltext.compile(compile_kwargs={"literal_binds": True}))
        for constraint in entity.revision_table.constraints
        if isinstance(constraint, sa.CheckConstraint)
    }

    assert checks["ck_page_revisions_state"] == "state IN ('published', 'removed')"
    assert "'edited'" in checks["ck_page_revisions_action"]
    assert checks["ck_page_revisions_revision"] == "revision >= 1"


def test_column_types_are_derived_from_the_fields() -> None:
    @final
    class Fields(BaseModel):
        title: Annotated[str, StringConstraints(max_length=200)]
        description: str
        subtitle: str | None = Field(default=None, max_length=50)
        website: Annotated[str, StringConstraints(max_length=100)] | None
        format: _Format
        duration_minutes: int
        is_keynote: bool
        starts_at: AwareDatetime | None
        reference: UUID

    entity: Final = VersionedEntity(
        name="talk",
        workflow=Workflow.REVIEW_AND_APPROVE,
        fields=Fields,
        metadata=_metadata_with_users(),
    )
    columns: Final = entity.revision_table.c

    assert isinstance(columns.title.type, sa.String)
    assert columns.title.type.length == 200
    assert isinstance(columns.description.type, sa.Text)
    assert isinstance(columns.subtitle.type, sa.String)
    assert columns.subtitle.type.length == 50
    assert columns.subtitle.nullable
    assert isinstance(columns.website.type, sa.String)
    assert columns.website.type.length == 100
    assert columns.website.nullable
    assert not columns.title.nullable
    assert isinstance(columns.format.type, sa.Enum)
    assert not columns.format.type.native_enum
    assert isinstance(columns.duration_minutes.type, sa.Integer)
    assert isinstance(columns.is_keynote.type, sa.Boolean)
    assert isinstance(columns.starts_at.type, sa.DateTime)
    assert columns.starts_at.type.timezone
    assert columns.starts_at.nullable
    assert isinstance(columns.reference.type, sa.Uuid)
    assert any(
        isinstance(constraint, sa.CheckConstraint) and constraint.name == "ck_talk_revisions_format"
        for constraint in entity.revision_table.constraints
    )


@pytest.mark.parametrize("field_type", [float, list[str], object])
def test_unsupported_field_type_is_rejected(field_type: type) -> None:
    fields: Final = type("Fields", (BaseModel,), {"__annotations__": {"value": field_type}})

    with pytest.raises(TypeError, match="`value`"):
        _ = VersionedEntity(
            name="talk",
            workflow=Workflow.REVIEW_AND_APPROVE,
            fields=fields,
            metadata=_metadata_with_users(),
        )


def test_naive_datetime_is_rejected() -> None:
    fields: Final = type("Fields", (BaseModel,), {"__annotations__": {"starts_at": datetime}})

    with pytest.raises(TypeError, match="AwareDatetime"):
        _ = VersionedEntity(
            name="talk",
            workflow=Workflow.REVIEW_AND_APPROVE,
            fields=fields,
            metadata=_metadata_with_users(),
        )


@pytest.mark.parametrize("name", ["Talk", "talk-revision", "1talk", "talk__x", ""])
def test_name_must_be_snake_case(name: str) -> None:
    with pytest.raises(ValueError, match="snake_case"):
        _ = VersionedEntity(
            name=name,
            workflow=Workflow.AUTO_PUBLISH,
            fields=_SimpleFields,
            metadata=_metadata_with_users(),
        )


def test_too_long_identifier_is_rejected() -> None:
    with pytest.raises(ValueError, match="longer than 63"):
        _ = VersionedEntity(
            name="x" * 60,
            workflow=Workflow.AUTO_PUBLISH,
            fields=_SimpleFields,
            metadata=_metadata_with_users(),
        )


def test_generated_identity_has_a_unique_natural_key() -> None:
    entity: Final = _simple_entity(
        _metadata_with_users(),
        identity=GeneratedIdentity(
            natural_key=(
                sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
                sa.Column("kind", sa.Text, nullable=False),
            ),
        ),
    )

    assert entity.identity_table is not None
    assert [column.name for column in entity.identity_table.columns] == ["id", "user_id", "kind"]
    unique: Final = [
        constraint for constraint in entity.identity_table.constraints if isinstance(constraint, sa.UniqueConstraint)
    ]
    assert [[column.name for column in constraint.columns] for constraint in unique] == [["user_id", "kind"]]


def test_generated_identity_can_have_columns_that_are_not_unique() -> None:
    entity: Final = _simple_entity(
        _metadata_with_users(),
        identity=GeneratedIdentity(
            columns=(sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),),
        ),
    )

    assert entity.identity_table is not None
    assert [column.name for column in entity.identity_table.columns] == ["id", "user_id"]
    assert not any(isinstance(constraint, sa.UniqueConstraint) for constraint in entity.identity_table.constraints)


def test_external_identity_creates_no_identity_table() -> None:
    entity: Final = VersionedEntity(
        name="administrator",
        workflow=Workflow.AUTO_PUBLISH,
        fields=_SimpleFields,
        identity=ExternalIdentity(sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"))),
        metadata=_metadata_with_users(),
    )

    assert entity.identity_table is None
    assert entity.identity_column.name == "user_id"
    assert [column.name for column in entity.revision_table.primary_key.columns] == ["user_id", "revision"]


def test_enum_identity_accepts_only_the_members_of_the_enum() -> None:
    entity: Final = VersionedEntity(
        name="page",
        workflow=Workflow.AUTO_PUBLISH,
        fields=_SimpleFields,
        identity=EnumIdentity("kind", _PageKind),
        metadata=_metadata_with_users(),
    )

    assert entity.identity_table is None
    assert entity.identity_column.name == "kind"
    assert not entity.identity_column.nullable
    assert [column.name for column in entity.revision_table.primary_key.columns] == ["kind", "revision"]
    checks: Final = {
        constraint.name: str(constraint.sqltext.compile(compile_kwargs={"literal_binds": True}))
        for constraint in entity.revision_table.constraints
        if isinstance(constraint, sa.CheckConstraint)
    }
    assert checks["ck_page_revisions_kind"] == "kind IN ('imprint', 'privacy')"


def test_child_table_belongs_to_one_revision() -> None:
    entity: Final = _simple_entity(
        _metadata_with_users(),
        children=[
            ChildTable(
                name="translation",
                fields=_TranslationFields,
                key=(sa.Column("language_tag", sa.Text),),
            ),
        ],
    )
    translations: Final = entity.child_tables["translation"]

    assert translations.name == "talk_translation_revisions"
    assert translations.info[REVISION_TABLE_INFO_KEY] is True
    assert [column.name for column in translations.primary_key.columns] == ["talk_id", "revision", "language_tag"]
    foreign_keys: Final = [
        constraint for constraint in translations.constraints if isinstance(constraint, sa.ForeignKeyConstraint)
    ]
    assert len(foreign_keys) == 1
    assert [element.target_fullname for element in foreign_keys[0].elements] == [
        "talk_revisions.talk_id",
        "talk_revisions.revision",
    ]


def test_child_view_has_the_columns_of_the_child_table_and_of_the_revision() -> None:
    metadata: Final = _metadata_with_users()
    entity: Final = _simple_entity(
        metadata,
        children=[
            ChildTable(name="translation", fields=_TranslationFields, key=(sa.Column("language_tag", sa.Text),)),
        ],
    )
    view: Final = entity.child_views["translation"]

    assert view.name == "talk_translations"
    assert [column.name for column in view.columns] == [
        "talk_id",
        "revision",
        "language_tag",
        "summary",
        "title",
        "state",
        "action",
        "created_at",
        "created_by",
    ]
    definition: Final = " ".join(_view_definitions(metadata)["talk_translations"].split())
    assert "talk_translation_revisions.talk_id = current_revisions.talk_id" in definition
    assert "talk_translation_revisions.revision = current_revisions.revision" in definition


def test_child_table_can_set_the_plural_of_its_view() -> None:
    entity: Final = _simple_entity(
        _metadata_with_users(),
        children=[
            ChildTable(
                name="person",
                plural="people",
                fields=_TranslationFields,
                key=(sa.Column("person_id", sa.Integer),),
            ),
        ],
    )

    assert entity.child_tables["person"].name == "talk_person_revisions"
    assert entity.child_views["person"].name == "talk_people"


def test_child_column_with_the_name_of_a_revision_column_is_rejected() -> None:
    with pytest.raises(
        ValueError, match=r"\['title'\] exist in both `talk_translation_revisions` and `talk_revisions`"
    ):
        _ = _simple_entity(
            _metadata_with_users(),
            children=[
                ChildTable(name="translation", fields=_SimpleFields, key=(sa.Column("language_tag", sa.Text),)),
            ],
        )


def _entity_with_repeated_format(*, foreign_key_columns: list[str], nullable: bool) -> VersionedEntity:
    """An entity whose child table repeats the column `format` of the revision table and has a foreign key that contains
    the given columns.
    """
    return _simple_entity(
        _metadata_with_users(),
        columns=[sa.Column("format", sa.Text, nullable=False)],
        constraints=[sa.UniqueConstraint(*foreign_key_columns)],
        children=[
            ChildTable(
                name="speaker",
                fields=_TranslationFields,
                key=(sa.Column("contributor_id", sa.Integer),),
                columns=(sa.Column("format", sa.Text, nullable=nullable),),
                constraints=(
                    sa.ForeignKeyConstraint(
                        foreign_key_columns,
                        [f"talk_revisions.{column}" for column in foreign_key_columns],
                    ),
                ),
            ),
        ],
    )


def test_child_column_can_repeat_a_revision_column_that_a_foreign_key_keeps_equal() -> None:
    entity: Final = _entity_with_repeated_format(
        foreign_key_columns=["talk_id", "revision", "format"],
        nullable=False,
    )

    assert [column.name for column in entity.child_views["speaker"].columns].count("format") == 1


@pytest.mark.parametrize(
    ("foreign_key_columns", "nullable"),
    [
        (["format"], False),
        (["talk_id", "format"], False),
        (["talk_id", "revision", "format"], True),
    ],
    ids=["other entity or revision", "other revision", "nullable"],
)
def test_child_column_that_may_differ_from_the_revision_is_rejected(
    foreign_key_columns: list[str],
    nullable: bool,
) -> None:
    with pytest.raises(ValueError, match=r"\['format'\] exist in both"):
        _ = _entity_with_repeated_format(foreign_key_columns=foreign_key_columns, nullable=nullable)


def test_change_id_takes_its_values_from_a_sequence() -> None:
    entity: Final = _simple_entity(_metadata_with_users(), change_id=True)
    change_id: Final = entity.revision_table.c.change_id

    assert isinstance(change_id.identity, sa.Identity)
    assert change_id.unique
    assert not change_id.nullable


def test_extra_columns_and_constraints_are_added() -> None:
    entity: Final = _simple_entity(
        _metadata_with_users(),
        columns=[sa.Column("format", sa.Text, nullable=False)],
        constraints=[sa.UniqueConstraint("talk_id", "revision", "format", name="uq_talk_revisions_format")],
    )

    assert "format" in entity.revision_table.c
    assert any(constraint.name == "uq_talk_revisions_format" for constraint in entity.revision_table.constraints)


def test_revision_and_child_tables_are_append_only() -> None:
    metadata: Final = _metadata_with_users()
    _ = _simple_entity(
        metadata,
        children=[ChildTable(name="translation", fields=_TranslationFields, key=(sa.Column("language_tag", sa.Text),))],
    )
    _ = VersionedEntity(name="page", workflow=Workflow.AUTO_PUBLISH, fields=_SimpleFields, metadata=metadata)

    triggers: Final = Triggers.extract(metadata)
    functions: Final = Functions.extract(metadata)
    assert triggers is not None
    assert functions is not None
    assert {(trigger.on, trigger.name) for trigger in triggers} == {
        ("talk_revisions", "talk_revisions_append_only"),
        ("talk_revisions", "talk_revisions_append_only_truncate"),
        ("talk_translation_revisions", "talk_translation_revisions_append_only"),
        ("talk_translation_revisions", "talk_translation_revisions_append_only_truncate"),
        ("page_revisions", "page_revisions_append_only"),
        ("page_revisions", "page_revisions_append_only_truncate"),
    }
    assert [function.name for function in functions] == ["reject_append_only_changes"]


def test_other_tables_can_be_append_only() -> None:
    metadata: Final = sa.MetaData()
    table: Final = sa.Table("used_tokens", metadata, sa.Column("id", sa.Integer, primary_key=True))

    make_append_only(table)

    triggers: Final = Triggers.extract(metadata)
    assert triggers is not None
    assert [trigger.name for trigger in triggers] == ["used_tokens_append_only", "used_tokens_append_only_truncate"]


def test_views_record_the_tables_they_read() -> None:
    metadata: Final = _metadata_with_users()
    _ = _simple_entity(
        metadata,
        children=[
            ChildTable(name="translation", fields=_TranslationFields, key=(sa.Column("language_tag", sa.Text),)),
        ],
    )

    assert metadata.info[VIEW_SOURCES_INFO_KEY] == {
        "talks": frozenset({"talk_revisions"}),
        "talk_history": frozenset({"talk_revisions"}),
        "talk_translations": frozenset({"talk_revisions", "talk_translation_revisions"}),
    }


def test_source_tables_include_joins_and_subqueries() -> None:
    metadata: Final = _metadata_with_users()
    entity: Final = _simple_entity(metadata)
    revisions: Final = entity.revision_table
    users: Final = metadata.tables["users"]

    joined: Final = sa.select(revisions.c.title, users.c.id).join(users, users.c.id == revisions.c.created_by)
    nested: Final = sa.select(revisions.c.title).where(revisions.c.created_by.in_(sa.select(users.c.id)))

    assert _source_tables(joined) == {"talk_revisions", "users"}
    assert _source_tables(nested) == {"talk_revisions", "users"}


def test_default_view_shows_the_latest_public_revision_unless_removed() -> None:
    metadata: Final = _metadata_with_users()
    _ = _simple_entity(metadata)
    views: Final = _view_definitions(metadata)

    default: Final = " ".join(views["talks"].split())
    assert "DISTINCT ON (talk_revisions.talk_id)" in default
    assert "talk_revisions.state IN ('approved', 'removed')" in default
    assert "ORDER BY talk_revisions.talk_id, talk_revisions.revision DESC" in default
    assert default.endswith("WHERE latest.state IN ('approved')")
    assert " ".join(views["talk_history"].split()).endswith("FROM talk_revisions")


@pytest.mark.asyncio
@pytest.mark.parametrize("latest", [None, 3])
async def test_latest_revision_queries_the_highest_revision(latest: int | None) -> None:
    entity: Final = _simple_entity(_metadata_with_users())
    session: Final = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = latest

    assert await entity.latest_revision(session, 7) == latest
    statement: Final = session.scalar.await_args.args[0]
    assert "max(talk_revisions.revision)" in str(statement)
    assert "talk_revisions.talk_id = :talk_id_1" in str(statement)


@pytest.mark.asyncio
async def test_latest_revision_rejects_a_non_integer() -> None:
    entity: Final = _simple_entity(_metadata_with_users())
    session: Final = AsyncMock(spec=AsyncSession)
    session.scalar.return_value = "3"

    with pytest.raises(TypeError, match="integer"):
        _ = await entity.latest_revision(session, 7)


def test_required_fields_have_to_exist() -> None:
    with pytest.raises(ValueError, match="no fields with the names.*'unknown'"):
        _ = VersionedEntity(
            name="talk",
            workflow=Workflow.AUTO_PUBLISH,
            fields=_TranslationFields,
            required_fields=frozenset({"unknown"}),
            metadata=sa.MetaData(),
        )
