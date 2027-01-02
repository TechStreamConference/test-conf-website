# Roles and Permissions

Tech Stream Conference website · FastAPI + SvelteKit + ZITADEL

## Scope

This document defines the roles of the website, how they are stored and derived, how admins and event contributors (speakers and team members) are modeled, how a virtual user is linked to an account, and which locks guard changes of permissions.

Authentication and sessions are defined in `authentication-session-design.md`. Versioned data, the protocol that guards concurrent changes and the audit trail are defined in `versioned-data-and-concurrency-design.md`. This document builds on both.

## 1. Decisions

| Item | Decision |
| --- | --- |
| Roles | Owner, Admin, Speaker and Team Member. They are not exclusive. A user may have none. |
| Implication | Owner implies Admin. A response without any roles implies a regular, logged-in user (which is not a dedicated role of itself). There are no other implications. |
| Stored roles | Only Admin and Owner, in one table. |
| Derived roles | Speaker and Team Member are derived from current event contributor entries. |
| Evaluation | Roles are computed again on every request. They are never stored in the session or in ZITADEL groups. |
| Authorization of changes | Checked again inside the transaction of each change, under the lock of the permission (section 7). |

## 2. Users, accounts and virtual users

A `users` row is only an identifier. A user who can log in additionally has a row in `accounts`. A user without an account is a *virtual user*. Admins can create virtual users, create contributor entries for them, and invite the person to register (section 6).

`users` gets a nullable `label`:

- The label is visible to admins only. It is never shown on the public site.
- It is the primary name that admins see for a user. If an admin sets it to null, admins see the username of the account instead. A virtual user without a label has no name to show, so the interface falls back to the user ID. *Note: The endpoint which is used by admins to create a new virtual user shall enforce setting a label.*
- Whether admins should see both can be decided later.

## 3. Roles

| Role | How a user gets it |
| --- | --- |
| Owner | The current administrators row of the user is active with level `owner`. |
| Admin | The current administrators row of the user is active with level `admin` or `owner`. |
| Speaker | The user is not banned and has at least one current contributor entry of kind `speaker`, for any event. |
| Team Member | The user is not banned and has at least one current contributor entry of kind `team_member`, for any event. |

A user who has logged in has no role, but may apply as a speaker while the call for papers of an event is open. Speaker and Team Member are global roles that give access to the matching dashboard. Event-specific actions need a current entry for that event.

### Administrators

Administrators are the versioned entity `administrator` with the workflow `AUTO_PUBLISH`. The identity is the account, so no identity table is generated.

```text
administrator_revisions
  user_id           PK, FK -> accounts.user_id
  revision          PK
  change_id         NOT NULL, UNIQUE, generated from a sequence
  permission_level  NOT NULL, enum: admin | owner
  state, action, created_at, created_by     as described in versioned-data-and-concurrency-design.md
```

- `permission_level` accepts only `admin` and `owner`, and each revision has exactly one level. The latest revision per user is the current state, so a user is never an owner without being an admin.
- A `Published` revision grants the rights of its level. A `Removed` revision ends the admin rights and carries the level that the user had.
- `change_id` grows with every row of the table. The highest value is the version of the whole administrator list, which guards changes of administrators (section 7).
- The table references `accounts`, so only users who can log in can be admins.
- The default view `administrators` returns the active admins and owners with their level.

Rules:

- Only owners manage administrators. An owner can promote any user with an account to admin or owner, and can demote admins and other owners.
- A banned user can't be promoted. An admin has to end the ban first (section 4).
- An owner can never demote or remove themselves. The transaction also checks, under the lock of section 7, that at least one active owner remains. Together, this guarantees that at least one owner always exists.

### Seeding the initial owners

Owners are created by the seeders. There is no "first user becomes owner" rule.

- The seeders read a list of ZITADEL user IDs with their level from the root `.env`, e.g. `id:owner,id:admin`. The development and the production seeder use separate lists.
- Only the seeder that runs needs its list. The backend does not read the lists, so they are read by the seeder code and are not part of the application `Settings`. A seeder fails with a clear error if its list is missing or empty.
- The seeder creates the `users` and `accounts` rows. `email` and `username` stay `NOT NULL`, so the seeder writes placeholders that are unique per account, derived from the ZITADEL user ID: `<id>@placeholder.invalid` (`.invalid` is a reserved top-level domain that never resolves) and `pending-<id>`. The first login overwrites them.
- The first revision of each seeded administrator has `created_by` NULL, because nobody granted it.
- Seeders only add rows. They never demote or remove an owner or admin. They can be run again safely. A listed person whose rights were removed or reduced gets them back when the seeder runs again. In production, the seeder is meant to run only once. Nothing enforces this, so we empty the list after go-live. A seeder fails with a clear error if it would promote a banned user.

