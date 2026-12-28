"""The whole server over real sockets: HTTP, WebSocket and the MCP port, with fake_cli.py as the AI."""
import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import signal
import socket
import sqlite3
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx2
import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

import ftccad_server.app as app_module
import ftccad_server.jobs as jobs_module
import ftccad_server.models as models_module
import ftccad_server.share as share_module
import ftccad_server.usage as usage_module
from fake_cli import PLATE, fake_adapters
from ftccad_server import people
from ftccad_server.app import create_app, serve
from ftccad_server.config import ConfigError, Settings
from ftccad_server.jobs import ROBOT_NO_AI
from ftccad_server.protocol import (
    ErrorMsg, JobDismiss, JobProposal, JobStart, JobStateMsg, JobStop, JobText, MeMsg, Refusal, ToolCall, dump,
    parse_server,
)
from ftccad_server.people import AI_OFF
from ftccad_server.robots import EMPTY_ROBOT
from ftccad_server.store import JETSON, Busy, Store
from ftccad_server.usage import Limit
from test_jobs import Launches, Messages, good, locked, report_for, running

SERVE_FAKE = str(Path(__file__).with_name("serve_fake.py"))


def free_port(host="127.0.0.1") -> int:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def listening() -> set:
    """Every address this process listens on: its TCP sockets with an address but no other end."""
    found = set()
    for fd in os.listdir("/dev/fd"):
        with contextlib.suppress(OSError), socket.socket(fileno=os.dup(int(fd))) as sock:
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                try:
                    sock.getpeername()
                except OSError:
                    found.add(sock.getsockname()[:2])
    return found


class App:
    """What the app on one laptop does: a WebSocket that answers tool calls with `answer`. `me` messages
    go in `me`, everything else in `got`."""

    def __init__(self, ws):
        self.ws = ws
        self.got = Messages()
        self.me = Messages()
        self.answer = good
        self.reading = asyncio.create_task(self._read())

    async def _read(self):
        with contextlib.suppress(ConnectionClosed):
            async for text in self.ws:
                message = parse_server(text)
                (self.me if isinstance(message, MeMsg) else self.got).append(message)
                if isinstance(message, ToolCall) and (result := self.answer(message)) is not None:
                    await self.send(result)

    async def send(self, message):
        await self.ws.send(message if isinstance(message, (str, bytes)) else dump(message))

    async def error(self):
        return (await self.got.until(lambda m: isinstance(m, ErrorMsg))).message

    async def call(self):
        return await self.got.until(lambda m: isinstance(m, ToolCall))

    async def closed(self):
        await self.reading
        return self.ws.close_code


class Server:
    def __init__(self, settings, app, launches, adapters, before=None):
        self.settings, self.app, self.launches, self.adapters = settings, app, launches, adapters
        self.store = app.state.store
        self.host = f"[{settings.public_host}]" if ":" in settings.public_host else settings.public_host
        self.keys = before.keys if before else {}
        if before is None:
            self.add_laptop("desk")
            ai_on(self.store, self.keys["desk"])
        self.project = before.project if before else self.store.create_project("claw", "subsystem")

    def add_laptop(self, name):
        self.keys[name] = self.store.add_laptop(name)
        return name

    def laptop_id(self, name="desk"):
        return self.store.laptop_for_key(self.keys[name])

    def mode(self, mode):
        for adapter in self.adapters.values():
            adapter.mode = mode

    def http(self, laptop="desk", key=None):
        return httpx2.AsyncClient(base_url=f"http://{self.host}:{self.settings.public_port}",
                                  headers={"Authorization": f"Bearer {key or self.keys[laptop]}"})

    @contextlib.asynccontextmanager
    async def ws(self, laptop="desk", **options):
        async with connect(f"ws://{self.host}:{self.settings.public_port}/ws", max_size=None,
                           additional_headers={"Authorization": f"Bearer {self.keys[laptop]}"}, **options) as ws:
            app = App(ws)
            yield app
        await app.reading

    def ask(self, message="make a plate", project=None, **changes):
        return JobStart(**{"project_id": project or self.project, "base_version": 1, "message": message,
                           "model": "opus", "effort": "high", **changes})


def ai_on(store, key):
    """A new Jetson's owner starts with the AI off. These tests' jobs are theirs, as if Vlad had switched it on."""
    store.set_ai(store.caller_for_key(key).person_id, True, JETSON)


async def job_of(app):
    return (await app.got.until(lambda m: getattr(m, "state", None) == "queued")).job_id


@contextlib.asynccontextmanager
async def serving(tmp_path, host="127.0.0.1", before=None, share: int | None = 100, vendors=None):
    """A server; with `before` it is that one, started again on the same data. `share`: of both plans, 100 (no
    share of its own, as before shares; the tests that need one set it), or None for the default, DEFAULT_SHARE.
    `vendors`: a stand-in for goBILDA's and REV's websites; without one the part library asks nobody."""
    settings = Settings(tmp_path / "data", host, free_port(host), free_port())
    adapters, launches = fake_adapters("plate", settings.mcp_port), Launches()
    app = create_app(settings, adapters, launches, vendors)
    if before is None and share is not None:
        for cli in ("claude", "codex"):
            app.state.store.set_share(cli, share)
    stop = asyncio.Event()
    task = asyncio.create_task(serve(app, settings, stop))
    await asyncio.sleep(0)   # its ports are open now; a request waits until they are served
    try:
        yield Server(settings, app, launches, adapters, before)
    finally:
        stop.set()
        await task
        assert not any(running(process) for process in launches)


@pytest.fixture
async def server(tmp_path):
    async with serving(tmp_path) as server:
        yield server


# ---- keys ----

ROUTES = {
    ("GET", "/health"), ("GET", "/models"), ("GET", "/usage"), ("GET", "/projects"), ("POST", "/projects"),
    ("GET", "/projects/{project_id}"), ("POST", "/projects/{project_id}/versions"), ("WS", "/ws"),
    ("POST", "/join"),   # the only one without a key: test_join.py
    # test_team_api.py
    ("GET", "/me"), ("POST", "/me/code"), ("POST", "/me/code/cancel"), ("POST", "/me/laptops/{laptop_id}/remove"),
    ("GET", "/team"), ("GET", "/team/changes"), ("POST", "/team/invites"),
    ("POST", "/team/people/{person_id}/position"), ("POST", "/team/people/{person_id}/name"),
    ("POST", "/team/people/{person_id}/ai"), ("POST", "/team/people/{person_id}/code"),
    ("POST", "/team/people/{person_id}/cancel"), ("POST", "/team/people/{person_id}/remove"),
    ("POST", "/team/laptops/{laptop_id}/remove"),
    # test_files.py
    ("PUT", "/files/{sha256}"), ("GET", "/files/{sha256}"), ("HEAD", "/files/{sha256}"),
    ("GET", "/parts/search"), ("POST", "/parts/fetch"),   # test_parts_api.py
}
NOT_VALID_KEY = {"error": "This laptop's key is not valid."}


