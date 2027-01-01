"""Tests reading and writing schedules against a real PostgreSQL database."""

from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models import tables
from backend.models.tables import SCHEDULE
from backend.models.tables import TALK
from backend.models.tables import ScheduleEntryKind
from backend.revisions import MissingChildRowsError
from backend.revisions import MissingValuesError
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.schedules import InvalidTalksError
from backend.schedules import OverlappingEntriesError
from backend.schedules import PauseBlock
from backend.schedules import RepeatedTalksError
from backend.schedules import ScheduleEntry
from backend.schedules import TalkEntry
from backend.schedules import add_schedule_revision
from backend.schedules import fetch_published_schedule
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_event
from .content import event_fields

pytestmark: Final = pytest.mark.integration

_START = datetime(2098, 5, 1, 8, 0, tzinfo=UTC)
_DRAFT = RevisionState.DRAFT
_PUBLISHED = RevisionState.PUBLISHED


async def _add_event(db: AsyncSession) -> int:
    return await add_event(db, event_fields(date(2098, 5, 1)))


def _talk(talk_id: int, start: int, minutes: int = 30, *, track: int = 1, is_extra_video: bool = False) -> TalkEntry:
    """An entry that starts `start` minutes after the beginning of the event."""
    return TalkEntry(
        kind=ScheduleEntryKind.EXTRA_VIDEO if is_extra_video else ScheduleEntryKind.TALK,
        talk_id=talk_id,
        track=track,
        starts_at=_START + timedelta(minutes=start),
        minutes=minutes,
    )


def _pause(start: int, minutes: int = 30, *, track: int = 1) -> PauseBlock:
    return PauseBlock(
        track=track,
        starts_at=_START + timedelta(minutes=start),
        minutes=minutes,
        titles={"de": "Mittagspause", "en": "Lunch Break", "es": "Pausa"},
    )


async def _save(
    db: AsyncSession,
    event_id: int,
    entries: list[ScheduleEntry],
    state: RevisionState = _PUBLISHED,
) -> bool:
    """Returns whether a revision was added."""
    written: Final = await add_schedule_revision(
        db,
        event_id,
        entries,
        state=state,
        action=RevisionAction.EDITED,
        created_by=None,
    )
    return written.added


