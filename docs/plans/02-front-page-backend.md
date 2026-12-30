# Block 2: Backend for the Front Page

**Goal:** the backend stores and returns everything that the front page shows. A first version of the data import fills it with the data of the old website.

**Based on:** `docs/roles-and-permissions-design.md` and `docs/versioned-data-and-concurrency-design.md`. This plan only describes what is new or different.

## Not in this block

- Routes that change data, and the protection against conflicting changes (from block 3)
- The pages and routes to review changes, such as comments when an admin requests changes (block 6)
- Copying profiles, deleting accounts, VDO.Ninja links (block 6)
- Planning the schedule: the editor for admins, and the answers of each person (blocks 6 and 7)
- Managing admins, removing people from an event, inviting people to register (block 7)

## Data model

All entities are versioned: a change never overwrites old data. It adds a new version, called a revision.

There are three workflows:

- **Auto publish:** a change is active immediately. Used for data that only admins change.
- **Review:** a change waits until someone approves it. Until then, the last approved version stays active.
- **Draft and publish:** admins prepare a draft and publish it when it is ready. Until then, the last published version stays active.

| Entity | What it is | Content | Workflow |
| --- | --- | --- | --- |
| `event` | One conference | as today | auto publish |
| `global_value` | A text that is used on the whole website, such as the footer | as today | auto publish |
| `static_page` | A page with fixed text: the imprint, and new the privacy policy | text | auto publish |
| `administrator` | Gives an account admin rights | level: admin or owner (an owner can also manage admins) | auto publish |
| `participation_block` | Bans a user from taking part in events, see below | internal note, such as the reason | auto publish |
| `event_contributor` | The profile of a speaker or team member for one event | name, short bio, bio, photo | review |
| `speaker_release` | Says when a speaker becomes public at one event | public date | auto publish |
| `social_link` | A link to a profile of a person, such as GitHub or YouTube | type, URL | review |
| `sponsor`, `media_partner` | A company or group that supports one event | name, URL, logos, alternative text for screen readers, copyright | auto publish |
| `tag` | A topic of a talk, such as "Rust" | text, one color for the light theme and one for the dark theme | auto publish |
| `talk_duration` | A length that speakers can choose for their talks | minutes | auto publish |
| `talk` | A talk or a panel discussion at one event | format (talk or panel), title, description, notes for the organizers, people, tags, possible durations | review |
| `schedule` | The whole program of one event, see "Schedule" | entries with track, start and length. An entry is a pause block with a title, or refers to a talk (live or extra video) | draft and publish |
| `talk_recordings` | The videos of a talk after the event | one or more links | auto publish |

An *extra video* is a talk that is not part of the live stream. It is published on YouTube, and its start is the time of the premiere.

A *track* is one row of the program. Today, an event has only one. With several tracks, talks could run at the same time.

### Participation block

An admin can ban a user from taking part in all current and future events. (This has nothing to do with the blocks of the roadmap.) A banned user:

- can still log in,
- can't apply, edit or copy a profile, or submit talks,
- loses the roles speaker and team member,
- is hidden on the public website at all events, also at old ones. Their talks stay, but without their name.

An admin can end the ban at any time. Then the person is visible again.

Admins and owners can't be banned. Otherwise, they could end their own ban. An owner has to remove their admin rights first. A banned user can't become an admin.

Removing a person is different: it affects only one event, and the person can apply again. The person is hidden only at this event. Their talks stay there, too, but without their name.

### Admin data is stored separately

Public dates, the schedule and recording links are not part of the profile or the talk.

Example: a speaker changes their profile, and the change waits for approval. Then an admin sets the public date. If the date were part of the profile, this would create a new approved version of the profile. The waiting change would no longer be the latest version, so it would be lost.

### Languages

- Translated: short bio, bio, talk texts, tags, titles of pause blocks, and the alternative text and copyright of sponsors and media partners. Names are not translated.
- Everything new needs German and English. Imported data may have only German. Admins add the missing English texts of old profiles and talks after go-live, in the administrator dashboard (block 7).

### Tags and durations of talks

Every talk and panel needs at least one tag and one possible duration before it can be approved. Imported talks are an exception, because some old talks have no possible durations.

### Social links

They belong to the person and are the same for all events. The types are fixed in the code, because each type needs an icon in the frontend.

### Privacy policy

The old website has none, so we need a new text. AI writes it in German and English, based on the data that the new website really stores and the services it uses. We check the facts. Before go-live, the text is updated for everything that later blocks add, such as emails and automatic translation.

## When is something public?

*Presenters* are the people who give a talk. A panel has moderators and panelists (guests) instead.

