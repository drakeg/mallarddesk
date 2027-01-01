# Sprint roadmap

Deliver complete usable feature sets, not isolated UI changes. Work continuously through ready items; use draft PRs for incomplete work. No sprint is complete until its acceptance criteria and the shared definition of done pass. Estimates are planning targets, not commitments.

## Sprint 1 — Complete project workspace (in progress)
First-run acceptance: fresh installation creates its first administrator and workspace through the browser; subsequent setup attempts are denied.
Goal: a small team can administer its own workspace and manage daily work without Django admin.
- Delivered in PR #1: database authentication, membership roles, project boards, task create/edit/status/priority/due date, basic isolation tests, Compose.
- WS-101 (done): create, rename, archive and restore workspaces and projects; invitation links, role changes and leaving.
- WS-102: assignments, labels, stable task identifiers, task detail/history and accessible read-only details.
- WS-103 (done): drag/drop with persisted ordering, Alt+arrow keys, list view, filters and search.
- WS-104 (done): redesigned workbench, responsive navigation, Ctrl+K search, account page. More branding is in OP-502.
- WS-105 (partial: WSGI, static assets, health and production settings implemented): secure deployment configuration, production server, static assets, health checks and database configuration.
Acceptance: owner creates workspace, delegates admin, invites member/viewer; member creates, assigns, filters and moves tasks; reload preserves ordering; viewer cannot mutate; another workspace cannot read or write any resource; browser workflows pass desktop/mobile and keyboard checks. Deployment documentation and clean install verified.

## Sprint 2 — Knowledge workspace
Goal: complete team documentation in the same account and permission model.
- KB-201 (done; each project is its own knowledge space): nested page tree, create/move/archive pages, breadcrumbs.
- KB-202 (done): rich text and Markdown, code blocks, tables, attachments and Mermaid; sanitize content.
- KB-203 (done): immutable revisions, compare/restore, templates, drafts and publishing.
- KB-204 (done): permission-aware search, page/task links, backlinks and related work.
Acceptance: create nested runbook, link a task, search it, edit and restore an earlier revision; unauthorized users cannot retrieve pages, attachments, revisions or search snippets. Verify export and editor keyboard accessibility.

## Sprint 3 — Agile delivery
Goal: teams plan and execute a complete sprint.
- AG-301: epics/modules, subtasks, dependencies, estimates, custom workflows and fields.
- AG-302: backlog prioritization, sprint planning, start/complete sprint and carryover.
- AG-303: saved views, reporting, velocity and burndown from actual task history.
Increment: item types, keys such as MD-12, epics, subtasks, points, links with circle checks, drag-and-drop backlog, sprint board, carrying work over, comments, mentions and notifications. Next: reports, custom columns, saved views.
Acceptance: plan backlog, run sprint, close with unfinished work carried over; reports reconcile with persisted events; dependency cycles rejected; all operations tenant scoped.

## Help desk
Goal: a team answers customers in the same app that holds its projects and documentation.
- HD-601 (done): help desk projects, queues, a request form without an account, a private page for each request, internal notes, first-reply and solution targets that pause while waiting.
- HD-602 (done): public help articles, saved replies, files on requests, satisfaction, reports.
- HD-603 (done): requests, replies and confirmations by email.
Acceptance: a customer sends, follows and reopens a request without an account, and never sees internal notes, members or other requests.

## Sprint 4 — Collaboration and integration
Goal: teams and authorized automation work together without manual duplication.
Increment: notifications and password links by email, people, due dates and backlog order in the API, workspace backup and restore, and project exports. Next: email through a real provider, audit records, automatic backups on hosted sites, branding.
- IN-401: comments, mentions, notifications, activity and preferences.
- IN-402: versioned REST API, OpenAPI, scoped tokens, rate limits, audit records.
- IN-403: GitHub/GitLab integration, signed webhooks, retry/idempotency, scoped MCP and CLI.
- IN-404: concurrent editing and conflict handling, with provider-independent transport.
Acceptance: two users collaborate, agent reads/writes only authorized objects, webhook replay does not duplicate work, revoked credentials fail, notifications respect permissions.

