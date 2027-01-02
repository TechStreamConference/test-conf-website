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
| `event` | One conference | as today, but trailer and press kit are stored files, see "Files" | auto publish |
| `global_value` | A text that is used on the whole website, such as the footer | as today | auto publish |
| `static_page` | A page with fixed text: the imprint, and new the privacy policy | text | auto publish |
| `administrator` | Gives an account admin rights | level: admin or owner (an owner can also manage admins) | auto publish |
| `participation_ban` | Bans a user from taking part in events, see below | internal note, such as the reason | auto publish |
| `event_contributor` | The profile of a speaker or team member for one event | name, short bio, bio, photo | review |
| `contributor_release` | Says when a speaker or team member becomes public at one event | public date | auto publish |
| `social_link_type` | A website or service that social links can lead to, such as GitHub | name, icon, known hosts (such as `github.com`) | auto publish |
| `social_link` | A link to a profile of a person, such as GitHub or YouTube | type, URL | review |
| `sponsor`, `media_partner` | A company or group that supports one event | name, URL, logos, alternative text for screen readers, copyright, public date, position in the list | auto publish |
| `tag` | A topic of a talk, such as "Rust" | text, one color for the light theme and one for the dark theme | auto publish |
| `talk_duration` | A length that speakers can choose for their talks | minutes | auto publish |
| `talk` | A talk or a panel discussion at one event | format (talk or panel), title, description, notes for the organizers, people, tags, possible durations | review |
| `schedule` | The whole program of one event, see "Schedule" | entries with track, start and length. An entry is a pause block with a title, or refers to a talk (live or extra video) | draft and publish |
| `talk_recording` | The video of a talk after the event | one link | auto publish |

An *extra video* is a talk that is not part of the live stream. It is published on YouTube, and its start is the time of the premiere.

A *track* is one row of the program. Today, an event has only one. With several tracks, talks could run at the same time.

### Participation ban

An admin can ban a user from taking part in all current and future events. A banned user:

- can still log in,
- can't apply, edit or copy a profile, or submit talks,
- loses the roles speaker and team member,
- is hidden on the public website at all events, also at old ones. Their talks stay, but without their name.

An admin can end the ban at any time. Then the person is visible again.

Admins and owners can't be banned. Otherwise, they could end their own ban. An owner has to remove their admin rights first. A banned user can't become an admin.

Removing a person is different: it affects only one event, and the person can apply again. It removes the person either as a speaker or as a team member, and hides them only there. Their talks stay, but without their name.

### Admin data is stored separately

The public dates of speakers and team members, the schedule and recording links are not part of the profile or the talk.

Example: a speaker changes their profile, and the change waits for approval. Then an admin sets the public date. If the date were part of the profile, this would create a new approved version of the profile. The waiting change would no longer be the latest version, so it would be lost.

Sponsors and media partners don't need this, because their changes don't wait for approval. Their public date and position are part of their content.

### Languages

- Translated: short bio, bio, talk texts, tags, titles of pause blocks, and the alternative text and copyright of sponsors and media partners. Names are not translated.
- Everything new needs German and English. Imported data may have only German. Admins add the missing English texts of old profiles and talks after go-live, in the administrator dashboard (block 7). Before somebody edits, copies or restores an old profile or talk, it needs English texts, too.

### Tags and durations of talks

Every talk and panel needs at least one tag and one possible duration before it can be approved. Imported talks need a tag, too, but no possible duration, because some old talks have none.

An admin can always remove a tag or a possible duration. Talks that already use it keep it, and the public still sees a removed tag there. Nobody can choose it anymore for other talks.

Two tags can't have the same text in the same language. Upper and lower case don't matter. Removed tags don't count, but this is checked again when a removed tag is restored.

### Social links

They belong to the person and are the same for all events. Their types are stored in the database, so that admins can manage them later. The name of a type is not translated. Its icon is stored as the path data of an SVG, so that it can follow the light and the dark theme. The known hosts are only used for a warning: admins see it during the review if a link doesn't fit its type. If a type is removed, all links of this type are hidden.

Every server starts with the 11 types of the old website, and Bluesky, Codeberg, Mastodon, Threads, TikTok and Xing.

### Privacy policy

The old website has none, so we need a new text. AI writes it in German and English, based on the data that the new website really stores and the services it uses. We check the facts. Before go-live, the text is updated for everything that later blocks add, such as emails and automatic translation.

## When is something public?

*Presenters* are the people who give a talk. A panel has moderators and panelists (guests) instead.

| What | Public when |
| --- | --- |
| Event | its `publish_date` is reached |
| Speaker or team member | the profile is approved, the **own date of this entry** is reached, and the person is not removed or banned |
| Sponsor or media partner | its **own date** is reached |
| Talk | all of this is true: it is approved, it is in the published schedule, `schedule_visible_from` of the event is reached, and all presenters are public. Removed and banned presenters don't count. |
| Panel | like a talk, but it does not wait for its people. People who are not public yet are left out. |
| Pause block | it is in the published schedule, and `schedule_visible_from` of the event is reached |

