"""Pydantic request schemas for the dashboard API (strict: unknown fields rejected)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LoginIn(StrictModel):
    email: str = Field(min_length=3, max_length=300)
    password: str = Field(min_length=1, max_length=512)


class SignupIn(StrictModel):
    email: str = Field(min_length=3, max_length=300)
    password: str = Field(min_length=8, max_length=256)
    name: str | None = Field(default=None, max_length=200)


class AgentKillIn(StrictModel):
    reason: str | None = Field(default=None, max_length=200)


class KillSwitchIn(StrictModel):
    active: bool
    reason: str | None = Field(default=None, max_length=200)


class IngestIn(StrictModel):
    content: str | None = Field(default=None, max_length=2_100_000)
    content_base64: str | None = Field(default=None, max_length=2_800_000)
    filename: str = Field(default="message.eml", max_length=200)
    process_now: bool = False

    @model_validator(mode="after")
    def _one_content(self) -> "IngestIn":
        has_text = self.content is not None
        has_b64 = self.content_base64 is not None
        if has_text == has_b64:
            raise ValueError("provide exactly one of content or content_base64")
        return self


class ProcessIn(StrictModel):
    force: bool = False


class ReviewActionIn(StrictModel):
    note: str | None = Field(default=None, max_length=2000)


class ReviewCommentIn(StrictModel):
    note: str = Field(min_length=1, max_length=2000)


class ReviewModifyIn(StrictModel):
    note: str | None = Field(default=None, max_length=2000)
    reply_body: str | None = Field(default=None, max_length=8000)
    slot_start: datetime | None = None
    slot_end: datetime | None = None


class ReviewEscalateIn(StrictModel):
    note: str | None = Field(default=None, max_length=2000)


CalendarStatus = Literal["TENTATIVE", "CONFIRMED", "CANCELLED"]


class CalendarCreateIn(StrictModel):
    summary: str = Field(min_length=1, max_length=300)
    start: datetime
    end: datetime
    status: CalendarStatus = "TENTATIVE"
    rrule: str | None = Field(default=None, max_length=400)


class CalendarUpdateIn(StrictModel):
    summary: str | None = Field(default=None, min_length=1, max_length=300)
    start: datetime | None = None
    end: datetime | None = None
    status: CalendarStatus | None = None
    rrule: str | None = Field(default=None, max_length=400)


class SettingsIn(StrictModel):
    settings: dict[str, Any]


class UserCreateIn(StrictModel):
    email: str = Field(min_length=3, max_length=300)
    password: str = Field(min_length=8, max_length=256)
    name: str | None = Field(default=None, max_length=200)
    role: Literal["viewer", "operator", "admin"] = "operator"


class UserUpdateIn(StrictModel):
    name: str | None = Field(default=None, max_length=200)
    password: str | None = Field(default=None, min_length=8, max_length=256)
    role: Literal["viewer", "operator", "admin"] | None = None
    active: bool | None = None


class QueueJobIn(StrictModel):
    job_id: str = Field(min_length=1, max_length=120)