## Sprint 5 — Migration, portability and pilot
Goal: customer can migrate, deploy, operate and recover independently.
- OP-501: import of projects, work items and pages from JSON, CSV and Markdown files with dry run, mapping, error report and idempotency.
- OP-502: export, backup/restore, attachment storage adapters, configurable branding and email.
- OP-503: deployment profiles, supported database matrix, upgrade/rollback, security and accessibility audit.
- OP-504: demo workspace, pilot onboarding, pricing interviews and operational runbook.
Acceptance: migrate representative fixture, reconcile counts/links, restore to clean environment, verify permissions and customer branding, document tested deployment targets. No claim of customer validation until observed.

## Shared definition of done
- Working end-to-end workflow on persistent data; migrations reviewed and tested.
- Unit/integration and browser tests, negative authorization cases, CI green.
- Build, deploy, test, fix, redeploy; verify actual runtime and report evidence.
- Accessibility, responsive layouts, keyboard/focus and anti-AI visual review.
- README, backlog, sprint, release notes, operator/user docs and badges updated.
- Reviewable PR; branch protection respected; no secrets or destructive changes.
- Unmet criteria remain open, not silently deferred or marked complete.

Sprint 1 implementation increment: task assignments scoped to workspace members, labels, task activity, read-only detail, searchable list, drag/drop ordering and installation diagnostics implemented. Workspace management increment: invitations, roles, archive/rename, filters, keyboard moves, search and account page implemented and checked in a browser on desktop and phone sizes. Browser checks run in CI. Remaining: GUI database bootstrap for self-hosting. Sprint 2 increment: Markdown pages, page tree, compare and restore, task and page links, Markdown download, and the same fields in the page API; checked in a browser on desktop and phone sizes. Second increment: attachments, Mermaid diagrams, templates and private drafts. Sprint 2 is complete; Sprint 3 is next.

## Ecosystem integration sprint — Paperclip readiness (in progress)
Goal: MallardDesk can securely exchange scoped project work with independently operated Paperclip and Tickets installations without assuming shared authentication, databases, tenant IDs, or deployed cross-service contracts. Initial increment adds owner-managed scoped tokens and versioned task endpoints with replay-safe external references. Outstanding: rate limiting, paginated API, audited token management, contract conformance, integration smoke tests and optional event delivery. The approved Workbench visual baseline must remain unchanged. Do not claim Paperclip or Tickets integration is active until end-to-end tests with those services pass.

Ecosystem hardening increment: cursor pagination/filtering, credential expiry, rate limiting, payload size checks and optional optimistic update protection. Signed webhooks are done. Remaining: OpenAPI, project mappings, Paperclip app and live integration tests.

Agent knowledge increment: project documentation UI, search, scoped agent read/write API, immutable revision history and stale-write protection. Remaining: hierarchy, rich editing, restore, project planning API, installable Paperclip adapter and live Tickets integration.

Linked tasks increment: link, unlink and changed-task API calls, and Paperclip task numbers on the board. The MallardDesk app for Paperclip keeps a linked pair open or closed together. Signed webhooks tell a Paperclip with a public address of a change at once.

Planning increment: browser sprint creation, dated goals, backlog assignment, start/close lifecycle and unfinished-task carryover. Remaining: planning API, estimates, dependencies, sprint reports and browser verification.

Ratings, own fields and webhooks increment: customers rate resolved requests, projects have fields of their own, connected apps get signed messages when something changes and can set types, points, parents, own fields and comments through the API. Browser checks and a PostgreSQL run are part of CI. Remaining: audit records.

Reports and help center increment: sprint burndown, velocity with a forecast for the backlog, help desk numbers, board columns a team names itself, saved and shared filters, public help articles, saved replies, and files on tasks and requests. Checked on PostgreSQL with data from the previous release, and in a browser on desktop and phone sizes. Database, database user and signing key now carry the present name, with an automatic upgrade. Remaining: email.

Email and API increment: a help desk takes requests and answers by email through any mailbox with IMAP and SMTP, without a paid service or a worker. Apps can plan, start and complete sprints. Every API call is documented in the app and as an OpenAPI file, and a test holds the two against the real answers. Checked with real mail servers on PostgreSQL, on data from the live release. Remaining: notifications by email, password reset by email, audit records.
