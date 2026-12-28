"""Checks what a vendor's website sent before any of it is kept. A zip is hostile until checked: only its .step and .stp
entries are read, never unpacked to the disk, their names are only shown, and its counts, sizes and ratios have limits."""
from __future__ import annotations

import hashlib
import zipfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from . import files
from .people import clean_label

MAX_ENTRIES = 1000          # of any kind in a zip
MAX_DIRECTORY = 1_000_000   # bytes of a zip's list of entries, which is read into memory
MAX_STEPS = 30              # STEP files in a zip
MAX_RATIO = 100             # unpacked to packed; STEP text is about 5 to 10
SMALL = 1_000_000           # an entry up to this many bytes may pack better than that
MAX_SHOWN = 100             # characters of a name, as in a robot's list

_START = b"ISO-10303-21"
_END_OF_ZIP = b"PK\x05\x06"
_BROKEN = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, ValueError, OverflowError)


class NotStep(Exception):
    """Neither a STEP file nor a sound zip with STEP files."""


class TooBig(Exception):
    """More than the file store takes."""


@dataclass(frozen=True)
class Found:
    """A checked STEP file inside a download, which must stay where it is until `chunks` was read."""
    name: str
    sha256: str
    size: int
    chunks: Callable[[], Iterator[bytes]]


def steps_in(path: Path, name: str) -> list[Found]:
    """The STEP files in a download, each content once. `name`: of the download, for a file without a name."""
    with path.open("rb") as file:
        packed = file.read(2) == b"PK"
    if not packed:
        return [_checked(name, lambda: path.open("rb"), files.MAX_FILE_BYTES)]
    try:
        return _in_zip(path, name)
    except _BROKEN as error:
        raise NotStep from error


def _in_zip(path: Path, name: str) -> list[Found]:
    if _directory_size(path) > MAX_DIRECTORY:
        raise NotStep
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ENTRIES:
            raise NotStep
        steps = [entry for entry in entries if _is_step(entry)]
        if not steps or any(entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                            for entry in steps):
            raise NotStep
        if len(steps) > MAX_STEPS or sum(entry.file_size for entry in steps) > files.MAX_FILE_BYTES:
            raise TooBig
        if any(entry.file_size > max(SMALL, MAX_RATIO * entry.compress_size) for entry in steps):
            raise NotStep
        found: dict[str, Found] = {}
        for entry in steps:
            shown = _shown(entry.filename) or f"{name.rpartition('.')[0]}.step"
            step = _checked(shown, lambda entry=entry: _open(path, entry), entry.file_size)
            found.setdefault(step.sha256, step)
        return list(found.values())


def _is_step(entry: zipfile.ZipInfo) -> bool:
    name = entry.filename.replace("\\", "/")
    return (name.casefold().endswith((".step", ".stp")) and not name.startswith("__MACOSX/")
            and not name.rpartition("/")[2].startswith("._"))


def _shown(filename: str) -> str:
    """The end of an entry's name, to show; empty if that is only an ending. Never a path. A name can have 65535
    characters, so it is cut before it is tidied."""
    stem, _, ending = filename.replace("\\", "/").rpartition("/")[2].rpartition(".")
    stem = clean_label(stem[:10 * MAX_SHOWN])
    return f"{stem[:MAX_SHOWN - 1 - len(ending)].strip()}.{ending}" if stem.strip(". ") else ""


def _open(path: Path, entry: zipfile.ZipInfo) -> BinaryIO:
    """One entry, by its own archive: reading it checks its checksum and stops at the size it was listed with."""
    with zipfile.ZipFile(path) as archive:
        return archive.open(entry)   # stays open until the entry is closed


def _checked(name: str, open_: Callable[[], BinaryIO], limit: int) -> Found:
    """Reads the file once: it must start like a STEP file and end within `limit`."""
    digest, size = hashlib.sha256(), 0
    for chunk in _chunks(open_):
        if size == 0 and not chunk[:200].removeprefix(b"\xef\xbb\xbf").lstrip().startswith(_START):
            raise NotStep
        size += len(chunk)
        if size > limit:
            raise TooBig
        digest.update(chunk)
    if size == 0:
        raise NotStep
    return Found(name, digest.hexdigest(), size, lambda: _chunks(open_))


def _chunks(open_: Callable[[], BinaryIO]) -> Iterator[bytes]:
    with open_() as file:
        while chunk := file.read(files.CHUNK):
            yield chunk


def _directory_size(path: Path) -> int:
    """How long the zip's list of entries says it is: zipfile reads all of it at once. A zip in the format for more
    than 65535 entries or 4 GB says 0xffffffff here, which is too long too."""
    with path.open("rb") as file:
        length = file.seek(0, 2)
        # The longer format's locator (20 bytes), the record (22), and the longest comment after it.
        file.seek(max(0, length - 20 - 22 - 65535))
        tail = file.read()
    # As zipfile looks for it: at the very end, or else the last one before a comment.
    at = len(tail) - 22 if tail[-22:-18] == _END_OF_ZIP and tail.endswith(b"\0\0") else tail.rfind(_END_OF_ZIP)
    if at < 0 or len(tail) < at + 22:
        raise NotStep
    if b"PK\x06\x07" in tail[max(0, at - 20):at]:   # the longer format's own list, whatever this one says
        raise NotStep
    return int.from_bytes(tail[at + 12:at + 16], "little")
