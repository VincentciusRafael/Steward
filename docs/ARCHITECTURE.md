# Steward Architecture

Steward is an AI agent that handles meeting-request email on its own and refuses to be
steered by the email. Version 0.2 keeps the original file-based agent and adds a
database-backed **AI Agent Control Dashboard** on top of it.

```
                        ┌──────────────────────────────────────────────┐
                        │  Browser — React + Vite + TypeScript          │
                        │  Overview · Agent Monitor · Runs · Inbox      │
                        │  Human Review · Calendar · Audit · Settings   │
                        └──────────────────────┬───────────────────────┘
                                               │ /api/* (same origin, cookie session)
┌──────────────────────────────────────────────▼───────────────────────┐
│  Vercel Services project (vercel.json)                               │
│                                                                      │
│  frontend/  (Vite static SPA, SPA fallback to index.html)           │
│  backend/   (FastAPI, entrypoint main:app)                           │
│     api/        routes, auth, RBAC, CSRF, error shapes, SPA hosting  │
│     auth.py     PBKDF2 passwords, signed HttpOnly session cookie     │
│     agent_service.py  ingest, process, review, agent controls        │
│     jobs.py     enqueue, dispatch, tick, defer, retry                │
│     worker.py   Vercel Queues subscriber (topic steward-jobs)        │
│     workflows.py  Vercel Workflows durable execution                 │
│     db/         SQLAlchemy models + adapters for the agent core      │
│     settings_service.py  DB overrides over env defaults              │
│     blob.py     optional Vercel Blob archive of raw RFC822 mail      │
└───────────┬──────────────────────┬───────────────────────┬───────────┘
            │                      │                       │
   PostgreSQL (or SQLite     Vercel Queues /         Vercel Blob
   locally / in tests)       Workflows              (optional copies)
```

## Packages and layout

| Path | Purpose |
| --- | --- |
| `backend/src/steward/` | Python package: original agent core plus dashboard backend |
| `backend/main.py` | ASGI entrypoint `app = create_app()` for Vercel (`main:app`) and uvicorn |
| `backend/worker.py` | Import-time registration of the `steward-jobs` queue subscriber |
| `backend/workflows.py` | Import-time registration of the `workflows:wf` registry |
| `backend/pyproject.toml` | Package metadata, dependencies, `[tool.vercel]` registrations |
| `backend/requirements.txt` | Dependency list for Vercel's Python builder |
| `frontend/` | React 18 + Vite 6 + TypeScript 5 SPA, no UI framework |
| `tests/` | Original agent tests + dashboard/API/queue/auth/DB tests |
| `docs/` | Architecture, API reference, deployment guide, logos |

The original agent core (`sanitizer.py`, `sender_check.py`, `validator.py`, `policy.py`,
`security.py`, `killswitch.py`, `runner.py`, `ics.py`, `mailparse.py`, `llm.py`,
`templates.py`, `audit.py`, `tools.py`) is preserved. The new database adapters implement
the same protocols the runner already used for files:

| Core contract | Database implementation |
| --- | --- |
| `AuditLog` | `db.audit_db.DatabaseAuditLog` — same canonical `_hash` / `GENESIS` chain, redaction before hashing |
| `KillSwitch` | `db.killswitch_db.DatabaseKillSwitch` (file kill switch still used by the CLI) |
| `StateStore` | `db.state_db.DatabaseState` — dedupe/claim/outcome per Message-ID |
| `Toolbox` | `db.toolbox_db.DatabaseToolbox` — calendar events, replies (outbox), notes, held reviews |
| run recorder | `run_recorder.DatabaseRunRecorder` — runs and trace events in DB |

The legacy CLI (`steward`, `steward.cli`) and legacy dashboard (`steward.dashboard`) still
operate on the local sandbox directory and file-based `audit/audit.jsonl`.

## Databases and models

`db/engine.py` wraps SQLAlchemy 2.x sync engines. URLs are normalized so `postgres://` and
`postgresql://` become `postgresql+psycopg://` (psycopg v3). SQLite is used for local
development and tests; PostgreSQL is the production primary. Schema creation happens at
`Database` construction via `Base.metadata.create_all`.

