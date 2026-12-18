import asyncio
import uuid

import pytest

from ftccad_server.hub import Hub, LaptopGone
from ftccad_server.protocol import (
    JobProposal, JobStateMsg, JobText, Report, ToolCall, ToolError, ToolResult,
)

PROJECT = str(uuid.uuid4())
OTHER_PROJECT = str(uuid.uuid4())
REPORT = Report(sizes={"w": 96.0}, total_size=[96.0, 48.0, 3.0], parts=[], holes=[], poses=[], connections=0)


def uid():
    return str(uuid.uuid4())


class FakeSocket:
    """What Task 8's WebSocket handler gives the hub: a send and a close."""

    def __init__(self):
        self.sent = []
        self.closed = False
        self.closing = asyncio.Event()   # set when close has been called
        self.fail = None          # an exception to raise from send
        self.got = asyncio.Event()
        self.active = 0
        self.overlapped = False
        self.pause = None         # an Event that send waits for
        self.entered = asyncio.Event()   # set when a send has started
        self.close_pause = None   # an Event that close waits for

    async def send(self, msg):
        self.entered.set()
        self.active += 1
        self.overlapped |= self.active > 1
        try:
            if self.pause is not None:
                await self.pause.wait()
            if self.fail:
                raise self.fail
            self.sent.append(msg)
            self.got.set()
            self.got = asyncio.Event()
        finally:
            self.active -= 1

    async def close(self):
        self.closed = True
        self.closing.set()
        if self.close_pause is not None:
            await self.close_pause.wait()

    async def next_matching(self, test):
        while True:
            for msg in self.sent:
                if test(msg):
                    return msg
            await self.got.wait()

    async def next_call(self, count=1):
        while len([m for m in self.sent if isinstance(m, ToolCall)]) < count:
            await self.got.wait()
        return [m for m in self.sent if isinstance(m, ToolCall)][count - 1]


async def join(hub, laptop_id="desk"):
    socket = FakeSocket()
    connection = await hub.connect(laptop_id, socket.send, socket.close)
    return socket, connection


class Waits:
    """An on_wait that records what it was told."""

    def __init__(self):
        self.calls = []
        self.changed = asyncio.Event()

    async def __call__(self, waiting):
        self.calls.append(waiting)
        self.changed.set()
        self.changed = asyncio.Event()

    async def until(self, count):
        while len(self.calls) < count:
            await self.changed.wait()


def ok(call_id):
    return ToolResult(call_id=call_id, ok=True, report=REPORT)


def start_call(hub, laptop_id="desk", on_wait=None, job_id=None, project_id=PROJECT, tool="run_design"):
    return asyncio.create_task(hub.call_tool(
        laptop_id, job_id or uid(), project_id, tool, "SIZES = {}", on_wait or Waits()))


def state(job_id, project_id=PROJECT, value="running"):
    return JobStateMsg(job_id=job_id, project_id=project_id, state=value)


# ---- the tests the brief asks for ----

async def test_call_goes_to_the_right_laptop():
    hub = Hub()
    desk, _ = await join(hub, "desk")
    lab, _ = await join(hub, "lab")
    task = start_call(hub, "lab")
    call = await lab.next_call()
    assert call.tool == "run_design" and call.project_id == PROJECT
    assert desk.sent == []
    assert hub.resolve("lab", ok(call.call_id))
    assert (await task).ok


async def test_drop_mid_call_then_reconnect_resends():
    hub = Hub()
    first, connection = await join(hub)
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    call = await first.next_call()
    await hub.disconnect(connection)
    await waits.until(1)
    assert waits.calls == [True]
    second, _ = await join(hub)
    again = await second.next_call()
    assert again == call                      # same call_id, same content
    await waits.until(2)
    assert waits.calls == [True, False]
    hub.resolve("desk", ok(call.call_id))
    assert (await task).call_id == call.call_id


async def test_gives_up_after_laptop_wait():
    hub = Hub(laptop_wait_s=0.1)
    waits = Waits()
    task = start_call(hub, on_wait=waits)          # never connected
    with pytest.raises(LaptopGone):
        await task
    assert waits.calls == [True]


async def test_other_laptop_cannot_answer():
    hub = Hub()
    desk, _ = await join(hub, "desk")
    await join(hub, "lab")
    task = start_call(hub, "desk")
    call = await desk.next_call()
    assert hub.resolve("lab", ok(call.call_id)) is False
    assert not task.done()
    assert hub.resolve("desk", ok(call.call_id)) is True
    await task


