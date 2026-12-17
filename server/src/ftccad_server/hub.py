"""The laptops that are connected, and the relay that sends them the AI's tool calls.

The AI's CAD tools need geometry, which only a laptop can do. The hub sends each tool
call to the laptop that asked and waits for the answer. Laptops are on Wi-Fi and drop
out, so the hub keeps what a returning laptop must see and sends it again.

The WebSocket code (Task 8) owns the sockets; the hub only gets a `send` function, and
a `close` function for when a second connection replaces the first.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .protocol import JobProposal, JobStateMsg, JobText, ServerMessage, ToolCall, ToolResult

log = logging.getLogger(__name__)

CLOSE_TIMEOUT_S = 5       # a socket that will not close is given up on after this
REMEMBERED_JOBS = 50      # per project: jobs known to be replaced, so late messages are not kept

Send = Callable[[ServerMessage], Awaitable[None]]
Close = Callable[[], Awaitable[None]]


def _what(error: BaseException) -> str:
    return type(error).__name__   # never the text: it could hold a message


class LaptopGone(Exception):
    """The laptop did not come back in time."""


class Connection:
    """One socket from one laptop. Hand it back to `Hub.disconnect` when the socket ends."""

    def __init__(self, laptop_id: str, send: Send, close: Close | None):
        self.laptop_id = laptop_id
        self._send = send
        self._close = close
        self._lock = asyncio.Lock()      # messages go out one at a time
        self._gone = asyncio.Event()     # set when this connection is no longer the current one


@dataclass
class _Kept:
    """What a returning laptop needs to see about a project's newest job."""
    job_id: str
    state: JobStateMsg | None = None
    text: str = ""
    proposal: JobProposal | None = None


@dataclass
class _Call:
    message: ToolCall
    answer: asyncio.Future[ToolResult]


@dataclass
class _Laptop:
    connection: Connection | None = None
    here: asyncio.Event = field(default_factory=asyncio.Event)   # set while connected
    kept: dict[str, _Kept] = field(default_factory=dict)         # by project_id
    calls: dict[str, _Call] = field(default_factory=dict)        # open tool calls, by call_id
    replaced: dict[str, deque[str]] = field(default_factory=dict)  # by project_id: older or forgotten jobs


