"""Jobs with the real hub, tool server, store and adapters. The AI program is fake_cli.py, a real
process that calls the real MCP endpoint; only the laptop's socket is replaced."""
import asyncio
import contextlib
import hashlib
import os
import secrets
import sqlite3
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import uvicorn

import ftccad_server.jobs as jobs_module
from fake_cli import BAD_PLATE, LIMIT_TEXT, MODEL_TEXT, PLATE, fake_adapters
from ftccad_server.hub import Hub
from ftccad_server.jobs import Jobs, Refused, _short, _Visible, refusal_text
from ftccad_server.launch import local_launcher
from ftccad_server.people import AI_OFF
from ftccad_server.protocol import (
    JobProposal, JobStart, JobStateMsg, JobText, Refusal, Report, ToolCall, ToolError, ToolResult,
)
from ftccad_server.share import Share
from ftccad_server.store import JETSON, REMOVED_LAPTOP
from ftccad_server.tools import ToolServer
from ftccad_server.usage import Limit, read_claude

ENDED = ("done", "failed", "stopped")


def report_for(source: str) -> Report:
    """A report that shows which source it was made from."""
    return Report(sizes={"chars": float(len(source))}, total_size=[1.0, 1.0, 1.0],
                  parts=[], holes=[], poses=[], connections=0)


def good(call: ToolCall) -> ToolResult:
    return ToolResult(call_id=call.call_id, ok=True, report=report_for(call.source))


class Messages(list):
    """What was sent, with a way to wait for something."""

    def __init__(self):
        super().__init__()
        self._news = asyncio.Event()

    def append(self, message):
        super().append(message)
        self._news.set()
        self._news = asyncio.Event()

    async def until(self, test):
        while True:
            for message in self:
                if test(message):
                    return message
            await self._news.wait()

    async def state(self, job_id, *states):
        return await self.until(lambda m: isinstance(m, JobStateMsg) and m.job_id == job_id and m.state in states)

    async def end(self, job_id):
        return await self.state(job_id, *ENDED)

    async def said(self, job_id, part):
        await self.until(lambda m: isinstance(m, JobText) and part in self.text(job_id))
        return self.text(job_id)

    def states(self, job_id):
        return [m.state for m in self if isinstance(m, JobStateMsg) and m.job_id == job_id]

    def text(self, job_id):
        """Put together the way the app does it."""
        text = ""
        for m in self:
            if isinstance(m, JobText) and m.job_id == job_id:
                text = m.text if m.reset else text + m.text
        return text

    def proposals(self, job_id):
        return [m for m in self if isinstance(m, JobProposal) and m.job_id == job_id]


class WatchedHub(Hub):
    """The real hub; it only notes what the server sends, also while no laptop is there."""

    def __init__(self, laptop_wait_s):
        super().__init__(laptop_wait_s)
        self.sent = Messages()

    async def send(self, laptop_id, message):
        self.sent.append(message)
        await super().send(laptop_id, message)


class Laptop:
    """The app on one laptop: notes the messages and answers tool calls with `answer`."""

    def __init__(self, hub, laptop_id):
        self.hub, self.id = hub, laptop_id
        self.got = Messages()
        self.calls: list[ToolCall] = []
        self.tasks: set[asyncio.Task] = set()
        self.connection = None
        self.answer = self.default

    async def join(self):
        self.connection = await self.hub.connect(self.id, self._send)
        return self

    async def leave(self):
        await self.hub.disconnect(self.connection)

    async def _send(self, message):
        self.got.append(message)
        if isinstance(message, ToolCall):
            self.calls.append(message)
            task = asyncio.create_task(self._work(message))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _work(self, call):
        result = await self.answer(call)
        if result is not None:
            self.hub.resolve(self.id, result)

    @staticmethod
    async def default(call):
        if call.source == BAD_PLATE:
            return ToolResult(call_id=call.call_id, ok=False,
                              error=ToolError(kind="build", message="KeyError: 'wdith'", line=6))
        return good(call)


class Launches(list):
    """The real launcher; it notes every start, how many programs ran at once, and when one is
    being cleared away."""

    def __init__(self):
        super().__init__()
        self.most_at_once = 0
        self.clearing = asyncio.Event()

    async def __call__(self, job_id, cli, argv, env):
        process = await local_launcher(job_id, cli, argv, env)
        process.job_id, process.argv, process.env = job_id, argv, env
        really_stop = process.stop

        async def stop():
            self.clearing.set()
            await really_stop()

        process.stop = stop
        self.append(process)
        self.most_at_once = max(self.most_at_once, sum(running(p) for p in self))
        return process


def running(process) -> bool:
    """Whether the program, or anything it started, is still there."""
    try:
        os.killpg(process._group, 0)
    except (ProcessLookupError, PermissionError):   # macOS: PermissionError if it has ended, but only just
        return False
    return True


class Rig:
    def __init__(self, store, hub, tools, port, make_jobs):
        self.store, self.hub, self.tools, self.port = store, hub, tools, port
        self.launches = Launches()
        self.make_jobs = make_jobs
        self.jobs: Jobs = None
        self.project = store.create_project("claw", "subsystem")
        self.desk = self.new_laptop("desk")

    def mode(self, mode, **options):
        self.adapters = fake_adapters(mode, self.port)
        self.jobs = self.make_jobs(self, **options)
        return self

    def change_mode(self, mode):
        for adapter in self.adapters.values():
            adapter.mode = mode

    def new_laptop(self, name):
        return Laptop(self.hub, self.store.laptop_for_key(self.store.add_laptop(name)))

    async def start(self, message="make a plate", project=None, model="opus", laptop=None, version=1):
        return await self.jobs.start((laptop or self.desk).id, JobStart(
            project_id=project or self.project, base_version=version, message=message, model=model, effort="high"))

    def draft(self, job_id):
        with sqlite3.connect(self.store.path) as db:
            row = db.execute("SELECT source FROM drafts WHERE job_id=?", (job_id,)).fetchone()
        db.close()
        return row[0] if row else None


def people_rules(rig, people):
    """With `people`, each job is held to its person's position and AI switch, as in the app."""
    return {"caller": rig.store.caller} if people else {}


def make_jobs(rig, max_jobs=2, people=False):
    return Jobs(rig.store, rig.hub, rig.tools, rig.adapters, rig.launches, max_jobs=max_jobs, laptop_wait_s=1800,
                **people_rules(rig, people))


@pytest.fixture
async def rig(store):
    hub = WatchedHub(laptop_wait_s=1800)
    tools = ToolServer(hub)
    server = uvicorn.Server(uvicorn.Config(tools.asgi_app(), host="127.0.0.1", port=0, log_config=None,
                                           lifespan="on", timeout_graceful_shutdown=2))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    rig = Rig(store, hub, tools, server.servers[0].sockets[0].getsockname()[1], make_jobs)
    await rig.desk.join()
    yield rig
    await rig.jobs.close()
    server.should_exit = True
    await serving
    assert not any(running(process) for process in rig.launches)


# ---- how a job ends ----

async def test_an_answer_only_is_done_without_a_proposal(rig):
    job = await rig.mode("answer_only").start("how thick is it?")
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("done", None)
    assert rig.desk.got.states(job) == ["queued", "running", "done"]
    assert "You wrote: how thick is it?" in rig.desk.got.text(job)
    assert rig.desk.got.proposals(job) == [] and rig.desk.calls == []
    assert rig.draft(job) is None
    assert rig.store.get_job(job)["state"] == "done"


