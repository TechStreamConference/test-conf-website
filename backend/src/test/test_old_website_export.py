"""Tests the export of the old website's data with made-up backups."""

import json
from collections.abc import Mapping
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError
from typer import Typer
from typer.testing import CliRunner
from typer.testing import Result

from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import EventFields
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkTranslationFields
from backend.old_website.anonymizer import LINK_TYPE_NAMES
from backend.old_website.anonymizer import anonymize
from backend.old_website.backup import Backup
from backend.old_website.backup import InvalidBackupError
from backend.old_website.backup import read_backup
from backend.old_website.data import DRAWN_IMAGE
from backend.old_website.data import EVENT_FILES_DIRECTORY_NAME
from backend.old_website.data import IMAGES_DIRECTORY_NAME
from backend.old_website.data import OldContributor
from backend.old_website.data import OldEvent
from backend.old_website.data import OldEventTranslation
from backend.old_website.data import OldPanel
from backend.old_website.data import OldPerson
from backend.old_website.data import OldSocialLink
from backend.old_website.data import OldTag
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.old_website.export_cli import main
from backend.old_website.exporter import export_public_data
from backend.schedules import PauseBlock
from backend.schedules import TalkEntry
from backend.seed import social_link_types

from .old_website import COLUMNS
from .old_website import Tables
from .old_website import Value
from .old_website import write_archive
from .old_website import write_backup

_PAST = "2029-01-01 12:00:00"
_FUTURE = "2030-01-01 13:01:00"  # One minute after the backup, in German time.

type _Row = dict[str, Value]


def _event(key: int = 1, **values: Value) -> _Row:
    return {
        "id": key,
        "title": "Event",
        "subtitle": "",
        "start_date": "2029-07-01",
        "end_date": "2029-07-02",
        "description_headline": "",
        "description": "",
        "publish_date": _PAST,
        "schedule_visible_from": _PAST,
        **values,
    }


def _profile(key: int, user_id: int, **values: Value) -> _Row:
    return {
        "id": key,
        "user_id": user_id,
        "event_id": 1,
        "name": f"Secret Person {user_id}",
        "short_bio": "Secret short bio",
        "bio": f"Secret bio {key}",
        "photo": f"secret{user_id}.png",
        "is_approved": 1,
        "visible_from": _PAST,
        "requested_changes": "Secret request",
        **values,
    }


def _supporter(key: int, **values: Value) -> _Row:
    return {
        "id": key,
        "event_id": 1,
        "url": "https://example.com/",
        "logo": "logo.png",
        "name": f"Supporter {key}",
        "alt_text": "Logo",
        "visible_from": _PAST,
        **values,
    }


def _talk(key: int, user_id: int, **values: Value) -> _Row:
    """A talk in the time slot with the same key."""
    return {
        "id": key,
        "event_id": 1,
        "user_id": user_id,
        "title": f"Secret title {key}",
        "description": "Secret description",
        "notes": "Secret note",
        "is_approved": 1,
        "time_slot_id": key,
        "time_slot_accepted": 1,
        **values,
    }


def _time_slot(key: int, start_time: str, duration: int, *, is_special: int = 0) -> _Row:
    return {"id": key, "event_id": 1, "start_time": start_time, "duration": duration, "is_special": is_special}


def _link(
    key: int,
    user_id: int,
    url: str,
    *,
    link_type: int = 1,
    approved: int = 1,
    updated_at: str = _PAST,
) -> _Row:
    return {
        "id": key,
        "user_id": user_id,
        "social_media_type_id": link_type,
        "url": url,
        "approved": approved,
        "updated_at": updated_at,
    }


