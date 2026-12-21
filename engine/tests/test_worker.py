import json
import math
import os
import struct
import subprocess
import sys
import threading

import pytest
from build123d import import_step

from designs import PLATE

TIMEOUT = 120  # the first build123d import is slow


class Worker:
    """The real worker process, talked to over pipes."""

    def __init__(self, env_extra=None):
        env = {**os.environ, **(env_extra or {})}
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "ftccad_engine.worker"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
        )
        # A hung worker is killed, which ends every blocked read and fails the test.
        self.watchdog = threading.Timer(TIMEOUT, self.proc.kill)
        self.watchdog.daemon = True
        self.watchdog.start()

    def read_line(self) -> bytes:
        return self.proc.stdout.readline()

    def send_raw(self, data: bytes) -> None:
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def request(self, payload) -> dict:
        """Wait for ready, send one request, return the one reply line decoded."""
        assert json.loads(self.read_line()) == {"ready": True}
        self.send_raw(json.dumps(payload).encode("utf-8") + b"\n")
        return self.finish()

    def request_with_stages(self, payload) -> tuple[list[str], dict]:
        """Like request, for ops that send {"stage": ...} lines before their one reply."""
        assert json.loads(self.read_line()) == {"ready": True}
        self.send_raw(json.dumps(payload).encode("utf-8") + b"\n")
        stages = []
        while set(message := json.loads(line := self.read_line())) == {"stage"}:
            assert line.endswith(b"\n") and not line.endswith(b"\r\n")
            stages.append(message["stage"])
        return stages, self.finish(line)

    def finish(self, line: bytes | None = None) -> dict:
        """The reply (read here unless given), then nothing more on the stream and a clean exit."""
        if line is None:
            line = self.read_line()
        rest = self.proc.stdout.read()
        assert rest == b"", f"extra bytes on the reply stream: {rest!r}"
        assert line.endswith(b"\n") and not line.endswith(b"\r\n")
        self.proc.wait(timeout=TIMEOUT)
        self.stderr = self.proc.stderr.read().decode("utf-8", "replace")
        assert self.proc.returncode == 0
        return json.loads(line.decode("utf-8"))

    def close(self):
        self.watchdog.cancel()
        if self.proc.poll() is None:
            self.proc.kill()
        for stream in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            stream.close()
        self.proc.wait()


@pytest.fixture
def worker():
    made = []

    def make(**kwargs):
        w = Worker(**kwargs)
        made.append(w)
        return w

    yield make
    for w in made:
        w.close()


def run_request(source, out_dir, sizes=None):
    return {"op": "run", "source": source, "sizes": sizes, "out_dir": str(out_dir)}


def glb_node_names(path) -> list[str]:
    data = path.read_bytes()
    magic, version, _ = struct.unpack("<4sII", data[:12])
    assert magic == b"glTF"
    length, kind = struct.unpack("<I4s", data[12:20])
    assert kind == b"JSON"
    return [n.get("name") for n in json.loads(data[20:20 + length])["nodes"]]


def glb_json(path) -> dict:
    data = path.read_bytes()
    length = struct.unpack("<I", data[12:16])[0]
    return json.loads(data[20:20 + length])


def test_run_writes_glb_and_report(worker, tmp_path):
    reply = worker().request(run_request(PLATE, tmp_path))
    assert reply["ok"] is True
    assert reply["report"]["total_size"] == [60, 40, 6]
    assert reply["report"]["parts"][0]["name"] == "plate"
    assert reply["glb"] == os.path.join(str(tmp_path), "model.glb")
    assert "plate" in glb_node_names(tmp_path / "model.glb")


ODD_BUT_HONEST = '''from build123d import *
from enum import Enum
import numpy as np
class Name(str, Enum):
    ARM = "arm"
SIZES = {"width": 60, "angle": -0.0, "big": 1e300, Name.ARM: np.float64(2.5)}
CONNECTIONS = [{}, {"a": Name.ARM, "b": object()}]
POSES = {"start": {}, "extended": {1: object()}, Name.ARM: {}}
def build(s):
    plate = Box(s["width"], 40, 6) - Cylinder(2.5, 20)
    loose = Compound(children=[Box(1, 1, 1), Pos(50, 0, 0) * Sphere(2)])
    return {Name.ARM: plate, "loose é": loose, "": Pos(0, 0, 50) * Box(1e-3, 1e-3, 1e-3)}
'''


