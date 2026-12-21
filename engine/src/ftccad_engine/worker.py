"""One-shot engine process: say ready, handle one JSON request line, reply, exit.

Some requests (convert, export_robot) send {"stage": name} lines before the reply, as each stage starts.

The design source is untrusted and may print, write to descriptor 1, replace
sys.stdout or exit. So before anything else is imported, descriptor 1 is
duplicated for replies and then pointed at stderr: nothing the design does
can reach the reply stream.
"""
import io
import json
import math
import os
import sys
import traceback

INTERNAL_MESSAGE = "The CAD engine hit an unexpected problem."


def _error(kind: str, message: str, line: int | None = None) -> dict:
    return {"ok": False, "error": {"kind": kind, "message": message, "line": line}}


def _log(text: str) -> None:
    """Details for stderr. Never raises, even if the design closed sys.stderr."""
    try:
        os.write(2, text.encode("utf-8", "backslashreplace"))
    except Exception:
        pass


def _log_traceback() -> None:
    _log(traceback.format_exc())


def _flush_output() -> None:
    """Hand over what the design printed. It may have closed, replaced or deleted these streams."""
    for name in ("stdout", "__stdout__", "stderr", "__stderr__"):
        try:
            getattr(sys, name).flush()
        except BaseException:  # the design's own stream can raise anything
            pass


def _send(stream, reply: dict) -> None:
    try:
        text = json.dumps(reply, ensure_ascii=False, allow_nan=False)
    except ValueError:  # NaN or Infinity somewhere in the reply
        _log("The reply contained NaN or Infinity and was replaced.\n")
        text = json.dumps(_error("internal", INTERNAL_MESSAGE))
    stream.write(text + "\n")
    stream.flush()


_FIELDS = {  # the fields each op needs
    "run": ("source", "sizes", "out_dir"),
    "export_step": ("source", "sizes", "path"),
    "convert": ("step", "out_dir"),
    "export_robot": ("name", "path", "items"),
}
_ITEM_SOURCE = {"file": "copy", "subsystem": "step"}  # the field that names each kind of item's source


def _is_item(item) -> bool:
    """An export_robot item: {"kind", "name", "copy" or "step", "at": [x, y, z], "turn": [a, b, c]}."""
    if not isinstance(item, dict) or item.get("kind") not in _ITEM_SOURCE:
        return False
    return (
        all(isinstance(item.get(name), str) for name in ("name", _ITEM_SOURCE[item["kind"]]))
        and all(_is_three_numbers(item.get(name)) for name in ("at", "turn"))
    )


def _is_three_numbers(value) -> bool:
    return isinstance(value, list) and len(value) == 3 and all(map(_is_number, value))


def _is_number(value) -> bool:
    """A finite number that fits a float (JSON allows NaN, Infinity and any length of integer)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _parse(line: str) -> dict:
    """The request as a dict, or a FormatError."""
    try:
        request = json.loads(line)
    except (ValueError, RecursionError):
        raise _Format("The request is not valid JSON.") from None
    if not isinstance(request, dict):
        raise _Format("The request must be a JSON object.")
    op = request.get("op")
    fields = _FIELDS.get(op) if isinstance(op, str) else None
    if fields is None:
        raise _Format("Unknown request: op must be 'run', 'export_step', 'convert' or 'export_robot'.")
    for name in fields:
        if name == "sizes":
            if name not in request or not (request[name] is None or isinstance(request[name], dict)):
                raise _Format("The request field 'sizes' must be an object or null.")
        elif name == "items":
            if not isinstance(request.get(name), list) or not all(map(_is_item, request[name])):
                raise _Format("The request field 'items' must be a list of items.")
        elif not isinstance(request.get(name), str):
            raise _Format(f"The request field {name!r} must be text.")
    if op == "run" and not isinstance(request.get("with_step", False), bool):
        raise _Format("The request field 'with_step' must be true or false.")
    return request


class _Format(Exception):
    pass


class _Export(Exception):
    pass


def _handle(request: dict, stage=lambda _name: None) -> dict:
    """The reply to a parsed request. stage(name) tells the app which stage a long request is in."""
    from . import convert as convert_mod, design as design_mod, export_robot as export_robot_mod
    from . import measure as measure_mod
    from build123d import export_gltf, export_step

    if request["op"] == "convert":
        return {"ok": True, "report": convert_mod.convert(request["step"], request["out_dir"], stage)}
    if request["op"] == "export_robot":
        export_robot_mod.export_robot(request["name"], request["items"], request["path"], stage)
        return {"ok": True}
    design = design_mod.build_design(request["source"], request["sizes"])
    compound = design_mod.to_compound(design)
    if request["op"] == "export_step":
        path = request["path"]
        _write(export_step, compound, path)
        return {"ok": True, "path": path}
    if request.get("with_step"):
        # Before anything meshes the shapes, so that the file is the one export_step writes.
        _write(export_step, compound, os.path.join(request["out_dir"], "model.step"))
    report = measure_mod.measure(design)
    glb = os.path.join(request["out_dir"], "model.glb")
    _write(
        lambda shape, path: export_gltf(shape, path, binary=True, linear_deflection=0.1, angular_deflection=0.3),
        compound,
        glb,
    )
    return {"ok": True, "report": report, "glb": glb}


def _write(export, shape, path: str) -> None:
    try:
        written = export(shape, path)
    except Exception:
        _log_traceback()
        raise _Export from None
    if not written:
        raise _Export


def main() -> int:
    reply_fd = os.dup(1)
    os.dup2(2, 1)
    # Design prints must not fail on odd characters, and each line goes out at once, so that the
    # log also has the output of a design that is stopped.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace", line_buffering=True)
    reply = open(reply_fd, "w", encoding="utf-8", errors="replace", newline="\n")
    requests = io.TextIOWrapper(os.fdopen(os.dup(0), "rb"), encoding="utf-8", newline=None)

    from build123d import Box  # noqa: F401  (pay the slow import before saying ready)
    from . import design as design_mod, measure as measure_mod  # noqa: F401
    from . import assembly as assembly_mod, convert as convert_mod, export_robot as export_robot_mod  # noqa: F401

    _send(reply, {"ready": True})
    try:
        line = requests.readline()
    except UnicodeDecodeError:
        line = "\xff"  # not JSON: reported as a format error below
    if line == "":
        return 0  # the app closed an unused worker
    try:
        result = _handle(_parse(line), lambda name: _send(reply, {"stage": name}))
    except _Format as error:
        result = _error("format", str(error))
    except _Export:
        result = _error("export", "The file could not be saved.")
    except design_mod.DesignError as error:
        result = _error(error.kind, error.message, error.line)
    except assembly_mod.ImportProblem as error:
        result = _error(error.kind, error.message)
    except BaseException as error:  # design code can raise anything, even KeyboardInterrupt
        _log_traceback()
        if isinstance(error, OSError) and assembly_mod.is_out_of_space(error):
            result = _error("space", assembly_mod.NO_SPACE)  # a full disk, wherever it was met
        else:
            result = _error("internal", INTERNAL_MESSAGE)
    _flush_output()  # first, because the app ends this process when it has the reply
    _send(reply, result)
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except BaseException:
        _log_traceback()
    finally:
        _flush_output()
        os._exit(code)  # a leftover design thread or atexit hook must not keep us alive or print
