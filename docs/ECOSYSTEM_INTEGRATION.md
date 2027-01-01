# MallardDesk integration contract (v1)

**Ownership:** MallardDesk owns its project/task API and credential lifecycle. Paperclip owns employee/agent execution; Tickets owns help desk incidents. No shared databases, shared authentication or implicit global tenant identities. Hindsight remains an optional external knowledge provider. This document proposes the MallardDesk half of the contract; it does **not** assert adoption by other teams.

## Setup

Workspace owners/admins visit `/spaces/<id>/integrations/`, create a scoped bearer token for each service and copy it once. Token hashes are stored, secrets are not recoverable, and credentials are revoked in the same UI. Each token is bound to one MallardDesk workspace. Human login is separate. Use HTTPS for remote integration; do not put tokens in query strings or application logs. The Paperclip administrator must explicitly map its organizational entity to a MallardDesk workspace/project during integration setup.

## HTTP contract

Every call, with its fields and an example, is at `/api/` in the app. The same description as an OpenAPI 3.1 file is at `/api/v1/openapi.json`.

All JSON. Clients pass `Authorization: Bearer <token>`. API version is indicated in the path and payload. `GET /api/v1/tasks/` requires `tasks:read`, returns up to 100 items in ID order. `POST /api/v1/tasks/` requires `tasks:write`, payload `project_id`, `title`, optional `description`, `status`, `priority` and `reference`. Task creation can bind `reference: {"provider":"paperclip","external_id":"job-123","url":"https://..."}`; repeat submissions with same project/provider/external_id return the existing task (`replayed: true`) rather than duplicate it. `GET /api/v1/tasks/<id>/` requires read; `PATCH` requires write and supports status, title, description and priority. Status choices: backlog, todo, doing, done. Client identifiers are strings, opaque and scoped to the connected workspace. Errors use `{"error":"..."}` with 400/401/404. Each mutation produces a local task event. Independent systems should store MallardDesk's returned task ID and reference, not treat IDs as globally shared.

## Paperclip ownership and proposed sync

Paperclip assigns and executes agent jobs; MallardDesk tracks backlog and sprint state. A Paperclip adapter could create MallardDesk tasks with `provider=paperclip`, update task status on job progress and link a stable Paperclip job ID. **No Paperclip webhook is assumed to exist.** Synchronization is opt-in, authorized by explicit workspace mapping, and should queue retries with exponential backoff rather than block agents. Tickets may link service requests similarly but must not auto-disclose customer incident contents without appropriate authorization. GitHub references can attach to tasks, but there is no automatic GitHub fetch or webhook in this increment.

## Security and next contract version

Rate limiting, pagination beyond 100 items, signed outbound events, credential expiry, fine-grained agent identities, task update idempotency/concurrency and OpenAPI are required before an internet-exposed production integration can be called fully hardened. The API is functional but is still an integration MVP. Never store another application's credentials in MallardDesk unless its administrator explicitly configures them.

## Hardening increment
New credentials expire after 90 days; legacy credentials retain their existing validity until revoked. Rotate by creating a replacement, updating the client and revoking the old credential. The task API enforces a 120-request fixed one-minute window per credential (429 with Retry-After), with row locking on PostgreSQL. GET supports limit (1–100), after (numeric task ID), status and project_id, and returns next_after or null. PATCH optionally accepts If-Unmodified-Since-Version containing the exact updated_at value returned by GET; stale updates return 409. JSON bodies above 256 KiB are rejected. SQLite concurrency and upstream request-size limits require deployment-specific verification.

## Connect button
An app can connect without anyone copying a token.

1. The app makes a random `state` and `verifier`, and sends the person to `/connect/` with `app`, `return_to`, `state` and `challenge` (the unpadded base64url SHA-256 of `verifier`). `return_to` is HTTPS, or HTTP on localhost, without a query.
2. A workspace owner or admin signs in, picks a workspace and approves. They return with `connect=approved`, `code` and `state`, or `connect=cancelled`.
3. The app's server sends `code`, `verifier` and `return_to` to `POST /api/v1/connect/token/` within five minutes and receives the token. A code works once.

