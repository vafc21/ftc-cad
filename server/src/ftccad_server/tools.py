"""The four CAD tools the AI gets, as an MCP server on 127.0.0.1.

The AI program (Claude Code or Codex, started by Task 8) can use nothing but these tools.
Reading and writing the draft happens here; running the design and taking pictures need
geometry, so they go to the laptop through the hub. Each job gets its own one-time token,
and the token decides which job a request belongs to.

Everything runs on one asyncio event loop; nothing here is safe to call from another thread.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hmac
import json
import logging
import secrets
from collections import Counter
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field

from mcp.server.mcpserver import MCPServer
from mcp.types import ContentBlock, ImageContent, TextContent
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from .hub import Hub, LaptopGone
from .protocol import ToolError, ToolName, ToolResult, clean_text

MAX_SOURCE = 200_000          # characters in a draft
MAX_REPORT = 30_000           # characters of a report for the AI, whose programs cut or refuse long answers
MOST_KEPT = 200               # entries of each list in a shortened report; fewer if it is still too long
VIEWS = ("iso", "front", "top", "right")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"

SHORTENED = ("This report was too long for you, so its long lists show only their first entries. "
             "The student's app has all of it.")
GONE_TEXT = "The laptop is not reachable any more. Stop now: do not call any more tools."
STOPPED_TEXT = "This job was stopped. Do not call any more tools."


@dataclass
class JobContext:
    """One job's design. The tools read and change it; Task 8 owns it and reads it back."""
    job_id: str
    project_id: str
    laptop_id: str
    base_source: str                       # the design when the job started
    draft: str                             # the design now
    verified_source: str | None            # the source of the last good run, None after a write
    report: dict | None                    # that run's report
    on_wait: Callable[[bool], Awaitable[None]]
    laptop_gone: asyncio.Event = field(default_factory=asyncio.Event)   # set when the laptop is given up on


@dataclass
class _Job:
    ctx: JobContext
    calls: set[asyncio.Future] = field(default_factory=set)   # tool calls waiting on the laptop or their turn
    closed: bool = False
    # One laptop call at a time, in the order they came: the run and its helpers share one draft, and two runs
    # of it at once could mix. Other jobs have their own.
    turn: asyncio.Lock = field(default_factory=asyncio.Lock)


_job: ContextVar[_Job] = ContextVar("ftccad_job")


def _unauthorized() -> Response:
    return Response(status_code=401)   # no body: nothing to learn from it


def _error_text(error: ToolError) -> str:
    where = f" on line {error.line}" if error.line is not None else ""
    return f"Error{where} ({error.kind}): {error.message}"


