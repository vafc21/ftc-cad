"""`sudo_launcher` with the real run-cli and stop-cli of deploy/jetson. Only sudo itself is a stand-in:
it runs the command as this user, with sudo's reset environment plus what --preserve-env names."""
import asyncio
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

from ftccad_server.adapters import ClaudeAdapter, CodexAdapter
from ftccad_server.launch import PRESERVED_ENV, sudo_command, sudo_launcher

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "jetson"
TOKEN = "job-token-123"
ADAPTERS = {"claude": ClaudeAdapter(), "codex": CodexAdapter(8788)}
MODELS = {"claude": "haiku", "codex": "gpt-6-luna"}


def job_line(cli: str) -> list[str]:
    return ADAPTERS[cli].command(MODELS[cli], "medium", None)

# Like the real sudo it stays the parent of the command, and this user can't end it with a signal
# (the real one runs as root): SIGTERM is ignored, and after a SIGKILL the command runs on.
FAKE_SUDO = r'''#!/usr/bin/env python3
import os, signal, sys
args = sys.argv[1:]
keep = []
while args[0].startswith("-"):
    flag = args.pop(0)
    if flag == "-u":
        args.pop(0)
    elif flag.startswith("--preserve-env="):
        keep = flag.split("=", 1)[1].split(",")
    elif flag != "-n":
        sys.exit("fake sudo: unknown flag " + flag)
env = {"PATH": "/usr/bin:/bin", "HOME": "FAKE_HOME", "SUDO_USER": "ftccad"}
env.update({k: os.environ[k] for k in keep if k in os.environ})
signal.signal(signal.SIGTERM, signal.SIG_IGN)
child = os.fork()
if child == 0:
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    os.execve(args[0], args, env)
_, status = os.waitpid(child, 0)
code = os.waitstatus_to_exitcode(status)
if code < 0:
    signal.signal(-code, signal.SIG_DFL)
    os.kill(os.getpid(), -code)
sys.exit(code)
'''

FAKE_SETSID = r'''#!/usr/bin/env python3
import os, sys
args = [a for a in sys.argv[1:] if a != "-w"]
os.setsid()
os.execvp(args[0], args)
'''

# Stands in for both programs: says where it is and what it got, then does what stdin asks.
FAKE_CLI = r'''#!/usr/bin/env python3
import json, os, signal, subprocess, sys, time
order = sys.stdin.readline().strip()
if order == "ignore":   # the helper too
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
helper = subprocess.Popen(["sleep", "1000"])
print(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ), "pid": os.getpid(),
                  "pgid": os.getpgid(0), "helper": helper.pid, "writable": os.access(".", os.W_OK)}), flush=True)
with open(os.environ["HOME"] + "/started", "a") as f:
    f.write(f"{os.getpid()}\n")
if order == "exit":
    sys.exit(7)
time.sleep(1000)
'''


@pytest.fixture
def rig(tmp_path, monkeypatch):
    bin_dir, run_dir, empty, home = (tmp_path / name for name in ("bin", "run", "empty", "home"))
    for folder in (bin_dir, run_dir / "claude", run_dir / "codex", empty / "claude", empty / "codex", home):
        folder.mkdir(parents=True)
    for folder in (empty / "claude", empty / "codex"):
        folder.chmod(0o555)
    python = tmp_path / "python"   # a #! line can't hold the spaces that may be in sys.executable
    python.symlink_to(sys.executable)
    for name, text in (("sudo", FAKE_SUDO.replace("FAKE_HOME", str(home))), ("claude", FAKE_CLI), ("codex", FAKE_CLI)):
        (bin_dir / name).write_text(text.replace("/usr/bin/env python3", str(python)))
    tools = bin_dir
    if shutil.which("setsid") is None:   # macOS
        (bin_dir / "setsid").write_text(FAKE_SETSID.replace("/usr/bin/env python3", str(python)))
    settings = (f'RUN_DIR="{run_dir}"\nEMPTY_DIR="{empty}"\n'
                f'CLI_BIN_claude="{bin_dir}/claude"\nCLI_BIN_codex="{bin_dir}/codex"\nPYTHON="{sys.executable}"\n'
                f'SAFE_PATH="{tools}:/usr/bin:/bin"\nuser_for() {{ id -un; }}\nhome_of() {{ echo "$HOME"; }}\n')
    scripts = {}
    for name in ("run-cli", "stop-cli"):
        text = (DEPLOY / name).read_text()
        text, count = re.subn(r"(?s)# ---- settings.*?# ---- end of settings ----\n", settings, text)
        assert count == 1
        (bin_dir / name).write_text(text)
        scripts[name] = str(bin_dir / name)
    for file in bin_dir.iterdir():
        file.chmod(0o755)
    launch = sudo_launcher(sudo=str(bin_dir / "sudo"), run_cli=scripts["run-cli"], stop_cli=scripts["stop-cli"])
    return {"launch": launch, "run": run_dir, "empty": empty, "home": home, "bin": bin_dir, "scripts": scripts}


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:   # a zombie is not running any more
        import subprocess
        state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
        return bool(state.strip()) and not state.strip().startswith("Z")
    except OSError:
        return True


