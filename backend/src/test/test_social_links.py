from datetime import date
from typing import Final
from uuid import uuid4

import pytest
from pydantic import ValidationError

from backend.models.tables import EventFields
from backend.models.tables import SocialLinkTypeFields
from backend.models.tables import SupporterFields
from backend.social_links import SocialLinkType

from .integration.content import event_fields


def _type_fields(icon_path: str = "M0 0z") -> SocialLinkTypeFields:
    return SocialLinkTypeFields(name="Web", icon_path=icon_path, icon_width=1, icon_height=1)


@pytest.mark.parametrize("path", ["M0 0z", "m1.5-2e3,4 A1 1 0 0 1 2 2 C1 2 3 4 5 6 S1 2 3 4 Q1 2 3 4 T1 2 H1 V2 L3 4"])
def test_path_data_of_icons_is_accepted(path: str) -> None:
    assert _type_fields(path).icon_path == path


@pytest.mark.parametrize("path", ["", "10 10", 'M0 0"/><script>', "M0 0<", "url(x)", "M0 0&#x41;", "<svg/>", "M0 0\n"])
def test_invalid_path_data_of_icons_is_refused(path: str) -> None:
    with pytest.raises(ValidationError):
        _ = _type_fields(path)


@pytest.mark.parametrize("size", [0, -1])
def test_icons_need_a_size(size: int) -> None:
    for name in ("icon_width", "icon_height"):
        with pytest.raises(ValidationError):
            _ = SocialLinkTypeFields.model_validate({**_type_fields().model_dump(), name: size})


@pytest.mark.parametrize(
    "host", ["", "youtube", "YouTube.com", "https://youtube.com", "youtube.com/a", "youtube.com:80"]
)
def test_known_hosts_have_to_be_host_names(host: str) -> None:
    with pytest.raises(ValidationError):
        _ = SocialLinkType.model_validate({"fields": _type_fields(), "hosts": {host}})


def test_events_and_supporters_need_web_addresses() -> None:
    url: Final = "javascript:alert(1)"
    event: Final = event_fields(date(2030, 1, 1)).model_dump()
    for name in ("discord_url", "twitch_url", "youtube_channel_url"):
        assert EventFields.model_validate({**event, name: "https://example.com"})
        with pytest.raises(ValidationError):
            _ = EventFields.model_validate({**event, name: url})
    with pytest.raises(ValidationError):
        _ = SupporterFields(
            name="Name",
            url=url,
            logo_id=uuid4(),
            dark_logo_id=None,
            visible_from=None,
            position=0,
        )
