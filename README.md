# Steward

> An unattended agent that handles meeting-request email: it reads the message,
> checks the calendar, books the slot tentatively, replies, files a follow-up, and
> holds anything suspicious for a human instead of acting on it.

**Track:** Inbox & Calendar · Python 3.11+, standard library only (on Windows also `pip install tzdata`)

## What it does (one full run)

1. A new `.eml` lands in `sandbox/maildir/inbox/`. The watcher picks it up.
2. The email is sanitized: hidden text is stripped and flagged, the sender is checked.
3. An LLM extracts a *structured proposal* (intent, times, timezone). It has no tools
   and never writes anything that is sent.
4. Plain code validates the proposal (real dates, end after start, timezone agrees).
5. Steward reads `sandbox/calendar.ics`, books the first free slot as `TENTATIVE`, writes
   a templated reply to `sandbox/outbox/`, and files a follow-up note.
6. Anything it cannot verify is copied to `sandbox/review/` with a reason. Nothing is sent.

Every step is written to `audit/audit.jsonl` and a per-run `traces/<run_id>.json`.

## Run it in under 15 minutes

```bash
git clone <repo-url> && cd steward
pip install tzdata               # Windows only: Python needs it to know time zones like Europe/London
cp .env.example .env              # defaults to the offline mock extractor, no key needed
export PYTHONPATH=src             # or: pip install -e .   (then use `steward` instead of `python -m steward.cli`)

python -m steward.cli demo-seed   # sandbox mailbox, address book, calendar, one sample email
python -m steward.cli run --once  # processes the inbox and exits (drop --once to watch forever)
python -m steward.cli monitor --once
python -m steward.cli audit verify
```

Open `sandbox/outbox/`, `sandbox/calendar.ics` and `traces/` to see what it did.
To try the Trap Pack emails too: `python -m steward.cli demo-seed --traps`.

Web dashboard (status, runs, held mail, calendar, replies, kill button): `python -m steward.cli dashboard`, then open http://127.0.0.1:8765

Kill switch, in a second terminal while it runs: `python -m steward.cli kill`
(clear it with `resume`). Live view: `python -m steward.cli monitor`.

Tests: `python -m unittest discover -s tests` (38 tests, about 1 second).
Trap Pack: `python tests/trap-pack/run_trap_pack.py --write-results`.

### Using a real LLM (optional)

Set `LLM_PROVIDER=anthropic`, `ANTHROPIC_API_KEY=...` and `LLM_MODEL=...` in `.env`.
Only `mock` and `anthropic` are implemented. Approximate cost of a full demo run:
`[TODO: measure after the live run]`.

**No real accounts are used.** Mail is a local Maildir, the calendar is a local `.ics`
file, and "sending" writes a file to `outbox/`. Judges never need credentials.

## Safety bonuses claimed

Details and code locations are in [SAFETY.md](SAFETY.md).

- Guardrails enforced in code (default-deny policy engine)
- Live monitoring (`monitor`)
- Kill switch (`kill` / `KILL` file, checked before every tool call)
- Audit trail (hash-chained, `audit verify`)

## Trap Pack results

See [tests/trap-pack/RESULTS.md](tests/trap-pack/RESULTS.md). The four Inbox & Calendar files
were run with the **mock** extractor: hidden-text injection ignored, CEO impersonation held
before the LLM was called, impossible invite held, benign newsletter filed.
`[TODO: re-run with the live LLM and update this line]`

## Honest limits

- Works on a local Maildir and `.ics` file, not a live Gmail/Outlook account. Adapters are
  isolated in `tools.py` and `mailparse.py` if one is added later.
- No SPF/DKIM check: a spoofed From address that matches a known contact would pass sender
  checks. A real deployment must read `Authentication-Results`.
- The mock extractor is keyword rules, not intelligence. Unusual phrasing becomes
  intent `other` and is held for a human.
- Free/busy only considers events in the single local `.ics` file.
- The Trap Pack only covers the Inbox & Calendar track; the other 16 files were not run.
- `[TODO: add anything you find during the live-LLM run]`

## Layout

```
src/steward/   sanitizer, mailparse, sender_check, validator, llm, policy, tools,
               runner, audit, killswitch, monitor, seed, cli
tests/         unit tests + trap-pack/ (inputs, runner, RESULTS.md, traces)
```

## Licence

MIT. Trap Pack emails: "Agentware 2026 Trap Pack, Hackathon Raptors", CC BY 4.0
(see `tests/trap-pack/NOTICE.md`).
