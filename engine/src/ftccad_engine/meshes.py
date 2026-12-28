"""Mesh files (STL, OBJ, 3MF, glTF): only triangles, so they are for looking at, measuring and placing.

OpenCASCADE's own readers are not used for them: its STL reader takes a file cut in half without a word, its glTF
reader leaves out what it can't read (compressed or striped triangles) and still says it worked, and it has no OBJ
reader in this build. Here a file is read whole or refused. 3MF goes through lib3mf, as in build123d.

Everything is in mm with Z up from here on.
"""
from __future__ import annotations

import json
import os
import struct
from array import array
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass

import numpy as np
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeShapeOnMesh
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.gp import gp_Pnt
from OCP.Message import Message_ProgressRange
from OCP.Poly import Poly_Triangle, Poly_Triangulation
from OCP.Quantity import Quantity_Color, Quantity_TOC_RGB
from OCP.RWStl import RWStl
from OCP.ShapeUpgrade import ShapeUpgrade_UnifySameDomain
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS_Compound, TopoDS_Face, TopoDS_Shape, TopoDS_Shell, TopoDS_Solid
from OCP.XCAFDoc import XCAFDoc_ColorSurf, XCAFDoc_DocumentTool

from . import assembly, polygons
from .assembly import ImportProblem, damaged
from .kinds import MM_PER_UNIT, NAMES

MAX_TRIANGLES = 2_000_000
"""Measured with the app's 3D view: at 2 million triangles it reads a mesh in 4 to 7 s and the page takes 1 GB, as
for the team's whole robot; from 3 million on it can refuse the model."""
MAX_BODY_TRIANGLES = 10_000
"""A STEP body has a face for each flat piece of the mesh: 10,000 are 8 MB and open again in 6 s, 20,000 take twice
that, and other CAD programs give up at about as many."""
MAX_PARTS = 2000  # more than this become one part
MAX_CORNERS = 5000  # of one face in an OBJ file, which take 2 to 5 s; twice as many take four times as long
_MAX_USES = 200_000  # of a mesh by nodes or components, which can repeat each other endlessly
_FARTHEST = 1e9  # mm; a number beyond this is damage
_SMOOTH = 0.4  # radians: corners flatter than this are shaded as one round surface (edges.ts draws lines from 25°)
_POINT_STEP = 4  # digits after the point of a mm: corners of a body closer than this are one corner

# OpenCASCADE's reader takes an STL for text if none of its first 134 bytes is above "~", and then finds nothing in it.
# Those are this head, the count and one triangle, and small whole numbers have only small bytes.
_STL_HEAD = b"FTC CAD\xff".ljust(80, b"\0")
STL_TRIANGLE = np.dtype([("normal", "<f4", 3), ("corners", "<f4", (3, 3)), ("extra", "<u2")])


@dataclass
class Part:
    name: str
    colour: tuple[float, float, float] | None  # linear red, green and blue, 0 to 1
    corners: np.ndarray  # [triangle, corner, axis] in mm
    of: int | None = None  # pieces of one object have the same number: glTF splits an object by colour or by face


@dataclass
class Body:
    name: str
    colour: tuple[float, float, float] | None
    solids: list[TopoDS_Shape]


@dataclass
class Mesh:
    parts: list[Part]
    units: str
    units_from: str
    """"file": it says so; "assumed": it says nothing, so mm; "standard": glTF is always in metres; "picked": by the user."""


def read_mesh(kind: str, path: str, unit: str | None) -> Mesh:
    """The triangles of a file of this kind (kinds.MESHES). unit: what the user picked for a file without units."""
    try:
        if kind == "3mf":
            parts, units = _read_3mf(path)
            mesh = Mesh(parts, units, "file")
        else:
            reader, units, units_from = _READERS[kind]
            if unit is not None:
                units, units_from = unit, "picked"
            mesh = Mesh(reader(path, MM_PER_UNIT[units]), units, units_from)
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError, RecursionError, struct.error):
        raise damaged(f"{NAMES[kind]} file") from None
    for part in mesh.parts:
        if not (np.abs(part.corners) < _FARTHEST).all():  # also when it is no number
            raise damaged(f"{NAMES[kind]} file")
        part.corners = _with_area(part.corners)
    mesh.parts = [part for part in mesh.parts if len(part.corners)]
    if not mesh.parts:
        raise ImportProblem("empty", f"There is no shape in this {NAMES[kind]} file.")
    if len(mesh.parts) > MAX_PARTS:
        mesh.parts = [Part("", None, np.concatenate([part.corners for part in mesh.parts]))]
    return mesh


