"""Tests the seeder of the production data and the helpers of all seeders."""

import itertools
from typing import Final
from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from backend import social_links
from backend.content_languages import SUPPORTED_DISPLAY_LANGUAGES
from backend.models.tables import GLOBAL_VALUE
from backend.models.tables import STATIC_PAGE
from backend.models.tables import GlobalKey
from backend.models.tables import GlobalValueFields
from backend.models.tables import GlobalValueTranslationFields
from backend.models.tables import StaticPageKind
from backend.revisions import ChildRow
from backend.revisions import MissingChildRowsError
from backend.revisions import RevisionContent
from backend.seed import content
from backend.seed.content import seed_translated_content
from backend.seed.prod import seed_prod
from backend.versioned_entities import VersionedEntity


def _session(latest_revision: int | None = None) -> Mock:
    session: Final = Mock(spec=AsyncSession)
    session.execute = AsyncMock(return_value=Mock(mappings=Mock(return_value=Mock(first=Mock(return_value=None)))))
    identities: Final = itertools.count(1)

    async def scalar(statement: object) -> int | None:
        # The only statement with a scalar result besides the insert of an identity reads the latest revision.
        return next(identities) if getattr(statement, "is_insert", False) else latest_revision

    session.scalar = AsyncMock(side_effect=scalar)
    return session


@pytest.mark.asyncio
async def test_prod_seeder_provides_every_static_page_and_global_value() -> None:
    """In all supported display languages."""
    with patch.object(content, "add_revision", wraps=content.add_revision) as add_revision:
        await seed_prod(_session())

    languages: Final[dict[tuple[str, object], set[object]]] = {}
    for call in add_revision.await_args_list:
        entity: VersionedEntity = call.args[1]
        rows: list[ChildRow] = call.kwargs["content"].children["translation"]
        languages[entity.name, call.args[2]] = {row.key["language_tag"] for row in rows}
    expected: Final = {
        *((STATIC_PAGE.name, kind) for kind in StaticPageKind),
        *((GLOBAL_VALUE.name, key) for key in GlobalKey),
    }
    assert expected <= languages.keys()
    assert all(SUPPORTED_DISPLAY_LANGUAGES <= tags for tags in languages.values())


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
async def test_prod_seeder_provides_every_type_of_links() -> None:
    with patch.object(social_links, "add_revision", wraps=social_links.add_revision) as add_revision:
        await seed_prod(_session())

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
