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
