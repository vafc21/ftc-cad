import asyncio
import base64
import json
import logging
import threading
import uuid
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path

import httpx2
import pytest
import uvicorn
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import ImageContent, TextContent

from ftccad_server.hub import Hub
from ftccad_server.protocol import Picture, Report, ToolCall, ToolError, ToolResult
from ftccad_server.tools import MAX_REPORT, JobContext, ToolServer, _for_ai, _Job, _job

LAPTOP = "desk"
PNG = b"\x89PNG\r\n\x1a\n" + b"not really a picture"
PNG64 = base64.b64encode(PNG).decode()
OLD = 'SIZES = {"a": 1}\n'


def report_for(source: str) -> Report:
    """A report that shows which source it was made from."""
    return Report(sizes={"chars": float(len(source))}, total_size=[1.0, 1.0, 1.0],
                  parts=[], holes=[], poses=[], connections=0)


class FakeLaptop:
    """The laptop's side: answers each tool call with `hub.resolve`, like the app would."""

    def __init__(self, hub: Hub):
        self.hub = hub
        self.calls: list[ToolCall] = []
        self.tasks: set[asyncio.Task] = set()
        self.handle = self.default

    async def send(self, message):
        if isinstance(message, ToolCall):
            self.calls.append(message)
            task = asyncio.ensure_future(self._answer(message))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _answer(self, call: ToolCall):
        result = await self.handle(call)
        self.hub.resolve(LAPTOP, result)

    @staticmethod
    async def default(call: ToolCall) -> ToolResult:
        if call.tool == "run_design":
            return ToolResult(call_id=call.call_id, ok=True, report=report_for(call.source))
        pictures = [Picture(view=v, png_base64=PNG64) for v in ("iso", "front", "top", "right")]
        return ToolResult(call_id=call.call_id, ok=True, pictures=pictures)


def make_context(draft=OLD, **kwargs) -> JobContext:
    async def on_wait(waiting: bool) -> None:
        pass

    return JobContext(job_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()), laptop_id=LAPTOP,
                      base_source=draft, draft=draft, verified_source=None, report=None,
                      on_wait=on_wait, **kwargs)


class Rig:
    def __init__(self, hub, laptop, tools, url):
        self.hub, self.laptop, self.tools, self.url = hub, laptop, tools, url

    def open(self, ctx=None) -> tuple[JobContext, str]:
        ctx = ctx or make_context()
        return ctx, self.tools.open(ctx)

    @asynccontextmanager
    async def session(self, token: str):
        client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"})
        async with client, streamable_http_client(self.url, http_client=client) as streams:
            async with ClientSession(streams[0], streams[1]) as session:
                await session.initialize()
                yield session

    async def post(self, headers, host=None):
        async with httpx2.AsyncClient() as client:
            return await client.post(
                self.url, headers={"Accept": "application/json, text/event-stream", **headers},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})


