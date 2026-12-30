from collections.abc import Mapping
from datetime import date
from datetime import datetime
from enum import StrEnum
from enum import auto
from typing import Annotated
from typing import Optional
from typing import final
from uuid import UUID
from uuid import uuid4

import sqlalchemy as sa
from pydantic import AwareDatetime
from pydantic import BaseModel
from pydantic import StringConstraints
from sqlmodel import Field
from sqlmodel import SQLModel

from backend.content_languages import SUPPORTED_DISPLAY_LANGUAGES
from backend.models.content_language_types import CONTENT_LANGUAGE_TAG_PATTERN
from backend.utils import utc_now
from backend.versioned_entities import ChildRows
from backend.versioned_entities import ChildTable
from backend.versioned_entities import EnumIdentity
from backend.versioned_entities import ExternalIdentity
from backend.versioned_entities import GeneratedIdentity
from backend.versioned_entities import VersionedEntity
from backend.versioned_entities import enum_column
from backend.versioned_entities import make_append_only
from backend.workflows import Workflow


@final
class User(SQLModel, table=True):
    __tablename__ = "users"  # type: ignore[reportAssignmentType]

    id: Optional[int] = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=utc_now, nullable=False)


@final
class Account(SQLModel, table=True):
    """The login-capable identity for a user. Not every user has one; "virtual"
    users (no login ability) exist only as a row in `users`.
    """

    __tablename__ = "accounts"  # type: ignore[reportAssignmentType]

    user_id: int = Field(foreign_key="users.id", primary_key=True)
    zitadel_user_id: str = Field(unique=True, nullable=False)
    email: str
    username: str
    created_at: datetime = Field(default_factory=utc_now, nullable=False)


@final
class UserPreferences(SQLModel, table=True):
    """Confirmed regional preferences. The row itself may not exist yet; once
    it does, both fields are always set together.
    """

    __tablename__ = "user_preferences"  # type: ignore[reportAssignmentType]

    user_id: int = Field(foreign_key="users.id", primary_key=True)
    timezone: str
    locale: str


@final
class UserDisplayLanguagePreference(SQLModel, table=True):
    """The display language a user explicitly chose for the website. No row
    means that the user hasn't chosen one. Independent of the formatting locale
    in `UserPreferences`.
    """

    __tablename__ = "user_display_language_preferences"  # type: ignore[reportAssignmentType]

    user_id: int = Field(foreign_key="users.id", primary_key=True)
    language_tag: str = Field(foreign_key="content_languages.tag", nullable=False, ondelete="RESTRICT")


@final
class UserSession(SQLModel, table=True):
    __tablename__ = "sessions"  # type: ignore[reportAssignmentType]

    id: Optional[int] = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="users.id", nullable=False)
    token_hash: str = Field(unique=True, nullable=False)
    # TODO: not used yet; will identify the ZITADEL session for back-channel logout.
    zitadel_session_id: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now, nullable=False)
    last_seen_at: datetime = Field(default_factory=utc_now, nullable=False)
    expires_at: datetime
    absolute_expires_at: datetime
    revoked_at: Optional[datetime] = None


@final
class ReportedRegionalSettings(SQLModel, table=True):
    """The session’s latest browser-reported regional settings. Not a
    preference by itself; see `RegionalSettingsSuggestion`. The row may not
    exist yet; once it does, all fields are always set together.
    """

    __tablename__ = "reported_regional_settings"  # type: ignore[reportAssignmentType]

    session_id: int = Field(foreign_key="sessions.id", primary_key=True, ondelete="CASCADE")
    timezone: str
    locale: str
    reported_at: datetime


@final
class RegionalSettingsSuggestion(SQLModel, table=True):
    """At most one pending regional-settings suggestion per session. The `id`
    identifies this specific version: replacing the suggestion after a newer
    browser report assigns a new one, so a stale tab cannot apply a decision
    to state it never saw.
    """

    __tablename__ = "regional_settings_suggestions"  # type: ignore[reportAssignmentType]
    __table_args__ = (
        sa.CheckConstraint(
            "timezone IS NOT NULL OR locale IS NOT NULL",
            name="ck_regional_settings_suggestions_non_empty",
        ),
    )

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    session_id: int = Field(
        foreign_key="sessions.id",
        unique=True,
        nullable=False,
        ondelete="CASCADE",
    )
    # A null field means there is no pending decision for that setting.
    timezone: Optional[str] = Field(default=None, nullable=True)
    locale: Optional[str] = Field(default=None, nullable=True)
    created_at: datetime = Field(default_factory=utc_now, nullable=False)