def _with_area(corners: np.ndarray) -> np.ndarray:
    """Without the triangles that are only a point or a line: nothing shows them, so they aren't measured either."""
    a, b, c = np.moveaxis(corners, 1, 0)
    return corners[(a != b).any(1) & (b != c).any(1) & (c != a).any(1)]


def short_count(count: int) -> str:
    """"9,999" or "3.4 million", never rounded up."""
    if count < 1_000_000:
        return f"{count:,}"
    return f"{count // 100_000 / 10:g} million"


def _check_count(count: int) -> None:
    if count > MAX_TRIANGLES:
        raise ImportProblem("too_many", (
            f"This mesh has {short_count(count)} triangles, and the 3D view stays usable up to "
            f"{short_count(MAX_TRIANGLES)}. Make the mesh simpler in the program it comes from (often called Decimate "
            "or Reduce), then drop it here again."))


# ---- STL ----

def _read_stl(path: str, scale: float) -> list[Part]:
    size = os.path.getsize(path)
    with open(path, "rb") as file:
        head = file.read(84)
    count = struct.unpack_from("<I", head, 80)[0] if len(head) == 84 else -1
    if size != 84 + STL_TRIANGLE.itemsize * count:
        return _read_text_stl(path, scale)
    _check_count(count)
    return [Part("", None, np.fromfile(path, STL_TRIANGLE, offset=84)["corners"].astype(np.float64) * scale)]