async def test_proposal_made_while_offline_arrives_on_reconnect():
    hub = Hub()
    job = uid()
    proposal = JobProposal(job_id=job, project_id=PROJECT, base_version=2, source="x = 1", report=REPORT)
    await hub.send("desk", state(job, value="done"))
    await hub.send("desk", proposal)
    socket, _ = await join(hub)
    assert socket.sent == [proposal, state(job, value="done")]


@pytest.mark.parametrize("value", ["running", "done"])
async def test_a_line_that_breaks_in_the_replay_never_shows_an_end_without_its_change(value):
    """As live: the change, then the end. What comes first names the project, which text does not."""
    hub = Hub()
    job, new = uid(), uid()
    proposal = JobProposal(job_id=job, project_id=PROJECT, base_version=2, source="x = 1", report=REPORT)
    for message in (state(job, value="queued"), state(job), JobText(job_id=job, text="Ready."), proposal,
                    state(job, value=value)):
        await hub.send("desk", message)
    whole = [proposal, JobText(job_id=job, text="Ready.", reset=True), state(job, value=value)]
    for cut in range(4):
        socket, sent = FakeSocket(), []

        async def breaks(message):
            if len(sent) == cut:
                raise ConnectionError
            sent.append(message)

        await hub.connect("desk", breaks, socket.close)
        assert sent == whole[:cut]
    await hub.send("desk", state(new, value="queued"))
    await hub.send("desk", JobText(job_id=new, text="Hello"))
    socket, _ = await join(hub)   # nothing of the older job, and `queued` comes first
    assert socket.sent == [state(new, value="queued"), JobText(job_id=new, text="Hello", reset=True)]


async def test_second_connection_from_same_laptop_replaces_first():
    hub = Hub()
    first, first_connection = await join(hub)
    second, _ = await join(hub)
    await asyncio.wait_for(first.closing.wait(), 2)
    assert not second.closing.is_set()
    task = start_call(hub)
    call = await second.next_call()
    assert [m for m in first.sent if isinstance(m, ToolCall)] == []
    # the first socket's late disconnect changes nothing
    await hub.disconnect(first_connection)
    assert not task.done()
    await hub.send("desk", state(uid()))
    assert len(second.sent) == 2
    hub.resolve("desk", ok(call.call_id))
    await task


# ---- rulings: what is kept ----

async def test_only_newest_job_per_project_is_kept():
    hub = Hub()
    old, new, other = uid(), uid(), uid()
    await hub.send("desk", state(old, value="done"))
    await hub.send("desk", JobText(job_id=old, text="old answer"))
    await hub.send("desk", state(new, value="queued"))
    await hub.send("desk", JobText(job_id=new, text="new "))
    await hub.send("desk", JobText(job_id=new, text="answer"))
    await hub.send("desk", state(other, OTHER_PROJECT, "done"))
    socket, _ = await join(hub)
    assert socket.sent == [
        state(new, value="queued"),
        JobText(job_id=new, text="new answer", reset=True),
        state(other, OTHER_PROJECT, "done"),
    ]


async def test_latest_state_wins_and_text_can_be_reset():
    hub = Hub()
    job = uid()
    await hub.send("desk", state(job, value="queued"))
    await hub.send("desk", state(job, value="running"))
    await hub.send("desk", JobText(job_id=job, text="draft"))
    await hub.send("desk", JobText(job_id=job, text="final", reset=True))
    await hub.send("desk", JobText(job_id=job, text=" words"))
    socket, _ = await join(hub)
    assert socket.sent == [state(job), JobText(job_id=job, text="final words", reset=True)]


async def test_text_written_while_offline_is_whole_after_reconnect():
    hub = Hub()
    job = uid()
    first, connection = await join(hub)
    await hub.send("desk", state(job))
    await hub.send("desk", JobText(job_id=job, text="Hello "))
    await hub.disconnect(connection)
    await hub.send("desk", JobText(job_id=job, text="again"))
    second, _ = await join(hub)
    assert second.sent[-1] == JobText(job_id=job, text="Hello again", reset=True)