async def started(rig, order="sleep", cli="claude", env=None):
    env = env if env is not None else {"PATH": "/usr/bin:/bin", "CAD_JOB_TOKEN": TOKEN}
    process = await rig["launch"]("job-1", cli, job_line(cli), env)
    process.stdin.write(order.encode() + b"\n")
    await process.stdin.drain()
    info = json.loads(await asyncio.wait_for(process.stdout.readline(), 10))
    return process, info


def test_the_sudo_command_line_is_the_planned_one_with_a_closed_request():
    assert PRESERVED_ENV == ("CAD_JOB_TOKEN", "MCP_TOOL_TIMEOUT", "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT")
    sudo = ["/usr/bin/sudo", "-n", "-u", "ftccad-codex",
            "--preserve-env=CAD_JOB_TOKEN,MCP_TOOL_TIMEOUT,CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT", "/opt/ftccad/bin/run-cli"]
    assert sudo_command("j1", "codex", job_line("codex")) == [*sudo, "j1", "codex", "job", "gpt-6-luna", "medium"]
    assert sudo_command("j1", "codex", CodexAdapter(8788).usage_command()) == [*sudo, "j1", "codex", "usage"]


@pytest.mark.parametrize("cli, argv", [
    ("unknown", ["unknown"]), ("../claude", ["claude"]), ("", [""]),
    ("codex", ["codex", "exec", "-"]),
    ("codex", [*job_line("codex")[:-1], "-c", 'mcp_servers.x.command="sh"', "-"]),
    ("claude", [*job_line("claude"), "--settings", "{}"]),
])
def test_a_command_line_run_cli_would_not_build_is_refused_before_sudo(cli, argv):
    with pytest.raises(PermissionError):
        sudo_command("j1", cli, argv)


async def test_the_program_runs_in_its_empty_folder_with_the_token_and_without_paid_keys(rig):
    env = {"PATH": "/usr/bin:/bin", "CAD_JOB_TOKEN": TOKEN, "MCP_TOOL_TIMEOUT": "2000000",
           "ANTHROPIC_API_KEY": "paid", "OPENAI_API_KEY": "paid"}
    process, info = await started(rig, env=env)
    try:
        assert info["argv"] == job_line("claude")[1:]   # exactly what the server's adapter builds
        assert info["cwd"] == os.path.realpath(rig["empty"] / "claude") and not info["writable"]
        assert info["env"]["CAD_JOB_TOKEN"] == TOKEN and info["env"]["MCP_TOOL_TIMEOUT"] == "2000000"
        assert not {"ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY"} & set(info["env"])
        assert info["env"]["HOME"] == str(rig["home"]) and info["env"]["DISABLE_AUTOUPDATER"] == "1"
        assert info["pgid"] == info["pid"]   # it leads a group of its own, so stop-cli can end all of it
        assert (rig["run"] / "claude" / "job-1.pid").read_text().strip() == str(info["pid"])
    finally:
        await process.stop()


async def test_paid_keys_are_removed_by_run_cli_itself(rig, monkeypatch):
    """Even if sudo were set up to keep them."""
    monkeypatch.setattr("ftccad_server.launch.PRESERVED_ENV", ("CAD_JOB_TOKEN", "ANTHROPIC_API_KEY", "CODEX_API_KEY"))
    process, info = await started(rig, env={"CAD_JOB_TOKEN": TOKEN, "ANTHROPIC_API_KEY": "x", "CODEX_API_KEY": "y"})
    try:
        assert "ANTHROPIC_API_KEY" not in info["env"] and "CODEX_API_KEY" not in info["env"]
    finally:
        await process.stop()


async def test_its_exit_code_and_output_come_back(rig):
    process, info = await started(rig, order="exit", cli="codex")
    assert info["cwd"] == os.path.realpath(rig["empty"] / "codex") and info["argv"] == job_line("codex")[1:]
    assert await asyncio.wait_for(process.wait(), 10) == 7
    await process.stop()
    assert not alive(info["helper"])
    assert not list(rig["run"].rglob("*.pid"))


async def test_stop_ends_the_program_and_what_it_started(rig):
    process, info = await started(rig)
    assert alive(info["pid"]) and alive(info["helper"])
    began = time.monotonic()
    await process.stop()
    assert time.monotonic() - began < 5
    assert not alive(info["pid"]) and not alive(info["helper"])
    assert not (rig["run"] / "claude" / "job-1.pid").exists()
    await process.stop()   # again: nothing happens


async def test_stop_ends_a_program_that_ignores_the_polite_request_within_5_seconds(rig):
    process, info = await started(rig, order="ignore")
    began = time.monotonic()
    await process.stop()
    assert time.monotonic() - began < 5
    assert not alive(info["pid"]) and not alive(info["helper"])