async def test_a_change_it_ran_is_proposed_then_done(rig):
    job = await rig.mode("plate").start()
    assert (await rig.desk.got.end(job)).state == "done"
    assert rig.desk.got.proposals(job) == [JobProposal(
        job_id=job, project_id=rig.project, base_version=1, source=PLATE, report=report_for(PLATE))]
    assert isinstance(rig.desk.got[-2], JobProposal) and rig.desk.got[-1].state == "done"
    assert len(rig.desk.calls) == 1
    assert rig.draft(job) is None
    assert rig.desk.got.text(job) == (
        "I'll make the plate.\n\nThe plate is 60 x 40 x 6 mm, with two 5 mm holes 40 mm apart.")
    assert rig.store.get_version(rig.project)["n"] == 1   # only the student keeps a version


async def test_codex_output_works_the_same(rig):
    job = await rig.mode("plate").start(model="gpt-6-luna")
    assert (await rig.desk.got.end(job)).state == "done"
    assert len(rig.desk.got.proposals(job)) == 1
    assert rig.desk.got.text(job).startswith("I'll make the plate.\n\nThe plate is")


async def test_a_change_it_did_not_run_is_run_once_then_proposed(rig):
    job = await rig.mode("unverified").start()
    assert (await rig.desk.got.end(job)).state == "done"
    assert [(c.tool, c.source) for c in rig.desk.calls] == [("run_design", PLATE)]
    assert [p.report for p in rig.desk.got.proposals(job)] == [report_for(PLATE)]
    assert rig.draft(job) is None


async def test_a_change_it_did_not_run_and_that_fails_is_a_failed_job(rig):
    job = await rig.mode("unverified_bad").start()
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("failed", "The design has an error on line 6: KeyError: 'wdith'")
    assert len(rig.desk.calls) == 1
    assert rig.desk.got.proposals(job) == []
    assert rig.draft(job) == BAD_PLATE


async def test_a_reached_limit_fails_with_the_programs_own_words_and_saves_the_draft(rig):
    job = await rig.mode("limit").start()
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("failed", LIMIT_TEXT)
    assert rig.desk.got.proposals(job) == [] and rig.desk.calls == []
    assert rig.draft(job) == PLATE
    assert rig.store.get_job(job)["reason"] == LIMIT_TEXT


async def test_every_end_of_a_job_is_told_once_its_program_is_gone(rig):
    rig.mode("limit")
    ended = []
    rig.jobs._on_end = lambda cli: ended.append((cli, running(rig.launches[-1])))
    await rig.desk.got.end(await rig.start(model="gpt-6-luna"))
    rig.change_mode("hang")
    job = await rig.start()
    await rig.desk.got.said(job, "Programs:")
    assert ended == [("codex", False)]
    await rig.jobs.stop(rig.desk.id, job)
    assert (await rig.desk.got.end(job)).state == "stopped"
    assert ended == [("codex", False), ("claude", False)]


async def test_a_failure_without_a_change_saves_no_draft(rig):
    job = await rig.mode("login").start()
    assert (await rig.desk.got.end(job)).reason == "Not logged in · Please run /login then try again"
    assert rig.draft(job) is None


@pytest.mark.parametrize("mode, model, reason", [
    ("crash", "opus", "Error: the disk is full"),                       # the last line of stderr
    ("trouble", "gpt-6-luna", "Connection failed: no network"),         # the last trouble comes first
    ("silent_crash", "opus", "The assistant stopped without saying why."),
    ("silent_exit", "opus", "The assistant stopped without saying why."),
    ("bad_exit", "opus", "Error: the chat could not be saved"),
    ("leaves_helper", "opus", "Killed: out of memory"),
])
async def test_a_bad_end_without_a_message_still_has_a_plain_reason(rig, mode, model, reason):
    job = await rig.mode(mode).start(model=model)
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("failed", reason)
    assert rig.desk.got.proposals(job) == []
    assert rig.draft(job) == (PLATE if mode in ("silent_exit", "bad_exit") else None)


async def test_trouble_is_not_the_end(rig):
    job = await rig.mode("recovers").start(model="gpt-6-luna")
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("done", None)
    assert rig.desk.got.text(job) == "It worked after all."


async def test_a_laptop_that_stays_away_fails_the_job(rig):
    rig.hub._laptop_wait_s = 0.3

    async def vanish(call):
        await rig.desk.leave()

    rig.desk.answer = vanish
    job = await rig.mode("plate").start()
    end = await rig.hub.sent.end(job)
    assert (end.state, end.reason) == ("failed", "Laptop was offline for 30 minutes")
    assert rig.hub.sent.states(job) == ["queued", "running", "waiting_laptop", "failed"]
    assert rig.draft(job) == PLATE
    assert rig.hub.sent.proposals(job) == []
    assert not running(rig.launches[0])


async def test_a_laptop_that_is_away_when_the_server_runs_the_design_itself(rig):
    rig.hub._laptop_wait_s = 0.3
    await rig.desk.leave()
    job = await rig.mode("unverified").start()
    end = await rig.hub.sent.end(job)
    assert (end.state, end.reason) == ("failed", "Laptop was offline for 30 minutes")
    assert rig.draft(job) == PLATE


def test_the_offline_text_names_the_real_wait():
    assert jobs_module.offline_text(1800) == "Laptop was offline for 30 minutes"
    assert jobs_module.offline_text(600) == "Laptop was offline for 10 minutes"
    assert jobs_module.offline_text(20) == "Laptop was offline too long"


# ---- stop ----

@pytest.mark.parametrize("mode", ["hang", "stubborn"])
async def test_stop_ends_the_program_within_5_seconds_and_saves_the_draft(rig, mode):
    job = await rig.mode(mode).start()
    pids = [int(p) for p in (await rig.desk.got.said(job, "Programs:")).split()[-2:]]
    began = time.monotonic()
    assert await rig.jobs.stop(rig.desk.id, job) is True
    end = await rig.desk.got.end(job)
    assert time.monotonic() - began < 5
    assert (end.state, end.reason) == ("stopped", None)
    assert len(pids) == 2
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
    assert rig.draft(job) == PLATE
    assert rig.store.get_job(job)["state"] == "stopped"
    assert await rig.jobs.stop(rig.desk.id, job) is False   # it has ended already


async def test_stop_while_the_program_is_cleared_away_still_counts(rig):
    job = await rig.mode("slow_helper").start()
    await rig.launches.clearing.wait()   # it finished well; only its helper is still there
    assert await rig.jobs.stop(rig.desk.id, job) is True
    assert (await rig.desk.got.end(job)).state == "stopped"
    assert rig.desk.got.proposals(job) == [] and rig.draft(job) == PLATE


async def test_stop_while_queued_never_starts_the_program(rig, tmp_path):
    rig.mode("gate", max_jobs=1)
    first = await rig.start(str(tmp_path / "go"))
    await rig.desk.got.state(first, "running")
    second = await rig.start(project=rig.store.create_project("arm", "subsystem"))
    await rig.desk.got.state(second, "queued")
    assert await rig.jobs.stop(rig.desk.id, second) is True
    assert (await rig.desk.got.end(second)).state == "stopped"
    assert rig.desk.got.states(second) == ["queued", "stopped"]
    (tmp_path / "go").touch()
    assert (await rig.desk.got.end(first)).state == "done"
    assert [p.job_id for p in rig.launches] == [first]


async def test_stop_while_the_laptop_is_away(rig):
    async def vanish(call):
        await rig.desk.leave()

    rig.desk.answer = vanish
    job = await rig.mode("plate").start()
    await rig.hub.sent.state(job, "waiting_laptop")
    assert await rig.jobs.stop(rig.desk.id, job) is True
    assert (await rig.hub.sent.end(job)).state == "stopped"
    assert not running(rig.launches[0])
    assert rig.draft(job) == PLATE
    back = await Laptop(rig.hub, rig.desk.id).join()
    assert back.got.states(job) == ["stopped"]   # it hears how it ended
    assert back.calls == []


