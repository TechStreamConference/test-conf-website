from pathlib import Path
from typing import Final
from unittest.mock import AsyncMock

import pytest
from typer.testing import CliRunner

from backend.models.tables import PermissionLevel
from backend.seed import cli
from backend.seed.administrators import _EXAMPLE_ZITADEL_USER_ID  # type: ignore[reportPrivateUsage]
from backend.seed.administrators import SeededAdministrator
from backend.seed.administrators import parse_administrators


def test_list_of_administrators_is_parsed() -> None:
    assert parse_administrators("LIST", "123:owner, 456:admin", allow_example_id=False) == [
        SeededAdministrator("123", PermissionLevel.OWNER),
        SeededAdministrator("456", PermissionLevel.ADMIN),
    ]


@pytest.mark.parametrize(
    ("value", "message"),
    [
        pytest.param(None, "missing or empty", id="missing"),
        pytest.param("", "missing or empty", id="empty"),
        pytest.param("  ", "missing or empty", id="blank"),
        pytest.param("123", "`123`", id="no level"),
        pytest.param("123:speaker", "`123:speaker`", id="unknown level"),
        pytest.param(":owner", "`:owner`", id="no ID"),
        pytest.param("123:owner,", "``", id="trailing comma"),
        pytest.param("replace-me:owner", "`replace-me:owner`", id="ID is not a number"),
        pytest.param("123:admin,456:admin", "no owner", id="no owner"),
        pytest.param("123:owner,123:admin", "more than once", id="duplicate"),
        pytest.param("123:owner,123456789012345678:admin", "example ID", id="example ID"),
    ],
)
def test_invalid_list_of_administrators_is_rejected(value: str | None, message: str) -> None:
    with pytest.raises(ValueError, match=message) as exc_info:
        _ = parse_administrators("LIST", value, allow_example_id=False)

    assert "`LIST`" in str(exc_info.value)


@pytest.fixture
def lists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEED_ADMINISTRATORS_DEV", "1:owner")
    monkeypatch.setenv("SEED_ADMINISTRATORS_PROD", "2:owner")


@pytest.mark.usefixtures("lists")
@pytest.mark.parametrize(("seeder", "zitadel_user_id"), [("dev", "1"), ("prod", "2")])
def test_each_seeder_uses_its_own_list(
    monkeypatch: pytest.MonkeyPatch,
    seeder: str,
    zitadel_user_id: str,
) -> None:
    run: Final = AsyncMock()
    monkeypatch.setattr(cli, "_run", run)
    monkeypatch.setattr(cli.SETTINGS, "environment", "staging" if seeder == "dev" else "prod")

    result: Final = CliRunner().invoke(cli.app, [seeder])

    assert result.exit_code == 0
    run.assert_awaited_once()
    assert run.await_args is not None
    assert run.await_args.kwargs["administrators"] == [SeededAdministrator(zitadel_user_id, PermissionLevel.OWNER)]


@pytest.mark.usefixtures("lists")
@pytest.mark.parametrize("environment", ["prod", "production", "Staging", "test"])
def test_development_seeder_refuses_other_environments(monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    run: Final = AsyncMock()
    monkeypatch.setattr(cli, "_run", run)
    monkeypatch.setattr(cli.SETTINGS, "environment", environment)

    result: Final = CliRunner().invoke(cli.app, ["dev"])

    assert result.exit_code != 0
    run.assert_not_awaited()


@pytest.mark.parametrize(
    ("environment", "seeder", "is_permitted"),
    [("dev", "dev", True), ("staging", "dev", False), ("dev", "prod", True), ("prod", "prod", False)],
)
def test_example_id_is_only_permitted_in_development(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    seeder: str,
    is_permitted: bool,
) -> None:
    run: Final = AsyncMock()
    monkeypatch.setattr(cli, "_run", run)
    monkeypatch.setattr(cli.SETTINGS, "environment", environment)
    for name in ["SEED_ADMINISTRATORS_DEV", "SEED_ADMINISTRATORS_PROD"]:
        monkeypatch.setenv(name, "123456789012345678:owner")

    result: Final = CliRunner().invoke(cli.app, [seeder])

    assert (result.exit_code == 0) is is_permitted
    assert run.await_count == int(is_permitted)


def test_example_id_is_the_one_of_the_example_file() -> None:
    example: Final = (Path(__file__).resolve().parents[3] / ".env.example").read_text(encoding="utf-8")

    assert f"SEED_ADMINISTRATORS_DEV={_EXAMPLE_ZITADEL_USER_ID}:owner\n" in example
