"""Starts the AI programs, reads their lines, and ends them with everything they started.

On the Jetson each program runs as its own Linux user (`sudo_launcher`, with run-cli and stop-cli of
deploy/jetson); `local_launcher` runs it as this user, for tests and trying things on one computer.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shutil
import signal
import tempfile
from asyncio.subprocess import PIPE, SubprocessStreamProtocol
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from .adapters import CLAUDE_HELPER_TOOL_NAMES, ClaudeAdapter

log = logging.getLogger(__name__)

POLITE_S = 2.0   # how long a program may tidy up after SIGTERM
FORCED_S = 1.0   # how long the system gets to clear away what was killed
MAX_LINE = 4 * 2**20   # bytes in an output line; longer ones hold pictures and are skipped


class Process(Protocol):
    """A started AI program."""
    stdin: asyncio.StreamWriter
    stdout: asyncio.StreamReader
    stderr: asyncio.StreamReader

    async def wait(self) -> int:
        """Its exit code, as soon as it ends, even if something it started still runs."""

    async def stop(self) -> None:
        """Ends it and everything it started, within 5 seconds. Always call this, also after it
        ended by itself; a second call does nothing."""


# job_id, cli, argv, env. Raises OSError if the program can't be started. If it is cancelled, it
# leaves nothing running.
Launcher = Callable[[str, str, list[str], dict[str, str]], Awaitable[Process]]


class _Pipes(SubprocessStreamProtocol):
    """asyncio's own pipes, plus a future for the end of the program itself: asyncio's `wait` goes
    on until every pipe is closed, and a helper left behind can hold them open for ever."""

    def __init__(self, loop: asyncio.AbstractEventLoop):
        super().__init__(limit=2**16, loop=loop)
        self.ended = loop.create_future()

    def process_exited(self) -> None:
        self.ended.set_result(None)
        super().process_exited()


class _LocalProcess:
    def __init__(self, transport: asyncio.SubprocessTransport, pipes: _Pipes, folder: str):
        self.stdin, self.stdout, self.stderr = pipes.stdin, pipes.stdout, pipes.stderr
        self._transport = transport
        self._pipes = pipes
        self._group = transport.get_pid()   # the program leads a process group of its own
        self._folder = folder

    async def wait(self) -> int:
        await asyncio.shield(self._pipes.ended)
        return self._transport.get_returncode()

    async def stop(self) -> None:
        if not self._folder:
            return
        for sig, seconds in ((signal.SIGTERM, POLITE_S), (signal.SIGKILL, FORCED_S)):
            if not self._signal(sig) or await self._group_ends(seconds):
                break
        await self.wait()
        self._transport.close()
        shutil.rmtree(self._folder, ignore_errors=True)
        self._folder = ""

    def _signal(self, sig: int) -> bool:
        """False if nothing is left in the group."""
        try:
            os.killpg(self._group, sig)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass   # macOS says this about a program that has ended but is not cleared away yet
        return True

    async def _group_ends(self, seconds: float) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + seconds
        while self._signal(0):
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(0.02)
        return True


def _values(argv: list[str], flag: str) -> list[str]:
    return [argv[i + 1] for i, arg in enumerate(argv[:-1]) if arg == flag]


def helper_hold(cli: str, argv: list[str]) -> dict[str, str]:
    """What run-cli adds for a run with helpers (lockdown.extra_env), for a program started as this user: the
    settings that hold Claude Code's helpers to the run's model and to MAX_HELPERS at once. It is read off the
    command line itself, so a stand-in program with the real line after it gets it too. Codex has no such setting
    (adapters.py), as with run-cli. Raises PermissionError for a Claude Code line with the helper tool or helper
    kinds but no model: its helpers would run with nothing that holds them."""
    if cli != "claude":
        return {}
    tools = {tool for value in _values(argv, "--tools") for tool in value.replace(",", " ").split()}
    if "--agents" not in argv and not tools & set(CLAUDE_HELPER_TOOL_NAMES):
        return {}
    models = _values(argv, "--model")
    if len(models) != 1 or not models[0] or models[0].startswith("-"):
        raise PermissionError("a Claude Code command line with helpers needs one --model to hold them to")
    return ClaudeAdapter().helper_env(models[0])


async def local_launcher(job_id: str, cli: str, argv: list[str], env: dict[str, str]) -> Process:
    """Runs the program as this user, in an empty folder of its own that is removed afterwards. A run with
    helpers gets the settings that hold them, as run-cli gives them on the Jetson (helper_hold)."""
    env = {**env, **helper_hold(cli, argv)}
    loop = asyncio.get_running_loop()
    folder = tempfile.mkdtemp(prefix="ftccad-")
    try:
        transport, pipes = await loop.subprocess_exec(
            lambda: _Pipes(loop), *argv, stdin=PIPE, stdout=PIPE, stderr=PIPE,
            cwd=folder, env=env, start_new_session=True)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return _LocalProcess(transport, pipes, folder)

# ---- as the program's own user, through sudo ----

SUDO = "/usr/bin/sudo"
RUN_CLI = "/opt/ftccad/bin/run-cli"
STOP_CLI = "/opt/ftccad/bin/stop-cli"
CLIS = ("claude", "codex")
# What sudo lets through to run-cli; run-cli passes on only these too.
PRESERVED_ENV = ("CAD_JOB_TOKEN", "MCP_TOOL_TIMEOUT", "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT")
STOP_CLI_S = POLITE_S + FORCED_S + 1   # stop-cli itself waits at most POLITE_S + FORCED_S
SUDO_ENDS_S = 1.0                      # for sudo to end once its program has ended

_cleaning: set[asyncio.Task] = set()   # starts that were cancelled, being undone


def sudo_command(job_id: str, cli: str, argv: list[str], sudo: str = SUDO, run_cli: str = RUN_CLI) -> list[str]:
    """run-cli gets a closed-form request, not a command line, and builds the command line itself
    (lockdown.py, ruling R69). Raises PermissionError for a command line it would not build."""
    from .lockdown import Refused, request_for
    try:
        request = request_for(cli, argv)
    except Refused:
        raise PermissionError(f"run-cli does not start this {cli if cli in CLIS else 'program'} command line") from None
    return [sudo, "-n", "-u", f"ftccad-{cli}", "--preserve-env=" + ",".join(PRESERVED_ENV),
            run_cli, job_id, cli, *request]


class _SudoProcess:
    """The program as another user. This user can't signal it, nor sudo, so stop-cli ends it."""

    def __init__(self, transport: asyncio.SubprocessTransport, pipes: _Pipes, stop_command: list[str]):
        self.stdin, self.stdout, self.stderr = pipes.stdin, pipes.stdout, pipes.stderr
        self._transport = transport
        self._pipes = pipes
        self._stop_command = stop_command
        self._stopped = False

    async def wait(self) -> int:
        await asyncio.shield(self._pipes.ended)
        return self._transport.get_returncode()

    async def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        try:
            # Also after the program ended by itself: a helper it started may still run, and the
            # pid file must go.
            await _stop_cli(self._stop_command)
            try:
                await asyncio.wait_for(self.wait(), SUDO_ENDS_S)
            except TimeoutError:
                log.error("the program of job %s did not end when it was stopped", self._stop_command[-1])
        finally:
            try:   # it kills sudo if sudo still runs, which this user is not allowed to do
                self._transport.close()
            except PermissionError:
                log.error("the sudo of job %s could not be closed", self._stop_command[-1])


