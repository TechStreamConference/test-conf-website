"""Writes the exported data of the old website into a database without any events."""

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Final
from typing import final
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from backend.config import DEVELOPMENT_DATA_ENVIRONMENTS
from backend.config import SETTINGS
from backend.content_languages import SUPPORTED_DISPLAY_LANGUAGES
from backend.events import add_event_revision
from backend.files import store_file
from backend.files import store_image
from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import CONTRIBUTOR_RELEASE
from backend.models.tables import EVENT
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SOCIAL_LINK
from backend.models.tables import SOCIAL_LINK_TYPE
from backend.models.tables import SPONSOR
from backend.models.tables import TAG
from backend.models.tables import TALK_DURATION
from backend.models.tables import ContributorKind
from backend.models.tables import ContributorReleaseFields
from backend.models.tables import EventContributorFields
from backend.models.tables import EventTranslationFields
from backend.models.tables import SocialLinkFields
from backend.models.tables import SupporterFields
from backend.models.tables import TalkDurationFields
from backend.models.tables import User
from backend.old_website.data import DRAWN_IMAGE
from backend.old_website.data import EVENT_FILES_DIRECTORY_NAME
from backend.old_website.data import IMAGES_DIRECTORY_NAME
from backend.old_website.data import OLD_LANGUAGE
from backend.old_website.data import OldContributor
from backend.old_website.data import OldEvent
from backend.old_website.data import OldEventTranslation
from backend.old_website.data import OldPanel
from backend.old_website.data import OldSupporter
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.recordings import set_recording
from backend.revisions import AllowedGaps
from backend.revisions import RevisionContent
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.schedules import TalkEntry
from backend.schedules import add_schedule_revision
from backend.seed.content import seed_translated_content
from backend.seed.images import draw_logo
from backend.seed.images import draw_photo
from backend.talks import Panel
from backend.talks import Talk
from backend.talks import TalkContent
from backend.talks import add_talk
from backend.versioned_entities import VersionedEntity
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

_PHOTO_COLOR = "#0f766e"
_LOGO_COLOR = "#1d4ed8"
_DARK_LOGO_COLOR = "#fde047"

# Old content may lack the texts in all other languages.
_OLD_TEXT_GAPS: AllowedGaps = MappingProxyType(
    {"translation": frozenset((language,) for language in SUPPORTED_DISPLAY_LANGUAGES - {OLD_LANGUAGE})},
)
# Some old talks have no possible durations, too.
_OLD_TALK_GAPS: AllowedGaps = MappingProxyType({**_OLD_TEXT_GAPS, "possible_duration": frozenset()})


@final
class DatabaseNotEmptyError(Exception):
    """The database already has events, tags or talk durations, so the import could add them a second time."""


@final
class AnonymizedDataError(Exception):
    """Made-up people must only be imported into databases that may contain development data."""


@final
class MissingFilesError(Exception):
    """The directory lacks images or files of events that the data file names."""


@final
class UnknownSocialLinkTypeError(Exception):
    """The database has no type of links with the name that the data file uses."""


async def import_old_website(session: AsyncSession, directory: Path) -> None:
    """Adds the exported data of the old website, without committing it.

    All content is public or approved. It may lack English texts, and talks may lack possible durations. Everything else
    is checked in the same way as new content. The people get users without accounts.

    Raises `AnonymizedDataError`, `MissingFilesError`, `DatabaseNotEmptyError` or `UnknownSocialLinkTypeError` before
    anything is written.

    @param directory: A directory with the format of `backend.old_website.data`.
    """
    data: Final = OldWebsiteData.read(directory)
    if data.anonymized and SETTINGS.environment not in DEVELOPMENT_DATA_ENVIRONMENTS:
        raise AnonymizedDataError("The data is anonymized, so it can only be imported for development.")
    missing_files: Final = data.missing_files(directory)
    if missing_files:
        message = f"The directory `{directory}` lacks the files {[str(path) for path in missing_files]}."
        raise MissingFilesError(message)
    for entity in (EVENT, TAG, TALK_DURATION):
        if await session.scalar(sa.select(sa.exists().select_from(entity.identities))):
            message = f"The database already has entities of the kind `{entity.name}`."
            raise DatabaseNotEmptyError(message)
    link_type_ids: Final = await _fetch_link_type_ids(session)
    unknown_types: Final = {link.type_name for person in data.people for link in person.social_links} - set(
        link_type_ids
    )
    if unknown_types:
        message = f"The database has no types of links with the names {sorted(unknown_types)}."
        raise UnknownSocialLinkTypeError(message)
    await _Importer(session, directory, link_type_ids).run(data)