async def test_text_for_a_job_without_a_state_is_sent_but_not_kept():
    hub = Hub()
    first, _ = await join(hub)
    stray = JobText(job_id=uid(), text="hi")
    await hub.send("desk", stray)
    assert first.sent == [stray]
    second, _ = await join(hub)
    assert second.sent == []


async def test_errors_are_sent_but_not_kept():
    from ftccad_server.protocol import ErrorMsg
    hub = Hub()
    first, _ = await join(hub)
    await hub.send("desk", ErrorMsg(message="Something broke."))
    assert len(first.sent) == 1
    second, _ = await join(hub)
    assert second.sent == []


async def test_forget_stops_resending_a_job():
    hub = Hub()
    job, keep = uid(), uid()
    await hub.send("desk", state(job))
    await hub.send("desk", JobText(job_id=job, text="x"))
    await hub.send("desk", state(keep, OTHER_PROJECT))
    hub.forget("desk", job)
    hub.forget("desk", uid())            # unknown job: nothing happens
    hub.forget("nobody", job)            # unknown laptop: nothing happens
    socket, _ = await join(hub)
    assert socket.sent == [state(keep, OTHER_PROJECT)]


async def test_kept_messages_go_out_before_open_calls_and_before_new_messages():
    hub = Hub()
    job = uid()
    await hub.send("desk", state(job))
    task = start_call(hub, job_id=job)           # waiting, laptop never connected
    socket = FakeSocket()
    socket.pause = asyncio.Event()               # the first send is slow
    connected = asyncio.create_task(hub.connect("desk", socket.send, socket.close))
    await asyncio.sleep(0)
    late = asyncio.create_task(hub.send("desk", JobText(job_id=job, text="new")))
    await asyncio.sleep(0)
    socket.pause.set()
    await connected
    await late
    kinds = [type(m).__name__ for m in socket.sent]
    assert kinds == ["JobStateMsg", "ToolCall", "JobText"]
    assert socket.sent[-1].reset is False and socket.sent[-1].text == "new"
    task.cancel()


async def test_sends_on_one_connection_never_overlap():
    hub = Hub()
    socket, _ = await join(hub)
    socket.pause = asyncio.Event()
    job = uid()
    tasks = [asyncio.create_task(hub.send("desk", JobText(job_id=job, text=str(i)))) for i in range(5)]
    for _ in range(5):
        await asyncio.sleep(0)
    socket.pause.set()
    await asyncio.gather(*tasks)
    assert socket.overlapped is False
    assert [m.text for m in socket.sent] == ["0", "1", "2", "3", "4"]


# ---- rulings: failures ----

async def test_send_failure_does_not_raise_and_counts_as_disconnect():
    hub = Hub()
    socket, _ = await join(hub)
    socket.fail = ConnectionError("wifi")
    job = uid()
    await hub.send("desk", state(job))                  # must not raise
    await asyncio.wait_for(socket.closing.wait(), 2)
    second, _ = await join(hub)
    assert second.sent == [state(job)]                  # kept


async def test_send_failure_during_a_call_waits_for_the_laptop():
    hub = Hub(laptop_wait_s=5)
    socket, _ = await join(hub)
    socket.fail = ConnectionError("wifi")
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    await waits.until(1)
    second, _ = await join(hub)
    call = await second.next_call()
    await waits.until(2)
    hub.resolve("desk", ok(call.call_id))
    await task


async def test_failed_replay_leaves_the_laptop_away():
    hub = Hub(laptop_wait_s=5)
    await hub.send("desk", state(uid()))
    socket = FakeSocket()
    socket.fail = ConnectionError("wifi")
    await hub.connect("desk", socket.send, socket.close)    # does not raise
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    await waits.until(1)                                    # away, so it waits
    task.cancel()


async def test_close_failure_on_replace_is_ignored():
    hub = Hub()
    first = FakeSocket()

    async def broken_close():
        raise RuntimeError("already closed")

    await hub.connect("desk", first.send, broken_close)
    second, _ = await join(hub)                             # does not raise
    await hub.send("desk", state(uid()))
    assert len(second.sent) == 1


# ---- rulings: waiting ----

async def test_connected_calls_have_no_time_limit():
    hub = Hub(laptop_wait_s=0.05)
    socket, _ = await join(hub)
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    call = await socket.next_call()
    await asyncio.sleep(0.2)                                # four times the limit
    assert not task.done() and waits.calls == []
    hub.resolve("desk", ok(call.call_id))
    await task


