"""Writing new revisions of versioned entities.

Every revision is a complete snapshot: its data, its extra columns and all of its child rows. A change of state without
new content copies the content of the previous revision. A write that changes neither the content nor the state adds
no revision.
"""

from collections.abc import Mapping
from collections.abc import Sequence
from types import MappingProxyType
from typing import Final
from typing import NamedTuple
from typing import final

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.versioned_entities import ChildTable
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

type _Values = dict[str, object]

# The values of the key columns of a child row, in the order of the key columns.
type _Key = tuple[object, ...]

# The keys of required rows that may be missing, by the name of the child table. A table that is named here may also be
# empty, even if the entity requires any row.
type AllowedGaps = Mapping[str, frozenset[tuple[object, ...]]]

NO_GAPS: AllowedGaps = MappingProxyType({})

_NO_VALUES: Mapping[str, object] = MappingProxyType({})


@final
class ChildRow(NamedTuple):
    """One row of a child table, such as one translation."""

    # The values of the key columns, such as `{"language_tag": "de"}`.
    key: Mapping[str, object]
    fields: BaseModel
    # The values of the extra columns of the child table.
    columns: Mapping[str, object] = _NO_VALUES


_NO_CHILDREN: Mapping[str, Sequence[ChildRow]] = MappingProxyType({})


@final
class RevisionContent(NamedTuple):
    """The complete content of a revision."""

    fields: BaseModel
    # The rows of every child table, by the name of the child table. A child table without rows needs an empty
    # sequence, so that a forgotten child table can't silently delete all of its rows.
    children: Mapping[str, Sequence[ChildRow]] = _NO_CHILDREN
    # The values of the extra columns of the revision table.
    columns: Mapping[str, object] = _NO_VALUES


@final
class WrittenRevision(NamedTuple):
    # The number of the latest revision after the write, which is the version token of the entity.
    revision: int
    # Whether the write added a revision. `False` if it changed neither the content nor the state.
    added: bool


@final
class StateChangeNotAllowedError(Exception):
    """The workflow of the entity doesn't allow the change of state. `from_state` is `None` for the first revision."""

    def __init__(self, from_state: RevisionState | None, to_state: RevisionState) -> None:
        super().__init__(f"The workflow doesn't allow a change of state from `{from_state}` to `{to_state}`.")
        self.from_state: Final = from_state
        self.to_state: Final = to_state


@final
class MissingChildRowsError(Exception):
    """The content lacks rows that the child table requires. `missing_keys` are the keys of these rows. It is empty if
    any row would be enough.
    """

    def __init__(self, child_name: str, missing_keys: frozenset[_Key]) -> None:
        rows: Final = f"rows with the keys {sorted(missing_keys, key=repr)}" if missing_keys else "a row"
        super().__init__(f"The child table `{child_name}` lacks {rows}.")
        self.child_name: Final = child_name
        self.missing_keys: Final = missing_keys


@final
class MissingValuesError(Exception):
    """The content lacks values that a public revision requires. `child_name` is the child table that lacks them, or
    `None` if they belong to the entity itself. `field_names` are the names of the empty fields.
    """

    def __init__(self, child_name: str | None, field_names: frozenset[str]) -> None:
        place: Final = "The entity" if child_name is None else f"A row of the child table `{child_name}`"
        super().__init__(f"{place} lacks values for the fields {sorted(field_names)}.")
        self.child_name: Final = child_name
        self.field_names: Final = field_names


@final
class _Snapshot(NamedTuple):
    # The values of the fields and the extra columns of the revision.
    values: _Values
    # The values of all columns of each child row, except the identity and the revision, by child table and key.
    children: dict[str, dict[_Key, _Values]]


@final
class _LatestRevision(NamedTuple):
    revision: int
    state: RevisionState
    snapshot: _Snapshot


def _require_names(kind: str, given: Mapping[str, object], expected: Sequence[str]) -> None:
    if set(given) != set(expected):
        message: Final = f"Expected the {kind} {sorted(expected)}, but got {sorted(given)}."
        raise ValueError(message)


