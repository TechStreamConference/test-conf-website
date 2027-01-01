import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from enum import StrEnum
from enum import auto
from typing import Final
from typing import Optional
from typing import final

import typer
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import SETTINGS
from backend.database import ASYNC_SESSION_FACTORY
from backend.seed.administrators import AdministratorLists
from backend.seed.administrators import SeededAdministrator
from backend.seed.administrators import parse_administrators
from backend.seed.administrators import seed_administrators
from backend.seed.content import is_content_seeded
from backend.seed.dev import seed_dev
from backend.seed.prod import seed_prod

app: Final = typer.Typer(no_args_is_help=True)

# The environments whose database may contain development data.
_DEVELOPMENT_DATA_ENVIRONMENTS = frozenset({"dev", "staging"})


@final
class Environment(StrEnum):
    DEV = auto()
    PROD = auto()


@app.command()
def run(
    environment: Environment,
    num_users: int = 10,
    seed: int = 12345,
) -> None:
    if environment is Environment.DEV and SETTINGS.environment not in _DEVELOPMENT_DATA_ENVIRONMENTS:
        message: Final = (
            f"The development data can only be added if `ENVIRONMENT` is {sorted(_DEVELOPMENT_DATA_ENVIRONMENTS)}, "
            + f"but it is `{SETTINGS.environment}`."
        )
        raise typer.BadParameter(message)
    lists: Final = AdministratorLists()
    allow_example_id: Final = SETTINGS.environment == "dev"
    match environment:
        case Environment.DEV:
            administrators = parse_administrators(
                "SEED_ADMINISTRATORS_DEV",
                lists.seed_administrators_dev,
                allow_example_id=allow_example_id,
            )
        case Environment.PROD:
            administrators = parse_administrators(
                "SEED_ADMINISTRATORS_PROD",
                lists.seed_administrators_prod,
                allow_example_id=allow_example_id,
            )
    asyncio.run(
        _run(
            environment=environment,
            administrators=administrators,
            num_users=num_users,
            seed=seed,
        ),
    )


async def _run(
    *,
    environment: Environment,
    administrators: list[SeededAdministrator],
    num_users: int,
    seed: int,
    session_factory_override: Optional[Callable[[], AbstractAsyncContextManager[AsyncSession]]] = None,
) -> None:
    factory: Final = ASYNC_SESSION_FACTORY if session_factory_override is None else session_factory_override
    async with factory() as session:
        await seed_administrators(session, administrators)
        await session.commit()
        if await is_content_seeded(session):
            print("The database already has content, so only the administrators were seeded.")
            return
        match environment:
            case Environment.DEV:
                await seed_dev(session, num_users=num_users, seed=seed)
            case Environment.PROD:
                await seed_prod(session)


if __name__ == "__main__":
    app()