| Table | Contents |
| --- | --- |
| `users` | Dashboard accounts: email, display name, PBKDF2-HMAC-SHA256 hash, role, active, last login |
| `agent_settings` | Operational setting overrides, agent state (`running`/`paused`/`killed`), generated session secret |
| `audit_events`, `audit_state` | Hash-chained audit log (`seq`, `ts`, `run_id`, `type`, `data`, `prev`, `hash`) and chain head |
| `kill_switch` | Single-row kill switch state, reason, actor, timestamp |
| `inbound_messages` | Sanitized inbound email metadata, visible text, hidden elements, raw RFC822 (base64), status/outcome/run link |
| `agent_runs`, `trace_events` | Run summaries and per-run trace timeline |
| `calendar_events` | Calendar events with optional RRULE, exdates, rdates, source |
| `outbox_messages` | Replies written by the agent or approved reviews |
| `notes` | Follow-ups and digests |
| `review_items` | Human review queue: reason, flags, held raw email, decision, resolution run |
| `contacts` | Address book used by `sender_check` |
| `queue_jobs` | Durable job queue: type, payload, idempotency key, attempts, lease, backoff, result, publish state |
| `oauth_credentials` | Encrypted OAuth access/refresh tokens per provider + mailbox, expiry, scopes, status |

## Integration ports (mail and calendar)

The agent never talks to a mail or calendar vendor directly. `backend/src/steward/integrations/`
defines provider-agnostic ports (`MailSource`, `MailSender`, `CalendarProvider`) and value
objects (`InboundMail`, `OutboundMail`, `CalendarEventData`, `BusyBlock`).

| Adapter | Mail | Calendar | Notes |
| --- | --- | --- | --- |
| `sandbox` | Maildir/outbox | Steward DB (RRULE expanded) | Default; no credentials |
| `gmail` | Gmail API | — | OAuth 2.0, raw RFC822 fetch, `messages.send` |
| `google` | — | Google Calendar API | events CRUD + `freeBusy` |
| `microsoft` | Microsoft Graph mail | Microsoft Graph calendar | `sendMail`, MIME `$value`, `calendarView`, events CRUD |

`MAIL_PROVIDER` and `CALENDAR_PROVIDER` select adapters (aliases: `google`/`gmail`,
`outlook`/`graph`/`microsoft`). An unknown provider fails explicitly rather than silently
falling back to the sandbox.

OAuth tokens live in `oauth_credentials` (one row per provider + mailbox), encrypted with
AES-256-GCM (`integrations/crypto.py`). The key is `STEWARD_TOKEN_ENCRYPTION_KEY`, falling back
to the resolved session secret. Access tokens are refreshed on demand and the refreshed value
is persisted; a revoked grant marks the row `error` and the next call fails with a clear
"reconnect" message. The OAuth callback uses a signed, expiring `state` (HMAC with the session
secret) in addition to the browser session cookie.

Mail pulled from a provider (`POST /api/integrations/mail/sync`, or the cron endpoint) is fed
through the normal ingest path: sanitization, sender verification, dedupe by `Message-ID`, then
the durable queue. Replies are sent through the provider only inside the policy-gated
`reply_write` tool, after human approval when the run was held. Calendar availability and
bookings use the configured provider so the agent sees the real calendar. Policy and human
approval gate every side effect, whichever adapter is configured.

## Migrations

New installations get their schema from `Base.metadata.create_all` at startup. Existing
databases are versioned with Alembic (`backend/migrations`; baseline `e165c74b14d6`, OAuth
credentials `7c2a9d4f1b6e`). `python -m alembic upgrade head` applies migrations and
`python -m alembic check` verifies the models and migrations agree. Upgrade, downgrade and
re-upgrade are exercised against SQLite before release; PostgreSQL is the production target.
Run it from `backend/` with `DATABASE_URL` set.

## Request and agent flow

