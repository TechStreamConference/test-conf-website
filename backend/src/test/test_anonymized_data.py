"""Checks that the committed data of the old website contains nothing about real people."""

from typing import Final

from backend.old_website.data import IMAGES_DIRECTORY_NAME
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.seed.dev import OLD_WEBSITE_DIRECTORY

_MADE_UP_URL = "https://example.com/"


def test_committed_data_contains_no_real_links_and_images() -> None:
    data: Final = OldWebsiteData.read(OLD_WEBSITE_DIRECTORY)

    urls: Final = [link.url for person in data.people for link in person.social_links]
    urls.extend(talk.recording_url for event in data.events for talk in event.talks if talk.recording_url is not None)
    assert urls
    assert all(url.startswith(_MADE_UP_URL) for url in urls)
    assert data.image_names == frozenset()
    assert data.event_file_names == frozenset()
    assert not (OLD_WEBSITE_DIRECTORY / IMAGES_DIRECTORY_NAME).exists()


def test_committed_data_is_marked_as_anonymized() -> None:
    assert OldWebsiteData.read(OLD_WEBSITE_DIRECTORY).anonymized


def test_committed_people_of_an_event_have_the_same_public_date() -> None:
    for event in OldWebsiteData.read(OLD_WEBSITE_DIRECTORY).events:
        for contributors in (event.speakers, event.team_members):
            assert len({contributor.visible_from for contributor in contributors}) == 1


def test_committed_guests_are_sorted_by_their_new_keys() -> None:
    for event in OldWebsiteData.read(OLD_WEBSITE_DIRECTORY).events:
        for talk in event.talks:
            guests = talk.presenters[1:] if isinstance(talk, OldTalk) else talk.panelists
            assert guests == sorted(guests)