def test_every_field_of_an_honest_report_has_the_type_the_app_expects(worker, tmp_path):
    """The app (app/src-tauri/src/engine.rs) refuses the whole report if one type is wrong."""
    reply = worker().request(run_request(ODD_BUT_HONEST, tmp_path))
    assert reply["ok"] is True, reply
    report = reply["report"]

    def number(value):
        return type(value) in (int, float) and math.isfinite(value)

    def vector(value):
        return len(value) == 3 and all(map(number, value))

    assert set(report) == {"sizes", "total_size", "parts", "holes", "poses", "connections"}
    assert all(number(value) for value in report["sizes"].values())
    assert list(report["sizes"])[-1] == "arm"
    assert vector(report["total_size"])
    assert [part["name"] for part in report["parts"]] == ["arm", "loose é", ""]
    for part in report["parts"]:
        assert vector(part["size"]) and number(part["volume"]) and type(part["valid"]) is bool
    assert report["holes"]
    for hole in report["holes"]:
        assert type(hole["part"]) is str and number(hole["diameter"]) and number(hole["depth"])
        assert vector(hole["center"]) and vector(hole["axis"])
    assert report["poses"] == ["start", "extended", "arm"]
    assert report["connections"] == 2


@pytest.mark.parametrize("source", [
    "", "\n\n  x = 1", "x = (", "x = '", "def f(:\n", "x = 1\n\ty = 2", "\0", "(" * 300, "\\",
    "return 1", "x = 08", "f'{a b}'", "def f():\n", "nonlocal x", "# coding: nope\nx = (",
])
def test_the_line_of_a_syntax_error_is_a_line_number_or_nothing(worker, tmp_path, source):
    error = worker().request(run_request(source, tmp_path))["error"]
    assert error["line"] is None or (type(error["line"]) is int and error["line"] >= 0), error


def test_run_applies_size_overrides(worker, tmp_path):
    reply = worker().request(run_request(PLATE, tmp_path, {"width": 80}))
    assert reply["report"]["total_size"] == [80, 40, 6]


def test_export_step_reopens_with_same_size(worker, tmp_path):
    path = tmp_path / "plate.step"
    reply = worker().request({"op": "export_step", "source": PLATE, "sizes": None, "path": str(path)})
    assert reply == {"ok": True, "path": str(path)}
    size = import_step(str(path)).bounding_box().size
    assert (round(size.X, 3), round(size.Y, 3), round(size.Z, 3)) == (60, 40, 6)


def test_run_with_step_writes_model_step_too(worker, tmp_path):
    reply = worker().request({**run_request(PLATE, tmp_path), "with_step": True})
    assert reply["ok"] is True and (tmp_path / "model.glb").exists()
    size = import_step(str(tmp_path / "model.step")).bounding_box().size
    assert (round(size.X, 3), round(size.Y, 3), round(size.Z, 3)) == (60, 40, 6)


def test_run_without_with_step_writes_no_step(worker, tmp_path):
    assert worker().request(run_request(PLATE, tmp_path))["ok"] is True
    assert not (tmp_path / "model.step").exists()


def test_print_in_design_does_not_break_reply(worker, tmp_path):
    source = PLATE + '\nprint("hi")\nimport os\nos.write(1, b"x")\nimport sys\nsys.stdout.write("y")\n'
    reply = worker().request(run_request(source, tmp_path))
    assert reply["ok"] is True


def test_what_a_design_prints_is_in_the_log_when_the_reply_arrives(worker, tmp_path):
    # The app ends the worker as soon as it has the reply, so later output would be lost.
    source = PLATE + '\nprint("no line end", end="")\n'
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    w.send_raw(json.dumps(run_request(source, tmp_path)).encode() + b"\n")
    assert json.loads(w.read_line())["ok"] is True
    w.proc.kill()
    assert b"no line end" in w.proc.stderr.read()


def test_what_a_design_prints_is_in_the_log_when_it_is_stopped(worker, tmp_path):
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    source = PLATE + '\nprint("before the loop")\nwhile True: pass\n'
    w.send_raw(json.dumps(run_request(source, tmp_path)).encode() + b"\n")
    assert b"before the loop" in w.proc.stderr.readline()


def test_design_that_closes_its_output_still_gets_a_reply(worker, tmp_path):
    reply = worker().request(run_request(PLATE + "\nimport sys\nsys.stdout.close()\n", tmp_path))
    assert reply["ok"] is True


@pytest.mark.parametrize("error", ["SystemExit", "KeyboardInterrupt", "ValueError"])
def test_output_that_fails_when_flushed_still_gets_a_reply(worker, tmp_path, error):
    source = PLATE + f'''
import sys
class Output:
    def write(self, text): return len(text)
    def flush(self): raise {error}
sys.stdout = sys.stderr = Output()
'''
    reply = worker().request(run_request(source, tmp_path))
    assert reply["ok"] is True


