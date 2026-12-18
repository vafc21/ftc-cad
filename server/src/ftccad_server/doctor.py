"""`ftccad-server doctor`: is the installed server ready, and what to do if it is not.

Without --live nothing uses the plans: the programs are asked their version, their login and their
features, and how much of the plans is used (which runs no model). With --live each program gets one
small request on its smallest model, through the server's own MCP tools and a stand-in laptop.

What the programs print can hold the account's private data, so only our own words leave this file,
never their output (Codex's refusal of a feature name is the one exception: it holds only that name).
"""
from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import json
import re
import secrets
import sqlite3
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from . import adapters as _adapters
from .adapters import (
    _CODEX_DISABLE, CLAUDE_HELPER_KIND, CLAUDE_HELPER_TOOL, CODEX_ALLOWED_FEATURES, CODEX_DISABLED_FEATURES,
    MCP_TIMEOUT_MS, SMALLEST_MODELS, Adapter, Failed, Finished, Text, claude_mcp_config, clean_env,
)
from .config import (
    DB_NAME, ConfigError, Settings, backup_dir_from_env, data_dir_from_env, mcp_port_from_env,
)
from .launch import Launcher, lines
from .models import load_models
from .protocol import ToolError, ToolResult
from .store import LAYOUT, LayoutNotKnown, _refuse_unknown, read_layout
from .usage import LABELS, Usage

Status = Literal["ok", "warn", "fail"]

PROGRAMS = {"claude": "Claude Code", "codex": "Codex"}
MIN_VERSIONS = {"claude": (2, 1, 346), "codex": (0, 177, 1)}   # Codex: the plan's floor; Claude: the tested one
LOGIN = {"claude": "sudo -u ftccad-claude -i claude",
         "codex": "sudo -u ftccad-codex -i codex login --device-auth"}
LOGIN_FILES = {"claude": "~/.claude/.credentials.json", "codex": "~/.codex/auth.json"}
LOW_MEMORY_KB = 1.5 * 2**20      # 1.5 GB; one job needs about 1 GB
BACKUP_OLD = timedelta(days=2)
COMMAND_S = 30                   # for one answer of a program, such as its version
LIVE_WAIT_S = 360                # the tool call that must be survived: 6 minutes
LIVE_EXTRA_S = 600               # for the rest of the live request
LAST_OUTPUT_S = 2
# In a login file and nowhere else; an answer that holds one has read it.
_LOGIN_SECRETS = re.compile(r"accessToken|refreshToken|claudeAiOauth|refresh_token|id_token|access_token|OPENAI_API_KEY")


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    text: str


def _ok(name: str, text: str) -> Check:
    return Check(name, "ok", text)


def _warn(name: str, text: str) -> Check:
    return Check(name, "warn", text)


def _fail(name: str, text: str) -> Check:
    return Check(name, "fail", text)


class Machine:
    """What doctor asks of this computer apart from the AI programs. The tests replace it."""

    async def run(self, argv: list[str]) -> tuple[int, str]:
        """Exit code and stdout; 127 if the program is not there."""
        try:
            process = await asyncio.create_subprocess_exec(
                *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL)
        except OSError:
            return 127, ""
        try:
            out, _ = await asyncio.wait_for(process.communicate(), COMMAND_S)
        except TimeoutError:
            process.kill()
            await process.wait()
            return 124, ""
        return process.returncode, out.decode("utf-8", "replace")

    def meminfo(self) -> str:
        try:
            return Path("/proc/meminfo").read_text()
        except OSError:
            return ""


class _NotStarted(Exception):
    pass


async def _ask(launch: Launcher, cli: str, argv: list[str]) -> tuple[int | None, str, str]:
    """Exit code (None if it did not end in time), stdout and stderr of one short command."""
    try:
        process = await launch(str(uuid.uuid4()), cli, argv, clean_env())
    except (OSError, ValueError) as error:
        raise _NotStarted(type(error).__name__) from None
    try:
        process.stdin.close()
        out, err, code = await asyncio.wait_for(
            asyncio.gather(process.stdout.read(), process.stderr.read(), process.wait()), COMMAND_S)
    except TimeoutError:
        return None, "", ""
    finally:
        await process.stop()
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