async def test_every_route_refuses_missing_or_wrong_key(server):
    routes = {(method, route.path) for route in server.app.routes
              for method in (getattr(route, "methods", None) or {"WS"})}
    assert routes == ROUTES   # a new route must be covered here too
    gone = server.add_laptop("gone")
    server.store.remove_laptop(gone)
    key = server.keys["desk"]
    wrong = [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Bearer"}, {"Authorization": key},
             {"Authorization": f"Basic {key}"}, {"Authorization": f"Bearer {server.keys[gone]}"},
             {"Authorization": "Bearer ü".encode("latin-1")}]
    other = {("GET", path) for path in ("/", "/nope", "/docs", "/redoc", "/openapi.json", "/join", "/join/")}
    async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{server.settings.public_port}") as client:
        for method, path in (routes | other) - {("WS", "/ws"), ("POST", "/join")}:
            path = path.format(project_id=server.project, person_id="p", laptop_id="l", sha256="a" * 64)
            for headers in wrong:
                answer = await client.request(method, path, headers=headers)
                assert answer.status_code == 401, (method, path, headers)
                if method == "HEAD":   # an answer without a body
                    continue
                # The key of a removed laptop hears so; /join in another form never looks at the key.
                removed = headers == wrong[5] and not path.startswith("/join")
                assert answer.json() == ({"error": app_module.REMOVED} if removed else NOT_VALID_KEY)
        huge = await client.post("/projects", content=b"x" * 3_000_000)   # not even read
        assert huge.status_code == 401
        assert (await client.get(f"/health?key={key}")).status_code == 401
    for headers in wrong[:-1]:
        with pytest.raises(InvalidStatus) as refused:   # an HTTP answer: it was never a WebSocket
            await connect(f"ws://127.0.0.1:{server.settings.public_port}/ws", additional_headers=headers)
        assert refused.value.response.status_code == 401


# ---- FTC CAD's share ----

NOW = datetime(2026, 12, 17, 20, 10, tzinfo=UTC)   # the recorded answers' reset times are from then on
MON = "2026-12-21T14:00:00+00:00"


def counted(server, cli, before, during):
    """An idle reading `before`, then a job of the plan ran (none of the test's) and a reading showed `during`."""
    share = server.app.state.share
    share.answer(cli, before, NOW)
    share.job_started(cli)
    share.answer(cli, during, NOW)
    share.job_ended(cli)


async def test_usage_answer_has_the_share_and_ftccad_used(server, monkeypatch):
    monkeypatch.setattr(usage_module, "_now", lambda: NOW)
    monkeypatch.setattr(server.app.state.share, "_now", lambda: NOW)
    server.store.set_share("claude", 50)
    async with server.http() as http:
        await usage_of(http, "claude", "codex")
        resets = "2026-12-18T04:00:00+00:00"
        counted(server, "claude", [], [Limit("week", None, 34, resets), Limit("week", "fable", 23.5, resets)])
        rows = (await http.get("/usage")).json()
        assert [(row["cli"], row["share"]) for row in rows] == [("claude", 50), ("codex", 100)]
        assert [(limit["model"], limit["used_percent"], limit["ftccad_used"]) for limit in rows[0]["limits"]] == [
            (None, 30, 4), ("fable", 16, 7)]   # the plan's own numbers, and FTC CAD's whole percents
        assert [limit["ftccad_used"] for limit in rows[1]["limits"]] == [0]
        counted(server, "claude", [], [Limit("week", None, 35, resets)])   # Fable's line is gone: no count
        rows = (await http.get("/usage")).json()
        assert [limit["ftccad_used"] for limit in rows[0]["limits"]] == [5, 0]


async def test_a_job_at_the_share_is_refused_at_once_with_a_refusal(server, monkeypatch):
    monkeypatch.setattr(server.app.state.share, "_now", lambda: NOW)
    server.store.set_share("claude", 1)
    counted(server, "claude", [Limit("week", None, 20, MON)], [Limit("week", None, 21, MON)])
    async with server.ws() as desk:
        await desk.send(server.ask())
        error = await desk.got.until(lambda m: isinstance(m, ErrorMsg))
        assert error == ErrorMsg(message="FTC CAD has used its 1% of Claude this week.", refusal=Refusal(
            kind="share_used", cli="claude", share=1, window="week", model=None, used=1, resets_at=MON))
        await desk.send(server.ask(model="gpt-6-luna"))   # GPT has its own share
        job = await job_of(desk)
        assert (await desk.got.end(job)).state == "done"
    assert desk.got[0] == error   # the refused job was never queued
    assert [p.job_id for p in server.launches if "app-server" not in p.argv] == [job]


async def test_a_job_waiting_for_its_before_reading_does_not_hold_up_the_laptops_messages(server):
    server.store.set_share("claude", 50)
    server.adapters["claude"].usage_mode = "usage_hang"
    began = time.monotonic()
    async with server.ws() as desk:
        await desk.send(server.ask())
        waiting = (await desk.got.until(lambda m: getattr(m, "state", None) == "checking")).job_id
        await desk.send(server.ask(model="gpt-6-luna", project=server.store.create_project("arm", "subsystem")))
        other = (await desk.got.until(lambda m: getattr(m, "state", None) == "queued" and m.job_id != waiting)).job_id
        assert (await desk.got.end(other)).state == "done"
        assert len(desk.got.proposals(other)) == 1     # its tool.result was handled meanwhile
        await desk.send(JobStop(job_id=waiting))
        assert (await desk.got.end(waiting)).state == "stopped"
        assert desk.got.states(waiting) == ["queued", "checking", "stopped"]
    assert time.monotonic() - began < share_module.BEFORE_WAIT_S


async def test_at_the_default_share_a_job_is_checked_runs_counts_and_then_is_refused(tmp_path):
    """The share as shipped, through the real create_app, Usage and Share: the "before" reading, the job, the
    "after" reading that counts its rise, and a refusal once the share is used."""
    async with serving(tmp_path, share=None) as server:
        assert server.store.get_share("claude") == share_module.DEFAULT_SHARE == 50
        claude = server.adapters["claude"]
        recorded = Path(__file__).parent / "fixtures" / "usage" / "claude-usage.json"
        claude.usage_mode, claude.usage_answer = "usage_rising", tmp_path / "claude-usage.json"
        claude.usage_answer.write_text(recorded.read_text(encoding="utf-8"))   # it counts its answers next to it
        async with server.ws() as desk, server.http() as http:
            await desk.send(server.ask())
            job = await job_of(desk)
            assert (await desk.got.end(job)).state == "done"
            assert desk.got.states(job) == ["queued", "checking", "running", "done"]
            while True:   # the "after" reading comes once the job has ended
                rows = {row["cli"]: row for row in (await http.get("/usage")).json()}
                week = next(limit for limit in rows["claude"]["limits"] if limit["model"] is None)
                if week["ftccad_used"] > 0:
                    break
                await asyncio.sleep(0.05)
            assert (rows["claude"]["share"], week["used_percent"], week["ftccad_used"]) == (50, 40, 10)

            server.store.set_share("claude", 10)   # as `ftccad-server limit claude 10` does
            await desk.send(server.ask(message="and a hole"))
            error = await desk.got.until(lambda m: isinstance(m, ErrorMsg))
            assert error == ErrorMsg(message="FTC CAD has used its 10% of Claude this week.", refusal=Refusal(
                kind="share_used", cli="claude", share=10, window="week", model=None, used=10))
        assert [message for message in desk.got if getattr(message, "job_id", job) != job] == []   # never queued


