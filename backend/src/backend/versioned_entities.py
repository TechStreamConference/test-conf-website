"""Versioned entities: one definition in Python generates the identity table, the revision table, the child tables, the
trigger that keeps revisions append-only, the default view, the history view and the views of the child tables.
"""

import re
import types
import typing
from collections.abc import Callable
from collections.abc import Iterable
from collections.abc import Mapping
from collections.abc import Sequence
from datetime import date
from enum import Enum
from enum import StrEnum
from typing import Annotated
from typing import Any
from typing import Final
from typing import NamedTuple
from typing import final
from uuid import UUID

import annotated_types
import sqlalchemy as sa
from pydantic import AwareDatetime
from pydantic import BaseModel
from pydantic import StringConstraints
from pydantic.fields import FieldInfo
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.visitors import iterate
from sqlalchemy_declarative_extensions import register_function
from sqlalchemy_declarative_extensions import register_trigger
from sqlalchemy_declarative_extensions import register_view
from sqlalchemy_declarative_extensions.dialects.postgresql import Function
from sqlalchemy_declarative_extensions.dialects.postgresql import Trigger
from sqlalchemy_declarative_extensions.dialects.postgresql import View
from sqlmodel import SQLModel

from backend.workflows import RevisionAction
from backend.workflows import RevisionState
from backend.workflows import Workflow

type _AnyColumn = sa.Column[Any]

# The transaction-local setting that lets changes of append-only rows pass the trigger.
ALLOW_REVISION_CHANGES_SETTING = "app.allow_revision_changes"

# The key in `sa.Table.info` that marks a table whose rows belong to revisions: a revision table or a child table.
REVISION_TABLE_INFO_KEY = "is_revision_table"

# The key in `sa.MetaData.info` of a `dict` that maps the name of each generated view to the names of the tables it
# reads, as a `frozenset`.
VIEW_SOURCES_INFO_KEY = "versioned_entity_view_sources"

_SNAKE_CASE_PATTERN = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")

# PostgreSQL truncates longer identifiers, which would make generated names collide or differ from the definition.
_MAX_IDENTIFIER_LENGTH = 63

_APPEND_ONLY_FUNCTION = Function(
    "reject_append_only_changes",
    f"""
BEGIN
    IF current_setting('{ALLOW_REVISION_CHANGES_SETTING}', true) = 'on' THEN
        RETURN CASE TG_OP WHEN 'DELETE' THEN OLD ELSE NEW END;
    END IF;
    RAISE EXCEPTION 'Rows of % are append-only', TG_TABLE_NAME;
END
""",
    returns="trigger",
    language="plpgsql",
)


@final
class GeneratedIdentity(NamedTuple):
    """An identity table `<name>_identities` with the primary key `id`. The columns of the natural key are added to it
    and get a unique constraint together.
    """

    natural_key: tuple[_AnyColumn, ...] = ()
    # Further columns that never change for an entity, but don't identify it, such as the event of a talk.
    columns: tuple[_AnyColumn, ...] = ()


@final
class ExternalIdentity(NamedTuple):
    """An identity that exists outside of the entity, such as a row of another table. The column becomes the identity
    column of the revisions, and no identity table is generated.
    """

    column: _AnyColumn


@final
class EnumIdentity(NamedTuple):
    """An identity that is a member of an enum. The identity column of the revisions is named `column_name`, and no
    identity table is generated.
    """

    column_name: str
    enum: type[StrEnum]


type _Identity = GeneratedIdentity | ExternalIdentity | EnumIdentity


# The values of all columns of the rows of a child table, by the values of their `key` columns.
type ChildRows = Mapping[tuple[object, ...], Mapping[str, object]]


@final
class ChildTable(NamedTuple):
    """A table `<entity name>_<name>_revisions` whose rows belong to one revision, such as translations. Its primary key
    is the identity column, the revision and the `key` columns.
    """

    # The singular snake_case name of one row, such as `translation`.
    name: str
    fields: type[BaseModel]
    key: tuple[_AnyColumn, ...]
    # The plural of `name`, which names the view `<entity name>_<plural>`. Without it, the plural is `name` with an "s".
    plural: str | None = None
    columns: tuple[_AnyColumn, ...] = ()
    constraints: tuple[sa.Constraint, ...] = ()
    # The rows that every public revision must have, given by the values of their `key` columns.
    required_keys: frozenset[tuple[object, ...]] = frozenset()
    # The names of the fields that must not be empty in a public revision.
    required_fields: frozenset[str] = frozenset()
    # Whether every public revision needs at least one row.
    requires_rows: bool = False
    # Further rows that a public revision must have, if they depend on the other content of the revision. Gets the rows
    # of all child tables by the name of the table, and returns the values of the `key` columns.
    find_required_keys: Callable[[Mapping[str, ChildRows]], frozenset[tuple[object, ...]]] | None = None


