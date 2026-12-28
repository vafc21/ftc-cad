"""The moment in which update.py puts a new program or a new list of models in the place of the old one.

A change counts only once `ftccad-server doctor` has passed on it, on the same path every job takes (run-cli, the
link `current`, our tools' port). For that the server has to be stopped; it stops itself, and only if no job runs.
Before the server is stopped, all that the way back needs is on the disk: the old list and link beside the new ones
(`.before`), and a note (`switch.json`). From then on only renaming is needed, which works on a full disk too: the
`.before` ones take their old places, and the note becomes `start.json`, which says that everything is settled and only
the start of the server may be missing. It stays until the server runs.

Whatever ends the change early (a failed check, a crash, a power cut), `recover` finds the note and does that.
ftccad-server.service calls it before every start, so the server never starts on a program that was not proven;
ftccad-models.service calls it when it ends, however it ends.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import signal
import subprocess
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from .claude_release import to_disk

SERVER = "ftccad-server.service"
STOPPED = ("inactive", "failed")   # as `systemctl is-active` says it
STOP_S = 45              # admin.UPDATE_STOP_S and some more: a server that runs then has said no, or systemd restarts it
DOCTOR_S = 40 * 60       # its own limits end it after about 20 minutes at the latest
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")   # another one after each start of the computer


@dataclass(frozen=True)
class Places:
    """The tests have others."""
    opt: Path = Path("/opt/ftccad")
    etc: Path = Path("/etc/ftccad")
    state: Path = Path("/var/lib/ftccad-models")   # root's alone to write
    homes: Path = Path("/var/lib")                 # of the programs' users

    @property
    def models(self) -> Path:
        return self.etc / "models.json"

    @property
    def note(self) -> Path:
        """There while a change may have to be put back."""
        return self.state / "switch.json"

    @property
    def start(self) -> Path:
        """There while the server may have to be started: the same note, renamed."""
        return self.state / "start.json"

    @property
    def claude(self) -> Path:
        """The link to the version of Claude Code that jobs run."""
        return self.opt / "claude" / "current"


class Busy(Exception):
    """The server did not stop, because a job runs (or it is just starting). Nothing was changed."""


class NotPassed(Exception):
    """The checks failed, and everything is as it was before. The text is doctor's first reason."""


class Locked(Exception):
    """Another update is at work."""


@contextlib.contextmanager
def lock(places: Places) -> Iterator[None]:
    """One update at a time. install.sh takes the same lock. It goes with its process, however that ends. Only root may
    open the file: whoever can read it can hold the lock, and the server does not start while it is held."""
    places.state.mkdir(mode=0o755, exist_ok=True)
    with open(os.open(places.state / "lock", os.O_WRONLY | os.O_CREAT, 0o600), "w") as file:
        os.fchmod(file.fileno(), 0o600)   # also one that was there before
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Locked from None
        yield


def call(argv: Sequence[str], seconds: float, cwd: str | Path = "/") -> tuple[int | None, str]:
    """Exit code (None: it took too long or could not be started) and what it printed. Nothing it started in its
    own process group is left when this ends."""
    try:
        process = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        return None, ""
    code = None
    try:
        out, _ = process.communicate(timeout=seconds)
        code = process.returncode
    except subprocess.TimeoutExpired:
        out = b""
    finally:
        if code is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    return code, out.decode("utf-8", "replace")


def save(path: Path, text: str) -> None:
    """All of it or nothing, also in a power cut."""
    fresh = path.with_name(path.name + ".new")
    fresh.write_text(text)
    fresh.chmod(0o644)
    to_disk(fresh)
    os.replace(fresh, path)
    to_disk(path.parent)


def point(link: Path, target: str) -> None:
    """The same for a link."""
    fresh = link.with_name(link.name + ".new")
    fresh.unlink(missing_ok=True)
    fresh.symlink_to(target)
    os.replace(fresh, link)
    to_disk(link.parent)


def _before(path: Path) -> Path:
    """Where the old list or link waits during a change."""
    return path.with_name(path.name + ".before")


