"""Tests reading people whose roles don't fit the format of their talk. The database rejects such rows."""

from typing import Final

import pytest

from backend.models.tables import TalkFields
from backend.models.tables import TalkFormat
from backend.models.tables import TalkSpeakerRole
from backend.models.tables import TalkTranslationFields
from backend.talks import _Speaker  # type: ignore[reportPrivateUsage]
from backend.talks import _talk_content  # type: ignore[reportPrivateUsage]
from backend.translations import TranslatedEntity


@pytest.mark.parametrize(
    ("talk_format", "role"),
    [
        (TalkFormat.TALK, TalkSpeakerRole.MODERATOR),
        (TalkFormat.TALK, TalkSpeakerRole.PANELIST),
        (TalkFormat.PANEL, TalkSpeakerRole.PRESENTER),
    ],
)
def test_reading_a_role_that_does_not_fit_the_format_fails(talk_format: TalkFormat, role: TalkSpeakerRole) -> None:
    talk: Final = TranslatedEntity(
        identity=1,
        revision=1,
        fields=TalkFields(format=talk_format, notes=None),
        translations={"de": TalkTranslationFields(title="Titel", description="Beschreibung")},
        language_names={"de": "Deutsch"},
    )
    presenter: Final = _Speaker(1, TalkSpeakerRole.PRESENTER)

    with pytest.raises(ValueError, match=r"has (people with the roles|presenters)"):
        _ = _talk_content(talk, [presenter, _Speaker(2, role)], frozenset(), frozenset())
