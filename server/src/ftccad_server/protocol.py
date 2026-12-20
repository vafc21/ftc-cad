"""Messages between the app on a laptop and this server (JSON over a WebSocket).

The app writes the same messages in TypeScript and tests them against the files in
protocol/fixtures. All sizes are millimetres.
"""
from __future__ import annotations

import json
import re
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, FiniteFloat, TypeAdapter, ValidationError, model_validator

_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def clean_text(text: str) -> str:
    """Half an emoji cannot be written out as UTF-8; it becomes U+FFFD."""
    return text if text.isascii() else _LONE_SURROGATE.sub("\ufffd", text)


Text = Annotated[str, AfterValidator(clean_text)]   # every string field of every message
UUID4 = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
Uuid4 = Annotated[str, Field(pattern=UUID4)]
Vec3 = Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]

Effort = Literal["medium", "high", "max"]
View = Literal["iso", "front", "top", "right"]
# checking: the job waits for a reading of its plan, to know whether FTC CAD's share lets it start
JobState = Literal["queued", "checking", "running", "waiting_laptop", "done", "failed", "stopped"]
ToolName = Literal["run_design", "take_pictures"]
Window = Literal["session", "day", "week", "month", "other"]   # of a plan's usage limit
Position = Literal["none", "builder", "lead", "mentor"]   # low to high, as people.POSITIONS


class _Model(BaseModel):
    # Strict: no "1" for true, no 3 for "3". Unknown fields are dropped.
    model_config = ConfigDict(strict=True, extra="ignore")


# ---- what a run of a design measured (see engine measure.py) ----

class PartReport(_Model):
    name: Text
    size: Vec3
    volume: FiniteFloat
    valid: bool


class HoleReport(_Model):
    part: Text
    diameter: FiniteFloat
    center: Vec3
    axis: Vec3
    depth: FiniteFloat


class Report(_Model):
    sizes: dict[Text, FiniteFloat]
    total_size: Vec3
    parts: list[PartReport]
    holes: list[HoleReport]
    poses: list[Text]
    connections: int


class Picture(_Model):
    view: View
    png_base64: Text


class ToolError(_Model):
    kind: Annotated[Text, Field(max_length=40)]   # limit after the cleaning, not before
    message: Text
    line: int | None = None


class Refusal(_Model):
    """Why a job may not start, in a fixed form for the app to write in its own words.
    share_used: FTC CAD has used its share of `window` (for all models when `model` is None);
    without a window the share is 0. share_unknown: the plan's usage can't be read now."""
    kind: Literal["share_used", "share_unknown"]
    cli: Literal["claude", "codex"]
    share: int = Field(ge=0, le=100)
    window: Window | None = None
    model: Text | None = None
    used: int | None = Field(default=None, ge=0)
    resets_at: Text | None = None   # UTC, ISO 8601; None: the window does not start again by time


# ---- app to server ----

class JobStart(_Model):
    type: Literal["job.start"] = "job.start"
    project_id: Uuid4
    base_version: int = Field(ge=1)
    message: Text
    model: Text
    effort: Effort


class JobStop(_Model):
    type: Literal["job.stop"] = "job.stop"
    job_id: Uuid4


class JobDismiss(_Model):
    """This laptop has dealt with a finished job (undone, or read and closed): don't send it again."""
    type: Literal["job.dismiss"] = "job.dismiss"
    job_id: Uuid4


class ToolResult(_Model):
    type: Literal["tool.result"] = "tool.result"
    call_id: Uuid4
    ok: bool
    report: Report | None = None
    pictures: list[Picture] | None = Field(default=None, min_length=1)
    error: ToolError | None = None

    @model_validator(mode="after")
    def _consistent(self) -> ToolResult:
        if self.ok:
            if self.error is not None or (self.report is None) == (self.pictures is None):
                raise ValueError("an ok result has a report or pictures, and no error")
        elif self.error is None or self.report is not None or self.pictures is not None:
            raise ValueError("a failed result has an error and nothing else")
        return self