@pytest.mark.parametrize("change", ["del sys.stdout", "del sys.stderr, sys.__stdout__", "sys.stdout = sys.stderr = None"])
def test_missing_output_still_gets_a_reply_and_the_rest_reaches_the_log(worker, tmp_path, change):
    source = PLATE + f'\nimport sys\nsys.__stderr__.write("to the log")\n{change}\n'
    w = worker()
    reply = w.request(run_request(source, tmp_path))
    assert reply["ok"] is True
    assert "to the log" in w.stderr


def test_design_cannot_hijack_stdout_or_leave_threads(worker, tmp_path):
    source = PLATE + '''
import atexit, os, sys, threading, time
sys.stdout = open(os.devnull, "w")
atexit.register(lambda: os.write(1, b"at exit\\n"))
def chatter():
    while True:
        os.write(1, b"tick\\n")
        print("tick")
        time.sleep(0.01)
threading.Thread(target=chatter).start()
'''
    reply = worker().request(run_request(source, tmp_path))
    assert reply["ok"] is True


def test_unicode_survives(worker, tmp_path):
    source = PLATE.replace('"plate"', '"plaque é 🤖"') + '\nprint("→ done ✓")\n'
    reply = worker(env_extra={"PYTHONIOENCODING": "cp1252"}).request(run_request(source, tmp_path))
    assert reply["ok"] is True
    assert reply["report"]["parts"][0]["name"] == "plaque é 🤖"
    assert "plaque é 🤖" in glb_node_names(tmp_path / "model.glb")


def test_design_calling_sys_exit_is_build_error(worker, tmp_path):
    source = PLATE.replace("def build(s):", "import sys\ndef build(s):\n    sys.exit(3)\n    pass\ndef unused(s):")
    reply = worker().request(run_request(source, tmp_path))
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "build"


def test_design_calling_os_exit_gives_one_readable_failure(worker, tmp_path):
    # os._exit cannot be caught; the app sees the process end with no reply.
    source = PLATE + "\nimport os\nos._exit(0)\n"
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    w.send_raw(json.dumps(run_request(source, tmp_path)).encode() + b"\n")
    assert w.read_line() == b""
    w.proc.wait(timeout=TIMEOUT)


def test_design_error_passes_kind_message_and_line(worker, tmp_path):
    reply = worker().request(run_request(PLATE.replace('s["width"]', 's["wdith"]'), tmp_path))
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "build"
    assert reply["error"]["line"] == 6
    assert "wdith" in reply["error"]["message"]


@pytest.mark.parametrize("line", [
    b"this is not json\n",
    b"\n",
    b"[1, 2]\n",
    b'{"op": "dance"}\n',
    b'{"op": "run", "source": "x"}\n',
    b'{"op": "run", "source": 5, "sizes": null, "out_dir": "x"}\n',
    b'{"op": "run", "source": "x", "sizes": [], "out_dir": "x"}\n',
    b'{"op": "export_step", "source": "x", "sizes": null}\n',
    b'{"op": "convert", "step": "x"}\n',
    b'{"op": "convert", "step": 5, "out_dir": "x"}\n',
    b'{"op": "run", "source": "x", "sizes": null, "out_dir": "x", "with_step": "yes"}\n',
    b'{"op": "export_robot", "name": "R", "path": "x"}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": {}}\n',
    b'{"op": "export_robot", "name": 5, "path": "x", "items": []}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [5]}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [{"kind": "part", "name": "A", "copy": "c", "at": [0, 0, 0], "turn": [0, 0, 0]}]}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [{"kind": "file", "name": "A", "step": "c", "at": [0, 0, 0], "turn": [0, 0, 0]}]}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [{"kind": "subsystem", "name": "A", "step": "c", "at": [0, 0], "turn": [0, 0, 0]}]}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [{"kind": "subsystem", "name": "A", "step": "c", "at": [0, 0, 0], "turn": [0, true, 0]}]}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [{"kind": "subsystem", "name": "A", "step": "c", "at": [0, 0, NaN], "turn": [0, 0, 0]}]}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [{"kind": "subsystem", "name": "A", "step": "c", "at": [0, 0, 1' + b"0" * 400 + b'], "turn": [0, 0, 0]}]}\n',
    b'{"op": "export_robot", "name": "R", "path": "x", "items": [{"kind": "subsystem", "name": null, "step": "c", "at": [0, 0, 0], "turn": [0, 0, 0]}]}\n',
    b"\xff\xfe\n",
    b'{"op": ["run"], "source": "x", "sizes": null, "out_dir": "x"}\n',
    b'{"op": {}, "source": "x", "sizes": null, "out_dir": "x"}\n',
    b"[" * 100000 + b"]" * 100000 + b"\n",
])
def test_bad_request_line_returns_error_kind_format(worker, line):
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    w.send_raw(line)
    reply = w.finish()
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "format"
    assert reply["error"]["line"] is None
    assert "Traceback" not in reply["error"]["message"]


