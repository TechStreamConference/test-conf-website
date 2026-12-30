"""Replaces everything about people in the exported data of the old website."""

import random
from collections.abc import Mapping
from typing import Final
from typing import final

from faker import Faker

from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import SocialLinkFields
from backend.models.tables import SocialLinkType
from backend.models.tables import TalkTranslationFields
from backend.old_website.data import DRAWN_IMAGE
from backend.old_website.data import OldContributor
from backend.old_website.data import OldEvent
from backend.old_website.data import OldPanel
from backend.old_website.data import OldPerson
from backend.old_website.data import OldSpeaker
from backend.old_website.data import OldSupporter
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.schedules import TalkEntry

_MAX_SOCIAL_LINKS = 4
_MAX_POSSIBLE_DURATIONS = 3


def anonymize(data: OldWebsiteData, *, seed: int) -> OldWebsiteData:
    """Replaces the names, bios, photos, social links and release dates of people, the texts and possible durations of
    talks, and the links to recordings with made-up ones, and the logos with drawn ones. People and talks also get new
    keys.

    Events, the names and links of sponsors and media partners, tags and the times of talks stay real.

    @param seed: The same seed always creates the same data. Whoever knows it can find out the order of the old keys.
    """
    return _Anonymizer(data, seed).run()


def _new_keys(old_keys: list[int], rng: random.Random) -> dict[int, int]:
    """Numbers the keys from 1 in a random order."""
    shuffled: Final = rng.sample(old_keys, len(old_keys))
    return {old_key: new_key for new_key, old_key in enumerate(shuffled, start=1)}


@final
class _Anonymizer:
    def __init__(self, data: OldWebsiteData, seed: int) -> None:
        self._data: Final = data
        self._rng: Final = random.Random(seed)  # noqa: S311  # Only for made-up data, not cryptography.
        self._faker: Final = Faker("de_DE")
        self._faker.seed_instance(seed)
        self._people: Final = _new_keys([person.key for person in data.people], self._rng)
        self._talks: Final = _new_keys([talk.key for event in data.events for talk in event.talks], self._rng)
        self._names: Final[Mapping[int, str]] = {
            person: f"{self._faker.unique.first_name()} {self._faker.unique.last_name()}"
            for person in sorted(self._people.values())
        }

    def run(self) -> OldWebsiteData:
        return OldWebsiteData(
            tags=self._data.tags,
            talk_durations=self._data.talk_durations,
            people=[self._person(person) for person in sorted(self._people.values())],
            events=[self._event(event) for event in self._data.events],
        )

    def _person(self, person: int) -> OldPerson:
        link_types: Final = self._rng.sample(list(SocialLinkType), self._rng.randint(0, _MAX_SOCIAL_LINKS))
        return OldPerson(
            key=person,
            social_links=[
                SocialLinkFields(type=link_type, url=f"https://example.com/{link_type}/{person}")
                for link_type in link_types
            ],
        )

    def _event(self, event: OldEvent) -> OldEvent:
        first_release: Final = min((speaker.visible_from for speaker in event.speakers), default=None)
        return OldEvent(
            fields=event.fields,
            translations=event.translations,
            sponsors=[self._supporter(sponsor) for sponsor in event.sponsors],
            media_partners=[self._supporter(media_partner) for media_partner in event.media_partners],
            speakers=[
                OldSpeaker(profile=self._contributor(person), visible_from=first_release)
                for person in sorted(self._people[speaker.profile.person] for speaker in event.speakers)
                if first_release is not None
            ],
            team_members=[
                self._contributor(person)
                for person in sorted(self._people[team_member.person] for team_member in event.team_members)
            ],
            talks=sorted((self._talk(talk) for talk in event.talks), key=lambda talk: talk.key),
            schedule=[
                entry.model_copy(update={"talk_id": self._talks[entry.talk_id]})
                if isinstance(entry, TalkEntry)
                else entry
                for entry in event.schedule
            ],
        )

    def _contributor(self, person: int) -> OldContributor:
        return OldContributor(
            person=person,
            name=self._names[person],
            photo=DRAWN_IMAGE,
            translations={
                "de": EventContributorTranslationFields(
                    short_bio=self._faker.sentence(nb_words=8),
                    bio=self._faker.paragraph(nb_sentences=6),
                ),
            },
        )

    def _supporter(self, supporter: OldSupporter) -> OldSupporter:
        return OldSupporter(
            name=supporter.name,
            url=supporter.url,
            logo=DRAWN_IMAGE,
            dark_logo=None if supporter.dark_logo is None else DRAWN_IMAGE,
            translations=supporter.translations,
        )

    def _talk(self, talk: OldTalk | OldPanel) -> OldTalk | OldPanel:
        key: Final = self._talks[talk.key]
        translations: Final = {
            "de": TalkTranslationFields(
                title=self._faker.sentence(nb_words=6).rstrip("."),
                description=self._faker.paragraph(nb_sentences=8),
            ),
        }
        recording_urls: Final = [
            f"https://example.com/recordings/{key}/{number}" for number, _ in enumerate(talk.recording_urls, start=1)
        ]
        durations: Final = self._data.talk_durations
        # Some old talks have no possible durations, which the import has to support.
        duration_count: Final = self._rng.randint(1, _MAX_POSSIBLE_DURATIONS) if talk.possible_durations else 0
        possible_durations: Final = sorted(self._rng.sample(durations, min(duration_count, len(durations))))
        match talk:
            case OldTalk():
                return OldTalk(
                    key=key,
                    translations=translations,
                    tags=talk.tags,
                    possible_durations=possible_durations,
                    recording_urls=recording_urls,
                    presenters=[self._people[person] for person in talk.presenters],
                )
            case OldPanel():
                return OldPanel(
                    key=key,
                    translations=translations,
                    tags=talk.tags,
                    possible_durations=possible_durations,
                    recording_urls=recording_urls,
                    moderators=[self._people[person] for person in talk.moderators],
                    panelists=[self._people[person] for person in talk.panelists],
                )
