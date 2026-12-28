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
from collections.abc import Callable, Coroutine, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from functools import partial
from importlib.resources import files
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from . import people
from .adapters import (
    Adapter, Failed, Finished, HelperEnded, HelperStarted, HelperText, HelperTool, Session, Text, Trouble, classify,
    is_session_id, stdin_text,
)
from .hub import Hub, LaptopGone
from .launch import Launcher, Process, lines
from .models import Model, load_models
from .protocol import (
    MAX_HELPER_TASK, MAX_HELPER_TEXT, MAX_HELPER_TOOLS, JobHelper, JobProposal, JobStart, JobState, JobStateMsg,
    JobText, Refusal, Report, ServerMessage,
)
from .store import REMOVED_LAPTOP, Caller, NotFound, Store
from .tools import JobContext, ToolServer
from .usage import LABELS
from .words import moment, used_up

if TYPE_CHECKING:
    from .share import Share

log = logging.getLogger(__name__)

MAX_MESSAGE = 20_000      # characters in the student's message
MAX_REASON = 300          # characters of a reason on screen
MAX_KEPT_TEXT = 100_000   # characters of a finished job's text that outlive a restart
STDERR_TAIL = 8192        # bytes of stderr that are kept
LAST_OUTPUT_S = 2         # after the program ended, for what is still in its pipes
CLOSE_S = 5               # for all jobs to end when the server stops
SAVE_PAUSES_S = (0.5, 1, 2)   # between the tries to save what must not get lost
MAX_SHOWN_HELPERS = 100   # helpers of one job that the laptop is told of; the hub keeps each for a reconnect

BUSY = "This project already has a job running."
STOPPING = "The server is stopping. Try again in a minute."
RESTARTED = "The server was restarted."
LOST_CHAT = "The assistant lost its earlier chat for this project. Send your message again."
NO_REASON = "The assistant stopped without saying why."
BROKEN = "Something went wrong on the server."
# A robot's version is a list, not code: the assistant would run it as Python. The AI against the robot comes later
# (import design section 9).
ROBOT_NO_AI = "The assistant can't change a robot yet."
PROGRAMS = {"claude": "Claude Code", "codex": "Codex"}


class Refused(Exception):
    """The job was not started. The message is meant to be shown as it is. `refusal`: it was FTC CAD's
    share, in a fixed form the app writes in its own words."""

    def __init__(self, text: str, refusal: Refusal | None = None):
        super().__init__(text)
        self.refusal = refusal


def no_person_rules(laptop_id: str) -> None:
    """Jobs' `caller` when jobs are not held to people (older tests): passing any other function turns the rules on."""
    return None


def why_no_ai(caller: Caller | None) -> str | None:
    """Why this person may not use the AI now, or None. A caller of None: no person rules."""
    if caller is None:
        return None
    if not people.may(caller.position, "use_ai"):
        return people.refusal(caller.position, "use_ai")
    if not caller.ai:
        return people.AI_OFF
    return None


def refusal_text(refusal: Refusal, labels: Mapping[str, str], now: datetime | None = None) -> str:
    """The refusal in words, for the laptop and the store. `labels` names the plans and the models by
    their ids, see `labels_of`. The end of the 5 hours is in the server's time zone, that of `now`; the
    app writes the fixed form in its own."""
    plan = labels.get(refusal.cli, refusal.cli)
    if refusal.kind == "share_unknown":
        return f"FTC CAD can't check its share of {plan} right now. Try again in a few minutes."
    if refusal.window is None:
        return f"FTC CAD may not use {plan} (share set to 0)."
    name = plan if refusal.model is None else labels.get(refusal.model, refusal.model)
    now = now or datetime.now().astimezone()
    try:
        end = moment(datetime.fromisoformat(refusal.resets_at), now) if refusal.resets_at else None
    except (TypeError, ValueError):   # the share writes it; this is only a guard
        end = None
    return used_up(refusal.share, name, refusal.window, end)


def labels_of(models: Iterable[Model]) -> dict[str, str]:
    """The plans' labels, and each model's short name as the app writes it: "Claude Fable 5.2" is "Fable"."""
    def short(label: str) -> str:
        return next((word for word in reversed(label.split(" ")) if not re.search(r"\d", word)), label)

    return {**LABELS, **{model.id: short(model.label) for model in models}}


