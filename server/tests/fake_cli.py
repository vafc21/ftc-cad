"""Stands in for Claude Code and Codex in tests, so that nothing uses the owner's plan.

Run as a program it reads the message from stdin, calls the CAD tools over the server's real MCP
endpoint and prints lines like the ones recorded from the real programs (fixtures/cli). What it
does is chosen by the mode, see MODES. `fake_adapters` makes the real adapters start it.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

from ftccad_server.adapters import MESSAGE_HEADER, ClaudeAdapter, CodexAdapter

PLATE = '''from build123d import *
SIZES = {"width": 60.0, "depth": 40.0, "thickness": 6.0, "hole": 5.0, "spacing": 40.0}
CONNECTIONS = []
POSES = {"start": {}, "extended": {}}
def build(s):
    plate = Box(s["width"], s["depth"], s["thickness"])
    for x in (-s["spacing"] / 2, s["spacing"] / 2):
        plate -= Pos(x, 0, 0) * Cylinder(s["hole"] / 2, s["thickness"] * 2)
    return {"plate": plate}
'''
BAD_PLATE = PLATE.replace('Box(s["width"]', 'Box(s["wdith"]')
LIMIT_TEXT = "You've hit your session limit · resets 3:45pm"
MODEL_TEXT = "There's an issue with the selected model. It may not exist or you may not have access to it."


class Program:
    """One run: what was asked, and how Claude Code or Codex would print things."""

    def __init__(self, url: str, name: str, args: list[str]):
        self.url, self.name = url, name
        before = "--resume" if name == "claude" else "resume"
        self.resumed = args[args.index(before) + 1] if before in args else None
        self.session = self.resumed or str(uuid.uuid4())
        text = sys.stdin.buffer.read().decode("utf-8")
        guide, _, self.message = text.partition(f"{MESSAGE_HEADER}\n\n")
        self.got_guide = bool(guide.strip())

    @staticmethod
    def line(**fields) -> None:
        sys.stdout.write(json.dumps(fields) + "\n")
        sys.stdout.flush()

    def begin(self) -> None:
        if self.name == "claude":
            self.line(type="system", subtype="init", session_id=self.session)
        else:
            self.line(type="thread.started", thread_id=self.session)
            self.line(type="turn.started")

    def say(self, *pieces: str) -> None:
        if self.name == "codex":
            self.line(type="item.completed", item={"type": "agent_message", "text": "".join(pieces)})
            return
        for piece in pieces:
            self.line(type="stream_event", event={
                "type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": piece}})
        self.line(type="stream_event", event={"type": "content_block_stop", "index": 0})

    def finish(self, answer: str = "Done.") -> None:
        if self.name == "claude":
            self.line(type="result", subtype="success", is_error=False, result=answer)
        else:
            self.line(type="turn.completed", usage={})

    def fail(self, message: str) -> int:
        if self.name == "claude":
            self.line(type="result", subtype="success", is_error=True, result=message)
        else:
            self.line(type="turn.failed", error={"message": message})
        return 1

    def tool(self, name: str, **arguments) -> str:
        if self.name == "claude":   # a tool call is a block of its own
            self.line(type="stream_event", event={"type": "content_block_stop", "index": 1})
        request = urllib.request.Request(
            self.url, method="POST",
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": name, "arguments": arguments}}).encode(),
            headers={"Authorization": f"Bearer {os.environ['CAD_JOB_TOKEN']}",
                     "Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream"})
        with urllib.request.urlopen(request) as response:
            return json.load(response)["result"]["content"][0]["text"]

    def wait_for_file(self) -> None:
        """Goes on when the file named in the message exists, so a test decides when."""
        while not os.path.exists(self.message):
            time.sleep(0.01)


def plate(program: Program, *last_words: str) -> None:
    """Changes the design, runs it and finishes: the normal case."""
    program.begin()
    program.say("I'll make ", "the plate.")
    program.tool("read_design")
    program.tool("write_design", source=PLATE)
    program.tool("run_design")
    program.say(*last_words or ("The plate is 60 x 40 x 6 mm, ", "with two 5 mm holes 40 mm apart."))
    program.finish()


def answer_only(program: Program) -> None:
    """Answers without changing the design."""
    program.begin()
    program.tool("read_design")
    program.say(f"You wrote: {program.message}",
                f"\n\nGuide: {'yes' if program.got_guide else 'no'}. Earlier chat: {program.resumed or 'none'}.")
    program.finish()


def unverified(program: Program) -> None:
    """A good change that it never ran."""
    program.begin()
    program.tool("write_design", source=PLATE)
    program.say("I changed the design.")
    program.finish()


def unverified_bad(program: Program) -> None:
    """A change that does not work, and that it never ran."""
    program.begin()
    program.tool("write_design", source=BAD_PLATE)
    program.say("I changed the design.")
    program.finish()


def limit(program: Program) -> int:
    """The plan's limit is reached after a change."""
    program.begin()
    program.tool("write_design", source=PLATE)
    return program.fail(LIMIT_TEXT)