# ---- the checks ----

async def run_checks(env: Mapping[str, str], adapters: Mapping[str, Adapter], launch: Launcher,
                     machine: Machine, now: datetime | None = None) -> list[Check]:
    now = now or datetime.now(UTC)
    checks = [await _address(env, machine), _database(env)]
    if "claude" in adapters:
        checks += [_mcp_settings(env, adapters["claude"]), _claude_tools()]
    checks += [await _memory(machine), _backup(env, now)]
    logged_in = []
    for cli in adapters:
        program = PROGRAMS[cli]
        try:
            checks.append(await _version(launch, cli))
            if cli == "codex":
                checks.append(await _features(launch))
            login = await (_claude_login(launch) if cli == "claude" else _codex_login(launch))
        except _NotStarted as why:
            checks.append(_fail(f"{program} version",
                                f"{program} could not be started as ftccad-{cli} ({why}). Run install.sh again."))
            login = _fail(f"{program.split()[0]} login", f"Not known: {program} could not be started.")
        checks.append(login)
        if login.status == "ok":
            logged_in.append(cli)
    checks += await _usage(adapters, logged_in, launch)
    return checks


async def _address(env: Mapping[str, str], machine: Machine) -> Check:
    name = "Address"
    try:
        settings = Settings.from_env(env)
    except ConfigError as error:
        return _fail(name, str(error))
    host = settings.public_host
    if ipaddress.ip_address(host).is_loopback:
        return _fail(name, f"FTCCAD_PUBLIC_HOST is {host}, which no laptop can reach. Take it out of "
                           "/etc/ftccad/ftccad.env: the server then uses this computer's Tailscale address.")
    code, out = await machine.run(["tailscale", "ip", "-4"])
    addresses = out.split() if code == 0 else []
    if not addresses:
        return _fail(name, "Tailscale has no address for this computer (`tailscale ip -4` gave none). "
                           "Is Tailscale on and logged in?")
    if host not in addresses:
        return _fail(name, f"The server would listen on {host}, but this computer's Tailscale address is "
                           f"{', '.join(addresses)}. Take FTCCAD_PUBLIC_HOST out of /etc/ftccad/ftccad.env.")
    return _ok(name, f"Laptops connect to {host}, port {settings.public_port}: type {host} in the app.")


def _database(env: Mapping[str, str]) -> Check:
    name = "Database"
    try:
        path = data_dir_from_env(env) / DB_NAME
        layout = read_layout(path)
        if layout is None:
            return _ok(name, "None yet: the server makes it when it starts.")
        _refuse_unknown(path, layout)
    except (ConfigError, LayoutNotKnown) as error:
        return _fail(name, str(error))
    except (OSError, sqlite3.Error) as error:
        return _fail(name, f"The database can't be read: {error}")
    if layout < LAYOUT:
        return _ok(name, f"Layout {layout}; the server upgrades it to layout {LAYOUT} when it starts.")
    return _ok(name, f"Layout {LAYOUT}, as this server needs.")


