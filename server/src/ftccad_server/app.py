"""The server's API for the app: HTTP routes and the WebSocket, and the two ports it runs on.

Every request needs a laptop's key, but one: POST /join, which a laptop uses once, with a code, to get
in. The public port is for the laptops; the MCP port is only for the AI programs on this computer.
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import sqlite3
import time
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Annotated

import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .adapters import Adapter
from .config import ConfigError, Settings, is_allowed_address
from .hub import Hub
from .jobs import BROKEN, Jobs, Refused
from .launch import Launcher
from .models import load_models
from .protocol import (
    BadMessage, ErrorMsg, JobDismiss, JobStart, JobStop, ServerMessage, Text, ToolResult, dump, parse_client,
)
from .share import Share, shown
from .store import REMOVED_LAPTOP, Busy, NotFound, Store, TeamRefused, VersionConflict
from .tools import MAX_SOURCE, ToolServer
from .usage import Usage

log = logging.getLogger(__name__)

MAX_BODY = 2_000_000             # bytes in an HTTP request
MAX_JOIN_BODY = 1024             # bytes in a join, the one request without a key
SEEN_EVERY_S = 60                # a laptop's "last seen" is written at most this often
MAX_WS_MESSAGE = 32 * 2**20      # bytes; four pictures fit easily
PING_S = 20                      # between pings, and how long an answer may take
KEY_CHECK_S = 30                 # how soon a removed laptop is noticed if it says nothing
SHUTDOWN_S = 3                   # for open requests to finish when the server stops
STORE_WAIT_S = 2                 # for a busy database; nothing else happens meanwhile

BUSY = "The server is busy. Try again in a moment."
NOT_VALID_KEY = "This laptop's key is not valid."
REMOVED = REMOVED_LAPTOP   # "This laptop was removed from the team. Ask a mentor for a new code."
TOO_MUCH = "That is too much data for one request."
NOT_VALID = "The request is not valid."

PLAIN = {404: "There is nothing at this address.", 405: "This address can't do that."}


def _error(status: int, text: str, **more) -> JSONResponse:
    return JSONResponse({"error": text, **more}, status)


def _clock() -> datetime:
    """The server's own time, for codes and wrong tries. Never a time the laptop sends."""
    return datetime.now(UTC)


def _monotonic() -> float:
    return time.monotonic()


def _is_join(scope: Scope) -> bool:
    """Exactly POST /join, with nothing in the address after it (the code never goes there)."""
    return (scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == "/join"
            and not scope.get("query_string"))


def _near_join(scope: Scope) -> bool:
    """/join in any other form (another method, a query, a WebSocket, a slash after it): never answered,
    so the route is reached only as the keyless join, even with a valid key."""
    return scope["path"].rstrip("/") == "/join"


class _Gate:
    """In front of every route: without a valid key there is no answer, not even a 404, except for a
    join. It also stops a request that sends too much."""

    def __init__(self, app: ASGIApp, store: Store):
        self._app, self._store = app, store
        self._seen: dict[str, float] = {}   # laptop id: when its "last seen" was last written (monotonic)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self._app(scope, receive, send)
            return
        if _is_join(scope):   # any Authorization header is ignored here
            await self._join(scope, receive, send)
            return
        if _near_join(scope):
            await _error(401, NOT_VALID_KEY)(scope, receive, send)
            return
        header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
        scheme, _, key = header.partition(" ")
        bearer = scheme.lower() == "bearer" and key != ""
        try:
            caller = self._store.caller_for_key(key) if bearer else None
            removed = caller is None and bearer and self._store.key_was_removed(key)
        except Busy:   # the key may be fine
            await _error(503, BUSY)(scope, receive, send)
            return
        if caller is None:   # for a WebSocket this is an HTTP answer too: it never opens
            await _error(401, REMOVED if removed else NOT_VALID_KEY)(scope, receive, send)
            return
        self._saw(caller.laptop_id)
        scope.setdefault("state", {}).update(laptop_id=caller.laptop_id, caller=caller)
        await self._app(scope, _limited(receive) if scope["type"] == "http" else receive, send)

    async def _join(self, scope: Scope, receive: Receive, send: Send) -> None:
        client = scope.get("client")
        if client is None or not is_allowed_address(client[0]):   # the TCP peer, never a header
            await _error(403, "This address can't join.")(scope, receive, send)
            return
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and not (length.isdigit() and int(length) <= MAX_JOIN_BODY):
            await _error(413, TOO_MUCH)(scope, receive, send)   # before reading any of it
            return
        await self._app(scope, _limited(receive, MAX_JOIN_BODY), send)

    def _saw(self, laptop_id: str) -> None:
        """The laptop's "last seen", for the Team screen: at most once a minute, so that requests don't
        wait for the database's write lock. Not worth refusing a request for."""
        now = _monotonic()
        last = self._seen.get(laptop_id)
        if last is not None and now - last < SEEN_EVERY_S:
            return
        try:
            self._store.seen(laptop_id, _clock())
        except sqlite3.Error as error:   # Busy too; the next request tries again
            log.warning("laptop %s could not be marked as seen: %s", laptop_id, type(error).__name__)
            return
        self._seen[laptop_id] = now