async def test_each_absence_gets_a_fresh_clock():
    # Two absences of 0.25 s add up to more than the 0.4 s limit; one clock would give up.
    hub = Hub(laptop_wait_s=0.4)
    socket, connection = await join(hub)
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    call = await socket.next_call()
    await hub.disconnect(connection)
    await waits.until(1)
    await asyncio.sleep(0.25)
    second, connection = await join(hub)
    await second.next_call()
    await waits.until(2)
    await hub.disconnect(connection)
    await waits.until(3)
    await asyncio.sleep(0.25)
    third, _ = await join(hub)
    await third.next_call()
    await waits.until(4)
    assert waits.calls == [True, False, True, False]
    hub.resolve("desk", ok(call.call_id))
    await task


async def test_replacing_a_connection_is_not_an_absence():
    hub = Hub()
    first, _ = await join(hub)
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    call = await first.next_call()
    second, _ = await join(hub)
    assert await second.next_call() == call                 # re-sent to the new one
    assert waits.calls == []
    hub.resolve("desk", ok(call.call_id))
    await task


async def test_answer_while_away_still_ends_the_wait():
    hub = Hub()
    socket, connection = await join(hub)
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    call = await socket.next_call()
    await hub.disconnect(connection)
    await waits.until(1)
    assert hub.resolve("desk", ok(call.call_id))            # arrives late over the old socket
    await task
    assert waits.calls == [True, False]


async def test_cancelling_a_call_leaves_nothing_behind():
    hub = Hub()
    socket, _ = await join(hub)
    task = start_call(hub)
    call = await socket.next_call()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hub.resolve("desk", ok(call.call_id)) is False
    again, _ = await join(hub)                              # a reconnect does not send it again
    assert again.sent == []


async def test_cancelling_while_away_leaves_nothing_behind():
    hub = Hub()
    task = start_call(hub)
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    socket, _ = await join(hub)
    assert socket.sent == []


async def test_first_answer_wins():
    hub = Hub()
    socket, _ = await join(hub)
    task = start_call(hub)
    call = await socket.next_call()
    first = ok(call.call_id)
    assert hub.resolve("desk", first)
    assert hub.resolve("desk", ToolResult(call_id=call.call_id, ok=False, error=ToolError(kind="build", message="x"))) is False
    assert await task is first


async def test_unknown_call_and_unknown_laptop_resolve_false():
    hub = Hub()
    assert hub.resolve("desk", ok(uid())) is False
    assert hub.resolve("ghost", ok(uid())) is False


async def test_several_calls_at_once_work_independently():
    hub = Hub()
    desk, _ = await join(hub, "desk")
    lab, _ = await join(hub, "lab")
    a = start_call(hub, "desk")
    b = start_call(hub, "desk", tool="take_pictures")
    c = start_call(hub, "lab")
    first = await desk.next_call(1)
    second = await desk.next_call(2)
    third = await lab.next_call()
    assert len({first.call_id, second.call_id, third.call_id}) == 3
    hub.resolve("desk", ok(second.call_id))
    await b
    assert not a.done() and not c.done()
    hub.resolve("lab", ok(third.call_id))
    await c
    hub.resolve("desk", ok(first.call_id))
    await a


async def test_calls_made_while_away_are_all_sent_after_reconnect():
    hub = Hub()
    a, b = start_call(hub), start_call(hub)
    await asyncio.sleep(0)
    socket, _ = await join(hub)
    first, second = await socket.next_call(1), await socket.next_call(2)
    hub.resolve("desk", ok(first.call_id))
    hub.resolve("desk", ok(second.call_id))
    await asyncio.gather(a, b)


async def test_stale_disconnect_for_a_dropped_connection_is_harmless():
    hub = Hub()
    socket, connection = await join(hub)
    await hub.disconnect(connection)
    await hub.disconnect(connection)                        # twice: nothing happens
    second, _ = await join(hub)
    await hub.disconnect(connection)                        # old one again: second stays
    await hub.send("desk", state(uid()))
    assert len(second.sent) == 1


# ---- hanging sockets ----

async def test_hanging_send_does_not_stop_an_answer_ending_the_call():
    hub = Hub(laptop_wait_s=0.2)
    old = FakeSocket()
    old.pause = asyncio.Event()                             # never set: the send hangs
    await hub.connect("desk", old.send, old.close)
    task = start_call(hub)
    await old.entered.wait()
    new, _ = await join(hub)
    call = await new.next_call()
    assert hub.resolve("desk", ok(call.call_id))
    assert (await asyncio.wait_for(task, 2)).call_id == call.call_id