# A generated identity table without a natural key.
_NO_NATURAL_KEY = GeneratedIdentity()


def _identifier(name: str) -> str:
    if len(name) > _MAX_IDENTIFIER_LENGTH:
        message: Final = f"The identifier `{name}` is longer than {_MAX_IDENTIFIER_LENGTH} characters."
        raise ValueError(message)
    return name


def _require_snake_case(name: str) -> str:
    if _SNAKE_CASE_PATTERN.fullmatch(name) is None:
        message: Final = f"`{name}` is not a snake_case name."
        raise ValueError(message)
    return name


def _require_field_names(fields: type[BaseModel], names: frozenset[str]) -> frozenset[str]:
    unknown_names: Final = sorted(names - fields.model_fields.keys())
    if unknown_names:
        message: Final = f"`{fields.__name__}` has no fields with the names {unknown_names}."
        raise ValueError(message)
    return names


def _enum_values(enum: type[Enum]) -> list[str]:
    return [str(member.value) for member in enum]


def _enum_type(enum: type[StrEnum]) -> sa.Enum:
    # Stored as `VARCHAR` with a separate check constraint instead of a PostgreSQL enum type. Several tables can then
    # use the same enum without sharing a type, which autogenerated migrations can't create more than once.
    return sa.Enum(
        enum,
        native_enum=False,
        create_constraint=False,
        values_callable=_enum_values,
    )


def _in_check(table_name: str, column_name: str, values: Sequence[str]) -> sa.CheckConstraint:
    return sa.CheckConstraint(
        sa.column(column_name).in_(values),
        name=_identifier(f"ck_{table_name}_{column_name}"),
    )


def enum_column(name: str, enum: type[StrEnum]) -> sa.Column[str]:
    """A column of an identity table for a member of an enum. The table gets a check constraint for its values."""
    return sa.Column(name, _enum_type(enum), nullable=False)


def _without_none(annotation: object) -> tuple[object, bool]:
    """Splits `T | None` into `T` and whether `None` was part of the annotation."""
    if typing.get_origin(annotation) in {typing.Union, types.UnionType}:
        arguments: Final = typing.get_args(annotation)
        others: Final = [argument for argument in arguments if argument is not type(None)]
        if len(others) == 1 and len(others) < len(arguments):
            return others[0], True
    return annotation, False


def _max_length(metadata: Iterable[object]) -> int | None:
    for item in metadata:
        if isinstance(item, StringConstraints | annotated_types.MaxLen) and item.max_length is not None:
            return item.max_length
    return None


def _field_column(table_name: str, name: str, field: FieldInfo) -> tuple[_AnyColumn, list[sa.CheckConstraint]]:
    """Derives the column of a field from its type and its constraints."""
    annotation, nullable = _without_none(field.annotation)
    metadata: Final = [*field.metadata]
    if typing.get_origin(annotation) is Annotated:
        # In `Annotated[T, ...] | None`, the constraints belong to the type and not to the field.
        annotation, *constraints = typing.get_args(annotation)
        metadata.extend(constraints)
    checks: Final[list[sa.CheckConstraint]] = []
    column_type: sa.types.TypeEngine[Any]
    if annotation is bool:
        column_type = sa.Boolean()
    elif annotation is int:
        column_type = sa.Integer()
    elif annotation is str:
        max_length: Final = _max_length(metadata)
        column_type = sa.Text() if max_length is None else sa.String(max_length)
    elif annotation is AwareDatetime:
        column_type = sa.DateTime(timezone=True)
    elif annotation is date:
        column_type = sa.Date()
    elif annotation is UUID:
        column_type = sa.Uuid()
    elif isinstance(annotation, type) and issubclass(annotation, StrEnum):
        column_type = _enum_type(annotation)
        checks.append(_in_check(table_name, name, _enum_values(annotation)))
    else:
        message: Final = (
            f"The field `{name}` of `{table_name}` has the type `{annotation}`, which has no column type. "
            + "Supported are `bool`, `int`, `str`, `AwareDatetime`, `date`, `UUID`, `StrEnum` subclasses, "
            + "and these types with `| None`."
        )
        raise TypeError(message)
    return sa.Column(name, column_type, nullable=nullable), checks


