"""The CAD file in what the user gave: the file itself, or the one inside a zip or gzip.

A zip comes from anywhere, so nothing in it is believed: it is not asked for its sizes but stopped when it grows
too large, its names are only shown and never used as paths, and a zip inside a zip stays closed.
"""
from __future__ import annotations

import gzip
import lzma
import os
import re
import struct
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass

from .assembly import ImportProblem, damaged
from .kinds import START_BYTES, kind_of, split_mark

MAX_BYTES = 500_000_000  # the largest CAD file, as app/src-tauri/src/files.rs
MAX_ENTRIES = 1000
MAX_LIST_BYTES = 4 * 1024 * 1024  # of a zip's list of files, which Python reads at once
MAX_GROWTH = 200  # times the packed size; STEP and text STL grow 5 to 20 times
SMALL = 4 * 1024 * 1024  # what may grow more than that: too little to harm
_CHUNK = 1024 * 1024
_NAMES_SHOWN = 3

_BOMB = "This file unpacks to far more than a CAD file would. The app won't open it."
_LOCKED = "This zip is locked with a password. Unpack it and drop the CAD file."
NOT_CAD = "This isn't a CAD file the app can read."
_ENDING = re.compile(r"\.[a-z0-9]{1,8}$")


@dataclass
class Source:
    """A CAD file ready to be read. unit: what the user picked for a file without units ("mm", "in", "m").

    beside: the names of the other files in its zip. The window knows which of them are CAD files, and says that they
    were left out.
    """

    kind: str  # a key of kinds.NAMES
    path: str
    unit: str | None
    beside: list[str]


def open_source(path: str, out_dir: str) -> Source:
    """The CAD file in the file at path, unpacked into out_dir if it has to be. Raises ImportProblem."""
    unpacked = os.path.join(out_dir, "unpacked")
    with open(path, "rb") as file:
        unit, mark_bytes = split_mark(file.read(64))
        if mark_bytes:
            # The readers want a file that begins where the format does.
            file.seek(mark_bytes)
            path = os.path.join(out_dir, "unmarked")
            with open(path, "wb") as out:
                while chunk := file.read(_CHUNK):
                    out.write(chunk)
    kind, beside = _kind(path), []
    if kind == "zip":
        kind, path, beside = _from_zip(path, unpacked)
    elif kind == "gzip":
        kind, path = _from_gzip(path, unpacked), unpacked
    if kind is None:
        raise ImportProblem("not_cad", NOT_CAD)
    return Source(kind, path, unit, beside)


def _kind(path: str) -> str | None:
    with open(path, "rb") as file:
        return kind_of(file.read(START_BYTES), os.path.getsize(path))


def _from_gzip(path: str, unpacked: str) -> str:
    try:
        with gzip.open(path, "rb") as file:
            _copy(file.read, unpacked, os.path.getsize(path))
    except (OSError, EOFError, zlib.error) as error:
        if isinstance(error, OSError) and error.errno is not None:
            raise  # the disk, not the file
        raise damaged("zip") from None
    kind = _kind(unpacked)
    if kind in (None, "zip", "gzip"):
        raise ImportProblem("zip", "The app can't read what is in this file.")
    return kind


def _from_zip(path: str, unpacked: str) -> tuple[str, str, list[str]]:
    """The kind and the path of the one CAD file in a zip, and what else is in it; a 3MF file is a zip itself."""
    _check_list(path)
    try:
        with zipfile.ZipFile(path) as file:
            entries = [entry for entry in file.infolist() if not entry.is_dir()]
            if _is_3mf(entries):
                _check_growth(sum(entry.file_size for entry in entries), os.path.getsize(path))
                return "3mf", path, []
            found = [(entry, kind) for entry in entries if not _is_hidden(entry) and (kind := _kind_in(file, entry))]
            if len(found) != 1:
                raise ImportProblem("zip", _several([entry for entry, _ in found]) if found else _none(entries))
            entry, kind = found[0]
            beside = [_shown(other) for other in entries if other is not entry and not _is_hidden(other)]
            with file.open(entry) as inner:
                _copy(inner.read, unpacked, entry.compress_size)
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, OSError, EOFError, NotImplementedError, struct.error,
            UnicodeError) as error:
        if isinstance(error, OSError) and error.errno is not None:
            raise  # the disk, not the file: bz2 has only an OSError without a number for its own
        raise damaged("zip") from None
    if kind == "zip":  # its name said 3MF
        _check_list(unpacked)
        try:
            with zipfile.ZipFile(unpacked) as file:
                if not _is_3mf(file.infolist()):
                    raise ImportProblem("zip", _none(entries))
                _check_growth(sum(entry.file_size for entry in file.infolist()), os.path.getsize(unpacked))
        except zipfile.BadZipFile:
            raise damaged("zip") from None
        kind = "3mf"
    return kind, unpacked, beside


