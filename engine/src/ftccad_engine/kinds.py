"""What kind of CAD file some bytes are, told by the content alone.

Another laptop gets a robot's files from the server as bytes without a name, so an ending can't decide.
app/src-tauri/src/kinds.rs has the same rules, to refuse a wrong file at once; the engine needs them for what is
inside a zip. protocol/fixtures/cad/kinds.json pins both.
"""
from __future__ import annotations

import re
import struct

START_BYTES = 64 * 1024
"""How much of a file's start kind_of needs."""

NAMES = {
    "step": "STEP", "iges": "IGES", "brep": "BREP", "stl": "STL", "obj": "OBJ", "3mf": "3MF", "glb": "glTF",
}
"""The kinds of CAD file the engine reads, as the user knows them. (A zip holds one of them; 3MF is a zip itself.)"""
MESHES = frozenset({"stl", "obj", "3mf", "glb"})

MM_PER_UNIT = {"mm": 1.0, "in": 25.4, "m": 1000.0}
_MARK = re.compile(rb"FTCCAD-UNITS (mm|in|m)\n")

_IGES_START = re.compile(rb"[^\r\n]{72}S[ 0]{6}1\r?\n")
_BREP_START = re.compile(rb"(DBRep_DrawableShape\s*)?\s*(Open )?CASCADE Topology V\d")
_TEXT_STL_START = re.compile(rb"\s*solid\b[^\n]*\n\s*(facet\s+normal|endsolid)\b", re.IGNORECASE)
_NUMBER = rb"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_OBJ_CORNER = re.compile(rb"v(?:[ \t]+" + _NUMBER + rb"){3}(?:[ \t]|$)")
_OBJ_WORDS = frozenset(
    b"v vt vn vp f l p o g s mg mtllib usemtl usemap maplib bevel c_interp d_interp lod shadow_obj trace_obj".split()
)
_STL_HEAD = 84  # 80 bytes of anything, then the number of triangles
_STL_TRIANGLE = 50


def split_mark(start: bytes) -> tuple[str | None, int]:
    """The units the user picked for the file that begins with start, and how many bytes say so.

    A file without units (STL, OBJ) is read as millimetres. When the user picks inches, the app makes a new file:
    one line of its own, then the old file's bytes. So the choice has its own SHA-256, and every laptop that gets
    the file reads it the same way.
    """
    mark = _MARK.match(start)
    return (mark[1].decode(), mark.end()) if mark else (None, 0)


def kind_of(start: bytes, size: int) -> str | None:
    """The kind of a file of size bytes that begins with start (START_BYTES of it, or all): a key of NAMES,
    "zip", "gzip", or None."""
    if start.startswith(b"ISO-10303-21;"):
        return "step"
    if start.startswith(b"glTF"):
        return "glb" if start[4:8] == struct.pack("<I", 2) else None
    if start.startswith(b"PK\x03\x04"):
        return "zip"
    if start.startswith(b"\x1f\x8b"):
        return "gzip"
    if _IGES_START.match(start):
        return "iges"
    if _BREP_START.match(start):
        return "brep"
    if len(start) >= _STL_HEAD and size == _STL_HEAD + _STL_TRIANGLE * struct.unpack_from("<I", start, 80)[0]:
        return "stl"
    if _TEXT_STL_START.match(start):
        return "stl"
    return "obj" if _is_obj(start, size) else None


def _is_obj(start: bytes, size: int) -> bool:
    """Only lines that OBJ has, with a corner among them: OBJ has no first line of its own."""
    lines = start.splitlines()
    if size > len(start):
        lines = lines[:-1]  # cut in the middle
    has_corner = False
    for line in lines:
        line = line.strip()
        if not line or line.startswith(b"#"):
            continue
        if line.split(None, 1)[0] not in _OBJ_WORDS:
            return False
        has_corner = has_corner or _OBJ_CORNER.match(line) is not None
    return has_corner
