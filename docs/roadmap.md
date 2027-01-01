# Roadmap to Go-Live

**Goal:** The new website replaces the old one in production by the end of February 2027, with all features of the old website. The call for papers for 2027 opens after go-live.

All features below are must-haves. If we are late, the date moves, not the scope.

**Always important:** mobile first (but also great on desktop), accessibility, performance.

## Workflow

Each block has three steps:

1. **Plan:** a pull request to `main` with a planning document. Needs human approval.
2. **Develop:** pull requests to an integration branch, e.g. `integration/02-front-page-backend`. Checks must pass, no human approval needed.
3. **Review:** a pull request from the integration branch to `main`. Needs human approval.

**Exception:** changes to authentication, permissions, personal data, `.github/` or `ops/` always need human approval.

Rules for integration branches:

- At most two exist: one in review, one in development. The newer one is based on the older one.
- Merge `main` into the older branch, and the older branch into the newer one.
- Merge them into `main` in order, with a merge commit (no squash, no rebase).
- The newest one is deployed to staging. `main` is only deployed if there is none.

A block is done when:

- it works in German and English, on mobile and desktop,
- new tables can be edited in the low-level administration (from block 3),
- accessibility and performance checks pass (from block 4),
- the data import covers the new tables.

## Schedule

| Block | Target |
| --- | --- |
| 1. Open pull requests and new workflow | January 3 |
| 2. Backend for the front page | January 13 |
| 3. Low-level administration | January 19 |
| 4. Front page | January 27 |
| 5. Preparation for the dashboards | February 1 |
| 6. Speaker and team member dashboards | February 11 |
| 7. Administrator dashboard | February 17 |
| 8. Production deployment | February 28 |

The targets are calculated from the deadline. They are not estimates.

**Tracking:** each feature has a size: S = 1, M = 2, L = 4 points. The block plans correct these first guesses. Every week we compare the finished points with the schedule. After block 4 we forecast the go-live date.

## Decisions

**New or different from the old website**

- Events, new speaker profiles and new talks need German and English texts. Speakers can use automatic translation.
- Changed content (also social links) needs approval. Until then, the old version stays public.
- Speakers can copy an old profile. It needs no approval if nothing was changed.
- Users get notifications on the website and by email. They can turn off the emails. Each email links to this setting.
- Applicants are notified when we receive, accept or reject their application. Panel guests are notified too.
- Admins can remove or ban speakers, and change or cancel accepted talks.
- Users can delete their account. Their talks stay online without personal data.
- There is a privacy policy page.
- Admins can upload all files, such as trailers, press kits and logos.

**Data from the old website**

- We import accounts into ZITADEL.
- We import only the current public data, not the history.
- AI translates the old event texts, and we check them. Old profiles and talks go live in German only. After that, admins translate them with the help of AI.
- Old URLs do not have to work.
- Staging only gets anonymized data.

**Existing designs to update**

- Roles document: add a public date per speaker and team member. Copied profiles with changes need approval.
- Epic #477: new profiles and talks need both languages.

## Blocks

### 1. Open pull requests and new workflow

No integration branch needed.

- [ ] 1.1 Merge #497, #540, #541, #593, #594 and #595 (M)
- [ ] 1.2 Close #596 and move its work to block 2 (S)
- [ ] 1.3 Ruleset for integration branches (S)
- [ ] 1.4 Deploy integration branches to staging (S)

### 2. Backend for the front page

- [ ] 2.1 Events, global values and static pages as versioned entities (M)
- [ ] 2.2 Roles and permissions (L)
- [ ] 2.3 Speaker and team member profiles (L)
- [ ] 2.4 Social links (M)
- [ ] 2.5 Talks and panel discussions (L)
- [ ] 2.6 Time slots (M)
- [ ] 2.7 Sponsors and media partners (S)
- [ ] 2.8 File upload and image processing (M)
- [ ] 2.9 Release dates: the API hides data until its date (M)
- [ ] 2.10 Imprint and privacy policy (S)
- [ ] 2.11 First version of the data import (L)
- [ ] 2.12 Test the import of old accounts and passwords into ZITADEL (S)