def bad_model(program: Program) -> int:
    program.begin()
    return program.fail(MODEL_TEXT)


def hang(program: Program) -> None:
    """Changes the design, starts a helper program, then works forever."""
    program.begin()
    program.tool("write_design", source=PLATE)
    helper = subprocess.Popen(["sleep", "1000"])
    program.say(f"Working. Programs: {os.getpid()} {helper.pid}")
    time.sleep(1000)


def stubborn(program: Program) -> None:
    """Like `hang`, and neither program listens when asked to stop."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)   # the helper inherits this
    hang(program)


def leaves_helper(program: Program) -> int:
    """Crashes while a helper program still holds its output open."""
    program.begin()
    subprocess.Popen(["sleep", "1000"])
    print("Killed: out of memory", file=sys.stderr)
    return 137


def slow_helper(program: Program) -> None:
    """Finishes well, but leaves a helper that does not listen when asked to stop."""
    plate(program)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)   # the helper inherits this
    quiet = subprocess.DEVNULL
    subprocess.Popen(["sleep", "1000"], stdin=quiet, stdout=quiet, stderr=quiet)


def odd_session(program: Program) -> None:
    """Names its chat in a way that no later run could ask for."""
    program.session = "chat number 7"
    answer_only(program)


def lost_chat(program: Program) -> int | None:
    """The saved chat is gone. Codex says so only on stderr."""
    if program.resumed is None:
        return answer_only(program)
    if program.name == "claude":
        program.line(type="result", subtype="error_during_execution", is_error=True,
                     errors=[f"No conversation found with session ID: {program.resumed}"])
    else:
        print("Reading prompt from stdin...", file=sys.stderr)
        print(f"Error: thread/resume: thread/resume failed: no rollout found for thread id {program.resumed}"
              " (code -32600)", file=sys.stderr)
    return 1


def lost_chat_unsaid(program: Program) -> int | None:
    """As `lost_chat`, but Claude's final line does not say what went wrong."""
    if program.resumed is None:
        return answer_only(program)
    program.line(type="result", subtype="error_during_execution", is_error=True, errors=[])
    print(f"No conversation found with session ID: {program.resumed}", file=sys.stderr)
    return 1


def crash(program: Program) -> int:
    print("starting up\n\x1b[31mError: the disk is full\x1b[0m\n", file=sys.stderr)
    return 3


def trouble(program: Program) -> int:
    """Codex tells of problems that are not final, then ends without a reason."""
    program.begin()
    program.line(type="error", message="Reconnecting... 1/5")
    program.line(type="error", message="Connection failed: no network")
    print("some other line", file=sys.stderr)
    return 1


def recovers(program: Program) -> None:
    """Trouble on the way, but a good end."""
    program.begin()
    program.line(type="error", message="Reconnecting... 1/5")
    program.say("It worked after all.")
    program.finish()


def silent_crash(program: Program) -> int:
    return 1


def silent_exit(program: Program) -> int:
    """Ends as if all was well, without ever saying that it finished."""
    program.begin()
    program.tool("write_design", source=PLATE)
    return 0