class ToolServer:
    def __init__(self, hub: Hub, in_turn: bool = True):
        """`in_turn` False: a job's calls go to the laptop side by side, as before helpers. Only for doctor's
        stand-in laptop, which runs no design."""
        self._hub = hub
        self._in_turn_only = in_turn
        self._jobs: dict[str, _Job] = {}   # by token
        self._app: ASGIApp | None = None

    # ---- jobs ----

    def open(self, ctx: JobContext) -> str:
        """A one-time bearer token for this job."""
        token = secrets.token_urlsafe(32)
        self._jobs[token] = _Job(ctx)
        return token

    def close(self, token: str) -> None:
        """The token stops working and the job's calls that are still waiting are cancelled."""
        job = self._jobs.pop(token, None)
        if job is None:
            return
        job.closed = True
        for call in list(job.calls):
            call.cancel()

    def _find(self, token: str) -> _Job | None:
        found = None
        for known, job in self._jobs.items():   # compares every token, so timing says nothing
            if hmac.compare_digest(known.encode(), token.encode()):
                found = job
        return found

    # ---- the ASGI app ----

    def asgi_app(self) -> ASGIApp:
        """Serves /mcp. The same app every time: its lifespan can only run once."""
        if self._app is None:
            self._app = self._guard(self._build().streamable_http_app(stateless_http=True, json_response=True))
        return self._app

    def _guard(self, inner: ASGIApp) -> ASGIApp:
        async def app(scope: Scope, receive: Receive, send: Send) -> None:
            if scope["type"] != "http":
                await inner(scope, receive, send)   # lifespan: the MCP session manager needs it
                return
            header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            scheme, _, token = header.partition(" ")
            job = self._find(token) if scheme.lower() == "bearer" and token else None
            if job is None:
                await _unauthorized()(scope, receive, send)
                return
            reset = _job.set(job)
            try:
                await inner(scope, receive, send)
            finally:
                _job.reset(reset)

        return app

    # ---- the tools ----

    def _build(self) -> MCPServer:
        root = logging.getLogger()
        handlers, level = root.handlers[:], root.level
        try:
            server = MCPServer("ftccad")   # sets up logging for the whole program, which is not its job
        finally:
            root.handlers[:] = handlers
            root.setLevel(level)

        @server.tool(structured_output=False,
                     description="Returns the design file as it is now. Call it first: the student may have changed it.")
        async def read_design() -> str:
            job = _job.get()
            return STOPPED_TEXT if job.closed else job.ctx.draft

        @server.tool(structured_output=False,
                     description="Saves a whole new design file as the draft; it does not run it. Run it with run_design next.")
        async def write_design(source: str) -> str:
            job = _job.get()
            if job.closed:
                return STOPPED_TEXT
            source = clean_text(source)
            if len(source) > MAX_SOURCE:
                return f"The design is too long (more than {MAX_SOURCE:,} characters). Nothing was saved. Make it shorter."
            job.ctx.draft = source
            job.ctx.verified_source = None
            return "Saved. Now run the design with run_design."

        @server.tool(structured_output=False,
                     description="Runs the draft on the student's laptop and returns its measurements as JSON "
                                 "(sizes, parts, holes, poses), or the error and its line.")
        async def run_design() -> str:
            job = _job.get()
            source = job.ctx.draft   # what is sent is what gets verified, whatever happens meanwhile
            result = await self._ask(job, "run_design", source)
            if isinstance(result, str):
                return result
            if job.closed:
                return STOPPED_TEXT
            if not result.ok or result.report is None:
                return self._failure(result)
            report = result.report.model_dump()
            job.ctx.verified_source = source
            job.ctx.report = report
            return _for_ai(report)

        @server.tool(description="Returns pictures of the draft from four sides (iso, front, top, right). "
                                 "Use it when the shape matters, not only the sizes.")
        async def take_pictures() -> list[ContentBlock]:
            job = _job.get()
            result = await self._ask(job, "take_pictures", job.ctx.draft)
            if isinstance(result, str):
                return [TextContent(type="text", text=result)]
            if not result.ok or result.pictures is None:
                return [TextContent(type="text", text=self._failure(result))]
            blocks: list[ContentBlock] = []
            left_out: list[str] = []
            for picture in sorted(result.pictures, key=lambda p: VIEWS.index(p.view)):
                if _is_png(picture.png_base64):
                    blocks.append(TextContent(type="text", text=f"{picture.view} view"))
                    blocks.append(ImageContent(type="image", data=picture.png_base64, mime_type="image/png"))
                else:
                    left_out.append(picture.view)
            if left_out:
                blocks.append(TextContent(type="text", text=f"The {' and '.join(left_out)} picture was left out: it was not a PNG."))
            return blocks

        return server

    async def _ask(self, job: _Job, tool: ToolName, source: str) -> ToolResult | str:
        """The laptop's answer, or plain text if the AI should stop."""
        if job.closed:
            return STOPPED_TEXT
        call = asyncio.ensure_future(self._in_turn(job, tool, source))
        job.calls.add(call)   # `close` cancels this one, not the request that waits for it
        try:
            return await call
        except LaptopGone:
            job.ctx.laptop_gone.set()
            return GONE_TEXT
        except asyncio.CancelledError:
            if call.cancelled() and not asyncio.current_task().cancelling():
                return STOPPED_TEXT
            raise
        finally:
            job.calls.discard(call)

    async def _in_turn(self, job: _Job, tool: ToolName, source: str) -> ToolResult:
        """The laptop's answer, once the job's calls before this one have theirs. Never waits on anything but the
        laptop, so a run and its helpers can't hold each other up for ever; `close` cancels a waiting call too."""
        ctx = job.ctx
        async with job.turn if self._in_turn_only else contextlib.nullcontext():
            if ctx.laptop_gone.is_set():   # given up on while this call waited: don't wait for it again
                raise LaptopGone("The laptop did not come back in time.")
            try:
                return await self._hub.call_tool(ctx.laptop_id, ctx.job_id, ctx.project_id, tool, source,
                                                 ctx.on_wait)
            except LaptopGone:
                ctx.laptop_gone.set()   # before the turn is handed on, so the next call in line sees it
                raise

    @staticmethod
    def _failure(result: ToolResult) -> str:
        if result.error is not None:
            return _error_text(result.error)
        return "The laptop sent an answer that does not fit this tool."


def _for_ai(report: dict) -> str:
    """The report as JSON. If that is too long, only the first entries of its long lists, and it says so."""
    text, keep = json.dumps(report), MOST_KEPT
    while len(text) > MAX_REPORT and keep:
        text = json.dumps(_shortened(report, keep))
        keep //= 2
    return text


def _shortened(report: dict, keep: int) -> dict:
    """At most `keep` entries of each list, then a line that says how many more there are."""
    short = {"shortened": SHORTENED, **report}
    for name in ("parts", "holes", "poses"):
        more = len(report[name]) - keep
        if more > 0:
            short[name] = [*report[name][:keep], f"... and {more:,} more {name}"]
    sizes = list(report["sizes"].items())
    if len(sizes) > keep:
        short["sizes"] = {**dict(sizes[:keep]), "...": f"and {len(sizes) - keep:,} more sizes"}
    if len(report["holes"]) > keep:
        counts = Counter(str(hole["diameter"]) for hole in report["holes"]).most_common()
        short["holes_by_diameter"] = dict(counts[:keep])
        if len(counts) > keep:
            short["holes_by_diameter"]["other diameters"] = sum(count for _, count in counts[keep:])
    return short


def _is_png(data: str) -> bool:
    try:
        return base64.b64decode(data, validate=True).startswith(PNG_MAGIC)
    except (binascii.Error, ValueError):
        return False
