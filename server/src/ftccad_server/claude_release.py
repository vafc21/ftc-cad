"""A newer Claude Code for the Jetson: downloaded beside the installed one, and proven to be Anthropic's before
anything runs it. update.py decides whether it is used.

Each release has a manifest with the SHA-256 of every platform's file, and a signature of that manifest. The key is
the one in Anthropic's setup documentation, https://code.claude.com/docs/en/setup, "Binary integrity and code
signing", which names its address (https://downloads.claude.ai/keys/claude-code.asc) and its fingerprint. Both were
read on 2026-12-27; the key is kept beside this file, so a changed one at that address changes nothing here.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .download import NotDownloaded, TooMuch, download
from .files import MIN_FREE_BYTES

RELEASES_URL = "https://downloads.claude.ai/claude-code-releases"
PLATFORM = "linux-arm64"
KEY_FILE = Path(__file__).with_name("claude-code-release-key.asc")
KEY_FINGERPRINT = "31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE"
DOWNLOAD_S = 1800          # each try
VERSION = re.compile(r"\d+\.\d+\.\d+")


class NotGenuine(Exception):
    """A release that is not proven to be Anthropic's. In our own words, for the owner."""


def number(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def latest(work: Path, url: str = RELEASES_URL) -> str:
    """The newest version there is. Raises NotDownloaded or NotGenuine."""
    file = download(f"{url}/latest", work / "latest", "The number of the newest Claude Code")
    said = file.read_text("utf-8", "replace").strip()
    if not VERSION.fullmatch(said):
        raise NotGenuine("The number of the newest Claude Code can't be read")
    return said


def fetch(version: str, folder: Path, work: Path, url: str = RELEASES_URL) -> Path:
    """The program of this version, as `folder`/VERSION/claude. It is there only once its manifest's signature, the
    manifest's version, and the file's size and SHA-256 are right. Raises NotDownloaded, also if it would leave less
    room on the disk than the file store keeps free, or NotGenuine."""
    name = f"Claude Code {version}"
    manifest = download(f"{url}/{version}/manifest.json", work / "manifest.json", f"The manifest of {name}")
    signature = download(f"{url}/{version}/manifest.json.sig", work / "manifest.json.sig", f"The signature of {name}")
    if not signed_by_anthropic(manifest, signature, work):
        raise NotGenuine(f"The manifest of {name} is not signed with Anthropic's key")
    try:
        said = json.loads(manifest.read_bytes())
        file = said["platforms"][PLATFORM]
        named, sha256, size = said["version"], file["checksum"], int(file["size"])
    except (ValueError, KeyError, TypeError):
        raise NotGenuine(f"The manifest of {name} names no file for this computer") from None
    if named != version:   # a manifest that is genuine, but of another release
        raise NotGenuine(f"The manifest of {name} is that of another version")
    program = folder / version / "claude"
    if program.is_file() and _sha256(program) == sha256:   # it waited for a night without a job
        return program
    if shutil.disk_usage(folder).free - size < MIN_FREE_BYTES:   # `work` is on the same disk
        raise NotDownloaded(f"{name} needs {max(1, round(size / 1e6))} MB, and {MIN_FREE_BYTES / 1e9:.0f} GB of the disk must stay "
                            "free, so it was not downloaded")
    other = NotGenuine(f"{name} is not the file that its manifest names (SHA-256)")
    try:
        fresh = download(f"{url}/{version}/{PLATFORM}/claude", work / "claude", name, DOWNLOAD_S, size)
    except TooMuch:
        raise other from None
    if fresh.stat().st_size != size or _sha256(fresh) != sha256:
        raise other
    fresh.chmod(0o755)
    program.parent.mkdir(mode=0o755, exist_ok=True)
    program.parent.chmod(0o755)
    to_disk(fresh)   # all of it before its name, or a power cut could leave a program that is not whole
    os.replace(fresh, program)
    to_disk(program.parent)
    to_disk(folder)
    return program


def remove(folder: Path, version: str) -> None:
    """Removes a version that is not used: its one file and its folder. Anything else in it stays."""
    if VERSION.fullmatch(version):
        with contextlib.suppress(OSError):
            (folder / version / "claude").unlink()
        with contextlib.suppress(OSError):
            (folder / version).rmdir()


def signed_by_anthropic(manifest: Path, signature: Path, work: Path) -> bool:
    """gpgv knows no key but ours, and must name its fingerprint."""
    armoured = KEY_FILE.read_text().split("\n\n", 1)[1]
    keyring = work / "key.gpg"
    keyring.write_bytes(base64.b64decode("".join(re.split(r"\n[=-]", armoured, maxsplit=1)[0].split())))
    try:
        done = subprocess.run(["gpgv", "--homedir", str(work), "--keyring", str(keyring), "--status-fd", "1",
                               str(signature), str(manifest)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    lines = [line.split() for line in done.stdout.decode("utf-8", "replace").splitlines()]
    valid = [line for line in lines if line[:2] == ["[GNUPG:]", "VALIDSIG"]]
    good = [line for line in lines if line[:2] == ["[GNUPG:]", "GOODSIG"]]
    return done.returncode == 0 and len(good) == len(valid) == 1 and valid[0][-1] == KEY_FINGERPRINT


def to_disk(path: Path) -> None:
    """A file, or the names in a folder, survive a power cut from here on."""
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def _sha256(path: Path) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()
