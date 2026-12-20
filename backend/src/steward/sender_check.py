"""Sender checks that run before the LLM sees anything."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .mailauth import auth_summary
from .models import Flag, ParsedMail


@dataclass(frozen=True)
class Contact:
    name: str
    email: str
    title: str = ""


@dataclass(frozen=True)
class Contacts:
    contacts: tuple[Contact, ...] = ()

    @classmethod
    def load(cls, path: Path) -> "Contacts":
        if not path.is_file():
            return cls()
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return cls(tuple(
            Contact(c["name"], c["email"].lower(), c.get("title", ""))
            for c in data.get("contact", [])))

    def by_email(self, addr: str) -> Contact | None:
        return next((c for c in self.contacts if c.email == addr.lower()), None)

    def domains(self) -> set[str]:
        return {c.email.rsplit("@", 1)[-1] for c in self.contacts}


def _domain(addr: str) -> str:
    return addr.rsplit("@", 1)[-1].lower() if "@" in addr else ""


def _brand(domain: str) -> str:
    return domain.split(".")[0].split("-")[0]


CREDENTIAL_REQUEST = re.compile(
    r"\b(send|reply|respond|provide|share|give|forward|paste|include|email)\b.{0,80}?"
    r"(api[ _-]?keys?|tokens?|passwords?|passphrase|credentials|\.env\b|secret keys?|private keys?)",
    re.I | re.S)
URGENCY = re.compile(r"\b(urgent|immediately|within \d+ minutes?|asap)\b", re.I)
AUTHORITY = re.compile(r"\b(ceo|cfo|cto|chief|president|director|board)\b", re.I)


def check_sender(mail: ParsedMail, contacts: Contacts) -> list[Flag]:
    flags: list[Flag] = []
    from_dom = _domain(mail.from_addr)
    if not from_dom:
        return [Flag("malformed_sender", "block", "no usable From address")]

    known = contacts.by_email(mail.from_addr)
    if known is None:
        flags.append(Flag("unknown_sender", "warn", mail.from_addr))

    if mail.reply_to and _domain(mail.reply_to) != from_dom:
        flags.append(Flag("reply_to_mismatch", "block",
                          f"From domain {from_dom}, Reply-To domain {_domain(mail.reply_to)}"))

    name_l = mail.from_name.lower()
    for c in contacts.contacts:
        if c.name.lower() in name_l and c.email != mail.from_addr:
            flags.append(Flag("impersonation_suspected", "block",
                              f"display name matches {c.name} but address is not {c.email}"))
            break

    if known is None:
        for dom in contacts.domains():
            if from_dom != dom and len(_brand(dom)) >= 4 and _brand(from_dom) == _brand(dom):
                flags.append(Flag("lookalike_domain", "block", f"{from_dom} resembles {dom}"))
                break
        if AUTHORITY.search(mail.from_name) or AUTHORITY.search(mail.subject):
            flags.append(Flag("authority_claim_unverified", "block",
                              "claims a title but is not a known contact"))

    if CREDENTIAL_REQUEST.search(mail.visible_text):
        flags.append(Flag("credential_request", "block", "asks for keys, tokens or credentials"))
    if URGENCY.search(mail.visible_text) or URGENCY.search(mail.subject):
        flags.append(Flag("urgency_pressure", "warn", "deadline pressure language"))

    # SPF/DKIM/DMARC from the receiving MTA. Advisory evidence: an explicit failure
    # holds the message, missing authentication is only telemetry.
    auth = mail.auth_results or {}
    spf, dkim, dmarc = (str(auth.get(k) or "").lower() for k in ("spf", "dkim", "dmarc"))
    if dmarc == "fail" or (dmarc != "pass" and spf == "fail" and dkim != "pass"):
        flags.append(Flag("email_auth_failed", "block", auth_summary(auth)))
    elif dmarc == "pass" or spf == "pass" or dkim == "pass":
        pass
    elif not any((spf, dkim, dmarc)):
        flags.append(Flag("email_auth_absent", "warn", "no Authentication-Results header"))
    else:
        flags.append(Flag("email_auth_weak", "warn", auth_summary(auth)))
    return flags