def test_an_unknown_op_names_the_ops_there_are(worker):
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    w.send_raw(b'{"op": "dance"}\n')
    assert w.finish()["error"]["message"] == (
        "Unknown request: op must be 'run', 'export_step', 'convert' or 'export_robot'."
    )


def test_end_of_input_before_request_exits_quietly(worker):
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    w.proc.stdin.close()
    assert w.proc.stdout.read() == b""
    w.proc.wait(timeout=TIMEOUT)
    assert w.proc.returncode == 0


def test_nan_size_still_gives_one_valid_json_line(worker, tmp_path):
    source = PLATE.replace('"width": 60.0', '"width": float("nan")')
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    w.send_raw(json.dumps(run_request(source, tmp_path)).encode() + b"\n")
    line = w.read_line()
    assert b"NaN" not in line and b"Infinity" not in line
    reply = json.loads(line)
    assert reply["ok"] is False
    w.proc.wait(timeout=TIMEOUT)


def test_unwritable_path_is_export_error(worker, tmp_path):
    path = tmp_path / "missing_folder" / "plate.step"
    reply = worker().request({"op": "export_step", "source": PLATE, "sizes": None, "path": str(path)})
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "export"
    assert "Traceback" not in reply["error"]["message"]


def test_unwritable_out_dir_is_export_error(worker, tmp_path):
    reply = worker().request(run_request(PLATE, tmp_path / "missing_folder"))
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "export"


def test_unexpected_failure_is_internal_with_details_on_stderr_only(worker, tmp_path):
    # Design code that damages the engine (here: removes a function it needs).
    source = PLATE + "\nimport ftccad_engine.design as d\nd.to_compound = None\n"
    w = worker()
    reply = w.request(run_request(source, tmp_path))
    assert reply["ok"] is False
    assert reply["error"] == {"kind": "internal", "message": "The CAD engine hit an unexpected problem.", "line": None}
    assert "Traceback" in w.stderr


def bad_build(statement: str) -> str:
    return PLATE.replace('    return {"plate": plate}', f"    {statement}")


def test_lone_surrogate_in_error_message_still_gets_a_reply(worker, tmp_path):
    reply = worker().request(run_request(bad_build(r"raise ValueError('bad \ud83e')"), tmp_path))
    assert reply["ok"] is False
    assert reply["error"]["kind"] == "build"
    assert reply["error"]["message"].startswith("ValueError: bad")


def test_keyboard_interrupt_in_design_is_internal_error(worker, tmp_path):
    w = worker()
    reply = w.request(run_request(bad_build("raise KeyboardInterrupt"), tmp_path))
    assert reply["error"]["kind"] == "internal"
    assert "KeyboardInterrupt" in w.stderr


def test_closed_stderr_in_design_still_gets_a_reply(worker, tmp_path):
    source = PLATE + "\nimport sys\nsys.stderr.close()\nimport ftccad_engine.design as d\nd.to_compound = None\n"
    w = worker()
    reply = w.request(run_request(source, tmp_path))
    assert reply["error"]["kind"] == "internal"
    assert "Traceback" in w.stderr


def test_nan_in_reply_becomes_internal_error_with_details_on_stderr(worker, tmp_path):
    source = PLATE + (
        "\nimport ftccad_engine.measure as m\n"
        "m.measure = lambda design: {'x': float('nan')}\n"
    )
    w = worker()
    assert json.loads(w.read_line()) == {"ready": True}
    w.send_raw(json.dumps(run_request(source, tmp_path)).encode() + b"\n")
    line = w.read_line()
    assert b"NaN" not in line
    reply = json.loads(line)
    assert reply["error"]["kind"] == "internal"
    w.proc.wait(timeout=TIMEOUT)
    assert "NaN" in w.proc.stderr.read().decode()


def test_startup_failure_is_explained_on_stderr(tmp_path):
    (tmp_path / "build123d.py").write_text('raise ImportError("stub build123d")\n')
    env = {**os.environ, "PYTHONPATH": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, "-m", "ftccad_engine.worker"], input=b"", capture_output=True, env=env, timeout=TIMEOUT,
    )
    assert done.returncode != 0
    assert done.stdout == b""
    assert b"stub build123d" in done.stderr