def _read_text_stl(path: str, scale: float) -> list[Part]:
    numbers, corner_count = array("d"), 0
    solids: list[tuple[str, int]] = []  # each name, with where its corners begin
    is_open = False
    with open(path, "rb") as file:
        for line in file:
            line = line.strip()
            word = line[:8].lower()
            if word.startswith(b"vertex"):
                x, y, z = line[6:].split()
                corner_count += 1
                if corner_count <= 3 * MAX_TRIANGLES:
                    numbers.extend((float(x), float(y), float(z)))
            elif word.startswith(b"solid"):
                if is_open:
                    raise ValueError("a solid in a solid")
                solids.append((_text(line[5:]), corner_count))
                is_open = True
            elif word.startswith(b"endsolid"):
                is_open = False
    if is_open or corner_count % 3:  # cut short
        raise ValueError("no end")
    _check_count(corner_count // 3)
    corners = np.array(numbers).reshape(-1, 3, 3) * scale
    ends = [start for _, start in solids[1:]] + [corner_count]
    return [Part(name, None, corners[start // 3:end // 3]) for (name, start), end in zip(solids, ends)]


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").strip()


# ---- OBJ ----

_ONLY_TRIANGLES = "Export it again with only triangles (often called Triangulate), or as STL."


def _read_obj(path: str, scale: float) -> list[Part]:
    points, triangles, quads = array("d"), array("q"), array("q")
    many: list[tuple[int, list[int]]] = []  # five corners and more, with their group
    in_group = {3: array("q"), 4: array("q")}  # the group of each triangle and quad
    names, count = [""], 0
    used = False  # the last group has a face
    with open(path, "rb") as file:
        for line in file:
            if line.lstrip().startswith(b"#"):
                continue  # first of all, because a folder's name in a comment can end in "\\"
            if line.rstrip().endswith(b"\\"):  # goes on in the next line
                line = _whole_line(line, file)
            words = line.split(None, MAX_CORNERS + 1)
            if not words:
                continue
            word = words[0]
            if word == b"v":
                points.extend((float(words[1]), float(words[2]), float(words[3])))
            elif word == b"f":
                if len(words) > MAX_CORNERS + 1:
                    raise ImportProblem("unsupported", f"This OBJ file has a face with more than {MAX_CORNERS:,} corners, the most the "
                                                       f"app takes. {_ONLY_TRIANGLES}")
                have = len(points) // 3
                corners = [_corner(name, have) for name in words[1:]]
                if len(corners) < 3:
                    raise ValueError("a face of two corners")
                count += len(corners) - 2
                used = True
                if count > MAX_TRIANGLES:
                    continue  # only counted from here on
                if len(corners) == 3:
                    triangles.extend(corners)
                elif len(corners) == 4:
                    quads.extend(corners)
                else:
                    many.append((len(names) - 1, corners))
                    continue
                in_group[len(corners)].append(len(names) - 1)
            elif word in (b"o", b"g"):
                if used:
                    names.append("")
                    used = False
                names[-1] = _text(line.split(None, 1)[1]) if len(words) > 1 else ""
    _check_count(count)
    at = np.array(points).reshape(-1, 3) * scale
    faces, groups = _all_triangles(at, triangles, quads, many, in_group)
    order = np.argsort(groups, kind="stable")
    ends = np.searchsorted(groups[order], np.arange(len(names)), side="right")
    corners = at[faces[order]]
    return [Part(name, None, corners[start:end]) for name, start, end in zip(names, [0, *ends], ends)]


def _whole_line(line: bytes, file: Iterator[bytes]) -> bytes:
    """The line with those it goes on in, each without the "\\" at its end."""
    pieces = []
    while (piece := line.rstrip()).endswith(b"\\"):
        pieces.append(piece[:-1])
        line = next(file, b"")
    return b"".join([*pieces, line])


def _corner(name: bytes, have: int) -> int:
    """The number of a corner from 0 on, of "7", "7/2/3" or "-1", which is the last one so far."""
    number = int(name.split(b"/", 1)[0])
    index = number - 1 if number > 0 else have + number
    if number == 0 or index < 0:
        raise ValueError("a corner that isn't there")
    return index


def _all_triangles(at, triangles, quads, many, in_group) -> tuple[np.ndarray, np.ndarray]:
    """Every face as triangles, and the group of each."""
    three = np.array(triangles, np.int64).reshape(-1, 3)
    four = np.array(quads, np.int64).reshape(-1, 4)
    by_length: dict[int, list[tuple[int, list[int]]]] = {}
    for polygon in many:
        by_length.setdefault(len(polygon[1]), []).append(polygon)
    more = [(np.array([group for group, _ in same]), np.array([corners for _, corners in same], np.int64)) for same in by_length.values()]
    used = np.zeros(len(at), bool)
    for corners in (three, four, *(corners for _, corners in more)):
        used[corners] = True  # raises IndexError for a corner that isn't there
    if not used.any():
        return three, np.empty(0, np.int64)
    if not (np.abs(at[used]) < _FARTHEST).all():
        raise ValueError("no number")
    size = np.ptp(at[used], axis=0).max()

    group_of_four = np.array(in_group[4], np.int64)
    first, second = four[:, [0, 1, 2]], four[:, [0, 2, 3]]
    # An arrow-shaped quad is cut along its other diagonal: there both halves face the same way.
    is_arrow = np.einsum("ij,ij->i", _normals(at[first]), _normals(at[second])) < 0
    first[is_arrow], second[is_arrow] = four[is_arrow][:, [1, 2, 3]], four[is_arrow][:, [1, 3, 0]]
    if _is_crossed(at[first[is_arrow]], at[second[is_arrow]], polygons.WRONG * size):
        raise _cant_cut()
    faces, groups = [three, first, second], [np.array(in_group[3], np.int64), group_of_four, group_of_four]
    for group, corners in more:
        cut = polygons.cut_all(at[corners], size)
        if any(piece is None for piece in cut):
            raise _cant_cut()
        faces.append(np.take_along_axis(corners[:, None], np.array(cut), axis=2).reshape(-1, 3))
        groups.append(np.repeat(group, len(cut[0])))
    return np.concatenate(faces), np.concatenate(groups)


def _is_crossed(first: np.ndarray, second: np.ndarray, wrong: float) -> bool:
    """Whether a quad crosses itself: its halves still face apart, and the smaller one is high enough to be seen."""
    normals = _normals(first), _normals(second)
    whole = normals[0] + normals[1]
    turned = np.min([np.einsum("ij,ij->i", normal, whole) for normal in normals], axis=0) <= 0
    heights = [np.linalg.norm(normal, axis=1) / np.linalg.norm(half - np.roll(half, 1, axis=1), axis=2).max(axis=1).clip(1e-300)
               for normal, half in zip(normals, (first, second))]
    return (turned & (np.min(heights, axis=0) > wrong)).any()


def _cant_cut() -> ImportProblem:
    return ImportProblem("unsupported", f"This OBJ file has a face that the app can't cut into triangles. {_ONLY_TRIANGLES}")


def _normals(corners: np.ndarray) -> np.ndarray:
    return np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])


# ---- glTF binary ----

_NUMBERS = {5120: "<i1", 5121: "<u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_WIDTHS = {"SCALAR": 1, "VEC3": 3}
# Extensions a file may ask for that change nothing about the shape, or that are read here.
_HARMLESS = ("KHR_mesh_quantization", "KHR_materials_", "KHR_texture_", "EXT_texture_", "KHR_lights_", "KHR_xmp")
_PACKED = ("This glTF file is packed in a way the app can't open. Export it again without compression, or as STL.")


def _read_glb(path: str, scale: float) -> list[Part]:
    with open(path, "rb") as file:
        data = file.read()
    length = struct.unpack_from("<I", data, 8)[0]
    json_length, json_kind = struct.unpack_from("<I4s", data, 12)
    if length > len(data) or json_kind != b"JSON" or 20 + json_length > length:
        raise ValueError("cut short")
    gltf = json.loads(data[20:20 + json_length])
    if any(not str(name).startswith(_HARMLESS) for name in gltf.get("extensionsRequired", [])):
        raise ImportProblem("unsupported", _PACKED)
    numbers = memoryview(b"")
    at = 20 + json_length
    if at + 8 <= length:
        bin_length, bin_kind = struct.unpack_from("<I4s", data, at)
        if bin_kind != b"BIN\0" or at + 8 + bin_length > length:
            raise ValueError("cut short")
        numbers = memoryview(data)[at + 8:at + 8 + bin_length]
    uses = _glb_uses(gltf)
    meshes = gltf.get("meshes", [])
    _check_count(sum(_glb_count(gltf, primitive) for mesh, _, _ in uses for primitive in _at(meshes, mesh)["primitives"]))
    known: dict[int, list] = {}
    parts = []
    for use, (mesh, name, place) in enumerate(uses):
        if mesh not in known:
            known[mesh] = [_glb_primitive(gltf, numbers, primitive) for primitive in meshes[mesh]["primitives"]]
        for corners, colour in known[mesh]:
            placed = corners @ place[:3, :3].T + place[:3, 3]
            if np.linalg.det(place[:3, :3]) < 0:
                placed = placed[:, ::-1]  # mirrored, so its fronts would be inside
            x, y, z = np.moveaxis(placed * scale, -1, 0)
            parts.append(Part(name or str(meshes[mesh].get("name", "")), colour, np.stack([x, -z, y], -1), use))
    return parts


def _at(items: list, index):
    """items[index] for a real place in the list; -1 would be the last one in Python."""
    return items[_whole(index)]


def _whole(value) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("not a whole number")
    return value


def _glb_uses(gltf: dict) -> list[tuple[int, str, np.ndarray]]:
    """Each use of a mesh: its number, the node's name and its place."""
    nodes = gltf.get("nodes", [])
    if "scenes" in gltf:
        tops = _at(gltf["scenes"], gltf.get("scene", 0)).get("nodes", [])
    else:
        children = {child for node in nodes for child in node.get("children", [])}
        tops = [i for i in range(len(nodes)) if i not in children]
    todo, seen, uses = [(top, np.eye(4)) for top in reversed(tops)], set(), []
    while todo:
        index, parent = todo.pop()
        if index in seen:
            raise ValueError("a node is used twice")
        seen.add(index)
        node = _at(nodes, index)
        place = parent @ _glb_place(node)
        if "mesh" in node:
            uses.append((_whole(node["mesh"]), str(node.get("name", "")), place))
        todo += [(child, place) for child in reversed(node.get("children", []))]
    return uses


def _glb_place(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T  # column by column in the file
    x, y, z, w = map(float, node.get("rotation", (0, 0, 0, 1)))
    turn = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ])
    place = np.eye(4)
    place[:3, :3] = turn * np.array(node.get("scale", (1, 1, 1)), float).reshape(3)
    place[:3, 3] = np.array(node.get("translation", (0, 0, 0)), float).reshape(3)
    return place


def _glb_count(gltf: dict, primitive: dict) -> int:
    """How many triangles a primitive has; none for points and lines."""
    corners = _whole(_at(gltf["accessors"], primitive.get("indices", primitive["attributes"]["POSITION"]))["count"])
    mode = primitive.get("mode", 4)
    if mode == 4 and corners % 3:
        raise ValueError("half a triangle")
    return {4: corners // 3, 5: max(0, corners - 2), 6: max(0, corners - 2)}.get(mode, 0)


def _glb_primitive(gltf: dict, numbers: memoryview, primitive: dict) -> tuple[np.ndarray, tuple | None]:
    count, mode = _glb_count(gltf, primitive), primitive.get("mode", 4)
    if not count:
        return np.empty((0, 3, 3)), None
    points = _glb_numbers(gltf, numbers, primitive["attributes"]["POSITION"], "VEC3").astype(float)
    if "indices" in primitive:
        index = _glb_numbers(gltf, numbers, primitive["indices"], "SCALAR").reshape(-1)
        if index.dtype.kind != "u" or index.max() >= len(points):
            raise ValueError("a corner that isn't there")
        index = index.astype(np.int64)
    else:
        index = np.arange(len(points))
    if mode == 4:
        faces = index.reshape(-1, 3)
    elif mode == 5:  # each corner makes a triangle with the two before it, every other one turned over
        faces = np.stack([index[:-2], index[1:-1], index[2:]], -1)
        faces[1::2] = faces[1::2, [1, 0, 2]]
    else:  # a fan around the first corner
        faces = np.stack([np.full(count, index[0]), index[1:-1], index[2:]], -1)
    colour = None
    if "material" in primitive:
        material = _at(gltf["materials"], primitive["material"])
        factor = material.get("pbrMetallicRoughness", {}).get("baseColorFactor")
        if factor is not None:
            red, green, blue = (min(1.0, max(0.0, float(value))) for value in factor[:3])
            colour = (red, green, blue)
    return points[faces], colour


def _glb_numbers(gltf: dict, numbers: memoryview, index: int, kind: str) -> np.ndarray:
    accessor = _at(gltf["accessors"], index)
    if "sparse" in accessor or "bufferView" not in accessor:
        raise ImportProblem("unsupported", _PACKED)
    view = _at(gltf["bufferViews"], accessor["bufferView"])
    if _whole(view["buffer"]) != 0 or "uri" in _at(gltf["buffers"], 0) or accessor["type"] != kind:
        raise ValueError("numbers in another file")
    number, width, count = np.dtype(_NUMBERS[accessor["componentType"]]), _WIDTHS[kind], _whole(accessor["count"])
    stride = _whole(view.get("byteStride", width * number.itemsize))
    inside = _whole(accessor.get("byteOffset", 0))
    if stride < width * number.itemsize or inside + (count - 1) * stride + width * number.itemsize > _whole(view["byteLength"]):
        raise ValueError("beyond its numbers")
    # numpy itself refuses to go beyond the end of `numbers`.
    found = np.ndarray((count, width), number, numbers, _whole(view.get("byteOffset", 0)) + inside, (stride, number.itemsize))
    if accessor.get("normalized") and number.kind in "iu":
        return found / np.iinfo(number).max
    return found


_READERS: dict[str, tuple[Callable[[str, float], list[Part]], str, str]] = {
    "stl": (_read_stl, "mm", "assumed"),
    "obj": (_read_obj, "mm", "assumed"),
    "glb": (_read_glb, "m", "standard"),
}
"""How to read each kind, and its units when the user picked none."""


# ---- 3MF ----

_3MF_UNITS = [("µm", 0.001), ("mm", 1.0), ("cm", 10.0), ("in", 25.4), ("ft", 304.8), ("m", 1000.0)]


def _read_3mf(path: str) -> tuple[list[Part], str]:
    from lib3mf import get_wrapper
    from lib3mf.Lib3MF import ELib3MFException

    wrapper = get_wrapper()
    model = wrapper.CreateModel()
    try:
        model.QueryReader("3mf").ReadFromFile(path)
        units, scale = _3MF_UNITS[int(model.GetUnit())]
        uses, items = [], model.GetBuildItems()
        while items.MoveNext():
            item = items.GetCurrent()
            place = _3mf_place(item.GetObjectTransform()) if item.HasObjectTransform() else np.eye(4)
            _3mf_uses(item.GetObjectResource(), place, uses)
        _check_count(sum(mesh.GetTriangleCount() for mesh, _ in uses))
        known: dict[int, np.ndarray] = {}
        parts = []
        for mesh, place in uses:
            number = mesh.GetUniqueResourceID()
            if number not in known:
                points = _plain(mesh.GetVertices(), "<f4")
                faces = _plain(mesh.GetTriangleIndices(), "<u4")
                known[number] = points[faces].astype(float)
            placed = (known[number] @ place[:3, :3] + place[3, :3]) * scale  # a point is a row in 3MF
            parts.append(Part(mesh.GetName(), None, placed[:, ::-1] if np.linalg.det(place[:3, :3]) < 0 else placed))
    except ELib3MFException as error:
        raise ValueError(str(error)) from None
    return parts, units


def _3mf_uses(resource, place: np.ndarray, uses: list) -> None:
    if len(uses) > _MAX_USES:
        raise ValueError("too many uses")
    if resource.IsMeshObject():
        uses.append((resource, place))
    elif resource.IsComponentsObject():
        for i in range(resource.GetComponentCount()):
            component = resource.GetComponent(i)
            inner = _3mf_place(component.GetTransform()) if component.HasTransform() else np.eye(4)
            _3mf_uses(component.GetObjectResource(), inner @ place, uses)
    else:
        raise ImportProblem("unsupported", "This 3MF file holds shapes that aren't meshes, which the app can't read. "
                                           "Export it as STL or STEP.")


def _3mf_place(transform) -> np.ndarray:
    place = np.eye(4)
    place[:, :3] = [list(row) for row in transform.Fields]
    return place


def _plain(structures: list, number: str) -> np.ndarray:
    """lib3mf's list of three numbers each, as an array."""
    if not structures:
        return np.empty((0, 3), number)
    return np.frombuffer((type(structures[0]) * len(structures))(*structures), number).reshape(-1, 3)


# ---- what the app keeps of a mesh ----

def document_of(parts: Iterable[Part], folder: str) -> TDocStd_Document:
    """The parts as an XCAF document of triangles only, for assembly.write_glb."""
    doc = assembly.new_document()
    shapes, colours = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()), XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    path = os.path.join(folder, "part.stl")
    for part in parts:
        # Through a file: OpenCASCADE joins the corners of an STL in C++ and splits them at sharp edges, so that
        # round walls look round and flat ones flat. The same in Python takes a minute for a big mesh.
        raw = np.zeros(len(part.corners), STL_TRIANGLE)
        raw["corners"] = part.corners
        with open(path, "wb") as file:
            file.write(_STL_HEAD + struct.pack("<I", len(raw)))
            raw.tofile(file)
        triangulation = RWStl.ReadFile_s(path, _SMOOTH, Message_ProgressRange())
        # read_mesh left no triangle without an area, but a STL's numbers are shorter: tiny ones can become a point.
        if triangulation is None or triangulation.NbTriangles() < max(1, len(_with_area(raw["corners"]))):
            raise _wrong_model()
        face = TopoDS_Face()
        BRep_Builder().MakeFace(face, triangulation)
        label = shapes.AddShape(face, False)
        assembly.set_name(label, part.name or "Mesh")
        if part.colour:
            colours.SetColor(label, Quantity_Color(*part.colour, Quantity_TOC_RGB), XCAFDoc_ColorSurf)
    if os.path.exists(path):
        os.remove(path)
    return doc


def _wrong_model() -> ImportProblem:
    return ImportProblem("model", "The app's 3D model of this file came out wrong, so it isn't shown. Save the file as STEP "
                                  "in the program it comes from, then drop that here.")


def check_model(path: str, mesh: Mesh, total_size: list[float]) -> None:
    """Refuses a 3D model that isn't what the report says of the mesh: nobody would notice that a part is missing."""
    try:
        shown = read_mesh("glb", path, None).parts
    except ImportProblem:
        raise _wrong_model() from None
    points = [part.corners.reshape(-1, 3) for part in shown]
    size = np.max([p.max(0) for p in points], 0) - np.min([p.min(0) for p in points], 0)
    # The model's numbers are shorter than the report's, which shows far away from the origin.
    if len(shown) != len(mesh.parts) or np.abs(size - total_size).max() > 0.01 + 1e-3 * max(total_size):
        raise _wrong_model()


def body_document(bodies: list[Body]) -> TDocStd_Document:
    """The bodies of bodies_of as an XCAF document, for assembly.save_copy."""
    doc = assembly.new_document()
    shapes, colours = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main()), XCAFDoc_DocumentTool.ColorTool_s(doc.Main())
    for body in bodies:
        shape = body.solids[0]
        if len(body.solids) > 1:
            shape = TopoDS_Compound()
            BRep_Builder().MakeCompound(shape)
            for solid in body.solids:
                BRep_Builder().Add(shape, solid)
        label = shapes.AddShape(shape, False)
        assembly.set_name(label, body.name or "Mesh")
        if body.colour:
            colours.SetColor(label, Quantity_Color(*body.colour, Quantity_TOC_RGB), XCAFDoc_ColorSurf)
    return doc


def report(mesh: Mesh, solids: int, left_out: str | None) -> dict:
    """As assembly.report. left_out: why the mesh can't go into a STEP file ("open", "big"), or None."""
    objects = _objects(mesh.parts)
    points = [part.corners.reshape(-1, 3) for part in objects]
    lows, highs = np.array([p.min(0) for p in points]), np.array([p.max(0) for p in points])
    counts: dict[tuple, int] = {}
    for part, low, high in zip(objects, lows, highs):
        key = (part.name or "Mesh", *np.round(high - low, 3).tolist())
        counts[key] = counts.get(key, 0) + 1
    return {
        "units": mesh.units,
        "units_from": mesh.units_from,
        "total_size": np.round(highs.max(0) - lows.min(0), 3).tolist(),
        "solids": solids,
        "parts": [{"name": name, "size": size, "count": count} for (name, *size), count in sorted(counts.items())],
        "mesh": {"triangles": sum(len(part.corners) for part in mesh.parts), "left_out": left_out},
    }


# ---- bodies for STEP ----

def _objects(parts: list[Part]) -> list[Part]:
    """The parts with the pieces of one object put together; its colour if all have the same."""
    pieces: dict[object, list[Part]] = {}
    for i, part in enumerate(parts):
        pieces.setdefault(("alone", i) if part.of is None else part.of, []).append(part)
    return [
        group[0] if len(group) == 1 else Part(
            group[0].name, group[0].colour if len({part.colour for part in group}) == 1 else None,
            np.concatenate([part.corners for part in group]))
        for group in pieces.values()
    ]


def bodies_of(parts: list[Part]) -> tuple[list[Body] | None, str | None]:
    """The solids of each object, or None and why not: "big" (too many triangles), "open" (it doesn't close).

    All parts or none: a STEP file that silently lacks one would be wrong.
    """
    if sum(len(part.corners) for part in parts) > MAX_BODY_TRIANGLES:
        return None, "big"
    bodies = []
    for part in _objects(parts):
        solids = _solids(part.corners)
        if not solids:
            return None, "open"
        bodies.append(Body(part.name, part.colour, solids))
    return bodies, None


def volume_of(corners: np.ndarray) -> float:
    """Of a closed mesh; negative if its fronts are inside."""
    return float(np.einsum("ij,ij->", corners[:, 0], np.cross(corners[:, 1], corners[:, 2]))) / 6


def _solids(corners: np.ndarray) -> list[TopoDS_Shape] | None:
    """A solid for each closed shell with a front, with the hollows inside it; None if the mesh isn't that."""
    points, index = np.unique(np.round(corners.reshape(-1, 3), _POINT_STEP), axis=0, return_inverse=True)
    faces = index.reshape(-1, 3)
    faces = faces[(faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 2] != faces[:, 0])]
    shells = _shells(faces, len(points))
    if not shells:
        return None
    if volume_of(points[faces]) < 0:
        shells = [shell[:, ::-1] for shell in shells]
    volumes = [volume_of(points[shell]) for shell in shells]
    smallest = 1e-9
    if min(map(abs, volumes)) < smallest:
        return None
    boxes = [(points[shell].min((0, 1)), points[shell].max((0, 1))) for shell in shells]
    inside: dict[int, list[int]] = {i: [] for i, volume in enumerate(volumes) if volume > 0}
    for i, volume in enumerate(volumes):
        if volume < 0:
            around = [j for j in inside if (boxes[j][0] < boxes[i][0]).all() and (boxes[i][1] < boxes[j][1]).all()]
            if not around:
                return None  # a hollow in nothing
            inside[min(around, key=lambda j: volumes[j])].append(i)
    solids = []
    for outer, hollows in inside.items():
        solid = _solid(points, [shells[i] for i in (outer, *hollows)], volumes[outer] + sum(volumes[i] for i in hollows))
        if solid is None:
            return None
        solids.append(solid)
    return solids


