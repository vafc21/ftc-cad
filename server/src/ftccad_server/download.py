"""Downloads for update.py, which runs as root: with curl, as install.sh does, and never longer or bigger than asked."""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

SMALL = 20 * 2**20   # bytes: more than any page or list here has
CONNECT_S = 20
CHUNK = 2**20
PAUSES_S = (1, 2)    # before the second and the third try
PASSING = {5, 6, 7, 18, 22, 28, 35, 52, 55, 56, 92}   # curl's exit codes for what may be over a moment later (22: HTTP errors)
TOO_BIG = 63         # curl's exit code for an answer that says itself that it is over --max-filesize


class NotDownloaded(Exception):
    """In our own words, for the owner."""


class TooMuch(NotDownloaded):
    """More came than was asked for."""


def download(url: str, to: Path, what: str, seconds: int = 120, biggest: int = SMALL) -> Path:
    """Saves the file as `to`, within twice `seconds`. Only the scheme of `url` is allowed, also after a redirect,
    and no settings file of curl's is read. Raises NotDownloaded; then there is no file.

    Not more than `biggest` bytes are ever taken: they are counted here, while they come. curl's own limit only
    saves a download that says its size first (before 8.4.0 it does nothing else, and Ubuntu 22.04 has 7.81)."""
    scheme = "=" + url.split(":", 1)[0]
    command = ["curl", "-q", "-fsSL", "--proto", scheme, "--proto-redir", scheme, "--connect-timeout", str(CONNECT_S),
               "--max-time", str(seconds), "--max-filesize", str(biggest), url]
    began = time.monotonic()
    code: int | str = 0
    for pause in (0, *PAUSES_S):
        if pause:
            time.sleep(pause)
        code = _try(command, to, seconds, biggest)
        if code == 0:
            return to
        if code not in PASSING or time.monotonic() - began > seconds - max(PAUSES_S):
            break
    to.unlink(missing_ok=True)
    if code == TOO_BIG:
        raise TooMuch(f"{what} is over the {biggest / 1e6:.0f} MB that it may have, so it was not taken")
    raise NotDownloaded(f"{what} could not be downloaded (curl: {code})")


def _try(command: list[str], to: Path, seconds: int, biggest: int) -> int | str:
    """curl's exit code, TOO_BIG, or the name of an error. curl has ended when this returns."""
    try:
        with open(to, "wb") as file, subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                      stderr=subprocess.DEVNULL) as curl:
            end = threading.Timer(seconds + 30, curl.kill)   # curl ends itself after `seconds`
            end.start()
            try:
                count = 0
                while chunk := curl.stdout.read1(CHUNK):
                    count += len(chunk)
                    if count > biggest:
                        return TOO_BIG
                    file.write(chunk)
                return curl.wait()
            finally:
                end.cancel()
                curl.kill()
    except OSError as error:
        return type(error).__name__
