"""Mesh files (STL, OBJ, 3MF, glTF) read into triangles in mm, and the bodies made of the small closed ones."""
import json
import struct

import numpy as np
import pytest
from build123d import Box, Cylinder, Mesher, Pos, Unit, export_gltf, export_stl
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from ftccad_engine import meshes
from ftccad_engine.assembly import ImportProblem
from ftccad_engine.meshes import Part, bodies_of, read_mesh

# Four triangles that close, with their fronts outside: volume 1 x 2 x 3 / 6 = 1.
CORNERS = np.array([[0, 0, 0], [1, 0, 0], [0, 2, 0], [0, 0, 3]], "<f4")
FACES = np.array([[0, 2, 1], [0, 1, 3], [0, 3, 2], [1, 2, 3]], "<u2")


@pytest.fixture
def read(tmp_path):
    """read(kind, bytes, unit=None) as the convert reads a file."""
    def read_bytes(kind, data, unit=None):
        path = tmp_path / "file"
        path.write_bytes(data)
        return read_mesh(kind, str(path), unit)

    return read_bytes


def _refusal(read, kind, data) -> tuple[str, str]:
    with pytest.raises(ImportProblem) as problem:
        read(kind, data)
    return problem.value.kind, problem.value.message


def _size(parts) -> list[float]:
    points = np.concatenate([part.corners.reshape(-1, 3) for part in parts])
    return list(points.max(0) - points.min(0))


def _triangles(parts) -> int:
    return sum(len(part.corners) for part in parts)


DAMAGED = {name: ("damaged", f"This {name} file can't be read. It may be damaged or only half copied.")
           for name in ("STL", "OBJ", "3MF", "glTF")}


# ---- STL ----

def _stl(corners, count=None) -> bytes:
    raw = np.zeros(len(corners), meshes.STL_TRIANGLE)
    raw["corners"] = corners
    return b"made by a test".ljust(80, b"\0") + struct.pack("<I", len(corners) if count is None else count) + raw.tobytes()


TETRA = CORNERS[FACES]


def test_a_binary_stl_is_in_mm_unless_inches_were_picked(read):
    mesh = read("stl", _stl(TETRA))
    assert _triangles(mesh.parts) == 4 and _size(mesh.parts) == pytest.approx([1, 2, 3])
    assert (mesh.units, mesh.units_from) == ("mm", "assumed")
    mesh = read("stl", _stl(TETRA), "in")
    assert _size(mesh.parts) == pytest.approx([25.4, 50.8, 76.2], abs=1e-4)
    assert (mesh.units, mesh.units_from) == ("in", "picked")