def _shells(faces: np.ndarray, count: int) -> list[np.ndarray] | None:
    """The faces in groups that hang together by their edges, if every edge has one face on each side."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    if not len(faces):
        return None
    start, end = faces.reshape(-1), np.roll(faces, -1, axis=1).reshape(-1)
    edges, backs = start * count + end, end * count + start
    order = np.argsort(edges)
    in_order = edges[order]
    if (in_order[1:] == in_order[:-1]).any() or not np.array_equal(in_order, np.sort(backs)):
        return None
    neighbour = order[np.searchsorted(in_order, backs)] // 3
    links = coo_matrix((np.ones(len(neighbour)), (np.arange(len(edges)) // 3, neighbour)), (len(faces), len(faces)))
    number, group = connected_components(links, directed=False)
    return [faces[group == i] for i in range(number)]


def _solid(points: np.ndarray, shells: list[np.ndarray], volume: float) -> TopoDS_Shape | None:
    """One solid with these shells, its flat pieces joined into faces, if it comes out right."""
    builder, solid = BRep_Builder(), TopoDS_Solid()
    builder.MakeSolid(solid)
    for faces in shells:
        used, index = np.unique(faces, return_inverse=True)
        triangulation = Poly_Triangulation(len(used), len(faces), False)
        for i, point in enumerate(points[used].tolist(), 1):
            triangulation.SetNode(i, gp_Pnt(*point))
        for i, face in enumerate((index.reshape(-1, 3) + 1).tolist(), 1):
            triangulation.SetTriangle(i, Poly_Triangle(*face))
        made = BRepBuilderAPI_MakeShapeOnMesh(triangulation)  # neighbours share their edges, so nothing is sewn
        made.Build()
        shell = TopoDS_Shell()
        builder.MakeShell(shell)
        pieces = TopExp_Explorer(made.Shape(), TopAbs_FACE)
        while pieces.More():
            builder.Add(shell, pieces.Current())
            pieces.Next()
        shell.Closed(True)
        builder.Add(solid, shell)
    joined = ShapeUpgrade_UnifySameDomain(solid, True, True, False)
    joined.Build()
    return next((shape for shape in (joined.Shape(), solid) if _is_right(shape, volume)), None)


def _is_right(shape: TopoDS_Shape, volume: float) -> bool:
    if shape.IsNull() or not TopExp_Explorer(shape, TopAbs_SOLID).More() or not BRepCheck_Analyzer(shape).IsValid():
        return False
    found = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, found)
    return abs(found.Mass() - volume) <= 1e-3 * volume
