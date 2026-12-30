# MallardDesk integration contract (v1)

**Ownership:** MallardDesk owns its project/task API and credential lifecycle. Paperclip owns employee/agent execution; Tickets owns help desk incidents. No shared databases, shared authentication or implicit global tenant identities. Hindsight remains an optional external knowledge provider. This document proposes the MallardDesk half of the contract; it does **not** assert adoption by other teams.

## Setup

Workspace owners/admins visit `/spaces/<id>/integrations/`, create a scoped bearer token for each service and copy it once. Token hashes are stored, secrets are not recoverable, and credentials are revoked in the same UI. Each token is bound to one MallardDesk workspace. Human login is separate. Use HTTPS for remote integration; do not put tokens in query strings or application logs. The Paperclip administrator must explicitly map its organizational entity to a MallardDesk workspace/project during integration setup.

## HTTP contract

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

The MallardDesk app for Paperclip uses these to keep a linked task and ticket open or closed together. MallardDesk makes no outgoing calls.

## Projects
`GET /api/v1/projects/` (`tasks:read`) returns up to 100 projects in ID order with the workspace name, task counts by status and the number of documentation pages. It takes `after` and returns `next_after`. `POST /api/v1/projects/` (`projects:write`) takes only `name`. Sending the same name again returns the existing project with `replayed: true`.

Projects also return `key` and `kind` (`work` or `desk`). Tasks also return `key` (such as MD-12), `type`, `points`, `parent_id` and `column` (the name of its board column); these are read-only for now. Projects can name their own columns, but `status` always has one of the same four values, and setting it moves the task to the first column that counts as it. A task created in a help desk project becomes a request.

## Archived projects
Archived projects, and every project in an archived workspace, refuse new tasks and pages with 403. Archived projects are left out of the project list, and creating a project with the same name makes a new one. Existing tasks can still be read and updated, so a linked record elsewhere can stay in step.

## Agent documentation
Project knowledge pages are shared by browser users and scoped service clients. Issue knowledge:read and/or knowledge:write credentials. GET and POST /api/v1/projects/{project_id}/pages/ list and create pages; GET and PATCH /api/v1/projects/{project_id}/pages/{page_id}/ read and update. POST accepts title, body (Markdown), parent_id and task_ids; PATCH accepts the same fields, requires the current integer version and returns 409 on stale updates. Every change to a title or body records an immutable revision and raises the version; moving a page or changing its tasks does neither. A revision is recorded with its human username or integration credential name. List responses support the after cursor. 

Responses also hold `parent_id` (a page ID or null), `task_ids` and `archived`. `parent_id` must be an unarchived page of the same project that is not under the page itself; null moves the page to the top. `task_ids` replaces the page's whole list of linked tasks, up to 100, all from the same project. A wrong ID returns 400 and changes nothing. In a body, `#12` links to task 12 and `[[Page title]]` to a page, both in the same project; raw HTML is shown as text. Archived pages are left out of lists, can still be read by ID, and refuse changes with 403.
