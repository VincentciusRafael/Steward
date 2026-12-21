# Deploying Steward

Steward deploys as **one Vercel project with two services** (Vercel Services): a Vite
frontend and a FastAPI backend, sharing one domain and one set of environment variables.
Locally it runs with SQLite and no cloud dependencies.

## 1. Local development

Requirements: Python 3.11+, Node.js 20+.

```bash
# from the repository root
cp .env.example .env                  # Windows: Copy-Item .env.example .env
pip install -r backend/requirements.txt
# or: pip install -e "backend[dev,vercel]"
```

The backend loads `.env` from the current working directory (or `$STEWARD_HOME`). With no
`DATABASE_URL` it uses SQLite at `./state/steward.db`; the first boot creates the schema
and seeds a demo workspace.

**Option A — single origin (simplest):**

```bash
cd frontend && npm install && npm run build && cd ..
uvicorn main:app --app-dir backend --port 8000
# open http://127.0.0.1:8000
```

`create_app()` automatically finds `frontend/dist` at the repository root and serves the
SPA with history fallback, or point `STEWARD_FRONTEND_DIST` at a build directory.

**Option B — hot reload (two terminals):**

```bash
# terminal 1: API on :8000
uvicorn main:app --app-dir backend --port 8000 --reload

# terminal 2: Vite dev server on :5173 with /api proxy to 127.0.0.1:8000
cd frontend && npm run dev
```

In development the runtime bootstraps a demo admin: **`admin@steward.local` /
`steward-demo`** (shown on the login screen). Override with `STEWARD_ADMIN_EMAIL` and
`STEWARD_ADMIN_PASSWORD`. Set `STEWARD_DEMO_SEED=false` for an empty workspace.

**Background jobs locally:** with the defaults (`QUEUE_MODE=local`,
`STEWARD_INLINE_JOBS=true`) each enqueued job runs in-process. To drain jobs out-of-band:

```bash
python -m steward.worker --loop          # polls the DB queue every 2 s
# or click "Tick queue" / POST /api/jobs/tick, or call /api/internal/cron with CRON_SECRET
```

**Legacy CLI (file sandbox, unchanged):**

```bash
steward demo-seed
steward run --once
steward dashboard        # http://127.0.0.1:8765
```

## 2. Vercel Services deployment

The root `vercel.json` defines both services and the public routing:

- `backend/` — FastAPI, `framework: "fastapi"`, `entrypoint: "main:app"` (see
  `backend/main.py`). `backend/requirements.txt` installs FastAPI, SQLAlchemy, psycopg,
  and the Vercel SDKs. `backend/pyproject.toml` registers the queue subscriber
  (`worker`) and durable workflow (`workflows:wf`) through `[tool.vercel]`.
- `frontend/` — Vite static SPA (`framework: "vite"`, SPA rewrite to `/index.html`).
- Top-level rewrites send `/api/(.*)` to the backend (path preserved, so FastAPI sees
  `/api/...`) and everything else to the frontend. Both the root URL `/` and deep links
  such as `/runs/...` and `/settings` resolve to the SPA.
- `crons` calls `GET /api/internal/cron` once a day at 06:00 UTC. On plans that allow
  more frequent cron, shorten the schedule for faster recovery of unpublished jobs;
  ingesting mail also publishes immediately.

### Steps

1. **Import the repository** into Vercel. Keep the project root at the repository root so
   `vercel.json` is picked up. No Root Directory override is needed.
2. **Create PostgreSQL** (Vercel Marketplace Neon/Postgres or any Postgres provider) and
   set `DATABASE_URL` to a `postgresql://...` URL (or let `POSTGRES_URL` /
   `POSTGRES_PRISMA_URL` be injected). The app upgrades the URL to `psycopg` v3.
   Tables are created automatically on first boot (`Base.metadata.create_all`); for an
   existing database use the Alembic migrations (see *Schema migrations* below).
   Do not use SQLite in production: serverless filesystems are ephemeral.
3. **Set environment variables** (Production and Preview as appropriate). See the table
   below. At minimum: `DATABASE_URL`, `STEWARD_ADMIN_EMAIL`, `STEWARD_ADMIN_PASSWORD`,
   `SESSION_SECRET`, `CRON_SECRET`, `STEWARD_INGEST_SECRET`.
