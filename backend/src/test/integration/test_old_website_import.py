"""Tests the import of the old website's data with made-up data and a real PostgreSQL database."""

from collections.abc import Callable
from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Final

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.ext.asyncio import AsyncSession
from typer import Typer
from typer.testing import CliRunner

from backend.config import SETTINGS
from backend.files import UnsupportedFileError
from backend.models.responses import ContributorV1
from backend.models.responses import EventResponseV1
from backend.models.responses import MediaPartnersResponseV1
from backend.models.responses import PanelV1
from backend.models.responses import PauseBlockV1
from backend.models.responses import ScheduledTalkV1
from backend.models.responses import ScheduleResponseV1
from backend.models.responses import SpeakersResponseV1
from backend.models.responses import SponsorsResponseV1
from backend.models.responses import TalkV1
from backend.models.responses import TeamMembersResponseV1
from backend.models.tables import CONTRIBUTOR_RELEASE
from backend.models.tables import EVENT
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import TAG
from backend.models.tables import TALK_DURATION
from backend.models.tables import Account
from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import SupporterTranslationFields
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkTranslationFields
from backend.models.tables import User
from backend.old_website.data import DRAWN_IMAGE
from backend.old_website.data import EVENT_FILES_DIRECTORY_NAME
from backend.old_website.data import IMAGES_DIRECTORY_NAME
from backend.old_website.data import OldContributor
from backend.old_website.data import OldEvent
from backend.old_website.data import OldEventTranslation
from backend.old_website.data import OldPanel
from backend.old_website.data import OldPerson
from backend.old_website.data import OldSocialLink
from backend.old_website.data import OldSupporter
from backend.old_website.data import OldTag
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.old_website.import_cli import _import  # type: ignore[reportPrivateUsage]
from backend.old_website.import_cli import main
from backend.old_website.importer import AnonymizedDataError
from backend.old_website.importer import DatabaseNotEmptyError
from backend.old_website.importer import MissingFilesError
from backend.old_website.importer import UnknownSocialLinkTypeError
from backend.old_website.importer import import_old_website
from backend.revisions import MissingValuesError
from backend.schedules import OverlappingEntriesError
from backend.schedules import PauseBlock
from backend.schedules import TalkEntry

from .content import event_fields

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_PAST = datetime(2020, 1, 1, tzinfo=UTC)
# Before `_PAST`, so that shared dates would be noticed.
_TEAM_RELEASE = datetime(2019, 1, 1, tzinfo=UTC)
_FUTURE = datetime(2097, 1, 1, tzinfo=UTC)
_START = datetime(2098, 5, 1, 8, 0, tzinfo=UTC)
_LOGO_WIDTH = 320
_EVENT_FILES = {"presskit.zip": b"Press kit", "trailer.mp4": b"Trailer", "captions.vtt": b"WEBVTT"}


def _contributor(person: int, name: str) -> OldContributor:
    return OldContributor(
        person=person,
        name=name,
        photo=DRAWN_IMAGE,
        visible_from=_TEAM_RELEASE if name == "Person C" else _PAST,
        translations={"de": EventContributorTranslationFields(short_bio=f"Kurz: {name}", bio=f"Lang: {name}")},
    )


def _supporter(name: str, logo: str, visible_from: datetime = _PAST) -> OldSupporter:
    return OldSupporter(
        name=name,
        url="https://example.com/",
        logo=logo,
        dark_logo=None,
        visible_from=visible_from,
        translations={"de": SupporterTranslationFields(alternative_text=f"Logo von {name}", copyright=None)},
    )


def _talk_texts(title: str) -> dict[str, TalkTranslationFields]:
    return {"de": TalkTranslationFields(title=title, description="Beschreibung")}


