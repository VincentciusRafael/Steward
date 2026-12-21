# Steward Production Readiness Audit

**Date:** 2026-12-21
**Scope:** `E:\Project\steward` (backend `backend/src/steward`, frontend `frontend/`, tests, docs, deployment)
**Method:** Read the codebase, docs and config; ran the backend test suite; ran the frontend production build; inspected the database models, API surface, auth, agent pipeline, queue and deployment setup.

**Verified baseline**
- Backend: `python -m unittest discover -s tests` → **150 tests, OK** (~96 s).
- Frontend: `npm run build` (`tsc --noEmit && vite build`) → **succeeds** (≈352 kB JS / 75 kB CSS).
- No Docker, CI/CD, or migration tooling present in the repository.

> Note: the shell reported exit code 1 for the test run only because PowerShell treats the
> test suite's stderr output as an error stream. The suite itself finished with `OK`.

---

## 1. Current architecture

**Shape:** a file-based agent core, wrapped by a database-backed control dashboard, deployed as a
Vercel Services project (or run locally with uvicorn).

```
React SPA (frontend/) ── /api (cookie session) ── FastAPI (backend/src/steward/api)
                                                     │
                        ┌────────────────────────────┼────────────────────────────┐
                        │                            │                            │
                 Runtime (runtime.py)         agent_service.py                 jobs.py
                 DB + config + adapters      ingest / process / review      queue: enqueue, claim,
                        │                            │                     retry, defer, dead-letter
                        │                            │                            │
                 db/ (SQLAlchemy models)         runner.py (agent core)      worker.py / workflows.py
                 PostgreSQL | SQLite            sanitize → sender → LLM →        (Vercel)
                                                validate → policy → tools
                                                        │
                                              audit (hash chain) + trace
```

**Layers**
- **Agent core (LLM = understanding only):** `sanitizer`, `mailparse`, `sender_check`, `llm`,
  `validator`, `policy`, `tools`, `security`, `killswitch`, `audit`, `ics`, `templates`, `runner`.
- **Database adapters** implementing the same contracts the file core used: `db/audit_db`,
  `db/killswitch_db`, `db/state_db`, `db/toolbox_db`, `db/queue`, plus `run_recorder`.
- **Service layer:** `agent_service`, `jobs`, `runtime`, `settings_service`, `auth`, `blob`.
- **API layer:** `api/app.py` (middleware, errors, SPA hosting) + route modules for auth,
  dashboard, runs, inbox, reviews, calendar, settings, jobs, internal, ingest.
- **Frontend:** React 18 + Vite 6 + TypeScript, no UI framework, `pages/`, `components/`,
  `context/` (Auth, Toast), `lib/` (api, hooks, types, format, theme, events).
- **Deployment:** root `vercel.json` (frontend + backend services, rewrites, cron);
  `backend/main.py`, `backend/worker.py`, `backend/workflows.py` entrypoints.

---

## 2. Existing features (working, verified or documented in code)

**Agent pipeline**
- Email parse + sanitization (hidden text, comments, zero-width, low-contrast) with flags.
- Sender verification: unknown sender, Reply-To mismatch, impersonation, lookalike domain,
  unverified authority, credential requests, urgency pressure.
- LLM extraction with a strict JSON schema, validated by `validator.validate_proposal`
  (`intent` allowlist, duration range, IANA timezone, candidate shape, max 8 candidates).
- Retry (2 attempts) and timeout handling (`_interruptible`, `LLM_TIMEOUT_SEC`).
- Deterministic validation of real dates/slots, timezone resolution, past-time rejection.
- Default-deny policy engine per tool call (argument allowlist, recipient pinning, header
  injection guard, secret/canary scanning, rate caps, tentative-only bookings).
- Safe-fail holding, kill switch checked before every tool call and during the LLM wait.
- Outcomes: `booked`, `replied_no_slot`, `filed`, `held`, `halted`, `failed`, `duplicate`.

**Control plane**
- Auth: PBKDF2-HMAC-SHA256 (260k iterations), HMAC-signed HttpOnly session cookies with
  password-version revocation and TTL; role capabilities `viewer < operator < admin`.
