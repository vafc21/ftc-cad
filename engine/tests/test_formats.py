"""Every kind of file through the whole convert, and into a STEP file again. The files are the engine's own."""
import gzip
import json
import os
import random
import struct
import zipfile

import numpy as np
import pytest
from build123d import Box, Color, Cylinder, Face, Mesher, Pos, Unit, export_brep, export_gltf, export_step, export_stl
from OCP.BinTools import BinTools
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IGESControl import IGESControl_Writer

from assemblies import quiet_occt
from ftccad_engine import assembly, meshes
from ftccad_engine.assembly import ImportProblem, open_copy, read_step, _free_shapes
from ftccad_engine.convert import convert
from ftccad_engine.export_robot import export_robot
from test_convert import _glb_bounds, _glb_json
from test_worker import worker  # noqa: F401  (the fixture)

SIZE = [60, 40, 6]
VOLUME = 60 * 40 * 6 - np.pi * 25 * 6  # a plate with a 10 mm hole


@pytest.fixture(autouse=True)
def _quiet():
    with quiet_occt():
        yield


def plate():
    part = Box(*SIZE) - Pos(20, 0, 0) * Cylinder(5, 10)
    part.label = "Plate"
    part.color = Color(1, 0, 0)
    return part


def _iges(path, unit="MM", as_solid=1, shape=None):
    writer = IGESControl_Writer(unit, as_solid)
    assert writer.AddShape((shape or plate()).wrapped)
    writer.ComputeModel()
    assert writer.Write(str(path))


def _3mf(path, unit=Unit.MM):
    mesher = Mesher(unit)
    mesher.add_shape(plate())
    mesher.write(str(path) + ".3mf")  # it goes by the ending
    os.replace(str(path) + ".3mf", path)


def _obj(path):
    export_stl(plate(), str(path) + ".stl")
    raw = np.fromfile(str(path) + ".stl", meshes.STL_TRIANGLE, offset=84)["corners"].reshape(-1, 3)
    points, index = np.unique(raw, axis=0, return_inverse=True)
    lines = ["o Plate", *("v %.6f %.6f %.6f" % tuple(p) for p in points), *("f %d %d %d" % tuple(f + 1) for f in index.reshape(-1, 3))]
    path.write_text("\n".join(lines) + "\n")


def _zipped(path, write, name):
    write(path)
    data = path.read_bytes()
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as file:
        file.writestr("readme.txt", "From the vendor.")
        file.writestr(f"cad/{name}", data)


WRITERS = {
    "step": lambda path: export_step(plate(), str(path)),
    "stpz as zip": lambda path: _zipped(path, WRITERS["step"], "Plate.step"),
    "stpz as gzip": lambda path: (WRITERS["step"](path), path.write_bytes(gzip.compress(path.read_bytes()))),
    "iges solid": _iges,
    "iges surfaces": lambda path: _iges(path, as_solid=0),
    "brep": lambda path: export_brep(plate(), str(path)),
    "brep binary": lambda path: BinTools.Write_s(plate().wrapped, str(path)),
    "stl": lambda path: export_stl(plate(), str(path)),
    "stl text": lambda path: export_stl(plate(), str(path), ascii_format=True),
    "stl zipped": lambda path: _zipped(path, WRITERS["stl"], "Plate.stl"),
    "obj": _obj,
    "3mf": _3mf,
    "3mf zipped": lambda path: _zipped(path, _3mf, "Plate.3mf"),
    "glb": lambda path: export_gltf(plate(), str(path), binary=True, linear_deflection=0.01),
}
EXPECTED = {  # kind, units, units_from
    "step": ("step", "mm", "file"), "stpz as zip": ("step", "mm", "file"), "stpz as gzip": ("step", "mm", "file"),
    "iges solid": ("iges", "mm", "file"), "iges surfaces": ("iges", "mm", "file"),
    "brep": ("brep", "mm", "assumed"), "brep binary": ("brep", "mm", "assumed"),
    "stl": ("stl", "mm", "assumed"), "stl text": ("stl", "mm", "assumed"), "stl zipped": ("stl", "mm", "assumed"),
    "obj": ("obj", "mm", "assumed"), "3mf": ("3mf", "mm", "file"), "3mf zipped": ("3mf", "mm", "file"),
    "glb": ("glb", "m", "standard"),
}


def _volume(shape) -> float:
    found = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, found)
    return found.Mass()


def _convert(tmp_path, data=None):
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    if data is not None:
        (tmp_path / "input.cad").write_bytes(data)
    return convert(str(tmp_path / "input.cad"), str(out), lambda _stage: None), out