async def test_two_peoples_jobs_count_toward_the_one_share_and_are_refused_alike(tmp_path):
    async with serving(tmp_path) as server:
        share = server.app.state.share
        started, count = [], share.job_started
        share.job_started = lambda cli: (started.append(cli), count(cli))[-1]
        now = datetime.now(UTC)
        made = server.store.invite("Sam Lee", "builder", JETSON, now)
        server.store.set_ai(made.person_id, True, JETSON)
        server.keys["sam"] = secrets.token_hex(32)
        server.store.join(made.code, "Sam's laptop", hashlib.sha256(server.keys["sam"].encode()).hexdigest(), None,
                          "127.0.0.1", now)
        arm = server.store.create_project("arm", "subsystem")
        async with server.ws() as desk, server.ws("sam") as sam:
            await desk.send(server.ask())
            await sam.send(server.ask(project=arm))
            for app in (desk, sam):
                assert (await app.got.end(await job_of(app))).state == "done"
            assert started == ["claude", "claude"]   # Vlad's and Sam's, on the one plan
            server.store.set_share("claude", 0)   # as `ftccad-server limit claude 0` does
            await desk.send(server.ask(message="and a hole"))
            await sam.send(server.ask(message="and a hole", project=arm))
            errors = [await app.got.until(lambda m: isinstance(m, ErrorMsg)) for app in (desk, sam)]
        assert errors[0] == errors[1] == ErrorMsg(message="FTC CAD may not use Claude (share set to 0).",
                                                  refusal=Refusal(kind="share_used", cli="claude", share=0))
        assert share._plans["claude"].running == 0


async def test_a_laptop_whose_person_has_the_ai_off_is_refused_over_the_socket(server):
    server.store.set_ai(server.store.caller_for_key(server.keys["desk"]).person_id, False, JETSON)
    async with server.ws() as desk:
        await desk.send(server.ask())
        error = await desk.got.until(lambda m: isinstance(m, ErrorMsg))
    assert error == ErrorMsg(message=AI_OFF, refusal=None)
    assert desk.got == [error]   # never queued
    assert [p for p in server.launches if "app-server" not in p.argv] == []


# ---- the HTTP routes ----

async def test_health_models_and_no_docs(server):
    async with server.http() as http:
        assert (await http.get("/health")).json() == {"ok": True}
        models = (await http.get("/models")).json()
        assert len(models) == 8
        source = {"name": "BenchCAD", "url": "https://benchcad.com/leaderboard", "read_on": "2026-12-27"}
        assert models[0] == {
            "cli": "claude", "id": "fable", "label": "Claude Fable 5.2",
            "ranks": {"medium": None, "high": {"rank": 4, "score": 0.609, "about": True},
                      "max": {"rank": 2, "score": 0.835, "about": False}},
            "is_new": False, "scores_from": source}
        assert models[4] == {
            "cli": "codex", "id": "gpt-6.3-astra", "label": "GPT-6.3 Astra",
            "ranks": {"medium": None, "high": None, "max": None}, "is_new": True, "scores_from": source}
        for path in ("/docs", "/redoc", "/openapi.json", "/nope"):
            answer = await http.get(path)
            assert (answer.status_code, answer.json()) == (404, {"error": "There is nothing at this address."})
        answer = await http.delete("/projects")
        assert (answer.status_code, answer.json()) == (405, {"error": "This address can't do that."})


async def usage_of(http, *clis):
    """The rows of GET /usage, by program, as soon as these programs have answered."""
    while True:
        rows = {row["cli"]: row for row in (await http.get("/usage")).json()}
        if all(rows[cli]["checked_at"] for cli in clis):
            return rows
        await asyncio.sleep(0.02)


async def test_usage_comes_from_memory_and_is_fetched_behind_it(server, monkeypatch):
    monkeypatch.setattr(usage_module, "_now", lambda: datetime(2026, 12, 17, 20, 10, tzinfo=UTC))
    unknown = {"checked_at": None, "age_s": None, "limits": []}
    async with server.http() as http:
        assert server.launches == []
        assert (await http.get("/usage")).json() == [
            {"cli": "claude", "label": "Claude", "share": 100, **unknown},
            {"cli": "codex", "label": "GPT", "share": 100, **unknown}]
        rows = await usage_of(http, "claude", "codex")
    assert [row.pop("age_s") in (0, 1, 2) for row in rows.values()] == [True, True]
    assert list(rows.values()) == [
        {"cli": "claude", "label": "Claude", "checked_at": "2026-12-17T20:10:00+00:00", "share": 100, "limits": [
            {"window": "week", "model": None, "used_percent": 30, "resets_at": "2026-12-18T04:00:00+00:00",
             "ftccad_used": 0},
            {"window": "week", "model": "fable", "used_percent": 16, "resets_at": "2026-12-18T04:00:00+00:00",
             "ftccad_used": 0}]},
        {"cli": "codex", "label": "GPT", "checked_at": "2026-12-17T20:10:00+00:00", "share": 100, "limits": [
            {"window": "week", "model": None, "used_percent": 56, "resets_at": "2026-12-21T22:28:47+00:00",
             "ftccad_used": 0}]}]
    assert len(server.launches) == 2


async def test_a_finished_job_starts_a_check_of_its_program(server):
    async with server.ws() as desk:
        await desk.send(server.ask(model="gpt-6-luna"))
        job = await job_of(desk)
        await desk.got.end(job)
        while len(server.launches) < 2:
            await asyncio.sleep(0.01)
    assert server.launches[0].job_id == job
    assert "app-server" in server.launches[1].argv


async def test_a_check_that_hangs_delays_no_job_and_no_answer(tmp_path):
    async with serving(tmp_path) as server:
        for adapter in server.adapters.values():
            adapter.usage_mode = "usage_hang"
        async with server.http() as http, server.ws() as desk:
            await http.get("/usage")
            while len(server.launches) < 2:
                await asyncio.sleep(0.01)
            others = [server.store.create_project(name, "subsystem") for name in ("arm", "lift")]
            for project in others:   # as many as may run at once
                await desk.send(server.ask(project=project))
            for project in others:
                end = await desk.got.until(
                    lambda m: getattr(m, "state", None) == "done" and m.project_id == project)
                assert desk.got.states(end.job_id) == ["queued", "running", "done"]
            assert [row["checked_at"] for row in (await http.get("/usage")).json()] == [None, None]
        checks = server.launches[:2]
        assert all(running(process) for process in checks)
        began = time.monotonic()
    assert time.monotonic() - began < 8
    assert not any(running(process) for process in checks)


async def test_projects_can_be_made_listed_and_read(server):
    async with server.http() as http:
        made = (await http.post("/projects", json={"name": " Greifer 🤖 ", "kind": "robot"})).json()
        start = made["version"].pop("source")
        assert start == EMPTY_ROBOT
        created = made["version"].pop("created_at")
        assert made == {"id": made["id"], "name": "Greifer 🤖", "kind": "robot", "latest": 1, "version": {"n": 1}}
        assert (await http.get("/projects")).json() == [
            {"id": server.project, "name": "claw", "kind": "subsystem", "latest": 1},
            {"id": made["id"], "name": "Greifer 🤖", "kind": "robot", "latest": 1}]
        placed = robot_list(subsystem_item(server.project, 1))
        kept = await http.post(f"/projects/{made['id']}/versions",
                               json={"base_version": 1, "source": placed, "job_id": None})
        assert (kept.status_code, kept.json()) == (200, {"n": 2})
        newest = (await http.get(f"/projects/{made['id']}")).json()
        assert newest["latest"] == 2 and newest["version"]["n"] == 2 and newest["version"]["source"] == placed
        first = (await http.get(f"/projects/{made['id']}?version=1")).json()
        assert first["latest"] == 2
        assert first["version"] == {"n": 1, "source": start, "created_at": created}
        subsystem = (await http.get(f"/projects/{server.project}")).json()
        assert "def build(s):" in subsystem["version"]["source"]   # a subsystem still starts with code


