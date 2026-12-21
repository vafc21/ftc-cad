"""A robot project's version: a list of placed items, not build123d code (import design section 5). Checked here
before it is kept, against the exact shape the app writes; the shared fixture protocol/fixtures/robot/docs.json
pins it for both sides.

    {"robot": 1, "items": [
      {"id": <uuid>, "kind": "file", "file": <sha256>, "name": ..., "at": [x, y, z], "turn": [a, b, c]},
      {"id": <uuid>, "kind": "subsystem", "project": <id>, "version": <n>, "name": ..., "at": [...], "turn": [...]}]}
"""
from __future__ import annotations

import json
import re
import uuid

EMPTY_ROBOT = '{"robot": 1, "items": []}'   # a new robot project's first version, exactly

UNREADABLE = "The server can't read this robot list. Update the app."

MAX_ITEMS = 200
MAX_NAME = 100     # characters: code points, as the app counts them too
MAX_AT = 10_000    # mm, either way
MAX_TURN = 360     # degrees, either way

_SHA256 = re.compile("[0-9a-f]{64}")
_KEYS = {
    "file": {"id", "kind", "file", "name", "at", "turn"},
    "subsystem": {"id", "kind", "project", "version", "name", "at", "turn"},
}


class BadRobot(ValueError):
    """A version of a robot project that is not a robot list this server knows. Always the same sentence: an app
    that writes another shape is older or newer than the server."""

    def __init__(self):
        super().__init__(UNREADABLE)


def check_robot(source: str) -> dict:
    """The list in `source`, if it has exactly the shape above. Raises BadRobot."""
    try:
        doc = json.loads(source, parse_constant=_refuse)   # NaN, Infinity, -Infinity
    except (ValueError, RecursionError):   # JSONDecodeError, too many digits, too deep
        raise BadRobot() from None
    _need(isinstance(doc, dict) and doc.keys() == {"robot", "items"})
    _need(_is_int(doc["robot"]) and doc["robot"] == 1)
    items = doc["items"]
    _need(isinstance(items, list) and len(items) <= MAX_ITEMS)
    ids = set()
    for item in items:
        kind = item.get("kind") if isinstance(item, dict) else None
        _need(isinstance(kind, str) and kind in _KEYS and item.keys() == _KEYS[kind])   # str first: a list can't be looked up
        _need(_is_uuid(item["id"]) and item["id"] not in ids)
        ids.add(item["id"])
        if item["kind"] == "file":
            _need(isinstance(item["file"], str) and _SHA256.fullmatch(item["file"]) is not None)
        else:
            _need(isinstance(item["project"], str) and item["project"] != "")
            _need(_is_int(item["version"]) and item["version"] >= 1)
        _need(isinstance(item["name"], str) and 1 <= len(item["name"]) <= MAX_NAME)
        _need(_numbers(item["at"], MAX_AT) and _numbers(item["turn"], MAX_TURN))
    return doc


def files_of(doc: dict) -> list[str]:
    """The SHA-256 of every STEP file the list places, each once, in list order."""
    return list(dict.fromkeys(item["file"] for item in doc["items"] if item["kind"] == "file"))


def subsystems_of(doc: dict) -> list[tuple[str, int]]:
    """(project, version) of every subsystem version the list places, each once, in list order."""
    return list(dict.fromkeys((item["project"], item["version"]) for item in doc["items"]
                              if item["kind"] == "subsystem"))


def _refuse(constant: str):
    raise ValueError(constant)


def _need(ok: bool) -> None:
    if not ok:
        raise BadRobot()


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_uuid(value) -> bool:
    """A UUID written exactly as Python and the app write one: lower case, with its dashes, nothing around it."""
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _numbers(value, limit: int) -> bool:
    """Three numbers, each from -limit to limit (so never infinite or NaN). true and false are not numbers."""
    return (isinstance(value, list) and len(value) == 3
            and all(isinstance(n, (int, float)) and not isinstance(n, bool) and -limit <= n <= limit for n in value))