@pytest.fixture
async def rig():
    hub = Hub(laptop_wait_s=0)
    laptop = FakeLaptop(hub)
    await hub.connect(LAPTOP, laptop.send)
    tools = ToolServer(hub)
    server = uvicorn.Server(uvicorn.Config(tools.asgi_app(), host="127.0.0.1", port=0,
                                           log_level="warning", lifespan="on"))
    serving = asyncio.ensure_future(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield Rig(hub, laptop, tools, f"http://127.0.0.1:{port}/mcp")
    server.should_exit = True
    await serving


def text_of(result) -> str:
    assert [type(c) for c in result.content] == [TextContent]
    return result.content[0].text


async def test_lists_exactly_four_tools(rig):
    _, token = rig.open()
    async with rig.session(token) as session:
        tools = (await session.list_tools()).tools
        assert sorted(t.name for t in tools) == ["read_design", "run_design", "take_pictures", "write_design"]
        assert all(t.description and len(t.description) < 400 for t in tools)
        assert (await session.list_resources()).resources == []
        assert (await session.list_prompts()).prompts == []


async def test_wrong_or_closed_token_gets_401(rig):
    ctx, token = rig.open()
    for headers in ({}, {"Authorization": "Bearer nope"}, {"Authorization": token},
                    {"Authorization": f"Basic {token}"}, {"Authorization": "Bearer"}):
        response = await rig.post(headers)
        assert response.status_code == 401, headers
        assert response.content == b""
    assert (await rig.post({"Authorization": f"Bearer {token}"})).status_code == 200
    rig.tools.close(token)
    response = await rig.post({"Authorization": f"Bearer {token}"})
    assert response.status_code == 401
    assert token not in response.text


async def test_tokens_are_long_and_different(rig):
    _, a = rig.open()
    _, b = rig.open()
    assert a != b and len(a) >= 40


async def test_two_jobs_at_once_see_their_own_design(rig):
    one, token_one = rig.open(make_context("# job one is longer\n"))
    two, token_two = rig.open(make_context("# 2\n"))
    both_here = asyncio.Event()
    waiting: list[ToolCall] = []

    async def together(call):
        waiting.append(call)
        if len(waiting) == 2:
            both_here.set()
        await both_here.wait()          # neither answers until both calls are open
        return await FakeLaptop.default(call)

    rig.laptop.handle = together
    async with rig.session(token_one) as a, rig.session(token_two) as b:
        ran_a, ran_b = await asyncio.gather(a.call_tool("run_design", {}), b.call_tool("run_design", {}))
        assert {c.job_id for c in waiting} == {one.job_id, two.job_id}
        assert json.loads(text_of(ran_a))["sizes"]["chars"] == len(one.draft)
        assert json.loads(text_of(ran_b))["sizes"]["chars"] == len(two.draft)
        await a.call_tool("write_design", {"source": "# changed by one\n"})
        assert text_of(await a.call_tool("read_design", {})) == "# changed by one\n"
        assert text_of(await b.call_tool("read_design", {})) == "# 2\n"
    assert one.verified_source is None and two.verified_source == "# 2\n"


async def test_read_design_returns_the_draft(rig):
    ctx, token = rig.open(make_context("x = 1\n"))
    async with rig.session(token) as session:
        assert text_of(await session.call_tool("read_design", {})) == "x = 1\n"
        ctx.draft = "x = 2\n"    # the student changed it
        assert text_of(await session.call_tool("read_design", {})) == "x = 2\n"


async def test_write_saves_and_clears_verified(rig):
    ctx, token = rig.open()
    async with rig.session(token) as session:
        await session.call_tool("run_design", {})
        assert ctx.verified_source == OLD and ctx.report is not None
        answer = text_of(await session.call_tool("write_design", {"source": "# new\n"}))
        assert "run_design" in answer and "\n" not in answer.strip()
        assert ctx.draft == "# new\n" and ctx.verified_source is None
        assert ctx.base_source == OLD


async def test_write_refuses_more_than_200000_characters(rig):
    ctx, token = rig.open()
    async with rig.session(token) as session:
        await session.call_tool("run_design", {})
        answer = text_of(await session.call_tool("write_design", {"source": "x" * 200_001}))
        assert "200,000" in answer and "Traceback" not in answer
        assert ctx.draft == OLD and ctx.verified_source == OLD
        await session.call_tool("write_design", {"source": "x" * 200_000})
        assert ctx.draft == "x" * 200_000


async def test_run_returns_the_report_and_remembers_it(rig):
    ctx, token = rig.open()
    async with rig.session(token) as session:
        result = await session.call_tool("run_design", {})
        assert not result.is_error
        report = json.loads(text_of(result))
        assert report["sizes"] == {"chars": float(len(OLD))}
        assert ctx.verified_source == OLD
        assert ctx.report == report
        assert rig.laptop.calls[0].source == OLD and rig.laptop.calls[0].job_id == ctx.job_id


def big_report(holes=0, parts=1, sizes=1, poses=2, diameter=lambda n: 5.0) -> Report:
    return Report(
        sizes={f"size_{n}": float(n) for n in range(sizes)}, total_size=[400.0, 400.0, 6.0],
        parts=[{"name": f"plate_{n}", "size": [400.0, 400.0, 6.0], "volume": 771504.4408, "valid": True}
               for n in range(parts)],
        holes=[{"part": "plate_0", "diameter": diameter(n), "center": [n % 40 * 9.75, n // 40 * 9.75, 3.0],
                "axis": [0.0, 0.0, 1.0], "depth": 6.0} for n in range(holes)],
        poses=[f"pose_{n}" for n in range(poses)], connections=0)


async def test_a_long_report_is_shortened_for_the_ai_only(rig):
    ctx, token = rig.open()
    full = big_report(holes=1600, diameter=lambda n: 3.2 if n % 100 == 0 else 5.0)

    async def big(call):
        return ToolResult(call_id=call.call_id, ok=True, report=full)

    rig.laptop.handle = big
    async with rig.session(token) as session:
        text = text_of(await session.call_tool("run_design", {}))
    assert len(json.dumps(full.model_dump())) > 140_000 and len(text) <= MAX_REPORT == 30_000
    assert ctx.report == full.model_dump() and ctx.verified_source == OLD   # what the app and the proposal get
    short = json.loads(text)
    assert text.startswith('{"shortened": "This report was too long')   # what it sees first
    *first, rest = short.pop("holes")
    assert len(first) >= 100 and first == full.model_dump()["holes"][:len(first)]
    assert rest == f"... and {1600 - len(first):,} more holes"
    assert short.pop("holes_by_diameter") == {"5.0": 1584, "3.2": 16}
    del short["shortened"]
    assert short == {name: value for name, value in full.model_dump().items() if name != "holes"}


def test_a_report_is_only_shortened_above_the_limit():
    report = big_report(holes=1600).model_dump()
    while len(json.dumps(report)) > MAX_REPORT:
        report["holes"].pop()
    assert len(report["holes"]) > 250
    assert _for_ai(report) == json.dumps(report)
    report["poses"] += ["another"] * 10
    assert "shortened" in json.loads(_for_ai(report))


def test_every_long_list_is_shortened():
    """As many entries as the app allows in each list."""
    report = big_report(5000, 5000, 5000, 5000, diameter=lambda n: n // 2 / 1000 if n < 4000 else 5.0).model_dump()
    text = _for_ai(report)
    assert len(text) <= MAX_REPORT
    short = json.loads(text)
    kept = len(short["holes"]) - 1
    assert kept >= 25
    for name in ("parts", "holes", "poses"):
        assert short[name] == [*report[name][:kept], f"... and {5000 - kept:,} more {name}"]
    sizes = list(short["sizes"].items())
    assert sizes == [*list(report["sizes"].items())[:kept], ("...", f"and {5000 - kept:,} more sizes")]
    counts = short["holes_by_diameter"]
    assert list(counts.items())[0] == ("5.0", 1000)   # the most common first
    assert len(counts) == kept + 1 and sum(counts.values()) == 5000 and "other diameters" in counts


def test_the_longest_names_the_app_allows_fit_too():
    report = big_report(5000, 5000, 5000, 5000).model_dump()
    name = "\U0001f916" * 99
    for entries in (report["parts"], report["holes"]):
        for entry in entries:
            entry["part" if "part" in entry else "name"] = name
    report["poses"] = [name] * 5000
    assert len(_for_ai(report)) <= MAX_REPORT


async def test_run_error_is_returned_as_text_with_line(rig):
    ctx, token = rig.open()

    async def fails(call):
        return ToolResult(call_id=call.call_id, ok=False,
                          error=ToolError(kind="build", message="NameError: x", line=6))

    rig.laptop.handle = fails
    async with rig.session(token) as session:
        result = await session.call_tool("run_design", {})
        assert text_of(result) == "Error on line 6 (build): NameError: x"
        assert ctx.verified_source is None and ctx.draft == OLD


async def test_run_error_without_a_line(rig):
    _, token = rig.open()

    async def fails(call):
        return ToolResult(call_id=call.call_id, ok=False, error=ToolError(kind="empty", message="The design has no parts."))

    rig.laptop.handle = fails
    async with rig.session(token) as session:
        assert text_of(await session.call_tool("run_design", {})) == "Error (empty): The design has no parts."


async def test_error_keeps_an_older_verified_source(rig):
    ctx, token = rig.open()
    async with rig.session(token) as session:
        await session.call_tool("run_design", {})
        older_report = ctx.report

        async def fails(call):
            return ToolResult(call_id=call.call_id, ok=False, error=ToolError(kind="syntax", message="bad", line=1))

        rig.laptop.handle = fails
        await session.call_tool("run_design", {})
        assert ctx.verified_source == OLD and ctx.report == older_report and ctx.draft == OLD


async def test_run_verifies_the_source_it_sent_even_if_the_draft_changed(rig):
    ctx, token = rig.open()
    started, release = asyncio.Event(), asyncio.Event()

    async def slow(call):
        started.set()
        await release.wait()
        return await FakeLaptop.default(call)

    rig.laptop.handle = slow
    async with rig.session(token) as session:
        running = asyncio.ensure_future(session.call_tool("run_design", {}))
        await started.wait()
        ctx.draft = "# the student typed this\n"
        release.set()
        report = json.loads(text_of(await running))
        assert ctx.verified_source == OLD != ctx.draft
        assert ctx.report == report and report["sizes"]["chars"] == len(OLD)


async def test_pictures_come_back_as_png(rig):
    _, token = rig.open()
    rig.laptop.handle = _in_odd_order
    async with rig.session(token) as session:
        result = await session.call_tool("take_pictures", {})
        kinds = [type(c) for c in result.content]
        assert kinds == [TextContent, ImageContent] * 4
        assert [c.text for c in result.content[::2]] == ["iso view", "front view", "top view", "right view"]
        for image in result.content[1::2]:
            assert image.mime_type == "image/png" and base64.b64decode(image.data) == PNG
        assert rig.laptop.calls[0].tool == "take_pictures"


async def _in_odd_order(call):
    pictures = [Picture(view=v, png_base64=PNG64) for v in ("right", "iso", "top", "front")]
    return ToolResult(call_id=call.call_id, ok=True, pictures=pictures)


async def test_a_picture_that_is_not_png_is_left_out(rig):
    _, token = rig.open()

    async def one_bad(call):
        bad = base64.b64encode(b"GIF89a....").decode()
        return ToolResult(call_id=call.call_id, ok=True, pictures=[
            Picture(view="iso", png_base64=PNG64), Picture(view="front", png_base64=bad),
            Picture(view="top", png_base64="%%% not base64")])

    rig.laptop.handle = one_bad
    async with rig.session(token) as session:
        result = await session.call_tool("take_pictures", {})
        texts = [c.text for c in result.content if isinstance(c, TextContent)]
        assert texts[0] == "iso view"
        assert sum(isinstance(c, ImageContent) for c in result.content) == 1
        assert any("front" in t and "top" in t and "left out" in t for t in texts[1:])


async def test_pictures_error_is_returned_as_text(rig):
    _, token = rig.open()

    async def fails(call):
        return ToolResult(call_id=call.call_id, ok=False, error=ToolError(kind="build", message="boom", line=3))

    rig.laptop.handle = fails
    async with rig.session(token) as session:
        assert text_of(await session.call_tool("take_pictures", {})) == "Error on line 3 (build): boom"


async def test_laptop_gone_sets_the_event_and_tells_the_ai_to_stop(rig):
    ctx, token = rig.open()
    await rig.hub.disconnect(rig.hub._laptops[LAPTOP].connection)   # laptop_wait_s is 0
    async with rig.session(token) as session:
        for tool in ("run_design", "take_pictures"):
            ctx.laptop_gone.clear()
            result = await session.call_tool(tool, {})
            assert "stop" in text_of(result).lower()
            assert ctx.laptop_gone.is_set()
        assert ctx.verified_source is None


async def test_close_cancels_running_calls_and_is_safe_twice(rig):
    ctx, token = rig.open()
    started = asyncio.Event()

    async def never(call):
        started.set()
        await asyncio.Event().wait()

    rig.laptop.handle = never
    async with rig.session(token) as session:
        await session.list_tools()   # the client asks for this again after a call, and a closed token cannot
        running = asyncio.ensure_future(session.call_tool("run_design", {}))
        await started.wait()
        rig.tools.close(token)
        result = await asyncio.wait_for(running, 5)
        assert "stopped" in text_of(result).lower()
        assert ctx.verified_source is None
    assert rig.hub._laptops[LAPTOP].calls == {}
    rig.tools.close(token)
    rig.tools.close("never issued")


def test_the_guide_example_is_the_engines_plate():
    guide = resources.files("ftccad_server").joinpath("design_guide.md").read_text(encoding="utf-8")
    engine = Path(__file__).parents[2] / "engine" / "tests" / "designs.py"
    namespace: dict = {}
    exec(compile(engine.read_text(encoding="utf-8"), str(engine), "exec"), namespace)
    assert namespace["PLATE"] in guide
    assert len(guide.splitlines()) <= 70
    assert guide.count("```") == 2


async def _send_in_two_parts(rig, token, tool, arguments, between):
    """Post a tool call whose body arrives in two parts; `between` runs after the headers
    (and so after the token check) and before the rest of the body."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": tool, "arguments": arguments}}).encode()
    port = int(rig.url.split(":")[2].split("/")[0])
    checked = asyncio.Event()
    find = rig.tools._find

    def noting(token_):
        found = find(token_)
        checked.set()
        return found

    rig.tools._find = noting
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    head = (f"POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nAuthorization: Bearer {token}\r\n"
            f"Connection: close\r\nContent-Type: application/json\r\nAccept: application/json, text/event-stream\r\n"
            f"Content-Length: {len(body)}\r\n\r\n").encode()
    writer.write(head + body[:5])
    await writer.drain()
    await checked.wait()        # the server has accepted the token and is waiting for the body
    between()
    writer.write(body[5:])
    await writer.drain()
    response = await reader.read()
    writer.close()
    return response.decode()


async def test_a_write_that_lands_after_close_changes_nothing(rig):
    ctx, token = rig.open()
    ctx.verified_source = "verified"
    response = await _send_in_two_parts(rig, token, "write_design", {"source": "# too late\n"},
                                        lambda: rig.tools.close(token))
    assert "stopped" in response.lower()
    assert ctx.draft == OLD and ctx.verified_source == "verified"


async def test_a_read_that_lands_after_close_tells_the_ai_to_stop(rig):
    ctx, token = rig.open()
    response = await _send_in_two_parts(rig, token, "read_design", {}, lambda: rig.tools.close(token))
    assert "stopped" in response.lower() and OLD.strip() not in response


async def test_a_run_that_finishes_after_close_changes_nothing(rig, monkeypatch):
    ctx, token = rig.open()
    original = ToolServer._ask

    async def closed_meanwhile(self, job, tool, source):
        result = await original(self, job, tool, source)
        self.close(token)
        return result

    monkeypatch.setattr(ToolServer, "_ask", closed_meanwhile)
    async with rig.session(token) as session:
        await session.list_tools()
        result = await session.call_tool("run_design", {})
    assert "stopped" in text_of(result).lower()
    assert ctx.verified_source is None and ctx.report is None


async def test_every_tool_runs_on_the_event_loops_thread(rig):
    threads = []

    class Spy(JobContext):
        @property
        def draft(self):
            threads.append(threading.get_ident())
            return self._draft

        @draft.setter
        def draft(self, value):
            threads.append(threading.get_ident())
            self._draft = value

    ctx = Spy(job_id=str(uuid.uuid4()), project_id=str(uuid.uuid4()), laptop_id=LAPTOP,
              base_source=OLD, draft=OLD, verified_source=None, report=None, on_wait=make_context().on_wait)
    threads.clear()
    token = rig.tools.open(ctx)
    async with rig.session(token) as session:
        await session.call_tool("read_design", {})
        await session.call_tool("write_design", {"source": "# x\n"})
        await session.call_tool("run_design", {})
    assert len(threads) >= 3 and set(threads) == {threading.get_ident()}


async def test_half_an_emoji_is_cleaned_before_it_is_saved_and_run(rig):
    # The JSON parser already refuses half an emoji over HTTP, so the tool is called directly.
    ctx = make_context()
    job = _Job(ctx)
    reset = _job.set(job)
    try:
        server = rig.tools._build()
        await server.call_tool("write_design", {"source": "# \ud83d half\n"})
    finally:
        _job.reset(reset)
    assert ctx.draft == "# \ufffd half\n"
    token = rig.tools.open(ctx)
    async with rig.session(token) as session:
        await session.call_tool("run_design", {})
    assert ctx.verified_source == ctx.draft == rig.laptop.calls[-1].source
    ctx.draft.encode("utf-8")


async def test_text_tools_send_the_source_once(rig):
    _, token = rig.open(make_context("# some design text\n"))
    async with rig.session(token) as session:
        for name in ("read_design", "write_design", "run_design"):
            tool = next(t for t in (await session.list_tools()).tools if t.name == name)
            assert tool.output_schema is None
        result = await session.call_tool("read_design", {})
        assert result.structured_content is None


def test_building_a_tool_server_leaves_the_root_logger_alone():
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    root.handlers[:] = []
    root.setLevel(logging.WARNING)
    try:
        ToolServer(Hub()).asgi_app()
        assert root.handlers == [] and root.level == logging.WARNING
    finally:
        root.handlers[:] = handlers
        root.setLevel(level)


async def test_a_foreign_host_or_origin_is_refused_even_with_a_valid_token(rig):
    _, token = rig.open()
    good = {"Authorization": f"Bearer {token}"}
    assert (await rig.post(good)).status_code == 200
    assert (await rig.post({**good, "Host": "evil.example"})).status_code in (400, 403, 421)
    assert (await rig.post({**good, "Origin": "http://evil.example"})).status_code in (400, 403)


async def test_an_unexpected_error_gives_the_ai_short_text_without_the_message(rig, monkeypatch):
    _, token = rig.open()

    async def broken(*args, **kwargs):
        raise RuntimeError("secret detail C:\\path\\to\\thing")

    monkeypatch.setattr(rig.hub, "call_tool", broken)
    async with rig.session(token) as session:
        result = await session.call_tool("run_design", {})
        text = "".join(c.text for c in result.content if isinstance(c, TextContent))
        assert "secret detail" not in text and "RuntimeError" not in text and "Traceback" not in text
        assert 0 < len(text) < 200


# ---- one job's laptop calls, one at a time (Task 11) ----

class Held:
    """A laptop that answers a call only when the test lets it; notes how many were open at once."""

    def __init__(self, laptop: FakeLaptop):
        self.laptop = laptop
        self.open = 0
        self.most_at_once = 0
        self.arrived = asyncio.Event()
        self.go: dict[str, asyncio.Event] = {}
        laptop.handle = self

    async def __call__(self, call):
        self.open += 1
        self.most_at_once = max(self.most_at_once, self.open)
        self.go.setdefault(call.call_id, asyncio.Event())
        self.arrived.set()
        self.arrived = asyncio.Event()
        try:
            await self.go[call.call_id].wait()
        finally:
            self.open -= 1
        return await FakeLaptop.default(call)

    async def until(self, count):
        while len(self.laptop.calls) < count:
            await asyncio.wait_for(self.arrived.wait(), 5)

    def answer(self, index):
        self.go.setdefault(self.laptop.calls[index].call_id, asyncio.Event()).set()

    def answer_all(self):
        for index in range(len(self.laptop.calls)):
            self.answer(index)


@asynccontextmanager
async def held_laptop(rig):
    held = Held(rig.laptop)
    try:
        yield held
    finally:
        held.answer_all()   # a failed test leaves no call open


async def test_tool_calls_of_one_job_reach_the_laptop_one_at_a_time_in_order(rig):
    _, token = rig.open()
    async with held_laptop(rig) as held, rig.session(token) as main, rig.session(token) as helper:
        first = asyncio.ensure_future(main.call_tool("run_design", {}))
        await held.until(1)
        second = asyncio.ensure_future(helper.call_tool("take_pictures", {}))
        await asyncio.sleep(0.2)
        third = asyncio.ensure_future(helper.call_tool("run_design", {}))
        await asyncio.sleep(0.3)   # both are in, and wait their turn
        assert [c.tool for c in rig.laptop.calls] == ["run_design"]
        held.answer(0)
        await held.until(2)
        await asyncio.sleep(0.2)
        assert [c.tool for c in rig.laptop.calls] == ["run_design", "take_pictures"] and not third.done()
        held.answer(1)
        await held.until(3)
        held.answer(2)
        results = await asyncio.wait_for(asyncio.gather(first, second, third), 5)
        assert [c.tool for c in rig.laptop.calls] == ["run_design", "take_pictures", "run_design"]
        assert not any(result.is_error for result in results)
    assert held.most_at_once == 1


async def test_two_jobs_still_call_the_laptop_side_by_side(rig):
    (one, token_one), (two, token_two) = rig.open(), rig.open()
    async with held_laptop(rig) as held, rig.session(token_one) as a, rig.session(token_two) as b:
        calls = [asyncio.ensure_future(a.call_tool("run_design", {})),
                 asyncio.ensure_future(b.call_tool("run_design", {}))]
        await held.until(2)   # neither is answered yet
        assert {c.job_id for c in rig.laptop.calls} == {one.job_id, two.job_id}
        held.answer_all()
        await asyncio.wait_for(asyncio.gather(*calls), 5)
    assert held.most_at_once == 2


async def test_close_also_ends_the_calls_that_wait_their_turn(rig):
    ctx, token = rig.open()
    async with held_laptop(rig) as held, rig.session(token) as main, rig.session(token) as helper:
        await main.list_tools()     # the client asks for this again after a call, and a closed token cannot
        await helper.list_tools()
        first = asyncio.ensure_future(main.call_tool("run_design", {}))
        await held.until(1)
        second = asyncio.ensure_future(helper.call_tool("take_pictures", {}))
        await asyncio.sleep(0.3)
        rig.tools.close(token)
        for result in await asyncio.wait_for(asyncio.gather(first, second), 5):
            assert "stopped" in text_of(result).lower()
        assert len(rig.laptop.calls) == 1 and rig.hub._laptops[LAPTOP].calls == {}
    assert ctx.verified_source is None


async def test_after_the_laptop_is_given_up_on_a_waiting_call_does_not_wait_again(rig):
    ctx, token = rig.open()
    rig.hub._laptop_wait_s = 30   # a call that waited for the laptop again would hold up the test
    async with held_laptop(rig) as held, rig.session(token) as main, rig.session(token) as helper:
        await main.list_tools()
        await helper.list_tools()
        first = asyncio.ensure_future(main.call_tool("run_design", {}))
        await held.until(1)
        second = asyncio.ensure_future(helper.call_tool("take_pictures", {}))
        await asyncio.sleep(0.3)
        ctx.laptop_gone.set()        # as when the first call gives up on the laptop
        held.answer(0)
        await asyncio.wait_for(first, 5)
        result = await asyncio.wait_for(second, 5)
        assert "not reachable" in text_of(result)
        assert len(rig.laptop.calls) == 1


async def test_when_the_laptop_times_out_a_call_waiting_its_turn_does_not_ask_the_hub_again(rig):
    """A real timeout: the laptop goes away while the first call runs, and the second waits its turn. The flag
    is set before the turn is handed on, so the second returns at once."""
    ctx, token = rig.open()
    rig.hub._laptop_wait_s = 0.5
    asked = []
    real = rig.hub.call_tool

    async def counted(laptop_id, job_id, project_id, tool, source, on_wait):
        asked.append(tool)
        return await real(laptop_id, job_id, project_id, tool, source, on_wait)

    rig.hub.call_tool = counted
    async with held_laptop(rig) as held, rig.session(token) as main, rig.session(token) as helper:
        await main.list_tools()
        await helper.list_tools()
        first = asyncio.ensure_future(main.call_tool("run_design", {}))
        await held.until(1)
        second = asyncio.ensure_future(helper.call_tool("take_pictures", {}))
        await asyncio.sleep(0.3)   # it waits its turn
        await rig.hub.disconnect(rig.hub._laptops[LAPTOP].connection)
        results = await asyncio.wait_for(asyncio.gather(first, second), 5)
        assert all("not reachable" in text_of(result) for result in results)
        assert asked == ["run_design"]
        assert ctx.laptop_gone.is_set()


def test_the_guide_allows_at_most_max_helpers():
    from ftccad_server.adapters import CLAUDE_HELPER_KIND, MAX_HELPERS
    guide = resources.files("ftccad_server").joinpath("design_guide.md").read_text(encoding="utf-8")
    words = " ".join(guide.split())
    assert f"at most {MAX_HELPERS} helpers" in words
    first = " ".join(guide.split("\n\n")[1].split())   # the lines after the title
    assert all(f"`{tool}`" in first for tool in ("read_design", "write_design", "run_design", "take_pictures"))
    assert "helper tool" in first
    assert "only the CAD tools" in words and "one helper change the design at a time" in words
    assert f"`{CLAUDE_HELPER_KIND}`" in words


def test_the_guide_counts_the_tools_it_names():
    """Four CAD tools, and the helper tool only for a run that has it: every job's first message carries this."""
    guide = resources.files("ftccad_server").joinpath("design_guide.md").read_text(encoding="utf-8")
    words = " ".join(guide.split())
    assert ("You can only use four CAD tools: `read_design`, `write_design`, `run_design` and `take_pictures`, "
            "and the helper tool if you have it") in words
    assert "four tools" not in words
