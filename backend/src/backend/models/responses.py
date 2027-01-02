from datetime import date
from datetime import datetime
from typing import Annotated
from typing import Literal
from typing import Optional
from typing import final
from uuid import UUID

from pydantic import BaseModel
from pydantic import ConfigDict
from pydantic import Field
from pydantic import model_validator
from pydantic.alias_generators import to_camel

from backend.locales import Bcp47Locale
from backend.models.content_language_types import ContentLanguageTag
from backend.models.dependency_status import DependencyStatus
from backend.models.tables import ScheduleEntryKind
from backend.models.tables import TalkFormat
from backend.timezones import IanaTimezone

# class name should include the api version since the typescript generator uses the same name.
# This could lead to confusion within the frontend once a second api version gets introduced.


class ApiResponseModel(BaseModel):
    """
    Base class for all API response models (success and error alike).

    Exposes fields as camelCase to the frontend while keeping snake_case field
    names in Python code.
    """

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_name=True,
        serialize_by_alias=True,
        field_title_generator=lambda name, info: name.replace("_", " ").title(),
    )


@final
class ContentLanguageV1(ApiResponseModel):
    language_tag: ContentLanguageTag
    # The name of the language in the language itself, e.g. `日本語` for `ja`.
    name: str


@final
class LanguageDetailsV1(ApiResponseModel):
    # Sorted by language tag.
    available_languages: list[ContentLanguageV1]
    language_tag: ContentLanguageTag
    is_language_fallback: bool


@final
class UnsupportedLanguageTagResponseV1(ApiResponseModel):
    detail: Literal["Unsupported language tag."] = "Unsupported language tag."


@final
class RequestValidationErrorV1(ApiResponseModel):
    loc: list[str | int]
    msg: str
    type: str
    # Only present for some errors.
    input: Optional[object] = None
    ctx: dict[str, object] = Field(default_factory=dict)


@final
class RequestValidationErrorResponseV1(ApiResponseModel):
    """
    FastAPI’s response to a request whose parameters don’t match their types.

    Mirrors FastAPI’s `HTTPValidationError`, which has no public Pydantic model. Routes
    that document their own `422` response list it alongside theirs.
    """

    detail: list[RequestValidationErrorV1]


@final
class EventSummaryV1(ApiResponseModel):
    """The basic data of a public event, which is enough to link to it."""

    id: int
    year: int = Field(description="The year in which the event starts.")
    sequence_number: int = Field(
        description=(
            "The number of the event in its year. It never changes while the event stays in this year. The numbers can "
            + "have gaps, and they don't follow the order of the start dates."
        ),
    )
    title: str
    language_tag: ContentLanguageTag = Field(
        description="The language of the title. It can differ from the language of the other global values.",
    )
    start_date: date
    end_date: date


@final
class GlobalsResponseV1(ApiResponseModel):
    footer_text: str
    language_details: LanguageDetailsV1
    events: list[EventSummaryV1] = Field(description="All public events, sorted by their start date.")


@final
class GlobalsNotFoundResponseV1(ApiResponseModel):
    detail: Literal["Global values not found in the database."] = "Global values not found in the database."


@final
class HealthResponseV1(ApiResponseModel):
    """Liveness of the backend process, regardless of its dependencies."""

    status: Literal[DependencyStatus.UP] = Field(
        default=DependencyStatus.UP,
        description="Always `up`, since the backend can only respond while it is running.",
    )


@final
class DependencyStatusesV1(ApiResponseModel):
    """Status of each dependency of the backend."""

    database: DependencyStatus = Field(
        description="Whether the PostgreSQL database answers a query.",
    )
    identity_provider: DependencyStatus = Field(
        description="Whether ZITADEL serves its OpenID Connect discovery document, which every login starts with.",
    )


@final
class DependencyHealthResponseV1(ApiResponseModel):
    """Status of the backend's dependencies."""

    status: DependencyStatus = Field(
        description="`up` if and only if all dependencies are up.",
    )
    dependencies: DependencyStatusesV1 = Field(
        description="Status of each dependency.",
    )


@final
class InternalServerErrorResponseV1(ApiResponseModel):
    detail: Literal["Internal server error."] = "Internal server error."