- CSRF: `X-Steward-CSRF` header + Origin / `Sec-Fetch-Site` checks on mutating API calls.
- Security headers + CSP; secrets never sent to the browser (booleans only).
- Human review queue: approve (re-runs with approval, never lifts block flags), reject, note;
  reviewer/decision/timestamp/resolution stored.
- Kill switch + agent state (`running`/`paused`/`killed`) shared between CLI and dashboard.
- Hash-chained audit log with redaction, integrity verification endpoint, DB and JSONL.
- Durable queue: idempotency keys, claim/lease, exponential backoff, dead-letter, manual retry,
  deferral while paused/killed, local and Vercel (Queues/Workflows) dispatch, cron tick.
- Runs and trace events persisted per run (status, steps, tokens, cost, errors, trace hash).
- Calendar CRUD with RRULE/EXDATE/RDATE, timezone-aware storage, conflict-aware booking.
- Settings: DB overrides layered over env defaults with validation; admin user management.
- Inbox ingest API + internal hook, dedupe by Message-ID, optional Blob archive, reprocess.

**Frontend**
- All requested pages exist: Overview (Dashboard), Agent Monitor, Runs + Run Detail, Inbox +
  Inbox Detail, Review Queue, Calendar, Audit Logs, Settings, Login.
- Toast notification system, dark/light theme persistence, responsive CSS, loading/empty/error
  states, deep links, abortable requests.

**Tests / docs**
- 150 backend tests (agent safety/policy/runner, DB audit chain, auth/CSRF/RBAC, every API
  area, queue semantics, kill switch, review rules, settings/users, SPA hosting, demo seed).
- Trap Pack harness and results; `README`, `docs/ARCHITECTURE.md`, `docs/API.md`,
  `docs/DEPLOYMENT.md`, `SAFETY.md`, `AGENT.md`.

---

## 3. Missing features (relative to the completion brief)

| Area | Gap | Severity |
| --- | --- | --- |
| **B. Email integration** | No Gmail API / Microsoft Graph: no OAuth, token refresh, permission handling, mailbox fetch, or real send. Mail arrives only via ingest API/hook or local Maildir; "sending" writes to the outbox. | **Blocker** |
| **C. Calendar integration** | No Google/Microsoft Calendar provider. Calendar is Steward's own DB table (or legacy `.ics`). RRULE/timezone are handled internally, but there is no external sync, availability read, or create/update/delete against a real calendar. | **Blocker** |
| **A. AI pipeline** | Fallback model support is absent (`llm.py` supports only `mock`/`anthropic`, one model). Live LLM path is untested end to end. | High |
| **H. Database** | No migrations (schema is `Base.metadata.create_all` at startup); no `ForeignKey` constraints anywhere (relationships are logical only); no `Alembic` workflow. | **Blocker** |
| **E. Human review** | Only approve / reject / note. No **modify** (edit proposed reply/slot before execution) and no **escalate** action. | Medium |
| **F. Security** | Login throttling is per-instance process memory (no persistent lockout); no global API rate limit; no password complexity policy beyond 8 chars; `SESSION_SECRET` optional (auto-generated into DB). | High |
| **F. Security** | No SPF/DKIM/`Authentication-Results` verification, so a spoofed `From` matching a known contact passes. (Documented in README limits.) | High |
| **J. Testing** | No frontend unit/component tests and no E2E tests; `package.json` has no test runner. Backend has no `pytest`/coverage gate (uses `unittest`). | High |
| **K. DevOps** | No `Dockerfile`/`docker-compose`; no CI/CD pipeline; no migration workflow; no error-tracking/metrics integration (only logs + `/api/health`). | **Blocker** |
| **Docs** | `SECURITY.md` and `DEVELOPMENT.md` do not exist; `README` covers a lot but not a full security model document. | Medium |

---

## 4. Bugs / defects observed

No failing tests or build errors were found. Issues observed during the audit:

1. **Referential integrity is not enforced.** `db/models.py` defines no foreign keys
   (e.g. `ReviewItem.run_id` → `agent_runs`, `OutboxMessage.run_id`, `AgentRun.message_id` →
   `inbound_messages`). Orphan rows are possible; correctness relies entirely on application code.