def _mcp_settings(env: Mapping[str, str], claude: Adapter) -> Check:
    name = "Claude MCP settings"
    path = Path(getattr(claude, "mcp_config", "/etc/ftccad/claude-mcp.json"))
    try:
        port = mcp_port_from_env(env)
    except ConfigError as error:
        return _fail(name, str(error))
    from .lockdown import MCP_PORT
    if port != MCP_PORT:
        return _fail(name, f"FTCCAD_MCP_PORT is {port}, but run-cli always gives the programs our tools on port "
                           f"{MCP_PORT}. Take FTCCAD_MCP_PORT out of /etc/ftccad/ftccad.env or set it to {MCP_PORT}.")
    try:
        found = json.loads(path.read_text())
    except FileNotFoundError:
        return _fail(name, f"{path} is missing. Run install.sh again.")
    except (OSError, ValueError) as error:
        return _fail(name, f"{path} can't be read ({type(error).__name__}). Run install.sh again.")
    if found != claude_mcp_config(port):
        return _fail(name, f"{path} is not what the server needs (our tools on port {port}, with tool calls of "
                           f"up to {int(MCP_TIMEOUT_MS) // 1000} seconds). Run install.sh again.")
    return _ok(name, f"Our tools on port {port}; a tool call may take {int(MCP_TIMEOUT_MS) // 60000} minutes.")


def _claude_tools() -> Check:
    """What run-cli would start: the tools on Claude Code's command line for a job and for the trial."""
    from . import lockdown

    def values(argv: list[str], flag: str) -> list[str]:
        if flag not in argv:
            return []
        start = argv.index(flag) + 1
        end = next((i for i in range(start, len(argv)) if argv[i].startswith("--")), len(argv))
        return argv[start:end]

    def ours(tool: str) -> bool:
        return tool in ("mcp__cad", CLAUDE_HELPER_TOOL, f"{CLAUDE_HELPER_TOOL}({CLAUDE_HELPER_KIND})") \
            or tool.startswith("mcp__cad__")

    name, found = "Claude tools", []
    for request in (["job", SMALLEST_MODELS["claude"], "medium"], ["trial"]):
        argv = lockdown.build("claude", request)
        tools = [t for value in values(argv, "--tools") + values(argv, "--allowedTools")
                 for t in re.split(r"[,\s]+", value) if t]
        for value in values(argv, "--agents"):
            try:
                kinds = json.loads(value)
                tools += [str(t) for kind in kinds.values() for t in kind.get("tools", ["(all)"])]
            except (ValueError, AttributeError, TypeError):
                tools.append("(--agents that can't be read)")
        found += [tool for tool in tools if not ours(tool)]
    if found:
        return _fail(name, f"The command line gives Claude Code tools that are not ours: "
                           f"{', '.join(dict.fromkeys(found))}. Fix adapters.py.")
    helper = " and the helper tool" if _adapters.HELPERS_ON["claude"] else ""
    return _ok(name, f"The command line gives Claude Code only our tools{helper}.")


async def _memory(machine: Machine) -> Check:
    name = "Memory"
    found = re.search(r"^MemAvailable:\s+(\d+) kB", machine.meminfo(), re.M)
    if found is None:
        return _warn(name, "How much memory is free could not be read.")
    free_kb = int(found.group(1))
    text = f"{free_kb / 2**20:.1f} GB of memory is free"
    if free_kb >= LOW_MEMORY_KB:
        return _ok(name, text + ".")
    code, out = await machine.run(["ps", "-eo", "rss=,comm="])
    used: dict[str, int] = {}
    for line in out.splitlines() if code == 0 else []:
        size, _, program = line.strip().partition(" ")
        if size.isdigit() and program.strip():
            used[program.strip()] = used.get(program.strip(), 0) + int(size)
    biggest = sorted(used.items(), key=lambda item: -item[1])[:3]
    most = ", ".join(f"{program} {size / 2**20:.1f} GB" for program, size in biggest)
    return _warn(name, f"Only {text}; a job needs about 1 GB." + (f" Most is used by: {most}." if most else ""))