@final
class ImprintResponseV1(ApiResponseModel):
    content: str
    language_details: LanguageDetailsV1


@final
class ImprintPageContentNotFoundResponseV1(ApiResponseModel):
    detail: Literal["Imprint page not found in the database."] = "Imprint page not found in the database."


@final
class PrivacyPolicyResponseV1(ApiResponseModel):
    """The privacy policy in one language."""

    content: str = Field(description="The text of the page as Markdown.")
    language_details: LanguageDetailsV1


@final
class PrivacyPolicyNotFoundResponseV1(ApiResponseModel):
    detail: Literal["Privacy policy not found in the database."] = "Privacy policy not found in the database."


@final
class ImageVariantV1(ApiResponseModel):
    """An image in one size."""

    url: str = Field(description="The address of the WebP file. Its content never changes.")
    width: int = Field(description="The width in pixels.")
    height: int = Field(description="The height in pixels.")


@final
class ImageV1(ApiResponseModel):
    """An image in several sizes, so that clients can load the one that fits."""

    variants: list[ImageVariantV1] = Field(description="The sizes of the image as WebP, from small to large.")


@final
class FileNotFoundResponseV1(ApiResponseModel):
    detail: Literal["File not found."] = "File not found."


@final
class SupporterV1(ApiResponseModel):
    """A company or group that supports an event: a sponsor or a media partner."""

    id: int
    language_details: LanguageDetailsV1 = Field(
        description="The language of the alternative text and the copyright notice.",
    )
    name: str = Field(description="The name of the company or group.")
    url: str = Field(description="The address of its website.")
    logo: ImageV1 = Field(description="The logo for the light theme.")
    dark_logo: Optional[ImageV1] = Field(
        description="The logo for the dark theme. Without it, `logo` fits both themes.",
    )
    alternative_text: str = Field(description="Describes the logo for screen readers.")
    copyright: Optional[str] = Field(description="The copyright notice of the logo.")


@final
class SponsorsResponseV1(ApiResponseModel):
    """The sponsors of an event."""

    sponsors: list[SupporterV1] = Field(description="The public sponsors in the order in which they are shown.")


@final
class MediaPartnersResponseV1(ApiResponseModel):
    """The media partners of an event."""

    media_partners: list[SupporterV1] = Field(
        description="The public media partners in the order in which they are shown."
    )


@final
class IconV1(ApiResponseModel):
    """The shape of an icon with a single color, which fits into an SVG with the view box `0 0 <width> <height>`."""

    path: str = Field(description="The value of the attribute `d` of a `<path>` element.")
    width: int = Field(description="The width of the view box.")
    height: int = Field(description="The height of the view box.")


@final
class SocialLinkV1(ApiResponseModel):
    """A link to a website or a profile of a person."""

    type_name: str = Field(description="The name of the website or service that the link leads to, such as `GitHub`.")
    icon: IconV1 = Field(description="The icon of the website or service.")
    url: str = Field(description="An address with `http` or `https`.")


@final
class ContributorV1(ApiResponseModel):
    """The profile of a speaker or team member for one event."""

    id: int = Field(description="Identifies this person at this event. The same person has another ID at other events.")
    language_details: LanguageDetailsV1 = Field(description="The language of the short bio and the bio.")
    name: str = Field(description="The name that the person chose for this event.")
    photo: ImageV1 = Field(description="The photo that the person chose for this event.")
    short_bio: str = Field(description="A short text about the person.")
    bio: str = Field(description="A long text about the person.")
    social_links: list[SocialLinkV1] = Field(
        description=(
            "Sorted by the name of the type. They are the same at all events. There can be several links of the same "
            + "type."
        ),
    )


@final
class SpeakersResponseV1(ApiResponseModel):
    """The speakers of an event."""

    speakers: list[ContributorV1] = Field(description="The speakers who are public already, sorted by name.")


@final
class TeamMembersResponseV1(ApiResponseModel):
    """The team members of an event."""

    team_members: list[ContributorV1] = Field(description="The team members who are public already, sorted by name.")


@final
class SpeakerNotFoundResponseV1(ApiResponseModel):
    detail: Literal["Speaker not found."] = "Speaker not found."


@final
class TeamMemberNotFoundResponseV1(ApiResponseModel):
    detail: Literal["Team member not found."] = "Team member not found."


