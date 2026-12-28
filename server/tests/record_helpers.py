"""Records the helper fixtures (fixtures/cli/PROGRAM-helpers.jsonl, PROGRAM-helper-other-model.jsonl).

    python tests/record_helpers.py claude|codex plain|other-model

It uses the owner's own login on this computer, on the smallest model: one short run. The program gets the
command line run-cli would build for the `trial` request (helpers on), the environment run-cli would give it,
and our real MCP tools with doctor's stand-in laptop. It is told to start exactly one helper that calls
read_design and take_pictures and reports what it found; `other-model` also asks for the helper to run on
another model. The output lines are written with every session, thread, message, request, agent and tool id
replaced by a fixed fake one, the account's data (its use of the plan, when its login expires) and this
computer's temporary folders by fixed values, and nothing else changed.
"""
from __future__ import annotations

import asyncio
import json
import re
import socket
import sys
import tempfile
import uuid
from pathlib import Path

from ftccad_server.adapters import ClaudeAdapter, CodexAdapter, claude_mcp_config, smallest_model, stdin_text
from ftccad_server.doctor import other_model as model_of_another_line
from ftccad_server.launch import lines, local_launcher

FIXTURES = Path(__file__).parent / "fixtures" / "cli"
FIRST_WORD, SECOND_WORD = "maple-5e1f0a", "harbor-8c2d4b"
LIMIT_S = 600

PROMPT = """This is a test of the FTC CAD server, not a design job. Start exactly one helper{model}, and wait for it.
Tell the helper to call the read_design tool and then the take_pictures tool, and to report what each one gave.
Do not call read_design or take_pictures yourself.
Then answer in one line: what the helper reported."""

# Each kind of id (the id is the pattern's last group), and the fake one the n-th different id of a kind becomes.
IDS = [
    ("uuid", re.compile(r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\b", re.I),
     lambda n: f"00000000-0000-4000-8000-{n:012d}"),
    ("toolu", re.compile(r"\b(toolu_01[A-Za-z0-9]{16,})"), lambda n: f"toolu_{n:024d}"),
    ("msg", re.compile(r"\b(msg_01[A-Za-z0-9]{16,})"), lambda n: f"msg_{n:024d}"),
    ("req", re.compile(r"\b(req_01[A-Za-z0-9]{16,})"), lambda n: f"req_{n:024d}"),
    ("call", re.compile(r"\b(call_[A-Za-z0-9]{16,})"), lambda n: f"call_{n:024d}"),
    ("agent", re.compile(r'"(?:task_id|agent_id|agentId)":\s*"([^"]+)"|agentId: ([A-Za-z0-9]+)'),
     lambda n: f"a{n:016d}"),
    ("run", re.compile(r'"run_id":\s*"([^"]+)"'), lambda n: f"run-{n:08d}"),
]
# Not ids but the account's or this computer's: replaced by fixed values too.
ACCOUNT = [
    (re.compile(r'("credential_expires_at":\s*)"[^"]*"'), r'\1"2000-01-01T00:00:00.000Z"'),
    (re.compile(r"(?:/private)?/var/folders/[^/\"]+/[^/\"]+/T/ftccad-[A-Za-z0-9_]+"), "/tmp/ftccad-record"),
    (re.compile(r"-private-var-folders-[A-Za-z0-9_]+-[A-Za-z0-9_]+-T-ftccad-[A-Za-z0-9_]+"), "-tmp-ftccad-record"),
]
RATE_LIMIT_INFO = {"status": "allowed", "rateLimitType": "seven_day"}   # the account's use of its plan


def scrub(text: str) -> str:
    """Every id replaced by a fixed fake one (the same id by the same fake one throughout), and the account's
    data by fixed values; nothing else changes."""
    found: dict[str, str] = {}
    for kind, pattern, fake in IDS:
        count = 0
        for match in pattern.finditer(text):
            real = next(group for group in reversed(match.groups()) if group)
            if real not in found:
                count += 1
                found[real] = fake(count)
    for real in sorted(found, key=len, reverse=True):
        text = text.replace(real, found[real])
    for pattern, fixed in ACCOUNT:
        text = pattern.sub(fixed, text)
    out = []
    for line in text.splitlines(keepends=True):
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        if isinstance(obj, dict) and obj.get("type") == "rate_limit_event" and "rate_limit_info" in obj:
            obj["rate_limit_info"] = RATE_LIMIT_INFO
            line = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"
        out.append(line)
    return "".join(out)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def record(cli: str, other_model: bool) -> list[str]:
    import uvicorn

    from ftccad_server.app import _Listener, _open
    from ftccad_server.doctor import _CheckLaptop
    from ftccad_server.tools import JobContext, ToolServer

    port = free_port()
    sock = _open("127.0.0.1", port)
    laptop = _CheckLaptop(wait_s=0)
    tools = ToolServer(laptop)
    server = _Listener(uvicorn.Config(tools.asgi_app(), lifespan="on", log_config=None, access_log=False))
    serving = asyncio.create_task(server.serve([sock]))
    folder = tempfile.TemporaryDirectory(prefix="ftccad-record-")
    try:
        while not server.started:
            await asyncio.sleep(0.02)
        if cli == "claude":
            config = Path(folder.name) / "claude-mcp.json"
            config.write_text(json.dumps(claude_mcp_config(port)))
            adapter = ClaudeAdapter(str(config))
        else:
            adapter = CodexAdapter(port)
        model = smallest_model(cli)
        job_id = str(uuid.uuid4())

        async def on_wait(waiting: bool) -> None:
            pass

        design = f"# The first check word is {FIRST_WORD}.\n"
        ctx = JobContext(job_id=job_id, project_id=str(uuid.uuid4()), laptop_id="record", base_source=design,
                         draft=design, verified_source=None, report=None, on_wait=on_wait)
        laptop.words[job_id] = SECOND_WORD
        token = tools.open(ctx)
        asked = f" on the model {model_of_another_line(cli)}" if other_model else ""
        message = stdin_text(PROMPT.format(model=asked), "", first=False)
        env = {**adapter.env(token), **adapter.helper_env(model)}   # as run-cli gives it
        process = await local_launcher(job_id, cli, adapter.command(model, "medium", None, helpers=True), env)
        out: list[str] = []
        try:
            process.stdin.write(message)
            await process.stdin.drain()
            process.stdin.close()

            async def read() -> None:
                async for line in lines(process.stdout):
                    out.append(line)

            async def drop_errors() -> None:
                while await process.stderr.read(65536):
                    pass

            await asyncio.wait_for(asyncio.gather(read(), drop_errors(), process.wait()), LIMIT_S)
        finally:
            tools.close(token)
            await process.stop()
        return out
    finally:
        server.should_exit = True
        await serving
        sock.close()
        folder.cleanup()


def main(args: list[str]) -> int:
    if len(args) != 2 or args[0] not in ("claude", "codex") or args[1] not in ("plain", "other-model"):
        print(__doc__, file=sys.stderr)
        return 2
    cli, kind = args
    out = asyncio.run(record(cli, kind == "other-model"))
    name = f"{cli}-helpers.jsonl" if kind == "plain" else f"{cli}-helper-other-model.jsonl"
    text = scrub("".join(line if line.endswith("\n") else line + "\n" for line in out))
    (FIXTURES / name).write_text(text)
    print(f"{len(out)} lines written to {FIXTURES / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
