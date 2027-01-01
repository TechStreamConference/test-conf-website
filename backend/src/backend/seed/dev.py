# ruff: noqa: S311  # `random` is used for reproducible fake data, not cryptography.
import io
import random
from datetime import UTC
from datetime import date
from datetime import datetime
from datetime import timedelta
from pathlib import Path
from typing import Final
from typing import NamedTuple
from typing import final
from uuid import UUID

import sqlalchemy as sa
from faker import Faker
from sqlalchemy.ext.asyncio import AsyncSession

from backend.events import add_event_revision
from backend.files import store_file
from backend.files import store_image
from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import CONTRIBUTOR_RELEASE
from backend.models.tables import EVENT
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import GLOBAL_VALUE
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SOCIAL_LINK
from backend.models.tables import SPONSOR
from backend.models.tables import STATIC_PAGE
from backend.models.tables import TAG
from backend.models.tables import TALK_DURATION
from backend.models.tables import ContributorKind
from backend.models.tables import ContributorReleaseFields
from backend.models.tables import EventContributorFields
from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import EventFields
from backend.models.tables import EventTranslationFields
from backend.models.tables import GlobalKey
from backend.models.tables import GlobalValueFields
from backend.models.tables import GlobalValueTranslationFields
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import SocialLinkFields
from backend.models.tables import StaticPageFields
from backend.models.tables import StaticPageKind
from backend.models.tables import SupporterFields
from backend.models.tables import SupporterTranslationFields
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkTranslationFields
from backend.models.tables import User
from backend.old_website.data import OldWebsiteData
from backend.old_website.importer import import_old_website
from backend.recordings import set_recording
from backend.revisions import RevisionContent
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.schedules import PauseBlock
from backend.schedules import ScheduleEntry
from backend.schedules import TalkEntry
from backend.schedules import add_schedule_revision
from backend.seed.content import seed_translated_content
from backend.seed.content import static_page_translations
from backend.seed.files import MADE_UP_TRAILER
from backend.seed.files import create_captions
from backend.seed.files import create_presskit
from backend.seed.files import draw_poster
from backend.seed.images import draw_logo
from backend.seed.images import draw_photo
from backend.seed.social_link_types import seed_social_link_types
from backend.talks import Panel
from backend.talks import Talk
from backend.talks import add_talk
from backend.utils import utc_now
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

_CONFERENCE_NAME = "Tech Stream Conference"

_FAKER_LOCALES_BY_CONTENT_LANGUAGE: dict[ContentLanguageTag, str] = {
    "de": "de_DE",
    "en": "en_US",
    "es": "es_ES",
}

_PHOTO_COLORS = ("#0f766e", "#1d4ed8", "#7e22ce", "#b91c1c", "#c2410c", "#4d7c0f")

_LOGO_LABELS: dict[ContentLanguageTag, str] = {
    "de": "Logo von",
    "en": "Logo of",
    "es": "Logotipo de",
}


@final
class EventSpec(NamedTuple):
    year: int
    languages: list[ContentLanguageTag]


# The public data of the old website, but with made-up people and talks. See `backend.old_website.anonymizer`.
OLD_WEBSITE_DIRECTORY = Path(__file__).parent / "data" / "old_website"

# The made-up events. The old website adds one event in 2024, one in 2025 and one in 2026, all of them only in German.
# A year may appear multiple times (multiple events) or not at all.
_EVENTS: list[EventSpec] = [
    EventSpec(2022, ["de", "en"]),
    EventSpec(2023, ["de", "en"]),
    EventSpec(2024, ["de", "en", "es"]),
    EventSpec(2027, ["de", "en", "es"]),
    EventSpec(2028, ["de", "en"]),  # Two events in 2028.
    EventSpec(2028, ["de", "en"]),
    EventSpec(2029, ["de", "en"]),
]


@final
class _TagSpec(NamedTuple):
    light_color: str
    dark_color: str
    texts: dict[ContentLanguageTag, str]


