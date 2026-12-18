"""How much of the plans is used. The programs tell it without running a model.

The app gets the last answer from memory, at once; a new one is fetched in the background. What a
program prints here also holds the account id and private things about other work of its owner. So
only numbers, times, ids of our own models and our own words leave the functions that read it, also
in an error and in the log.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

from .adapters import Adapter, clean_env
from .launch import Launcher, Process, lines
from .models import Model

log = logging.getLogger(__name__)

MAX_AGE_S = 300        # after this the next request starts a new check
ASK_S = 20             # for one answer, from the start of the program; then it is stopped
CLOSE_S = 5            # for the checks to end when the server stops
MAX_UNPROVEN = 3       # Claude's answers in a row that don't prove that asking was free; then:
UNPROVEN_PAUSE_S = 24 * 3600   # at most one try in this time
LAST_OUTPUT_S = 2      # after the program ended, for what is still in its pipe
MAX_ANSWER = 2**20     # bytes that Claude may print; about 2,000 are normal
LABELS = {"claude": "Claude", "codex": "GPT"}


class _NotKnown(Exception):
    """There is no answer we can read. The text is ours; nothing the program said is in it."""


class _UsedPlan(Exception):
    """Claude says that answering used the plan, so it must not be asked again."""


@dataclass(frozen=True)
class Limit:
    window: str               # session, day, week, month or other
    model: str | None         # None: for all models
    used_percent: float
    resets_at: str | None


@dataclass
class _Program:
    adapter: Adapter
    models: frozenset[str]
    limits: list[Limit] = field(default_factory=list)   # the last good answer
    checked_at: str | None = None
    answered: float = 0              # when that was, on a clock that can't jump
    tried: float | None = None       # when the last check ended, good or bad
    task: asyncio.Task | None = None
    again: bool = False              # a job ended during the check, which may have missed what it used
    never: bool = False              # asking used the plan
    unproven: int = 0                # Claude's checks in a row that did not prove that asking was free
    started: int = 0                 # checks started so far; each check has its number
    checking_since: datetime | None = None   # when the check that runs now started
    waiters: list[tuple[int, asyncio.Future]] = field(default_factory=list)   # `fresh`: (checks started before it, answer)

    def row(self) -> dict:
        return {"cli": self.adapter.cli, "label": LABELS[self.adapter.cli], "checked_at": self.checked_at,
                "age_s": int(monotonic() - self.answered) if self.checked_at else None,
                "limits": [asdict(limit) for limit in self.limits]}


class Usage:
    def __init__(self, adapters: Mapping[str, Adapter], models: Iterable[Model], launch: Launcher,
                 on_answer: Callable[[str, list[Limit], datetime], None] = lambda *_: None):
        """`on_answer(cli, limits, at)` gets every good answer, with the time its check started: what
        it read is from then or later. FTC CAD's share counts with it (share.py)."""
        models = list(models)
        self._launch = launch
        self._on_answer = on_answer
        self._programs = {cli: _Program(adapter, frozenset(m.id for m in models if m.cli == cli))
                          for cli, adapter in adapters.items()}
        self._closing = asyncio.Event()

    def answer(self) -> list[dict]:
        """What is known now, for GET /usage. Starts a check of each program whose last one is old.
        A failed check counts too, or a broken program would be started at every request."""
        for program in self._programs.values():
            if program.tried is None or monotonic() - program.tried >= MAX_AGE_S:
                self._start(program)
        return [program.row() for program in self._programs.values()]

    def job_ended(self, cli: str) -> None:
        """A job of this program used the plan."""
        self.check_soon(cli)

    def check_soon(self, cli: str) -> None:
        """A check now, whatever the age of the last answer; or one more after the one that runs, which
        may have missed what was used just now."""
        program = self._programs[cli]
        program.again = True
        self._start(program)

    def can_ask(self, cli: str) -> bool:
        """False after asking used the plan, in the once-a-day pause, and when the server stops."""
        return self._may_ask(self._programs[cli])

    async def fresh(self, cli: str, timeout: float, since: datetime | None = None) -> list[Limit] | None:
        """The limits from a check that started after this call or, with `since`, from the check that
        runs now if it started at or after `since`. None: that check failed, none could start, or it
        did not end within `timeout` seconds, the whole wait."""
        program = self._programs[cli]
        if not self._may_ask(program):
            return None
        running = since is not None and program.checking_since is not None and program.checking_since >= since
        waiter = (program.started - 1 if running else program.started, asyncio.get_running_loop().create_future())
        program.waiters.append(waiter)
        try:
            if not running:
                self.check_soon(cli)
            return await asyncio.wait_for(asyncio.shield(waiter[1]), timeout)
        except TimeoutError:
            return None
        finally:
            with contextlib.suppress(ValueError):
                program.waiters.remove(waiter)

    async def check_now(self) -> list[dict]:
        """Asks each program once, now, and waits for the answers. For `doctor`, which uses no `answer`."""
        for program in self._programs.values():
            await self._check(program)
        return [program.row() for program in self._programs.values()]

    async def close(self) -> None:
        """Ends the checks and their programs. No new ones start."""
        self._closing.set()
        tasks = [p.task for p in self._programs.values() if p.task is not None]
        if tasks:
            _, late = await asyncio.wait(tasks, timeout=CLOSE_S)
            for task in late:   # a program that can't be stopped holds up nothing
                task.cancel()
            await asyncio.gather(*late, return_exceptions=True)
        for program in self._programs.values():
            _answer_waiters(program, None)

    # ---- one check at a time for each program ----

    def _may_ask(self, program: _Program) -> bool:
        if program.never or self._closing.is_set():
            return False
        return (program.unproven < MAX_UNPROVEN or program.tried is None
                or monotonic() - program.tried >= UNPROVEN_PAUSE_S)

    def _start(self, program: _Program) -> None:
        if program.task is None and self._may_ask(program):
            program.task = asyncio.create_task(self._run(program))

    async def _run(self, program: _Program) -> None:
        while True:
            program.again = False
            await self._check(program)
            if not program.again or not self._may_ask(program):
                break
        program.task = None
        _answer_waiters(program, None)   # no check starts for them any more

    async def _check(self, program: _Program) -> None:
        """Asks once. If that fails, what was known before stays."""
        cli, unproven = program.adapter.cli, program.unproven
        program.started += 1
        number, started_at, good = program.started, _now(), None
        program.checking_since = started_at
        try:
            limits = await self._ask(program)
            if not limits:
                raise _NotKnown("the answer has no limit we can read")
            program.limits = good = limits
            program.checked_at = _now().isoformat(timespec="seconds")
            program.answered = monotonic()
        except _UsedPlan:
            program.never = True
            log.warning("%s used the plan to answer how much of it is used; it is not asked again until a restart", cli)
        except _NotKnown as why:
            if not self._closing.is_set():
                log.warning("the plan usage of %s is not known: %s", cli, why)
        except Exception as error:   # without its text and traceback: they can hold what the program printed
            log.error("the plan usage of %s is not known: %s", cli, type(error).__name__)
        program.tried = monotonic()
        program.checking_since = None
        if good is not None:
            try:
                self._on_answer(cli, list(good), started_at)
            except Exception as error:   # the check itself went well; without the text, as above
                log.error("the answer about the plan usage of %s could not be handed on: %s", cli, type(error).__name__)
        _answer_waiters(program, good, before=number)
        if unproven < MAX_UNPROVEN <= program.unproven and not self._closing.is_set():
            log.warning("%s did not say %d times in a row that answering how much of the plan is used was free; "
                        "it is asked at most once in 24 hours", cli, MAX_UNPROVEN)

    async def _ask(self, program: _Program) -> list[Limit]:
        """Starts the program and asks it. It is gone when this returns or raises."""
        process: Process | None = None

        async def talk() -> list[Limit]:
            nonlocal process
            adapter, claude = program.adapter, program.adapter.cli == "claude"
            if claude:
                program.unproven += 1   # until its answer proves that asking was free
            try:
                process = await self._launch(str(uuid.uuid4()), adapter.cli, adapter.usage_command(), clean_env())
            except OSError as error:
                if claude:
                    program.unproven -= 1   # it never ran
                raise _NotKnown(f"it did not start ({type(error).__name__})") from None
            errors = asyncio.ensure_future(_pass_over(process.stderr))
            try:
                return await (_ask_claude(process, program) if claude else _ask_codex(process))
            finally:
                errors.cancel()
                await asyncio.gather(errors, return_exceptions=True)

        asking, closing = tasks = [asyncio.ensure_future(work) for work in (talk(), self._closing.wait())]
        try:
            await asyncio.wait(tasks, timeout=ASK_S, return_when=asyncio.FIRST_COMPLETED)
            if not asking.done():
                raise _NotKnown("it did not answer in time")
            return asking.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if process is not None:
                await process.stop()


