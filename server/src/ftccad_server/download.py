"""Downloads for update.py, which runs as root: with curl, as install.sh does, and never longer or bigger than asked."""
from __future__ import annotations

import subprocess
from pathlib import Path

SMALL = 20 * 2**20   # bytes: more than any page or list here has
CONNECT_S = 20


class NotDownloaded(Exception):
    """In our own words, for the owner."""


def download(url: str, to: Path, what: str, seconds: int = 120, biggest: int = SMALL) -> Path:
    """Saves the file as `to`, within twice `seconds`. Only the scheme of `url` is allowed, also after a redirect,
    and no settings file of curl's is read. Raises NotDownloaded."""
    scheme = "=" + url.split(":", 1)[0]
    command = ["curl", "-q", "-fsSL", "--proto", scheme, "--proto-redir", scheme, "--connect-timeout", str(CONNECT_S),
               "--max-time", str(seconds), "--max-filesize", str(biggest), "--retry", "2",
               "--retry-max-time", str(seconds), "-o", str(to), url]
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=2 * seconds + 60)
        code = done.returncode
    except (OSError, subprocess.TimeoutExpired) as error:
        code = type(error).__name__
    if code != 0 or not to.is_file():
        raise NotDownloaded(f"{what} could not be downloaded (curl: {code})")
    return to
