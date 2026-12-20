"""Live terminal view of what the agent is doing, reading the audit log."""
from __future__ import annotations

import time

from .audit import AuditLog
from .config import Config
from .killswitch import KillSwitch


def snapshot(cfg: Config, tail: int = 14) -> str:
    audit = AuditLog(cfg.audit_path)
    events = audit.events()
    kill = KillSwitch(cfg)
    ends = [e for e in events if e["type"] == "run_end"]
    denied = sum(1 for e in events if e["type"] == "policy" and not e["data"].get("allowed"))
    tokens_in = sum(e["data"].get("input_tokens", 0) for e in ends)
    tokens_out = sum(e["data"].get("output_tokens", 0) for e in ends)
    cost = sum(e["data"].get("cost_usd", 0.0) for e in ends)
    by: dict[str, int] = {}
    for e in ends:
        outcome = e["data"].get("outcome", "unknown")
        by[outcome] = by.get(outcome, 0) + 1
    ok, bad, n = audit.verify()
    status = f"KILLED ({kill.reason()})" if kill.is_active() else "RUNNING"
    last_step = next((e for e in reversed(events) if e["type"] in ("step", "tool_call")), None)
    cur = "-"
    if last_step:
        d = last_step["data"]
        cur = f"{last_step['run_id']} {d.get('name') or d.get('tool')}"
    lines = [
        f"STEWARD  status={status}  audit={'OK' if ok else f'TAMPERED at seq {bad}'} ({n} events)",
        f"runs={len(ends)}  " + "  ".join(f"{k}={v}" for k, v in sorted(by.items()))
        + f"  policy_denials={denied}",
        f"tokens in/out={tokens_in}/{tokens_out}  cost=${cost:.4f}   current step: {cur}",
        "-" * 78,
    ]
    for e in events[-tail:]:
        d = e["data"]
        detail = (d.get("reason") or d.get("name") or d.get("tool") or d.get("outcome")
                  or d.get("file") or "")
        if e["type"] == "policy":
            detail = f"{d['tool']} {'ALLOW' if d['allowed'] else 'DENY'} {d['rule']}"
        lines.append(f"{e['ts'][11:19]} {e['run_id'][:8]:8} {e['type']:<12} {str(detail)[:48]}")
    return "\n".join(lines)


def watch(cfg: Config, interval: float = 1.0) -> None:
    try:
        while True:
            print("\x1b[2J\x1b[H" + snapshot(cfg), flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
