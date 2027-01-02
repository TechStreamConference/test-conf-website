"""Tests which part of the schedule the public sees, with a real PostgreSQL database."""

from collections.abc import Sequence
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from typing import Final
from typing import NamedTuple
from typing import final

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.responses import PanelV1
from backend.models.responses import PauseBlockV1
from backend.models.responses import ScheduledTalkV1
from backend.models.responses import ScheduleResponseV1
from backend.models.responses import TalkV1
from backend.models.tables import TAG
from backend.models.tables import TALK
from backend.models.tables import TALK_RECORDING
from backend.models.tables import ContributorKind
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkTranslationFields
from backend.recordings import set_recording
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import add_revision
from backend.schedules import PauseBlock
from backend.schedules import ScheduleEntry
from backend.schedules import TalkEntry
from backend.schedules import add_schedule_revision
from backend.talks import Panel
from backend.talks import Talk
from backend.talks import TalkContent
from backend.talks import add_talk
from backend.talks import add_talk_revision
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

from .content import add_duration
from .content import add_event
from .content import add_tag
from .content import event_fields
from .people import add_contributor
from .people import add_user
from .people import ban_from_participation
from .people import change_contributor_state
from .people import end_participation_ban
from .people import release_contributor

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_YEAR = 2098
_START = datetime(_YEAR, 5, 1, 8, 0, tzinfo=UTC)
_PAST = datetime.now(UTC) - timedelta(hours=1)
_FUTURE = datetime.now(UTC) + timedelta(days=1)

_PENDING = RevisionState.PENDING
_APPROVED = RevisionState.APPROVED
_REMOVED = RevisionState.REMOVED


@final
class _Speaker(NamedTuple):
    user_id: int
    contributor_id: int


async def _add_event(db: AsyncSession, **dates: datetime | None) -> int:
    fields: Final = event_fields(date(_YEAR, 5, 1))
    return await add_event(db, fields.model_copy(update={"schedule_visible_from": _PAST, **dates}))


async def _add_speaker(
    db: AsyncSession,
    event_id: int,
    name: str = "Name",
    *,
    visible_from: datetime | None = _PAST,
    state: RevisionState = _APPROVED,
) -> _Speaker:
    """Adds a speaker who is public, unless `visible_from` or `state` says otherwise."""
    user_id: Final = await add_user(db)
    contributor_id: Final = await add_contributor(
        db,
        user_id,
        event_id,
        ContributorKind.SPEAKER,
        name=name,
        state=state,
    )
    if visible_from is not None:
        await release_contributor(db, contributor_id, visible_from)
    return _Speaker(user_id, contributor_id)


def _texts(title: str, languages: Sequence[str] = ("de", "en")) -> dict[str, TalkTranslationFields]:
    return {
        language: TalkTranslationFields(title=f"{title} ({language})", description=f"Description ({language})")
        for language in languages
    }


async def _talk(
    db: AsyncSession,
    presenters: Sequence[_Speaker],
    title: str = "Title",
    *,
    minutes: int = 7,
) -> Talk:
    return Talk(
        translations=_texts(title),
        notes="Secret notes",
        tag_ids=frozenset({await add_tag(db, {"de": "Etikett", "en": "Tag"})}),
        duration_ids=frozenset({await add_duration(db, minutes)}),
        presenters=[presenter.contributor_id for presenter in presenters],
    )


async def _panel(db: AsyncSession, moderators: Sequence[_Speaker], panelists: Sequence[_Speaker]) -> Panel:
    return Panel(
        translations=_texts("Panel"),
        notes="Secret notes",
        tag_ids=frozenset({await add_tag(db, {"de": "Etikett", "en": "Tag"})}),
        duration_ids=frozenset({await add_duration(db, 7)}),
        moderators=[moderator.contributor_id for moderator in moderators],
        panelists=[panelist.contributor_id for panelist in panelists],
    )