def _check_list(path: str) -> None:
    """Refuses a list of files too long to read: ZipFile takes all of it into memory, whatever it says."""
    with open(path, "rb") as file:
        size = file.seek(0, os.SEEK_END)
        file.seek(max(0, size - 65_557))  # the end record, and the longest comment after it
        tail = file.read()
    at = tail.rfind(b"PK\x05\x06")
    if at < 0 or len(tail) < at + 22:
        raise damaged("zip")
    entries, list_bytes = struct.unpack_from("<HI", tail, at + 10)
    if entries > MAX_ENTRIES or list_bytes > MAX_LIST_BYTES:
        raise ImportProblem("zip", f"This zip holds more than {MAX_ENTRIES:,} files. Unpack it and drop the CAD file.")


def _is_3mf(entries: list[zipfile.ZipInfo]) -> bool:
    names = {entry.filename.lstrip("/").lower() for entry in entries}
    return "[content_types].xml" in names and any(name.endswith(".model") for name in names)


def _is_hidden(entry: zipfile.ZipInfo) -> bool:
    """What a Mac adds beside each file, and other hidden files."""
    return entry.filename.startswith("__MACOSX/") or _base(entry).startswith(".")


def _kind_in(file: zipfile.ZipFile, entry: zipfile.ZipInfo) -> str | None:
    if entry.flag_bits & 1:
        raise ImportProblem("zip", _LOCKED)
    with file.open(entry) as inner:
        kind = kind_of(inner.read(START_BYTES), entry.file_size)
    if kind in ("zip", "gzip"):
        return "zip" if _base(entry).lower().endswith(".3mf") else None
    return kind


def _copy(read: Callable[[int], bytes], to: str, packed: int) -> None:
    """At most MAX_BYTES, and no more than a CAD file grows from packed bytes."""
    copied = 0
    with open(to, "wb") as out:
        while chunk := read(_CHUNK):
            copied += len(chunk)
            _check_growth(copied, packed)
            if copied > MAX_BYTES:
                raise ImportProblem("too_big", "The CAD file in this zip is over 500 MB, the largest the app takes.")
            out.write(chunk)


def _check_growth(size: int, packed: int) -> None:
    if size > SMALL and size > MAX_GROWTH * packed:
        raise ImportProblem("zip", _BOMB)


def _base(entry: zipfile.ZipInfo) -> str:
    return re.split(r"[/\\]", entry.filename)[-1]


def _shown(entry: zipfile.ZipInfo) -> str:
    """Its name for the user. A long one keeps its ending."""
    name = "".join(c if c.isprintable() else "?" for c in _base(entry))
    return name if len(name) <= 60 else f"{name[:49]}…{name[-10:]}"


def _several(entries: list[zipfile.ZipInfo]) -> str:
    names = [_shown(entry) for entry in entries]
    more = f" and {len(names) - _NAMES_SHOWN} more" if len(names) > _NAMES_SHOWN else ""
    return (f"This zip holds {len(names)} CAD files: {', '.join(names[:_NAMES_SHOWN])}{more}. "
            "Unpack it and drop the ones you want.")


def _none(entries: list[zipfile.ZipInfo]) -> str:
    if not entries:
        return "This zip is empty."
    endings = sorted({match[0] for entry in entries if (match := _ENDING.search(_base(entry).lower()))})[:_NAMES_SHOWN]
    if not endings:
        return "The app can't read any file in this zip."
    listed = endings[0] if len(endings) == 1 else f"{', '.join(endings[:-1])} and {endings[-1]}"
    return (f"The app can't read any file in this zip. It holds {listed} files. "
            "Export a STEP file from the program they come from.")