@final
class OidcLoginTransaction(SQLModel, table=True):
    __tablename__ = "oidc_login_transactions"  # type: ignore[reportAssignmentType]

    state_hash: str = Field(primary_key=True)
    browser_secret_hash: str
    nonce: str  # Raw: Authlib needs the original to validate the ID token claim.
    pkce_code_verifier: str  # Raw: sent verbatim to the token endpoint.
    return_to: str
    created_at: datetime = Field(default_factory=utc_now, nullable=False)
    expires_at: datetime


@final
class ContentLanguage(SQLModel, table=True):
    """A language that translated content may be stored in. Content is stored
    per language only, without regional or script variants. The rows are a
    reviewed snapshot inserted by a data migration, not maintained by the
    application.
    """

    __tablename__ = "content_languages"  # type: ignore[reportAssignmentType]
    __table_args__ = (
        sa.CheckConstraint(
            f"tag ~ '{CONTENT_LANGUAGE_TAG_PATTERN}'",
            name="ck_content_languages_tag_format",
        ),
        sa.CheckConstraint(
            "name <> ''",
            name="ck_content_languages_name_not_empty",
        ),
    )

    tag: str = Field(primary_key=True)  # Primary language subtag of BCP 47.
    name: str  # Name of the language in the language itself, as spelled by CLDR.


@final
class StoredFile(SQLModel, table=True):
    """An uploaded file. Its content is in the file system. The ID is random and part of the address of the file."""

    __tablename__ = "files"  # type: ignore[reportAssignmentType]

    id: UUID = Field(default_factory=uuid4, primary_key=True)
    name: str  # The name on the computer of the user who uploaded the file.
    media_type: str
    size: int = Field(sa_type=sa.BigInteger)  # In bytes.
    # `None` if an automatic process stored the file.
    uploaded_by: Optional[int] = Field(default=None, foreign_key="users.id", nullable=True, ondelete="RESTRICT")
    created_at: datetime = Field(default_factory=utc_now, nullable=False)


@final
class StoredImage(SQLModel, table=True):
    """A stored file that is an image, with its original size in pixels."""

    __tablename__ = "images"  # type: ignore[reportAssignmentType]

    file_id: UUID = Field(foreign_key="files.id", primary_key=True, ondelete="RESTRICT")
    width: int
    height: int


@final
class ImageVariant(SQLModel, table=True):
    """A WebP version of an image with a certain size in pixels."""

    __tablename__ = "image_variants"  # type: ignore[reportAssignmentType]

    file_id: UUID = Field(foreign_key="images.file_id", primary_key=True, ondelete="RESTRICT")
    width: int = Field(primary_key=True)
    height: int
    size: int  # In bytes.


# A file never changes.
for _table_name in ("files", "images", "image_variants"):
    make_append_only(SQLModel.metadata.tables[_table_name])


# The address of a website. Other schemes are not permitted, because an address such as `javascript:...` could run code
# in the browser of a visitor. User names in front of the host and backslashes, which browsers treat like slashes, are
# not permitted either, because they can hide which website is opened.
WebUrl = Annotated[
    str,
    StringConstraints(
        pattern=(r"^(?i:https?)://[^\s\\/?#@:\x00-\x1f\x7f-\x9f]+(:[0-9]+)?([/?#][^\s\\\x00-\x1f\x7f-\x9f]*)?$"),
    ),
]


# A color such as `#1d4ed8`.
HexColor = Annotated[str, StringConstraints(pattern=r"^#[0-9a-f]{6}$")]


def _translation_table(
    fields: type[BaseModel],
    *,
    required_fields: frozenset[str] = frozenset(),
    constraints: tuple[sa.Constraint, ...] = (),
) -> ChildTable:
    """The definition of a child table with one translation per language. Every public revision needs one for each
    supported display language.
    """
    return ChildTable(
        name="translation",
        fields=fields,
        key=(
            sa.Column(
                "language_tag",
                sa.String,
                sa.ForeignKey("content_languages.tag", ondelete="RESTRICT"),
                nullable=False,
            ),
        ),
        constraints=constraints,
        required_keys=frozenset((language_tag,) for language_tag in SUPPORTED_DISPLAY_LANGUAGES),
        required_fields=required_fields,
    )


# WARNING: Changing the `GlobalKey` enum requires also creating a database
#          migration to update the check constraint in the database.
@final
class GlobalKey(StrEnum):
    FOOTER_TEXT = auto()