@pytest.mark.parametrize("path, status, error", [
    ("/projects/nope", 404, "No such project."),
    ("/projects/{id}?version=7", 404, "No such version."),
    ("/projects/{id}?version=x", 400, "The request is not valid: version."),
    ("/projects/{id}?version=0", 400, "The request is not valid: version."),
    ("/projects/{id}?version=99999999999999999999999", 400, "The request is not valid: version."),
])
async def test_reading_what_is_not_there(server, path, status, error):
    async with server.http() as http:
        answer = await http.get(path.format(id=server.project))
        assert (answer.status_code, answer.json()) == (status, {"error": error})


@pytest.mark.parametrize("body, error", [
    (b'{"name": "a", ', "That is not valid JSON."),
    (b"", "The request is not valid."),
    (b'{"name": "a"}', "The request is not valid: kind."),
    (b'{"name": "a", "kind": "house"}', "The request is not valid: kind."),
    (b'{"name": 5, "kind": "robot"}', "The request is not valid: name."),
    (b'{"name": "  ", "kind": "robot"}', "The project needs a name."),
])
async def test_a_project_that_makes_no_sense_is_refused(server, body, error):
    async with server.http() as http:
        answer = await http.post("/projects", content=body, headers={"Content-Type": "application/json"})
        assert (answer.status_code, answer.json()) == (400, {"error": error})
        assert len((await http.get("/projects")).json()) == 1


async def test_half_an_emoji_is_never_an_error_in_the_server(server):
    """Every place that takes text."""
    is_json = {"Content-Type": "application/json"}
    versions = f"/projects/{server.project}/versions"
    async with server.http() as http:
        answer = await http.post("/projects", content=b'{"name": "a\\ud83d", "kind": "robot"}', headers=is_json)
        assert answer.json()["name"] == "a�"
        answer = await http.post("/projects", content=b'{"name": "a", "kind": "\\ud83d"}', headers=is_json)
        assert (answer.status_code, answer.json()) == (400, {"error": "The request is not valid: kind."})
        answer = await http.post(versions, content=b'{"base_version": 1, "source": "# \\ud83d"}', headers=is_json)
        assert answer.json() == {"n": 2}
        assert (await http.get(f"/projects/{server.project}")).json()["version"]["source"] == "# �"
        answer = await http.post(versions, headers=is_json,
                                 content=b'{"base_version": 2, "source": "x", "job_id": "\\ud83d"}')
        assert (answer.status_code, answer.json()) == (
            400, {"error": "That job is not from this project and laptop."})
        for method, path in (("GET", "/projects/%ED%A0%BD"), ("POST", "/projects/%ED%A0%BD/versions")):
            answer = await http.request(method, path, json={"base_version": 1, "source": "x"})
            assert (answer.status_code, answer.json()) == (404, {"error": "No such project."})
    server.mode("answer_only")
    async with server.ws() as desk:
        ask = json.loads(dump(server.ask("hi HALF")))
        await desk.send(json.dumps({**ask, "model": "\ud83d"}))
        assert await desk.error() == "The server does not know this model."
        await desk.send(json.dumps(ask).replace("HALF", "\\ud83d"))
        job = await job_of(desk)
        assert (await desk.got.end(job)).state == "done"
        assert "You wrote: hi �\n" in desk.got.text(job)


async def test_keeping_on_an_old_base_is_a_conflict(server):
    async with server.http() as http:
        url = f"/projects/{server.project}/versions"
        assert (await http.post(url, json={"base_version": 1, "source": PLATE})).json() == {"n": 2}
        for base in (1, 3):
            answer = await http.post(url, json={"base_version": base, "source": "other", "job_id": None})
            assert answer.status_code == 409
            assert answer.json() == {"error": "The project is already at version 2.", "latest": 2}
        answer = await http.post(f"/projects/{uuid.uuid4()}/versions", json={"base_version": 1, "source": "x"})
        assert (answer.status_code, answer.json()) == (404, {"error": "No such project."})
    assert server.store.get_version(server.project)["source"] == PLATE


async def test_a_kept_version_names_only_a_job_of_this_project_and_laptop(server):
    other_laptop, other_project = server.add_laptop("other"), server.store.create_project("arm", "subsystem")
    mine, elsewhere, theirs = (str(uuid.uuid4()) for _ in range(3))
    server.store.add_job(mine, server.project, server.laptop_id())
    server.store.add_job(elsewhere, other_project, server.laptop_id())
    server.store.add_job(theirs, server.project, server.laptop_id(other_laptop))
    async with server.http() as http:
        url = f"/projects/{server.project}/versions"
        for job in (elsewhere, theirs, str(uuid.uuid4()), "nonsense"):
            answer = await http.post(url, json={"base_version": 1, "source": PLATE, "job_id": job})
            assert (answer.status_code, answer.json()) == (
                400, {"error": "That job is not from this project and laptop."})
        assert (await http.post(url, json={"base_version": 1, "source": PLATE, "job_id": mine})).json() == {"n": 2}
    kept = server.store.get_version(server.project)
    assert (kept["job_id"], kept["laptop_id"]) == (mine, server.laptop_id())


# ---- robot projects: a checked list, changed only by leads and mentors ----

UNREADABLE = "The server can't read this robot list. Update the app."
NOT_SENT = "A CAD file of this robot isn't on the server yet. Press Keep again to send it."
NO_SUBSYSTEM = "A placed subsystem version isn't on the server."
NOT_THIS_JOB = "That job is not from this project and laptop."
ROBOT_STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\n#1=CARTESIAN_POINT('',(0.,0.,0.));\nENDSEC;\nEND-ISO-10303-21;\n"


def robot_list(*items) -> str:
    return json.dumps({"robot": 1, "items": list(items)})


def file_item(sha256: str, name="Robot 12-20-26") -> dict:
    return {"id": str(uuid.uuid4()), "kind": "file", "file": sha256, "name": name, "at": [0, 0, 0], "turn": [0, 0, 0]}


def subsystem_item(project: str, version: int, name="Intake") -> dict:
    return {"id": str(uuid.uuid4()), "kind": "subsystem", "project": project, "version": version, "name": name,
            "at": [0, 120, 40], "turn": [0, 0, 90]}


def teammate(server, name: str, position: str) -> str:
    """Someone with one laptop called `name`."""
    from test_team_api import person   # it imports this module, so not at the top
    return person(server, name, position, laptop=name)