4. **Blob storage (optional):** connect a Vercel Blob store to the project. Vercel
   injects `BLOB_READ_WRITE_TOKEN` (or exposes OIDC `BLOB_STORE_ID`), and
   `BLOB_ENABLED` defaults to true when either is present. Raw emails are archived under
   `inbox/`, `review/` and `outbox/` for audit/review; if Blob is unavailable the agent
   still works from the database copy and logs a warning.
5. **Queues / Workflows (Vercel):** On Vercel, `QUEUE_MODE` defaults to `vercel`.
   - The default path publishes `{ "job_id": "..." }` to the Vercel Queue topic
     `STEWARD_QUEUE_TOPIC` (default `steward-jobs`). `backend/worker.py` registers the
     `@subscribe(topic="steward-jobs")` handler; on deferred or not-yet-due jobs it raises
     `RetryAfter` so delivery is retried later.
   - Set `WORKFLOWS_ENABLED=true` to dispatch the same job ids through Vercel Workflows
     (`backend/workflows.py`, `workflows:wf`) instead of Queues. Steps are idempotent
     because the database row is claimed before execution.
   - If neither SDK is available or publishing fails, enqueue still succeeds: jobs stay
     `pending` with `published_at = null` and the next cron tick / queue tick republishes
     them.
6. **Deploy.** Vercel builds both services. Open the deployment URL; `/` serves the
   dashboard, `/api/health` reports `version`, `database` (`postgresql`) and `environment`.
7. **Sign in** with the bootstrap admin email/password, then create further accounts in
   **Settings → Users**.

### Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | SQLite `./state/steward.db` | Primary database. `postgres://`/`postgresql://` upgraded to `postgresql+psycopg://`. `POSTGRES_URL` / `POSTGRES_PRISMA_URL` are fallbacks |
| `STEWARD_HOME` | cwd (or `/tmp/steward` on Vercel) | Base directory for `.env`, legacy sandbox, generated session secret storage path |
| `STEWARD_ENV` | `development` (`production` on Vercel) | Enables production defaults: `COOKIE_SECURE=true`, demo seed off, no demo admin |
| `STEWARD_ADMIN_EMAIL`, `STEWARD_ADMIN_PASSWORD` | — | Bootstrap admin created on first boot when the users table is empty. Required in production |
| `SESSION_SECRET` | generated & stored in DB | HMAC key for session cookies (32+ chars recommended). Set explicitly so rotating instances share it without a DB round-trip |
| `SESSION_TTL_SEC` | `604800` (7 days) | Session token/cookie lifetime |
| `COOKIE_SECURE` | `true` in production | `Secure` attribute on the session cookie |
| `STEWARD_DEMO_SEED` | `true` in development, `false` in production | Seed demo contacts/calendar/emails when the database is empty |
| `STEWARD_SIGNUP_MODE` | `closed` | `open` adds a "Create account" form to the login page for self-service registration; `closed` keeps account creation admin-only |
| `STEWARD_SIGNUP_ROLE` | `viewer` | Role granted to self-registered accounts: `viewer` or `operator` (never `admin`) |
| `CRON_SECRET` | — | Required for `/api/internal/cron` (Vercel Cron sends `Authorization: Bearer $CRON_SECRET`) and accepted by `/api/internal/queue` |
| `STEWARD_INGEST_SECRET` | — | Required for `/api/internal/ingest`; accepted by `/api/internal/queue` |
| `LLM_PROVIDER` | `mock` | `mock` or `anthropic`; can be overridden in Settings |
| `LLM_MODEL` | `claude-haiku-5-5` | Model name passed to the provider |
| `ANTHROPIC_API_KEY` | — | Server-side key for the Anthropic provider; never returned by the API |
| `LLM_TIMEOUT_SEC`, `MAX_STEPS`, `RUN_TIMEOUT_SEC`, `MAX_REPLIES_PER_HOUR`, `MAX_BOOKINGS_PER_DAY`, `ALLOW_FIRST_CONTACT`, `POLL_SEC`, `PRICE_IN_PER_MTOK`, `PRICE_OUT_PER_MTOK`, `OWNER_NAME`, `OWNER_ADDRESS`, `DEFAULT_TIMEZONE` | see `.env.example` | Environment defaults for operational settings; database overrides set in Settings take precedence |
| `MAIL_PROVIDER` | `sandbox` | `sandbox`, `gmail` or `microsoft` (Outlook). External providers need a connection from Settings |
| `CALENDAR_PROVIDER` | `sandbox` | `sandbox`, `google` or `microsoft` |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | — | Google OAuth web client for Gmail + Calendar; server-side only |
| `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET`, `MICROSOFT_TENANT` | tenant `common` | Entra ID app registration for Graph mail + calendar |
| `STEWARD_PUBLIC_URL` | request origin | Public origin used to build `/api/integrations/oauth/callback` |
| `OAUTH_REDIRECT_URI` | — | Explicit callback override; must match the provider app registration exactly |
| `INTEGRATION_ACCOUNT` | first connected | Mailbox address whose stored token is used when several are connected |
| `STEWARD_TOKEN_ENCRYPTION_KEY` | `SESSION_SECRET` | AES-256-GCM key for OAuth tokens at rest (32+ random chars). Rotating it forces reconnect |
| `QUEUE_MODE` | `local` (`vercel` on Vercel) | `local` drains the DB queue in-process/worker; `vercel` publishes to Queues/Workflows |
| `STEWARD_QUEUE_TOPIC` | `steward-jobs` | Queue topic name; must match the subscriber in `steward/worker.py` |
| `STEWARD_INLINE_JOBS` | `true` when local | Drain jobs immediately inside the request/process |
| `WORKFLOWS_ENABLED` | `false` | Dispatch due jobs via Vercel Workflows instead of Vercel Queues |
| `BLOB_ENABLED` | auto | Enable Vercel Blob archiving (`true` when token/store detected) |
| `BLOB_ACCESS` | `private` | Blob access mode: `private` or `public` |
| `BLOB_READ_WRITE_TOKEN`, `BLOB_STORE_ID` | — | Blob credentials injected by Vercel; server-side only |
| `STEWARD_FRONTEND_DIST` | auto | Path to a built SPA `dist` directory for single-service local hosting |

