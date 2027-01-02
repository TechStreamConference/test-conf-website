from pathlib import Path
from typing import Final

import httpx
import pytest

from backend.config import SETTINGS
from backend.models.responses import ContentLanguageV1
from backend.models.responses import PrivacyPolicyResponseV1

pytestmark: Final = [
    pytest.mark.integration,
    pytest.mark.usefixtures("migrate_and_seed_database"),
]

_GERMAN = ContentLanguageV1(language_tag="de", name="Deutsch")
_ENGLISH = ContentLanguageV1(language_tag="en", name="English")

_DATA_PATH = Path(__file__).resolve().parents[2] / "backend" / "seed" / "data"


@pytest.mark.asyncio
@pytest.mark.parametrize("language_tag", ["de", "en"])
async def test_privacy_policy_route_returns_requested_language(language_tag: str) -> None:
    response: Final = httpx.get(
        f"{SETTINGS.backend_root_uri}/v1/privacy-policy",
        params={"language": language_tag},
    ).raise_for_status()
    page: Final = PrivacyPolicyResponseV1.model_validate(response.json())

    assert response.status_code == 200
    assert page.content == (_DATA_PATH / f"privacy-policy.{language_tag}.md").read_text(encoding="utf-8")
    assert page.language_details.available_languages == [_GERMAN, _ENGLISH]
    assert page.language_details.language_tag == language_tag
    assert page.language_details.is_language_fallback is False
