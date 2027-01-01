# MallardDesk

[![Python](https://img.shields.io/badge/Python-3.12%2B-blue?logo=python)](https://python.org) [![Django](https://img.shields.io/badge/Django-6.1-092E20?logo=django)](https://djangoproject.com) [![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-blue?logo=postgresql)](https://postgresql.org) [![Docker](https://img.shields.io/badge/Docker-Compose-blue?logo=docker)](https://docs.docker.com/compose/)
[![CI](https://github.com/drakeg/mallarddesk/actions/workflows/ci.yml/badge.svg)](https://github.com/drakeg/mallarddesk/actions/workflows/ci.yml) [![Issues](https://img.shields.io/github/issues/drakeg/mallarddesk)](https://github.com/drakeg/mallarddesk/issues) [![PRs](https://img.shields.io/github/issues-pr/drakeg/mallarddesk)](https://github.com/drakeg/mallarddesk/pulls)

Self-hosted project management and knowledge workspace.

Local development: run `docker compose up -d --build`, then open http://localhost:8094/ and complete first-run setup to create your administrator account and initial workspace. Existing installations go directly to login. Set PORT to change the exposed port. Owners and admins invite people with a one-time link from the workspace page. Development credentials and debug mode are not suitable for production. SQLite is available for local tests; PostgreSQL is the Compose default.

## Project documentation
- [Product direction](docs/PRODUCT.md)
- [Sprint roadmap and acceptance criteria](SPRINTS.md)
- [Prioritized backlog](BACKLOG.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Operations](docs/OPERATIONS.md)
- [Security](docs/SECURITY.md)
- [Design contract](DESIGN.md)
- [Contribution guide](CONTRIBUTING.md)
- [Agent instructions](AGENTS.md)
- [Release history](RELEASES.md)

Status: project management (work items, epics, backlog, sprints, boards) and a help desk with a customer request form are in place, with reports, board columns of your own, saved filters, saved replies, files on requests, satisfaction ratings, fields of your own, a public help center, and requests and replies by email through a mailbox you already have. People get their notifications by email if they like, and can replace a forgotten password by themselves. A workspace can be backed up to one file and restored, and projects export as CSV and Markdown. Documentation has Markdown pages in a tree, versions you can compare and restore, and links between pages and tasks; it also has files, Mermaid diagrams, templates and private drafts. No production release has been published.

## Paperclip and ecosystem integration

MallardDesk exposes an optional, versioned task API with workspace-scoped bearer credentials. Every call is described at `/api/` in the app, and as an OpenAPI file at `/api/v1/openapi.json`. See [integration contract](docs/ECOSYSTEM_INTEGRATION.md) for setup, isolation, webhooks, replay protection and limitations. Paperclip, Tickets, Hindsight and GitHub remain independently operated; no integration is enabled by default.