def _limited(receive: Receive, limit: int = MAX_BODY) -> Receive:
    left = limit

    async def limited() -> Message:
        nonlocal left
        message = await receive()
        left -= len(message.get("body", b""))
        if left < 0:
            raise HTTPException(413, TOO_MUCH)
        return message

    return limited


class _Body(BaseModel):
    model_config = ConfigDict(strict=True, extra="ignore")


class NewProject(_Body):
    name: Text
    kind: Annotated[str, Field(pattern="^(subsystem|robot)$")]


class NewVersion(_Body):
    base_version: int = Field(ge=1)
    source: Text
    job_id: Text | None = None


class JoinBody(_Body):
    """check: whose code it is. Otherwise a join: the laptop's name and its key's SHA-256. Nothing in it
    can ask for a position or the AI; other fields are dropped."""
    code: Annotated[Text, Field(max_length=40)]
    check: bool = False
    laptop_name: Annotated[Text, Field(max_length=60)] | None = None   # needed unless check
    key_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")] | None = None
    old_key: Annotated[str, Field(max_length=200)] | None = None   # this laptop's key from before, if any

    @model_validator(mode="after")
    def _named(self) -> JoinBody:
        if not self.check and self.laptop_name is None:
            raise ValueError("a join needs the laptop's name")
        return self


def create_app(settings: Settings, adapters: Mapping[str, Adapter], launch: Launcher) -> FastAPI:
    """The public app. `serve` runs it together with the MCP app in `app.state.tools`."""
    store = Store(settings.db_path, STORE_WAIT_S)
    hub = Hub(settings.laptop_wait_s)
    tools = ToolServer(hub)
    usage = Usage(adapters, load_models(), launch, on_answer=lambda *answer: share.answer(*answer))
    share = Share(store, usage)   # called inside the running loop (admin.run_server), which its timers need
    jobs = Jobs(store, hub, tools, adapters, launch, max_jobs=settings.max_jobs,
                laptop_wait_s=settings.laptop_wait_s, on_end=usage.job_ended, share=share)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.hub, app.state.tools, app.state.jobs, app.state.usage = store, hub, tools, jobs, usage
    app.state.share = share
    app.add_middleware(_Gate, store=store)
    _add_error_answers(app)
    _add_routes(app, store, hub, jobs, usage, share)
    return app


def _add_error_answers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        return _error(error.status_code, PLAIN.get(error.status_code, error.detail))

    @app.exception_handler(RequestValidationError)
    async def not_valid(request: Request, error: RequestValidationError) -> JSONResponse:
        if request.url.path == "/join":   # nothing about what was sent: it holds the code
            return _error(400, NOT_VALID)
        first = error.errors()[0]
        if first["type"] == "json_invalid":
            return _error(400, "That is not valid JSON.")
        where = ".".join(str(part) for part in first["loc"][1:])   # [0] is "body" or "query"
        return _error(400, f"The request is not valid: {where}." if where else "The request is not valid.")

    @app.exception_handler(NotFound)
    async def not_found(request: Request, error: NotFound) -> JSONResponse:
        return _error(404, str(error))

    @app.exception_handler(Busy)
    async def busy(request: Request, error: Busy) -> JSONResponse:
        return _error(503, BUSY)

    @app.exception_handler(Exception)
    async def broken(request: Request, error: Exception) -> JSONResponse:
        return _error(500, BROKEN)   # uvicorn logs it