@pytest.mark.parametrize("name", WRITERS)
def test_each_format_is_shown_measured_and_exported(tmp_path, name):
    WRITERS[name](tmp_path / "input.cad")
    report, out = _convert(tmp_path)
    kind, units, units_from = EXPECTED[name]
    assert (report["kind"], report["units"], report["units_from"]) == (kind, units, units_from)
    assert report["total_size"] == pytest.approx(SIZE, abs=1e-2)
    low, high = _glb_bounds(_glb_json(out / "model.glb"))
    assert list(high - low) == pytest.approx([0.06, 0.006, 0.04], abs=1e-5)  # metres, Y up
    if kind in ("step", "iges", "brep"):
        assert report["mesh"] is None and report["solids"] == 1
    else:
        assert report["mesh"]["left_out"] is None and report["mesh"]["triangles"] > 100

    path = tmp_path / "robot.step"
    export_robot("Robot", [{"kind": "file", "name": "Plate", "copy": str(out), "at": [0, 0, 100], "turn": [0, 0, 0]}],
                 str(path), lambda _stage: None)
    [shape] = _free_shapes(read_step(str(path))[0])
    assert _volume(shape) == pytest.approx(VOLUME, rel=5e-3)


@pytest.mark.parametrize("name, beside", [("stpz as zip", ["readme.txt"]), ("stl zipped", ["readme.txt"]), ("step", []), ("stl", [])])
def test_the_report_names_what_else_was_in_the_zip(tmp_path, name, beside):
    WRITERS[name](tmp_path / "input.cad")
    assert _convert(tmp_path)[0]["beside"] == beside


@pytest.mark.parametrize("name, unit, size", [
    ("stl", "in", [side * 25.4 for side in SIZE]),
    ("obj", "in", [side * 25.4 for side in SIZE]),
    ("brep", "in", [side * 25.4 for side in SIZE]),
    ("stl zipped", "in", [side * 25.4 for side in SIZE]),
    ("glb", "mm", [side / 1000 for side in SIZE]),
])
def test_picked_units_hold_in_the_file_itself(tmp_path, name, unit, size):
    WRITERS[name](tmp_path / "input.cad")
    data = f"FTCCAD-UNITS {unit}\n".encode() + (tmp_path / "input.cad").read_bytes()
    report, out = _convert(tmp_path, data)
    assert (report["units"], report["units_from"]) == (unit, "picked")
    assert report["total_size"] == pytest.approx(size, rel=1e-3, abs=1e-3)
    low, high = _glb_bounds(_glb_json(out / "model.glb"))
    assert sorted((high - low) * 1000) == pytest.approx(sorted(size), rel=1e-3, abs=1e-3)


def test_iges_in_inches_and_3mf_in_inches_are_turned_into_mm(tmp_path):
    _iges(tmp_path / "input.cad", unit="IN")
    report, _ = _convert(tmp_path)
    assert (report["units"], report["units_from"]) == ("in", "file") and report["total_size"] == pytest.approx(SIZE, abs=1e-3)
    _3mf(tmp_path / "input.cad", Unit.IN)
    report, _ = _convert(tmp_path)
    assert (report["units"], report["units_from"]) == ("in", "file")
    assert report["total_size"] == pytest.approx([side * 25.4 for side in SIZE], abs=1e-2)


def test_a_mesh_that_cant_be_a_body_is_shown_but_has_no_copy_to_export(tmp_path):
    export_stl(plate(), str(tmp_path / "input.cad"))
    data = (tmp_path / "input.cad").read_bytes()
    count = struct.unpack_from("<I", data, 80)[0]
    report, out = _convert(tmp_path, data[:80] + struct.pack("<I", count - 1) + data[84:-50])
    assert report["mesh"] == {"triangles": count - 1, "left_out": "open"} and report["solids"] == 0
    assert _free_shapes(open_copy(str(out))) == []
    item = {"kind": "file", "name": "Scan", "copy": str(out), "at": [0, 0, 0], "turn": [0, 0, 0]}
    with pytest.raises(ImportProblem) as problem:  # the app leaves it out; a mistake there is told, never written
        export_robot("Robot", [item], str(tmp_path / "robot.step"), lambda _stage: None)
    assert (problem.value.kind, problem.value.message) == ("export", 'The mesh "Scan" can\'t go into a STEP file.')


def test_colours_and_names_of_a_mesh_are_kept(tmp_path):
    export_gltf(plate(), str(tmp_path / "input.cad"), binary=True)
    report, out = _convert(tmp_path)
    assert {part["name"] for part in report["parts"]} == {"Plate"}
    gltf = _glb_json(out / "model.glb")
    colours = [material["pbrMetallicRoughness"]["baseColorFactor"][:3] for material in gltf["materials"]]
    assert colours and all(colour == pytest.approx([1, 0, 0], abs=1e-2) for colour in colours)


