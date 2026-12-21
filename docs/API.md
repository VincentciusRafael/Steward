# Steward REST API

Base URL: same origin under `/api`. Outside production (`STEWARD_ENV != production`)
interactive OpenAPI docs are available at `/api/docs` and the schema at
`/api/openapi.json`; both are disabled in production. The internal endpoints are
documented there too, though they require shared secrets.

All responses are JSON unless serving the SPA or static assets. API responses include
`Cache-Control: no-store` and standard security headers.

## Errors

Errors use one shape:

```json
{ "error": { "code": "validation_error", "message": "Invalid request.", "details": [] } }
```

`details` is present for validation errors and lists `loc`, `msg`, `type` without echoing
raw input. Common status codes: `401` unauthenticated, `403` forbidden/CSRF, `404` not
found, `409` conflict (agent state, review state, user rules), `422` validation,
`429` login throttling, `503` internal endpoint secret not configured.

## Authentication and CSRF

- `POST /api/auth/login` sets the `steward_session` cookie (`HttpOnly`, `SameSite=Lax`,
  `Secure` in production). Authentication is cookie-based; no tokens are exposed to JS.
- Every mutating request (`POST`, `PUT`, `PATCH`, `DELETE`) to `/api/*` **except**
  `/api/internal/*` must include `X-Steward-CSRF: 1`. If an `Origin` header is present it
  must match `Host` or `X-Forwarded-Host`; `Sec-Fetch-Site: cross-site` is rejected.
- Internal endpoints use their own shared secrets instead of cookies/CSRF:
  - `CRON_SECRET` via `Authorization: Bearer <secret>` or `x-cron-secret`
    (`/api/internal/cron`, `/api/internal/queue`).
  - `STEWARD_INGEST_SECRET` via `x-ingest-secret` / `x-steward-secret` or
    `Authorization: Bearer <secret>` (`/api/internal/ingest`). `/api/internal/queue`
    also accepts `CRON_SECRET`.
  - Missing configuration → `503 not_configured`; wrong/missing secret → `401 unauthorized`.

## Roles

Roles are ordered `viewer < operator < admin`. Login and `/api/auth/me` return
`capabilities`. Endpoints below state the minimum role.

- `viewer`: all GET endpoints.
- `operator`: agent controls, kill switch, reviews approve/reject/modify/comment/escalate, inbox ingest/process,
  calendar create/update/delete, jobs tick/retry.
- `admin`: in addition to everything an operator can do, settings updates and users CRUD.

## Public / session

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/health` | public | Liveness + readiness summary: `{ok, status: ok|degraded, app, backend, version, database, database_connected, schema: {current, missing_tables, missing_columns}, environment, time}`. Always `200` while the app answers; `ok` is false when the DB is unreachable or the schema is out of date |
| GET | `/api/health/ready` | public | Readiness probe: `200 {ok: true, status: ready}` only when the database is reachable and the schema matches the ORM; `503` otherwise |
| GET | `/api/auth/config` | public | App name, version, environment, and demo credentials only when the demo admin exists outside production |
| POST | `/api/auth/login` | public | Body `{email, password}` → `{user, capabilities}` + session cookie. Throttled per email+IP (8 failures / 5 min → `429`) |
| POST | `/api/auth/logout` | optional | Clears the session cookie |
| GET | `/api/auth/me` | viewer | `{user, capabilities}`; `401` if session invalid |

## Dashboard and agent

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/dashboard/overview` | viewer | Agent + kill-switch status, stats (runs, outcomes, inbound/review/calendar/outbox/audit counts), queue stats, audit integrity, recent runs, pending reviews, upcoming events, 12 latest audit events, workspace info, features |
| GET | `/api/agent/status` | viewer | `{status: running|paused|killed, state, kill_active, kill_reason, kill_updated_at, kill_updated_by, llm, environment}` |
| POST | `/api/agent/start` | operator | Sets state `running`; `409` while kill switch is active |
| POST | `/api/agent/stop` | operator | Sets state `paused`; `409` while kill switch is active |
| POST | `/api/agent/resume` | operator | Clears kill switch, sets `running`, kicks deferred jobs |
| POST | `/api/agent/kill` | operator | Optional `{reason}`; activates kill switch and sets state `killed` |
| GET | `/api/agent/kill-switch` | viewer | Current kill switch state |
| POST | `/api/agent/kill-switch` | operator | `{active, reason?}`; `active: true` kills, `false` resumes if active |