async def test_hanging_send_then_disconnect_counts_as_away():
    hub = Hub(laptop_wait_s=0.1)
    old = FakeSocket()
    old.pause = asyncio.Event()
    connection = await hub.connect("desk", old.send, old.close)
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    await old.entered.wait()
    await hub.disconnect(connection)
    with pytest.raises(LaptopGone):
        await asyncio.wait_for(task, 2)
    assert waits.calls == [True]


async def test_hanging_close_after_a_failed_send_blocks_nothing():
    hub = Hub()
    socket, _ = await join(hub)
    socket.fail = ConnectionError("wifi")
    socket.close_pause = asyncio.Event()                    # close never finishes
    job = uid()
    await asyncio.wait_for(hub.send("desk", state(job)), 2)
    second, _ = await asyncio.wait_for(join(hub), 2)
    assert second.sent == [state(job)]


async def test_a_slow_live_send_still_works():
    hub = Hub(laptop_wait_s=0.05)
    socket, _ = await join(hub)
    socket.pause = asyncio.Event()
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    await socket.entered.wait()
    await asyncio.sleep(0.2)                                # slow, well past the wait limit
    socket.pause.set()
    call = await socket.next_call()
    assert hub.resolve("desk", ok(call.call_id))
    await task
    assert waits.calls == []


async def test_reconnect_replays_at_once_even_if_the_old_close_hangs_or_sends():
    hub = Hub()
    job = uid()
    await hub.send("desk", state(job))
    first = FakeSocket()

    async def close_that_sends():
        await hub.send("desk", JobText(job_id=job, text="from close"))
        await asyncio.Event().wait()                        # and never finishes

    await hub.connect("desk", first.send, close_that_sends)
    second = FakeSocket()
    await asyncio.wait_for(hub.connect("desk", second.send, second.close), 2)
    assert second.sent[0] == state(job)


async def test_cancelled_connect_leaves_the_laptop_away():
    hub = Hub(laptop_wait_s=0.1)
    await hub.send("desk", state(uid()))
    socket = FakeSocket()
    socket.pause = asyncio.Event()
    connecting = asyncio.create_task(hub.connect("desk", socket.send, socket.close))
    await socket.entered.wait()
    connecting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await connecting
    waits = Waits()
    with pytest.raises(LaptopGone):
        await asyncio.wait_for(start_call(hub, on_wait=waits), 2)
    assert waits.calls == [True]


async def test_replay_skips_answered_calls_and_stops_when_replaced():
    hub = Hub()
    a, b = start_call(hub), start_call(hub)
    await asyncio.sleep(0)
    call_ids = list(hub._laptops["desk"].calls)
    first = FakeSocket()
    first.pause = asyncio.Event()
    connecting = asyncio.create_task(hub.connect("desk", first.send, first.close))
    await first.entered.wait()                              # the first call is being sent
    hub.resolve("desk", ok(call_ids[1]))                    # the second is answered meanwhile
    first.pause.set()
    await connecting
    assert [m.call_id for m in first.sent] == [call_ids[0]]
    hub.resolve("desk", ok(call_ids[0]))
    await asyncio.gather(a, b)


async def test_replay_stops_when_the_connection_is_replaced():
    hub = Hub()
    await hub.send("desk", state(uid()))
    await hub.send("desk", state(uid(), OTHER_PROJECT))
    first = FakeSocket()
    first.pause = asyncio.Event()
    connecting = asyncio.create_task(hub.connect("desk", first.send, first.close))
    await first.entered.wait()
    second, _ = await join(hub)
    await connecting
    assert first.sent == []
    assert len(second.sent) == 2


# ---- late messages, logging ----

async def test_a_late_message_from_an_older_job_does_not_wipe_the_newest():
    hub = Hub()
    old, new = uid(), uid()
    await hub.send("desk", state(old))
    await hub.send("desk", state(new, value="queued"))
    await hub.send("desk", JobText(job_id=new, text="B1 "))
    live, _ = await join(hub)
    stopped = state(old, value="stopped")
    await hub.send("desk", stopped)                         # late
    assert live.sent[-1] == stopped                         # still sent live
    await hub.send("desk", JobText(job_id=old, text="late words"))
    await hub.send("desk", JobText(job_id=new, text="B2"))
    later, _ = await join(hub)
    assert later.sent == [state(new, value="queued"), JobText(job_id=new, text="B1 B2", reset=True)]