### Roles on every request

Roles are derived from the database on every request:

- Admin and owner come from the view `administrators`.
- Speaker and team member come from the views of section 4 and the participation ban.

`GET /v1/auth/me` returns the effective roles as flags in a nested object, e.g. `roles: {owner, admin, speaker, teamMember}`. The `admin` flag is also true for owners. Next to `roles`, it returns `participationBanned`, so that the frontend can tell a banned user apart from a user without a role. This is not a role, because it takes rights away. Routes are guarded by FastAPI dependencies for each role and for combinations of roles. For changes, the authoritative check happens inside the transaction (section 7).

## 4. Event contributors

A contributor is a speaker or a team member of one event. Both kinds have the same profile fields and the same approval workflow, so they share one versioned entity, `event_contributor`, with the workflow `REVIEW_AND_APPROVE`.

```text
event_contributor_identities
  id           PK
  user_id      NOT NULL, FK -> users.id
  event_id     NOT NULL, FK -> event_identities.id
  kind         NOT NULL, enum: speaker | team_member
  UNIQUE (user_id, event_id, kind)

event_contributor_revisions
  contributor_id   PK, FK -> event_contributor_identities.id
  revision         PK
  copied_from      NULL, FK -> event_contributor_identities.id; set if the entry was copied from another event
  ... profile fields (identical for both kinds)
  state, action, created_at, created_by
```

Child tables, such as the translations of the profile, include the contributor ID and the revision in their keys.

### State

The state of the latest revision of a contributor tells what happened last. The current state is derived:

| Question | Answer |
| --- | --- |
| Is there a pending change? | The latest revision has the state `Pending`. Older pending revisions were superseded by it. |
| Is there a current entry? | The contributor is in the default view `event_contributors`: there is an `Approved` revision, and no `Removed` revision with a higher number. |
| What does the public site show? | The content of the highest `Approved` revision of a current entry. |

Rejecting or withdrawing a pending change therefore leaves the current entry untouched. Removing someone ends the entry, and a later application can start a new one on the same contributor. Required profile fields may be empty while a revision is in the state `Draft` or `Pending`. They are validated when it is approved.

The default view `event_contributors` provides the current entries. The pending changes come from a query helper of the contributors module.

### Operations

Three operations are kept apart:

| Operation | Who | Effect |
| --- | --- | --- |
| Withdraw a pending change | The applicant | A new revision with the state `Draft` and the action `withdrawn`. A current entry stays as it is. |
| Remove someone from an event | An admin | A new revision with the state `Removed`. The person loses that entry. They lose the role only if they have no other current entry of that kind. Another entry of the same person, such as the one as a team member, stays. The same transaction also removes the public date of the entry. If they are approved again later, an admin has to set a new one. |
| Ban someone from participating | An admin | A new participation ban revision (see below). It applies to all events and both kinds. |

The other changes:

| Action | Effect |
| --- | --- |
| Apply as a speaker | The user creates the contributor if needed and adds a `Pending` revision. Only possible while the call for papers of that event is open, while the user is not banned, and if there is neither a pending change nor a current entry. Needs an account. |
| Stub | An admin creates a `Pending` revision for any user, including a virtual user. This is the only way to create a team member entry. Admins are not bound to the call-for-papers window. |
| Edit | The applicant adds a new `Pending` revision with the changed content. This also replaces an earlier pending revision. It is allowed outside the call-for-papers window. A banned user can't edit. |
| Approve | An admin adds an `Approved` revision that copies the pending one. Admins may approve their own entries. |
| Reject | An admin adds a `Rejected` revision that copies the pending one. The applicant may apply again. |
| Admin edit | An admin changes a current entry. The change is added as `Approved`, so it is public immediately if the entry is public. |
| Copy to another event | A speaker copies their current entry to another event. If nothing was changed, the new contributor gets an `Approved` revision 1 with `copied_from` set. If the speaker changed something, revision 1 is `Pending`, and an admin has to approve it. Only possible while the call for papers of the target event is open, while the user is not banned, and if the target has neither a pending change nor a current entry. Team members cannot do this. An admin does it for them. |