Never commit `.env` or real secrets. The Settings page only shows whether secrets are
configured, never their values. Changing `STEWARD_ADMIN_PASSWORD` later does not reset
the password of an existing user; change it in **Settings → Users**.

### Mail and calendar providers (OAuth)

The sandbox works without credentials. To use real mailboxes and calendars:

1. **Google (Gmail + Google Calendar).** In Google Cloud Console create a project,
   enable the Gmail API and Google Calendar API, configure the OAuth consent screen
   (scopes `gmail.modify`, `gmail.send`, `calendar`, `openid`, `email`) and create an
   OAuth client of type *Web application*. Add
   `https://<your-domain>/api/integrations/oauth/callback` as an authorized redirect URI.
   Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `MAIL_PROVIDER=gmail`,
   `CALENDAR_PROVIDER=google` and `STEWARD_PUBLIC_URL`.
2. **Microsoft (Outlook + Calendar).** Register an app in Microsoft Entra ID, add a web
   redirect URI (same callback), create a client secret, and grant delegated Graph
   permissions: `User.Read`, `Mail.ReadWrite`, `Mail.Send`, `Calendars.ReadWrite`,
   `offline_access`. Set `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET`,
   `MICROSOFT_TENANT`, `MAIL_PROVIDER=microsoft`, `CALENDAR_PROVIDER=microsoft`.
3. Set `STEWARD_TOKEN_ENCRYPTION_KEY` (or rely on `SESSION_SECRET`) so tokens are encrypted
   at rest.
4. Apply the schema migration: `cd backend && python -m alembic upgrade head`.
5. Sign in as an operator/admin, open **Settings → Integrations**, click **Connect** and
   finish consent. Tokens are stored encrypted; the status view shows the mailbox, scopes
   and expiry but never a token.
6. The cron endpoint pulls new mail (`pull_mail`) before draining the queue, or click
   **Sync mailbox now**. Provider mail then follows the normal sanitize → sender check →
   policy → review path.

