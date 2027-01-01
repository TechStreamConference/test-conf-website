"""Tests reading and writing talks and panels against a real PostgreSQL database."""

from datetime import date
from typing import Any
from typing import Final

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import TALK
from backend.models.tables import ContributorKind
from backend.models.tables import TalkFields
from backend.models.tables import TalkFormat
from backend.models.tables import TalkSpeakerRole
from backend.models.tables import TalkTranslationFields
from backend.revisions import MissingChildRowsError
from backend.revisions import MissingValuesError
from backend.revisions import WrittenRevision
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.talks import InvalidSpeakersError
from backend.talks import Panel
from backend.talks import Talk
from backend.talks import TalkContent
from backend.talks import add_talk
from backend.talks import add_talk_revision
from backend.talks import fetch_approved_talks
from backend.translations import TranslatedEntity
from backend.translations import fetch_translated
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_duration
from .content import add_event
from .content import add_tag
from .content import event_fields
from .people import add_contributor
from .people import add_user

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_PENDING = RevisionState.PENDING
_APPROVED = RevisionState.APPROVED


async def _add_event(db: AsyncSession) -> int:
    return await add_event(db, event_fields(date(2098, 5, 1)))


async def _add_speakers(db: AsyncSession, event_id: int, number: int) -> list[int]:
    return [
        await add_contributor(db, await add_user(db), event_id, ContributorKind.SPEAKER, state=_PENDING)
        for _ in range(number)
    ]


def _texts(title: str = "Title") -> dict[str, TalkTranslationFields]:
    return {language: TalkTranslationFields(title=title, description="Description") for language in ("de", "en")}


async def _talk(db: AsyncSession, presenters: list[int], title: str = "Title") -> Talk:
    """The complete content of a talk with a new tag and a new duration."""
    return Talk(
        translations=_texts(title),
        notes="Notes",
        tag_ids=frozenset({await add_tag(db, {"de": "Etikett", "en": "Tag"})}),
        duration_ids=frozenset({await add_duration(db, 7)}),
        presenters=presenters,
    )


async def _contents(db: AsyncSession, event_id: int) -> list[TalkContent]:
    return [talk.content for talk in await fetch_approved_talks(db, event_id)]


