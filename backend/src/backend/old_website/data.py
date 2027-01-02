"""The format of the exported data of the old website: one JSON file, a directory with images, and a directory with the
press kits and trailers of events.

Keys, such as `key` of a tag, only connect the objects of the file. They don't become IDs in the database.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Annotated
from typing import Final
from typing import Literal
from typing import Self
from typing import final

from pydantic import AfterValidator
from pydantic import AwareDatetime
from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import StringConstraints
from pydantic import model_validator

from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import EventFields
from backend.models.tables import SupporterTranslationFields
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkFormat
from backend.models.tables import TalkTranslationFields
from backend.models.tables import WebUrl
from backend.schedules import ScheduleEntry
from backend.schedules import TalkEntry

DATA_FILE_NAME = "data.json"
IMAGES_DIRECTORY_NAME = "images"
EVENT_FILES_DIRECTORY_NAME = "files"

# Stands for an image that the import draws, instead of the name of a file.
DRAWN_IMAGE = "drawn"

# Without path separators, the name of a file can't lead out of its directory.
_FILE_NAME_PATTERN = r"[A-Za-z0-9_-]+\.[a-z0-9]+"

# The name of a file in the directory with the images, or `DRAWN_IMAGE`.
ImageName = Annotated[str, StringConstraints(pattern=rf"^({DRAWN_IMAGE}|{_FILE_NAME_PATTERN})$")]

# The names of files in the directory with the files of events.
PressKitName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]+\.zip$")]
TrailerName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]+\.mp4$")]
TrailerPosterName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]+\.(gif|jpeg|jpg|png|webp)$")]
TrailerSubtitlesName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]+\.vtt$")]

# The language that all content of the old website has.
OLD_LANGUAGE = "de"


def _require_old_language[Fields: BaseModel](
    translations: dict[ContentLanguageTag, Fields],
) -> dict[ContentLanguageTag, Fields]:
    if OLD_LANGUAGE not in translations:
        message: Final = f"The texts in the language `{OLD_LANGUAGE}` are missing."
        raise ValueError(message)
    return translations


# The texts by language. Unlike new content, old content may lack all languages except for German.
type Translations[Fields: BaseModel] = Annotated[
    dict[ContentLanguageTag, Fields],
    AfterValidator(_require_old_language),
]


class _OldData(BaseModel):
    model_config = ConfigDict(extra="forbid")


@final
class OldTag(_OldData):
    key: int
    fields: TagFields
    translations: Translations[TagTranslationFields]


@final
class OldSocialLink(_OldData):
    # The name of a type of links in the database, such as `GitHub`.
    type_name: str
    url: WebUrl


@final
class OldPerson(_OldData):
    key: int
    social_links: list[OldSocialLink]


@final
class OldContributor(_OldData):
    """The approved profile of a speaker or team member for one event."""

    person: int
    name: str
    photo: ImageName
    visible_from: AwareDatetime
    translations: Translations[EventContributorTranslationFields]


@final
class OldSupporter(_OldData):
    """A sponsor or a media partner."""

    name: str
    url: WebUrl
    logo: ImageName
    dark_logo: ImageName | None
    visible_from: AwareDatetime
    translations: Translations[SupporterTranslationFields]


class _OldTalkBase(_OldData):
    key: int
    translations: Translations[TalkTranslationFields]
    tags: Annotated[list[int], Field(min_length=1)]
    # In minutes.
    possible_durations: list[int]
    recording_url: WebUrl | None


@final
class OldTalk(_OldTalkBase):
    format: Literal[TalkFormat.TALK] = TalkFormat.TALK
    # The keys of people who are speakers of the event.
    presenters: Annotated[list[int], Field(min_length=1)]

    @property
    def people(self) -> list[int]:
        return self.presenters


@final
class OldPanel(_OldTalkBase):
    format: Literal[TalkFormat.PANEL] = TalkFormat.PANEL
    # The keys of people who are speakers of the event.
    moderators: list[int]
    panelists: list[int]

    @property
    def people(self) -> list[int]:
        return [*self.moderators, *self.panelists]


@final
class OldEventTranslation(_OldData):
    title: str
    subtitle: str
    presskit: PressKitName | None
    trailer: TrailerName | None
    # An image that is shown before the trailer starts.
    trailer_poster: TrailerPosterName | None
    trailer_subtitles: TrailerSubtitlesName | None
    description_headline: str
    description: str

    @property
    def file_names(self) -> set[str]:
        names: Final = (self.presskit, self.trailer, self.trailer_poster, self.trailer_subtitles)
        return {name for name in names if name is not None}


@final
class OldEvent(_OldData):
    fields: EventFields
    translations: Translations[OldEventTranslation]
    # In the display order.
    sponsors: list[OldSupporter]
    media_partners: list[OldSupporter]
    speakers: list[OldContributor]
    team_members: list[OldContributor]
    talks: list[Annotated[OldTalk | OldPanel, Field(discriminator="format")]]
    # `talk_id` of an entry is the key of a talk.
    schedule: list[ScheduleEntry]


def _duplicates(keys: list[int]) -> list[int]:
    return sorted({key for key in keys if keys.count(key) > 1})


@final
class OldWebsiteData(_OldData):
    # Whether everything about people is made up. Such data must never get into production.
    anonymized: bool = False
    tags: list[OldTag]
    # In minutes.
    talk_durations: list[int]
    people: list[OldPerson]
    events: list[OldEvent]

    def _problems(self) -> Iterator[str]:
        """What is wrong with the references between the objects."""
        tags: Final = [tag.key for tag in self.tags]
        people: Final = [person.key for person in self.people]
        for name, keys in [("tags", tags), ("people", people), ("talk durations", self.talk_durations)]:
            if duplicates := _duplicates(keys):
                yield f"The {name} {duplicates} exist more than once."
        for event in self.events:
            start = event.fields.start_date
            speakers = [speaker.person for speaker in event.speakers]
            team_members = [team_member.person for team_member in event.team_members]
            talks = [talk.key for talk in event.talks]
            for name, keys in [("speakers", speakers), ("team members", team_members), ("talks", talks)]:
                if duplicates := _duplicates(keys):
                    yield f"The event at {start} has the {name} {duplicates} more than once."
            if unknown_people := sorted({*speakers, *team_members} - set(people)):
                yield f"The event at {start} has the unknown people {unknown_people}."
            for talk in event.talks:
                if unknown_speakers := sorted(set(talk.people) - set(speakers)):
                    yield f"The people {unknown_speakers} of the talk {talk.key} are not speakers of the event."
                if unknown_tags := sorted(set(talk.tags) - set(tags)):
                    yield f"The talk {talk.key} has the unknown tags {unknown_tags}."
                if unknown_durations := sorted(set(talk.possible_durations) - set(self.talk_durations)):
                    yield f"The talk {talk.key} has the unknown durations {unknown_durations}."
            scheduled = {entry.talk_id for entry in event.schedule if isinstance(entry, TalkEntry)}
            if unknown_talks := sorted(scheduled - set(talks)):
                yield f"The schedule of the event at {start} has the unknown talks {unknown_talks}."

    @model_validator(mode="after")
    def _require_valid_references(self) -> Self:
        problems: Final = list(self._problems())
        if problems:
            raise ValueError(" ".join(problems))
        return self

    @property
    def image_names(self) -> frozenset[str]:
        """The names of all files that the directory with the images needs."""
        names: Final[set[str]] = set()
        for event in self.events:
            names.update(contributor.photo for contributor in [*event.speakers, *event.team_members])
            for supporter in [*event.sponsors, *event.media_partners]:
                names.add(supporter.logo)
                if supporter.dark_logo is not None:
                    names.add(supporter.dark_logo)
        return frozenset(names - {DRAWN_IMAGE})

    @property
    def event_file_names(self) -> frozenset[str]:
        """The names of all files that the directory with the files of events needs."""
        return frozenset(
            name for event in self.events for texts in event.translations.values() for name in texts.file_names
        )

    def missing_files(self, directory: Path) -> list[Path]:
        """The images and the files of events that don't exist, relative to the directory with the exported data."""
        needed: Final = [
            *(Path(IMAGES_DIRECTORY_NAME, name) for name in sorted(self.image_names)),
            *(Path(EVENT_FILES_DIRECTORY_NAME, name) for name in sorted(self.event_file_names)),
        ]
        return [path for path in needed if not (directory / path).is_file()]

    @classmethod
    def read(cls, directory: Path) -> Self:
        """Reads the data file of a directory with exported data."""
        return cls.model_validate_json((directory / DATA_FILE_NAME).read_bytes())

    def write(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        _ = (directory / DATA_FILE_NAME).write_text(self.model_dump_json(indent=2) + "\n", encoding="utf-8")
