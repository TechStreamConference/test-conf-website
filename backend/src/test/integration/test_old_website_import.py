"""Tests the import of the old website's data with made-up data and a real PostgreSQL database."""

from datetime import UTC
from datetime import datetime
from pathlib import Path
from typing import Final

import httpx
import pytest
import pytest_asyncio
import sqlalchemy as sa
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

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
from backend.models.tables import EVENT
from backend.models.tables import TAG
from backend.models.tables import TALK_DURATION
from backend.models.tables import Account
from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import EventTranslationFields
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import SocialLinkFields
from backend.models.tables import SocialLinkType
from backend.models.tables import SupporterTranslationFields
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkTranslationFields
from backend.models.tables import User
from backend.old_website.data import DRAWN_IMAGE
from backend.old_website.data import IMAGES_DIRECTORY_NAME
from backend.old_website.data import OldContributor
from backend.old_website.data import OldEvent
from backend.old_website.data import OldPanel
from backend.old_website.data import OldPerson
from backend.old_website.data import OldSpeaker
from backend.old_website.data import OldSupporter
from backend.old_website.data import OldTag
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.old_website.importer import DatabaseNotEmptyError
from backend.old_website.importer import import_old_website
from backend.revisions import MissingValuesError
from backend.schedules import OverlappingEntriesError
from backend.schedules import PauseBlock
from backend.schedules import TalkEntry

from .content import event_fields

pytestmark: Final = [pytest.mark.integration, pytest.mark.usefixtures("files_directory")]

_PAST = datetime(2020, 1, 1, tzinfo=UTC)
_START = datetime(2098, 5, 1, 8, 0, tzinfo=UTC)
_LOGO_WIDTH = 320


def _contributor(person: int, name: str) -> OldContributor:
    return OldContributor(
        person=person,
        name=name,
        photo=DRAWN_IMAGE,
        translations={"de": EventContributorTranslationFields(short_bio=f"Kurz: {name}", bio=f"Lang: {name}")},
    )


def _supporter(name: str, logo: str) -> OldSupporter:
    return OldSupporter(
        name=name,
        url="https://example.com/",
        logo=logo,
        dark_logo=None,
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
                social_links=[SocialLinkFields(type=SocialLinkType.WEB, url=f"https://example.com/{person}")],
            )
            for person in (11, 12, 13)
        ],
        events=[
            OldEvent(
                fields=event_fields(_START.date()).model_copy(
                    update={
                        "sponsors_visible_from": _PAST,
                        "media_partners_visible_from": _PAST,
                        "team_members_visible_from": _PAST,
                        "schedule_visible_from": _PAST,
                    },
                ),
                translations={
                    "de": EventTranslationFields(
                        title="Altes Event",
                        subtitle="",
                        presskit_url=None,
                        trailer_url=None,
                        trailer_poster_url=None,
                        trailer_subtitles_url=None,
                        description_headline="",
                        description="",
                    ),
                },
                sponsors=[_supporter("Sponsor", "logo.png")],
                media_partners=[_supporter("Medienpartner", DRAWN_IMAGE)],
                speakers=[
                    OldSpeaker(profile=_contributor(11, "Person A"), visible_from=_PAST),
                    OldSpeaker(profile=_contributor(12, "Person B"), visible_from=_PAST),
                ],
                team_members=[_contributor(13, "Person C")],
                talks=[
                    OldTalk(
                        key=21,
                        translations=_talk_texts("Vortrag"),
                        tags=[7],
                        possible_durations=[],
                        recording_urls=["https://example.com/recording"],
                        presenters=[11, 12],
                    ),
                    OldPanel(
                        key=22,
                        translations=_talk_texts("Podium"),
                        tags=[7],
                        possible_durations=[45],
                        recording_urls=[],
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
    Image.new("RGB", (_LOGO_WIDTH, 100)).save(path / IMAGES_DIRECTORY_NAME / "logo.png")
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
    response: Final = await api.get(path, headers={"Accept-Language": "en"})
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
    assert [sponsor.name for sponsor in sponsors] == ["Sponsor"]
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
    assert first.talk.recording_urls == ["https://example.com/recording"]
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