def _tables() -> dict[str, list[_Row]]:
    """An event with three speakers, a team member, a talk, and a panel after a break of 45 minutes."""
    return {
        "Account": [{"user_id": 1, "email": "secret@example.com"}],
        "Event": [_event()],
        "Speaker": [_profile(1, 1), _profile(2, 2), _profile(3, 3)],
        "TeamMember": [_profile(1, 4)],
        "Sponsor": [_supporter(1, logo_alternative="dark.png")],
        "MediaPartner": [_supporter(2)],
        "SocialMediaType": [{"id": 1, "name": "Web"}, {"id": 2, "name": "GitHub"}],
        "SocialMediaLink": [_link(1, 1, "https://secret.example.com/")],
        "Tag": [{"id": 1, "text": "Tag", "color_index": 1}, {"id": 2, "text": "Last color", "color_index": 24}],
        "TalkDurationChoice": [{"duration": 60}, {"duration": 45}],
        "PossibleTalkDuration": [{"id": 1, "talk_id": 1, "duration": 60}, {"id": 2, "talk_id": 1, "duration": 30}],
        "Talk": [_talk(1, 1, youtube_url="https://secret.example.com/recording"), _talk(2, 1)],
        "Guest": [{"talk_id": 2, "user_id": 2}, {"talk_id": 2, "user_id": 3}],
        "TalkHasTag": [
            {"id": 1, "talk_id": 1, "tag_id": 2},
            {"id": 2, "talk_id": 1, "tag_id": 1},
            {"id": 3, "talk_id": 1, "tag_id": 2},
            {"id": 4, "talk_id": 2, "tag_id": 1},
        ],
        "TimeSlot": [_time_slot(1, "2029-07-01 12:00:00", 60), _time_slot(2, "2029-07-01 13:45:00", 45)],
    }


_IMAGES: Mapping[str, bytes] = {
    name: name.encode() for name in ("secret1.png", "secret2.png", "secret3.png", "secret4.png", "logo.png", "dark.png")
}


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "backup.tar.zst"


def _read(path: Path, tables: Tables) -> Backup:
    write_backup(path, tables, _IMAGES)
    return read_backup(path)


def _export(path: Path, tables: Tables) -> OldWebsiteData:
    return export_public_data(_read(path, tables))


def _export_event(path: Path, tables: Tables) -> OldEvent:
    (event,) = _export(path, tables).events
    return event


def test_backup_contains_rows_images_and_time(path: Path) -> None:
    text: Final = 'It\'s a \\ "test",\nwith (1,NULL);\nINSERT INTO `Tag` VALUES (1);'

    backup: Final = _read(path, {"Tag": [{"id": 1, "text": text, "color_index": 3}, {"id": 2, "text": ""}]})

    assert backup.created_at == datetime(2030, 1, 1, 12, tzinfo=UTC)
    assert backup.images == _IMAGES
    assert backup.tables == {
        **{table: [] for table in COLUMNS},
        "Tag": [
            {"id": "1", "text": text, "color_index": "3", "deleted_at": None},
            {"id": "2", "text": "", "color_index": None, "deleted_at": None},
        ],
    }


_TABLE = "CREATE TABLE `Tag` (\n  `id` int,\n  `text` text\n) ENGINE=InnoDB;\n"


@pytest.mark.parametrize(
    ("statement", "message"),
    [
        ("INSERT INTO `Tag` VALUES (1);", "don't fit its columns"),
        ("INSERT INTO `Unknown` VALUES (1);", "don't fit its columns"),
        ("INSERT INTO `Tag` VALUES (1,'a'", "Expected one of"),
        ("INSERT INTO `Tag` (`id`, `text`) VALUES (1,'a');", "statement at position .* is unknown"),
        ("INSERT INTO `Tag` VALUES (1,_binary 'a');", "Expected a value"),
    ],
)
def test_unknown_dump_is_rejected(path: Path, statement: str, message: str) -> None:
    write_archive(
        path,
        {
            "db_test_conf.sql": f"{_TABLE}{statement}".encode(),
            "uploads.tar": bytes(10240),  # An empty archive.
            "manifest.txt": b"timestamp_utc: 20300101T120000Z",
        },
    )

    with pytest.raises(InvalidBackupError, match=message):
        _ = read_backup(path)


