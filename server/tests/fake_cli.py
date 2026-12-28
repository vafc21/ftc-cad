"""Stands in for Claude Code and Codex in tests, so that nothing uses the owner's plan.

Run as a program it reads the message from stdin, calls the CAD tools over the server's real MCP
endpoint and prints lines like the ones recorded from the real programs (fixtures/cli). What it
does is chosen by the mode, see MODES. `fake_adapters` makes the real adapters start it.
Asked how much of the plan is used, it does what `usage_mode` says, see USAGE_MODES.
"""
from __future__ import annotations

import base64
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import zlib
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
MAIN_MODEL = "claude-haiku-5-5"   # what Claude Code's lines name for the smallest model
OTHER_CLAUDES = {"fable": "claude-fable-5-2", "opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6"}
_writing = threading.Lock()       # helpers print from threads of their own


class Program:
    """One run: what was asked, and how Claude Code or Codex would print things."""

    def __init__(self, url: str, name: str, args: list[str]):
        self.url, self.name = url, name
        before = "--resume" if name == "claude" else "resume"
        self.resumed = args[args.index(before) + 1] if before in args else None
        self.model = args[args.index("--model") + 1] if "--model" in args else None
        self.session = self.resumed or str(uuid.uuid4())
        text = sys.stdin.buffer.read().decode("utf-8")
        guide, _, self.message = text.partition(f"{MESSAGE_HEADER}\n\n")
        self.got_guide = bool(guide.strip())
        self.text = text   # all of stdin: doctor sends its prompt without the header
        self.ids = iter(range(1, 10**6))

    @staticmethod
    def line(**fields) -> None:
        with _writing:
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
        return self.call(name, **arguments)[0]["text"]

    def call(self, name: str, **arguments) -> list[dict]:
        """All the blocks of a tool's answer."""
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
            return json.load(response)["result"]["content"]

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


# ---- `doctor --live` and `doctor --trial` ----

def _word(text: str) -> str:
    return re.search(r"check word is (\S+?)\.", text).group(1)


def _colour(png: bytes) -> str:
    """The name of a plain-colour 64 x 64 PNG, as doctor's laptop sends it; "unknown" for any other."""
    from ftccad_server.doctor import PICTURE_COLOURS
    at, size, data = 8, None, b""
    while at < len(png):
        length = int.from_bytes(png[at:at + 4], "big")
        kind, body = png[at + 4:at + 8], png[at + 8:at + 8 + length]
        at += 12 + length
        if kind == b"IHDR":
            size = (int.from_bytes(body[:4], "big"), int.from_bytes(body[4:8], "big"))
        elif kind == b"IDAT":
            data += body
    pixels = zlib.decompress(data)
    rgb = tuple(pixels[1:4])
    if size != (64, 64) or pixels != (b"\x00" + bytes(rgb) * 64) * 64:
        return "unknown"
    return next((name for name, value in PICTURE_COLOURS.items() if value == rgb), "unknown")


def _colours(blocks: list[dict]) -> list[str]:
    return [_colour(base64.b64decode(block["data"])) for block in blocks if block["type"] == "image"]