async def test_stop_while_the_server_runs_the_design_itself(rig):
    held = asyncio.Event()

    async def hold(call):
        held.set()

    rig.desk.answer = hold
    job = await rig.mode("unverified").start()
    await held.wait()
    assert await rig.jobs.stop(rig.desk.id, job) is True
    assert (await rig.desk.got.end(job)).state == "stopped"
    assert rig.draft(job) == PLATE and rig.desk.got.proposals(job) == []


async def test_a_laptop_cannot_stop_another_laptops_job(rig):
    other = rig.new_laptop("other")
    job = await rig.mode("hang").start()
    await rig.desk.got.said(job, "Programs:")
    assert await rig.jobs.stop(other.id, job) is False
    assert await rig.jobs.stop(rig.desk.id, str(uuid.uuid4())) is False
    assert running(rig.launches[0])


async def test_stop_laptop_stops_only_that_laptops_jobs(rig, tmp_path):
    other = await rig.new_laptop("other").join()
    rig.mode("gate")
    mine = await rig.start(str(tmp_path / "never"))
    theirs = await rig.start(str(tmp_path / "go"), project=rig.store.create_project("arm", "subsystem"),
                             laptop=other)
    await other.got.state(theirs, "running")
    rig.jobs.stop_laptop(rig.desk.id)
    assert (await rig.desk.got.end(mine)).state == "stopped"
    (tmp_path / "go").touch()
    assert (await other.got.end(theirs)).state == "done"


# ---- the queue ----

async def test_third_job_is_queued_and_starts_when_one_ends(rig, tmp_path):
    rig.mode("gate")
    projects = [rig.store.create_project(name, "subsystem") for name in "abc"]
    one, two, three = [await rig.start(str(tmp_path / str(i)), project=p) for i, p in enumerate(projects)]
    await rig.desk.got.state(one, "running")
    await rig.desk.got.state(two, "running")
    await rig.desk.got.state(three, "queued")
    assert rig.desk.got.states(three) == ["queued"]
    assert rig.store.get_job(three)["state"] == "queued"
    (tmp_path / "1").touch()
    assert (await rig.desk.got.end(two)).state == "done"
    await rig.desk.got.state(three, "running")
    assert rig.desk.got.states(one) == ["queued", "running"]
    (tmp_path / "0").touch()
    (tmp_path / "2").touch()
    assert (await rig.desk.got.end(one)).state == (await rig.desk.got.end(three)).state == "done"
    assert rig.launches.most_at_once == 2


async def test_two_jobs_ending_at_once_let_the_next_ones_in_by_order(rig, tmp_path):
    rig.mode("gate")
    both, rest = tmp_path / "both", tmp_path / "rest"
    files = [both, both, rest, rest, rest]
    jobs = [await rig.start(str(f), project=rig.store.create_project(f"p{i}", "subsystem"))
            for i, f in enumerate(files)]
    await rig.desk.got.state(jobs[1], "running")
    await rig.desk.got.state(jobs[4], "queued")
    both.touch()
    await rig.desk.got.state(jobs[2], "running")
    await rig.desk.got.state(jobs[3], "running")
    assert rig.desk.got.states(jobs[4]) == ["queued"]
    rest.touch()
    for job in jobs:
        assert (await rig.desk.got.end(job)).state == "done"
    assert [p.job_id for p in rig.launches][4] == jobs[4]
    assert rig.launches.most_at_once == 2


async def test_a_project_has_one_job_at_a_time(rig, tmp_path):
    other = await rig.new_laptop("other").join()
    job = await rig.mode("gate").start(str(tmp_path / "go"))
    for laptop in (rig.desk, other):
        with pytest.raises(Refused, match="^This project already has a job running.$"):
            await rig.start(laptop=laptop)
    (tmp_path / "go").touch()
    assert (await rig.desk.got.end(job)).state == "done"
    again = await rig.start(str(tmp_path / "go"))   # as soon as the app knows that it ended
    assert (await rig.desk.got.end(again)).state == "done"


async def test_queued_comes_first_also_when_the_laptop_is_away(rig):
    await rig.desk.leave()
    job = await rig.mode("answer_only").start("hello")
    await rig.hub.sent.end(job)
    back = await Laptop(rig.hub, rig.desk.id).join()
    assert back.got.states(job) == ["done"]
    assert "You wrote: hello" in back.got.text(job)


@pytest.mark.parametrize("change, message", [
    ({"project": str(uuid.uuid4())}, "No such project."),
    ({"version": 2}, "No such version."),
    ({"version": 10**30}, "No such version."),
    ({"model": "gpt-2"}, "The server does not know this model."),
    ({"message": " \n\t"}, "Write a message first."),
    ({"message": "x" * 20_001}, "The message is too long. Use at most 20,000 characters."),
])
async def test_a_job_that_makes_no_sense_is_refused(rig, change, message):
    rig.mode("plate")
    with pytest.raises(Refused) as refused:
        await rig.start(**change)
    assert str(refused.value) == message
    assert rig.hub.sent == [] and rig.launches == []
    with sqlite3.connect(rig.store.path) as db:
        assert db.execute("SELECT COUNT(*) FROM jobs").fetchone() == (0,)
    db.close()


async def test_the_longest_allowed_message_arrives_whole(rig):
    message = "ü" * 20_000
    job = await rig.mode("answer_only").start(message)
    assert (await rig.desk.got.end(job)).state == "done"
    assert f"You wrote: {message}\n" in rig.desk.got.text(job)


# ---- the program and its chat ----

async def test_failed_model_is_not_replaced(rig):
    job = await rig.mode("bad_model").start(model="fable")
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("failed", MODEL_TEXT)
    assert len(rig.launches) == 1
    argv = rig.launches[0].argv
    assert argv[argv.index("--model") + 1] == "fable" and argv[argv.index("--effort") + 1] == "high"


async def test_the_message_reaches_the_program_unchanged(rig):
    message = "/help \"quotes\" 'and' $HOME\r\nnew line, é ü 机械臂 🤖"
    job = await rig.mode("answer_only").start(message)
    await rig.desk.got.end(job)
    assert f"You wrote: {message}\n" in rig.desk.got.text(job)


async def test_second_message_resumes_session(rig):
    rig.mode("answer_only")
    first = await rig.start("one")
    await rig.desk.got.end(first)
    assert "Guide: yes. Earlier chat: none." in rig.desk.got.text(first)
    session = rig.store.get_session(rig.project, "opus")
    second = await rig.start("two")
    await rig.desk.got.end(second)
    assert f"Guide: no. Earlier chat: {session}." in rig.desk.got.text(second)
    other_model = await rig.start("three", model="gpt-6-luna")
    await rig.desk.got.end(other_model)
    assert "Guide: yes. Earlier chat: none." in rig.desk.got.text(other_model)


async def test_the_session_is_saved_while_the_job_still_runs(rig):
    job = await rig.mode("hang").start()
    await rig.desk.got.said(job, "Programs:")
    assert rig.store.get_session(rig.project, "opus") is not None


@pytest.mark.parametrize("mode, model", [
    ("lost_chat", "opus"), ("lost_chat", "gpt-6-luna"), ("lost_chat_unsaid", "opus")])