A call for papers is open only if its start and end are set and the current time lies between them. A missing date counts as closed.

There is no separate restore. An admin brings an entry back by adding a new `Approved` revision.

Imported profiles and talks may exist only in German. Before somebody edits, copies or restores one of them, it needs English texts, like all new content. A copied profile with added English texts counts as changed, so it needs approval.

### Participation bans

Participation bans are the versioned entity `participation_ban` with the workflow `AUTO_PUBLISH`. The identity is the user, so no identity table is generated.

```text
participation_ban_revisions
  user_id     PK, FK -> users.id
  revision    PK
  note        NULL, internal text for admins
  state, action, created_at, created_by
```

Banning a user adds a `Published` revision, ending the ban a `Removed` one. A user is banned if they are in the default view `participation_bans`. A banned user can't apply, edit, copy an entry or submit talks, and the speaker and team member flags are false. `GET /v1/auth/me` returns whether the user is banned as `participationBanned` (section 3). The public site hides a banned user at all events, also at old ones. Their talks stay public, but without their name. The entries themselves don't change, so the user is visible again after the ban ends. Admins can end a ban at any time.

Admins and owners can't be banned. Otherwise, a banned admin could simply end their own ban. To ban an admin, an owner has to demote them first. Together with the rule that a banned user can't be promoted, nobody is ever banned and an admin at the same time. Both checks happen under the `administrators` lock (section 7): banning takes it shared, promoting takes it exclusively.

### Talks

Talks are the versioned entity `talk` with the workflow `REVIEW_AND_APPROVE`. A talk can have several speakers, so the speakers are stored in a child table of the talk revision.

- Only speakers can submit talks. A talk needs a current speaker entry for its event, and the submitter must not be banned.
- Speakers can only submit talks of the format `talk`. Panels are created and edited only by admins, who may add them directly as `Approved`.
- A talk is not public before all its presenters are public. Removed and banned presenters don't count, so removing or banning someone does not hide their talks. The talks are shown without the name of this person. A person counts as removed until an admin approves them again. A new application alone changes nothing. If a removed or banned person comes back and their public date is not reached or not set, their talks are hidden again until that date.
- An admin cancels a talk explicitly with a `Removed` revision. The talk disappears from the public schedule immediately.

### Formats and speaker roles

Each talk revision has a format. The format decides which roles its speakers can have:

| Format | Roles | Speakers |
| --- | --- | --- |
| `talk` | `presenter` | At least one presenter. |
| `panel` | `moderator`, `panelist` | Any number of moderators and panelists, including none. A panel in planning may not have any assigned persons yet. |

```text
talk_revisions
  talk_id, revision   PK
  format              NOT NULL, enum: talk | panel
  ...
  UNIQUE (talk_id, revision, format)

talk_speaker_revisions
  talk_id, revision, format   FK -> talk_revisions (talk_id, revision, format)
  contributor_id              FK -> event_contributor_identities.id, a contributor of kind speaker
  role                        NOT NULL, enum: presenter | moderator | panelist
  position                    NOT NULL, the display order
  PK (talk_id, revision, contributor_id)
  CHECK (   (format = 'talk'  AND role = 'presenter')
         OR (format = 'panel' AND role IN ('moderator', 'panelist')))
```

- The view `talk_speakers` shows the speakers of the current revisions.
- `format` is repeated in the speakers table so that the `CHECK` constraint can see it. The composite foreign key keeps both copies equal. The database therefore rejects a role that doesn't fit the format, such as a presenter of a panel.
- The primary key gives each person exactly one role per talk revision.
- Changing a role or the order of the speakers is a new talk revision.
- "At least one presenter" spans several rows, so the database can't check it. The backend checks it in the transaction that writes the revision.
- A new format is a new enum value plus a new branch of the `CHECK` constraint.

In the backend, the generated tables and views are used only inside the talks module. The rest of the backend and the API work with a discriminated union that can't express an invalid combination:

