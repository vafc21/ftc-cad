import json
import os
import struct
from collections import Counter

import numpy as np
import pytest
from OCP.collections import Sequence_TDF_Label
from OCP.Quantity import Quantity_Color
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.XCAFDoc import XCAFDoc_ColorGen, XCAFDoc_ColorSurf, XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

from assemblies import (
    quiet_occt,
    write_broken_step,
    write_generic_names,
    write_inch_cube,
    write_no_solids,
    write_three_part_step,
)
from ftccad_engine.assembly import COPY_FILES, ImportProblem, open_copy, read_step, save_copy
from ftccad_engine.convert import convert
from test_worker import worker  # noqa: F401  (the fixture)

DEFLECTION = 0.3  # part sizes come from the model's triangles, so may be this much larger


@pytest.fixture(autouse=True)
def _quiet():
    """convert runs in this process here; in the worker OCCT's messages go to the log."""
    with quiet_occt():
        yield


@pytest.fixture
def converted(tmp_path):
    """The three-part fixture converted into tmp_path/out; returns (report, out folder, stages)."""
    step, out = tmp_path / "input.step", tmp_path / "out"
    out.mkdir()
    write_three_part_step(step)
    stages = []
    report = convert(str(step), str(out), stages.append)
    return report, out, stages


def _labels(sequence) -> list:
    return [sequence.Value(i) for i in range(1, sequence.Length() + 1)]


def _name(label) -> str | None:
    name = TDataStd_Name()
    return name.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), name) else None


def _glb_json(path) -> dict:
    data = path.read_bytes()
    assert data[:4] == b"glTF"
    length, kind = struct.unpack("<I4s", data[12:20])
    assert kind == b"JSON"
    return json.loads(data[20:20 + length])


def _node_matrix(node) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=float).reshape(4, 4).T  # glTF is column-major
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    rotation = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    matrix = np.eye(4)
    matrix[:3, :3] = rotation * np.array(node.get("scale", [1, 1, 1]))
    matrix[:3, 3] = node.get("translation", [0, 0, 0])
    return matrix


def _glb_bounds(gltf) -> tuple[np.ndarray, np.ndarray]:
    """The world-space box of every mesh, with node transforms applied."""
    low, high = np.full(3, np.inf), np.full(3, -np.inf)

    def visit(index, parent):
        nonlocal low, high
        node = gltf["nodes"][index]
        matrix = parent @ _node_matrix(node)
        if "mesh" in node:
            for primitive in gltf["meshes"][node["mesh"]]["primitives"]:
                accessor = gltf["accessors"][primitive["attributes"]["POSITION"]]
                for corner in np.array(np.meshgrid(*zip(accessor["min"], accessor["max"]))).T.reshape(-1, 3):
                    point = (matrix @ np.append(corner, 1))[:3]
                    low, high = np.minimum(low, point), np.maximum(high, point)
        for child in node.get("children", []):
            visit(child, matrix)

    for root in gltf["scenes"][gltf.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4))
    return low, high


def test_three_parts_report_counts_repeats_once(converted):
    report, _, stages = converted
    assert report["units"] == "mm"
    assert report["solids"] == 3
    assert report["total_size"] == pytest.approx([120, 60, 22.5], abs=1e-3)
    assert [(part["name"], part["count"]) for part in report["parts"]] == [("Base plate", 1), ("Wheel", 2)]  # by name
    sizes = [part["size"] for part in report["parts"]]
    assert sizes == [pytest.approx([100, 60, 5], abs=DEFLECTION), pytest.approx([40, 40, 10], abs=DEFLECTION)]
    assert all(low >= exact for size, ideal in zip(sizes, [[100, 60, 5], [40, 40, 10]])
               for low, exact in zip(size, ideal))  # never smaller than the part
    assert stages == ["read", "save", "model"]


@pytest.mark.parametrize("shape_name, instance_names", [
    ("COMPOUND", ("Roller Shim <1>", "Roller Shim <2>")),
    ("0", ("Roller Shim (1)", "Roller Shim (2)")),
    ("", ("Roller Shim <1>", "Roller Shim <2>")),
    ("SOLID", ("Roller Shim", "Roller Shim")),
    ("SHELL", ("Roller Shim <1>", "Roller Shim <2>")),
    ("12", ("Roller Shim <1>", "Roller Shim <2>")),
])
def test_a_generic_part_name_gives_way_to_its_instance_name(tmp_path, shape_name, instance_names):
    step = tmp_path / "input.step"
    write_generic_names(step, shape_name, instance_names)
    report = convert(str(step), str(tmp_path), lambda _stage: None)
    assert [(part["name"], part["count"]) for part in report["parts"]] == [("Roller Shim", 2)]


@pytest.mark.parametrize("instance_names, name", [
    ((None, "Roller Shim <2>"), "Roller Shim"),  # the first instance has only XCAF's "=>[0:1:1:2]"
    (("", "Roller Shim (2)"), "Roller Shim"),
    (("Standoff(8)", "Standoff(9)"), "Standoff(8)"),  # no space before it: not an occurrence number
    (("Roller Shim<1>", "Roller Shim<2>"), "Roller Shim<1>"),
    ((None, None), "COMPOUND"),  # nothing better in the file
])
def test_a_generic_part_takes_the_first_instance_that_has_a_name(tmp_path, instance_names, name):
    step = tmp_path / "input.step"
    write_generic_names(step, "COMPOUND", instance_names)
    report = convert(str(step), str(tmp_path), lambda _stage: None)
    assert [(part["name"], part["count"]) for part in report["parts"]] == [(name, 2)]