class _Stopped(Exception):
    """The job must end now: its laptop stopped it, or the server is stopping."""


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
        self.text = ""   # all that was shown
        self._held: list[str] = []

    def add(self, text: str) -> str:
        """What to show now; often less or more than `text`."""
        if not text.strip():
            if self.text:
                self._held.append(text)   # not joined yet: a long run in many pieces would take for ever
            return ""
        text = "".join(self._held) + text if self.text else text.lstrip()
        shown = text.rstrip()
        self._held = [text[len(shown):]]
        # Without the first group every blank of a long run would be tried as a start.
        shown = re.sub(r"(?<![^\S\n])(?:[^\S\n]*\n){3,}", "\n\n", shown)
        self.text += shown
        return shown


def _helper_text(before: str, text: str) -> str:
    """A helper's text with a new piece (a paragraph of its own), tidied as chat text is (see _Visible), and only
    its last MAX_HELPER_TEXT characters."""
    tidy = _Visible()
    tidy.add(before)
    tidy.add("\n\n")
    tidy.add(text.strip())
    whole = tidy.text
    return whole if len(whole) <= MAX_HELPER_TEXT else "…" + whole[1 - MAX_HELPER_TEXT:]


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
        if self.failed is not None and self.failed.kind == "session":
            return True
        return self.exit_code != 0 and any(classify(line) == "session" for line in self._error_lines())

    def why(self) -> str:
        """Why it ended badly, for the screen."""
        final = self.failed.message if self.failed else ""
        errors = self._error_lines()
        return _short(final) or _short(self.trouble) or _short(errors[-1] if errors else "") or NO_REASON


@dataclass
class _Helper:
    """A helper the AI started inside the job, as the laptop is told of it."""
    number: int
    task: str
    tools: list[str] = field(default_factory=list)
    text: str = ""
    done: bool = False


@dataclass
class _End:
    state: JobState
    reason: str | None = None
    proposal: JobProposal | None = None
    refusal: Refusal | None = None


@dataclass
class _Job:
    start: JobStart
    adapter: Adapter
    ctx: JobContext
    turn: asyncio.Event = field(default_factory=asyncio.Event)       # set when it has a place
    stopping: asyncio.Event = field(default_factory=asyncio.Event)   # its program must end now
    stopped: bool = False       # because the laptop asked for it: then it ends as `stopped`
    over: bool = False          # how it ends is decided; it only has to be saved and told
    counted: bool = False       # FTC CAD's share was told it started, and is still to be told it ended
    unsaved_chat: Callable[[], None] | None = None   # the store call that remembers or forgets its chat
    visible: _Visible = field(default_factory=_Visible)
    helpers: dict[str, _Helper] = field(default_factory=dict)   # by the program's id of the helper
    outbox: asyncio.Queue[ServerMessage | None] = field(default_factory=asyncio.Queue)

    @property
    def id(self) -> str:
        return self.ctx.job_id