_TAGS = [
    _TagSpec("#6a45c9", "#7956b7", {"de": "Brettspiele", "en": "Board Games", "es": "Juegos de mesa"}),
    _TagSpec("#167f7f", "#20b2aa", {"de": "Sicherheit", "en": "Security", "es": "Seguridad"}),
    _TagSpec("#8b3a8b", "#dda0dd", {"de": "Künstliche Intelligenz", "en": "Artificial Intelligence"}),
    _TagSpec("#3cb371", "#90ee90", {"de": "Maker-Szene", "en": "Maker Scene"}),
    _TagSpec("#595959", "#a9a9a9", {"de": "Datenbanken", "en": "Databases", "es": "Bases de datos"}),
    _TagSpec("#1c0c9a", "#8f7cff", {"de": "Webentwicklung", "en": "Web Development"}),
    _TagSpec("#943aad", "#ba55d3", {"de": "Videoschnitt", "en": "Video Editing"}),
]

_MIN_SPEAKERS_FOR_TALKS = 2

# In UTC, as the time since midnight.
_FIRST_TALK_TIME = timedelta(hours=8)
_SHORT_BREAK = timedelta(minutes=10)


async def seed_dev(session: AsyncSession, *, num_users: int, seed: int) -> None:
    """Imports the anonymized data of the old website, and adds made-up data for cases that never happened there, such
    as two events in one year, more languages, or content that waits for approval.
    """
    rng: Final = random.Random(seed)
    Faker.seed(seed)
    fakers_by_language: Final = {
        language: Faker(locale) for language, locale in _FAKER_LOCALES_BY_CONTENT_LANGUAGE.items()
    }

    await _seed_global_values(session)
    await _seed_static_pages(session)
    link_type_ids: Final = await seed_social_link_types(session)
    await import_old_website(session, OLD_WEBSITE_DIRECTORY)
    people: Final = await _seed_people(session, num_users, link_type_ids, rng=rng, faker=fakers_by_language["de"])
    tag_ids: Final = await _seed_tags(session)
    durations: Final = await _fetch_talk_durations(session)
    events: Final = await _seed_events_data(
        session,
        rng=rng,
        fakers_by_language=fakers_by_language,
    )
    for (event_id, start_date), event_spec in zip(events, _EVENTS, strict=True):
        event_fakers = {language: fakers_by_language[language] for language in event_spec.languages}
        for entity in (SPONSOR, MEDIA_PARTNER):
            await _seed_supporters(session, entity, event_id, start_date, rng=rng, fakers_by_language=event_fakers)
        speaker_ids = await _seed_contributors(
            session,
            event_id,
            start_date,
            people,
            rng=rng,
            fakers_by_language=event_fakers,
        )
        talks = await _seed_talks(
            session,
            event_id,
            speaker_ids,
            tag_ids,
            durations,
            rng=rng,
            fakers_by_language=event_fakers,
        )
        await _seed_schedule(session, event_id, start_date, talks)
        if start_date < utc_now().date():
            await _seed_recordings(session, talks)

    await session.commit()


async def _seed_tags(session: AsyncSession) -> list[int]:
    """Returns the IDs of the tags."""
    tag_ids: Final[list[int]] = []
    for tag in _TAGS:
        tag_id = await add_identity(session, TAG)
        tag_ids.append(tag_id)
        await seed_translated_content(
            session,
            TAG,
            tag_id,
            fields=TagFields(light_color=tag.light_color, dark_color=tag.dark_color),
            translations={language: TagTranslationFields(text=text) for language, text in tag.texts.items()},
        )
    return tag_ids


async def _fetch_talk_durations(session: AsyncSession) -> dict[int, int]:
    """Returns the minutes of the imported durations by their ID."""
    durations: Final = TALK_DURATION.identities
    return {
        row.id: row.minutes
        for row in await session.execute(sa.select(durations.c.id, durations.c.minutes).order_by(durations.c.minutes))
    }


@final
class _SeededTalk(NamedTuple):
    talk_id: int
    # One of the possible durations.
    minutes: int