Disconnecting revokes the token where the provider supports it (Google) and always deletes
the stored credentials. If a grant is revoked in the provider console, the connection is
marked `error` and mail processing fails safe until it is reconnected.

### Mail ingestion hook

Configure your mail provider's webhook to POST the raw RFC822 message to:

```text
POST https://<deployment>/api/internal/ingest?filename=message.eml&process_now=true
x-ingest-secret: <STEWARD_INGEST_SECRET>
Content-Type: message/rfc822
```

or send JSON `{ "content": "<raw RFC822>", "filename": "message.eml", "process_now": true }`
to the same URL. Duplicate `Message-ID`s return `200 {duplicate: true}` without
re-processing. `process_now=true` runs synchronously; otherwise a queue job is created.

### Cron

`vercel.json` schedules `GET /api/internal/cron`. Vercel sends
`Authorization: Bearer $CRON_SECRET`; without `CRON_SECRET` configured the endpoint
returns `503`. Each tick:
- drains due local jobs (local mode) or republishes pending unpublished jobs (Vercel mode),
- fails stale `running` runs created by lost workers,
- returns queue statistics. The dashboard **Agent Monitor** also has a **Tick queue**
  button for operators.

### Storage notes

- **PostgreSQL** stores everything needed to operate: users, settings overrides, audit
  chain, inbound/outbound mail, calendar, reviews, runs/traces and queue jobs.
- **Vercel Blob** is a best-effort secondary archive of raw RFC822 bytes (inbox, review
  hold and outbox replies; URLs stored as `blob_url`). A Blob outage never blocks email
  processing.
- **No Redis / external queue broker** is required: `queue_jobs` in PostgreSQL is the
  source of truth and Vercel Queues/Workflows only deliver job IDs.
- **Schema migrations:** new installations get their tables from `create_all` at startup.
  On every boot Steward also repairs *additive* drift (missing columns and indexes) on
  existing tables without touching data; destructive or type-changing migrations still
  require Alembic (`backend/migrations`):

  ```bash
  cd backend
  export DATABASE_URL=postgresql://...      # PowerShell: $env:DATABASE_URL="..."
  alembic upgrade head                     # apply all migrations
  alembic revision --autogenerate -m "msg"  # after changing db/models.py
  ```

  A database created by an earlier `create_all` already has every table: mark it as the
  baseline once with `alembic stamp head` before running future migrations. No migration
  drops data automatically.

### Troubleshooting

| Symptom | Check |
| --- | --- |
| Root URL 404s or shows API JSON | `vercel.json` top-level rewrites: `/api/(.*)` → backend first, `/(.*)` → frontend; frontend service rewrite to `/index.html` |
| Login returns 403 `csrf_required` | The browser/API client must send `X-Steward-CSRF: 1` on mutating requests (the frontend does this automatically) |
| `401` right after sign-in behind a proxy | Cookie `Secure` requires HTTPS; origin must match host or `X-Forwarded-Host` |
| Settings are read-only | Only `admin` can change settings or manage users |
| Jobs stay `pending` on Vercel | Check `QUEUE_MODE=vercel`, Vercel Queues/Workflows enabled, `STEWARD_QUEUE_TOPIC=steward-jobs`, subscriber deployment, and cron/tick publishing |
| `503 not_configured` from internal endpoints | Set `CRON_SECRET` and/or `STEWARD_INGEST_SECRET` |
| `/api/health` shows `ok: false` / `/api/health/ready` returns `503` | Check `database_connected` and `schema.current`. If the DB is unreachable, verify `DATABASE_URL`, TLS/`sslmode`, and that it accepts connections from Vercel. If the schema is stale, redeploy (startup repairs missing columns additively) or run `alembic upgrade head` |
| Dashboard view shows `Internal server error` after a model change | The database predates a column (`create_all` never alters existing tables). Startup now adds missing columns/indexes automatically; check the backend log for `schema drift` lines. For destructive changes run Alembic |
| No admin account in production | Set `STEWARD_ADMIN_EMAIL` + `STEWARD_ADMIN_PASSWORD` and redeploy (only used while the users table is empty) |