async def _fetch_link_type_ids(session: AsyncSession) -> dict[str, int]:
    """The IDs of the types of links by their name."""
    types: Final = SOCIAL_LINK_TYPE.default_view
    result: Final = await session.execute(sa.select(types.c.name, types.c[SOCIAL_LINK_TYPE.identity_column.name]))
    return {row[0]: row[1] for row in result}


@final
class _Importer:
    """Remembers which IDs the objects of the data file got in the database."""

    def __init__(self, session: AsyncSession, directory: Path, link_type_ids: Mapping[str, int]) -> None:
        self._session: Final = session
        self._directory: Final = directory
        self._link_type_ids: Final = link_type_ids
        # By their key in the data file, and the durations by their minutes.
        self._tag_ids: Final[dict[int, int]] = {}
        self._user_ids: Final[dict[int, int]] = {}
        self._duration_ids: Final[dict[int, int]] = {}
        # The stored files of events by their name, since several languages can use the same file.
        self._event_file_ids: Final[dict[str, UUID]] = {}
        # By their content, so that an image that is used at several events is stored only once.
        self._image_ids: Final[dict[bytes, UUID]] = {}

    async def run(self, data: OldWebsiteData) -> None:
        for tag in data.tags:
            tag_id = await add_identity(self._session, TAG)
            await self._add_translated(TAG, tag_id, tag.fields, tag.translations)
            self._tag_ids[tag.key] = tag_id
        for minutes in data.talk_durations:
            duration_id = await add_identity(self._session, TALK_DURATION, minutes=minutes)
            await self._add(TALK_DURATION, duration_id, TalkDurationFields())
            self._duration_ids[minutes] = duration_id
        for person in data.people:
            user_id = await self._add_user()
            for link in person.social_links:
                link_id = await add_identity(self._session, SOCIAL_LINK, user_id=user_id)
                await self._add(
                    SOCIAL_LINK,
                    link_id,
                    SocialLinkFields(social_link_type_id=self._link_type_ids[link.type_name], url=link.url),
                    state=RevisionState.APPROVED,
                )
            self._user_ids[person.key] = user_id
        for event in data.events:
            await self._add_event(event)

    async def _add_event(self, event: OldEvent) -> None:
        event_id: Final = await add_identity(self._session, EVENT)
        _ = await add_event_revision(
            self._session,
            event_id,
            event.fields,
            {language: await self._event_translation(texts) for language, texts in event.translations.items()},
            state=RevisionState.PUBLISHED,
            action=RevisionAction.CREATED,
            created_by=None,
            allowed_gaps=_OLD_TEXT_GAPS,
        )
        for entity, supporters in ((SPONSOR, event.sponsors), (MEDIA_PARTNER, event.media_partners)):
            for position, supporter in enumerate(supporters):
                await self._add_supporter(entity, event_id, supporter, position)
        for team_member in event.team_members:
            _ = await self._add_contributor(event_id, ContributorKind.TEAM_MEMBER, team_member)
        speaker_ids: Final[dict[int, int]] = {}
        for speaker in event.speakers:
            speaker_ids[speaker.person] = await self._add_contributor(event_id, ContributorKind.SPEAKER, speaker)
        talk_ids: Final[dict[int, int]] = {}
        for talk in event.talks:
            talk_ids[talk.key] = await self._add_talk(event_id, talk, speaker_ids)
        if event.schedule:
            _ = await add_schedule_revision(
                self._session,
                event_id,
                [
                    entry.model_copy(update={"talk_id": talk_ids[entry.talk_id]})
                    if isinstance(entry, TalkEntry)
                    else entry
                    for entry in event.schedule
                ],
                state=RevisionState.PUBLISHED,
                action=RevisionAction.CREATED,
                created_by=None,
            )

    async def _add_talk(self, event_id: int, talk: OldTalk | OldPanel, speaker_ids: Mapping[int, int]) -> int:
        tag_ids: Final = frozenset(self._tag_ids[tag] for tag in talk.tags)
        duration_ids: Final = frozenset(self._duration_ids[minutes] for minutes in talk.possible_durations)
        content: TalkContent
        match talk:
            case OldTalk():
                content = Talk(
                    translations=talk.translations,
                    notes=None,
                    tag_ids=tag_ids,
                    duration_ids=duration_ids,
                    presenters=[speaker_ids[person] for person in talk.presenters],
                )
            case OldPanel():
                content = Panel(
                    translations=talk.translations,
                    notes=None,
                    tag_ids=tag_ids,
                    duration_ids=duration_ids,
                    moderators=[speaker_ids[person] for person in talk.moderators],
                    panelists=[speaker_ids[person] for person in talk.panelists],
                )
        talk_id: Final = await add_talk(
            self._session,
            event_id,
            content,
            state=RevisionState.APPROVED,
            created_by=None,
            allowed_gaps=_OLD_TALK_GAPS,
        )
        if talk.recording_url is not None:
            _ = await set_recording(
                self._session,
                talk_id,
                talk.recording_url,
                action=RevisionAction.CREATED,
                created_by=None,
            )
        return talk_id

    async def _add_contributor(self, event_id: int, kind: ContributorKind, contributor: OldContributor) -> int:
        contributor_id: Final = await add_identity(
            self._session,
            EVENT_CONTRIBUTOR,
            user_id=self._user_ids[contributor.person],
            event_id=event_id,
            kind=kind,
        )
        photo: Final = (
            draw_photo(contributor.name, _PHOTO_COLOR)
            if contributor.photo == DRAWN_IMAGE
            else self._read_image(contributor.photo)
        )
        await self._add_translated(
            EVENT_CONTRIBUTOR,
            contributor_id,
            EventContributorFields(
                name=contributor.name,
                photo_id=await self._store_image(photo, contributor.photo),
            ),
            contributor.translations,
            columns={"copied_from": None},
            state=RevisionState.APPROVED,
        )
        await self._add(
            CONTRIBUTOR_RELEASE,
            contributor_id,
            ContributorReleaseFields(visible_from=contributor.visible_from),
        )
        return contributor_id

    async def _add_supporter(
        self,
        entity: VersionedEntity,
        event_id: int,
        supporter: OldSupporter,
        position: int,
    ) -> None:
        await self._add_translated(
            entity,
            await add_identity(self._session, entity, event_id=event_id),
            SupporterFields(
                name=supporter.name,
                url=supporter.url,
                logo_id=await self._store_logo(supporter.name, supporter.logo, _LOGO_COLOR),
                dark_logo_id=(
                    None
                    if supporter.dark_logo is None
                    else await self._store_logo(supporter.name, supporter.dark_logo, _DARK_LOGO_COLOR)
                ),
                visible_from=supporter.visible_from,
                position=position,
            ),
            supporter.translations,
        )

    async def _add_user(self) -> int:
        user: Final = User()
        self._session.add(user)
        await self._session.flush()
        if user.id is None:
            raise RuntimeError("A flushed user always has an ID.")
        return user.id

    async def _store_logo(self, name: str, image_name: str, color: str) -> UUID:
        logo: Final = draw_logo(name, color) if image_name == DRAWN_IMAGE else self._read_image(image_name)
        return await self._store_image(logo, image_name)

    async def _store_image(self, image: bytes, name: str) -> UUID:
        if image not in self._image_ids:
            self._image_ids[image] = await store_image(self._session, image, name=name, uploaded_by=None)
        return self._image_ids[image]

    def _read_image(self, image_name: str) -> bytes:
        return (self._directory / IMAGES_DIRECTORY_NAME / image_name).read_bytes()

    async def _event_translation(self, texts: OldEventTranslation) -> EventTranslationFields:
        return EventTranslationFields(
            title=texts.title,
            subtitle=texts.subtitle,
            presskit_id=await self._store_event_file(texts.presskit),
            trailer_id=await self._store_event_file(texts.trailer),
            trailer_poster_id=await self._store_event_file(texts.trailer_poster, is_image=True),
            trailer_subtitles_id=await self._store_event_file(texts.trailer_subtitles),
            description_headline=texts.description_headline,
            description=texts.description,
        )

    async def _store_event_file(self, name: str | None, *, is_image: bool = False) -> UUID | None:
        if name is None:
            return None
        if name not in self._event_file_ids:
            path: Final = self._directory / EVENT_FILES_DIRECTORY_NAME / name
            if is_image:
                file_id = await self._store_image(path.read_bytes(), name)
            else:
                with path.open("rb") as file:
                    file_id = await store_file(self._session, file, name=name, uploaded_by=None)
            self._event_file_ids[name] = file_id
        return self._event_file_ids[name]

    async def _add(
        self,
        entity: VersionedEntity,
        identity: int,
        fields: BaseModel,
        *,
        state: RevisionState = RevisionState.PUBLISHED,
    ) -> None:
        _ = await add_revision(
            self._session,
            entity,
            identity,
            state=state,
            action=RevisionAction.CREATED,
            created_by=None,
            content=RevisionContent(fields=fields),
        )

    async def _add_translated(
        self,
        entity: VersionedEntity,
        identity: int,
        fields: BaseModel,
        translations: Mapping[ContentLanguageTag, BaseModel],
        *,
        columns: Mapping[str, object] = MappingProxyType({}),
        state: RevisionState = RevisionState.PUBLISHED,
    ) -> None:
        await seed_translated_content(
            self._session,
            entity,
            identity,
            fields=fields,
            translations=translations,
            columns=columns,
            state=state,
            allowed_gaps=_OLD_TEXT_GAPS,
        )