async def _seed_talks(
    session: AsyncSession,
    event_id: int,
    speaker_ids: list[int],
    tag_ids: list[int],
    durations: dict[int, int],
    *,
    rng: random.Random,
    fakers_by_language: dict[ContentLanguageTag, Faker],
) -> list[_SeededTalk]:
    """Adds a talk for each speaker, one talk with two presenters, one that waits for approval, and a panel. Returns the
    approved ones.
    """
    talks: Final[list[_SeededTalk]] = []
    if len(speaker_ids) < _MIN_SPEAKERS_FOR_TALKS:
        return talks

    def texts() -> dict[ContentLanguageTag, TalkTranslationFields]:
        return {
            language: TalkTranslationFields(
                title=faker.sentence(nb_words=6).rstrip("."),
                description=faker.paragraph(nb_sentences=8),
            )
            for language, faker in fakers_by_language.items()
        }

    def random_ids(ids: list[int]) -> frozenset[int]:
        return frozenset(rng.sample(ids, rng.randint(1, 3)))

    for index, presenters in enumerate([*([speaker_id] for speaker_id in speaker_ids), speaker_ids[:2]]):
        duration_ids = random_ids(list(durations))
        is_waiting = index == 1
        talk_id = await add_talk(
            session,
            event_id,
            Talk(
                translations=texts(),
                notes=fakers_by_language["de"].sentence() if index % 2 == 0 else None,
                tag_ids=random_ids(tag_ids),
                duration_ids=duration_ids,
                presenters=presenters,
            ),
            state=RevisionState.PENDING if is_waiting else RevisionState.APPROVED,
            created_by=None,
        )
        if not is_waiting:
            talks.append(_SeededTalk(talk_id, durations[min(duration_ids)]))
    panel_duration_ids: Final = random_ids(list(durations))
    panel_id: Final = await add_talk(
        session,
        event_id,
        Panel(
            translations=texts(),
            notes=None,
            tag_ids=random_ids(tag_ids),
            duration_ids=panel_duration_ids,
            moderators=speaker_ids[:1],
            panelists=speaker_ids[1:],
        ),
        state=RevisionState.APPROVED,
        created_by=None,
    )
    talks.append(_SeededTalk(panel_id, durations[min(panel_duration_ids)]))
    return talks


async def _seed_recordings(session: AsyncSession, talks: list[_SeededTalk]) -> None:
    """Adds recordings to all talks except for the first one."""
    for talk in talks[1:]:
        _ = await set_recording(
            session,
            talk.talk_id,
            f"https://example.com/recordings/{talk.talk_id}",
            action=RevisionAction.CREATED,
            created_by=None,
        )


async def _seed_schedule(session: AsyncSession, event_id: int, start_date: date, talks: list[_SeededTalk]) -> None:
    """Publishes a schedule with a pause after the second talk, and with the last talk as an extra video. Then adds a
    draft without any entries.
    """
    if not talks:
        return
    entries: Final[list[ScheduleEntry]] = []
    starts_at = _date_to_datetime(start_date) + _FIRST_TALK_TIME
    for index, talk in enumerate(talks):
        entries.append(
            TalkEntry(
                kind=ScheduleEntryKind.EXTRA_VIDEO if index == len(talks) - 1 else ScheduleEntryKind.TALK,
                talk_id=talk.talk_id,
                track=1,
                starts_at=starts_at,
                minutes=talk.minutes,
            ),
        )
        starts_at = entries[-1].ends_at + _SHORT_BREAK
        if index == 1:
            entries.append(
                PauseBlock(
                    track=1,
                    starts_at=starts_at,
                    minutes=60,
                    titles={"de": "Mittagspause", "en": "Lunch Break"},
                ),
            )
            starts_at = entries[-1].ends_at
    for state, action, content in [
        (RevisionState.PUBLISHED, RevisionAction.CREATED, entries),
        (RevisionState.DRAFT, RevisionAction.EDITED, []),
    ]:
        _ = await add_schedule_revision(session, event_id, content, state=state, action=action, created_by=None)


@final
class _Person(NamedTuple):
    user_id: int
    name: str
    photo_id: UUID


async def _seed_people(
    session: AsyncSession,
    num_users: int,
    link_type_ids: dict[str, int],
    *,
    rng: random.Random,
    faker: Faker,
) -> list[_Person]:
    """Adds users without accounts."""
    people: Final[list[_Person]] = []
    for _ in range(num_users):
        user = User()
        session.add(user)
        await session.flush()
        if user.id is None:
            raise RuntimeError("A flushed user always has an ID.")
        name = f"{faker.first_name()} {faker.last_name()}"
        photo = draw_photo(name, rng.choice(_PHOTO_COLORS))
        photo_id = await store_image(session, photo, name="photo.png", uploaded_by=user.id)
        people.append(_Person(user.id, name, photo_id))
        await _seed_social_links(session, user.id, link_type_ids, rng=rng)
    return people