### 3. Low-level administration

Simple forms to edit all data, so that nobody has to change the database directly.

- [ ] 3.1 Forms generated from the entity definitions (L)
- [ ] 3.2 Same validation and permission checks as the rest of the backend (M)
- [ ] 3.3 Forms for other data, such as users (M)
- [ ] 3.4 File upload (M)
- [ ] 3.5 CI check: every table is editable or excluded on purpose (S)

### 4. Front page

Design based on the old website.

- [ ] 4.1 Header, menu, footer and error pages (M)
- [ ] 4.2 Event title, dates and links (S)
- [ ] 4.3 Trailer and description (S)
- [ ] 4.4 Speakers and team, with details in a popup (M)
- [ ] 4.5 Sponsors and media partners (S)
- [ ] 4.6 Schedule with talks, panels and recordings (L)
- [ ] 4.7 Calendar download (S)
- [ ] 4.8 Page for events that are still being planned (S)
- [ ] 4.9 Pages of earlier events (S)
- [ ] 4.10 Imprint and privacy policy (S)
- [ ] 4.11 Light and dark theme (S)
- [ ] 4.12 Data for search engines (S)
- [ ] 4.13 Accessibility and Lighthouse checks in CI (M)

### Design document for the administrator dashboard

Normal pull request to `main`. Can start at any time, must be approved before block 5.

### 5. Preparation for the dashboards

- [ ] 5.1 Send emails from the backend (M)
- [ ] 5.2 Notifications: bell icon and email (L)
- [ ] 5.3 Notification settings (S)
- [ ] 5.4 Contact form (S)
- [ ] 5.5 Automatic translation, German and English (M)
- [ ] 5.6 Dashboard layout and navigation (M)
- [ ] 5.7 Shared form components (M)

### 6. Speaker and team member dashboards

- [ ] 6.1 Apply as a speaker (M)
- [ ] 6.2 Upload and crop a photo (M)
- [ ] 6.3 Edit the own profile (M)
- [ ] 6.4 Copy an old profile (S)
- [ ] 6.5 Edit social links (S)
- [ ] 6.6 Submit and edit talks (L)
- [ ] 6.7 Accept or reject a time slot (S)
- [ ] 6.8 Admin: review profiles and social links (L)
- [ ] 6.9 Admin: review talks and suggest time slots (L)
- [ ] 6.10 VDO.Ninja links (M)
- [ ] 6.11 Change account data, delete account (M)
- [ ] 6.12 Notifications for these steps (M)

### 7. Administrator dashboard

- [ ] 7.1 Create and edit events (M)
- [ ] 7.2 Set the public dates of speakers and team members (S)
- [ ] 7.3 Plan time slots (L)
- [ ] 7.4 Change, move or cancel accepted talks (M)
- [ ] 7.5 Panel discussions and guests (M)
- [ ] 7.6 Add team members and people without an account (M)
- [ ] 7.7 Invite people without an account to register (M)
- [ ] 7.8 Remove or ban users, manage admins (M)
- [ ] 7.9 Edit global values, such as the footer text (S)
- [ ] 7.10 Translate old profiles and talks into English, with the help of AI (M)
- [ ] 7.11 Manage sponsors and media partners, with their public dates and order (M)

Everything else, such as tags, stays in the low-level administration for now.

### 8. Production deployment

- [ ] 8.1 Production environment with backups and monitoring (L)
- [ ] 8.2 Final merge of the database migrations (S)
- [ ] 8.3 Correct and translate the old event texts (S)
- [ ] 8.4 Full test of the data import (M)
- [ ] 8.5 Plan for the switch, and for going back if it fails (S)
- [ ] 8.6 Final data import and switch (M)

## After go-live

- Captcha for registration
- Better pages for data in the low-level administration
- Front page: show sponsors earlier, call for sponsors and media partners
- VDO.Ninja instructions for speakers

## Open questions

- Block 5: which translation service do we use (cost, privacy)?
- Block 6: are account deletion and privacy policy legally correct?

## Progress

| Date | Points done | Points needed | Expected go-live |
| --- | --- | --- | --- |
