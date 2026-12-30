import pytest

from backend.models.tables import PermissionLevel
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
        pytest.param("123:owner,123:admin", "more than once", id="duplicate"),
    ],
)
def test_invalid_list_of_administrators_is_rejected(value: str | None, message: str) -> None:
    with pytest.raises(ValueError, match=message) as exc_info:
        _ = parse_administrators("LIST", value)

    assert "`LIST`" in str(exc_info.value)
