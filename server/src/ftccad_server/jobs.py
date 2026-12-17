"""AI jobs: the queue, running the AI program, and deciding how a job ends.

A job never waits for a slow laptop: what it has to say goes into its outbox, and a task of its
own sends that on through the hub. It only waits for the laptop when a tool needs it.

Everything runs on one asyncio event loop. The store's calls are short and run on it too, so
nothing can change between a check and the write that follows it. Only what must be saved when a
job ends is written from a thread, since it is tried again for a while if the database is busy.
"""
from __future__ import annotations

import asyncio
import logging
import re
import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from functools import partial
from importlib.resources import files
from typing import Any

from .adapters import (
    Adapter, Failed, Finished, Session, Text, Trouble, classify, is_session_id, load_models, stdin_text,
)
from .hub import Hub, LaptopGone
from .launch import Launcher, Process
from .protocol import JobProposal, JobStart, JobState, JobStateMsg, JobText, Report, ServerMessage
from .store import NotFound, Store
from .tools import JobContext, ToolServer

log = logging.getLogger(__name__)

MAX_MESSAGE = 20_000      # characters in the student's message
MAX_REASON = 300          # characters of a reason on screen
MAX_LINE = 4 * 2**20      # bytes in an output line; longer ones hold pictures and are skipped
STDERR_TAIL = 8192        # bytes of stderr that are kept
LAST_OUTPUT_S = 2         # after the program ended, for what is still in its pipes
CLOSE_S = 5               # for all jobs to end when the server stops
SAVE_PAUSES_S = (0.5, 1, 2)   # between the tries to save what must not get lost

BUSY = "This project already has a job running."
STOPPING = "The server is stopping. Try again in a minute."
RESTARTED = "The server was restarted."
LOST_CHAT = "The assistant lost its earlier chat for this project. Send your message again."
NO_REASON = "The assistant stopped without saying why."
BROKEN = "Something went wrong on the server."
PROGRAMS = {"claude": "Claude Code", "codex": "Codex"}


class Refused(Exception):
    """The job was not started. The message is meant to be shown as it is."""


class _Stopped(Exception):
    """The job was told to stop."""


class _JobFailed(Exception):
    """The job ends as failed; the text is the reason on screen."""


def offline_text(wait_s: float) -> str:
    minutes = round(wait_s / 60)
    return f"Laptop was offline for {minutes} minutes" if minutes > 1 else "Laptop was offline too long"


def _short(text: str) -> str:
    """One line without terminal colours, not too long."""
    text = " ".join(re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text).split())
    return text if len(text) <= MAX_REASON else text[:MAX_REASON - 1] + "…"


class _Visible:
    """Tidies the AI's text while it streams: no blank start, never more than one empty line in a
    row. Blank text is held back until something visible follows, so it also works across pieces."""

    def __init__(self):
        self.started = False
        self._held: list[str] = []

    def add(self, text: str) -> str:
        """What to show now; often less or more than `text`."""
        if not text.strip():
            if self.started:
                self._held.append(text)   # not joined yet: a long run in many pieces would take for ever
            return ""
        text = "".join(self._held) + text if self.started else text.lstrip()
        shown = text.rstrip()
        self.started = True
        self._held = [text[len(shown):]]
        # Without the first group every blank of a long run would be tried as a start.
        return re.sub(r"(?<![^\S\n])(?:[^\S\n]*\n){3,}", "\n\n", shown)


@dataclass
class _Said:
    """What the AI program said about itself, apart from its text."""
    failed: Failed | None = None
    finished: Finished | None = None
    trouble: str = ""          # the last one
    errors: bytes = b""        # the end of stderr
    exit_code: int | None = None

    def _error_lines(self) -> list[str]:
        return [line for line in self.errors.decode("utf-8", "replace").splitlines() if _short(line)]

    def ended_well(self) -> bool:
        return self.exit_code == 0 and self.finished is not None and self.failed is None

    def lost_chat(self) -> bool:
        if self.failed is not None:
            return self.failed.kind == "session"
        return self.exit_code != 0 and any(classify(line) == "session" for line in self._error_lines())

    def why(self) -> str:
        """Why it ended badly, for the screen."""
        final = self.failed.message if self.failed else ""
        errors = self._error_lines()
        return _short(final) or _short(self.trouble) or _short(errors[-1] if errors else "") or NO_REASON


@dataclass
class _End:
    state: JobState
    reason: str | None = None
    proposal: JobProposal | None = None