async def _publish(db: AsyncSession, event_id: int, entries: Sequence[ScheduleEntry]) -> None:
    _ = await add_schedule_revision(
        db,
        event_id,
        entries,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.PUBLISHED,
        created_by=None,
    )


def _entry(talk_id: int, start: int = 0, kind: ScheduleEntryKind = ScheduleEntryKind.TALK) -> TalkEntry:
    return TalkEntry.model_validate({
        "kind": kind,
        "talk_id": talk_id,
        "track": 1,
        "starts_at": _START + timedelta(minutes=start),
        "minutes": 30,
    })


async def _add_scheduled(
    db: AsyncSession,
    event_id: int,
    content: TalkContent,
    state: RevisionState = _APPROVED,
) -> int:
    """Adds a talk or a panel that is the only entry of the published schedule."""
    talk_id: Final = await add_talk(db, event_id, content, state=state, created_by=None)
    await _publish(db, event_id, [_entry(talk_id)])
    return talk_id


async def _fetch(api: httpx.AsyncClient, language: str = "de") -> list[ScheduledTalkV1 | PauseBlockV1]:
    response: Final = await api.get(f"event/{_YEAR}/1/schedule", params={"language": language})
    return ScheduleResponseV1.model_validate(response.raise_for_status().json()).entries


async def _assert_visible(api: httpx.AsyncClient, talk_id: int, *, visible: bool) -> None:
    """Checks the schedule of the event and the route of the single talk."""
    entries: Final = await _fetch(api)
    response: Final = await api.get(f"talks/{talk_id}", params={"language": "de"})
    if visible:
        assert [ScheduledTalkV1.model_validate(response.raise_for_status().json())] == entries
        assert response.headers["Content-Language"] == "de"
    else:
        assert entries == []
        assert response.status_code == 404


async def _remove(db: AsyncSession, entity: VersionedEntity, identity: int) -> None:
    _ = await add_revision(
        db,
        entity,
        identity,
        state=_REMOVED,
        action=RevisionAction.REMOVED,
        created_by=None,
    )


def _people(entry: ScheduledTalkV1 | PauseBlockV1) -> list[list[str]]:
    match entry:
        case ScheduledTalkV1(talk=TalkV1() as talk):
            return [[speaker.name for speaker in talk.presenters]]
        case ScheduledTalkV1(talk=PanelV1() as panel):
            return [[speaker.name for speaker in people] for people in (panel.moderators, panel.panelists)]
        case _:
            return []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("visible_from", "visible"),
    [
        pytest.param(None, False, id="no date"),
        pytest.param(_FUTURE, False, id="future date"),
        pytest.param(_PAST, True, id="past date"),
    ],
)
async def test_the_schedule_is_public_from_the_date_of_the_event(
    db: AsyncSession,
    api: httpx.AsyncClient,
    visible_from: datetime | None,
    visible: bool,
) -> None:
    event_id: Final = await _add_event(db, schedule_visible_from=visible_from)
    talk_id: Final = await _add_scheduled(db, event_id, await _talk(db, [await _add_speaker(db, event_id)]))

    await _assert_visible(api, talk_id, visible=visible)


@pytest.mark.asyncio
@pytest.mark.parametrize(("visible_from", "number"), [(None, 0), (_FUTURE, 0), (_PAST, 1)])
async def test_pause_blocks_are_public_together_with_the_schedule(
    db: AsyncSession,
    api: httpx.AsyncClient,
    visible_from: datetime | None,
    number: int,
) -> None:
    event_id: Final = await _add_event(db, schedule_visible_from=visible_from)
    pause: Final = PauseBlock(track=1, starts_at=_START, minutes=60, titles={"de": "Mittagspause", "en": "Lunch"})
    await _publish(db, event_id, [pause])

    assert len(await _fetch(api)) == number


