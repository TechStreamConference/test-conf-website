import ast
import inspect
import re
import sys
import types
import typing
from collections import defaultdict
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from fastapi import APIRouter
from fastapi.responses import FileResponse
from fastapi.responses import RedirectResponse
from fastapi.responses import Response
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlmodel import SQLModel

from backend import routes
from backend.config import Settings
from backend.csrf import CSRF_HEADER_NAME
from backend.database import get_session
from backend.main import app
from backend.models import responses
from backend.models.responses import ApiResponseModel
from backend.models.responses import CsrfProtectionResponseV1
from backend.routes import v1_api
from backend.session import SESSION_COOKIE_NAME
from backend.versioned_entities import REVISION_TABLE_INFO_KEY

_ENV_EXAMPLE_FILE = Path(__file__).resolve().parents[3] / ".env.example"

_FRONTEND_CONTENT_LANGUAGE_FILE = (
    Path(__file__).resolve().parents[3] / "frontend" / "src" / "bff" / "content-language.ts"
)

_FRONTEND_SESSION_COOKIE_NAME_PATTERN = re.compile(r"const SESSION_COOKIE_NAME = '([^']+)';")

_FRONTEND_CSRF_FILE = Path(__file__).resolve().parents[3] / "frontend" / "src" / "lib" / "helper" / "csrf.ts"

_FRONTEND_CSRF_HEADER_NAME_PATTERN = re.compile(r"const CSRF_HEADER_NAME = '([^']+)';")

_READ_ONLY_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_CAMEL_CASE_PATTERN = re.compile(r"[a-z][a-zA-Z0-9]*")

_ROUTES_DIRECTORY = Path(routes.__file__).parent

# The attributes of a versioned entity that hold its revision table and its child tables.
_REVISION_TABLE_ATTRIBUTES = frozenset({"revision_table", "child_tables"})

# Framework response classes carry no generated client model, so the versioning
# rule cannot apply to them. Matched by identity so that a same-named local class
# does not slip through. `NoneType` is a 204 No Content endpoint: it has no
# response body and therefore no generated client model either.
_EXEMPT_RESPONSE_TYPES = frozenset[type]({Response, FileResponse, RedirectResponse, type(None)})


def _collect_routes(router: APIRouter) -> list[APIRoute]:
    """Recursively collect all APIRoute objects from a router and its included sub-routers."""
    result: Final[list[APIRoute]] = []
    for item in router.routes:
        if isinstance(item, APIRoute):
            result.append(item)
        elif hasattr(item, "include_context"):
            result.extend(_collect_routes(item.include_context.included_router))  # type: ignore[unknownMemberType, unknownArgumentType]
    return result


def _response_models() -> list[type]:
    module: Final = sys.modules[responses.__name__]
    return [
        obj
        for _, obj in inspect.getmembers(module, inspect.isclass)
        if obj is not ApiResponseModel and obj.__module__ == module.__name__
    ]


def _union_members(model_type: type) -> tuple[type, ...]:
    # A response documented as a union of models is versioned if each of its members is.
    if typing.get_origin(model_type) in {typing.Union, types.UnionType}:
        return typing.get_args(model_type)
    return (model_type,)


def _revision_table_names(metadata: sa.MetaData) -> frozenset[str]:
    return frozenset(table.name for table in metadata.tables.values() if table.info.get(REVISION_TABLE_INFO_KEY))


def _revision_table_accesses(source: str, revision_table_names: frozenset[str]) -> list[str]:
    """Finds the places in `source` that use a revision table or a child table: the attributes `revision_table` and
    `child_tables`, or a string that contains the name of such a table, such as raw SQL.
    """
    accesses: Final[list[str]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute) and node.attr in _REVISION_TABLE_ATTRIBUTES:
            accesses.append(f"line {node.lineno}: `.{node.attr}`")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            accesses.extend(
                f"line {node.lineno}: `{name}`"
                for name in sorted(revision_table_names)
                if re.search(rf"\b{name}\b", node.value) is not None
            )
    return accesses


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("rows = select(talk.default_view)", []),
        ("rows = select(talk.revision_table)", ["line 1: `.revision_table`"]),
        ('rows = select(talk.child_views["translation"])', []),
        ('rows = select(talk.child_tables["translation"])', ["line 1: `.child_tables`"]),
        ('rows = text("SELECT * FROM talk_revisions")', ["line 1: `talk_revisions`"]),
        ('rows = text("SELECT * FROM old_talk_revisions_backup")', []),
        ('name = "talks"', []),
    ],
)
def test_revision_table_accesses_are_found(source: str, expected: list[str]) -> None:
    assert _revision_table_accesses(source, frozenset({"talk_revisions"})) == expected


