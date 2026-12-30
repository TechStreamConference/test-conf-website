from collections.abc import Callable
from pathlib import Path
from typing import Any
from typing import Final

import pytest
from pydantic import ValidationError

from backend.old_website.data import OldContributor
from backend.old_website.data import OldWebsiteData

type _Json = dict[str, Any]


def _profile(person: int) -> _Json:
    return {
        "person": person,
        "name": "Name",
        "photo": "photo.png",
        "translations": {"de": {"short_bio": "", "bio": ""}},
    }


def _data() -> _Json:
    return {
        "tags": [
            {
                "key": 1,
                "fields": {"light_color": "#000000", "dark_color": "#ffffff"},
                "translations": {"de": {"text": "Tag"}},
            },
        ],
        "talk_durations": [30],
        "people": [{"key": 1, "social_links": []}, {"key": 2, "social_links": []}],
        "events": [
            {
                "fields": {
                    "start_date": "2098-05-01",
                    "end_date": "2098-05-01",
                    "discord_url": None,
                    "twitch_url": None,
                    "youtube_channel_url": None,
                    "publish_date": None,
                    "call_for_papers_start": None,
                    "call_for_papers_end": None,
                    "frontpage_spotlight_date": None,
                    "sponsors_visible_from": None,
                    "media_partners_visible_from": None,
                    "team_members_visible_from": None,
                    "schedule_visible_from": None,
                },
                "translations": {
                    "de": {
                        "title": "Event",
                        "subtitle": "",
                        "presskit_url": None,
                        "trailer_url": None,
                        "trailer_poster_url": None,
                        "trailer_subtitles_url": None,
                        "description_headline": "",
                        "description": "",
                    },
                },
                "sponsors": [],
                "media_partners": [],
                "speakers": [{"profile": _profile(1), "visible_from": "2098-01-01T00:00:00Z"}],
                "team_members": [_profile(2)],
                "talks": [
                    {
                        "key": 1,
                        "format": "talk",
                        "translations": {"de": {"title": "Talk", "description": ""}},
                        "tags": [1],
                        "possible_durations": [30],
                        "recording_urls": [],
                        "presenters": [1],
                    },
                ],
                "schedule": [
                    {"kind": "talk", "talk_id": 1, "track": 1, "starts_at": "2098-05-01T08:00:00Z", "minutes": 30},
                ],
            },
        ],
    }


def test_data_survives_writing_and_reading(tmp_path: Path) -> None:
    data: Final = OldWebsiteData.model_validate(_data())

    data.write(tmp_path / "export")

    assert OldWebsiteData.read(tmp_path / "export") == data


def _repeat_tag(data: _Json) -> None:
    data["tags"] *= 2


def _repeat_speaker(data: _Json) -> None:
    data["events"][0]["speakers"] *= 2


def _use_unknown_person(data: _Json) -> None:
    data["events"][0]["team_members"][0]["person"] = 3


def _use_team_member_as_presenter(data: _Json) -> None:
    data["events"][0]["talks"][0]["presenters"] = [2]


def _use_unknown_tag(data: _Json) -> None:
    data["events"][0]["talks"][0]["tags"] = [2]


def _use_unknown_duration(data: _Json) -> None:
    data["events"][0]["talks"][0]["possible_durations"] = [45]


def _schedule_unknown_talk(data: _Json) -> None:
    data["events"][0]["schedule"][0]["talk_id"] = 2


def _remove_translations(data: _Json) -> None:
    data["events"][0]["translations"] = {}


def _add_unknown_field(data: _Json) -> None:
    data["people"][0]["email"] = "somebody@example.com"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (_repeat_tag, r"The tags \[1\] exist more than once"),
        (_repeat_speaker, r"has the speakers \[1\] more than once"),
        (_use_unknown_person, r"has the unknown people \[3\]"),
        (_use_team_member_as_presenter, r"The people \[2\] of the talk 1 are not speakers"),
        (_use_unknown_tag, r"The talk 1 has the unknown tags \[2\]"),
        (_use_unknown_duration, r"The talk 1 has the unknown durations \[45\]"),
        (_schedule_unknown_talk, r"has the unknown talks \[2\]"),
        (_remove_translations, "at least 1 item"),
        (_add_unknown_field, "Extra inputs are not permitted"),
    ],
)
def test_invalid_data_is_rejected(change: Callable[[_Json], None], message: str) -> None:
    data: Final = _data()
    change(data)

    with pytest.raises(ValidationError, match=message):
        _ = OldWebsiteData.model_validate(data)


@pytest.mark.parametrize("name", ["../photo.png", "/photo.png", "directory/photo.png", "..", ""])
def test_image_names_cannot_leave_the_directory(name: str) -> None:
    with pytest.raises(ValidationError):
        _ = OldContributor.model_validate({**_profile(1), "photo": name})