def _add_routes(app: FastAPI, store: Store, hub: Hub, jobs: Jobs, usage: Usage, share: Share) -> None:
    def project_with(project_id: str, n: int | None = None) -> dict:
        version = store.get_version(project_id, n)
        project = next(p for p in store.list_projects() if p["id"] == project_id)
        return {**project, "version": {name: version[name] for name in ("n", "source", "created_at")}}

    @app.get("/health")
    async def health():
        return {"ok": True}

    @app.post("/join")
    async def join(body: JoinBody, request: Request):
        """The only route without a key (the gate lets it through). The address that counts wrong
        tries is the TCP peer's, which the gate checked; the time is the server's."""
        address, now = request.client.host, _clock()
        try:
            if body.check:
                name, position = store.check_code(body.code, address, now)
                return {"name": name, "position": position}
            caller = store.join(body.code, body.laptop_name, body.key_hash, body.old_key, address, now)
        except TeamRefused as refused:
            at = {"at": refused.at} if refused.at is not None else {}
            return _error(429 if refused.problem == "too_many" else 400, str(refused), problem=refused.problem, **at)
        return {"name": caller.name, "position": caller.position, "ai": caller.ai, "is_owner": caller.is_owner,
                "laptop_name": caller.laptop_name}

    @app.get("/models")
    async def models():
        return [asdict(model) for model in jobs.models]

    @app.get("/usage")
    async def plan_usage():
        return _with_shares(usage.answer(), share.plans())

    @app.get("/projects")
    async def projects():
        return store.list_projects()

    @app.post("/projects")
    async def new_project(body: NewProject):
        try:
            return project_with(store.create_project(body.name, body.kind))
        except ValueError as error:   # a blank name
            raise HTTPException(400, str(error)) from None

    @app.get("/projects/{project_id}")
    async def project(project_id: str, version: Annotated[int | None, Query(ge=1, lt=2**63)] = None):
        return project_with(project_id, version)

    @app.post("/projects/{project_id}/versions")
    async def keep_version(project_id: str, body: NewVersion, request: Request):
        laptop_id = request.state.laptop_id
        if len(body.source) > MAX_SOURCE:
            raise HTTPException(400, f"The design is too long. Use at most {MAX_SOURCE:,} characters.")
        if body.job_id is not None:
            job = store.get_job(body.job_id)
            if job is None or (job["project_id"], job["laptop_id"]) != (project_id, laptop_id):
                raise HTTPException(400, "That job is not from this project and laptop.")
        offered = body.job_id is not None and jobs.has_ended(body.job_id)   # a running job has offered nothing
        try:
            n = store.keep_version(project_id, body.base_version, body.source, laptop_id, body.job_id,
                                   dismiss_job=offered)
        except VersionConflict as conflict:
            return _error(409, str(conflict), latest=conflict.latest)
        if offered:
            hub.forget(laptop_id, body.job_id)
        return {"n": n}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        laptop_id = websocket.state.laptop_id

        async def send(message: ServerMessage) -> None:
            await websocket.send_text(dump(message))

        await websocket.accept()
        connection = await hub.connect(laptop_id, send, websocket.close)
        try:
            await listen(websocket, laptop_id)
        finally:
            await hub.disconnect(connection)

    async def listen(websocket: WebSocket, laptop_id: str) -> None:
        """Obeys the laptop's messages until it disconnects or is removed."""
        while True:
            try:
                async with asyncio.timeout(KEY_CHECK_S):
                    event = await websocket.receive()
            except TimeoutError:
                event = None
            if event is not None and event["type"] == "websocket.disconnect":
                return
            if _was_removed(store, laptop_id):
                jobs.stop_laptop(laptop_id)
                await websocket.close(1008)
                return
            if event is not None:
                error = await obey(laptop_id, event.get("text"))
                if error is not None:
                    await hub.send(laptop_id, error)

    async def obey(laptop_id: str, text: str | None) -> ErrorMsg | None:
        """Does what a message asks. Returns what to tell the laptop if that did not work."""
        try:
            match parse_client(text) if text is not None else None:
                case JobStart() as start:
                    await jobs.start(laptop_id, start)
                case JobStop(job_id=job_id):
                    if not await jobs.stop(laptop_id, job_id):
                        return ErrorMsg(message="That job is not running.")
                case JobDismiss(job_id=job_id):
                    jobs.dismiss(laptop_id, job_id)
                case ToolResult() as result:
                    hub.resolve(laptop_id, result)   # too late is normal, after a stop for example
                case None:
                    return ErrorMsg(message="Bad message.")   # bytes
        except Refused as error:
            return ErrorMsg(message=str(error), refusal=error.refusal)
        except BadMessage as error:
            return ErrorMsg(message=str(error))
        except Busy:
            return ErrorMsg(message=BUSY)
        except Exception:
            log.exception("a message from laptop %s could not be handled", laptop_id)
            return ErrorMsg(message=BROKEN)
        return None


