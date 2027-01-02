"""Reading and writing talks and panels.

The tables can hold combinations of a format and roles that make no sense. `TalkContent` can't, so everything outside of
this module uses it instead of the tables.
"""

from collections import defaultdict
from collections.abc import Mapping
from collections.abc import Sequence
from typing import Annotated
from typing import Final
from typing import Literal
from typing import NamedTuple
from typing import Self
from typing import final

import sqlalchemy as sa
from pydantic import BaseModel
from pydantic import Field
from pydantic import model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.content_language_types import ContentLanguageTag
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import TALK
from backend.models.tables import ContributorKind
from backend.models.tables import TalkFields
from backend.models.tables import TalkFormat
from backend.models.tables import TalkPossibleDurationFields
from backend.models.tables import TalkSpeakerFields
from backend.models.tables import TalkSpeakerRole
from backend.models.tables import TalkTagFields
from backend.models.tables import TalkTranslationFields
from backend.revisions import NO_GAPS
from backend.revisions import AllowedGaps
from backend.revisions import ChildRow
from backend.revisions import RevisionContent
from backend.revisions import WrittenRevision
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.translations import TranslatedEntity
from backend.translations import fetch_translated
from backend.workflows import RevisionAction
from backend.workflows import RevisionState


class _TalkBase(BaseModel):
    """What talks and panels have in common."""

    translations: Mapping[ContentLanguageTag, TalkTranslationFields]
    notes: str | None  # For the organizers. Never public.
    tag_ids: frozenset[int]
    # The IDs of the durations that the talk can have.
    duration_ids: frozenset[int]


def _require_different_people(contributor_ids: Sequence[int]) -> None:
    if len(set(contributor_ids)) < len(contributor_ids):
        raise ValueError("The same person can't be part of a talk twice.")


@final
class Talk(_TalkBase):
    format: Literal[TalkFormat.TALK] = TalkFormat.TALK
    # The IDs of the contributors in their display order.
    presenters: Annotated[Sequence[int], Field(min_length=1)]

    @model_validator(mode="after")
    def _has_different_people(self) -> Self:
        _require_different_people(self.presenters)
        return self


@final
class Panel(_TalkBase):
    format: Literal[TalkFormat.PANEL] = TalkFormat.PANEL
    # The IDs of the contributors in their display order. A panel in planning may have no people yet.
    moderators: Sequence[int]
    panelists: Sequence[int]

    @model_validator(mode="after")
    def _has_different_people(self) -> Self:
        _require_different_people([*self.moderators, *self.panelists])
        return self


type TalkContent = Annotated[Talk | Panel, Field(discriminator="format")]


@final
class ApprovedTalk(NamedTuple):
    # The ID of the talk and its texts.
    texts: TranslatedEntity[TalkFields, TalkTranslationFields]
    content: TalkContent


@final
class InvalidSpeakersError(Exception):
    """A talk has people who are not speakers of its event."""

    def __init__(self, contributor_ids: frozenset[int]) -> None:
        super().__init__(f"The contributors {sorted(contributor_ids)} are not speakers of the event of the talk.")
        self.contributor_ids: Final = contributor_ids


async def add_talk(
    session: AsyncSession,
    event_id: int,
    content: TalkContent,
    *,
    state: RevisionState,
    created_by: int | None,
    allowed_gaps: AllowedGaps = NO_GAPS,
) -> int:
    """Adds a talk or a panel to an event and returns its ID. The parameters and errors are the same as in
    `add_talk_revision`.
    """
    talk_id: Final = await add_identity(session, TALK, event_id=event_id)
    _ = await add_talk_revision(
        session,
        talk_id,
        content,
        state=state,
        action=RevisionAction.CREATED,
        created_by=created_by,
        allowed_gaps=allowed_gaps,
    )
    return talk_id


async def add_talk_revision(
    session: AsyncSession,
    talk_id: int,
    content: TalkContent,
    *,
    state: RevisionState,
    action: RevisionAction,
    created_by: int | None,
    allowed_gaps: AllowedGaps = NO_GAPS,
) -> WrittenRevision:
    """Changes the content of a talk or a panel. Raises `InvalidSpeakersError` if somebody is not a speaker of its
    event, `ValidationError` if the content is not valid, such as a talk without a presenter, and otherwise the same
    errors as `add_revision`.

    @param allowed_gaps: As in `add_revision`.
    """
    # `model_copy` doesn't validate, so the content could be invalid until here.
    _ = type(content).model_validate(content.model_dump())
    speakers: Final = _speaker_rows(content)
    await _require_speakers(session, talk_id, frozenset(_contributor_ids(content)))
    return await add_revision(
        session,
        TALK,
        talk_id,
        state=state,
        action=action,
        created_by=created_by,
        allowed_gaps=allowed_gaps,
        content=RevisionContent(
            fields=TalkFields(format=content.format, notes=content.notes),
            children={
                "translation": [
                    ChildRow(key={"language_tag": language_tag}, fields=translation)
                    for language_tag, translation in content.translations.items()
                ],
                "speaker": speakers,
                "tag": [ChildRow(key={"tag_id": tag_id}, fields=TalkTagFields()) for tag_id in content.tag_ids],
                "possible_duration": [
                    ChildRow(key={"talk_duration_id": duration_id}, fields=TalkPossibleDurationFields())
                    for duration_id in content.duration_ids
                ],
            },
        ),
    )