@final
class SpeakerSummaryV1(ApiResponseModel):
    """The data of a speaker that belongs next to a talk."""

    id: int = Field(description="The ID of the speaker, as in the list of the speakers of the event.")
    name: str = Field(description="The name of the speaker.")
    photo: ImageV1 = Field(description="The photo of the speaker.")


@final
class TagV1(ApiResponseModel):
    """A topic of a talk."""

    id: int = Field(description="The ID of the tag. It is the same in all languages.")
    text: str = Field(description="The name of the topic.")
    language_tag: ContentLanguageTag = Field(
        description="The language of the text. It can differ from the language of the talk.",
    )
    light_color: str = Field(description="The color for the light theme, such as `#1d4ed8`.")
    dark_color: str = Field(description="The color for the dark theme.")


class _TalkBaseV1(ApiResponseModel):
    id: int = Field(description="The ID of the talk.")
    language_details: LanguageDetailsV1 = Field(description="The language of the title and the description.")
    title: str = Field(description="The title of the talk.")
    description: str = Field(description="The description of the talk.")
    tags: list[TagV1] = Field(description="The topics of the talk in alphabetical order.")
    recording_url: Optional[str] = Field(
        description=(
            "The video of the talk, if there is one. The link is public as soon as the talk is public and the link is "
            + "entered, even before the talk or the premiere starts."
        ),
    )


@final
class TalkV1(_TalkBaseV1):
    """A talk by one or more presenters."""

    format: Literal[TalkFormat.TALK]
    presenters: list[SpeakerSummaryV1] = Field(
        description="Presenters who were removed from the event or banned are left out, so the list can be empty.",
    )


@final
class PanelV1(_TalkBaseV1):
    """A panel discussion."""

    format: Literal[TalkFormat.PANEL]
    moderators: list[SpeakerSummaryV1] = Field(description="Only those who are public already.")
    panelists: list[SpeakerSummaryV1] = Field(description="Only those who are public already.")


class _ScheduleEntryBaseV1(ApiResponseModel):
    track: int = Field(description="Counts from 1. Entries on the same track never overlap.")
    starts_at: datetime = Field(description="The time when the entry starts.")
    minutes: int = Field(description="The length of the entry.")


@final
class ScheduledTalkV1(_ScheduleEntryBaseV1):
    """A talk or a panel with its time."""

    kind: Literal[ScheduleEntryKind.TALK, ScheduleEntryKind.EXTRA_VIDEO] = Field(
        description="An extra video is not part of the live stream. It starts with its premiere.",
    )
    talk: Annotated[TalkV1 | PanelV1, Field(discriminator="format")]


@final
class PauseBlockV1(_ScheduleEntryBaseV1):
    """A longer break. Short breaks between two entries are only gaps."""

    kind: Literal[ScheduleEntryKind.PAUSE]
    title: str = Field(description='The name of the break, such as "Lunch Break".')
    language_tag: ContentLanguageTag = Field(description="The language of the title.")


@final
class ScheduleResponseV1(ApiResponseModel):
    """The program of an event."""

    entries: list[Annotated[ScheduledTalkV1 | PauseBlockV1, Field(discriminator="kind")]] = Field(
        description="Sorted by their start and their track. Empty before the schedule of the event is public.",
    )


@final
class TalkNotFoundResponseV1(ApiResponseModel):
    detail: Literal["Talk not found."] = "Talk not found."


@final
class EventResponseV1(ApiResponseModel):
    id: int
    year: int = Field(description="The year in which the event starts.")
    sequence_number: int = Field(
        description=(
            "The number of the event in its year. It never changes while the event stays in this year. The numbers can "
            + "have gaps, and they don't follow the order of the start dates."
        ),
    )
    language_details: LanguageDetailsV1
    title: str
    subtitle: str
    presskit_url: Optional[str] = Field(description="The address of a ZIP file.")
    trailer_url: Optional[str] = Field(description="The address of an MP4 video.")
    trailer_poster: Optional[ImageV1] = Field(description="The image to show before the trailer starts.")
    trailer_subtitles_url: Optional[str] = Field(description="The address of the captions of the trailer as WebVTT.")
    description_headline: str
    description: str
    start_date: date
    end_date: date
    discord_url: Optional[str]
    twitch_url: Optional[str]
    youtube_channel_url: Optional[str]
    call_for_papers_start: Optional[datetime]
    call_for_papers_end: Optional[datetime]