1. An operator or an internal hook ingests an RFC822 email (`POST /api/inbox/ingest` or
   `POST /api/internal/ingest`). The message is parsed and sanitized, deduplicated by
   `Message-ID`, stored in `inbound_messages`, optionally archived in Vercel Blob, and a
   `process_email` job is enqueued. `process_now=true` processes synchronously.
2. Queue execution (`jobs.run_job_by_id`) claims the row (lease + attempt counter) and
   checks the kill switch and agent state. A paused or killed agent defers the job without
   consuming an attempt.
3. `agent_service.process_inbound` builds a `Runner` with the effective config (database
   overrides over environment defaults) and database adapters. The runner sanitizes,
   checks the sender, asks the LLM for a strict proposal, validates it, and uses the
   policy-gated tools to book tentative events, write replies to outbox, or hold the
   message in the review queue.
4. If the message is held, the origin is re-run only when a human approves or rejects it
   in Human Review. Approval passes `{"review_id", "by", "draft"}` into the runner: it lifts
   the first-contact gate only, never block-level sender flags (impersonation, credential
   requests, malformed sender, Reply-To mismatch, lookalike domain, unverified authority).
   A blocked sender stays held after approval. Approval is refused with `409` while the
   agent is paused or killed. An operator can first store a **modify** draft (reply body
   and/or slot); on approval the slot is still checked against the calendar, the clock and
   the policy engine, and the reply still goes only to the verified sender.
5. Rejection marks the review and the held inbound message as rejected without re-running.
   **Comment** records a note without changing the decision; **Escalate** moves the item out
   of the pending queue (`escalated`) while the message stays held. Every decision
   (approve/reject/modify/comment/escalate) is written to `review_actions`, the audit chain
   and the UI history.

The LLM adapter can be a fallback chain (`LLM_FALLBACK`): each model is tried in order only
when the previous one raises an `LLMError`; the returned proposal is still schema-validated
and policy-checked exactly the same way.

## Authentication and authorization

- Passwords are hashed with PBKDF2-HMAC-SHA256 (260,000 iterations, 16-byte salt).
- Sessions are stateless HMAC-SHA256 signed tokens in an `HttpOnly`, `SameSite=Lax`
  cookie (`steward_session`; `Secure` in production). The token embeds a password-hash
  fingerprint (`pv`), so changing a password revokes all existing sessions immediately.
  Disabled or deleted users are rejected on the next request.
- The signing secret comes from `SESSION_SECRET`, or is generated once and stored in
  `agent_settings`. It is included in the audit redaction set.
- Roles are ranked `viewer < operator < admin` and mapped to a capability matrix returned
  by login/me endpoints:

  | Capability | Viewer | Operator | Admin |
  | --- | --- | --- | --- |
  | `read` (dashboard, runs, audit, inbox, reviews, calendar, settings view, jobs view) | yes | yes | yes |
  | `control` (agent start/stop/resume/kill, kill-switch, queue tick) | — | yes | yes |
  | `review` (approve/reject/modify/comment/escalate held mail) | — | yes | yes |
  | `inbox` (ingest, reprocess) | — | yes | yes |
  | `calendar` (create/update/delete) | — | yes | yes |
  | `settings` (update operational settings) | — | — | yes |
  | `users` (list/create/update/delete users) | — | — | yes |

- CSRF protection: every mutating `/api/*` request except `/api/internal/*` requires the
  `X-Steward-CSRF: 1` header. Requests with `Origin` must match `Host` or
  `X-Forwarded-Host`; `Sec-Fetch-Site: cross-site` is rejected. Responses carry
  `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`,
  `Cache-Control: no-store` on API responses, and a strict CSP on HTML.
- The browser never receives API keys, database URLs, session secrets or internal secrets.
  The Settings API reports only booleans such as `llm_configured`, `cron_configured`, and
  `ingest_configured`. `Runtime.secret_values` feeds the audit redactor so secret values
  cannot be persisted in audit data.
- Internal endpoints authenticate with `CRON_SECRET` and `STEWARD_INGEST_SECRET`
  (constant-time comparison). Missing server configuration returns `503`; a wrong or
  missing header returns `401`.

