# Prioritized backlog

Status: ready = actionable; planned = dependency not complete. IDs map to SPRINTS.md. P0 security/build failures interrupt normal work.

| ID | Priority | Status | Deliverable | Depends on |
|---|---|---|---|---|
| WS-105 | P0 | Ready | Secure runtime, static assets, health and configuration | Foundation |
| WS-101 | P1 | Done | Workspace/project and delegated member management | Foundation |
| WS-102 | P1 | Ready | Task metadata, assignments, history and detail | WS-101 |
| WS-103 | P1 | Done | Persistent board ordering, list, filters | WS-102 |
| WS-104 | P1 | Done | Navigation, branding, command palette | WS-101 |
| KB-201 | P1 | Done | Knowledge hierarchy | Sprint 1 |
| KB-202 | P1 | Done | Document editing, attachments and Mermaid | KB-201 |
| KB-203 | P1 | Done | Revisions, templates, drafts and publishing | KB-202 |
| KB-204 | P1 | Done | Search and cross-links | KB-203 |
| AG-301 | P1 | Done | Types, epics, subtasks, points, links, custom columns, saved filters, own fields | Sprint 2 |
| AG-302 | P1 | Done | Backlog and sprint planning | AG-301 |
| AG-303 | P1 | Done | Delivery reports | AG-302 |
| IN-401 | P1 | Done | Comments, mentions, notifications, in the app and by email, with a choice for each person | Sprint 3 |
| IN-402 | P1 | In progress | REST API with sprints, people, due dates, order, OpenAPI and scoped credentials (done); audit records | Sprint 3 |
| IN-403 | P1 | Planned | SCM, MCP and CLI (webhooks are done) | IN-402 |
| IN-404 | P2 | Planned | Concurrent document editing | KB-203 |
| HD-601 | P1 | Done | Help desk: queues, customer form, private request page, response times | AG-301 |
| HD-602 | P1 | Done | Help desk: public help articles, saved replies, files on requests, numbers, satisfaction | HD-601 |
| HD-603 | P2 | Done | Requests and replies by email, through a mailbox the team already has | HD-602 |
| OP-501 | P1 | Planned | Migration | Sprint 4 |
| OP-502 | P1 | In progress | Backup, restore and export (done); branding | Sprint 4 |
| OP-503 | P1 | Planned | Deployment matrix and hardening | OP-502 |
| OP-504 | P1 | Planned | Pilot and commercial validation | OP-503 |

## Known gaps
- Email to people was tested with a stand-in for the mail server, not yet through a real provider. A bounced notification is only noticed when the server refuses it at once.
- Backups are made by hand, or by running the `backup` command from a scheduler. A hosted site has no automatic backup yet.
- A backup leaves out drafts, webhooks, connected apps, mailboxes and email threading. Only a site administrator can restore one.
- Mail is checked while someone has a page open or an app is connected. For nights, a free scheduler has to open /mail/run/, or `run_mail` has to run, as it does in Compose.
- Mailboxes need IMAP and SMTP with a password. Accounts that only allow a sign-in window, such as Outlook.com, don't work yet.
- Email was tested against Dovecot and a local SMTP server, not yet against Gmail or another provider.
- Response times count nights and weekends.
- Burndown and planned-against-finished numbers start with the first sprint started after this release. Work moved out of a sprint while it runs leaves its burndown.
- Development server, debug mode and default credentials: local testing only.
- Django admin is global staff administration, not delegated workspace administration.
- The main workflows are checked in a browser in CI, on desktop and phone sizes. No screen reader test has been done.
- Without email set up, only the site administrator can set a new password, in Administration. Email addresses aren't confirmed.
- Tasks, pages and projects can't be deleted. Pages and projects can be archived; tasks only with their project.
- Pages are listed by title; there is no hand-made order yet.
- Drafts are saved by hand, not automatically. Files and drafts are not in the API yet.
- Files are kept in the database: 4 MB per message, 200 MB per workspace, of which customers can fill 100 MB. Neon's free database is small, so watch its size.
- License decision and dependency license review outstanding.

Triage new defects by customer impact, security and reproducibility. Record acceptance criteria and evidence before closing.

## P0 installation architecture
- Implement protected first-run database selection and connectivity validation, persistent configuration adapter for self-hosted deployments, and secure serverless bootstrap adapter.
- Extend GUI configuration to email, storage, authentication, branding, and backup. General settings and timezone implemented; remaining integrations pending.

## Paperclip ecosystem integration
- EC-101 (implemented in branch): tenant-scoped bearer credentials, owner/admin GUI issuance and revocation; versioned task read/create/update API, replay-safe external references, authorization regression tests.
- EC-102 (P0 before untrusted internet API): per-token rate limiting, request limits, pagination, OpenAPI schema, credential expiry/rotation, audit access and optimistic concurrency.
- EC-103 (done, except a pull connector for Tickets): signed outbound webhook events, retry/outbox and delivery inspection; optional pull-based connector for Paperclip/Tickets after confirming their inbound endpoints.
- EC-104 (P1): customer-controlled mapping between external organizations and MallardDesk workspaces/projects; integration health and test-connection GUI.
- EC-105 (P1): production database integration tests, container LAN smoke tests, Vercel preview end-to-end verification, negative access tests and release readiness.

## EC-106 — Paperclip agent workspace app (P1)
Build an installable Paperclip app/connector for MallardDesk and coordinate the Tickets connector contract. Agents must use MallardDesk for project plans, sprint/backlog management, documentation, runbooks and progress evidence, and Tickets for help desk incidents, requests and escalations. Paperclip remains the execution and delegation authority. Provide discoverable agent tools, scoped service identities, explicit workspace/project mappings, links between records, audit history, retry-safe operations and GUI connection setup. Include engineering, QA and marketing workflows. Preserve MallardDesk's approved visual baseline and independent operation. Acceptance: an authorized Paperclip agent creates and updates a plan, publishes documentation, links work to a help desk ticket, and reports progress; unauthorized cross-workspace access is denied. Verify against actual Paperclip and Tickets instances before declaring complete. Coordinate contracts without modifying other repositories without authorization.

EC-106 increment: projects API (list with counts, replay-safe create) and the installable MallardDesk app in the drakeg/paperclip fork (packages/plugins/plugin-workstead; the folder keeps its old name so installations keep working). Tickets linking remains open.

EC-106 increment: project knowledge UI and scoped documentation API implemented in agent-knowledge branch; Paperclip app installation, project planning and ticket workflow remain open.

AG-302 increment: sprint lifecycle and backlog assignment implemented; reporting and the planning API are done.