@dataclass
class _Job:
    start: JobStart
    adapter: Adapter
    ctx: JobContext
    turn: asyncio.Event = field(default_factory=asyncio.Event)       # set when it has a place
    stopping: asyncio.Event = field(default_factory=asyncio.Event)   # its program must end now
    stopped: bool = False       # because the laptop asked for it: then it ends as `stopped`
    over: bool = False          # how it ends is decided; it only has to be saved and told
    unsaved_chat: Callable[[], None] | None = None   # the store call that remembers or forgets its chat
    visible: _Visible = field(default_factory=_Visible)
    outbox: asyncio.Queue[ServerMessage | None] = field(default_factory=asyncio.Queue)

    @property
    def id(self) -> str:
        return self.ctx.job_id


class Jobs:
    def __init__(self, store: Store, hub: Hub, tools: ToolServer, adapters: Mapping[str, Adapter],
                 launch: Launcher, *, max_jobs: int, laptop_wait_s: float):
        self._store, self._hub, self._tools = store, hub, tools
        self._adapters, self._launch = adapters, launch
        self._max_jobs, self._laptop_wait_s = max_jobs, laptop_wait_s
        self.models = [model for model in load_models() if model.cli in adapters]
        self._guide = files("ftccad_server").joinpath("design_guide.md").read_text("utf-8")
        self._jobs: dict[str, _Job] = {}         # queued and running, oldest first
        self._tasks: set[asyncio.Task] = set()   # one for each job, until its last message is sent
        self._closing = False

    # ---- for the API ----

    async def start(self, laptop_id: str, msg: JobStart) -> str:
        """Queues a job and returns its id. Raises Refused."""
        if self._closing:
            raise Refused(STOPPING)
        if not msg.message.strip():
            raise Refused("Write a message first.")
        if len(msg.message) > MAX_MESSAGE:
            raise Refused(f"The message is too long. Use at most {MAX_MESSAGE:,} characters.")
        model = next((m for m in self.models if m.id == msg.model), None)
        if model is None:
            raise Refused("The server does not know this model.")
        try:
            base = self._store.get_version(msg.project_id, msg.base_version)["source"]
        except NotFound as error:
            raise Refused(str(error)) from None
        except OverflowError:   # a number no database can hold
            raise Refused("No such version.") from None
        if any(job.start.project_id == msg.project_id for job in self._jobs.values()):
            raise Refused(BUSY)

        async def on_wait(waiting: bool) -> None:
            self._set_state(job, "waiting_laptop" if waiting else "running")

        job = _Job(msg, self._adapters[model.cli], JobContext(
            job_id=str(uuid.uuid4()), project_id=msg.project_id, laptop_id=laptop_id,
            base_source=base, draft=base, verified_source=None, report=None, on_wait=on_wait))
        self._store.add_job(job.id, msg.project_id, laptop_id)
        self._jobs[job.id] = job
        self._tell(job, "queued")   # before anything else, or the hub keeps nothing for a reconnect
        task = asyncio.create_task(self._run(job))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        self._fill_places()
        return job.id

    async def stop(self, laptop_id: str, job_id: str) -> bool:
        """Asks a job to stop; its `stopped` state follows when the program is gone. False if this
        laptop has no such job, or it has ended."""
        job = self._jobs.get(job_id)
        if job is None or job.over or job.ctx.laptop_id != laptop_id:
            return False
        self._stop(job)
        return True

    def laptops(self) -> set[str]:
        """The laptops that have a job queued or running."""
        return {job.ctx.laptop_id for job in self._jobs.values()}

    def stop_laptop(self, laptop_id: str) -> None:
        """Stops all jobs of a laptop that was removed."""
        for job in self._jobs.values():
            if job.ctx.laptop_id == laptop_id:
                self._stop(job)

    @staticmethod
    def _stop(job: _Job) -> None:
        job.stopped = True
        job.stopping.set()

    # ---- for the start and the end of the server ----

    async def recover(self) -> None:
        """Fails the jobs that the last run of the server left unfinished. Their laptops hear it
        when they connect."""
        for job in self._store.fail_running_jobs(RESTARTED):
            await self._hub.send(job["laptop_id"], JobStateMsg(
                job_id=job["id"], project_id=job["project_id"], state="failed", reason=RESTARTED))

    async def close(self) -> None:
        """Ends every AI program and saves the drafts. The jobs stay unfinished in the store, so
        that `recover` tells their laptops at the next start."""
        self._closing = True
        for job in self._jobs.values():
            job.stopping.set()
        if self._tasks:
            _, late = await asyncio.wait(self._tasks, timeout=CLOSE_S)
            for task in late:   # its program is gone; only a laptop or the database is too slow
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)

    # ---- the queue ----

    def _fill_places(self) -> None:
        taken = sum(job.turn.is_set() for job in self._jobs.values())
        for job in self._jobs.values():
            if taken >= self._max_jobs:
                break
            if not job.turn.is_set():
                job.turn.set()
                taken += 1

    # ---- messages to the laptop ----

    def _tell(self, job: _Job, state: JobState, reason: str | None = None) -> None:
        log.info("job %s: %s", job.id, state)
        job.outbox.put_nowait(JobStateMsg(
            job_id=job.id, project_id=job.start.project_id, state=state, reason=reason))

    def _set_state(self, job: _Job, state: JobState) -> None:
        try:
            self._store.set_job_state(job.id, state)
        except sqlite3.Error:   # the job can go on: in the store it stays unfinished, which is true
            log.warning("job %s: state %s could not be saved", job.id, state)
        self._tell(job, state)

    def _show(self, job: _Job, text: str) -> None:
        text = job.visible.add(text)
        if text:
            job.outbox.put_nowait(JobText(job_id=job.id, text=text))

    async def _send(self, job: _Job) -> None:
        while (message := await job.outbox.get()) is not None:
            await self._hub.send(job.ctx.laptop_id, message)

    # ---- one job ----

    async def _run(self, job: _Job) -> None:
        sending = asyncio.create_task(self._send(job))
        try:
            end = await self._work(job)
            if job.stopped:   # also if the program had ended well, and was still being cleared away
                end = _End("stopped")
            job.over = True
            cut_off = self._closing and not job.stopped and end.state == "stopped"   # see `close`
            await self._save(job, end, cut_off)
            # The place and the project are free before the laptop hears of the end: it may ask again at once.
            del self._jobs[job.id]
            self._fill_places()
            if not cut_off:
                if end.proposal is not None:
                    job.outbox.put_nowait(end.proposal)
                self._tell(job, end.state, end.reason)
            job.outbox.put_nowait(None)
            await sending
        finally:
            sending.cancel()

    async def _save(self, job: _Job, end: _End, cut_off: bool) -> None:
        """Each part on its own, so that one that can't be saved does not take the others with it."""
        parts = {}
        if end.proposal is None and job.ctx.draft != job.ctx.base_source:
            parts["draft"] = partial(self._store.save_draft, job.id, job.start.project_id, job.ctx.draft)
        if job.unsaved_chat is not None:
            parts["chat"] = job.unsaved_chat
        if not cut_off:
            parts["end"] = partial(self._store.set_job_state, job.id, end.state, end.reason)
        await asyncio.gather(*(self._save_part(job, name, save) for name, save in parts.items()))

    async def _save_part(self, job: _Job, name: str, save: Callable[[], None]) -> None:
        for pause in (*SAVE_PAUSES_S, None):
            try:
                return await asyncio.to_thread(save)
            except Exception:
                if pause is None:
                    log.exception("job %s: its %s could not be saved", job.id, name)
                    return
            await asyncio.sleep(pause)

    async def _work(self, job: _Job) -> _End:
        try:
            await self._unless_stopped(job, job.turn.wait())
            self._set_state(job, "running")
            said = await self._run_program(job)
            return await self._judge(job, said)
        except _Stopped:
            return _End("stopped")
        except LaptopGone:
            return _End("failed", offline_text(self._laptop_wait_s))
        except _JobFailed as failure:
            return _End("failed", str(failure))
        except Exception:
            log.exception("job %s broke", job.id)
            return _End("failed", BROKEN)

    async def _unless_stopped[T](self, job: _Job, work: Coroutine[Any, Any, T]) -> T:
        """The result of `work`. Gives it up and raises _Stopped or LaptopGone as soon as the job
        is stopped or a tool gave up on the laptop."""
        tasks = [asyncio.ensure_future(w) for w in (work, job.stopping.wait(), job.ctx.laptop_gone.wait())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if job.stopping.is_set():
                raise _Stopped
            if job.ctx.laptop_gone.is_set():
                raise LaptopGone
            return tasks[0].result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _run_program(self, job: _Job) -> _Said:
        """Runs the AI program to its end. When this returns or raises, the program is gone and the
        design can't change any more."""
        start, adapter = job.start, job.adapter
        session = self._store.get_session(start.project_id, start.model)
        message = stdin_text(start.message, self._guide, first=session is None)
        command = adapter.command(start.model, start.effort, session)
        token = self._tools.open(job.ctx)
        process = None
        try:
            try:
                process = await self._launch(job.id, adapter.cli, command, adapter.env(token))
            except OSError as error:
                log.error("job %s: %s did not start: %s", job.id, adapter.cli, type(error).__name__)
                raise _JobFailed(f"{PROGRAMS[adapter.cli]} could not be started on the server.") from None
            return await self._unless_stopped(job, self._talk(job, process, message))
        finally:
            self._tools.close(token)
            if process is not None:
                await process.stop()

    async def _talk(self, job: _Job, process: Process, message: bytes) -> _Said:
        """All pipes at the same time, or a program that fills one of them would block."""
        said = _Said()
        async with asyncio.TaskGroup() as group:
            feeding = group.create_task(_feed(process.stdin, message))
            reading = {group.create_task(self._read_output(job, process.stdout, said)),
                       group.create_task(_read_errors(process.stderr, said))}
            said.exit_code = await process.wait()
            await asyncio.wait(reading, timeout=LAST_OUTPUT_S)
            for task in (feeding, *reading):   # only still there if a helper holds the pipes open
                task.cancel()
        return said

    async def _read_output(self, job: _Job, stdout: asyncio.StreamReader, said: _Said) -> None:
        async for line in _lines(stdout):
            for event in job.adapter.parse(line):
                match event:
                    case Text(text):
                        self._show(job, text)
                    case Session(session_id):
                        self._remember_chat(job, session_id)
                    case Failed():
                        said.failed = event
                    case Finished():
                        said.finished = event
                    case Trouble(text):
                        said.trouble = text

    def _remember_chat(self, job: _Job, session_id: str) -> None:
        if not is_session_id(session_id):   # every later job would fail with it
            log.warning("job %s: its chat has an id that can't be used", job.id)
            return
        save = partial(self._store.set_session, job.start.project_id, job.start.model, session_id)
        try:
            save()   # at once: the job may end badly later
            job.unsaved_chat = None
        except sqlite3.Error:
            job.unsaved_chat = save   # again when the job ends

    async def _judge(self, job: _Job, said: _Said) -> _End:
        """How the job ends, now that the program has ended by itself."""
        start, ctx = job.start, job.ctx
        if said.lost_chat():
            job.unsaved_chat = partial(self._store.clear_session, start.project_id, start.model)
            raise _JobFailed(LOST_CHAT)
        if not said.ended_well():
            raise _JobFailed(said.why())
        if said.finished.answer and not job.visible.started:
            self._show(job, said.finished.answer)
        if ctx.draft == ctx.base_source:
            return _End("done")
        if ctx.verified_source == ctx.draft:
            report = Report.model_validate(ctx.report)
        else:
            report = await self._run_draft(job)
        return _End("done", proposal=JobProposal(
            job_id=job.id, project_id=start.project_id, base_version=start.base_version,
            source=ctx.draft, report=report))

    async def _run_draft(self, job: _Job) -> Report:
        """The AI finished without a good run of its last change, so the server runs it once."""
        ctx = job.ctx
        result = await self._unless_stopped(job, self._hub.call_tool(
            ctx.laptop_id, ctx.job_id, ctx.project_id, "run_design", ctx.draft, ctx.on_wait))
        if result.error is not None:
            where = f" on line {result.error.line}" if result.error.line is not None else ""
            raise _JobFailed(f"The design has an error{where}: {_short(result.error.message)}")
        if result.report is None:
            raise _JobFailed("The laptop sent an answer that does not fit.")
        return result.report


async def _feed(stdin: asyncio.StreamWriter, message: bytes) -> None:
    try:
        stdin.write(message)
        await stdin.drain()
    except ConnectionError:
        pass   # it ended without reading all of it; its exit says why
    stdin.close()


async def _read_errors(stderr: asyncio.StreamReader, said: _Said) -> None:
    while chunk := await stderr.read(65536):
        said.errors = (said.errors + chunk)[-STDERR_TAIL:]


async def _lines(stream: asyncio.StreamReader) -> AsyncIterator[str]:
    """Whole lines. One longer than MAX_LINE is skipped, and not kept in memory."""
    line = bytearray()
    while chunk := await stream.read(65536):
        *ends, rest = chunk.split(b"\n")
        for end in ends:
            line += end
            if len(line) <= MAX_LINE:
                yield line.decode("utf-8", "replace")
            line = bytearray()
        if len(line) <= MAX_LINE:
            line += rest
    if line and len(line) <= MAX_LINE:
        yield line.decode("utf-8", "replace")