def _now() -> datetime:
    return datetime.now(UTC)


def _answer_waiters(program: _Program, limits: list[Limit] | None, before: int | None = None) -> None:
    """Answers the `fresh` calls made before check number `before` started (all, without it)."""
    for waiter in list(program.waiters):
        started, answer = waiter
        if before is None or started < before:
            program.waiters.remove(waiter)
            if not answer.done():
                answer.set_result(None if limits is None else list(limits))


async def _pass_over(stream: asyncio.StreamReader) -> None:
    """Or a program that fills the pipe would wait for ever."""
    while await stream.read(65536):
        pass


def _percent(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        return None
    return int(value) if value == int(value) else value


# ---- Claude: `claude -p /usage`, a text in JSON ----

# Only the two lines for a week were seen (2.1.346). The line for a session is a guess:
#   Current week (Fable): 16% used · resets Dec 17 at 11pm (America/New_York)
#   Current session: 12% used · resets 3pm (America/New_York)
_CURRENT = re.compile(r"Current ([^:()]+)(?: \(([^()]+)\))?: ([0-9]+(?:\.[0-9]+)?)% used(?: · (.+))?")
_RESETS = re.compile(r"resets ([^()]+) \(([^()]+)\)")
_PRIVATE = re.compile(r"What.s contributing")   # from here on it is about its owner's other work
_LONGEST = {"session": timedelta(hours=5)}      # a reset further ahead is not this one
_LONGEST_OTHER = timedelta(days=32)             # no window is longer than a month


async def _ask_claude(process: Process, program: _Program) -> list[Limit]:
    process.stdin.close()   # the question is on the command line
    try:
        answer = json.loads(await _all_output(process))
    except (ValueError, RecursionError):
        raise _NotKnown("the answer is not JSON") from None
    turns = answer.get("num_turns") if isinstance(answer, dict) else None
    if turns is None:
        raise _NotKnown("it does not say whether answering was free")
    if turns != 0:
        raise _UsedPlan   # this version took "/usage" as a message
    program.unproven = 0
    text = answer.get("result")
    if answer.get("is_error") or not isinstance(text, str):
        raise _NotKnown("the answer is an error")
    return read_claude(text, program.models, _now())


async def _all_output(process: Process) -> bytes:
    """Until the program ends, not until the pipe closes: a helper left behind may hold it open."""
    output = bytearray()

    async def read() -> None:
        while chunk := await process.stdout.read(65536):
            output.extend(chunk)
            if len(output) > MAX_ANSWER:
                raise _NotKnown("the answer is too long")

    reading, ending = tasks = [asyncio.ensure_future(work) for work in (read(), process.wait())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        await asyncio.wait([reading], timeout=LAST_OUTPUT_S)
        if reading.done():
            reading.result()   # raises if it was too long
        return bytes(output)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def read_claude(text: str, models: Collection[str], now: datetime) -> list[Limit]:
    """The limits in Claude's text. Lines we can't read are left out, and so are limits for a model
    that is not in `models`."""
    limits = []
    for line in text.splitlines():
        if _PRIVATE.match(line):
            break
        found = _CURRENT.fullmatch(line.rstrip())
        if found is None:
            continue
        window, model, used, rest = found.groups()
        used = _percent(float(used))
        if model is None or model.lower() == "all models":
            model = None
        elif (model := _model_named(model, models)) is None:
            continue
        if used is None:
            continue
        window = window if window in ("session", "day", "week", "month") else "other"
        times = (_next_moment(part, now, _LONGEST.get(window, _LONGEST_OTHER)) for part in (rest or "").split(" · "))
        limits.append(Limit(window, model, used, next((time for time in times if time), None)))
    return limits


def _model_named(name: str, models: Collection[str]) -> str | None:
    """The id that is the name, else the only one that has it as a word: "Fable" is `claude-fable-5-2`."""
    name = name.lower()
    word = re.compile(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])")
    for found in ([id for id in models if id.lower() == name], [id for id in models if word.search(id.lower())]):
        if found:
            return found[0] if len(found) == 1 else None
    return None


def _next_moment(text: str, now: datetime, longest: timedelta) -> str | None:
    """The next such moment after now, for "resets Dec 17 at 11pm (America/New_York)" or the same
    without the day, at most `longest` ahead: a time that has just passed is not the next one."""
    found = _RESETS.fullmatch(text)
    if found is None:
        return None
    when, zone_name = found.groups()
    try:
        zone = ZoneInfo(zone_name)
    except (LookupError, ValueError, OSError):   # no such zone, or not even a name of one
        return None
    here = now.astimezone(zone)
    if " at " in when:
        candidates = [f"{year} {when}" for year in (here.year, here.year + 1)]
    else:
        candidates = [f"{day:%Y %b %d} at {when}" for day in (here, here + timedelta(days=1))]
    for candidate in candidates:
        for form in ("%Y %b %d at %I%p", "%Y %b %d at %I:%M%p"):
            with contextlib.suppress(ValueError):
                moment = datetime.strptime(candidate, form).replace(tzinfo=zone)
                if now < moment <= now + longest:
                    return moment.astimezone(UTC).isoformat(timespec="seconds")
    return None


# ---- Codex: `codex app-server`, JSON lines both ways ----

_WINDOWS = {300: "session", 1440: "day", 10080: "week", 43200: "month"}   # minutes


async def _ask_codex(process: Process) -> list[Limit]:
    """These three messages and never another one: some methods change the account or use up a reset."""
    async with contextlib.aclosing(lines(process.stdout)) as output:
        async def answer_to(number: int) -> dict:
            async for line in output:   # other messages may come in between
                try:
                    message = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(message, dict) and message.get("id") == number and "method" not in message:
                    if isinstance(message.get("result"), dict):
                        return message["result"]
                    raise _NotKnown("the answer is an error")
            raise _NotKnown("it ended without an answer")

        def send(**message) -> None:
            process.stdin.write(json.dumps(message).encode() + b"\n")

        send(id=1, method="initialize", params={"clientInfo": {"name": "ftccad-server", "version": "1"}})
        await answer_to(1)
        send(method="initialized")
        send(id=2, method="account/rateLimits/read", params={"excludeResetCreditDetails": True})
        return read_codex(await answer_to(2), _now())


def read_codex(answer: dict, now: datetime) -> list[Limit]:
    """The limits in the result of `account/rateLimits/read`. What we can't read is left out."""
    limits = []
    both = answer.get("rateLimits")
    for name in ("primary", "secondary"):
        found = both.get(name) if isinstance(both, dict) else None
        used = _percent(found.get("usedPercent")) if isinstance(found, dict) else None
        if used is None:
            continue
        minutes = found.get("windowDurationMins")
        window = _WINDOWS.get(minutes, "other") if isinstance(minutes, int) else "other"
        limits.append(Limit(window, None, used, _unix_time(found.get("resetsAt"), now)))
    return limits


def _unix_time(seconds: object, now: datetime) -> str | None:
    """None also for a time that is not in the future: it is no reset to come."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        return None
    try:
        moment = datetime.fromtimestamp(seconds, UTC)
    except (ValueError, OverflowError, OSError):
        return None
    return moment.isoformat(timespec="seconds") if moment > now else None
