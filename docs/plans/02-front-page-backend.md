# Block 2: Backend for the Front Page

**Goal:** the backend stores and returns everything that the front page shows. A first version of the data import fills it with the data of the old website.

**Based on:** `docs/roles-and-permissions-design.md` and `docs/versioned-data-and-concurrency-design.md`. This plan only describes what is new or different.

## Not in this block

- Routes that change data, and the protection against conflicting changes (from block 3)
- Review workflow, such as comments when an admin requests changes (block 6)
- Copying profiles, deleting accounts, VDO.Ninja links (block 6)
- Managing admins, removing people from an event, inviting people to register (block 7)

## Data model

All entities are versioned.

| Entity | Belongs to | Content | Workflow |
| --- | --- | --- | --- |
| `event`, `global_value`, `static_page` | – | as today, plus the privacy policy | auto publish |
| `administrator` | account | level | auto publish |
| `participation_block` | user | note | auto publish |
| `event_contributor` | user, event | name, short bio, bio, photo | review |
| `speaker_release` | contributor | public date of a speaker | auto publish |
| `social_link` | user | type, URL | review |
| `sponsor`, `media_partner` | event | name, URL, logos, alternative text, copyright | auto publish |
| `tag` | – | text, color | auto publish |
| `talk_duration` | – | allowed minutes | auto publish |
| `talk` | event | format, title, description, notes, speakers, tags, possible durations | review |
| `time_slot` | event | start, duration, live or extra video | auto publish |
| `talk_schedule` | talk | time slot | review |
| `talk_recordings` | talk | one or more links | auto publish |

### Admin data is stored separately

Public dates, time slots and recording links are not part of the profile or the talk.

Example: a speaker changes their profile, and the change waits for approval. Then an admin sets the public date. If the date were part of the profile, this would create a new approved version of the profile. The waiting change would no longer be the latest version, so it would be lost.

### Languages

- Short bio, bio, talk texts and tags are translated. Names are not.
- New profiles and talks need German and English. Imported ones may have only German.

### Social links

They belong to the person and are the same for all events. The types are fixed in the code, because each type needs an icon in the frontend.

### Privacy policy

The old website has none, so we need a new text. AI writes it in German and English, based on the data that the new website really stores and the services it uses. We check the facts. Before go-live, the text is updated for everything that later blocks add, such as emails and automatic translation.

## When is something public?

| What | Public when |
| --- | --- |
| Event | its `publish_date` is reached |
| Speaker | the profile is approved and the **own date of the speaker** is reached. No date means hidden. |
| Team members | the profile is approved and `team_members_visible_from` of the event is reached |
| Sponsors | `sponsors_visible_from` of the event is reached |
| Media partners | `media_partners_visible_from` of the event is reached |
| Talk | it is approved, its time slot is accepted, `schedule_visible_from` of the event is reached, and all presenters are public |
| Panel | like a talk, but it does not wait for its people. People who are not public yet are left out. |

- The own date of each speaker replaces `speakers_visible_from` of the event. This lets us announce speakers in groups, as we did in 2025 and 2026.
- The backend checks these rules. The API never returns hidden data, so the frontend can't show it by mistake.
- If someone is removed or blocked, their published talks stay public.

### Time slots

The admin suggests a time slot (`Pending`). The speaker accepts it (`Approved`) or rejects it (`Rejected`). If a talk moves, the old time slot stays public until the new one is accepted.

## Roles

As described in the roles document. This block contains the owners and admins, the block state of users, the roles of the current user in `/me`, and guards for routes.

## Files

- Files are stored on the server in a Docker volume. The database stores name, type, size and uploader.
- File names are random. A file never changes. A new version is a new file, so browsers can cache files forever.
- Images are converted to WebP in several sizes, for short loading times. The old files include JPEG, PNG, GIF and WebP.
- Trailers, captions and press kits are stored unchanged.

## Public API

For the current event, and for an event by year and number:

- speakers and team members, with their social links
- sponsors and media partners
- talks, with time, tags, speakers and recordings

Also: a list of all public events, the privacy policy, and files.

Internal data is never returned, such as notes for the organizers or email addresses.

## Data import

1. **Export:** reads a backup of the old website (database and images) and writes files. For staging, it anonymizes personal data.
2. **Import:** writes these files into an empty database, with the same checks as the rest of the backend.

- Exported data is never committed, because the repository is public.
- Only public data is imported. Approved speakers without a public date are left out.
- Press kits and the trailer are not part of the backup. They are added separately.
- English texts and correct subtitles follow in block 8.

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
| Users | 60, of which 12 have no account |

All passwords are stored as bcrypt hashes. We test whether ZITADEL accepts them.

## Tests

- For each public date: data is hidden before it and visible after it.
- Changes that are waiting, rejected or removed are never public.
- CI runs the import with small, made-up data.
