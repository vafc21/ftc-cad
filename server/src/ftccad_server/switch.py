"""The moment in which update.py puts a new program or a new list of models in the place of the old one.

A change counts only once `ftccad-server doctor` has passed on it, on the same path every job takes (run-cli, the
link `current`, our tools' port). For that the server has to be stopped; it stops itself, and only if no job runs.
Before anything is changed, what there was is written to a note (`switch.json`) and is on the disk. Whatever ends
the change early (a failed check, a crash, a power cut), `recover` finds the note, puts the old link and list back
and starts the server again if it was running. ftccad-server.service calls it before every start, so the server never
starts on a program that was not proven; ftccad-models.service calls it when it ends, however it ends.
"""
from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .claude_release import to_disk

SERVER = "ftccad-server.service"
STOPPED = ("inactive", "failed")   # as `systemctl is-active` says it
STOP_S = 45              # admin.UPDATE_STOP_S and some more: a server that runs then has said no
DOCTOR_S = 40 * 60       # its own limits end it after about 20 minutes at the latest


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
        return self.state / "switch.json"


class Busy(Exception):
    """The server did not stop, because a job runs (or it is just starting). Nothing was changed."""


class NotPassed(Exception):
    """The checks failed, and everything is as it was before. The text is doctor's first reason."""


class Locked(Exception):
    """Another update is at work."""


@contextmanager
def lock(places: Places) -> Iterator[None]:
    """One update at a time. install.sh takes the same lock. It goes with its process, however that ends."""
    places.state.mkdir(mode=0o755, exist_ok=True)
    with open(places.state / "lock", "w") as file:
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


def server_runs() -> bool:
    """Also while it starts or stops, and if systemd does not say: then it is not surely stopped."""
    return _server_state() not in STOPPED


def switch(places: Places, models: str, version: str | None, doctor: Sequence[str]) -> float:
    """Puts this list, and this version of Claude Code if one is given, in place, and keeps them if `doctor` (its
    arguments) passes. The server runs afterwards if it ran before. Returns how many seconds it was down (0 if it
    did not run). Raises Busy or NotPassed; then nothing has changed."""
    running, link = server_runs(), places.opt / "claude" / "current"
    save(places.note, json.dumps({
        "running": running, "models": places.models.read_text() if places.models.exists() else None,
        "claude": os.readlink(link) if version is not None else None}))
    began = time.monotonic()
    try:
        if running and not _stop_server():
            raise Busy
        save(places.models, models)
        if version is not None:
            point(link, version)
        if (why := _doctor(places, doctor)) is not None:
            raise NotPassed(why)
        _settled(places, running)   # from here on the new ones count
    finally:
        recover(places, start=True)
    return time.monotonic() - began if running else 0.0


def recover(places: Places, start: bool) -> bool:
    """Ends a change that was begun: if it was not settled, the old link and list come back. With `start`, the
    server is started if it ran before; without, it is just being started. True if something was put back."""
    if not places.note.exists():
        return False
    note = json.loads(places.note.read_text())
    unsettled = "models" in note
    if unsettled:
        if note["models"] is None:
            places.models.unlink(missing_ok=True)
            to_disk(places.etc)
        else:
            save(places.models, note["models"])
        if note["claude"] is not None:
            point(places.opt / "claude" / "current", note["claude"])
        _settled(places, note["running"])
    if start and note["running"]:   # its own start looks at the note, which says that all is settled
        call(["systemctl", "start", SERVER], 180)
    places.note.unlink(missing_ok=True)
    to_disk(places.state)
    return unsettled


def _settled(places: Places, running: bool) -> None:
    """The note stays until the server runs again, so that a crash before that does not leave it stopped."""
    save(places.note, json.dumps({"running": running}))


def is_settled(places: Places) -> bool:
    return not places.note.exists() or "models" not in json.loads(places.note.read_text())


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