def test_a_text_stl_has_a_part_for_each_solid(read):
    text = ""
    for name in ("Left plate", "Right plate"):
        text += f"solid {name}\n"
        for triangle in TETRA:
            text += "facet normal 0 0 0\n outer loop\n" + "".join("  vertex %g %g %g\n" % tuple(p) for p in triangle) + " endloop\nendfacet\n"
        text += f"endsolid {name}\n"
    mesh = read("stl", text.encode())
    assert [(part.name, len(part.corners)) for part in mesh.parts] == [("Left plate", 4), ("Right plate", 4)]
    assert _refusal(read, "stl", text.encode()[:len(text) // 3]) == DAMAGED["STL"]  # cut in the middle
    assert _refusal(read, "stl", text.replace("1", "one").encode()) == DAMAGED["STL"]


def test_an_stl_of_the_engines_own_exporter(tmp_path):
    plate = Box(60, 40, 6) - Pos(20, 0, 0) * Cylinder(5, 10)
    for is_text in (False, True):
        export_stl(plate, str(tmp_path / "plate.stl"), ascii_format=is_text)
        mesh = read_mesh("stl", str(tmp_path / "plate.stl"), None)
        assert _size(mesh.parts) == pytest.approx([60, 40, 6], abs=1e-4)


def test_numbers_that_are_none_and_no_triangles(read):
    broken = TETRA.copy()
    broken[1, 1, 1] = np.nan
    assert _refusal(read, "stl", _stl(broken)) == DAMAGED["STL"]
    broken[1, 1, 1] = 1e30
    assert _refusal(read, "stl", _stl(broken)) == DAMAGED["STL"]
    empty = ("empty", "There is no shape in this STL file.")
    assert _refusal(read, "stl", _stl(TETRA[:0])) == empty
    assert _refusal(read, "stl", b"solid a\nendsolid a\n") == empty


def test_too_many_triangles_are_refused_before_they_are_read(read, monkeypatch):
    monkeypatch.setattr(meshes, "MAX_TRIANGLES", 3)
    said = ("too_many", "This mesh has 4 triangles, and the 3D view stays usable up to 3. Make the mesh simpler in the "
                        "program it comes from (often called Decimate or Reduce), then drop it here again.")
    assert _refusal(read, "stl", _stl(TETRA)) == said
    obj = b"v 0 0 0\nv 1 0 0\nv 0 2 0\nv 0 0 3\n" + b"f 1 3 2\n" * 4
    assert _refusal(read, "obj", obj)[0] == "too_many"
    assert _refusal(read, "glb", _glb())[0] == "too_many"


def test_counts_are_told_in_short(monkeypatch):
    assert meshes.short_count(9_999) == "9,999"
    assert meshes.short_count(2_000_000) == "2 million"
    assert meshes.short_count(3_450_000) == "3.4 million"  # never rounded up to a limit it is under


# ---- OBJ ----

def test_an_obj_with_groups_polygons_and_every_way_to_name_a_corner(read):
    text = b"""# a cube's side and a triangle
o Side
v 0 0 0
v 10 0 0 0.5 0.5 0.5
v 10 10 0
v 0 10 0
vt 0 0
vn 0 0 1
f 1/1/1 2/1/1 3//1 4
g Corner
v 0 0 5
f -5 \\
 -4 -1
l 1 2
"""
    mesh = read("obj", text)
    assert [(part.name, len(part.corners)) for part in mesh.parts] == [("Side", 2), ("Corner", 1)]
    assert _size(mesh.parts) == pytest.approx([10, 10, 5])
    assert (mesh.units, mesh.units_from) == ("mm", "assumed")
    assert _size(read("obj", text, "in").parts) == pytest.approx([254, 254, 127])


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("axes", [(0, 1, 2), (1, 2, 0), (2, 0, 1)])
@pytest.mark.parametrize("outline, area", [
    ([(0, 0), (10, 0), (10, 10), (5, 2), (0, 10)], 60),  # a notch from above
    ([(0, 0), (4, 0), (4, 6), (6, 6), (6, 0), (10, 0), (10, 10), (0, 10)], 88),  # a U upside down
    ([(0, 0), (10, 5), (0, 10), (3, 5)], 35),  # an arrow, which a wrong diagonal would fill
    ([(3, 5), (0, 0), (10, 5), (0, 10)], 35),
    ([(0, 0), (6, 0), (9, 4), (6, 8), (0, 8)], 60),
])
def test_a_face_with_an_inward_corner_is_not_filled(read, outline, area, axes, order):
    corners = [np.roll((x, y, 7), axes[0]) for x, y in outline]
    text = "".join("v %g %g %g\n" % tuple(corner) for corner in corners)
    text += "f " + " ".join(str(i + 1) for i in range(len(outline))[::order]) + "\n"
    [part] = read("obj", text.encode()).parts
    normals = np.cross(part.corners[:, 1] - part.corners[:, 0], part.corners[:, 2] - part.corners[:, 0])
    assert np.abs(normals.sum(0)).max() / 2 == pytest.approx(area)
    assert np.linalg.norm(normals, axis=1).sum() / 2 == pytest.approx(area)  # nothing twice, nothing turned over


@pytest.mark.parametrize("face", [b"f 1 2 9", b"f 0 1 2", b"f 1 2", b"f a b c", b"f 1 2 -9"])
def test_a_face_that_points_nowhere_is_damage(read, face):
    assert _refusal(read, "obj", b"v 0 0 0\nv 1 0 0\nv 0 1 0\n" + face + b"\n") == DAMAGED["OBJ"]


def test_an_obj_without_faces_is_empty(read):
    assert _refusal(read, "obj", b"v 0 0 0\nv 1 0 0\n")[0] == "empty"


def test_groups_without_end_become_one_part(read, monkeypatch):
    monkeypatch.setattr(meshes, "MAX_PARTS", 3)
    obj = b"v 0 0 0\nv 1 0 0\nv 0 2 0\n" + b"".join(b"g %d\nf 1 2 3\n" % i for i in range(10))
    mesh = read("obj", obj)
    assert len(mesh.parts) <= 3 and _triangles(mesh.parts) == 10


# ---- glTF ----

def _glb(change=lambda gltf: None, blob=CORNERS.tobytes() + FACES.tobytes()) -> bytes:
    gltf = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": "Tetra"}],
        "meshes": [{"name": "tetra", "primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [{"buffer": 0, "byteLength": 48}, {"buffer": 0, "byteOffset": 48, "byteLength": 24}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
                      {"bufferView": 1, "componentType": 5123, "count": 12, "type": "SCALAR"}],
    }
    change(gltf)
    text = json.dumps(gltf).encode()
    text += b" " * (-len(text) % 4)
    blob += b"\0" * (-len(blob) % 4)
    body = struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\0") + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def test_glb_is_metres_with_y_up_unless_mm_were_picked(read):
    mesh = read("glb", _glb())
    assert _size(mesh.parts) == pytest.approx([1000, 3000, 2000])  # Y became Z
    assert (mesh.units, mesh.units_from) == ("m", "standard")
    assert mesh.parts[0].corners[..., 2].min() == pytest.approx(0) and mesh.parts[0].corners[..., 1].min() == pytest.approx(-3000)
    mesh = read("glb", _glb(), "mm")
    assert _size(mesh.parts) == pytest.approx([1, 3, 2]) and (mesh.units, mesh.units_from) == ("mm", "picked")


def test_a_glb_of_the_engines_own_exporter(tmp_path):
    export_gltf(Box(60, 40, 6), str(tmp_path / "box.glb"), binary=True)
    assert _size(read_mesh("glb", str(tmp_path / "box.glb"), None).parts) == pytest.approx([60, 40, 6], abs=1e-3)


def test_glb_nodes_place_turn_scale_and_mirror(read):
    def tree(gltf):
        gltf["nodes"] = [
            {"children": [1, 2], "translation": [0, 5, 0]},
            {"mesh": 0, "name": "Turned", "rotation": [0, 0, 0.70710678, 0.70710678], "scale": [2, 2, 2]},
            {"mesh": 0, "name": "Mirrored", "matrix": [-1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]},
        ]

    mesh = read("glb", _glb(tree), "mm")
    turned, mirrored = mesh.parts
    assert (turned.name, mirrored.name) == ("Turned", "Mirrored")
    assert _size([turned]) == pytest.approx([4, 6, 2], abs=1e-5)
    assert turned.corners[..., 2].min() == pytest.approx(5)  # up by the parent's 5
    assert _size([mirrored]) == pytest.approx([1, 3, 2]) and mirrored.corners[..., 0].min() == pytest.approx(-1)
    for part in mesh.parts:  # also the mirrored one has its fronts outside
        assert meshes.volume_of(part.corners) > 0


@pytest.mark.parametrize("mode, count", [(5, 4), (6, 4), (4, 4), (1, 0)])
def test_glb_strips_fans_and_lines(read, mode, count):
    def change(gltf):
        if mode != 4:
            gltf["meshes"][0]["primitives"].append({"attributes": {"POSITION": 0}, "mode": mode})
    # A strip or a fan of 4 corners is 2 triangles more; lines are left out.
    assert _triangles(read("glb", _glb(change)).parts) == 4 + (2 if mode in (5, 6) else 0)


def test_glb_whole_numbers_strides_and_colours(read):
    shorts = np.zeros(4, [("p", "<i2", 3), ("gap", "<i2")])
    shorts["p"] = CORNERS * 100
    blob = shorts.tobytes() + FACES.tobytes()

    def change(gltf):
        gltf["extensionsRequired"] = ["KHR_mesh_quantization"]
        gltf["accessors"][0].update(componentType=5122)
        gltf["bufferViews"] = [{"buffer": 0, "byteLength": 32, "byteStride": 8}, {"buffer": 0, "byteOffset": 32, "byteLength": 24}]
        gltf["materials"] = [{"pbrMetallicRoughness": {"baseColorFactor": [1, 0.5, 0, 1]}}]
        gltf["meshes"][0]["primitives"][0]["material"] = 0

    mesh = read("glb", _glb(change, blob), "mm")
    assert _size(mesh.parts) == pytest.approx([100, 300, 200])
    assert mesh.parts[0].colour == pytest.approx((1, 0.5, 0))


def _set(*path_and_value):
    *path, last, value = path_and_value

    def change(gltf):
        for step in path:
            gltf = gltf[step]
        gltf[last] = value

    return change


@pytest.mark.parametrize("change", [
    _set("accessors", 0, "count", 400),  # beyond the numbers there are
    _set("accessors", 0, "count", -1),
    _set("accessors", 0, "count", "4"),
    _set("accessors", 1, "count", 11),  # half a triangle
    _set("accessors", 1, "bufferView", 0),  # corners read as an index: far beyond
    _set("bufferViews", 1, "byteOffset", -24),
    _set("bufferViews", 0, "byteStride", 0),
    _set("buffers", 0, "uri", "file:///etc/passwd"),
    _set("nodes", 0, "children", [0]),  # a loop
    _set("nodes", 0, "mesh", 7),
    _set("scenes", 0, "nodes", [0, 0]),
    _set("scene", 5),
    _set("nodes", 0, "matrix", [1, 2]),
    _set("meshes", 0, "primitives", 5),
])
def test_a_broken_glb_is_damage_and_never_a_silent_half(read, change):
    assert _refusal(read, "glb", _glb(change)) == DAMAGED["glTF"]


def test_a_cut_glb(read):
    data = _glb()
    for cut in (data[:200], data[:-10], data[:12]):
        assert _refusal(read, "glb", cut) == DAMAGED["glTF"]


@pytest.mark.parametrize("extension", ["KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_something_new"])
def test_a_glb_that_needs_what_the_app_cant_read(read, extension):
    kind, message = _refusal(read, "glb", _glb(_set("extensionsRequired", [extension])))
    assert kind == "unsupported"
    assert message == ("This glTF file is packed in a way the app can't open. Export it again without compression, "
                       "or as STL.")


def test_a_node_used_a_million_times_is_stopped(read):
    def many(gltf):
        gltf["nodes"] = [{"mesh": 0} for _ in range(20_001)]
        gltf["scenes"] = [{"nodes": list(range(20_001))}]
    mesh = read("glb", _glb(many))
    assert len(mesh.parts) <= meshes.MAX_PARTS and _triangles(mesh.parts) == 4 * 20_001


# ---- 3MF ----

@pytest.mark.parametrize("unit, name, size", [(Unit.MM, "mm", [30, 20, 10]), (Unit.IN, "in", [30, 20, 10])])
def test_a_3mf_says_its_units(tmp_path, unit, name, size):
    mesher = Mesher(unit)
    box = Box(30, 20, 10)
    box.label = "Block"
    mesher.add_shape(box)
    mesher.write(str(tmp_path / "block.3mf"))
    mesh = read_mesh("3mf", str(tmp_path / "block.3mf"), None)
    scale = 25.4 if name == "in" else 1
    assert (mesh.units, mesh.units_from) == (name, "file")
    assert _size(mesh.parts) == pytest.approx([side * scale for side in size], abs=1e-2)
    assert mesh.parts[0].name == "Block"


def test_a_3mf_of_components_at_their_places(tmp_path):
    from lib3mf import Lib3MF, get_wrapper

    wrapper = get_wrapper()
    model = wrapper.CreateModel()
    mesh = model.AddMeshObject()
    mesh.SetName("Tetra")
    mesh.SetGeometry([Lib3MF.Position(tuple(map(float, p))) for p in CORNERS],
                     [Lib3MF.Triangle(tuple(map(int, f))) for f in FACES])
    group = model.AddComponentsObject()
    group.AddComponent(mesh, wrapper.GetIdentityTransform())
    group.AddComponent(mesh, wrapper.GetTranslationTransform(10, 0, 0))
    model.AddBuildItem(group, wrapper.GetTranslationTransform(0, 100, 0))
    model.QueryWriter("3mf").WriteToFile(str(tmp_path / "two.3mf"))
    parts = read_mesh("3mf", str(tmp_path / "two.3mf"), None).parts
    assert [part.name for part in parts] == ["Tetra", "Tetra"]
    assert _size(parts) == pytest.approx([11, 2, 3]) and parts[0].corners[..., 1].min() == pytest.approx(100)


def test_a_broken_3mf(read):
    assert _refusal(read, "3mf", b"PK\x03\x04 not a 3MF") == DAMAGED["3MF"]


# ---- bodies ----

def _volume(shape) -> float:
    found = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, found)
    return found.Mass()


def _cube(at=(0, 0, 0), side=10.0, inside_out=False) -> np.ndarray:
    q = lambda a, b, c, d: [[a, b, c], [a, c, d]]
    p = np.array([[x, y, z] for z in (0, 1) for y in (0, 1) for x in (0, 1)], float)
    faces = np.array(q(0, 2, 3, 1) + q(4, 5, 7, 6) + q(0, 1, 5, 4) + q(2, 6, 7, 3) + q(0, 4, 6, 2) + q(1, 3, 7, 5))
    corners = p[faces] * side + np.array(at)
    return corners[:, ::-1] if inside_out else corners


def test_a_closed_mesh_becomes_a_body_with_flat_faces_joined():
    bodies, why = bodies_of([Part("Cube", None, _cube())])
    assert why is None and len(bodies) == 1 and len(bodies[0].solids) == 1
    assert _volume(bodies[0].solids[0]) == pytest.approx(1000) and BRepCheck_Analyzer(bodies[0].solids[0]).IsValid()
    from build123d import Shape
    assert len(Shape.cast(bodies[0].solids[0]).faces()) == 6  # not 12 triangles


def test_an_inside_out_mesh_is_turned_right():
    bodies, why = bodies_of([Part("Cube", None, _cube(inside_out=True))])
    assert why is None and _volume(bodies[0].solids[0]) == pytest.approx(1000)


def test_a_hollow_and_two_bodies_in_one_part():
    hollow = np.concatenate([_cube(), _cube((2, 2, 2), 5, inside_out=True), _cube((50, 0, 0), 4)])
    bodies, why = bodies_of([Part("Three shells", None, hollow)])
    assert why is None and sorted(_volume(body) for body in bodies[0].solids) == pytest.approx([64, 1000 - 125])


@pytest.mark.parametrize("corners", [
    _cube()[:-1],  # a triangle is missing
    np.concatenate([_cube()[:-1], _cube()[-1:, ::-1]]),  # one is turned over
    np.concatenate([_cube(), _cube()[:1]]),  # one is there twice
    np.array([[[0, 0, 0], [1, 0, 0], [0, 1, 0]], [[0, 0, 0], [0, 1, 0], [1, 0, 0]]], float),  # flat: no volume
    np.concatenate([_cube(), _cube((50, 0, 0), 4, inside_out=True)]),  # a hollow that is in nothing
])
def test_a_mesh_that_does_not_close_is_left_out(corners):
    assert bodies_of([Part("Open", None, corners)]) == (None, "open")


def test_the_pieces_of_one_object_are_one_body_and_one_line_in_the_parts_list():
    """glTF splits an object by colour or by face; alone no piece closes."""
    red, cube, other = (1.0, 0.0, 0.0), _cube(), _cube((50, 0, 0), 4)
    pieces = [Part("Cube", red, cube[:5], 0), Part("Cube", red, cube[5:], 0), Part("Cube", None, other, 1)]
    bodies, why = bodies_of(pieces)
    assert why is None and [(body.name, body.colour, len(body.solids)) for body in bodies] == [
        ("Cube", red, 1), ("Cube", None, 1)]
    pieces[1].colour = None  # two colours: a body has one, so none is made up
    assert bodies_of(pieces)[0][0].colour is None
    told = meshes.report(meshes.Mesh(pieces, "mm", "assumed"), 2, None)
    assert told["parts"] == [{"name": "Cube", "size": [4, 4, 4], "count": 1}, {"name": "Cube", "size": [10, 10, 10], "count": 1}]
    assert told["mesh"] == {"triangles": 24, "left_out": None}


def test_one_open_part_leaves_out_the_whole_file():
    assert bodies_of([Part("Cube", None, _cube()), Part("Open", None, _cube()[:-1])]) == (None, "open")


def test_a_mesh_with_many_triangles_is_left_out(monkeypatch):
    monkeypatch.setattr(meshes, "MAX_BODY_TRIANGLES", 11)
    assert bodies_of([Part("Cube", None, _cube())]) == (None, "big")
