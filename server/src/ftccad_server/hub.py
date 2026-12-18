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
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .protocol import JobHelper, JobProposal, JobStateMsg, JobText, ServerMessage, ToolCall, ToolResult

log = logging.getLogger(__name__)

CLOSE_TIMEOUT_S = 5       # a socket that will not close is given up on after this

Send = Callable[[ServerMessage], Awaitable[None]]
Close = Callable[[], Awaitable[None]]


def _retrieve(task: asyncio.Future) -> None:
    if not task.cancelled():
        task.exception()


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
    helpers: dict[int, JobHelper] = field(default_factory=dict)   # the newest of each number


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
            text = JobText(job_id=kept.job_id, text=kept.text, reset=True) if kept.text else None
            helpers = list(kept.helpers.values())
            # As live, the change comes before the end, so a line that breaks in between never shows
            # an end without its change. Text and helpers can't come first: they do not name their project.
            order = (kept.proposal, text, *helpers, kept.state) if kept.proposal else (kept.state, text, *helpers)
            replay += [message for message in order if message is not None]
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

    @staticmethod
    async def _attempt(connection: Connection, message: ServerMessage) -> None:
        await connection._send(message)   # inside a task, so even a send that raises at once is caught

    async def _write(self, laptop: _Laptop, connection: Connection, message: ServerMessage) -> bool:
        """Send on this connection (its lock is held). Gives up if the connection goes meanwhile.
        Any failed send counts as a lost laptop. A slow send is left alone."""
        if connection._gone.is_set():
            return False
        sending = asyncio.ensure_future(self._attempt(connection, message))
        sending.add_done_callback(_retrieve)   # an error nobody looks at is not reported as lost
        gone = asyncio.ensure_future(connection._gone.wait())
        cancelled = None           # the caller was cancelled
        we_cancelled = False
        try:
            await asyncio.wait({sending, gone}, return_when=asyncio.FIRST_COMPLETED)
        except asyncio.CancelledError as error:
            cancelled = error
        finally:
            gone.cancel()
        if not sending.done():
            we_cancelled = True
            sending.cancel()
            if not connection._gone.is_set():
                await self._let_finish(sending, connection)   # no overlap with the next message
        failure = None
        if sending.done():
            if sending.cancelled():
                failure = None if we_cancelled else "CancelledError"
            elif sending.exception() is not None:
                failure = _what(sending.exception())
        if failure is not None:
            log.warning("sending to laptop %s failed: %s", connection.laptop_id, failure)
            if not connection._gone.is_set():
                self._drop(laptop, connection)
                self._close_later(connection)
        if cancelled is not None:
            raise cancelled
        return sending.done() and not sending.cancelled() and failure is None

    @staticmethod
    async def _let_finish(sending: asyncio.Future, connection: Connection) -> None:
        """Wait for a cancelled send to clean up, unless the connection goes first."""
        gone = asyncio.ensure_future(connection._gone.wait())
        try:
            await asyncio.wait({sending, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            gone.cancel()

    async def _deliver(self, laptop: _Laptop, connection: Connection, message: ServerMessage) -> None:
        async with connection._lock:
            # If the laptop has moved on, what was kept or is open goes out on its new connection.
            if laptop.connection is connection:
                await self._write(laptop, connection, message)

    # ---- messages for the app ----

    async def send(self, laptop_id: str, message: ServerMessage) -> None:
        """Send now if the laptop is here. Job state, text, helpers and proposals are also kept for a
        returning laptop (the newest job of each project only). Never raises for a bad socket."""
        laptop = self._laptop(laptop_id)
        self._keep(laptop, message)
        connection = laptop.connection
        if connection is not None:
            await self._deliver(laptop, connection, message)

    def _keep(self, laptop: _Laptop, message: ServerMessage) -> None:
        if isinstance(message, (JobStateMsg, JobProposal)):
            kept = laptop.kept.get(message.project_id)
            if kept is None or kept.job_id != message.job_id:
                # Only a new job's `queued` state makes it the newest. Anything else from another
                # job is late news about an older one: sent live, not kept.
                starts = isinstance(message, JobStateMsg) and message.state == "queued"
                if kept is not None and not starts:
                    return
                kept = laptop.kept[message.project_id] = _Kept(message.job_id)
            if isinstance(message, JobStateMsg):
                kept.state = message
            else:
                kept.proposal = message
        elif isinstance(message, (JobText, JobHelper)):
            # Kept only for a job whose state came first: the hub learns the project from it.
            kept = next((k for k in laptop.kept.values() if k.job_id == message.job_id), None)
            if kept is None:
                return
            if isinstance(message, JobHelper):
                kept.helpers[message.number] = message
            else:
                kept.text = message.text if message.reset else kept.text + message.text

    def forget(self, laptop_id: str, job_id: str) -> None:
        """Stop re-sending this job's messages."""
        laptop = self._laptops.get(laptop_id)
        if laptop is not None:
            laptop.kept = {p: k for p, k in laptop.kept.items() if k.job_id != job_id}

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