@final
class GlobalValueFields(BaseModel):
    """A global value has no data besides its translations."""


@final
class GlobalValueTranslationFields(BaseModel):
    value: str


GLOBAL_VALUE = VersionedEntity(
    name="global_value",
    workflow=Workflow.AUTO_PUBLISH,
    identity=EnumIdentity("key", GlobalKey),
    fields=GlobalValueFields,
    children=[_translation_table(GlobalValueTranslationFields)],
)


# WARNING: Changing the `StaticPageKind` enum requires also creating a database
#          migration to update the check constraint in the database.
@final
class StaticPageKind(StrEnum):
    IMPRINT = auto()
    PRIVACY_POLICY = auto()


@final
class StaticPageFields(BaseModel):
    """A static page has no data besides its translations."""


@final
class StaticPageTranslationFields(BaseModel):
    content: str


STATIC_PAGE = VersionedEntity(
    name="static_page",
    workflow=Workflow.AUTO_PUBLISH,
    identity=EnumIdentity("kind", StaticPageKind),
    fields=StaticPageFields,
    children=[_translation_table(StaticPageTranslationFields)],
)


@final
class EventFields(BaseModel):
    start_date: date
    end_date: date
    discord_url: WebUrl | None
    twitch_url: WebUrl | None
    youtube_channel_url: WebUrl | None
    publish_date: AwareDatetime | None
    call_for_papers_start: AwareDatetime | None
    call_for_papers_end: AwareDatetime | None
    frontpage_spotlight_date: AwareDatetime | None
    schedule_visible_from: AwareDatetime | None


@final
class EventTranslationFields(BaseModel):
    title: str
    subtitle: str
    # Stored files: a `.zip`, an `.mp4`, an image that is shown before the trailer starts, and a `.vtt`.
    presskit_id: UUID | None
    trailer_id: UUID | None
    trailer_poster_id: UUID | None
    trailer_subtitles_id: UUID | None
    description_headline: str
    description: str


EVENT = VersionedEntity(
    name="event",
    workflow=Workflow.AUTO_PUBLISH,
    fields=EventFields,
    children=[
        _translation_table(
            EventTranslationFields,
            constraints=(
                sa.ForeignKeyConstraint(["presskit_id"], ["files.id"], ondelete="RESTRICT"),
                sa.ForeignKeyConstraint(["trailer_id"], ["files.id"], ondelete="RESTRICT"),
                sa.ForeignKeyConstraint(["trailer_poster_id"], ["images.file_id"], ondelete="RESTRICT"),
                sa.ForeignKeyConstraint(["trailer_subtitles_id"], ["files.id"], ondelete="RESTRICT"),
            ),
        ),
    ],
)


