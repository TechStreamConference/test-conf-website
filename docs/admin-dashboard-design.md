# Administrator Dashboard

This document describes the pages for admins and how they work. The largest part is the planning of the schedule.

**Based on:** `roles-and-permissions-design.md`, `versioned-data-and-concurrency-design.md` and the plan for block 2 of the roadmap.

## Goals

These were the biggest problems on the old website:

| Problem | Solution |
| --- | --- |
| Admins had to open every page to find out if there was something to do. | The dashboard starts with a list of to-dos. |
| Accepted talks could not be changed, moved or canceled. Time slots were locked after the first one was assigned. | Admins can change everything at any time. |
| Much data had to be entered directly in the database. | There is a page for all common tasks. Rare tasks use the low-level administration. |

Admins usually work on a desktop computer, so the pages are designed for large screens first. This is an exception to our rule "mobile first". Everything must still be usable on a phone.

## Structure

Everything that belongs to an event is nested under this event. Breadcrumbs show where you are, for example: `Administration > Conference 2027 > Schedule`.

```text
Administration          to-dos and list of events
├── Event
│   ├── Overview        to-dos and status of this event
│   ├── Reviews         profiles, social links and talks that wait for a decision
│   ├── People          speakers and team members
│   ├── Talks           talks and panel discussions
│   ├── Schedule        planning of the times
│   ├── Video links     VDO.Ninja links
│   └── Settings        texts, dates, links and files of the event
├── Users               all users, bans, admins
├── Global texts        for example, the footer
└── Low-level administration
```

The first page shows the next event at the top, with its to-dos. Other events are listed below it.

## To-dos and status

The backend calculates the to-dos from the data. Nobody has to create them or check them off. Each one links to the page where it can be solved:

- a person waits for a review
- someone rejected a time slot
- someone has not answered yet
- the schedule has changes that were not sent
- an approved talk has no time yet
- an approved speaker has no public date

The status shows the important dates of the event and some numbers, such as "12 of 20 time slots accepted".

## Reviews

Reviews are grouped by person. One entry shows everything of this person that waits: profile, social links and talks. For changes, the page shows the old and the new version.

Admins decide about each part separately: approve, request changes (with a text) or reject (with a reason).

Social links belong to a person, not to an event. If a person does not take part in the next event, their entry is shown on the first page.

## People

- Set the public date for one or several speakers at once.
- Add team members, and people without an account.
- Invite people without an account to register.
- Edit a profile, or remove a person from the event.

Bans and admin rights affect the whole website, so they are on the page "Users". Only owners can manage admins.

## Talks

- Create panel discussions and choose their moderators and panelists.
- Edit or cancel a talk, also after it was accepted.

**Changes by admins** to talks and profiles are public immediately if the talk or profile is public. The admin can choose to notify the person. The notification shows what was changed.

If the person has a change that still waits for a review, the admin has to decide about it first. Otherwise, it would be lost.

## Schedule

### Timelines

The page shows a list of approved talks without a time, and next to it one or more timelines:

- **Tracks** are part of the program. Today, an event has one track. More are possible later.
- **Spare timelines** are only for planning. For example, you can put a talk there while you swap two others. They are never public.

### Editing

- **Add or move a talk:** drag it to a timeline.
- **Length of a talk:** drag its edge. Only the lengths that the speaker allowed are possible.
- **Short break after a talk:** drag its edge, or enter the length in the inspector (a panel that shows the details of the selected item). The talks after it move, too. A new talk gets the default break of the event.
- **Pause block**, such as the lunch break: drag it to a timeline, or create it there. Its length is changed in the same way.
- **Step size:** all changes with the mouse use steps, such as 5 minutes. Each admin can choose the size.

Only pause blocks are visible in the public schedule. Short breaks are just gaps.

**Without dragging:** everything is also possible with forms in the inspector. This is needed for keyboards, screen readers and phones.

### Saved form

Only the start and the length of talks and pause blocks are stored. A short break is the time between two items, so it is not stored. This way, breaks and times can never contradict each other.

Items on the same timeline must not overlap.

### Draft and sending

The schedule is a draft that all admins share. Changes are saved automatically, but nobody else sees them, and nobody is notified.

An admin sends the draft with a button. First, a dialog asks for confirmation and shows:

- how many talks have a new time, and which ones
- which people will be asked, and which of them have already accepted a different time
- which people have no account and can't be asked
- which public talks are on a spare timeline and therefore keep their old time

Only people who are affected are asked:

- If the start or the length of a talk changed, all its people are asked.
- If a person was added to a talk, only this person is asked.
- If nothing changed, nobody is asked.

### Answers

By default, **all** people of a talk or panel discussion have to accept the time. Each person answers separately. A talk without people, such as a panel discussion that is still being planned, has to be accepted by an admin.

The schedule clearly shows the state of each talk: not sent, waiting, accepted or rejected. The inspector shows it for each person.

**If someone rejects**, this becomes a to-do. An admin can move the talk, remove the person or accept the time anyway. The other answers stay valid as long as the time stays the same.

**Admins can set every time to accepted**, for example after a phone call. This does not notify anyone. The admin can send a notification afterwards.

For each person, we store which time they were told and when. So admins can see who still has to be informed, or who only knows an old time.

### When is a new time public?

If a talk has a public time and is moved, the old time stays public until the new one is accepted. This allows changes while an event is running.

The public schedule never contains overlaps. If two talks are swapped, both new times become public together, when both are accepted.

## Data model for the schedule

The plan for block 2 has a `time_slot` without a talk, and a `talk_schedule` that connects it with a talk. With timelines, empty time slots are no longer needed. We need this instead:

| Entity | What it is | Content | Workflow |
| --- | --- | --- | --- |
| `schedule_draft` | The draft of one event, only visible to admins | timelines, and their talks and pause blocks with start and length | auto publish |
| `talk_schedule` | The time of a talk that was sent to its people | track, start, length | review |
| `schedule_pause` | A public pause block | track, start, length, name | auto publish |

- **Sending** adds a `Pending` revision of `talk_schedule` for each talk with a new time. It becomes `Approved` when all people have accepted, or when an admin accepts it, and when it does not overlap with another public time.
- **Answers and notifications** are stored for each person and each revision of `talk_schedule`: the answer, the reason for a rejection, who entered it, and when the person was told.
- **Conflicts:** the draft has one version for the whole event. If two admins change it at the same time, the second one gets an error and has to reload.

"Auto publish" only means that there is no approval. The API returns `schedule_draft` only to admins.

## Changes to other documents

- **Plan for block 2:** the data model for the schedule, see above.
- **Roles document:** changes by admins are always approved immediately. Today, admins can choose between approved and pending.

## Open questions

- Extra videos are not part of the live stream. Do they need a start time, or only a list?
- Can a talk have a fixed start, so that it does not move when a break before it gets longer?
- Should people be reminded if they do not answer? If yes, automatically or by an admin?