async def _seed_social_links(
    session: AsyncSession,
    user_id: int,
    link_type_ids: dict[str, int],
    *,
    rng: random.Random,
) -> None:
    """Adds up to four links to a user. The last one waits for approval."""
    link_types: Final = rng.sample(list(link_type_ids), rng.randint(0, 4))
    for index, link_type in enumerate(link_types, start=1):
        _ = await add_revision(
            session,
            SOCIAL_LINK,
            await add_identity(session, SOCIAL_LINK, user_id=user_id),
            state=RevisionState.APPROVED if index < len(link_types) else RevisionState.PENDING,
            action=RevisionAction.CREATED,
            created_by=user_id,
            content=RevisionContent(
                fields=SocialLinkFields(
                    social_link_type_id=link_type_ids[link_type],
                    url=f"https://example.com/{link_type.lower()}/{user_id}",
                ),
            ),
        )


async def _seed_contributors(
    session: AsyncSession,
    event_id: int,
    start_date: date,
    people: list[_Person],
    *,
    rng: random.Random,
    fakers_by_language: dict[ContentLanguageTag, Faker],
) -> list[int]:
    """Makes about a third of the people team members of an event, and the others speakers. One speaker still waits for
    approval, and another one has changed their approved profile. The last speaker has no public date.
    Returns the IDs of the approved speakers.
    """
    speaker_ids: Final[list[int]] = []
    shuffled: Final = rng.sample(people, len(people))
    num_team_members: Final = len(people) // 3
    for index, person in enumerate(shuffled):
        is_team_member = index < num_team_members
        is_waiting = index == num_team_members
        contributor_id = await add_identity(
            session,
            EVENT_CONTRIBUTOR,
            user_id=person.user_id,
            event_id=event_id,
            kind=ContributorKind.TEAM_MEMBER if is_team_member else ContributorKind.SPEAKER,
        )
        await seed_translated_content(
            session,
            EVENT_CONTRIBUTOR,
            contributor_id,
            fields=EventContributorFields(name=person.name, photo_id=person.photo_id),
            translations={
                language: EventContributorTranslationFields(
                    short_bio=", ".join(faker.job() for _ in range(2)),
                    bio=faker.paragraph(nb_sentences=6),
                )
                for language, faker in fakers_by_language.items()
            },
            columns={"copied_from": None},
            state=RevisionState.PENDING if is_waiting else RevisionState.APPROVED,
        )
        if not is_team_member and not is_waiting:
            speaker_ids.append(contributor_id)
        if not is_waiting and index < len(shuffled) - 1:
            _ = await add_revision(
                session,
                CONTRIBUTOR_RELEASE,
                contributor_id,
                state=RevisionState.PUBLISHED,
                action=RevisionAction.CREATED,
                created_by=None,
                content=RevisionContent(
                    fields=ContributorReleaseFields(
                        # People are announced in groups.
                        visible_from=_date_to_datetime(start_date - timedelta(days=rng.choice([60, 45, 30]))),
                    ),
                ),
            )
        if index == num_team_members + 1:
            _ = await add_revision(
                session,
                EVENT_CONTRIBUTOR,
                contributor_id,
                state=RevisionState.PENDING,
                action=RevisionAction.EDITED,
                created_by=person.user_id,
                content=RevisionContent(
                    fields=EventContributorFields(name=f"{person.name} (geändert)", photo_id=person.photo_id),
                    children={"translation": []},
                    columns={"copied_from": None},
                ),
            )
    return speaker_ids


async def _seed_global_values(session: AsyncSession) -> None:
    await seed_translated_content(
        session,
        GLOBAL_VALUE,
        GlobalKey.FOOTER_TEXT,
        fields=GlobalValueFields(),
        translations={
            "de": GlobalValueTranslationFields(
                value=(
                    "TECH STREAM CONFERENCE – Online-Konferenz mit Vorträgen aus den "
                    + "Bereichen Programmierung, Maker-Szene und Spieleentwicklung"
                ),
            ),
            "en": GlobalValueTranslationFields(
                value=(
                    "TECH STREAM CONFERENCE – Online conference with talks on "
                    + "programming, the maker scene and game development"
                ),
            ),
        },
    )