def test_large_tables_with_several_statements_are_read_completely(path: Path) -> None:
    statements: Final = "INSERT INTO `Tag` VALUES (1,'a'),(2,'b');\nINSERT INTO `Tag` VALUES (3,'c');"
    write_archive(
        path,
        {
            "db_test_conf.sql": f"{_TABLE}{statements}".encode(),
            "uploads.tar": bytes(10240),
            "manifest.txt": b"timestamp_utc: 20300101T120000Z",
        },
    )

    assert [row["id"] for row in read_backup(path).tables["Tag"]] == ["1", "2", "3"]


def test_backup_without_a_needed_table_is_rejected(path: Path) -> None:
    backup: Final = _read(path, _tables())
    tables: Final = {table: rows for table, rows in backup.tables.items() if table != "Guest"}

    with pytest.raises(InvalidBackupError, match="lacks the table Guest"):
        _ = export_public_data(backup._replace(tables=tables))


def test_incomplete_backup_is_rejected(path: Path) -> None:
    write_archive(path, {"manifest.txt": b""})

    with pytest.raises(InvalidBackupError, match=r"db_test_conf\.sql.*uploads\.tar"):
        _ = read_backup(path)


def test_backup_with_files_of_the_same_name_is_rejected(path: Path) -> None:
    write_backup(path, _tables(), {"photo.png": b"public", "private/photo.png": b"private"})

    with pytest.raises(InvalidBackupError, match=r"photo\.png"):
        _ = read_backup(path)


def test_backup_without_time_is_rejected(path: Path) -> None:
    write_archive(path, {"manifest.txt": b"", "db_test_conf.sql": b"", "uploads.tar": bytes(10240)})

    with pytest.raises(InvalidBackupError, match="time of the backup"):
        _ = read_backup(path)


def test_export_converts_all_data(path: Path) -> None:
    data: Final = _export(path, _tables())
    (event,) = data.events
    talk, panel = event.talks

    assert [person.key for person in data.people] == [1, 2, 3, 4]
    assert [(tag.fields.light_color, tag.fields.dark_color) for tag in data.tags] == [
        ("#39a68d", "#66cdaa"),
        ("#0d045d", "#2210a2"),
    ]
    # Includes the duration that is only possible for a talk.
    assert data.talk_durations == [30, 45, 60]
    assert [speaker.name for speaker in event.speakers] == [f"Secret Person {key}" for key in (1, 2, 3)]
    assert [team_member.photo for team_member in event.team_members] == ["secret4.png"]
    assert [(sponsor.logo, sponsor.dark_logo) for sponsor in event.sponsors] == [("logo.png", "dark.png")]
    assert [media_partner.name for media_partner in event.media_partners] == ["Supporter 2"]
    assert isinstance(talk, OldTalk)
    assert (talk.presenters, talk.tags, talk.possible_durations) == ([1], [1, 2], [30, 60])
    assert talk.recording_url == "https://secret.example.com/recording"
    assert isinstance(panel, OldPanel)
    assert (panel.moderators, panel.panelists, panel.recording_url) == ([1], [2, 3], None)


def test_only_named_talks_with_guests_are_no_panels(path: Path) -> None:
    (event,) = export_public_data(_read(path, _tables()), joint_talk_ids={2}).events

    assert isinstance(event.talks[1], OldTalk)
    assert event.talks[1].presenters == [1, 2, 3]


def test_german_times_become_utc(path: Path) -> None:
    event: Final = _export_event(path, _tables())

    # Summer time and standard time.
    assert event.schedule[0].starts_at == datetime(2029, 7, 1, 10, tzinfo=UTC)
    assert event.fields.publish_date == datetime(2029, 1, 1, 11, tzinfo=UTC)


