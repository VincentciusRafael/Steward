"""Local web dashboard (standard library only): `steward dashboard` -> http://127.0.0.1:8765

Binds to 127.0.0.1 only, rejects foreign Host headers, and renders every piece of
email-derived text with textContent, so a hostile email cannot inject markup."""
from __future__ import annotations

import base64
import hmac
import json
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .audit import AuditLog
from .config import Config
from .ics import read_calendar
from .killswitch import KillSwitch


def _detail(d: dict) -> str:
    return str(d.get("reason") or d.get("name") or d.get("tool") or d.get("outcome")
               or d.get("file") or "")[:90]


def build_state(cfg: Config) -> dict:
    audit = AuditLog(cfg.audit_path)
    events = audit.events()
    kill = KillSwitch(cfg)
    files = {e["run_id"]: e["data"].get("file", "") for e in events if e["type"] == "run_start"}
    ends = [e for e in events if e["type"] == "run_end"]
    by: dict[str, int] = {}
    for e in ends:
        by[e["data"]["outcome"]] = by.get(e["data"]["outcome"], 0) + 1
    ok, bad, n = audit.verify()
    review = []
    for f in sorted(cfg.review.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:20]:
        try:
            review.append(json.loads(f.read_text(encoding="utf-8")))
        except ValueError:
            continue
    outbox = []
    for f in sorted(cfg.outbox.glob("*.eml"), key=lambda p: p.stat().st_mtime, reverse=True)[:10]:
        m = BytesParser(policy=policy.default).parsebytes(f.read_bytes())
        body = m.get_body(preferencelist=("plain",))
        outbox.append({"to": str(m["To"]), "subject": str(m["Subject"]),
                       "body": (body.get_content() if body else "")[:400]})
    cal = sorted(read_calendar(cfg.calendar_path), key=lambda e: e["start"])
    return {
        "killed": kill.is_active(), "kill_reason": kill.reason() if kill.is_active() else "",
        "audit_ok": ok, "audit_bad_seq": bad, "audit_events": n,
        "llm": next((f"{e['data'].get('llm')}/{e['data'].get('model')}"
                     for e in reversed(events) if e["type"] == "run_start"), "-"),
        "outcomes": by,
        "denials": sum(1 for e in events if e["type"] == "policy" and not e["data"]["allowed"]),
        "tokens_in": sum(e["data"].get("input_tokens", 0) for e in ends),
        "tokens_out": sum(e["data"].get("output_tokens", 0) for e in ends),
        "cost": round(sum(e["data"].get("cost_usd", 0.0) for e in ends), 4),
        "runs": [{"run_id": e["run_id"], "file": files.get(e["run_id"], ""), "ts": e["ts"][11:19],
                  "outcome": e["data"]["outcome"], "reason": e["data"]["reason"],
                  "flags": e["data"].get("flags", [])} for e in reversed(ends[-30:])],
        "review": review, "outbox": outbox,
        "calendar": [{"summary": e["summary"], "status": e["status"],
                      "start": e["start"].isoformat(), "end": e["end"].isoformat()} for e in cal],
        "events": [{"ts": e["ts"][11:19], "run": e["run_id"][:8], "type": e["type"],
                    "detail": ("%s %s %s" % (e["data"]["tool"], "ALLOW" if e["data"]["allowed"] else "DENY",
                                             e["data"]["rule"]) if e["type"] == "policy" else _detail(e["data"]))}
                   for e in events[-40:]][::-1],
    }


EMPTY_STATE = {
    "killed": False, "kill_reason": "", "audit_ok": True, "audit_bad_seq": None,
    "audit_events": 0, "llm": "-", "outcomes": {}, "denials": 0,
    "tokens_in": 0, "tokens_out": 0, "cost": 0.0, "runs": [], "review": [],
    "outbox": [], "calendar": [], "events": [],
}


def remote_state(store) -> dict:
    """The last published snapshot, with the latest remote kill command applied.
    Raises if the store cannot be read (the HTTP layer turns that into a 503)."""
    published = store.get_state() or {}
    doc = {**EMPTY_STATE, **published}
    try:
        cmd = store.latest_command()
    except Exception:
        cmd = None
    if cmd:
        doc["killed"] = cmd.get("action") == "kill"
        doc["kill_reason"] = str(cmd.get("reason") or "") if doc["killed"] else ""
    return doc


def make_handler(cfg: Config, store=None):
    """HTTP handler for the dashboard. With a `store` it runs as a public,
    authenticated deployment (e.g. Vercel); without one it is localhost-only."""
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a) -> None:
            pass

        def _host(self) -> str:
            return (self.headers.get("Host") or "").rsplit(":", 1)[0]

        def _local(self) -> bool:
            if store is not None:
                return True             # deployed on purpose; authentication is the control
            return self._host() in ("127.0.0.1", "localhost")

        def _authorised(self) -> bool:
            if store is None:
                return True
            token = cfg.dashboard_token
            if not token:
                return False
            header = self.headers.get("Authorization", "")
            if not header.startswith("Basic "):
                return False
            try:
                raw = base64.b64decode(header[6:]).decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return False
            _, _, password = raw.partition(":")
            return hmac.compare_digest(password, token)

        def _gate(self) -> bool:
            if not self._local():
                self._send(403, b'{"error":"forbidden host"}')
                return False
            if store is not None and not cfg.dashboard_token:
                self._send(503, b'{"error":"STEWARD_DASHBOARD_TOKEN is not set"}')
                return False
            if not self._authorised():
                self._send(401, b'{"error":"authentication required"}')
                return False
            return True

        def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
            self.send_response(code)
            suffix = "; charset=utf-8" if ctype.startswith("text/") or ctype == "application/json" else ""
            self.send_header("Content-Type", ctype + suffix)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if code == 401:
                self.send_header("WWW-Authenticate", 'Basic realm="Steward", charset="UTF-8"')
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; connect-src 'self'; img-src 'self'")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._gate():
                return
            if self.path == "/":
                return self._send(200, PAGE.encode(), "text/html")
            if self.path == "/favicon.png":
                icon = cfg.home / "docs" / "steward-app-icon.png"
                if icon.is_file():
                    return self._send(200, icon.read_bytes(), "image/png")
                return self._send(404, b'{"error":"not found"}')
            if self.path == "/api/state":
                if store is None:
                    state = build_state(cfg)
                else:
                    try:
                        state = remote_state(store)
                    except Exception as e:      # noqa: BLE001
                        return self._send(503, json.dumps(
                            {"error": f"store unavailable: {type(e).__name__}"}).encode())
                return self._send(200, json.dumps(state).encode())
            if self.path.startswith("/api/run/"):
                rid = self.path.rsplit("/", 1)[-1][:32]
                if store is None:
                    evs = [{"ts": e["ts"][11:23], "type": e["type"], "data": e["data"]}
                           for e in AuditLog(cfg.audit_path).events(rid)]
                else:
                    try:
                        evs = store.get_trace(rid) or []
                    except Exception:
                        evs = []
                return self._send(200, json.dumps(evs).encode())
            self._send(404, b'{"error":"not found"}')

        def do_POST(self) -> None:
            if not self._gate():
                return
            origin = self.headers.get("Origin")
            if self.headers.get("X-Steward") != "1":
                return self._send(403, b'{"error":"forbidden"}')
            if origin:
                origin_host = origin.split("//")[-1].rsplit(":", 1)[0]
                if origin_host not in ("127.0.0.1", "localhost", self._host()):
                    return self._send(403, b'{"error":"forbidden"}')
            if self.path == "/api/kill":
                action = "kill"
            elif self.path == "/api/resume":
                action = "resume"
            else:
                return self._send(404, b'{"error":"not found"}')
            if store is None:
                kill = KillSwitch(cfg)
                if action == "kill":
                    kill.trigger("dashboard button")
                else:
                    kill.clear()
            else:
                try:
                    store.request(action, "dashboard button")
                except Exception as e:      # noqa: BLE001
                    return self._send(503, json.dumps(
                        {"error": f"store unavailable: {type(e).__name__}"}).encode())
            self._send(200, b'{"ok":true}')

    return Handler


def make_server(cfg: Config, port: int = 8765, store=None) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), make_handler(cfg, store))