def _put_back(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):   # it is back already
        os.replace(_before(path), path)
    to_disk(path.parent)


def server_runs() -> bool:
    """Also while it starts or stops, and if systemd does not say: then it is not surely stopped."""
    return _server_state() not in STOPPED


def switch(places: Places, models: str, version: str | None, doctor: Sequence[str]) -> float:
    """Puts this list, and this version of Claude Code if one is given, in place, and keeps them if `doctor` (its
    arguments) passes. The server runs afterwards if it ran before. Returns how many seconds it was down (0 if it
    did not run). Raises Busy or NotPassed; then nothing has changed."""
    running = server_runs() or places.start.exists()   # or it should run, and its start failed
    had_list = places.models.exists()
    if had_list:
        save(_before(places.models), places.models.read_text())
    if version is not None:
        point(_before(places.claude), os.readlink(places.claude))
    save(places.note, json.dumps({"running": running, "models": had_list, "claude": version is not None,
                                  "boot": _boot()}))
    began = time.monotonic()
    try:
        if running and not _stop_server():
            raise Busy
        save(places.models, models)
        if version is not None:
            point(places.claude, version)
        if (why := _doctor(places, doctor)) is not None:
            raise NotPassed(why)
        _settle(places)   # from here on the new ones count
    finally:
        recover(places, start=True)
    return time.monotonic() - began if running else 0.0


def recover(places: Places, start: bool) -> bool:
    """Ends a change that was begun: if it was not settled, the old link and list come back. With `start`, the
    server is started if it ran before; without, it is just being started. True if something was put back.
    Nothing here needs new space on the disk. `places.start` is still there afterwards if the server does not run."""
    if unsettled := places.note.exists():
        note = json.loads(places.note.read_text())
        if note["claude"]:
            _put_back(places.claude)
        if note["models"]:
            _put_back(places.models)
        else:
            places.models.unlink(missing_ok=True)
            to_disk(places.etc)
        _settle(places)
    if start and places.start.exists():
        owed = json.loads(places.start.read_text())
        # After a start of the computer systemd has started the server itself; if it is stopped, someone wants that.
        if owed["running"] and owed.get("boot", _boot()) == _boot():
            call(["systemctl", "start", SERVER], 180)
            if _server_state() != "active":
                return unsettled   # the note stays: ftccad-models.service tries again when it ends, and every night
        places.start.unlink()
        to_disk(places.state)
    return unsettled


def _settle(places: Places) -> None:
    """The note says no longer that something has to be put back, only that the server may have to be started."""
    os.replace(places.note, places.start)
    to_disk(places.state)
    for path in (places.claude, places.models):   # after a change that passed
        _before(path).unlink(missing_ok=True)


def is_settled(places: Places) -> bool:
    return not places.note.exists()


def _boot() -> str | None:
    try:
        return BOOT_ID.read_text().strip()
    except OSError:
        return None


def _server_state() -> str:
    return call(["systemctl", "is-active", SERVER], 30)[1].strip()


def _stop_server() -> bool:
    """Asks the server to stop itself (admin.run_server). False if it goes on, because a job runs."""
    call(["systemctl", "kill", "--kill-who=main", "--signal=SIGUSR1", SERVER], 30)
    end = time.monotonic() + STOP_S
    while _server_state() not in STOPPED:
        if time.monotonic() > end:
            return False
        time.sleep(0.5)
    return True


def _doctor(places: Places, args: Sequence[str]) -> str | None:
    """Why the checks did not pass, or None. All that doctor says goes to the log: it is in our own words."""
    command = [str(places.opt / "bin" / "ftccad-server"), "doctor", *args]
    code, said = call(["runuser", "-u", "ftccad", "--", *command], DOCTOR_S)
    print(said, end="", flush=True)
    if code == 0:
        return None
    failed = next((line.removeprefix("FAIL").strip() for line in said.splitlines() if line.startswith("FAIL ")), None)
    return failed or ("The checks took too long." if code is None else f"The checks ended with exit code {code}.")
