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
from typing import Annotated, Literal

import httpx2
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import people, robots
from .adapters import Adapter
from .config import ConfigError, Settings, is_allowed_address
from .files import DAMAGED, MAX_FILE_BYTES, FileRefused, FileStore
from .hub import Hub
from .jobs import BROKEN, Jobs, Refused
from .launch import Launcher
from .models import load_models, with_new_scores
from .parts import NoPartLibrary, PartLibrary, PartRefused, open_library
from .protocol import (
    BadMessage, ErrorMsg, JobDismiss, JobStart, JobStop, MeMsg, ServerMessage, Text, ToolResult, dump, parse_client,
)
from .share import Share, shown
from .store import NOBODY, REMOVED_LAPTOP, Busy, Caller, NewCode, NotFound, Store, TeamRefused, VersionConflict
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
AI_ON = "Only Vlad can switch the AI on, on the Jetson."   # the store's sentence: the app never switches it on
NOT_THIS_JOB = "That job is not from this project and laptop."
FILE_NOT_SENT = "A CAD file of this robot isn't on the server yet. Press Keep again to send it."
NO_SUBSYSTEM = "A placed subsystem version isn't on the server."
BRING_PARTS = "Builders and up can bring in parts. Your position: {}."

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


def _is_file_upload(scope: Scope) -> bool:
    """PUT /files/...: the one request that may bring more than MAX_BODY (the route checks the rest)."""
    return scope["method"] == "PUT" and scope["path"].startswith("/files/")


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
        if scope["type"] == "http":
            receive = _limited(receive, MAX_FILE_BYTES if _is_file_upload(scope) else MAX_BODY)
        await self._app(scope, receive, send)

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


class Invite(_Body):
    """A new person: only a name and a position. The AI starts off and nobody becomes the owner."""
    name: Text
    position: Annotated[Text, Field(max_length=40)]


class NewPosition(_Body):
    position: Annotated[Text, Field(max_length=40)]


class NewName(_Body):
    name: Text


class AiSwitch(_Body):
    on: bool   # only false is ever done: the AI is switched on on the Jetson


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


class PartAsked(_Body):
    """Exactly one of the two: a part's key from a search, or a part number or product link as typed."""
    key: Annotated[Text, Field(max_length=300)] | None = None
    text: Annotated[Text, Field(max_length=500)] | None = None

    @model_validator(mode="after")
    def _one(self) -> PartAsked:
        if (self.key is None) == (self.text is None):
            raise ValueError("send a key or a text")
        return self


def create_app(settings: Settings, adapters: Mapping[str, Adapter], launch: Launcher,
               vendors: httpx2.AsyncBaseTransport | None = None) -> FastAPI:
    """The public app. `serve` runs it together with the MCP app in `app.state.tools`. `vendors`: the way to goBILDA's
    and REV's websites; without one the part library asks nobody."""
    store = Store(settings.db_path, STORE_WAIT_S)
    hub = Hub(settings.laptop_wait_s)
    tools = ToolServer(hub)
    usage = Usage(adapters, load_models(), launch, on_answer=lambda *answer: share.answer(*answer))
    share = Share(store, usage)   # called inside the running loop (admin.run_server), which its timers need
    jobs = Jobs(store, hub, tools, adapters, launch, max_jobs=settings.max_jobs,
                laptop_wait_s=settings.laptop_wait_s, on_end=usage.job_ended, share=share,
                caller=store.caller)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.hub, app.state.tools, app.state.jobs, app.state.usage = store, hub, tools, jobs, usage
    app.state.share = share
    app.state.files = files = FileStore(settings.files_dir)
    app.state.parts = parts = open_library(settings.parts_dir, files, vendors)
    app.add_middleware(_Gate, store=store)
    _add_error_answers(app)
    _add_routes(app, store, hub, jobs, usage, share, files)
    _add_part_routes(app, parts)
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

    @app.exception_handler(TeamRefused)
    async def team_refused(request: Request, refused: TeamRefused) -> JSONResponse:
        if refused.problem in ("rights", "owner", "mentor"):
            return _error(403, str(refused))
        if refused.problem == "not_found":
            return _error(404, str(refused))
        return _error(400, str(refused), problem=refused.problem)

    @app.exception_handler(FileRefused)
    async def file_refused(request: Request, refused: FileRefused) -> JSONResponse:
        answer = _error(refused.status, str(refused))
        # No length, or more than any file may have: close rather than let uvicorn read and drop what comes.
        # Other refusals keep the connection, so that a laptop still sending hears the sentence, not a reset.
        if refused.status in (411, 413):
            answer.headers["connection"] = "close"
        return answer

    @app.exception_handler(PartRefused)
    async def part_refused(request: Request, refused: PartRefused) -> JSONResponse:
        return _error(refused.status, str(refused))

    @app.exception_handler(NotFound)
    async def not_found(request: Request, error: NotFound) -> JSONResponse:
        return _error(404, str(error))

    @app.exception_handler(Busy)
    async def busy(request: Request, error: Busy) -> JSONResponse:
        return _error(503, BUSY)

    @app.exception_handler(Exception)
    async def broken(request: Request, error: Exception) -> JSONResponse:
        return _error(500, BROKEN)   # uvicorn logs it