async def test_a_lost_chat_is_cleared_and_the_next_message_starts_afresh(rig, mode, model):
    gone = str(uuid.uuid4())
    rig.store.set_session(rig.project, model, gone)
    rig.store.set_session(rig.project, "haiku", "stays")
    job = await rig.mode(mode).start(model=model)
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == (
        "failed", "The assistant lost its earlier chat for this project. Send your message again.")
    assert len(rig.launches) == 1   # no second try by itself
    assert rig.store.get_session(rig.project, model) is None
    assert rig.store.get_session(rig.project, "haiku") == "stays"
    again = await rig.start(model=model)
    assert (await rig.desk.got.end(again)).state == "done"
    assert "Guide: yes. Earlier chat: none." in rig.desk.got.text(again)


async def test_a_chat_id_that_cannot_be_used_is_not_saved(rig):
    rig.mode("odd_session")
    await rig.desk.got.end(await rig.start("one"))
    assert rig.store.get_session(rig.project, "opus") is None
    second = await rig.start("two")
    assert (await rig.desk.got.end(second)).state == "done"
    assert "Guide: yes. Earlier chat: none." in rig.desk.got.text(second)


async def test_other_failures_keep_the_chat(rig):
    rig.mode("limit")
    await rig.desk.got.end(await rig.start())
    assert rig.store.get_session(rig.project, "opus") is not None


async def test_an_answer_that_was_not_streamed_is_shown(rig):
    job = await rig.mode("not_streamed").start()
    assert (await rig.desk.got.end(job)).state == "done"
    assert rig.desk.got.text(job) == "The hole is 5 mm.\n\nAnything else?"


async def test_a_noisy_program_does_not_block(rig):
    job = await rig.mode("noisy").start()
    assert (await rig.desk.got.end(job)).state == "done"
    assert len(rig.desk.got.proposals(job)) == 1


async def test_a_program_that_is_not_installed_is_a_plain_failure(rig):
    rig.mode("plate")
    rig.adapters["claude"].command = lambda *_: ["no-such-program-here"]
    job = await rig.start()
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("failed", "Claude Code could not be started on the server.")


async def test_the_program_ends_while_its_last_tool_call_is_open(rig, tmp_path):
    async def hold_the_first(call):
        if len(rig.desk.calls) == 1:
            (tmp_path / "go").touch()
            return None
        return good(call)

    rig.desk.answer = hold_the_first
    job = await rig.mode("leaves_early").start(str(tmp_path / "go"))
    assert (await rig.desk.got.end(job)).state == "done"
    assert len(rig.desk.calls) == 2   # its own call was dropped; the server ran the design once
    assert len(rig.desk.got.proposals(job)) == 1
    assert rig.hub.resolve(rig.desk.id, good(rig.desk.calls[0])) is False


