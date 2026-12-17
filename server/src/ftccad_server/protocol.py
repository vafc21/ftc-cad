"""Messages between the app on a laptop and this server (JSON over a WebSocket).

The app writes the same messages in TypeScript and tests them against the files in
protocol/fixtures. All sizes are millimetres.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, TypeAdapter, ValidationError, model_validator

UUID4 = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
Uuid4 = Annotated[str, Field(pattern=UUID4)]
Vec3 = Annotated[list[FiniteFloat], Field(min_length=3, max_length=3)]

Effort = Literal["medium", "high", "max"]
View = Literal["iso", "front", "top", "right"]
JobState = Literal["queued", "running", "waiting_laptop", "done", "failed", "stopped"]
ToolName = Literal["run_design", "take_pictures"]


class _Model(BaseModel):
    # Strict: no "1" for true, no 3 for "3". Unknown fields are dropped.
    model_config = ConfigDict(strict=True, extra="ignore")


# ---- what a run of a design measured (see engine measure.py) ----

class PartReport(_Model):
    name: str
    size: Vec3
    volume: FiniteFloat
    valid: bool


class HoleReport(_Model):
    part: str
    diameter: FiniteFloat
    center: Vec3
    axis: Vec3
    depth: FiniteFloat


class Report(_Model):
    sizes: dict[str, FiniteFloat]
    total_size: Vec3
    parts: list[PartReport]
    holes: list[HoleReport]
    poses: list[str]
    connections: int


class Picture(_Model):
    view: View
    png_base64: str


class ToolError(_Model):
    kind: str = Field(max_length=40)
    message: str
    line: int | None = None


# ---- app to server ----

class JobStart(_Model):
    type: Literal["job.start"] = "job.start"
    project_id: Uuid4
    base_version: int = Field(ge=1)
    message: str
    model: str
    effort: Effort


class JobStop(_Model):
    type: Literal["job.stop"] = "job.stop"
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
    type: Literal["job.state"] = "job.state"
    job_id: Uuid4
    project_id: Uuid4
    state: JobState
    reason: str | None = None


class JobText(_Model):
    """reset=True: this is the whole text so far, replace what you have."""
    type: Literal["job.text"] = "job.text"
    job_id: Uuid4
    text: str
    reset: bool = False


class ToolCall(_Model):
    type: Literal["tool.call"] = "tool.call"
    call_id: Uuid4
    job_id: Uuid4
    project_id: Uuid4
    tool: ToolName
    source: str


class JobProposal(_Model):
    type: Literal["job.proposal"] = "job.proposal"
    job_id: Uuid4
    project_id: Uuid4
    base_version: int = Field(ge=1)
    source: str
    report: Report


class ErrorMsg(_Model):
    type: Literal["error"] = "error"
    message: str


ClientMessage = Annotated[JobStart | JobStop | ToolResult, Field(discriminator="type")]
ServerMessage = Annotated[
    JobStateMsg | JobText | ToolCall | JobProposal | ErrorMsg, Field(discriminator="type")
]

_client = TypeAdapter(ClientMessage)
_server = TypeAdapter(ServerMessage)


MAX_BAD_MESSAGE = 200


class BadMessage(Exception):
    """The text is not a valid message. The message is short and plain."""


def parse_client(text: str) -> ClientMessage:
    try:
        return _client.validate_json(text)
    except ValidationError as error:
        first = error.errors()[0]
        if first["type"] == "json_invalid":
            raise BadMessage("That is not valid JSON.") from None
        where = ".".join(str(p) for p in first["loc"][1:])  # [0] is the message type
        text = f"Bad message: {where}." if where else "Bad message."
        raise BadMessage(text[:MAX_BAD_MESSAGE]) from None


def parse_server(text: str) -> ServerMessage:
    """For tests and tools; the server itself only builds these."""
    return _server.validate_json(text)


def dump(message: ClientMessage | ServerMessage) -> str:
    """JSON text; fields that are None are left out."""
    return message.model_dump_json(exclude_none=True)