2. **No schema migration path.** Changing a column on an existing PostgreSQL database requires
   manual DDL; `create_all` will not alter existing tables (acknowledged in README).
3. **Legacy/duplicate module surface.** Both `backend/workflows.py` / `backend/worker.py`
   (entrypoints) and `backend/src/steward/workflows.py` / `worker.py` exist, plus the legacy
   `dashboard.py` file dashboard alongside the SPA. This is intentional compatibility but is a
   maintenance hazard.
4. **OpenAPI docs are served in production** at `/api/docs` and `/api/openapi.json`
   (information exposure; minor).
5. **Initial admin bootstrap depends on env / demo seed.** In development a demo admin with a
   known password is created (`admin@steward.local` / `steward-demo`); production defaults to no
   demo seed but requires `STEWARD_ADMIN_EMAIL`/`STEWARD_ADMIN_PASSWORD` to be set.

---

## 5. Technical debt

- Two parallel persistence worlds: file-based core (`AuditLog`, `State`, `Toolbox`) and DB
  adapters. Well factored, but doubles the surface for every change.
- Mock LLM is regex heuristics (`mock-rules-v1`); behaviour differs from a real model.
- No Python static typing/CI gate (`mypy`/`ruff` not configured) despite type hints.
- Frontend has no test harness and no lint config.
- `create_all` schema management; no versioned migrations.
- No background worker observability (queue depth exists, but no metrics/alerting).
- Raw RFC822 is stored base64 in the DB with no retention/expiry policy.
- Login/signup throttles are module-level in-memory dictionaries (reset per process).

---

## 6. Security risks

**Already mitigated (strengths):**
- Prompt injection is structurally contained: the LLM has no tools, only emits JSON, and
  `validator` + `policy` gate every action; hidden text is stripped and flagged before the LLM.
- Default-deny policy, recipient pinning, header-injection guard, outbound secret/canary scan.
- Human approval can never override block-level sender flags.
- Signed HttpOnly cookies, CSRF header + origin checks, CSP and security headers, PBKDF2.
- Audit redaction of secrets; hash-chain integrity verification.
- Secrets stay server-side; settings API returns booleans only.

**Risks to close:**
1. **No email authentication (SPF/DKIM/DMARC).** Highest-impact mail-spoofing gap.
2. **Weak brute-force protection.** In-memory throttle, no persistent lockout, no MFA.
3. **No default rate limiting** on public API/ingest beyond the shared secret.
4. **Session secret** may be auto-generated and stored in the DB; compromise of the DB
   compromises session signing.
5. **Demo admin** with a known password can leak into a non-production deployment.
6. **No secret rotation or key management** guidance beyond env vars.
7. **No dependency scanning / SBOM** in the absence of CI.
8. **OpenAPI docs** exposed in production.

---

## 7. Production blockers (must be resolved before "production-ready")

1. **Real email integration** (Gmail or Microsoft Graph) with OAuth + token refresh + fetch +
   approved send. The platform currently cannot read or send real mail.
2. **Real calendar integration** (Google or Microsoft) with availability read and event CRUD.
3. **Database migrations** (Alembic) and referential-integrity review before any production schema.
4. **Docker + CI/CD** (build, test, migration, deploy) and a migration workflow.
5. **Frontend tests + E2E** for the critical scenarios (meeting request → approve → calendar;
   injection → blocked; unauthorized → denied).
6. **Verified live LLM path** with timeout, retry and **fallback model** support.
7. **Persistent login throttling/lockout** and (recommended) MFA; SPF/DKIM handling.
8. **Monitoring**: error tracking, structured logs, metrics/alerting.

---

## 8. Recommended implementation plan (after approval)

**Phase 1 — Foundation & safety (highest value, low risk)**
- Alembic migrations + FK/integrity review; keep `create_all` for SQLite dev.
- Dockerfile + docker-compose (backend + frontend + Postgres); `.dockerignore`.
- GitHub Actions CI: backend tests, frontend typecheck/build, (new) frontend tests.
- Persistent rate limiting / lockout for auth; SPF/DKIM parsing of `Authentication-Results`.
- `SECURITY.md`, `DEVELOPMENT.md`.

