"""Checks that the committed data of the old website contains nothing about real people."""

from typing import Final

from backend.old_website.data import IMAGES_DIRECTORY_NAME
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
    assert not (OLD_WEBSITE_DIRECTORY / IMAGES_DIRECTORY_NAME).exists()
