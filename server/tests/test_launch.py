import asyncio
import os
import sys
import time

import pytest

from ftccad_server.launch import local_launcher

ENV = {"PATH": os.environ["PATH"], "ONLY": "this"}


async def start(*argv, env=ENV):
    return await local_launcher("job", "claude", list(argv), env)


def python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


async def test_the_program_gets_stdin_and_gives_stdout_stderr_and_its_exit_code():
    process = await start(*python(
        "import sys; text = sys.stdin.read(); print(text.upper()); print('oops', file=sys.stderr); sys.exit(3)"))
    process.stdin.write(b"hello")
    process.stdin.close()
    out, err = await asyncio.gather(process.stdout.read(), process.stderr.read())
    assert (out, err) == (b"HELLO\n", b"oops\n")
    assert await process.wait() == 3
    await process.stop()


async def test_it_gets_only_the_environment_it_is_given(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "never")
    process = await start(*python("import os; print(sorted(k for k in os.environ if not k.startswith('__')))"))
    names = (await process.stdout.read()).decode()
    assert "ONLY" in names and "ANTHROPIC_API_KEY" not in names and "HOME" not in names
    await process.stop()


async def test_it_runs_in_a_fresh_empty_folder_that_is_removed():
    folders = []
    for _ in range(2):
        process = await start(*python("import os; print(os.getcwd()); print(os.listdir()); open('left.txt', 'w')"))
        folder, content = (await process.stdout.read()).decode().splitlines()
        assert content == "[]"
        await process.wait()
        await process.stop()
        assert not os.path.exists(folder)
        folders.append(folder)
    assert folders[0] != folders[1]


HELPER = "import subprocess, time; p = subprocess.Popen(['sleep', '1000']); print(p.pid, flush=True); "


async def test_stop_ends_the_program_and_what_it_started():
    process = await start(*python(HELPER + "time.sleep(1000)"))
    helper = int(await process.stdout.readline())
    assert alive(helper)
    await process.stop()
    assert await process.wait() < 0
    assert not alive(helper)
    await process.stop()   # again: nothing happens


async def test_stop_ends_programs_that_ignore_the_polite_request_well_inside_5_seconds():
    process = await start(*python(
        "import signal; signal.signal(signal.SIGTERM, signal.SIG_IGN); " + HELPER + "time.sleep(1000)"))
    helper = int(await process.stdout.readline())
    began = time.monotonic()
    await process.stop()
    assert time.monotonic() - began < 4
    assert await process.wait() == -9
    assert not alive(helper)


async def test_stop_lets_a_program_tidy_up_first():
    process = await start(*python(
        "import signal, sys, time\n"
        "def bye(*_): print('tidy', flush=True); sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, bye); print('ready', flush=True); time.sleep(1000)"))
    await process.stdout.readline()
    await process.stop()
    assert await process.wait() == 0


async def test_wait_returns_when_the_program_ends_even_if_a_helper_holds_its_output():
    process = await start(*python(HELPER))
    helper = int(await process.stdout.readline())
    assert await process.wait() == 0
    assert alive(helper)
    await process.stop()
    assert not alive(helper)


async def test_a_missing_program_is_an_os_error_and_leaves_no_folder(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    with pytest.raises(OSError):
        await start("no-such-program-here")
    assert list(tmp_path.iterdir()) == []


async def test_a_start_that_is_cancelled_leaves_no_folder(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    starting = asyncio.create_task(start(*python("import time; time.sleep(1000)")))
    while not list(tmp_path.iterdir()):
        await asyncio.sleep(0)
    starting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await starting
    assert list(tmp_path.iterdir()) == []


# ---- helpers: a program started here is held as run-cli holds it ----

from ftccad_server.adapters import (  # noqa: E402
    CLAUDE_HELPER_LIMIT_ENV, CLAUDE_HELPER_MODEL_ENV, CLAUDE_HELPER_MODEL_FORCE_ENV, ClaudeAdapter, CodexAdapter,
)

SID = "263576cd-6812-4875-95e2-07e822ecb102"
HOLD = (CLAUDE_HELPER_MODEL_ENV, CLAUDE_HELPER_MODEL_FORCE_ENV, CLAUDE_HELPER_LIMIT_ENV)
SHOW_HOLD = f"import os; print(' '.join(os.environ.get(k, 'none') for k in {HOLD!r}), os.environ.get('ONLY'))"


async def hold_seen(cli: str, line: list[str], env=ENV) -> str:
    """What a program sees of the helper settings, started with the real `line` after it (as the fake CLI is)."""
    process = await local_launcher("job", cli, [*python(SHOW_HOLD), *line], env)
    seen = (await process.stdout.read()).decode().strip()
    await process.wait()
    await process.stop()
    return seen


@pytest.mark.parametrize("session", [None, SID])
async def test_a_claude_job_started_here_holds_its_helpers_to_its_model(session):
    """run-cli sets these on the Jetson; without them a helper could run on another model (spec 4.1)."""
    assert await hold_seen("claude", ClaudeAdapter().command("opus", "high", session)) == "opus 1 3 this"
    assert await hold_seen("claude", ClaudeAdapter().command("haiku", "medium", session, helpers=True)) == "haiku 1 3 this"


async def test_the_server_cannot_give_a_claude_helper_another_model():
    asked = {**ENV, CLAUDE_HELPER_MODEL_ENV: "sonnet", CLAUDE_HELPER_MODEL_FORCE_ENV: "0"}
    assert await hold_seen("claude", ClaudeAdapter().command("opus", "high", None), asked) == "opus 1 3 this"


async def test_runs_without_claude_helpers_get_nothing_more():
    assert await hold_seen("claude", ClaudeAdapter().command("opus", "high", None, helpers=False)) == "none none none this"
    assert await hold_seen("claude", ClaudeAdapter().usage_command()) == "none none none this"
    for helpers in (None, True):   # Codex has no setting that holds a helper (adapters.py), as with run-cli
        assert await hold_seen("codex", CodexAdapter().command("gpt-6-luna", "high", None, helpers)) == "none none none this"


@pytest.mark.parametrize("line", [
    ["claude", "-p", "--tools", "Agent", "--agents", "{}"],
    ["claude", "-p", "--tools", "Agent"],
    ["claude", "-p", "--model", "--agents", "{}"],
])
async def test_a_claude_helper_line_without_a_model_is_refused(line, tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    with pytest.raises(PermissionError):
        await local_launcher("job", "claude", [*python("print('ran')"), *line], ENV)
    assert list(tmp_path.iterdir()) == []
