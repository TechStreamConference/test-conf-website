"""Tests the generated schema of versioned entities against a real PostgreSQL database."""

from collections.abc import Generator
from typing import Final
from typing import final

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from pydantic import BaseModel
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy_declarative_extensions import register_sqlalchemy_events
from testcontainers.community.postgres import PostgresContainer

from backend.versioned_entities import ALLOW_REVISION_CHANGES_SETTING
from backend.versioned_entities import ChildTable
from backend.versioned_entities import VersionedEntity
from backend.view_migrations import register_alembic_comparators
from backend.workflows import RevisionAction
from backend.workflows import RevisionState
from backend.workflows import Workflow

from .database import POSTGRES_IMAGE

pytestmark = pytest.mark.integration

_APPROVED = RevisionState.APPROVED
_DRAFT = RevisionState.DRAFT
_PENDING = RevisionState.PENDING
_REMOVED = RevisionState.REMOVED


@final
class _TalkFields(BaseModel):
    title: str


@final
class _TranslationFields(BaseModel):
    summary: str


def _talk_entity(metadata: sa.MetaData) -> VersionedEntity:
    return VersionedEntity(
        name="talk",
        workflow=Workflow.REVIEW_AND_APPROVE,
        fields=_TalkFields,
        children=[
            ChildTable(
                name="translation",
                fields=_TranslationFields,
                key=(sa.Column("language_tag", sa.Text),),
            ),
        ],
        change_id=True,
        metadata=metadata,
    )


def _metadata_with_users() -> sa.MetaData:
    metadata: Final = sa.MetaData()
    _ = sa.Table("users", metadata, sa.Column("id", sa.Integer, primary_key=True))
    return metadata


_METADATA: Final = _metadata_with_users()
_TALK: Final = _talk_entity(_METADATA)
# Lets `create_all` create the views, functions and triggers that are registered by now.
register_sqlalchemy_events(_METADATA, views=True, functions=True, triggers=True)


@pytest.fixture(scope="module")
def database_url() -> Generator[str]:
    with PostgresContainer(POSTGRES_IMAGE) as postgres:
        url: Final = postgres.get_connection_url(driver="psycopg")
        engine: Final = sa.create_engine(url)
        try:
            _METADATA.create_all(engine)
        finally:
            engine.dispose()
        yield url


@pytest.fixture
def engine(database_url: str) -> Generator[sa.Engine]:
    engine: Final = sa.create_engine(database_url)
    try:
        yield engine
    finally:
        with engine.begin() as connection:
            _ = connection.execute(sa.text(f"SELECT set_config('{ALLOW_REVISION_CHANGES_SETTING}', 'on', true)"))
            for table in reversed(_METADATA.sorted_tables):
                _ = connection.execute(table.delete())
        engine.dispose()


def _add_talk(connection: sa.Connection, *states: RevisionState) -> int:
    assert _TALK.identity_table is not None
    talk_id: Final = connection.execute(
        _TALK.identity_table.insert().returning(_TALK.identity_table.c.id),
    ).scalar_one()
    for revision, state in enumerate(states, start=1):
        _ = connection.execute(
            _TALK.revision_table.insert().values(
                talk_id=talk_id,
                revision=revision,
                title=f"Revision {revision}",
                state=state,
                action=RevisionAction.EDITED,
            ),
        )
        _ = connection.execute(
            _TALK
            .child_tables["translation"]
            .insert()
            .values(
                talk_id=talk_id,
                revision=revision,
                language_tag="en",
                summary=f"Translation {revision}",
            ),
        )
    return talk_id


def _shown_revision(connection: sa.Connection, view: sa.TableClause, talk_id: int) -> int | None:
    return connection.execute(
        sa.select(view.c.revision).where(view.c.talk_id == talk_id),
    ).scalar_one_or_none()


@pytest.mark.parametrize(
    ("states", "shown_revision"),
    [
        ((_APPROVED,), 1),
        ((_APPROVED, _APPROVED), 2),
        ((_APPROVED, _DRAFT, _PENDING), 1),
        ((_DRAFT,), None),
        ((_APPROVED, _REMOVED), None),
        ((_APPROVED, _REMOVED, _DRAFT), None),
        ((_APPROVED, _REMOVED, _APPROVED), 3),
    ],
)
def test_views_show_the_latest_public_revision_unless_removed(
    engine: sa.Engine,
    states: tuple[RevisionState, ...],
    shown_revision: int | None,
) -> None:
    with engine.begin() as connection:
        talk_id: Final = _add_talk(connection, *states)
        other_talk_id: Final = _add_talk(connection, _APPROVED)

        for view in (_TALK.default_view, _TALK.child_views["translation"]):
            assert _shown_revision(connection, view, talk_id) == shown_revision
            assert _shown_revision(connection, view, other_talk_id) == 1


