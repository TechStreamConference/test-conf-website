"""Tests writing revisions of versioned entities against a real PostgreSQL database."""

import asyncio
from collections.abc import AsyncGenerator
from collections.abc import Generator
from contextlib import AbstractContextManager
from contextlib import nullcontext
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from enum import StrEnum
from enum import auto
from typing import Final
from typing import final

import pytest
import pytest_asyncio
import sqlalchemy as sa
from pydantic import AwareDatetime
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy_declarative_extensions import register_sqlalchemy_events
from testcontainers.community.postgres import PostgresContainer

from backend.revisions import ChildRow
from backend.revisions import MissingChildRowsError
from backend.revisions import MissingValuesError
from backend.revisions import RevisionContent
from backend.revisions import StateChangeNotAllowedError
from backend.revisions import WrittenRevision
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.versioned_entities import ChildTable
from backend.versioned_entities import EnumIdentity
from backend.versioned_entities import GeneratedIdentity
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState
from backend.workflows import Workflow

from .database import POSTGRES_IMAGE

pytestmark = pytest.mark.integration

_DRAFT = RevisionState.DRAFT
_PENDING = RevisionState.PENDING
_APPROVED = RevisionState.APPROVED
_REJECTED = RevisionState.REJECTED
_REMOVED = RevisionState.REMOVED
_EDITED = RevisionAction.EDITED

_STARTS_AT = datetime(2030, 5, 1, 10, 0, tzinfo=UTC)


@final
class _Format(StrEnum):
    TALK = auto()
    PANEL = auto()


@final
class _TalkFields(BaseModel):
    title: str
    format: _Format
    starts_at: AwareDatetime | None


@final
class _TranslationFields(BaseModel):
    summary: str


@final
class _OtherFields(BaseModel):
    title: str


_METADATA: Final = sa.MetaData()
_USERS: Final = sa.Table("users", _METADATA, sa.Column("id", sa.Integer, primary_key=True))
_TALK: Final = VersionedEntity(
    name="talk",
    workflow=Workflow.REVIEW_AND_APPROVE,
    identity=GeneratedIdentity(columns=(sa.Column("room", sa.Text, nullable=False),)),
    fields=_TalkFields,
    columns=[sa.Column("track", sa.Text, nullable=False)],
    required_fields=frozenset({"title", "starts_at"}),
    children=[
        ChildTable(
            name="translation",
            fields=_TranslationFields,
            key=(sa.Column("language_tag", sa.Text),),
            columns=(sa.Column("reviewed", sa.Boolean, nullable=False),),
            required_keys=frozenset({("de",)}),
            required_fields=frozenset({"summary"}),
        ),
    ],
    metadata=_METADATA,
)
register_sqlalchemy_events(_METADATA, views=True, functions=True, triggers=True)


def _translation(language_tag: str, summary: str, *, reviewed: bool = False) -> ChildRow:
    return ChildRow(
        key={"language_tag": language_tag},
        fields=_TranslationFields(summary=summary),
        columns={"reviewed": reviewed},
    )


def _content(
    title: str = "Title",
    *,
    translations: tuple[ChildRow, ...] = (),
    starts_at: datetime | None = _STARTS_AT,
) -> RevisionContent:
    return RevisionContent(
        fields=_TalkFields(title=title, format=_Format.TALK, starts_at=starts_at),
        columns={"track": "Main"},
        children={"translation": translations or (_translation("de", "Titel"), _translation("en", "Title"))},
    )


@pytest.fixture(scope="module")
def database_url() -> Generator[str]:
    with PostgresContainer(POSTGRES_IMAGE) as postgres:
        url: Final = postgres.get_connection_url(driver="psycopg")
        engine: Final = sa.create_engine(url)
        try:
            _METADATA.create_all(engine)
            with engine.begin() as connection:
                _ = connection.execute(_USERS.insert().values(id=1))
        finally:
            engine.dispose()
        yield url


@pytest_asyncio.fixture
async def engine(database_url: str) -> AsyncGenerator[AsyncEngine]:
    engine: Final = create_async_engine(database_url)
    try:
        yield engine
    finally:
        await engine.dispose()