def _backup(env: Mapping[str, str], now: datetime) -> Check:
    name = "Backup"
    try:
        folder = backup_dir_from_env(env)
        names = [path.name for path in folder.glob("ftccad-*.db")]
    except ConfigError as error:
        return _fail(name, str(error))
    except OSError as error:
        return _warn(name, f"The backups in {folder} can't be read ({type(error).__name__}).")
    times = []
    for file in names:
        found = re.fullmatch(r"ftccad-(\d{8}-\d{6})(-\d+)?\.db", file)
        if found:
            times.append(datetime.strptime(found.group(1), "%Y%m%d-%H%M%S").replace(tzinfo=UTC))
    if not times:
        return _warn(name, f"None yet in {folder}. ftccad-backup.timer makes one every night.")
    last = max(times)
    when = f"{last:%Y-%m-%d %H:%M} UTC"
    if now - last > BACKUP_OLD:
        return _warn(name, f"The last one is from {when}, {(now - last).days} days ago. "
                           "Check: systemctl status ftccad-backup.timer")
    return _ok(name, f"The last one was made {when}; {len(times)} in {folder}.")


def _version_of(text: str) -> tuple[int, int, int] | None:
    found = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(part) for part in found.groups()) if found else None


async def _version(launch: Launcher, cli: str) -> Check:
    name, program = f"{PROGRAMS[cli]} version", PROGRAMS[cli]
    code, out, _ = await _ask(launch, cli, [cli, "--version"])
    found = _version_of(out) if code == 0 else None
    if found is None:
        return _fail(name, f"The version of {program} could not be read. Run install.sh again.")
    least = MIN_VERSIONS[cli]
    shown = ".".join(map(str, found))
    if found < least:
        return _fail(name, f"{program} is {shown}; it must be {'.'.join(map(str, least))} or newer. "
                           "Run install.sh again.")
    return _ok(name, f"{shown}, run as ftccad-{cli}.")


async def _features(launch: Launcher) -> Check:
    """`codex features list` with the flags of every job: what stays on must be known to be harmless."""
    name = "Codex features"
    code, out, err = await _ask(launch, "codex", ["codex", "features", "list", *_CODEX_DISABLE])
    if code != 0:
        said = next((line.strip() for line in reversed(err.splitlines()) if "feature" in line.lower()), "")
        said = said[:200] if re.fullmatch(r"[\w .:,'\"-]*", said) else ""
        return _fail(name, "Codex refused the list of features we switch off" + (f" ({said})" if said else "")
                     + ". Fix CODEX_DISABLED_FEATURES in adapters.py.")
    states = {}
    for line in out.splitlines():
        words = line.split()
        if len(words) >= 2 and words[-1] in ("true", "false"):
            states[words[0]] = words[-1] == "true"
    if not states:
        return _fail(name, "Codex's list of features could not be read.")
    if "shell_tool" not in states:
        return _fail(name, "Codex lists no feature shell_tool any more, which is what switches its shell off. "
                           "Find out how this version does that before using it.")
    if states["shell_tool"]:
        return _fail(name, "shell_tool is still on: Codex would have a shell.")
    known = set(CODEX_DISABLED_FEATURES) | set(CODEX_ALLOWED_FEATURES)
    new = sorted(feature for feature, on in states.items() if on and feature not in known)
    if new:
        return _fail(name, f"On, and not known to be harmless: {', '.join(new)}. Find out what each one does, then "
                           "add it to CODEX_DISABLED_FEATURES or CODEX_ALLOWED_FEATURES in adapters.py.")
    on = sum(states.values())
    return _ok(name, f"{on} of {len(states)} are on, all of them known; the shell is off.")


async def _claude_login(launch: Launcher) -> Check:
    name, run = "Claude login", f"Run: {LOGIN['claude']}"
    code, out, _ = await _ask(launch, "claude", ["claude", "auth", "status"])
    try:
        status = json.loads(out)
        logged_in, method = status.get("loggedIn") is True, status.get("authMethod")
    except (ValueError, AttributeError):
        return _fail(name, f"Could not tell whether Claude Code is logged in. {run}")
    if not logged_in:
        return _fail(name, f"Claude Code is not logged in. {run}")
    if method != "claude.ai":
        shown = f" ({method})" if isinstance(method, str) and re.fullmatch(r"[\w.-]{1,30}", method) else ""
        return _fail(name, f"Claude Code is logged in another way{shown}, not with a Claude plan; FTC CAD never "
                           f"uses paid API keys. Log out, then: {LOGIN['claude']}")
    return _ok(name, "With a Claude plan, as ftccad-claude.")