**Phase 2 — Integration layer (provider-agnostic ports + adapters)**
- Define `MailSource` / `MailSender` and `CalendarProvider` ports; implement sandbox adapters
  (current behaviour) plus Gmail/Google Calendar **or** Microsoft Graph adapters behind config.
- OAuth flow, encrypted token storage with refresh, permission scoping.
- Route agent tools through the ports so the existing policy/approval guarantees are unchanged.

**Phase 3 — Agent engine & review maturity**
- LLM fallback chain + structured-output validation hardening; live-path tests with a stub server.
- Review **modify** and **escalate** actions (with audit).
- Background run observability (metrics, structured logs, error tracking hooks).

**Phase 4 — Frontend & E2E**
- Vitest + React Testing Library component tests; Playwright E2E for the three critical scenarios.
- Polish for mobile/tablet, notification centre, provider connection UI.

**Phase 5 — Hardening & documentation**
- Threat-model pass, dependency scanning, secret rotation notes, retention policy.
- Final docs: README update, ARCHITECTURE, SECURITY, DEVELOPMENT, API.

> This plan is additive: it preserves the existing architecture (LLM = understanding, code =
> decision, system = execution, human = approval) and the working dashboard/CLI instead of
> rewriting them.

---

## 9. What I recommend asking before implementation

1. **Provider choice:** Gmail + Google Calendar, or Microsoft Graph (Outlook + Calendar)? This
   determines the OAuth and adapter work. (The brief allows either.)
2. **Priority order:** foundation/DevOps first (fast, low risk) vs. real integrations first
   (highest mission value, needs credentials to fully verify).
3. **Credentials availability:** real OAuth client credentials are needed to verify live
   integration; otherwise adapters can be implemented and tested against a stub.

---

## 10. Implementation status after the completion pass

Everything below was implemented in this repository after the audit above; the audit is kept
as the original snapshot.

| Gap | Status |
| --- | --- |
| Database migrations | **Done.** Alembic baseline `e165c74b14d6`, OAuth credentials `7c2a9d4f1b6e`, review-action FK `b1f4c8e2a9d7`. Upgrade → downgrade → upgrade verified on SQLite |
| Referential integrity | **Partial by design.** `review_actions.review_id` is a real FK (`ON DELETE CASCADE`). Other run/message links stay application-enforced because rows are written during a run before the run row exists (an immediate FK would reject valid writes), and the legacy CLI shares the same tables without a run record. Indexes cover the hot query paths |
| Gmail + Microsoft Graph mail | **Implemented** (OAuth, encrypted token storage, refresh, fetch raw MIME, send) and tested with a fake HTTP transport. **Live verification pending** (no real credentials here) |
| Google + Microsoft calendar | **Implemented** (availability, list, create, update, delete) and tested with a fake transport. **Live verification pending** |
| OAuth security | Signed expiring `state`, encrypted tokens (AES-GCM), server-only client secrets, operator RBAC, audit events, encrypted-at-rest status API that never returns tokens |
| AI fallback chain | **Done** (`LLM_FALLBACK` provider chain); live LLM path still not verified end to end |
| Human review modify/escalate + history | **Done** (`review_actions`, draft edits, escalation, comments) |
| Persistent throttling, SPF/DKIM/DMARC flags | **Done** (database throttle buckets, `mailauth.py`) |
| Frontend tests + E2E | **Done** (Vitest component/unit tests, Playwright specs) |
| Docker, Compose, CI | **Done** (`Dockerfile`, `docker-compose.yml`, GitHub Actions workflow) |
| OpenAPI docs in production | **Done.** `/api/docs` and `/api/openapi.json` are only mounted when `STEWARD_ENV != production` (section 4, item 4) |
| Per-IP login throttling | **Done.** A second persistent bucket limits password spraying across accounts from one address |
| Monitoring/metrics | **Still limited** to structured logs, `/api/health`, queue stats and the audit chain. No external error tracker or metrics backend |
| Live email/calendar/LLM verification | **Blocked** on real credentials/test accounts; never claimed as verified |

Current automated baseline: backend `python -m unittest discover -s tests` → 197 tests OK;
frontend `npm run build` → TypeScript + Vite build OK; `npm test` → 26 Vitest tests OK.