@pytest.mark.asyncio
async def test_the_schedule_of_an_unpublished_event_is_not_found(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db, publish_date=_FUTURE)
    talk_id: Final = await _add_scheduled(db, event_id, await _talk(db, [await _add_speaker(db, event_id)]))

    assert (await api.get(f"event/{_YEAR}/1/schedule")).status_code == 404
    assert (await api.get(f"talks/{talk_id}")).status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("is_panel", [False, True], ids=["talk", "panel"])
@pytest.mark.parametrize(
    ("states", "visible"),
    [
        pytest.param([_PENDING], False, id="waiting"),
        pytest.param([_PENDING, RevisionState.REJECTED], False, id="rejected"),
        pytest.param([_APPROVED], True, id="approved"),
        pytest.param([_APPROVED, _PENDING], True, id="approved with a waiting change"),
        pytest.param([_APPROVED, _REMOVED], False, id="removed"),
    ],
)
async def test_talks_and_panels_have_to_be_approved(
    db: AsyncSession,
    api: httpx.AsyncClient,
    is_panel: bool,
    states: list[RevisionState],
    visible: bool,
) -> None:
    event_id: Final = await _add_event(db)
    speakers: Final = [await _add_speaker(db, event_id)]
    content: Final[TalkContent] = await (_panel(db, speakers, []) if is_panel else _talk(db, speakers))
    talk_id: Final = await _add_scheduled(db, event_id, content, states[0])
    for state in states[1:]:
        _ = await add_revision(db, TALK, talk_id, state=state, action=RevisionAction.EDITED, created_by=None)

    await _assert_visible(api, talk_id, visible=visible)


@pytest.mark.asyncio
async def test_a_change_of_a_talk_is_hidden_until_it_is_approved(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db)
    old: Final = await _talk(db, [await _add_speaker(db, event_id)], "Old")
    new: Final = old.model_copy(update={"translations": _texts("New")})
    talk_id: Final = await _add_scheduled(db, event_id, old)

    for state, expected in [(_PENDING, "Old (de)"), (_APPROVED, "New (de)")]:
        _ = await add_talk_revision(
            db,
            talk_id,
            new,
            state=state,
            action=RevisionAction.EDITED,
            created_by=None,
        )
        # The schedule is not published again.
        entry = (await _fetch(api))[0]
        assert isinstance(entry, ScheduledTalkV1)
        assert entry.talk.title == expected


@pytest.mark.asyncio
async def test_talks_outside_of_the_published_schedule_are_hidden(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db)
    talk_id: Final = await add_talk(
        db,
        event_id,
        await _talk(db, [await _add_speaker(db, event_id)]),
        state=_APPROVED,
        created_by=None,
    )
    await _assert_visible(api, talk_id, visible=False)

    for entries, state, visible in [
        ([_entry(talk_id)], RevisionState.DRAFT, False),
        ([_entry(talk_id)], RevisionState.PUBLISHED, True),
        # A draft doesn't change the published version.
        ([], RevisionState.DRAFT, True),
        ([], RevisionState.PUBLISHED, False),
    ]:
        _ = await add_schedule_revision(
            db,
            event_id,
            entries,
            state=state,
            action=RevisionAction.EDITED,
            created_by=None,
        )
        await _assert_visible(api, talk_id, visible=visible)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("visible_from", "state"),
    [
        pytest.param(None, _APPROVED, id="no date"),
        pytest.param(_FUTURE, _APPROVED, id="future date"),
        pytest.param(_PAST, _PENDING, id="profile waits for approval"),
        pytest.param(_PAST, RevisionState.DRAFT, id="profile is a draft"),
    ],
)
async def test_a_talk_waits_for_all_of_its_presenters_but_a_panel_does_not(
    db: AsyncSession,
    api: httpx.AsyncClient,
    visible_from: datetime | None,
    state: RevisionState,
) -> None:
    event_id: Final = await _add_event(db)
    public: Final = await _add_speaker(db, event_id, "Public")
    hidden: Final = await _add_speaker(db, event_id, "Hidden", visible_from=visible_from, state=state)

    talk_id: Final = await _add_scheduled(db, event_id, await _talk(db, [public, hidden], minutes=8))
    await _assert_visible(api, talk_id, visible=False)

    panel_id: Final = await _add_scheduled(db, event_id, await _panel(db, [hidden], [public]))
    await _assert_visible(api, panel_id, visible=True)
    assert _people((await _fetch(api))[0]) == [[], ["Public"]]


