import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Final
from typing import Optional

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import SETTINGS
from backend.database import ASYNC_SESSION_FACTORY
from backend.old_website.importer import import_old_website


def main(directory: Path) -> None:
    """Imports the exported data of the old website from DIRECTORY into a database without any events.

    On a server, this has to run in the container of the backend. Otherwise, the files are stored in a place where the
    backend doesn't find them.

    If the import fails, the database stays unchanged, but files that were already stored stay in the directory for
    files. Delete them before you try again.
    """
    asyncio.run(_import(directory))


async def _import(
    directory: Path,
    session_factory_override: Optional[Callable[[], AbstractAsyncContextManager[AsyncSession]]] = None,
) -> None:
    print(f"Database: {SETTINGS.database_name} on {SETTINGS.database_host}:{SETTINGS.database_port}")
    print(f"Directory for the files: {SETTINGS.files_directory.resolve()}")
    factory: Final = ASYNC_SESSION_FACTORY if session_factory_override is None else session_factory_override
    async with factory() as session:
        await import_old_website(session, directory)
        await session.commit()


if __name__ == "__main__":
    typer.run(main)
