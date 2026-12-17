"""Starts the AI programs, reads their lines, and ends them with everything they started."""
from __future__ import annotations

import asyncio
import os
import shutil
import signal
import tempfile
from asyncio.subprocess import PIPE, SubprocessStreamProtocol
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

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


async def local_launcher(job_id: str, cli: str, argv: list[str], env: dict[str, str]) -> Process:
    """Runs the program as this user, in an empty folder of its own that is removed afterwards."""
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