@pytest.mark.parametrize(
    "path",
    sorted(_ROUTES_DIRECTORY.rglob("*.py")),
    ids=lambda path: str(path.relative_to(_ROUTES_DIRECTORY)),
)
def test_routes_do_not_read_revision_tables(path: Path) -> None:
    # Routes read versioned entities through their views and query helpers, which know the workflow.
    accesses: Final = _revision_table_accesses(
        path.read_text(encoding="utf-8"),
        _revision_table_names(SQLModel.metadata),
    )

    assert not accesses, f"'{path}' reads a revision table directly: {accesses}"


@pytest.fixture(scope="module")
def api_routes() -> list[APIRoute]:
    # If another API version is added, we can also collect those here.
    return _collect_routes(v1_api.ROUTER)


def test_all_endpoints_have_versioned_operation_id(api_routes: list[APIRoute]) -> None:
    assert len(api_routes) > 0

    for route in api_routes:
        assert route.operation_id is not None, f"Endpoint '{route.path}' has no operation_id defined"
        assert re.search(r"v\d+$", route.operation_id) is not None, (
            f"Endpoint '{route.path}' has `operation_id` '{route.operation_id}' which does not end with 'v<digits>'"
        )


def test_operation_ids_are_unique(api_routes: list[APIRoute]) -> None:
    # The operation ID determines the function name in the auto-generated
    # frontend API client, so duplicates would produce clashing client functions.
    assert len(api_routes) > 0

    paths_by_operation_id: Final[dict[str, list[str]]] = defaultdict(list)
    for route in api_routes:
        assert route.operation_id is not None, f"Endpoint '{route.path}' has no operation_id defined"
        paths_by_operation_id[route.operation_id].append(route.path)

    duplicates: Final = {operation_id: paths for operation_id, paths in paths_by_operation_id.items() if len(paths) > 1}
    assert not duplicates, f"Operation IDs are used by multiple endpoints: {duplicates}"


def test_all_response_model_types_are_versioned(api_routes: list[APIRoute]) -> None:
    assert len(api_routes) > 0

    collected: Final[list[tuple[str, type]]] = []
    for route in api_routes:
        hints = typing.get_type_hints(route.endpoint)
        return_type = hints.get("return")
        assert return_type is not None, f"Endpoint '{route.path}' has no return type annotation"
        collected.append((route.path, return_type))

        for response_info in route.responses.values():
            model = response_info.get("model")
            assert model is not None, f"Endpoint '{route.path}' has a response without a model defined"
            collected.extend((route.path, member) for member in _union_members(model))

    for path, model_type in collected:
        if any(model_type is exempt for exempt in _EXEMPT_RESPONSE_TYPES):
            continue

        type_name = getattr(model_type, "__name__", None) or str(model_type)
        assert re.search(r"V\d+$", type_name) is not None, (
            f"Response model type '{type_name}' on endpoint '{path}' does not end with 'V<digits>'"
        )


@pytest.mark.parametrize("model", _response_models(), ids=lambda m: m.__name__)
def test_response_model_names_are_versioned(model: type) -> None:
    assert re.search(r"V\d+$", model.__name__) is not None, (
        f"Response model type '{model.__name__}' does not end with 'V<digits>'"
    )


@pytest.mark.parametrize("model", _response_models(), ids=lambda m: m.__name__)
def test_response_model_inherits_from_api_response_model(model: type) -> None:
    assert issubclass(model, ApiResponseModel), f"{model.__name__} must inherit from ApiResponseModel"