def test_long_gaps_between_live_talks_of_a_day_become_pause_blocks(path: Path) -> None:
    tables: Final = _tables()
    tables["Talk"] = [_talk(key, 1) for key in range(1, 7)]
    tables["Guest"] = []
    tables["TalkHasTag"] = [{"id": key, "talk_id": key, "tag_id": 1} for key in range(1, 7)]
    tables["TimeSlot"] = [
        _time_slot(1, "2029-07-01 12:00:00", 60),
        _time_slot(2, "2029-07-01 13:44:00", 16),  # After a gap of 44 minutes.
        _time_slot(3, "2029-07-01 14:45:00", 15),  # After a gap of 45 minutes.
        _time_slot(4, "2029-07-01 18:00:00", 60, is_special=1),
        _time_slot(5, "2029-07-02 12:00:00", 60),
        _time_slot(6, "2029-07-02 13:00:00", 60),
    ]

    schedule: Final = _export_event(path, tables).schedule

    assert [entry.talk_id for entry in schedule if isinstance(entry, TalkEntry)] == [1, 2, 3, 4, 5, 6]
    assert [entry.talk_id for entry in schedule if entry.kind is ScheduleEntryKind.EXTRA_VIDEO] == [4]
    assert [entry for entry in schedule if isinstance(entry, PauseBlock)] == [
        PauseBlock(
            track=1,
            starts_at=datetime(2029, 7, 1, 12, tzinfo=UTC),
            minutes=45,
            titles={"de": "Pause", "en": "Break"},
        ),
    ]


@pytest.mark.parametrize("publish_date", [None, _FUTURE])
def test_unpublished_events_are_not_exported(path: Path, publish_date: str | None) -> None:
    data: Final = _export(path, {**_tables(), "Event": [_event(publish_date=publish_date)]})

    assert data.events == []
    assert data.people == []


@pytest.mark.parametrize("schedule_visible_from", [None, _FUTURE])
def test_talks_are_only_exported_with_a_public_schedule(path: Path, schedule_visible_from: str | None) -> None:
    event: Final = _export_event(
        path,
        {**_tables(), "Event": [_event(schedule_visible_from=schedule_visible_from)]},
    )

    assert event.talks == []
    assert event.schedule == []


@pytest.mark.parametrize(
    "values",
    [
        {"is_approved": 0},
        {"requested_changes": "Change"},
        {"time_slot_accepted": 0},
        {"time_slot_id": None},
        {"deleted_at": _PAST},
    ],
)
def test_only_approved_talks_with_an_accepted_time_are_exported(path: Path, values: _Row) -> None:
    event: Final = _export_event(path, {**_tables(), "Talk": [_talk(1, 1), _talk(2, 1, **values)]})

    assert [talk.key for talk in event.talks] == [1]
    assert len(event.schedule) == 1


def test_talk_of_a_person_who_is_not_public_is_an_error(path: Path) -> None:
    with pytest.raises(ValidationError, match="are not speakers of the event"):
        _ = _export(path, {**_tables(), "Speaker": [_profile(1, 1), _profile(2, 2)]})


@pytest.mark.parametrize("table", ["Speaker", "TeamMember"])
def test_latest_public_profile_is_exported(path: Path, table: str) -> None:
    profiles: Final = [
        _profile(1, 1),
        _profile(2, 1),
        _profile(3, 1, is_approved=0),
        _profile(4, 1, visible_from=_FUTURE),
        _profile(5, 1, visible_from=None),
        _profile(6, 2, is_approved=0),
        _profile(7, 3, visible_from=_FUTURE),
    ]
    data: Final = _export(path, {"Event": [_event()], table: profiles})
    (event,) = data.events

    exported: Final = event.speakers + event.team_members
    assert [profile.translations["de"].bio for profile in exported] == ["Secret bio 2"]
    assert [person.key for person in data.people] == [1]


@pytest.mark.parametrize("table", ["Sponsor", "MediaPartner"])
def test_only_public_supporters_are_exported(path: Path, table: str) -> None:
    supporters: Final = [
        _supporter(1),
        _supporter(2, visible_from="2029-03-01 12:00:00"),
        _supporter(3, visible_from=_FUTURE),
        _supporter(4, visible_from=None),
    ]
    event: Final = _export_event(path, {"Event": [_event()], table: supporters})

    assert [(supporter.name, supporter.visible_from) for supporter in event.sponsors + event.media_partners] == [
        ("Supporter 1", datetime(2029, 1, 1, 11, tzinfo=UTC)),
        ("Supporter 2", datetime(2029, 3, 1, 11, tzinfo=UTC)),
    ]