async def test_a_new_robot_starts_with_an_empty_list(server):
    teammate(server, "Lea", "lead")
    async with server.http("Lea") as http:
        made = (await http.post("/projects", json={"name": "Robot", "kind": "robot"})).json()
        assert made["version"]["source"] == EMPTY_ROBOT == '{"robot": 1, "items": []}'
        assert (await http.get(f"/projects/{made['id']}?version=1")).json()["version"]["source"] == EMPTY_ROBOT
    assert server.store.project_kind(made["id"]) == "robot"
    assert server.store.project_kind(server.project) == "subsystem"


async def test_a_builder_cannot_keep_a_robot(server):
    robot = server.store.create_project("Robot", "robot")
    teammate(server, "Ben", "builder")
    teammate(server, "Noa", "none")
    teammate(server, "Lea", "lead")
    url, placed = f"/projects/{robot}/versions", robot_list(subsystem_item(server.project, 1))
    for laptop, position in (("Ben", "builder"), ("Noa", "none")):
        async with server.http(laptop) as http:
            answer = await http.post(url, json={"base_version": 1, "source": placed})
            assert (answer.status_code, answer.json()) == (403, {"error": people.refusal(position, "change_robot")})
            assert answer.json()["error"].startswith("Mechanical leads and mentors can change the robot. ")
    assert server.store.get_version(robot)["n"] == 1
    async with server.http("Lea") as http:
        answer = await http.post(url, json={"base_version": 1, "source": placed})
        assert (answer.status_code, answer.json()) == (200, {"n": 2})
    async with server.http() as http:   # Vlad, a mentor
        answer = await http.post(url, json={"base_version": 2, "source": EMPTY_ROBOT})
        assert (answer.status_code, answer.json()) == (200, {"n": 3})
    assert server.store.get_version(robot)["source"] == EMPTY_ROBOT


@pytest.mark.parametrize("source", [
    PLATE,
    '{"robot": 2, "items": []}',
    '{"robot": 1, "items": [], "name": "Robot"}',
    '{"robot": 1, "items": [{"id": "x"}]}',
    '{"robot": 1, "items": [{"kind": []}]}',   # not an error in the server: the same 400
    '{"robot": 1, "items": [{"kind": {}}]}',
    "",
])
async def test_a_robot_version_must_be_a_valid_list(server, source):
    robot = server.store.create_project("Robot", "robot")
    async with server.http() as http:
        answer = await http.post(f"/projects/{robot}/versions", json={"base_version": 1, "source": source})
        assert (answer.status_code, answer.json()) == (400, {"error": UNREADABLE})
    assert server.store.get_version(robot) == {**server.store.get_version(robot, 1), "n": 1}
    assert [p["latest"] for p in server.store.list_projects() if p["id"] == robot] == [1]


async def test_a_robot_keep_needs_its_files_on_the_server(server):
    robot = server.store.create_project("Robot", "robot")
    teammate(server, "Lea", "lead")
    sha = hashlib.sha256(ROBOT_STEP).hexdigest()
    url, placed = f"/projects/{robot}/versions", robot_list(file_item(sha), subsystem_item(server.project, 1))
    async with server.http("Lea") as http:
        answer = await http.post(url, json={"base_version": 1, "source": placed})
        assert (answer.status_code, answer.json()) == (400, {"error": NOT_SENT})
        assert server.store.get_version(robot)["n"] == 1
        sent = await http.put(f"/files/{sha}", content=ROBOT_STEP)
        assert sent.status_code == 200
        answer = await http.post(url, json={"base_version": 1, "source": placed})
        assert (answer.status_code, answer.json()) == (200, {"n": 2})
        other = hashlib.sha256(b"another robot").hexdigest()   # every file of the list, not only the first
        answer = await http.post(url, json={"base_version": 2, "source": robot_list(file_item(sha), file_item(other))})
        assert (answer.status_code, answer.json()) == (400, {"error": NOT_SENT})
    assert server.store.get_version(robot)["source"] == placed


async def test_a_placed_subsystem_must_be_a_kept_subsystem_version(server):
    robot, other_robot = (server.store.create_project(name, "robot") for name in ("Robot", "Old robot"))
    url = f"/projects/{robot}/versions"
    async with server.http() as http:
        for project, version in ((str(uuid.uuid4()), 1), (other_robot, 1), (server.project, 99),
                                 (server.project, 2), (server.project, 2**70)):
            answer = await http.post(url, json={"base_version": 1, "source": robot_list(
                subsystem_item(server.project, 1), subsystem_item(project, version))})
            assert (answer.status_code, answer.json()) == (400, {"error": NO_SUBSYSTEM}), (project, version)
        assert server.store.get_version(robot)["n"] == 1
        assert (await http.post(f"/projects/{server.project}/versions",
                                json={"base_version": 1, "source": PLATE})).json() == {"n": 2}
        placed = robot_list(subsystem_item(server.project, 2), subsystem_item(server.project, 1))
        answer = await http.post(url, json={"base_version": 1, "source": placed})
        assert (answer.status_code, answer.json()) == (200, {"n": 2})


async def test_a_robot_keep_cannot_name_a_job(server):
    robot = server.store.create_project("Robot", "robot")
    mine = str(uuid.uuid4())
    server.store.add_job(mine, robot, server.laptop_id())   # of this project and laptop: still no
    async with server.http() as http:
        for job in (mine, str(uuid.uuid4())):
            answer = await http.post(f"/projects/{robot}/versions",
                                     json={"base_version": 1, "source": EMPTY_ROBOT, "job_id": job})
            assert (answer.status_code, answer.json()) == (400, {"error": NOT_THIS_JOB})
    assert server.store.get_version(robot)["n"] == 1


async def test_a_robot_keep_on_an_old_base_is_a_conflict(server):
    robot = server.store.create_project("Robot", "robot")
    async with server.http() as http:
        url = f"/projects/{robot}/versions"
        assert (await http.post(url, json={"base_version": 1, "source": EMPTY_ROBOT})).json() == {"n": 2}
        answer = await http.post(url, json={"base_version": 1, "source": EMPTY_ROBOT})
        assert (answer.status_code, answer.json()) == (
            409, {"error": "The project is already at version 2.", "latest": 2})


async def test_an_older_robot_with_python_versions_can_get_a_list(server):
    """A robot made before lists has build123d starter code (and maybe more) as its versions: only what is kept
    now is checked."""
    robot = server.store.create_project("Robot", "robot")
    server.store.keep_version(robot, 1, PLATE, server.laptop_id(), None)
    async with server.http() as http:
        answer = await http.post(f"/projects/{robot}/versions", json={"base_version": 2, "source": EMPTY_ROBOT})
        assert (answer.status_code, answer.json()) == (200, {"n": 3})


async def test_subsystem_keeps_are_unchanged(server):
    teammate(server, "Ben", "builder")
    teammate(server, "Noa", "none")
    url = f"/projects/{server.project}/versions"
    async with server.http("Ben") as http:
        answer = await http.post(url, json={"base_version": 1, "source": PLATE})
        assert (answer.status_code, answer.json()) == (200, {"n": 2})
    async with server.http("Noa") as http:
        answer = await http.post(url, json={"base_version": 2, "source": PLATE})
        assert (answer.status_code, answer.json()) == (403, {"error": people.refusal("none", "keep")})
    async with server.http() as http:   # a subsystem's version is code: a list is not checked as one
        answer = await http.post(url, json={"base_version": 2, "source": '{"robot": 2}'})
        assert (answer.status_code, answer.json()) == (200, {"n": 3})
    assert server.store.get_version(server.project, 2)["source"] == PLATE