def _event_column() -> sa.Column[int]:
    """The column of an identity table for the event that an entity belongs to, which never changes."""
    return sa.Column(
        "event_id",
        sa.Integer,
        sa.ForeignKey("event_identities.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )


@final
class SupporterFields(BaseModel):
    """A company or group that supports an event: a sponsor or a media partner."""

    name: str
    url: WebUrl
    logo_id: UUID
    dark_logo_id: UUID | None  # For the dark theme. Without it, `logo_id` is used for both themes.
    visible_from: AwareDatetime | None  # No date means hidden.
    position: int  # Lower numbers come first. Several entries can have the same number.


@final
class SupporterTranslationFields(BaseModel):
    alternative_text: str
    copyright: str | None


def _supporter(name: str) -> VersionedEntity:
    return VersionedEntity(
        name=name,
        workflow=Workflow.AUTO_PUBLISH,
        identity=GeneratedIdentity(columns=(_event_column(),)),
        fields=SupporterFields,
        children=[_translation_table(SupporterTranslationFields)],
        constraints=[
            sa.ForeignKeyConstraint([column_name], ["images.file_id"], ondelete="RESTRICT")
            for column_name in ("logo_id", "dark_logo_id")
        ],
    )


SPONSOR = _supporter("sponsor")
MEDIA_PARTNER = _supporter("media_partner")


# WARNING: Changing the `PermissionLevel` enum requires also creating a database
#          migration to update the check constraint in the database.
@final
class PermissionLevel(StrEnum):
    """The rights of an administrator. An owner has all rights of an admin and can also manage administrators."""

    ADMIN = auto()
    OWNER = auto()


@final
class AdministratorFields(BaseModel):
    permission_level: PermissionLevel


# The identity is the account, so only users who can log in can be administrators. The highest `change_id` is the
# version of the whole list of administrators.
ADMINISTRATOR = VersionedEntity(
    name="administrator",
    workflow=Workflow.AUTO_PUBLISH,
    identity=ExternalIdentity(
        sa.Column("user_id", sa.Integer, sa.ForeignKey("accounts.user_id", ondelete="RESTRICT"), nullable=False),
    ),
    fields=AdministratorFields,
    change_id=True,
)


@final
class ParticipationBanFields(BaseModel):
    note: str | None  # Internal text for admins, such as the reason.


# Bans a user from taking part in all current and future events. The identity is the user.
PARTICIPATION_BAN = VersionedEntity(
    name="participation_ban",
    workflow=Workflow.AUTO_PUBLISH,
    identity=ExternalIdentity(
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
    ),
    fields=ParticipationBanFields,
)


# WARNING: Changing the `ContributorKind` enum requires also creating a database
#          migration to update the check constraint in the database.
@final
class ContributorKind(StrEnum):
    """In which way a person contributes to an event. A person can do both at the same event."""

    SPEAKER = auto()
    TEAM_MEMBER = auto()


@final
class EventContributorFields(BaseModel):
    """The profile of a person for one event. It may be incomplete before it is approved."""

    name: str
    photo_id: UUID | None


@final
class EventContributorTranslationFields(BaseModel):
    short_bio: str
    bio: str


EVENT_CONTRIBUTOR = VersionedEntity(
    name="event_contributor",
    workflow=Workflow.REVIEW_AND_APPROVE,
    identity=GeneratedIdentity(
        natural_key=(
            sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
            _event_column(),
            enum_column("kind", ContributorKind),
        ),
    ),
    fields=EventContributorFields,
    required_fields=frozenset({"name", "photo_id"}),
    children=[
        _translation_table(EventContributorTranslationFields, required_fields=frozenset({"short_bio", "bio"})),
    ],
    columns=[
        # The contributor of another event whose profile was copied.
        sa.Column(
            "copied_from",
            sa.Integer,
            sa.ForeignKey("event_contributor_identities.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    ],
    constraints=[sa.ForeignKeyConstraint(["photo_id"], ["images.file_id"], ondelete="RESTRICT")],
)


@final
class ContributorReleaseFields(BaseModel):
    visible_from: AwareDatetime


# The date from which the public may see a speaker or a team member at one event. The identity is the contributor.
# Contributors without a release are hidden. It is not part of the profile, because setting it must not replace a change
# of the profile that waits for approval.
CONTRIBUTOR_RELEASE = VersionedEntity(
    name="contributor_release",
    workflow=Workflow.AUTO_PUBLISH,
    identity=ExternalIdentity(
        sa.Column(
            "event_contributor_id",
            sa.Integer,
            sa.ForeignKey("event_contributor_identities.id", ondelete="RESTRICT"),
            nullable=False,
        ),
    ),
    fields=ContributorReleaseFields,
)


# The shape of an SVG icon: the content of the attribute `d` of a `<path>`, which can't contain scripts.
SvgPath = Annotated[str, StringConstraints(pattern=r"^[Mm][MmLlHhVvCcSsQqTtAaZz0-9eE ,.+-]*$")]


@final
class SocialLinkTypeFields(BaseModel):
    name: str  # The name of the website or service, such as "GitHub". It is not translated.
    icon_path: SvgPath
    icon_width: int = Field(gt=0)
    icon_height: int = Field(gt=0)


@final
class SocialLinkTypeHostFields(BaseModel):
    """A known host has no data besides its name."""


# The website or service that a link of a person leads to. Links of a removed type are hidden until it is restored.
SOCIAL_LINK_TYPE = VersionedEntity(
    name="social_link_type",
    workflow=Workflow.AUTO_PUBLISH,
    fields=SocialLinkTypeFields,
    required_fields=frozenset({"name"}),
    children=[
        # The hosts that the links usually have, such as `youtube.com` and `youtu.be`. Types that can have any host have
        # none.
        ChildTable(name="host", fields=SocialLinkTypeHostFields, key=(sa.Column("host", sa.Text),)),
    ],
)


@final
class SocialLinkFields(BaseModel):
    social_link_type_id: int
    url: WebUrl


# A link belongs to a person and is the same for all events. A person can have several links of the same type.
SOCIAL_LINK = VersionedEntity(
    name="social_link",
    workflow=Workflow.REVIEW_AND_APPROVE,
    identity=GeneratedIdentity(
        columns=(
            sa.Column(
                "user_id",
                sa.Integer,
                sa.ForeignKey("users.id", ondelete="RESTRICT"),
                nullable=False,
                index=True,
            ),
        ),
    ),
    fields=SocialLinkFields,
    constraints=[
        sa.ForeignKeyConstraint(
            ["social_link_type_id"],
            ["social_link_type_identities.id"],
            ondelete="RESTRICT",
        ),
    ],
)


@final
class TagFields(BaseModel):
    light_color: HexColor  # For the light theme.
    dark_color: HexColor  # For the dark theme.


@final
class TagTranslationFields(BaseModel):
    text: str


# The topic of a talk, such as "Rust". Tags are the same for all events.
TAG = VersionedEntity(
    name="tag",
    workflow=Workflow.AUTO_PUBLISH,
    fields=TagFields,
    children=[_translation_table(TagTranslationFields, required_fields=frozenset({"text"}))],
)


@final
class TalkDurationFields(BaseModel):
    """A duration has no data besides its number of minutes, which never changes."""


# A length that speakers can choose for their talks. Durations are the same for all events.
TALK_DURATION = VersionedEntity(
    name="talk_duration",
    workflow=Workflow.AUTO_PUBLISH,
    identity=GeneratedIdentity(
        natural_key=(
            sa.Column(
                "minutes",
                sa.Integer,
                sa.CheckConstraint("minutes > 0", name="ck_talk_duration_identities_minutes"),
                nullable=False,
            ),
        ),
    ),
    fields=TalkDurationFields,
)


# WARNING: Changing the `TalkFormat` enum requires also creating a database
#          migration to update the check constraints in the database.
@final
class TalkFormat(StrEnum):
    TALK = auto()
    PANEL = auto()


# WARNING: Changing the `TalkSpeakerRole` enum requires also creating a database
#          migration to update the check constraints in the database.
@final
class TalkSpeakerRole(StrEnum):
    """What a person does in a talk. A talk has presenters, and a panel has moderators and panelists."""

    PRESENTER = auto()
    MODERATOR = auto()
    PANELIST = auto()


@final
class TalkFields(BaseModel):
    format: TalkFormat
    notes: str | None  # For the organizers. Never public.


@final
class TalkTranslationFields(BaseModel):
    title: str
    description: str


@final
class TalkSpeakerFields(BaseModel):
    format: TalkFormat  # Always the format of the talk, so that a check constraint can compare it with the role.
    role: TalkSpeakerRole
    position: int  # The display order, from 0.


@final
class TalkTagFields(BaseModel):
    """A tag of a talk has no data besides its key."""


@final
class TalkPossibleDurationFields(BaseModel):
    """A possible duration of a talk has no data besides its key."""


def _reference_column(name: str, target: str) -> sa.Column[int]:
    """The key column of a child table for a row of another table."""
    return sa.Column(name, sa.Integer, sa.ForeignKey(target, ondelete="RESTRICT"), nullable=False)


# A talk or a panel at one event. Read and write it with the functions of `backend.talks`.
TALK = VersionedEntity(
    name="talk",
    workflow=Workflow.REVIEW_AND_APPROVE,
    identity=GeneratedIdentity(columns=(_event_column(),)),
    fields=TalkFields,
    constraints=[sa.UniqueConstraint("talk_id", "revision", "format", name="uq_talk_revisions_format")],
    children=[
        _translation_table(TalkTranslationFields, required_fields=frozenset({"title", "description"})),
        ChildTable(
            name="speaker",
            fields=TalkSpeakerFields,
            key=(_reference_column("event_contributor_id", "event_contributor_identities.id"),),
            constraints=(
                sa.ForeignKeyConstraint(
                    ["talk_id", "revision", "format"],
                    ["talk_revisions.talk_id", "talk_revisions.revision", "talk_revisions.format"],
                    name="fk_talk_speaker_revisions_format",
                    ondelete="RESTRICT",
                ),
                sa.CheckConstraint(
                    "(format = 'talk' AND role = 'presenter') "
                    + "OR (format = 'panel' AND role IN ('moderator', 'panelist'))",
                    name="ck_talk_speaker_revisions_role_fits_format",
                ),
                sa.UniqueConstraint("talk_id", "revision", "position", name="uq_talk_speaker_revisions_position"),
                sa.CheckConstraint("position >= 0", name="ck_talk_speaker_revisions_position"),
            ),
        ),
        ChildTable(
            name="tag",
            fields=TalkTagFields,
            key=(_reference_column("tag_id", "tag_identities.id"),),
            requires_rows=True,
        ),
        ChildTable(
            name="possible_duration",
            fields=TalkPossibleDurationFields,
            key=(_reference_column("talk_duration_id", "talk_duration_identities.id"),),
            requires_rows=True,
        ),
    ],
)


# WARNING: Changing the `ScheduleEntryKind` enum requires also creating a database
#          migration to update the check constraints in the database.
@final
class ScheduleEntryKind(StrEnum):
    TALK = auto()  # A talk or a panel in the live stream.
    EXTRA_VIDEO = auto()  # A talk that is not part of the live stream. It starts with its premiere.
    PAUSE = auto()  # A longer break that visitors see. Short breaks are only gaps between two entries.


@final
class ScheduleFields(BaseModel):
    """A schedule has no data besides its entries."""


@final
class ScheduleEntryFields(BaseModel):
    kind: ScheduleEntryKind
    talk_id: int | None  # `None` for a pause.
    track: int  # Counts from 1.
    starts_at: AwareDatetime
    minutes: int


@final
class SchedulePauseTitleFields(BaseModel):
    title: str


def _required_pause_titles(children: Mapping[str, ChildRows]) -> frozenset[tuple[object, ...]]:
    """Every pause needs a title in all supported display languages."""
    return frozenset(
        (*entry_key, language_tag)
        for entry_key, entry in children["entry"].items()
        if entry["kind"] == ScheduleEntryKind.PAUSE
        for language_tag in SUPPORTED_DISPLAY_LANGUAGES
    )


# The whole program of one event. The identity is the event. Read and write it with the functions of
# `backend.schedules`.
SCHEDULE = VersionedEntity(
    name="schedule",
    workflow=Workflow.DRAFT_AND_PUBLISH,
    identity=ExternalIdentity(_reference_column("event_id", "event_identities.id")),
    fields=ScheduleFields,
    children=[
        ChildTable(
            name="entry",
            plural="entries",
            fields=ScheduleEntryFields,
            # Counts the entries of a revision from 1.
            key=(sa.Column("entry_number", sa.Integer, nullable=False),),
            constraints=(
                # An entry refers to a talk, not to one of its revisions, so it always shows the approved content.
                sa.ForeignKeyConstraint(["talk_id"], ["talk_identities.id"], ondelete="RESTRICT"),
                sa.UniqueConstraint("event_id", "revision", "talk_id", name="uq_schedule_entry_revisions_talk"),
                sa.CheckConstraint(
                    "(kind = 'pause') = (talk_id IS NULL)",
                    name="ck_schedule_entry_revisions_talk_fits_kind",
                ),
                sa.CheckConstraint("track >= 1", name="ck_schedule_entry_revisions_track"),
                sa.CheckConstraint("minutes > 0", name="ck_schedule_entry_revisions_minutes"),
            ),
        ),
        ChildTable(
            name="pause_title",
            fields=SchedulePauseTitleFields,
            required_fields=frozenset({"title"}),
            find_required_keys=_required_pause_titles,
            key=(
                sa.Column("entry_number", sa.Integer, nullable=False),
                sa.Column(
                    "language_tag",
                    sa.String,
                    sa.ForeignKey("content_languages.tag", ondelete="RESTRICT"),
                    nullable=False,
                ),
            ),
            constraints=(
                sa.ForeignKeyConstraint(
                    ["event_id", "revision", "entry_number"],
                    [
                        "schedule_entry_revisions.event_id",
                        "schedule_entry_revisions.revision",
                        "schedule_entry_revisions.entry_number",
                    ],
                    name="fk_schedule_pause_title_revisions_entry",
                    ondelete="RESTRICT",
                ),
            ),
        ),
    ],
)


@final
class TalkRecordingsFields(BaseModel):
    """The recordings of a talk have no data besides their links."""


@final
class TalkRecordingFields(BaseModel):
    url: WebUrl


# The videos of a talk after the event. The identity is the talk. They are not part of its content, because adding them
# must not replace a change of the talk that waits for approval.
TALK_RECORDINGS = VersionedEntity(
    name="talk_recordings",
    plural="talk_recordings",
    workflow=Workflow.AUTO_PUBLISH,
    identity=ExternalIdentity(_reference_column("talk_id", "talk_identities.id")),
    fields=TalkRecordingsFields,
    children=[
        ChildTable(
            name="link",
            fields=TalkRecordingFields,
            # The display order, from 0.
            key=(sa.Column("position", sa.Integer, nullable=False),),
            requires_rows=True,
        ),
    ],
)