@pytest.mark.parametrize("table", ["Speaker", "TeamMember"])
def test_each_person_keeps_their_own_public_date(path: Path, table: str) -> None:
    profiles: Final = [_profile(1, 1), _profile(2, 2, visible_from="2029-03-01 12:00:00")]
    event: Final = _export_event(path, {"Event": [_event()], table: profiles})

    assert [contributor.visible_from for contributor in event.speakers + event.team_members] == [
        datetime(2029, 1, 1, 11, tzinfo=UTC),
        datetime(2029, 3, 1, 11, tzinfo=UTC),
    ]


def test_names_of_event_files_are_exported(path: Path) -> None:
    event: Final = _export_event(
        path,
        {
            "Event": [
                _event(
                    presskit_url="https://example.com/api/Press-Kit-2029.zip",
                    trailer_url="/trailer.mp4",
                    trailer_poster_url="/trailer.png",
                    trailer_subtitles_url=None,
                ),
            ],
        },
    )

    texts: Final = event.translations["de"]
    assert (texts.presskit, texts.trailer, texts.trailer_poster, texts.trailer_subtitles) == (
        "Press-Kit-2029.zip",
        "trailer.mp4",
        "trailer.png",
        None,
    )


def test_latest_approved_link_of_each_type_is_exported(path: Path) -> None:
    links: Final = [
        _link(1, 1, "https://example.com/old"),
        _link(2, 1, " https://example.com/new "),
        _link(3, 1, "https://example.com/pending", approved=0),
        _link(4, 1, "https://example.com/github", link_type=2),
        _link(5, 9, "https://example.com/not-public"),
    ]
    data: Final = _export(path, {**_tables(), "SocialMediaLink": links})

    assert [(link.type_name, link.url) for person in data.people for link in person.social_links] == [
        ("Website", "https://example.com/new"),
        ("GitHub", "https://example.com/github"),
    ]


def test_the_link_that_was_changed_last_is_exported(path: Path) -> None:
    links: Final = [
        _link(1, 1, "https://example.com/new", updated_at="2029-02-01 12:00:00"),
        _link(2, 1, "https://example.com/old", updated_at="2029-01-01 12:00:00"),
    ]
    data: Final = _export(path, {**_tables(), "SocialMediaLink": links})

    assert [link.url for person in data.people for link in person.social_links] == ["https://example.com/new"]


def test_private_data_is_not_exported(path: Path) -> None:
    exported: Final = _export(path, _tables()).model_dump_json()

    assert "Secret bio" in exported
    for text in ("secret@example.com", "Secret note", "Secret request"):
        assert text not in exported


def test_anonymized_data_contains_nothing_about_people(path: Path) -> None:
    data: Final = _export(path, _tables())

    anonymized: Final = anonymize(data, seed=1)

    assert "secret" in data.model_dump_json().lower()
    assert "secret" not in anonymized.model_dump_json().lower()
    assert anonymized.image_names == frozenset()


def test_anonymized_data_keeps_the_structure(path: Path) -> None:
    data: Final = _export(path, _tables())
    anonymized: Final = anonymize(data, seed=1)
    (event,) = data.events
    (anonymized_event,) = anonymized.events

    assert anonymized.tags == data.tags
    assert anonymized_event.fields == event.fields
    assert len(anonymized.people) == len(data.people)
    assert len({speaker.name for speaker in anonymized_event.speakers}) == len(event.speakers)
    assert [(entry.starts_at, entry.minutes) for entry in anonymized_event.schedule] == [
        (entry.starts_at, entry.minutes) for entry in event.schedule
    ]
    assert {(talk.format, len(talk.people), talk.recording_url is None) for talk in anonymized_event.talks} == {
        (talk.format, len(talk.people), talk.recording_url is None) for talk in event.talks
    }
    assert [bool(talk.possible_durations) for talk in sorted(anonymized_event.talks, key=lambda talk: talk.format)] == [
        False,
        True,
    ]
    assert [(sponsor.name, sponsor.logo, sponsor.dark_logo) for sponsor in anonymized_event.sponsors] == [
        ("Supporter 1", DRAWN_IMAGE, DRAWN_IMAGE),
    ]