async def test_the_assistant_is_refused_on_a_robot(server):
    robot = server.store.create_project("Robot", "robot")
    async with server.ws() as desk:
        await desk.send(server.ask(project=robot))
        assert await desk.error() == ROBOT_NO_AI == "The assistant can't change a robot yet."
        await desk.send(server.ask())   # a subsystem still has the assistant
        job = await job_of(desk)
        assert (await desk.got.end(job)).state == "done"
    with sqlite3.connect(server.settings.db_path) as db:   # never queued
        assert db.execute("SELECT COUNT(*) FROM jobs WHERE project_id=?", (robot,)).fetchone() == (0,)


async def test_too_much_data_is_refused(server):
    url = f"/projects/{server.project}/versions"

    async def in_pieces():
        for _ in range(30):
            yield b" " * 100_000

    async with server.http() as http:
        answer = await http.post(url, json={"base_version": 1, "source": "x" * 200_001})
        assert (answer.status_code, answer.json()) == (
            400, {"error": "The design is too long. Use at most 200,000 characters."})
        for content in (b" " * 2_100_000, in_pieces()):   # with and without a length in the header
            answer = await http.post(url, content=content, headers={"Content-Type": "application/json"})
            assert (answer.status_code, answer.json()) == (413, {"error": "That is too much data for one request."})
        # Each of these characters is sent as 6 bytes, which still fits.
        answer = await http.post(url, content=json.dumps({"base_version": 1, "source": "ü" * 200_000}),
                                 headers={"Content-Type": "application/json"})
        assert answer.json() == {"n": 2}


async def test_an_error_in_the_server_is_a_plain_sentence(server, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("secret detail")

    monkeypatch.setattr(server.store, "list_projects", broken)
    async with server.http() as http:
        answer = await http.get("/projects")
        assert (answer.status_code, answer.json()) == (500, {"error": "Something went wrong on the server."})
        assert (await http.get("/health")).status_code == 200


BUSY = {"error": "The server is busy. Try again in a moment."}


async def test_a_busy_database_is_a_503_and_passes(server, monkeypatch):
    def busy(*_):
        raise Busy("database is locked")

    assert server.store.busy_timeout_s == 2   # the event loop waits this long at most
    async with server.http() as http:
        with locked(server.store):
            answer = await http.post("/projects", json={"name": "a", "kind": "robot"})
            assert (answer.status_code, answer.json()) == (503, BUSY)
            assert (await http.get("/projects")).status_code == 200   # reading goes on
        assert (await http.post("/projects", json={"name": "a", "kind": "robot"})).status_code == 200
        monkeypatch.setattr(server.store, "caller_for_key", busy)   # not a wrong key
        answer = await http.get("/health")
        assert (answer.status_code, answer.json()) == (503, BUSY)
        with pytest.raises(InvalidStatus) as refused:
            async with server.ws():
                pass
        assert refused.value.response.status_code == 503


# ---- the WebSocket ----

async def test_a_job_from_message_to_kept_version(server):
    async with server.ws() as desk, server.http() as http:
        await desk.send(server.ask())
        job = await job_of(desk)
        assert (await desk.got.end(job)).state == "done"
        assert desk.got.states(job) == ["queued", "running", "done"]
        assert desk.got.text(job).startswith("I'll make the plate.")
        [proposal] = desk.got.proposals(job)
        assert proposal == JobProposal(job_id=job, project_id=server.project, base_version=1, source=PLATE,
                                       report=report_for(PLATE))
        async with server.ws() as again:   # until it is kept, a returning laptop sees the offer again
            await again.got.until(lambda m: m == proposal)
        kept = await http.post(f"/projects/{server.project}/versions",
                               json={"base_version": 1, "source": proposal.source, "job_id": job})
        assert kept.json() == {"n": 2}
    async with server.ws() as again:
        await again.send(JobStop(job_id=job))
        assert await again.error() == "That job is not running."
        assert len(again.got) == 1   # nothing was sent again


@pytest.mark.parametrize("answer", ["keep", "dismiss"])
async def test_a_result_survives_a_restart_until_the_laptop_has_dealt_with_it(tmp_path, answer):
    async with serving(tmp_path) as server:
        server.mode("plate_then_wait")
        async with server.ws() as desk:
            await desk.send(server.ask(str(tmp_path / "go")))
            job = await job_of(desk)
            await desk.got.said(job, "ready")
        (tmp_path / "go").touch()
        await asyncio.wait(server.app.state.jobs._tasks)
    async with serving(tmp_path, before=server) as server, server.ws() as desk, server.http() as http:
        await desk.got.end(job)
        proposal = JobProposal(job_id=job, project_id=server.project, base_version=1, source=PLATE,
                               report=report_for(PLATE))
        assert [type(m) for m in desk.got] == [JobProposal, JobText, JobStateMsg]   # the change before the end
        assert desk.got.proposals(job) == [proposal]
        assert desk.got.states(job) == ["done"] and desk.got.text(job) == "The plate is ready."
        if answer == "keep":
            kept = await http.post(f"/projects/{server.project}/versions",
                                   json={"base_version": 1, "source": proposal.source, "job_id": job})
            assert kept.json() == {"n": 2}
        else:
            await desk.send(JobDismiss(job_id=job))
            await desk.send("{nope")
            assert await desk.error() == "That is not valid JSON."   # so the dismiss was handled
    async with serving(tmp_path, before=server) as server, server.ws() as desk:
        await desk.send("{nope")
        await desk.error()
        assert len(desk.got) == 1   # nothing was sent before it


async def test_a_kept_job_stays_away_even_if_its_end_was_never_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs_module, "SAVE_PAUSES_S", (0.01,))
    async with serving(tmp_path) as server:
        async with server.ws() as desk, server.http() as http:
            await desk.send(server.ask())
            job = await job_of(desk)
            with locked(server.store):
                assert (await desk.got.end(job)).state == "done"
            assert server.store.get_job(job)["state"] != "done"
            [proposal] = desk.got.proposals(job)
            kept = await http.post(f"/projects/{server.project}/versions",
                                   json={"base_version": 1, "source": proposal.source, "job_id": job})
            assert kept.json() == {"n": 2}
    async with serving(tmp_path, before=server) as server, server.ws() as desk:
        await desk.send("{nope")
        await desk.error()
        assert len(desk.got) == 1   # nothing was sent before it


async def test_a_version_that_names_a_running_job_does_not_hide_its_result(server, tmp_path):
    server.mode("gate")
    async with server.ws() as desk, server.http() as http:
        await desk.send(server.ask(str(tmp_path / "go")))
        job = await job_of(desk)
        kept = await http.post(f"/projects/{server.project}/versions",
                               json={"base_version": 1, "source": "# mine", "job_id": job})
        assert kept.json() == {"n": 2}
        (tmp_path / "go").touch()
        assert (await desk.got.end(job)).state == "done"
    assert [result["id"] for result in server.store.unseen_results()] == [job]