## Runs, audit and outbox

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/runs` | viewer | Query `outcome`, `status`, `q`, `limit` (1–200), `offset` → `{items, total, limit, offset}` |
| GET | `/api/runs/{run_id}` | viewer | `{run (with trace), events, inbound (full), review (full), outbox (full with body/raw_eml), notes}` |
| GET | `/api/audit` | viewer | Query `type`, `run_id`, `q`, `limit`, `offset` → `{items: [{seq, ts, run_id, type, data, prev, hash}], total, limit, offset}` newest first |
| GET | `/api/audit/verify` | viewer | `{ok, first_bad_seq, events, verified_at}` recomputes the hash chain |
| GET | `/api/outbox` | viewer | Query `run_id`, `limit`, `offset` → outbox replies (preview) |
| GET | `/api/outbox/{message_id}` | viewer | Full outbox message including `body` and `raw_eml` |

## Inbox and ingestion

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/inbox` | viewer | Query `status`, `outcome`, `q`, `limit`, `offset`; response includes `counts` by status |
| GET | `/api/inbox/{inbound_id}` | viewer | `{message (full with visible_text/hidden/raw_email), run, review (full), outbox}` |
| POST | `/api/inbox/ingest` | operator | Body `{content, filename?, process_now?}` or `{content_base64, ...}` → `201` created / `200` duplicate; stores, dedupes by Message-ID, enqueues a `process_email` job; `process_now: true` runs immediately and returns `result` |
| POST | `/api/inbox/{inbound_id}/process` | operator | Re-enqueue queued/failed/halted messages; `409` for held (`held_requires_approval`), processing, processed or duplicate messages |

## Human review

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/reviews` | viewer | Query `status`, `q`, `limit`, `offset` → `{items, total, limit, offset, pending}` |
| GET | `/api/reviews/{review_id}` | viewer | `{review (full), inbound, run, resolution_run, actions}` |
| POST | `/api/reviews/{review_id}/approve` | operator | Optional `{note}`. `409` if the agent is paused/killed or the review is not pending. Re-runs with approval, which lifts only the first-contact gate; blocked sender flags still hold. A stored modify draft is applied (slot still checked against calendar/clock/policy). Returns `{review, resolved, result}` |
| POST | `/api/reviews/{review_id}/reject` | operator | Optional `{note}`. Marks review and held inbound message rejected without re-running |
| POST | `/api/reviews/{review_id}/modify` | operator | `{note?, reply_body?, slot_start?, slot_end?}`. Stores a validated draft to apply on approval. `422` for an invalid draft, `409` if not pending. Returns `{review}` |
| POST | `/api/reviews/{review_id}/comment` | operator | `{note}` (required). Records a comment without changing the decision. Returns `{review, actions}` |
| POST | `/api/reviews/{review_id}/escalate` | operator | Optional `{note}`. Marks the item `escalated` (leaves the pending queue); the message stays held |

## Calendar

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/calendar` | viewer | Query `start`, `end` ISO datetimes (default: now − 7 days to +30 days; max range 800 days). Returns expanded occurrences `{items, start, end, count}`; recurring events keep their id and have per-occurrence `start`/`end` |
| POST | `/api/calendar` | operator | Body `{summary, start, end, status?: TENTATIVE|CONFIRMED|CANCELLED, rrule?}` → `201` created event. RRULE is validated by expansion; spans max 366 days |
| PATCH | `/api/calendar/{event_id}` | operator | Partial update of `summary`, `start`, `end`, `status`, `rrule` (`rrule: null` clears recurrence) |
| DELETE | `/api/calendar/{event_id}` | operator | `{deleted: true, id}` |

Calendar mutations are recorded in the audit chain as `control` events
(`calendar_create`, `calendar_update`, `calendar_delete`).