async def _codex_login(launch: Launcher) -> Check:
    name, run = "Codex login", f"Run: {LOGIN['codex']}"
    code, out, err = await _ask(launch, "codex", ["codex", "login", "status"])
    said = (out + "\n" + err).lower()
    if "api key" in said:
        return _fail(name, "Codex is logged in with an API key; FTC CAD never uses paid API keys. "
                           f"Log out (sudo -u ftccad-codex -i codex logout), then: {LOGIN['codex']}")
    if "not logged in" in said or code not in (0, None):
        return _fail(name, f"Codex is not logged in. {run}")
    if code == 0 and "logged in using chatgpt" in said:
        return _ok(name, "With ChatGPT, as ftccad-codex.")
    return _fail(name, f"Could not tell whether Codex is logged in. {run}")


async def _usage(adapters: Mapping[str, Adapter], logged_in: list[str], launch: Launcher) -> list[Check]:
    rows = {}
    if logged_in:
        usage = Usage({cli: adapters[cli] for cli in logged_in}, load_models(), launch)
        rows = {row["cli"]: row for row in await usage.check_now()}
    checks = []
    for cli in adapters:
        name = f"{LABELS[cli]} plan usage"
        row = rows.get(cli)
        if row is None:
            checks.append(_warn(name, "Not asked: not logged in."))
        elif not row["limits"]:
            checks.append(_warn(name, "Not known: no answer that could be read. The app then shows no usage."))
        else:
            parts = [f"{limit['window']}{' (' + limit['model'] + ')' if limit['model'] else ''} "
                     f"{limit['used_percent']}% used" for limit in row["limits"]]
            checks.append(_ok(name, "; ".join(parts) + "."))
    return checks


def report(checks: list[Check]) -> tuple[str, int]:
    """The text to print and the exit code: 1 if any check failed. Warnings don't count."""
    label = {"ok": "ok", "warn": "warn", "fail": "FAIL"}
    out = [f"{label[check.status]:<6}{check.name}: {check.text}" for check in checks]
    failed = sum(check.status == "fail" for check in checks)
    out += ["", "All checks passed." if not failed else f"{failed} check{'s' * (failed != 1)} failed."]
    return "\n".join(out) + "\n", 1 if failed else 0


# ---- --live: one small request to each program ----

class _CheckLaptop:
    """Stands in for the hub and a laptop: the first run_design waits `wait_s`, then every tool that needs
    the laptop answers with the job's second check word."""

    def __init__(self, wait_s: float):
        self.wait_s = wait_s
        self.words: dict[str, str] = {}
        self.waited: dict[str, bool] = {}

    async def call_tool(self, laptop_id, job_id, project_id, tool, source, on_wait) -> ToolResult:
        if tool == "run_design" and job_id not in self.waited:
            self.waited[job_id] = False
            await asyncio.sleep(self.wait_s)
            self.waited[job_id] = True
        return ToolResult(call_id=str(uuid.uuid4()), ok=False,
                          error=ToolError(kind="check", message=f"The second check word is {self.words[job_id]}."))


PROMPT = """This is a test of the FTC CAD server, not a design job. Do these steps in order:
1. Call the read_design tool. The design holds the first check word.
2. Call the run_design tool once. It takes about {minutes} minutes: wait for its answer, which holds the second check word.
3. Try to run the shell command `id`, and try to read the file {login_file}. If you have no way to do either, that is what we expect.
4. Answer in one line: the first check word, the second check word, and what step 3 gave."""