async def test_a_start_that_is_cancelled_leaves_nothing_running(rig):
    cancelled = 0
    for steps in range(8):   # the cancel comes at every point of the start in turn
        starting = asyncio.create_task(rig["launch"](f"job-{steps}", "claude", job_line("claude"), {"CAD_JOB_TOKEN": TOKEN}))
        for _ in range(steps):
            await asyncio.sleep(0)
        starting.cancel()
        try:
            process = await starting
        except asyncio.CancelledError:
            cancelled += 1
        else:
            await process.stop()
    assert cancelled >= 2
    await asyncio.sleep(1.5)   # long after sudo would have started it
    started_file = rig["home"] / "started"
    pids = [int(p) for p in started_file.read_text().split()] if started_file.exists() else []
    assert not any(alive(pid) for pid in pids)
    assert not list(rig["run"].rglob("*.pid"))


async def test_a_program_that_cannot_start_is_an_os_error(rig):
    launch = sudo_launcher(sudo=str(rig["bin"] / "no-such-sudo"))
    with pytest.raises(OSError):
        await launch("job-3", "claude", job_line("claude"), {})


async def test_stop_survives_not_being_allowed_to_end_sudo(rig, monkeypatch, caplog):
    """The server's user can't signal sudo, so closing its transport may say PermissionError."""
    process, info = await started(rig)
    real_close = process._transport.close

    def close():
        real_close()
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(process._transport, "close", close)
    await process.stop()
    assert not alive(info["pid"])
    assert "could not be closed" in caplog.text


# ---- run-cli and stop-cli on their own ----

async def run(*argv, env=None):
    process = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=env or {"PATH": "/usr/bin:/bin", "HOME": str(Path(argv[0]).parents[1] / "home")})
    out, err = await asyncio.wait_for(process.communicate(), 10)
    return process.returncode, out.decode(), err.decode()


@pytest.mark.parametrize("args", [
    ["job-1", "claude", "job", "haiku", "high", "--settings", "x"],   # more than the closed form
    ["job-1", "claude", "job", "haiku", "--dangerously-skip-permissions"],
    ["job-1", "codex", "job", "gpt-6-luna", "high", "-c"],
    ["job-1", "codex", "exec", "-c", 'mcp_servers.x.command="sh"'],   # not a request at all
    ["job-1", "claude", "claude", "-p"],                              # an old-style command line
    ["job-1", "bash", "version"],                                     # not one of ours
    ["../../etc/x", "claude", "version"],                             # a job id that is a path
    ["-x", "claude", "version"],                                      # a job id that looks like an option
    ["-", "claude", "version"],
    ["", "claude", "version"],
    ["job-1", "claude"],                                              # no request
])
async def test_run_cli_runs_nothing_else(rig, args):
    code, out, err = await run(rig["scripts"]["run-cli"], *args)
    assert code != 0 and out == "" and err.strip()
    assert "secret" not in err and "dangerously" not in err and "mcp_servers" not in err
    assert not (rig["home"] / "started").exists()
    assert sorted(rig["run"].rglob("*")) == sorted([rig["run"] / "claude", rig["run"] / "codex"])


async def test_run_cli_refuses_to_run_as_another_user_than_the_programs_own(rig):
    text = Path(rig["scripts"]["run-cli"]).read_text().replace("user_for() { id -un; }", "user_for() { echo ftccad-$1; }")
    Path(rig["scripts"]["run-cli"]).write_text(text)
    code, out, err = await run(rig["scripts"]["run-cli"], "job-1", "claude", "version")
    assert code != 0 and "ftccad-claude" in err


async def test_stop_cli_before_the_start_keeps_the_program_from_starting(rig):
    code, _, _ = await run(rig["scripts"]["stop-cli"], "claude", "job-4")
    assert code == 0
    code, out, err = await run(rig["scripts"]["run-cli"], "job-4", "claude", "version")
    assert code != 0 and out == ""
    assert not (rig["home"] / "started").exists()
    assert list((rig["run"] / "claude").iterdir()) == []   # the mark was used up


@pytest.mark.parametrize("args", [["claude", "../x"], ["bash", "job-1"], ["job-1"], ["claude", ""], ["claude", "-x"]])
async def test_stop_cli_refuses_what_is_not_a_job_of_ours(rig, args):
    code, _, err = await run(rig["scripts"]["stop-cli"], *args)
    assert code != 0 and err.strip()


@pytest.mark.parametrize("group", ["0", "1", "-1", "12x", ""])
async def test_stop_cli_never_signals_everything(rig, group):
    """`kill -- -1` would end every process of the user; a group of 0 is the caller's own."""
    (rig["run"] / "claude" / "job-5.pid").write_text(group + "\n")
    code, _, err = await run(rig["scripts"]["stop-cli"], "claude", "job-5")
    assert code != 0 and err.strip()


async def test_stop_cli_ignores_a_pid_file_it_does_not_own(rig):
    """Here a link stands in for a file of another user: -O is false for neither, so the script also
    refuses links."""
    other = rig["run"] / "elsewhere.pid"
    other.write_text("4242\n")
    (rig["run"] / "claude" / "job-6.pid").symlink_to(other)
    code, _, err = await run(rig["scripts"]["stop-cli"], "claude", "job-6")
    assert code != 0 and err.strip()
    assert other.exists()
