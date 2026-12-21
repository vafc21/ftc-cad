"""The Jetson's file store: imported STEP files, kept once per SHA-256 of their bytes, gzip-compressed (saving
design, section 7; import design, section 6). The Jetson never looks inside them: it does no geometry.

`<root>/<sha256>.gz` is a whole, checked file. A file being received is `<root>/.<sha256>.<uuid>.part` until its
hash and length are checked, then renamed; whatever goes wrong, the part is deleted (and a part left by a power cut
when the store starts again). The nightly backup copies each whole file once (`backup_files`).
"""
from __future__ import annotations

import errno
import gzip
import hashlib
import os
import re
import shutil
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import suppress
from pathlib import Path

from anyio import to_thread

MAX_FILE_BYTES = 500_000_000     # the largest file, as on the laptop
MIN_FREE_BYTES = 5_000_000_000   # left free on the Jetson after a new file, or it is refused
CHUNK = 2**20                    # bytes handed to the writing thread at once, and read back at once

NOT_A_HASH = "That is not a file's SHA-256."
NO_LENGTH = "Send the file's length."
TOO_BIG = "This file is over 500 MB, the largest the server takes."
FULL = "The server is almost full, so it can't take new files. Ask Vlad to make room."
DAMAGED = "The file was damaged on the way. Try again."

_SHA256 = re.compile("[0-9a-f]{64}")
_WHOLE = re.compile("[0-9a-f]{64}\\.gz")
_DISK_FULL = (errno.ENOSPC, errno.EDQUOT)


class FileRefused(Exception):
    """A file request the store refuses: the HTTP status, and the sentence to show."""

    def __init__(self, status: int, sentence: str):
        super().__init__(sentence)
        self.status = status


class FileStore:
    def __init__(self, root: Path):
        """Made when the server starts, so no upload is running: a part left in the folder is from one that a power
        cut or a crash broke off, and is deleted."""
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for part in self.root.glob(".*.part"):
            if part.is_file():
                part.unlink(missing_ok=True)

    def has(self, sha256: str) -> bool:
        return self._path(sha256).is_file()

    def size(self, sha256: str) -> int | None:
        """The original size, from the gzip trailer (ISIZE: the size modulo 2**32; files stay under 500 MB)."""
        try:
            with self._path(sha256).open("rb") as file:
                file.seek(-4, os.SEEK_END)
                return int.from_bytes(file.read(4), "little")
        except FileNotFoundError:
            return None

    async def receive(self, sha256: str, length: int | None, chunks: AsyncIterator[bytes]) -> int:
        """Keeps the file the chunks bring, if it is `length` bytes with this SHA-256; returns its size. Refuses
        a bad hash, no length, too big a length and too little free space before reading any of it."""
        final = self._path(sha256)
        if length is None:
            raise FileRefused(411, NO_LENGTH)
        if length > MAX_FILE_BYTES:
            raise FileRefused(413, TOO_BIG)
        if shutil.disk_usage(self.root).free - length < MIN_FREE_BYTES:
            raise FileRefused(507, FULL)
        part = None
        try:
            # Opened here, not in a thread: a cancel while a thread made it would lose the part.
            part = _Part(self.root / f".{sha256}.{uuid.uuid4()}.part")
            waiting = bytearray()   # at most CHUNK bytes, plus one chunk as the server hands it over
            async for chunk in chunks:
                if part.count + len(waiting) + len(chunk) > length:
                    raise FileRefused(400, DAMAGED)   # more than it said: stop reading
                waiting += chunk
                if len(waiting) >= CHUNK:
                    await to_thread.run_sync(part.write, waiting)
                    waiting = bytearray()
            await to_thread.run_sync(part.write, waiting)
            if part.count != length or part.sha256.hexdigest() != sha256:
                raise FileRefused(400, DAMAGED)
            await to_thread.run_sync(part.keep_as, final)   # a file already there has the same bytes
        except BaseException as error:   # a disconnect and a cancel too: never a part left behind
            if part is not None:
                part.discard()
            if isinstance(error, OSError) and error.errno in _DISK_FULL:
                raise FileRefused(507, FULL) from None
            raise
        return length

    def read(self, sha256: str) -> Iterator[bytes]:
        """The original bytes, in chunks. Opened now, so a missing file raises here and not while streaming."""
        file = gzip.open(self._path(sha256), "rb")
        return _chunks(file)

    def _path(self, sha256: str) -> Path:
        """The only way a hash becomes a path: 64 lower-case hex digits, nothing else (no `..`, no `/`)."""
        if _SHA256.fullmatch(sha256) is None:
            raise FileRefused(400, NOT_A_HASH)
        return self.root / f"{sha256}.gz"


def backup_files(root: Path, folder: Path) -> int:
    """Copies every whole file of the store in `root` that `folder` doesn't have yet into `folder`, mode 0600, each
    under its own name only when complete. Returns how many. A stored file never changes (its name is its hash), so
    one copied before is not copied again."""
    root, folder = Path(root), Path(folder)
    if not root.is_dir():   # no file was ever sent
        return 0
    new = [path for path in sorted(root.iterdir())
           if _WHOLE.fullmatch(path.name) and not (folder / path.name).exists()]
    if not new:
        return 0
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    for path in new:
        part = folder / f".{path.name}.part"
        part.unlink(missing_ok=True)   # from a backup that was broken off
        try:
            with path.open("rb") as source, \
                    os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as copy:
                shutil.copyfileobj(source, copy, CHUNK)
                copy.flush()
                os.fsync(copy.fileno())
            os.replace(part, folder / path.name)
        finally:
            part.unlink(missing_ok=True)
    _sync_folder(folder)
    return len(new)


def _sync_folder(folder: Path) -> None:
    """Makes a rename in `folder` last through a power cut."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _chunks(file: gzip.GzipFile) -> Iterator[bytes]:
    with file:
        while data := file.read(CHUNK):
            yield data


class _Part:
    """A file being received: compressed as it comes, with the SHA-256 and the count of the original bytes.
    Used from one thread at a time."""

    def __init__(self, path: Path):
        self.path = path
        self.sha256 = hashlib.sha256()
        self.count = 0
        self._raw = os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")
        # No name or time in the header: the same bytes always make the same file.
        self._gzip = gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=self._raw, mtime=0)

    def write(self, data: bytes | bytearray) -> None:
        self.sha256.update(data)
        self.count += len(data)
        self._gzip.write(data)

    def keep_as(self, final: Path) -> None:
        """Finishes the file, on the disk, under its own name."""
        self._gzip.close()
        self._raw.flush()
        os.fsync(self._raw.fileno())
        self._raw.close()
        os.replace(self.path, final)
        _sync_folder(final.parent)

    def discard(self) -> None:
        with suppress(OSError, ValueError):   # a full disk can refuse the gzip trailer too
            self._gzip.close()
        with suppress(OSError):
            self._raw.close()
        self.path.unlink(missing_ok=True)