@final
class EventNotFoundResponseV1(ApiResponseModel):
    detail: Literal["Event not found in the database."] = "Event not found in the database."


@final
class InvalidSequenceNumberResponseV1(ApiResponseModel):
    detail: Literal["Invalid sequence number."] = "Invalid sequence number."


@final
class InvalidRedirectUrlResponseV1(ApiResponseModel):
    detail: Literal["Invalid redirect URL."] = "Invalid redirect URL."


@final
class InvalidLoginTransactionResponseV1(ApiResponseModel):
    # Deliberately generic: an unknown, expired or mismatched transaction must not
    # be distinguishable from the outside.
    detail: Literal["Invalid or expired login transaction."] = "Invalid or expired login transaction."


@final
class IdentityProviderErrorResponseV1(ApiResponseModel):
    detail: Literal["The identity provider did not authenticate the user."] = (
        "The identity provider did not authenticate the user."
    )


@final
class EmailNotVerifiedResponseV1(ApiResponseModel):
    detail: Literal["The email address of this account is not verified."] = (
        "The email address of this account is not verified."
    )


@final
class LoginCallbackResponseV1(ApiResponseModel):
    redirect_url: str


@final
class NotAuthenticatedResponseV1(ApiResponseModel):
    detail: Literal["Not authenticated."] = "Not authenticated."


@final
class CsrfProtectionResponseV1(ApiResponseModel):
    # Deliberately generic: it doesn't tell whether the origin or the token was wrong.
    detail: Literal["Request rejected by the CSRF protection."] = "Request rejected by the CSRF protection."


@final
class MissingRoleResponseV1(ApiResponseModel):
    """The user is logged in, but has none of the roles that the request needs."""

    detail: Literal["You don't have the required role."] = "You don't have the required role."


@final
class RolesV1(ApiResponseModel):
    """The roles of a user. A user can have several roles, or none."""

    owner: bool = Field(description="Whether the user can manage admins and other owners.")
    admin: bool = Field(description="Whether the user has the rights of an admin. Always true for owners.")
    speaker: bool = Field(description="Whether the user is a speaker of at least one event.")
    team_member: bool = Field(description="Whether the user is a team member of at least one event.")


@final
class RegionalSettingsV1(ApiResponseModel):
    timezone: IanaTimezone
    locale: Bcp47Locale


@final
class RegionalSettingsChangeV1(ApiResponseModel):
    # At least one of `timezone`/`locale` is non-null: a null field means
    # there is no pending decision for that setting.
    id: UUID
    timezone: Optional[IanaTimezone]
    locale: Optional[Bcp47Locale]

    @model_validator(mode="after")
    def _require_at_least_one_change(self) -> "RegionalSettingsChangeV1":
        if self.timezone is None and self.locale is None:
            raise ValueError("At least one of `timezone` or `locale` must have changed.")
        return self


@final
class MeResponseV1(ApiResponseModel):
    id: int
    email: str
    username: str
    roles: RolesV1
    participation_banned: bool = Field(
        description=(
            "Whether the user is banned from taking part in events. "
            + "A banned user is neither a speaker nor a team member."
        ),
    )
    regional_settings: Optional[RegionalSettingsV1]
    regional_settings_change: Optional[RegionalSettingsChangeV1]
    # Missing if the user hasn't chosen a display language.
    preferred_display_language: Optional[ContentLanguageTag]
    csrf_token: str = Field(
        description="The value of the `X-CSRF-Token` header that state-changing requests of this session must send.",
    )


@final
class UserPreferencesResponseV1(ApiResponseModel):
    timezone: IanaTimezone
    locale: Bcp47Locale


@final
class DisplayLanguageResponseV1(ApiResponseModel):
    language: ContentLanguageTag


@final
class RegionalSettingsChangeConflictResponseV1(ApiResponseModel):
    # Deliberately generic: an unknown, superseded, cross-session, or
    # already-decided suggestion ID must not be distinguishable from the
    # outside.
    detail: Literal["Invalid or outdated regional settings change."] = "Invalid or outdated regional settings change."