def _add_routes(app: FastAPI, store: Store, hub: Hub, jobs: Jobs, usage: Usage, share: Share,
                files: FileStore) -> None:
    def project_with(project_id: str, n: int | None = None) -> dict:
        version = store.get_version(project_id, n)
        project = next(p for p in store.list_projects() if p["id"] == project_id)
        return {**project, "version": {name: version[name] for name in ("n", "source", "created_at")}}

    def need(right: people.Right, request: Request) -> None:
        """The caller as the gate read them for this request, from the database: never from the body."""
        position = request.state.caller.position
        if not people.may(position, right):
            raise _Refused(people.refusal(position, right))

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
        jobs.models = with_new_scores(jobs.models)
        return [asdict(model) for model in jobs.models]

    @app.get("/usage")
    async def plan_usage():
        return _with_shares(usage.answer(), share.plans())

    @app.get("/projects")
    async def projects():
        return store.list_projects()

    @app.post("/projects")
    async def new_project(body: NewProject, request: Request):
        need("make_robot" if body.kind == "robot" else "make_project", request)
        try:
            return project_with(store.create_project(body.name, body.kind))
        except ValueError as error:   # a blank name
            raise HTTPException(400, str(error)) from None

    @app.get("/projects/{project_id}")
    async def project(project_id: str, version: Annotated[int | None, Query(ge=1, lt=2**63)] = None):
        return project_with(project_id, version)

    def is_robot(project_id: str) -> bool:
        """False for a project that isn't there too: its Keep goes on to the store's 404, as before."""
        try:
            return store.project_kind(project_id) == "robot"
        except NotFound:
            return False

    def check_robot_keep(body: NewVersion) -> None:
        """A robot's version is a checked list, never an assistant's change, and all it places is on the server:
        its STEP files, and kept versions of subsystem projects."""
        if body.job_id is not None:
            raise HTTPException(400, NOT_THIS_JOB)
        try:
            doc = robots.check_robot(body.source)
        except robots.BadRobot as bad:
            raise HTTPException(400, str(bad)) from None
        if not all(files.has(sha256) for sha256 in robots.files_of(doc)):   # check_robot checked every hash
            raise HTTPException(400, FILE_NOT_SENT)
        latest = {p["id"]: p["latest"] for p in store.list_projects() if p["kind"] == "subsystem"}
        if not all(1 <= version <= latest.get(project, 0) for project, version in robots.subsystems_of(doc)):
            raise HTTPException(400, NO_SUBSYSTEM)   # versions are never deleted: 1 to the latest are all there

    @app.post("/projects/{project_id}/versions")
    async def keep_version(project_id: str, body: NewVersion, request: Request):
        robot = is_robot(project_id)
        need("change_robot" if robot else "keep", request)
        laptop_id = request.state.laptop_id
        if len(body.source) > MAX_SOURCE:
            raise HTTPException(400, f"The design is too long. Use at most {MAX_SOURCE:,} characters.")
        if robot:
            check_robot_keep(body)
        elif body.job_id is not None:
            job = store.get_job(body.job_id)
            if job is None or (job["project_id"], job["laptop_id"]) != (project_id, laptop_id):
                raise HTTPException(400, NOT_THIS_JOB)
        offered = body.job_id is not None and jobs.has_ended(body.job_id)   # a running job has offered nothing
        try:
            n = store.keep_version(project_id, body.base_version, body.source, laptop_id, body.job_id,
                                   dismiss_job=offered)
        except VersionConflict as conflict:
            return _error(409, str(conflict), latest=conflict.latest)
        if offered:
            hub.forget(laptop_id, body.job_id)
        return {"n": n}

    # ---- files: imported STEP files, once per SHA-256 ----

    @app.put("/files/{sha256}")
    async def put_file(sha256: str, request: Request):
        """Streamed to the disk, checked against the hash; refusals come before any of the body is read. Only a
        robot's Keep sends files, so only those who may change a robot."""
        need("change_robot", request)
        length = request.headers.get("content-length", "")
        try:
            size = await files.receive(sha256, int(length) if length.isascii() and length.isdigit() else None,
                                       request.stream())
        except ClientDisconnect:   # nobody hears this; the part is gone already
            return _error(400, DAMAGED)
        return {"sha256": sha256, "size": size}

    @app.api_route("/files/{sha256}", methods=["GET", "HEAD"])
    async def get_file(sha256: str, request: Request):
        """The original bytes; HEAD tells only whether the file is here, so Keep sends it once."""
        size = files.size(sha256)
        if size is None:
            raise HTTPException(404)
        headers = {"content-length": str(size)}
        if request.method == "HEAD":
            return Response(headers=headers, media_type="application/octet-stream")
        return StreamingResponse(files.read(sha256), headers=headers, media_type="application/octet-stream")

    # ---- me: this laptop and its person ----

    @app.get("/me")
    async def me(request: Request):
        caller: Caller = request.state.caller
        mine = next((p for p in store.team(_clock()) if p["id"] == caller.person_id), None)
        if mine is None:   # removed since the gate read the key
            return _error(401, REMOVED)
        code = mine["code"]   # this person's waiting laptop code, whoever made it
        return {"person_id": caller.person_id, "name": caller.name, "position": caller.position, "ai": caller.ai,
                "is_owner": caller.is_owner, "laptop_id": caller.laptop_id, "laptop_name": caller.laptop_name,
                "laptops": mine["laptops"], "code_until": code["expires_at"] if code else None}

    @app.post("/me/code")
    async def my_code(request: Request):
        caller: Caller = request.state.caller
        return _new_code(store.new_laptop_code(caller.person_id, caller, _clock()))

    @app.post("/me/code/cancel")
    async def cancel_my_code(request: Request):
        caller: Caller = request.state.caller
        store.cancel_code(caller.person_id, caller, _clock())
        return {}

    @app.post("/me/laptops/{laptop_id}/remove")
    async def remove_my_laptop(laptop_id: str, request: Request):
        """Only a laptop of my own, this one too."""
        caller: Caller = request.state.caller
        laptop = store.caller(laptop_id)
        if laptop is None or laptop.person_id != caller.person_id:
            return _error(404, NOBODY)
        store.remove_laptop_by_id(laptop_id, caller)
        return {}

    # ---- the team ----

    @app.get("/team")
    async def team(request: Request):
        """Mentors see laptops, AI switches and invites; everyone else names and positions."""
        caller: Caller = request.state.caller
        everyone = store.team(_clock())
        if people.may(caller.position, "run_team"):
            return {"is_mentor": True, "people": everyone}
        return {"is_mentor": False, "people": [{key: p[key] for key in ("id", "name", "position", "is_owner")}
                                               for p in everyone]}

    @app.get("/team/changes")
    async def team_changes(request: Request):
        need("run_team", request)
        return store.changes()

    @app.post("/team/invites")
    async def invite(body: Invite, request: Request):
        return _new_code(store.invite(body.name, body.position, request.state.caller, _clock()))

    @app.post("/team/people/{person_id}/position")
    async def set_position(person_id: str, body: NewPosition, request: Request):
        store.set_position(person_id, body.position, request.state.caller)
        return {}

    @app.post("/team/people/{person_id}/name")
    async def rename(person_id: str, body: NewName, request: Request):
        store.rename(person_id, body.name, request.state.caller)
        return {}

    @app.post("/team/people/{person_id}/ai")
    async def switch_ai(person_id: str, body: AiSwitch, request: Request):
        """Off only. Switching it on is the Jetson's (the store refuses it for any laptop as well)."""
        need("run_team", request)
        if body.on:
            return _error(403, AI_ON)
        store.set_ai(person_id, False, request.state.caller)
        return {}

    @app.post("/team/people/{person_id}/code")
    async def new_code(person_id: str, request: Request):
        return _new_code(store.new_laptop_code(person_id, request.state.caller, _clock()))

    @app.post("/team/people/{person_id}/cancel")
    async def cancel_code(person_id: str, request: Request):
        store.cancel_code(person_id, request.state.caller, _clock())
        return {}

    @app.post("/team/people/{person_id}/remove")
    async def remove_person(person_id: str, request: Request):
        store.remove_person(person_id, request.state.caller)
        return {}

    @app.post("/team/laptops/{laptop_id}/remove")
    async def remove_laptop(laptop_id: str, request: Request):
        store.remove_laptop_by_id(laptop_id, request.state.caller)
        return {}

    # ---- the connection ----

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        laptop_id = websocket.state.laptop_id

        async def send(message: ServerMessage) -> None:
            await websocket.send_text(dump(message))

        await websocket.accept()
        connection = await hub.connect(laptop_id, send, websocket.close)
        try:
            told = _me(websocket.state.caller)
            await hub.send(laptop_id, told)   # the hub keeps only jobs' messages: never this one
            await listen(websocket, laptop_id, told)
        finally:
            await hub.disconnect(connection)

    async def listen(websocket: WebSocket, laptop_id: str, told: MeMsg) -> None:
        """Obeys the laptop's messages until it disconnects or is removed. After every message, and at
        least every KEY_CHECK_S, it reads the laptop's person again and sends `me` when that changed."""
        while True:
            try:
                async with asyncio.timeout(KEY_CHECK_S):
                    event = await websocket.receive()
            except TimeoutError:
                event = None
            if event is not None and event["type"] == "websocket.disconnect":
                return
            read, caller = _caller_now(store, laptop_id)
            if read and caller is None:
                jobs.stop_laptop(laptop_id)
                await websocket.close(1008)
                return
            if caller is not None and _me(caller) != told:
                told = _me(caller)
                await hub.send(laptop_id, told)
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