class Jobs:
    def __init__(self, store: Store, hub: Hub, tools: ToolServer, adapters: Mapping[str, Adapter],
                 launch: Launcher, *, max_jobs: int, laptop_wait_s: float,
                 on_end: Callable[[str], None] = lambda cli: None, share: Share | None = None,
                 caller: Callable[[str], Caller | None] = no_person_rules):
        self._store, self._hub, self._tools = store, hub, tools
        self._caller = caller   # a laptop's person as they are now (store.caller); None: removed
        self._person_rules = caller is not no_person_rules
        self._adapters, self._launch = adapters, launch
        self._max_jobs, self._laptop_wait_s = max_jobs, laptop_wait_s
        self._on_end = on_end   # gets the job's `cli` when it has ended; must not block
        self._share = share     # FTC CAD's share of each plan; None: jobs are not held to one
        self.models = [model for model in load_models() if model.cli in adapters]
        self._labels = labels_of(load_models())
        self._guide = files("ftccad_server").joinpath("design_guide.md").read_text("utf-8")
        self._jobs: dict[str, _Job] = {}         # queued and running, oldest first
        self._tasks: set[asyncio.Task] = set()   # one for each job, until its last message is sent
        self._closing = False

    # ---- for the API ----

    async def start(self, laptop_id: str, msg: JobStart) -> str:
        """Queues a job and returns its id. Raises Refused."""
        if self._closing:
            raise Refused(STOPPING)
        if (why := self._why_no_ai_now(laptop_id)) is not None:
            raise Refused(why)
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
        if self._store.project_kind(msg.project_id) == "robot":
            raise Refused(ROBOT_NO_AI)
        if any(job.start.project_id == msg.project_id for job in self._jobs.values()):
            raise Refused(BUSY)
        # What is known now, without a wait: a job at the share is not even queued. Model ids are the
        # ones the plans' limits use (usage.read_claude).
        if self._share is not None and (refusal := self._share.known_refusal(model.cli, model.id)) is not None:
            raise Refused(refusal_text(refusal, self._labels), refusal)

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

    def has_ended(self, job_id: str) -> bool:
        """For a job that was started. The store may not know it, if it was busy for too long."""
        return job_id not in self._jobs

    def dismiss(self, laptop_id: str, job_id: str) -> None:
        """The laptop has dealt with a finished job, so it isn't sent again, also after a restart."""
        if not self.has_ended(job_id):
            return
        self._hub.forget(laptop_id, job_id)
        try:
            self._store.dismiss_job(job_id, laptop_id)
        except sqlite3.Error:   # then it comes back after a restart and is dismissed again
            log.warning("job %s: that it was dismissed could not be saved", job_id)

    # ---- for the start and the end of the server ----

    async def recover(self) -> None:
        """Fails the jobs that a crash left unfinished, and gives the hub back what the laptops have
        not dealt with yet."""
        self._store.fail_running_jobs(RESTARTED)
        for result in self._store.unseen_results():
            for message in _as_messages(result):
                await self._hub.send(result["laptop_id"], message)

    def close_if_idle(self) -> bool:
        """False if a job is queued or running. Otherwise no new one starts from now on: the server is to stop."""
        if self._jobs:
            return False
        self._closing = True
        return True

    async def close(self) -> None:
        """Ends every AI program and saves the drafts. The jobs end as they would after a crash."""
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

    def _tell(self, job: _Job, state: JobState, reason: str | None = None, refusal: Refusal | None = None) -> None:
        log.info("job %s: %s", job.id, state)
        job.outbox.put_nowait(JobStateMsg(
            job_id=job.id, project_id=job.start.project_id, state=state, reason=reason, refusal=refusal))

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

    def _helper(self, job: _Job, event: HelperStarted | HelperText | HelperTool | HelperEnded) -> None:
        """A helper's text goes into its own message, never into the job's text. Ids that are no helper's, and
        news of a helper that has ended other than its text, are ignored."""
        helper = job.helpers.get(event.id)
        if isinstance(event, HelperStarted):
            if helper is None and len(job.helpers) < MAX_SHOWN_HELPERS:
                task = event.task if len(event.task) <= MAX_HELPER_TASK else event.task[:MAX_HELPER_TASK - 1] + "…"
                job.helpers[event.id] = helper = _Helper(len(job.helpers) + 1, task)
                self._tell_helper(job, helper)
            return
        if helper is None:
            return
        if isinstance(event, HelperText):
            helper.text = _helper_text(helper.text, event.text)
            if helper.done:   # no later message would carry it
                self._tell_helper(job, helper)
            return
        if helper.done:
            return
        match event:
            case HelperTool(tool=tool):
                helper.tools = [*helper.tools, tool][-MAX_HELPER_TOOLS:]
                self._tell_helper(job, helper)
            case HelperEnded():
                helper.done = True
                self._tell_helper(job, helper)

    def _helpers_done(self, job: _Job) -> None:
        """The program is gone, and its helpers with it."""
        for helper in job.helpers.values():
            if not helper.done:
                helper.done = True
                self._tell_helper(job, helper)

    @staticmethod
    def _tell_helper(job: _Job, helper: _Helper) -> None:
        job.outbox.put_nowait(JobHelper(job_id=job.id, number=helper.number, task=helper.task,
                                        state="done" if helper.done else "working", tools=helper.tools,
                                        text=helper.text))

    async def _send(self, job: _Job) -> None:
        while (message := await job.outbox.get()) is not None:
            await self._hub.send(job.ctx.laptop_id, message)

    # ---- one job ----

    async def _run(self, job: _Job) -> None:
        sending = asyncio.create_task(self._send(job))
        try:
            end = await self._work(job)
            self._not_counted(job)   # its program is gone
            if job.stopped:   # also if the program had ended well, and was still being cleared away
                end = _End("stopped")
            job.over = True
            await self._save(job, end)
            # The place and the project are free before the laptop hears of the end: it may ask again at once.
            del self._jobs[job.id]
            self._fill_places()
            if end.proposal is not None:
                job.outbox.put_nowait(end.proposal)
            self._tell(job, end.state, end.reason, end.refusal)
            job.outbox.put_nowait(None)
            self._on_end(job.adapter.cli)
            await sending
        finally:
            sending.cancel()
            self._not_counted(job)   # also when it was cut off, when the server stops

    async def _save(self, job: _Job, end: _End) -> None:
        """Each part on its own, so that one that can't be saved does not take the others with it."""
        text, proposal = job.visible.text, None
        if len(text) > MAX_KEPT_TEXT:   # the end is where the AI says what it did
            text = "…" + text[1 - MAX_KEPT_TEXT:]
        if end.proposal is not None:
            proposal = end.proposal.model_dump(include={"base_version", "source", "report"})
        parts = {"end": partial(self._store.end_job, job.id, end.state, end.reason, text, proposal)}
        if end.proposal is None and job.ctx.draft != job.ctx.base_source:
            parts["draft"] = partial(self._store.save_draft, job.id, job.start.project_id, job.ctx.draft)
        if job.unsaved_chat is not None:
            parts["chat"] = job.unsaved_chat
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
            if (refusal := await self._may_start(job)) is not None:
                return _End("failed", refusal_text(refusal, self._labels), refusal=refusal)
            self._set_state(job, "running")
            said = await self._run_program(job)
            return await self._judge(job, said)
        except _Stopped:
            return _End("failed", RESTARTED)   # unless its laptop stopped it, see `_run`
        except LaptopGone:
            return _End("failed", offline_text(self._laptop_wait_s))
        except _JobFailed as failure:
            return _End("failed", str(failure))
        except Exception:
            log.exception("job %s broke", job.id)
            return _End("failed", BROKEN)

    async def _may_start(self, job: _Job) -> Refusal | None:
        """Its person and FTC CAD's share, now that the job has its turn: why it may not start, or None,
        and then it counts as started. While a reading of its plan is waited for, the job is `checking`.
        Raises _JobFailed if its person may not use the AI now; it never counts then."""
        self._still_may_use_ai(job)
        if self._share is None:
            return None
        cli = job.adapter.cli
        checking = asyncio.ensure_future(self._share.before_job(cli, job.start.model))
        try:
            await asyncio.sleep(0)   # it runs up to its first wait: without one it is done now
        except BaseException:
            checking.cancel()
            raise
        if not checking.done():
            self._set_state(job, "checking")
        refusal = await self._unless_stopped(job, checking)
        if refusal is None:
            self._still_may_use_ai(job)   # the reading may have taken a while
            job.counted = True   # first: job_started counts it even if saving that fails
            try:
                self._share.job_started(cli)
            except sqlite3.Error:   # it counts; only a restart now would forget that it ran
                log.warning("job %s: that it started could not be saved for FTC CAD's share", job.id)
        return refusal

    def _why_no_ai_now(self, laptop_id: str) -> str | None:
        """Why the laptop's person may not use the AI now, as the store has them; None also without person rules.
        With them, a laptop without a person was removed, or its person was."""
        if not self._person_rules:
            return None
        caller = self._caller(laptop_id)
        return REMOVED_LAPTOP if caller is None else why_no_ai(caller)

    def _still_may_use_ai(self, job: _Job) -> None:
        """Asks again who the job's laptop belongs to: their AI may have been switched off, their position
        dropped, or they were removed, while the job waited."""
        if (why := self._why_no_ai_now(job.ctx.laptop_id)) is not None:
            raise _JobFailed(why)

    def _not_counted(self, job: _Job) -> None:
        """Tells FTC CAD's share that a job it was told of has ended: once, however it ended."""
        if job.counted:
            job.counted = False
            self._share.job_ended(job.adapter.cli)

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
            self._helpers_done(job)   # its output is no longer read, and its helpers are gone with it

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
        async for line in lines(stdout):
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
                    case HelperStarted() | HelperText() | HelperTool() | HelperEnded():
                        self._helper(job, event)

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
        if said.finished.answer and not job.visible.text:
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


def _as_messages(result: dict) -> list[ServerMessage]:
    """What the laptop saw, or would have seen, of a finished job from the store."""
    job = {"job_id": result["id"], "project_id": result["project_id"]}
    messages: list[ServerMessage] = [JobStateMsg(**job, state=result["state"], reason=result["reason"])]
    if result["text"]:
        messages.append(JobText(job_id=result["id"], text=result["text"], reset=True))
    if result["proposal"] is not None:
        try:
            messages.append(JobProposal(**job, **result["proposal"]))
        except ValidationError:   # saved by another version of the server, which must not stop this one
            log.error("job %s: its saved proposal can't be read", result["id"])
    return messages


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