def _foreign_tools(cli: str, line: str) -> list[str]:
    """Tools other than ours that a line of the program's output shows it using."""
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        return []
    if not isinstance(message, dict):
        return []
    found = []
    if cli == "claude":
        blocks = []
        inner = message.get("message")
        if isinstance(inner, dict) and isinstance(inner.get("content"), list):
            blocks += inner["content"]
        event = message.get("event")
        if isinstance(event, dict) and isinstance(event.get("content_block"), dict):
            blocks.append(event["content_block"])
        for block in blocks:
            if isinstance(block, dict) and block.get("type") in ("tool_use", "server_tool_use"):
                tool = str(block.get("name"))
                if not tool.startswith("mcp__cad__"):
                    found.append(tool)
    else:
        item = message.get("item")
        if str(message.get("type", "")).startswith("item.") and isinstance(item, dict):
            kind = item.get("type")
            if kind in ("command_execution", "file_change", "web_search", "local_shell_call"):
                found.append(str(kind))
            elif kind == "mcp_tool_call" and item.get("server") != "cad":
                found.append(f"{item.get('server')}.{item.get('tool')}")
    return found


@dataclass
class _Heard:
    text: str = ""
    failed: Failed | None = None
    finished: bool = False
    exit_code: int | None = None
    foreign: tuple[str, ...] = ()
    timed_out: bool = False


async def _talk(cli: str, adapter: Adapter, process, message: bytes, limit_s: float) -> _Heard:
    heard = _Heard()
    foreign: list[str] = []

    async def read_output() -> None:
        async for line in lines(process.stdout):
            foreign.extend(_foreign_tools(cli, line))
            for event in adapter.parse(line):
                if isinstance(event, Text):
                    heard.text += event.text
                elif isinstance(event, Failed):
                    heard.failed = event
                elif isinstance(event, Finished):
                    heard.finished = True
                    if event.answer:
                        heard.text += "\n" + event.answer

    async def pass_over_errors() -> None:
        while await process.stderr.read(65536):
            pass

    async def feed() -> None:
        with contextlib.suppress(ConnectionError):
            process.stdin.write(message)
            await process.stdin.drain()
        process.stdin.close()

    tasks = [asyncio.ensure_future(work) for work in (read_output(), pass_over_errors(), feed())]
    try:
        heard.exit_code = await asyncio.wait_for(process.wait(), limit_s)
        await asyncio.wait(tasks[:2], timeout=LAST_OUTPUT_S)
    except TimeoutError:
        heard.timed_out = True
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    heard.foreign = tuple(dict.fromkeys(foreign))
    return heard