@pytest.mark.asyncio
async def test_a_talk_appears_when_its_last_presenter_becomes_public(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db)
    first: Final = await _add_speaker(db, event_id, "First")
    second: Final = await _add_speaker(db, event_id, "Second", visible_from=_FUTURE)
    talk_id: Final = await _add_scheduled(db, event_id, await _talk(db, [second, first]))
    await _assert_visible(api, talk_id, visible=False)

    await release_contributor(db, second.contributor_id, _PAST)

    await _assert_visible(api, talk_id, visible=True)
    assert _people((await _fetch(api))[0]) == [["Second", "First"]]


@pytest.mark.asyncio
@pytest.mark.parametrize("is_panel", [False, True], ids=["talk", "panel"])
@pytest.mark.parametrize("was_public", [False, True], ids=["was not public yet", "was public"])
async def test_talks_stay_without_the_names_of_removed_and_banned_people(
    db: AsyncSession,
    api: httpx.AsyncClient,
    is_panel: bool,
    was_public: bool,
) -> None:
    event_id: Final = await _add_event(db)
    removed, banned, public = [
        await _add_speaker(db, event_id, name, visible_from=visible_from)
        for name, visible_from in [
            ("Removed", _PAST if was_public else None),
            ("Banned", _PAST if was_public else None),
            ("Public", _PAST),
        ]
    ]
    content: Final[TalkContent] = await (
        _panel(db, [removed], [banned, public]) if is_panel else _talk(db, [removed, banned, public])
    )
    talk_id: Final = await _add_scheduled(db, event_id, content)

    await change_contributor_state(db, removed.contributor_id, _REMOVED)
    await ban_from_participation(db, banned.user_id)

    await _assert_visible(api, talk_id, visible=True)
    assert _people((await _fetch(api))[0]) == ([[], ["Public"]] if is_panel else [["Public"]])

    # Even without any names, the talk stays.
    await change_contributor_state(db, public.contributor_id, _REMOVED)
    await _assert_visible(api, talk_id, visible=True)
    assert _people((await _fetch(api))[0]) == ([[], []] if is_panel else [[]])


@pytest.mark.asyncio
async def test_people_removed_from_one_event_stay_visible_in_their_talks_at_other_events(
    db: AsyncSession,
    api: httpx.AsyncClient,
) -> None:
    event_id: Final = await _add_event(db)
    other_event_id: Final = await add_event(
        db,
        event_fields(date(_YEAR - 1, 5, 1)).model_copy(update={"schedule_visible_from": _PAST}),
    )
    speaker: Final = await _add_speaker(db, event_id)
    other_contributor_id: Final = await add_contributor(
        db,
        speaker.user_id,
        other_event_id,
        ContributorKind.SPEAKER,
        name="Name",
    )
    await release_contributor(db, other_contributor_id, _PAST)
    talk_id: Final = await _add_scheduled(db, event_id, await _talk(db, [speaker]))
    other_talk_id: Final = await _add_scheduled(
        db,
        other_event_id,
        (await _talk(db, [speaker], minutes=8)).model_copy(update={"presenters": [other_contributor_id]}),
    )

    await change_contributor_state(db, speaker.contributor_id, _REMOVED)

    for shown_talk_id, names in [(talk_id, []), (other_talk_id, ["Name"])]:
        response = await api.get(f"talks/{shown_talk_id}", params={"language": "de"})
        assert _people(ScheduledTalkV1.model_validate(response.raise_for_status().json())) == [names]


