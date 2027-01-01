# Operations

## Current local environment
Run `docker compose up -d --build` from repository root. Default URL http://localhost:8094. Change PORT to avoid conflicts. Open the application in a trusted private network before exposing it to other users. The first-run form creates the initial administrator and workspace, then permanently closes. Existing accounts are preserved. CLI createsuperuser remains an operator recovery option. Inspect with `docker compose ps` and `docker compose logs web`.

Database data lives in the Compose data volume. Do not run down -v unless deliberately deleting data. DB_NAME, DB_USER, DB_PASSWORD and SECRET_KEY are deployment inputs. Current Compose uses debug mode and Gunicorn; do not expose it to the public internet or use default credentials for production.

## Production readiness gate
Gunicorn, static serving and /health/ are implemented. For production set PRODUCTION=1, DEBUG=0, a strong SECRET_KEY, explicit ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS. Enable TRUST_PROXY=1 only behind a trusted proxy that strips incoming forwarded headers. TLS termination, secret injection, migration procedure, backups and restore drill still require deployment validation. Test external database configuration and document supported engines. Document upgrade and rollback before pilot. These are outstanding tasks, not current capabilities.

## Vercel deployment
1. In the Vercel project, open Storage and connect a Neon Postgres database to **Production**. Its settings are picked up by themselves. Any other PostgreSQL works with DB_HOST, DB_PORT, DB_NAME, DB_USER and DB_PASSWORD (at least 12 characters).
2. Redeploy. The production build applies database migrations before the new version goes live; preview builds never touch the database.
3. Open the site and create the administrator. Do this straight away: the page belongs to whoever uses it first, and closes after the first account.

There is no setup code and no key to make up. The signing key comes from the private database password unless SECRET_KEY is set.

Hostnames, HTTPS, secure cookies and proxy headers are set automatically on Vercel. Add ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS only for a custom domain. Until a database is connected, every page leads to /installation/, which names what is missing. A failed migration fails the build and leaves the current version running. Back up the database before a release with a destructive migration.

General application settings are available at /settings/ to system administrators. Database bootstrap remains deployment-configured until the protected installer and durable configuration adapters are implemented. Do not expose an unclaimed installer publicly.

The /installation/ diagnostic page works without database-backed authentication or templates. It distinguishes unavailable database and pending migrations without exposing connection credentials. It is read-only: database selection and secure persistence remain outstanding.

Integration credentials are managed by a workspace owner/admin at `/spaces/<id>/integrations/`. Bearer tokens are shown only once, stored as SHA-256 hashes, bound to one workspace, and may be revoked immediately. Integration is disabled by default until a token is explicitly created. Require HTTPS for remote integrations; avoid connecting a publicly accessible preview to production agent workloads.

## Database name
New installations use the database and user `mallarddesk`. Installations from before December 2026 used `workstead` for both.
- **Docker Compose with the defaults:** run `docker compose up -d --build` as usual. `upgrade_names.py` renames both before migrations. Back up first with `docker compose exec db pg_dump -U workstead workstead > backup.sql`.
- **You set DB_NAME or DB_USER yourself, or the database is Neon through Vercel:** nothing changes.
- **DB_HOST is set without DB_NAME, outside Docker:** the default used to be `workstead`. Set `DB_NAME=workstead` to keep using it, or run `python upgrade_names.py` once.
- **Going back to an earlier release after the rename:** start it with `DB_NAME=mallarddesk` and `DB_USER=mallarddesk`.

## Help desk email
Under a help desk's Settings, choose Set up email. Any mailbox with IMAP and SMTP works, and nothing has to be paid for. A mailbox of its own is best. To share one, use an address such as you+support@gmail.com and fill in the real user name under More options; then only mail to that address becomes a request.

- **Gmail:** turn on 2-Step Verification, then make an app password at https://myaccount.google.com/apppasswords.
- **When it is checked:** at most every two minutes, whenever someone opens a page or a connected app makes a call. Replies go out right after the page has loaded.
- **At night on Vercel:** let a free uptime monitor or scheduler open `https://<your site>/mail/run/` every 10 minutes. Each run wakes the database, and Neon's free plan has a monthly limit on active hours, so don't make it much more often.
- **Docker Compose:** the `mail` container checks every minute. Elsewhere, run `python manage.py run_mail` from a scheduler, or with `--every 60` as a service. It needs the same DB_* and SECRET_KEY as the site.
- **Changing SECRET_KEY, or the database password where the key comes from it:** saved mailbox passwords can't be read any more. The mailbox page says so; type the password again.
- **Links in emails** lead to the address that was open when the mailbox was saved. Save it again after moving to another domain.
- **What was left out** of a request, such as files that are too large, is still in the mailbox.

## Email to your team
A site administrator opens Settings, then Email to your team. It uses a mailbox you already have to send notifications and links for a forgotten password. It may be the same account as a help desk's. It only sends, so IMAP isn't needed. Gmail needs an app password, as above.

- Each person chooses under Your account: as they come in, once a day after 8:00 in the site's timezone, or never. Accounts without an email address get nothing.
- Email goes out when a page is open, an app calls, or `/mail/run/` or `run_mail` runs, just like help desk email. Daily emails need one of these in the morning.
- A link for a new password works once, for two hours. Without email, or if the administrator is locked out, run `python manage.py changepassword <username>`.
- After moving to another domain, save the mailbox again, because links lead to the address that was open then.

## Backup and restore
**In the browser:** a workspace's owner or admin opens its Settings and chooses Download backup. A site administrator chooses Restore from a file under Settings. Restoring always makes a new workspace and changes nothing that is there. Keep the page open until it says it is done.

**From a scheduler:** `python manage.py backup /backups` writes a file for each workspace, and `python manage.py restore <file> --owner <username>` reads one. With Docker Compose: `docker compose exec web python manage.py backup /tmp/backups`, then `docker compose cp web:/tmp/backups .`

**What is in it:** projects, columns, fields, tasks, requests, sprints, comments, history, pages and their versions, files, saved replies and filters. People are matched by user name and email; where there is no such account, their name stays on what they wrote. **What is not:** passwords, connected apps, webhooks, mailboxes, invitations, notifications and unpublished drafts.

The file is gzip over lines of JSON and isn't encrypted. It holds customers' names and addresses, so store it accordingly. For the whole database, accounts included, use `pg_dump`.