def test_child_view_shows_every_child_row_with_the_columns_of_its_revision(engine: sa.Engine) -> None:
    with engine.begin() as connection:
        talk_id: Final = _add_talk(connection, _APPROVED, _APPROVED, _DRAFT)
        _ = connection.execute(
            _TALK
            .child_tables["translation"]
            .insert()
            .values(
                talk_id=talk_id,
                revision=2,
                language_tag="de",
                summary="Übersetzung 2",
            ),
        )

        view: Final = _TALK.child_views["translation"]
        rows: Final = connection.execute(
            sa
            .select(view.c.language_tag, view.c.summary, view.c.title, view.c.state)
            .where(view.c.talk_id == talk_id)
            .order_by(view.c.language_tag),
        ).all()

    assert [tuple(row) for row in rows] == [
        ("de", "Übersetzung 2", "Revision 2", _APPROVED),
        ("en", "Translation 2", "Revision 2", _APPROVED),
    ]


def test_history_view_shows_all_revisions(engine: sa.Engine) -> None:
    with engine.begin() as connection:
        talk_id: Final = _add_talk(connection, _DRAFT, _PENDING, _REMOVED)

        view: Final = _TALK.history_view
        rows: Final = connection.execute(
            sa.select(view.c.revision, view.c.state).where(view.c.talk_id == talk_id).order_by(view.c.revision),
        ).all()

    assert [tuple(row) for row in rows] == [(1, _DRAFT), (2, _PENDING), (3, _REMOVED)]


def test_change_ids_count_up(engine: sa.Engine) -> None:
    with engine.begin() as connection:
        talk_id: Final = _add_talk(connection, _DRAFT, _PENDING)
        change_ids: Final = (
            connection
            .execute(
                sa
                .select(_TALK.revision_table.c.change_id)
                .where(_TALK.revision_table.c.talk_id == talk_id)
                .order_by(_TALK.revision_table.c.revision),
            )
            .scalars()
            .all()
        )

    assert change_ids[0] < change_ids[1]


def _changed_values(table: sa.Table, value: str) -> dict[str, str]:
    """New values for the only text field of the revision table or the child table."""
    return {"title" if table is _TALK.revision_table else "summary": value}


@pytest.mark.parametrize("table_name", ["talk_revisions", "talk_translation_revisions"])
@pytest.mark.parametrize("operation", ["update", "delete", "truncate"])
def test_revisions_are_append_only(engine: sa.Engine, table_name: str, operation: str) -> None:
    table: Final = _METADATA.tables[table_name]
    statements: Final[dict[str, sa.Executable]] = {
        "update": table.update().values(_changed_values(table, "Changed")),
        "delete": table.delete(),
        "truncate": sa.text(f'TRUNCATE "{table.name}" CASCADE'),
    }
    with engine.begin() as connection:
        _ = _add_talk(connection, _DRAFT)

    with pytest.raises(DBAPIError, match=f"Rows of {table_name} are append-only"):
        with engine.begin() as connection:
            _ = connection.execute(statements[operation])


@pytest.mark.parametrize("table_name", ["talk_revisions", "talk_translation_revisions"])
def test_flag_allows_changes_only_in_its_transaction(engine: sa.Engine, table_name: str) -> None:
    table: Final = _METADATA.tables[table_name]
    with engine.begin() as connection:
        _ = _add_talk(connection, _DRAFT)

    with engine.connect() as connection:
        with connection.begin():
            _ = connection.execute(sa.text(f"SELECT set_config('{ALLOW_REVISION_CHANGES_SETTING}', 'on', true)"))
            changed: Final = connection.execute(table.update().values(_changed_values(table, "Anonymized")))
            assert changed.rowcount == 1

        # The same connection no longer has the flag, and the setting is now an empty string instead of NULL.
        with pytest.raises(DBAPIError, match="append-only"):
            with connection.begin():
                _ = connection.execute(table.update().values(_changed_values(table, "Changed")))


def test_state_outside_of_the_workflow_is_rejected(engine: sa.Engine) -> None:
    with pytest.raises(IntegrityError, match="ck_talk_revisions_state"):
        with engine.begin() as connection:
            _ = _add_talk(connection, RevisionState.PUBLISHED)


@pytest.mark.asyncio
async def test_latest_revision_is_the_highest_revision_in_any_state(engine: sa.Engine, database_url: str) -> None:
    with engine.begin() as connection:
        talk_id: Final = _add_talk(connection, _APPROVED, _DRAFT, _REMOVED)

    async_engine: Final = create_async_engine(database_url)
    try:
        async with AsyncSession(async_engine) as session:
            assert await _TALK.latest_revision(session, talk_id) == 3
            assert await _TALK.latest_revision(session, talk_id + 1000) is None
    finally:
        await async_engine.dispose()


def _schema_differences(engine: sa.Engine, metadata: sa.MetaData) -> list[object]:
    register_alembic_comparators()
    with engine.connect() as connection:
        context: Final = MigrationContext.configure(connection, opts={"compare_type": True})
        return list(compare_metadata(context, metadata))


def test_autogenerate_finds_no_differences_to_the_created_schema(engine: sa.Engine) -> None:
    assert _schema_differences(engine, _METADATA) == []