@pytest.mark.asyncio
async def test_a_talk_is_read_as_it_was_written(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    first, second = await _add_speakers(db, event_id, 2)
    # The order of the presenters is not the order of their IDs.
    content: Final = await _talk(db, [second, first])

    talk_id: Final = await add_talk(db, event_id, content, state=_APPROVED, created_by=None)

    talks: Final = await fetch_approved_talks(db, event_id)
    assert [(talk.texts.identity, talk.content) for talk in talks] == [(talk_id, content)]


@pytest.mark.asyncio
async def test_a_panel_is_read_as_it_was_written(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    first, second, third = await _add_speakers(db, event_id, 3)
    talk: Final = await _talk(db, [first])
    common: Final = {
        "translations": talk.translations,
        "notes": None,
        "tag_ids": talk.tag_ids,
        "duration_ids": talk.duration_ids,
    }
    panels: Final = [
        Panel.model_validate({**common, "moderators": [third], "panelists": [second, first]}),
        # A panel in planning may have no people yet.
        Panel.model_validate({**common, "moderators": [], "panelists": []}),
    ]

    for panel in panels:
        _ = await add_talk(db, event_id, panel, state=_APPROVED, created_by=None)

    assert await _contents(db, event_id) == panels


@pytest.mark.asyncio
async def test_only_the_approved_content_is_read(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    speakers: Final = await _add_speakers(db, event_id, 2)
    old: Final = await _talk(db, speakers[:1], "Old")
    new: Final = old.model_copy(update={"translations": _texts("New"), "presenters": speakers})
    talk_id: Final = await add_talk(db, event_id, old, state=_PENDING, created_by=None)
    assert await _contents(db, event_id) == []

    for content, state, expected in [
        (old, _APPROVED, [old]),
        (new, _PENDING, [old]),
        (new, _APPROVED, [new]),
        (new, RevisionState.REMOVED, []),
    ]:
        _ = await add_talk_revision(
            db,
            talk_id,
            content,
            state=state,
            action=RevisionAction.EDITED,
            created_by=None,
        )
        assert await _contents(db, event_id) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("new_state", [_APPROVED, RevisionState.REMOVED])
async def test_changes_while_reading_do_not_mix_revisions(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    new_state: RevisionState,
) -> None:
    event_id: Final = await _add_event(db)
    speakers: Final = await _add_speakers(db, event_id, 2)
    old: Final = await _talk(db, speakers[:1], "Old")
    new: Final = old.model_copy(
        update={
            "translations": _texts("New"),
            "tag_ids": frozenset({await add_tag(db, {"de": "Neues Etikett", "en": "New Tag"})}),
            "presenters": speakers,
        },
    )
    talk_id: Final = await add_talk(db, event_id, old, state=_APPROVED, created_by=None)

    async def fetch_and_change(
        *arguments: Any,  # noqa: ANN401
    ) -> list[TranslatedEntity[TalkFields, TalkTranslationFields]]:
        texts: Final = await fetch_translated(*arguments)
        _ = await add_talk_revision(
            db,
            talk_id,
            new,
            state=new_state,
            action=RevisionAction.EDITED,
            created_by=None,
        )
        return texts

    monkeypatch.setattr("backend.talks.fetch_translated", fetch_and_change)

    assert await _contents(db, event_id) == [old]


@pytest.mark.asyncio
async def test_each_event_has_its_own_talks(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    other_id: Final = await _add_event(db)
    talk: Final = await _talk(db, await _add_speakers(db, event_id, 1))
    _ = await add_talk(db, event_id, talk, state=_APPROVED, created_by=None)

    assert await _contents(db, event_id) == [talk]
    assert await _contents(db, other_id) == []


@pytest.mark.asyncio
async def test_only_speakers_of_the_event_can_give_a_talk(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    speaker_id: Final = (await _add_speakers(db, event_id, 1))[0]
    speaker_of_other_event_id: Final = (await _add_speakers(db, await _add_event(db), 1))[0]
    team_member_id: Final = await add_contributor(db, await add_user(db), event_id, ContributorKind.TEAM_MEMBER)
    talk: Final = await _talk(db, [speaker_id, speaker_of_other_event_id, team_member_id])

    with pytest.raises(InvalidSpeakersError) as exc_info:
        _ = await add_talk(db, event_id, talk, state=_PENDING, created_by=None)

    assert exc_info.value.contributor_ids == {speaker_of_other_event_id, team_member_id}


@pytest.mark.parametrize("presenters", [[], None])
def test_a_talk_needs_a_presenter(presenters: list[int] | None) -> None:
    with pytest.raises(ValidationError, match="presenters"):
        _ = Talk.model_validate({
            "translations": _texts(),
            "notes": None,
            "tag_ids": [],
            "duration_ids": [],
            "presenters": presenters,
        })


@pytest.mark.parametrize(
    ("content_type", "people"),
    [
        pytest.param(Talk, {"presenters": [1, 2, 1]}, id="presenters"),
        pytest.param(Panel, {"moderators": [1, 1], "panelists": []}, id="moderators"),
        pytest.param(Panel, {"moderators": [], "panelists": [1, 1]}, id="panelists"),
        pytest.param(Panel, {"moderators": [1], "panelists": [2, 1]}, id="two roles"),
    ],
)
def test_a_person_is_part_of_a_talk_only_once(content_type: type[Talk | Panel], people: dict[str, list[int]]) -> None:
    with pytest.raises(ValidationError, match="twice"):
        _ = content_type.model_validate({
            "translations": _texts(),
            "notes": None,
            "tag_ids": [],
            "duration_ids": [],
            **people,
        })


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [_PENDING, _APPROVED])
async def test_invalid_people_are_refused_when_a_revision_is_written(db: AsyncSession, state: RevisionState) -> None:
    event_id: Final = await _add_event(db)
    speakers: Final = await _add_speakers(db, event_id, 1)
    talk: Final = await _talk(db, speakers)
    talk_id: Final = await add_talk(db, event_id, talk, state=state, created_by=None)

    # `model_copy` doesn't validate.
    for presenters in ([], speakers * 2):
        with pytest.raises(ValidationError, match=r"presenters|twice"):
            _ = await add_talk_revision(
                db,
                talk_id,
                talk.model_copy(update={"presenters": presenters}),
                state=state,
                action=RevisionAction.EDITED,
                created_by=None,
            )


@pytest.mark.asyncio
async def test_a_talk_can_become_a_panel_and_a_talk_again(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    first, second = await _add_speakers(db, event_id, 2)
    talk: Final = await _talk(db, [first, second])
    panel: Final = Panel(
        **talk.model_dump(include={"translations", "notes", "tag_ids", "duration_ids"}),
        moderators=[second],
        panelists=[first],
    )
    talk_id: Final = await add_talk(db, event_id, talk, state=_APPROVED, created_by=None)

    for content in (panel, talk):
        _ = await add_talk_revision(
            db,
            talk_id,
            content,
            state=_APPROVED,
            action=RevisionAction.EDITED,
            created_by=None,
        )
        assert await _contents(db, event_id) == [content]


@pytest.mark.asyncio
async def test_only_a_different_order_of_the_people_adds_a_revision(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    first, second = await _add_speakers(db, event_id, 2)
    talk: Final = await _talk(db, [first, second])
    talk_id: Final = await add_talk(db, event_id, talk, state=_APPROVED, created_by=None)

    for presenters, expected in [
        ([first, second], WrittenRevision(revision=1, added=False)),
        ([second, first], WrittenRevision(revision=2, added=True)),
    ]:
        written = await add_talk_revision(
            db,
            talk_id,
            talk.model_copy(update={"presenters": presenters}),
            state=_APPROVED,
            action=RevisionAction.EDITED,
            created_by=None,
        )
        assert written == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("update", "error"),
    [
        pytest.param({"tag_ids": frozenset[int]()}, MissingChildRowsError, id="no tag"),
        pytest.param({"duration_ids": frozenset[int]()}, MissingChildRowsError, id="no duration"),
        pytest.param({"translations": {"de": _texts()["de"]}}, MissingChildRowsError, id="missing language"),
        pytest.param({"translations": _texts("")}, MissingValuesError, id="no title"),
    ],
)
async def test_an_incomplete_talk_can_wait_for_approval_but_not_be_approved(
    db: AsyncSession,
    update: dict[str, object],
    error: type[Exception],
) -> None:
    event_id: Final = await _add_event(db)
    complete: Final = await _talk(db, await _add_speakers(db, event_id, 1))
    talk_id: Final = await add_talk(
        db,
        event_id,
        complete.model_copy(update=update),
        state=_PENDING,
        created_by=None,
    )

    with pytest.raises(error):
        _ = await add_revision(
            db,
            TALK,
            talk_id,
            state=_APPROVED,
            action=RevisionAction.APPROVED,
            created_by=None,
        )


async def _insert_approved_revision(db: AsyncSession, talk_id: int, talk_format: TalkFormat) -> None:
    """Writes the first revision of a talk directly into the table."""
    _ = await db.execute(
        TALK.revision_table.insert().values(
            talk_id=talk_id,
            revision=1,
            format=talk_format,
            state=_APPROVED,
            action=RevisionAction.CREATED,
        ),
    )


async def _insert_talk_with_role(
    db: AsyncSession,
    talk_format: TalkFormat,
    speaker_format: TalkFormat,
    role: TalkSpeakerRole,
) -> int:
    """Writes the rows of a talk with one person directly into the tables. Returns the ID of the event."""
    event_id: Final = await _add_event(db)
    speaker_id: Final = (await _add_speakers(db, event_id, 1))[0]
    talk_id: Final = await add_identity(db, TALK, event_id=event_id)
    await _insert_approved_revision(db, talk_id, talk_format)
    _ = await db.execute(
        sa.insert(TALK.child_tables["speaker"]).values(
            talk_id=talk_id,
            revision=1,
            event_contributor_id=speaker_id,
            format=speaker_format,
            role=role,
            position=0,
        ),
    )
    return event_id


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("talk_format", "speaker_format", "role"),
    [
        (TalkFormat.TALK, TalkFormat.TALK, TalkSpeakerRole.MODERATOR),
        (TalkFormat.TALK, TalkFormat.TALK, TalkSpeakerRole.PANELIST),
        (TalkFormat.PANEL, TalkFormat.PANEL, TalkSpeakerRole.PRESENTER),
        # The format of the person has to be the format of the talk.
        (TalkFormat.TALK, TalkFormat.PANEL, TalkSpeakerRole.PANELIST),
        (TalkFormat.PANEL, TalkFormat.TALK, TalkSpeakerRole.PRESENTER),
    ],
)
async def test_the_database_rejects_roles_that_do_not_fit_the_format(
    db: AsyncSession,
    talk_format: TalkFormat,
    speaker_format: TalkFormat,
    role: TalkSpeakerRole,
) -> None:
    with pytest.raises(IntegrityError):
        _ = await _insert_talk_with_role(db, talk_format, speaker_format, role)


@pytest.mark.asyncio
@pytest.mark.parametrize("positions", [(0, 0), (-1, 0)], ids=["twice the same", "negative"])
async def test_the_database_rejects_invalid_positions(db: AsyncSession, positions: tuple[int, int]) -> None:
    event_id: Final = await _add_event(db)
    speakers: Final = await _add_speakers(db, event_id, 2)
    talk_id: Final = await add_identity(db, TALK, event_id=event_id)
    await _insert_approved_revision(db, talk_id, TalkFormat.TALK)

    with pytest.raises(IntegrityError, match="position"):
        _ = await db.execute(
            sa.insert(TALK.child_tables["speaker"]).values([
                {
                    "talk_id": talk_id,
                    "revision": 1,
                    "event_contributor_id": speaker_id,
                    "format": TalkFormat.TALK,
                    "role": TalkSpeakerRole.PRESENTER,
                    "position": position,
                }
                for speaker_id, position in zip(speakers, positions, strict=True)
            ]),
        )


@pytest.mark.asyncio
async def test_reading_a_talk_without_a_presenter_fails(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    talk_id: Final = await add_identity(db, TALK, event_id=event_id)
    await _insert_approved_revision(db, talk_id, TalkFormat.TALK)
    _ = await db.execute(
        TALK
        .child_tables["translation"]
        .insert()
        .values(talk_id=talk_id, revision=1, language_tag="de", title="Titel", description="Beschreibung"),
    )

    with pytest.raises(ValidationError, match="presenters"):
        _ = await fetch_approved_talks(db, event_id)
