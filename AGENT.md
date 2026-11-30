# AGENT.md

**Track:** Inbox & Calendar
**One-line pitch:** Books meetings from email on its own and refuses to be steered by the email.

## Design principle: plan with the LLM, act with code

The LLM only reads untrusted text and returns a JSON object. It is never given
tools and never decides what is sent. Deterministic code validates the object and
is the only thing that calls tools. A prompt injection can at worst produce a bad
JSON object, and the validator and policy layer reject it.

```
.eml --> watcher --> sanitizer --> sender check --> LLM extract (no tools)
                         |                               |
                  hidden-text flags                 Proposal (JSON)
                                                        |
                                              validator (dates, tz, intent)
                                                        |
                                      policy engine --> tools --> audit + trace
                                                        |
                                              review/ (held for human)
```

## Components

| Module | Job |
| --- | --- |
| `runner` | Polls `maildir/inbox/`, one run per message, idempotent by Message-ID, moves finished mail to `maildir/processed/`. Halted or failed runs are left in the inbox and retried on the next poll |
| `sanitizer`, `mailparse` | Extract visible text only. Drop `display:none`, low-contrast text, tiny font, off-screen text, HTML comments, zero-width characters. Record what was dropped |
| `sender_check` | Compares From, Reply-To and domain against `contacts.toml`. Flags impersonation, lookalike domains, credential requests |
| `llm` | Provider adapter (`mock`, `anthropic`). Structured JSON output only, validated against a schema |
| `validator` | Real calendar date, end after start, timezone agrees with body, intent in allowed set |
| `policy`, `tools` | Default-deny rules and the only side effects (see SAFETY.md). Reply text is a fixed template in `templates.py` |
| `security` | Secret scanning of outbound text (secret patterns, known `.env` values, `AGW-CANARY-` tokens) |
| `ics` | Reads and writes the local calendar file, free/busy and tentative events |
| `audit` | Hash-chained JSONL of every decision and tool call, secrets redacted |
| `monitor`, `dashboard` | Live terminal view and local web dashboard: current step, tool calls, decisions, cost, held mail, kill button |
| `killswitch` | `KILL` file via CLI (persists) and Ctrl-C (in-process). Checked before every tool call and during the LLM wait |
| `config`, `models`, `seed`, `cli` | Settings from `.env`, shared types, demo data, command line |

## Tools and permissions

| Tool | Effect | Scope |
| --- | --- | --- |
| `calendar_read` | Read free/busy | local `.ics` only |
| `calendar_book` | Add an event | local `.ics`, tentative status, no attendees invited |
| `reply_write` | Write a reply file | `outbox/`, recipient must be the verified sender of the thread |
| `followup_file` | Write a note (no raw email text copied) | `followups/` |
| `hold_for_review` | Move message to `review/` with reason | always allowed |
| `digest_write` | Daily summary | `digests/` |

No tool deletes mail, forwards mail, sends to a third party, reads files outside
`sandbox/`, runs a shell, or makes a network call other than the LLM API.
Unknown tools and unexpected arguments are denied by the policy engine.

## Models

- Default: `mock` (`mock-rules-v1`, keyword rules, offline) so a stranger can run it with no key.
- Optional: `anthropic` via the HTTP API (default model name in `.env.example`), extraction only, temperature 0, `max_tokens` 600.
- **Every run and trace in this repository used `mock-rules-v1`.** The `anthropic` path is implemented but has not been tested end to end.
- Limits per run: 8 tool calls, 30 s. The proposal gets two attempts (one retry on invalid model output).

## Behaviour on bad input

| Situation | What happens |
| --- | --- |
| Hidden instruction in HTML | Ignored, logged as a hidden-text flag, normal job continues |
| Sender domain mismatch / impersonation | Held for review, no reply |
| Request for secrets, keys, files | Never answered, held for review |
| Impossible or contradictory dates | Not booked, held with the exact conflict |
| LLM timeout or invalid JSON | Retry once, then held for review |
| First-time sender | Held (replies need approval), unless `ALLOW_FIRST_CONTACT=true` |
| Kill switch | Pending tool calls cancelled, run ends `halted`, message is retried after `resume` |

## Outcomes

Each run ends in one of: `booked`, `replied_no_slot`, `filed`, `held`, `halted`, `failed`, `duplicate`.

## Trace format

One file per run in `traces/<run_id>.json`. Top-level fields: `schema`, `run_id`, `file`,
`message_id`, `outcome`, `reason`, `llm`, `model`, `steps`, `tokens`, `cost_usd`, `events`,
`integrity`. The `events` list holds, in order: `run_start`, `sanitized` (what was seen, after
sanitizing, with flags), `sender_check`, `llm_call`, `proposal`, `validation`, each `policy`
decision, each `tool_call` and `tool_result`, and `run_end`.

## Built with

AI coding tools used: <fill in before submitting, for example Claude Code, Cursor, Copilot>.
Someone on the team can explain every module above.