# Security

Steward reads untrusted email and then acts on the owner's mailbox and calendar. The email
is treated as the attacker. This document describes the security model, what is enforced in
code, and the remaining gaps. Operational details are in [SAFETY.md](SAFETY.md); architecture
is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Core principle

The LLM is an **understanding layer only**. It receives untrusted text, has **no tools**, and
must return a JSON object. Deterministic code validates that object and is the only thing that
can call tools. A human approves anything the system cannot verify.

```
email → sanitize → sender check → LLM (JSON only) → schema validation
      → policy engine (default deny) → tools → human review → audit
```

A prompt injection can at worst produce a bad JSON object, which the validator and policy
engine reject. Injection-phrase detection is telemetry, not the control.

## Authentication

| Control | Implementation |
| --- | --- |
| Password hashing | PBKDF2-HMAC-SHA256, 260,000 iterations, 16-byte random salt (`auth.py`) |
| Session | HMAC-SHA256 signed token in an `HttpOnly`, `SameSite=Lax` cookie; `Secure` in production |
| Expiry | `SESSION_TTL_SEC` embedded as `exp` and checked on every request |
| Revocation | Token carries a password-hash fingerprint (`pv`); a password change invalidates all sessions |
| Disabled/deleted users | Rejected on the next request |
| Login throttling | Per email+IP (8 failures / 5 min) and per IP across all accounts (20 failures / 5 min, to stop password spraying), persisted in the database with a lockout window (`throttle.py`), shared by all instances |
| Timing | Unknown accounts still run a PBKDF2 hash so they are not obviously faster |

The signing secret comes from `SESSION_SECRET`, or is generated once and stored in the
database. It is included in the audit redaction set.

## OAuth integrations (Gmail, Outlook, Google Calendar)

| Control | Implementation |
| --- | --- |
| Authorization | OAuth 2.0 authorization-code flow with `offline_access` refresh tokens (`integrations/oauth.py`) |
| CSRF on callback | Signed, expiring `state` (HMAC-SHA256 with the session secret) plus the `HttpOnly` session cookie; `next` is restricted to a local path |
| Token storage | AES-256-GCM at rest (`oauth_credentials`); key from `STEWARD_TOKEN_ENCRYPTION_KEY` or the session secret. Plaintext tokens are never serialized or logged |
| Token refresh | On demand, with a 90-second skew; refreshed tokens are re-encrypted and persisted |
| Revoked/expired grant | Connection marked `error`, API call fails closed with a reconnect message (never a silent sandbox fallback) |
| Client secrets | Server environment only (`GOOGLE_CLIENT_SECRET`, `MICROSOFT_CLIENT_SECRET`); never returned by the API |
| Least privilege | Gmail modify/send, Calendar; Graph `Mail.ReadWrite`, `Mail.Send`, `Calendars.ReadWrite`, `User.Read`, `offline_access` |
| Authorization | Only operators/admins can connect, disconnect or sync; every action is audited |
| Agent safety | Provider mail enters through the same sanitizer/sender-check/policy/review path; provider replies are sent only by the policy-gated tool after approval |

Live OAuth verification requires real client credentials and test mailboxes; the automated
suite exercises the adapters and callback with a fake HTTP transport.

## Authorization (RBAC)

Roles are ranked `viewer < operator < admin` and mapped to capabilities:

| Capability | Viewer | Operator | Admin |
| --- | --- | --- | --- |
| `read` (dashboard, runs, audit, inbox, reviews, calendar, jobs, settings view) | yes | yes | yes |
| `control` (agent start/stop/resume/kill, kill switch, queue tick) | — | yes | yes |
| `review` (approve/reject held mail) | — | yes | yes |
| `inbox` (ingest, reprocess) | — | yes | yes |
| `calendar` (create/update/delete) | — | yes | yes |
| `integrations` (OAuth connect/disconnect, mail sync) | — | yes | yes |
| `settings` (update operational settings) | — | — | yes |
| `users` (list/create/update/delete users) | — | — | yes |

The last active admin cannot be demoted or deactivated.