_PEOPLE_COUNT = 30
_RELEASE = datetime(2029, 1, 1, tzinfo=UTC)
_START = datetime(2029, 7, 1, tzinfo=UTC)


def _contributors() -> list[OldContributor]:
    """All people, each with another public date."""
    return [
        OldContributor(
            person=key,
            name=f"Person {key}",
            photo=DRAWN_IMAGE,
            visible_from=_RELEASE + timedelta(days=_PEOPLE_COUNT - key),
            translations={"de": EventContributorTranslationFields(short_bio="", bio="")},
        )
        for key in range(1, _PEOPLE_COUNT + 1)
    ]


def _data_with_many_people() -> OldWebsiteData:
    """Each person gives a talk, in the order of the keys. After that, the first person gives a panel and a joint talk
    with all others. All talks and people have the same number of links and the same possible durations.
    """
    first, *others = range(1, _PEOPLE_COUNT + 1)
    panel_key: Final = _PEOPLE_COUNT + 1
    joint_talk_key: Final = _PEOPLE_COUNT + 2
    texts: Final = {"de": TalkTranslationFields(title="Title", description="Description")}
    return OldWebsiteData(
        tags=[
            OldTag(
                key=1,
                fields=TagFields(light_color="#000000", dark_color="#ffffff"),
                translations={"de": TagTranslationFields(text="Tag")},
            ),
        ],
        talk_durations=[30, 45, 60, 90],
        people=[
            OldPerson(
                key=key,
                social_links=[
                    OldSocialLink(type_name=name, url="https://example.com/") for name in LINK_TYPE_NAMES[:2]
                ],
            )
            for key in range(1, _PEOPLE_COUNT + 1)
        ],
        events=[
            OldEvent(
                fields=EventFields(
                    start_date=_START.date(),
                    end_date=_START.date(),
                    discord_url=None,
                    twitch_url=None,
                    youtube_channel_url=None,
                    publish_date=_RELEASE,
                    call_for_papers_start=None,
                    call_for_papers_end=None,
                    frontpage_spotlight_date=None,
                    schedule_visible_from=_RELEASE,
                ),
                translations={
                    "de": OldEventTranslation(
                        title="Event",
                        subtitle="",
                        presskit="presskit.zip",
                        trailer="trailer.mp4",
                        trailer_poster="poster.png",
                        trailer_subtitles="captions.vtt",
                        description_headline="",
                        description="",
                    ),
                },
                sponsors=[],
                media_partners=[],
                speakers=_contributors(),
                team_members=_contributors(),
                talks=[
                    *(
                        OldTalk(
                            key=key,
                            translations=texts,
                            tags=[1],
                            possible_durations=[30, 60],
                            recording_url=None,
                            presenters=[key],
                        )
                        for key in range(1, _PEOPLE_COUNT + 1)
                    ),
                    OldPanel(
                        key=panel_key,
                        translations=texts,
                        tags=[1],
                        possible_durations=[30, 60],
                        recording_url=None,
                        moderators=[first],
                        panelists=others,
                    ),
                    OldTalk(
                        key=joint_talk_key,
                        translations=texts,
                        tags=[1],
                        possible_durations=[30, 60],
                        recording_url=None,
                        presenters=[first, *others],
                    ),
                ],
                schedule=[
                    TalkEntry(
                        kind=ScheduleEntryKind.TALK,
                        talk_id=key,
                        track=1,
                        starts_at=_START + timedelta(minutes=key),
                        minutes=1,
                    )
                    for key in range(1, joint_talk_key + 1)
                ],
            ),
        ],
    )