# ---- server to app ----

class JobStateMsg(_Model):
    """refusal: the job ended `failed` without starting, at FTC CAD's share; `reason` says it in words."""
    type: Literal["job.state"] = "job.state"
    job_id: Uuid4
    project_id: Uuid4
    state: JobState
    reason: Text | None = None
    refusal: Refusal | None = None


class JobText(_Model):
    """reset=True: this is the whole text so far, replace what you have."""
    type: Literal["job.text"] = "job.text"
    job_id: Uuid4
    text: Text
    reset: bool = False


MAX_HELPER_TASK = 200     # characters of a helper's task
MAX_HELPER_TEXT = 4000    # characters of a helper's text: its last ones
MAX_HELPER_TOOLS = 100    # tool lines of a helper: its last ones


class JobHelper(_Model):
    """A helper the AI started inside a job, as it is now: the whole of it each time, so a newer message with the
    same number replaces the older one. `tools`: our tools it called, in order, by their short names."""
    type: Literal["job.helper"] = "job.helper"
    job_id: Uuid4
    number: int = Field(ge=1)
    task: Annotated[Text, Field(max_length=MAX_HELPER_TASK)]
    state: Literal["working", "done"]
    tools: Annotated[list[Annotated[Text, Field(max_length=40)]], Field(max_length=MAX_HELPER_TOOLS)]
    text: Annotated[Text, Field(max_length=MAX_HELPER_TEXT)]


class ToolCall(_Model):
    type: Literal["tool.call"] = "tool.call"
    call_id: Uuid4
    job_id: Uuid4
    project_id: Uuid4
    tool: ToolName
    source: Text


class JobProposal(_Model):
    type: Literal["job.proposal"] = "job.proposal"
    job_id: Uuid4
    project_id: Uuid4
    base_version: int = Field(ge=1)
    source: Text
    report: Report


class ErrorMsg(_Model):
    """refusal: a job was not started at FTC CAD's share; `message` says it in words."""
    type: Literal["error"] = "error"
    message: Text
    refusal: Refusal | None = None


class MeMsg(_Model):
    """Who this laptop is for now: sent when the connection opens and again whenever it changes (a new
    position, name, AI switch or owner mark), so the app's buttons follow without a restart."""
    type: Literal["me"] = "me"
    person_id: Uuid4
    name: Text
    position: Position
    ai: bool
    is_owner: bool
    laptop_name: Text


ClientMessage = Annotated[JobStart | JobStop | JobDismiss | ToolResult, Field(discriminator="type")]
ServerMessage = Annotated[
    JobStateMsg | JobText | JobHelper | ToolCall | JobProposal | ErrorMsg | MeMsg, Field(discriminator="type")
]

_client = TypeAdapter(ClientMessage)
_server = TypeAdapter(ServerMessage)


MAX_BAD_MESSAGE = 200


class BadMessage(Exception):
    """The text is not a valid message. The message is short and plain."""


def parse_client(text: str) -> ClientMessage:
    try:
        data = json.loads(text)   # not validate_json: that refuses half an emoji, which we clean instead
    except (ValueError, RecursionError):
        raise BadMessage("That is not valid JSON.") from None
    try:
        return _client.validate_python(data)
    except ValidationError as error:
        first = error.errors()[0]
        where = ".".join(str(p) for p in first["loc"][1:])  # [0] is the message type
        text = f"Bad message: {where}." if where else "Bad message."
        raise BadMessage(text[:MAX_BAD_MESSAGE]) from None


def parse_server(text: str) -> ServerMessage:
    """For tests and tools; the server itself only builds these."""
    return _server.validate_python(json.loads(text))


def dump(message: ClientMessage | ServerMessage) -> str:
    """JSON text; fields that are None are left out."""
    return message.model_dump_json(exclude_none=True)