@pytest.mark.asyncio
async def test_a_talk_waits_again_for_presenters_who_come_back(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db)
    removed: Final = await _add_speaker(db, event_id, "Removed", visible_from=None)
    banned: Final = await _add_speaker(db, event_id, "Banned", visible_from=None)
    talk_id: Final = await _add_scheduled(db, event_id, await _talk(db, [removed, banned]))
    await change_contributor_state(db, removed.contributor_id, _REMOVED)
    await ban_from_participation(db, banned.user_id)
    await _assert_visible(api, talk_id, visible=True)

    # An application that waits for approval doesn't bring the person back yet.
    await change_contributor_state(db, removed.contributor_id, _PENDING)
    await _assert_visible(api, talk_id, visible=True)

    await change_contributor_state(db, removed.contributor_id, _APPROVED)
    await _assert_visible(api, talk_id, visible=False)

    await release_contributor(db, removed.contributor_id, _PAST)
    await _assert_visible(api, talk_id, visible=True)
    assert _people((await _fetch(api))[0]) == [["Removed"]]

    await end_participation_ban(db, banned.user_id)
    await _assert_visible(api, talk_id, visible=False)


@pytest.mark.asyncio
async def test_the_schedule_contains_everything_that_visitors_need(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db, frontpage_spotlight_date=_PAST)
    speaker: Final = await _add_speaker(db, event_id)
    talk: Final = (await _talk(db, [speaker])).model_copy(
        update={
            "translations": _texts("Title", ("de", "en", "es")),
            "tag_ids": frozenset({
                await add_tag(db, {"de": "Affe", "en": "Monkey"}),
                await add_tag(db, {"de": "Zebra", "en": "Zebra", "es": "Cebra"}),
            }),
        },
    )
    talk_id: Final = await add_talk(db, event_id, talk, state=_APPROVED, created_by=None)
    video_id: Final = await add_talk(
        db,
        event_id,
        talk.model_copy(update={"translations": _texts("Video")}),
        state=_APPROVED,
        created_by=None,
    )
    pause: Final = PauseBlock(track=1, starts_at=_START, minutes=60, titles={"de": "Pause", "en": "Break"})
    await _publish(db, event_id, [_entry(video_id, 90, ScheduleEntryKind.EXTRA_VIDEO), _entry(talk_id, 60), pause])
    url: Final = "https://example.com/recording"
    _ = await set_recording(db, talk_id, url, action=RevisionAction.CREATED, created_by=None)

    response: Final = await api.get("event/schedule", params={"language": "es"})
    first, second, third = ScheduleResponseV1.model_validate(response.raise_for_status().json()).entries

    assert isinstance(first, PauseBlockV1)
    assert (first.title, first.language_tag, first.starts_at, first.minutes) == ("Break", "en", _START, 60)
    assert isinstance(second, ScheduledTalkV1)
    assert isinstance(second.talk, TalkV1)
    assert (second.kind, second.track, second.minutes) == (ScheduleEntryKind.TALK, 1, 30)
    assert second.starts_at == _START + timedelta(hours=1)
    assert (second.talk.title, second.talk.description) == ("Title (es)", "Description (es)")
    assert second.talk.language_details.language_tag == "es"
    assert [(tag.text, tag.language_tag) for tag in second.talk.tags] == [("Cebra", "es"), ("Monkey", "en")]
    assert (second.talk.tags[0].light_color, second.talk.tags[0].dark_color) == ("#000000", "#ffffff")
    assert second.talk.recording_url == url
    assert [presenter.id for presenter in second.talk.presenters] == [speaker.contributor_id]
    assert second.talk.presenters[0].photo.variants
    assert isinstance(third, ScheduledTalkV1)
    assert third.kind is ScheduleEntryKind.EXTRA_VIDEO
    assert third.talk.recording_url is None
    assert third.talk.language_details.is_language_fallback is True


