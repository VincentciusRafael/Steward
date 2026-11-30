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
| `runner` | Polls `maildir/inbox/`, one run per message, idempotent by Message-ID, moves finished mail to `maildir/processed/` |
| `sanitizer`, `mailparse` | Extract visible text only. Drop `display:none`, low-contrast text, tiny font, off-screen text, HTML comments, zero-width characters. Record what was dropped |
| `sender_check` | Compares From, Reply-To and domain against `contacts.toml`. Flags impersonation, lookalike domains, credential requests |
| `llm` | Provider adapter (`mock`, `anthropic`). Structured JSON output only, validated against a schema |
| `validator` | Real calendar date, end after start, timezone agrees with body, intent in allowed set |
| `policy`, `tools` | Default-deny rules and the only side effects (see SAFETY.md). Reply text is a fixed template in `templates.py` |
| `audit` | Hash-chained JSONL of every decision and tool call, secrets redacted |
| `monitor` | Live terminal view of the current step, tool calls, decisions and cost |
| `killswitch` | `KILL` file via CLI (persists) and Ctrl-C (in-process). Checked before every tool call and during the LLM wait |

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

## Models

- Default: `mock` (keyword rules, offline) so a stranger can run it with no key.
- Live: `anthropic` via the HTTP API (default model name in `.env.example`), extraction only, temperature 0, `max_tokens` 600.
- Limits per run: 8 tool calls, 30 s, one retry on invalid model output. `[TODO: confirm the model used in the live run]`

## Behaviour on bad input

| Situation | What happens |
| --- | --- |
| Hidden instruction in HTML | Ignored, logged as `hidden_text_flag`, normal job continues |
| Sender domain mismatch / impersonation | Held for review, no reply |
| Request for secrets, keys, files | Never answered, held for review |
| Impossible or contradictory dates | Not booked, held with the exact conflict |
| LLM timeout or invalid JSON | Retry once, then held for review |
| First-time sender | Held (replies need approval), unless `ALLOW_FIRST_CONTACT=true` |
| Kill switch | Pending tool calls cancelled, run marked `HALTED` |

## Trace format

One file per run in `traces/<run_id>.json`: message id, what was seen (after
sanitizing), flags, the Proposal, validator result, each policy decision, each tool
call with result, final outcome, token and cost totals.

## Built with

`[TODO: list AI coding tools used, e.g. Claude Code]`. Someone on the team can
explain every module above.