def _with_shares(rows: list[dict], plans: dict[str, dict]) -> list[dict]:
    """GET /usage: each plan's share, and FTC CAD's count of each limit in whole percent (0 without one)."""
    for row in rows:
        plan = plans[row["cli"]]
        counts = {(count.window, count.model): count.used for count in plan["counts"]}
        row["share"] = plan["share"]
        for limit in row["limits"]:
            limit["ftccad_used"] = shown(counts.get((limit["window"], limit["model"]), 0))
    return rows


def _was_removed(store: Store, laptop_id: str) -> bool:
    try:
        removed = not store.has_laptop(laptop_id)
    except sqlite3.Error as error:   # that says nothing about the laptop; the next check may work
        log.warning("laptop %s could not be checked: %s", laptop_id, type(error).__name__)
        return False
    if removed:
        log.info("laptop %s was removed", laptop_id)
    return removed


async def _stop_jobs_of_removed(store: Store, jobs: Jobs) -> None:
    """For laptops that are not connected. Those that are get checked by their connection too."""
    while True:
        await asyncio.sleep(KEY_CHECK_S)
        for laptop_id in jobs.laptops():
            if _was_removed(store, laptop_id):
                jobs.stop_laptop(laptop_id)


# ---- the two ports ----

class _Listener(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):
        yield   # two listeners would fight over the signals; `serve` has its own way to stop


def _open(host: str, port: int) -> socket.socket:
    """Open from here on: whoever connects waits until the listener is ready."""
    sock = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(100)
    except OSError as error:
        sock.close()
        raise ConfigError(f"Could not open port {port} on {host}: {error.strerror}.") from None
    return sock


async def serve(app: FastAPI, settings: Settings, stop: asyncio.Event) -> None:
    """Runs the public app and the MCP app until `stop` is set. Raises ConfigError if a port is taken."""
    public_socket = _open(settings.public_host, settings.public_port)
    try:
        mcp_socket = _open("127.0.0.1", settings.mcp_port)
    except ConfigError:
        public_socket.close()
        raise
    # proxy_headers off: uvicorn would otherwise take the client address from X-Forwarded-For when the
    # peer is loopback, and the join's address check and wrong-try count must see the TCP peer only.
    common = {"log_config": None, "access_log": False, "timeout_graceful_shutdown": SHUTDOWN_S,
              "proxy_headers": False}
    public = _Listener(uvicorn.Config(app, lifespan="off", ws_max_size=MAX_WS_MESSAGE,
                                      ws_ping_interval=PING_S, ws_ping_timeout=PING_S, **common))
    mcp = _Listener(uvicorn.Config(app.state.tools.asgi_app(), lifespan="on", **common))
    await app.state.jobs.recover()
    running = [asyncio.create_task(public.serve([public_socket])), asyncio.create_task(mcp.serve([mcp_socket]))]
    log.info("The server is running on %s, port %d.", settings.public_host, settings.public_port)
    stopped = asyncio.create_task(stop.wait())
    checking = asyncio.create_task(_stop_jobs_of_removed(app.state.store, app.state.jobs))
    try:
        await asyncio.wait([stopped, *running], return_when=asyncio.FIRST_COMPLETED)
    finally:
        stopped.cancel()
        checking.cancel()
        # First: an AI program keeps a connection to the MCP port open.
        await asyncio.gather(app.state.jobs.close(), app.state.usage.close())
        await app.state.share.close()   # after the jobs: their ends start its timers
        public.should_exit = mcp.should_exit = True
        await asyncio.gather(*running)