async def _stop_cli(command: list[str]) -> None:
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"}, cwd="/")
    except OSError as error:
        log.error("stop-cli for job %s did not start: %s", command[-1], type(error).__name__)
        return
    try:
        code = await asyncio.wait_for(process.wait(), STOP_CLI_S)
    except TimeoutError:
        log.error("stop-cli for job %s did not end in time", command[-1])
        return
    if code != 0:
        log.error("stop-cli for job %s ended with %d", command[-1], code)


def sudo_launcher(sudo: str = SUDO, run_cli: str = RUN_CLI, stop_cli: str = STOP_CLI) -> Launcher:
    """Runs each program as its own user (ftccad-claude, ftccad-codex) through run-cli. Raises
    OSError if sudo can't be started; if sudo refuses, the program ends at once with sudo's words
    on stderr."""

    async def launch(job_id: str, cli: str, argv: list[str], env: dict[str, str]) -> Process:
        command = sudo_command(job_id, cli, argv, sudo, run_cli)
        stop_command = [sudo, "-n", "-u", f"ftccad-{cli}", stop_cli, cli, job_id]
        loop = asyncio.get_running_loop()
        # Shielded: if the start is cancelled, sudo may already run, and only stop-cli can end it.
        spawn = asyncio.ensure_future(loop.subprocess_exec(
            lambda: _Pipes(loop), *command, stdin=PIPE, stdout=PIPE, stderr=PIPE,
            cwd="/", env=env, start_new_session=True))
        try:
            transport, pipes = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            undo = asyncio.ensure_future(_undo_start(spawn, stop_command))
            _cleaning.add(undo)
            undo.add_done_callback(_cleaning.discard)
            await asyncio.shield(undo)
            raise
        return _SudoProcess(transport, pipes, stop_command)

    return launch


async def _undo_start(spawn: asyncio.Future, stop_command: list[str]) -> None:
    try:
        transport, pipes = await spawn
    except BaseException:   # nothing was started
        return
    await _SudoProcess(transport, pipes, stop_command).stop()


# ---- reading ----

async def lines(stream: asyncio.StreamReader) -> AsyncIterator[str]:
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
