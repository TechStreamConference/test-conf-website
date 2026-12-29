"""Tests that the migrations create the schema that the models describe."""

from collections.abc import Generator
from typing import Final
from typing import final

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from pydantic import BaseModel
from sqlmodel import SQLModel
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from backend.models import tables  # type: ignore[reportUnusedImport]  # noqa: F401
from backend.versioned_entities import VersionedEntity
from backend.view_migrations import register_alembic_comparators
from backend.workflows import Workflow

from .database import MIGRATIONS_PATH
from .database import POSTGRES_IMAGE

pytestmark = pytest.mark.integration


@final
class _Fields(BaseModel):
    title: str


@pytest.fixture(scope="module")
def migrated_engine() -> Generator[sa.Engine]:
    """An engine for a database that was created by the migrations."""
    with PostgresContainer(POSTGRES_IMAGE) as postgres:
        database_url: Final = postgres.get_connection_url(driver="psycopg")
        config: Final = Config()
        config.set_main_option("script_location", str(MIGRATIONS_PATH))
        config.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(config, "head")

        engine: Final = sa.create_engine(database_url)
        try:
            yield engine
        finally:
            engine.dispose()


def _check_constraints(connection: sa.Connection) -> dict[tuple[str, str], str]:
    """Maps the table and the name of each check constraint in the current schema to its definition as PostgreSQL stores
    it.
    """
    rows: Final = connection.execute(
        sa.text(
            """
            SELECT pg_class.relname, pg_constraint.conname, pg_get_constraintdef(pg_constraint.oid)
            FROM pg_constraint
            JOIN pg_class ON pg_class.oid = pg_constraint.conrelid
            WHERE pg_constraint.contype = 'c' AND pg_constraint.connamespace = current_schema()::regnamespace
            """,
        ),
    )
    return {(str(table), str(name)): str(definition) for table, name, definition in rows}


def _check_constraints_of_models(engine: sa.Engine, metadata: sa.MetaData) -> dict[tuple[str, str], str]:
    """Like `_check_constraints`, for the tables of `metadata`. They are created in a schema of their own, which is
    rolled back.
    """
    with engine.connect() as connection:
        _ = connection.execute(sa.text("CREATE SCHEMA models"))
        _ = connection.execute(sa.text("SET LOCAL search_path TO models"))
        metadata.create_all(connection, checkfirst=False)
        constraints: Final = _check_constraints(connection)
        connection.rollback()
    return constraints


def test_migrations_create_the_schema_of_the_models(migrated_engine: sa.Engine) -> None:
    register_alembic_comparators()
    with migrated_engine.connect() as connection:
        context: Final = MigrationContext.configure(connection, opts={"compare_type": True})
        differences: Final = compare_metadata(context, SQLModel.metadata)

    assert differences == [], "The models differ from the migrations. Run `just backend-migration <message>`."


def test_migrations_create_the_check_constraints_of_the_models(migrated_engine: sa.Engine) -> None:
    # PostgreSQL rewrites the text of a check constraint. Both sides are read back from the database, so they are
    # rewritten in the same way.
    with migrated_engine.connect() as connection:
        migrated: Final = _check_constraints(connection)

    assert migrated == _check_constraints_of_models(migrated_engine, SQLModel.metadata), (
        "The check constraints of the models differ from those of the migrations. "
        + "Autogenerate doesn't notice this, so write a migration that drops and creates the changed constraints."
    )


def _versioned_entity_metadata(workflow: Workflow) -> sa.MetaData:
    metadata: Final = sa.MetaData()
    _ = sa.Table("users", metadata, sa.Column("id", sa.Integer, primary_key=True))
    _ = VersionedEntity(name="talk", workflow=workflow, fields=_Fields, metadata=metadata)
    return metadata


def test_changed_workflow_changes_only_the_check_constraint_of_the_state(migrated_engine: sa.Engine) -> None:
    before: Final = _check_constraints_of_models(
        migrated_engine,
        _versioned_entity_metadata(Workflow.AUTO_PUBLISH),
    )
    after: Final = _check_constraints_of_models(
        migrated_engine,
        _versioned_entity_metadata(Workflow.REVIEW_AND_APPROVE),
    )

    assert before.keys() == after.keys()
    assert {key for key in before if before[key] != after[key]} == {("talk_revisions", "ck_talk_revisions_state")}