async def test_send_and_close_failures_are_logged_without_contents(caplog):
    hub = Hub()
    socket, _ = await join(hub)
    socket.fail = ConnectionError("secret-detail")
    with caplog.at_level("DEBUG", logger="ftccad_server.hub"):
        await hub.send("desk", JobText(job_id=uid(), text="private words"))

    async def bad_close():
        raise RuntimeError("secret-close")

    await hub.connect("desk", FakeSocket().send, bad_close)
    with caplog.at_level("DEBUG", logger="ftccad_server.hub"):
        await hub.connect("desk", FakeSocket().send, FakeSocket().close)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    text = caplog.text
    assert "ConnectionError" in text and "RuntimeError" in text
    assert "private words" not in text
    assert "secret-detail" not in text and "secret-close" not in text


# ---- round 2: every failed send counts as a lost laptop ----

async def away_for_good(hub, **kw):
    """Start a call and show that the laptop counts as away (on_wait, then LaptopGone)."""
    waits = Waits()
    with pytest.raises(LaptopGone):
        await asyncio.wait_for(start_call(hub, on_wait=waits), 2)
    assert waits.calls == [True]


async def test_send_that_raises_before_returning_an_awaitable_is_a_lost_laptop():
    hub = Hub(laptop_wait_s=0.1)

    def send(message):                       # a plain function, not async
        raise ValueError("cannot serialise")

    await hub.connect("desk", send)
    await hub.send("desk", state(uid()))     # does not raise
    await away_for_good(hub)


async def test_send_that_cancels_itself_is_a_lost_laptop():
    hub = Hub(laptop_wait_s=0.1)
    socket, _ = await join(hub)
    socket.fail = asyncio.CancelledError()
    await asyncio.wait_for(hub.send("desk", state(uid())), 2)
    await away_for_good(hub)


class Noise:
    """Collects "Task exception was never retrieved" style reports."""

    def __init__(self):
        self.reports = []

    def install(self):
        asyncio.get_running_loop().set_exception_handler(lambda loop, ctx: self.reports.append(ctx))

    def check(self):
        import gc
        gc.collect()
        assert self.reports == []


async def test_caller_cancelled_in_the_same_tick_as_a_failing_send():
    noise = Noise()
    noise.install()
    hub = Hub(laptop_wait_s=0.1)
    release = asyncio.Event()
    entered = asyncio.Event()

    async def send(message):
        entered.set()
        await release.wait()
        raise ConnectionError("wifi")

    await hub.connect("desk", send)
    task = asyncio.create_task(hub.send("desk", state(uid())))
    await entered.wait()
    release.set()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await away_for_good(hub)
    noise.check()


async def test_send_that_turns_a_cancel_into_another_error():
    noise = Noise()
    noise.install()
    hub = Hub(laptop_wait_s=0.1)
    entered = asyncio.Event()

    async def send(message):
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise RuntimeError("cleanup failed") from None

    await hub.connect("desk", send)
    task = asyncio.create_task(hub.send("desk", state(uid())))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await away_for_good(hub)
    noise.check()


async def test_a_cancelled_send_finishes_its_cleanup_before_the_next_message():
    hub = Hub()
    log = []
    cleanup_started, cleanup_done = asyncio.Event(), asyncio.Event()
    first_in = asyncio.Event()

    async def send(message):
        log.append(("start", message.text))
        if message.text == "first":
            first_in.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cleanup_started.set()
                await cleanup_done.wait()
                log.append(("cleaned", "first"))
                raise
        log.append(("end", message.text))

    await hub.connect("desk", send)
    job = uid()
    first = asyncio.create_task(hub.send("desk", JobText(job_id=job, text="first")))
    await first_in.wait()
    second = asyncio.create_task(hub.send("desk", JobText(job_id=job, text="second")))
    await asyncio.sleep(0)
    first.cancel()
    await cleanup_started.wait()
    for _ in range(5):
        await asyncio.sleep(0)
    assert ("start", "second") not in log
    cleanup_done.set()
    with pytest.raises(asyncio.CancelledError):
        await first
    await second
    assert log == [("start", "first"), ("cleaned", "first"), ("start", "second"), ("end", "second")]