async def _first_of(*waits: Awaitable, timeout: float | None = None) -> None:
    """Return when any of the awaitables finishes, or after the timeout."""
    tasks = [asyncio.ensure_future(w) for w in waits]
    try:
        await asyncio.wait(tasks, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()


class Hub:
    """Connected laptops and the relay. One asyncio event loop, no threads: nothing here is
    safe to call from another thread."""

    def __init__(self, laptop_wait_s: float = 1800):
        self._laptop_wait_s = laptop_wait_s
        self._laptops: dict[str, _Laptop] = {}
        self._closing: set[asyncio.Task] = set()   # sockets being closed in the background

    def _laptop(self, laptop_id: str) -> _Laptop:
        return self._laptops.setdefault(laptop_id, _Laptop())

    # ---- connections ----

    async def connect(self, laptop_id: str, send: Send, close: Close | None = None) -> Connection:
        """A laptop is here. Anything kept and every open call goes out before anything new."""
        laptop = self._laptop(laptop_id)
        old = laptop.connection
        connection = Connection(laptop_id, send, close)
        laptop.connection = connection
        laptop.here.set()
        # Taken now, with no await before it, so that a message or call made from here on is
        # sent by its own task, behind this replay, and never twice.
        replay: list[ServerMessage | _Call] = []
        for kept in laptop.kept.values():
            if kept.state:
                replay.append(kept.state)
            if kept.text:
                replay.append(JobText(job_id=kept.job_id, text=kept.text, reset=True))
            if kept.proposal:
                replay.append(kept.proposal)
        replay += laptop.calls.values()
        if old is not None:
            old._gone.set()
            self._close_later(old)
        try:
            async with connection._lock:
                for item in replay:
                    if isinstance(item, _Call):
                        if laptop.calls.get(item.message.call_id) is not item or item.answer.done():
                            continue   # answered or given up on while the replay was going out
                        item = item.message
                    if not await self._write(laptop, connection, item):
                        break
        except BaseException:
            self._drop(laptop, connection)   # e.g. cancelled: nobody else can remove it
            self._close_later(connection)
            raise
        return connection

    async def disconnect(self, connection: Connection) -> None:
        """The socket ended. Ignored if the laptop has since connected again."""
        self._drop(self._laptop(connection.laptop_id), connection)

    def _drop(self, laptop: _Laptop, connection: Connection) -> None:
        connection._gone.set()
        if laptop.connection is connection:
            laptop.connection = None
            laptop.here.clear()

    def _close_later(self, connection: Connection) -> None:
        """Close the socket in the background, so a socket that hangs holds up nothing."""
        if connection._close is None:
            return
        task = asyncio.ensure_future(self._close(connection))
        self._closing.add(task)
        task.add_done_callback(self._closing.discard)

    @staticmethod
    async def _close(connection: Connection) -> None:
        try:
            await asyncio.wait_for(connection._close(), CLOSE_TIMEOUT_S)
        except Exception as error:   # it is going away anyway
            log.warning("closing the socket of laptop %s failed: %s", connection.laptop_id, _what(error))

    async def _write(self, laptop: _Laptop, connection: Connection, message: ServerMessage) -> bool:
        """Send on this connection (its lock is held). Gives up if the connection goes meanwhile;
        a failure counts as a disconnect. A slow send is left alone."""
        if connection._gone.is_set():
            return False
        sending = asyncio.ensure_future(connection._send(message))
        gone = asyncio.ensure_future(connection._gone.wait())
        try:
            await asyncio.wait({sending, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            gone.cancel()
            if not sending.done():
                sending.cancel()
        if not sending.done() or sending.cancelled():
            return False
        error = sending.exception()
        if error is None:
            return True
        log.warning("sending to laptop %s failed: %s", connection.laptop_id, _what(error))
        log.debug("send failure detail", exc_info=error)
        self._drop(laptop, connection)
        self._close_later(connection)
        return False

    async def _deliver(self, laptop: _Laptop, connection: Connection, message: ServerMessage) -> None:
        async with connection._lock:
            # If the laptop has moved on, what was kept or is open goes out on its new connection.
            if laptop.connection is connection:
                await self._write(laptop, connection, message)

    # ---- messages for the app ----

    async def send(self, laptop_id: str, message: ServerMessage) -> None:
        """Send now if the laptop is here. Job state, text and proposals are also kept for a
        returning laptop (the newest job of each project only). Never raises for a bad socket."""
        laptop = self._laptop(laptop_id)
        self._keep(laptop, message)
        connection = laptop.connection
        if connection is not None:
            await self._deliver(laptop, connection, message)

    def _keep(self, laptop: _Laptop, message: ServerMessage) -> None:
        if isinstance(message, (JobStateMsg, JobProposal)):
            if message.job_id in laptop.replaced.get(message.project_id, ()):
                return   # a late message from an older job: sent live, not kept
            kept = laptop.kept.get(message.project_id)
            if kept is None or kept.job_id != message.job_id:
                if kept is not None:
                    self._remember_replaced(laptop, message.project_id, kept.job_id)
                kept = laptop.kept[message.project_id] = _Kept(message.job_id)   # a new job replaces the old
            if isinstance(message, JobStateMsg):
                kept.state = message
            else:
                kept.proposal = message
        elif isinstance(message, JobText):
            # Text is kept only for a job whose state came first: the hub learns the project from it.
            kept = next((k for k in laptop.kept.values() if k.job_id == message.job_id), None)
            if kept is not None:
                kept.text = message.text if message.reset else kept.text + message.text

    @staticmethod
    def _remember_replaced(laptop: _Laptop, project_id: str, job_id: str) -> None:
        laptop.replaced.setdefault(project_id, deque(maxlen=REMEMBERED_JOBS)).append(job_id)

    def forget(self, laptop_id: str, job_id: str) -> None:
        """Stop re-sending this job's messages."""
        laptop = self._laptops.get(laptop_id)
        if laptop is not None:
            for project_id, kept in list(laptop.kept.items()):
                if kept.job_id == job_id:
                    del laptop.kept[project_id]
                    self._remember_replaced(laptop, project_id, job_id)   # stays forgotten

    # ---- tool calls ----

    async def call_tool(self, laptop_id: str, job_id: str, project_id: str, tool: str, source: str,
                        on_wait: Callable[[bool], Awaitable[None]]) -> ToolResult:
        """Ask the laptop to run a tool and wait for the answer.

        No time limit while the laptop is connected (the engine has its own). While it is away,
        `on_wait(True)` is called once and the clock starts; when it is back (or answers),
        `on_wait(False)`, and the same call is sent again. Raises LaptopGone when the clock
        runs out. Cancelling leaves nothing behind.
        """
        laptop = self._laptop(laptop_id)
        message = ToolCall(call_id=str(uuid.uuid4()), job_id=job_id, project_id=project_id,
                           tool=tool, source=source)
        call = _Call(message, asyncio.get_running_loop().create_future())
        laptop.calls[message.call_id] = call
        delivery = None
        try:
            if laptop.connection is not None:
                # Its own task: an answer or a lost connection ends the call whatever send is doing.
                delivery = asyncio.ensure_future(self._deliver(laptop, laptop.connection, message))
            while not call.answer.done():
                connection = laptop.connection
                if connection is not None:
                    await _first_of(asyncio.shield(call.answer), connection._gone.wait())
                else:
                    await self._wait_for_laptop(laptop, call, on_wait)
            return call.answer.result()
        finally:
            laptop.calls.pop(message.call_id, None)
            call.answer.cancel()
            if delivery is not None:
                delivery.cancel()

    async def _wait_for_laptop(self, laptop: _Laptop, call: _Call,
                               on_wait: Callable[[bool], Awaitable[None]]) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._laptop_wait_s
        await on_wait(True)
        while laptop.connection is None and not call.answer.done():
            left = deadline - loop.time()
            if left <= 0:
                raise LaptopGone("The laptop did not come back in time.")
            await _first_of(asyncio.shield(call.answer), laptop.here.wait(), timeout=left)
        await on_wait(False)

    def resolve(self, laptop_id: str, result: ToolResult) -> bool:
        """The laptop's answer. False if no such call is open for this laptop, or already answered."""
        laptop = self._laptops.get(laptop_id)
        call = laptop.calls.pop(result.call_id, None) if laptop else None
        if call is None or call.answer.done():
            return False
        call.answer.set_result(result)
        return True
