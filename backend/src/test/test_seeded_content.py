"""Every seeder has to provide all translated content. That it does so in all supported display languages is checked
when the content is written.
"""

import itertools
from collections.abc import Awaitable
from collections.abc import Callable
from pathlib import Path
from typing import Final
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend import events
from backend import social_links
from backend.config import SETTINGS
from backend.content_languages import SUPPORTED_DISPLAY_LANGUAGES
from backend.models.tables import EVENT
from backend.models.tables import EVENT_CONTRIBUTOR
from backend.models.tables import GLOBAL_VALUE
from backend.models.tables import MEDIA_PARTNER
from backend.models.tables import SPONSOR
from backend.models.tables import STATIC_PAGE
from backend.models.tables import TAG
from backend.models.tables import GlobalKey
from backend.models.tables import GlobalValueFields
from backend.models.tables import GlobalValueTranslationFields
from backend.models.tables import StaticPageKind
from backend.models.tables import StoredImage
from backend.models.tables import User
from backend.revisions import ChildRow
from backend.revisions import MissingChildRowsError
from backend.revisions import RevisionContent
from backend.seed import content
from backend.seed.content import seed_translated_content
from backend.seed.dev import seed_dev
from backend.seed.prod import seed_prod
from backend.versioned_entities import VersionedEntity

type _Seeder = Callable[[AsyncSession], Awaitable[None]]

_SEEDERS: dict[str, _Seeder] = {
    "dev": lambda session: seed_dev(session, num_users=1, seed=1),
    "prod": seed_prod,
}


@pytest.fixture(autouse=True)
def files_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(SETTINGS, "files_directory", tmp_path)


def _session(latest_revision: int | None = None) -> Mock:
    session: Final = Mock(spec=AsyncSession)
    session.execute = AsyncMock(return_value=Mock(mappings=Mock(return_value=Mock(first=Mock(return_value=None)))))
    identities: Final = itertools.count(1)

    async def scalar(statement: object) -> int | None:
        # The only statement with a scalar result besides the insert of an identity reads the latest revision.
        return next(identities) if getattr(statement, "is_insert", False) else latest_revision

    session.scalar = AsyncMock(side_effect=scalar)
    added: Final[list[object]] = []

    def add(row: object) -> None:
        added.append(row)
        if isinstance(row, User):
            row.id = next(identities)

    session.add.side_effect = add

    async def get(model: type, identity: object) -> object | None:
        key: Final = "file_id" if model is StoredImage else "id"
        return next((row for row in added if isinstance(row, model) and getattr(row, key) == identity), None)

    session.get = AsyncMock(side_effect=get)
    return session


async def _seeded_languages(seeder: _Seeder) -> dict[tuple[str, object], set[object]]:
    """Runs the seeder and returns the languages of each entity that it adds, by entity name and identity."""
    with (
        patch.object(content, "add_revision", wraps=content.add_revision) as add_revision,
        patch.object(events, "add_revision", new=add_revision),
    ):
        await seeder(_session())
    languages: Final[dict[tuple[str, object], set[object]]] = {}
    for call in add_revision.await_args_list:
        entity: VersionedEntity = call.args[1]
        rows: list[ChildRow] = call.kwargs["content"].children["translation"]
        languages[entity.name, call.args[2]] = {row.key["language_tag"] for row in rows}
    return languages


@pytest.mark.asyncio
@pytest.mark.parametrize("seeder", _SEEDERS.values(), ids=_SEEDERS.keys())
async def test_seeders_provide_every_static_page_and_global_value(seeder: _Seeder) -> None:
    languages: Final = await _seeded_languages(seeder)

    expected: Final = {
        *((STATIC_PAGE.name, kind) for kind in StaticPageKind),
        *((GLOBAL_VALUE.name, key) for key in GlobalKey),
    }
    assert expected <= languages.keys()
    assert all(SUPPORTED_DISPLAY_LANGUAGES <= tags for tags in languages.values())


@pytest.mark.asyncio
async def test_dev_seeder_provides_events_and_the_people_and_companies_around_them() -> None:
    languages: Final = await _seeded_languages(_SEEDERS["dev"])

    assert {EVENT.name, EVENT_CONTRIBUTOR.name, SPONSOR.name, MEDIA_PARTNER.name, TAG.name} <= {
        name for name, _ in languages
    }


@pytest.mark.asyncio
async def test_seeding_content_without_a_supported_display_language_is_rejected() -> None:
    with pytest.raises(MissingChildRowsError) as exc_info:
        await seed_translated_content(
            _session(),
            GLOBAL_VALUE,
            GlobalKey.FOOTER_TEXT,
            fields=GlobalValueFields(),
            translations={"de": GlobalValueTranslationFields(value="Fußzeile")},
        )

    assert exc_info.value.child_name == "translation"
    assert exc_info.value.missing_keys == {("en",)}


@pytest.mark.asyncio
async def test_seeding_never_overwrites_existing_content() -> None:
    session: Final = _session(latest_revision=1)

    with pytest.raises(RuntimeError, match="already exists"):
        await seed_prod(session)

    session.execute.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("seeder", _SEEDERS.values(), ids=_SEEDERS.keys())
async def test_seeders_provide_every_type_of_links(seeder: _Seeder) -> None:
    with patch.object(social_links, "add_revision", wraps=social_links.add_revision) as add_revision:
        await seeder(_session())

    contents: Final[list[RevisionContent]] = [call.kwargs["content"] for call in add_revision.await_args_list]
    hosts: Final = {
        content.fields.model_dump()["name"]: {row.key["host"] for row in content.children["host"]}
        for content in contents
    }
    assert hosts == {
        "Bluesky": {"bsky.app"},
        "Codeberg": {"codeberg.org"},
        "Discord": {"discord.com", "discord.gg"},
        "Facebook": {"facebook.com"},
        "Git": set(),
        "GitHub": {"github.com"},
        "GitLab": set(),
        "Instagram": {"instagram.com"},
        "LinkedIn": {"linkedin.com"},
        "Mastodon": set(),
        "Threads": {"threads.com", "threads.net"},
        "TikTok": {"tiktok.com"},
        "Twitch": {"twitch.tv"},
        "Website": set(),
        "X": {"twitter.com", "x.com"},
        "Xing": {"xing.com"},
        "YouTube": {"youtu.be", "youtube.com"},
    }
