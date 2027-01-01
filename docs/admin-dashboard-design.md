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
│   ├── Supporters      sponsors and media partners
│   ├── Video links     VDO.Ninja links
│   └── Settings        texts, dates, links and files of the event
├── Users               all users, bans, admins
├── Global texts        for example, the footer
├── Translations        missing English texts of old profiles and talks
└── Low-level administration
```

The first page shows the next event at the top, with its to-dos. Other events are listed below it.

## To-dos and status

The backend calculates the to-dos from the data. Nobody has to create them or check them off. Each one links to the page where it can be solved:

- a person waits for a review
- someone rejected a time slot
- someone has not answered yet
- someone was not asked yet
- the schedule has changes that are not published
- an approved talk has no time yet
- an approved speaker or team member has no public date
- a sponsor or media partner has no public date

The status shows the important dates of the event and some numbers, such as "12 of 20 time slots accepted".

## Reviews

Reviews are grouped by person. One entry shows everything of this person that waits: profile, social links and talks. For changes, the page shows the old and the new version.

Admins decide about each part separately: approve, request changes (with a text) or reject (with a reason).

Social links belong to a person, not to an event. If a person does not take part in the next event, their entry is shown on the first page.

## People

- Set the public date for one or several speakers and team members at once.
- Add team members, and people without an account.
- Invite people without an account to register.
- Edit a profile, or remove a person from the event.

Bans and admin rights affect the whole website, so they are on the page "Users". Only owners can manage admins.

## Talks

- Create panel discussions and choose their moderators and panelists.
- Edit or cancel a talk, also after it was accepted.

**Canceling a talk:** a dialog asks for the reason and lists the people of the talk with checkboxes. All are selected by default. The selected people are notified immediately. If the talk is in the public schedule, it disappears there immediately, and its time stays empty until the next version of the schedule is published. The dialog says so.

**Changes by admins** to talks and profiles are public immediately if the talk or profile is public. The person is notified and sees what was changed. The admin can turn this off for each change, for example for a typo.

If the person has a change that still waits for a review, the page shows it, so that it is not lost by accident. The admin can:

- edit the waiting version and approve it in one step, or
- decide about it first, and then make their own change.

## Sponsors and media partners

- Add, edit or remove sponsors and media partners.
- Set the public date for one or several of them at once. Without a date, they are hidden.
- Change their order. Visitors see them in this order.

Sponsors and media partners are two separate lists, each with its own order. Admins can change the order by dragging, or with buttons for moving an entry up or down. The buttons are needed for keyboards, screen readers and phones.

## Translations of old profiles and talks

The profiles and talks of the old website are imported in German only. The page "Translations" lists all of them that have no English texts yet, across all events.

1. An admin lets AI translate the texts.
2. An admin checks and improves the translation, and saves it.
3. The translation is public immediately, without approval by the person. Otherwise, many texts would never be translated, because some people have no account.
4. The person is notified. They can check the translation and change it.

People without an account can't be notified.

Before somebody edits, copies or restores an old profile or talk, it needs English texts. If they are missing, the page says so and asks for them first. This also applies to speakers.

Nothing is translated or published without an admin. New profiles and talks are not affected: they need both languages from the start.

## Dates of an event

Admins change the dates of an event in its settings.

The editor shows a warning if the spotlight date of an event is before its publish date, or if the event has a spotlight date but no publish date. Until the event is public, the front page keeps showing the previous event.

## Files of an event

In the settings of an event, admins can upload, replace, download and delete these files:

- trailers, with their captions and preview images
- press kits
- logos of sponsors and media partners

A file that is deleted or replaced disappears from the website, but it stays on the server. So older versions of the event stay complete, and a mistake can be undone.

## Schedule

### Timelines

The page shows a list of approved talks without a time, and next to it one or more timelines:

- **Tracks** are part of the program. Today, an event has one track. More are possible later.
- **Spare timelines** are only a temporary place while you edit. For example, you can put a talk there while you swap two others. They have to be empty before you can ask people or publish.

### Editing

- **Add or move a talk:** drag it to a timeline.
- **Length of a talk:** drag its edge. Only the lengths that the speaker allowed are possible.
- **Short break after a talk:** drag its edge, or enter the length in the inspector (a panel that shows the details of the selected item). A new talk gets the default break of the event.
- **Pause block**, such as the lunch break: drag it to a timeline, or create it there. Its length is changed in the same way.
- **Extra video:** a talk that is not part of the live stream. It is on the same timeline, and its start is the time of the YouTube premiere. It is marked, so that admins can tell it apart.
- **Step size:** all changes with the mouse use steps, such as 5 minutes. Each admin can choose the size.

Of the breaks, only pause blocks are visible in the public schedule. Short breaks are just gaps.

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

### From the draft to the public schedule

1. **Draft:** admins plan the schedule together. Changes are saved automatically, but only admins see them, and nobody is notified.
2. **Ask:** an admin asks the people if they accept their times.
3. **Publish:** when all times are accepted, an admin publishes the schedule.

If something is changed after publishing, the schedule is a draft again. Visitors see the last published version until the next one is published. So the public schedule always changes as a whole, also while an event is running.

Nothing of the schedule is public before `schedule_visible_from` of the event, even if it is already published.

### Asking people

An admin starts this with a button. First, a dialog asks for confirmation and shows:

- how many talks have a new time, and which ones
- how many people will be asked, who they are, and which of them have already accepted a different time
- which people have no account and can't be asked

The affected people have checkboxes. All are selected by default, but admins can also ask only some of them. The others are shown as "not asked yet" and can be asked later.

Only people who are affected are in the list:

- If the start or the length of a talk changed, all its people are asked.
- If a person was added to a talk, only this person is asked.
- If nothing changed, nobody is asked.

**Reminders:** an admin can send a reminder to everyone who has not answered. A dialog shows first who will be contacted.

### Answers

**All** people of a talk or panel discussion have to accept the time. Each person answers separately. If a panel discussion has no people yet, an admin has to accept the time. Extra videos and pause blocks don't need to be accepted.

The schedule clearly shows the state of each talk. The inspector shows it for each person.

| State | Meaning |
| --- | --- |
| Not asked | Nobody was asked yet. |
| Waiting | Not everyone was asked or has answered. |
| Accepted | Everyone has accepted, or an admin has. |
| Rejected | At least one person has rejected the time. |
| Out of date | The start or length in the draft is different from the time that people were asked about. |

The state is not stored. It is calculated by comparing the draft with the time that people were asked about. So the editor shows immediately which talks are out of date after a change. If a talk gets back to that time, it has its earlier state again, and nobody has to be asked again.

**If someone rejects**, this becomes a to-do. An admin can move the talk, remove the person or accept the time anyway. The other answers stay valid as long as the time stays the same.

**Admins can set every time to accepted**, for example after a phone call. This does not notify anyone. The admin can send a notification afterwards.

For each person, we store which time they were told and when. So admins can see who still has to be informed, or who only knows an old time.

### Publishing

The schedule can only be published if all talks on the tracks are accepted. Approved talks without a time don't prevent this, but the dialog shows a warning with their titles.

The dialog also lists the people who can be notified, with checkboxes. All of them are selected by default. The list contains only people with news:

- the first time: everyone in the schedule
- later: people whose time has changed since the last published version

Speakers of extra videos are in this list, too. This is how they learn the time of the premiere.

## Data model for the schedule

The schedule is one versioned entity for each event, with the workflow `DRAFT_AND_PUBLISH`. It is part of the plan for block 2, because the front page needs the published version.

- **Content:** the timelines and their entries. Each entry has a start, a length and a lock.
- **Talks are only referenced:** the entry of a talk or extra video has a foreign key to the identity of the talk, not to one of its revisions. So a change of the talk does not change the schedule, and taking a talk out of the schedule does not change the talk.
- **Pause blocks** exist only in the schedule.
- **Version:** each change adds a revision of the whole schedule. The default view contains the last published one.
- **Answers and notifications** are stored separately for each person, talk and time: the answer, the reason for a rejection, who entered it, and when the person was told. They are only needed for the dashboards.
- **Conflicts** are handled as described in `versioned-data-and-concurrency-design.md`. The version token belongs to the whole schedule. Every change is saved at once, so a conflict affects only the last change.