```python
class Talk(BaseModel):
    format: Literal["talk"]
    presenters: NonEmptyList[ContributorRef]

class Panel(BaseModel):
    format: Literal["panel"]
    moderators: list[ContributorRef]
    panelists: list[ContributorRef]

type TalkContent = Annotated[Talk | Panel, Field(discriminator="format")]
```

The talks module has one function that turns a revision and its speaker rows into `TalkContent`, and one for the opposite direction. Reading raises an error on rows that don't fit and never repairs them. The API exposes the same union, so the generated frontend types can't express invalid combinations either.

### Public visibility

A current entry is not automatically public. Each entry has its own public date. So somebody who is both a speaker and a team member at the same event has two dates. An entry is hidden without a date, before its date, and while the event itself is not public. Entries of banned users are never public (section 4).

## 5. Permissions

| Action | Required |
| --- | --- |
| Apply as a speaker | Logged in, not banned, call for papers open |
| Withdraw an own pending change | The applicant |
| Edit an own entry (new revision) | The contributor, not banned |
| Copy an entry to another event | Speaker, not banned |
| Submit a talk | Speaker with a current entry for that event, not banned |
| Create stubs, approve, reject, remove from an event, cancel talks, create and edit panels | Admin |
| Ban a user who is not an admin or owner, end a ban | Admin |
| Create virtual users, labels and registration links | Admin |
| Promote a user who is not banned to admin, demote admins | Owner |
| Promote a user who is not banned to owner, demote another owner | Owner |

## 6. Registration links

An admin can invite the person behind a virtual user to register. The registration creates an account for the existing user, so entries created earlier belong to the new account.

```text
registration_invitations
  token_hash     PK, SHA-256 of the token
  user_id        NOT NULL, FK -> users.id, a user without an account
  created_at, created_by
  expires_at     NOT NULL

registration_invitation_consumptions
  token_hash     PK, FK -> registration_invitations.token_hash
  consumed_at    NOT NULL
```

- The token is a bearer secret. Only its hash is stored, like session tokens.
- A token is valid if it has not expired, has no consumption row, and is the latest token created for its user. Creating a new token therefore invalidates older ones. Only admins create tokens.
- A token is single-use because the primary key of the consumption table allows only one row per token.
- The registration link starts the normal login flow. The token is stored on the OIDC login transaction (see `authentication-session-design.md`) and travels with it through ZITADEL.
- In the callback:
  - If the ZITADEL identity already has an account, the visitor is logged in normally. If a token was sent, the request is rejected with a clear error and the token stays valid.
  - If there is no account and the token is valid, the account is created for the virtual user, and the consumption row is inserted in the same transaction.
  - If there is no account and no token, a new user is created as today.
- Merging two users is not supported. It may be added later as a manual admin action with a detailed selection of what to merge.

## 7. Authorization of changes

Concurrent changes are guarded by the protocol of `versioned-data-and-concurrency-design.md`: a version token in `If-Match`, and one transaction that takes the locks, checks the authorization, compares the token and writes the change. Changes of administrators and owners are guarded against the version of the whole administrator list.

A FastAPI dependency may reject obviously unauthorized requests early, but its result is not trusted for a change. Otherwise, an owner could pass the dependency, be demoted by another owner, and still execute the change.

Every change that depends on a permission takes the lock that serializes changes of that permission, and evaluates the permission under it:

| Guarded state | Lock | Taken exclusively by | Taken shared by |
| --- | --- | --- | --- |
| Admin and owner rights | Transaction-scoped advisory lock named `administrators` | Every change of `administrator_revisions` | Every change that needs the admin or owner role |
| One contributor | The row in `event_contributor_identities`, `FOR UPDATE` | Every new revision of that contributor | |
| Participation ban of a user | The row in `users`, `FOR UPDATE` | Banning and ending a ban | Changes by that user as a participant (`FOR SHARE`) |

Locks are always taken in this order: administrators, user, contributor. This avoids deadlocks.

A new contributor is created with `INSERT ... ON CONFLICT DO NOTHING` on `event_contributor_identities`, using the unique key (user, event, kind). The transaction then locks that row and adds the revision.

## 8. Follow-up work

- Epics: roles and permissions, and registration links.
- Users are told about decisions that concern them, such as the approval or rejection of an entry, the removal from an event, a ban, and the creation of a stub. This is planned in the notifications epic. Until it exists, nobody is notified.