def _add_part_routes(app: FastAPI, parts: PartLibrary | NoPartLibrary) -> None:
    @app.get("/parts/search")
    async def search_parts(q: Annotated[str, Query(max_length=500)] = "", vendor: Literal["gobilda", "rev"] | None = None,
                           limit: Annotated[int, Query(ge=1, le=100)] = 50):
        """Both vendors' whole catalogues; without words, the parts that are here. Never waits for a vendor."""
        return parts.search(q, vendor, limit)

    @app.post("/parts/fetch")
    async def fetch_part(body: PartAsked, request: Request):
        """Brings a part's STEP file into the file store, once; GET /files/{sha256} gives it to every laptop. It adds
        to what the team keeps, so it needs the right to keep a version."""
        position = request.state.caller.position
        if not people.may(position, "keep"):
            raise _Refused(BRING_PARTS.format(people.SCREEN_WORDS[position]))
        return await parts.fetch(body.key, body.text, request.state.caller.person_id)


class _Refused(HTTPException):
    """A right this caller's position lacks: 403 with people.refusal's sentence."""

    def __init__(self, sentence: str):
        super().__init__(403, sentence)


def _new_code(made: NewCode) -> dict:
    """The code just made, shown this once. Never its hash, never another code."""
    return {"code": made.code, "name": made.name, "position": made.position, "expires_at": made.expires_at}