def _require_fields_type(fields: BaseModel, expected: type[BaseModel]) -> None:
    if not isinstance(fields, expected):
        message: Final = f"Expected fields of type `{expected.__name__}`, but got `{type(fields).__name__}`."
        raise TypeError(message)


def _field_names(fields: type[BaseModel]) -> list[str]:
    return list(fields.model_fields)


def _key_names(child: ChildTable) -> list[str]:
    return [column.name for column in child.key]


def _extra_names(child: ChildTable) -> list[str]:
    return [column.name for column in child.columns]


def _child_values(child: ChildTable, rows: Sequence[ChildRow]) -> dict[_Key, _Values]:
    values: Final[dict[_Key, _Values]] = {}
    key_names: Final = _key_names(child)
    for row in rows:
        _require_fields_type(row.fields, child.fields)
        _require_names(f"key columns of `{child.name}`", row.key, key_names)
        _require_names(f"extra columns of `{child.name}`", row.columns, _extra_names(child))
        key = tuple(row.key[name] for name in key_names)
        if key in values:
            message = f"The child table `{child.name}` has more than one row with the key {key}."
            raise ValueError(message)
        values[key] = {**row.key, **row.fields.model_dump(), **row.columns}
    return values


def _require_values(child_name: str | None, required_fields: frozenset[str], values: _Values) -> None:
    empty_names: Final = frozenset(
        name
        for name in required_fields
        if (value := values[name]) is None or (isinstance(value, str) and not value.strip())
    )
    if empty_names:
        raise MissingValuesError(child_name, empty_names)


def _require_complete(entity: VersionedEntity, snapshot: _Snapshot, allowed_gaps: AllowedGaps) -> None:
    """Checks that the content has everything that a public revision needs, except for the allowed gaps."""
    _require_values(None, entity.required_fields, snapshot.values)
    for name, child in entity.children.items():
        rows = snapshot.children[name]
        required_keys = child.required_keys
        if child.find_required_keys is not None:
            required_keys |= child.find_required_keys(snapshot.children)
        missing_keys = required_keys - rows.keys() - allowed_gaps.get(name, frozenset())
        if missing_keys or (child.requires_rows and not rows and name not in allowed_gaps):
            raise MissingChildRowsError(name, missing_keys)
        for values in rows.values():
            _require_values(name, child.required_fields, values)


def _snapshot(entity: VersionedEntity, content: RevisionContent) -> _Snapshot:
    """Checks that the content fits the entity and turns it into a snapshot that doesn't depend on the order of the
    child rows.
    """
    _require_fields_type(content.fields, entity.fields)
    _require_names("extra columns", content.columns, entity.extra_column_names)
    _require_names("child tables", content.children, list(entity.children))
    return _Snapshot(
        values={**content.fields.model_dump(), **content.columns},
        children={name: _child_values(child, content.children[name]) for name, child in entity.children.items()},
    )