def bad_exit(program: Program) -> int:
    """Says that it finished, but its exit code says that it did not."""
    program.begin()
    program.tool("write_design", source=PLATE)
    program.finish()
    print("Error: the chat could not be saved", file=sys.stderr)
    return 1


def not_streamed(program: Program) -> None:
    """Claude sometimes gives its answer only in the final line."""
    program.begin()
    program.say("\n", "  ")
    program.finish("\nThe hole is 5 mm.\n\n\n\nAnything else?\n")


def noisy(program: Program) -> None:
    """More on stderr than a pipe holds, and a very long line on stdout, before its work."""
    sys.stderr.write("noise " * 500_000)
    sys.stderr.flush()
    program.line(type="user", message="x" * 9_000_000)
    plate(program)


def gate(program: Program) -> None:
    """Answers when the test says so, see `wait_for_file`."""
    program.begin()
    program.wait_for_file()
    program.say("Done waiting.")
    program.finish()


def plate_then_wait(program: Program) -> None:
    """Runs its change at once, but finishes only when the test says so."""
    program.begin()
    program.tool("write_design", source=PLATE)
    program.tool("run_design")
    program.say("The plate is ready.")
    program.wait_for_file()
    program.finish()


def talkative(program: Program) -> None:
    program.begin()
    program.say("start " + "word " * 30_000 + "end")
    program.finish()


def half_emoji(program: Program) -> None:
    """The output can hold one half of an emoji, which no file or database can."""
    plate(program, "Ready \ud83d now.")


def split_emoji(program: Program) -> None:
    plate(program, "Ready \ud83d", "\ude00 now.")


def half_emoji_reason(program: Program) -> int:
    program.begin()
    return program.fail("Limit \ud83d reached")


def leaves_early(program: Program) -> None:
    """Ends while its last tool call is still open."""
    program.begin()
    program.tool("write_design", source=PLATE)
    threading.Thread(target=program.tool, args=("run_design",), daemon=True).start()
    program.wait_for_file()
    program.finish()


def login(program: Program) -> int:
    program.begin()
    program.say("Half an ans")
    return program.fail("Not logged in · Please run /login\n\n   then try again")


MODES = {mode.__name__: mode for mode in (
    plate, answer_only, unverified, unverified_bad, limit, bad_model, hang, stubborn, leaves_helper, slow_helper,
    odd_session, lost_chat, lost_chat_unsaid, plate_then_wait, talkative,
    half_emoji, split_emoji, half_emoji_reason, crash, trouble, recovers, silent_crash, silent_exit, bad_exit, not_streamed, noisy, gate, leaves_early, login)}


class FakeClaude(ClaudeAdapter):
    """The real adapter, except that the command starts this file."""

    def __init__(self, mode: str, mcp_port: int):
        super().__init__()
        self.mode, self.mcp_port = mode, mcp_port

    def command(self, model: str, effort: str, session_id: str | None) -> list[str]:
        return _command(self.mode, self.mcp_port, super().command(model, effort, session_id))


class FakeCodex(CodexAdapter):
    def __init__(self, mode: str, mcp_port: int):
        super().__init__(mcp_port)
        self.mode = mode

    def command(self, model: str, effort: str, session_id: str | None) -> list[str]:
        return _command(self.mode, self.mcp_port, super().command(model, effort, session_id))


def _command(mode: str, mcp_port: int, real: list[str]) -> list[str]:
    return [sys.executable, str(Path(__file__).resolve()), mode, f"http://127.0.0.1:{mcp_port}/mcp", *real]


def fake_adapters(mode: str, mcp_port: int) -> dict[str, FakeClaude | FakeCodex]:
    return {"claude": FakeClaude(mode, mcp_port), "codex": FakeCodex(mode, mcp_port)}


if __name__ == "__main__":
    mode, url, name, *args = sys.argv[1:]
    code = MODES[mode](Program(url, name, args))
    sys.stdout.flush()
    os._exit(code or 0)   # at once, also with a tool call still open
