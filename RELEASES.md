# Releases

## Unreleased
- Redesigned signed-in workbench with persistent scoped navigation, workspace project/team panels and live overview metrics.
- Browser-based first-run administrator and workspace setup, with persistent one-time initialization guard.
- Workspace creation, project creation and scoped membership addition/removal.
- Gunicorn, WhiteNoise, database health endpoint and opt-in production security settings.
- PR #1 merged: initial Django workspace, membership roles, project board, task editing and movement, Compose and initial tests.
- PR #2 merged: Renovate configuration.
- Sprint 1 remains in progress; no production-ready release or tagged version is asserted.

- Notifications by email: as they come in, once a day or never, as each person chooses. A burst becomes one email, and what was read in the app is left out. A site administrator sets it up under Settings with a mailbox you already have.
- A forgotten password can be replaced with a link by email. Changing your email address now asks for your password.
- API: `assignee_id`, `due`, `before_id` and `after_id` on tasks, `position` and `due` in answers, lists by assignee or in backlog order, and `/members/`. Existing calls work as before.
- Backup of a workspace as one file, restore into a new workspace, and the commands `backup` and `restore`. Tasks export as CSV and pages as Markdown.
- Migration 0019 only adds tables and one column. Notifications from before email is turned on are never emailed.

## Release policy
Use semantic versioning; initial pilot target 0.1.0 after Sprint 1 and Sprint 2 acceptance and security gates. Document features, fixes, migrations, compatibility, known issues and rollback. Publish only after verified CI and deployment checks. Preserve data on upgrade; test restoration before destructive migrations.

### Deployment fixes
- Declare Django WSGI entrypoint and Python runtime for Vercel; document external database and migration requirements.

Unreleased: task metadata, activity history, searchable list, persistent drag/drop ordering, viewer task detail and database recovery diagnostics.

Unreleased: opt-in Workstead ecosystem task API v1, scoped hashed integration credentials with browser creation/revocation, idempotent external task references and contract documentation. No cross-service connection enabled automatically.

Unreleased: integration API pagination/filtering, per-token rate limiting, new credential expiry and optimistic task update checks.

Unreleased: project knowledge pages and versioned agent documentation API with human/agent revision history.

Unreleased: projects API v1 (list with task and page counts, replay-safe create) with a separate projects:write permission, used by the Workstead app for Paperclip.

Unreleased: Compose uses PostgreSQL 17 again. The automated move to 19 could not start: its image needs a different data folder and cannot open existing version 17 data.

Unreleased: Vercel hosting needs only a connected Neon database. Production builds apply migrations, and the first visit goes straight to creating the administrator.

Unreleased: apps connect with one click at /connect/ instead of a copied token, and stay connected while in use.

Unreleased: cleaner layout on every page, with tabs for documentation and connected apps, a compact board and a phone menu.

Unreleased: tasks can be linked to a Paperclip task and show its number. New API calls link, unlink and list changed linked tasks, so the Workstead app for Paperclip can close both together.

Unreleased: project Planning tab with sprint goals, dates, assignment and unfinished-task carryover.

Unreleased: renamed from Workstead to MallardDesk, with "Projects, tasks and docs" in the browser title and header. A site still using the old default name is updated; a custom site name is kept. Database defaults, the sign-in key and the API are unchanged, so existing installations and integrations keep working. The companion app in Paperclip is renamed in its version 0.4.0.

Unreleased: redesigned sign-in and first-run setup pages that explain what MallardDesk does, plus a browser tab icon.

Unreleased: the sign-in page is a single centered card that fits the window without scrolling, replacing the split layout.

Unreleased: finished workspace management.
- Invite people with a link that works once, for 7 days, and creates their account. No email service is needed.
- Change someone's role, or leave a workspace yourself.
- Rename, archive and restore projects and workspaces. Archived ones are read-only and nothing is deleted.
- Filter tasks by assignee, priority, label and due date. Moving a card keeps the filters.
- Move cards with Alt and the arrow keys. Changing only the order no longer adds a history entry.
- Search projects, tasks and docs from the sidebar or with Ctrl+K (⌘K on a Mac).
- An account page for your name, email and password.
- Times and due dates follow the timezone in Settings. Before, they always used UTC.
- Shorter account forms, and iPhones no longer zoom in when you tap a sign-in field.
- API: archived projects are left out of the project list and refuse new tasks and pages with 403. Updates to their existing tasks still work, so linked tasks stay in step.
- Migration 0011 adds two empty columns and the invitation table. Existing data is not changed.

