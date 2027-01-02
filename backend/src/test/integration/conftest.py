import time
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Final

import httpx
import pytest
import pytest_asyncio
from alembic.config import Config
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import async_sessionmaker
from sqlalchemy.ext.asyncio import create_async_engine
from testcontainers.community.postgres import PostgresContainer

from alembic import command
from backend.config import SETTINGS
from backend.database import get_session
from backend.main import app
from backend.models.tables import PermissionLevel
from backend.seed.administrators import SeededAdministrator
from backend.seed.cli import Environment
from backend.seed.cli import _run  # type: ignore[reportPrivateUsage]

from .database import MIGRATIONS_PATH
from .database import POSTGRES_IMAGE

# The only administrator in the database of the tests.
SEEDED_OWNER_ZITADEL_ID = "seeded-owner"

_POSTGRES = PostgresContainer(POSTGRES_IMAGE)
_MAX_BACKEND_REACHABILITY_ATTEMPTS = 5
_BACKEND_REACHABILITY_RETRY_DELAY_SECONDS = 1.0


@pytest.fixture(scope="package")
def backend_is_reachable() -> bool:
    # Share one reachability check between the explicit backend test and the
    # integration setup, which skips the remaining integration tests when the
    # backend is unavailable.
    # CI starts the backend in a separate process, so tolerate brief transient
    # failures after its initial readiness probe.
    for attempt in range(_MAX_BACKEND_REACHABILITY_ATTEMPTS):
        try:
            response = httpx.get(
                f"{SETTINGS.backend_root_uri}/openapi.json",
                timeout=2.0,
            )
        except httpx.RequestError:
            pass
        else:
            if response.is_success:
                return True

        if attempt + 1 < _MAX_BACKEND_REACHABILITY_ATTEMPTS:
            time.sleep(_BACKEND_REACHABILITY_RETRY_DELAY_SECONDS)

    return False


@pytest_asyncio.fixture(scope="package")
async def migrate_and_seed_database(
    backend_is_reachable: bool,
    tmp_path_factory: pytest.TempPathFactory,
) -> AsyncGenerator[str]:
    if not backend_is_reachable:
        pytest.skip("The remaining integration tests require a reachable backend.")

    _ = _POSTGRES.start()
    try:
        database_url: Final = _POSTGRES.get_connection_url(driver="psycopg")
        alembic_config: Final = Config()
        alembic_config.set_main_option("script_location", str(MIGRATIONS_PATH))
        alembic_config.set_main_option("sqlalchemy.url", database_url)
        command.upgrade(alembic_config, "head")

        engine: Final = create_async_engine(
            database_url,
            echo=True,
            pool_pre_ping=True,
        )
        factory: Final = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )

        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setattr(SETTINGS, "files_directory", tmp_path_factory.mktemp("files"))
            await _run(
                environment=Environment.DEV,
                administrators=[SeededAdministrator(SEEDED_OWNER_ZITADEL_ID, PermissionLevel.OWNER)],
                num_users=10,
                seed=12345,
                session_factory_override=factory,
            )

        await engine.dispose()
        yield database_url
    finally:
        _POSTGRES.stop()


@pytest_asyncio.fixture
async def db_engine(migrate_and_seed_database: str) -> AsyncGenerator[AsyncEngine]:
    """An engine for the migrated and seeded database of the tests."""
    engine: Final = create_async_engine(migrate_and_seed_database)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db(db_engine: AsyncEngine) -> AsyncGenerator[AsyncSession]:
    """A session for the migrated and seeded database of the tests. All changes are rolled back after the test, even if
    the tested code commits them.
    """
    async with db_engine.connect() as connection:
        transaction: Final = await connection.begin()
        try:
            async with AsyncSession(
                connection,
                expire_on_commit=False,
                join_transaction_mode="create_savepoint",
            ) as session:
                yield session
        finally:
            await transaction.rollback()


@pytest_asyncio.fixture
async def api(db: AsyncSession) -> AsyncGenerator[httpx.AsyncClient]:
    """A client for the API that uses the session of the test, so it also sees changes that are not committed."""
    app.dependency_overrides[get_session] = lambda: db
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://testserver/v1/",
        ) as client:
            yield client
    finally:
        _ = app.dependency_overrides.pop(get_session)


@pytest.fixture
def files_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The directory where the test stores files."""
    monkeypatch.setattr(SETTINGS, "files_directory", tmp_path)
    return tmp_path
