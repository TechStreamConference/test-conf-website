"""Tests tags and talk durations against a real PostgreSQL database."""

from typing import Final

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.tables import TAG
from backend.models.tables import TALK_DURATION
from backend.models.tables import TagFields
from backend.models.tables import TagTranslationFields
from backend.models.tables import TalkDurationFields
from backend.revisions import ChildRow
from backend.revisions import MissingValuesError
from backend.revisions import RevisionContent
from backend.revisions import add_identity
from backend.revisions import add_revision
from backend.workflows import RevisionAction
from backend.workflows import RevisionState

pytestmark: Final = pytest.mark.integration


async def _add_tag(db: AsyncSession, texts: dict[str, str]) -> int:
    tag_id: Final = await add_identity(db, TAG)
    _ = await add_revision(
        db,
        TAG,
        tag_id,
        state=RevisionState.PUBLISHED,
        action=RevisionAction.CREATED,
        created_by=None,
        content=RevisionContent(
            fields=TagFields(light_color="#000000", dark_color="#ffffff"),
            children={
                "translation": [
                    ChildRow(key={"language_tag": language}, fields=TagTranslationFields(text=text))
                    for language, text in texts.items()
                ],
            },
        ),
    )
    return tag_id


@pytest.mark.asyncio
async def test_a_tag_has_a_text_per_language(db: AsyncSession) -> None:
    tag_id: Final = await _add_tag(db, {"de": "Sicherheit", "en": "Security"})
    translations: Final = TAG.child_views["translation"]

    rows: Final = await db.execute(
        sa.select(translations.c.language_tag, translations.c.text).where(translations.c.tag_id == tag_id),
    )

    assert {row.language_tag: row.text for row in rows} == {"de": "Sicherheit", "en": "Security"}


@pytest.mark.asyncio
async def test_a_tag_needs_a_text(db: AsyncSession) -> None:
    with pytest.raises(MissingValuesError):
        _ = await _add_tag(db, {"de": "Sicherheit", "en": " "})


@pytest.mark.parametrize("color", ["red", "#fff", "#FFFFFF", "#12345g", "123456"])
def test_colors_have_one_format(color: str) -> None:
    with pytest.raises(ValidationError):
        _ = TagFields(light_color=color, dark_color="#000000")
    with pytest.raises(ValidationError):
        _ = TagFields(light_color="#000000", dark_color=color)


@pytest.mark.asyncio
@pytest.mark.parametrize("minutes", [pytest.param(0, id="zero"), pytest.param(7, id="exists twice")])
async def test_durations_are_positive_and_unique(db: AsyncSession, minutes: int) -> None:
    _ = await add_identity(db, TALK_DURATION, minutes=7)

    with pytest.raises(IntegrityError):
        _ = await add_identity(db, TALK_DURATION, minutes=minutes)


@pytest.mark.asyncio
async def test_a_duration_can_be_removed_and_restored(db: AsyncSession) -> None:
    duration_id: Final = await add_identity(db, TALK_DURATION, minutes=7)
    durations: Final = TALK_DURATION.default_view
    is_available: Final = sa.select(sa.exists().where(durations.c.talk_duration_id == duration_id))

    for state, action, expected in [
        (RevisionState.PUBLISHED, RevisionAction.CREATED, True),
        (RevisionState.REMOVED, RevisionAction.REMOVED, False),
        (RevisionState.PUBLISHED, RevisionAction.RESTORED, True),
    ]:
        _ = await add_revision(
            db,
            TALK_DURATION,
            duration_id,
            state=state,
            action=action,
            created_by=None,
            content=RevisionContent(fields=TalkDurationFields()),
        )
        assert await db.scalar(is_available) is expected