async def _new_talk(engine: AsyncEngine) -> int:
    async with AsyncSession(engine) as session, session.begin():
        return await add_identity(session, _TALK, room="Room 1")


async def _add(
    engine: AsyncEngine,
    talk_id: int,
    state: RevisionState,
    content: RevisionContent | None = None,
    *,
    action: RevisionAction = _EDITED,
    created_by: int | None = None,
) -> WrittenRevision:
    async with AsyncSession(engine) as session, session.begin():
        return await add_revision(
            session,
            _TALK,
            talk_id,
            state=state,
            action=action,
            created_by=created_by,
            content=content,
        )


async def _revisions(engine: AsyncEngine, talk_id: int) -> list[sa.RowMapping]:
    revisions: Final = _TALK.revision_table
    async with AsyncSession(engine) as session:
        return list(
            (
                await session.execute(
                    sa.select(revisions).where(revisions.c.talk_id == talk_id).order_by(revisions.c.revision),
                )
            )
            .mappings()
            .all(),
        )


async def _translations(engine: AsyncEngine, talk_id: int, revision: int) -> dict[str, tuple[str, bool]]:
    table: Final = _TALK.child_tables["translation"]
    async with AsyncSession(engine) as session:
        rows: Final = await session.execute(
            sa.select(table.c.language_tag, table.c.summary, table.c.reviewed).where(
                table.c.talk_id == talk_id,
                table.c.revision == revision,
            ),
        )
        return {language_tag: (summary, reviewed) for language_tag, summary, reviewed in rows}


@pytest.mark.asyncio
async def test_new_identities_store_their_columns(engine: AsyncEngine) -> None:
    identities: Final = _TALK.identity_table
    assert identities is not None

    talk_ids: Final = [await _new_talk(engine) for _ in range(2)]

    async with AsyncSession(engine) as session:
        rows: Final = await session.execute(sa.select(identities.c.id).where(identities.c.room == "Room 1"))
        assert set(talk_ids) <= set(rows.scalars())
    assert talk_ids[0] != talk_ids[1]


@pytest.mark.asyncio
async def test_entity_without_an_identity_table_has_no_new_identities(engine: AsyncEngine) -> None:
    entity: Final = VersionedEntity(
        name="page",
        workflow=Workflow.AUTO_PUBLISH,
        fields=_OtherFields,
        identity=EnumIdentity("format", _Format),
        metadata=sa.MetaData(),
    )

    async with AsyncSession(engine) as session:
        with pytest.raises(ValueError, match="no identity table"):
            _ = await add_identity(session, entity)


@pytest.mark.asyncio
async def test_first_revision_stores_the_content(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)

    written: Final = await _add(
        engine,
        talk_id,
        _PENDING,
        _content(),
        action=RevisionAction.SUBMITTED,
        created_by=1,
    )

    assert written == WrittenRevision(revision=1, added=True)
    revisions: Final = await _revisions(engine, talk_id)
    assert len(revisions) == 1
    assert revisions[0]["title"] == "Title"
    assert revisions[0]["format"] == _Format.TALK
    assert revisions[0]["starts_at"] == _STARTS_AT
    assert revisions[0]["track"] == "Main"
    assert revisions[0]["state"] == _PENDING
    assert revisions[0]["action"] == RevisionAction.SUBMITTED
    assert revisions[0]["created_by"] == 1
    assert await _translations(engine, talk_id, 1) == {"de": ("Titel", False), "en": ("Title", False)}


@pytest.mark.asyncio
async def test_first_revision_needs_content(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)

    with pytest.raises(ValueError, match="needs content"):
        _ = await _add(engine, talk_id, _DRAFT)


@pytest.mark.asyncio
async def test_first_revision_needs_an_initial_state(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)

    with pytest.raises(StateChangeNotAllowedError) as error:
        _ = await _add(engine, talk_id, _REJECTED, _content())

    assert (error.value.from_state, error.value.to_state) == (None, _REJECTED)
    assert await _revisions(engine, talk_id) == []


