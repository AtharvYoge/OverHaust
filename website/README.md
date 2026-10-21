# OverHaust website

Public site and early-beta list for OverHaust. This directory is separate from the local engine. It does not change retrieval, ranking, indexing, or benchmarks.

The site explains the product and collects early beta requests. Install notes stay available, and they are not the main action. There is no public installer. The GitHub repository is private. Joining the list is not required to run a checkout you already have.

## Stack

Next.js (App Router), React, TypeScript, and Tailwind CSS v4. Motion uses GSAP, ScrollTrigger, and Lenis, and it turns off when the visitor prefers reduced motion. Requests, messages, sessions, and rate limits are stored with SQLite through `better-sqlite3`.

SQLite is enough because this site is one process and one database file. It does not need a hosted database to run. A reverse proxy terminates HTTPS. The engine stays Python and is not imported here.

## What is real today

Checked against the repository, not invented for this site:

- Local memory in SQLite (`data/overhaust_memory.db` or `OVERHAUST_DB_PATH`).
- Context assembly, search, and token estimates. Estimates are not a bill.
- A folder scan you choose. It reads text files and does not run them.
- MCP stdio server: `python3 -m services.mcp_server.server`.
- Local HTTP service: `python3 -m services.api.main`. It has no login. The code default bind host is `0.0.0.0`. Set `OVERHAUST_API_HOST=127.0.0.1`.
- Setup file generators for Cursor, Claude Code, and Windsurf. They are marked coming soon until tested inside those apps.
- No PyPI package, no install script, no Replit or OpenClaw adapter.
- Desktop shell can check `GET /health` on localhost:8000. Project tools are still a later phase.
- Python 3.11+ as documented. There is no `overhaust` command-line tool.

## Develop

```bash
cd website
cp .env.example .env
npm ci
npm run dev
```

Open http://localhost:3000. The dev server stores `website/data/site.db` unless `SITE_DATABASE_PATH` is set. Mail is off until SMTP variables are set. The UI says when mail was not sent.

## Checks

```bash
cd website
npm test
npm run typecheck
npm run build
node tests/bundle-secrets.mjs
```

`npm test` covers validation, duplicates, honeypot, rate limit, auth, unauthorized admin reads, contact messages, mail failure, database open failure, jargon on the home page, and client imports.

Page rendering is `node tests/smoke.mjs` after `npm run build`. It needs port 3456 free.

From the repository root, the engine tests stay:

```bash
python3 -m pytest -q
```

## Environment

See `.env.example`. Placeholders only. Never commit `.env`.

| Name | Required | Purpose |
| --- | --- | --- |
| `SITE_URL` | Before production build | Canonical links and email links. No trailing slash. |
| `SITE_SECRET` | Production | Random string, 32+ characters. Hashes network addresses. |
| `SITE_DATABASE_PATH` | No | SQLite file. Default `data/site.db`. In Docker, `/data/site.db`. |
| `TRUST_PROXY` | No | Set to `1` only behind a proxy that overwrites `X-Forwarded-For`. |
| `PUBLIC_CONTACT_EMAIL` | No | Shown on the contact page only if it looks like an email. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | No | If host or from is empty, no mail is sent and the site says so. |
| `EMAIL_DEV_SHOW_LINK` | No | `true` only in development, to show a confirmation link. |
| `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD` | No | Creates the first admin only when the table is empty. Unset after. |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | For the script | Used by `npm run create-admin`. Not read by the server. |

Generate a secret with `openssl rand -hex 32`.

## Data and admin

Migrations live in `migrations/` and run when the site opens the database. `npm run migrate` does the same thing.

There is no default admin and no seeded password. Create the first one:

```bash
cd website
ADMIN_EMAIL="you@example.com" ADMIN_PASSWORD="a-long-unique-password" npm run create-admin
```

The password must be at least 12 characters and not a common guess. If that email already exists, the script stops.

Sign in at `/admin/login`. Requests are at `/admin`. The inbox is at `/admin/inbox`. Statuses are pending, approved, waitlisted, and rejected. `pending_verification` means a confirmation link was sent and not opened yet. The public cannot list applicants.

Duplicate beta emails update the note while the request is still pending. They do not create a second row. A hidden field and a one-second minimum delay drop simple bots. Eight beta posts per hour are allowed per hashed address.

## Email

- SMTP configured and the send works: the person is asked to open a link within two days.
- SMTP missing: the request is saved as pending and the page says no confirmation was sent.
- SMTP set but the send fails: the request is still saved, and the page says the email did not send.

Development can set `EMAIL_DEV_SHOW_LINK=true` to show the link. Production ignores that flag.

## Production

Set `SITE_URL` and `SITE_SECRET` before the build. `SITE_URL` is read when pages are built.

```bash
cd website
npm ci
npm run build
NODE_ENV=production SITE_SECRET="..." SITE_URL="https://example.com" npm start
```

Health check: `GET /health` returns `{"status":"ok"}` or 503 `{"status":"unavailable"}`. It does not include counts or personal data.

### Docker

```bash
cd website
cp .env.example .env
# edit SITE_URL, SITE_SECRET, and optional SMTP
docker compose build
docker compose up -d
docker compose exec web node scripts/create-admin.mjs
```

`create-admin` still needs `ADMIN_EMAIL` and `ADMIN_PASSWORD` in the container environment. Pass them once, then unset them.

The database file is the `site-data` volume, mounted at `/data`.

### Domain and HTTPS

Point DNS at the host. Use the example `Caddyfile` (or any reverse proxy) in front of port 3000. Set `TRUST_PROXY=1` so rate limits see the visitor address. Keep the Node port private to the proxy. Caddy obtains a certificate when ports 80 and 443 are reachable. Do not put secrets in the Caddyfile.

### Staging and production

Use two hosts or two compose projects. Give each its own `.env`, `SITE_URL`, `SITE_SECRET`, and volume. Do not copy the production database onto a laptop to test. Staging can leave SMTP empty. The UI will say mail is not sent.

### Backup and restore

Stop the process so the file is quiet, or use SQLite's online backup. Copy `/data/site.db` (and `-wal` / `-shm` if you copy while it is open; stopping first is simpler).

Restore: stop the site, replace the file, start the site. Check `/health`.

### Rollback

Keep the previous image tag. `docker compose` down, start the previous image, and leave the volume in place if the schema has not changed. The migration table records applied files. Do not delete rows from `schema_migrations` unless you know the schema matches.

This repository does not deploy, publish a release, or change production infrastructure by itself.

## Security notes

- Server-side checks, parameterized SQL, scrypt passwords, hashed session ids, HttpOnly cookies, origin checks, and a content security policy.
- No file uploads and no redirect parameter.
- Logs omit email, message text, and tokens.
- The local engine API is a separate program. This site does not proxy it and does not receive repositories.

## Privacy notes

The site stores beta fields, contact messages, and a hash of the network address. It does not collect code, prompts, embeddings, or chats. Deletion requests go through the contact form. Details are on `/privacy`.
