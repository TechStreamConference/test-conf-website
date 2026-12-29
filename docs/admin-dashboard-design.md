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

## Conflicts between admins

If two admins change the same data at the same time, the second change is not saved. The page does **not** reload automatically, because the admin would lose their input.

Instead, a message says that the data is out of date and has to be reloaded, and that the current changes are lost then. The admin can first copy their input. A button reloads the data, after one more confirmation.

This is the same for all pages, including the schedule.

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

If the person has a change that still waits for a review, the page shows it, so that it is not lost by accident. The admin can:

- edit the waiting version and approve it in one step, or
- decide about it first, and then make their own change.

## Schedule

### Timelines

The page shows a list of approved talks without a time, and next to it one or more timelines:

- **Tracks** are part of the program. Today, an event has one track. More are possible later.
- **Spare timelines** are only for planning. For example, you can put a talk there while you swap two others. They are never public.

### Editing

- **Add or move a talk:** drag it to a timeline.
- **Length of a talk:** drag its edge. Only the lengths that the speaker allowed are possible.
- **Short break after a talk:** drag its edge, or enter the length in the inspector (a panel that shows the details of the selected item). A new talk gets the default break of the event.
- **Pause block**, such as the lunch break: drag it to a timeline, or create it there. Its length is changed in the same way.
- **Extra video:** a talk that is not part of the live stream. It is on the same timeline, and its start is the time of the YouTube premiere. It is marked, so that admins can tell it apart.
- **Step size:** all changes with the mouse use steps, such as 5 minutes. Each admin can choose the size.

Only pause blocks are visible in the public schedule. Short breaks are just gaps.

**Without dragging:** everything is also possible with forms in the inspector. This is needed for keyboards, screen readers and phones.

### Moving and locking

The later items on the same timeline and day move automatically, and their breaks keep their length:

- If a talk or a break gets longer or shorter, the later items move by the same time.
- If a talk is taken out, the later items move up.
- If a talk is inserted, the later items move back.

Example: you take out a talk, so all later talks move up and are out of date. Then you insert another talk with the same length and the same break. The later talks are back at their old times, so they get their earlier state back (see "Answers").

Items can be **locked**. A locked item keeps its start, and the items after it don't move either:

- Talks with an accepted time are locked automatically. Admins can unlock them, and they can lock any other item.
- Items before a locked item can only move as long as they fit. Otherwise, the editor does not allow the change and shows which item is in the way.

### Saved form

Only the start and the length of talks and pause blocks are stored, and if they are locked. A short break is the time between two items, so it is not stored. This way, breaks and times can never contradict each other.

Items on the same timeline must not overlap.

### Draft and sending

The schedule is a draft that all admins share. Changes are saved automatically, but nobody else sees them, and nobody is notified.

An admin sends the draft with a button. First, a dialog asks for confirmation and shows:

- how many talks have a new time, and which ones
- how many people will be asked, who they are, and which of them have already accepted a different time
- which people have no account and can't be asked
- which public talks are on a spare timeline and therefore keep their old time

The dialog lists the affected people with checkboxes. All are selected by default, so the whole draft is sent. Admins can also contact only some of them:

- A talk is only sent if at least one of its people is selected.
- If only some people of a talk are selected, the talk keeps waiting until the others are asked, too. They are shown as "not asked yet".
- Extra videos and pause blocks have their own checkboxes, because nobody has to accept them.
- Everything that is not selected stays in the draft and can be sent later.

Only people who are affected are in the list:

- If the start or the length of a talk changed, all its people are asked.
- If a person was added to a talk, only this person is asked.
- If nothing changed, nobody is asked.

### Answers

By default, **all** people of a talk or panel discussion have to accept the time. Each person answers separately. A talk without people, such as a panel discussion that is still being planned, has to be accepted by an admin.

Extra videos don't need to be accepted. Their time counts as accepted as soon as it is sent.

The schedule clearly shows the state of each talk. The inspector shows it for each person.

| State | Meaning |
| --- | --- |
| Not sent | Nobody was asked yet. |
| Waiting | The talk was sent, but not everyone was asked or has answered. |
| Accepted | Everyone has accepted, or an admin has. |
| Rejected | At least one person has rejected the time. |
| Out of date | The talk was sent, but its start or length in the draft is different now. |

The state is not stored. It is calculated by comparing the draft with the time that was sent. So the editor shows immediately which talks are out of date after a change. If a talk gets back to the time that was sent, it has its earlier state again, and nobody has to be asked again.

**Reminders:** an admin can send a reminder to everyone who has not answered. A dialog shows first who will be contacted.

**If someone rejects**, this becomes a to-do. An admin can move the talk, remove the person or accept the time anyway. The other answers stay valid as long as the time stays the same.

**Admins can set every time to accepted**, for example after a phone call. This does not notify anyone. The admin can send a notification afterwards.

For each person, we store which time they were told and when. So admins can see who still has to be informed, or who only knows an old time.

### When is a new time public?

Nothing of the schedule is public before `schedule_visible_from` of the event, not even accepted times, extra videos or pause blocks. The other rules for talks are in the plan for block 2.

If a talk has a public time and is moved, the old time stays public until the new one is accepted. This allows changes while an event is running.

The public schedule never contains overlaps. If two talks are swapped, both new times become public together, when both are accepted.

## Data model for the schedule

`talk_schedule` and `schedule_pause` are part of the plan for block 2, because the front page needs them. `schedule_draft`, the answers and the notifications are only needed for the dashboards.

| Entity | What it is | Content | Workflow |
| --- | --- | --- | --- |
| `schedule_draft` | The draft of one event, only visible to admins | timelines, and their talks and pause blocks with start, length and lock; for talks also live or extra video | auto publish |
| `talk_schedule` | The time of a talk that was sent to its people | track, start, length, live or extra video | review |
| `schedule_pause` | A public pause block | track, start, length, name | auto publish |

- **Sending** adds a `Pending` revision of `talk_schedule` for each selected talk with a new time. It becomes `Approved` when all people have accepted, or when an admin accepts it, and when it does not overlap with another public time. Extra videos skip the first condition.
- **Answers and notifications** are stored for each person and each revision of `talk_schedule`: the answer, the reason for a rejection, who entered it, and when the person was told.
- **Conflicts:** the draft has one version for the whole event. Every change is saved at once, so a conflict affects only the last change.

"Auto publish" only means that there is no approval. The API returns `schedule_draft` only to admins.