def test_anonymized_data_has_no_trace_of_the_old_order() -> None:
    data: Final = anonymize(_data_with_many_people(), seed=1)
    (event,) = data.events
    talks: Final = {talk.key: talk for talk in event.talks}
    # The times stay real, so the schedule still has the old order.
    scheduled_talks: Final = [talks[entry.talk_id] for entry in event.schedule if isinstance(entry, TalkEntry)]
    *single_talks, panel, joint_talk = scheduled_talks
    new_people: Final = [person for talk in single_talks for person in talk.people]
    new_talks: Final = [talk.key for talk in single_talks]
    assert isinstance(panel, OldPanel)
    assert isinstance(joint_talk, OldTalk)
    owner: Final = new_people[0]
    sorted_people: Final = sorted(new_people)
    sorted_guests: Final = [person for person in sorted_people if person != owner]

    assert sorted_people == list(range(1, _PEOPLE_COUNT + 1))
    assert new_people != sorted_people
    assert new_talks != sorted(new_talks)
    assert new_talks != new_people
    # Nothing that is a list has the old order either.
    assert [person.key for person in data.people] == sorted_people
    assert [speaker.person for speaker in event.speakers] == sorted_people
    assert [team_member.person for team_member in event.team_members] == sorted_people
    assert list(talks) == sorted(talks)
    assert (panel.moderators, panel.panelists) == ([owner], sorted_guests)
    assert joint_talk.presenters == [owner, *sorted_guests]


def test_anonymized_people_of_an_event_have_the_same_public_date() -> None:
    (event,) = anonymize(_data_with_many_people(), seed=1).events

    for contributors in (event.speakers, event.team_members):
        assert {contributor.visible_from for contributor in contributors} == {_RELEASE}


def test_anonymized_people_have_a_made_up_number_of_links() -> None:
    people: Final = anonymize(_data_with_many_people(), seed=1).people

    assert len({len(person.social_links) for person in people}) > 1


def test_anonymized_talks_have_made_up_possible_durations() -> None:
    (event,) = anonymize(_data_with_many_people(), seed=1).events

    assert len({tuple(talk.possible_durations) for talk in event.talks}) > 1
    assert len({len(talk.possible_durations) for talk in event.talks}) > 1


def test_anonymized_data_lacks_the_files_of_events() -> None:
    data: Final = _data_with_many_people()

    assert len(data.event_file_names) == 4
    assert anonymize(data, seed=1).event_file_names == frozenset()


def test_only_anonymized_data_is_marked(path: Path) -> None:
    data: Final = _export(path, _tables())

    assert data.anonymized is False
    assert anonymize(data, seed=1).anonymized is True


def test_the_seed_decides_the_texts_but_not_the_new_keys() -> None:
    data: Final = _data_with_many_people()

    def texts(anonymized: OldWebsiteData) -> list[str]:
        """The names and bios in the order of the new keys."""
        (event,) = anonymized.events
        return [f"{speaker.name}: {speaker.translations['de'].bio}" for speaker in event.speakers]

    def old_order(anonymized: OldWebsiteData) -> list[int]:
        """The new keys of the talks in their old order."""
        (event,) = anonymized.events
        return [entry.talk_id for entry in event.schedule if isinstance(entry, TalkEntry)]

    first, second = [anonymize(data, seed=1) for _ in range(2)]

    assert texts(first) == texts(second)
    assert texts(first) != texts(anonymize(data, seed=2))
    assert old_order(first) != old_order(second)


def test_made_up_links_have_types_that_every_server_has() -> None:
    path: Final = Path(social_link_types.__file__).parent / "data" / "social-link-types.json"

    assert {entry["name"] for entry in json.loads(path.read_text(encoding="utf-8"))}.issuperset(LINK_TYPE_NAMES)


def _invoke(*arguments: str) -> Result:
    app: Final = Typer()
    _ = app.command()(main)
    return CliRunner().invoke(app, arguments)


def _run(*arguments: str) -> int:
    return _invoke(*arguments).exit_code


def _tables_with_event_files() -> Tables:
    return {**_tables(), "Event": [_event(presskit_url="/api/presskit.zip", trailer_url="/trailer.mp4")]}


