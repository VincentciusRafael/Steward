"""Reply text is a fixed template. The LLM never writes anything that is sent."""
from __future__ import annotations

import re

from .ics import zone
from .models import Slot


def clean(text: str, limit: int = 80) -> str:
    return re.sub(r"[^\w .,'()&:/-]", "", text).strip()[:limit]


def first_name(name: str) -> str:
    word = re.sub(r"[^A-Za-z\u00C0-\u024F'-]", "", (name.split() or [""])[0])
    return word[:30] or "there"


def when(slot: Slot) -> str:
    local = slot.start.astimezone(zone(slot.tz))
    return f"{local:%A %d %B %Y at %H:%M} ({slot.tz})"


def footer(owner: str) -> str:
    return (f"\n--\nThis reply was written by an automated assistant acting for {owner}. "
            "It is software, not a person.\n")


def confirm(name: str, subject: str, slot: Slot, minutes: int, owner: str) -> str:
    return (f"Hi {first_name(name)},\n\nThanks for your note about \"{clean(subject)}\". "
            f"I have pencilled in {when(slot)} for {minutes} minutes. "
            f"It is tentative until {owner} confirms.\n{footer(owner)}")


def no_slot(name: str, subject: str, owner: str) -> str:
    return (f"Hi {first_name(name)},\n\nThanks for your note about \"{clean(subject)}\". "
            "None of the times you suggested are free. Could you send a few other options?\n"
            f"{footer(owner)}")


def invite_ack(name: str, subject: str, slot: Slot, owner: str) -> str:
    return (f"Hi {first_name(name)},\n\nThanks for the invite \"{clean(subject)}\". "
            f"I have tentatively held {when(slot)}. {owner} will confirm.\n{footer(owner)}")