async def test_an_error_in_the_server_ends_the_job_and_frees_its_place(rig, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("secret detail")

    rig.mode("hang", max_jobs=1)
    monkeypatch.setattr(rig.adapters["claude"], "parse", broken)
    job = await rig.start()
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("failed", "Something went wrong on the server.")
    assert not any(running(p) for p in rig.launches)
    monkeypatch.undo()
    rig.change_mode("plate")
    assert (await rig.desk.got.end(await rig.start())).state == "done"


# ---- the database is busy ----

@contextlib.contextmanager
def locked(store):
    """Another program writes to the database and does not finish."""
    store.busy_timeout_s = 0.02
    other = sqlite3.connect(store.path, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    try:
        yield
    finally:
        other.close()


def tries_of(monkeypatch, store, name):
    """An event that is set when the store call `name` has failed once."""
    failed, loop, real = asyncio.Event(), asyncio.get_running_loop(), getattr(store, name)

    def call(*args):
        try:
            return real(*args)
        except sqlite3.Error:
            loop.call_soon_threadsafe(failed.set)
            raise

    monkeypatch.setattr(store, name, call)
    return failed


async def test_a_job_outlives_a_busy_database(rig, monkeypatch):
    monkeypatch.setattr(jobs_module, "SAVE_PAUSES_S", (0.05,) * 100)
    rig.mode("plate")
    job = await rig.start()
    failed = tries_of(monkeypatch, rig.store, "end_job")
    with locked(rig.store):   # from before it runs until its end could not be saved
        await failed.wait()
        assert await rig.jobs.stop(rig.desk.id, job) is False   # too late, so the end stays as it is
        assert rig.desk.got.states(job) == ["queued", "running"]
    end = await rig.desk.got.end(job)
    assert (end.state, end.reason) == ("done", None)
    assert len(rig.desk.got.proposals(job)) == 1
    assert rig.store.get_job(job)["state"] == "done"
    assert rig.store.get_session(rig.project, "opus") is not None


async def test_a_job_gives_up_saving_after_a_few_tries(rig, monkeypatch):
    monkeypatch.setattr(jobs_module, "SAVE_PAUSES_S", (0.01, 0.01))
    rig.mode("limit")
    job = await rig.start()
    tries, real = [], rig.store.end_job

    def counted(job_id, state, *rest):
        tries.append(state)
        real(job_id, state, *rest)

    monkeypatch.setattr(rig.store, "end_job", counted)
    with locked(rig.store):
        end = await rig.desk.got.end(job)   # the student hears it anyway
    assert (end.state, end.reason) == ("failed", LIMIT_TEXT)
    assert tries == ["failed", "failed", "failed"]


async def test_a_draft_that_cannot_be_saved_does_not_stop_the_end_from_being_saved(rig, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(jobs_module, "SAVE_PAUSES_S", (0.01,))
    monkeypatch.setattr(rig.store, "save_draft", broken)
    job = await rig.mode("limit").start()
    assert (await rig.desk.got.end(job)).reason == LIMIT_TEXT
    assert rig.store.get_job(job) == {"id": job, "project_id": rig.project, "laptop_id": rig.desk.id,
                                      "state": "failed", "reason": LIMIT_TEXT}


# ---- the laptop drops and returns ----

async def test_a_laptop_that_comes_back_gets_the_call_again_and_the_job_goes_on(rig):
    async def vanish(call):
        await rig.desk.leave()

    rig.desk.answer = vanish
    job = await rig.mode("plate").start()
    await rig.hub.sent.state(job, "waiting_laptop")
    assert rig.store.get_job(job)["state"] == "waiting_laptop"
    back = await Laptop(rig.hub, rig.desk.id).join()
    assert (await back.got.end(job)).state == "done"
    assert back.calls == rig.desk.calls   # the same call
    assert back.got.states(job) == ["waiting_laptop", "running", "done"]
    assert len(back.got.proposals(job)) == 1
    assert back.got.text(job) == (
        "I'll make the plate.\n\nThe plate is 60 x 40 x 6 mm, with two 5 mm holes 40 mm apart.")


# ---- the server stops and starts ----

async def restarted(rig):
    """A new server on the same data, and what a laptop sees that connects to it."""
    await rig.jobs.close()
    hub = WatchedHub(laptop_wait_s=1800)
    jobs = Jobs(rig.store, hub, ToolServer(hub), rig.adapters, rig.launches, max_jobs=2, laptop_wait_s=1800)
    await jobs.recover()
    return jobs, await Laptop(hub, rig.desk.id).join()


async def finished_while_away(rig, tmp_path):
    """A job with a proposal whose laptop left before it was done."""
    job = await rig.mode("plate_then_wait").start(str(tmp_path / "go"))
    await rig.desk.got.said(job, "ready")
    await rig.desk.leave()
    (tmp_path / "go").touch()
    assert (await rig.hub.sent.end(job)).state == "done"
    return job


async def test_a_result_survives_restarts_until_it_is_dismissed(rig, tmp_path):
    job = await finished_while_away(rig, tmp_path)
    for _ in range(2):   # seeing it is not enough
        jobs, laptop = await restarted(rig)
        assert laptop.got == [
            JobProposal(job_id=job, project_id=rig.project, base_version=1, source=PLATE, report=report_for(PLATE)),
            JobText(job_id=job, text="The plate is ready.", reset=True),
            JobStateMsg(job_id=job, project_id=rig.project, state="done")]
    jobs.dismiss(laptop.id, job)
    again = await Laptop(laptop.hub, laptop.id).join()
    assert again.got == []   # the same server
    assert (await restarted(rig))[1].got == []


@pytest.mark.parametrize("mode, state, text", [
    ("half_emoji", "done", "I'll make the plate.\n\nReady \ufffd now."),
    ("split_emoji", "done", "I'll make the plate.\n\nReady \ufffd\ufffd now."),
    ("half_emoji_reason", "failed", "")])
async def test_broken_characters_do_not_lose_a_result(rig, mode, state, text):
    job = await rig.mode(mode).start()
    told = await rig.desk.got.end(job)
    assert (told.state, told.reason) == (state, "Limit \ufffd reached" if state == "failed" else None)
    assert rig.desk.got.text(job) == text
    _, laptop = await restarted(rig)
    assert await laptop.got.end(job) == told   # the same as before the restart
    assert laptop.got.text(job) == text
    assert laptop.got.proposals(job) == rig.desk.got.proposals(job)
    assert len(laptop.got.proposals(job)) == (state == "done")


async def test_a_newer_job_replaces_an_older_result(rig, tmp_path):
    older = await finished_while_away(rig, tmp_path)
    await rig.desk.join()
    rig.change_mode("answer_only")
    newer = await rig.start("thanks")
    await rig.desk.got.end(newer)
    jobs, laptop = await restarted(rig)
    assert laptop.got.states(newer) == ["done"] and laptop.got.states(older) == []
    assert laptop.got.proposals(older) == []
    jobs.dismiss(laptop.id, newer)
    assert (await restarted(rig))[1].got == []   # the older one does not come back


async def test_dismiss_does_nothing_for_other_laptops_unknown_jobs_and_unfinished_ones(rig, tmp_path):
    other = await rig.new_laptop("other").join()
    rig.mode("gate", max_jobs=1)
    job = await rig.start(str(tmp_path / "go"))
    queued = await rig.start(str(tmp_path / "go"), project=rig.store.create_project("arm", "subsystem"))
    await rig.desk.got.state(job, "running")
    for unfinished in (job, queued):
        rig.jobs.dismiss(rig.desk.id, unfinished)
    rig.jobs.dismiss(rig.desk.id, str(uuid.uuid4()))
    (tmp_path / "go").touch()
    await rig.desk.got.end(queued)
    rig.jobs.dismiss(other.id, job)
    back = await Laptop(rig.hub, rig.desk.id).join()
    assert back.got.states(job) == ["done"] and back.got.states(queued) == ["done"]
    _, laptop = await restarted(rig)
    assert laptop.got.states(job) == ["done"] and laptop.got.states(queued) == ["done"]


async def test_dismiss_with_a_busy_database_works_until_the_next_start(rig):
    job = await rig.mode("answer_only").start()
    await rig.desk.got.end(job)
    with locked(rig.store):
        rig.jobs.dismiss(rig.desk.id, job)
    assert (await Laptop(rig.hub, rig.desk.id).join()).got == []


async def test_only_the_end_of_a_very_long_text_is_kept(rig):
    job = await rig.mode("talkative").start()
    await rig.desk.got.end(job)
    assert len(rig.desk.got.text(job)) > 150_000   # the student saw all of it
    _, laptop = await restarted(rig)
    kept = laptop.got.text(job)
    assert len(kept) == 100_000
    assert kept.startswith("\u2026") and kept.endswith("word end")


async def test_a_proposal_that_this_version_cannot_read_does_not_stop_the_server(rig):
    job = str(uuid.uuid4())
    rig.store.add_job(job, rig.project, rig.desk.id)
    rig.store.end_job(job, "done", None, "Ready.", {"base_version": 1, "source": "x", "report": {"old": 1}})
    _, laptop = await restarted(rig.mode("plate"))
    assert laptop.got.states(job) == ["done"] and laptop.got.text(job) == "Ready."
    assert laptop.got.proposals(job) == []


async def test_server_restart_marks_running_jobs_failed(rig):
    """After a crash: nobody could save how the jobs ended."""
    ids = []
    for state in ("queued", "running", "waiting_laptop"):
        ids.append(str(uuid.uuid4()))
        rig.store.add_job(ids[-1], rig.store.create_project(state, "subsystem"), rig.desk.id)
        rig.store.set_job_state(ids[-1], state)
    for _ in range(2):   # the server may start twice before the laptop connects
        _, laptop = await restarted(rig.mode("plate"))
        assert [(m.job_id, m.state, m.reason) for m in laptop.got] == [
            (job, "failed", "The server was restarted.") for job in ids]


async def test_close_stops_the_programs_and_ends_the_jobs_as_cut_off(rig):
    rig.mode("hang", max_jobs=1)
    first = await rig.start()
    text = await rig.desk.got.said(first, "Programs:")
    second = await rig.start(project=rig.store.create_project("arm", "subsystem"))
    await rig.desk.got.state(second, "queued")
    await rig.jobs.close()
    assert not running(rig.launches[0]) and len(rig.launches) == 1
    assert rig.draft(first) == PLATE
    for job in (first, second):
        assert (await rig.desk.got.end(job)).reason == "The server was restarted."
    with pytest.raises(Refused, match="^The server is stopping. Try again in a minute.$"):
        await rig.start(project=rig.store.create_project("new", "subsystem"))
    _, laptop = await restarted(rig)
    assert laptop.got.text(first) == text
    for job in (first, second):
        assert [(m.state, m.reason) for m in laptop.got if isinstance(m, JobStateMsg) and m.job_id == job] == [
            ("failed", "The server was restarted.")]


async def test_a_job_that_was_stopped_stays_stopped_when_the_server_closes(rig):
    job = await rig.mode("stubborn").start()
    await rig.desk.got.said(job, "Programs:")
    assert await rig.jobs.stop(rig.desk.id, job) is True
    await rig.jobs.close()
    assert rig.desk.got.states(job) == ["queued", "running", "stopped"]


async def test_close_does_not_wait_for_a_hanging_laptop(rig, monkeypatch):
    monkeypatch.setattr(jobs_module, "CLOSE_S", 0.5)
    other = rig.new_laptop("other")

    async def never(message):
        await asyncio.Event().wait()

    await rig.hub.connect(other.id, never)
    job = await rig.mode("hang").start(laptop=other)
    await rig.hub.sent.state(job, "queued")
    began = time.monotonic()
    await rig.jobs.close()
    assert time.monotonic() - began < 3


async def test_logs_hold_no_message_text_design_or_token(rig, caplog):
    caplog.set_level("DEBUG", logger="ftccad_server")
    rig.mode("limit")
    await rig.desk.got.end(await rig.start("my secret wish"))
    rig.change_mode("plate")
    await rig.desk.got.end(await rig.start("my secret wish"))
    assert "ftccad_server" in caplog.text
    for secret in ("secret wish", "I'll make", "build123d", "session limit",
                   *(p.env["CAD_JOB_TOKEN"] for p in rig.launches)):
        assert secret not in caplog.text


# ---- FTC CAD's share ----

MON = (datetime.now(UTC) + timedelta(days=3)).isoformat(timespec="seconds")   # the week starts again
USED_50 = "FTC CAD has used its 50% of Claude this week."
CANT_CHECK = "FTC CAD can't check its share of Claude right now. Try again in a few minutes."


def week(used, model=None):
    return Limit("week", model, used, MON)


class Readings:
    """A Usage whose readings are known: a check reads `plan` at once and hands it on. `fresh` waits
    for `gate`, as a real check takes a while."""

    def __init__(self):
        self.on_answer = lambda *_: None
        self.plan = {"claude": [week(20)], "codex": [week(5)]}
        self.answering = True                         # False: every check fails
        self.asking = {"claude": True, "codex": True}
        self.gate = asyncio.Event()
        self.gate.set()
        self.fresh_asked = []

    def can_ask(self, cli):
        return self.asking[cli]

    def check_soon(self, cli):
        if self.answering and self.asking[cli]:
            self.on_answer(cli, list(self.plan[cli]), datetime.now(UTC))

    async def fresh(self, cli, timeout, since=None):
        self.fresh_asked.append(cli)
        if not self.asking[cli]:
            return None
        await asyncio.sleep(0)
        await self.gate.wait()
        if not self.answering:
            return None
        self.check_soon(cli)
        return list(self.plan[cli])


class SpiedShare(Share):
    """The real Share; it notes which plans Jobs said a job started and ended on."""

    def __init__(self, store, usage):
        super().__init__(store, usage)
        self.started, self.ended = [], []

    def job_started(self, cli):
        self.started.append(cli)
        super().job_started(cli)

    def job_ended(self, cli):
        self.ended.append(cli)
        super().job_ended(cli)

    def paired(self, *clis):
        """Each job that started ended once, and no other job did."""
        return (self.started == list(clis) and sorted(self.ended) == sorted(clis)
                and all(plan.running == 0 for plan in self._plans.values()))


def make_jobs_with_share(rig, max_jobs=2, people=False):
    return Jobs(rig.store, rig.hub, rig.tools, rig.adapters, rig.launches, max_jobs=max_jobs,
                laptop_wait_s=1800, share=rig.share, **people_rules(rig, people))


@pytest.fixture
async def srig(rig):
    rig.readings = Readings()
    rig.share = SpiedShare(rig.store, rig.readings)
    rig.readings.on_answer = rig.share.answer
    rig.make_jobs = make_jobs_with_share
    yield rig
    await rig.jobs.close()   # first: the ends of its jobs start the share's timers
    await rig.share.close()


def counted(rig, cli, limits):
    """A job of the plan (none of the test's) ran, and a reading during it showed `limits`."""
    Share.job_started(rig.share, cli)
    rig.readings.plan[cli] = limits
    rig.readings.check_soon(cli)
    Share.job_ended(rig.share, cli)


def test_the_refusal_texts():
    labels = {"claude": "Claude", "codex": "GPT", "fable": "Fable"}
    used = {"kind": "share_used", "cli": "claude", "share": 50, "used": 50, "resets_at": MON}
    for window, text in [("week", USED_50), ("day", "FTC CAD has used its 50% of Claude today."),
                         ("month", "FTC CAD has used its 50% of Claude this month."),
                         ("other", "FTC CAD has used its 50% of Claude in one of its limits.")]:
        assert refusal_text(Refusal(**used, window=window), labels) == text
    # The 5 hours always name their end (spec 3.4), in the server's time; see also test_words.py.
    now = datetime(2026, 12, 18, 10, 0, tzinfo=UTC)
    session = Refusal(**{**used, "resets_at": "2026-12-18T15:10:00+00:00"}, window="session")
    assert refusal_text(session, labels, now) == "FTC CAD has used its 50% of Claude in the 5 hours until 15:10."
    assert refusal_text(Refusal(**used, window="week", model="fable"), labels) == (
        "FTC CAD has used its 50% of Fable this week.")
    assert refusal_text(Refusal(kind="share_used", cli="codex", share=0), labels) == (
        "FTC CAD may not use GPT (share set to 0).")
    assert refusal_text(Refusal(kind="share_unknown", cli="claude", share=50), labels) == CANT_CHECK


async def test_a_fable_job_is_refused_by_fables_own_week(srig):
    """The job's model id is the one the plan's limits name (usage.read_claude), as in models.json."""
    srig.mode("answer_only")
    claude_models = {model.id for model in srig.jobs.models if model.cli == "claude"}
    [fable_line] = read_claude("Current week (Fable): 61% used", claude_models, datetime.now(UTC))
    assert fable_line.model == "fable"
    counted(srig, "claude", [week(30), week(61, model=fable_line.model)])
    with pytest.raises(Refused) as refused:
        await srig.start(model="fable")
    assert str(refused.value) == "FTC CAD has used its 50% of Fable this week."
    assert refused.value.refusal == Refusal(kind="share_used", cli="claude", share=50, window="week",
                                            model="fable", used=61, resets_at=MON)
    job = await srig.start(model="opus")   # Claude's week for all models is at 30
    assert (await srig.desk.got.end(job)).state == "done"
    assert srig.share.paired("claude")


async def test_a_job_queued_while_the_share_fills_is_refused_when_its_turn_comes(srig, tmp_path):
    srig.mode("gate", max_jobs=1)
    first = await srig.start(str(tmp_path / "go"))
    await srig.desk.got.state(first, "running")
    second = await srig.start(project=srig.store.create_project("arm", "subsystem"))
    await srig.desk.got.state(second, "queued")
    srig.readings.plan["claude"] = [week(75)]        # read while the first job runs: 55 are FTC CAD's
    srig.readings.check_soon("claude")
    (tmp_path / "go").touch()
    assert (await srig.desk.got.end(first)).state == "done"
    end = await srig.desk.got.end(second)
    assert (end.state, end.reason) == ("failed", USED_50)
    assert end.refusal == Refusal(kind="share_used", cli="claude", share=50, window="week", used=55,
                                  resets_at=MON)
    assert srig.desk.got.states(second) == ["queued", "failed"]
    assert [p.job_id for p in srig.launches] == [first]
    assert srig.store.get_job(second)["reason"] == USED_50
    assert srig.share.paired("claude")


async def test_a_job_that_must_wait_for_a_reading_says_checking_first(srig):
    srig.readings.gate.clear()
    job = await srig.mode("answer_only").start()
    await srig.desk.got.state(job, "checking")
    assert srig.store.get_job(job)["state"] == "checking"
    assert srig.launches == []
    srig.readings.gate.set()
    assert (await srig.desk.got.end(job)).state == "done"
    assert srig.desk.got.states(job) == ["queued", "checking", "running", "done"]
    again = await srig.start()   # the last reading is recent: no wait
    assert (await srig.desk.got.end(again)).state == "done"
    assert srig.desk.got.states(again) == ["queued", "running", "done"]
    assert srig.readings.fresh_asked == ["claude"]


async def test_with_the_reading_broken_a_new_job_is_refused_with_the_cant_check_text(srig):
    srig.readings.answering = False
    job = await srig.mode("answer_only").start()
    end = await srig.desk.got.end(job)
    assert (end.state, end.reason) == ("failed", CANT_CHECK)
    assert end.refusal == Refusal(kind="share_unknown", cli="claude", share=50)
    assert srig.desk.got.states(job) == ["queued", "checking", "failed"]
    srig.readings.asking["claude"] = False   # it may not be asked at all: refused without a wait
    job = await srig.start()
    assert (await srig.desk.got.end(job)).reason == CANT_CHECK
    assert srig.desk.got.states(job) == ["queued", "failed"]
    assert srig.launches == [] and srig.share.paired()


async def test_with_the_share_at_100_and_the_reading_broken_a_job_starts(srig):
    srig.store.set_share("claude", 100)
    srig.readings.answering = False
    srig.readings.asking["claude"] = False
    job = await srig.mode("answer_only").start()
    assert (await srig.desk.got.end(job)).state == "done"
    assert srig.desk.got.states(job) == ["queued", "running", "done"]
    assert srig.readings.fresh_asked == []
    assert srig.share.paired("claude")


async def test_a_refused_job_never_counts_as_started(srig, tmp_path):
    srig.mode("gate", max_jobs=1)
    first = await srig.start(str(tmp_path / "go"))
    await srig.desk.got.state(first, "running")
    queued = await srig.start(project=srig.store.create_project("arm", "subsystem"))
    srig.store.set_share("claude", 0)
    with pytest.raises(Refused, match=r"^FTC CAD may not use Claude \(share set to 0\)\.$") as refused:
        await srig.start(project=srig.store.create_project("lift", "subsystem"))
    assert refused.value.refusal == Refusal(kind="share_used", cli="claude", share=0)
    (tmp_path / "go").touch()
    assert (await srig.desk.got.end(queued)).reason == "FTC CAD may not use Claude (share set to 0)."
    assert srig.share.started == ["claude"]   # the first job only
    assert srig.share.paired("claude")
    assert srig.share._plans["claude"].running == 0


async def test_a_job_that_started_ends_once_for_the_share_when_it_is_done_failed_or_stopped(srig):
    for mode in ("answer_only", "limit"):
        await srig.desk.got.end(await srig.mode(mode).start())
    job = await srig.mode("hang").start()
    await srig.desk.got.said(job, "Programs:")
    await srig.jobs.stop(srig.desk.id, job)
    assert (await srig.desk.got.end(job)).state == "stopped"
    assert [m.state for m in srig.desk.got if isinstance(m, JobStateMsg) and m.state in ENDED] == [
        "done", "failed", "stopped"]
    assert srig.share.paired("claude", "claude", "claude")


async def test_a_job_stopped_while_its_share_is_checked_never_counts_as_started(srig):
    srig.readings.gate.clear()
    job = await srig.mode("answer_only").start()
    await srig.desk.got.state(job, "checking")
    assert await srig.jobs.stop(srig.desk.id, job) is True
    assert (await srig.desk.got.end(job)).state == "stopped"
    assert srig.desk.got.states(job) == ["queued", "checking", "stopped"]
    srig.readings.gate.set()
    await asyncio.sleep(0.05)
    assert srig.launches == [] and srig.share.paired()


async def test_a_job_that_breaks_or_loses_its_laptop_ends_once_for_the_share(srig, monkeypatch):
    def broken(*_):
        raise sqlite3.OperationalError("secret detail")

    srig.mode("hang")
    monkeypatch.setattr(srig.adapters["claude"], "parse", broken)
    assert (await srig.desk.got.end(await srig.start())).reason == "Something went wrong on the server."
    monkeypatch.undo()
    srig.hub._laptop_wait_s = 0.3

    async def vanish(call):
        await srig.desk.leave()

    srig.desk.answer = vanish
    srig.change_mode("plate")
    job = await srig.start()
    assert (await srig.hub.sent.end(job)).reason == "Laptop was offline for 30 minutes"
    assert srig.share.paired("claude", "claude")


async def test_a_job_that_the_server_stops_ends_once_for_the_share(srig):
    srig.mode("hang", max_jobs=1)
    first = await srig.start()
    await srig.desk.got.said(first, "Programs:")
    second = await srig.start(project=srig.store.create_project("arm", "subsystem"))
    await srig.desk.got.state(second, "queued")
    await srig.jobs.close()
    for job in (first, second):
        assert (await srig.desk.got.end(job)).reason == "The server was restarted."
    assert srig.share.paired("claude")


async def test_a_job_cut_off_when_the_server_stops_still_ends_once_for_the_share(srig, monkeypatch):
    """Its task is cancelled: the laptop takes its messages too slowly."""
    monkeypatch.setattr(jobs_module, "CLOSE_S", 0.5)
    other = srig.new_laptop("other")

    async def never(message):
        await asyncio.Event().wait()

    await srig.hub.connect(other.id, never)
    await srig.mode("hang").start(laptop=other)
    while not srig.share.started:
        await asyncio.sleep(0.01)
    began = time.monotonic()
    await srig.jobs.close()
    assert time.monotonic() - began < 3
    assert srig.share.paired("claude")


# ---- the AI switch per person ----

NO_POSITION = "Builders and up can use the AI. Your position: No position yet."


async def member(rig, name, position="builder", ai=True):
    """Someone invited on the Jetson, with their AI as `ai` and one laptop that has joined and is connected."""
    now = datetime.now(UTC)
    made = rig.store.invite(name, "builder" if position == "none" else position, JETSON, now)
    if position == "none":
        rig.store.set_position(made.person_id, "none", JETSON)
    rig.store.set_ai(made.person_id, ai, JETSON)
    key_hash = hashlib.sha256(secrets.token_hex(32).encode()).hexdigest()
    joined = rig.store.join(made.code, f"{name}'s laptop", key_hash, None, "127.0.0.1", now)
    laptop = Laptop(rig.hub, joined.laptop_id)
    laptop.person_id = made.person_id
    return await laptop.join()


async def test_a_person_with_the_ai_off_cannot_start_a_job(rig):
    rig.mode("answer_only", people=True)
    sam = await member(rig, "Sam Lee", ai=False)
    with pytest.raises(Refused) as refused:
        await rig.start(laptop=sam)
    assert (str(refused.value), refused.value.refusal) == (AI_OFF, None)
    assert sam.got == [] and rig.launches == []   # never queued
    ana = await member(rig, "Ana Cruz")   # with the AI on, the same job runs
    assert (await ana.got.end(await rig.start(laptop=ana))).state == "done"


async def test_no_position_yet_cannot_start_a_job(rig):
    rig.mode("answer_only", people=True)
    sam = await member(rig, "Sam Lee", position="none", ai=True)
    with pytest.raises(Refused) as refused:
        await rig.start(laptop=sam)
    assert (str(refused.value), refused.value.refusal) == (NO_POSITION, None)
    rig.store.set_ai(sam.person_id, False, JETSON)   # the position is said first
    with pytest.raises(Refused, match=r"^Builders and up can use the AI\. Your position: No position yet\.$"):
        await rig.start(laptop=sam)
    assert sam.got == [] and rig.launches == []


async def turn_comes_after(srig, tmp_path, change) -> tuple:
    """Ana's job runs while Sam's waits in line; `change(sam)` happens, then Ana's job ends and Sam's gets its turn."""
    srig.mode("gate", max_jobs=1, people=True)
    ana, sam = await member(srig, "Ana Cruz"), await member(srig, "Sam Lee")
    first = await srig.start(str(tmp_path / "go"), laptop=ana)
    await ana.got.state(first, "running")
    queued = await srig.start(project=srig.store.create_project("arm", "subsystem"), laptop=sam)
    await sam.got.state(queued, "queued")
    change(sam)
    (tmp_path / "go").touch()
    assert (await ana.got.end(first)).state == "done"
    end = await sam.got.end(queued)
    assert sam.got.states(queued) == ["queued", "failed"]
    assert [p.job_id for p in srig.launches] == [first]
    assert srig.share.paired("claude")   # Ana's job only: the refused one was never counted
    return end, srig.store.get_job(queued)["reason"]


async def test_a_queued_job_is_refused_when_its_turn_comes_after_the_ai_was_switched_off(srig, tmp_path):
    end, saved = await turn_comes_after(srig, tmp_path, lambda sam: srig.store.set_ai(sam.person_id, False, JETSON))
    assert (end.state, end.reason, end.refusal, saved) == ("failed", AI_OFF, None, AI_OFF)


async def test_a_queued_job_is_refused_when_its_turn_comes_after_the_position_dropped(srig, tmp_path):
    end, saved = await turn_comes_after(
        srig, tmp_path, lambda sam: srig.store.set_position(sam.person_id, "none", JETSON))
    assert (end.state, end.reason, end.refusal, saved) == ("failed", NO_POSITION, None, NO_POSITION)


async def test_a_queued_job_is_refused_when_its_turn_comes_after_its_person_was_removed(srig, tmp_path):
    """Before the server's next check of its laptops has stopped it."""
    end, saved = await turn_comes_after(srig, tmp_path, lambda sam: srig.store.remove_person(sam.person_id, JETSON))
    assert (end.state, end.reason, saved) == ("failed", REMOVED_LAPTOP, REMOVED_LAPTOP)


async def test_a_job_whose_ai_is_switched_off_while_its_share_is_checked_is_refused_and_never_counted(srig):
    srig.readings.gate.clear()
    srig.mode("answer_only", people=True)
    sam = await member(srig, "Sam Lee")
    job = await srig.start(laptop=sam)
    await sam.got.state(job, "checking")
    srig.store.set_ai(sam.person_id, False, JETSON)
    srig.readings.gate.set()
    end = await sam.got.end(job)
    assert (end.state, end.reason) == ("failed", AI_OFF)
    assert sam.got.states(job) == ["queued", "checking", "failed"]
    assert srig.launches == [] and srig.share.paired()


async def test_a_laptop_whose_person_was_removed_cannot_start_a_job(rig):
    """Before the server's next check of its laptops has closed its connection."""
    rig.mode("answer_only", people=True)
    sam = await member(rig, "Sam Lee")
    rig.store.remove_person(sam.person_id, JETSON)
    with pytest.raises(Refused) as refused:
        await rig.start(laptop=sam)
    assert (str(refused.value), refused.value.refusal) == (REMOVED_LAPTOP, None)
    assert sam.got == [] and rig.launches == []   # never queued


async def test_a_running_job_finishes_after_the_ai_was_switched_off(rig, tmp_path):
    rig.mode("gate", people=True)
    sam = await member(rig, "Sam Lee")
    job = await rig.start(str(tmp_path / "go"), laptop=sam)
    await sam.got.state(job, "running")
    rig.store.set_ai(sam.person_id, False, JETSON)
    (tmp_path / "go").touch()
    end = await sam.got.end(job)
    assert (end.state, end.reason) == ("done", None)
    assert sam.got.states(job) == ["queued", "running", "done"]
    with pytest.raises(Refused, match=r"^The AI is off for you\. A mentor can tell you why\.$"):
        await rig.start(laptop=sam)   # only the next one is refused


# ---- tidy text ----

@pytest.mark.parametrize("raw, tidy", [
    ("Hello", "Hello"),
    ("\n\n  Hello\n\n", "Hello"),
    ("One.\n\nTwo.", "One.\n\nTwo."),
    ("One.\n\n\n\n\nTwo.", "One.\n\nTwo."),
    ("One.\n \n\t\n  Two.", "One.\n\n  Two."),
    ("One.\r\n\r\n\r\nTwo.", "One.\n\nTwo."),
    ("- a\n- b\n    code  here\n", "- a\n- b\n    code  here"),
    (" \n\n ", ""),
])
def test_text_is_tidy_however_it_is_cut(raw, tidy):
    def shown(pieces):
        visible = _Visible()
        return "".join(visible.add(piece) for piece in pieces)

    assert shown([raw]) == tidy
    assert shown(raw) == tidy   # one character at a time
    for cut in range(len(raw)):
        assert shown([raw[:cut], raw[cut:]]) == tidy


@pytest.mark.parametrize("size", [80_000, 1])
def test_long_runs_of_blanks_take_no_time(size):
    """The server does nothing else while it tidies text."""
    blanks = " " * 80_000 + "\n" + "\t \n" * 20_000 + " " * 80_000
    visible = _Visible()
    began = time.monotonic()
    shown = visible.add("a")
    shown += "".join(visible.add(blanks[i:i + size]) for i in range(0, len(blanks), size))
    shown += visible.add("b")
    assert time.monotonic() - began < 0.25   # about 0.01 s; joining each piece to the last takes 0.4 s
    assert shown == "a\n\n" + " " * 80_000 + "b"


def test_a_reason_is_one_short_line():
    assert _short("  Error:\n  the \x1b[1mdisk\x1b[0m is full\n") == "Error: the disk is full"
    assert len(_short("word " * 200)) == 300 and _short("word " * 200).endswith("…")


# ---- helpers (Task 11) ----

def helper_messages(messages, job_id):
    from ftccad_server.protocol import JobHelper
    return [m for m in messages if isinstance(m, JobHelper) and m.job_id == job_id]


async def test_no_helper_text_reaches_the_chat(rig):
    from fake_cli import HELPER_SAYS
    job = await rig.mode("helpers").start()
    assert (await rig.desk.got.end(job)).state == "done"
    assert rig.desk.got.text(job) == "I'll measure with helpers.\n\nThe holes are 40 mm apart."
    assert not any(HELPER_SAYS in m.text or "zzz" in m.text or "REPORT" in m.text
                   for m in rig.desk.got if isinstance(m, JobText))
    saved = next(r["text"] for r in rig.store.unseen_results() if r["id"] == job)
    assert saved == "I'll measure with helpers.\n\nThe holes are 40 mm apart."
    said = [m.text for m in helper_messages(rig.desk.got, job) if m.number == 1]
    # Its summary, tidied as chat text is: no blank start or end, at most one empty line in a row.
    assert said[0] == "" and said[-2] == HELPER_SAYS
    assert said[-1] == f"{HELPER_SAYS}\n\nHELPER ONE REPORT: 40 mm.\n\nDone."


def test_a_helpers_text_is_tidied_and_bounded_like_chat_text():
    from ftccad_server.jobs import _helper_text
    assert _helper_text("", "\n  Found it.\n\n\n\nDone. \n") == "Found it.\n\nDone."
    assert _helper_text("Found it.", "   ") == "Found it."
    assert _helper_text("", "\ud83d half") == "\ud83d half"   # the message cleans it, as it cleans JobText
    long = _helper_text("a" * 3000, "b" * 3000)
    assert len(long) == 4000 and long == "…" + ("a" * 3000 + "\n\n" + "b" * 3000)[-3999:]


async def test_helpers_are_numbered_and_end_as_done(rig):
    job = await rig.mode("helpers").start()
    assert (await rig.desk.got.end(job)).state == "done"
    helpers = helper_messages(rig.desk.got, job)
    one = [(m.state, m.tools) for m in helpers if m.number == 1]
    assert one == [("working", []), ("working", ["read_design"]), ("working", ["read_design", "run_design"]),
                   ("done", ["read_design", "run_design"])]
    assert {m.task for m in helpers if m.number == 1} == {"Measure the motor holes."}
    two = [m for m in helpers if m.number == 2]
    # The run ended while it worked: it ends with the job, before the job's own end.
    assert [(m.state, m.tools) for m in two] == [("working", []), ("working", ["read_design"]),
                                                 ("done", ["read_design"])]
    assert {m.task for m in two} == {"t" * 199 + "…"}
    assert two[-1].text == "…" + ("z" * 5000 + " END")[-3999:] and len(two[-1].text) == 4000
    assert {m.number for m in helpers} == {1, 2}
    last = max(i for i, m in enumerate(rig.desk.got) if m in helpers)
    assert rig.desk.got[last + 1:] == [await rig.desk.got.end(job)]   # the job's end comes after them
    assert [c.tool for c in rig.desk.calls] == ["run_design"]


async def test_codex_runs_show_no_helpers(rig):
    job = await rig.mode("helpers").start(model="gpt-6-luna")
    assert (await rig.desk.got.end(job)).state == "done"
    assert helper_messages(rig.desk.got, job) == []