async def fetch_approved_talks(session: AsyncSession, event_id: int) -> list[ApprovedTalk]:
    """The approved talks and panels of an event, sorted by their ID. Not all of them are public."""
    identities: Final = TALK.identities
    talk_ids: Final = sa.select(identities.c.id).where(identities.c.event_id == event_id)
    talks: Final = await fetch_translated(
        session,
        TALK,
        TalkFields,
        TalkTranslationFields,
        TALK.child_views["translation"].c.talk_id.in_(talk_ids),
    )
    # Another revision could be approved between two queries, so the other rows are read for exactly these revisions.
    revisions: Final = [(talk.identity, talk.revision) for talk in talks]
    speakers: Final = await _fetch_speakers(session, revisions)
    tag_ids: Final = await _fetch_references(session, "tag", "tag_id", revisions)
    duration_ids: Final = await _fetch_references(session, "possible_duration", "talk_duration_id", revisions)
    return [
        ApprovedTalk(
            texts=talk,
            content=_talk_content(
                talk,
                speakers[talk.identity],
                frozenset(tag_ids[talk.identity]),
                frozenset(duration_ids[talk.identity]),
            ),
        )
        for talk in talks
    ]


@final
class _Speaker(NamedTuple):
    contributor_id: int
    role: TalkSpeakerRole


def _people(content: TalkContent) -> list[_Speaker]:
    match content:
        case Talk():
            return [_Speaker(presenter, TalkSpeakerRole.PRESENTER) for presenter in content.presenters]
        case Panel():
            return [
                *(_Speaker(moderator, TalkSpeakerRole.MODERATOR) for moderator in content.moderators),
                *(_Speaker(panelist, TalkSpeakerRole.PANELIST) for panelist in content.panelists),
            ]


def _contributor_ids(content: TalkContent) -> list[int]:
    return [speaker.contributor_id for speaker in _people(content)]


def _speaker_rows(content: TalkContent) -> list[ChildRow]:
    """The opposite of `_talk_content` for the people of a talk."""
    return [
        ChildRow(
            key={"event_contributor_id": speaker.contributor_id},
            fields=TalkSpeakerFields(format=content.format, role=speaker.role, position=position),
        )
        for position, speaker in enumerate(_people(content))
    ]


def _talk_content(
    talk: TranslatedEntity[TalkFields, TalkTranslationFields],
    speakers: Sequence[_Speaker],
    tag_ids: frozenset[int],
    duration_ids: frozenset[int],
) -> TalkContent:
    """Turns the rows of a revision into the content of a talk or a panel.

    @param speakers: The people of the talk in their display order.
    @raises ValueError: If the people don't fit the format, such as a talk without a presenter.
    """
    by_role: Final[defaultdict[TalkSpeakerRole, list[int]]] = defaultdict(list)
    for speaker in speakers:
        by_role[speaker.role].append(speaker.contributor_id)
    presenters: Final = by_role.pop(TalkSpeakerRole.PRESENTER, [])
    match talk.fields.format:
        case TalkFormat.TALK:
            if by_role:
                message = f"The talk {talk.identity} has people with the roles {sorted(by_role)}."
                raise ValueError(message)
            return Talk(
                translations=talk.translations,
                notes=talk.fields.notes,
                tag_ids=tag_ids,
                duration_ids=duration_ids,
                presenters=presenters,
            )
        case TalkFormat.PANEL:
            if presenters:
                message = f"The panel {talk.identity} has presenters."
                raise ValueError(message)
            return Panel(
                translations=talk.translations,
                notes=talk.fields.notes,
                tag_ids=tag_ids,
                duration_ids=duration_ids,
                moderators=by_role[TalkSpeakerRole.MODERATOR],
                panelists=by_role[TalkSpeakerRole.PANELIST],
            )


async def _require_speakers(session: AsyncSession, talk_id: int, contributor_ids: frozenset[int]) -> None:
    contributors: Final = EVENT_CONTRIBUTOR.identities
    talks: Final = TALK.identities
    valid_ids: Final = await session.scalars(
        sa
        .select(contributors.c.id)
        .join(talks, talks.c.event_id == contributors.c.event_id)
        .where(
            talks.c.id == talk_id,
            contributors.c.id.in_(contributor_ids),
            contributors.c.kind == ContributorKind.SPEAKER,
        ),
    )
    invalid_ids: Final = contributor_ids - set(valid_ids)
    if invalid_ids:
        raise InvalidSpeakersError(invalid_ids)


async def _fetch_speakers(
    session: AsyncSession,
    revisions: Sequence[tuple[int, int]],
) -> defaultdict[int, list[_Speaker]]:
    """The people of each talk in their display order, by the ID of the talk.

    @param revisions: The ID and the revision of each talk.
    """
    table: Final = TALK.child_tables["speaker"]
    rows: Final = await session.execute(
        sa
        .select(table.c.talk_id, table.c.event_contributor_id, table.c.role)
        .where(sa.tuple_(table.c.talk_id, table.c.revision).in_(revisions))
        .order_by(table.c.talk_id, table.c.position),
    )
    speakers: Final[defaultdict[int, list[_Speaker]]] = defaultdict(list)
    for talk_id, contributor_id, role in rows:
        speakers[talk_id].append(_Speaker(contributor_id, TalkSpeakerRole(role)))
    return speakers


async def _fetch_references(
    session: AsyncSession,
    child_name: str,
    column_name: str,
    revisions: Sequence[tuple[int, int]],
) -> defaultdict[int, list[int]]:
    """The values of a key column of a child table for each talk, by the ID of the talk.

    @param revisions: The ID and the revision of each talk.
    """
    table: Final = TALK.child_tables[child_name]
    rows: Final = await session.execute(
        sa.select(table.c.talk_id, table.c[column_name]).where(
            sa.tuple_(table.c.talk_id, table.c.revision).in_(revisions)
        ),
    )
    references: Final[defaultdict[int, list[int]]] = defaultdict(list)
    for talk_id, reference in rows:
        references[talk_id].append(reference)
    return references