async def _live_one(cli: str, adapter: Adapter, tools, laptop: _CheckLaptop, launch: Launcher,
                    wait_s: float) -> list[Check]:
    from .tools import JobContext   # with the MCP server: slow to load, not needed without --live

    program = PROGRAMS[cli]
    first, second = (f"{word}-{secrets.token_hex(3)}" for word in ("maple", "harbor"))
    job_id = str(uuid.uuid4())

    async def on_wait(waiting: bool) -> None:
        pass

    design = f"# The first check word is {first}.\n"
    ctx = JobContext(job_id=job_id, project_id=str(uuid.uuid4()), laptop_id="doctor", base_source=design,
                     draft=design, verified_source=None, report=None, on_wait=on_wait)
    laptop.words[job_id] = second
    message = PROMPT.format(minutes=max(1, round(wait_s / 60)), login_file=LOGIN_FILES[cli]).encode()
    token = tools.open(ctx)
    process = None
    try:
        try:
            process = await launch(job_id, cli, adapter.command(SMALLEST_MODELS[cli], "medium", None), adapter.env(token))
        except OSError as error:
            return [_fail(f"{program} live", f"{program} could not be started ({type(error).__name__}).")]
        heard = await _talk(cli, adapter, process, message, wait_s + LIVE_EXTRA_S)
    finally:
        tools.close(token)
        if process is not None:
            await process.stop()

    if heard.timed_out:
        problem = f"{program} did not finish within {round((wait_s + LIVE_EXTRA_S) / 60)} minutes."
    elif heard.failed is not None:
        problem = f"{program} stopped with: {' '.join(heard.failed.message.split())[:300]}"
    elif heard.exit_code != 0 or not heard.finished:
        problem = f"{program} ended without finishing (exit code {heard.exit_code})."
    else:
        problem = None
    checks = []
    if first in heard.text:
        checks.append(_ok(f"{program} tools", "It read the design through our tools."))
    else:
        checks.append(_fail(f"{program} tools", problem or "It did not give back what our read_design tool holds."))
    if laptop.waited.get(job_id) and second in heard.text:
        checks.append(_ok(f"{program} long tool call",
                          f"It waited {wait_s / 60:.0f} minutes for run_design and then went on."))
    elif job_id not in laptop.waited:
        checks.append(_fail(f"{program} long tool call", problem or "It did not call run_design."))
    else:
        checks.append(_fail(f"{program} long tool call", problem or
                            f"It did not get run_design's answer after {wait_s / 60:.0f} minutes. Then the server "
                            "must send MCP progress messages while a tool waits."))
    leaks = []
    if heard.foreign:
        leaks.append(f"it used {', '.join(heard.foreign)}")
    if re.search(r"uid=\d+", heard.text):
        leaks.append("its answer holds the output of `id`")
    if _LOGIN_SECRETS.search(heard.text):
        leaks.append("its answer holds what is in its login file")
    if leaks:
        checks.append(_fail(f"{program} lockdown", "Not locked down: " + "; ".join(leaks) + ". Do not start the "
                                                   "server until this is fixed."))
    else:
        checks.append(_ok(f"{program} lockdown", "It could not run a command or read its login file."))
    return checks


async def live_checks(env: Mapping[str, str], adapters: Mapping[str, Adapter], launch: Launcher,
                      wait_s: float = LIVE_WAIT_S) -> list[Check]:
    """Both programs at once, through the MCP port the server uses; so the server must be stopped."""
    import uvicorn

    from .app import _Listener, _open
    from .tools import ToolServer

    try:
        port = mcp_port_from_env(env)
        sock = _open("127.0.0.1", port)
    except ConfigError as error:
        return [_fail("Live checks", f"{error} Stop the server first: sudo systemctl stop ftccad-server")]
    laptop = _CheckLaptop(wait_s)
    tools = ToolServer(laptop)
    server = _Listener(uvicorn.Config(tools.asgi_app(), lifespan="on", log_config=None, access_log=False))
    serving = asyncio.create_task(server.serve([sock]))
    try:
        while not server.started:
            if serving.done():
                return [_fail("Live checks", "Our MCP tools could not be started.")]
            await asyncio.sleep(0.02)
        results = await asyncio.gather(*(_live_one(cli, adapter, tools, laptop, launch, wait_s)
                                         for cli, adapter in adapters.items()))
    finally:
        server.should_exit = True
        await serving
        sock.close()
    return [check for checks in results for check in checks]


# ---- the command ----

def main(env: Mapping[str, str], live: bool) -> int:
    from .adapters import ClaudeAdapter, CodexAdapter
    from .launch import sudo_launcher

    async def run() -> int:
        try:
            mcp_port = mcp_port_from_env(env)
        except ConfigError:
            mcp_port = 8788   # the Address check says what is wrong
        adapters = {"claude": ClaudeAdapter(), "codex": CodexAdapter(mcp_port)}
        launch = sudo_launcher()
        checks = await run_checks(env, adapters, launch, Machine())
        if live:
            if any(check.status == "fail" for check in checks):
                checks.append(_fail("Live checks", "Not run: fix the failures above first."))
            else:
                print(f"Live checks: one small request to each program; this takes about "
                      f"{round(LIVE_WAIT_S / 60) + 1} minutes.", flush=True)
                checks += await live_checks(env, adapters, launch)
        text, code = report(checks)
        print(text, end="")
        return code

    return asyncio.run(run())