## Background jobs

`queue_jobs` is the source of truth in every mode.

- **Enqueue**: unique `idempotency_key` per logical job (e.g. `process-email:{inbound_id}`
  for the initial processing, or `...:approval:{review_id}` for approvals) makes repeated
  requests return the existing job. Superseded dead/duplicate-run jobs can be forced with
  `retry:{random}`.
- **Claim**: `claim(job_id)` (Vercel delivery) or `claim_next()` (local drain) atomically
  marks a due pending job `running`, increments attempts, and records a lease start.
  SQLite uses the process write lock; PostgreSQL adds `FOR UPDATE SKIP LOCKED`. Stale
  `running` leases past the visibility timeout are recovered (back to pending or dead).
- **Retry/dead-letter**: transient failures (`JobRetryable`, processing outcome
  `failed`/`halted`) return the job to pending with exponential backoff
  (`30s * 2^(attempts-1)`, capped at 1h) until `max_attempts` then `dead`. Permanent
  failures (missing inbound, unknown job type) go straight to dead. Dead jobs can be
  reset with `POST /api/jobs/{id}/retry` or re-enqueued with a fresh key.
- **Deferral**: when the kill switch is active or agent state is `paused`/`killed`, a
  claimed job is put back to pending with `run_after = now + 15s` and its attempt count
  restored. No work is burned while stopped. Resume clears the kill switch, sets state to
  running, moves deferred jobs forward (`make_due_now`) and kicks the queue.
- **Modes**:
  - `QUEUE_MODE=local` + `STEWARD_INLINE_JOBS=true`: `enqueue_job` drains inline; a
    separate `python -m steward.worker` loop or `POST /api/jobs/tick` can drain the rest.
  - `QUEUE_MODE=vercel`: enqueue inserts the row and dispatches `{job_id}` to Vercel
    Queues (`vercel.queue.send` to `STEWARD_QUEUE_TOPIC`) or, when
    `WORKFLOWS_ENABLED=true`, starts the durable workflow (`workflows:wf`). Publishing
    failure is non-fatal: the row stays pending with `published_at = null` and the next
    tick/cron publishes it. The `worker.py` subscriber claims by job id and raises
    `RetryAfter` when the job is deferred or not yet due.

## Settings

`settings_service.py` layers database overrides (`agent_settings` rows whose keys are in
`SETTING_KEYS`) over environment defaults. Validation enforces types and ranges (for
example `max_steps` 1–50, `llm_provider` `mock|anthropic`, valid email/IANA timezone).
Only operational settings can be overridden; secrets, database URL, queue/blob flags and
session settings stay environment-only. `GET /api/settings` returns effective values,
stored overrides, environment defaults, and a safe `environment` summary.

## Frontend

- `src/lib/api.ts` calls relative `/api/...` with `credentials: 'include'` and adds
  `X-Steward-CSRF: 1` to mutating requests. A `401` dispatches `steward:unauthorized`,
  which clears the auth context and routes to `/login`.
- `src/context/AuthContext.tsx` loads `/api/auth/me`, exposes `login`, `logout`, `can`
  and the capability matrix. `ProtectedRoute` redirects unauthenticated users to `/login`
  preserving the intended location.
- Data loading uses `useAsync` with abortable requests; live views refresh with
  visibility-aware intervals and manual refresh buttons. All pages implement loading,
  empty, and error states, and deep links (`?id=` on Reviews, `?run=&type=&q=&offset=` on
  Audit) are reflected in the URL.
- Dark/light theme is persisted under `steward-theme` and applied before render; charts
  and badges are pure CSS. No secrets or environment values beyond safe booleans are
  rendered.
- Vite's dev server proxies `/api` to `http://127.0.0.1:8000` with `changeOrigin: false`
  so cookie and Origin/CSRF checks pass unchanged. In production, the backend also serves
  `frontend/dist` with SPA fallback when built locally or via `STEWARD_FRONTEND_DIST`.