- Nothing of an event is public before the event itself is public.
- No date means hidden.
- Somebody who is both a speaker and a team member at the same event has two entries, each with its own date.
- The own dates replace `speakers_visible_from`, `team_members_visible_from`, `sponsors_visible_from` and `media_partners_visible_from` of the event. This lets us announce speakers in groups, as we did in 2025 and 2026. Only `schedule_visible_from` stays, because the schedule is published as a whole.
- The backend checks these rules. The API never returns hidden data, so the frontend can't show it by mistake.
- If a person is removed from an event or banned, their talks stay in the schedule without their name. A person counts as removed until an admin approves them again. A new application alone changes nothing. If the person comes back and their public date is not reached or not set, their talks are hidden again until that date.
- An admin can cancel a talk. It disappears from the public schedule immediately. Its time stays empty until the next version of the schedule is published.
- The link to a recording is public as soon as it is entered and the talk is public, even before the talk starts.

### Schedule

- The schedule of an event is always published as a whole. Changes are a draft that only admins see. Visitors see the last published version until the next one is published. A draft is only work in progress: no other admin has to approve it.
- A *pause block* is a longer break that visitors see, such as the lunch break. Short breaks between talks are not stored. They are the time between two talks.
- The schedule does not contain the talks. It only refers to them with a foreign key to the identity of the talk, not to one of its revisions. So a change of a talk does not change the schedule, and the published schedule shows the latest approved version of each talk.
- Items on the same track never overlap. The backend checks this.
- Locks and spare timelines, which only the editor needs, are added in block 7.

How admins plan the schedule, and how people accept their times, is described in the design of the administrator dashboard (#600).

## Roles

As described in the roles document. Block 2 contains:

- owners, admins and participation bans,
- new fields in the existing route `/me`: the roles of the logged-in user, and whether they are banned,
- checks that allow a route only for certain roles.

## Files

- Files are stored on the server in a Docker volume (a folder that is kept when the containers are replaced). The database stores name, type, size and uploader.
- File names are random, so nobody can guess the address of a file. A file never changes. A new version is a new file.
- The backend only serves an image while it is part of something public. So photos of banned or removed people, replaced photos, and photos that are not public yet can't be opened, even with the address. Logged-in admins can see all images. Other logged-in users can also see the images that they uploaded or that belong to their own profiles. This comes with the dashboards.
- Browsers keep images for one hour and then ask if they are still valid.
- Everyone who knows the address can open trailers, captions and press kits, even if they are not public yet or were replaced. Browsers can keep them forever.
- Images are converted to WebP (an image format with small files) in several sizes, for short loading times. The old files include JPEG, PNG, GIF and WebP.
- An event has a press kit, a trailer, a preview image for the trailer, and captions, separately for each language. All of them are optional. They are always stored files, so a trailer on YouTube is not possible.
- Trailers, captions and press kits are stored unchanged.

## Public API

For the current event, and for an event by year and number:

- speakers and team members, with their social links
- sponsors and media partners
- talks, with time, tags, speakers and recording
- pause blocks

The number of an event is not stored. It is calculated from the old versions of all events: the events of a year are numbered in the order in which they were first saved with a start date in this year. So a link to an event never leads to another event later, even if events are added, hidden or postponed. If an event moves to another year, it gets a new number there, and its old link still leads to it. Hidden events count, too, so the public numbers can have gaps.

The existing route `/globals` also returns the list of all public events, because the footer needs it on every page.

Also: the privacy policy, and files.

Internal data is never returned, such as notes for the organizers or email addresses.

## Data import

1. **Export:** reads a backup of the old website (database and images) and writes files. For staging, it replaces everything about people with made-up data: names, bios, photos, social links, talk titles, descriptions, possible durations and recording links. Events, sponsors, media partners, tags and times stay real. All speakers of an event get the same public date, and so do all team members, because the real dates could show who is behind a made-up name. The real times of the talks can still show this. We accept it, because the old schedule is public, and everything else about the person is made up.
2. **Import:** writes these files into an empty database, with the same checks as the rest of the backend.

- Exported data is never committed, because the repository is public. The only exception is the anonymized data for staging, after we have checked it. It contains no logos of sponsors.
- Staging gets a combination: the dev seeder imports the anonymized data and adds made-up data, such as several events in one year or more languages.
- The first version does not import accounts. They are added before the full test in block 8.
- Only public data is imported. Approved speakers without a public date are left out.
- Old talks with guests become panels, with the owner as the moderator. One of them is a talk with two presenters.
- Gaps of at least 45 minutes between live talks become pause blocks.
- Press kits and the trailer of 2024, with its preview image and captions, are not part of the backup. Somebody downloads them once from the old website and puts them into the export directory. The import stores them together with the other data. They are never committed, and staging doesn't get them.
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
