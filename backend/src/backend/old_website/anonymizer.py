"""Replaces everything about people in the exported data of the old website."""

import random
from collections.abc import Iterable
from collections.abc import Mapping
from datetime import datetime
from typing import Final
from typing import final

from faker import Faker

from backend.models.tables import EventContributorTranslationFields
from backend.models.tables import TalkTranslationFields
from backend.old_website.data import DRAWN_IMAGE
from backend.old_website.data import OLD_LANGUAGE
from backend.old_website.data import OldContributor
from backend.old_website.data import OldEvent
from backend.old_website.data import OldPanel
from backend.old_website.data import OldPerson
from backend.old_website.data import OldSocialLink
from backend.old_website.data import OldSupporter
from backend.old_website.data import OldTalk
from backend.old_website.data import OldWebsiteData
from backend.schedules import TalkEntry

# Names of types of links that every server starts with.
LINK_TYPE_NAMES = ("Website", "GitHub", "LinkedIn", "Twitch", "YouTube")

_MAX_SOCIAL_LINKS = 4
_MAX_POSSIBLE_DURATIONS = 3


def anonymize(data: OldWebsiteData, *, seed: int) -> OldWebsiteData:
    """Replaces the names, bios, photos, social links and release dates of people, the texts and possible durations of
    talks, and the links to recordings with made-up ones, and the logos with drawn ones. People and talks also get new
    keys in a random order. The files of events are left out.

    Events, the names and links of sponsors and media partners, tags and the times of talks stay real.

    @param seed: The same seed always creates the same texts, links and durations for the same new keys.
    """
    return _Anonymizer(data, seed).run()


def _new_keys(old_keys: list[int]) -> dict[int, int]:
    """Numbers the keys from 1 in a random order, which doesn't depend on the seed. Otherwise, somebody could calculate
    it from the made-up texts.
    """
    shuffled: Final = random.SystemRandom().sample(old_keys, len(old_keys))
    return {old_key: new_key for new_key, old_key in enumerate(shuffled, start=1)}


@final
class _Anonymizer:
    def __init__(self, data: OldWebsiteData, seed: int) -> None:
        self._data: Final = data
        self._rng: Final = random.Random(seed)  # noqa: S311  # Only for made-up data, not cryptography.
        self._faker: Final = Faker("de_DE")
        self._faker.seed_instance(seed)
        self._people: Final = _new_keys([person.key for person in data.people])
        self._talks: Final = _new_keys([talk.key for event in data.events for talk in event.talks])
        self._names: Final[Mapping[int, str]] = {
            person: f"{self._faker.unique.first_name()} {self._faker.unique.last_name()}"
            for person in sorted(self._people.values())
        }

    def run(self) -> OldWebsiteData:
        return OldWebsiteData(
            anonymized=True,
            tags=self._data.tags,
            talk_durations=self._data.talk_durations,
            people=[self._person(person) for person in sorted(self._people.values())],
            events=[self._event(event) for event in self._data.events],
        )

    def _person(self, person: int) -> OldPerson:
        link_types: Final = self._rng.sample(LINK_TYPE_NAMES, self._rng.randint(0, _MAX_SOCIAL_LINKS))
        return OldPerson(
            key=person,
            social_links=[
                OldSocialLink(type_name=type_name, url=f"https://example.com/{type_name.lower()}/{person}")
                for type_name in link_types
            ],
        )

    def _event(self, event: OldEvent) -> OldEvent:
        return OldEvent(
            fields=event.fields,
            translations={
                language: texts.model_copy(
                    update={"presskit": None, "trailer": None, "trailer_poster": None, "trailer_subtitles": None},
                )
                for language, texts in event.translations.items()
            },
            sponsors=[self._supporter(sponsor) for sponsor in event.sponsors],
            media_partners=[self._supporter(media_partner) for media_partner in event.media_partners],
            speakers=self._contributors(event.speakers),
            team_members=self._contributors(event.team_members),
            # The order in which the texts are made up must not show the order of the old keys either.
            talks=[self._talk(talk) for talk in sorted(event.talks, key=lambda talk: self._talks[talk.key])],
            schedule=[
                entry.model_copy(update={"talk_id": self._talks[entry.talk_id]})
                if isinstance(entry, TalkEntry)
                else entry
                for entry in event.schedule
            ],
        )

    def _contributors(self, contributors: list[OldContributor]) -> list[OldContributor]:
        """All of them get the same date, since their real dates could show who they are."""
        first_release: Final = min((contributor.visible_from for contributor in contributors), default=None)
        if first_release is None:
            return []
        return [
            self._contributor(person, first_release)
            for person in self._new_people(contributor.person for contributor in contributors)
        ]

    def _new_people(self, people: Iterable[int]) -> list[int]:
        """The new keys of people, without their old order."""
        return sorted(self._people[person] for person in people)

    def _contributor(self, person: int, visible_from: datetime) -> OldContributor:
        return OldContributor(
            person=person,
            name=self._names[person],
            photo=DRAWN_IMAGE,
            visible_from=visible_from,
            translations={
                OLD_LANGUAGE: EventContributorTranslationFields(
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
            visible_from=supporter.visible_from,
            translations=supporter.translations,
        )

    def _talk(self, talk: OldTalk | OldPanel) -> OldTalk | OldPanel:
        key: Final = self._talks[talk.key]
        translations: Final = {
            OLD_LANGUAGE: TalkTranslationFields(
                title=self._faker.sentence(nb_words=6).rstrip("."),
                description=self._faker.paragraph(nb_sentences=8),
            ),
        }
        recording_url: Final = None if talk.recording_url is None else f"https://example.com/recordings/{key}"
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
                    recording_url=recording_url,
                    # The owner of the talk stays first.
                    presenters=[self._people[talk.presenters[0]], *self._new_people(talk.presenters[1:])],
                )
            case OldPanel():
                return OldPanel(
                    key=key,
                    translations=translations,
                    tags=talk.tags,
                    possible_durations=possible_durations,
                    recording_url=recording_url,
                    moderators=self._new_people(talk.moderators),
                    panelists=self._new_people(talk.panelists),
                )