@pytest.mark.asyncio
@pytest.mark.parametrize("is_panel", [False, True], ids=["talk", "panel"])
async def test_notes_for_the_organizers_are_never_returned(
    db: AsyncSession,
    api: httpx.AsyncClient,
    is_panel: bool,
) -> None:
    event_id: Final = await _add_event(db)
    speakers: Final = [await _add_speaker(db, event_id)]
    content: Final[TalkContent] = await (_panel(db, speakers, []) if is_panel else _talk(db, speakers))
    talk_id: Final = await _add_scheduled(db, event_id, content)

    for path in (f"event/{_YEAR}/1/schedule", f"talks/{talk_id}"):
        text = (await api.get(path)).raise_for_status().text
        assert "Description" in text
        assert "notes" not in text.lower()


@pytest.mark.asyncio
async def test_a_recording_can_be_replaced_and_removed(db: AsyncSession, api: httpx.AsyncClient) -> None:
    event_id: Final = await _add_event(db)
    talk: Final = await _talk(db, [await _add_speaker(db, event_id)])
    talk_id: Final = await _add_scheduled(db, event_id, talk)
    _ = await set_recording(db, talk_id, "https://example.com/", action=RevisionAction.CREATED, created_by=None)
    _ = await set_recording(db, talk_id, "https://example.com/new", action=RevisionAction.EDITED, created_by=None)
    before: Final = (await _fetch(api))[0]

    await _remove(db, TALK_RECORDING, talk_id)

    after: Final = (await _fetch(api))[0]
    assert isinstance(before, ScheduledTalkV1)
    assert isinstance(after, ScheduledTalkV1)
    assert (before.talk.recording_url, after.talk.recording_url) == ("https://example.com/new", None)


@pytest.mark.asyncio
async def test_talks_keep_removed_tags_with_their_last_text_and_colors(
    db: AsyncSession,
    api: httpx.AsyncClient,
) -> None:
    event_id: Final = await _add_event(db)
    talk: Final = await _talk(db, [await _add_speaker(db, event_id)])
    _ = await _add_scheduled(db, event_id, talk)
    tag_id: Final = next(iter(talk.tag_ids))
    _ = await add_revision(
        db,
        TAG,
        tag_id,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.EDITED,
        created_by=None,
        content=RevisionContent(
            fields=TagFields(light_color="#111111", dark_color="#eeeeee"),
            children={
                "translation": [
                    ChildRow(key={"language_tag": language}, fields=TagTranslationFields(text=text))
                    for language, text in [("de", "Neu"), ("en", "New")]
                ],
            },
        ),
    )
    before: Final = (await _fetch(api))[0]

    await _remove(db, TAG, tag_id)

    after: Final = (await _fetch(api))[0]
    assert after == before
    assert isinstance(after, ScheduledTalkV1)
    assert [(tag.id, tag.text, tag.light_color, tag.dark_color) for tag in after.talk.tags] == [
        (tag_id, "Neu", "#111111", "#eeeeee"),
    ]


@pytest.mark.asyncio
async def test_recordings_have_to_be_web_addresses(db: AsyncSession) -> None:
    with pytest.raises(ValidationError):
        _ = await set_recording(db, 1, "javascript:alert(1)", action=RevisionAction.CREATED, created_by=None)


@pytest.mark.asyncio
async def test_adding_recordings_keeps_a_change_that_waits_for_approval(db: AsyncSession) -> None:
    event_id: Final = await _add_event(db)
    talk: Final = await _talk(db, [await _add_speaker(db, event_id)])
    talk_id: Final = await add_talk(db, event_id, talk, state=_PENDING, created_by=None)

    _ = await set_recording(db, talk_id, "https://example.com/", action=RevisionAction.CREATED, created_by=None)

    assert await TALK.latest_revision(db, talk_id) == 1


@pytest.mark.asyncio
async def test_an_id_that_the_database_cannot_store_is_rejected(api: httpx.AsyncClient) -> None:
    assert (await api.get(f"talks/{2**31 - 1}")).status_code == 404
    assert (await api.get(f"talks/{2**31}")).status_code == 422
