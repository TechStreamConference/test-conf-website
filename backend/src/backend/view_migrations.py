"""Autogenerate support for the views, functions and triggers of versioned entities.

Functions and triggers are compared by `sqlalchemy-declarative-extensions`. Views are compared here, because a view
depends on the table it reads: PostgreSQL rejects dropping or changing a column that a view uses, and a view that uses
a new column can't be created before the column exists. So a changed view, and every view of a changed table, is
dropped at the start of the migration and created again at its end. Triggers are created after the tables, too.
"""

import functools
from collections.abc import Iterable
from collections.abc import Mapping
from typing import Final

import sqlalchemy as sa
from alembic.autogenerate.api import AutogenContext
from alembic.autogenerate.compare import comparators
from alembic.autogenerate.render import renderers
from alembic.operations.ops import UpgradeOps
from alembic.util import DispatchPriority
from sqlalchemy.exc import DBAPIError
from sqlalchemy_declarative_extensions import Views
from sqlalchemy_declarative_extensions import register_alembic_events
from sqlalchemy_declarative_extensions.dialects import get_views
from sqlalchemy_declarative_extensions.dialects.postgresql import View
from sqlalchemy_declarative_extensions.function.compare import CreateFunctionOp
from sqlalchemy_declarative_extensions.function.compare import DropFunctionOp
from sqlalchemy_declarative_extensions.function.compare import UpdateFunctionOp
from sqlalchemy_declarative_extensions.trigger.compare import CreateTriggerOp
from sqlalchemy_declarative_extensions.trigger.compare import DropTriggerOp
from sqlalchemy_declarative_extensions.trigger.compare import UpdateTriggerOp
from sqlalchemy_declarative_extensions.view.compare import CreateViewOp
from sqlalchemy_declarative_extensions.view.compare import DropViewOp

from backend.versioned_entities import VIEW_SOURCES_INFO_KEY

# The position of each kind of operation in an upgrade. Operations of other kinds, such as those of tables, go between
# the functions and the triggers. Downgrades run the reversed operations in reversed order, so they stay valid.
_UPGRADE_ORDER: dict[type, int] = {
    DropViewOp: 0,
    DropTriggerOp: 1,
    DropFunctionOp: 2,
    CreateFunctionOp: 3,
    UpdateFunctionOp: 3,
    CreateTriggerOp: 5,
    UpdateTriggerOp: 5,
    CreateViewOp: 6,
}
_TABLE_OPERATIONS_ORDER = 4


@functools.cache
def register_alembic_comparators() -> None:
    """Lets autogenerate compare the views, functions and triggers of versioned entities."""
    register_alembic_events(
        databases=False,
        schemas=False,
        views=False,
        roles=False,
        grants=False,
        functions=True,
        procedures=False,
        triggers=True,
        rows=False,
    )
    # Runs after the comparison of the tables, so that it sees which tables change.
    _ = comparators.dispatch_for("schema", priority=DispatchPriority.LAST)(_compare_views)
    for operation in (CreateViewOp, DropViewOp):
        _ = renderers.dispatch_for(operation)(_render_view)


def _declared_views(metadata: sa.MetaData) -> list[View]:
    # Given a list that may contain `None`, `extract` is annotated to return `None` if there are no views, which it also
    # does for a single metadata.
    sources: Final[list[sa.MetaData | None]] = [metadata]
    views: Final = Views.extract(sources)
    return [view for view in views if isinstance(view, View)] if views is not None else []


def _existing_views(connection: sa.Connection) -> dict[str, View]:
    existing: Final[dict[str, View]] = {}
    for view in get_views(connection):
        if not isinstance(view, View):
            message = f"Expected a PostgreSQL view, but got `{view!r}`."
            raise TypeError(message)
        existing[view.name] = view
    return existing


def _view_sources(metadata: sa.MetaData) -> Mapping[str, frozenset[str]]:
    """Maps the name of each generated view to the names of the tables it reads."""
    sources: Final[object] = metadata.info.get(VIEW_SOURCES_INFO_KEY, {})
    if not isinstance(sources, dict):
        message: Final = f"Expected `{VIEW_SOURCES_INFO_KEY}` to be a `dict`, but got `{sources!r}`."
        raise TypeError(message)
    result: Final[dict[str, frozenset[str]]] = {}
    for view, tables in sources.items():  # type: ignore[reportUnknownVariableType]
        if not isinstance(tables, frozenset):
            error = f"Expected the tables of the view `{view}` to be a `frozenset`, but got `{tables!r}`."
            raise TypeError(error)
        result[str(view)] = frozenset(str(table) for table in tables)  # type: ignore[reportUnknownVariableType]
    return result


def _changed_tables(operations: Iterable[object]) -> set[str]:
    names: Final[set[str]] = set()
    for operation in operations:
        table_name: object = getattr(operation, "table_name", None)
        if isinstance(table_name, str):
            names.add(table_name)
    return names


def _differs(connection: sa.Connection, existing: View, declared: View) -> bool:
    # Normalizing creates the declared view in a savepoint and reads back how PostgreSQL stores it.
    try:
        normalized: Final = declared.normalize(connection, None)
    except DBAPIError:
        # The view uses a column that the database doesn't have yet.
        return True
    return existing.normalize(connection, None) != normalized


def _compare_views(autogen_context: AutogenContext, upgrade_ops: UpgradeOps, _schemas: object) -> None:
    connection: Final = autogen_context.connection
    metadata: Final = autogen_context.metadata
    if connection is None or not isinstance(metadata, sa.MetaData):
        return

    declared: Final = _declared_views(metadata)
    existing: Final = _existing_views(connection)
    sources: Final = _view_sources(metadata)
    changed_tables: Final = _changed_tables(upgrade_ops.ops)

    drops: Final[list[DropViewOp]] = []
    creates: Final[list[CreateViewOp]] = []
    for view in declared:
        old = existing.get(view.name)
        if old is None:
            creates.append(CreateViewOp(view))
        elif not sources.get(view.name, frozenset()).isdisjoint(changed_tables) or _differs(connection, old, view):
            drops.append(DropViewOp(old))
            creates.append(CreateViewOp(view))

    declared_names: Final = {view.name for view in declared}
    drops.extend(DropViewOp(view) for name, view in existing.items() if name not in declared_names)

    # The operations of `sqlalchemy-declarative-extensions` provide what Alembic uses of a `MigrateOperation`, but don't
    # derive from it.
    upgrade_ops.ops.extend([*drops, *creates])  # type: ignore[reportArgumentType]
    upgrade_ops.ops.sort(key=lambda operation: _UPGRADE_ORDER.get(type(operation), _TABLE_OPERATIONS_ORDER))


def _render_view(autogen_context: AutogenContext, operation: CreateViewOp | DropViewOp) -> list[str]:
    return [f'op.execute("""{statement}""")' for statement in operation.to_sql(autogen_context.dialect)]