@pytest.mark.asyncio
async def test_a_schedule_is_read_as_it_was_written_in_the_order_of_the_start(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    first, second, third = [await add_identity(db, TALK, event_id=event_id) for _ in range(3)]
    entries: Final[list[ScheduleEntry]] = [
        _talk(third, 0),
        _talk(first, 0, 90, track=2),
        _pause(30),
        _talk(second, 60, is_extra_video=True),
    ]

    assert await _save(db, event_id, entries[::-1])

    assert await fetch_published_schedule(db, event_id) == entries
    # The order in which the entries are given makes no difference.
    assert not await _save(db, event_id, entries)


@pytest.mark.asyncio
async def test_a_draft_is_not_public_and_keeps_the_published_version(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    old: Final[list[ScheduleEntry]] = [_pause(0)]
    new: Final[list[ScheduleEntry]] = [_pause(60)]

    for entries, state, expected in [
        (old, _DRAFT, []),
        (old, _PUBLISHED, old),
        (new, _DRAFT, old),
        ([], _DRAFT, old),
        (new, _PUBLISHED, new),
        (new, RevisionState.REMOVED, []),
    ]:
        assert await _save(db, event_id, entries, state)
        assert await fetch_published_schedule(db, event_id) == expected


@pytest.mark.asyncio
async def test_each_event_has_its_own_schedule(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    _ = await _save(db, event_id, [_pause(0)])

    assert await fetch_published_schedule(db, await _add_event(db)) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("start", "track", "overlaps"),
    [
        pytest.param(-30, 1, False, id="directly before"),
        pytest.param(-29, 1, True, id="ends one minute too late"),
        pytest.param(0, 1, True, id="same start"),
        pytest.param(15, 1, True, id="inside"),
        pytest.param(59, 1, True, id="starts one minute too early"),
        pytest.param(60, 1, False, id="directly after"),
        pytest.param(0, 2, False, id="same start on another track"),
    ],
)
@pytest.mark.parametrize("state", [_DRAFT, _PUBLISHED])
@pytest.mark.parametrize("kind", list(ScheduleEntryKind))
async def test_entries_on_the_same_track_never_overlap(
    db: AsyncSession,
    state: RevisionState,
    kind: ScheduleEntryKind,
    start: int,
    track: int,
    overlaps: bool,
) -> None:
    event_id: Final = await _add_event(db)
    first_id, second_id = [await add_identity(db, TALK, event_id=event_id) for _ in range(2)]
    other: Final = (
        _pause(start, track=track)
        if kind is ScheduleEntryKind.PAUSE
        else _talk(second_id, start, track=track, is_extra_video=kind is ScheduleEntryKind.EXTRA_VIDEO)
    )
    entries: Final[list[ScheduleEntry]] = [_talk(first_id, 0, 60), other]

    if overlaps:
        with pytest.raises(OverlappingEntriesError):
            _ = await _save(db, event_id, entries, state)
    else:
        assert await _save(db, event_id, entries, state)


@pytest.mark.asyncio
async def test_a_long_entry_overlaps_with_all_later_ones_on_its_track(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)

    with pytest.raises(OverlappingEntriesError) as exc_info:
        # The entry on the other track lies between the two that overlap.
        _ = await _save(db, event_id, [_pause(0, 120), _pause(30, track=2), _pause(90)])

    assert (exc_info.value.first, exc_info.value.second) == (_pause(0, 120), _pause(90))


@pytest.mark.asyncio
async def test_each_entry_is_compared_with_the_one_before_it(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)

    with pytest.raises(OverlappingEntriesError) as exc_info:
        _ = await _save(db, event_id, [_pause(0), _pause(30, 60), _pause(60)])

    assert (exc_info.value.first, exc_info.value.second) == (_pause(30, 60), _pause(60))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("first", "second", "fold", "overlaps"),
    [
        # At 2:00, the clocks go forward to 3:00.
        pytest.param(datetime(2026, 3, 29, 1, 30), datetime(2026, 3, 29, 3, 0), 0, True, id="spring"),
        # At 3:00, the clocks go back to 2:00, so 2:15 happens twice.
        pytest.param(datetime(2026, 10, 25, 2, 15), datetime(2026, 10, 25, 2, 15), 1, False, id="autumn"),
    ],
)
async def test_overlaps_are_found_when_the_clocks_change(
    db: AsyncSession,
    first: datetime,
    second: datetime,
    fold: int,
    overlaps: bool,
) -> None:
    berlin: Final = ZoneInfo("Europe/Berlin")
    entries: Final[list[ScheduleEntry]] = [
        PauseBlock(track=1, starts_at=start, minutes=60, titles={"de": "Pause", "en": "Break"})
        for start in (first.replace(tzinfo=berlin), second.replace(tzinfo=berlin, fold=fold))
    ]
    event_id: Final = await _add_event(db)

    if overlaps:
        with pytest.raises(OverlappingEntriesError):
            _ = await _save(db, event_id, entries)
    else:
        assert await _save(db, event_id, entries)


@pytest.mark.asyncio
async def test_a_schedule_only_contains_talks_of_its_event(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    talk_id: Final = await add_identity(db, TALK, event_id=event_id)
    other_id: Final = await add_identity(db, TALK, event_id=await _add_event(db))

    with pytest.raises(InvalidTalksError) as exc_info:
        _ = await _save(db, event_id, [_talk(talk_id, 0), _talk(other_id, 60), _talk(-1, 120)])

    assert exc_info.value.talk_ids == {other_id, -1}


@pytest.mark.asyncio
async def test_a_talk_is_in_the_schedule_only_once(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    talk_id: Final = await add_identity(db, TALK, event_id=event_id)

    with pytest.raises(RepeatedTalksError) as exc_info:
        _ = await _save(db, event_id, [_talk(talk_id, 0), _talk(talk_id, 60, is_extra_video=True)])

    assert exc_info.value.talk_ids == {talk_id}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("titles", "error"),
    [
        pytest.param({}, MissingChildRowsError, id="no title"),
        pytest.param({"de": "Pause"}, MissingChildRowsError, id="no English title"),
        pytest.param({"en": "Break"}, MissingChildRowsError, id="no German title"),
        pytest.param({"de": "Pause", "en": " "}, MissingValuesError, id="blank title"),
    ],
)
async def test_a_schedule_without_all_titles_of_pauses_can_only_be_a_draft(
    db: AsyncSession,
    titles: dict[str, str],
    error: type[Exception],
) -> None:
    event_id: Final = await _add_event(db)
    entries: Final[list[ScheduleEntry]] = [
        _pause(0),
        PauseBlock(track=1, starts_at=_START + timedelta(hours=1), minutes=30, titles=titles),
    ]

    assert await _save(db, event_id, entries, _DRAFT)
    with pytest.raises(error):
        _ = await _save(db, event_id, entries)
    with pytest.raises(error):
        await _publish_draft(db, event_id)


async def _publish_draft(db: AsyncSession, event_id: int) -> None:
    """Publishes the latest version by copying its content."""
    _ = await add_revision(
        db,
        SCHEDULE,
        event_id,
        state=_PUBLISHED,
        action=RevisionAction.PUBLISHED,
        created_by=None,
    )


@pytest.mark.asyncio
async def test_a_schedule_from_before_a_new_display_language_can_be_read_but_not_published_again(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event_id: Final = await _add_event(db)
    entries: Final[list[ScheduleEntry]] = [
        PauseBlock(track=1, starts_at=_START, minutes=30, titles={"de": "Pause", "en": "Break"}),
    ]
    assert await _save(db, event_id, entries, _DRAFT)
    await _publish_draft(db, event_id)
    monkeypatch.setattr(tables, "SUPPORTED_DISPLAY_LANGUAGES", frozenset({"de", "en", "es"}))

    assert await fetch_published_schedule(db, event_id) == entries

    assert await _save(db, event_id, entries, _DRAFT)
    with pytest.raises(MissingChildRowsError) as exc_info:
        await _publish_draft(db, event_id)
    assert exc_info.value.missing_keys == {(1, "es")}


@pytest.mark.parametrize(
    "update",
    [
        {"track": 0},
        {"track": 101},
        {"minutes": 0},
        {"minutes": 1441},
        {"minutes": 10**12},
        {"starts_at": _START.replace(tzinfo=None)},
    ],
)
def test_times_and_tracks_have_to_make_sense(update: dict[str, object]) -> None:
    values: Final = {"kind": "talk", "talk_id": 1, "track": 1, "starts_at": _START, "minutes": 30}
    _ = TalkEntry.model_validate(values)
    _ = TalkEntry.model_validate({**values, "track": 100, "minutes": 1440})

    with pytest.raises(ValidationError):
        _ = TalkEntry.model_validate({**values, **update})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "has_talk"),
    [(ScheduleEntryKind.PAUSE, True), (ScheduleEntryKind.TALK, False), (ScheduleEntryKind.EXTRA_VIDEO, False)],
)
async def test_the_database_rejects_entries_whose_talk_does_not_fit_the_kind(
    db: AsyncSession,
    kind: ScheduleEntryKind,
    has_talk: bool,
) -> None:
    event_id: Final = await _add_event(db)
    talk_id: Final = await add_identity(db, TALK, event_id=event_id)
    _ = await _save(db, event_id, [])

    with pytest.raises(IntegrityError, match="talk_fits_kind"):
        _ = await db.execute(
            sa.insert(SCHEDULE.child_tables["entry"]).values(
                event_id=event_id,
                revision=1,
                entry_number=1,
                kind=kind,
                talk_id=talk_id if has_talk else None,
                track=1,
                starts_at=_START,
                minutes=30,
            ),
        )