async def _seed_static_pages(session: AsyncSession) -> None:
    for kind, name in [(StaticPageKind.IMPRINT, "imprint"), (StaticPageKind.PRIVACY_POLICY, "privacy-policy")]:
        await seed_translated_content(
            session,
            STATIC_PAGE,
            kind,
            fields=StaticPageFields(),
            translations=static_page_translations(name),
        )


def _date_to_datetime(date: date) -> datetime:
    return datetime(
        date.year,
        date.month,
        date.day,
        tzinfo=UTC,
    )


def _random_date_before(
    rng: random.Random,
    before: date,
    *,
    window_start: date,
    prefer_min_days: int,
    prefer_max_days: int,
) -> date | None:
    """Return a random date in [window_start, before - 1].

    Prefers the sub-window [before - prefer_max_days, before - prefer_min_days];
    falls back to the full [window_start, before - 1] if the preferred window
    does not fit. Returns None only when window_start >= before.
    """
    hard_latest = before - timedelta(days=1)
    if window_start > hard_latest:
        return None
    soft_earliest = max(window_start, before - timedelta(days=prefer_max_days))
    soft_latest = min(hard_latest, before - timedelta(days=prefer_min_days))
    if soft_earliest <= soft_latest:
        return soft_earliest + timedelta(days=rng.randint(0, (soft_latest - soft_earliest).days))
    # Preferred window too tight; use the full available window.
    return window_start + timedelta(days=rng.randint(0, (hard_latest - window_start).days))


def _optional_datetime_before(
    rng: random.Random,
    before: date,
    window_start: date,
    condition: bool,
    prefer_min_days: int,
    prefer_max_days: int,
) -> datetime | None:
    if not condition:
        return None
    d = _random_date_before(
        rng,
        before,
        window_start=window_start,
        prefer_min_days=prefer_min_days,
        prefer_max_days=prefer_max_days,
    )
    return _date_to_datetime(d) if d else None