def serve(cfg: Config, port: int = 8765, store=None) -> None:
    srv = make_server(cfg, port, store)
    print(f"Steward dashboard: http://127.0.0.1:{srv.server_address[1]}  (Ctrl-C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<link rel="icon" type="image/png" href="/favicon.png">
<title>Steward · Operations</title>
<script>
try {
  var saved = localStorage.getItem('steward-theme');
  if (saved !== 'light' && saved !== 'dark') saved = null;
  var theme = saved || (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  document.documentElement.setAttribute('data-theme', theme);
} catch (e) {
  document.documentElement.setAttribute('data-theme', 'light');
}
</script>
<style>
:root{
  color-scheme:light;
  --mono:ui-monospace,SFMono-Regular,"Cascadia Code",Consolas,"Liberation Mono",monospace;
  --bg:#f4f7f6;
  --bg-glow:rgba(16,185,129,.10);
  --surface:#ffffff;
  --surface-2:#f8faf9;
  --surface-3:#eef3f1;
  --text:#0f172a;
  --text-soft:#334155;
  --muted:#64748b;
  --faint:#94a3b8;
  --border:#e2e8e5;
  --border-strong:#cbd5d1;
  --accent:#047857;
  --accent-strong:#065f46;
  --accent-soft:#ecfdf5;
  --ok:#047857;
  --ok-soft:#ecfdf5;
  --warn:#b45309;
  --warn-soft:#fffbeb;
  --info:#1d4ed8;
  --info-soft:#eff6ff;
  --violet:#6d28d9;
  --violet-soft:#f5f3ff;
  --danger:#b91c1c;
  --danger-soft:#fef2f2;
  --slate-soft:#f1f5f9;
  --shadow:0 1px 2px rgba(15,23,42,.04),0 12px 32px -20px rgba(15,23,42,.22);
  --shadow-lift:0 2px 4px rgba(15,23,42,.04),0 18px 40px -22px rgba(15,23,42,.30);
  --ring:rgba(4,120,87,.26);
}
:root[data-theme="dark"]{
  color-scheme:dark;
  --bg:#080d11;
  --bg-glow:rgba(52,211,153,.10);
  --surface:#0f161c;
  --surface-2:#0b1217;
  --surface-3:#141d24;
  --text:#e7eef5;
  --text-soft:#cbd5e1;
  --muted:#8b9aa8;
  --faint:#64748b;
  --border:#1d2a33;
  --border-strong:#2b3a45;
  --accent:#34d399;
  --accent-strong:#6ee7b7;
  --accent-soft:rgba(52,211,153,.10);
  --ok:#34d399;
  --ok-soft:rgba(52,211,153,.10);
  --warn:#fbbf24;
  --warn-soft:rgba(251,191,36,.10);
  --info:#60a5fa;
  --info-soft:rgba(96,165,250,.10);
  --violet:#a78bfa;
  --violet-soft:rgba(167,139,250,.10);
  --danger:#f87171;
  --danger-soft:rgba(248,113,113,.10);
  --slate-soft:rgba(148,163,184,.10);
  --shadow:0 1px 0 rgba(255,255,255,.03) inset,0 18px 40px -24px rgba(0,0,0,.85);
  --shadow-lift:0 1px 0 rgba(255,255,255,.04) inset,0 24px 50px -24px rgba(0,0,0,.9);
  --ring:rgba(52,211,153,.28);
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0;min-height:100vh;overflow-x:hidden;
  background:radial-gradient(1100px 560px at 88% -8%,var(--bg-glow),transparent 62%),var(--bg);
  color:var(--text);
  font:14px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
  -webkit-font-smoothing:antialiased;
}
button,input,select{font:inherit}
button{color:inherit}
a{color:inherit;text-decoration:none}
[hidden]{display:none!important}
::selection{background:var(--accent-soft);color:var(--text)}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
*{scrollbar-width:thin;scrollbar-color:var(--border-strong) transparent}
*::-webkit-scrollbar{width:8px;height:8px}
*::-webkit-scrollbar-thumb{background:var(--border-strong);border-radius:99px}
.sprite{position:absolute;width:0;height:0;overflow:hidden}
.icon{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;flex:none}
.app{display:grid;grid-template-columns:264px minmax(0,1fr);max-width:1600px;min-width:0;min-height:100vh;margin:0 auto}
.sidebar{
  position:sticky;top:0;height:100vh;overflow-y:auto;display:flex;flex-direction:column;gap:20px;min-width:0;
  padding:22px 18px;border-right:1px solid var(--border);
  background:linear-gradient(180deg,var(--surface),var(--surface-2));
}
.brand{display:flex;align-items:center;gap:11px;padding:2px 6px;border-radius:10px}
.brand-mark{
  display:grid;place-items:center;width:38px;height:38px;border-radius:12px;color:#fff;flex:none;
  background:linear-gradient(135deg,#059669,#0d9488);box-shadow:0 8px 18px -8px rgba(5,150,105,.65);
}
.brand-mark .icon{width:21px;height:21px;stroke-width:2}
.brand-text{display:flex;flex-direction:column;line-height:1.2;min-width:0}
.brand-text strong{font-size:16px;letter-spacing:-.02em}
.brand-text span{font-size:11px;color:var(--muted);letter-spacing:.02em}
.agent-card{border:1px solid var(--border);border-radius:14px;background:var(--surface-2);padding:12px}
.agent-head{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:9px}
.eyebrow{font-size:10.5px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--muted)}
.status-pill{display:inline-flex;align-items:center;gap:6px;padding:3px 8px;border-radius:999px;font-size:10.5px;font-weight:700;letter-spacing:.04em;border:1px solid transparent;white-space:nowrap}
.status-pill .dot{width:6px;height:6px;border-radius:50%;background:currentColor}
.status-pill.ok{color:var(--ok);background:var(--ok-soft);border-color:color-mix(in srgb,var(--ok) 20%,transparent);--pulse-color:var(--ok)}
.status-pill.bad{color:var(--danger);background:var(--danger-soft);border-color:color-mix(in srgb,var(--danger) 22%,transparent);--pulse-color:var(--danger)}
.status-pill.neutral{color:var(--muted);background:var(--slate-soft);border-color:var(--border)}
.status-pill.ok .dot,.status-pill.bad .dot{animation:pulse 2s ease-out infinite}
.agent-meta{display:flex;align-items:baseline;justify-content:space-between;gap:10px;padding:5px 0;font-size:11.5px;border-top:1px dashed var(--border)}
.agent-meta:first-of-type{border-top:0}
.meta-label{color:var(--muted);flex:none}
.meta-value{color:var(--text-soft);font-family:var(--mono);font-size:10.5px;text-align:right;overflow-wrap:anywhere}
.ok-text{color:var(--ok)!important}
.bad-text{color:var(--danger)!important}
.agent-reason{margin-top:8px;padding-top:8px;border-top:1px dashed var(--border);font-size:10.5px;line-height:1.45;color:var(--danger);overflow-wrap:anywhere}
.nav{display:flex;flex-direction:column;gap:3px;min-width:0}
.nav-label{padding:0 10px 7px;font-size:10.5px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:var(--faint)}
.nav-link{display:flex;align-items:center;gap:10px;padding:8px 10px;border-radius:10px;border:1px solid transparent;color:var(--muted);font-size:13px;font-weight:600;transition:background .15s,color .15s,border-color .15s}
.nav-link .icon{width:17px;height:17px;color:var(--faint);transition:color .15s}
.nav-link:hover{background:var(--surface-2);color:var(--text)}
.nav-link.active{background:var(--accent-soft);border-color:color-mix(in srgb,var(--accent) 18%,transparent);color:var(--accent-strong)}
.nav-link.active .icon{color:var(--accent)}
.nav-count{margin-left:auto;min-width:20px;padding:1px 6px;border-radius:999px;background:var(--surface-3);color:var(--muted);font-size:10px;font-weight:700;text-align:center;font-variant-numeric:tabular-nums}
.nav-link.active .nav-count{background:var(--surface);color:var(--accent-strong)}
.sidebar-foot{margin-top:auto}
.local-note{display:flex;align-items:flex-start;gap:9px;padding:11px 12px;border:1px dashed var(--border-strong);border-radius:12px;color:var(--muted);font-size:10.5px;line-height:1.5}
.local-note .icon{width:15px;height:15px;color:var(--accent);margin-top:1px}
.local-note strong{display:block;color:var(--text-soft);font-weight:650}
.main{min-width:0;padding:0 28px 28px}
#runs,#review,#cal,#out,#events{scroll-margin-top:150px}
.topbar{
  position:sticky;top:0;z-index:30;display:flex;align-items:flex-end;justify-content:space-between;gap:18px;flex-wrap:wrap;
  padding:22px 0 17px;border-bottom:1px solid var(--border);
  background:var(--bg);background:color-mix(in srgb,var(--bg) 90%,transparent);backdrop-filter:blur(12px);
}
.topbar-title{min-width:0}
.topbar .eyebrow{color:var(--accent);margin-bottom:5px}
.topbar h1{margin:0;font-size:25px;line-height:1.15;letter-spacing:-.03em}
.topbar p{margin:5px 0 0;color:var(--muted);font-size:12.5px}
.topbar-actions{display:flex;align-items:center;justify-content:flex-end;gap:8px;flex-wrap:wrap;min-width:0}
.top-status{display:none}
.sync-chip{display:inline-flex;align-items:center;gap:6px;height:32px;padding:0 9px;border-radius:999px;border:1px solid var(--border);background:var(--surface);color:var(--muted);font-size:10.5px;font-variant-numeric:tabular-nums;white-space:nowrap}
.sync-dot{width:6px;height:6px;border-radius:50%;background:var(--ok);flex:none;--pulse-color:var(--ok);animation:pulse 2s ease-out infinite}
.sync-chip.offline .sync-dot{background:var(--danger);--pulse-color:var(--danger);animation:none}
.icon-btn{display:inline-grid;place-items:center;width:36px;height:36px;border-radius:10px;border:1px solid var(--border);background:var(--surface);color:var(--muted);transition:background .15s,color .15s,border-color .15s,transform .15s}
.icon-btn:hover{background:var(--surface-2);border-color:var(--border-strong);color:var(--text)}
.icon-btn:active{transform:scale(.96)}
.icon-btn.spinning .icon{animation:spin .8s linear infinite}
.btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;height:36px;padding:0 13px;border-radius:10px;border:1px solid var(--border);background:var(--surface);color:var(--text-soft);font-size:12.5px;font-weight:650;transition:background .15s,color .15s,border-color .15s,transform .15s;white-space:nowrap}
.btn:hover{background:var(--surface-2);border-color:var(--border-strong);color:var(--text)}
.btn:active{transform:scale(.98)}
.btn:disabled{opacity:.55;cursor:wait}
.btn .icon{width:16px;height:16px}
.btn-danger{color:var(--danger);background:var(--danger-soft);border-color:color-mix(in srgb,var(--danger) 24%,transparent)}
.btn-danger:hover{color:var(--surface);background:var(--danger);border-color:var(--danger)}
.btn-success{color:var(--ok);background:var(--ok-soft);border-color:color-mix(in srgb,var(--ok) 24%,transparent)}
.btn-success:hover{color:var(--surface);background:var(--ok);border-color:var(--ok)}
.kill-play{display:none}
.btn-success .kill-pause{display:none}
.btn-success .kill-play{display:block}
.sun-icon{display:none}
:root[data-theme="dark"] .sun-icon{display:block}
:root[data-theme="dark"] .moon-icon{display:none}
.banner{display:flex;align-items:flex-start;gap:10px;padding:11px 14px;margin:0 0 14px;border-radius:12px;border:1px solid;font-size:12.5px}
.banner .icon{width:18px;height:18px;margin-top:1px}
.banner strong{display:block;font-size:12.5px}
.banner span{display:block;margin-top:1px;color:var(--text-soft);font-size:11.5px;overflow-wrap:anywhere}
.banner-danger{background:var(--danger-soft);border-color:color-mix(in srgb,var(--danger) 24%,transparent);color:var(--danger)}
.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:0 0 14px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:16px;box-shadow:var(--shadow);min-width:0}
.stat{padding:15px 16px;display:flex;flex-direction:column;gap:8px;transition:transform .15s,box-shadow .15s,border-color .15s}
.stat:hover{transform:translateY(-1px);box-shadow:var(--shadow-lift);border-color:var(--border-strong)}
.stat-top{display:flex;align-items:center;gap:9px;min-width:0}
.stat-icon{display:grid;place-items:center;width:30px;height:30px;border-radius:9px;background:var(--tone-soft,var(--slate-soft));color:var(--tone,var(--muted));flex:none}
.stat-icon .icon{width:16px;height:16px}
.stat-label{font-size:11.5px;font-weight:650;color:var(--muted);line-height:1.2}
.stat-value{font-size:27px;font-weight:700;letter-spacing:-.03em;line-height:1;color:var(--tone,var(--text));font-variant-numeric:tabular-nums}
.stat-value.sm{font-size:19px;letter-spacing:-.02em;padding-top:3px}
.stat-sub{font-size:10.5px;color:var(--faint);margin-top:-2px;line-height:1.3}
.tone-accent{--tone:var(--accent);--tone-soft:var(--accent-soft)}
.tone-ok{--tone:var(--ok);--tone-soft:var(--ok-soft)}
.tone-warn{--tone:var(--warn);--tone-soft:var(--warn-soft)}
.tone-info{--tone:var(--info);--tone-soft:var(--info-soft)}
.tone-danger{--tone:var(--danger);--tone-soft:var(--danger-soft)}
.tone-violet{--tone:var(--violet);--tone-soft:var(--violet-soft)}
.tone-slate{--tone:var(--muted);--tone-soft:var(--slate-soft)}
.grid{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(0,1fr);gap:14px;margin-bottom:14px}
.card-head{display:flex;align-items:flex-start;justify-content:space-between;gap:10px;padding:15px 16px 12px}
.card-heading{display:flex;align-items:center;gap:10px;min-width:0}
.card-icon{display:grid;place-items:center;width:30px;height:30px;border-radius:9px;background:var(--accent-soft);color:var(--accent);flex:none}
.card-icon .icon{width:16px;height:16px}
#review{display:flex;flex-direction:column}
#review .card-icon{background:var(--warn-soft);color:var(--warn)}
#review-list{flex:1 1 auto}
.review-note{display:flex;align-items:flex-start;gap:9px;margin:6px 16px 14px;padding:10px 11px;border:1px dashed var(--border);border-radius:10px;background:var(--surface-2);color:var(--muted);font-size:10.5px;line-height:1.45}
.review-note .icon{width:15px;height:15px;color:var(--accent);margin-top:1px}
.review-note strong{display:block;color:var(--text-soft);font-size:11px;font-weight:650}
.review-note span{display:block;margin-top:1px}
#out .card-icon{background:var(--info-soft);color:var(--info)}
.card-heading h2{font-size:13.5px;margin:0;letter-spacing:-.01em}
.card-heading p{margin:2px 0 0;font-size:10.5px;color:var(--faint)}
.count-pill{display:inline-flex;align-items:center;justify-content:center;min-width:24px;height:22px;padding:0 7px;border-radius:999px;background:var(--surface-3);color:var(--muted);font-size:10.5px;font-weight:700;font-variant-numeric:tabular-nums;flex:none}
.live-pill{display:inline-flex;align-items:center;gap:6px;padding:3px 8px;border-radius:999px;background:var(--ok-soft);color:var(--ok);font-size:10.5px;font-weight:700;white-space:nowrap;--pulse-color:var(--ok)}
.pulse{width:6px;height:6px;border-radius:50%;background:currentColor;animation:pulse 2s ease-out infinite;flex:none}
.list{padding:0 8px 8px}
.scroll{max-height:430px;overflow:auto;overscroll-behavior:contain}
.run-tools{display:flex;gap:8px;padding:0 16px 10px;flex-wrap:wrap}
.search{position:relative;display:flex;align-items:center;flex:1;min-width:150px}
.search .icon{position:absolute;left:10px;width:15px;height:15px;color:var(--faint);pointer-events:none}
.search input{width:100%;height:34px;padding:0 10px 0 32px;border-radius:9px;border:1px solid var(--border);background:var(--surface-2);color:var(--text);font-size:12px;outline:none;transition:border-color .15s,box-shadow .15s,background .15s}
.search input:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--ring);background:var(--surface)}
.search input::placeholder{color:var(--faint)}
.select-wrap{position:relative;display:flex;align-items:center}
.select-wrap select{height:34px;appearance:none;padding:0 30px 0 10px;border-radius:9px;border:1px solid var(--border);background:var(--surface-2);color:var(--text-soft);font-size:12px;outline:none;cursor:pointer}
.select-wrap .icon{position:absolute;right:9px;width:14px;height:14px;color:var(--faint);pointer-events:none}
.select-wrap select:focus{border-color:var(--accent);box-shadow:0 0 0 3px var(--ring)}
.run-row{display:flex;width:100%;align-items:center;gap:10px;padding:10px;border:1px solid transparent;border-bottom-color:var(--border);border-radius:9px;background:transparent;text-align:left;transition:background .15s,border-color .15s}
.run-row:last-child{border-bottom-color:transparent}
.run-row:hover{background:var(--surface-2);border-color:var(--border)}
.run-body{min-width:0;flex:1}
.run-top{display:flex;align-items:center;gap:7px;min-width:0}
.run-file{font-size:12.5px;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.run-time{margin-left:auto;font-size:10.5px;color:var(--faint);font-family:var(--mono);font-variant-numeric:tabular-nums;flex:none}
.run-reason{margin-top:3px;font-size:11.5px;color:var(--muted);overflow-wrap:anywhere;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.run-meta{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin-top:5px}
.run-id{font-family:var(--mono);font-size:10px;color:var(--faint);background:var(--surface-3);padding:1px 5px;border-radius:5px}
.chev{width:15px;height:15px;color:var(--faint);transition:opacity .15s,transform .15s;flex:none}
.run-row .chev{opacity:0}
.run-row:hover .chev{opacity:1;transform:translateX(1px)}
.badge{display:inline-flex;align-items:center;gap:5px;padding:2px 7px;border-radius:999px;font-size:10px;font-weight:700;letter-spacing:.02em;white-space:nowrap;text-transform:capitalize;border:1px solid transparent;flex:none}
.badge::before{content:"";width:5px;height:5px;border-radius:50%;background:currentColor;flex:none}
.badge.booked,.badge.confirmed{color:var(--ok);background:var(--ok-soft);border-color:color-mix(in srgb,var(--ok) 20%,transparent)}
.badge.held,.badge.tentative{color:var(--warn);background:var(--warn-soft);border-color:color-mix(in srgb,var(--warn) 22%,transparent)}
.badge.filed{color:var(--info);background:var(--info-soft);border-color:color-mix(in srgb,var(--info) 20%,transparent)}
.badge.replied_no_slot{color:var(--violet);background:var(--violet-soft);border-color:color-mix(in srgb,var(--violet) 20%,transparent)}
.badge.halted,.badge.failed{color:var(--danger);background:var(--danger-soft);border-color:color-mix(in srgb,var(--danger) 22%,transparent)}
.badge.duplicate,.badge.other{color:var(--muted);background:var(--slate-soft);border-color:var(--border)}
.flag{display:inline-flex;align-items:center;padding:1px 6px;border-radius:5px;font-size:9.5px;font-weight:600;line-height:1.5;color:var(--warn);background:var(--warn-soft);border:1px solid color-mix(in srgb,var(--warn) 18%,transparent);overflow-wrap:anywhere}
.flag.block{color:var(--danger);background:var(--danger-soft);border-color:color-mix(in srgb,var(--danger) 20%,transparent)}
.flag.info{color:var(--info);background:var(--info-soft);border-color:color-mix(in srgb,var(--info) 18%,transparent)}
.review-row{padding:11px 10px;border-bottom:1px solid var(--border)}
.review-row:last-child{border-bottom:0}
.review-top{display:flex;align-items:center;gap:7px;min-width:0}
.review-top .icon{width:14px;height:14px;color:var(--faint);flex:none}
.review-file{font-size:12.5px;font-weight:650;overflow-wrap:anywhere}
.review-reason{margin-top:4px;font-size:11.5px;color:var(--muted);overflow-wrap:anywhere}
.review-flags{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}
.cal-row{display:flex;align-items:center;gap:11px;padding:10px;border-bottom:1px solid var(--border)}
.cal-row:last-child{border-bottom:0}
.date-tile{display:flex;flex-direction:column;align-items:center;justify-content:center;width:42px;height:42px;border-radius:10px;background:var(--accent-soft);color:var(--accent-strong);flex:none;line-height:1}
.date-tile.held{background:var(--warn-soft);color:var(--warn)}
.date-tile.booked{background:var(--ok-soft);color:var(--ok)}
.date-day{font-size:16px;font-weight:700;font-variant-numeric:tabular-nums}
.date-mon{font-size:8.5px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;margin-top:2px}
.cal-main{min-width:0;flex:1}
.cal-summary{font-size:12.5px;font-weight:650;overflow-wrap:anywhere}
.cal-time{margin-top:3px;font-size:10.5px;color:var(--faint);font-family:var(--mono);overflow-wrap:anywhere}
.mail{border-bottom:1px solid var(--border)}
.mail:last-child{border-bottom:0}
.mail summary{display:flex;align-items:center;gap:10px;padding:10px;cursor:pointer;list-style:none;border-radius:9px}
.mail summary::-webkit-details-marker{display:none}
.mail summary:hover{background:var(--surface-2)}
.mail-icon{display:grid;place-items:center;width:30px;height:30px;border-radius:8px;background:var(--info-soft);color:var(--info);flex:none}
.mail-icon .icon{width:15px;height:15px}
.mail-main{min-width:0;flex:1}
.mail-subject{font-size:12.5px;font-weight:650;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mail-to{margin-top:2px;font-size:10.5px;color:var(--faint);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mail[open] .chev{transform:rotate(90deg)}
.mail-body{margin:0 10px 12px 50px;padding:10px;border:1px solid var(--border);border-radius:9px;background:var(--surface-2);font:11.5px/1.6 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;max-height:240px;overflow:auto;color:var(--text-soft)}
.event-list{padding:0 10px 10px}
.event-row{display:grid;grid-template-columns:64px 86px 64px minmax(0,1fr);gap:8px;align-items:start;padding:7px 8px;border-bottom:1px solid var(--border);border-radius:6px;font-size:11px}
.event-row:last-child{border-bottom:0}
.event-row:hover{background:var(--surface-2)}
.event-row.deny{background:linear-gradient(90deg,var(--danger-soft),transparent 70%);box-shadow:inset 2px 0 0 var(--danger)}
.event-time{font-family:var(--mono);color:var(--faint);font-variant-numeric:tabular-nums}
.event-run{font-family:var(--mono);color:var(--faint);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.event-detail{color:var(--text-soft);overflow-wrap:anywhere}
.type{display:inline-flex;justify-content:center;padding:1px 5px;border-radius:4px;font-size:9.5px;font-weight:700;background:var(--slate-soft);color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;justify-self:start;max-width:100%}
.type-run{color:var(--accent);background:var(--accent-soft)}
.type-policy{color:var(--warn);background:var(--warn-soft)}
.type-tool{color:var(--info);background:var(--info-soft)}
.type-step{color:var(--muted);background:var(--slate-soft)}
.type-sanitized{color:var(--violet);background:var(--violet-soft)}
.type-llm{color:var(--accent);background:var(--accent-soft)}
.type-warn{color:var(--warn);background:var(--warn-soft)}
.type-other{color:var(--muted);background:var(--slate-soft)}
.empty{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:7px;padding:28px 16px;text-align:center;color:var(--muted)}
.empty-icon{display:grid;place-items:center;width:40px;height:40px;border-radius:12px;background:var(--surface-2);border:1px dashed var(--border-strong);color:var(--faint)}
.empty-icon .icon{width:18px;height:18px}
.empty strong{font-size:12px;color:var(--text-soft);font-weight:650}
.empty span{font-size:10.5px;color:var(--faint);max-width:240px;line-height:1.45}
.main-foot{display:flex;justify-content:center;flex-wrap:wrap;gap:4px;padding:20px 0 4px;color:var(--faint);font-size:10.5px;text-align:center}
.main-foot strong{color:var(--muted);font-weight:650}
.drawer{position:fixed;inset:0 0 0 auto;margin:0;width:min(620px,100vw);max-width:100vw;height:100vh;height:100dvh;max-height:100dvh;padding:0;border:0;border-left:1px solid var(--border);background:var(--surface);color:var(--text);box-shadow:-24px 0 60px -20px rgba(0,0,0,.35);display:flex;flex-direction:column}
.drawer:not([open]){display:none}
.drawer[open]{animation:drawerIn .24s cubic-bezier(.2,.8,.2,1)}
.drawer::backdrop{background:rgba(2,6,12,.55);backdrop-filter:blur(3px)}
.drawer-head{display:flex;align-items:flex-start;justify-content:space-between;gap:14px;padding:20px 20px 14px;border-bottom:1px solid var(--border)}
.drawer-head h2{margin:3px 0 0;font-size:18px;letter-spacing:-.02em}
.drawer-head p{margin:4px 0 0;color:var(--muted);font-size:11.5px;font-family:var(--mono);overflow-wrap:anywhere}
.drawer-meta{display:flex;flex-wrap:wrap;gap:6px;padding:11px 20px;border-bottom:1px solid var(--border);background:var(--surface-2)}
.meta-chip{display:inline-flex;align-items:center;padding:3px 7px;border-radius:6px;border:1px solid var(--border);background:var(--surface);color:var(--muted);font-size:10.5px;overflow-wrap:anywhere}
.drawer-body{flex:1;overflow:auto;padding:14px 16px 20px}
.trace-count{margin:0 2px 8px;color:var(--faint);font-size:10.5px;font-family:var(--mono)}
.trace-ev{margin-bottom:8px;border:1px solid var(--border);border-radius:10px;background:var(--surface-2);overflow:hidden}
.trace-ev summary{display:flex;align-items:center;gap:8px;padding:9px 10px;cursor:pointer;list-style:none;font-size:11px}
.trace-ev summary::-webkit-details-marker{display:none}
.trace-ev summary:hover{background:var(--surface-3)}
.trace-ev .chev{margin-left:auto;transition:transform .2s}
.trace-ev[open] .chev{transform:rotate(90deg)}
.trace-ts{font-family:var(--mono);color:var(--faint);font-variant-numeric:tabular-nums}
.trace-seq{color:var(--faint);font-family:var(--mono);font-size:10px}
.trace-ev pre{margin:0;padding:10px 12px;border-top:1px solid var(--border);background:var(--surface);font:10.5px/1.55 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;max-height:300px;overflow:auto;color:var(--text-soft)}
.toasts{position:fixed;right:18px;bottom:18px;z-index:100;display:flex;flex-direction:column;gap:8px;max-width:min(360px,calc(100vw - 36px));pointer-events:none}
.toast{display:flex;align-items:flex-start;gap:9px;padding:10px 12px;border-radius:11px;border:1px solid var(--border);background:var(--surface);box-shadow:var(--shadow-lift);font-size:12px;color:var(--text-soft);animation:toastIn .22s ease;pointer-events:auto;overflow-wrap:anywhere}
.toast .icon{width:16px;height:16px;margin-top:1px;flex:none}
.toast.ok .icon{color:var(--ok)}
.toast.danger .icon{color:var(--danger)}
.toast.info .icon{color:var(--info)}
.toast.out{animation:toastOut .2s ease forwards}
@keyframes pulse{0%{box-shadow:0 0 0 0 var(--pulse-color,currentColor);opacity:1}70%{box-shadow:0 0 0 4px transparent;opacity:.72}100%{box-shadow:0 0 0 0 transparent;opacity:1}}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes drawerIn{from{transform:translateX(26px);opacity:.35}to{transform:translateX(0);opacity:1}}
@keyframes toastIn{from{transform:translateY(8px);opacity:0}to{transform:translateY(0);opacity:1}}
@keyframes toastOut{to{transform:translateY(6px);opacity:0}}
@media(prefers-reduced-motion:reduce){
  *,*::before,*::after{animation-duration:.001ms!important;animation-iteration-count:1!important;transition-duration:.001ms!important;scroll-behavior:auto!important}
}
@media(max-width:1000px){
  .app{grid-template-columns:minmax(0,1fr)}
  .sidebar{position:static;height:auto;overflow:visible;border-right:0;border-bottom:1px solid var(--border);padding:15px 20px;gap:13px;min-width:0;max-width:100%}
  .brand{padding:0}
  .agent-card{display:none}
  .nav{flex-direction:row;overflow-x:auto;gap:4px;padding-bottom:2px;scrollbar-width:none;min-width:0;max-width:100%}
  .nav::-webkit-scrollbar{display:none}
  .nav-label{display:none}
  .nav-link{white-space:nowrap;padding:7px 9px}
  .nav-count{min-width:18px}
  .sidebar-foot{display:none}
  .top-status{display:inline-flex}
  .main{padding:0 20px 24px}
  .topbar{padding:16px 0 14px}
  .grid{grid-template-columns:1fr}
  .stats{grid-template-columns:repeat(4,minmax(0,1fr))}
}
@media(max-width:760px){
  .stats{grid-template-columns:repeat(2,minmax(0,1fr))}
  .topbar{align-items:flex-start}
  .topbar-actions{width:100%;justify-content:flex-start}
  .sync-chip{margin-left:auto}
}
@media(max-width:560px){
  .main{padding:0 14px 20px}
  .topbar{padding:12px 0 10px;gap:10px}
  .topbar .eyebrow{display:none}
  .topbar h1{font-size:20px}
  .topbar p{display:none}
  .stats{gap:9px}
  .stat{padding:12px}
  .stat-value{font-size:23px}
  .stat-value.sm{font-size:17px}
  .stat-label{font-size:10.5px}
  .stat-sub{font-size:9.5px}
  .topbar-actions{gap:6px;justify-content:space-between}
  .sync-chip{display:none}
  .btn{padding:0 10px}
  .event-row{grid-template-columns:58px minmax(0,1fr);grid-template-areas:"time type" "run detail";gap:3px 8px;padding:8px}
  .event-time{grid-area:time}
  .event-row .type{grid-area:type}
  .event-run{grid-area:run}
  .event-detail{grid-area:detail}
  .mail-body{margin-left:10px}
  .drawer{width:100vw}
  .drawer-head{padding:16px 16px 12px}
  .drawer-meta{padding:10px 16px}
  .drawer-body{padding:12px 12px 18px}
}
@media(max-width:380px){
  .stats{grid-template-columns:1fr}
}
</style>
</head>
<body>
<svg class="sprite" aria-hidden="true" focusable="false">
  <symbol id="i-shield" viewBox="0 0 24 24"><path d="M12 3l7 3v5c0 4.4-2.9 7.4-7 9-4.1-1.6-7-4.6-7-9V6l7-3z"/><path d="M9 12l2 2 4-4"/></symbol>
  <symbol id="i-activity" viewBox="0 0 24 24"><path d="M3 12h4l2.5-6 5 12 2.5-6h4"/></symbol>
  <symbol id="i-calendar" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="16" rx="2"/><path d="M8 3v4M16 3v4M3 10h18"/></symbol>
  <symbol id="i-inbox" viewBox="0 0 24 24"><path d="M4 4h16v16H4z"/><path d="M4 13h4l2 3h4l2-3h4"/></symbol>
  <symbol id="i-send" viewBox="0 0 24 24"><path d="M22 2L11 13"/><path d="M22 2l-7 20-4-9-9-4 20-7z"/></symbol>
  <symbol id="i-list" viewBox="0 0 24 24"><path d="M8 6h13M8 12h13M8 18h13"/><path d="M3.5 6h.01M3.5 12h.01M3.5 18h.01"/></symbol>
  <symbol id="i-alert" viewBox="0 0 24 24"><path d="M12 3L2 21h20L12 3z"/><path d="M12 9v5M12 17h.01"/></symbol>
  <symbol id="i-check" viewBox="0 0 24 24"><path d="M20 6L9 17l-5-5"/></symbol>
  <symbol id="i-archive" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="4" rx="1"/><path d="M5 8v12h14V8M10 12h4"/></symbol>
  <symbol id="i-ban" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/></symbol>
  <symbol id="i-link" viewBox="0 0 24 24"><path d="M10 13a5 5 0 007 0l2-2a5 5 0 00-7-7l-1 1"/><path d="M14 11a5 5 0 00-7 0l-2 2a5 5 0 007 7l1-1"/></symbol>
  <symbol id="i-cpu" viewBox="0 0 24 24"><rect x="6" y="6" width="12" height="12" rx="2"/><path d="M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4"/></symbol>
  <symbol id="i-dollar" viewBox="0 0 24 24"><path d="M12 2v20"/><path d="M17 6H9.5a3.5 3.5 0 000 7h5a3.5 3.5 0 010 7H6"/></symbol>
  <symbol id="i-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></symbol>
  <symbol id="i-moon" viewBox="0 0 24 24"><path d="M21 12.8A8.5 8.5 0 1111.2 3a7 7 0 009.8 9.8z"/></symbol>
  <symbol id="i-refresh" viewBox="0 0 24 24"><path d="M20 11a8 8 0 10-2.3 5.7"/><path d="M20 4v7h-7"/></symbol>
  <symbol id="i-x" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></symbol>
  <symbol id="i-chevron-right" viewBox="0 0 24 24"><path d="M9 18l6-6-6-6"/></symbol>
  <symbol id="i-chevron-down" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></symbol>
  <symbol id="i-search" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></symbol>
  <symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></symbol>
  <symbol id="i-file" viewBox="0 0 24 24"><path d="M14 2H6v20h12V6l-4-4z"/><path d="M14 2v4h4"/></symbol>
  <symbol id="i-pause" viewBox="0 0 24 24"><path d="M8 5v14M16 5v14"/></symbol>
  <symbol id="i-play" viewBox="0 0 24 24"><path d="M7 4l13 8-13 8V4z"/></symbol>
</svg>
<div class="app">
<aside class="sidebar">
  <a class="brand" href="#overview" aria-label="Steward overview">
    <span class="brand-mark"><svg class="icon" aria-hidden="true"><use href="#i-shield"></use></svg></span>
    <span class="brand-text"><strong>Steward</strong><span>Inbox &amp; Calendar</span></span>
  </a>
  <div class="agent-card">
    <div class="agent-head"><span class="eyebrow">Agent status</span><span id="status-pill" class="status-pill neutral"><span class="dot"></span><span id="status-text">Loading</span></span></div>
    <div class="agent-meta"><span class="meta-label">Model</span><span id="llm" class="meta-value">—</span></div>
    <div class="agent-meta"><span class="meta-label">Audit chain</span><span id="audit-inline" class="meta-value">—</span></div>
    <div id="kill-reason" class="agent-reason" hidden></div>
  </div>
  <nav class="nav" aria-label="Dashboard sections">
    <div class="nav-label">Workspace</div>
    <a class="nav-link active" href="#overview" aria-current="page"><svg class="icon" aria-hidden="true"><use href="#i-activity"></use></svg><span>Overview</span></a>
    <a class="nav-link" href="#runs"><svg class="icon" aria-hidden="true"><use href="#i-list"></use></svg><span>Runs</span><span id="nav-runs" class="nav-count">0</span></a>
    <a class="nav-link" href="#review"><svg class="icon" aria-hidden="true"><use href="#i-shield"></use></svg><span>Review</span><span id="nav-review" class="nav-count">0</span></a>
    <a class="nav-link" href="#cal"><svg class="icon" aria-hidden="true"><use href="#i-calendar"></use></svg><span>Calendar</span><span id="nav-cal" class="nav-count">0</span></a>
    <a class="nav-link" href="#out"><svg class="icon" aria-hidden="true"><use href="#i-send"></use></svg><span>Outbox</span><span id="nav-out" class="nav-count">0</span></a>
    <a class="nav-link" href="#events"><svg class="icon" aria-hidden="true"><use href="#i-clock"></use></svg><span>Live events</span><span id="nav-events" class="nav-count">0</span></a>
  </nav>
  <div class="sidebar-foot">
    <div class="local-note"><svg class="icon" aria-hidden="true"><use href="#i-shield"></use></svg><span><strong>Local dashboard</strong>Bound to 127.0.0.1 · runs on this machine.</span></div>
  </div>
</aside>
<main class="main">
  <header class="topbar" id="overview">
    <div class="topbar-title">
      <div class="eyebrow">Operations · Inbox &amp; Calendar</div>
      <h1>Operations overview</h1>
      <p>Every decision the agent makes, live from the local sandbox.</p>
    </div>
    <div class="topbar-actions">
      <span id="top-status" class="status-pill top-status neutral"><span class="dot"></span><span id="top-status-text">Loading</span></span>
      <span id="sync-chip" class="sync-chip"><span class="sync-dot"></span><span id="sync-text">Connecting…</span></span>
      <button id="theme" class="icon-btn" type="button" aria-label="Switch theme" title="Switch theme"><svg class="icon moon-icon" aria-hidden="true"><use href="#i-moon"></use></svg><svg class="icon sun-icon" aria-hidden="true"><use href="#i-sun"></use></svg></button>
      <button id="refresh" class="icon-btn" type="button" aria-label="Refresh now" title="Refresh now"><svg class="icon" aria-hidden="true"><use href="#i-refresh"></use></svg></button>
      <button id="kill" class="btn btn-danger" type="button"><svg class="icon kill-pause" aria-hidden="true"><use href="#i-pause"></use></svg><svg class="icon kill-play" aria-hidden="true"><use href="#i-play"></use></svg><span id="kill-label">Kill switch</span></button>
    </div>
  </header>
  <div id="kill-banner" class="banner banner-danger" role="alert" hidden>
    <svg class="icon" aria-hidden="true"><use href="#i-alert"></use></svg>
    <div><strong>Kill switch active</strong><span id="kill-banner-text">The agent will not run until resumed.</span></div>
  </div>
  <section class="stats" id="stats" aria-label="Key metrics"></section>
  <div class="grid">
    <section class="card" id="runs">
      <div class="card-head">
        <div class="card-heading"><span class="card-icon"><svg class="icon" aria-hidden="true"><use href="#i-activity"></use></svg></span><div><h2>Recent runs</h2><p id="runs-sub">Last 30 runs</p></div></div>
        <span id="runs-count" class="count-pill">0</span>
      </div>
      <div class="run-tools">
        <label class="search"><svg class="icon" aria-hidden="true"><use href="#i-search"></use></svg><input id="run-search" type="search" placeholder="Search file or run ID…" aria-label="Search runs" autocomplete="off"></label>
        <label class="select-wrap"><select id="run-filter" aria-label="Filter runs by outcome"><option value="all">All outcomes</option></select><svg class="icon" aria-hidden="true"><use href="#i-chevron-down"></use></svg></label>
      </div>
      <div id="runs-list" class="list scroll"></div>
    </section>
    <section class="card" id="review">
      <div class="card-head">
        <div class="card-heading"><span class="card-icon"><svg class="icon" aria-hidden="true"><use href="#i-shield"></use></svg></span><div><h2>Held for review</h2><p>Nothing suspicious is answered</p></div></div>
        <span id="review-count" class="count-pill">0</span>
      </div>
      <div id="review-list" class="list scroll"></div>
      <div class="review-note"><svg class="icon" aria-hidden="true"><use href="#i-shield"></use></svg><div><strong>Human review only</strong><span>Held mail is never answered automatically.</span></div></div>
    </section>
    <section class="card" id="cal">
      <div class="card-head">
        <div class="card-heading"><span class="card-icon"><svg class="icon" aria-hidden="true"><use href="#i-calendar"></use></svg></span><div><h2>Calendar</h2><p>Tentative and confirmed meetings</p></div></div>
        <span id="cal-count" class="count-pill">0</span>
      </div>
      <div id="cal-list" class="list scroll"></div>
    </section>
    <section class="card" id="out">
      <div class="card-head">
        <div class="card-heading"><span class="card-icon"><svg class="icon" aria-hidden="true"><use href="#i-send"></use></svg></span><div><h2>Replies written</h2><p>Expand to read the outbox copy</p></div></div>
        <span id="out-count" class="count-pill">0</span>
      </div>
      <div id="out-list" class="list scroll"></div>
    </section>
  </div>
  <section class="card" id="events">
    <div class="card-head">
      <div class="card-heading"><span class="card-icon"><svg class="icon" aria-hidden="true"><use href="#i-activity"></use></svg></span><div><h2>Live events</h2><p>Newest first · auto-refresh every 2s</p></div></div>
      <span class="live-pill"><span class="pulse"></span>Live</span>
    </div>
    <div id="events-list" class="event-list scroll"></div>
  </section>
  <footer class="main-foot"><strong>Steward</strong> · local dashboard · bound to 127.0.0.1</footer>
</main>
</div>
<dialog id="trace-dialog" class="drawer" aria-labelledby="trace-title">
  <div class="drawer-head">
    <div>
      <div class="eyebrow">Audit trace</div>
      <h2 id="trace-title">Run trace</h2>
      <p id="trace-sub">Loading…</p>
    </div>
    <button id="trace-close" class="icon-btn" type="button" aria-label="Close trace"><svg class="icon" aria-hidden="true"><use href="#i-x"></use></svg></button>
  </div>
  <div id="trace-meta" class="drawer-meta"></div>
  <div id="trace-body" class="drawer-body"></div>
</dialog>
<div id="toasts" class="toasts" role="status" aria-live="polite"></div>
<script>
const $ = (id) => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
const MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const OUTCOME_ORDER = ['booked','held','filed','replied_no_slot','halted','failed','duplicate'];
const TYPE_TONE = {
  run_start:'run', run_end:'run', policy:'policy', tool:'tool', step:'step',
  sanitized:'sanitized', sender_check:'sanitized', llm_call:'llm', proposal:'llm',
  held:'warn', hold_for_review:'warn'
};
let killed = false;
let offline = false;
let loading = false;
let lastSig = '';
let traceToken = 0;
let allRuns = [];
let runQuery = '';
let runFilter = 'all';
const openMails = new Set();

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}
function icon(name, cls) {
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('class', 'icon' + (cls ? ' ' + cls : ''));
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(NS, 'use');
  use.setAttribute('href', '#i-' + name);
  svg.appendChild(use);
  return svg;
}
function clearNode(node) {
  node.replaceChildren();
}
function emptyState(o) {
  const wrap = el('div', 'empty');
  const tile = el('div', 'empty-icon');
  tile.appendChild(icon(o.icon || 'inbox'));
  wrap.append(tile, el('strong', '', o.title || 'Nothing here'), el('span', '', o.hint || ''));
  return wrap;
}
function fill(box, rows, render, empty) {
  clearNode(box);
  if (!rows.length) {
    box.appendChild(emptyState(empty));
    return;
  }
  rows.forEach((row, index) => box.appendChild(render(row, index)));
}
function prettyOutcome(value) {
  const map = {
    booked: 'Booked', held: 'Held', filed: 'Filed',
    replied_no_slot: 'No slot', halted: 'Halted', failed: 'Failed', duplicate: 'Duplicate'
  };
  return map[value] || String(value || 'other').split('_').join(' ');
}
function outcomeTone(value) {
  return OUTCOME_ORDER.indexOf(value) >= 0 ? value : 'other';
}
function flagText(value) {
  if (value && typeof value === 'object') return String(value.kind || value.detail || 'flag');
  return String(value);
}
function badge(outcome, label) {
  return el('span', 'badge ' + outcomeTone(outcome), label || prettyOutcome(outcome));
}
function statusBadge(status) {
  const value = String(status || '').toLowerCase();
  const tone = value === 'tentative' ? 'held' : (value === 'confirmed' ? 'booked' : 'other');
  const label = value ? value.charAt(0).toUpperCase() + value.slice(1) : 'Unknown';
  return el('span', 'badge ' + tone, label);
}
function typeTone(type) {
  return TYPE_TONE[type] || 'other';
}
function typeBadge(type) {
  return el('span', 'type type-' + typeTone(type), String(type || 'event'));
}
function calParts(iso) {
  const text = String(iso || '');
  if (text.length < 16 || text.charAt(4) !== '-' || text.charAt(7) !== '-' || text.charAt(10) !== 'T' || text.charAt(13) !== ':') return null;
  const year = Number(text.slice(0, 4));
  const month = Number(text.slice(5, 7));
  const day = Number(text.slice(8, 10));
  const hour = text.slice(11, 13);
  const minute = text.slice(14, 16);
  if (!year || month < 1 || month > 12 || day < 1 || day > 31) return null;
  const date = new Date(Date.UTC(year, month - 1, day));
  return {
    day: text.slice(8, 10),
    mon: MONTHS[month - 1] || '',
    time: hour + ':' + minute,
    weekday: date.toLocaleDateString('en-GB', { weekday: 'short', timeZone: 'UTC' })
  };
}
function calRange(start, end) {
  const a = calParts(start);
  const b = calParts(end);
  if (!a || !b) return String(start || '') + ' – ' + String(end || '');
  return a.weekday + ', ' + a.mon + ' ' + Number(a.day) + ' · ' + a.time + '–' + b.time + ' UTC';
}
function statCard(o) {
  const card = el('div', 'card stat tone-' + o.tone);
  const top = el('div', 'stat-top');
  const tile = el('span', 'stat-icon');
  tile.appendChild(icon(o.icon));
  top.append(tile, el('span', 'stat-label', o.label));
  card.append(top, el('div', 'stat-value' + (o.small ? ' sm' : ''), o.value));
  if (o.sub) card.appendChild(el('div', 'stat-sub', o.sub));
  return card;
}
function renderStats(s) {
  const outcomes = s.outcomes || {};
  const total = Object.keys(outcomes).reduce((sum, key) => sum + (Number(outcomes[key]) || 0), 0);
  const auditSub = s.audit_ok ? ((s.audit_events || 0) + ' chained events') : ('broken at #' + (s.audit_bad_seq == null ? '?' : s.audit_bad_seq));
  const cards = [
    { label: 'Runs', value: total, icon: 'activity', tone: 'accent', sub: 'processed messages' },
    { label: 'Booked', value: outcomes.booked || 0, icon: 'check', tone: 'ok', sub: 'tentative meetings' },
    { label: 'Held', value: outcomes.held || 0, icon: 'shield', tone: 'warn', sub: 'waiting for a human' },
    { label: 'Filed', value: outcomes.filed || 0, icon: 'archive', tone: 'info', sub: 'no action needed' },
    { label: 'Policy denials', value: s.denials || 0, icon: 'ban', tone: s.denials ? 'danger' : 'slate', sub: 'blocked by rules' },
    { label: 'Audit chain', value: s.audit_ok ? 'OK' : 'BROKEN', icon: 'link', tone: s.audit_ok ? 'ok' : 'danger', sub: auditSub, small: true },
    { label: 'Tokens', value: (s.tokens_in || 0) + ' / ' + (s.tokens_out || 0), icon: 'cpu', tone: 'violet', sub: 'input / output', small: true },
    { label: 'Cost', value: '$' + Number(s.cost || 0).toFixed(4), icon: 'dollar', tone: 'slate', sub: 'USD this session', small: true }
  ];
  $('stats').replaceChildren(...cards.map(statCard));
}
function setStatus(s) {
  killed = !!s.killed;
  const side = $('status-pill');
  side.className = 'status-pill ' + (killed ? 'bad' : 'ok');
  $('status-text').textContent = killed ? 'KILLED' : 'RUNNING';
  const top = $('top-status');
  top.className = 'status-pill top-status ' + (killed ? 'bad' : 'ok');
  $('top-status-text').textContent = killed ? 'Killed' : 'Running';
  $('llm').textContent = s.llm || '—';
  const audit = $('audit-inline');
  audit.textContent = s.audit_ok ? 'OK' : 'BROKEN';
  audit.className = 'meta-value ' + (s.audit_ok ? 'ok-text' : 'bad-text');
  const killButton = $('kill');
  killButton.className = 'btn ' + (killed ? 'btn-success' : 'btn-danger');
  $('kill-label').textContent = killed ? 'Resume agent' : 'Kill switch';
  $('kill-banner').hidden = !killed;
  $('kill-banner-text').textContent = s.kill_reason || 'The agent will not run until resumed.';
  const reason = $('kill-reason');
  reason.hidden = !killed;
  reason.textContent = killed ? ('Paused: ' + (s.kill_reason || 'manual kill switch')) : '';
  document.title = killed ? 'Steward · KILLED' : 'Steward · Operations';
}
function setSync(ok) {
  const chip = $('sync-chip');
  chip.classList.toggle('offline', !ok);
  if (ok) {
    const now = new Date().toLocaleTimeString('en-GB', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
    $('sync-text').textContent = 'Live · ' + now;
  } else {
    $('sync-text').textContent = 'Offline · retrying';
  }
}
function setOffline() {
  const side = $('status-pill');
  side.className = 'status-pill neutral';
  $('status-text').textContent = 'OFFLINE';
  const top = $('top-status');
  top.className = 'status-pill top-status neutral';
  $('top-status-text').textContent = 'Offline';
  setSync(false);
  document.title = 'Steward · Offline';
}
function setCounts(s) {
  $('nav-runs').textContent = String((s.runs || []).length);
  $('nav-review').textContent = String((s.review || []).length);
  $('nav-cal').textContent = String((s.calendar || []).length);
  $('nav-out').textContent = String((s.outbox || []).length);
  $('nav-events').textContent = String((s.events || []).length);
}
function renderRunOptions() {
  const select = $('run-filter');
  const current = select.value || 'all';
  clearNode(select);
  const all = el('option', '', 'All outcomes');
  all.value = 'all';
  select.appendChild(all);
  const present = Array.from(new Set(allRuns.map(run => run.outcome).filter(Boolean)));
  present.sort((a, b) => {
    const ai = OUTCOME_ORDER.indexOf(a);
    const bi = OUTCOME_ORDER.indexOf(b);
    return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi) || String(a).localeCompare(String(b));
  });
  present.forEach(outcome => {
    const option = el('option', '', prettyOutcome(outcome));
    option.value = outcome;
    select.appendChild(option);
  });
  const values = Array.from(select.options).map(option => option.value);
  select.value = values.indexOf(current) >= 0 ? current : 'all';
  runFilter = select.value;
}
function runRow(run) {
  const row = el('button', 'run-row');
  row.type = 'button';
  row.setAttribute('aria-label', 'Open trace for ' + (run.file || run.run_id));
  const body = el('div', 'run-body');
  const top = el('div', 'run-top');
  top.append(badge(run.outcome), el('span', 'run-file', run.file || run.run_id || 'unknown'), el('span', 'run-time', run.ts || ''));
  body.appendChild(top);
  if (run.reason) body.appendChild(el('div', 'run-reason', run.reason));
  const meta = el('div', 'run-meta');
  meta.appendChild(el('span', 'run-id', run.run_id || ''));
  (run.flags || []).forEach(flag => meta.appendChild(el('span', 'flag', flagText(flag))));
  body.appendChild(meta);
  row.append(body, icon('chevron-right', 'chev'));
  row.addEventListener('click', () => openTrace(run));
  return row;
}
function renderRuns(resetScroll) {
  const query = runQuery.trim().toLowerCase();
  const rows = allRuns.filter(run => {
    if (runFilter !== 'all' && run.outcome !== runFilter) return false;
    if (!query) return true;
    const haystack = [run.file, run.run_id, run.reason].concat(run.flags || []).map(flagText).join(' ').toLowerCase();
    return haystack.indexOf(query) >= 0;
  });
  $('runs-count').textContent = String(allRuns.length);
  $('runs-sub').textContent = rows.length === allRuns.length ? 'Last 30 runs' : rows.length + ' of ' + allRuns.length + ' runs';
  fill($('runs-list'), rows, runRow, {
    icon: 'activity',
    title: allRuns.length ? 'No matching runs' : 'No runs yet',
    hint: allRuns.length ? 'Try a different search or outcome filter.' : 'Run: steward demo-seed to create a sample inbox.'
  });
  if (resetScroll) $('runs-list').scrollTop = 0;
}
function renderReview(rows) {
  $('review-count').textContent = String(rows.length);
  fill($('review-list'), rows, item => {
    const row = el('div', 'review-row');
    const top = el('div', 'review-top');
    top.append(icon('file'), el('span', 'review-file', item.file || item.run_id || 'Held message'));
    row.append(top, el('div', 'review-reason', item.reason || 'No reason recorded.'));
    const flags = el('div', 'review-flags');
    (item.flags || []).forEach(flag => {
      const isObject = flag && typeof flag === 'object';
      const severity = isObject ? String(flag.severity || 'warn') : 'warn';
      const tone = severity === 'block' ? 'block' : (severity === 'warn' ? 'warn' : 'info');
      const label = isObject ? String(flag.kind || 'flag') : String(flag);
      flags.appendChild(el('span', 'flag ' + tone, label));
    });
    if (flags.childElementCount) row.appendChild(flags);
    return row;
  }, {
    icon: 'shield',
    title: 'Nothing held for review',
    hint: 'Suspicious or unverifiable mail will appear here instead of being answered.'
  });
}
function renderCalendar(rows) {
  $('cal-count').textContent = String(rows.length);
  fill($('cal-list'), rows, item => {
    const row = el('div', 'cal-row');
    const parts = calParts(item.start) || { day: '--', mon: '---' };
    const tile = el('div', 'date-tile');
    tile.append(el('span', 'date-day', parts.day), el('span', 'date-mon', parts.mon));
    const status = String(item.status || '').toUpperCase();
    if (status === 'TENTATIVE') tile.classList.add('held');
    else if (status === 'CONFIRMED') tile.classList.add('booked');
    const main = el('div', 'cal-main');
    main.append(el('div', 'cal-summary', item.summary || 'Untitled event'), el('div', 'cal-time', calRange(item.start, item.end)));
    row.append(tile, main, statusBadge(item.status));
    return row;
  }, {
    icon: 'calendar',
    title: 'Calendar is empty',
    hint: 'Booked and tentative meetings will show up here.'
  });
}
function mailKey(mail) {
  return String(mail.to || '') + '|' + String(mail.subject || '');
}
function renderOutbox(rows) {
  $('out-count').textContent = String(rows.length);
  const list = $('out-list');
  clearNode(list);
  const currentKeys = new Set(rows.map(mailKey));
  Array.from(openMails).forEach(key => { if (!currentKeys.has(key)) openMails.delete(key); });
  if (!rows.length) {
    list.appendChild(emptyState({
      icon: 'send',
      title: 'No replies yet',
      hint: 'Templated replies are written to the outbox and appear here.'
    }));
    return;
  }
  rows.forEach(mail => {
    const key = mailKey(mail);
    const details = document.createElement('details');
    details.className = 'mail';
    details.open = openMails.has(key);
    const summary = document.createElement('summary');
    const iconBox = el('span', 'mail-icon');
    iconBox.appendChild(icon('send'));
    const main = el('div', 'mail-main');
    main.append(el('div', 'mail-subject', mail.subject || '(no subject)'), el('div', 'mail-to', 'To: ' + (mail.to || 'unknown')));
    summary.append(iconBox, main, icon('chevron-right', 'chev'));
    details.append(summary, el('pre', 'mail-body', mail.body || ''));
    details.addEventListener('toggle', () => {
      if (details.open) openMails.add(key);
      else openMails.delete(key);
    });
    list.appendChild(details);
  });
}
function renderEvents(rows) {
  fill($('events-list'), rows, event => {
    const row = el('div', 'event-row');
    if (event.type === 'policy' && String(event.detail || '').indexOf('DENY') >= 0) row.classList.add('deny');
    row.append(
      el('span', 'event-time', event.ts || ''),
      typeBadge(event.type),
      el('span', 'event-run', event.run || ''),
      el('span', 'event-detail', event.detail || '—')
    );
    return row;
  }, {
    icon: 'activity',
    title: 'No events yet',
    hint: 'Audit events will stream here as the agent works.'
  });
}
function renderData(s) {
  const scrollNodes = Array.from(document.querySelectorAll('.scroll'));
  const scrollPositions = scrollNodes.map(node => node.scrollTop);
  renderStats(s);
  allRuns = s.runs || [];
  renderRunOptions();
  renderRuns(false);
  renderReview(s.review || []);
  renderCalendar(s.calendar || []);
  renderOutbox(s.outbox || []);
  renderEvents(s.events || []);
  scrollNodes.forEach((node, index) => { node.scrollTop = scrollPositions[index]; });
}
function openTrace(run) {
  const token = ++traceToken;
  const dialog = $('trace-dialog');
  $('trace-title').textContent = 'Run trace';
  $('trace-sub').textContent = (run.file || run.run_id) + ' · ' + (run.ts || '');
  const meta = $('trace-meta');
  clearNode(meta);
  meta.append(
    badge(run.outcome),
    el('span', 'meta-chip', 'run ' + (run.run_id || '')),
    el('span', 'meta-chip', run.reason || 'No reason recorded')
  );
  const body = $('trace-body');
  clearNode(body);
  body.appendChild(emptyState({ icon: 'clock', title: 'Loading trace…', hint: 'Reading the audit chain.' }));
  if (typeof dialog.showModal === 'function') {
    if (!dialog.open) dialog.showModal();
  } else {
    dialog.setAttribute('open', '');
  }
  fetch('/api/run/' + encodeURIComponent(run.run_id || ''))
    .then(response => {
      if (!response.ok) throw new Error('HTTP ' + response.status);
      return response.json();
    })
    .then(events => { if (token === traceToken) renderTrace(events); })
    .catch(() => {
      if (token !== traceToken) return;
      clearNode(body);
      body.appendChild(emptyState({ icon: 'alert', title: 'Could not load trace', hint: 'The audit endpoint did not respond. Close this panel and try again.' }));
      showToast('Could not load run trace', 'danger');
    });
}
function renderTrace(events) {
  const body = $('trace-body');
  clearNode(body);
  if (!events.length) {
    body.appendChild(emptyState({ icon: 'file', title: 'No events in this run', hint: 'The audit chain has no entries for this run ID.' }));
    return;
  }
  body.appendChild(el('div', 'trace-count', events.length + ' events'));
  events.forEach((event, index) => {
    const details = document.createElement('details');
    details.className = 'trace-ev';
    const summary = document.createElement('summary');
    summary.append(
      el('span', 'trace-ts', event.ts || ''),
      typeBadge(event.type),
      el('span', 'trace-seq', '#' + (index + 1)),
      icon('chevron-right', 'chev')
    );
    details.append(summary, el('pre', '', JSON.stringify(event.data == null ? {} : event.data, null, 2)));
    body.appendChild(details);
  });
}
function closeTrace() {
  traceToken += 1;
  const dialog = $('trace-dialog');
  if (dialog.open && typeof dialog.close === 'function') dialog.close();
  else dialog.removeAttribute('open');
}
function showToast(message, tone) {
  const box = $('toasts');
  const toast = el('div', 'toast ' + (tone || 'info'));
  const iconName = tone === 'danger' ? 'alert' : (tone === 'ok' ? 'check' : 'activity');
  toast.append(icon(iconName), el('span', '', message));
  box.appendChild(toast);
  setTimeout(() => {
    toast.classList.add('out');
    setTimeout(() => toast.remove(), 220);
  }, 3200);
}
function syncTheme() {
  const dark = document.documentElement.getAttribute('data-theme') === 'dark';
  const button = $('theme');
  button.setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
  button.setAttribute('title', dark ? 'Switch to light theme' : 'Switch to dark theme');
}
function toggleTheme() {
  const root = document.documentElement;
  const next = root.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
  root.setAttribute('data-theme', next);
  try { localStorage.setItem('steward-theme', next); } catch (error) {}
  syncTheme();
  showToast(next === 'dark' ? 'Dark theme enabled' : 'Light theme enabled', 'info');
}
function setupNav() {
  const links = Array.from(document.querySelectorAll('.nav-link'));
  links.forEach(link => {
    link.addEventListener('click', () => {
      links.forEach(other => {
        other.classList.remove('active');
        other.removeAttribute('aria-current');
      });
      link.classList.add('active');
      link.setAttribute('aria-current', 'page');
    });
  });
}
async function load(manual) {
  if (loading) return;
  loading = true;
  const refreshButton = $('refresh');
  if (manual) refreshButton.classList.add('spinning');
  try {
    const response = await fetch('/api/state', { cache: 'no-store' });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    const state = await response.json();
    if (offline) {
      offline = false;
      showToast('Connection restored', 'ok');
    }
    setSync(true);
    setStatus(state);
    setCounts(state);
    const signature = JSON.stringify(state);
    if (signature !== lastSig) {
      lastSig = signature;
      renderData(state);
    }
    if (manual) showToast('Dashboard refreshed', 'ok');
  } catch (error) {
    const wasOffline = offline;
    offline = true;
    setOffline();
    if (manual || !wasOffline) showToast('Dashboard is offline. Retrying…', 'danger');
  } finally {
    loading = false;
    if (manual) setTimeout(() => refreshButton.classList.remove('spinning'), 350);
  }
}
async function toggleKill() {
  const button = $('kill');
  if (button.disabled) return;
  button.disabled = true;
  try {
    const response = await fetch(killed ? '/api/resume' : '/api/kill', {
      method: 'POST',
      headers: { 'X-Steward': '1' }
    });
    if (!response.ok) throw new Error('HTTP ' + response.status);
    showToast(killed ? 'Agent resumed' : 'Kill switch engaged', killed ? 'ok' : 'danger');
    await load(false);
  } catch (error) {
    showToast('Could not change the kill switch', 'danger');
  } finally {
    button.disabled = false;
  }
}
$('theme').addEventListener('click', toggleTheme);
$('refresh').addEventListener('click', () => load(true));
$('kill').addEventListener('click', toggleKill);
$('run-search').addEventListener('input', event => {
  runQuery = event.target.value;
  renderRuns(true);
});
$('run-filter').addEventListener('change', event => {
  runFilter = event.target.value;
  renderRuns(true);
});
$('trace-close').addEventListener('click', closeTrace);
$('trace-dialog').addEventListener('click', event => {
  if (event.target === $('trace-dialog')) closeTrace();
});
syncTheme();
setupNav();
load(false);
setInterval(() => load(false), 2000);
try {
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  if (media.addEventListener) {
    media.addEventListener('change', event => {
      let savedTheme = null;
      try { savedTheme = localStorage.getItem('steward-theme'); } catch (error) {}
      if (savedTheme !== 'light' && savedTheme !== 'dark') {
        document.documentElement.setAttribute('data-theme', event.matches ? 'dark' : 'light');
        syncTheme();
      }
    });
  }
} catch (error) {}
</script>
</body>
</html>
"""
