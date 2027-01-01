# Block 3: Low-Level Administration

**Goal:** admins can view and edit data with simple forms, so that nobody has to change the database directly. The backend gets one shared place for the rules about saving data. The dashboards of blocks 6 and 7 use it, too.

**Based on:** `docs/roles-and-permissions-design.md`, `docs/versioned-data-and-concurrency-design.md` and the plan for block 2. This plan only describes what is new or different.

## Not in this block

- A form for the schedule. The editor comes in block 7. Until then, the schedule can only be viewed.
- Procedures with several steps, such as reviews with a reason, canceling a talk with notifications, or asking people about their times (blocks 6 and 7)
- Notifications about changes (from block 5)
- Inviting people to register (block 7)
- Uploads by speakers and team members (block 6)

The low-level administration stays after block 7. It covers rare tasks, and it is a fallback if a nicer page lacks something.

## What can be edited

| Data | Low-level administration |
| --- | --- |
| Events, global texts, imprint and privacy policy | generated form |
| Sponsors, media partners | generated form |
| Tags, possible talk durations, types of social links | generated form |
| Profiles of speakers and team members, and their public dates | generated form |
| Social links of all people | generated form |
| Talks, panels and links to recordings | generated form |
| Schedule | view only |
| Users, bans, admins and owners | one page for users, see "Users" |
| Files | uploaded in the forms, see "Files" |

Everything else is excluded on purpose, such as login sessions, personal settings and the list of languages. A CI check fails if a table is neither editable nor in the list of exceptions. Each exception needs a reason.

## Access

- All admins can use the low-level administration. Only owners can change who is an admin or owner.
- Every route checks the role. Routes that change data check it again while they save, because the role could have been removed in the meantime.
- Tests make sure that no route for admins lacks these checks, and that the API documentation contains the possible errors (#88).
- Responses for admins are never stored in a cache.

## Saving data: one shared layer

All forms save through the same functions of the backend, in the low-level administration and later in the dashboards. So no form can skip a rule (#662). Each of these functions does the following in one transaction:

1. Take the locks.
2. Check the permission.
3. Check that nobody else has changed the data in the meantime.
4. Check the rules for this kind of data.
5. Add the new version, called a revision.

Simple data uses one common implementation, and special rules are added where they are needed. Talks and profiles have their own functions.

The layer only contains what block 3 uses. Only saving is shared: the dashboards get their own routes for reading, because their pages need different data.

### Rules that are new in the code

Most of these rules were already decided, but only the database structure and some checks exist so far.

- **Tags:** two tags can't have the same text in the same language (#61).
- **Removed tags and durations** can't be added to a talk. Talks that already have them keep them (#61, #62).
- **Adding a removed duration again** restores the old one (#62).
- **People of a talk** need a current speaker entry for its event (#72).
- **Removing a person from an event** also removes their public date. If they are approved again, they stay hidden until an admin sets a new date (#662).
- **Bans:** admins and owners can't be banned, and banned users can't become admins or owners (#539).
- **Owners** can't demote or remove themselves, and there is always at least one owner (#519).
- **English texts:** old profiles and talks with only German texts need English texts before they can be changed or restored.

### Old talks without a possible duration

Every talk needs at least one possible duration, but the 21 talks from 2024 have none. The import now uses their length in the old schedule. So admins can edit them like all other talks. This replaces the exception for old talks in the plan for block 2.

## Forms

- The forms are generated from the definitions of the data in the backend. A new field appears in the form without extra work.
- Each type of field has a fitting input, for example for dates, colors, files, or a choice from other data. Translated texts are shown next to each other in German and English.
- Lists, such as the people of a talk, are edited as rows that can be added, removed and sorted.
- Errors are shown at the field they belong to.
- Navigation, buttons and messages are in German and English. Names and explanations of the fields are only in English, so new fields need no translation.
- The forms can be used with a keyboard, with a screen reader and on a phone. They are designed for large screens first.

For each kind of data there is a list with a search, and a page for one entry with its form and its old versions.

### Removing and restoring

- Admins can remove an entry. Its old versions stay, and it can be restored.
- The list of old versions shows who changed what and when.
- An admin can load an old version into the form, check it and save it as a new version. It has to follow today's rules, too.

### Changes that wait for a review

Changes by admins are approved immediately. If a change of a profile, talk or social link by the person still waits for a review, the page shows both the public and the waiting version. The admin chooses which one to edit:

- **The waiting version:** saving approves it, with or without further edits.
- **The public version:** a warning says that the waiting change will no longer be reviewed. It stays in the list of old versions.

Rejecting with a reason and requesting changes come in block 6.

### Two people edit the same data

The backend rejects the second save. The form keeps what was typed and marks the fields that someone else has changed, with the new values next to them. The admin decides for each of these fields and saves again.

## Users

A list with a search shows all users. Admins can:

- set the internal name (label) of a user, which only admins see
- add a person without an account. They need a label.
- log a user out on all devices, for example after an account was stolen. This also works for admins and owners.
- ban a user with an internal note, and end a ban

Owners can also give and remove the rights of admins and owners.

Email address and username are only shown. They belong to our login service and are updated at every login.

## Files

- Files are uploaded directly in the form that needs them.
- Images can have up to 20 MB, and trailers, captions and press kits up to 500 MB. The largest existing trailer has 373 MB. The backend checks the limit during the upload, so that it never has to store or load more.
- The accepted file types are the same as in block 2.
- Logged-in admins can see all images, also those that are not public. The forms need this for the preview.

**Unused files** are deleted automatically 7 days after the upload. There are two cases:

- **The upload was finished, but no version of any data refers to the file,** not even an old one. For example, somebody uploaded it and then closed the form. The file and its database entries are deleted, because the entries contain the file name and the uploader.
- **The upload failed halfway.** Then the file may be on the disk without a database entry. Only the file is deleted (#537).

Today, database entries of files can only be deleted when personal data is erased. This cleanup becomes the second exception. It is added to `docs/versioned-data-and-concurrency-design.md` together with the code.

**Before large files can be uploaded on staging,** the limits of the web servers have to be raised: in our configuration, and on the server itself, where 128 MB seems to be the limit. The change on the server is made by hand.

## Steps

The code is developed on `integration/03-low-level-administration`, which is based on the integration branch of block 2. Its size in the roadmap changes: 3.2 is now large (L) because of the shared layer.

1. Import: possible durations for the talks from 2024
2. Shared layer: permissions, conflicts and the tests for all routes (#527, #88)
3. Rules for each kind of data
4. File upload and cleanup
5. Routes for the generated forms, and the CI check for tables
6. Pages: lists, forms, old versions and conflicts
7. Users, bans, admins and owners

## Tests

- Each rule in "Rules that are new in the code" is tested through the routes that the forms use.
- Users without the admin role, and people who are not logged in, can't read or change anything. Admins can't change who is an admin or owner.
- A role that is removed while somebody saves is respected.
- Two changes at the same time: the second one is rejected, and nothing is lost.
- A removed person who is approved again stays hidden until a new date is set.
- A change that waits for a review never becomes public by accident.
- Files that are too large or have a wrong type are rejected. Used files are never deleted, also if only an old version uses them.
- The import gives a talk without possible durations its length in the schedule.
- After logging a user out, all their sessions are invalid.
- Every kind of data with a form can be created, changed, removed and restored in an automatic test. Exceptions are data that can't be created or removed, such as the imprint.