def _data() -> OldWebsiteData:
    """One event with German texts only: a talk without possible durations, a break and a panel."""
    return OldWebsiteData(
        tags=[
            OldTag(
                key=7,
                fields=TagFields(light_color="#000000", dark_color="#ffffff"),
                translations={"de": TagTranslationFields(text="Spiele")},
            ),
        ],
        talk_durations=[45],
        people=[
            OldPerson(
                key=person,
                social_links=[OldSocialLink(type_name="GitHub", url=f"https://example.com/{person}")],
            )
            for person in (11, 12, 13)
        ],
        events=[
            OldEvent(
                fields=event_fields(_START.date()).model_copy(update={"schedule_visible_from": _PAST}),
                translations={
                    "de": OldEventTranslation(
                        title="Altes Event",
                        subtitle="",
                        presskit="presskit.zip",
                        trailer="trailer.mp4",
                        trailer_poster="poster.png",
                        trailer_subtitles="captions.vtt",
                        description_headline="",
                        description="",
                    ),
                },
                sponsors=[
                    _supporter("Z Sponsor", "logo.png"),
                    _supporter("Hidden sponsor", DRAWN_IMAGE, _FUTURE),
                    _supporter("A Sponsor", DRAWN_IMAGE),
                ],
                media_partners=[_supporter("Medienpartner", DRAWN_IMAGE)],
                speakers=[
                    _contributor(11, "Person A"),
                    _contributor(12, "Person B"),
                ],
                team_members=[_contributor(13, "Person C")],
                talks=[
                    OldTalk(
                        key=21,
                        translations=_talk_texts("Vortrag"),
                        tags=[7],
                        possible_durations=[],
                        recording_url="https://example.com/recording",
                        presenters=[11, 12],
                    ),
                    OldPanel(
                        key=22,
                        translations=_talk_texts("Podium"),
                        tags=[7],
                        possible_durations=[45],
                        recording_url=None,
                        moderators=[12],
                        panelists=[11],
                    ),
                ],
                schedule=[
                    TalkEntry(kind=ScheduleEntryKind.TALK, talk_id=21, track=1, starts_at=_START, minutes=30),
                    PauseBlock(
                        track=1,
                        starts_at=_START.replace(minute=30),
                        minutes=60,
                        titles={"de": "Pause", "en": "Break"},
                    ),
                    TalkEntry(
                        kind=ScheduleEntryKind.TALK,
                        talk_id=22,
                        track=1,
                        starts_at=_START.replace(hour=9, minute=30),
                        minutes=45,
                    ),
                ],
            ),
        ],
    )