def test_command_reports_missing_event_files(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables_with_event_files(), _IMAGES)
    target: Final = tmp_path / "export"
    (target / EVENT_FILES_DIRECTORY_NAME).mkdir(parents=True)
    _ = (target / EVENT_FILES_DIRECTORY_NAME / "trailer.mp4").write_bytes(b"Trailer")

    result: Final = _invoke(str(path), str(target))

    assert result.exit_code == 0
    assert "presskit.zip" in result.output
    assert "trailer.mp4" not in result.output
    data: Final = OldWebsiteData.read(target)
    assert data.anonymized is False
    assert data.missing_files(target) == [Path(EVENT_FILES_DIRECTORY_NAME, "presskit.zip")]
    assert (target / EVENT_FILES_DIRECTORY_NAME / "trailer.mp4").read_bytes() == b"Trailer"


def test_command_leaves_event_files_out_of_anonymized_data(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables_with_event_files(), _IMAGES)
    target: Final = tmp_path / "export"

    result: Final = _invoke(str(path), str(target), "--anonymized")

    assert result.exit_code == 0
    assert "presskit.zip" not in result.output
    data: Final = OldWebsiteData.read(target)
    assert data.anonymized is True
    assert data.event_file_names == frozenset()
    assert [file.name for file in target.iterdir()] == ["data.json"]


def test_command_keeps_anonymized_data_apart_from_real_event_files(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables_with_event_files(), _IMAGES)
    target: Final = tmp_path / "export"
    (target / EVENT_FILES_DIRECTORY_NAME).mkdir(parents=True)

    assert _run(str(path), str(target), "--anonymized") != 0


@pytest.mark.parametrize(
    "name",
    [
        "Test-Conf-Presskit-2024.zip",
        "Test-Conf-Presskit-2025.zip",
        "Test-Conf-Presskit-2026.zip",
        "trailer2024.mp4",
        "trailer2024.png",
        "trailer2024.vtt",
        "directory `files`",
    ],
)
def test_help_lists_the_event_files(name: str) -> None:
    assert main.__doc__ is not None
    assert name in " ".join(main.__doc__.split())


def test_command_writes_data_and_images(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables(), {**_IMAGES, "unused.png": b""})
    target: Final = tmp_path / "export"

    assert _run(str(path), str(target)) == 0

    assert OldWebsiteData.read(target) == export_public_data(read_backup(path))
    assert {file.name: file.read_bytes() for file in (target / IMAGES_DIRECTORY_NAME).iterdir()} == _IMAGES


def test_command_writes_only_anonymized_data_into_a_repository(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables(), _IMAGES)
    (tmp_path / "repository" / ".git").mkdir(parents=True)
    target: Final = tmp_path / "repository" / "data" / "export"

    assert _run(str(path), str(target)) != 0
    assert not target.exists()
    assert _run(str(path), str(target), "--anonymized") == 0
    assert "secret" not in (target / "data.json").read_text(encoding="utf-8").lower()
    assert not (target / IMAGES_DIRECTORY_NAME).exists()


def test_command_creates_other_anonymized_data_each_time(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables(), _IMAGES)
    targets: Final = [tmp_path / "first", tmp_path / "second"]

    assert [_run(str(path), str(target), "--anonymized") for target in targets] == [0, 0]

    first, second = [OldWebsiteData.read(target) for target in targets]
    assert first != second


def test_command_writes_nothing_if_an_image_is_missing(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables(), {name: image for name, image in _IMAGES.items() if name != "logo.png"})
    target: Final = tmp_path / "export"

    assert _run(str(path), str(target)) != 0
    assert not target.exists()


def test_command_never_overwrites_files(path: Path, tmp_path: Path) -> None:
    write_backup(path, _tables(), _IMAGES)

    # The directory already contains the backup.
    assert _run(str(path), str(tmp_path)) != 0
    assert [file.name for file in tmp_path.iterdir()] == [path.name]