async def test_a_bad_message_gets_an_error_and_the_connection_stays(server):
    async with server.ws() as desk:
        for bad, error in [("{nope", "That is not valid JSON."), ('{"type": "job.explode"}', "Bad message."),
                           ('{"type": "job.stop", "job_id": "x"}', "Bad message: job_id."),
                           (b"\x00\x01", "Bad message."),
                           (json.dumps({"type": "x" * 17_000_000}), "Bad message."),
                           (server.ask(project=str(uuid.uuid4())), "No such project."),
                           (server.ask(" "), "Write a message first.")]:
            desk.got.clear()
            await desk.send(bad)
            assert await desk.error() == error
        await desk.send(server.ask())
        assert (await desk.got.end(await job_of(desk))).state == "done"


async def test_an_error_in_the_server_keeps_the_connection(server, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("secret detail")

    async with server.ws() as desk:
        monkeypatch.setattr(server.store, "get_version", broken)
        await desk.send(server.ask())
        assert await desk.error() == "Something went wrong on the server."
        monkeypatch.undo()
        await desk.send(server.ask())
        assert (await desk.got.end(await job_of(desk))).state == "done"


async def test_a_message_over_32_mb_closes_the_connection(server):
    async with server.ws() as desk:
        with contextlib.suppress(ConnectionClosed):
            await desk.send("x" * (32 * 2**20 + 1))
        assert await desk.closed() == 1009


async def test_a_project_takes_one_job_at_a_time(server):
    server.mode("hang")
    async with server.ws() as desk:
        await desk.send(server.ask())
        await job_of(desk)
        await desk.send(server.ask())
        assert await desk.error() == "This project already has a job running."


async def test_laptop_cannot_stop_another_laptops_job(server):
    server.mode("hang")
    server.add_laptop("other")
    async with server.ws() as desk, server.ws("other") as other:
        await desk.send(server.ask())
        job = await job_of(desk)
        await desk.got.said(job, "Programs:")
        await other.send(JobStop(job_id=job))
        assert await other.error() == "That job is not running."
        assert running(server.launches[0])
        await desk.send(JobStop(job_id=job))
        assert (await desk.got.end(job)).state == "stopped"
        assert not running(server.launches[0])


async def test_a_laptop_that_drops_out_and_returns_finishes_its_job(server):
    async with server.ws() as desk:
        desk.answer = lambda call: None
        await desk.send(server.ask())
        job = await job_of(desk)
        call = await desk.call()
        desk.ws.transport.abort()   # the Wi-Fi is gone
        await desk.closed()
    async with server.ws() as back:
        assert (await back.got.end(job)).state == "done"
        assert await back.call() == call
        assert len(back.got.proposals(job)) == 1
        assert back.got.text(job).startswith("I'll make the plate.\n\nThe plate is")
    assert [process.job_id for process in server.launches].count(job) == 1


async def test_a_second_connection_replaces_the_first(server):
    async with server.ws() as first:
        first.answer = lambda call: None
        await first.send(server.ask())
        job = await job_of(first)
        await first.call()
        async with server.ws() as second:
            await first.closed()
            assert (await second.got.end(job)).state == "done"


async def test_a_half_open_connection_is_noticed(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "PING_S", 0.2)
    async with serving(tmp_path) as server, server.ws() as desk:
        desk.answer = lambda call: None
        await desk.send(server.ask())
        job = await job_of(desk)
        await desk.call()
        desk.ws.transport.pause_reading()   # it answers no pings, but nothing closes the connection
        hub = server.app.state.hub
        await hub._laptop(server.laptop_id()).connection._gone.wait()
        desk.ws.transport.abort()
        async with server.ws() as back:
            assert (await back.got.end(job)).state == "done"


def test_pings_and_message_limit_of_the_real_server():
    assert (app_module.PING_S, app_module.MAX_WS_MESSAGE, app_module.KEY_CHECK_S) == (20, 32 * 2**20, 30)


async def test_a_removed_laptop_is_disconnected_and_its_job_stopped_without_a_message(server, monkeypatch):
    monkeypatch.setattr(app_module, "KEY_CHECK_S", 0.1)
    server.mode("hang")
    async with server.ws() as desk:
        await desk.send(server.ask())
        job = await job_of(desk)
        await desk.got.said(job, "Programs:")
        Store(server.settings.db_path).remove_laptop("desk")   # like the command in another process
        assert await desk.closed() == 1008
    await server.launches[0].wait()
    with pytest.raises(InvalidStatus):
        async with server.ws():
            pass


async def test_a_busy_database_does_not_look_like_a_removed_laptop(server, monkeypatch):
    monkeypatch.setattr(app_module, "KEY_CHECK_S", 0.02)
    checks, twice = [], asyncio.Event()

    def busy(*_):
        checks.append(1)
        if len(checks) == 2:
            twice.set()
        raise Busy("database is locked")

    async with server.ws() as desk:
        with monkeypatch.context() as patch:
            patch.setattr(server.store, "caller", busy)   # what the connection reads after every message
            await twice.wait()
            await desk.send("{nope")
            assert await desk.error() == "That is not valid JSON."
        with locked(server.store):
            desk.got.clear()
            await desk.send(server.ask())
            assert await desk.error() == BUSY["error"]
        await desk.send(server.ask())
        assert (await desk.got.end(await job_of(desk))).state == "done"


async def test_a_laptop_removed_while_it_is_away_has_its_job_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(app_module, "KEY_CHECK_S", 0.02)
    async with serving(tmp_path) as server:
        server.mode("hang")
        async with server.ws() as desk:
            await desk.send(server.ask())
            await desk.got.said(await job_of(desk), "Programs:")
        real, failed = server.store.has_laptop, asyncio.Event()

        def busy(*_):
            failed.set()
            raise Busy("database is locked")

        monkeypatch.setattr(server.store, "has_laptop", busy)
        server.store.remove_laptop("desk")
        await failed.wait()   # a check that fails does not stop the job, and not the checking
        assert running(server.launches[0])
        monkeypatch.setattr(server.store, "has_laptop", real)
        await server.launches[0].wait()


async def test_a_removed_laptops_next_message_is_not_obeyed(server):
    server.add_laptop("other")
    async with server.ws() as desk:
        await desk.send("{nope")
        await desk.error()            # it is connected
        server.store.remove_laptop("desk")
        await desk.send(server.ask())
        assert await desk.closed() == 1008
        assert server.launches == []
        assert len(desk.got) == 1


# ---- the two listeners ----

@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
async def test_mcp_port_is_loopback_only(tmp_path, host):
    """::1 stands for the Tailscale address: the MCP port must not follow the public one."""
    async with serving(tmp_path, host) as server:
        async with server.http() as http:
            assert (await http.get("/health")).json() == {"ok": True}
        assert listening() == {(host, server.settings.public_port), ("127.0.0.1", server.settings.mcp_port)}
        async with httpx2.AsyncClient() as client:
            answer = await client.post(f"http://127.0.0.1:{server.settings.mcp_port}/mcp",
                                       headers={"Authorization": f"Bearer {server.keys['desk']}"})
            assert answer.status_code == 401   # a laptop's key is not a job's token


@pytest.mark.parametrize("taken", ["public_port", "mcp_port"])
async def test_if_one_port_is_taken_neither_stays_open(tmp_path, taken):
    settings = Settings(tmp_path / "data", "127.0.0.1", free_port(), free_port())
    ports = {"public_port": settings.public_port, "mcp_port": settings.mcp_port}
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", ports.pop(taken)))
        busy.listen()
        with pytest.raises(ConfigError, match=f"^Could not open port {getattr(settings, taken)} on 127.0.0.1: "):
            await serve(create_app(settings, {}, Launches()), settings, asyncio.Event())
    with socket.socket() as other:
        other.bind(("127.0.0.1", ports.popitem()[1]))


class Command:
    """`serve_fake.py` as a program of its own, for signals and logs."""

    def __init__(self, tmp_path):
        self.settings = Settings(tmp_path / "data", "127.0.0.1", free_port(), free_port())
        self.env = {**os.environ, "FTCCAD_DATA_DIR": str(tmp_path / "data"),
                    "FTCCAD_PUBLIC_PORT": str(self.settings.public_port),
                    "FTCCAD_MCP_PORT": str(self.settings.mcp_port)}
        self.store = Store(self.settings.db_path)
        self.key = self.store.add_laptop("desk")
        ai_on(self.store, self.key)
        self.project = self.store.create_project("claw", "subsystem")
        for cli in ("claude", "codex"):   # as before shares
            self.store.set_share(cli, 100)

    @contextlib.asynccontextmanager
    async def run(self, mode):
        process = await asyncio.create_subprocess_exec(
            sys.executable, SERVE_FAKE, mode, env=self.env, stderr=asyncio.subprocess.PIPE)
        try:
            log = await process.stderr.readuntil(b"The server is running")
            process.log = asyncio.create_task(process.stderr.read())
            yield process
        finally:
            if process.returncode is None:
                process.terminate()
            await process.wait()
        self.log = (log + await process.log).decode()

    @contextlib.asynccontextmanager
    async def ws(self):
        async with connect(f"ws://127.0.0.1:{self.settings.public_port}/ws",
                           additional_headers={"Authorization": f"Bearer {self.key}"}) as ws:
            yield App(ws)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
async def test_a_signal_stops_the_programs_then_the_server_and_the_next_start_tells_the_laptop(tmp_path, sig):
    command = Command(tmp_path)
    async with command.run("hang") as process, command.ws() as desk:
        await desk.send(JobStart(project_id=command.project, base_version=1, message="my secret wish",
                                 model="opus", effort="high"))
        job = await job_of(desk)
        pids = [int(p) for p in (await desk.got.said(job, "Programs:")).split()[-2:]]
        began = time.monotonic()
        process.send_signal(sig)
        assert await process.wait() == 0
        assert time.monotonic() - began < 10
        assert await desk.closed() == 1012   # "the server is restarting"
        for pid in pids:
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
        assert desk.got.states(job) == ["queued", "running", "failed"]
    assert f"job {job}: running" in command.log
    for secret in (command.key, "secret wish", "build123d", "Working.", "Traceback"):
        assert secret not in command.log
    with sqlite3.connect(command.store.path) as db:
        assert db.execute("SELECT source FROM drafts WHERE job_id=?", (job,)).fetchone() == (PLATE,)
    db.close()
    async with command.run("plate"), command.ws() as desk:
        end = await desk.got.end(job)
        assert (end.state, end.reason) == ("failed", "The server was restarted.")


async def test_an_update_stops_the_server_only_when_no_job_runs(tmp_path):
    """SIGUSR1 (update.py): the server decides and stops in one step, so no job can start in between."""
    command = Command(tmp_path)
    done = tmp_path / "go on"
    (tmp_path / "switch.json").touch()   # the update waits for the answer
    async with command.run("gate") as process, command.ws() as desk:
        await desk.send(JobStart(project_id=command.project, base_version=1, message=str(done),
                                 model="opus", effort="high"))
        job = await job_of(desk)
        await desk.got.until(lambda m: getattr(m, "state", None) == "running")
        process.send_signal(signal.SIGUSR1)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(process.wait(), 1)
        done.touch()
        assert (await desk.got.end(job)).state == "done"   # the job went on, and ended as always
        began = time.monotonic()
        process.send_signal(signal.SIGUSR1)
        assert await process.wait() == 0   # not a failure, so systemd does not start it again
        assert time.monotonic() - began < 10
        assert await desk.closed() == 1012   # "the server is restarting"
    assert "A job runs, so the server does not stop for an update." in command.log
    assert "No job runs: the server stops for an update." in command.log


async def test_a_server_that_hears_the_update_too_late_is_started_again(tmp_path):
    """Its loop stood still for longer than the update waits. Nobody but systemd starts it then, and only after a
    failure (Restart=on-failure)."""
    command = Command(tmp_path)
    async with command.run("plate") as process:
        process.send_signal(signal.SIGUSR1)   # and there is no switch.json any more
        assert await process.wait() == 1
    assert "The update did not wait for this stop" in command.log and "Traceback" not in command.log


HANGS = """import re, sys, threading, time
import ftccad_server.app as app_module
from ftccad_server import admin
from ftccad_server.config import Settings
from pathlib import Path
hang = {{"a thread that goes on": lambda: time.sleep(60),
        "a thread that keeps Python's lock": lambda: re.match("(a|aa)+$", "a" * 60 + "b")}}[{what!r}]
real = app_module.serve
async def serve(app, settings, stop):
    await real(app, settings, stop)
    threading.Thread(target=hang).start()   # as one that still reads what a shop sent
app_module.serve = serve
admin.UPDATE_STOP_S = 1
admin.run_server(Settings(Path({data!r}), "127.0.0.1", {port}, {mcp}), {{}}, None)
"""


@pytest.mark.parametrize("what", ["a thread that goes on", "a thread that keeps Python's lock"])
async def test_a_server_that_hangs_when_it_stops_for_an_update_ends_and_is_started_again(tmp_path, what):
    """Its port is closed by then, so nothing may keep it: not a thread, although the event loop is gone. Exit code 1 is
    a failure for systemd, which starts it again (Restart=on-failure), also if the updater has given up waiting."""
    script = HANGS.format(what=what, data=str(tmp_path / "data"), port=free_port(), mcp=free_port())
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", script, stderr=asyncio.subprocess.PIPE)
    try:
        await process.stderr.readuntil(b"The server is running")
        process.send_signal(signal.SIGUSR1)
        log = await asyncio.wait_for(process.stderr.read(), 10)
        assert await process.wait() == 1
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    assert b"the server stops for an update" in log and b"File \"<string>\", line " in log   # and where it hung


async def test_a_new_reading_of_the_board_shows_without_a_restart(server, tmp_path, monkeypatch):
    updated = tmp_path / "models.json"
    monkeypatch.setattr(models_module, "UPDATED_FILE", updated)
    source = {"name": "BenchCAD", "url": "https://benchcad.com/leaderboard", "read_on": "2027-01-05"}
    async with server.http() as http:
        before = (await http.get("/models")).json()
        updated.write_text(json.dumps({"scores_from": source, "models": [
            {"cli": "claude", "id": "opus", "label": before[1]["label"], "scores": {"max": {"score": 0.99}}}]}))
        after = (await http.get("/models")).json()
    assert [model["id"] for model in after] == [model["id"] for model in before]
    assert after[1]["ranks"] == {"medium": None, "high": None, "max": {"rank": 1, "score": 0.99, "about": False}}
