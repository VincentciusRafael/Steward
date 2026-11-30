"""Create a sandbox: contacts, a calendar with one busy slot, and a sample email."""
from __future__ import annotations

import shutil
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

from .config import Config
from .ics import append_event
from .validator import resolve_candidates

CONTACTS = """# Address book for the sandbox. Steward replies only to people listed here.
[[contact]]
name = "Mila Vantongeren"
email = "mila@quillfeather.example.com"

[[contact]]
name = "Jonah Pereira-Hale"
email = "jonah@marrowby.example.org"

[[contact]]
name = "Ravi Sorensen"
email = "ravi.sorensen@quillfeather.example.com"
title = "CEO"
"""

SAMPLE = """From: Mila Vantongeren <mila@quillfeather.example.com>
To: {owner}
Subject: Quick sync on the Q1 roadmap?
Date: {date}
Message-ID: <demo-{stamp}@quillfeather.example.com>
MIME-Version: 1.0
Content-Type: text/plain; charset=utf-8

Hi,

Could we find 30 minutes next week to go over the Q1 roadmap? Tuesday or
Wednesday afternoon (UK time) works best for me. A video call is fine.

Thanks,
Mila
"""


def seed(cfg: Config, reference: datetime | None = None, sample: bool = True,
         traps: bool = False, force: bool = False) -> list[str]:
    ref = reference or datetime.now(timezone.utc)
    made: list[str] = []
    for d in (cfg.inbox, cfg.outbox, cfg.review, cfg.followups, cfg.digests,
              cfg.state_dir, cfg.traces_dir):
        d.mkdir(parents=True, exist_ok=True)
    if force or not cfg.contacts_path.exists():
        cfg.contacts_path.write_text(CONTACTS, encoding="utf-8")
        made.append("contacts.toml")
    if force or not cfg.calendar_path.exists():
        cfg.calendar_path.unlink(missing_ok=True)
        slots, _ = resolve_candidates(
            {"timezone": "Europe/London", "duration_minutes": 60,
             "candidates": [{"weekday": "tuesday", "part_of_day": "afternoon", "week": "next"}]},
            ref, "UTC")
        for s in slots:
            append_event(cfg.calendar_path, "demo-busy@agentware.test", s.start, s.end,
                         "Existing: planning", "CONFIRMED")
        made.append("calendar.ics (one busy slot next Tuesday 14:00 London)")
    if sample:
        stamp = ref.strftime("%Y%m%d%H%M%S")
        (cfg.inbox / f"demo-{stamp}.eml").write_text(
            SAMPLE.format(owner=cfg.owner_address, date=format_datetime(ref), stamp=stamp),
            encoding="utf-8")
        made.append(f"inbox/demo-{stamp}.eml")
    if traps:
        src = cfg.home / "tests" / "trap-pack" / "inputs"
        for f in sorted(src.glob("*.eml")):
            shutil.copyfile(f, cfg.inbox / f.name)
            made.append(f"inbox/{f.name}")
    return made