@pytest.mark.parametrize("model", _response_models(), ids=lambda m: m.__name__)
def test_response_model_field_names_are_camel_case(model: type) -> None:
    assert issubclass(model, BaseModel), f"{model.__name__} must be a Pydantic model"

    # Test the generator with a sample field name.
    generator: Final = model.model_config.get("alias_generator")
    assert callable(generator)
    assert generator("some_field_name") == "someFieldName"

    # Check the actual field names.
    schema: Final = model.model_json_schema(mode="serialization")
    for field_name in schema.get("properties", {}):
        assert _CAMEL_CASE_PATTERN.fullmatch(field_name) is not None, (
            f"Field '{field_name}' of {model.__name__} is not camelCase"
        )


def test_env_example_satisfies_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    # CI seeds its `.env` by copying `.env.example`, so the example file has to
    # provide every mandatory setting.
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)
        monkeypatch.delenv(field_name.lower(), raising=False)

    assert _ENV_EXAMPLE_FILE.is_file(), f"'{_ENV_EXAMPLE_FILE}' does not exist"

    Settings(_env_file=_ENV_EXAMPLE_FILE)  # type: ignore[reportCallIssue]


def test_frontend_session_cookie_name_matches_backend() -> None:
    # The frontend ignores the language cookie while a session cookie exists, so it has to know the cookie's name.
    source: Final = _FRONTEND_CONTENT_LANGUAGE_FILE.read_text(encoding="utf-8")

    match: Final = _FRONTEND_SESSION_COOKIE_NAME_PATTERN.search(source)

    assert match is not None, f"'{_FRONTEND_CONTENT_LANGUAGE_FILE}' does not define SESSION_COOKIE_NAME"
    assert match.group(1) == SESSION_COOKIE_NAME


def test_frontend_csrf_token_header_matches_backend() -> None:
    source: Final = _FRONTEND_CSRF_FILE.read_text(encoding="utf-8")

    match: Final = _FRONTEND_CSRF_HEADER_NAME_PATTERN.search(source)

    assert match is not None, f"'{_FRONTEND_CSRF_FILE}' does not define CSRF_HEADER_NAME"
    assert match.group(1) == CSRF_HEADER_NAME


def _state_changing_operations() -> list[tuple[str, str]]:
    return [
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
        if method.upper() not in _READ_ONLY_METHODS
    ]


def test_all_state_changing_routes_are_in_the_openapi_document() -> None:
    # The tests of the CSRF protection find the routes in the OpenAPI document.
    number_of_routes: Final = sum(
        len((route.methods or set()) - _READ_ONLY_METHODS) for route in _collect_routes(app.router)
    )

    assert number_of_routes > 0
    assert len(_state_changing_operations()) == number_of_routes


@pytest.mark.parametrize(("method", "path"), _state_changing_operations())
def test_state_changing_routes_are_protected_against_csrf(method: str, path: str) -> None:
    def override_session() -> None:
        raise RuntimeError("The request has to be rejected before it reaches the database.")

    app.dependency_overrides[get_session] = override_session
    try:
        # The placeholders of path parameters stay in the path: the request has to be rejected before that matters.
        response: Final = TestClient(app).request(
            method,
            path,
            headers={"Cookie": f"{SESSION_COOKIE_NAME}=session-token"},
        )
    finally:
        _ = app.dependency_overrides.pop(get_session)

    assert response.status_code == 403, f"{method} '{path}' is not protected against CSRF"
    assert response.json() == CsrfProtectionResponseV1().model_dump()


@pytest.mark.parametrize(("method", "path"), _state_changing_operations())
def test_state_changing_routes_document_the_csrf_rejection(method: str, path: str) -> None:
    responses_by_status: Final = app.openapi()["paths"][path][method.lower()]["responses"]

    assert "403" in responses_by_status, f"{method} '{path}' does not document status code 403"
    assert CsrfProtectionResponseV1.__name__ in str(responses_by_status["403"])


def test_all_v1_operations_document_internal_server_error() -> None:
    for path, operations in app.openapi()["paths"].items():
        if not path.startswith("/v1/"):
            continue
        for method, operation in operations.items():
            assert "500" in operation["responses"], f"{method.upper()} '{path}' does not document status code 500"