These tokens renew for 90 days each time they are used. `DELETE /api/v1/connect/token/` with the token disconnects. Owners can also revoke it on the Integrations page.

## Linked tasks
`PUT /api/v1/tasks/<id>/references/<provider>/` (`tasks:write`) with `external_id` and `url` (HTTPS or empty) links a task to one record in `paperclip`, `tickets` or `github`, replacing that provider's earlier link. It returns 409 when another task in the workspace already has that record. `DELETE` removes the link. Both count as a change to the task.

`GET /api/v1/tasks/` also takes `provider`, `external_id` and `updated_since` (ISO 8601 with an offset, inclusive), so an app can ask only for linked tasks that changed.

The MallardDesk app for Paperclip uses these to keep a linked task and ticket open or closed together. MallardDesk makes no outgoing calls except to webhooks and mailboxes that a workspace has set up.

## Projects
`GET /api/v1/projects/` (`tasks:read`) returns up to 100 projects in ID order with the workspace name, task counts by status and the number of documentation pages. It takes `after` and returns `next_after`. `POST /api/v1/projects/` (`projects:write`) takes only `name`. Sending the same name again returns the existing project with `replayed: true`.

Projects also return `key` and `kind` (`work` or `desk`). Each project also lists its own `fields` with a name, type and options. Tasks also return `key` (such as MD-12) and `column` (the name of its board column), which are read-only. Projects can name their own columns, but `status` always has one of the same four values, and setting it moves the task to the first column that counts as it. A task created in a help desk project becomes a request.

## Types, points, parents and own fields
`POST` and `PATCH` on tasks also take:

- `type`: `epic`, `story`, `task`, `bug` or `subtask`. The default is `task`.
- `points`: a whole number from 0 to 999, or null.
- `parent_id`: the ID of a task in the same project, or null. Stories, tasks and bugs go in an epic; a subtask needs a story, task or bug. Moving a subtask takes it to its parent's sprint, and an epic leaves its sprint.
- `fields`: the project's own fields by name, such as `{"Browser": "Safari", "Paid": true}`. Names ignore case. Numbers and yes-or-no values are JSON numbers and booleans, dates are `2027-01-04`, and null clears a field. Fields you leave out keep their value.
- `sprint_id`: a sprint of the same project that isn't completed, or null for the backlog. Epics have no sprint, and a subtask goes with its parent.

In a help desk project a task is always a request, so type, points, parent and sprint are refused. A wrong value returns 400 and changes nothing.

## Sprints
`GET /api/v1/projects/<id>/sprints/` (`tasks:read`) lists sprints and takes `state` and `after`. `POST` (`tasks:write`) plans one with `name`, `starts`, `ends` and optionally `goal`; the same name and dates again return the first one with `replayed: true`.

`PATCH /api/v1/projects/<id>/sprints/<id>/` changes those fields, or the `state`: `active` starts a sprint and `closed` completes it. One sprint runs at a time. Completing takes an optional `next_sprint_id`, a planned sprint that gets the unfinished work; otherwise it returns to the backlog. A completed sprint can't be changed (409), and asking for the state it already has changes nothing.

`GET /api/v1/tasks/?sprint_id=<id>` lists the work in a sprint, and `sprint_id=none` the work without one.

## Comments
`GET /api/v1/tasks/<id>/comments/` (`tasks:read`) returns up to 100 comments, oldest first, with `after` and `next_after`. `POST` (`tasks:write`) takes `body`, and optionally:

- `external_id`: your own ID for it, up to 160 characters. Sending it again returns the first comment with `replayed: true`.
- `public`: true sends it to the customer as a reply. Only for requests; without it, a comment is a note for the team.

A comment shows the connection's name as its author. People it names with @, the assignee and others in the conversation are notified. Archived projects refuse comments with 403.

