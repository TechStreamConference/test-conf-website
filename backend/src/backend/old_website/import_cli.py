import asyncio
from pathlib import Path

import typer

from backend.database import ASYNC_SESSION_FACTORY
from backend.old_website.importer import import_old_website


def main(directory: Path) -> None:
    """Imports the exported data of the old website from DIRECTORY into a database without any events."""
    asyncio.run(_import(directory))


async def _import(directory: Path) -> None:
    async with ASYNC_SESSION_FACTORY() as session:
        await import_old_website(session, directory)
        await session.commit()


if __name__ == "__main__":
    typer.run(main)