| What | Public when |
| --- | --- |
| Event | its `publish_date` is reached |
| Speaker | the profile is approved, the **own date of the speaker** is reached, and the person is not removed or banned. No date means hidden. |
| Team members | the profile is approved, `team_members_visible_from` of the event is reached, and the person is not removed or banned |
| Sponsors | `sponsors_visible_from` of the event is reached |
| Media partners | `media_partners_visible_from` of the event is reached |
| Talk | all of this is true: it is approved, it is in the published schedule, `schedule_visible_from` of the event is reached, and all presenters are public. Removed and banned presenters don't count. |
| Panel | like a talk, but it does not wait for its people. People who are not public yet are left out. |
| Pause block | it is in the published schedule, and `schedule_visible_from` of the event is reached |

- The own date of each speaker replaces `speakers_visible_from` of the event. This lets us announce speakers in groups, as we did in 2025 and 2026.
- The backend checks these rules. The API never returns hidden data, so the frontend can't show it by mistake.
- If a person is removed from an event or banned, their talks stay in the schedule without their name. An admin can cancel a talk if it should disappear.

### Schedule

- The schedule of an event is always published as a whole. Changes are a draft that only admins see. Visitors see the last published version until the next one is published. A draft is only work in progress: no other admin has to approve it.
- A *pause block* is a longer break that visitors see, such as the lunch break. Short breaks between talks are not stored. They are the time between two talks.
- The schedule does not contain the talks. It only refers to them with a foreign key to the identity of the talk, not to one of its revisions. So a change of a talk does not change the schedule, and the published schedule shows the latest approved version of each talk.
- Items on the same track never overlap. The backend checks this.
- Locks and spare timelines, which only the editor needs, are added in block 7.

How admins plan the schedule, and how people accept their times, is described in the design of the administrator dashboard (#600).

## Roles

As described in the roles document. Block 2 contains:

- owners, admins and participation blocks,
- new fields in the existing route `/me`: the roles of the logged-in user, and whether they are banned,
- checks that allow a route only for certain roles.

## Files

- Files are stored on the server in a Docker volume (a folder that is kept when the containers are replaced). The database stores name, type, size and uploader.
- File names are random, so nobody can guess the address of a photo that is not public yet. A file never changes. A new version is a new file, so browsers can cache files forever.
- Images are converted to WebP (an image format with small files) in several sizes, for short loading times. The old files include JPEG, PNG, GIF and WebP.
- Trailers, captions and press kits are stored unchanged.

## Public API

For the current event, and for an event by year and number:

- speakers and team members, with their social links
- sponsors and media partners
- talks, with time, tags, speakers and recordings
- pause blocks

The existing route `/globals` also returns the list of all public events, because the footer needs it on every page.

Also: the privacy policy, and files.

Internal data is never returned, such as notes for the organizers or email addresses.

## Data import

1. **Export:** reads a backup of the old website (database and images) and writes files. For staging, it replaces everything about people with made-up data: names, bios, photos, social links, talk titles, descriptions and recording links. Events, sponsors, tags and times stay real.
2. **Import:** writes these files into an empty database, with the same checks as the rest of the backend.

- Exported data is never committed, because the repository is public. The only exception is the anonymized data for staging, after we have checked it. It contains no logos of sponsors.
- Staging gets a combination: the dev seeder imports the anonymized data and adds made-up data, such as several events in one year or more languages.
- The first version does not import accounts. They are added before the full test in block 8.
- Only public data is imported. Approved speakers without a public date are left out.
- Old talks with guests become panels, with the owner as the moderator. One of them is a talk with two presenters.
- Gaps of at least 45 minutes between live talks become pause blocks.
- Press kits and the trailer are not part of the backup. They are added separately.
- Profiles and talks are imported in German only. The English texts of old events and correct subtitles follow in block 8.

What the backup from December 28 contains:

| Data | Number |
| --- | --- |
| Events | 3 |
| Public speaker profiles | 62 |
| Public team profiles | 15 |
| Social links | 181 |
| Talks, including 7 with guests | 58 |
| Sponsors and media partners | 19 |
| Images | 106 |
| Users | 60, of which 12 have no account (they can't log in, an admin entered them) |

### Accounts and passwords

The old website does not store real passwords, only bcrypt hashes (values from which the password can't be read). We tested the import with made-up accounts in a local ZITADEL v4.17.1, the version on our server:

- ZITADEL accepts the hashes. **Users can keep their passwords.**
- Email addresses can be imported as verified, so users don't have to confirm them again.
- All usernames that the old website allows are accepted.
- We can choose the user IDs. A second import of the same user is rejected, so there are no duplicates.
- ZITADEL allows several users with the same email address. The import has to check this itself.
- ZITADEL needs a first and a last name, but the old website has only a username. The import uses the username as the first name and "-" as the last name.

## Tests

- For each public date: data is hidden before it and visible after it.
- Items on the same track can't overlap.
- A draft of the schedule is never public, and it doesn't change the published version.
- Removed and banned people are never public, but their talks are.
- Changes that are waiting, rejected or removed are never public.
- CI runs the import with small, made-up data.