@pytest.mark.parametrize("name, words", [
    ("iges surfaces", "This IGES file has surfaces but no solid parts."),
    ("brep", "This BREP file has surfaces but no solid parts."),
])
def test_only_surfaces(tmp_path, name, words):
    sheet = Face.make_rect(10, 10)
    if name == "brep":
        export_brep(sheet, str(tmp_path / "input.cad"))
    else:
        _iges(tmp_path / "input.cad", as_solid=0, shape=sheet)
    with pytest.raises(ImportProblem) as problem:
        _convert(tmp_path)
    assert problem.value.kind == "no_solids"
    assert problem.value.message == f"{words} Save it as STEP in the program it comes from, then drop that here."


@pytest.mark.parametrize("name, called", [
    ("step", "STEP file"), ("iges solid", "IGES file"), ("brep", "BREP file"), ("brep binary", "BREP file"),
    ("stl text", "STL file"), ("glb", "glTF file"), ("stpz as zip", "zip"), ("3mf", "zip"), ("stpz as gzip", "zip"),
])
def test_a_file_cut_in_half_is_damage(tmp_path, name, called):
    WRITERS[name](tmp_path / "input.cad")
    data = (tmp_path / "input.cad").read_bytes()
    with pytest.raises(ImportProblem) as problem:
        _convert(tmp_path, data[: len(data) // 2])
    assert (problem.value.kind, problem.value.message) == (
        "damaged", f"This {called} can't be read. It may be damaged or only half copied.")


# ---- every part is in the 3D model ----

QUADS = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]  # of _corners, fronts outside
TRIANGLES = np.array([t for a, b, c, d in QUADS for t in ((a, b, c), (a, c, d))])


def _corners(side, at):
    return np.array([[x, y, z] for x in (0, side) for y in (0, side) for z in (0, side)], float) + at


def _text_stl(boxes):
    lines = []
    for name, corners in boxes:
        lines.append(f"solid {name}")
        for triangle in corners[TRIANGLES]:
            lines += ["facet normal 0 0 0", "outer loop", *("vertex %g %g %g" % tuple(p) for p in triangle), "endloop", "endfacet"]
        lines.append(f"endsolid {name}")
    return "\n".join(lines).encode()


def _boxes_obj(boxes):
    lines = []
    for n, (name, corners) in enumerate(boxes):
        lines += [f"o {name}", *("v %g %g %g" % tuple(p) for p in corners)]
        lines += ["f " + " ".join(str(8 * n + i + 1) for i in quad) for quad in QUADS]
    return "\n".join(lines).encode()


def _boxes_3mf(boxes):
    from lib3mf import Lib3MF, get_wrapper

    wrapper = get_wrapper()
    model = wrapper.CreateModel()
    for name, corners in boxes:
        mesh = model.AddMeshObject()
        mesh.SetName(name)
        mesh.SetGeometry([Lib3MF.Position(tuple(p)) for p in corners.tolist()], [Lib3MF.Triangle(tuple(t)) for t in TRIANGLES.tolist()])
        model.AddBuildItem(mesh, wrapper.GetIdentityTransform())
    return bytes(model.QueryWriter("3mf").WriteToBuffer())


def _boxes_glb(boxes):
    points = np.array([corners for _, corners in boxes])
    points = np.stack([points[..., 0], points[..., 2], -points[..., 1]], -1).astype("<f4") / 1000  # metres, Y up
    blob = points.astype("<f4").tobytes() + TRIANGLES.astype("<u4").tobytes()
    count = len(boxes)
    text = json.dumps({
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": list(range(count))}],
        "nodes": [{"mesh": i, "name": name} for i, (name, _) in enumerate(boxes)],
        "meshes": [{"primitives": [{"attributes": {"POSITION": i}, "indices": count}]} for i in range(count)],
        "accessors": [*({"bufferView": 0, "byteOffset": 96 * i, "componentType": 5126, "count": 8, "type": "VEC3"} for i in range(count)),
                      {"bufferView": 1, "componentType": 5125, "count": TRIANGLES.size, "type": "SCALAR"}],
        "bufferViews": [{"buffer": 0, "byteLength": 96 * count}, {"buffer": 0, "byteOffset": 96 * count, "byteLength": 4 * TRIANGLES.size}],
        "buffers": [{"byteLength": len(blob)}],
    }).encode()
    text += b" " * (-len(text) % 4)
    body = struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def _shown(out) -> dict:
    """The box of each part of the 3D model by its name, in mm: what the 3D view shows."""
    parts = meshes.read_mesh("glb", str(out / "model.glb"), None).parts
    return {part.name: (part.corners.min((0, 1)), part.corners.max((0, 1))) for part in parts}


@pytest.mark.parametrize("write", [_text_stl, _boxes_obj, _boxes_3mf, _boxes_glb])
def test_every_part_of_a_file_is_in_the_3d_model_at_its_place(tmp_path, write):
    """300 boxes with whole numbers: OpenCASCADE's STL reader took a part with only small bytes at its start for text."""
    pick = random.Random(1)
    boxes = [(f"box {i}", _corners(pick.choice((5, 8, 10, 16, 20, 25, 30, 50, 64, 100)), [pick.choice((0, 0, 0, 5, 10, 20, 50)) for _ in range(3)]))
             for i in range(300)]
    report, out = _convert(tmp_path, write(boxes))
    assert report["solids"] == 300 and sum(part["count"] for part in report["parts"]) == 300
    shown = _shown(out)
    assert sorted(shown) == sorted(name for name, _ in boxes)
    for name, corners in boxes:
        low, high = shown[name]
        assert [*low, *high] == pytest.approx([*corners.min(0), *corners.max(0)], abs=1e-3), name


@pytest.mark.parametrize("side", [10, 20, 50, 100])
def test_a_cube_in_the_corner_of_the_axes_is_in_the_3d_model(tmp_path, side):
    raw = np.zeros(12, meshes.STL_TRIANGLE)
    raw["corners"] = _corners(side, 0)[TRIANGLES]
    report, out = _convert(tmp_path, b"x".ljust(80, b"\0") + struct.pack("<I", 12) + raw.tobytes())
    [(low, high)] = _shown(out).values()
    assert report["total_size"] == [side] * 3 and [*low, *high] == pytest.approx([0] * 3 + [side] * 3, abs=1e-3)


THREE = [("base", _corners(100, 0)), ("post", _corners(10, (0, 0, 130))), ("arm", _corners(10, (130, 0, 0)))]
WRONG_MODEL = ("model", "The app's 3D model of this file came out wrong, so it isn't shown. Save the file as STEP in the program it "
                        "comes from, then drop that here.")


def _refusal(tmp_path, data) -> tuple[str, str]:
    with pytest.raises(ImportProblem) as problem:
        _convert(tmp_path, data)
    return problem.value.kind, problem.value.message


def test_a_part_that_opencascade_reads_as_nothing_refuses_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(meshes, "_STL_HEAD", b"FTC CAD".ljust(80, b"\0"))  # with it, two of the three are taken for text
    assert _refusal(tmp_path, _text_stl(THREE)) == WRONG_MODEL


@pytest.mark.parametrize("change", [
    lambda parts: parts[:-1],
    lambda parts: [*parts, parts[0]],
    lambda parts: [meshes.Part(part.name, None, part.corners * 1.01) for part in parts],
    lambda parts: [*parts[:-1], meshes.Part("arm", None, parts[-1].corners + 1)],
])
@pytest.mark.parametrize("write", [_text_stl, _boxes_obj, _boxes_3mf, _boxes_glb])
def test_a_3d_model_that_is_not_what_the_report_says_refuses_the_file(tmp_path, monkeypatch, write, change):
    document_of = meshes.document_of
    monkeypatch.setattr(meshes, "document_of", lambda parts, folder: document_of(change(parts), folder))
    assert _refusal(tmp_path, write(THREE)) == WRONG_MODEL


def test_points_and_lines_are_no_part_and_are_not_measured(tmp_path):
    point, line = np.zeros((8, 3)) + 500, np.zeros((8, 3)) + [[900 * (i % 2), 0, 0] for i in range(8)]
    report, out = _convert(tmp_path, _boxes_obj([THREE[0], ("point", point), ("line", line)]))
    assert [part["name"] for part in report["parts"]] == ["base"] and report["total_size"] == [100, 100, 100]
    assert list(_shown(out)) == ["base"]
    assert _refusal(tmp_path, _boxes_obj([("point", point)])) == ("empty", "There is no shape in this OBJ file.")


def test_the_worker_converts_a_marked_stl(worker, tmp_path):  # noqa: F811
    export_stl(plate(), str(tmp_path / "plate.stl"))
    path = tmp_path / "input.cad"
    path.write_bytes(b"FTCCAD-UNITS in\n" + (tmp_path / "plate.stl").read_bytes())
    out = tmp_path / "out"
    out.mkdir()
    stages, reply = worker().request_with_stages({"op": "convert", "file": str(path), "out_dir": str(out)})
    assert stages == ["read", "save", "model"] and reply["ok"] is True
    assert reply["report"]["total_size"] == pytest.approx([side * 25.4 for side in SIZE], abs=1e-2)
    assert json.dumps(reply)