async def _seed_events_data(
    session: AsyncSession,
    *,
    rng: random.Random,
    fakers_by_language: dict[ContentLanguageTag, Faker],
) -> list[tuple[int, date]]:
    """Returns the IDs and the start dates of the events in the order of `_EVENTS`."""
    events: Final[list[tuple[int, date]]] = []
    # All milestone dates for event N must not precede the end of event N-1.
    # Initialize to a sentinel that imposes no constraint on the first event.
    prev_end_date = date(_EVENTS[0].year - 1, 12, 31)

    old_events: Final = [event.fields for event in OldWebsiteData.read(OLD_WEBSITE_DIRECTORY).events]

    for event_spec in _EVENTS:
        year = event_spec.year
        # In years with an event of the old website, the made-up events come later.
        prev_end_date = max([
            prev_end_date,
            *(old_event.end_date for old_event in old_events if old_event.start_date.year <= year),
        ])

        # Start date: pick a spring/summer/autumn date after the previous event ended.
        earliest_start = max(date(year, 3, 1), prev_end_date + timedelta(days=1))
        latest_start = date(year, 10, 25)
        if earliest_start > latest_start:
            latest_start = earliest_start
        start_date = earliest_start + timedelta(days=rng.randint(0, (latest_start - earliest_start).days))
        end_date = start_date + timedelta(days=rng.randint(1, 2))

        # All milestone dates must fall in [`prev_end_date`, `start_date`).
        publish_date = _random_date_before(
            rng,
            start_date,
            window_start=prev_end_date,
            prefer_min_days=90,
            prefer_max_days=150,
        )
        publish_datetime = _date_to_datetime(publish_date) if publish_date else None

        has_call_for_papers = rng.random() > 0.2
        call_for_papers_start_date = (
            _random_date_before(
                rng,
                start_date,
                window_start=prev_end_date,
                prefer_min_days=150,
                prefer_max_days=180,
            )
            if has_call_for_papers
            else None
        )
        # `call_for_papers_end` must come after `call_for_papers_start`, so use it as the `window_start`.
        call_for_papers_end_date = (
            _random_date_before(
                rng,
                start_date,
                window_start=call_for_papers_start_date + timedelta(days=1),
                prefer_min_days=30,
                prefer_max_days=60,
            )
            if call_for_papers_start_date is not None
            else None
        )
        call_for_papers_start_datetime = (
            _date_to_datetime(call_for_papers_start_date) if call_for_papers_start_date else None
        )
        call_for_papers_end_datetime = _date_to_datetime(call_for_papers_end_date) if call_for_papers_end_date else None

        spotlight = _optional_datetime_before(
            rng,
            start_date,
            window_start=prev_end_date,
            condition=rng.random() > 0.4,
            prefer_min_days=14,
            prefer_max_days=30,
        )
        schedule_visible = _optional_datetime_before(
            rng,
            start_date,
            window_start=prev_end_date,
            condition=rng.random() > 0.3,
            prefer_min_days=7,
            prefer_max_days=21,
        )

        fields = EventFields(
            start_date=start_date,
            end_date=end_date,
            discord_url="https://discord.gg/techstream" if rng.random() > 0.3 else None,
            twitch_url="https://twitch.tv/techstream" if rng.random() > 0.4 else None,
            youtube_channel_url="https://youtube.com/@techstreamconference" if rng.random() > 0.3 else None,
            publish_date=publish_datetime,
            call_for_papers_start=call_for_papers_start_datetime,
            call_for_papers_end=call_for_papers_end_datetime,
            frontpage_spotlight_date=spotlight,
            schedule_visible_from=schedule_visible,
        )
        translations: dict[ContentLanguageTag, EventTranslationFields] = {}
        for language in event_spec.languages:
            faker = fakers_by_language[language]

            title = f"{_CONFERENCE_NAME} {year}"
            has_trailer = rng.random() > 0.5
            has_subtitles = has_trailer and rng.random() > 0.5
            translations[language] = EventTranslationFields(
                title=title,
                subtitle=faker.sentence(nb_words=6).rstrip("."),
                description_headline=faker.sentence(nb_words=4).rstrip("."),
                description=faker.paragraph(nb_sentences=5),
                presskit_id=(
                    await _store(session, "presskit.zip", create_presskit(title)) if rng.random() > 0.5 else None
                ),
                trailer_id=await _store(session, "trailer.mp4", MADE_UP_TRAILER) if has_trailer else None,
                trailer_poster_id=(
                    await store_image(session, draw_poster(title), name="poster.png", uploaded_by=None)
                    if has_trailer
                    else None
                ),
                trailer_subtitles_id=(
                    await _store(session, "captions.vtt", create_captions(title)) if has_subtitles else None
                ),
            )

        event_id = await add_identity(session, EVENT)
        events.append((event_id, start_date))
        _ = await add_event_revision(
            session,
            event_id,
            fields,
            translations,
            state=RevisionState.PUBLISHED,
            action=RevisionAction.CREATED,
            created_by=None,
        )

        prev_end_date = end_date

    return events


async def _seed_supporters(
    session: AsyncSession,
    entity: VersionedEntity,
    event_id: int,
    start_date: date,
    *,
    rng: random.Random,
    fakers_by_language: dict[ContentLanguageTag, Faker],
) -> None:
    """Adds sponsors or media partners to an event, some of them with an extra logo for the dark theme. The last one has
    no publish date.
    """
    count: Final = rng.randint(2, 5)
    for index in range(count):
        name = fakers_by_language["en"].company()
        logo_id = await store_image(session, draw_logo(name, "#1d4ed8"), name="logo.png", uploaded_by=None)
        dark_logo_id = (
            await store_image(session, draw_logo(name, "#fde047"), name="dark-logo.png", uploaded_by=None)
            if index % 2 == 0
            else None
        )
        has_copyright = rng.random() > 0.5
        await seed_translated_content(
            session,
            entity,
            await add_identity(session, entity, event_id=event_id),
            fields=SupporterFields(
                name=name,
                url=f"https://example.com/{entity.name}/{index + 1}",
                logo_id=logo_id,
                dark_logo_id=dark_logo_id,
                visible_from=(
                    _date_to_datetime(start_date - timedelta(days=rng.choice([60, 45, 30])))
                    if index < count - 1
                    else None
                ),
                position=index,
            ),
            translations={
                language: SupporterTranslationFields(
                    alternative_text=f"{_LOGO_LABELS[language]} {name}",
                    copyright=f"© {name}. {faker.sentence(nb_words=4)}" if has_copyright else None,
                )
                for language, faker in fakers_by_language.items()
            },
        )


async def _store(session: AsyncSession, name: str, content: bytes) -> UUID:
    return await store_file(session, io.BytesIO(content), name=name, uploaded_by=None)
