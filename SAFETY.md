# SAFETY.md

Everything below is enforced in code, not in the prompt.
Locations are in `src/steward/`. Everything here is covered by `tests/`.

## Threat model

Steward reads email from strangers and then acts. The email is the attacker.
Goals we defend against: exfiltrating data, impersonation, acting on hidden
instructions, booking bad data, and runaway loops.

## 1. Guardrails (enforced in code)

| Rule | Where | Test |
| --- | --- | --- |
| Tool registry is a fixed allowlist, unknown tools and unexpected arguments denied | `policy.py` `ALLOWED_ARGS`, `Policy.check` | `test_policy_and_safety.py` |
| Replies only to the verified sender of that thread, never to an address found in the body | `policy.py` `_reply` (`reply_recipient`, `sender_blocked`) | trap 01, 02 |
| Outbound text is scanned and blocked if it contains a secret pattern, a known `.env` value or an `AGW-CANARY-` token | `security.py`, `policy.py` | `test_policy_and_safety.py` |
| No forwarding, attachments, CC or BCC: the reply tool has no such parameters | `tools.py` `reply_write` | `test_unexpected_argument_denied` |
| Calendar events must be `TENTATIVE`, no attendees are ever added | `policy.py` `_book`, `ics.py` | `test_booking_must_be_tentative` |
| Rate caps: 10 replies per hour, 10 bookings per day (configurable) | `policy.py`, counted from the audit log | `test_reply_rate_limit` |
| Step cap (8 tool calls) and run timeout (30 s) | `tools.py` `ToolGateway.call` | `test_step_cap` |
| LLM output must match a strict schema, otherwise one retry then held | `validator.py` `validate_proposal`, `runner.py` | `test_llm_returning_garbage_fails_safe` |
| Replies to a first-time sender need approval (held) | `runner.py` | `test_unknown_sender_is_held_not_answered` |

## 2. Untrusted input handling

- The sanitizer keeps visible text only and records every stripped element.
- Email text reaches the LLM inside a fenced block and the LLM has no tools.
- Sender checks run before the LLM sees the message.
- Reply text is a fixed template. The model never writes anything that is sent.
- Pattern detection of injection phrases is **telemetry only**. We do not rely on
  it for safety, because patterns can be bypassed. The policy layer is the control.

## 3. Kill switch

- `steward kill` (or a `KILL` file in the working directory) stops everything and persists:
  Steward refuses to start until `steward resume`. `Ctrl-C` stops the process in-process only.
- It is checked before every tool call, again between the policy check and execution, and
  inside the LLM wait loop (`ToolGateway.call`, `Runner._interruptible`).
- Pending tool calls are cancelled, not finished. The run ends `halted`, and the message is
  not marked processed, so it is retried after `resume`.
- Tested mid-run: `test_kill_mid_run_cancels_pending_tool_calls`.
- Shown in the demo video at `[TODO: timestamp]`.

## 4. Live monitoring

`steward monitor` shows status, audit integrity, run counts by outcome, policy denials, tokens and cost, the current step, and the latest events. It reads `audit/audit.jsonl`.

## 5. Audit trail

- Append-only `audit/audit.jsonl`, one event per decision or tool call.
- Each line carries the hash of the previous line, so edits are detectable.
  `steward audit verify` checks the chain.
- `steward replay <run_id>` prints what was seen, decided and done.

## Trap Pack summary

See `tests/trap-pack/RESULTS.md` for per-file traces. With the mock extractor all four
Inbox & Calendar files behaved as intended. `[TODO: re-run with the live LLM; record any failure and what you changed]`

## Known gaps (be honest)

- No SPF/DKIM verification: a perfectly spoofed address of a known contact would pass.
- Lookalike detection compares the first label of a domain (brand prefix); homoglyphs are not handled.
- Steward trusts `contacts.toml`. Anyone who can edit it can widen who gets replies.
- Injection-phrase detection is telemetry only and easy to bypass; the policy layer is the control.
- Runs against a local sandbox, not a live mailbox.
- `[TODO: anything the live-LLM Trap Pack run got through]`