@pytest.fixture
def directory(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The exported data on disk."""
    path: Final = tmp_path_factory.mktemp("export")
    _data().write(path)
    (path / IMAGES_DIRECTORY_NAME).mkdir()
    (path / EVENT_FILES_DIRECTORY_NAME).mkdir()
    Image.new("RGB", (_LOGO_WIDTH, 100)).save(path / IMAGES_DIRECTORY_NAME / "logo.png")
    Image.new("RGB", (_LOGO_WIDTH, 100)).save(path / EVENT_FILES_DIRECTORY_NAME / "poster.png")
    for name, content in _EVENT_FILES.items():
        _ = (path / EVENT_FILES_DIRECTORY_NAME / name).write_bytes(content)
    return path


@pytest_asyncio.fixture
async def empty_db(db: AsyncSession) -> AsyncSession:
    """A session for a database without events, tags and talk durations. The seeded ones come back after the test."""
    # Turns off the triggers that reject the deletion of revisions, until the end of the block.
    _ = await db.execute(sa.text("SET LOCAL session_replication_role = replica"))
    names: Final = ", ".join(entity.identities.name for entity in (EVENT, TAG, TALK_DURATION))
    _ = await db.execute(sa.text(f"TRUNCATE {names} CASCADE"))
    _ = await db.execute(sa.text("SET LOCAL session_replication_role = origin"))
    return db


async def _get(api: httpx.AsyncClient, path: str) -> bytes:
    """
    @param path: Relative to the first version of the API, or the address of a file.
    """
    relative_path: Final = path.removeprefix(f"{SETTINGS.backend_root_uri}/v1/")
    response: Final = await api.get(relative_path, headers={"Accept-Language": "en"})
    assert response.status_code == httpx.codes.OK, response.text
    return response.content


@pytest.mark.asyncio
async def test_import_makes_the_event_public(empty_db: AsyncSession, api: httpx.AsyncClient, directory: Path) -> None:
    await import_old_website(empty_db, directory)

    event: Final = EventResponseV1.model_validate_json(await _get(api, "event/2098/1"))
    sponsors: Final = SponsorsResponseV1.model_validate_json(await _get(api, "event/2098/1/sponsors")).sponsors
    media_partners: Final = MediaPartnersResponseV1.model_validate_json(
        await _get(api, "event/2098/1/media-partners"),
    ).media_partners

    assert event.title == "Altes Event"
    assert event.language_details.language_tag == "de"
    assert [sponsor.name for sponsor in sponsors] == ["Z Sponsor", "A Sponsor"]
    assert sponsors[0].logo.variants[-1].width == _LOGO_WIDTH
    assert [media_partner.name for media_partner in media_partners] == ["Medienpartner"]


@pytest.mark.asyncio
async def test_import_makes_the_people_public(empty_db: AsyncSession, api: httpx.AsyncClient, directory: Path) -> None:
    def summary(contributors: list[ContributorV1]) -> list[tuple[str, str, list[str]]]:
        return [
            (contributor.name, contributor.bio, [link.url for link in contributor.social_links])
            for contributor in contributors
        ]

    await import_old_website(empty_db, directory)

    speakers: Final = SpeakersResponseV1.model_validate_json(await _get(api, "event/2098/1/speakers")).speakers
    team_members: Final = TeamMembersResponseV1.model_validate_json(
        await _get(api, "event/2098/1/team-members"),
    ).team_members

    assert summary(speakers) == [
        ("Person A", "Lang: Person A", ["https://example.com/11"]),
        ("Person B", "Lang: Person B", ["https://example.com/12"]),
    ]
    assert summary(team_members) == [("Person C", "Lang: Person C", ["https://example.com/13"])]


@pytest.mark.asyncio
async def test_import_makes_the_program_public(empty_db: AsyncSession, api: httpx.AsyncClient, directory: Path) -> None:
    await import_old_website(empty_db, directory)

    first, pause, last = ScheduleResponseV1.model_validate_json(await _get(api, "event/2098/1/schedule")).entries

    assert isinstance(first, ScheduledTalkV1)
    assert isinstance(first.talk, TalkV1)
    assert first.talk.title == "Vortrag"
    assert [presenter.name for presenter in first.talk.presenters] == ["Person A", "Person B"]
    assert [tag.text for tag in first.talk.tags] == ["Spiele"]
    assert first.talk.recording_url == "https://example.com/recording"
    assert isinstance(pause, PauseBlockV1)
    assert pause.title == "Break"
    assert isinstance(last, ScheduledTalkV1)
    assert isinstance(last.talk, PanelV1)
    assert [moderator.name for moderator in last.talk.moderators] == ["Person B"]
    assert [panelist.name for panelist in last.talk.panelists] == ["Person A"]


@pytest.mark.asyncio
async def test_import_adds_users_without_accounts(empty_db: AsyncSession, directory: Path) -> None:
    async def counts() -> tuple[int, int]:
        return (
            await empty_db.scalar(sa.select(sa.func.count()).select_from(User)) or 0,
            await empty_db.scalar(sa.select(sa.func.count()).select_from(Account)) or 0,
        )

    users, accounts = await counts()
    await import_old_website(empty_db, directory)

    assert await counts() == (users + 3, accounts)


@pytest.mark.asyncio
async def test_import_needs_an_empty_database(empty_db: AsyncSession, directory: Path) -> None:
    await import_old_website(empty_db, directory)

    with pytest.raises(DatabaseNotEmptyError):
        await import_old_website(empty_db, directory)


@pytest.mark.asyncio
async def test_import_checks_the_schedule(empty_db: AsyncSession, directory: Path) -> None:
    data: Final = _data()
    first: Final = data.events[0].schedule[0]
    data.events[0].schedule[0] = first.model_copy(update={"minutes": first.minutes + 1})
    data.write(directory)

    with pytest.raises(OverlappingEntriesError):
        await import_old_website(empty_db, directory)


@pytest.mark.asyncio
async def test_import_checks_the_images(empty_db: AsyncSession, directory: Path) -> None:
    _ = (directory / IMAGES_DIRECTORY_NAME / "logo.png").write_text("No image")

    with pytest.raises(UnsupportedFileError):
        await import_old_website(empty_db, directory)


@pytest.mark.asyncio
async def test_import_rejects_empty_texts(empty_db: AsyncSession, directory: Path) -> None:
    data: Final = _data()
    data.events[0].talks[0].translations["de"].description = ""
    data.write(directory)

    with pytest.raises(MissingValuesError):
        await import_old_website(empty_db, directory)


@pytest.mark.asyncio
async def test_imported_event_files_can_be_downloaded(
    empty_db: AsyncSession,
    api: httpx.AsyncClient,
    directory: Path,
) -> None:
    await import_old_website(empty_db, directory)

    event: Final = EventResponseV1.model_validate_json(await _get(api, "event/2098/1"))

    urls: Final = (event.presskit_url, event.trailer_url, event.trailer_subtitles_url)
    for url, content in zip(urls, _EVENT_FILES.values(), strict=True):
        assert url is not None
        assert await _get(api, url) == content
    assert event.trailer_poster is not None
    assert (await _get(api, event.trailer_poster.variants[0].url)).startswith(b"RIFF")


@pytest.mark.asyncio
async def test_languages_can_share_an_event_file(
    empty_db: AsyncSession, directory: Path, files_directory: Path
) -> None:
    data: Final = _data()
    data.events[0].translations["en"] = data.events[0].translations["de"]
    data.write(directory)

    await import_old_website(empty_db, directory)

    assert len(list((files_directory / "public").glob("*.mp4"))) == 1


@pytest.mark.asyncio
async def test_import_keeps_the_public_date_of_each_person(empty_db: AsyncSession, directory: Path) -> None:
    releases: Final = CONTRIBUTOR_RELEASE.default_view
    names: Final = EVENT_CONTRIBUTOR.default_view
    await import_old_website(empty_db, directory)

    dates: Final = await empty_db.execute(
        sa
        .select(names.c.name, releases.c.visible_from)
        .join(releases, releases.c.event_contributor_id == names.c[EVENT_CONTRIBUTOR.identity_column.name])
        .where(names.c.name.like("Person _"))
        .order_by(names.c.name),
    )

    assert [tuple(row) for row in dates] == [("Person A", _PAST), ("Person B", _PAST), ("Person C", _TEAM_RELEASE)]


async def _assert_nothing_written(db: AsyncSession, files_directory: Path) -> None:
    for entity in (EVENT, TAG, TALK_DURATION):
        assert await db.scalar(sa.select(sa.func.count()).select_from(entity.identities)) == 0
    assert not (files_directory / "public").exists()
    assert not (files_directory / "originals").exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [f"{IMAGES_DIRECTORY_NAME}/logo.png", *(f"{EVENT_FILES_DIRECTORY_NAME}/{name}" for name in _EVENT_FILES)],
)
async def test_a_missing_file_stops_the_import_before_anything_is_written(
    empty_db: AsyncSession,
    directory: Path,
    files_directory: Path,
    name: str,
) -> None:
    (directory / name).unlink()

    with pytest.raises(MissingFilesError, match=name):
        await import_old_website(empty_db, directory)

    await _assert_nothing_written(empty_db, files_directory)


@pytest.mark.asyncio
async def test_an_unknown_type_of_links_stops_the_import_before_anything_is_written(
    empty_db: AsyncSession,
    directory: Path,
    files_directory: Path,
) -> None:
    data: Final = _data()
    data.people[0].social_links[0].type_name = "Unknown network"
    data.write(directory)

    with pytest.raises(UnknownSocialLinkTypeError, match="Unknown network"):
        await import_old_website(empty_db, directory)

    await _assert_nothing_written(empty_db, files_directory)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("environment", "anonymized", "is_allowed"),
    [
        ("prod", True, False),
        ("production", True, False),
        ("prod", False, True),
        ("staging", True, True),
        ("dev", True, True),
    ],
)
async def test_anonymized_data_is_only_imported_for_development(
    empty_db: AsyncSession,
    directory: Path,
    files_directory: Path,
    monkeypatch: pytest.MonkeyPatch,
    environment: str,
    anonymized: bool,
    is_allowed: bool,
) -> None:
    monkeypatch.setattr(SETTINGS, "environment", environment)
    _data().model_copy(update={"anonymized": anonymized}).write(directory)

    if is_allowed:
        await import_old_website(empty_db, directory)
        return
    with pytest.raises(AnonymizedDataError):
        await import_old_website(empty_db, directory)
    await _assert_nothing_written(empty_db, files_directory)


def _session_factory(db: AsyncSession) -> Callable[[], AsyncSession]:
    """Creates sessions that see the committed changes of `db`. Their own changes only stay after a commit, and
    disappear after the test.
    """
    connection: Final = db.bind
    assert isinstance(connection, AsyncConnection)
    return lambda: AsyncSession(connection, expire_on_commit=False, join_transaction_mode="create_savepoint")


@pytest.mark.asyncio
async def test_command_commits_the_imported_data(
    empty_db: AsyncSession,
    directory: Path,
    files_directory: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    await empty_db.commit()

    await _import(directory, _session_factory(empty_db))

    assert await empty_db.scalar(sa.select(sa.func.count()).select_from(EVENT.identities)) == 1
    output: Final = capsys.readouterr().out
    assert SETTINGS.database_name in output
    assert str(files_directory) in output


@pytest.mark.asyncio
async def test_command_leaves_the_database_unchanged_after_a_failure(empty_db: AsyncSession, directory: Path) -> None:
    await empty_db.commit()
    data: Final = _data()
    # The last text that the import writes.
    data.events[0].talks[-1].translations["de"].description = ""
    data.write(directory)

    with pytest.raises(MissingValuesError):
        await _import(directory, _session_factory(empty_db))

    for entity in (EVENT, TAG, TALK_DURATION):
        assert await empty_db.scalar(sa.select(sa.func.count()).select_from(entity.identities)) == 0


def test_command_fails_for_anonymized_data_in_production(
    directory: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(SETTINGS, "environment", "prod")
    _data().model_copy(update={"anonymized": True}).write(directory)
    app: Final = Typer()
    _ = app.command()(main)

    result: Final = CliRunner().invoke(app, [str(directory)])

    assert result.exit_code != 0
    assert isinstance(result.exception, AnonymizedDataError)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("is_same_image", "expected"),
    [pytest.param(True, 1, id="same image"), pytest.param(False, 2, id="different images")],
)
async def test_import_stores_the_same_image_only_once(
    empty_db: AsyncSession,
    api: httpx.AsyncClient,
    directory: Path,
    is_same_image: bool,
    expected: int,
) -> None:
    data: Final = _data()
    data.events[0].media_partners[0] = _supporter("Medienpartner", "other.png")
    del data.events[0].sponsors[1:]
    data.write(directory)
    Image.new("RGB", (_LOGO_WIDTH, 100), "black" if is_same_image else "red").save(
        directory / IMAGES_DIRECTORY_NAME / "other.png",
    )

    await import_old_website(empty_db, directory)

    sponsors: Final = SponsorsResponseV1.model_validate_json(await _get(api, "event/2098/1/sponsors")).sponsors
    media_partners: Final = MediaPartnersResponseV1.model_validate_json(
        await _get(api, "event/2098/1/media-partners"),
    ).media_partners
    assert len({supporter.logo.variants[-1].url for supporter in [*sponsors, *media_partners]}) == expected