async def test_a_send_that_will_not_stop_does_not_hold_up_a_lost_connection():
    hub = Hub(laptop_wait_s=0.1)
    stubborn = asyncio.Event()
    entered = asyncio.Event()

    async def send(message):
        entered.set()
        while not stubborn.is_set():
            try:
                await stubborn.wait()
            except asyncio.CancelledError:
                await stubborn.wait()          # ignores the cancel until released

    connection = await hub.connect("desk", send)
    sending = asyncio.create_task(hub.send("desk", state(uid())))
    await entered.wait()
    await hub.disconnect(connection)
    await away_for_good(hub)
    stubborn.set()
    await asyncio.wait_for(sending, 2)


async def test_only_a_queued_state_starts_a_new_newest_job():
    hub = Hub()
    first = uid()
    await hub.send("desk", state(first, value="queued"))
    for _ in range(60):                                   # more jobs than any memory of old ones
        await hub.send("desk", state(uid(), value="queued"))
    newest = uid()
    await hub.send("desk", state(newest, value="queued"))
    await hub.send("desk", JobText(job_id=newest, text="N"))
    await hub.send("desk", state(first, value="stopped"))          # very old and late
    await hub.send("desk", JobProposal(job_id=first, project_id=PROJECT, base_version=1,
                                       source="x", report=REPORT))
    socket, _ = await join(hub)
    assert socket.sent == [state(newest, value="queued"), JobText(job_id=newest, text="N", reset=True)]


# ---- lone surrogates ----

async def test_half_an_emoji_in_kept_text_does_not_lock_the_laptop_out():
    hub = Hub()
    job = uid()
    await hub.send("desk", state(job))
    await hub.send("desk", JobText(job_id=job, text="ok \ud83d"))
    await hub.send("desk", JobText(job_id=job, text="\ude00 \U0001F916"))      # split over two pieces
    socket, _ = await join(hub)
    assert socket.sent[-1].text == "ok \ufffd\ufffd \U0001F916"
    from ftccad_server.protocol import dump
    dump(socket.sent[-1]).encode("utf-8")                 # can be written out


# ---- helpers (Task 11) ----

def helper(job_id, number, state="working", tools=(), text=""):
    from ftccad_server.protocol import JobHelper
    return JobHelper(job_id=job_id, number=number, task=f"part {number}", state=state, tools=list(tools), text=text)


async def test_a_reconnect_gets_the_newest_helper_messages():
    hub = Hub()
    job, new = uid(), uid()
    first, connection = await join(hub)
    await hub.send("desk", state(job, value="queued"))
    await hub.send("desk", state(job))
    await hub.send("desk", helper(job, 1))
    await hub.send("desk", helper(job, 2))
    await hub.send("desk", JobText(job_id=job, text="Measuring."))
    await hub.disconnect(connection)
    await hub.send("desk", helper(job, 1, tools=["read_design"]))
    await hub.send("desk", helper(job, 1, "done", ["read_design"], "40 mm"))
    second, _ = await join(hub)
    assert second.sent == [state(job), JobText(job_id=job, text="Measuring.", reset=True),
                           helper(job, 1, "done", ["read_design"], "40 mm"), helper(job, 2)]
    # With a change: as live, the change and the helpers come before the end.
    proposal = JobProposal(job_id=job, project_id=PROJECT, base_version=1, source="x = 1", report=REPORT)
    await hub.send("desk", helper(job, 2, "done"))
    await hub.send("desk", proposal)
    await hub.send("desk", state(job, value="done"))
    third, _ = await join(hub)
    assert third.sent == [proposal, JobText(job_id=job, text="Measuring.", reset=True),
                          helper(job, 1, "done", ["read_design"], "40 mm"), helper(job, 2, "done"),
                          state(job, value="done")]
    # A newer job of the project, a stray helper message and a forgotten job keep nothing of them.
    await hub.send("desk", helper(uid(), 1))
    await hub.send("desk", state(new, value="queued"))
    await hub.send("desk", helper(job, 3))
    fourth, _ = await join(hub)
    assert fourth.sent == [state(new, value="queued")]
    await hub.send("desk", helper(new, 1))
    hub.forget("desk", new)
    fifth, _ = await join(hub)
    assert fifth.sent == []