async def _latest_revision(session: AsyncSession, entity: VersionedEntity, identity: object) -> _LatestRevision | None:
    revisions: Final = entity.revision_table
    value_names: Final = [*_field_names(entity.fields), *entity.extra_column_names]
    row: Final = (
        (
            await session.execute(
                sa
                .select(revisions.c.revision, revisions.c.state, *(revisions.c[name] for name in value_names))
                .where(entity.identity_column == identity)
                .order_by(revisions.c.revision.desc())
                .limit(1),
            )
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    revision: Final[object] = row["revision"]
    state: Final[object] = row["state"]
    if not isinstance(revision, int) or not isinstance(state, RevisionState):
        message: Final = f"Expected an integer revision and a state, but got `{revision!r}` and `{state!r}`."
        raise TypeError(message)

    children: Final[dict[str, dict[_Key, _Values]]] = {}
    for name, child in entity.children.items():
        table = entity.child_tables[name]
        key_names = _key_names(child)
        column_names = [*key_names, *_field_names(child.fields), *_extra_names(child)]
        child_rows = await session.execute(
            sa.select(*(table.c[column] for column in column_names)).where(
                table.c[entity.identity_column.name] == identity,
                table.c.revision == revision,
            ),
        )
        children[name] = {
            tuple(child_row[key] for key in key_names): dict(child_row) for child_row in child_rows.mappings()
        }

    return _LatestRevision(
        revision=revision,
        state=state,
        snapshot=_Snapshot(values={name: row[name] for name in value_names}, children=children),
    )


async def _insert(
    session: AsyncSession,
    entity: VersionedEntity,
    identity: object,
    revision: int,
    snapshot: _Snapshot,
    state: RevisionState,
    action: RevisionAction,
    created_by: int | None,
) -> None:
    identity_name: Final = entity.identity_column.name
    _ = await session.execute(
        entity.revision_table.insert().values(
            {
                identity_name: identity,
                "revision": revision,
                **snapshot.values,
                "state": state,
                "action": action,
                "created_by": created_by,
            },
        ),
    )
    for name, rows in snapshot.children.items():
        if rows:
            _ = await session.execute(
                entity.child_tables[name].insert(),
                [{identity_name: identity, "revision": revision, **values} for values in rows.values()],
            )


async def add_identity(session: AsyncSession, entity: VersionedEntity, **columns: object) -> int:
    """Adds an entity without any revision to its generated identity table and returns its ID.

    @param columns: The values of the columns of the identity table, except the ID.
    """
    identities: Final = entity.identities
    identity: Final[object] = await session.scalar(identities.insert().values(columns).returning(identities.c.id))
    if not isinstance(identity, int):
        message: Final = f"Expected the ID of the new {entity.name} to be an integer, but got `{identity!r}`."
        raise TypeError(message)
    return identity


async def add_revision(
    session: AsyncSession,
    entity: VersionedEntity,
    identity: object,
    *,
    state: RevisionState,
    action: RevisionAction,
    created_by: int | None,
    content: RevisionContent | None = None,
    allowed_gaps: AllowedGaps = NO_GAPS,
) -> WrittenRevision:
    """Adds the next revision of an entity, unless it would change neither the content nor the state.

    The caller takes the locks that protect the entity, and checks the permission and the version token, before it
    calls this in the same transaction. If another transaction adds the same revision number at the same time, the
    primary key of the revision table rejects one of them with an `IntegrityError`.

    @param identity: The value of the identity column of the entity, which must already exist.
    @param state: The state of the new revision. Raises `StateChangeNotAllowedError` if the workflow doesn't allow it
        after the state of the latest revision.
    @param action: What the new revision does, such as `RevisionAction.SUBMITTED`.
    @param created_by: The user who makes the change, or `None` for a seeder or another automatic process.
    @param content: The complete content of the new revision. `None` copies the content of the latest revision, which
        is how a change of state keeps the content. Required for the first revision. If the new revision is public,
        this raises `MissingChildRowsError` or `MissingValuesError` if the content lacks rows or values that the entity
        requires. Other revisions, such as drafts, may be incomplete.
    @param allowed_gaps: The required rows that a public revision may lack. Only for data of the old website, which has
        no English texts, for example.
    """
    latest: Final = await _latest_revision(session, entity, identity)
    snapshot: _Snapshot
    if content is not None:
        snapshot = _snapshot(entity, content)
    elif latest is not None:
        snapshot = latest.snapshot
    else:
        message: Final = f"The first revision of the {entity.name} `{identity}` needs content."
        raise ValueError(message)

    if latest is not None and latest.state == state and latest.snapshot == snapshot:
        return WrittenRevision(revision=latest.revision, added=False)

    from_state: Final = latest.state if latest is not None else None
    if not entity.workflow.allows(from_state, state):
        raise StateChangeNotAllowedError(from_state, state)
    if state in entity.workflow.public_states:
        _require_complete(entity, snapshot, allowed_gaps)

    revision: Final = latest.revision + 1 if latest is not None else 1
    await _insert(session, entity, identity, revision, snapshot, state, action, created_by)
    return WrittenRevision(revision=revision, added=True)