def _field_columns(table_name: str, fields: type[BaseModel]) -> tuple[list[_AnyColumn], list[sa.CheckConstraint]]:
    columns: Final[list[_AnyColumn]] = []
    checks: Final[list[sa.CheckConstraint]] = []
    for name, field in fields.model_fields.items():
        column, field_checks = _field_column(table_name, _require_snake_case(name), field)
        columns.append(column)
        checks.extend(field_checks)
    return columns, checks


def make_append_only(table: sa.Table) -> None:
    """Adds triggers that reject `UPDATE`, `DELETE` and `TRUNCATE` on the table, unless the transaction set
    `app.allow_revision_changes` to `on`.
    """
    functions: Final = table.metadata.info.get("functions")
    if functions is None or _APPEND_ONLY_FUNCTION not in functions:
        register_function(table.metadata, _APPEND_ONLY_FUNCTION)
    register_trigger(
        table.metadata,
        Trigger.before(
            "update",
            "delete",
            on=table.name,
            execute=_APPEND_ONLY_FUNCTION.name,
            name=_identifier(f"{table.name}_append_only"),
        ).for_each_row(),
    )
    # PostgreSQL only fires `TRUNCATE` triggers once per statement, so this needs a trigger of its own.
    register_trigger(
        table.metadata,
        Trigger.before(
            "truncate",
            execute=_APPEND_ONLY_FUNCTION.name,
            on=table.name,
            name=_identifier(f"{table.name}_append_only_truncate"),
        ).for_each_statement(),
    )


def _plural(name: str, plural: str | None) -> str:
    return _require_snake_case(plural if plural is not None else f"{name}s")


def _view_table(name: str, columns: Iterable[_AnyColumn]) -> sa.TableClause:
    """A selectable with the names and the types of `columns` under the name of a view."""
    return sa.table(name, *(sa.column(column.name, column.type) for column in columns))


def _register_view(
    metadata: sa.MetaData,
    view: sa.TableClause,
    definition: sa.Select[*tuple[Any, ...]],
) -> None:
    register_view(metadata, View(view.name, _compile(definition)))
    metadata.info.setdefault(VIEW_SOURCES_INFO_KEY, {})[view.name] = _source_tables(definition)


def _source_tables(definition: sa.Select[*tuple[Any, ...]]) -> frozenset[str]:
    """The names of all tables that the definition reads, including those in subqueries and joins."""
    return frozenset(element.name for element in iterate(definition) if isinstance(element, sa.Table))


def _compile(statement: sa.Select[*tuple[Any, ...]]) -> str:
    return str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