def _me(caller: Caller) -> MeMsg:
    return MeMsg(person_id=caller.person_id, name=caller.name, position=caller.position, ai=caller.ai,
                 is_owner=caller.is_owner, laptop_name=caller.laptop_name)


def _with_shares(rows: list[dict], plans: dict[str, dict]) -> list[dict]:
    """GET /usage: each plan's share, and FTC CAD's count of each limit in whole percent (0 without one)."""
    for row in rows:
        plan = plans[row["cli"]]
        counts = {(count.window, count.model): count.used for count in plan["counts"]}
        row["share"] = plan["share"]
        for limit in row["limits"]:
            limit["ftccad_used"] = shown(counts.get((limit["window"], limit["model"]), 0))
    return rows


def _caller_now(store: Store, laptop_id: str) -> tuple[bool, Caller | None]:
    """(read, caller): read is False when the database could not be read; that says nothing about the
    laptop, and the next check may work. A caller of None: the laptop or its person was removed."""
    try:
        caller = store.caller(laptop_id)
    except sqlite3.Error as error:
        log.warning("laptop %s could not be checked: %s", laptop_id, type(error).__name__)
        return False, None
    if caller is None:
        log.info("laptop %s was removed", laptop_id)
    return True, caller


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
    parts = asyncio.create_task(app.state.parts.run())
    try:
        await asyncio.wait([stopped, *running], return_when=asyncio.FIRST_COMPLETED)
    finally:
        stopped.cancel()
        checking.cancel()
        parts.cancel()
        await app.state.parts.close()
        # First: an AI program keeps a connection to the MCP port open.
        await asyncio.gather(app.state.jobs.close(), app.state.usage.close())
        await app.state.share.close()   # after the jobs: their ends start its timers
        public.should_exit = mcp.should_exit = True
        await asyncio.gather(*running)