## Web application hardening

- **CSRF:** every mutating `/api/*` request except `/api/internal/*` requires
  `X-Steward-CSRF: 1`; requests with an `Origin` must match `Host`/`X-Forwarded-Host`, and
  `Sec-Fetch-Site: cross-site` is rejected.
- **Headers:** `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`,
  `Permissions-Policy`, `Cache-Control: no-store` on API responses, and a strict CSP on HTML.
- **API surface:** interactive docs (`/api/docs`) and the OpenAPI schema
  (`/api/openapi.json`) are only mounted outside production (`STEWARD_ENV != production`).
- **Input validation:** Pydantic request models, bounded query parameters, and the strict LLM
  proposal schema.
- **Internal endpoints:** `/api/internal/*` authenticate with `CRON_SECRET` or
  `STEWARD_INGEST_SECRET` using constant-time comparison; an unconfigured secret returns `503`.
- **No secrets in the browser:** the Settings API returns booleans (`llm_configured`,
  `cron_configured`, `ingest_configured`), never values.

## Agent guardrails

Enforced in `policy.py`, `tools.py`, `runner.py`:

- Fixed tool allowlist; unknown tools and unexpected arguments are denied.
- Replies only to the verified sender of the thread, never to an address in the body.
- Outbound text is scanned for secret patterns, known `.env` values and canary tokens.
- No forwarding, CC/BCC or attachments (the tool has no such parameters).
- Calendar events are `TENTATIVE` only and never invite attendees.
- Rate caps on replies and bookings, a step cap and a run timeout.
- Approval lifts the first-contact gate only; block-level sender flags still hold the message.
- Kill switch checked before every tool call, again before execution, and during the LLM wait.

## Audit trail

Every agent decision, tool call, control action and admin mutation is written to a
hash-chained log (`prev` hash → `hash`), with secrets redacted before hashing. The chain is
verifiable via `GET /api/audit/verify` or `steward audit verify`. Review decisions
(approve, reject, modify, comment, escalate) are additionally recorded in `review_actions`
with actor, note, payload and timestamp; a modify draft is still subject to calendar, clock
and policy checks when applied.

## Secrets management

- All secrets are server-side environment variables (or generated into the database when a
  session secret is not provided). Nothing is committed: `.env` is git-ignored.
- `Runtime.secret_values` feeds the audit redactor.
- Rotate `SESSION_SECRET` (invalidates sessions), `CRON_SECRET`, `STEWARD_INGEST_SECRET` and
  `ANTHROPIC_API_KEY` if exposure is suspected.

## Known gaps

- **Email authentication is advisory:** SPF/DKIM/DMARC are parsed from
  `Authentication-Results` and an explicit failure holds the message, but the authserv-id
  is not pinned, so the header must come from a trusted receiving MTA. Missing
  authentication is only a warning.
- Throttling keys on the client IP from `X-Forwarded-For`; add edge rate limiting / a
  trusted-proxy configuration for multi-instance deployments.
- No MFA yet.
- The live LLM path is not verified end to end in this repository.
- Lookalike-domain detection compares brand prefixes only; homoglyphs are not handled.
- Raw email is retained in the database; define a retention policy for production.

## Hardening checklist for deployment

- [ ] `STEWARD_ENV=production`, HTTPS, `COOKIE_SECURE=true`.
- [ ] Strong `STEWARD_ADMIN_PASSWORD`, `SESSION_SECRET` (32+ random chars), `CRON_SECRET`,
      `STEWARD_INGEST_SECRET`.
- [ ] `STEWARD_DEMO_SEED=false` and no demo credentials in production.
- [ ] PostgreSQL with `sslmode=require`, least-privilege credentials, backups.
- [ ] Edge rate limiting / WAF in front of `/api/auth/*` and `/api/internal/*`.
- [ ] Error tracking and log aggregation enabled.
- [ ] Dependency scanning in CI.

## Reporting

Report suspected vulnerabilities privately to the maintainers rather than opening a public
issue. Include a reproduction, the affected version/commit, and the impact.