@pytest.mark.asyncio
async def test_edit_adds_a_complete_snapshot(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _DRAFT, _content())

    written: Final = await _add(
        engine,
        talk_id,
        _DRAFT,
        _content(translations=(_translation("de", "Neuer Titel"), _translation("en", "Title"))),
    )

    assert written == WrittenRevision(revision=2, added=True)
    assert await _translations(engine, talk_id, 1) == {"de": ("Titel", False), "en": ("Title", False)}
    assert await _translations(engine, talk_id, 2) == {"de": ("Neuer Titel", False), "en": ("Title", False)}


@pytest.mark.asyncio
async def test_unchanged_edit_adds_no_revision(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _DRAFT, _content())

    # The same content, with the child rows in another order and the time in another timezone.
    written: Final = await _add(
        engine,
        talk_id,
        _DRAFT,
        _content(
            translations=(_translation("en", "Title"), _translation("de", "Titel")),
            starts_at=_STARTS_AT.astimezone(timezone(timedelta(hours=2))),
        ),
    )

    assert written == WrittenRevision(revision=1, added=False)
    assert len(await _revisions(engine, talk_id)) == 1


@pytest.mark.asyncio
async def test_change_of_a_child_row_is_a_change(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _DRAFT, _content())

    written: Final = await _add(
        engine,
        talk_id,
        _DRAFT,
        _content(translations=(_translation("de", "Titel", reviewed=True), _translation("en", "Title"))),
    )

    assert written == WrittenRevision(revision=2, added=True)


@pytest.mark.asyncio
async def test_change_of_state_without_content_copies_the_content(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _DRAFT, _content())

    written: Final = await _add(engine, talk_id, _PENDING, action=RevisionAction.SUBMITTED)

    assert written == WrittenRevision(revision=2, added=True)
    first, second = await _revisions(engine, talk_id)
    for column in ("title", "format", "starts_at", "track"):
        assert second[column] == first[column]
    assert second["state"] == _PENDING
    assert await _translations(engine, talk_id, 2) == await _translations(engine, talk_id, 1)


@pytest.mark.asyncio
async def test_change_of_state_with_the_same_content_is_a_change(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _PENDING, _content())

    written: Final = await _add(engine, talk_id, _APPROVED, _content(), action=RevisionAction.APPROVED)

    assert written == WrittenRevision(revision=2, added=True)


@pytest.mark.asyncio
async def test_same_state_without_content_adds_no_revision(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _PENDING, _content())
    _ = await _add(engine, talk_id, _REJECTED, action=RevisionAction.REJECTED)

    # The workflow doesn't allow `Rejected` after `Rejected`, but nothing changes, so it is no error.
    written: Final = await _add(engine, talk_id, _REJECTED, action=RevisionAction.REJECTED)

    assert written == WrittenRevision(revision=2, added=False)


@pytest.mark.asyncio
async def test_change_of_state_that_the_workflow_does_not_allow_is_rejected(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _DRAFT, _content())

    with pytest.raises(StateChangeNotAllowedError) as error:
        _ = await _add(engine, talk_id, _REJECTED)

    assert (error.value.from_state, error.value.to_state) == (_DRAFT, _REJECTED)
    assert len(await _revisions(engine, talk_id)) == 1


@pytest.mark.asyncio
async def test_going_back_to_older_content_is_a_change(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _DRAFT, _content("First"))
    _ = await _add(engine, talk_id, _DRAFT, _content("Second"))

    written: Final = await _add(engine, talk_id, _DRAFT, _content("First"))

    assert written == WrittenRevision(revision=3, added=True)


