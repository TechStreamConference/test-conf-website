"""Tests that the migrations create the schema that the models describe."""

from typing import Final

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlmodel import SQLModel
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from backend.models import tables  # type: ignore[reportUnusedImport]  # noqa: F401
from backend.view_migrations import register_alembic_comparators

from .database import MIGRATIONS_PATH
from .database import POSTGRES_IMAGE

pytestmark = pytest.mark.integration


def test_migrations_create_the_schema_of_the_models() -> None:
    register_alembic_comparators()
    with PostgresContainer(POSTGRES_IMAGE) as postgres:
        database_url: Final = postgres.get_connection_url(driver="psycopg")
        config: Final = Config()
        config.set_main_option("script_location", str(MIGRATIONS_PATH))
        config.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(config, "head")

        engine: Final = sa.create_engine(database_url)
        try:
            with engine.connect() as connection:
                context: Final = MigrationContext.configure(connection, opts={"compare_type": True})
                differences: Final = compare_metadata(context, SQLModel.metadata)
        finally:
            engine.dispose()

    assert differences == [], "The models differ from the migrations. Run `just backend-migration <message>`."
