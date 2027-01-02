from typing import Final
from unittest.mock import AsyncMock
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi import Response

from backend.models.responses import ContentLanguageV1
from backend.models.responses import PrivacyPolicyResponseV1
from backend.routes.v1.privacy_policy import get_privacy_policy


def _page(language_tag: str) -> tuple[str, str, str]:
    return (language_tag, f"Privacy policy ({language_tag})", f"Language ({language_tag})")


def _language(language_tag: str) -> ContentLanguageV1:
    return ContentLanguageV1(language_tag=language_tag, name=f"Language ({language_tag})")


def _session_with_pages(rows: list[tuple[str, str, str]]) -> AsyncMock:
    session: Final = AsyncMock()
    session.execute.return_value = Mock(all=Mock(return_value=rows))
    return session


@pytest.mark.asyncio
async def test_privacy_policy_returns_requested_language() -> None:
    response: Final = Response()
    session: Final = _session_with_pages([_page("de"), _page("en")])

    result: Final = await get_privacy_policy(["de"], response, session)

    assert isinstance(result, PrivacyPolicyResponseV1)
    assert result.content == "Privacy policy (de)"
    assert result.language_details.available_languages == [_language("de"), _language("en")]
    assert result.language_details.language_tag == "de"
    assert result.language_details.is_language_fallback is False
    assert response.headers["Content-Language"] == "de"


@pytest.mark.asyncio
async def test_privacy_policy_raises_exception_when_not_found() -> None:
    response: Final = Response()
    session: Final = _session_with_pages([])

    with pytest.raises(HTTPException) as exc_info:
        _ = await get_privacy_policy(["de"], response, session)
    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Privacy policy not found in the database."