@final
class VersionedEntity:
    """The definition of a versioned entity. Creating it adds the tables, the triggers and the views of the entity to
    `metadata`.

    @param name: The singular snake_case name of the entity, such as `talk`.
    @param workflow: The workflow whose states the revisions can have.
    @param fields: The data of the entity. Each field becomes a column of the revision table.
    @param identity: Where the identity of the entity is stored.
    @param plural: The plural of `name`, which names the default view. Without it, the plural is `name` with an "s".
    @param children: Tables whose rows belong to one revision, such as translations.
    @param columns: Further columns of the revision table that are not part of `fields`.
    @param constraints: Further constraints of the revision table.
    @param required_fields: The names of the fields that must not be empty in a public revision.
    @param change_id: Whether the revision table gets the column `change_id`, which takes its values from a sequence.
    @param metadata: The metadata that gets the tables, the triggers and the views.
    """

    def __init__(
        self,
        *,
        name: str,
        workflow: Workflow,
        fields: type[BaseModel],
        identity: _Identity = _NO_NATURAL_KEY,
        plural: str | None = None,
        children: Sequence[ChildTable] = (),
        columns: Sequence[_AnyColumn] = (),
        constraints: Sequence[sa.Constraint] = (),
        required_fields: frozenset[str] = frozenset(),
        change_id: bool = False,
        metadata: sa.MetaData = SQLModel.metadata,
    ) -> None:
        self.name: Final = _require_snake_case(name)
        self.plural: Final = _plural(name, plural)
        self.workflow: Final = workflow
        self.fields: Final = fields
        self.required_fields: Final = _require_field_names(fields, required_fields)
        for child in children:
            _ = _require_field_names(child.fields, child.required_fields)

        identity_table, identity_column, identity_checks = self._identity(identity, metadata)
        self.identity_table: Final = identity_table
        # The column of the revision table that refers to the identity.
        self.identity_column: Final = identity_column
        self.revision_table: Final = self._revision_table(
            workflow,
            fields,
            columns,
            [*identity_checks, *constraints],
            change_id,
            metadata,
        )
        self.child_tables: Final = {child.name: self._child_table(child, metadata) for child in children}
        # The definitions of the child tables, by name.
        self.children: Final = {child.name: child for child in children}
        # The names of the columns of the revision table that are neither fields nor generated.
        self.extra_column_names: Final = tuple(column.name for column in columns)

        make_append_only(self.revision_table)
        for table in self.child_tables.values():
            make_append_only(table)

        self.default_view: Final = _view_table(_identifier(self.plural), self.revision_table.columns)
        self.history_view: Final = _view_table(_identifier(f"{name}_history"), self.revision_table.columns)
        # For each child table, by name, the view of the rows of the revisions that the default view shows.
        self.child_views: Final = {
            child.name: _view_table(
                _identifier(f"{name}_{_plural(child.name, child.plural)}"),
                [*self.child_tables[child.name].columns, *self._columns_missing_in_child(child)],
            )
            for child in children
        }
        _register_view(metadata, self.default_view, self._default_view_definition())
        _register_view(metadata, self.history_view, sa.select(*self.revision_table.columns))
        for child in children:
            _register_view(metadata, self.child_views[child.name], self._child_view_definition(child))

    @property
    def identities(self) -> sa.Table:
        """The generated identity table. Raises a `ValueError` if the identity exists outside of the entity."""
        if self.identity_table is None:
            message: Final = f"The entity `{self.name}` has no identity table."
            raise ValueError(message)
        return self.identity_table

    def _identity(
        self,
        identity: _Identity,
        metadata: sa.MetaData,
    ) -> tuple[sa.Table | None, _AnyColumn, list[sa.CheckConstraint]]:
        """The identity table, if one is generated, the column of the revision table that refers to the identity, and
        the check constraints of that column.
        """
        match identity:
            case ExternalIdentity(column=column):
                return None, column, []
            case EnumIdentity(column_name=column_name, enum=enum):
                return (
                    None,
                    sa.Column(_require_snake_case(column_name), _enum_type(enum), nullable=False),
                    [_in_check(_identifier(f"{self.name}_revisions"), column_name, _enum_values(enum))],
                )
            case GeneratedIdentity(natural_key=natural_key, columns=columns):
                name: Final = _identifier(f"{self.name}_identities")
                unique: Final = (
                    [
                        sa.UniqueConstraint(
                            *(column.name for column in natural_key),
                            name=_identifier(f"uq_{name}_natural_key"),
                        ),
                    ]
                    if natural_key
                    else []
                )
                table: Final = sa.Table(
                    name,
                    metadata,
                    sa.Column("id", sa.Integer, primary_key=True),
                    *natural_key,
                    *columns,
                    *unique,
                    *(
                        _in_check(name, column.name, column.type.enums)
                        for column in (*natural_key, *columns)
                        if isinstance(column.type, sa.Enum)
                    ),
                )
                return (
                    table,
                    sa.Column(
                        f"{self.name}_id",
                        sa.Integer,
                        sa.ForeignKey(table.c.id, ondelete="RESTRICT"),
                        nullable=False,
                    ),
                    [],
                )

    def _revision_table(
        self,
        workflow: Workflow,
        fields: type[BaseModel],
        columns: Sequence[_AnyColumn],
        constraints: Sequence[sa.Constraint],
        change_id: bool,
        metadata: sa.MetaData,
    ) -> sa.Table:
        name: Final = _identifier(f"{self.name}_revisions")
        identity_column: Final = self.identity_column
        field_columns, field_checks = _field_columns(name, fields)
        change_id_columns: Final = (
            [sa.Column("change_id", sa.BigInteger, sa.Identity(always=True), nullable=False, unique=True)]
            if change_id
            else []
        )
        return sa.Table(
            name,
            metadata,
            identity_column,
            sa.Column("revision", sa.Integer, nullable=False),
            *field_columns,
            sa.Column("state", _enum_type(RevisionState), nullable=False),
            sa.Column("action", _enum_type(RevisionAction), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
            *change_id_columns,
            *columns,
            sa.PrimaryKeyConstraint(identity_column.name, "revision", name=_identifier(f"pk_{name}")),
            sa.CheckConstraint("revision >= 1", name=_identifier(f"ck_{name}_revision")),
            _in_check(name, "state", [state.value for state in RevisionState if state in workflow.states]),
            _in_check(name, "action", _enum_values(RevisionAction)),
            *field_checks,
            *constraints,
            info={REVISION_TABLE_INFO_KEY: True},
        )

    def _child_table(self, child: ChildTable, metadata: sa.MetaData) -> sa.Table:
        name: Final = _identifier(f"{self.name}_{_require_snake_case(child.name)}_revisions")
        identity_name: Final = self.identity_column.name
        field_columns, field_checks = _field_columns(name, child.fields)
        return sa.Table(
            name,
            metadata,
            sa.Column(identity_name, self.identity_column.type, nullable=False),
            sa.Column("revision", sa.Integer, nullable=False),
            *child.key,
            *field_columns,
            *child.columns,
            sa.PrimaryKeyConstraint(
                identity_name,
                "revision",
                *(column.name for column in child.key),
                name=_identifier(f"pk_{name}"),
            ),
            sa.ForeignKeyConstraint(
                [identity_name, "revision"],
                [self.identity_column, self.revision_table.c.revision],
                name=_identifier(f"fk_{name}_revision"),
                ondelete="RESTRICT",
            ),
            *field_checks,
            *child.constraints,
            info={REVISION_TABLE_INFO_KEY: True},
        )

    def _columns_missing_in_child(self, child: ChildTable) -> list[_AnyColumn]:
        """The columns of the revision table that the child table doesn't have.

        A column may only exist in both tables if both values are always equal: it is not nullable, and a foreign key
        contains it together with the identity column and the revision. Otherwise, the view of the child table couldn't
        show both under the same name, so this raises a `ValueError`.
        """
        revisions: Final = self.revision_table
        table: Final = self.child_tables[child.name]
        equal_names: Final[set[str]] = set()
        for constraint in table.foreign_key_constraints:
            names = {
                foreign_key.parent.name
                for foreign_key in constraint.elements
                if foreign_key.target_fullname == f"{revisions.name}.{foreign_key.parent.name}"
            }
            # Without the identity and the revision, the foreign key may refer to another revision.
            if {self.identity_column.name, "revision"} <= names:
                # PostgreSQL doesn't check a composite foreign key if one of its columns is NULL.
                equal_names.update(name for name in names if not table.c[name].nullable)
        ambiguous_names: Final = sorted((set(table.c.keys()) & set(revisions.c.keys())) - equal_names)
        if ambiguous_names:
            message: Final = f"The columns {ambiguous_names} exist in both `{table.name}` and `{revisions.name}`."
            raise ValueError(message)
        return [column for column in revisions.columns if column.name not in table.c]

    def _child_view_definition(self, child: ChildTable) -> sa.Select[*tuple[Any, ...]]:
        """The child rows of the revisions that the default view shows, with the columns of their revision."""
        table: Final = self.child_tables[child.name]
        current: Final = self._default_view_definition().subquery("current_revisions")
        identity_name: Final = self.identity_column.name
        return sa.select(
            *table.columns,
            *(current.c[column.name] for column in self._columns_missing_in_child(child)),
        ).join_from(
            table,
            current,
            sa.and_(
                table.c[identity_name] == current.c[identity_name],
                table.c.revision == current.c.revision,
            ),
        )

    def _default_view_definition(self) -> sa.Select[*tuple[Any, ...]]:
        """For each entity, the latest revision that is public or removed, if it is public."""
        public: Final = [state for state in RevisionState if state in self.workflow.public_states]
        revisions: Final = self.revision_table
        latest: Final = (
            sa
            .select(*revisions.columns)
            .ext(postgresql.distinct_on(self.identity_column))
            .where(revisions.c.state.in_([*public, RevisionState.REMOVED]))
            .order_by(self.identity_column, revisions.c.revision.desc())
            .subquery("latest")
        )
        return sa.select(*latest.columns).where(latest.c.state.in_(public))

    async def latest_revision(self, session: AsyncSession, identity: object) -> int | None:
        """The number of the latest revision of the entity with the given identity, in any state. It is the version
        token of the entity. `None` if the entity has no revision.
        """
        result: Final[object] = await session.scalar(
            sa.select(sa.func.max(self.revision_table.c.revision)).where(self.identity_column == identity),
        )
        if result is not None and not isinstance(result, int):
            message: Final = f"Expected the latest revision to be an integer, but got `{result!r}`."
            raise TypeError(message)
        return result