@pytest.mark.parametrize(
    ("content", "error", "match"),
    [
        (
            RevisionContent(
                fields=_OtherFields(title="Title"), columns={"track": "Main"}, children={"translation": ()}
            ),
            TypeError,
            "_TalkFields",
        ),
        (_content()._replace(columns={}), ValueError, "extra columns"),
        (_content()._replace(children={}), ValueError, "child tables"),
        (
            _content(translations=(ChildRow(key={"language": "de"}, fields=_TranslationFields(summary="Titel")),)),
            ValueError,
            "key columns of `translation`",
        ),
        (
            _content(translations=(ChildRow(key={"language_tag": "de"}, fields=_TranslationFields(summary="Titel")),)),
            ValueError,
            "extra columns of `translation`",
        ),
        (
            _content(translations=(_translation("de", "Titel"), _translation("de", "Anderer Titel"))),
            ValueError,
            "more than one row",
        ),
    ],
    ids=["fields type", "extra columns", "child tables", "key columns", "child extra columns", "duplicate key"],
)
@pytest.mark.asyncio
async def test_content_that_does_not_fit_the_entity_is_rejected(
    engine: AsyncEngine,
    content: RevisionContent,
    error: type[Exception],
    match: str,
) -> None:
    talk_id: Final = await _new_talk(engine)

    with pytest.raises(error, match=match):
        _ = await _add(engine, talk_id, _DRAFT, content)

    assert await _revisions(engine, talk_id) == []


@pytest.mark.parametrize(
    ("content", "error", "match"),
    [
        (_content(translations=(_translation("en", "Title"),)), MissingChildRowsError, "'de'"),
        (_content(" "), MissingValuesError, "'title'"),
        (_content(starts_at=None), MissingValuesError, "'starts_at'"),
        (
            _content(translations=(_translation("de", "Titel"), _translation("en", ""))),
            MissingValuesError,
            "`translation`.*'summary'",
        ),
    ],
    ids=["missing language", "blank text", "no value", "blank text in a child row"],
)
@pytest.mark.asyncio
async def test_only_public_revisions_have_to_be_complete(
    engine: AsyncEngine,
    content: RevisionContent,
    error: type[Exception],
    match: str,
) -> None:
    talk_id: Final = await _new_talk(engine)
    for state in (_DRAFT, _PENDING):
        _ = await _add(engine, talk_id, state, content)

    with pytest.raises(error, match=match):
        _ = await _add(engine, talk_id, _APPROVED)
    with pytest.raises(error, match=match):
        _ = await _add(engine, talk_id, _APPROVED, content)

    assert (await _add(engine, talk_id, _REJECTED)).added
    assert (await _add(engine, talk_id, _REMOVED)).added
    with pytest.raises(error, match=match):
        _ = await _add(engine, talk_id, _APPROVED)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("translation", "error"),
    [
        pytest.param(_translation("de", "Titel"), nullcontext(), id="allowed gap"),
        pytest.param(_translation("en", "Title"), pytest.raises(MissingChildRowsError), id="other missing language"),
        pytest.param(_translation("de", ""), pytest.raises(MissingValuesError), id="blank text"),
    ],
)
async def test_only_the_allowed_rows_may_be_missing(
    engine: AsyncEngine,
    translation: ChildRow,
    error: AbstractContextManager[object],
) -> None:
    talk_id: Final = await _new_talk(engine)

    async with AsyncSession(engine) as session, session.begin():
        with error:
            _ = await add_revision(
                session,
                _TALK,
                talk_id,
                state=_APPROVED,
                action=RevisionAction.CREATED,
                created_by=None,
                content=_content(translations=(translation,)),
                allowed_gaps={"translation": frozenset({("en",)})},
            )


@pytest.mark.asyncio
async def test_primary_key_rejects_a_concurrent_revision_with_the_same_number(engine: AsyncEngine) -> None:
    talk_id: Final = await _new_talk(engine)
    _ = await _add(engine, talk_id, _DRAFT, _content())

    async with AsyncSession(engine) as first, first.begin():
        _ = await add_revision(
            first,
            _TALK,
            talk_id,
            state=_DRAFT,
            action=_EDITED,
            created_by=None,
            content=_content("First"),
        )
        # The second write also reads revision 1 as the latest, and waits for the first transaction on the insert.
        second: Final = asyncio.create_task(_add(engine, talk_id, _DRAFT, _content("Second")))
        await asyncio.sleep(0.5)
        assert not second.done()

    with pytest.raises(IntegrityError, match="pk_talk_revisions"):
        _ = await second

    revisions: Final = await _revisions(engine, talk_id)
    assert [revision["title"] for revision in revisions] == ["Title", "First"]