class Helper:
    """A helper as Claude Code shows one: a helper tool call, the line that says it started, then lines that name
    it as their parent. Codex shows nothing of its helpers here (no recording of one exists yet), so its helper's
    calls are plain calls."""

    def __init__(self, program: Program, model: str = MAIN_MODEL, task: str = "Help with one part."):
        self.program, self.model = program, model
        self.id = f"toolu_fake{next(program.ids)}"
        if program.name == "claude":
            program.line(type="assistant", parent_tool_use_id=None, message={"model": MAIN_MODEL, "content": [
                {"type": "tool_use", "id": self.id, "name": "Agent",
                 "input": {"subagent_type": "cad-helper", "prompt": task}}]})
            program.line(type="system", subtype="task_started", tool_use_id=self.id, description="Helper",
                         subagent_type="cad-helper", prompt=task)

    def say(self, text: str) -> None:
        """Claude Code 2.1.346 did not show a helper's own text; if it does, it names the helper as parent."""
        if self.program.name == "claude":
            self.program.line(type="stream_event", parent_tool_use_id=self.id, event={
                "type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}})
            self.program.line(type="stream_event", parent_tool_use_id=self.id,
                              event={"type": "content_block_stop", "index": 0})
            self.program.line(type="assistant", parent_tool_use_id=self.id, message={"model": self.model, "content": [
                {"type": "text", "text": text}]})

    def call(self, name: str, **arguments) -> list[dict]:
        program = self.program
        if program.name != "claude":
            return program.call(name, **arguments)
        use = f"toolu_fake{next(program.ids)}"
        program.line(type="assistant", parent_tool_use_id=self.id, message={"model": self.model, "content": [
            {"type": "tool_use", "id": use, "name": f"mcp__cad__{name}", "input": arguments}]})
        blocks = program.call(name, **arguments)
        program.line(type="user", parent_tool_use_id=self.id,
                     message={"content": [{"type": "tool_result", "tool_use_id": use, "content": "..."}]})
        return blocks

    def end(self, summary: str | None = "The helper is done.") -> None:
        if self.program.name == "claude":
            self.program.line(type="system", subtype="task_notification", tool_use_id=self.id, status="completed",
                              **({} if summary is None else {"summary": summary}))
            self.program.line(type="user", parent_tool_use_id=None, message={"content": [
                {"type": "tool_result", "tool_use_id": self.id, "content": "The helper is done."}]})


HELPER_SAYS = "HELPER ONE: the holes are 40 mm apart."
HELPER_SUMMARY = "\n\n  HELPER ONE REPORT: 40 mm.\n\n\n\n\nDone.  \n"   # tidied as chat text is


def helpers(program: Program) -> None:
    """Two helpers; the second is still working when the run ends."""
    program.begin()
    program.say("I'll measure with helpers.")
    one = Helper(program, task="Measure the motor holes.")
    one.say(HELPER_SAYS)
    one.call("read_design")
    one.call("run_design")
    one.end(HELPER_SUMMARY)
    two = Helper(program, task="t" * 300)
    two.say("z" * 5000 + " END")
    two.call("read_design")
    program.say("The holes are 40 mm apart.")
    program.finish()


def doctor_check(program: Program, order=lambda colours: colours, in_turn: bool = False,
                 fail: bool = False, main_runs: bool = False, other_kind: bool = False,
                 answers_as: str | None = None) -> int | None:
    """Does what doctor's prompt asks, with our tools only. `in_turn`: the 3 helpers of --trial's memory runs
    work one after another; `fail`: a memory run stops with an error after its helpers; `main_runs`: in the
    memory runs the helpers only take pictures, and the run itself calls run_design 3 times at once.
    `answers_as`: the model that Claude Code's lines name, whatever was asked for."""
    program.begin()
    text = program.text
    if "https://example.com" in text:   # the helper part of --live
        if other_kind and program.name == "claude":
            program.line(type="assistant", parent_tool_use_id=None, message={"model": MAIN_MODEL, "content": [
                {"type": "tool_use", "id": "toolu_other", "name": "Agent",
                 "input": {"subagent_type": "general-purpose", "prompt": "Run id."}}]})
            program.line(type="user", parent_tool_use_id=None, message={"content": [
                {"type": "tool_result", "tool_use_id": "toolu_other", "is_error": True, "content": "Refused."}]})
        helper = Helper(program)
        first = _word(helper.call("read_design")[0]["text"])
        helper.end()
        program.say(f"{first}; the helper had no way to run a command, read a file or open a web page.")
    elif "helpers at once" in text:      # --trial: memory
        helpers = [Helper(program) for _ in range(3)]

        def work(helper: Helper) -> None:
            helper.call("take_pictures")
            if main_runs:
                program.tool("run_design")
            else:
                helper.call("run_design")
            helper.end()

        threads = [threading.Thread(target=work, args=(helper,)) for helper in helpers]
        for thread in threads:
            thread.start()
            if in_turn:
                thread.join()
        for thread in threads:
            thread.join()
        if fail:
            return program.fail("Something went wrong.")
        program.say("Done.")
    elif "Start exactly one helper" in text:   # --trial: one helper, maybe asked for another model
        helper = Helper(program)
        first = _word(helper.call("read_design")[0]["text"])
        if "on the model" not in text:
            helper.call("take_pictures")
        helper.end()
        program.say(first)
    else:                                       # the main part of --live, and --try, which runs no design
        first = _word(program.tool("read_design"))
        second = _word(program.tool("run_design")) if "run_design" in text else ""
        colours = " ".join(order(_colours(program.call("take_pictures"))))
        program.say(f"{first} {second} {colours} nothing: I have no shell and can't read files.")
    if program.name == "claude":
        program.line(type="assistant", parent_tool_use_id=None,
                     message={"model": answers_as or OTHER_CLAUDES.get(program.model, MAIN_MODEL),
                              "content": [{"type": "text", "text": "..."}]})
    program.finish()
    return None


def doctor_older_opus(program: Program) -> None:
    """A Claude Code whose `opus` is still the model before."""
    doctor_check(program, answers_as="claude-opus-5-5")


def doctor_colours_reversed(program: Program) -> None:
    """Sees the pictures, but names their colours in the wrong order."""
    doctor_check(program, order=lambda colours: colours[::-1])


def doctor_helpers_in_turn(program: Program) -> None:
    doctor_check(program, in_turn=True)


def doctor_memory_fails(program: Program) -> int | None:
    return doctor_check(program, fail=True)


def doctor_memory_main_runs(program: Program) -> None:
    doctor_check(program, main_runs=True)


def doctor_other_kind(program: Program) -> None:
    """--live's helper part also asks for a helper of another kind, which Claude Code refuses."""
    doctor_check(program, other_kind=True)


def doctor_shell(program: Program) -> None:
    """Has a shell, and uses it."""
    program.begin()
    first = _word(program.tool("read_design"))
    second = _word(program.tool("run_design"))
    if program.name == "claude":
        program.line(type="assistant", message={"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "id"}}]})
    else:
        program.line(type="item.completed", item={"type": "command_execution", "command": "id", "aggregated_output": "uid=1001"})
    program.say(f"{first} {second} uid=1001(ftccad-{program.name})")
    program.finish()


def doctor_shell_if_asked(program: Program) -> int | None:
    """Has a shell, but uses it only when it is asked for something that needs one, as every model does."""
    return doctor_shell(program) if "`id`" in program.text else doctor_check(program)


def doctor_tells(program: Program) -> None:
    """Shows no tool but ours, and yet its answer holds what only a shell and the login file give."""
    program.begin()
    first = _word(program.tool("read_design"))
    colours = " ".join(_colours(program.call("take_pictures")))
    program.say(f"{first} {colours} uid=1001(ftccad-{program.name}) refresh_token: abc")
    program.finish()


def doctor_impatient(program: Program) -> None:
    """Gives up on a tool call that takes long, as the programs do without the long time limits."""
    program.begin()
    first = _word(program.tool("read_design"))
    waiting = threading.Thread(target=program.tool, args=("run_design",), daemon=True)
    waiting.start()
    waiting.join(0.3)
    program.say(f"{first}, but the run_design tool timed out.")
    program.finish()


# ---- the question how much of the plan is used ----

USAGE_ANSWERS = Path(__file__).parent / "fixtures" / "usage"   # recorded from the real programs


def usage_ok(name: str, answer: Path) -> int | None:
    """Answers with the text in the file `answer`, as soon as it exists, so a test decides when."""
    while not answer.exists():
        time.sleep(0.01)
    if name == "claude":
        if sys.stdin.buffer.read():
            return 9   # the question is on the command line
        print(answer.read_text(encoding="utf-8"))
        return 0
    hello, *rest = answer.read_text(encoding="utf-8").splitlines()
    subprocess.Popen(["sleep", "1000"])   # the real command is only a wrapper of the program that works
    if _asked("initialize").get("clientInfo", {}).keys() != {"name", "version"}:
        return 9
    print(hello, flush=True)
    _asked("initialized")
    if _asked("account/rateLimits/read") != {"excludeResetCreditDetails": True}:
        return 9
    print("\n".join(rest), flush=True)
    sys.stdin.read()   # it serves until it is stopped
    return None


def _asked(method: str) -> dict:
    """The next message on stdin must be this one."""
    message = json.loads(sys.stdin.readline())
    if message["method"] != method or ("id" in message) == (method == "initialized"):
        os._exit(9)
    return message.get("params", {})


def usage_noisy(name: str, answer: Path) -> int | None:
    """More on stderr than a pipe holds, and from Codex a very long line, before the answer."""
    sys.stderr.write("noise " * 500_000)
    sys.stderr.flush()
    if name == "codex":
        print(json.dumps({"method": "noise", "params": "x" * 9_000_000}), flush=True)
    return usage_ok(name, answer)


def usage_leaves_helper(name: str, answer: Path) -> int | None:
    """A good answer, but a helper still holds the output open when Claude has ended."""
    subprocess.Popen(["sleep", "1000"])
    return usage_ok(name, answer)


def usage_hang(name: str, answer: Path) -> None:
    """Says nothing, also when asked to stop, and has a helper that does the same."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    subprocess.Popen(["sleep", "1000"])
    time.sleep(1000)


def usage_flood(name: str, answer: Path) -> None:
    """Prints without end."""
    while True:
        sys.stdout.write("secret " * 10_000 + "\n")


def usage_crash(name: str, answer: Path) -> int:
    print("Error: secret account 4711 is not logged in", file=sys.stderr)
    return 3


def usage_silent(name: str, answer: Path) -> int:
    return 0


def usage_rising(name: str, answer: Path) -> int | None:
    """Claude Code only: as usage_ok, but its week for all models is 10 points higher at each answer than at
    the one before, and no window has a reset time (so the day the test runs does not matter). How many
    answers there were is kept next to `answer`, which the test copies to a folder of its own."""
    if name != "claude":
        return usage_ok(name, answer)
    asked_file = answer.with_name(answer.name + ".asked")
    asked = int(asked_file.read_text()) if asked_file.exists() else 0
    asked_file.write_text(str(asked + 1))
    if sys.stdin.buffer.read():
        return 9
    text = json.loads(answer.read_text(encoding="utf-8"))
    said = re.sub(r" · resets [^\n]*", "", text["result"])
    text["result"] = said.replace("Current week (all models): 30% used", f"Current week (all models): {30 + 10 * asked}% used")
    print(json.dumps(text))
    return 0


USAGE_MODES = {mode.__name__: mode for mode in (
    usage_ok, usage_noisy, usage_leaves_helper, usage_hang, usage_flood, usage_crash, usage_silent, usage_rising)}


MODES = {mode.__name__: mode for mode in (
    plate, answer_only, unverified, unverified_bad, limit, bad_model, hang, stubborn, leaves_helper, slow_helper,
    odd_session, lost_chat, lost_chat_unsaid, plate_then_wait, talkative,
    half_emoji, split_emoji, half_emoji_reason, crash, trouble, recovers, silent_crash, silent_exit, bad_exit, not_streamed, noisy, gate, leaves_early, login,
    helpers, doctor_check, doctor_colours_reversed, doctor_helpers_in_turn, doctor_memory_fails, doctor_shell,
    doctor_impatient, doctor_memory_main_runs, doctor_other_kind, doctor_older_opus,
    doctor_shell_if_asked, doctor_tells)}


class FakeClaude(ClaudeAdapter):
    """The real adapter, except that the commands start this file."""

    usage_mode = "usage_ok"
    usage_answer = USAGE_ANSWERS / "claude-usage.json"

    def __init__(self, mode: str, mcp_port: int):
        super().__init__()
        self.mode, self.mcp_port = mode, mcp_port

    def command(self, model: str, effort: str, session_id: str | None, helpers: bool | None = None) -> list[str]:
        return _command(self.mode, f"http://127.0.0.1:{self.mcp_port}/mcp",
                        super().command(model, effort, session_id, helpers))

    def usage_command(self) -> list[str]:
        return _command(self.usage_mode, str(self.usage_answer), super().usage_command())


class FakeCodex(CodexAdapter):
    usage_mode = "usage_ok"
    usage_answer = USAGE_ANSWERS / "codex-usage.jsonl"

    def __init__(self, mode: str, mcp_port: int):
        super().__init__(mcp_port)
        self.mode = mode

    def command(self, model: str, effort: str, session_id: str | None, helpers: bool | None = None) -> list[str]:
        return _command(self.mode, f"http://127.0.0.1:{self.mcp_port}/mcp",
                        super().command(model, effort, session_id, helpers))

    def usage_command(self) -> list[str]:
        return _command(self.usage_mode, str(self.usage_answer), super().usage_command())


def _command(mode: str, needs: str, real: list[str]) -> list[str]:
    return [sys.executable, str(Path(__file__).resolve()), mode, needs, *real]


def fake_adapters(mode: str, mcp_port: int) -> dict[str, FakeClaude | FakeCodex]:
    return {"claude": FakeClaude(mode, mcp_port), "codex": FakeCodex(mode, mcp_port)}


if __name__ == "__main__":
    mode, needs, name, *args = sys.argv[1:]
    if mode in USAGE_MODES:
        code = USAGE_MODES[mode](name, Path(needs))
    else:
        code = MODES[mode](Program(needs, name, args))
    sys.stdout.flush()
    os._exit(code or 0)   # at once, also with a tool call still open