## Webhooks
MallardDesk can send a signed message as soon as something changes. An app sets up its own with `PUT /api/v1/webhook/` (`tasks:read`) and `{"url": "https://…", "secret": "…"}`, with a secret of 32 to 200 characters that the app chooses. MallardDesk first sends a `ping`; if the address doesn't answer with a 2xx status within three seconds, it returns 422 with the reason and keeps what was there. `GET` shows the state and `DELETE` ends it. Each connection has one, and it ends with the connection. Owners and admins can also add an address by hand under Connected apps; the secret is then shown once.

Each message is a `POST` with `{"version": "1", "workspace_id": "…", "events": [...]}` and up to 50 events:

| Type | Holds |
|---|---|
| `task.created`, `task.updated` | `task_id`, `project_id`, `key`, `status`, `references` |
| `comment.created` | `comment_id`, `task_id` or `page_id`, `project_id`, `public`, `from_customer` |
| `page.created`, `page.updated` | `page_id`, `project_id`, `version`, `archived` |
| `sprint.created`, `sprint.updated` | `sprint_id`, `project_id`, `state` |
| `ping` | nothing more |

Every event has an `id`, `type` and `at`. New types can be added, so ignore those you don't know. A message says what changed, never the words in it: read the rest through the API. An app only hears of what it may read (`tasks:read` or `knowledge:read`), and never of changes it made itself.

**Checking a message.** The `MallardDesk-Signature` header is `t=<unix time>,v1=<hex>`, where the hex is HMAC-SHA256 of `<unix time>.<raw body>` with the secret. Compare in constant time and refuse times more than five minutes off.

**Delivery.** Answer with 2xx quickly and do the work afterwards. A message that fails is kept and tried again after 1, 5, 15 and 60 minutes, then 4 and 12 hours. A retry needs some activity to carry it: the next change, or any API call. After three days without an answer the webhook is turned off and the owners are notified. An event can arrive twice or out of order, so treat it as a hint to read the current state, and keep a slow regular check as a safety net.

**Addresses.** Only `https://` addresses on the public internet are accepted, and redirects aren't followed. A self-hosted installation can allow its own network under Settings.

## Archived projects
Archived projects, and every project in an archived workspace, refuse new tasks and pages with 403. Archived projects are left out of the project list, and creating a project with the same name makes a new one. Existing tasks can still be read and updated, so a linked record elsewhere can stay in step.

## Agent documentation
Project knowledge pages are shared by browser users and scoped service clients. Issue knowledge:read and/or knowledge:write credentials. GET and POST /api/v1/projects/{project_id}/pages/ list and create pages; GET and PATCH /api/v1/projects/{project_id}/pages/{page_id}/ read and update. POST accepts title, body (Markdown), parent_id and task_ids; PATCH accepts the same fields, requires the current integer version and returns 409 on stale updates. Every change to a title or body records an immutable revision and raises the version; moving a page or changing its tasks does neither. A revision is recorded with its human username or integration credential name. List responses support the after cursor. 

Responses also hold `parent_id` (a page ID or null), `task_ids` and `archived`. `parent_id` must be an unarchived page of the same project that is not under the page itself; null moves the page to the top. `task_ids` replaces the page's whole list of linked tasks, up to 100, all from the same project. A wrong ID returns 400 and changes nothing. In a body, `#12` links to task 12 and `[[Page title]]` to a page, both in the same project; raw HTML is shown as text. Archived pages are left out of lists, can still be read by ID, and refuse changes with 403.

## People, due dates and order
`GET /api/v1/members/` lists who can be assigned work, without email addresses. Tasks take `assignee_id` and `due`, both of which accept null, and `before_id` or `after_id` to change their place in the project's one order. `GET /api/v1/tasks/?project_id=4&order=backlog` lists them in that order. An assigned person is notified. Changing only the order doesn't change `updated_at` and sends no webhook.
