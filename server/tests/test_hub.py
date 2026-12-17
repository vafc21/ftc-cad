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
        self.fail = None          # an exception to raise from send
        self.got = asyncio.Event()
        self.active = 0
        self.overlapped = False
        self.pause = None         # an Event that send waits for

    async def send(self, msg):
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
    assert socket.sent == [state(job, value="done"), proposal]


async def test_second_connection_from_same_laptop_replaces_first():
    hub = Hub()
    first, first_connection = await join(hub)
    second, _ = await join(hub)
    assert first.closed and not second.closed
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
    await hub.send("desk", state(new, value="running"))
    await hub.send("desk", JobText(job_id=new, text="new "))
    await hub.send("desk", JobText(job_id=new, text="answer"))
    await hub.send("desk", state(other, OTHER_PROJECT, "done"))
    socket, _ = await join(hub)
    assert socket.sent == [
        state(new),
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
    assert socket.closed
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
    hub = Hub(laptop_wait_s=0.3)
    socket, connection = await join(hub)
    waits = Waits()
    task = start_call(hub, on_wait=waits)
    call = await socket.next_call()
    await hub.disconnect(connection)
    await waits.until(1)
    second, connection = await join(hub)
    await second.next_call()
    await waits.until(2)
    await hub.disconnect(connection)
    await waits.until(3)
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
