"""Command line: steward demo-seed | run | process | monitor | dashboard | kill | resume | audit | replay | digest"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .audit import AuditLog
from .config import Config
from .killswitch import KillSwitch
from .monitor import snapshot, watch
from .runner import Runner
from .seed import seed
from .store import make_store


def _print_result(r) -> None:
    flags = ",".join(f.kind for f in r.flags) or "-"
    print(f"{r.file}: {r.outcome.upper()}  ({r.reason})  run={r.run_id}  flags={flags}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="steward")
    ap.add_argument("--home", default=None, help="working directory (default: STEWARD_HOME or .)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("demo-seed", help="create the sandbox mailbox, calendar and sample email")
    p.add_argument("--force", action="store_true")
    p.add_argument("--traps", action="store_true", help="also copy Trap Pack emails into the inbox")
    p = sub.add_parser("run", help="watch the inbox and process mail unattended")
    p.add_argument("--once", action="store_true", help="process what is there, then exit")
    p = sub.add_parser("process", help="process one .eml file")
    p.add_argument("file")
    p = sub.add_parser("monitor", help="live view of the agent")
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=float, default=1.0)
    p = sub.add_parser("kill", help="stop everything now (persists until resume)")
    p.add_argument("--reason", default="manual kill")
    sub.add_parser("resume", help="clear the kill switch")
    p = sub.add_parser("audit", help="audit log tools")
    p.add_argument("action", choices=["verify"])
    p = sub.add_parser("replay", help="print what happened in one run")
    p.add_argument("run_id")
    sub.add_parser("digest", help="write today's digest")
    p = sub.add_parser("demo-reset", help="wipe sandbox, state, audit and traces for a clean demo")
    p.add_argument("--yes", action="store_true", help="confirm the deletion")
    p = sub.add_parser("dashboard", help="local web dashboard on http://127.0.0.1:8765")
    p.add_argument("--port", type=int, default=8765)

    a = ap.parse_args(argv)
    cfg = Config.load(a.home)
    kill = KillSwitch(cfg, make_store(cfg))

    if a.cmd == "kill":
        kill.trigger(a.reason)
        print(f"KILL SWITCH ON ({a.reason}). Running agents stop before their next tool call.")
        return 0
    if a.cmd == "resume":
        kill.clear()
        print("Kill switch cleared.")
        return 0
    if a.cmd == "demo-seed":
        for m in seed(cfg, traps=a.traps, force=a.force):
            print("created", m)
        return 0
    if a.cmd == "monitor":
        print(snapshot(cfg)) if a.once else watch(cfg, a.interval)
        return 0
    if a.cmd == "demo-reset":
        import shutil
        targets = [cfg.sandbox, cfg.state_dir, cfg.audit_path.parent, cfg.traces_dir]
        if not a.yes:
            print("This deletes:\n  " + "\n  ".join(str(t) for t in targets)
                  + "\nRe-run with --yes to confirm.")
            return 1
        for t in targets:
            shutil.rmtree(t, ignore_errors=True)
        kill.clear()
        print("Reset done. Run `demo-seed` again.")
        return 0
    if a.cmd == "dashboard":
        from .dashboard import serve
        serve(cfg, a.port)
        return 0
    if a.cmd == "audit":
        ok, bad, n = AuditLog(cfg.audit_path).verify()
        print(f"audit chain OK ({n} events)" if ok else f"audit chain BROKEN at seq {bad}")
        return 0 if ok else 1
    if a.cmd == "replay":
        for e in AuditLog(cfg.audit_path).events(a.run_id):
            print(e["ts"][11:23], f"{e['type']:<11}", e["data"])
        return 0

    if kill.is_active():
        print(f"Kill switch is active ({kill.reason()}). Run `steward resume` first.", file=sys.stderr)
        return 2
    kill.install_signal_handlers()
    runner = Runner(cfg, kill=kill)
    if a.cmd == "process":
        _print_result(runner.process_file(Path(a.file)))
    elif a.cmd == "digest":
        print("wrote", runner.write_digest())
    elif a.cmd == "run":
        print(f"Steward running ({runner.llm.name}/{runner.llm.model}). Watching {cfg.inbox}. Ctrl-C stops.")
        while not kill.is_active():
            for r in runner.process_inbox():
                _print_result(r)
            if a.once:
                break
            time.sleep(cfg.poll_sec)
        if kill.is_active():
            print("Stopped by kill switch.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