def test_a_real_part_name_is_kept_over_its_instance_name(tmp_path):
    step = tmp_path / "input.step"
    write_generic_names(step, "Roller Shim 3 mm", ("Shim <1>", "Shim <2>"))
    report = convert(str(step), str(tmp_path), lambda _stage: None)
    assert [(part["name"], part["count"]) for part in report["parts"]] == [("Roller Shim 3 mm", 2)]


def test_the_copy_reopens_with_names_colours_and_one_wheel_body(converted):
    _, out, _ = converted
    doc = open_copy(str(out))
    shapes = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    labels = Sequence_TDF_Label()
    shapes.GetShapes(labels)
    by_name = {_name(label): label for label in _labels(labels)}
    assert set(by_name) == {"Test robot", "Base plate", "Wheel"}

    components = Sequence_TDF_Label()
    XCAFDoc_ShapeTool.GetComponents_s(by_name["Test robot"], components, False)
    referred = []
    for component in _labels(components):
        target = TDF_Label()
        assert XCAFDoc_ShapeTool.GetReferredShape_s(component, target)
        referred.append(_name(target))
        if _name(target) == "Wheel":
            assert target.IsEqual(by_name["Wheel"])
    assert sorted(referred) == ["Base plate", "Wheel", "Wheel"]

    colour = Quantity_Color()
    assert any(XCAFDoc_DocumentTool.ColorTool_s(doc.Main()).GetColor_s(by_name["Base plate"], kind, colour)
               for kind in (XCAFDoc_ColorGen, XCAFDoc_ColorSurf))
    assert (colour.Red(), colour.Green(), colour.Blue()) == pytest.approx((1, 0, 0), abs=1e-3)


def test_glb_is_in_metres_y_up_with_instances(converted):
    _, out, _ = converted
    gltf = _glb_json(out / "model.glb")
    low, high = _glb_bounds(gltf)
    assert list(high - low) == pytest.approx([0.12, 0.0225, 0.06], abs=1e-4)  # Z became Y
    uses = Counter(node["mesh"] for node in gltf["nodes"] if "mesh" in node)
    assert {gltf["meshes"][mesh]["name"]: count for mesh, count in uses.items()} == {"Base plate": 1, "Wheel": 2}


def test_inch_step_reports_inches_and_millimetre_sizes(tmp_path):
    step = tmp_path / "input.step"
    write_inch_cube(step)
    report = convert(str(step), str(tmp_path), lambda _stage: None)
    assert report["units"] == "in" and report["total_size"] == pytest.approx([25.4] * 3, abs=1e-3)


def test_convert_of_a_broken_step_is_not_step(tmp_path):
    step = tmp_path / "input.step"
    write_broken_step(step)
    with pytest.raises(ImportProblem) as problem:
        convert(str(step), str(tmp_path), lambda _stage: None)
    assert (problem.value.kind, problem.value.message) == ("not_step", "This isn't a STEP file.")


def test_a_step_without_solids_is_no_solids(tmp_path):
    step = tmp_path / "input.step"
    write_no_solids(step)
    with pytest.raises(ImportProblem) as problem:
        convert(str(step), str(tmp_path), lambda _stage: None)
    assert (problem.value.kind, problem.value.message) == ("no_solids", "This STEP file has no solid parts.")


def test_the_copy_is_saved_before_meshing(converted, tmp_path):
    # A reopened copy never shows triangles, even when they were saved, so compare with a copy saved
    # straight after reading (the same bytes each time; a copy saved after meshing is larger).
    _, out, _ = converted
    pristine = tmp_path / "pristine"
    pristine.mkdir()
    doc, _ = read_step(str(tmp_path / "input.step"))
    save_copy(doc, str(pristine))
    assert (out / "assembly.xbf").read_bytes() == (pristine / "assembly.xbf").read_bytes()


def test_worker_convert_sends_stages_then_one_reply(worker, tmp_path):  # noqa: F811
    step = tmp_path / "input.step"
    write_three_part_step(step)
    stages, reply = worker().request_with_stages({"op": "convert", "step": str(step), "out_dir": str(tmp_path)})
    assert stages == ["read", "save", "model"] and reply["ok"] is True
    wheel = reply["report"]["parts"][1]
    assert (wheel["name"], wheel["count"]) == ("Wheel", 2)
    assert wheel["size"] == pytest.approx([40, 40, 10], abs=DEFLECTION)
    assert sorted(os.listdir(tmp_path)) == sorted(["input.step", "model.glb", *COPY_FILES])


def test_worker_turns_an_import_problem_into_its_error(worker, tmp_path):  # noqa: F811
    step = tmp_path / "input.step"
    write_broken_step(step)
    stages, reply = worker().request_with_stages({"op": "convert", "step": str(step), "out_dir": str(tmp_path)})
    assert stages == ["read"]
    assert reply == {"ok": False, "error": {"kind": "not_step", "message": "This isn't a STEP file.", "line": None}}
