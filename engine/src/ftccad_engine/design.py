"""Run a design file (Python source using build123d) and turn it into shapes."""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Literal

from build123d import Compound, Shape

DESIGN_FILENAME = "<design>"
Kind = Literal["syntax", "format", "build", "empty", "invalid"]


class DesignError(Exception):
    """A problem with a design, worded for a student and for an AI."""

    def __init__(self, kind: Kind, message: str, line: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.line = line


@dataclass
class Design:
    sizes: dict[str, float]
    parts: dict[str, Shape]
    connections: list[dict]
    poses: dict[str, dict]


def _design_line(tb) -> int | None:
    """Line of the innermost traceback frame that is in the design source."""
    line = None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == DESIGN_FILENAME:
            line = tb.tb_lineno
        tb = tb.tb_next
    return line


def _describe(error: BaseException) -> str:
    if isinstance(error, KeyError) and error.args:
        return f"The name {error.args[0]!r} was not found."
    if isinstance(error, SystemExit):
        return "The design tried to stop the program."
    if isinstance(error, RecursionError):
        return "The design repeats itself too deeply (RecursionError)."
    text = " ".join(str(error).split())
    text = f"{type(error).__name__}: {text}" if text else type(error).__name__
    return text if len(text) <= 200 else text[:197] + "..."


def _run(fn, *args):
    """Call design code; anything it raises (but Ctrl-C) becomes a build error."""
    try:
        return fn(*args)
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # design code can raise anything
        raise DesignError("build", _describe(error), _design_line(error.__traceback__)) from None


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _compile(source: str):
    try:
        return compile(source, DESIGN_FILENAME, "exec")
    except SyntaxError as error:
        raise DesignError("syntax", f"Syntax error: {error.msg}.", error.lineno) from None
    except (ValueError, RecursionError, MemoryError) as error:
        raise DesignError("syntax", "The design file cannot be read as Python.") from None


def _read_sizes(namespace: dict) -> dict[str, float]:
    sizes = namespace["SIZES"]
    if not isinstance(sizes, dict):
        raise DesignError("format", "SIZES must be a dict of name to number.")
    for name, value in sizes.items():
        if not isinstance(name, str) or not _is_number(value):
            raise DesignError("format", f"SIZES entry {name!r} must be a number.")
    return {name: float(value) for name, value in sizes.items()}


def _check_layout(namespace: dict) -> None:
    for name in ("SIZES", "CONNECTIONS", "POSES", "build"):
        if name not in namespace:
            raise DesignError("format", f"The design file needs {name}.")
    if not callable(namespace["build"]):
        raise DesignError("format", "build must be a function: def build(s).")
    connections = namespace["CONNECTIONS"]
    if not isinstance(connections, list) or not all(isinstance(c, dict) for c in connections):
        raise DesignError("format", "CONNECTIONS must be a list of dicts.")
    poses = namespace["POSES"]
    if not isinstance(poses, dict) or not all(isinstance(p, dict) for p in poses.values()):
        raise DesignError("format", "POSES must be a dict of pose name to a dict.")
    for pose in poses:
        if not isinstance(pose, str):
            raise DesignError("format", f"POSES entry {pose!r} must have a text name.")
    for pose in ("start", "extended"):
        if pose not in poses:
            raise DesignError("format", f"POSES must contain {pose!r}.")


def _apply_overrides(sizes: dict[str, float], overrides: dict[str, float] | None) -> dict[str, float]:
    sizes = dict(sizes)
    for name, value in (overrides or {}).items():
        if name not in sizes:
            raise DesignError("format", f"Unknown size {name!r}. Sizes are: {', '.join(sizes) or 'none'}.")
        if not _is_number(value):
            raise DesignError("format", f"Size {name!r} must be a number.")
        sizes[name] = float(value)
    return sizes


def _check_parts(built) -> dict[str, Shape]:
    if not isinstance(built, dict) or not all(
        isinstance(name, str) and isinstance(shape, Shape) for name, shape in built.items()
    ):
        raise DesignError("format", "build must return a dict of part name to shape.")
    if not built:
        raise DesignError("empty", "The design has no parts.")
    for name, shape in built.items():
        if not shape.is_valid:
            raise DesignError("invalid", f"Part {name!r} is not valid geometry.")
        if not shape.volume > 0:
            raise DesignError("empty", f"Part {name!r} has no volume.")
    return dict(built)


def build_design(source: str, sizes: dict[str, float] | None = None) -> Design:
    """Run design source and return its parts. `sizes` overrides SIZES entries."""
    code = _compile(source)
    namespace: dict = {"__name__": "design"}
    _run(exec, code, namespace)
    _check_layout(namespace)
    effective = _apply_overrides(_read_sizes(namespace), sizes)
    built = _run(namespace["build"], dict(effective))
    parts = _check_parts(built)
    poses = {name: dict(pose) for name, pose in namespace["POSES"].items()}
    return Design(effective, parts, list(namespace["CONNECTIONS"]), poses)


def to_compound(design: Design) -> Compound:
    """All parts in one compound; each child is labelled with its part name."""
    children = []
    for name, shape in design.parts.items():
        child = copy.copy(shape)
        child.label = name
        children.append(child)
    return Compound(children=children)
