from typing import Final
from unittest.mock import AsyncMock

import pytest
from typer.testing import CliRunner

from backend.models.tables import PermissionLevel
from backend.seed import cli
from backend.seed.administrators import SeededAdministrator
from backend.seed.administrators import parse_administrators


def test_list_of_administrators_is_parsed() -> None:
    assert parse_administrators("LIST", "123:owner, 456:admin") == [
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
    ],
)
def test_invalid_list_of_administrators_is_rejected(value: str | None, message: str) -> None:
    with pytest.raises(ValueError, match=message) as exc_info:
        _ = parse_administrators("LIST", value)

    assert "`LIST`" in str(exc_info.value)


@pytest.fixture
def lists(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEED_ADMINISTRATORS_DEV", "1:owner")
    monkeypatch.setenv("SEED_ADMINISTRATORS_PROD", "2:owner")


@pytest.mark.usefixtures("lists")
@pytest.mark.parametrize(("environment", "zitadel_user_id"), [("dev", "1"), ("prod", "2")])
def test_each_seeder_uses_its_own_list(
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    zitadel_user_id: str,
) -> None:
    run: Final = AsyncMock()
    monkeypatch.setattr(cli, "_run", run)

    result: Final = CliRunner().invoke(cli.app, [environment])

    assert result.exit_code == 0
    run.assert_awaited_once()
    assert run.await_args is not None
    assert run.await_args.kwargs["administrators"] == [SeededAdministrator(zitadel_user_id, PermissionLevel.OWNER)]


@pytest.mark.usefixtures("lists")
def test_development_seeder_refuses_the_production_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    run: Final = AsyncMock()
    monkeypatch.setattr(cli, "_run", run)
    monkeypatch.setattr(cli.SETTINGS, "environment", "prod")

    result: Final = CliRunner().invoke(cli.app, ["dev"])

    assert result.exit_code != 0
    run.assert_not_awaited()