Unreleased: documentation workspace.
- Pages are written in Markdown, with a formatting toolbar, a preview, tables, checklists and code blocks. Existing plain-text pages keep their line breaks. Task descriptions are formatted for viewers too.
- Pages can sit inside other pages, with a page tree, breadcrumbs and moving.
- See what changed since any earlier version and restore it. Restoring adds a new version, so nothing is lost.
- Link tasks and pages from either side. Typing `#12` or `[[Page title]]` links as well, and still works after a page is renamed. Pages list what links to them.
- Archive a page with everything inside it, and bring it back. Download any page as Markdown.
- Opening a page now shows it for reading; editing has its own address ending in `/edit/`. Links to pages are unchanged.
- Fixed: after a "someone else saved" warning, saving again could replace the newer version.
- API: pages gain `parent_id`, `task_ids` and `archived`. A PATCH that changes neither title nor body no longer raises the version.
- Migration 0012 adds empty columns and one table. Existing data is not changed, and the previous release keeps working on the new database.
- Fixed: signing in from a page that was opened earlier, or clicking Sign in twice, showed "Forbidden (403)". It now signs you in or shows a fresh sign-in page. Other out-of-date forms explain what to do.
- Navigation is one bar across the top. The left side panel is gone, in Administration too, so content starts at the top and has the full width. Workspaces and projects open from the Workspaces menu.
- Files on pages: attach, paste or drop them in the editor. Pictures show in the text. Up to 4 MB each and 200 MB per workspace, kept in the database, so no storage service is needed.
- Mermaid diagrams in pages, with a Diagram button in the editor.
- Drafts: save unfinished changes that only you can see, then publish. If someone published first, you can compare and still publish yours; theirs stays under Versions.
- Templates: start a page from Meeting notes, Runbook, Decision or Project plan, or from any page marked as a template.
- Migration 0013 adds two tables and one column. Existing data is not changed.
- Work items: stories, tasks, bugs, epics and subtasks, each with a key such as MD-12, story points and links (blocks, relates to, duplicates). Each has its own page with fields that save as you change them.
- Backlog: drag work between sprints and the backlog, add items by typing a title, see points per sprint, and carry unfinished work to the backlog or the next sprint. The board shows the running sprint.
- Comments on work items and pages, @mentions, and a notification bell.
- Help desk: a new kind of project with queues, a request form customers use without an account, a private page where they follow and answer, internal notes, and first-reply and solution targets.
- Type MD-12 anywhere in the workspace to link a work item. `#12` still works inside a project, and existing tasks keep their numbers.
- Opening a task now shows its page; the full form moved to `/edit/`.
- Migrations 0014 and 0015 add columns and tables, and give existing projects a key and existing tasks a number.

Unreleased: reports (sprint burndown, velocity and a backlog forecast; help desk volume, reply and solution times), board columns of your own with limits, saved filters, a help center with public articles, saved replies, and files on tasks and requests. Customers see times in the site's timezone. The API adds a task's `column`; `status` keeps its four values, so connected apps work unchanged. Migration 0016 only adds tables and columns. Sprints completed before this release count toward velocity but have no burndown.

Unreleased, names: the default database and database user are now `mallarddesk`. A Docker installation with the older defaults is renamed by itself at its next start, before migrations; nothing in it changes. See docs/OPERATIONS.md for other set-ups and for going back. The signing key made from the database password has a new text, and the older key still opens what it signed, so nobody is signed out.

Unreleased: satisfaction ratings on resolved requests, with a share of satisfied customers in Reports; fields of a project's own (text, number, date, choice, yes or no), which can filter the board and appear on the request form; signed webhooks for tasks, comments and pages; and an API for a task's type, points, parent, own fields and comments. Migration 0017 only adds tables and columns, and the previous release keeps working while it is applied. CI now also runs the tests on PostgreSQL 17 and the main workflows in a browser on desktop and phone sizes.

Unreleased: help desk email, sprints in the API, and API documentation.
- A help desk can use a mailbox the team already has. New messages become requests, answers land on their request, files come along, and replies go out from the same address. Customers get a confirmation, and optionally a message when their request is resolved. Each reply shows whether it was emailed, is waiting or was not delivered.
- Nothing in the mailbox is deleted, moved or marked as read. Automatic answers and newsletters are ignored, and floods are limited.
- API: list, plan, change, start and complete sprints, and put tasks in them with `sprint_id`. Webhooks add `sprint.created` and `sprint.updated`.
- API documentation at `/api/`, with an OpenAPI 3.1 file at `/api/v1/openapi.json`.
- Docker Compose runs a second small container, `mail`, that checks mailboxes every minute.
- New dependency: `cryptography`, which encrypts mailbox passwords.
- Migration 0018 only adds two tables. The previous release keeps working on the upgraded database.