## Integrations (OAuth mail and calendar)

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/integrations` | viewer | Provider status: configured OAuth clients, connected accounts (email, scopes, status, expiry), active mail/calendar adapters, callback URL. Never returns tokens. |
| POST | `/api/integrations/{provider}/connect?next=/settings` | operator | `provider` is `google` or `microsoft`. Returns `{provider, authorization_url}`. The URL carries a signed, expiring `state`. |
| GET | `/api/integrations/oauth/callback?code&state` | signed-in user | Provider redirect target. Validates the signed state, exchanges the code, identifies the mailbox, stores encrypted tokens and redirects to `next` with `integration=connected` or `integration=error`. |
| POST | `/api/integrations/{provider}/disconnect` | operator | Best-effort provider revoke, then deletes stored credentials. |
| POST | `/api/integrations/mail/sync` | operator | Pulls new mail from the configured mail provider into the inbox queue (deduped by `Message-ID`). |

Errors: `409 integration_not_configured` (missing OAuth client or token key),
`400 invalid_oauth_state`, `404 not_connected`, `502 mail_sync_failed`.
Connection and disconnection are recorded in the audit chain as `control` events.

## Settings and users

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/settings` | viewer | `{settings, overrides, defaults, environment}` — no secrets, only safe booleans (`llm_configured`, `cron_configured`, `ingest_configured`, ...) |
| PUT | `/api/settings` | admin | Body `{settings: {...changed keys...}}`; validated; returns the updated payload. Only known operational keys accepted |
| GET | `/api/users` | admin | `{items, total}` |
| POST | `/api/users` | admin | Body `{email, password (>=8), name?, role?: viewer|operator|admin}` → `201` user; duplicate email → `409` |
| PATCH | `/api/users/{user_id}` | admin | Body with any of `name`, `password`, `role`, `active`. Changing your own password returns `sessions_revoked: true` and revokes all sessions. Cannot deactivate self or demote/deactivate the last active admin |
| DELETE | `/api/users/{user_id}` | admin | Cannot delete self or the last active admin |

Operational setting keys: `owner_name`, `owner_address`, `default_timezone`, `max_steps`,
`run_timeout_sec`, `max_replies_per_hour`, `max_bookings_per_day`,
`allow_first_contact`, `poll_sec`, `llm_provider`, `llm_model`, `price_in_per_mtok`,
`price_out_per_mtok`. Changing `allow_first_contact` to `true` removes the first-contact
hold; block-level sender flags still apply.

## Jobs

| Method | Path | Role | Description |
| --- | --- | --- | --- |
| GET | `/api/jobs` | viewer | Query `status` (`pending|running|completed|dead`), `limit`, `offset`; response includes `stats` |
| POST | `/api/jobs/tick` | operator | Runs one sweep: local mode drains due jobs; Vercel mode republishes pending unpublished jobs |
| POST | `/api/jobs/{job_id}/retry` | operator | Resets a dead/failed job (or pending job) and kicks the queue; `409` if running or completed |

## Internal endpoints

These endpoints are intended for Vercel Cron, mail ingestion hooks and queue dispatch.
They do not require a session and skip CSRF; they require shared secrets.

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| GET/POST | `/api/internal/cron` | `CRON_SECRET` | Sweep tick, fail stale running runs, return `{ok, tick, queue, stale_runs_failed, time}` |
| POST | `/api/internal/ingest` | `STEWARD_INGEST_SECRET` | Ingest a raw RFC822 body (`Content-Type` not JSON) with query `filename`, `process_now`; or JSON matching the inbox ingest schema. Returns the same shape as `/api/inbox/ingest` |
| POST | `/api/internal/queue` | `CRON_SECRET` or `STEWARD_INGEST_SECRET` | Body `{job_id}`; executes that job. `202` with `retry_after` when deferred/not due, `200` with result otherwise |

## SPA and static hosting

When `frontend/dist` is available (built locally, `STEWARD_FRONTEND_DIST`, or the frontend
service in a Vercel Services deployment), the backend serves:
- `/assets/*` with long-lived immutable caching,
- SPA routes (`/`, `/runs`, `/settings`, ...) as `index.html` with `no-cache`,
- unknown files with an extension as `404 file_not_found`,
- unknown `/api/*` routes as `404 not_found` JSON.
