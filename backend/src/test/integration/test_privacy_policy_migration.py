"""Tests that the migration that allows the privacy policy can be reverted when the database contains one."""

from typing import Final

import pytest
import sqlalchemy as sa
from alembic.config import Config
from sqlalchemy.exc import DBAPIError
from testcontainers.community.postgres import PostgresContainer

from alembic import command

from .database import MIGRATIONS_PATH
from .database import POSTGRES_IMAGE

pytestmark = pytest.mark.integration

_REVISION = "e167f92f9c7e"
_PREVIOUS_REVISION = "5cc60f278a99"
_KINDS = ("imprint", "privacy_policy")


def _insert_pages(connection: sa.Connection) -> None:
    for kind in _KINDS:
        _ = connection.execute(
            sa.text(
                """
                INSERT INTO static_page_revisions (kind, revision, state, action, created_at)
                VALUES (:kind, 1, 'published', 'created', now())
                """,
            ),
            {"kind": kind},
        )
        _ = connection.execute(
            sa.text(
                """
                INSERT INTO static_page_translation_revisions (kind, revision, language_tag, content)
                VALUES (:kind, 1, 'de', 'Text')
                """,
            ),
            {"kind": kind},
        )


def test_downgrade_deletes_only_the_privacy_policy() -> None:
    with PostgresContainer(POSTGRES_IMAGE) as postgres:
        database_url: Final = postgres.get_connection_url(driver="psycopg")
        config: Final = Config()
        config.set_main_option("script_location", str(MIGRATIONS_PATH))
        config.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(config, _REVISION)
        engine: Final = sa.create_engine(database_url)
        try:
            with engine.begin() as connection:
                _insert_pages(connection)

            command.downgrade(config, _PREVIOUS_REVISION)

            with engine.connect() as connection:
                kinds = connection.scalars(sa.text("SELECT kind FROM static_page_translations")).all()
            assert kinds == ["imprint"]
            # The tables are still append-only.
            for table in ("static_page_translation_revisions", "static_page_revisions"):
                with engine.connect() as connection, pytest.raises(DBAPIError, match="append-only"):
                    _ = connection.execute(sa.text(f"DELETE FROM {table}"))  # noqa: S608 (constant table names)

            command.upgrade(config, _REVISION)
        finally:
            engine.dispose()
